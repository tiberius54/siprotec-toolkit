import base64
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from siprotec_toolkit.ui import web

FIX = Path(__file__).parent / "fixtures"


def up(p: Path) -> dict:
    return {"name": p.name, "b64": base64.b64encode(p.read_bytes()).decode()}


@pytest.fixture()
def ws():
    w = web.Workspace()
    yield w
    w.close()


def test_record(ws):
    files = [up(FIX / "comtrade" / f"synthetic.{e}") for e in ("cfg", "dat", "hdr")]
    j = web.api_record(ws, {"files": files})
    json.dumps(j)  # must be JSON-safe despite inf/nan in the record
    assert j["header"]["Fault number"] == "00000001"
    assert {h["rule"] for h in j["health"]} >= {"non_finite_scaling"}
    assert j["wave"]["series"] and len(j["wave"]["t_ms"]) == len(j["wave"]["series"][0]["y"])


def test_viewer(ws):
    files = [up(FIX / "comtrade" / f"synthetic.{e}") for e in ("cfg", "dat", "hdr")]
    j = web.api_viewer(ws, {"files": files})
    json.dumps(j, allow_nan=False)
    n = len(j["t_ms"])
    good = {c["name"]: c for c in j["channels"]}["CT X:I A"]
    assert good["ok"] and len(good["y"]) == len(good["re"]) == n
    assert good["re"][0] is None and abs(complex(good["re"][150], good["im"][150])) == pytest.approx(100, rel=0.02)
    assert good["to_secondary"] == pytest.approx(5 / 600)
    bad = {c["name"]: c for c in j["channels"]}["Diff:I diff.:phs A"]
    assert not bad["ok"] and "non_finite_scaling" in bad["health"]
    assert [b["channel"] for b in j["binaries"]] == ["Prot:Pickup", "CB:Trip"]
    assert j["sets"] == []


def test_diff_find_edit(ws):
    j = web.api_diff(ws, {"a": up(FIX / "teax" / "before.teax"), "b": up(FIX / "teax" / "after.teax")})
    assert len(j["changes"]) == 2
    f = web.api_find(ws, {"file": up(FIX / "teax" / "before.teax"), "text": "slope"})
    assert f["settings"][0]["uid"] == "901.1.100" and f["settings"][0]["raw"] == "0.3"
    e = web.api_edit(ws, {"file": up(FIX / "teax" / "before.teax"), "changes": {"901.1.100": "0.25"}})
    assert [c["after"] for c in e["changes"]] == ["0.25"] and e["name"].endswith("_edited.teax")


def test_scl(ws):
    j = web.api_scl(ws, {"file": up(FIX / "scl" / "station.scd")})
    assert {c["kind"] for c in j["control_blocks"]} == {"GOOSE", "SMV"}


