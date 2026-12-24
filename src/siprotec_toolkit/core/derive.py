"""Derive engineering steps from a finished DIGSI 5 project.

Input: the TEA-X export of a fully configured device, optionally the TEA-X
of a blank device with the same order code and application template (the
baseline), and optionally the IEC 61850 station SCD. Output: a step log
(origin "derived") in the order an engineer builds the device in DIGSI:

  1. create the device       2. hardware and Ethernet
  3. functions               4. measuring points and connections
  5. settings, one function block at a time
  6. information routing     7. IEC 61850 / process bus

Every step names the changes it makes (verified_changes), taken from the
files, never guessed. With a baseline, only what differs from the blank
device becomes a step. Without one, every visible, editable setting is
listed with its value, and a stage switched off is reduced to its Mode.

manual_refs come from a search callback, normally knowledge.manuals.search.
"""

from __future__ import annotations

import re
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from typing import Callable

from siprotec_toolkit.capture import steplog
from siprotec_toolkit.core import scl_checks
from siprotec_toolkit.formats.scl import Scl
from siprotec_toolkit.formats.teax import Setting, TeaX
from siprotec_toolkit.formats.teax_model import Device

RefFinder = Callable[[str, str], list[dict]]  # (query, preferred document) -> manual_refs

STAGES = [
    "Create the device",
    "Hardware and Ethernet interfaces",
    "Functions",
    "Measuring points and connections",
    "Settings",
    "Information routing",
    "IEC 61850 and process bus",
    "Test and commissioning",
]

# Function groups in the order an engineer sets them, by DIGSI library type.
_SETTING_ORDER = [
    "FGType_PowerSystem",
    "FGType_Device",
    "FGType_StandardUI",
    "FGType_Breaker_3pol",
    "FGType_UserDef",
    "FGType_Recording",
    "FGType_TimeSync",
    "FGType_ComModule",
    "FGType_ComSupervision",
    "FGType_Security",
]

# Routings worth a step when there is no baseline (event log routing is mostly default).
_ROUTING_TARGETS_NO_BASELINE = {"FaultLog", "GroundFaultLog", "ComSupervisionLog"}


@dataclass
class _Step:
    stage: str
    action: str
    ui_path: str
    changes: list[dict]
    why: str = ""
    notes: str = ""
    topic: str = ""  # manual search query
    manual: str = ""  # preferred document: "device" or "digsi"


def _port_notes(ap) -> str:
    notes = []
    if ap.module.startswith("J:"):
        notes.append("Port J is the local service port; the same address on every device is only fine while "
                     "J is never connected to a shared network.")
    return " ".join(notes)


# Where each item sits in DIGSI's Protocols editor for an Ethernet port (checked on screen in DIGSI V11):
# sidebar IP interfaces / IP routes / Protocols > Communication, Redundancy, Network, Service /
# Settings > 9-2 Client, IEEE 1588. Labels are DIGSI's.
_PORT_SECTION = {
    "DIGSI": "Service", "Web UI": "Service",
    "PRP": "Redundancy", "Line Mode": "Redundancy",
    "IEC 61850-8-1": "Communication", "9-2 Client": "Communication", "9-2 Merg.unit": "Communication",
    "IEEE 1588": "Network",
}
# TEA-X attribute -> DIGSI label on the Settings page of that protocol. Attributes DIGSI does not show
# (9-2 Client smpRatePcb, synId) are left out.
_PORT_OPTIONS: dict[str, list[tuple[str, str]]] = {
    "9-2 Client": [("noOfSwChannel", "Number of SMV channels (read-only: 0 until the System Configurator round trip, then the subscribed channels)"), ("ppsMode", "Synchronization mode"),
                   ("acceptLoc", "Accepted SmpSynch")],
    "IEEE 1588": [("master", "OC grandmaster-capable"), ("slave", "Slave only"), ("clockType", "Clock type"),
                  ("ptpProfile", "Profile"), ("clkPrio1", "Clock priority 1"), ("clkPrio2", "Clock priority 2"),
                  ("domainNumber", "Domain number")],
}
_SLAVE_HIDDEN = {"Clock priority 1", "Clock priority 2", "Seamless changeover"}  # hidden when Slave only is on
_VALUE_DISPLAY = {  # TEA-X value -> what DIGSI shows
    ("Accepted SmpSynch", "on local or global sync."): "2",
}
_ON = {"true": "on", "false": "off"}


def _shown(label: str, value: str | None) -> str | None:
    if value is None:
        return None
    return _VALUE_DISPLAY.get((label, value), _ON.get(value, value))


def _ip_interface(ap, base_ap) -> list[dict]:
    """IP interfaces page: address, VLAN settings and MTU size settings groups."""
    n, bn = ap.network, (base_ap.network if base_ap is not None else {})
    rows = [("IP address", None, ap.ip, base_ap.ip if base_ap is not None else None),
            ("Subnetwork mask", None, ap.mask, base_ap.mask if base_ap is not None else None)]
    if "IPV4.useIPProt" in n:
        rows.append(("Use IP protocol", "IPV4.useIPProt", None, None))
    if n.get("IPV4.useIPRouter") == "false":
        rows.append(("Default Gateway IP Addr", None, "0.0.0.0", None))
    for key, label in (("vLan.vlanTag", "VLAN settings: Use VLAN tag"), ("vLan.vlanId", "VLAN settings: VLAN ID"),
                       ("vLan.pcp", "VLAN settings: PCP"), ("vLan.vlanMode", "VLAN settings: VLAN Mode"),
                       ("MTUSettings.size", "MTU size settings: Size"),
                       ("MTUSettings.taggedFrame", "MTU size settings: Reduce for tagged frames")):
        rows.append((label, key, None, None))
    out = []
    for label, key, to, before in rows:
        if key is not None:
            if key not in n:
                continue
            to, before = n[key], bn.get(key)
        out.append({"param": f"IP interfaces > {label}", "from": _shown(label, before), "to": _shown(label, to)})
    return out


def _protocol_options(proto: str, ap, base_ap, settings: TeaX | None, baseline: TeaX | None) -> list[dict]:
    opts = ap.options.get(proto, {})
    before = base_ap.options.get(proto, {}) if base_ap is not None else {}
    slave = proto == "IEEE 1588" and opts.get("slave") == "true"
    out = []
    for key, label in _PORT_OPTIONS.get(proto, []):
        if key not in opts or (slave and label in _SLAVE_HIDDEN):
            continue
        val = opts[key]
        if label == "Clock type" and slave and val == "Ordinary Clock":
            val = "OC Slave Only"
        out.append({"param": f"Settings > {proto}: {label}", "from": _shown(label, before.get(key)),
                    "to": _shown(label, val)})
    if proto == "IEEE 1588" and settings is not None:  # writable options outside the protocol element
        seen = {lbl for _, lbl in _PORT_OPTIONS[proto]}
        base = {(st.path, st.name): st for st in baseline.settings} if baseline is not None else {}
        for st in settings.settings:
            if st.read_only or not st.values or st.name in seen or (slave and st.name in _SLAVE_HIDDEN):
                continue
            if not st.path.startswith(ap.module + " > ") or not st.path.endswith("> IEEE 1588"):
                continue
            b = base.get((st.path, st.name))
            out.append({"param": f"Settings > IEEE 1588: {st.name}",
                        "from": _shown(st.name, b.values.get(1) if b is not None else None),
                        "to": _shown(st.name, st.values[1])})
    return out


_IP_TIP = ("To type an IP address, clear the octet (Backspace), type its digits (the cursor moves on by itself) "
           "and click outside the field to commit; Tab only moves between octets.")

_SECTION_WHY = {
    "Network": "The IP interface gives the port its subnet; the VLAN and MTU groups and the IEEE 1588 (PTP) clock role "
               "decide whether sampled values and GOOSE arrive in time and whether merging unit and relay sample on "
               "the same time base.",
    "Communication": "Communication protocols carry station and process bus traffic: IEC 61850-8-1 for GOOSE and MMS, "
                     "9-2 for sampled values.",
    "Redundancy": "The redundancy protocol must match the network: PRP needs two separate LANs (A and B), "
                  "Line Mode uses the ports without redundancy.",
    "Service": "DIGSI and the Web UI are the engineering and browser access on this port; switch off what the "
               "site's security policy does not allow.",
}
_SECTION_TOPIC = {
    "Network": "IEEE 1588 PTP precision time protocol VLAN IP interface",
    "Communication": "Ethernet module IP address protocols IEC 61850 9-2",
    "Redundancy": "PRP redundancy protocol line mode",
    "Service": "DIGSI protocol Web UI access Ethernet port",
}


