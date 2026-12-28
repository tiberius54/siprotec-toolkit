"""Shunt fault currents from sequence impedances (symmetrical components).

Classic sequence-network connections at the fault point, phase A as reference:

    3ph   I1 = Vf / (Z1 + Zf)
    SLG   (A-G)   I0 = I1 = I2 = Vf / (Z1 + Z2 + Z0 + 3Zf)
    LL    (B-C)   I1 = -I2 = Vf / (Z1 + Z2 + Zf),  I0 = 0
    LLG   (B-C-G) I1 = Vf / (Z1 + Z2 || (Z0 + 3Zf)),
                  I2 = -I1 (Z0 + 3Zf) / (Z2 + Z0 + 3Zf),  I0 = -I1 Z2 / (Z2 + Z0 + 3Zf)

Voltages at the fault: V1 = Vf - Z1 I1, V2 = -Z2 I2, V0 = -Z0 I0.
Phase values: Xa = X0 + X1 + X2, Xb = X0 + a² X1 + a X2, Xc = X0 + a X1 + a² X2.

Values are per unit (or ohms with Vf in volts per phase). Use it to check whether a recorded fault
current is plausible for the network, and for training; it is not a short-circuit study (no
pre-fault load flow, no transformer phase shift, no decrement).
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass

A = cmath.rect(1.0, 2 * math.pi / 3)
KINDS = ("3ph", "slg", "ll", "llg")
_NAMES = {"3ph": "three-phase", "slg": "phase A to ground", "ll": "phase B to C", "llg": "phases B-C to ground"}


@dataclass
class FaultResult:
    kind: str
    seq_i: tuple[complex, complex, complex]   # I0, I1, I2
    seq_v: tuple[complex, complex, complex]   # V0, V1, V2
    phase_i: tuple[complex, complex, complex]  # Ia, Ib, Ic
    phase_v: tuple[complex, complex, complex]  # Va, Vb, Vc

    @property
    def name(self) -> str:
        return _NAMES[self.kind]

    @property
    def fault_current(self) -> float:
        """Largest phase current magnitude (for SLG this is 3·I0, the ground current)."""
        return max(abs(i) for i in self.phase_i)


def parse_complex(text: str | complex | float) -> complex:
    """'j0.1389', '0.1389j', '0.01+j0.2', '0.01+0.2j', '2' -> complex."""
    if isinstance(text, (int, float, complex)):
        return complex(text)
    s = text.strip().replace(" ", "").replace("i", "j")
    if not s:
        raise ValueError("empty impedance")
    # move a leading j of the imaginary part to the end: j0.2 -> 0.2j, 0.01+j0.2 -> 0.01+0.2j
    out, k = [], 0
    while k < len(s):
        if s[k] == "j" and (k + 1 < len(s)) and (s[k + 1].isdigit() or s[k + 1] == "."):
            m = k + 1
            while m < len(s) and (s[m].isdigit() or s[m] in ".eE" or (s[m] in "+-" and s[m - 1] in "eE")):
                m += 1
            out.append(s[k + 1:m] + "j")
            k = m
        else:
            out.append(s[k])
            k += 1
    s = "".join(out)
    if s in ("j", "+j"):
        s = "1j"
    elif s == "-j":
        s = "-1j"
    return complex(s)


def to_phase(x0: complex, x1: complex, x2: complex) -> tuple[complex, complex, complex]:
    return (x0 + x1 + x2, x0 + A * A * x1 + A * x2, x0 + A * x1 + A * A * x2)


def shunt_fault(kind: str, z1: complex, z2: complex | None = None, z0: complex | None = None,
                vf: complex = 1.0, zf: complex = 0.0) -> FaultResult:
    """Currents and voltages at the fault point for one fault type."""
    kind = kind.lower()
    if kind not in KINDS:
        raise ValueError(f"fault type must be one of {', '.join(KINDS)}")
    z1 = complex(z1)
    z2 = z1 if z2 is None else complex(z2)
    zf = complex(zf)
    vf = complex(vf)
    if kind in ("slg", "llg") and z0 is None:
        raise ValueError("ground faults need Z0")
    z0 = complex(z0) if z0 is not None else complex(0)
    if kind == "3ph":
        i1 = vf / (z1 + zf)
        i0 = i2 = 0j
    elif kind == "slg":
        i1 = vf / (z1 + z2 + z0 + 3 * zf)
        i0 = i2 = i1
    elif kind == "ll":
        i1 = vf / (z1 + z2 + zf)
        i2, i0 = -i1, 0j
    else:  # llg
        zg = z0 + 3 * zf
        i1 = vf / (z1 + z2 * zg / (z2 + zg))
        i2 = -i1 * zg / (z2 + zg)
        i0 = -i1 * z2 / (z2 + zg)
    v1 = vf - z1 * i1
    v2 = -z2 * i2
    v0 = -z0 * i0
    return FaultResult(kind, (i0, i1, i2), (v0, v1, v2), to_phase(i0, i1, i2), to_phase(v0, v1, v2))


def all_faults(z1: complex, z2: complex | None = None, z0: complex | None = None,
               vf: complex = 1.0, zf: complex = 0.0) -> list[FaultResult]:
    kinds = KINDS if z0 is not None else ("3ph", "ll")
    return [shunt_fault(k, z1, z2, z0, vf, zf) for k in kinds]


def base_current(mva: float, kv: float) -> float:
    """Base current in A for a three-phase base: S / (sqrt(3) · V_LL)."""
    return mva * 1e6 / (math.sqrt(3) * kv * 1e3)


def polar(x: complex, digits: int = 4) -> tuple[float, float]:
    return round(abs(x), digits), round(math.degrees(cmath.phase(x)), 2) if abs(x) > 1e-12 else 0.0


def fmt(x: complex) -> str:
    """0.1389j -> 'j0.1389', 0.01+0.2j -> '0.01+j0.2', 1.05 -> '1.05'."""
    x = complex(x)
    re_, im = x.real, x.imag
    if im == 0:
        return f"{re_:g}"
    sign = "-" if im < 0 else "+"
    if re_ == 0:
        return f"{'-' if im < 0 else ''}j{abs(im):g}"
    return f"{re_:g}{sign}j{abs(im):g}"