def test_server_serves_page_and_refuses_cross_origin(ws, tmp_path):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(ws, tmp_path))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert b"Relay Engineering" in urllib.request.urlopen(base + "/").read()
        assert b"api/viewer" in urllib.request.urlopen(base + "/viewer.js").read()
        assert json.loads(urllib.request.urlopen(base + "/api/sessions").read())["sessions"] == []
        req = urllib.request.Request(base + "/api/scl", data=b"{}", headers={"Origin": "http://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
    finally:
        httpd.shutdown()


def _guides(tmp_path):
    from siprotec_toolkit.__main__ import main

    g = tmp_path / "guides"
    main(["derive", str(FIX / "teax" / "device.teax"), str(g / "RELAY1"), "--manuals", str(tmp_path / "x.db")])
    return g


def test_guides_listed_and_reviewed(ws, tmp_path):
    g = _guides(tmp_path)
    roots = {"recorded": tmp_path / "none", "derived": g}
    listing = web.api_sessions(tmp_path / "none", g)["sessions"]
    assert [(s["key"], s["kind"], s["reviewed"]) for s in listing] == [("derived/RELAY1", "derived", 0)]
    got = web.api_review_get(roots, "derived/RELAY1")
    assert got["steps"][0]["n"] == 1 and got["review"] == {}
    web.api_review_save(roots, {"guide": "derived/RELAY1", "n": 2, "verdict": "wrong_ref",
                                "correct_ref": {"doc": "DIGSI 5 Manual", "page": "88"}, "comment": "see 3.2"})
    web.api_review_save(roots, {"guide": "derived/RELAY1", "n": 1, "verdict": "ok"})
    saved = json.loads((g / "RELAY1" / "review.json").read_text())
    assert saved["2"]["correct_ref"] == {"doc": "DIGSI 5 Manual", "page": 88} and saved["1"]["verdict"] == "ok"
    assert web.api_sessions(tmp_path / "none", g)["sessions"][0]["flagged"] == 1
    for bad in ("derived/../x", "derived/", "other/RELAY1", "derived/RELAY1/.."):
        with pytest.raises(ValueError):
            web.api_review_get(roots, bad)
    with pytest.raises(ValueError):
        web.api_review_save(roots, {"guide": "derived/RELAY1", "n": 99, "verdict": "ok"})


def test_server_serves_derived_guide(ws, tmp_path):
    g = _guides(tmp_path)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(ws, tmp_path / "none", g))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert b"Configure a 7SX85" in urllib.request.urlopen(base + "/guides/derived/RELAY1/guide.html").read()
        req = urllib.request.Request(base + "/api/review", data=json.dumps(
            {"guide": "derived/RELAY1", "n": 1, "verdict": "ok"}).encode(), headers={"Content-Type": "application/json"})
        assert json.loads(urllib.request.urlopen(req).read())["saved"] == 1
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/guides/derived/RELAY1/steplog.json")  # only html/png served
    finally:
        httpd.shutdown()


def test_apply_review_fixes_refs_and_feeds_next_derive(ws, tmp_path):
    from siprotec_toolkit.capture import steplog
    from siprotec_toolkit.core import derive
    from siprotec_toolkit.formats import teax, teax_model
    from siprotec_toolkit.knowledge import review

    g = _guides(tmp_path)
    roots = {"recorded": None, "derived": g}
    web.api_review_save(roots, {"guide": "derived/RELAY1", "n": 2, "verdict": "wrong_ref",
                                "correct_ref": {"doc": "DIGSI 5 Manual", "page": "88"}})
    web.api_review_save(roots, {"guide": "derived/RELAY1", "n": 3, "verdict": "wrong_step", "comment": "menu moved"})
    rules_file = tmp_path / "rules.json"
    out = review.apply(g / "RELAY1", rules_file)
    assert out["refs_fixed"] == [2] and out["steps_to_fix"][0]["comment"] == "menu moved"
    log = steplog.load(g / "RELAY1" / "steplog.json")
    assert log["steps"][1]["manual_refs"] == [{"doc": "DIGSI 5 Manual", "page": 88}]
    dev = FIX / "teax" / "device.teax"
    again = derive.derive(teax.load(dev), teax_model.load(dev), ref_overrides=review.load_overrides(rules_file))
    assert again["steps"][1]["manual_refs"] == [{"doc": "DIGSI 5 Manual", "page": 88}]


def test_dz5_archive(ws, tmp_path):
    import zipfile

    from test_dz5 import _files

    mti, smv, msg = _files()
    arc = tmp_path / "Test project.dz5"
    rec = "UserFiles\\7344242-1\\guid\\7_2026_FRA00007"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Test project.dp5v110", "<Data/>")
        z.writestr("Logs\\Bay 1.0.log", "2026-01-02 03:04:05,000 UTC ProjectWorkflowLogger  Device Bay 1 is created.\n")
        z.writestr("IEC station 1\\IEC station 1.scd", (FIX / "scl" / "station.scd").read_bytes())
        z.writestr(rec + ".mti", mti)
        z.writestr(rec + ".smv", smv)
        z.writestr(rec + ".msg", msg)
    before = arc.read_bytes()
    j = web.api_dz5_open(ws, {"path": str(arc)})
    assert j["digsi_version"] == "11.0" and j["devices"][0]["name"] == "Bay 1" and len(j["devices"][0]["log"]) == 1
    assert j["records"] == [{"number": 7, "trigger_time": "2026-01-02 03:04:05.150000", "trigger": "Prot/50 1",
                             "station": "Station X", "device": "SN0001"}]
    r = web.api_dz5_record(ws, {"id": j["id"], "number": 7})
    json.dumps(r)
    assert r["header"]["Trigger name"] == "Prot/50 1" and r["samples"] == 400
    assert [e["channel"] for e in r["events"] if e["t_ms"] >= 0][:1] == ["Prot:50 1:Pickup:general"]
    s = web.api_dz5_station(ws, {"id": j["id"], "scd": j["scd"][0]})
    assert s["ieds"]
    with pytest.raises(ValueError):
        web.api_dz5_station(ws, {"id": j["id"], "scd": "../../etc/passwd"})
    with pytest.raises(ValueError):
        web.api_dz5_open(ws, {"path": str(tmp_path / "missing.dz5")})
    assert arc.read_bytes() == before  # read only


def test_viewer_f2_endpoints(ws, tmp_path):
    import math
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from recgen import sine, step, write

    n = 800
    lv = [sine(n, 1000, d - 30) for d in (0, -120, 120)]
    hv = [sine(n, 100, d + 180) for d in (0, -120, 120)]  # through current on a 10:1 Dy1: LV lags HV by 30 deg
    an = {f"CT H:I {p}": ("A", hv[i]) for i, p in enumerate("ABC")}
    an.update({f"CT L:I {p}": ("A", lv[i]) for i, p in enumerate("ABC")})
    cfg = write(tmp_path / "x.cfg", an, {"Diff:87T 1:I-DIFF:Operate:phs A": step(n, 201)}, ct_primary=2000)
    j = web.api_viewer(ws, {"files": [up(cfg), up(cfg.with_suffix(".dat"))]})
    assert any("operated at" in x for x in j["summary"]["notes"])
    assert {h["order"] for h in j["harmonics"]} == {2, 5}
    sp = web.api_viewer_spectrum(ws, {"rec": j["rec"], "channel": "CT L:I A", "index": 500})
    assert sp["pct"][1] == pytest.approx(100) and sp["pct"][2] < 1
    t = web.api_viewer_teax(ws, {"rec": j["rec"], "file": up(FIX / "teax" / "xfmr.teax")})
    assert [s["name"] for s in t["sides"]] == ["HV side", "LV side"] and t["characteristic"]["threshold"] == 0.3
    d = web.api_viewer_diff87t(ws, {"rec": j["rec"], "sides": [
        {"mp": "CT H", "rated_current": 100, "vector_group": 0, "eliminate_i0": False},
        {"mp": "CT L", "rated_current": 1000, "vector_group": 1, "eliminate_i0": False}],
        "char": t["characteristic"]})
    json.dumps(d, allow_nan=False)
    assert d["summary"]["operate_points"] == 0
    assert max(x for x in d["irest"][0] if x is not None) == pytest.approx(1.0, rel=0.03)
    assert max(x for x in d["idiff"][0][40:] if x is not None) < 0.05
    assert not math.isnan(d["curve"][0][1])


def test_viewer_f3_endpoints(ws, tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from recgen import sine, write

    def rec(name, rms):
        an = {f"CT X:I {p}": ("A", sine(800, rms, d)) for p, d in zip("ABC", (0, -120, 120))}
        return write(tmp_path / f"{name}.cfg", an, {})

    a, b = rec("a", 100), rec("b", 200)
    j = web.api_viewer(ws, {"files": [up(a), up(a.with_suffix(".dat"))]})
    o = web.api_viewer_overlay(ws, {"rec": j["rec"], "files": [up(b), up(b.with_suffix(".dat"))], "offset_ms": 5})
    ch = {c["name"]: c for c in o["channels"]}["B · CT X:I A"]
    assert o["offset_ms"] == 5 and len(ch["y"]) == len(j["t_ms"])
    assert ch["y"][0] is None and ch["yr"][400] == pytest.approx(200, rel=0.03)
    c = web.api_viewer_calc(ws, {"rec": j["rec"], "formula": "[CT X:I A] * 2", "name": "double"})
    assert c["used"] == ["CT X:I A"] and c["yr"][400] == pytest.approx(200, rel=0.03)
    with pytest.raises(ValueError, match="no channel"):
        web.api_viewer_calc(ws, {"rec": j["rec"], "formula": "[CT Y:I A]"})
    h = web.api_history(ws, {"files": [up(p) for p in (a, a.with_suffix(".dat"), b, b.with_suffix(".dat"))]})
    assert [r["label"] for r in h["rows"]] == ["a", "b"] and h["rows"][1]["peak_rms"]["CT X"] == pytest.approx(200, rel=0.03)
    v = web.api_viewer_history_open(ws, h["rows"][1]["open"])
    assert v["name"] == "b"
    with pytest.raises(ValueError):
        web.api_viewer_history_open(ws, {"hist": h["rows"][1]["open"]["hist"], "cfg": "../../etc/passwd"})


def test_viewer_report_and_export(ws, tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from recgen import sine, write

    an = {f"CT X:I {p}": ("A", sine(800, 100, d)) for p, d in zip("ABC", (0, -120, 120))}
    p = write(tmp_path / "rep.cfg", an, {})
    j = web.api_viewer(ws, {"files": [up(p), up(p.with_suffix(".dat"))]})
    r = web.api_viewer_report(ws, {"rec": j["rec"], "name": j["name"], "title": "T", "scrub": ["LAB", "DEV1"]})
    assert r["filename"] == "fault_report.html" and "<svg" in r["html"] and "DEV1" not in r["html"]
    e = web.api_viewer_export(ws, {"rec": j["rec"], "name": "rep", "format": "csv", "channels": ["CT X:I A"],
                                   "from_ms": 0, "to_ms": 1})
    assert e["files"][0]["name"] == "rep.csv" and e["files"][0]["text"].count("\n") == 4
    e = web.api_viewer_export(ws, {"rec": j["rec"], "name": "rep", "format": "comtrade", "station": "S"})
    assert [f["name"] for f in e["files"]] == ["rep_export.cfg", "rep_export.dat"]
    assert e["files"][0]["text"].startswith("S,DEV1,1999")
