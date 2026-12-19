from pathlib import Path

import pytest

from siprotec_toolkit.capture import steplog
from siprotec_toolkit.core import derive
from siprotec_toolkit.formats import scl, teax, teax_model
from siprotec_toolkit.generators import guide

FIX = Path(__file__).parent / "fixtures"
DEV = FIX / "teax" / "device.teax"
BLANK = FIX / "teax" / "blank_device.teax"


def test_device_model():
    d = teax_model.load(DEV)
    assert (d.name, d.device_type, d.project, d.app_template) == ("RELAY1", "7SX85", "LabProject", "AppType_TEST")
    assert [(m.slot, m.type) for m in d.modules] == [("0", "CP300"), ("2", "PS201")]
    assert d.modules[1].parts == [("F", "COM-ETH-BD-2FO")]
    assert d.io == {"BinaryInput": 1, "Led": 1}
    ap = d.access_points[0]
    assert (ap.module, ap.ip, ap.protocols) == ("F:ETH-BD-2FO", "10.0.0.5", ["DIGSI", "9-2 Client", "PRP", "IEEE 1588"])
    assert ap.options["IEEE 1588"]["slave"] == "true" and ap.network["vLan.vlanId"] == "0"
    fg = {g.name: g for g in d.function_groups}
    assert fg["FEEDER PROT"].renamed and fg["Power system"].functions[0].renamed
    mp = d.measuring_points[0]
    assert (mp.name, mp.process_bus, mp.feeds) == ("MU_CT1", True, ["FEEDER PROT"])
    assert {(r.signal, r.target) for r in d.routings} == {("Operate", "FaultLog"), ("Operate", "EventLog")}
    assert d.iec_station == "IEC station 1"


def test_setting_values_are_display_units():
    s = teax.load(DEV).by_key()["20.1.1.6"]
    assert s.display() == "0.3 s"  # divisor 1000 is the device's internal ms, not a scale on the export


def _by_action(log):
    return {s["action"]: s for s in log["steps"]}


def test_derive_without_baseline_lists_values_and_collapses_off_stages():
    log = derive.derive(teax.load(DEV), teax_model.load(DEV))
    steplog.validate(log)
    assert log["session"]["origin"] == "derived" and log["session"]["device"] == "7SX85"
    stages = [s["stage"] for s in log["steps"]]
    assert stages == sorted(stages, key=derive.STAGES.index)
    oc = _by_action(log)["Set FEEDER PROT > 50/51 OC-3ph-B1"]
    params = {c["param"]: c["to"] for c in oc["verified_changes"]}
    assert params == {"Definite-T 1: Mode": "on", "Definite-T 1: Threshold": "1500",
                      "Definite-T 1: Operate delay": "0.3", "Definite-T 2: Mode": "off"}
    assert "Definite-T 2" in oc["notes"] and "Threshold 30 to 40000 A" in oc["notes"]
    route = _by_action(log)["Route signals to the FaultLog"]
    assert route["verified_changes"][0]["param"].endswith("Definite-T 1 > Operate")
    assert "Route signals to the EventLog" not in _by_action(log)  # default-heavy, skipped without baseline


def test_derive_with_baseline_keeps_only_real_changes():
    log = derive.derive(teax.load(DEV), teax_model.load(DEV),
                        baseline=teax.load(BLANK), baseline_dev=teax_model.load(BLANK))
    steps = _by_action(log)
    oc = steps["Set FEEDER PROT > 50/51 OC-3ph-B1"]["verified_changes"]
    assert oc == [{"param": "Definite-T 1: Threshold", "from": "1200", "to": "1500", "unit": "A"}]
    ct = steps["Set Power system > MU_CT1"]["verified_changes"]
    assert ct == [{"param": "CT 3-phase: Rated primary current", "from": "1", "to": "1000", "unit": "A"}]
    fn = steps["Set up the measuring points (Power system)"]["verified_changes"]
    assert fn == [{"param": "Rename Meas.point I-3ph 1", "from": "Meas.point I-3ph 1", "to": "MU_CT1"}]
    prot = steps["Set up the FEEDER PROT function group"]["verified_changes"]
    assert prot == [{"param": "Rename function group VI 3ph 1", "from": "VI 3ph 1", "to": "FEEDER PROT"},
                    {"param": "Delete function 67 Dir.OC-3ph-B1", "from": "67 Dir.OC-3ph-B1",
                     "to": "right-click > Delete > Yes"}]
    assert steps["Delete the Disconnector 1 function group"]["stage"] == "Functions"
    assert [c["param"] for c in steps["Check the routing to the FaultLog"]["verified_changes"]] == [
        "FEEDER PROT > 50/51 OC-3ph-B1 > Definite-T 1 > Operate"]
    assert "Check the routing to the EventLog" not in steps