def _port_steps(dev: Device, ap, base_ap, settings: TeaX | None, baseline: TeaX | None) -> list[_Step]:
    """Steps for one Ethernet port, one per page group of DIGSI's Protocols editor."""
    ui = f"Project tree > {dev.name} > Protocols > {ap.module}; editor sidebar:"
    if ap.module.startswith("J:"):  # the onboard service port has only its IP interface
        return [_Step(
            STAGES[1], f"Set the Ethernet interface {ap.module}", f"{ui} IP interfaces",
            [{"param": "IP address", "from": None, "to": ap.ip}, {"param": "Subnetwork mask", "from": None, "to": ap.mask}],
            why="The onboard port J is the local DIGSI service port.", notes=_port_notes(ap),
            topic="Ethernet module IP address protocols", manual="digsi",
        )]
    by_sec: dict[str, list[str]] = {}
    for p in ap.protocols:
        by_sec.setdefault(_PORT_SECTION.get(p, "Communication"), []).append(p)
    steps = []

    # IP interfaces + Protocols > Network + Settings > IEEE 1588 (one stacked screenshot)
    net = _ip_interface(ap, base_ap)
    if "IPV4.dcpEnabled" in ap.network:
        net.append({"param": "Protocols > Network: DCP", "from": None, "to": _shown("", ap.network["IPV4.dcpEnabled"])})
    for proto in ("IEEE 1588", "SNTP", "SNMP"):
        net.append({"param": f"Protocols > Network: {proto}", "from": None,
                    "to": "on" if proto in ap.protocols else "off"})
    if "IEEE 1588" in ap.protocols:
        net += _protocol_options("IEEE 1588", ap, base_ap, settings, baseline)
    pages = "IP interfaces, Protocols > Network" + (", Settings > IEEE 1588" if "IEEE 1588" in ap.protocols else "")
    steps.append(_Step(
        STAGES[1], f"Set the Ethernet interface {ap.module}: IP interface and Network"
        + (" (IEEE 1588)" if "IEEE 1588" in ap.protocols else ""),
        f"{ui} {pages}", net, why=_SECTION_WHY["Network"],
        notes=" ".join(x for x in (_network_notes(ap), _port_notes(ap), _IP_TIP) if x),
        topic=_SECTION_TOPIC["Network"], manual="digsi",
    ))

    # Protocols > Communication + Settings > 9-2 Client
    comm = by_sec.get("Communication", [])
    if comm:
        ch = [{"param": f"Protocols > Communication: {p}", "from": None, "to": "on"} for p in comm]
        for p in comm:
            ch += _protocol_options(p, ap, base_ap, settings, baseline)
        extra = ", Settings > 9-2 Client" if "9-2 Client" in comm else ""
        steps.append(_Step(
            STAGES[1], f"Set the Ethernet interface {ap.module}: Communication ({', '.join(comm)})",
            f"{ui} Protocols > Communication{extra}", ch, why=_SECTION_WHY["Communication"],
            notes=_comm_notes(ap), topic=_SECTION_TOPIC["Communication"], manual="digsi",
        ))

    red = by_sec.get("Redundancy", [])
    steps.append(_Step(
        STAGES[1], f"Set the Ethernet interface {ap.module}: Redundancy ({red[0] if red else 'none'})",
        f"{ui} Protocols > Redundancy",
        [{"param": "Protocols > Redundancy: Protocols (drop-down: RSTP, PRP, HSR, Line Mode)", "from": "Line Mode",
          "to": red[0] if red else "none"}],
        why=_SECTION_WHY["Redundancy"],
        notes=(("With PRP both fibre ports of the module carry the same frames, one into LAN A and one into LAN B. "
                + ("For PTP both LANs must be topologically equal (same number of transparent clocks). "
                   if "IEEE 1588" in ap.protocols else "")
                if "PRP" in red else "") +
               ("HSR sends every frame both ways round the ring, so ring links carry sampled values twice; near "
                "60 % load reduce the MTU to 750 bytes and keep IP traffic (e.g. SNMP) out of the SV VLAN. "
                if "HSR" in red else "") +
               ("Confirm the prompt 'Change protocol selection (4106:000007)' with Yes; the Line Mode settings are "
                "discarded." if red and red[0] != "Line Mode"
                else "Line Mode is the default; nothing to change.")),
        topic=_SECTION_TOPIC["Redundancy"], manual="digsi",
    ))

    svc = by_sec.get("Service", [])
    if svc:
        steps.append(_Step(
            STAGES[1], f"Set the Ethernet interface {ap.module}: Service ({', '.join(svc)})",
            f"{ui} Protocols > Service",
            [{"param": f"Protocols > Service: {p}", "from": None, "to": "on"} for p in svc],
            why=_SECTION_WHY["Service"], topic=_SECTION_TOPIC["Service"], manual="digsi",
        ))
    return steps


def _summation_groups(dev: Device) -> set[str]:
    """Function groups fed by two or more process-bus current measuring points (current summation).
    On non-synchronized samples every function in such a group blocks (SIPROTEC 5 Process Bus manual, 7.2)."""
    count: dict[str, int] = {}
    for mp in dev.measuring_points:
        if mp.process_bus and mp.type == "Current":
            for g in mp.feeds:
                count[g] = count.get(g, 0) + 1
    return {g for g, n in count.items() if n >= 2}


def _fp_note(dev: Device) -> str:
    """Function points the process-bus functions take (SIPROTEC 5 Process Bus manual)."""
    protos = {p for a in dev.access_points for p in a.protocols}
    parts = []
    if "9-2 Client" in protos:
        parts.append("the process-bus client (current and voltage subscription) takes 100 function points")
    if "9-2 Merg.unit" in protos:
        parts.append("the merging-unit function (current and voltage publishing) takes 200 function points per "
                     "merging unit")
    return (" Check the product code carries enough function points: " + "; ".join(parts) + ".") if parts else ""


def _network_notes(ap) -> str:
    notes = []
    if ap.network.get("vLan.vlanTag") == "false":
        notes.append("Use VLAN tag is off, so VLAN ID, PCP and VLAN Mode are greyed out and do not apply.")
    o = ap.options.get("IEEE 1588", {})
    if o.get("slave") == "true":
        notes.append("This port is a PTP slave: it takes time from the grandmaster. With Slave only on, DIGSI hides "
                     "the clock priorities and Seamless changeover. Also set Time settings > Time protocol 1 = "
                     "IEEE 1588 on this port.")
    elif o.get("master") == "true":
        notes.append("This port can act as PTP grandmaster for the process bus. Only one grandmaster should win the "
                     "best-master election; the clock priorities decide it.")
    if "IEEE 1588" in ap.protocols and any(p.startswith("9-2") for p in ap.protocols):
        notes.append("On the process bus every switch or RedBox between grandmaster and this port must be a "
                     "peer-to-peer transparent clock to IEC 61850-9-3 or IEEE C37.238-2017.")
    if "IEEE 1588" in ap.protocols:
        notes.append("Protocols > Network lists DCP (on by default), SNTP, IEEE 1588 and SNMP: tick only IEEE 1588 "
                     "(the tick may show only after you click another row). Settings > IEEE 1588 appears after it is "
                     "ticked; ticking OC grandmaster-capable turns Slave only off. The values listed are what DIGSI shows by default for this clock role; change only "
                     "what differs.")
    return " ".join(notes)


def _comm_notes(ap) -> str:
    notes = []
    if any(p.startswith("9-2") for p in ap.protocols) and "IEC 61850-8-1" in ap.protocols:
        notes.append("DIGSI ticks IEC 61850-8-1 automatically (greyed) when a 9-2 protocol is selected.")
    if "9-2 Merg.unit" in ap.protocols:
        notes.append("9-2 Merg.unit has no settings page here; the stream is set in "
                     "the Merging-unit routing stream row > Properties > Settings.")
    return " ".join(notes)


_VISIBILITY = {"HideAll": "Hide all {x}", "ShowAll": "Show all {x}", "ShowAllCustomized": "Show all {x}",
               "": "Hide all {x} (customized)"}


def _iec_visibility_steps(dev: Device, base: Device | None) -> list[_Step]:
    """The IEC 61850 structure hides SIPROTEC extension data objects (e.g. XCBR.TripOpnCmd, RxPos1,
    TCircM) by default; a dataset or subscription that uses them needs them shown before the SCD is made."""
    st = dev.iec_structure
    if not st:
        return []
    want = {"SIPROTEC extensions": st.get("hideSiprotecExtensionsV2", ""), "settings": st.get("hideSettingsV2", "")}
    before = (base.iec_structure if base is not None else {}) or {}
    had = {"SIPROTEC extensions": before.get("hideSiprotecExtensionsV2", ""),
           "settings": before.get("hideSettingsV2", "")}
    show = lambda v, k: _VISIBILITY.get(v, v).format(x=k)
    ch = [{"param": f"Visibility of {k} in IEC 61850 structure",
           "from": show(had[k], k) if had[k] else f"default (Hide all {k}, with or without '(customized)')",
           "to": show(v, k)} for k, v in want.items() if v and v != had[k]]
    if not ch:
        return []
    return [_Step(
        "Settings", "Show the SIPROTEC extensions in the IEC 61850 structure",
        f"Project tree > {dev.name} > Settings > Device settings (the two rows at the top)", ch,
        why="With extensions hidden, data objects such as XCBR1.TripOpnCmd, ClsCmd, RxPos1, TCircM and TCoilM do "
            "not exist in the SCD, so the GOOSE datasets and subscriptions that use them cannot be built.",
        notes="Set this before creating the SCD in the IEC 61850 steps.",
        topic="visibility SIPROTEC extensions IEC 61850 structure", manual="digsi",
    )]


_HOMEPAGE_PORT = {"J": 8080, "E": 8081, "F": 8082, "N": 8083, "P": 8084}


