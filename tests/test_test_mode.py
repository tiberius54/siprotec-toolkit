import pytest

from siprotec_toolkit.core import time_error as te
from siprotec_toolkit.core.test_mode import BEHAVIOUR, pick_source, receive, sv_used
from siprotec_toolkit.knowledge import pack


def test_behaviour_matches_the_sourced_table():
    rows = {r[0]: r for r in pack.get("test.mod_beh_table").table[1:]}
    assert set(rows) == set(BEHAVIOUR)
    for beh, (runs, outputs, plain, flagged, sends) in BEHAVIOUR.items():
        _, r_runs, r_out, _, r_plain, r_flag, r_sends = rows[beh]
        assert (r_runs == "yes", r_out == "yes", r_plain, r_flag, r_sends) == (runs, outputs, plain, flagged, sends)


def test_simulated_copy_needs_the_switch():
    assert pick_source(False, True, True) == "real"
    assert pick_source(True, True, True) == "simulated"
    assert pick_source(True, True, False) == "real"
    assert pick_source(False, False, True) is None


def test_simulated_trip_without_test_mode_operates_the_contact():
    r = receive("on", True, False, False)
    assert (r.source, r.data, r.contact) == ("simulated", "valid", True)


@pytest.mark.parametrize("beh,acts,contact", [
    ("on", False, False), ("on-blocked", False, False), ("test", True, True), ("test/blocked", True, False), ("off", False, False)])
def test_simulated_trip_with_test_flag(beh, acts, contact):
    r = receive(beh, True, False, True)
    assert (r.acts, r.contact) == (acts, contact)


def test_nothing_received():
    r = receive("on", False, None, True)
    assert r.source is None and not r.acts and not r.contact


def test_sv_needs_the_same_test_state():
    assert sv_used("on", "on") and sv_used("test/blocked", "test")
    assert not sv_used("on", "test") and not sv_used("test", "on") and not sv_used("off", "off")


def test_time_error():
    assert te.angle_deg(1e-3, 60) == pytest.approx(21.6)
    assert te.false_diff_share(1e-3, 60) == pytest.approx(0.3748, abs=1e-4)
    assert te.angle_deg(4e-6, 60) == pytest.approx(0.0864)
    assert te.false_diff_share(-1e-3, 60) == te.false_diff_share(1e-3, 60)