def test_derive_iec_steps_and_refs(tmp_path):
    asked = []

    def refs(q, prefer):
        asked.append((q, prefer))
        return [{"doc": "Manual", "page": 7}]

    log = derive.derive(teax.load(DEV), teax_model.load(DEV), scd=scl.load(FIX / "scl" / "station.scd"),
                        ied="SUB", refs=refs)
    subs = [s for s in log["steps"] if s["action"].startswith("Subscribe SUB")]
    assert len(subs) == 2 and [s["ui_path"].split(":")[0] for s in subs] == [
        "IEC 61850 System Configurator > GOOSE", "IEC 61850 System Configurator > SMV"]
    last = [s for s in log["steps"] if s["stage"] == "IEC 61850 and process bus"][-1]
    assert last["action"].startswith("Import the station") and "can clear" in last["notes"]
    names = [s["action"] for s in log["steps"]]
    assert names.index("Create IEC station 1 and assign RELAY1") < names.index(subs[0]["action"])
    assert ("overcurrent protection phases", "device") in asked
    assert all(s["manual_refs"] == [{"doc": "Manual", "page": 7}] for s in log["steps"])
    steplog.save(log, tmp_path / "steplog.json")
    html = guide.write(tmp_path).read_text(encoding="utf-8")
    assert "Manual, p. 7" in html and "1500" in html


def test_cli_derive(tmp_path, capsys):
    from siprotec_toolkit.__main__ import main

    assert main(["derive", str(DEV), str(tmp_path / "g"), "--baseline", str(BLANK),
                 "--manuals", str(tmp_path / "none.db")]) == 0
    assert (tmp_path / "g" / "guide.html").exists() and "steps" in capsys.readouterr().out


@pytest.mark.parametrize("lib,words", [("FNType_Gnd_overcurrent_Bas", "overcurrent protection ground"),
                                       ("FNType_MUCurrent_3ph", "measuring point current 3-phase")])
def test_manual_topic(lib, words):
    assert derive.manual_topic(lib) == words


def test_port_steps_follow_digsi_editor_pages():
    log = derive.derive(teax.load(DEV), teax_model.load(DEV), session_id="t")
    steps = _by_action(log)
    net = steps["Set the Ethernet interface F:ETH-BD-2FO: IP interface and Network (IEEE 1588)"]
    assert net["ui_path"].endswith("IP interfaces, Protocols > Network, Settings > IEEE 1588")
    p = {c["param"]: c["to"] for c in net["verified_changes"]}
    assert p["IP interfaces > IP address"] == "10.0.0.5"
    assert p["IP interfaces > VLAN settings: Use VLAN tag"] == "off" and p["IP interfaces > VLAN settings: VLAN ID"] == "0"
    assert p["Settings > IEEE 1588: Slave only"] == "on"
    assert p["Settings > IEEE 1588: Clock type"] == "OC Slave Only"
    assert "Settings > IEEE 1588: Clock priority 1" not in p  # hidden by DIGSI when Slave only is on
    assert p["Protocols > Network: SNTP"] == "off"
    assert "PTP slave" in net["notes"] and "greyed out" in net["notes"]
    comm = {c["param"]: c["to"] for c in
            steps["Set the Ethernet interface F:ETH-BD-2FO: Communication (9-2 Client)"]["verified_changes"]}
    assert comm["Settings > 9-2 Client: Number of SMV channels (read-only: 0 until the System Configurator round trip, then the subscribed channels)"] == "8"
    assert not any("Sampling rate" in k for k in comm)  # not shown in DIGSI
    red = steps["Set the Ethernet interface F:ETH-BD-2FO: Redundancy (PRP)"]
    assert red["verified_changes"][0]["to"] == "PRP"
    assert "Set the Ethernet interface F:ETH-BD-2FO: Service (DIGSI)" in steps
    # process-bus notes (SIPROTEC 5 Process Bus manual): PTP switches, PRP LAN symmetry, function points
    assert "peer-to-peer transparent clock" in net["notes"]
    assert "topologically equal" in red["notes"]
    first = log["steps"][0]
    assert "100 function points" in first["notes"] and "200 function points" not in first["notes"]


