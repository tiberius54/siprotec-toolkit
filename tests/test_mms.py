from pathlib import Path

import pytest
from fake_mms import FakeServer

from siprotec_toolkit.core import capture_checks as cc
from siprotec_toolkit.core import mms_compare
from siprotec_toolkit.formats import ber, mms_data, scl_model
from siprotec_toolkit.formats.ber import tlv
from siprotec_toolkit.mms import browse, pdu
from siprotec_toolkit.mms.client import ConnectError, Connection
from siprotec_toolkit.mms.trace import Trace

V = mms_data.Value
SCD = Path(__file__).parent / "fixtures" / "scl" / "process_bus.scd"
NOW = 1_766_000_000.0
GOOD = "0000000000000"

BRCB = [("RptID", "visible-string"), ("RptEna", "boolean"), ("DatSet", "visible-string"), ("ConfRev", "unsigned"),
        ("OptFlds", "bit-string"), ("BufTm", "unsigned"), ("SqNum", "unsigned"), ("TrgOps", "bit-string"),
        ("IntgPd", "unsigned"), ("GI", "boolean"), ("PurgeBuf", "boolean"), ("EntryID", "octet-string"),
        ("ResvTms", "integer"), ("Owner", "octet-string")]


def _brcb(enabled: bool, owner: bytes, conf_rev: int = 1) -> V:
    vals = ["PROT1/Events", enabled, "PROT1PROT/LLN0$Events", conf_rev, "0111101111", 100, 0, "011001", 0, False,
            False, b"\x00" * 8, 0, owner]
    return V("structure", [V(k, v) for (_, k), v in zip(BRCB, vals)])


def prot1_model(**changes) -> FakeServer:
    """PROT1 as the SCD describes it, with the changes a test asks for."""
    m = scl_model.load(SCD, "PROT1")
    dom = "PROT1PROT"
    leaves: dict[str, V] = {}
    for name in m.lds[dom].names:
        last = name.split("$")[-1]
        if name.split("$")[1:2] == ["CF"]:
            leaves[name] = V("integer", 0)
        elif last == "stVal":
            leaves[name] = V("boolean", False) if any(x in name for x in ("$St$", "$SimSt$", "$NdsCom$", "$Sim$")) \
                else V("integer", 1)
        elif last == "q":
            leaves[name] = V("bit-string", GOOD)
        elif last == "t":
            leaves[name] = V("utc-time", ber.utc_from_epoch(NOW, 0x8A))
        elif last == "general":
            leaves[name] = V("boolean", False)
        elif last == "setSrcRef":
            leaves[name] = V("visible-string", "MU1CTRL/LLN0$GO$GoCB1")
    leaves["LGOS1$ST$St$stVal"] = V("boolean", True)
    leaves["LGOS1$ST$ConfRevNum$stVal"] = V("integer", 2)
    leaves["LGOS1$ST$RxConfRevNum$stVal"] = V("integer", 2)
    leaves["LGOS1$ST$DiagErr$stVal"] = V("integer", 0)
    leaves["LLN0$BR$brcbA01"] = _brcb(True, bytes([0] * 12 + [192, 168, 10, 5]))
    leaves["LLN0$BR$brcbA02"] = _brcb(False, b"\x00" * 16)
    leaves.update(changes.pop("leaves", {}))
    for k in changes.pop("drop", []):
        leaves.pop(k, None)
    return FakeServer({dom: leaves}, types={(dom, "BR"): BRCB},
                      lists={(dom, "LLN0$Events"): [(dom, "PTOC1$ST$Op")]}, **changes)


def test_read_only_gate_rejects_every_changing_service():
    write = tlv(0xA0, tlv(0x02, b"\x01") + tlv(0xA5, b""))
    for bad in (write, tlv(0xA0, tlv(0x02, b"\x01") + tlv(0xBF48, b"")),  # fileOpen [72]
                tlv(0xA3, b""), b"\x8c\x00"):
        with pytest.raises(pdu.ReadOnlyViolation):
            pdu.assert_read_only(bad)
    for good in (pdu.identify(1), pdu.read(2, [("D", "X")]), pdu.get_name_list(3, 9),
                 pdu.get_variable_access_attributes(4, "D", "X"), pdu.get_named_variable_list_attributes(5, "D", "L"),
                 pdu.initiate_request(), pdu.conclude_request()):
        pdu.assert_read_only(good)


def test_connection_never_sends_a_changing_service():
    srv = prot1_model()
    try:
        with Connection("127.0.0.1", srv.port, timeout=5) as c:
            write = lambda i: tlv(0xA0, tlv(0x02, ber.enc_int(i)) + tlv(0xA5, b""))  # noqa: E731
            with pytest.raises(pdu.ReadOnlyViolation):
                c._request(write)
            assert c.identify()["model"] == "7SX85"
    finally:
        srv.close()
    assert "write" not in srv.services and srv.services[-1] == "release"