def _test_support_step(settings: TeaX, dev: Device, scd: Scl | None, ied: str) -> list[_Step]:
    """A check of the device-wide test switches and GOOSE supervision, set on purpose rather than left as found."""
    by_internal = {st.internal: st for st in settings.settings if st.path.split(" > ")[0] == "General"}
    val = lambda k: _SETTING_DISPLAY.get(by_internal[k].values.get(1), by_internal[k].values.get(1)) if k in by_internal else None
    goose = scd is not None and any(x.subscriber == ied for x in scd.extrefs) or any(
        "GOOSE" in fg.name and "supervision" in fg.name.lower() or fg.name == "ComSupervision_GOOSE"
        for fg in dev.function_groups)
    process_bus = any("9-2" in p for ap in dev.access_points for p in ap.protocols)
    ch = [{"param": "Test support: Activate device test mode (91.150)", "from": None, "to": val("EnTestMod")},
          {"param": "Test support: Oper.bin.outp. under test (91.151)", "from": None, "to": val("RelBoOnTst")}]
    if process_bus or goose:
        ch.append({"param": "IEC 61850: LDevice Mod controllable (91.181)", "from": None, "to": val("LDModCtl")})
    if goose:
        ch.append({"param": "Enable GOOSE supervision (check box)", "from": None, "to": "ticked"})
    if all(c["to"] is None for c in ch):
        return []
    return [_Step(
        "Settings", "Check test support" + (" and GOOSE supervision" if goose else ""),
        f"Project tree > {dev.name} > Settings > Device settings > General (Test support and IEC 61850 rows)"
        + ("; Enable GOOSE supervision is a check box on the same page" if goose else ""),
        ch,
        why="Activate device test mode adds the IEC 61850 test bit to everything the device sends while in Test; "
            "Oper.bin.outp. under test decides whether functions in Test may operate relay outputs. "
            + ("LDevice Mod controllable lets a test client put one logical device into Test (V9.70 and later). "
               if process_bus or goose else "")
            + ("GOOSE supervision (LGOS) reports why a subscription is not accepted." if goose else ""),
        notes="Set these to what the site's test procedure needs; values listed are this project's. Turn test "
              "support off again after testing. Switch the device to Test before enabling IEC 61850 simulation, "
              "and the reverse when finishing."
              + (" GOOSE supervision needs IEC 61850 Edition 2 or later and firmware V7.80 or later; DIGSI ticks it "
                 "when the IEC 61850-8-1 protocol is added, so check it is still ticked after a TEA-X import."
                 if goose else ""),
        topic="test support activate device test mode binary outputs under test", manual="device",
    )]


def _homepage_steps(dev: Device) -> list[_Step]:
    """One check per Ethernet module on its homepage: link, time sync, and the GOOSE/SV it sees."""
    steps = []
    for ap in dev.access_points:
        slot = ap.module.split(":")[0]
        if not ap.ip or slot not in _HOMEPAGE_PORT or "ETH" not in ap.module:
            continue
        process_bus = any("9-2" in p for p in ap.protocols)
        has_ptp = any("1588" in p or "PTP" in p for p in ap.protocols) or "1588" in str(ap.options)
        url = f"http://{ap.ip}:{_HOMEPAGE_PORT[slot]}"
        ch = [{"param": "Homepage address", "from": None, "to": url},
              {"param": "Port link and settings", "from": None, "to": "link up, IP and protocols as configured"}]
        if has_ptp or process_bus:
            ch.append({"param": "PTP service status", "from": None, "to": "Locked, grandmaster as planned"})
        if process_bus:
            ch.append({"param": "SV streams and ConfigRev", "from": None, "to": "every subscribed stream received, ConfigRev matches the SCD"})
        steps.append(_Step(
            "Test and commissioning", f"Check port {ap.module} on the device homepage",
            f"Browser on the engineering PC > {url} (the module's IP address, port {_HOMEPAGE_PORT[slot]} for slot {slot})",
            ch,
            why="The homepage shows what the module really sees on the network, which DIGSI cannot: link state, "
                "time-sync lock and the streams it receives.",
            notes="The homepage must be switched on for this port in DIGSI under the port's protocol settings and "
                  "loaded into the device. Homepage ports: J 8080, E 8081, F 8082, N 8083, P 8084. Missed PTP "
                  "telegrams show as changing counters on the PTP page; the protection unit's own homepage shows "
                  "loss of synchronization. Switch the homepage off again if the site's security policy requires it.",
            topic="homepage Ethernet module web browser diagnosis", manual="digsi",
        ))
    return steps


def _appid(v: str | None) -> str | None:
    if not v:
        return v
    try:
        return f"{int(v, 16)} (= 0x{v.upper()})"
    except ValueError:
        return v


def _short_version(v: str) -> str:
    m = re.match(r"V?(\d+)\.(\d+)", v or "")
    return f"V{m.group(1)}.{m.group(2)}" if m else v


def _no_refs(query: str, doc: str) -> list[dict]:
    return []


def _changes_list(items) -> list[dict]:
    return [c for c in items if c.get("param") and (c.get("to") is not None or c.get("from") is not None)]


# Exported as read-only but chosen by the engineer (DIGSI greys it on the settings page): keep it in the guide.
_READONLY_KEEP: set[tuple[str, str]] = set()  # e.g. ("HzRtg", "General"); rated frequency has its own step

_SETTING_DISPLAY = {  # TEA-X enum value -> what DIGSI shows
    "UnitSI": "SI", "UnitUS": "US", "On": "on", "Off": "off",
    "IEEE1588": "IEEE 1588", "PortF": "port F", "PortE": "port E", "PortP": "port P", "PortN": "port N",
    "sbo-with-normal-security": "SBO w. normal secur.", "sbo-with-enhanced-security": "SBO w. enh. security",
    "direct-with-normal-security": "direct w. normal secur.",
    "direct-with-enhanced-security": "direct w. enh. security",
    "read/write": "read and write access",
}
_IO_NAMES = {"BinaryOutput": "binary outputs", "LED": "LEDs"}
_LOG_COLUMN = {"EventLog": "O (operational/event log)", "FaultLog": "F (fault log)"}


def _route_label(path: str) -> str:
    """Information routing shows protocol blocks of a communication module without the channel level."""
    parts = path.split(" > ")
    if len(parts) > 2 and parts[0][1:2] == ":" and parts[1].startswith("Channel "):
        del parts[1]
    return " > ".join(parts)

_DEVICE_LEVEL = {  # setting paths outside any function group -> DIGSI editor
    "General": "Device settings",
    "Device": "Device settings",
    "Localization": "Device settings",
    "Time managem.": "Time settings",
    "Time/Samp.syn.": "Time settings",
}


def _type_names(dev: Device) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """Instance names -> type-based names that survive renaming, e.g. "PCB101 PROT" -> "FGType_StandardUI#1"."""
    fgs: dict[str, str] = {}
    fns: dict[tuple[str, str], str] = {}
    count: dict[str, int] = defaultdict(int)
    for fg in dev.function_groups:
        count[fg.lib_type] += 1
        fgs[fg.name] = f"{fg.lib_type}#{count[fg.lib_type]}"
        fcount: dict[str, int] = defaultdict(int)
        for f in fg.functions:
            fcount[f.lib_type] += 1
            fns[(fg.name, f.name)] = f"{f.lib_type}#{fcount[f.lib_type]}"
    return fgs, fns


def setting_identity(st: Setting, dev: Device) -> str:
    """A setting's identity across two devices of the same type, independent of renamed groups and functions.

    visibleUniqueId changes with function instance numbers, so a blank device
    and a finished one rarely share ids for function settings.
    """
    fgs, fns = _type_names(dev)
    parts = st.path.split(" > ")
    if parts and parts[0] in fgs:
        head = [fgs[parts[0]]]
        rest = parts[1:]
        if rest and (parts[0], rest[0]) in fns:
            head.append(fns[(parts[0], rest[0])])
            rest = rest[1:]
        parts = head + rest
    return " > ".join(parts) + "/" + st.internal


_INSTANCE = re.compile(r"(FNType_[^#>/]+)#\d+")


def _first_instance(identity: str) -> str:
    """Same identity on the first instance of that function type: a new second CT takes its defaults from the first."""
    return _INSTANCE.sub(r"\1#1", identity)


def _baseline_index(baseline: TeaX, baseline_dev: Device | None) -> dict[str, Setting]:
    if baseline_dev is None:
        return baseline.by_key()
    out: dict[str, Setting] = {}
    for st in baseline.settings:
        out.setdefault(setting_identity(st, baseline_dev), st)
    return out


