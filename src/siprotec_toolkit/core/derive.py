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


def _no_refs(query: str, doc: str) -> list[dict]:
    return []


def _changes_list(items) -> list[dict]:
    return [c for c in items if c.get("param")]


_DEVICE_LEVEL = {  # setting paths outside any function group -> DIGSI editor
    "General": "Device settings",
    "Device": "Device settings",
    "Localization": "Device settings",
    "Time managem.": "Time settings",
    "Time/Samp.syn.": "Time settings",
}


def _settings_steps(settings: TeaX, dev: Device, baseline: TeaX | None) -> list[_Step]:
    """One step per DIGSI settings page: a function (or a function group's own block), or a device-level page."""
    fg_type = {fg.name: fg.lib_type for fg in dev.function_groups}
    fn_names = {(fg.name, f.name) for fg in dev.function_groups for f in fg.functions}
    fn_type = {(fg.name, f.name): f.lib_type for fg in dev.function_groups for f in fg.functions}
    base = baseline.by_key() if baseline else {}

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
            b = base.get(st.key)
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
                    before = base[st.key].values.get(g) if st.key in base else None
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
            "Settings", f"Set {page}", f"Project tree > {dev.name} > Settings > {page}", changes,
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


def derive(
    settings: TeaX,
    dev: Device,
    *,
    baseline: TeaX | None = None,
    baseline_dev: Device | None = None,
    scd: Scl | None = None,
    ied: str = "",
    refs: RefFinder = _no_refs,
    session_id: str = "",
    title: str = "",
) -> dict:
    ied = ied or dev.name
    steps: list[_Step] = []
    bfg = {fg.name: fg for fg in baseline_dev.function_groups} if baseline_dev else {}
    bfn = {(fg.name, f.name) for fg in baseline_dev.function_groups for f in fg.functions} if baseline_dev else set()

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

    # 2. hardware and Ethernet
    hw = [{"param": f"Slot {m.slot}", "from": None, "to": m.type} for m in dev.modules]
    hw += [{"param": f"Slot {m.slot} port {p}", "from": None, "to": t} for m in dev.modules for p, t in m.parts]
    steps.append(_Step(
        STAGES[1], "Check the hardware modules and plug-in communication modules",
        f"Project tree > {dev.name} > Hardware and protocols", hw,
        why="The hardware view must match the device on the bench, or the configuration cannot be loaded.",
        topic="hardware and protocols plug-in module", manual="digsi",
    ))
    for ap in dev.access_points:
        ch = [{"param": "IP address", "from": None, "to": ap.ip}, {"param": "Subnet mask", "from": None, "to": ap.mask}]
        ch += [{"param": f"Protocol: {p}", "from": None, "to": "on"} for p in ap.protocols]
        steps.append(_Step(
            STAGES[1], f"Set the Ethernet interface {ap.module}",
            f"Project tree > {dev.name} > Hardware and protocols > {ap.module} > Properties", ch,
            why="Each Ethernet port needs its own subnet; protocols are switched on per port.",
            topic="Ethernet module IP address protocols", manual="digsi",
        ))

    # 3. functions
    for fg in dev.function_groups:
        if fg.lib_type == "FGType_ComModule":
            continue
        new_fg = baseline_dev is not None and fg.name not in bfg
        added = [f for f in fg.functions if baseline_dev is None or (fg.name, f.name) not in bfn]
        renamed = [f for f in fg.functions if f.renamed]
        if baseline_dev is None and not fg.renamed and not renamed and fg.lib_type in (
            "FGType_BinaryIO", "FGType_Recording", "FGType_Security", "FGType_PowerSystem"
        ):
            continue  # standard groups every device has
        ch = []
        if new_fg or (baseline_dev is None and fg.lib_type not in ("FGType_PowerSystem",)):
            ch.append({"param": "Function group", "from": None, "to": f"{fg.name} ({fg.lib_type.replace('FGType_', '')})"})
        ch += [{"param": "Function", "from": None, "to": f.name} for f in added if not f.renamed]
        ch += [{"param": f"Rename {f.original_name}", "from": f.original_name, "to": f.name} for f in renamed]
        if not ch:
            continue
        steps.append(_Step(
            STAGES[2], f"Add the {fg.name} function group and its functions",
            f"Project tree > {dev.name} > Single-line configuration (or Global DIGSI 5 library)", ch,
            why="Functions come from the global DIGSI 5 library; drag only what the application needs, because each one costs function points.",
            topic="function group library add function", manual="digsi",
        ))

    # 4. measuring points
    for mp in dev.measuring_points:
        src = "process bus (subscribed sampled values)" if mp.process_bus else ", ".join(f"{c} {t}" for c, t in mp.terminals)
        ch = [{"param": "Measuring point", "from": None, "to": f"{mp.name}: {mp.type}, {mp.connection}"},
              {"param": "Source", "from": None, "to": src}]
        ch += [{"param": "Connected to function group", "from": None, "to": fg} for fg in mp.feeds]
        steps.append(_Step(
            STAGES[3], f"Route measuring point {mp.name} and connect it to its function groups",
            f"Project tree > {dev.name} > Measuring-points routing, then Function-group connections", ch,
            why=("A process-bus measuring point gets its samples from a merging unit instead of the device's own CT inputs."
                 if mp.process_bus else "The measuring point ties physical CT/VT terminals to the functions that use them."),
            topic="measuring point routing function group connections", manual="device",
        ))
    for st in dev.mu_streams:
        steps.append(_Step(
            STAGES[3], f"Publish {st.name} on port {st.port}",
            f"Project tree > {dev.name} > Measuring-points routing", [
                {"param": "Stream", "from": None, "to": f"{st.name} ({st.stream_type})"},
                *({"param": "Measuring point in stream", "from": None, "to": s} for s in st.sources),
            ],
            why="The merging unit sends these measuring points as IEC 61869-9 sampled values on the process bus.",
            topic="merging unit sampled values stream", manual="device",
        ))

    # 5. settings
    steps += _settings_steps(settings, dev, baseline)

    # 6. routing
    base_routes = {r.key for r in baseline_dev.routings} if baseline_dev else set()
    by_target: dict[str, list] = defaultdict(list)
    for r in dev.routings:
        if baseline_dev is not None:
            if r.key not in base_routes:
                by_target[r.target].append(r)
        elif r.target in _ROUTING_TARGETS_NO_BASELINE:
            by_target[r.target].append(r)
    for target, rs in by_target.items():
        steps.append(_Step(
            STAGES[5], f"Route signals to the {target}",
            f"Project tree > {dev.name} > Information routing (column {target})",
            [{"param": f"{r.path} > {r.signal}", "from": None, "to": "X"} for r in rs],
            why="Routing decides which indications are logged, so commissioning and fault analysis have what they need.",
            topic=f"information routing {target}", manual="digsi",
        ))

    # 7. IEC 61850 / process bus
    if dev.iec_station:
        steps.append(_Step(
            STAGES[6], f"Add {dev.name} to the IEC 61850 station",
            "Project tree > IEC 61850 stations", [{"param": "IEC 61850 station", "from": None, "to": dev.iec_station}],
            why="Only devices in an IEC 61850 station can exchange GOOSE and sampled values engineered in the System Configurator.",
            topic="IEC 61850 station add device", manual="digsi",
        ))
    if scd is not None:
        for cb in scd.control_blocks:
            if cb.ied != ied:
                continue
            a = cb.address
            steps.append(_Step(
                STAGES[6], f"Publish {cb.kind} control block {cb.name} with dataset {cb.dataset}",
                "IEC 61850 System Configurator > Network / Applications", [
                    {"param": "Control block", "from": None, "to": cb.ref},
                    {"param": "Dataset", "from": None, "to": f"{cb.dataset} ({len(cb.fcdas)} items)"},
                    {"param": "MAC address", "from": None, "to": a.get("MAC-Address")},
                    {"param": "APPID", "from": None, "to": a.get("APPID")},
                    {"param": "VLAN ID", "from": None, "to": a.get("VLAN-ID")},
                ],
                why="Each publisher needs a unique multicast MAC and APPID so subscribers can filter its frames.",
                topic=f"{'GOOSE' if cb.kind == 'GOOSE' else 'sampled values'} control block dataset", manual="digsi",
            ))
        for (sub, src), n in sorted(scl_checks.subscriptions(scd).items()):
            if sub != ied:
                continue
            xs = [x for x in scd.extrefs if x.subscriber == ied and x.bound
                  and f"{x.src_ied}{x.src_ld}/LLN0.{x.src_cb}" == src]
            steps.append(_Step(
                STAGES[6], f"Subscribe {ied} to {src} ({n} input(s))",
                "IEC 61850 System Configurator > Applications > Interconnections",
                [{"param": x.desc or x.int_addr or "input", "from": None, "to": x.fcda.ref if x.fcda else src} for x in xs],
                why="Without the subscription the receiving device never reads the published values.",
                notes="After a TEA-X import, check the communication-supervision references again: an import can clear them.",
                topic="subscribe GOOSE sampled values interconnection", manual="digsi",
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
        found = refs(st.topic, st.manual) if st.topic else []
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
