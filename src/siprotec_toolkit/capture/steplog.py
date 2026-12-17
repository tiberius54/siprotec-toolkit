"""Load, validate and save step logs.

A step log is the contract between capture (a person or an AI working in
DIGSI) and the generators (guides, labs, slides, quizzes). The JSON schema
next to this file is the source of truth; this module adds checks the
schema cannot express.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

import jsonschema

SCHEMA_VERSION = 1


class StepLogError(ValueError):
    """A step log failed validation."""


def schema() -> dict[str, Any]:
    text = resources.files(__package__).joinpath("steplog.schema.json").read_text(encoding="utf-8")
    return json.loads(text)


def validate(log: dict[str, Any]) -> None:
    """Raise StepLogError if the log breaks the schema or the extra rules."""
    validator = jsonschema.Draft202012Validator(schema())
    errors = sorted(validator.iter_errors(log), key=lambda e: list(e.absolute_path))
    if errors:
        e = errors[0]
        where = "/".join(str(p) for p in e.absolute_path) or "(root)"
        raise StepLogError(f"{where}: {e.message}")

    numbers = [s["n"] for s in log["steps"]]
    if numbers != list(range(1, len(numbers) + 1)):
        raise StepLogError(f"steps must be numbered 1..N in order, got {numbers}")

    if log["session"]["origin"] == "derived":
        for s in log["steps"]:
            if not s.get("verified_changes"):
                raise StepLogError(
                    f"step {s['n']}: a derived step must name the settings it changes"
                )


def load(path: str | Path) -> dict[str, Any]:
    log = json.loads(Path(path).read_text(encoding="utf-8"))
    validate(log)
    return log


def save(log: dict[str, Any], path: str | Path) -> None:
    validate(log)
    Path(path).write_text(json.dumps(log, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def new_session(
    session_id: str,
    title: str,
    *,
    tool: str = "DIGSI 5",
    driver: str = "human",
    origin: str = "captured",
    **extra: Any,
) -> dict[str, Any]:
    log = {
        "schema_version": SCHEMA_VERSION,
        "session": {"id": session_id, "title": title, "tool": tool, "driver": driver, "origin": origin, **extra},
        "steps": [],
    }
    validate(log)
    return log


def add_step(log: dict[str, Any], stage: str, action: str, **fields: Any) -> dict[str, Any]:
    step = {"n": len(log["steps"]) + 1, "stage": stage, "action": action, **fields}
    log["steps"].append(step)
    try:
        validate(log)
    except StepLogError:
        log["steps"].pop()
        raise
    return step
