"""Write small synthetic COMTRADE records (ASCII, 2000 Hz, 60 Hz) for tests."""

import math
from pathlib import Path

RATE, F = 2000.0, 60.0


def write(path: Path, analogs: dict[str, tuple[str, list[float]]], digitals: dict[str, list[int]],
          pre_s: float = 0.1, ct_primary: float = 600.0) -> Path:
    """analogs: name -> (unit, primary values). Channels are stored as primary values (P)."""
    n = len(next(iter(analogs.values()))[1])
    lines = ["LAB,DEV1,2013", f"{len(analogs) + len(digitals)},{len(analogs)}A,{len(digitals)}D"]
    for i, (name, (unit, _)) in enumerate(analogs.items(), 1):
        prim, sec = (ct_primary, 5) if unit == "A" else (13800, 120)
        lines.append(f"{i},{name},,{i},{unit},0.001,0,0,-99999999,99999999,{prim},{sec},P")
    for i, name in enumerate(digitals, 1):
        lines.append(f"{i},{name},,,0")
    t0 = 10.0
    start = f"01/12/2026,10:00:{t0:09.6f}"
    trig = f"01/12/2026,10:00:{t0 + pre_s:09.6f}"
    lines += [str(F), "1", f"{RATE:f},{n}", start, trig, "ASCII", "1.0"]
    path.write_text("\n".join(lines) + "\n")
    rows = []
    for k in range(n):
        a = [str(round(v[k] * 1000)) for _, v in analogs.values()]
        d = [str(v[k]) for v in digitals.values()]
        rows.append(",".join([str(k + 1), str(round(k * 1e6 / RATE))] + a + d))
    path.with_suffix(".dat").write_text("\n".join(rows) + "\n")
    return path


def sine(n: int, rms: float, deg: float, start: int = 0, stop: int | None = None, harmonics=()) -> list[float]:
    out = []
    for k in range(n):
        on = start <= k < (stop if stop is not None else n)
        w = 2 * math.pi * F * k / RATE
        v = rms * math.sqrt(2) * math.cos(w + math.radians(deg))
        for h, frac in harmonics:
            v += frac * rms * math.sqrt(2) * math.cos(h * w)
        out.append(v if on else 0.0)
    return out


def add(*waves: list[float]) -> list[float]:
    return [sum(x) for x in zip(*waves)]


def step(n: int, at: int, until: int | None = None) -> list[int]:
    return [1 if at <= k < (until if until is not None else n) else 0 for k in range(n)]