def _settings_steps(settings: TeaX, dev: Device, baseline: TeaX | None,
                    baseline_dev: Device | None = None) -> list[_Step]:
    """One step per DIGSI settings page: a function (or a function group's own block), or a device-level page."""
    fg_type = {fg.name: fg.lib_type for fg in dev.function_groups}
    fn_names = {(fg.name, f.name) for fg in dev.function_groups for f in fg.functions}
    fn_type = {(fg.name, f.name): f.lib_type for fg in dev.function_groups for f in fg.functions}
    base = _baseline_index(baseline, baseline_dev) if baseline else {}
    ident = (lambda st: setting_identity(st, dev)) if baseline_dev is not None else (lambda st: st.key)

    def base_of(st: Setting) -> Setting | None:
        i = ident(st)
        return base.get(i) or (base.get(_first_instance(i)) if baseline_dev is not None else None)

    bays = {b.name for b in dev.bays}
    pages: OrderedDict[str, list[Setting]] = OrderedDict()
    for st in settings.settings:
        if (st.read_only and (st.internal, st.path) not in _READONLY_KEEP) or not st.visible or not st.values or "/LLN0" in st.path:
            continue
        parts = st.path.split(" > ")
        if parts[0] in fg_type:
            page = " > ".join(parts[:2]) if len(parts) > 1 and (parts[0], parts[1]) in fn_names else parts[0]
        elif parts[0] in _DEVICE_LEVEL:
            page = _DEVICE_LEVEL[parts[0]]
        elif parts[0] in bays:
            page = parts[0]
        else:
            continue
        if baseline is not None:
            b = base_of(st)
            if b is not None and b.values == st.values:
                continue
        pages.setdefault(page, []).append(st)

    def rank(item):
        page = item[0]
        top = page.split(" > ")[0]
        if top in ("Device settings", "Time settings"):
            return 1
        t = fg_type.get(top, "")
        return _SETTING_ORDER.index(t) if t in _SETTING_ORDER else len(_SETTING_ORDER)

    steps: list[_Step] = []
    for page, items in sorted(pages.items(), key=rank):
        # settings blocks inside the page, e.g. Definite-T 1, Definite-T 2
        blocks: OrderedDict[str, list[Setting]] = OrderedDict()
        for st in items:
            rest = st.path.split(" > ")[len(page.split(" > ")):] if page.split(" > ")[0] in fg_type else st.path.split(" > ")[1:]
            blocks.setdefault(" > ".join(rest), []).append(st)
        changes: list[dict] = []
        ranges: list[str] = []
        off_blocks: list[str] = []
        for block, sts in blocks.items():
            mode = next((x for x in sts if x.internal == "Mod" or x.name == "Mode"), None)
            off = baseline is None and mode is not None and mode.values.get(1, "").lower() == "off"
            if off:
                off_blocks.append(block or "Mode")
            for st in ([mode] if off else sts):
                for g in sorted(st.values):
                    if g > 1 and st.values[g] == st.values.get(1):
                        continue
                    b = base_of(st)
                    before = b.values.get(g) if b is not None else None
                    label = f"{block}: {st.name}" if block and not fn_type.get(tuple(page.split(" > ")[:2])) == "FNType_PBMergingUnit" else st.name
                    c = {"param": label + (f" (group {g})" if g > 1 else ""),
                         "from": _SETTING_DISPLAY.get(before, before), "to": _SETTING_DISPLAY.get(st.values[g], st.values[g])}
                    if st.unit:
                        c["unit"] = st.unit
                    changes.append(c)
                if not off and st.minimum and st.maximum and st.type in ("INT", "FLOAT"):
                    ranges.append(f"{st.name} {st.minimum} to {st.maximum} {st.unit}".strip())
        if not changes:
            continue
        top = page.split(" > ")[0]
        func = page.split(" > ")[-1]
        notes = []
        if off_blocks:
            notes.append("Switched off here, other settings left at default: " + ", ".join(off_blocks) + ".")
        if any(c["param"].endswith("Time protocol 1") and c["to"] == "IEEE 1588" for c in changes):
            notes.append("After Time protocol 1 = IEEE 1588, DIGSI adds the port, channel and time-zone rows and "
                         "fills them itself; close and reopen the editor to see them, then check them against the list.")
        if fn_type.get(tuple(page.split(" > ")[:2])) == "FNType_PBMergingUnit":
            notes.append("Set the sampling rate before the SCD is created in the IEC 61850 steps. "
                         "4,800 Hz with 1 ASDU per frame is Siemens' recommendation (more fault tolerant); "
                         "IEC 61869-9 prefers 2 ASDU. Keep sampled-value traffic under 60 % of each process-bus "
                         "link. "
                         "This is one table row per stream; the same row is also editable in Merging-unit routing. "
                         "The VlanID column there is the stream's VLAN; the SCD's VLAN-ID for the SMV is set in the "
                         "System Configurator's Network tab.")
        if any(c["param"] == "Station name" for c in changes):
            notes.append("Set the Station name drop-down to User-defined first, then type the name.")
        if ranges:
            more = f" (and {len(ranges) - 6} more)" if len(ranges) > 6 else ""
            notes.append("Allowed ranges: " + "; ".join(ranges[:6]) + more + ".")
        steps.append(_Step(
            "Settings", f"Set {page}",
            _settings_ui(dev, page, top, fg_type, fn_type), changes,
            why=_why_settings(fg_type.get(top, "device" if top in _DEVICE_LEVEL.values() else ""), func),
            notes=" ".join(notes),
            topic=manual_topic(fn_type.get(tuple(page.split(" > ")[:2]), "") or fg_type.get(top, "") or top),
            manual="device",
        ))
    return steps


# DIGSI library type fragments -> words the manuals use for that function
_TOPICS = [
    ("Gnd_overcurrent", "overcurrent protection ground"),
    ("3ph_overcurrent", "overcurrent protection phases"),
    ("MUCurrent", "measuring point current 3-phase"),
    ("MeasPoint", "measuring point"),
    ("RECORDER", "fault recorder"),
    ("Breaker", "circuit breaker"),
    ("AccessControl", "user access control"),
    ("CentralLogging", "security log"),
    ("IntegrityCheck", "integrity"),
    ("SVSupervision", "sampled values supervision"),
    ("GOOSESupervision", "GOOSE supervision"),
    ("ComSupervision", "communication supervision"),
    ("PowerSystem", "power-system data"),
    ("OMV_Fund", "fundamental symmetrical components"),
    ("OMV_OpVal", "operational measured values"),
    ("ProMon", "process monitor"),
    ("Recording", "fault recorder"),
    ("Security", "security settings"),
    ("Device settings", "device settings"),
    ("Time settings", "time synchronization"),
    ("StandardUI", "function group voltage current 3-phase"),
]


def manual_topic(lib_type_or_name: str) -> str:
    for frag, words in _TOPICS:
        if frag.lower() in lib_type_or_name.lower():
            return words
    return lib_type_or_name


def _settings_ui(dev: Device, page: str, top: str, fg_type: dict, fn_type: dict) -> str:
    fn = fn_type.get(tuple(page.split(" > ")[:2]), "")
    if top in {b.name for b in dev.bays}:
        return f"Project tree > {dev.name} > Settings > {page} > General (the bay's own settings: mode and switching authority)"
    if fg_type.get(top) == "FGType_Security" and page == top:
        return f"Project tree > {dev.name} > Safety and security > Network access security"
    if fn == "FNType_PBMergingUnit":
        return (f"Project tree > {dev.name} > Merging-unit routing: select the {page.split(' > ')[-1]} stream row > "
                "Properties > Settings")
    if fg_type.get(top) in ("FGType_StandardUI", "FGType_Breaker_3pol", "FGType_UserDef"):
        return (f"Project tree > {dev.name} > Settings > {page} "
                "(DIGSI lists the group under its bay when one is assigned, e.g. Settings > Bay ... > group)")
    return f"Project tree > {dev.name} > Settings > {page}"


def _why_settings(fg_type: str, func: str) -> str:
    if fg_type == "FGType_PowerSystem":
        return "Power-system data (rated frequency, CT and VT ratings) scales every measurement and protection threshold, so it is set first."
    if fg_type == "FGType_StandardUI" and ("50" in func or "51" in func or "87" in func or "21" in func):
        return "Protection stage pickup and delay, coordinated with the protection study."
    if fg_type == "FGType_ComSupervision":
        return "Supervision tells the device which subscribed GOOSE and sampled-value streams to watch, so a lost stream blocks or alarms instead of failing silently."
    if fg_type == "FGType_Recording":
        return "Fault-record length and triggers decide what evidence you have after a fault."
    if fg_type == "device":
        return "Device-wide behaviour: station name, settings-group control, test mode, time zone and time synchronization."
    if fg_type == "FGType_Security":
        return "Access and logging settings required by the site's cyber-security policy."
    return ""


def _norm_path(path: str, dev: Device) -> str:
    fgs, fns = _type_names(dev)
    parts = path.split(" > ")
    if parts and parts[0] in fgs:
        head = [fgs[parts[0]]]
        if len(parts) > 1 and (parts[0], parts[1]) in fns:
            head.append(fns[(parts[0], parts[1])])
            return " > ".join(head + parts[2:])
        return " > ".join(head + parts[1:])
    return path


def _route_identity(r, dev: Device) -> tuple[str, str, str]:
    return (_norm_path(r.path, dev), r.signal, r.target)


_STANDARD_FGS = ("FGType_BinaryIO", "FGType_Recording", "FGType_Security", "FGType_PowerSystem")


_AUTO_FGS = {
    "FGType_ComSupervision": "DIGSI creates the Com. supervision group with its GOOSE and SV supervision functions "
                             "when the device subscribes to GOOSE or sampled values.",
}
_SWITCH_FGS = {"FGType_Switch", "FGType_Disconnector"}


