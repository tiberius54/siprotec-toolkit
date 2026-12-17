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
        assert json.loads(urllib.request.urlopen(base + "/api/sessions").read())["sessions"] == []
        req = urllib.request.Request(base + "/api/scl", data=b"{}", headers={"Origin": "http://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
    finally:
        httpd.shutdown()
