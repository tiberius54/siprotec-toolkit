from pathlib import Path

from siprotec_toolkit.core import settings_diff as sd
from siprotec_toolkit.formats import teax

FIX = Path(__file__).parent / "fixtures" / "teax"


def test_load_paths_and_values():
    d = teax.load(FIX / "before.teax")
    assert d.project == "LabProject" and d.app_config_version == "V10.00.01"
    s = d.by_key()["901.1.100"]
    assert s.path == "Transformer diff. > 87T diff. prot. 1 > I-DIFF"
    assert s.display(1) == "0.3" and s.values[2] == "0.3"


def test_diff_reports_change_and_addition():
    changes = sd.diff(teax.load(FIX / "before.teax"), teax.load(FIX / "after.teax"))
    got = {(c.kind, c.name, c.group, c.before, c.after) for c in changes}
    assert got == {
        ("changed", "Slope 1", 1, "0.3", "0.25"),
        ("added", "Threshold", None, "", "0.2 I/IrObj"),
    }


def test_diff_of_identical_exports_is_empty():
    d = teax.load(FIX / "before.teax")
    assert sd.diff(d, d) == []


def test_as_steps_valid_for_steplog():
    from siprotec_toolkit.capture import steplog
    changes = sd.diff(teax.load(FIX / "before.teax"), teax.load(FIX / "after.teax"))
    log = steplog.new_session("t", "t", origin="derived")
    steplog.add_step(log, "87T", "Apply changes", verified_changes=sd.as_steps(changes))
