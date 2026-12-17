import shutil
from pathlib import Path

from siprotec_toolkit.capture import steplog
from siprotec_toolkit.capture.recorder import Recorder
from siprotec_toolkit.generators import guide

FIX = Path(__file__).parent / "fixtures" / "teax"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def fake_shot(path: Path) -> None:
    path.write_bytes(PNG)


def test_session_with_teax_diff_and_guide(tmp_path):
    export = tmp_path / "export.teax"
    shutil.copy(FIX / "before.teax", export)
    rec = Recorder(tmp_path / "sessions", "s1", "Change slope", device="7SX85",
                   watch_teax=export, screenshot=fake_shot)
    s1 = rec.capture("Open", "Open the project copy", ui_path="Project > Open")
    assert "verified_changes" not in s1 and (rec.dir / s1["screens"]["after"]).exists()

    shutil.copy(FIX / "after.teax", export)
    import os, time
    os.utime(export, (time.time() + 5, time.time() + 5))
    s2 = rec.capture("87T", "Set slope 1", why="Placeholder")
    params = {c["param"] for c in s2["verified_changes"]}
    assert any("Slope 1" in p for p in params) and any("Threshold" in p for p in params)

    log = steplog.load(rec.log_path)
    assert [s["n"] for s in log["steps"]] == [1, 2]

    out = guide.write(rec.dir)
    text = out.read_text(encoding="utf-8")
    assert "Set slope 1" in text and "data:image/png;base64," in text
    md = (rec.dir / "guide.md").read_text(encoding="utf-8")
    assert "## 2. 87T" in md and "| Setting | From | To |" in md


def test_resume_and_undo(tmp_path):
    rec = Recorder(tmp_path, "s2", "T", screenshot=fake_shot)
    rec.capture("A", "one")
    rec2 = Recorder(tmp_path, "s2", "T", screenshot=fake_shot)
    rec2.capture("A", "two")
    assert rec2.undo()["action"] == "two"
    assert len(steplog.load(rec2.log_path)["steps"]) == 1


def test_mcp_server_lists_tools():
    import asyncio
    from siprotec_toolkit.mcp_server.server import server
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"analyze_record", "diff_teax", "edit_teax_copy", "check_scl", "capture_step", "build_guide", "derive_guide", "search_manuals", "check_supervision"} <= names
