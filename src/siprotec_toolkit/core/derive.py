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
    if any(p.startswith("9-2") for p in ap.protocols) and "IEC 61850-8-1" in ap.protocols:
        notes.append("DIGSI ticks IEC 61850-8-1 automatically (greyed) when a 9-2 protocol is selected.")
    return " ".join(notes)


# Per-protocol options in the TEA-X, with DIGSI's section of the Protocols editor.
_PORT_OPTIONS: dict[str, list[tuple[str, str]]] = {
    "9-2 Client": [("smpRatePcb", "Sampling rate"), ("noOfSwChannel", "Number of SV channels"),
                   ("ppsMode", "PPS mode"), ("acceptLoc", "Accept sampled values"), ("synId", "Synchronization ID")],
    "IEEE 1588": [("ptpProfile", "Profile"), ("clockType", "Clock type"), ("master", "OC grandmaster-capable"),
                  ("slave", "Slave only"), ("clkPrio1", "Clock priority 1"), ("clkPrio2", "Clock priority 2"),
                  ("domainNumber", "Domain number")],
}
_PORT_SECTION = {
    "DIGSI 5": "Service", "Web UI": "Service",
    "PRP": "Redundancy", "Line mode": "Redundancy",
    "IEC 61850-8-1": "Communication", "9-2 Client": "Communication", "9-2 Merg.unit": "Communication",
    "IEEE 1588": "Network",
}
_NETWORK_OPTIONS = [("vLan.vlanId", "VLAN ID"), ("vLan.pcp", "VLAN priority"), ("MTUSettings.size", "MTU size")]


def _port_config(ap, base_ap, settings: TeaX | None, baseline: TeaX | None) -> list[dict]:
    """Protocol options and network settings of one Ethernet port, as from/to changes."""
    out: list[dict] = []
    for proto in ap.protocols:
        opts = ap.options.get(proto, {})
        before = base_ap.options.get(proto, {}) if base_ap is not None else {}
        for key, label in _PORT_OPTIONS.get(proto, []):
            if key in opts:
                out.append({"section": _PORT_SECTION.get(proto, "Communication"), "param": f"{proto}: {label}",
                            "from": before.get(key), "to": opts[key]})
    if ap.network and ap.module[:1] != "J":
        for key, label in _NETWORK_OPTIONS:
            if key in ap.network:
                b = base_ap.network.get(key) if base_ap is not None else None
                out.append({"section": "Network", "param": label, "from": b, "to": ap.network[key]})
    # writable IEEE 1588 settings that are not in the protocol element (e.g. seamless changeover)
    if settings is not None and "IEEE 1588" in ap.protocols:
        seen = {c["param"].split(": ", 1)[1] for c in out if "IEEE 1588" in c["param"]}
        base = {(st.path, st.name): st for st in baseline.settings} if baseline is not None else {}
        for st in settings.settings:
            if st.read_only or not st.path.startswith(ap.module + " > ") or not st.path.endswith("> IEEE 1588"):
                continue
            if st.name in seen or not st.values:
                continue
            b = base.get((st.path, st.name))
            out.append({"section": "Network", "param": f"IEEE 1588: {st.name}",
                        "from": b.values.get(1) if b is not None else None, "to": st.values[1]})
    return out


_SECTION_WHY = {
    "Network": "VLAN, frame size and the IEEE 1588 (PTP) clock role decide whether sampled values and GOOSE reach "
               "the subscribers in time and whether the merging unit and the relay sample on the same time base.",
    "Redundancy": "The redundancy protocol must match the network: PRP needs two separate LANs (A and B), "
                  "line mode uses one port only.",
    "Service": "DIGSI 5 and the Web UI are the engineering and browser access on this port; switch off what the "
               "site's security policy does not allow.",
}


