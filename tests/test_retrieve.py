"""SIPROTEC Tools retrieve folders. All names, serials and addresses here are made up."""

import base64
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

import pytest
import recgen

from siprotec_toolkit.__main__ import main
from siprotec_toolkit.agent import tools as T
from siprotec_toolkit.core import retrieve as rt
from siprotec_toolkit.formats import comfede, tcf
from siprotec_toolkit.ui import web

CODE = "7SX85-ABCD-AA0-0AAAA0-AZ0111-13121B-DBD000-000AC0-CB1BA1"
SERIAL = "BM0000000001"


def make_tcf(path: Path, name="LAB1", version="V11.02.01", ip="192.0.2.10", config=b"cfg", damage=False, drop="") -> Path:
    files = {"cfg/device.dcf": ("DCF", config), "cfg/ProductCode": ("HDF", CODE.encode()), "cfg/en-US.trf": ("TRF", b"texts")}
    comps = "".join(
        f'<Component name="{c}" hwPos="Mainboard"><File localPath=".\\{n.replace("/", chr(92))}" hashAlgorithm="SHA256" '
        f'hash="{base64.b64encode(hashlib.sha256(b).digest()).decode()}" '
        f'valueCheckSum="{hashlib.sha1(b).hexdigest() if c == "DCF" else tcf.EMPTY_SHA1}" /></Component>'
        for n, (c, b) in files.items())
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("CfgMeta.xml", f'<?xml version="1.0" encoding="utf-8"?><CfgMeta createdOn="11/05/2026 10:11:09" '
                   f'cfgVersion="{version}" comCfgVersion="{version}" usedFunctionPoints="200" deviceName="{name}" iecName="" '
                   f'source="Device"><IpInterface name="Mainboard" ipAddress="{ip}" access="ReadWriteAccess" />{comps}</CfgMeta>')
        for n, (_, b) in files.items():
            if n != drop:
                z.writestr(n, b + b"!" if damage and n.endswith("dcf") else b)
    return path


def event(t, signal, value, validity="good (process)"):
    return (f'<EntryData t="{t}" validity="{validity}" eventType="SysEvt"><DataRef>{signal}</DataRef><Val>{value}</Val>'
            '<ReasonCode dchg="true" qchg="false" dupd="false" /></EntryData>')


def make_logs(path: Path, logs: dict[str, list[list[str]]]) -> Path:
    """logs: name -> entries (newest first, as the tool writes them) -> events (newest first)."""
    out = ['<?xml version="1.0" encoding="utf-8"?><COMFEDE xmlns="http://www.pes-psrc.org/Subcommittee/H/COMFEDE">']
    for name, entries in logs.items():
        out.append(f'<Log logName="{name}"><Location companyName="x" stationName="S" bayName="LAB1">'
                   f'<IEDNameplate name="{CODE}" serNum="{SERIAL}" vendor="Siemens" hwRev="V11.02" swRev="V11.02" '
                   'xmlns="http://www.pes-psrc.org/Subcommittee/H/CommonTypes" /></Location>')
        for k, evs in enumerate(entries):
            out.append(f'<Entry entryId="{len(entries) - k:06d}">{"".join(evs)}</Entry>')
        out.append("</Log>")
    path.write_text("".join(out) + "</COMFEDE>", encoding="utf-8-sig")
    return path


OPERATIONAL = [[event("2026-11-05 10:11:30.000", "Device: DIGSI active", "on")],
               [event("2026-11-05 09:00:00.000", "General: Active settings group", "1")]]
FAULT = [[event("2026-11-04 08:00:00.100", "Feeder: 50/51: Definite-T 1: Operate", "off"),
          event("2026-11-04 08:00:00.050", "CB 1: Circuit break.: Trip/open cmd.", "on"),
          event("2026-11-04 08:00:00.050", "Feeder: 50/51: Definite-T 1: Operate", "phs A"),
          event("2026-11-04 08:00:00.000", "Feeder: 50/51: Definite-T 1: Pickup", "phs A")]]


def device(root: Path, stamp="2026-11-05T10-11-35", name="LAB1", logs=None, records=False, **cfg) -> Path:
    d = root / f"{stamp}_Devicedata" / f"{name}_192.0.2.10"
    (d / "Diagnostics").mkdir(parents=True)
    make_tcf(d / f"{stamp}_{name}.tcf", name=name, **cfg)
    make_logs(d / f"{stamp}_{name}_COMFEDE_English.xml", logs or {"Operational log": OPERATIONAL, "Fault log": FAULT})
    (d / "Diagnostics" / f"{stamp}_ DevDiagnosis.log").write_bytes(b"Dcl\x00" + CODE.encode() + b"\x0c" + SERIAL.encode() + b"\x00\xff")
    if records:
        (d / "Records").mkdir()
        n = 400
        recgen.write(d / "Records" / "2026-11-04T08-00-00.cfg", {"CT 1:I A": ("A", recgen.sine(n, 100, 0))}, {"Trip": [0] * n})
        (d / "Records" / "SIP_TR_20261104.cfg").write_text("trend")
    return d


