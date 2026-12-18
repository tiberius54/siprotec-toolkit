"""GOOSE / sampled-value supervision references, and what an import did to them.

A SIPROTEC 5 subscriber watches each subscribed stream with a supervision
instance: LGOS (GOOSE) or LSVS (sampled values). Each instance holds a
reference to the publisher's control block (GoCBRef / SvCBRef). In DIGSI
these are the "Ref. GOOSE CB" / "Ref. SV CB" settings under Com. supervision.

Seen on the lab 7SX85 (2026-12-17): importing an edited TEA-X into a project
copy blanked both references, while the subscriptions themselves survived.
The protection kept receiving samples, but nothing supervised the streams.
These checks catch that, from either file type:

  * teax_cleared(before, after)   references set before, empty after
  * scd_supervision(scd)          LGOS/LSVS references per IED, resolved to CB refs
  * unsupervised(scd)             subscribed control blocks no supervision instance points to
  * scd_diff(before, after)       control blocks, subscriptions and references that changed
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from siprotec_toolkit.core import scl_checks
from siprotec_toolkit.formats import scl as scl_fmt
from siprotec_toolkit.formats.teax import TeaX

_NS = re.compile(r"\{.*?\}")
_REF_NAMES = {"Ref. GOOSE CB", "Ref. SV CB"}
_REF_INTERNAL = {"GoCBRef", "SvCBRef"}


def _tag(el) -> str:
    return _NS.sub("", el.tag)


@dataclass(frozen=True)
class SupRef:
    ied: str
    instance: str  # e.g. "ComSupervision_GOOSE/LGOS1" or the TEA-X path
    kind: str  # GOOSE / SV
    ref: str  # resolved control block reference, "" when empty

    @property
    def empty(self) -> bool:
        return not self.ref


@dataclass(frozen=True)
class Finding:
    severity: str  # error / warning / info
    rule: str
    where: str
    detail: str


# ---------- TEA-X ----------

def teax_refs(doc: TeaX) -> list[SupRef]:
    out = []
    for s in doc.settings:
        if s.name in _REF_NAMES or s.internal in _REF_INTERNAL:
            kind = "SV" if "SV" in s.name or s.internal == "SvCBRef" else "GOOSE"
            out.append(SupRef(doc.project, f"{s.path} > {s.name} [{s.uid}]", kind, s.values.get(1, "")))
    return out


def teax_cleared(before: TeaX, after: TeaX) -> list[Finding]:
    """Supervision references that had a value before and are empty (or changed) after."""
    b = {s.key: s for s in before.settings if s.name in _REF_NAMES or s.internal in _REF_INTERNAL}
    out = []
    for s in after.settings:
        if s.key not in b:
            continue
        old, new = b[s.key].values.get(1, ""), s.values.get(1, "")
        if old and not new:
            out.append(Finding("error", "supervision_cleared", f"{s.path} > {s.name}",
                               f"was {old}, now empty: the stream is still subscribed but no longer supervised"))
        elif old != new and old:
            out.append(Finding("warning", "supervision_changed", f"{s.path} > {s.name}", f"{old} -> {new}"))
    return out


# ---------- SCD ----------

def scd_supervision(path: str | Path) -> list[SupRef]:
    """LGOS/LSVS references in an SCD, with #UID references resolved to IED+LD/LLN0.CB."""
    root = ET.parse(path).getroot()
    owner: dict[str, str] = {}  # uuid of an LN0/LN -> "IEDld"
    for ied in (e for e in root if _tag(e) == "IED"):
        name = ied.get("name", "")
        for ld in ied.iter():
            if _tag(ld) != "LDevice":
                continue
            for ln in ld:
                if _tag(ln) in ("LN0", "LN") and ln.get("uuid"):
                    owner[ln.get("uuid")] = f"{name}{ld.get('inst', '')}"
    out = []
    for ied in (e for e in root if _tag(e) == "IED"):
        name = ied.get("name", "")
        for ld in ied.iter():
            if _tag(ld) != "LDevice":
                continue
            for ln in ld:
                cls = ln.get("lnClass", "")
                if _tag(ln) != "LN" or cls not in ("LGOS", "LSVS"):
                    continue
                val = ""
                for doi in ln:
                    if _tag(doi) == "DOI" and doi.get("name") in ("GoCBRef", "SvCBRef"):
                        for v in doi.iter():
                            if _tag(v) == "Val":
                                val = (v.text or "").strip()
                ref = val
                m = re.match(r"#UID([^.]+)\.(.+)$", val)
                if m:
                    ref = f"{owner.get(m.group(1), '?' + m.group(1))}/LLN0.{m.group(2)}"
                inst = f"{ld.get('inst', '')}/{ln.get('prefix', '')}{cls}{ln.get('inst', '')}"
                out.append(SupRef(name, inst, "GOOSE" if cls == "LGOS" else "SV", ref))
    return out


