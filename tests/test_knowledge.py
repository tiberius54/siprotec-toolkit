"""Knowledge pack and known-issue parser. The PMS-like text below is invented, not taken from the document."""

import json

import pytest

from siprotec_toolkit.knowledge import known_issues as ki
from siprotec_toolkit.knowledge import pack

PMS = """\
4.1 Functional limitations in transformer protection
 ID: 900001                                                    Area: transformer protection
 Example differential stage may pick up on a single spike of the meas-
 ured current
 Affected devices         7UT, 7UM
 Affected component       Firmware (FW)
 Affected releases        all before V08.90, V09.20 - V09.6x
 Prerequisite             Fast stage switched on and CT factor above 5.
 Functional limitations   The fast stage may operate on a one-sample disturb-
                          ance.
 Remedy                   Firmware update to V09.70 or V08.90.

December 1, 2026                       Restricted                          12
\f                                Product Information for SIPROTEC 5 devices

 ID: 900002                                                    Area: - other
 Example display issue with no listed releases
 Affected devices         All devices except 7KE85
 Affected component       Firmware (FW)
 Remedy                   Firmware update to V09.50 or V08.87

 ID: 900001                                                    Area: transformer protection
 Duplicate copy in a later chapter
 Affected devices         7SS85
 Remedy                   with V01.00
"""


def test_parse_blocks_pages_and_hyphens():
    issues = {i.id: i for i in ki.parse_text(PMS)}
    assert set(issues) == {"900001", "900002"}
    a = issues["900001"]
    assert a.title.endswith("of the measured current")
    assert a.devices == "7UT, 7UM" and a.releases.startswith("all before V08.90")
    assert "disturbance." in a.limitation
    assert a.fixed_in == ["V09.70", "V08.90"] and a.page == 1
    b = issues["900002"]
    assert b.area == "other" and b.page == 2 and b.releases == ""


@pytest.mark.parametrize("expr,ver,want", [
    ("all before V08.90, V09.20 - V09.6x", (9, 30), True),
    ("all before V08.90, V09.20 - V09.6x", (9, 70), False),
    ("all before V08.90, V09.20 - V09.6x", (8, 80), True),
    ("V09.60 - V09.63, V09.70", (9, 70), True),
    ("V09.60 - V09.63, V09.70", (9, 64), False),
    ("all until V09.4x", (9, 49), True),
    ("all until V09.4x", (9, 50), False),
    ("V09.90 - V10.x", (10, 3), True),
    ("9.20-9.40", (9, 30), True),
    ("all", (11, 0), True),
    ("all incl. V09.70", (9, 70), True),
    ("whenever the moon is full", (9, 30), None),
])
def test_release_expressions(expr, ver, want):
    assert ki.release_matches(expr, ver) is want


@pytest.mark.parametrize("devices,dt,want", [
    ("7UT, 7UM", "7UT85", True),
    ("7SA8, 7SL8", "7UT85", False),
    ("7SA86 / 87, 7SL86 / 87", "7SA87", True),
    ("All devices except 7KE85", "7KE85", False),
    ("All devices except 7KE85", "7UT85", True),
    ("7UT8x, 7UM85", "7UT86", True),
    ("Busbar differential protection", "7UT85", None),
])
def test_device_lists(devices, dt, want):
    assert ki.device_matches(devices, dt) is want


def test_fixed_versions_when_no_releases():
    fixes = ["V09.50", "V08.87"]
    assert ki.fixed_matches(fixes, (9, 30)) is True
    assert ki.fixed_matches(fixes, (8, 87)) is False  # fixed in its own line
    assert ki.fixed_matches(fixes, (9, 50)) is False
    assert ki.fixed_matches(fixes, (11, 0)) is False


def test_match_and_words(tmp_path):
    table = tmp_path / "known_issues.json"
    src = tmp_path / "pms.txt"
    src.write_text(PMS, encoding="utf-8")
    ki.build([src], table)
    assert json.loads(table.read_text())["restricted"] is True
    issues = ki.load(table)
    ids = [h.issue.id for h in ki.match("7UT85", "V09.30.01", issues)]
    assert ids == ["900002", "900001"] or set(ids) == {"900001", "900002"}
    assert [h.issue.id for h in ki.match("7UT85", "V09.70", issues)] == []
    assert [h.issue.id for h in ki.match("7UT85", "V09.30", issues, "fast stage")] == ["900001"]
    assert [h.issue.id for h in ki.match("7KE85", "V09.30", issues)] == []
    with pytest.raises(ValueError):
        ki.match("7UT85", "unknown", issues)