def rules(r) -> set[str]:
    return {f.rule for f in rt.check(r)}


def test_healthy_device(tmp_path):
    device(tmp_path, records=True)
    (r,) = rt.scan(tmp_path)
    s = rt.summary(r)
    json.dumps(s, allow_nan=False)
    assert (s["name"], s["ip"], s["serial"], s["device_type"], s["firmware"]) == ("LAB1", "192.0.2.10", SERIAL, "7SX85", "V11.02.01")
    assert s["time"] == "2026-11-05 10:11:35" and s["configuration"]["intact"] and s["configuration"]["unlisted"] == []
    assert len(s["records"]) == 1 and len(s["pq_files"]) == 1  # PQ data is not a fault record
    (f,) = s["faults"]
    assert f["picked_up"] == ["Feeder: 50/51: Definite-T 1: Pickup"] and f["operated"] == ["Feeder: 50/51: Definite-T 1: Operate"]
    assert f["tripped"] == ["CB 1: Circuit break.: Trip/open cmd."] and f["duration_ms"] == 100
    assert s["findings"] == []


def test_any_level_and_zip(tmp_path):
    d = device(tmp_path / "in")
    for p in (tmp_path / "in", d.parent, d, f'"{d}"'):
        assert [r.folder for r in rt.scan(p)] == [d]
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as f:
        for p in d.rglob("*"):
            f.write(p, p.relative_to(d.parent))
    (r,) = rt.scan(z, tmp_path / "work")
    assert r.serial == SERIAL and r.time and r.folder.is_relative_to(tmp_path / "work")
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="no SIPROTEC Tools device data"):
        rt.scan(tmp_path / "empty")


def test_unpacked_copy_is_listed_once(tmp_path):
    d = device(tmp_path)
    shutil.copytree(d.parent, tmp_path / "export" / d.parent.name)
    found = rt.scan(tmp_path)
    assert [r.folder for r in found] == [d] and rt.history(found) == []
    device(tmp_path, "2026-11-06T10-11-35")  # a later download of the same relay is not a copy
    assert len(rt.scan(tmp_path)) == 2


def test_zip_cannot_escape(tmp_path):
    with zipfile.ZipFile(tmp_path / "evil.zip", "w") as f:
        f.writestr("../../outside.tcf", "x")
    rt.scan(tmp_path / "evil.zip", tmp_path / "a" / "b")
    assert not list(tmp_path.glob("outside.tcf")) and not list((tmp_path / "a").glob("outside.tcf"))


def test_serial_from_diagnostics_when_logs_missing(tmp_path):
    d = device(tmp_path)
    next(d.glob("*.xml")).unlink()
    (r,) = rt.scan(d)
    assert r.serial == SERIAL and rules(r) == {"no_logs"}


@pytest.mark.parametrize("kw", [{"damage": True}, {"drop": "cfg/device.dcf"}])
def test_damaged_tcf(tmp_path, kw):
    device(tmp_path, **kw)
    (r,) = rt.scan(tmp_path)
    assert "tcf_damaged" in rules(r) and not r.config.intact


def test_unreadable_files_are_reported_and_the_rest_is_read(tmp_path):
    d = device(tmp_path)
    next(d.glob("*.tcf")).write_bytes(b"not a zip")
    (r,) = rt.scan(d)
    assert rules(r) >= {"unreadable_file"} and "no_configuration" not in rules(r)
    assert r.serial == SERIAL and rt.faults(r)
    next(d.glob("*.xml")).write_text("<COMFEDE")
    (r,) = rt.scan(d)
    assert len(r.errors) == 2 and "no_logs" not in rules(r)


def test_missing_records(tmp_path):
    device(tmp_path)
    assert "no_records" in rules(rt.scan(tmp_path)[0])


@pytest.mark.parametrize("last, signal, want", [
    ("2012-05-10 06:40:00.000", "Device: DIGSI active", "clock_wrong"),
    ("2026-11-05 08:11:00.000", "Device: DIGSI active", "clock_offset"),  # a time zone, not an error
    ("2026-11-05 10:11:00.000", "Device: DIGSI active", None),
    ("2012-05-10 06:40:00.000", "Something else", None),  # quiet relay: an old last entry proves nothing
    ("2030-01-01 00:00:00.000", "Something else", "clock_wrong"),  # the future does
])
def test_clock(tmp_path, last, signal, want):
    device(tmp_path, logs={"Operational log": [[event(last, signal, "on")]]})
    assert {x for x in rules(rt.scan(tmp_path)[0]) if x.startswith("clock")} == ({want} if want else set())


