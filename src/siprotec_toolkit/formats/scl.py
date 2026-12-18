"""IEC 61850 SCL reader (SCD, CID, IID, ICD) for station-level checks.

Reads IEDs, GOOSE and sampled-value control blocks with their datasets and
subscriber lists, communication addresses, and every ExtRef (subscription).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

_NS = re.compile(r"\{.*?\}")


def _tag(el: ET.Element) -> str:
    return _NS.sub("", el.tag)


@dataclass(frozen=True)
class Fcda:
    ld: str
    prefix: str
    ln_class: str
    ln_inst: str
    do: str
    da: str
    fc: str

    @property
    def ref(self) -> str:
        return f"{self.ld}/{self.prefix}{self.ln_class}{self.ln_inst}.{self.do}" + (f".{self.da}" if self.da else "")


@dataclass
class ControlBlock:
    ied: str
    ld: str
    name: str
    kind: str  # "GOOSE" or "SMV"
    dataset: str
    conf_rev: str
    app_id: str  # GOOSE appID or SV smvID
    subscribers: list[str] = field(default_factory=list)
    fcdas: list[Fcda] = field(default_factory=list)
    address: dict[str, str] = field(default_factory=dict)  # MAC-Address, APPID, VLAN-ID, VLAN-PRIORITY
    min_time_ms: int | None = None  # GSE MinTime (first repeat after a change)
    max_time_ms: int | None = None  # GSE MaxTime (heartbeat)
    smp_rate: int | None = None  # SampledValueControl smpRate
    nof_asdu: int | None = None
    smp_mod: str = ""  # SmpPerPeriod (default), SmpPerSec, SecPerSmp
    smv_opts: dict[str, bool] = field(default_factory=dict)  # refreshTime, sampleSynchronized, ...
    multicast: bool = True

    @property
    def dataset_ref(self) -> str:
        """Dataset reference as GOOSE and SV frames carry it."""
        return f"{self.ied}{self.ld}/LLN0${self.dataset}"

    @property
    def mms_ref(self) -> str:
        """gocbRef as GOOSE frames carry it (IED+LD/LLN0$GO$name); MS for sampled values."""
        return f"{self.ied}{self.ld}/LLN0${'GO' if self.kind == 'GOOSE' else 'MS'}${self.name}"

    def vlan(self) -> int | None:
        v = self.address.get("VLAN-ID", "")
        try:
            return int(v, 16) if v else None
        except ValueError:
            return None

    def appid_int(self) -> int | None:
        try:
            return int(self.address.get("APPID", ""), 16)
        except ValueError:
            return None

    @property
    def ref(self) -> str:
        return f"{self.ied}{self.ld}/LLN0.{self.name}"


@dataclass(frozen=True)
class ExtRef:
    subscriber: str
    ld: str  # subscriber LD holding the Inputs
    desc: str
    int_addr: str
    service: str
    src_ied: str
    src_ld: str
    src_cb: str
    fcda: Fcda | None  # None = placeholder not bound to any source

    @property
    def bound(self) -> bool:
        return bool(self.src_ied)


@dataclass
class ReportCb:
    ied: str
    ld: str
    ln: str  # LN name holding it, usually LLN0
    name: str
    buffered: bool
    indexed: bool
    max_clients: int  # RptEnabled max
    dataset: str
    conf_rev: str
    rpt_id: str
    buf_time: int
    intg_pd: int
    trg_ops: dict[str, bool] = field(default_factory=dict)
    opt_fields: dict[str, bool] = field(default_factory=dict)
    clients: list[str] = field(default_factory=list)  # ClientLN iedName (or iedName/ldInst)

    @property
    def fc(self) -> str:
        return "BR" if self.buffered else "RP"

    def instance_names(self) -> list[str]:
        """Names the server exposes: name01..nameNN for indexed blocks with max > 1 (Ed2)."""
        if self.indexed and self.max_clients > 1:
            return [f"{self.name}{i:02d}" for i in range(1, self.max_clients + 1)]
        return [self.name]


@dataclass
class AccessPoint:
    ied: str
    ap: str
    subnetwork: str
    ip: str
    mask: str = ""
    gateway: str = ""


@dataclass
class Ied:
    name: str
    type: str
    manufacturer: str
    config_version: str
    desc: str = ""


@dataclass
class Scl:
    path: Path
    header_id: str = ""
    header_version: str = ""
    header_revision: str = ""
    tool: str = ""
    scl_version: str = ""
    scl_revision: str = ""
    scl_release: str = ""
    ieds: dict[str, Ied] = field(default_factory=dict)
    control_blocks: list[ControlBlock] = field(default_factory=list)
    extrefs: list[ExtRef] = field(default_factory=list)
    reports: list[ReportCb] = field(default_factory=list)
    datasets: dict[tuple[str, str, str], list[Fcda]] = field(default_factory=dict)  # (ied, ld, name)
    access_points: list[AccessPoint] = field(default_factory=list)

    def ip_of(self, ied: str) -> list[str]:
        return [a.ip for a in self.access_points if a.ied == ied and a.ip]

    @property
    def edition(self) -> str:
        """IEC 61850 edition as DIGSI names it, from the SCL schema version."""
        if self.scl_version == "2007":
            return "IEC 61850 Edition 2" if self.scl_revision in ("", "A") else "IEC 61850 Edition 2.1"
        if self.scl_version:
            return "IEC 61850 Edition 1"
        return ""

    def cb(self, ied: str, ld: str, name: str) -> ControlBlock | None:
        for c in self.control_blocks:
            if (c.ied, c.ld, c.name) == (ied, ld, name):
                return c
        return None


def load(path: str | Path) -> Scl:
    path = Path(path)
    root = ET.parse(path).getroot()
    doc = Scl(path=path, scl_version=root.get("version", ""), scl_revision=root.get("revision", ""),
              scl_release=root.get("release", ""))

    for el in root:
        if _tag(el) == "Header":
            doc.header_id = el.get("id", "")
            doc.header_version = el.get("version", "")
            doc.header_revision = el.get("revision", "")
            doc.tool = el.get("toolID", "")

    addresses: dict[tuple[str, str, str], dict[str, str]] = {}
    times: dict[tuple[str, str, str], tuple[int | None, int | None]] = {}
    for sub in root.iter():
        if _tag(sub) != "SubNetwork":
            continue
        for cap in sub:
            if _tag(cap) != "ConnectedAP":
                continue
            ied = cap.get("iedName", "")
            ap = AccessPoint(ied, cap.get("apName", ""), sub.get("name", ""), "")
            for g in cap:
                if _tag(g) == "Address":
                    params = {p.get("type", ""): (p.text or "").strip() for p in g if _tag(p) == "P"}
                    ap.ip, ap.mask, ap.gateway = params.get("IP", ""), params.get("IP-SUBNET", ""), params.get("IP-GATEWAY", "")
                if _tag(g) in ("GSE", "SMV"):
                    params = {p.get("type", ""): (p.text or "").strip() for p in g.iter() if _tag(p) == "P"}
                    key = (ied, g.get("ldInst", ""), g.get("cbName", ""))
                    addresses[key] = params
                    mt = {_tag(t): _ms(t) for t in g if _tag(t) in ("MinTime", "MaxTime")}
                    times[key] = (mt.get("MinTime"), mt.get("MaxTime"))
            doc.access_points.append(ap)

    for ied_el in (e for e in root if _tag(e) == "IED"):
        name = ied_el.get("name", "")
        doc.ieds[name] = Ied(name, ied_el.get("type", ""), ied_el.get("manufacturer", ""),
                             ied_el.get("configVersion", ""), ied_el.get("desc", ""))
        for ld in (e for e in ied_el.iter() if _tag(e) == "LDevice"):
            ld_inst = ld.get("inst", "")
            datasets: dict[str, list[Fcda]] = {}
            for ds in (e for e in ld.iter() if _tag(e) == "DataSet" and e.get("name")):
                datasets[ds.get("name")] = [
                    Fcda(f.get("ldInst", ""), f.get("prefix", ""), f.get("lnClass", ""), f.get("lnInst", ""),
                         f.get("doName", ""), f.get("daName", ""), f.get("fc", ""))
                    for f in ds if _tag(f) == "FCDA"
                ]
                doc.datasets[(name, ld_inst, ds.get("name"))] = datasets[ds.get("name")]
            for ln in (e for e in ld if _tag(e) in ("LN0", "LN")):
                ln_name = ln.get("prefix", "") + ln.get("lnClass", "") + ln.get("inst", "")
                for rc in (e for e in ln if _tag(e) == "ReportControl"):
                    doc.reports.append(_report(name, ld_inst, ln_name, rc))
            for cb in ld.iter():
                t = _tag(cb)
                if t not in ("GSEControl", "SampledValueControl"):
                    continue
                kind = "GOOSE" if t == "GSEControl" else "SMV"
                c = ControlBlock(
                    ied=name, ld=ld_inst, name=cb.get("name", ""), kind=kind,
                    dataset=cb.get("datSet", ""), conf_rev=cb.get("confRev", ""),
                    app_id=cb.get("appID", "") if kind == "GOOSE" else cb.get("smvID", ""),
                    subscribers=[i.text.strip() for i in cb if _tag(i) == "IEDName" and i.text],
                    fcdas=datasets.get(cb.get("datSet", ""), []),
                    address=addresses.get((name, ld_inst, cb.get("name", "")), {}),
                )
                c.min_time_ms, c.max_time_ms = times.get((name, ld_inst, c.name), (None, None))
                if kind == "SMV":
                    c.smp_rate = _int(cb.get("smpRate"))
                    c.nof_asdu = _int(cb.get("nofASDU"))
                    c.smp_mod = cb.get("smpMod", "SmpPerPeriod")
                    c.multicast = cb.get("multicast", "true") != "false"
                    opts = next((e for e in cb if _tag(e) == "SmvOpts"), None)
                    if opts is not None:
                        c.smv_opts = {k: v == "true" for k, v in opts.attrib.items()}
                doc.control_blocks.append(c)
            for inputs in (e for e in ld.iter() if _tag(e) == "Inputs"):
                for x in inputs:
                    if _tag(x) != "ExtRef":
                        continue
                    src = x.get("iedName", "")
                    fcda = None
                    if src:
                        fcda = Fcda(x.get("ldInst", ""), x.get("prefix", ""), x.get("lnClass", ""),
                                    x.get("lnInst", ""), x.get("doName", ""), x.get("daName", ""), "")
                    doc.extrefs.append(ExtRef(
                        subscriber=name, ld=ld_inst, desc=x.get("desc", ""), int_addr=x.get("intAddr", ""),
                        service=x.get("serviceType", x.get("pServT", "")), src_ied=src,
                        src_ld=x.get("srcLDInst", ""), src_cb=x.get("srcCBName", ""), fcda=fcda,
                    ))
    return doc


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def _ms(el: ET.Element) -> int | None:
    v = _int((el.text or "").strip())
    if v is not None and el.get("multiplier", "m") == "" and el.get("unit", "s") == "s":
        return v * 1000
    return v


def _flags(el: ET.Element | None) -> dict[str, bool]:
    return {k: v == "true" for k, v in el.attrib.items()} if el is not None else {}


def _report(ied: str, ld: str, ln: str, rc: ET.Element) -> ReportCb:
    kids = {_tag(e): e for e in rc}
    rpt = kids.get("RptEnabled")
    clients = []
    if rpt is not None:
        for cl in (e for e in rpt if _tag(e) == "ClientLN"):
            clients.append(cl.get("iedName", "") + (f"/{cl.get('ldInst')}" if cl.get("ldInst") else ""))
    return ReportCb(
        ied=ied, ld=ld, ln=ln, name=rc.get("name", ""), buffered=rc.get("buffered", "false") == "true",
        indexed=rc.get("indexed", "true") != "false",
        max_clients=_int(rpt.get("max")) or 1 if rpt is not None else 1,
        dataset=rc.get("datSet", ""), conf_rev=rc.get("confRev", ""), rpt_id=rc.get("rptID", ""),
        buf_time=_int(rc.get("bufTime")) or 0, intg_pd=_int(rc.get("intgPd")) or 0,
        trg_ops=_flags(kids.get("TrgOps")), opt_fields=_flags(kids.get("OptFields")), clients=clients,
    )
