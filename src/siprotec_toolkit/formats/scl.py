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
    for cap in root.iter():
        if _tag(cap) != "ConnectedAP":
            continue
        ied = cap.get("iedName", "")
        for g in cap:
            if _tag(g) in ("GSE", "SMV"):
                params = {p.get("type", ""): (p.text or "").strip() for p in g.iter() if _tag(p) == "P"}
                addresses[(ied, g.get("ldInst", ""), g.get("cbName", ""))] = params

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