def _bay_steps(dev: Device, base: Device | None) -> list[_Step]:
    """Bays group function groups (circuit breaker, protection) into one feeder; the bay's LD prefix
    (e.g. Bay2_) appears in every IEC 61850 reference of the groups inside it."""
    have = {b.name for b in base.bays} if base is not None else set()
    out = []
    for b in dev.bays:
        if b.name in have:
            continue
        ch = [{"param": "Bay", "from": None, "to": f"{b.name} ({b.lib_type.replace('AomBayType_', '')})"}]
        if b.original_name and b.original_name != b.name:
            ch.append({"param": f"Rename bay {b.original_name}", "from": b.original_name, "to": b.name})
        ch += [{"param": "Function group in bay", "from": None, "to": g} for g in b.groups]
        out.append(_Step(
            STAGES[2], f"Create the bay {b.name} and move its function groups into it",
            (f"Drag {_lib(dev)} > Bay > Bay onto "
             f"the device, rename it (F2); then in the project tree drag {', '.join(b.groups)} onto the bay (this "
             "makes a copy) and delete the device-level originals (right-click > Delete > Yes)"),
            ch,
            why="The bay holds the breaker and protection of one feeder; its switching-authority settings and the "
                "IEC 61850 logical-device names (Bay<n>_...) come from it.",
            notes=("Groups cannot be moved into a bay: dragging in the single-line block does nothing and Cut is "
                   "greyed out, so copy them in the tree and delete the originals. The copies lose their "
                   "measuring-point connections (<None>); the function-group connections are made again in the "
                   "measuring-point steps. Do this before renaming or changing the groups, so the later steps "
                   "work on the copies. "
                   "Create the bay before the IEC 61850 steps: the logical devices of the groups inside it get the "
                   "bay's instance number as prefix (Bay<n>_CB1), and GOOSE and SV references use those names. "
                   + (f"The finished project's bay is instance {b.original_name.split()[-1]} ({b.original_name}); a "
                      "new project's first bay is Bay 1, so its references read Bay1_ instead. That is fine as long "
                      "as the IEC 61850 steps are built after this one." if b.original_name else "")),
            topic="bay single-line configuration function group", manual="digsi",
        ))
    return out


def _user_block_steps(dev: Device, base: Device | None) -> list[_Step]:
    have = {(u.group, u.name) for u in base.user_blocks} if base is not None else set()
    out = []
    for u in dev.user_blocks:
        if (u.group, u.name) in have:
            continue
        sigs = [x for x in u.signals if x.internal not in ("Beh", "Health", "NamPlt", "Mod")]
        ch = [{"param": "User-defined function block", "from": None,
               "to": f"{u.name} (LN class {u.ln_class})" if u.ln_class != "USER" else u.name}]
        for x in sigs:
            src = f", source {', '.join(x.sources)}" if x.sources else ""
            ch.append({"param": f"Signal {x.name}", "from": None, "to": f"{x.kind}, data object {x.internal}{src}"})
        where = f"the {u.group} group" if u.group else "the device level"
        out.append(_Step(
            STAGES[2], f"Add the user-defined function block {u.name} to {where}",
            (f"Drag Libraries > Global DIGSI 5 Library > Types > User-defined functions > User-defined function "
             f"block onto Project tree > {dev.name} > Settings" + (f" > {u.group}" if u.group else "") +
             " (dropping on the single-line block does nothing), rename it; drag each signal from Types > "
             "User-defined functions > User-defined signals onto the block"),
            ch,
            why="User-defined blocks carry signals the template has no function for, e.g. a breaker position "
                "published by a merging unit, or function-key commands.",
            notes=("Rename each signal (Properties > Name) and set its data object in Properties > IEC 61850 name. "
                   + (f"Set the LN class {u.ln_class} in {dev.name} > IEC 61850 structure > the group's LD > USER1 > "
                      "Properties > Class. " if u.ln_class and u.ln_class != "USER" else "")
                   + ("External signals are inputs written by a GOOSE subscription, not by a binary input. "
                      if any("external" in x.kind for x in sigs) else "")
                   + "Add new FG/FN/FB in the Information routing matrix is greyed out; use the drag instead."),
            topic="user-defined function block signals", manual="digsi",
        ))
    return out


def _breaker_path(dev: Device) -> str:
    g = next((g for g in dev.function_groups if g.lib_type == "FGType_Breaker_3pol"), None)
    if g is None:
        return "the circuit-breaker group"
    return f"{g.bay} > {g.name}" if g.bay else g.name


def _added_signal_steps(dev: Device, base: Device | None) -> list[_Step]:
    """User-defined signals added to existing blocks (e.g. an SPC in the device's General block) and
    display pages, compared with the template."""
    have = {(p, x.name) for p, x in base.added_signals} if base is not None else set()
    now = {(p, x.name) for p, x in dev.added_signals}
    out = []
    pages_new = [x.name for p, x in dev.added_signals if p == "Display pages" and (p, x.name) not in have]
    pages_gone = sorted(n for p, n in have if p == "Display pages" and (p, n) not in now)
    if pages_new or pages_gone:
        out.append(_Step(
            STAGES[2], "Set up the display pages",
            (f"Project tree > {dev.name} > Display pages: double-click Add new display page (creates Page_1), rename "
             "it with F2; right-click a page > Delete > Yes"),
            [{"param": f"Delete display page {n}", "from": n, "to": "right-click > Delete > Yes"} for n in pages_gone] +
            [{"param": "Add display page", "from": None, "to": n} for n in pages_new],
            why="Display pages are what the operator sees on the device front panel.",
            notes="The TEA-X lists the pages but not their drawing. To copy the drawings, export them from the "
                  "finished project with Export > 'DSP5 - Display pages of single device' and import that file.",
            topic="display page add", manual="digsi",
        ))
    sigs = [(p, x) for p, x in dev.added_signals if p != "Display pages" and (p, x.name) not in have]
    gone = sorted((p, n) for p, n in have if p != "Display pages" and (p, n) not in now)
    if sigs or gone:
        out.append(_Step(
            STAGES[2], "Add and remove user-defined signals in existing blocks",
            (f"Project tree > {dev.name} > Information routing: drag the signal from Libraries > Global DIGSI 5 "
             "Library > Types > User-defined functions > User-defined signals onto the block; right-click a signal "
             "> Delete to remove it"),
            [{"param": f"{p}: add {x.name}", "from": None,
              "to": f"{x.kind}, IEC 61850 name {x.internal}" + (", control model direct w. normal secur. (default)"
                                                                 if x.kind.endswith("(SPC)") else "")}
             for p, x in sigs] +
            [{"param": f"{p}: delete {n}", "from": n, "to": "right-click > Delete > Yes"} for p, n in gone],
            why="Signals the template has no function for, for example a SCADA on/off switch, are user-defined "
                "signals in an existing block.",
            notes=(("A deleted signal may still feed a CFC chart of the same name under Charts; delete that chart "
                    "too, or the consistency check reports a chart input without a signal. ") if gone else "") +
                  "The library item names for controllable signals are given by data-object type; pick the item "
                  "whose name ends in the type shown.",
            topic="user-defined signal single-point controllable", manual="digsi",
        ))
    return out


def _external_signal_steps(dev: Device, base: Device | None) -> list[_Step]:
    """External signals are GOOSE receive points added to an existing function (e.g. the breaker's XCBR)."""
    have = {x.internal for x in base.external_signals} if base is not None else set()
    in_blocks = {x.internal for u in dev.user_blocks for x in u.signals}
    new = [x for x in dev.external_signals if x.internal not in have and x.internal not in in_blocks]
    if not new:
        return []
    by_ln: dict[str, list] = defaultdict(list)
    for x in new:
        path = dev.external_paths.get(x.internal, "")
        by_ln["/".join(path.split("/")[1:3]) or "?"].append(x)
    out = []
    for ln, xs in by_ln.items():
        out.append(_Step(
            STAGES[2], f"Add the external GOOSE receive signals to the circuit breaker ({ln.split('/')[-1]})",
            (f"Project tree > {dev.name} > Information routing > {_breaker_path(dev)}: right-click Circuit break. > "
             "Add new signal > tab External; then Properties > Details > 'IEC 61850 name:'"),
            [{"param": f"External signal {x.name}", "from": None,
              "to": f"{x.kind.replace('External Signals > ', '').replace(' (from GOOSE)', '')}, IEC 61850 name {x.internal}"}
             for x in xs],
            why="A GOOSE subscription needs a receiving signal in the subscriber; external signals are those "
                "receive points, and they appear as data objects of the logical node in the SCD.",
            notes="Set the count with the spinner (typing in the box gave wrong counts). Without these signals the "
                  "GOOSE subscription step has no destination to drop on.",
            topic="external signal GOOSE receive add new signal", manual="digsi",
        ))
    return out


