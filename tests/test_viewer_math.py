import cmath
import math
from pathlib import Path

import pytest

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.formats import comtrade

CFG = Path(__file__).parent / "fixtures" / "comtrade" / "synthetic.cfg"


def wave(n_samples, rate=2000.0, f=60.0, rms=100.0, deg=0.0):
    return [rms * math.sqrt(2) * math.cos(2 * math.pi * f * k / rate + math.radians(deg)) for k in range(n_samples)]


def test_sliding_series_matches_direct_dft():
    v = wave(3000, deg=20)
    v[1500:] = [x * 3 for x in v[1500:]]
    n, cps = 33, 60 / 2000
    s = fa.phasor_series(v, n, cps)
    assert s[:n - 1] == [None] * (n - 1)
    for end in (n, 700, 1499, 1530, 2999, 3000):
        assert s[end - 1] == pytest.approx(fa.phasor(v, end, n, cps), abs=1e-9)
    assert abs(s[1000]) == pytest.approx(100, rel=0.02)
    assert abs(s[2500]) == pytest.approx(300, rel=0.02)


def test_series_gives_none_around_nan_and_recovers():
    v = wave(400)
    v[200] = math.nan
    s = fa.phasor_series(v, 33, 60 / 2000)
    assert s[199] is not None and s[200] is None and s[232] is None
    assert s[233] == pytest.approx(fa.phasor(v, 234, 33, 60 / 2000), abs=1e-9)


def test_angles_between_phases():
    n, cps = 33, 60 / 2000
    a, b = (fa.phasor_series(wave(200, deg=d), n, cps)[150] for d in (0, -120))
    assert math.degrees(cmath.phase(b / a)) == pytest.approx(-120, abs=1.5)


def test_symmetrical_components():
    a = 1 + 0j
    i0, i1, i2 = fa.symmetrical(a, a * fa.A ** 2, a * fa.A)  # balanced ABC
    assert abs(i1) == pytest.approx(1) and abs(i0) < 1e-12 and abs(i2) < 1e-12
    i0, i1, i2 = fa.symmetrical(3 + 0j, 0j, 0j)  # single phase: equal thirds
    assert abs(i0) == abs(i1) == abs(i2) == pytest.approx(1)
    i0, i1, i2 = fa.symmetrical(a, a * fa.A, a * fa.A ** 2)  # ACB rotation is all negative sequence
    assert abs(i2) == pytest.approx(1) and abs(i1) < 1e-12


def test_phase_sets_and_binary_traces():
    rec = comtrade.load(CFG)
    assert fa.phase_sets(rec) == []  # fixture has only I A and I B
    by = {t.channel: t for t in fa.binary_traces(rec)}
    # pickup at the trigger, trip 10 ms later, both held to the end of the record (+1 sample)
    assert by["Prot:Pickup"].on == [(0.0, 100.0)] and by["CB:Trip"].on == [(10.0, 100.0)]
    assert len(fa.binary_traces(rec, only_active=False)) == len(rec.digitals)
