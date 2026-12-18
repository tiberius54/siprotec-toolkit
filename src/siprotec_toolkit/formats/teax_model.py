"""Device structure from a DIGSI 5 TEA-X export.

`teax.load` reads settings. This module reads everything else an engineer
builds before and around the settings: the device and its hardware modules,
Ethernet modules and IP addresses, function groups and functions, measuring
points and what they feed, merging-unit streams, and information routing
(which signals go to which log). Read-only.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

_NS = re.compile(r"\{.*?\}")


def _tag(el: ET.Element) -> str:
    return _NS.sub("", el.tag)


@dataclass
class Module:
    slot: str
    type: str
    parts: list[tuple[str, str]] = field(default_factory=list)  # (port, type)


@dataclass
class AccessPoint:
    module: str  # e.g. "F:ETH-BD-2FO"
    name: str
    ip: str
    mask: str
    protocols: list[str] = field(default_factory=list)
    options: dict[str, dict[str, str]] = field(default_factory=dict)  # protocol -> its attributes in the TEA-X
    network: dict[str, str] = field(default_factory=dict)  # VLAN and MTU attributes


@dataclass
class Function:
    name: str
    original_name: str  # name DIGSI gave it before the engineer renamed it
    lib_type: str
    uid: str

    @property
    def renamed(self) -> bool:
        return bool(self.original_name) and self.original_name != self.name


@dataclass
class FunctionGroup:
    name: str
    lib_type: str
    uid: str
    renamed: bool
    functions: list[Function] = field(default_factory=list)
    bay: str = ""  # name of the bay the group sits in, if any
    blocks: list[tuple[str, str]] = field(default_factory=list)  # (name, lib type) of blocks directly in the group


@dataclass
class Bay:
    name: str
    lib_type: str  # e.g. AomBayType_BayUniversal
    original_name: str
    groups: list[str] = field(default_factory=list)  # function groups inside the bay


_SIGNAL_LIB = {  # data-object type -> item in Types > User-defined functions > User-defined signals
    "DPS": "Double-point indication (DPS)",
    "SPS": "Single-point indication, stored (SPS)",
    "SPC": "Controllable single point (SPC)",
}


@dataclass
class UserSignal:
    name: str
    internal: str  # data object name, e.g. Pos
    do_type: str  # SIPROTEC5_DOType_...
    sources: list[str] = field(default_factory=list)  # e.g. "FunctionKey 1 (P)", "BinaryInput 1.1 (H)"

    @property
    def kind(self) -> str:
        """Short signal type as DIGSI's user-defined signal library names it."""
        t = self.do_type.replace("SIPROTEC5_DOType_", "")
        if t.startswith("ComProxy_"):
            return "External Signals > " + {"SPS": "Single-point indication (SPS)",
                                            "DPC": "Controllable double point (DPC)"}.get(t.split("_")[1], t.split("_")[1]) + " (from GOOSE)"
        return _SIGNAL_LIB.get(t.split("_")[0], t.split("_")[0])


@dataclass
class UserBlock:
    group: str  # function group it sits in
    name: str  # e.g. XCBR1
    ln_class: str  # e.g. XCBR
    signals: list[UserSignal] = field(default_factory=list)


@dataclass
class MeasuringPoint:
    name: str
    type: str  # Current / Voltage
    connection: str  # e.g. "3-phase + IN"
    terminals: list[tuple[str, str]]  # (content, terminal) e.g. ("IA", "1A1-1A2") or ("X", "PBClient")
    feeds: list[str] = field(default_factory=list)  # function group names

    @property
    def process_bus(self) -> bool:
        return any(t == "PBClient" for _, t in self.terminals)


@dataclass
class MuStream:
    name: str  # merging-unit stream function name
    port: str
    stream_type: str
    sources: list[str] = field(default_factory=list)  # measuring point names


@dataclass
class Routing:
    path: str  # function group > function > block
    signal: str
    target: str  # ioType, e.g. FaultLog

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.path, self.signal, self.target)