def _port_steps(dev: Device, ap, base_ap, settings: TeaX | None, baseline: TeaX | None) -> list[_Step]:
    """One step for the IP interface and communication protocols of a port, then one per further editor section."""
    sections: OrderedDict[str, list[dict]] = OrderedDict(
        (k, []) for k in ("Communication", "Network", "Redundancy", "Service"))
    for p in ap.protocols:
        sections[_PORT_SECTION.get(p, "Communication")].append({"param": f"Protocol: {p}", "from": None, "to": "on"})
    for c in _port_config(ap, base_ap, settings, baseline):
        sections[c.pop("section")].append(c)
    ui = f"Project tree > {dev.name} > Protocols > {ap.module}"
    main = [{"param": "IP address", "from": None, "to": ap.ip}, {"param": "Subnet mask", "from": None, "to": ap.mask}]
    out = [_Step(
        STAGES[1], f"Set the Ethernet interface {ap.module}",
        f"{ui} (IP interface and protocol settings)", main + sections.pop("Communication"),
        why="Each Ethernet port needs its own subnet; protocols are switched on per port.",
        notes=_port_notes(ap),
        topic="Ethernet module IP address protocols", manual="digsi",
    )]
    if ap.module.startswith("J:"):
        return out  # the onboard service port has no further protocol sections
    topics = {"Network": "IEEE 1588 PTP precision time protocol VLAN", "Redundancy": "PRP redundancy protocol line mode",
              "Service": "DIGSI 5 protocol Web UI access Ethernet port"}
    for sec, ch in sections.items():
        if not ch:
            continue
        names = ", ".join(c["param"].split(": ", 1)[1] for c in ch if c["param"].startswith("Protocol: "))
        out.append(_Step(
            STAGES[1], f"Set the Ethernet interface {ap.module}: {sec}" + (f" ({names})" if names else ""),
            f"{ui} > {sec}", ch, why=_SECTION_WHY[sec],
            notes=_section_notes(sec, ap),
            topic=topics[sec], manual="digsi",
        ))
    return out


def _section_notes(sec: str, ap) -> str:
    if sec == "Network" and "IEEE 1588" in ap.protocols:
        o = ap.options.get("IEEE 1588", {})
        if o.get("slave") == "true":
            return ("This port is a PTP slave: it takes time from the grandmaster. Also set Time settings > "
                    "Time protocol 1 = IEEE 1588 on this port.")
        if o.get("master") == "true":
            return ("This port can act as PTP grandmaster for the process bus. Only one grandmaster should win the "
                    "best-master election; the clock priorities decide it.")
    if sec == "Redundancy" and "PRP" in ap.protocols:
        return "With PRP both fibre ports of the module carry the same frames, one into LAN A and one into LAN B."
    return ""


def _no_refs(query: str, doc: str) -> list[dict]:
    return []