def test_pack_share_filter(tmp_path, monkeypatch):
    full, shared = pack.load(share=False), pack.load(share=True)
    assert any(e.restricted for e in full)
    assert shared and not any(e.restricted for e in shared)
    assert {e.id for e in shared} < {e.id for e in full}
    for e in full:
        assert e.source.doc and e.text and e.kind in pack.KINDS
    monkeypatch.setenv("SIPROTEC_SHARE_BUILD", "1")
    assert not any(e.restricted for e in pack.load())
    assert pack.find("clients") == []  # MMS client limit is internal
    out = tmp_path / "share.json"
    n = pack.export(out)
    assert n == len(shared) and not any(e["restricted"] for e in json.loads(out.read_text())["entries"])


def test_pack_find_and_cite():
    e = pack.find("DiagErr")[0]
    assert e.id == "goose.diagerr" and e.table[0] == ["Code", "Meaning"] and len(e.table) == 9
    assert "p. 31" in e.cite()
    assert all(x.topic == "testing" for x in pack.find(topic="testing"))


def test_share_check(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "public.json").write_text("{}")
    assert pack.share_check(tmp_path) == []
    (tmp_path / "src" / pack.CLEARED).write_text("{}")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "x.teax").write_text("")
    problems = pack.share_check(tmp_path)
    assert len(problems) == 2 and any("data" in p for p in problems)


def test_web_routes(tmp_path, monkeypatch):
    from siprotec_toolkit.ui import web

    src = tmp_path / "pms.txt"
    src.write_text(PMS, encoding="utf-8")
    ki.build([src], tmp_path / "ki.json")
    monkeypatch.setenv("SIPROTEC_KNOWN_ISSUES", str(tmp_path / "ki.json"))
    monkeypatch.setenv("SIPROTEC_MANUALS_DB", str(tmp_path / "none.db"))
    ws = web.Workspace()
    try:
        r = web.api_knowledge_rules(ws, {"query": "test"})
        assert r["entries"] and "testing" in r["topics"]
        j = web.api_knowledge_issues(ws, {"device_type": "7UT85", "version": "V09.30.01"})
        assert j["table"] and j["affected"] == 2 and j["issues"][0]["why"]
        json.dumps(j)
        with pytest.raises(ValueError):
            web.api_knowledge_issues(ws, {})
        assert web.api_knowledge_search(ws, {"query": "test"}) == {"indexed": [], "hits": []}
    finally:
        ws.close()


def test_find_pms(tmp_path):
    res = tmp_path / "Resources"
    (tmp_path / "repo").mkdir()
    res.mkdir()
    (res / "PMS_SIPROTEC5_Devices_EN_2.pdf").write_bytes(b"")
    assert ki.find_pms(tmp_path / "repo") == []
    (res / "PMS_SIPROTEC5_Devices_EN.pdf").write_bytes(b"")
    assert ki.find_pms(tmp_path / "repo") == [res / "PMS_SIPROTEC5_Devices_EN.pdf"]


def test_inbox_entries_and_share_filter():
    allx = {e.id: e for e in pack.load(share=False)}
    shared = {e.id for e in pack.load(share=True)}
    for i in ("pb.capabilities_v11", "pb.in_direction", "tsync.seamless_bmca", "tools.retrieve_layout"):
        assert i in allx and i in shared and not allx[i].restricted
    for i in ("net.cos_classes", "fat.wronglan", "bbp.maintenance_functions", "net.insights_conservative"):
        assert allx[i].restricted and i not in shared
    assert "9 " in allx["sv.stream_load_9_2le"].text or "9 streams" in allx["sv.stream_load_9_2le"].text
    topics = {e.topic for e in allx.values()}
    assert "time_sync" not in topics and "tools" in topics


def test_sv_load_tool_and_route():
    from siprotec_toolkit.agent import tools
    from siprotec_toolkit.ui import web

    r = tools.sv_load(["F4800S2I12U3:SMV_MU1_Stream1", "F4800S2I8U3:SMV_MU4_Stream1"], goose_bytes=208, goose_min_ms=1)
    assert r["total_mbps"] == pytest.approx(13.632) and r["within_limit"] and r["goose_peak_mbps"] == pytest.approx(1.856)
    assert tools.sv_load()["table"][2]["streams_60"] == 9
    ws = web.Workspace()
    try:
        j = web.api_knowledge_svload(ws, {"streams": "F4800S1I8U4, F4800S1I8U4", "link_mbps": "10"})
        assert not j["within_limit"]
        json.dumps(j)
    finally:
        ws.close()


def test_inbox_2026_12_28_entries():
    from siprotec_toolkit.knowledge import pack

    ids = {e.id: e for e in pack.load()}
    for i in ("sipv.no_auto_failover", "sipv.csf", "sipv.ports", "modbus.addressing", "mv.switching_devices",
              "test.evidence_not_inference", "prot.sequence_networks"):
        assert i in ids, i
    assert not ids["sipv.csf"].restricted and ids["prot.busbar_functions"].restricted
    shared = {e.id for e in pack.load(share=True)}
    assert "prot.sequence_networks" not in shared and "sipv.ports" in shared
    assert [e.id for e in pack.find("CSF upload", topic="siprotec v")]