@dataclass
class Device:
    path: Path
    name: str = ""
    product_code: str = ""
    project: str = ""
    tool_version: str = ""
    app_template: str = ""
    app_version: str = ""
    iec_station: str = ""
    iec_edition: str = ""
    modules: list[Module] = field(default_factory=list)
    io: dict[str, int] = field(default_factory=dict)  # BinaryInput/BinaryOutput/Led/CurrentInput/VoltageInput counts
    access_points: list[AccessPoint] = field(default_factory=list)
    function_groups: list[FunctionGroup] = field(default_factory=list)
    measuring_points: list[MeasuringPoint] = field(default_factory=list)
    mu_streams: list[MuStream] = field(default_factory=list)
    routings: list[Routing] = field(default_factory=list)
    bays: list[Bay] = field(default_factory=list)
    user_blocks: list[UserBlock] = field(default_factory=list)
    iec_structure: dict[str, str] = field(default_factory=dict)  # IEC61850Structure view attributes
    external_signals: list[UserSignal] = field(default_factory=list)  # GOOSE receive signals added to functions
    external_paths: dict[str, str] = field(default_factory=dict)  # signal internal name -> IED/LD/LN/DO
    added_signals: list[tuple[str, UserSignal]] = field(default_factory=list)  # (block path, user signal) in non-user blocks

    @property
    def device_type(self) -> str:
        """Short type from the order code, e.g. 7SX85."""
        return self.product_code.split("-")[0]


_IO = {"BinaryInput", "BinaryOutput", "Led", "CurrentInput", "VoltageInput", "FunctionKey"}
_PROTOCOL_NAMES: dict[str, str | None] = {
    "DIGSIProtocol": "DIGSI",
    "WebUIProtocol": "Web UI",
    "PRPProtocol": "PRP",
    "LineModeProtocol": "Line Mode",
    "PbClientSettings": "9-2 Client",
    "IEC61850Protocol": "IEC 61850",
    "MergingUnitSettings": "9-2 Merg.unit",
    "AccessPointSettings": None,  # resolved by namespace in _protocol_label
}


def _protocol_label(el: ET.Element) -> str | None:
    """DIGSI's name for a protocol element. AccessPointSettings exists in several namespaces."""
    tag = _tag(el)
    if tag == "AccessPointSettings":
        ns = el.tag[1:].split("}")[0].lower() if el.tag.startswith("{") else ""
        if "1588" in ns:
            return "IEEE 1588"
        if "61850" in ns:
            return "IEC 61850-8-1"
        return None
    return _PROTOCOL_NAMES.get(tag, tag)


