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
