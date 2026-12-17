"""Turn a reviewer's verdicts (review.json from the web UI) into corrections and rules.

* apply(guide_dir): fixes the guide in place, keeping screenshots. A wrong
  reference is replaced by the reviewer's; a wrong step keeps its content and
  carries the reviewer's note until the step itself is corrected.
* rules: every corrected reference is remembered in data/manual_overrides.json,
  keyed by device type and step action, so the next derive uses it directly.
"""

from __future__ import annotations

import json
from pathlib import Path

from siprotec_toolkit.capture import steplog

DEFAULT_OVERRIDES = Path("data") / "manual_overrides.json"


def load_overrides(path: str | Path = DEFAULT_OVERRIDES) -> dict[str, list[dict]]:
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def override_key(device: str, action: str) -> str:
    return f"{device}|{action}"


def apply(guide_dir: str | Path, overrides: str | Path = DEFAULT_OVERRIDES) -> dict:
    d = Path(guide_dir)
    log = steplog.load(d / "steplog.json")
    review_file = d / "review.json"
    review = json.loads(review_file.read_text(encoding="utf-8")) if review_file.exists() else {}
    rules = load_overrides(overrides)
    device = log["session"].get("device", "")
    fixed_refs, open_steps = [], []
    for key, v in review.items():
        st = log["steps"][int(key) - 1]
        if st["action"] != v.get("action"):
            continue  # the guide was rebuilt since this verdict; don't apply it to another step
        if v["verdict"] == "wrong_ref" and v.get("correct_ref", {}).get("doc"):
            ref = dict(v["correct_ref"])
            st["manual_refs"] = [ref]
            rules[override_key(device, st["action"])] = [ref]
            fixed_refs.append(st["n"])
        elif v["verdict"] == "wrong_step":
            open_steps.append({"n": st["n"], "action": st["action"], "comment": v.get("comment", "")})
    steplog.save(log, d / "steplog.json")
    Path(overrides).parent.mkdir(parents=True, exist_ok=True)
    Path(overrides).write_text(json.dumps(rules, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"refs_fixed": fixed_refs, "steps_to_fix": open_steps}
