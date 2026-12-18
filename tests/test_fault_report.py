"""Fault report: self-contained HTML built from core results."""

from pathlib import Path

from siprotec_toolkit.core import diff87t as d87
from siprotec_toolkit.formats import comtrade, teax
from siprotec_toolkit.generators.fault_report import ReportOptions, build

from recgen import add, sine, step, write

N, T, CLEAR = 800, 200, 320


def _rec(tmp_path):
    load = [sine(N, 100, d) for d in (0, -120, 120)]
    fault = [[0.0] * N, sine(N, 2000, -150, T, CLEAR), [0.0] * N]
    an = {f"CT H:I {p}": ("A", add(l, f)) for p, l, f in zip("ABC", load, fault)}
    an.update({f"CT L:I {p}": ("A", sine(N, 100 * 69 / 13.8, d + 180 + 30)) for p, d in zip("ABC", (0, -120, 120))})
    dig = {"HV side:51-B 1:Def T-1:Pickup:general": step(N, T + 10, CLEAR + 4),
           "HV side:51-B 1:Def T-1:Operate:general": step(N, T + 60, CLEAR + 4)}
    p = write(tmp_path / "r.cfg", an, dig)
    p.write_text(p.read_text().replace("LAB,DEV1", "Northfield Sub,RELAY-77"))
    return comtrade.load(p)


def test_report_sections_and_self_contained(tmp_path):
    h = build(_rec(tmp_path), ReportOptions(title="Test report", analyst_notes="Checked <by> me"))
    assert h.startswith("<!DOCTYPE html>") and "<script" not in h and "http://" not in h and "https://" not in h
    for part in ("BG fault seen on CT H", "Timing (from trigger)", "Waveforms", "Binary signals", "Phasors at",
                 "Sequence of events", "Record health", "HV side:51-B 1:Def T-1"):
        assert part in h, part
    assert "Checked &lt;by&gt; me" in h  # notes are escaped
    assert h.count("<svg") >= 2 + 1 + 2  # two current strips, binaries, two phasor diagrams


def test_scrub_hides_names_everywhere(tmp_path):
    rec = _rec(tmp_path)
    h = build(rec, ReportOptions(scrub=["Northfield Sub", "RELAY-77"], source="RELAY-77_fault.cfg"))
    assert "northfield" not in h.lower() and "relay-77" not in h.lower()
    assert "Station / Device" in h


def test_settings_and_87t(tmp_path):
    rec = _rec(tmp_path)
    doc = teax.load(Path(__file__).parent / "fixtures" / "teax" / "xfmr.teax")
    sides, char = d87.from_teax(doc, {"HV side": "CT H", "LV side": "CT L"})
    h = build(rec, ReportOptions(teax_doc=doc, d87=(sides, char)))
    assert "Settings of the recorded functions" in h and "Threshold" in h and "250" in h
    assert "Transformer differential, recomputed" in h and "Idiff / operate level" in h


def test_window_and_phasor_instant(tmp_path):
    h = build(_rec(tmp_path), ReportOptions(from_ms=-10, to_ms=80, at_ms=40))
    assert "Waveforms (-10 to 80 ms)" in h and "Phasors at +40.0 ms" in h