def test_clock_uses_log_order_after_a_reset(tmp_path):
    device(tmp_path, logs={"Operational log": [[event("2011-01-01 04:00:00.000", "Device: DIGSI active", "on")],
                                               [event("2026-11-01 10:00:00.000", "x", "1")]]})
    assert rules(rt.scan(tmp_path)[0]) == {"clock_wrong", "clock_jumped_back"}


def test_supervision_uses_last_state(tmp_path):
    sig = "Com. supervision: GOOSE supervis.: Subscription 1: Diagnosis error"
    op = {"Operational log": OPERATIONAL}
    a = device(tmp_path / "a", logs={**op, "Com supervision log": [[event("2026-11-05 09:00:00.000", sig, "Need commis.")]]})
    b = device(tmp_path / "b", logs={**op, "Com supervision log": [
        [event("2026-11-05 09:30:00.000", sig, "No error")], [event("2026-11-05 09:00:00.000", sig, "Need commis.")]]})
    assert "supervision_error" in rules(rt.scan(a)[0])
    assert "supervision_error" not in rules(rt.scan(b)[0])


def test_history_follows_the_serial_number(tmp_path):
    device(tmp_path, "2026-10-01T08-00-00", "OLD", config=b"one")
    device(tmp_path, "2026-10-02T08-00-00", "NEW", config=b"two", ip="192.0.2.11", version="V11.50.01")
    device(tmp_path, "2026-10-03T08-00-00", "NEW", config=b"two", ip="192.0.2.11", version="V11.50.01")
    (h,) = rt.history(rt.scan(tmp_path))
    assert h["names"] == ["OLD", "NEW"] and len(h["steps"]) == 2
    what = {c["what"] for c in h["steps"][0]["changes"]}
    assert what == {"Device name", "Configuration version", "Communication version", "IP address Mainboard",
                    "Device configuration (settings, routing, CFC)"}
    assert h["steps"][1]["changes"] == [] and h["steps"][1]["comparable"]


def test_save_copy_never_overwrites(tmp_path):
    d = device(tmp_path / "in")
    found = rt.scan(tmp_path / "in")
    new, there = rt.save_copy(found, tmp_path / "keep")
    assert len(new) == 1 and not there and sorted(p.name for p in new[0].rglob("*")) == sorted(p.name for p in d.rglob("*"))
    marker = new[0] / "note.txt"
    marker.write_text("mine")
    new, there = rt.save_copy(found, tmp_path / "keep")
    assert not new and len(there) == 1 and marker.read_text() == "mine"
    assert len(rt.scan(tmp_path / "keep")) == 1


def test_logs_oldest_first_and_search(tmp_path):
    d = device(tmp_path)
    logs = comfede.load(next(d.glob("*.xml")))
    assert [e.signal for e in logs.log("fault").events][0].endswith("Pickup")
    (r,) = rt.scan(d)
    j = rt.log_events(r, words="definite operate")
    assert j["total"] == 2 and j["events"][0]["value"] == "off"
    assert rt.log_events(r, log="Operational log", limit=1)["events"][0]["signal"] == "Device: DIGSI active"


def test_cli(tmp_path, capsys):
    device(tmp_path / "in")
    assert main(["retrieve", str(tmp_path / "in"), "--device", "lab", "--log", "trip", "--save", str(tmp_path / "keep")]) == 0
    out = capsys.readouterr().out
    assert SERIAL in out and "1 log event(s)" in out and "1 device folder(s) copied" in out
    assert main(["retrieve", str(tmp_path / "nowhere")]) == 2


def test_web_and_ai_tools(tmp_path, monkeypatch):
    device(tmp_path / "in", records=True)
    monkeypatch.setattr(rt, "DEFAULT_COPY_ROOT", tmp_path / "keep")
    ws = web.Workspace()
    try:
        j = web.api_retrieve_open(ws, {"path": str(tmp_path / "in")})
        json.dumps(j, allow_nan=False)
        assert web.api_retrieve_log(ws, {"id": j["id"], "device": 0, "words": "pickup"})["total"] == 1
        v = web.api_viewer_retrieve(ws, {"id": j["id"], "device": 0, "record": 0})
        assert v["name"].startswith("LAB1") and v["samples"] == 400
        with pytest.raises(ValueError):
            web.api_viewer_retrieve(ws, {"id": j["id"], "device": 0, "record": 5})
        web.api_retrieve_save(ws, {"id": j["id"]})
        assert (tmp_path / "keep").exists()
    finally:
        ws.close()
    inv = T.retrieve_inventory(str(tmp_path / "in"))
    assert T.analyze_record(inv["devices"][0]["records"][0])["samples"] == 400
    assert T.retrieve_log(str(tmp_path / "in"), "LAB1", "trip")["total"] == 1
