import json
from pathlib import Path

import pytest

from siprotec_toolkit.capture import steplog
from siprotec_toolkit.capture.steplog import StepLogError

FIXTURE = Path(__file__).parent / "fixtures" / "example_steplog.json"


def test_example_fixture_is_valid():
    log = steplog.load(FIXTURE)
    assert [s["n"] for s in log["steps"]] == [1, 2]


def test_round_trip(tmp_path):
    log = steplog.load(FIXTURE)
    out = tmp_path / "log.json"
    steplog.save(log, out)
    assert json.loads(out.read_text(encoding="utf-8")) == log


def test_add_step_numbers_in_order():
    log = steplog.new_session("s1", "Session")
    steplog.add_step(log, "Stage A", "First")
    step = steplog.add_step(log, "Stage A", "Second", ui_path="Menu > Item")
    assert step["n"] == 2


def test_add_step_rejects_bad_field_and_rolls_back():
    log = steplog.new_session("s1", "Session")
    with pytest.raises(StepLogError):
        steplog.add_step(log, "Stage", "Act", screens={"middle": "x.png"})
    assert log["steps"] == []


def test_steps_must_be_sequential():
    log = steplog.load(FIXTURE)
    log["steps"][1]["n"] = 5
    with pytest.raises(StepLogError, match="numbered"):
        steplog.validate(log)


def test_unknown_tool_rejected():
    with pytest.raises(StepLogError):
        steplog.new_session("s1", "Session", tool="Some Other Tool")


def test_derived_steps_need_verified_changes():
    log = steplog.new_session("s1", "Rebuilt from finished project", origin="derived")
    with pytest.raises(StepLogError, match="derived"):
        steplog.add_step(log, "Stage", "Act")
    steplog.add_step(log, "Stage", "Act", verified_changes=[{"param": "P", "from": 1, "to": 2}])
