import cmath
import math

import pytest

from siprotec_toolkit.core import diff87t as d

A = cmath.exp(2j * math.pi / 3)


def test_characteristic_branches_join():
    c = d.Characteristic(threshold=0.28, slope1=0.3, intersection1=0.67, slope2=0.7, intersection2=2.5)
    assert c.operate_level(0.5) == 0.28
    assert c.operate_level(1.0) == pytest.approx(0.28 + 0.3 * 0.33)  # manual figure reads ~0.38
    knee = c.operate_level(2.5)
    assert c.operate_level(3.5) == pytest.approx(knee + 0.7)


def test_dy1_through_load_balances_and_wrong_rotation_does_not():
    hv = (1, A * A, A)  # balanced, 1 pu, phase A at 0 deg
    lag = cmath.exp(-1j * math.radians(30))
    lv = tuple(-x * lag for x in hv)  # LV lags 30 deg, current flowing out
    m_hv = d.match(hv, 0, False)
    m_lv = d.match(lv, 1, True)
    assert max(abs(a + b) for a, b in zip(m_hv, m_lv)) < 1e-9
    wrong = d.match(lv, 11, True)
    assert max(abs(a + b) for a, b in zip(m_hv, wrong)) == pytest.approx(1.0, rel=1e-6)  # 2*sin(30 deg)


def test_i0_elimination_removes_ground_current():
    ph = (1 + 0j, 0j, 0j)  # single-phase current: I0 = 1/3
    m = d.match(ph, 0, True)
    assert abs(sum(m)) < 1e-12 and abs(m[0]) == pytest.approx(2 / 3)


class _Ch:
    def __init__(self, v):
        self._v = v

    def values(self):
        return self._v


class _Rec:
    """Just enough of a COMTRADE record: 2 kHz on 60 Hz, like SIPROTEC exports."""

    def __init__(self, chans, n):
        self.rates, self.line_freq, self.n_samples, self.pretrigger_s = [(2000.0, n)], 60.0, n, 0.05
        self._c = chans

    def analog(self, name):
        return self._c[name]

    def times_s(self):
        return [k / 2000 for k in range(self.n_samples)]


def _wave(amp, deg, n):
    return [amp * math.sqrt(2) * math.cos(2 * math.pi * 60 * k / 2000 + math.radians(deg)) for k in range(n)]


def test_evaluate_through_load_vs_internal_fault():
    n = 400
    hv_r, lv_r = 100.0, 1000.0
    ch = {}
    for p, shift in zip("ABC", (0, -120, 120)):
        ch[f"HV:I {p}"] = _Ch(_wave(50, shift, n))  # 0.5 pu in
        ch[f"LV:I {p}"] = _Ch(_wave(500, shift - 30 + 180, n))  # 0.5 pu out, lagging 30 deg
    sides = [d.Side("HV", ("HV:I A", "HV:I B", "HV:I C"), hv_r, 0, False),
             d.Side("LV", ("LV:I A", "LV:I B", "LV:I C"), lv_r, 1, True)]
    char = d.Characteristic(threshold=0.2)
    pts = d.evaluate(_Rec(ch, n), sides, step=10)
    s = d.summarize("load", pts, char)
    assert max(s.max_idiff) < 0.02 and s.operate_points == 0
    assert s.pre_irest == pytest.approx((0.5, 0.5, 0.5), abs=0.01)
    ch["LV:I A"] = _Ch([0.0] * n)  # LV phase A current missing: looks like an internal fault
    s2 = d.summarize("fault", d.evaluate(_Rec(ch, n), sides, step=10), char)
    assert s2.operate_points > 0 and s2.max_margin > 1
