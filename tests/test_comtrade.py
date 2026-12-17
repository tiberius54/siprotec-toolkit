import math
from pathlib import Path

import pytest

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.formats import comtrade

CFG = Path(__file__).parent / "fixtures" / "comtrade" / "synthetic.cfg"


@pytest.fixture(scope="module")
def rec():
    return comtrade.load(CFG)


def test_reads_header_and_shape(rec):
    assert rec.station == "LAB" and rec.rev_year == 2013
    assert len(rec.analogs) == 4 and len(rec.digitals) == 2
    assert rec.n_samples == 400
    assert rec.header["Fault number"] == "00000001"
    assert rec.pretrigger_s == pytest.approx(0.1)


def test_inf_and_nan_scaling_are_kept_not_raised(rec):
    ch = rec.analog("I diff.")
    assert math.isinf(ch.a) and math.isnan(ch.b)
    assert all(math.isnan(v) for v in ch.values())


def test_scaled_values(rec):
    peak = max(rec.analog("CT X:I A").values()[:200])
    assert peak == pytest.approx(100 * math.sqrt(2), rel=0.01)


def test_health_flags_broken_channels_only(rec):
    findings = rh.check_record(rec)
    by_channel = {}
    for f in findings:
        by_channel.setdefault(f.channel, set()).add(f.rule)
    assert "CT X:I A" not in by_channel
    assert {"non_finite_scaling", "code_out_of_range"} <= by_channel["Diff:I diff.:phs A"]
    assert {"pinned_to_rail", "implausible_full_scale"} <= by_channel["Diff:I restr.:phs A"]


def test_phasor_magnitude_with_non_integer_cycle(rec):
    s = fa.phasor_summary(rec, ["CT X:I A"])[0]
    assert s.pre_fault == pytest.approx(100, rel=0.02)
    assert s.peak == pytest.approx(200, rel=0.02)


def test_sequence_of_events(rec):
    ev = fa.sequence_of_events(rec)
    assert [(e.channel, e.state) for e in ev] == [("Prot:Pickup", 1), ("CB:Trip", 1)]
    assert ev[0].t_ms == pytest.approx(0, abs=0.6)
    assert ev[1].t_ms == pytest.approx(10, abs=0.6)
