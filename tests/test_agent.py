"""The any-AI layer: registry, safety tiers, audit log, MCP parity, skills and setup-ai."""

import asyncio
import json
import sys
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from recgen import sine, step, write  # noqa: E402

from siprotec_toolkit.agent import registry, setup_ai, skills  # noqa: E402
from siprotec_toolkit.agent import tools as T  # noqa: E402
from siprotec_toolkit.mcp_server.server import build  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _audit(tmp_path, monkeypatch):
    monkeypatch.setenv("SIPROTEC_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("SIPROTEC_AI_CLIENT", "pytest")


def fault_record(tmp_path: Path, name: str = "f.cfg", amps: float = 2000.0) -> Path:
    n, at = 600, 260  # trigger at sample 200 (0.1 s), fault from 260
    pre = [sine(n, 100, d) for d in (0, -120, 120)]
    a = [x if k < at else y for k, (x, y) in enumerate(zip(pre[0], sine(n, amps, -80)))]
    return write(tmp_path / name, {"CT 1:I A": ("A", a), "CT 1:I B": ("A", pre[1]), "CT 1:I C": ("A", pre[2])},
                 {"Trip": step(n, 300)})


# ---- registry and safety ---------------------------------------------------------

def test_every_tool_has_a_tier_and_a_description():
    assert len(registry.REGISTRY) >= 25
    for t in registry.REGISTRY.values():
        assert t.tier in registry.TIERS
        assert t.summary, t.name


def test_no_tool_can_write_to_a_relay_or_import():
    names = " ".join(registry.REGISTRY)
    for word in ("upload", "load_to", "import", "firmware", "write_relay", "operate", "set_value"):
        assert word not in names
    live = [t.name for t in registry.REGISTRY.values() if t.tier == "live-read"]
    assert live == ["mms_survey"]


def test_live_read_only_when_allowed():
    names = lambda s: {t.name for t in asyncio.run(s.list_tools())}  # noqa: E731
    assert "mms_survey" not in names(build())
    assert "mms_survey" in names(build(allow_live_read=True))


def test_live_read_needs_confirmation():
    with pytest.raises(ValueError, match="confirm_read_only"):
        T.mms_survey("192.0.2.1", confirm_read_only=False)


def test_mcp_tools_match_registry_with_annotations():
    listed = {t.name: t for t in asyncio.run(build().list_tools())}
    assert set(listed) == {t.name for t in registry.tools()}
    assert listed["diff_teax"].annotations.read_only_hint is True
    assert listed["edit_teax_copy"].annotations.read_only_hint is False
    assert listed["edit_teax_copy"].annotations.destructive_hint is False


def test_every_web_route_has_a_tool_or_a_reason():
    from siprotec_toolkit.ui.web import ROUTES

    assert set(T.WEB_ROUTE_TOOLS) == set(ROUTES)
    for route, name in T.WEB_ROUTE_TOOLS.items():
        assert name is None or name in registry.REGISTRY, route


def test_write_tools_never_overwrite(tmp_path):
    cfg = fault_record(tmp_path)
    out = tmp_path / "report.html"
    out.write_text("keep me")
    with pytest.raises(ValueError, match="exists"):
        T.fault_report(str(cfg), str(out))
    assert out.read_text() == "keep me"
    src = FIX / "teax" / "before.teax"
    with pytest.raises(ValueError, match="exists"):
        T.edit_teax_copy(str(src), str(src), {})


def test_audit_log_records_calls_and_errors(tmp_path):
    t = registry.REGISTRY["toolkit_status"]
    registry.audited(t)()
    bad = registry.REGISTRY["analyze_record"]
    with pytest.raises(ValueError):
        registry.audited(bad)(record="nope.txt")
    lines = [json.loads(x) for f in (tmp_path / "audit").glob("*.jsonl") for x in f.read_text().splitlines()]
    assert [x["tool"] for x in lines] == ["toolkit_status", "analyze_record"]
    assert lines[0]["ok"] and lines[0]["client"] == "pytest" and len(lines[0]["result_sha256"]) == 64
    assert not lines[1]["ok"] and "ValueError" in lines[1]["error"]


def test_call_through_mcp_is_audited(tmp_path):
    res = asyncio.run(build().call_tool("toolkit_status", {}))
    assert res  # some content came back
    assert list((tmp_path / "audit").glob("*.jsonl"))


# ---- tools on files ---------------------------------------------------------------

def test_record_tools(tmp_path):
    cfg = str(fault_record(tmp_path))
    s = T.fault_summary(cfg)
    assert s["fault_type"] and "fault" in s["sentence"].lower()
    a = T.analyze_record(cfg)
    assert a["rate_hz"] == 2000 and a["phasors"]
    h = T.harmonics(cfg, "CT 1:I A")
    assert h["pct_of_fundamental"][1] == pytest.approx(100)
    with pytest.raises(ValueError, match="no channel"):
        T.harmonics(cfg, "nope")
    c = T.calc_channel(cfg, "[CT 1:I A] + [CT 1:I B] + [CT 1:I C]")
    assert c["max_rms"] > 1000  # the fault makes residual current
    json.dumps([s, a, h, c])  # JSON-safe


def test_compare_history_report_export(tmp_path):
    a = str(fault_record(tmp_path, "a.cfg", 2000))
    b = str(fault_record(tmp_path, "b.cfg", 3000))
    cmp_ = T.compare_records(a, b)
    row = next(r for r in cmp_["channels"] if r["channel"] == "CT 1:I A")
    assert row["b_max"] > row["a_max"] > 1000
    hist = T.record_history([a, b])
    assert len(hist["rows"]) == 2 and not hist["errors"]
    rep = T.fault_report(a, str(tmp_path / "r.html"), hide_names=["LAB"])
    assert Path(rep["written"]).read_text(encoding="utf-8").startswith("<!")
    csv = T.export_record_window(a, str(tmp_path / "w.csv"), from_ms=-10, to_ms=50)
    assert Path(csv["written"][0]).read_text().count("\n") > 10
    pair = T.export_record_window(a, str(tmp_path / "w.cfg"))
    assert [Path(p).suffix for p in pair["written"]] == [".cfg", ".dat"]


def test_record_name_forms():
    with pytest.raises(ValueError, match="cfg"):
        T.load_record("x.txt")


def test_settings_and_station_tools(tmp_path):
    before, after = FIX / "teax" / "before.teax", FIX / "teax" / "after.teax"
    assert T.diff_teax(str(before), str(after))
    hit = T.find_settings(str(before), "a", limit=3)
    assert len(hit) <= 3
    scd = FIX / "scl" / "station.scd"
    assert T.check_scl(str(scd))["ieds"]
    assert isinstance(T.station_diff(str(scd), str(scd)), list)
    st = T.toolkit_status()
    assert "mms_survey" in st["tools_by_tier"]["live-read"] and st["client"] == "pytest"


# ---- skills and prompts --------------------------------------------------------------

def test_skills_have_front_matter_and_are_prompts():
    sk = skills.load()
    assert len(sk) == 4
    for s in sk:
        assert s.name == s.folder.name and s.description and not s.body.startswith("---")
        for name in __import__("re").findall(r"`([a-z_0-9]+)`", s.body):
            if "_" in name and name not in ("hide_names", "max_margin", "baseline_teax", "ui_path",
                                            "station_files", "confirm_read_only", "allow_live_read"):
                assert name in registry.REGISTRY, f"{s.name} names unknown tool {name}"
    prompts = {p.name for p in asyncio.run(build().list_prompts())}
    assert prompts == {s.name for s in sk}


# ---- setup-ai ---------------------------------------------------------------------------

def test_setup_json_client_keeps_other_servers(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_ai, "CLIENTS", {**setup_ai.CLIENTS, "t": setup_ai.Client(
        "t", "Test", str(tmp_path / "cfg.json"), "json-mcpServers", str(tmp_path / "skills"))})
    (tmp_path / "cfg.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
    preview = setup_ai.setup("t")
    assert "would write" in preview and json.loads((tmp_path / "cfg.json").read_text())["mcpServers"].keys() == {"other"}
    setup_ai.setup("t", write=True)
    data = json.loads((tmp_path / "cfg.json").read_text())
    assert set(data["mcpServers"]) == {"other", "siprotec-toolkit"} and data["theme"] == "dark"
    entry = data["mcpServers"]["siprotec-toolkit"]
    assert entry["args"][:2] == ["-m", "siprotec_toolkit.mcp_server"] and entry["env"]["SIPROTEC_AI_CLIENT"] == "t"
    assert len(list(tmp_path.glob("cfg.json.bak-*"))) == 1
    assert len(list((tmp_path / "skills").glob("*/SKILL.md"))) == 4


def test_setup_vscode_and_codex_formats(tmp_path):
    vs = setup_ai.render(setup_ai.CLIENTS["vscode"], "", setup_ai.server_entry("vscode"))
    assert json.loads(vs)["servers"]["siprotec-toolkit"]["type"] == "stdio"
    old = '[model]\nname = "x"\n\n[mcp_servers.siprotec-toolkit]\ncommand = "old"\n\n[mcp_servers.other]\ncommand = "y"\n'
    new = setup_ai.render(setup_ai.CLIENTS["codex"], old, setup_ai.server_entry("codex", allow_live_read=True))
    doc = tomllib.loads(new)
    assert doc["model"]["name"] == "x" and doc["mcp_servers"]["other"]["command"] == "y"
    t = doc["mcp_servers"]["siprotec-toolkit"]
    assert t["command"] == sys.executable and "--allow-live-read" in t["args"]
    assert t["env"]["SIPROTEC_AI_CLIENT"] == "codex"


def test_cli_entry(capsys):
    from siprotec_toolkit.__main__ import main

    assert main(["setup-ai", "--list"]) == 0
    assert "codex" in capsys.readouterr().out
