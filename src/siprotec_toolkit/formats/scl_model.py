"""IEC 61850 data model of one IED from an SCL file, flattened to MMS names.

MMS names a data attribute as domain + item: the domain is the logical device
(IED name + LD inst, or ldName), the item is LN$FC$DO$DA[$BDA...], for example
domain "PR01Application", item "LLN0$ST$Mod$stVal". This module expands the
DataTypeTemplates so the live name list can be compared with the SCD.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

_NS = re.compile(r"\{.*?\}")
CB_FCS = ("BR", "RP", "GO", "MS", "US", "LG", "GS", "SV")  # control blocks and logs, not data


def _tag(el: ET.Element) -> str:
    return _NS.sub("", el.tag)


@dataclass
class LnInfo:
    name: str  # prefix + lnClass + inst, as in MMS
    ln_class: str
    ln_type: str
    desc: str = ""


@dataclass
class LdModel:
    inst: str
    domain: str  # MMS domain name
    lns: dict[str, LnInfo] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)  # every MMS item name, intermediate nodes included
    datasets: dict[str, list[str]] = field(default_factory=dict)  # dataset -> member refs (domain/item)


@dataclass
class IedModel:
    name: str
    lds: dict[str, LdModel] = field(default_factory=dict)  # by domain name

    def all_names(self) -> int:
        return sum(len(ld.names) for ld in self.lds.values())


def iter_ieds(path: str | Path) -> list[str]:
    root = ET.parse(path).getroot()
    return [e.get("name", "") for e in root if _tag(e) == "IED"]


def load(path: str | Path, ied: str) -> IedModel:
    root = ET.parse(path).getroot()
    tmpl = next((e for e in root if _tag(e) == "DataTypeTemplates"), None)
    lntypes: dict[str, list[tuple[str, str]]] = {}
    dotypes: dict[str, list[tuple[str, str, str, str]]] = {}  # (kind, name, fc, type)
    datypes: dict[str, list[tuple[str, str]]] = {}  # (name, type)
    if tmpl is not None:
        for t in tmpl:
            tg = _tag(t)
            if tg == "LNodeType":
                lntypes[t.get("id", "")] = [(d.get("name", ""), d.get("type", "")) for d in t if _tag(d) == "DO"]
            elif tg == "DOType":
                dotypes[t.get("id", "")] = [
                    (_tag(d), d.get("name", ""), d.get("fc", ""), d.get("type", "") if d.get("bType") in ("Struct", None) else "")
                    for d in t if _tag(d) in ("DA", "SDO")]
            elif tg == "DAType":
                datypes[t.get("id", "")] = [(d.get("name", ""), d.get("type", "") if d.get("bType") == "Struct" else "")
                                            for d in t if _tag(d) == "BDA"]

    ied_el = next((e for e in root if _tag(e) == "IED" and e.get("name") == ied), None)
    if ied_el is None:
        raise ValueError(f"IED {ied} is not in {Path(path).name}")
    model = IedModel(ied)
    for ld in (e for e in ied_el.iter() if _tag(e) == "LDevice"):
        inst = ld.get("inst", "")
        domain = ld.get("ldName") or f"{ied}{inst}"
        m = LdModel(inst, domain)
        for ln in (e for e in ld if _tag(e) in ("LN0", "LN")):
            name = ln.get("prefix", "") + ln.get("lnClass", "") + ln.get("inst", "")
            m.lns[name] = LnInfo(name, ln.get("lnClass", ""), ln.get("lnType", ""), ln.get("desc", ""))
            m.names.add(name)
            for do_name, do_type in lntypes.get(ln.get("lnType", ""), []):
                _expand_do(m.names, name, [do_name], do_type, dotypes, datypes, set())
            for ds in (e for e in ln if _tag(e) == "DataSet"):
                m.datasets[ds.get("name", "")] = [_fcda_ref(ied, f) for f in ds if _tag(f) == "FCDA"]
        model.lds[domain] = m
    return model


def _expand_do(out: set[str], ln: str, path: list[str], do_type: str, dotypes, datypes, seen: set[str]) -> None:
    if do_type in seen:  # guard against broken recursive templates
        return
    for kind, name, fc, typ in dotypes.get(do_type, []):
        if kind == "SDO":
            _expand_do(out, ln, path + [name], typ, dotypes, datypes, seen | {do_type})
            continue
        if not fc:
            continue
        base = [ln, fc] + path
        for i in range(2, len(base) + 1):
            out.add("$".join(base[:i]))
        full = base + [name]
        out.add("$".join(full))
        if typ:
            _expand_da(out, full, typ, datypes, set())


def _expand_da(out: set[str], path: list[str], da_type: str, datypes, seen: set[str]) -> None:
    if da_type in seen:
        return
    for name, typ in datypes.get(da_type, []):
        p = path + [name]
        out.add("$".join(p))
        if typ:
            _expand_da(out, p, typ, datypes, seen | {da_type})


def _fcda_ref(ied: str, f: ET.Element) -> str:
    """FCDA as an MMS reference: domain/LN$FC$DO[$DA]."""
    item = f.get("prefix", "") + f.get("lnClass", "") + f.get("lnInst", "") + "$" + f.get("fc", "")
    for part in (f.get("doName", ""), f.get("daName", "")):
        if part:
            item += "$" + part.replace(".", "$")
    return f"{ied}{f.get('ldInst', '')}/{item}"