def _changes_list(items) -> list[dict]:
    return [c for c in items if c.get("param") and (c.get("to") is not None or c.get("from") is not None)]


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

    pages: OrderedDict[str, list[Setting]] = OrderedDict()
    for st in settings.settings:
        if st.read_only or not st.visible or not st.values or "/LLN0" in st.path:
            continue
        parts = st.path.split(" > ")
        if parts[0] in fg_type:
            page = " > ".join(parts[:2]) if len(parts) > 1 and (parts[0], parts[1]) in fn_names else parts[0]
        elif parts[0] in _DEVICE_LEVEL:
            page = _DEVICE_LEVEL[parts[0]]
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
                    label = f"{block}: {st.name}" if block else st.name
                    c = {"param": label + (f" (group {g})" if g > 1 else ""), "from": before, "to": st.values[g]}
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
    if fg_type.get(top) == "FGType_Security" and page == top:
        return f"Project tree > {dev.name} > Safety and security > Network access security"
    if fn == "FNType_PBMergingUnit":
        return "Project tree > IEC 61850 stations > 9-2 Merging unit stream settings"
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
                ch.append({"param": "Function group", "from": None, "to": f"{fg.name} ({fg.lib_type.replace('FGType_', '')})"})
            elif bname != fg.name:
                ch.append({"param": "Rename function group", "from": bname, "to": fg.name})
            kept = set()
            for f in fg.functions:
                bfn = b_fn_by_id.get((fid, fns[(fg.name, f.name)])) if bname else None
                if bfn is None:
                    ch.append({"param": "Add function", "from": None, "to": f.name})
                else:
                    kept.add(bfn)
                    if bfn != f.name:
                        ch.append({"param": "Rename function", "from": bfn, "to": f.name})
            if bname:
                bfg = next(g for g in base.function_groups if g.name == bname)
                ch += [{"param": "Delete function", "from": f.name, "to": None}
                       for f in bfg.functions if f.name not in kept]
        if ch:
            steps.append(_Step(STAGES[2], f"Set up the {fg.name} function group", ui, ch, why=why_add,
                               topic="function group library add function", manual="digsi"))
    if base is not None:
        present = set(fgs.values())
        for g in base.function_groups:
            if g.lib_type != "FGType_ComModule" and bfgs[g.name] not in present:
                steps.append(_Step(
                    STAGES[2], f"Delete the {g.name} function group", ui,
                    [{"param": "Delete function group", "from": g.name, "to": None}],
                    why="The template adds groups the application does not use; removing them frees function points and keeps the routing matrix readable.",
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
) -> dict:
    ied = ied or dev.name
    steps: list[_Step] = []

    # 1. device
    steps.append(_Step(
        STAGES[0], f"Add a {dev.device_type} to the project from its product code",
        "Project tree > Add new device",
        [{"param": "Product code", "from": None, "to": dev.product_code},
         {"param": "Device name", "from": None, "to": dev.name},
         {"param": "Application template", "from": None, "to": f"{dev.app_template} {dev.app_version}".strip()}],
        why="The product code fixes the hardware and the function points available; the application template decides which function groups DIGSI creates for you.",
        topic="add new device product code", manual="digsi",
    ))

    steps.append(_Step(
        STAGES[0], "Name the device and its IEC 61850 name",
        f"Project tree > {dev.name} > Device information > Details",
        [{"param": "Name", "from": None, "to": dev.name},
         {"param": "IEC 61850 name", "from": None, "to": ied if scd is not None and ied in scd.ieds else None},
         {"param": "IEC edition", "from": None, "to": (scd.edition if scd is not None else None)}],
        why="The IEC 61850 name becomes the IED name in the SCD file and in every GOOSE and SV reference; it must start with a letter and contain only letters, digits and underscores.",
        topic="device information IEC 61850 name edition", manual="digsi",
    ))

    # 2. hardware and Ethernet
    hw = [{"param": f"Slot {m.slot}", "from": None, "to": m.type} for m in dev.modules]
    hw += [{"param": f"Slot {m.slot} port {p}", "from": None, "to": t} for m in dev.modules for p, t in m.parts]
    steps.append(_Step(
        STAGES[1], "Check the hardware modules and plug-in communication modules",
        f"Project tree > {dev.name} > Protocols (module overview); the device view under Hardware shows the same slots", hw,
        why="The hardware view must match the device on the bench, or the configuration cannot be loaded.",
        topic="hardware and protocols plug-in module", manual="digsi",
    ))
    base_aps = {a.module: a for a in baseline_dev.access_points} if baseline_dev is not None else {}
    for ap in dev.access_points:
        steps += _port_steps(dev, ap, base_aps.get(ap.module), settings, baseline)

    # 3. functions (matched by library type and instance order, so renames are recognised)
    steps += _function_steps(dev, baseline_dev)

    # 4. measuring points
    for mp in dev.measuring_points:
        src = "process bus (subscribed sampled values)" if mp.process_bus else ", ".join(f"{c} {t}" for c, t in mp.terminals)
        ch = [{"param": "Measuring point", "from": None, "to": f"{mp.name}: {mp.type}, {mp.connection}"},
              {"param": "Source", "from": None, "to": src}]
        ch += [{"param": "Connected to function group", "from": None, "to": fg} for fg in mp.feeds]
        steps.append(_Step(
            STAGES[3], f"Route measuring point {mp.name} and connect it to its function groups",
            f"Project tree > {dev.name} > Measuring-points routing, then {dev.name} > Function-group connections", ch,
            why=("A process-bus measuring point gets its samples from a merging unit instead of the device's own CT inputs."
                 if mp.process_bus else "The measuring point ties physical CT/VT terminals to the functions that use them."),
            topic="measuring point routing function group connections", manual="device",
        ))
    for st in dev.mu_streams:
        steps.append(_Step(
            STAGES[3], f"Publish {st.name} on port {st.port}",
            f"Project tree > {dev.name} > Protocols > F:ETH-BD-2FO > Protocols > Communication (select 9-2 Merg.unit)", [
                {"param": "Stream", "from": None, "to": f"{st.name} ({st.stream_type})"},
                *({"param": "Measuring point in stream", "from": None, "to": s} for s in st.sources),
            ],
            why="The merging unit sends these measuring points as IEC 61869-9 sampled values on the process bus.",
            topic="merging unit sampled values stream", manual="device",
        ))

    # 5. settings
    steps += _settings_steps(settings, dev, baseline, baseline_dev)

    # 6. routing
    base_routes = {_route_identity(r, baseline_dev) for r in baseline_dev.routings} if baseline_dev else set()
    base_prefixes = {_first_instance(" > ".join(p[0].split(" > ")[:2])) for p in base_routes}
    by_target: dict[str, list] = defaultdict(list)
    for r in dev.routings:
        if baseline_dev is not None:
            rid = _route_identity(r, dev)
            prefix = _first_instance(" > ".join(rid[0].split(" > ")[:2]))
            if prefix not in base_prefixes:
                continue  # function added in this project: DIGSI routes its signals by default
            if rid not in base_routes and (_first_instance(rid[0]), rid[1], rid[2]) not in base_routes:
                by_target[r.target].append(r)
        elif r.target in _ROUTING_TARGETS_NO_BASELINE:
            by_target[r.target].append(r)
    for target, rs in by_target.items():
        steps.append(_Step(
            STAGES[5], f"Route signals to the {target}",
            f"Project tree > {dev.name} > Information routing (Destination > Logs > {target})",
            [{"param": f"{r.path} > {r.signal}", "from": None, "to": "X"} for r in rs],
            why="Routing decides which indications are logged, so commissioning and fault analysis have what they need.",
            notes=("Compared with the blank device. Some of these can appear on their own when a protocol or a "
                   "process-bus source is switched on; check the column before routing by hand.") if baseline_dev else "",
            topic=f"information routing {target}", manual="digsi",
        ))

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
            notes="Saving the SCD opens the IEC 61850 System Configurator with the assigned devices.",
            topic="IEC 61850 station add device", manual="digsi",
        ))
    if scd is not None:
        published = [cb for cb in scd.control_blocks if cb.ied == ied]
        for cb in published:
            a = cb.address
            tab = "GOOSE" if cb.kind == "GOOSE" else "SMV"
            how = (f"{cfg} > GOOSE: drag the first data object from Source catalog ({cb.ied} > logical node) onto the "
                   "station row (this creates the GOOSE application and dataset), then drag the rest onto the "
                   "DataSet row. Addresses: Network tab"
                   if tab == "GOOSE" else
                   f"{cfg} > SMV: check the stream the merging unit publishes (defined in DIGSI under "
                   "Protocols > 9-2 Merg.unit and IEC 61850 stations > 9-2 Merging unit stream settings). Addresses: Network tab")
            steps.append(_Step(
                STAGES[6], f"Publish {cb.kind} control block {cb.name} with dataset {cb.dataset}", how, [
                    {"param": "Control block", "from": None, "to": cb.ref},
                    {"param": "Dataset", "from": None, "to": f"{cb.dataset} ({len(cb.fcdas)} items)"},
                    *({"param": "Dataset item", "from": None, "to": f.ref} for f in cb.fcdas[:12]),
                    {"param": "MAC address", "from": None, "to": a.get("MAC-Address")},
                    {"param": "APPID", "from": None, "to": a.get("APPID")},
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
            steps.append(_Step(
                STAGES[6], f"Subscribe {ied} to {src} ({n} input(s))",
                (f"{cfg} > {tab}: expand the publisher's dataset in the upper table and drag each input from "
                 f"Destination catalog ({ied} > logical node) onto that row's Destination column"
                 + (". Drag the data object (for example AmpSv), not the TCTR node" if tab == "SMV" else "")),
                [{"param": f"{x.ld}: {x.desc or x.int_addr or 'input'}", "from": None,
                  "to": x.fcda.ref if x.fcda else src} for x in xs],
                why="Without the subscription the receiving device never reads the published values.",
                notes=("The receiving inputs must exist first: a function's own inputs (for example the circuit "
                       "breaker's position input) or external signals added to a user-defined function group "
                       "(Information routing > right-click > Add new signal > External)." if tab == "GOOSE" else
                       "The SV inputs come from the process-bus measuring points created earlier."),
                topic="subscribe GOOSE sampled values interconnection", manual="digsi",
            ))
        if dev.iec_station and (published or subs):
            steps.append(_Step(
                STAGES[6], "Import the station back into DIGSI and check the result",
                (f"Save (Ctrl+S) and close the {cfg}; then open Project tree > IEC 61850 stations > {dev.iec_station} "
                 "and click Import changes from IEC 61850 System Configurator in the editor toolbar"),
                [{"param": "SCD imported", "from": None,
                  "to": f"{scd.header_id} version {scd.header_version} revision {scd.header_revision}".strip()},
                 {"param": "Import overview", "from": None,
                  "to": "all checks green, including unconnected GOOSE inputs and unused supervision (LGOS/LSVS)"}],
                why="DIGSI only uses the GOOSE and SV engineering after the station is imported back into the project.",
                notes=("When DIGSI shows the Secondary-value update dialog, tick each process-bus client device so its "
                       "CT secondary values follow the merging unit's ratio. "
                       "Then open Settings > Com. supervision and confirm each GOOSE/SV supervision references its "
                       "subscription: an import of a device TEA-X can clear these references."),
                topic="import changes IEC 61850 System Configurator", manual="digsi",
            ))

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