def test_browse_pages_name_lists_and_reads():
    srv = prot1_model(page=7)
    try:
        with Connection("127.0.0.1", srv.port, timeout=5) as c:
            assert c.domains() == ["PROT1PROT"]
            names = c.variables("PROT1PROT")
            assert "PTOC1$ST$Op$general" in names and len(names) == len(srv.names["PROT1PROT"])
            r = c.read("PROT1PROT", ["LLN0$ST$Mod$stVal", "NOPE$ST$X"])
            assert r[0].value.v == 1 and r[1].error == "object-non-existent"
            assert c.list_members("PROT1PROT", "LLN0$Events") == [("PROT1PROT", "PTOC1$ST$Op")]
            t = c.type_of("PROT1PROT", "LLN0$BR$brcbA01")
            assert [n for n, _ in t.components][:3] == ["RptID", "RptEna", "DatSet"]
    finally:
        srv.close()
    assert set(srv.services) <= {"initiate", "getNameList", "read", "getNamedVariableListAttributes",
                                 "getVariableAccessAttributes", "release"}


def test_survey_matches_scd_when_device_is_as_engineered():
    srv = prot1_model()
    try:
        with Connection("127.0.0.1", srv.port, timeout=5) as c:
            snap = browse.survey(c)
    finally:
        srv.close()
    res = mms_compare.compare(snap, SCD)
    assert res["ied"] == "PROT1"
    errs = [f for f in res["findings"] if f["severity"] == "error"]
    assert errs == []
    dom = snap["domains"][0]
    assert dom["lns"]["PTOC1"]["Beh"] == "on"
    assert dom["datasets"] == {"LLN0$Events": ["PROT1PROT/PTOC1$ST$Op"]}
    cb = next(c for c in dom["control_blocks"] if c["name"] == "brcbA01")
    assert cb["values"]["RptEna"] == "True" and cb["values"]["DatSet"] == "PROT1PROT/LLN0$Events"
    use = [f for f in res["findings"] if f["area"] == "report use"]
    assert any("owner 192.168.10.5" in f["detail"] for f in use)
    assert snap["time"]["flags"] == []


def test_survey_finds_faults():
    bad_q = "0100000000000"  # invalid
    srv = prot1_model(
        leaves={"PTOC1$ST$Beh$stVal": V("integer", 3), "LGOS1$ST$DiagErr$stVal": V("integer", 2),
                "LGOS1$ST$RxConfRevNum$stVal": V("integer", 3), "PTOC1$ST$Op$q": V("bit-string", bad_q),
                "LPHD1$ST$Sim$stVal": V("boolean", True), "GGIO1$ST$Ind$stVal": V("boolean", False),
                "PTOC1$ST$Op$t": V("utc-time", ber.utc_from_epoch(NOW, 0x2A)),
                "LLN0$BR$brcbA01": _brcb(True, b"\x00" * 16, conf_rev=4)},
        drop=["LGOS1$ST$NdsCom$t"])
    trace = Trace()
    try:
        with Connection("127.0.0.1", srv.port, timeout=5, trace=trace) as c:
            snap = browse.survey(c)
    finally:
        srv.close()
    res = mms_compare.compare(snap, SCD)
    text = [f"{f['severity']}|{f['area']}|{f['detail']}" for f in res["findings"]]
    joined = "\n".join(text)
    assert "warning|mode|behaviour is test" in joined
    assert "error|GOOSE supervision|DiagErr 2 ConfRevMismatch" in joined
    assert "expects confRev 2, receives 3" in joined
    assert "LPHD.Sim is true" in joined
    assert "1 of" in joined and "invalid" in joined  # quality scan
    assert "logical node(s) not in the SCD" in joined
    assert "data name(s) in the SCD are missing" in joined
    assert "ConfRev is 4 in the device, 1 in the SCD" in joined
    assert "ClockNotSynchronized" in joined

    # the trace opens as a capture and shows only read-only services
    out = Path(__file__).parent / "_trace_tmp.pcap"
    try:
        trace.save_pcap(out)
        r = cc.analyze(out)
        flow = r["mms"][0]
        assert flow["reports"] == 0 and not flow["writes"]
        assert set(flow["requests"]) <= {"identify", "getNameList", "read", "getVariableAccessAttributes",
                                         "getNamedVariableListAttributes"}
        assert flow["requests"]["read"] >= 3
    finally:
        out.unlink(missing_ok=True)


def test_refused_association_says_why():
    srv = prot1_model(refuse=True)
    try:
        with pytest.raises(ConnectError, match="free MMS client slot"):
            Connection("127.0.0.1", srv.port, timeout=5).connect()
    finally:
        srv.close()


def test_no_listener_gives_a_clear_error():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(ConnectError, match="no TCP connection"):
        Connection("127.0.0.1", port, timeout=2).connect()


def test_scl_model_expands_templates_to_mms_names():
    m = scl_model.load(SCD, "MU1")
    names = m.lds["MU1MU"].names
    assert "I01ATCTR1$MX$AmpSv$instMag$i" in names and "I01ATCTR1$MX" in names
    assert "LLN0$CF$Mod$ctlModel" in names
    assert m.lds["MU1MU"].datasets["PhsMeas1"][0] == "MU1MU/I01ATCTR1$MX$AmpSv$instMag$i"