def test_bay_user_block_and_cleanup_steps():
    d = teax_model.load(DEV)
    assert d.bays[0].groups == ["FEEDER PROT"] and d.function_groups[0].bay == "" and d.function_groups[1].bay == "Bay F1"
    ub = d.user_blocks[0]
    assert (ub.group, ub.name, ub.ln_class) == ("Breaker MU", "XCBR1", "XCBR")
    assert [(x.internal, x.kind, x.sources) for x in ub.signals[1:]] == [
        ("Pos", "Double-point indication (DPS)", ["BinaryInput 1.1 (H)"]),
        ("ClsCmd", "External Signals > Single-point indication (SPS) (from GOOSE)", [])]
    assert any(st.path == "Bay F1 > General" for st in teax.load(DEV).settings)
    log = derive.derive(teax.load(DEV), d, baseline=teax.load(BLANK), baseline_dev=teax_model.load(BLANK))
    steps = _by_action(log)
    bay = steps["Create the bay Bay F1 and move its function groups into it"]
    assert {"param": "Function group in bay", "from": None, "to": "FEEDER PROT"} in bay["verified_changes"]
    blk = steps["Add the user-defined function block XCBR1 to the Breaker MU group"]["verified_changes"]
    assert blk[1] == {"param": "Signal Position", "from": None, "to": "Double-point indication (DPS), data object Pos, source BinaryInput 1.1 (H)"}
    assert "Clean up the charts and display pages after deleting the switches" in steps
    assert steps["Set Bay F1"]["verified_changes"][0]["param"] == "General: Bay-related sw.auth."


def test_current_summation_on_process_bus_is_flagged():
    import copy
    from siprotec_toolkit.formats.teax_model import MeasuringPoint

    d = teax_model.load(DEV)
    assert derive._summation_groups(d) == set()
    d2 = copy.deepcopy(d)
    pb = next(m for m in d2.measuring_points if m.process_bus and m.type == "Current")
    assert pb.feeds, "fixture process-bus measuring point feeds a group"
    d2.measuring_points.append(MeasuringPoint("CT2", "Current", "3-phase", [("X", "PBClient")], list(pb.feeds)))
    assert derive._summation_groups(d2) == set(pb.feeds)
    log = derive.derive(teax.load(DEV), d2, session_id="t")
    step = next(s for s in log["steps"] if s["action"].startswith("Route measuring point CT2"))
    assert "every function in that group blocks" in step["notes"]


def test_manuals_db_found_from_any_folder(tmp_path, monkeypatch):
    from siprotec_toolkit.knowledge import manuals

    monkeypatch.setenv("SIPROTEC_MANUALS_DB", str(tmp_path / "m.db"))
    assert manuals.default_db() == tmp_path / "m.db"
    monkeypatch.delenv("SIPROTEC_MANUALS_DB")
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "data" / "manuals.db").write_bytes(b"")
    monkeypatch.chdir(root)
    assert manuals.default_db().resolve() == (root / "data" / "manuals.db").resolve()
    monkeypatch.chdir(tmp_path)  # an MCP client's own folder: falls back to the package's parents, else relative
    assert manuals.default_db() in (manuals.DEFAULT_DB, *[p / manuals.DEFAULT_DB for p in
                                                         __import__("pathlib").Path(manuals.__file__).resolve().parents])


def test_derive_test_support_and_homepage():
    log = derive.derive(teax.load(DEV), teax_model.load(DEV), scd=scl.load(FIX / "scl" / "station.scd"), ied="SUB")
    ts = [s for s in log["steps"] if s["action"].startswith("Check test support")]
    assert len(ts) == 1 and ts[0]["stage"] == "Settings"
    params = [c["param"] for c in ts[0]["verified_changes"]]
    assert "Enable GOOSE supervision (check box)" in params
    hp = [s for s in log["steps"] if s["stage"] == "Test and commissioning"]
    assert hp and all(s["action"].endswith("on the device homepage") for s in hp)
    assert all(s["verified_changes"][0]["to"].startswith("http://") for s in hp)