def unsupervised(scd: scl_fmt.Scl, refs: list[SupRef]) -> list[Finding]:
    """Subscribed control blocks that no supervision instance of the subscriber references."""
    watched = {(r.ied, r.ref) for r in refs if r.ref}
    out = []
    for (sub, cb), n in sorted(scl_checks.subscriptions(scd).items()):
        if (sub, cb) not in watched:
            out.append(Finding("warning", "unsupervised_subscription", sub,
                               f"subscribes {n} input(s) from {cb} but no LGOS/LSVS references it"))
    for r in refs:
        if r.ref and (r.ied, r.ref) not in scl_checks.subscriptions(scd):
            out.append(Finding("info", "supervises_unsubscribed", f"{r.ied} {r.instance}",
                               f"references {r.ref}, which it does not subscribe to"))
    return out


def scd_diff(before: str | Path, after: str | Path, renames: dict[str, str] | None = None) -> list[Finding]:
    """What changed between two SCD exports of the same station, worst first.

    renames maps old IED names to new ones (old=new), so a renamed IED is compared with itself instead of
    showing as control blocks and subscriptions removed and added. Names swapped in one go (A->B, B->C) work,
    because the map is applied to the before side only."""
    a, b = scl_fmt.load(before), scl_fmt.load(after)
    renames = renames or {}
    rn = lambda ied: renames.get(ied, ied)  # noqa: E731
    by_len = sorted(a.ieds, key=len, reverse=True)

    def rn_ref(ref: str) -> str:
        ied = next((i for i in by_len if ref.startswith(i)), None)
        return rn(ied) + ref[len(ied):] if ied else ref

    out: list[Finding] = []

    cba = {f"{rn(c.ied)}{c.ld}/LLN0.{c.name}": c for c in a.control_blocks}
    cbb = {c.ref: c for c in b.control_blocks}
    for ref in sorted(cba.keys() - cbb.keys()):
        out.append(Finding("error", "control_block_removed", ref, f"{cba[ref].kind} dataset {cba[ref].dataset}"))
    for ref in sorted(cbb.keys() - cba.keys()):
        out.append(Finding("info", "control_block_added", ref, f"{cbb[ref].kind} dataset {cbb[ref].dataset}"))
    for ref in sorted(cba.keys() & cbb.keys()):
        x, y = cba[ref], cbb[ref]
        if [rn_ref(f.ref) for f in x.fcdas] != [f.ref for f in y.fcdas]:
            out.append(Finding("warning", "dataset_changed", ref, f"{len(x.fcdas)} -> {len(y.fcdas)} item(s)"))
        for k in ("MAC-Address", "APPID", "VLAN-ID"):
            if x.address.get(k) != y.address.get(k):
                out.append(Finding("warning", "address_changed", ref, f"{k} {x.address.get(k)} -> {y.address.get(k)}"))
        if x.conf_rev != y.conf_rev:
            out.append(Finding("info", "conf_rev_changed", ref, f"{x.conf_rev} -> {y.conf_rev}"))
        if x.app_id != y.app_id:
            out.append(Finding("info", "id_changed", ref, f"{x.app_id} -> {y.app_id}"))

    sa = {(rn(k[0]), rn_ref(k[1])): n for k, n in scl_checks.subscriptions(a).items()}
    sb = scl_checks.subscriptions(b)
    for key in sorted(sa.keys() | sb.keys()):
        n0, n1 = sa.get(key, 0), sb.get(key, 0)
        if n0 and not n1:
            out.append(Finding("error", "subscription_removed", key[0], f"{key[1]}: {n0} input(s) -> none"))
        elif n1 and not n0:
            out.append(Finding("info", "subscription_added", key[0], f"{key[1]}: {n1} input(s)"))
        elif n0 != n1:
            out.append(Finding("warning", "subscription_changed", key[0], f"{key[1]}: {n0} -> {n1} input(s)"))

    ra = {(rn(r.ied), r.instance): SupRef(rn(r.ied), r.instance, r.kind, rn_ref(r.ref) if r.ref else "")
          for r in scd_supervision(before)}
    rb = scd_supervision(after)
    for r in rb:
        old = ra.get((r.ied, r.instance))
        if old and old.ref and not r.ref:
            out.append(Finding("error", "supervision_cleared", f"{r.ied} {r.instance}", f"was {old.ref}, now empty"))
        elif old and old.ref and r.ref != old.ref:
            out.append(Finding("warning", "supervision_changed", f"{r.ied} {r.instance}", f"{old.ref} -> {r.ref}"))
    out += unsupervised(b, rb)

    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(out, key=lambda f: order[f.severity])
