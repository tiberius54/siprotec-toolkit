import cmath
import math

import pytest

from siprotec_toolkit.core import fault_calc as fc

# Worked example from a power-systems course (internal): Vf 1.05 pu, Z1 j0.1389, Z2 j0.1456, Z0 j0.25.
Z1, Z2, Z0, VF = 0.1389j, 0.1456j, 0.25j, 1.05


def close(a, b, tol=2e-3):
    return abs(complex(a) - complex(b)) <= tol * max(1.0, abs(complex(b)))


def test_three_phase():
    r = fc.shunt_fault("3ph", Z1, Z2, Z0, VF)
    assert close(r.seq_i[1], -7.559j)
    assert all(close(abs(i), 7.559) for i in r.phase_i)
    assert close(r.seq_v[1], 0)


def test_phase_to_ground():
    r = fc.shunt_fault("slg", Z1, Z2, Z0, VF)
    i0, i1, i2 = r.seq_i
    assert close(i0, -1.964j) and close(i1, i0) and close(i2, i0)
    ia, ib, ic = r.phase_i
    assert close(ia, 3 * -1.964j) and abs(ib) < 1e-9 and abs(ic) < 1e-9
    v0, v1, v2 = r.seq_v
    assert close(v1, 0.7772) and close(v2, -0.2860) and close(v0, -0.4910)
    va, vb, _ = r.phase_v
    assert abs(va) < 1e-9
    # neutral shift: healthy phase voltage above the 1.05 pu pre-fault value
    assert close(abs(vb), 1.179) and math.isclose(math.degrees(cmath.phase(vb)), -128.7, abs_tol=0.2)


def test_phase_to_phase():
    r = fc.shunt_fault("ll", Z1, Z2, Z0, VF)
    i0, i1, i2 = r.seq_i
    assert close(i1, -3.69j) and close(i2, -i1) and i0 == 0
    ia, ib, ic = r.phase_i
    assert abs(ia) < 1e-9 and close(ib, -6.39) and close(ic, 6.39)
    assert close(r.seq_v[1], 0.537) and close(r.seq_v[2], 0.537)
    assert close(r.phase_v[1], -0.537)


def test_double_phase_to_ground_balances():
    r = fc.shunt_fault("llg", Z1, Z2, Z0, VF)
    i0, i1, i2 = r.seq_i
    assert close(i0 + i1 + i2, 0)                       # Ia = 0
    assert close(r.phase_v[1], 0) and close(r.phase_v[2], 0)  # Vb = Vc = 0
    assert close(r.seq_v[0], r.seq_v[1]) and close(r.seq_v[1], r.seq_v[2])
    # LLG with Z0 -> infinity becomes LL
    ll = fc.shunt_fault("ll", Z1, Z2, Z0, VF)
    big = fc.shunt_fault("llg", Z1, Z2, 1e9j, VF)
    assert close(big.seq_i[1], ll.seq_i[1])


def test_fault_impedance_and_defaults():
    r = fc.shunt_fault("slg", Z1, None, Z0, 1.0, zf=0.1)
    assert close(r.seq_i[0], 1 / (2 * Z1 + Z0 + 0.3))
    with pytest.raises(ValueError):
        fc.shunt_fault("slg", Z1)
    with pytest.raises(ValueError):
        fc.shunt_fault("xyz", Z1)
    assert [r.kind for r in fc.all_faults(Z1)] == ["3ph", "ll"]
    assert [r.kind for r in fc.all_faults(Z1, Z2, Z0)] == list(fc.KINDS)


def test_parse_and_base():
    assert fc.parse_complex("j0.1389") == 0.1389j
    assert fc.parse_complex("0.1389j") == 0.1389j
    assert fc.parse_complex("0.01+j0.2") == complex(0.01, 0.2)
    assert fc.parse_complex("0.01-j0.2") == complex(0.01, -0.2)
    assert fc.parse_complex("2") == 2
    assert fc.parse_complex("1e-3+j2e-2") == complex(1e-3, 2e-2)
    assert math.isclose(fc.base_current(100, 138), 418.37, rel_tol=1e-4)


def test_fmt_and_tool():
    assert fc.fmt(0.1389j) == "j0.1389" and fc.fmt(complex(0.01, -0.2)) == "0.01-j0.2" and fc.fmt(1.05) == "1.05"
    from siprotec_toolkit.agent import tools
    out = tools.fault_calc("j0.1389", "j0.1456", "j0.25", vf="1.05", kind="slg", mva=100, kv=138)
    f = out["faults"][0]
    assert f["type"] == "slg" and abs(f["Ia_Ib_Ic"][0]["pu"] - 5.893) < 0.01
    assert abs(f["Ia_Ib_Ic"][0]["A"] - 2466) < 2