def load(path: str | Path) -> Device:
    path = Path(path)
    dev = Device(path=path)
    names: dict[str, str] = {}  # element id -> display name (functions, function groups)
    stack: list[str] = []  # display names of open FunctionGroup/Function/FunctionBlock
    signal_stack: list[str] = []
    fg_stack: list[FunctionGroup] = []
    depth_tags: list[str] = []
    protocols: dict[str, str] = {}
    proto_opts: dict[str, dict[str, str]] = {}
    ap_refs: list[tuple[AccessPoint, list[str]]] = []
    cur_module: Module | None = None
    cur_comm = ""
    cur_ap: tuple[AccessPoint, list[str]] | None = None
    mp_raw: list[tuple[str, str, str, list[tuple[str, str]]]] = []
    mp_dest: dict[str, list[str]] = {}
    cur_mp: list | None = None
    cur_dest: str | None = None
    streams_raw: list[tuple[str, str, str, list[str]]] = []
    cur_stream: list | None = None
    cur_bay: Bay | None = None
    cur_ub: UserBlock | None = None
    ub_depth = 0

    for event, el in ET.iterparse(path, events=("start", "end")):
        tag = _tag(el)
        if event == "start":
            depth_tags.append(tag)
            parent = depth_tags[-2] if len(depth_tags) > 1 else ""
            if tag == "Source" and not dev.tool_version:
                dev.tool_version = el.get("toolVersion", "")
                dev.project = el.get("projectName", "")
            elif tag == "HardwareUnit" and not dev.name:
                dev.name = el.get("displayName", "")
                dev.product_code = el.get("productCode", "")
            elif tag == "tHardwareModule":
                cur_module = Module(el.get("slot", ""), el.get("type", ""))
                dev.modules.append(cur_module)
            elif tag == "tHardwarePart" and cur_module is not None:
                cur_module.parts.append((el.get("port", ""), el.get("type", "")))
            elif tag in _IO and parent == "HardwareUnit":
                dev.io[tag] = dev.io.get(tag, 0) + 1
            elif tag == "CommunicationModule":
                cur_comm = el.get("displayName", "")
            elif tag == "EthernetAccessPoint":
                cur_ap = (AccessPoint(cur_comm, el.get("displayName", ""), "", ""), [])
                ap_refs.append(cur_ap)
            elif tag == "ProtocolSettingsRef" and cur_ap is not None:
                cur_ap[1].append(el.get("targetID", ""))
            elif tag == "IPV4" and cur_ap is not None:
                cur_ap[0].ip = el.get("address", "")
                cur_ap[0].mask = el.get("subnetMask", "")
                cur_ap[0].network.update({f"IPV4.{k}": v for k, v in el.attrib.items()
                                          if k not in ("address", "subnetMask")})
            elif tag in ("vLan", "MTUSettings") and cur_comm:
                ap_net = ap_refs[-1][0].network if ap_refs else None
                if ap_net is not None:
                    ap_net.update({f"{tag}.{k}": v for k, v in el.attrib.items()})
            elif parent == "Protocol" and el.get("id"):
                label = _protocol_label(el)
                if label:
                    protocols[el.get("id", "")] = label
                    proto_opts[el.get("id", "")] = {k: v for k, v in el.attrib.items() if k != "id"}
            elif tag == "FunctionalApplication":
                dev.app_template = el.get("applicationLibItemName", "")
                dev.app_version = el.get("applicationLibItemVersion", "")
            elif tag == "IecStation":
                dev.iec_station = el.get("name", "")
                dev.iec_edition = el.get("edition", "")
            elif tag == "MeasuringPoint":
                cur_mp = [el.get("fnRef", ""), el.get("type", ""), el.get("connectionType", ""), []]
                mp_raw.append(cur_mp)  # type: ignore[arg-type]
            elif tag == "SourceRef" and cur_mp is not None and parent == "MeasuringPoint":
                cur_mp[3].append((el.get("content", ""), el.get("terminal", "")))
            elif tag == "MeasuringPointRef":
                cur_dest = el.get("fnRef", "")
                mp_dest.setdefault(cur_dest, [])
            elif tag == "DestinationRef" and cur_dest is not None:
                mp_dest[cur_dest].append(el.get("targetId", ""))
            elif tag == "MergingUnitRouting":
                cur_stream = [el.get("fnRef", ""), el.get("port", ""), el.get("streamType", ""), []]
                streams_raw.append(cur_stream)  # type: ignore[arg-type]
            elif tag == "SourceRef" and cur_stream is not None and parent == "MergingUnitRouting":
                cur_stream[3].append(el.get("targetId", ""))
            elif tag == "Aombay":
                cur_bay = Bay(el.get("displayName", ""), el.get("applicationLibItemName", ""),
                              el.get("originalDisplayName", ""))
                dev.bays.append(cur_bay)
            elif tag == "IEC61850Structure":
                dev.iec_structure = dict(el.attrib)
            elif tag == "FunctionBlock" and el.get("applicationLibItemName") == "FBType_Universal":
                cur_ub = UserBlock(fg_stack[-1].name if fg_stack else "", el.get("displayName", ""),
                                   el.get("lnClass", ""))
                ub_depth = len(depth_tags)
                dev.user_blocks.append(cur_ub)
            elif tag == "Signal" and cur_ub is not None and parent == "FunctionBlock":
                cur_ub.signals.append(UserSignal(el.get("displayName", ""), el.get("internalName", ""),
                                                 el.get("applicationLibItemName", "")))
            elif tag == "ExternalSignal" and cur_ub is None:
                sig = UserSignal(el.get("displayName", ""), el.get("internalName", ""),
                                 el.get("applicationLibItemName", ""))
                dev.external_signals.append(sig)
                dev.external_paths[sig.internal] = el.get("iecSourcePath", "")
            elif tag == "Signal" and cur_ub is None and "_UDEF" in el.get("applicationLibItemName", ""):
                dev.added_signals.append((" > ".join(n for n in stack if n) or "Device",
                                          UserSignal(el.get("displayName", ""), el.get("internalName", ""),
                                                     el.get("applicationLibItemName", ""))))
            elif tag == "SignalSource" and cur_ub is not None and parent == "Signal" and cur_ub.signals:
                cur_ub.signals[-1].sources.append(
                    f"{el.get('ioType', '')} {el.get('internalName', '')} ({el.get('value', '')})")
            if tag == "FunctionGroup":
                fg = FunctionGroup(el.get("displayName", ""), el.get("applicationLibItemName", ""),
                                   el.get("visibleUniqueId", ""), el.get("displayNameIsDefault") == "false")
                if cur_bay is not None and parent == "Aombay":
                    fg.bay = cur_bay.name
                    cur_bay.groups.append(fg.name)
                names[el.get("id", "")] = fg.name
                fg_stack.append(fg)
                dev.function_groups.append(fg)
                stack.append(fg.name)
            elif tag == "Function":
                fn = Function(el.get("displayName", ""), el.get("originalDisplayName", ""),
                              el.get("applicationLibItemName", ""), el.get("visibleUniqueId", ""))
                names[el.get("id", "")] = fn.name
                if fg_stack and len(stack) == 1:  # direct child of a function group
                    fg_stack[-1].functions.append(fn)
                stack.append(fn.name)
            elif tag == "FunctionBlock":
                stack.append(el.get("displayName", ""))
                if parent == "FunctionGroup" and fg_stack:
                    fg_stack[-1].blocks.append((el.get("displayName", ""), el.get("applicationLibItemName", "")))
            elif tag == "Signal":
                signal_stack.append(el.get("displayName", ""))
            elif tag == "SignalDestination" and signal_stack and el.get("value") == "X":
                dev.routings.append(Routing(" > ".join(n for n in stack if n), signal_stack[-1], el.get("ioType", "")))
            elif tag == "SignalDestination" and signal_stack and el.get("ioType") in ("BinaryOutput", "LED") \
                    and el.get("value"):
                dev.routings.append(Routing(" > ".join(n for n in stack if n),
                                            f"{signal_stack[-1]} -> {el.get('internalName', '')} ({el.get('value')})",
                                            el.get("ioType", "")))
            continue

        if tag == "FunctionBlock" and cur_ub is not None and len(depth_tags) == ub_depth:
            cur_ub = None
        elif tag == "Aombay":
            cur_bay = None
        depth_tags.pop()
        if tag == "FunctionGroup":
            fg_stack.pop()
            stack.pop()
        elif tag in ("Function", "FunctionBlock"):
            stack.pop()
        elif tag == "Signal":
            signal_stack.pop()
            el.clear()
        elif tag == "Setting":
            el.clear()
        elif tag == "EthernetAccessPoint":
            cur_ap = None
        elif tag == "MeasuringPoint":
            cur_mp = None
        elif tag == "MeasuringPointRef":
            cur_dest = None
        elif tag == "MergingUnitRouting":
            cur_stream = None
        elif tag == "tHardwareModule":
            cur_module = None

    for ap, refs in ap_refs:
        ap.protocols = [protocols[r] for r in refs if r in protocols]
        ap.options = {protocols[r]: proto_opts[r] for r in refs if r in protocols and proto_opts.get(r)}
        if ap.ip:
            dev.access_points.append(ap)
    for fn_ref, typ, conn, terms in mp_raw:
        dev.measuring_points.append(
            MeasuringPoint(names.get(fn_ref, fn_ref), typ, conn, terms,
                           [names.get(t, t) for t in mp_dest.get(fn_ref, [])])
        )
    for fn_ref, port, st, srcs in streams_raw:
        dev.mu_streams.append(MuStream(names.get(fn_ref, fn_ref), port, st, [names.get(s, s) for s in srcs]))
    return dev
