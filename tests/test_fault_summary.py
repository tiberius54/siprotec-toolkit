import math

import pytest

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import fault_summary as fs
from siprotec_toolkit.formats import comtrade

from recgen import add, sine, step, write

N = 800  # 0.4 s at 2000 Hz; trigger at 0.1 s = sample 200
T = 200
CLEAR = 320  # fault cleared 60 ms after inception


def load(n=N):
    return [sine(n, 100, d) for d in (0, -120, 120)]


def rec_with(tmp_path, fault, digitals=None, volts=None, name="r"):
    a, b, c = (add(l, f) for l, f in zip(load(), fault))
    an = {"CT X:I A": ("A", a), "CT X:I B": ("A", b), "CT X:I C": ("A", c)}
    if volts:
        an.update({f"VT X:V {p}": ("kV", v) for p, v in zip("ABC", volts)})
    return comtrade.load(write(tmp_path / f"{name}.cfg", an, digitals or {}))


def test_single_phase_to_ground(tmp_path):
    fault = [[0.0] * N, sine(N, 2000, -150, T, CLEAR), [0.0] * N]
    s = fs.summarize(rec_with(tmp_path, fault))
    assert s.fault_type == "BG"
    assert s.inception_ms == pytest.approx(0, abs=1.5)
    assert s.duration_ms == pytest.approx(60, abs=3)
    st = s.sets[0]
    assert st.pre_rms[1] == pytest.approx(100, rel=0.03) and st.fault_rms[1] > 1900


def test_phase_to_phase_and_three_phase(tmp_path):
    bc = sine(N, 1500, -90, T, CLEAR)
    s = fs.summarize(rec_with(tmp_path, [[0.0] * N, bc, [-x for x in bc]], name="bc"))
    assert s.fault_type == "BC"
    abc = [sine(N, 1500, d - 80, T, CLEAR) for d in (0, -120, 120)]
    assert fs.summarize(rec_with(tmp_path, abc, name="abc")).fault_type == "ABC"


def test_load_step_is_not_a_fault(tmp_path):
    s = fs.summarize(rec_with(tmp_path, [sine(N, 30, d, T) for d in (0, -120, 120)]))
    assert s.inception_ms is not None and s.fault_type == ""
    assert "not a fault" in s.sentence()


def test_voltage_drop_adds_evidence(tmp_path):
    v = [sine(N, 7.967, d) for d in (0, -120, 120)]  # 13.8 kV system, kV channels
    v[0] = [x * (0.4 if T <= k < CLEAR else 1) for k, x in enumerate(v[0])]
    fault = [sine(N, 1200, -80, T, CLEAR), [0.0] * N, [0.0] * N]
    s = fs.summarize(rec_with(tmp_path, fault, volts=v))
    assert s.fault_type == "AG"
    assert s.voltage_drop["VT X"][0] == pytest.approx(0.6, abs=0.05) and s.voltage_drop["VT X"][1] < 0.05


def test_timing_from_binaries(tmp_path):
    fault = [[0.0] * N, sine(N, 2000, -150, T, CLEAR), [0.0] * N]
    dig = {"P:51:Pickup:general": step(N, T + 4, CLEAR + 10), "P:51:Operate:general": step(N, T + 40, CLEAR + 10),
           "Q0:Circuit break.:Trip/open cmd.": step(N, T + 41, CLEAR + 20),
           "Q0:Circuit break.:Position:closed": step(N, 0, CLEAR - 2)}
    s = fs.summarize(rec_with(tmp_path, fault, dig))
    assert s.pickup.t_ms == pytest.approx(2) and s.operate.t_ms == pytest.approx(20)
    assert s.trip_command.t_ms == pytest.approx(20.5) and s.breaker_open.t_ms == pytest.approx(59)
    assert s.functions_operated == ["P:51"] and "P:51" in s.functions_picked_up


def test_operate_without_fault_is_flagged(tmp_path):
    dig = {"Diff:87T 1:I-DIFF:Operate:phs A": step(N, T + 1)}
    s = fs.summarize(rec_with(tmp_path, [[0.0] * N] * 3, dig))
    assert s.inception_ms is None
    assert any("operated at +0.5 ms with no fault" in x for x in s.notes)


def test_dead_ct_noise_is_not_a_fault(tmp_path):
    noise = [[3 * math.sin(k * 1.7 + i) for k in range(N)] for i in range(3)]  # 3 A on a 600 A CT
    an = {f"CT X:I {p}": ("A", v) for p, v in zip("ABC", noise)}
    s = fs.summarize(comtrade.load(write(tmp_path / "n.cfg", an, {})))
    assert s.inception_ms is None


def test_harmonics():
    v = sine(400, 100, 0, harmonics=[(2, 0.2), (5, 0.05)])
    assert fs.harmonic_window(2000, 60) == 100 and fs.harmonic_window(2000, 50) == 40
    assert fs.harmonic_window(1000, 60) == 50 and fs.harmonic_window(4000, 50) == 80
    h1, h2, h5 = (fs.harmonic_series(v, 2000, 60, h)[300] for h in (1, 2, 5))
    assert abs(h1) == pytest.approx(100, rel=0.03)
    assert abs(h2) / abs(h1) == pytest.approx(0.2, abs=0.002)
    assert abs(h5) / abs(h1) == pytest.approx(0.05, abs=0.002)
    sp = fs.spectrum(v, 300, 2000, 60, 7)
    assert len(sp) == 8 and sp[1] == pytest.approx(abs(h1)) and sp[2] / sp[1] == pytest.approx(0.2, abs=0.002)
    assert sp[0] < 0.5 and sp[3] / sp[1] < 0.002


def test_harmonic_ratio_and_settings_lookup():
    from pathlib import Path

    from siprotec_toolkit.formats import teax

    v = sine(400, 100, 0, harmonics=[(2, 0.3)])
    r = fs.harmonic_ratio_series(v, 2000, 60, 2, floor=10)
    assert r[50] is None and r[300] == pytest.approx(0.3, abs=0.003)
    assert all(x is None for x in fs.harmonic_ratio_series([0.0] * 400, 2000, 60, 2, floor=10))
    doc = teax.load(Path(__file__).parent / "fixtures" / "teax" / "xfmr.teax")
    rows = fs.settings_for_functions(doc, ["HV side:51-B 1:Group indicat.", "HV side:51-B 1:Def T-1"])
    assert [(r["name"], r["values"]["1"]) for r in rows] == [("Threshold", "250"), ("Operate delay", "0.5")]


def test_diff87t_from_teax_helpers():
    from pathlib import Path

    from siprotec_toolkit.core import diff87t as d
    from siprotec_toolkit.formats import teax

    doc = teax.load(Path(__file__).parent / "fixtures" / "teax" / "xfmr.teax")
    assert d.transformer_sides(doc) == ["HV side", "LV side"]
    lv = d.side_from_teax(doc, "LV side", "CT L")
    assert lv.rated_current == pytest.approx(10e6 / (math.sqrt(3) * 13800)) and lv.vector_group == 1 and lv.eliminate_i0
    char = d.characteristic_from_teax(doc)
    curve = d.characteristic_curve(char, 4.0)
    assert curve[0] == (0.0, 0.3) and (2.5, pytest.approx(0.3 + 0.3 * (2.5 - 0.67))) in curve