def _consistency_steps(dev: Device, base: Device | None) -> list[_Step]:
    """Deleting measuring points and copying groups into a bay leaves charts, breaker links and display-page
    values pointing at nothing; DIGSI refuses the export until they are cleared."""
    if base is None:
        return []
    mp_types = {"FNType_MUVoltage_3ph", "FNType_MUCurrent_3ph", "FNType_MUVoltage_1ph", "FNType_MUCurrent_1ph"}
    now_types = [f.lib_type for g in dev.function_groups if g.lib_type == "FGType_PowerSystem" for f in g.functions]
    gone = [f.name for g in base.function_groups if g.lib_type == "FGType_PowerSystem" for f in g.functions
            if f.lib_type in mp_types and f.lib_type not in now_types]
    bays = [b for b in dev.bays if b.name not in {x.name for x in base.bays}]
    if not gone and not bays:
        return []
    ch = []
    if gone:
        ch.append({"param": "Charts > Group warning", "from": None,
                   "to": f"remove the inputs from {', '.join(gone)}"})
    for b in bays:
        prot = [g for g in b.groups if any(x.name == g and x.lib_type == "FGType_StandardUI" for x in dev.function_groups)]
        brk = [g for g in b.groups if any(x.name == g and x.lib_type == "FGType_Breaker_3pol" for x in dev.function_groups)]
        if prot and brk:
            ch.append({"param": "Function-group connections > protection <-> circuit breaker", "from": None,
                       "to": f"{prot[0]} -> {brk[0]}: X"})
    ch.append({"param": "Display pages", "from": None,
               "to": "open each page and delete analog values that no longer have a signal"})
    ch.append({"param": "Edit > Run advanced consistency check and function-charts (CFC) compilation", "from": None,
               "to": "Inconsistencies tab empty"})
    return [_Step(
        STAGES[5], "Clear the inconsistencies before the IEC 61850 steps",
        f"Project tree > {dev.name}: Charts, Function-group connections, Display pages; then Edit menu", ch,
        why="Deleted measuring points and groups copied into a bay leave charts, links and display values without "
            "a signal; DIGSI refuses the TEA-X export and the station export while these remain.",
        topic="consistency check CFC compilation inconsistency", manual="digsi",
    )]


def _cleanup_steps(dev: Device, base: Device | None) -> list[_Step]:
    """Deleting switch function groups leaves CFC interlocking charts and display-page objects behind,
    and DIGSI refuses the TEA-X export while those inconsistencies remain."""
    if base is None:
        return []
    present = {g.lib_type for g in dev.function_groups}
    gone = [g.name for g in base.function_groups if g.lib_type in _SWITCH_FGS
            and sum(1 for x in dev.function_groups if x.lib_type == g.lib_type) <
            sum(1 for x in base.function_groups if x.lib_type == g.lib_type)]
    if not gone:
        return []
    return [_Step(
        STAGES[2], "Clean up the charts and display pages after deleting the switches",
        f"Project tree > {dev.name} > Charts > Interlocking (right-click > Delete), then open "
        f"{dev.name} > Display pages once (only the pages that stay) and save",
        [{"param": "Deleted groups", "from": None, "to": ", ".join(gone)},
         {"param": "Inconsistencies window", "from": None, "to": "empty"}],
        why="The template's interlocking chart and display page still point at the deleted switches; DIGSI "
            "refuses the TEA-X export and the load while these inconsistencies remain.",
        topic="CFC chart interlocking display page inconsistency", manual="digsi",
    )]


_LIB_FOLDER = {"6MU85": "Merging Unit > 6MU85 Merging unit", "7SX85": "Universal devices > 7SX85 Universal device"}


def _lib(dev: Device) -> str:
    return "Libraries > Global DIGSI 5 Library > Types > " + _LIB_FOLDER.get(dev.device_type, f"the {dev.device_type} folder")


_FG_LABEL = {"FGType_UserDef": "user-defined function group (Libraries > Global DIGSI 5 Library > Types > "
                                "User-defined functions > User-defined function group)",
             "FGType_StandardUI": "VI 3ph", "FGType_Breaker_3pol": "Circuit breaker"}


def _fg_label(fg) -> str:
    return f"{fg.name} ({_FG_LABEL.get(fg.lib_type, fg.lib_type.replace('FGType_', ''))})"


def _function_steps(dev: Device, base: Device | None) -> list[_Step]:
    fgs, fns = _type_names(dev)
    ui = (f"Project tree > Single-line configuration (expand the {dev.name} block); new functions from "
          f"Libraries > Global DIGSI 5 Library > Types; rename in Properties > Details > Name")
    why_add = ("Functions come from the global DIGSI 5 library; add only what the application needs, "
               "because each one costs function points.")
    steps: list[_Step] = []
    if base is not None:
        bfgs, bfns = _type_names(base)
        b_fg_by_id = {v: k for k, v in bfgs.items()}
        b_fn_by_id = {(bfgs[g], v): n for (g, n), v in bfns.items()}
    for fg in dev.function_groups:
        if fg.lib_type == "FGType_ComModule":
            continue
        fid = fgs[fg.name]
        ch: list[dict] = []
        if base is None:
            if fg.lib_type in _STANDARD_FGS and not fg.renamed and not any(f.renamed for f in fg.functions):
                continue
            if fg.lib_type not in _STANDARD_FGS:
                ch.append({"param": "Function group", "from": None, "to": f"{fg.name} ({fg.lib_type.replace('FGType_', '')})"})
            ch += [{"param": "Function", "from": None, "to": f.name} for f in fg.functions if not f.renamed]
            ch += [{"param": f"Rename {f.original_name}", "from": f.original_name, "to": f.name}
                   for f in fg.functions if f.renamed]
        else:
            bname = b_fg_by_id.get(fid)
            if bname is None:
                ch.append({"param": "Function group", "from": None, "to": _fg_label(fg)})
            elif bname != fg.name:
                ch.append({"param": f"Rename function group {bname}", "from": bname, "to": fg.name})
            kept = set()
            for f in fg.functions:
                bfn = b_fn_by_id.get((fid, fns[(fg.name, f.name)])) if bname else None
                if bfn is None:
                    ch.append({"param": "Add function", "from": None,
                               "to": f"{f.name} (library type {f.lib_type.replace('FNType_', '')})"})
                else:
                    kept.add(bfn)
                    if bfn != f.name:
                        ch.append({"param": f"Rename function {bfn}", "from": bfn, "to": f.name})
            if bname:
                bfg = next(g for g in base.function_groups if g.name == bname)
                ch += [{"param": f"Delete function {f.name}", "from": f.name, "to": "right-click > Delete > Yes"}
                       for f in bfg.functions if f.name not in kept]
                have_blocks = {t for _, t in fg.blocks}
                ch += [{"param": f"Delete function block {n}", "from": n, "to": "right-click > Delete > Yes"}
                       for n, t in bfg.blocks if t not in have_blocks]
        if ch and fg.lib_type == "FGType_PowerSystem":
            for c in ch:
                if c["param"] == "Add function":
                    c["param"], c["to"] = "Add (3-phase, Count 1), then rename to", c["to"].split(" (library type")[0]
                elif c["param"].startswith("Rename function "):
                    c["param"] = "Rename " + c["param"][len("Rename function "):]
                elif c["param"].startswith("Delete function "):
                    c["param"] = "Delete " + c["param"][len("Delete function "):]
            steps.append(_Step(
                STAGES[2], "Set up the measuring points (Power system)",
                (f"Project tree > {dev.name} > Measuring-points routing, tabs Current- and Voltage-measuring points: "
                 "select a row, F2, Ctrl+A, type the new name, Enter; Add new > type 3-phase, Count 1 > OK; "
                 "right-click > Delete > Yes"),
                ch, why="Measuring points are the device's CT and VT inputs (or process-bus streams); name them "
                        "after what they measure and delete the ones the application does not use.",
                notes="The Single-line block does not show measuring points. A new row stays red until it is "
                      "routed in the measuring-point steps.",
                topic="measuring point add rename current voltage", manual="digsi"))
            continue
        if ch and fg.lib_type in _AUTO_FGS:
            steps.append(_Step(STAGES[2], f"Check the {fg.name} function group",
                               f"Project tree > {dev.name} > Information routing > {fg.name} (it is not shown under "
                               "Settings or in the single-line block)", ch,
                               why=_AUTO_FGS[fg.lib_type], notes="Do not add it by hand: DIGSI creates it as soon as "
                               "9-2 Client or 9-2 Merg.unit is ticked.", topic="function group library add function", manual="digsi"))
        elif ch:
            notes = []
            if any(c["param"].startswith("Rename function group") for c in ch):
                notes.append(f"Rename a group in Project tree > {dev.name} > Settings > group, F2, Ctrl+A, type, "
                             "Enter (F2 in the Single-line block selects the device instead).")
            if any(c["param"].startswith("Delete function") for c in ch):
                notes.append("Delete in the Single-line block: expand the group, right-click the function > "
                             "Delete > Yes.")
            if any(c["param"] == "Function group" for c in ch):
                notes.append(("Drag Libraries > Global DIGSI 5 Library > Types > User-defined functions > "
                              "User-defined function group" if fg.lib_type == "FGType_UserDef" else
                              f"Drag the group from {_lib(dev)} (e.g. FG Voltage/current 3ph > VI 3ph)") +
                             f" onto Project tree > {dev.name} > Settings (dropping it on the single-line block does "
                             "nothing), then rename it with F2. Functions that come with the group need no adding.")
            steps.append(_Step(STAGES[2], f"Set up the {fg.name} function group", ui, ch, why=why_add,
                               notes=" ".join(notes), topic="function group library add function", manual="digsi"))
    if base is not None:
        present = set(fgs.values())
        gone = [g for g in base.function_groups if g.lib_type != "FGType_ComModule" and bfgs[g.name] not in present]
        if gone:
            names = [g.name for g in gone]
            back = [n for n in names if n in fgs]
            steps.append(_Step(
                STAGES[2], ("Delete the " + names[0] + " function group") if len(names) == 1 else
                ("Delete the function groups " + ", ".join(names[:-1]) + " and " + names[-1]),
                (f"Project tree > Single-line configuration (expand the {dev.name} block): right-click the group > "
                 "Delete > Yes"),
                [{"param": f"Delete function group {n}", "from": n, "to": "right-click > Delete > Yes"} for n in names],
                why="The template adds groups the application does not use; removing them frees function points and keeps the routing matrix readable.",
                notes=(f"A new {', '.join(back)} of another type replaces it in the next steps. " if back else "") +
                      "Function-group connections shows a red marker until the measuring points are routed again.",
                topic="delete function group", manual="digsi"))
    return [x for x in steps if x.action.startswith("Delete")] + [x for x in steps if not x.action.startswith("Delete")]


