import base64
import json
from pathlib import Path

import netgen
import pytest
from test_mms import prot1_model

from siprotec_toolkit.formats import pcap
from siprotec_toolkit.ui import web

FIX = Path(__file__).parent / "fixtures"
SCD = FIX / "scl" / "process_bus.scd"


def up(p: Path) -> dict:
    return {"name": p.name, "b64": base64.b64encode(p.read_bytes()).decode()}


@pytest.fixture()
def ws():
    w = web.Workspace()
    yield w
    w.close()


def test_capture_by_path_and_upload(ws, tmp_path):
    p = tmp_path / "pb.pcap"
    with pcap.Writer(p) as w:
        for i in range(100):
            w.write(1e9 + i / 4800, netgen.sv(i))
        w.write(1e9, netgen.goose(1, 0, t=1e9))
    a = web.api_capture(ws, {"path": str(p), "scd": up(SCD), "link_mbps": 100})
    json.dumps(a, allow_nan=False)
    assert a["sv"][0]["sv_id"] == "MU1SV01" and a["scd"]["matched"] == 2
    b = web.api_capture(ws, {"file": up(p)})
    assert b["frames"] == 101 and "scd" not in b
    with pytest.raises(ValueError):
        web.api_capture(ws, {"path": str(SCD)})


def test_mms_survey_needs_confirmation_and_reads(ws):
    with pytest.raises(ValueError, match="confirmation"):
        web.api_mms_survey(ws, {"host": "127.0.0.1"})
    with pytest.raises(ValueError, match="IP address"):
        web.api_mms_survey(ws, {"host": "a b; rm", "confirm": True})
    srv = prot1_model()
    try:
        j = web.api_mms_survey(ws, {"host": "127.0.0.1", "port": srv.port, "confirm": True, "scd": up(SCD)})
    finally:
        srv.close()
    json.dumps(j, allow_nan=False)
    assert j["compare"]["ied"] == "PROT1" and j["compare"]["counts"]["error"] == 0
    names = web.api_mms_names(ws, {"id": j["id"], "domain": "PROT1PROT", "filter": "ptoc1$st"})
    assert "PTOC1$ST$Op$general" in names["names"]
    tr = web.api_mms_download(ws, {"id": j["id"], "what": "trace"})
    assert base64.b64decode(tr["b64"])[:4] == b"\xd4\xc3\xb2\xa1"
    snap = web.api_mms_download(ws, {"id": j["id"], "what": "snapshot"})
    again = web.api_mms_open(ws, {"file": {"name": "s.json", "b64": snap["b64"]}, "scd": up(SCD)})
    assert again["compare"]["counts"] == j["compare"]["counts"] and not again["has_trace"]