def derive(
    settings: TeaX,
    dev: Device,
    *,
    baseline: TeaX | None = None,
    baseline_dev: Device | None = None,
    scd: Scl | None = None,
    ied: str = "",
    refs: RefFinder = _no_refs,
    ref_overrides: dict[str, list[dict]] | None = None,
    session_id: str = "",
    title: str = "",
    template_name: str = "",
) -> dict:
    ied = ied or dev.name
    steps: list[_Step] = []

    # 1. device
    steps.append(_Step(
        STAGES[0], f"Add a {dev.device_type} to the project from its product code",
        "Project tree > Add new device",
        [{"param": "Product code", "from": None, "to": dev.product_code},
         {"param": "Application template", "from": None,
          "to": template_name or f"{dev.app_template} (DIGSI lists templates by display name only)"},
         {"param": "Configuration", "from": None, "to": _short_version(dev.app_version)},
         {"param": "Communication configuration", "from": None, "to": _short_version(dev.app_version)}],
        why="The product code fixes the hardware and the function points available; the application template decides which function groups DIGSI creates for you.",
        notes=("DIGSI proposes the newest configuration version; if it is newer than the device firmware's driver, "
               "OK stays blocked with 'No configuration available. Install a device driver (DDD)'. Pick the "
               "configuration listed here." + _fp_note(dev)),
        topic="add new device product code", manual="digsi",
    ))

    steps.append(_Step(
        STAGES[0], "Name the device and its IEC 61850 name",
        (f"Project tree > {dev.device_type} (the new device) > Device information, tab Device information, "
         "section General"),
        [{"param": "Name", "from": dev.device_type, "to": dev.name},
         {"param": "IEC 61850 name", "from": "SIP", "to": ied if scd is not None and ied in scd.ieds else None},
         {"param": "IEC edition (check)", "from": None, "to": (scd.edition if scd is not None else None)}],
        notes=("The new device is created as its type with IEC 61850 name SIP; rename both here. Select the whole "
               "field (Ctrl+A) before typing, or the text is appended."),
        why="The IEC 61850 name becomes the IED name in the SCD file and in every GOOSE and SV reference; it must start with a letter and contain only letters, digits and underscores.",
        topic="device information IEC 61850 name edition", manual="digsi",
    ))

    hz = next((x for x in settings.settings if x.internal == "HzRtg" and x.path == "General" and x.values), None)
    hz_before = next((x.values.get(1) for x in baseline.settings
                      if x.internal == "HzRtg" and x.path == "General"), None) if baseline is not None else None
    if hz is not None and hz.values.get(1) != hz_before:
        steps.append(_Step(
            STAGES[0], "Set the rated frequency",
            f"Project tree > {dev.name} > Settings > Device settings > General > Device: 91.101 Rated frequency",
            [{"param": "Rated frequency", "from": hz_before, "to": hz.values.get(1)}],
            why="Every CT and VT measuring point takes over the device's rated frequency when it is routed, so it "
                "is set before any measuring point is touched.",
            notes="Drop-down 50 Hz / 60 Hz.",
            topic="rated frequency device settings", manual="digsi",
        ))

    # 2. hardware and Ethernet
    hw = [{"param": "Module", "from": None, "to": m.type} for m in dev.modules]
    hw += [{"param": f"Plug-in module, port {p}", "from": None, "to": t} for m in dev.modules for p, t in m.parts]
    steps.append(_Step(
        STAGES[1], "Check the hardware modules and plug-in communication modules",
        (f"Project tree > {dev.name} > Hardware > Device view (modules); "
         f"{dev.name} > Protocols lists the Ethernet ports"), hw,
        notes="The product code already builds this hardware; nothing to change. DIGSI numbers positions in the "
              "device view (1 = base module with its plug-in modules, 3 and up = expansion modules).",
        why="The hardware view must match the device on the bench, or the configuration cannot be loaded.",
        topic="hardware and protocols plug-in module", manual="digsi",
    ))
    base_aps = {a.module: a for a in baseline_dev.access_points} if baseline_dev is not None else {}
    for ap in dev.access_points:
        steps += _port_steps(dev, ap, base_aps.get(ap.module), settings, baseline)

    # 3. functions (matched by library type and instance order, so renames are recognised)
    fn_steps = _function_steps(dev, baseline_dev)
    n_del = sum(1 for x in fn_steps if x.action.startswith("Delete"))
    steps += fn_steps[:n_del] + _cleanup_steps(dev, baseline_dev) + _bay_steps(dev, baseline_dev) + fn_steps[n_del:]
    steps += _user_block_steps(dev, baseline_dev)
    steps += _external_signal_steps(dev, baseline_dev)
    steps += _added_signal_steps(dev, baseline_dev)

    # 4. measuring points
    summed = _summation_groups(dev)
    for mp in dev.measuring_points:
        src = "process bus (subscribed sampled values)" if mp.process_bus else ", ".join(f"{c} {t}" for c, t in mp.terminals)
        ch = [{"param": "Measuring point", "from": None, "to": f"{mp.name}: {mp.type}, {mp.connection}"},
              {"param": "Source", "from": None, "to": src}]
        ch += [{"param": "Connected to function group", "from": None, "to": fg} for fg in mp.feeds]
        how = (f"Project tree > {dev.name} > Measuring-points routing: " +
               ("row " + mp.name + " > PB client 'Receive' cell > right-click > X (Routed)" if mp.process_bus else
                "right-click each terminal cell and pick the phase (I A, I B, I C, IN)") +
               (f"; then {dev.name} > Function-group connections > Measuring points <-> Function group: "
                "right-click the group's I 3ph cell > X (routed)" if mp.feeds else ""))
        steps.append(_Step(
            STAGES[3], f"Route measuring point {mp.name}" + (" and connect it to its function groups" if mp.feeds else ""),
            how, ch,
            notes=(("The cell shows 'Source not configured in system configurator' until the SV subscription is "
                    "made. " if mp.process_bus else "") +
                   ("".join(f"{g} sums two or more process-bus current measuring points, so if the samples lose "
                            "time synchronization every function in that group blocks, not only directional "
                            "and differential ones; keep the PTP grandmaster redundant. "
                            for g in mp.feeds if g in summed) if mp.process_bus and mp.type == "Current" else "") +
                   ("Groups copied into a bay lost their connections, so connect them here. "
                    if any(g.bay and g.name in mp.feeds for g in dev.function_groups) else
                    "Connections the template already has need no change.")),
            why=("A process-bus measuring point gets its samples from a merging unit instead of the device's own CT inputs."
                 if mp.process_bus else "The measuring point ties physical CT/VT terminals to the functions that use them."),
            topic="measuring point routing function group connections", manual="device",
        ))
    for st in dev.mu_streams:
        steps.append(_Step(
            STAGES[3], f"Publish {st.name} on port {st.port}",
            (f"Project tree > {dev.name} > Merging-unit routing (appears once 9-2 Merg.unit is ticked): on the "
             f"{st.name} row right-click each measuring-point cell > X (Routed)"), [
                {"param": "Stream", "from": None, "to": f"{st.name} ({st.stream_type})"},
                *({"param": "Measuring point in stream", "from": None, "to": s} for s in st.sources),
            ],
            why="The merging unit sends these measuring points as IEC 61869-9 sampled values on the process bus.",
            notes=("In the stream settings check the direction of IN for each 3-phase measuring point: the subscriber "
                   "must use the same convention (+3I0 is the default for new streams; projects upgraded from below "
                   "V08.80 keep -3I0). Size the port with `siprotec knowledge sv-load`: sampled values at most 60 % "
                   "of the link."),
            topic="merging unit sampled values stream", manual="device",
        ))

    # 5. settings
    steps += _settings_steps(settings, dev, baseline, baseline_dev)
    steps += _iec_visibility_steps(dev, baseline_dev)
    steps += _test_support_step(settings, dev, scd, ied)

    # 6. routing
    base_routes = {_route_identity(r, baseline_dev) for r in baseline_dev.routings} if baseline_dev else set()
    base_prefixes = {_first_instance(" > ".join(p[0].split(" > ")[:2])) for p in base_routes}
    by_target: dict[str, list] = defaultdict(list)
    for r in dev.routings:
        if baseline_dev is not None:
            rid = _route_identity(r, dev)
            prefix = _first_instance(" > ".join(rid[0].split(" > ")[:2]))
            if prefix not in base_prefixes and r.target not in _IO_NAMES:
                continue  # function added in this project: DIGSI routes its signals by default
            if rid not in base_routes and (_first_instance(rid[0]), rid[1], rid[2]) not in base_routes:
                by_target[r.target].append(r)
        elif r.target in _ROUTING_TARGETS_NO_BASELINE:
            by_target[r.target].append(r)
    for target, rs in by_target.items():
        steps.append(_Step(
            STAGES[5], (f"Route signals to the {_IO_NAMES[target]}" if target in _IO_NAMES else
                        f"Check the routing to the {target}" if baseline_dev is not None else
                        f"Route signals to the {target}"),
            (f"Project tree > {dev.name} > Information routing, column Destination > {_IO_NAMES[target]}: "
             "right-click the cell of the listed output > the letter in brackets (U = unlatched, L = latched, "
             "NT = unlatched with fault-display reset)" if target in _IO_NAMES else
             f"Project tree > {dev.name} > Information routing, column Destination > Logs > "
             f"{_LOG_COLUMN.get(target, target)} (collapse the Source, Binary output and LED groups to bring "
             "Logs into view)"),
            [{"param": f"{_route_label(r.path)} > {r.signal}", "from": None, "to": "X"} for r in rs],
            why="Routing decides which indications are logged, so commissioning and fault analysis have what they need.",
            notes=("" if target in _IO_NAMES else
                   "DIGSI routes these itself when the measuring point, function or protocol is added; check that "
                   "column O of the log has an X for each, and route by hand only what is missing.")
            if baseline_dev else "",
            topic=f"information routing {target}", manual="digsi",
        ))

    steps += _consistency_steps(dev, baseline_dev)

    # 7. IEC 61850 / process bus. Order and menu paths follow the DIGSI 5 GOOSE and
    # merging-unit procedures: create the station, assign devices, create the SCD,
    # engineer GOOSE/SMV in the System Configurator, then import back into DIGSI.
    cfg = "IEC 61850 System Configurator"
    if dev.iec_station:
        steps.append(_Step(
            STAGES[6], f"Create {dev.iec_station} and assign {dev.name}",
            (f"Project tree > IEC 61850 stations > Add new station; select {dev.iec_station}, move {dev.name} from "
             "Available devices to Assigned devices (>>), then Properties > Details > "
             "Create new IEC 61850 station description (SCD)"),
            [{"param": "IEC 61850 station", "from": None, "to": dev.iec_station},
             {"param": "IEC edition", "from": None, "to": (scd.edition if scd is not None else None)},
             {"param": "Assigned device", "from": None, "to": dev.name}],
            why="Only devices assigned to an IEC 61850 station can exchange GOOSE and sampled values; the SCD file is what the System Configurator edits.",
            notes=("Finish all device steps of both devices first: if a device is changed and exported to the "
                   "System Configurator again, its GOOSE addresses, datasets and subscriptions there are removed "
                   "and must be redone. "
                   "If the station already exists (made in the other device's guide), skip Add new station and only "
                   "assign this device: '>' moves the selected device, '>>' moves all. DIGSI proposes the newest "
                   "edition (2.2 in V11) under Properties > Details > IEC Edition; set the edition listed here "
                   "before creating the SCD. Saving the SCD opens the IEC 61850 System Configurator."),
            topic="IEC 61850 station add device", manual="digsi",
        ))
    if scd is not None:
        published = [cb for cb in scd.control_blocks if cb.ied == ied]
        for cb in published:
            a = cb.address
            tab = "GOOSE" if cb.kind == "GOOSE" else "SMV"
            how = (f"{cfg} > GOOSE: drag the first data object from Source catalog ({cb.ied} > logical node) onto the "
                   "station row (this creates the GOOSE application and dataset), then drag the rest onto the "
                   "DataSet row. Addresses: select the dataset row > Properties > Configuration > '...' > "
                   "Default_subnet row (Application number in decimal, MAC address)"
                   if tab == "GOOSE" else
                   f"{cfg} > SMV: check the stream the merging unit publishes (defined in DIGSI under "
                   "Protocols > 9-2 Merg.unit and Merging-unit routing > stream row > Properties > Settings). Addresses: select the dataset row > "
                   "Properties > Configuration > '...' (APPID typed in decimal)")
            steps.append(_Step(
                STAGES[6], f"Publish {cb.kind} control block {cb.name} with dataset {cb.dataset}", how, [
                    {"param": "Control block", "from": None, "to": cb.ref},
                    {"param": "Dataset", "from": None, "to": f"{cb.dataset} ({len(cb.fcdas)} items)"},
                    *({"param": "Dataset item", "from": None, "to": f.ref} for f in cb.fcdas[:12]),
                    {"param": "MAC address", "from": None, "to": a.get("MAC-Address")},
                    {"param": "APPID (type it in decimal)", "from": None, "to": _appid(a.get("APPID"))},
                    {"param": "VLAN ID", "from": None, "to": a.get("VLAN-ID")},
                ],
                why="Each publisher needs a unique multicast MAC and APPID so subscribers can filter its frames.",
                notes=(f"Dataset has {len(cb.fcdas)} items; the first 12 are listed." if len(cb.fcdas) > 12 else ""),
                topic=f"{'GOOSE' if tab == 'GOOSE' else 'sampled values'} control block dataset", manual="digsi",
            ))
        subs = [(src, n) for (sub, src), n in sorted(scl_checks.subscriptions(scd).items()) if sub == ied]
        for src, n in subs:
            xs = [x for x in scd.extrefs if x.subscriber == ied and x.bound
                  and f"{x.src_ied}{x.src_ld}/LLN0.{x.src_cb}" == src]
            pub = scd.cb(xs[0].src_ied, xs[0].src_ld, xs[0].src_cb) if xs else None
            tab = "SMV" if pub is not None and pub.kind == "SMV" else "GOOSE"
            drags = len({(x.fcda.ld, x.fcda.prefix, x.fcda.ln_class, x.fcda.ln_inst, x.fcda.do)
                         for x in xs if x.fcda}) or n
            what = f"{drags} drag(s), {n} input(s)" if drags != n else f"{n} input(s)"
            steps.append(_Step(
                STAGES[6], f"Subscribe {ied} to {src} ({what})",
                (f"{cfg} > {tab}: expand the publisher's dataset in the upper table and drag each input from "
                 f"Destination catalog ({ied} > logical node) onto that row's Destination column"
                 + (". Drag the data object (for example AmpSv), not the TCTR node" if tab == "SMV" else "")),
                [{"param": (x.desc or x.int_addr or "input") if tab == "SMV" else f"{x.ld}: {x.desc or x.int_addr or 'input'}",
                  "from": None,
                  "to": x.fcda.ref if x.fcda else src} for x in xs],
                why="Without the subscription the receiving device never reads the published values.",
                notes=("The receiving inputs must exist first: a function's own inputs (for example the circuit "
                       "breaker's position input) or external signals added to a user-defined function group "
                       "(Information routing > right-click > Add new signal > External)." if tab == "GOOSE" else
                       "The SV inputs come from the process-bus measuring points created earlier. One drag of a "
                       "data object connects its value and quality; DIGSI sets the SV supervision (LSVS) "
                       "reference itself."),
                topic="subscribe GOOSE sampled values interconnection", manual="digsi",
            ))
        if dev.iec_station and (published or subs):
            steps.append(_Step(
                STAGES[6], "Import the station back into DIGSI and check the result",
                (f"Save (Ctrl+S) and close the {cfg}; then open Project tree > IEC 61850 stations > {dev.iec_station} "
                 "and click Import changes from IEC 61850 System Configurator in the editor toolbar"),
                [{"param": "Import result", "from": None, "to": "Successfully imported."},
                 {"param": "Import overview", "from": None,
                  "to": "all checks green, including 'Check for unused supervision (LGOS/LSVS)'"}],
                why="DIGSI only uses the GOOSE and SV engineering after the station is imported back into the project.",
                notes=("When DIGSI shows the Secondary-value update dialog, tick each process-bus client device so its "
                       "CT secondary values follow the merging unit's ratio. "
                       "The supervision references are checked by the Import overview line 'Check for unused "
                       "supervision (LGOS/LSVS)'; an import of a device TEA-X can clear them, so look at that line "
                       "after any TEA-X import."),
                topic="import changes IEC 61850 System Configurator", manual="digsi",
            ))

    # 8. test and commissioning
    steps += _homepage_steps(dev)

    # assemble
    log = steplog.new_session(
        session_id or f"derived-{dev.name}".lower(),
        title or f"Configure a {dev.device_type} ({dev.name}) in DIGSI 5",
        tool="DIGSI 5", driver="ai", origin="derived",
        tool_version=dev.tool_version, device=dev.device_type,
    )
    stage_rank = {s: i for i, s in enumerate(STAGES)}
    steps.sort(key=lambda s: stage_rank[s.stage])  # stable inside a stage
    for st in steps:
        fields: dict = {"ui_path": st.ui_path, "verified_changes": _changes_list(_clean(st.changes))}
        if st.why:
            fields["why"] = st.why
        if st.notes:
            fields["notes"] = st.notes
        found = (ref_overrides or {}).get(f"{dev.device_type}|{st.action}") or (refs(st.topic, st.manual) if st.topic else [])
        if found:
            fields["manual_refs"] = found
        steplog.add_step(log, st.stage, st.action, **fields)
    steplog.validate(log)
    return log


def _clean(changes: list[dict]) -> list[dict]:
    out = []
    for c in changes:
        c = {k: v for k, v in c.items() if not (k == "unit" and not v)}
        for k in ("from", "to"):
            if k in c and c[k] is not None and not isinstance(c[k], (str, int, float)):
                c[k] = str(c[k])
        out.append(c)
    return out
