"""Station consistency checks for GOOSE and sampled-value engineering."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from siprotec_toolkit.formats.scl import Scl

ERROR, WARNING, INFO = "error", "warning", "info"


@dataclass(frozen=True)
class Issue:
    severity: str
    rule: str
    where: str
    detail: str


def check(doc: Scl) -> list[Issue]:
    out: list[Issue] = []

    for x in doc.extrefs:
        where = f"{x.subscriber}/{x.ld} {x.desc or x.int_addr}"
        if not x.bound:
            out.append(Issue(INFO, "unbound_extref", where, f"input {x.int_addr} has no source"))
            continue
        if x.src_ied == x.subscriber:
            out.append(Issue(ERROR, "self_subscription", where,
                             f"input is bound to its own IED {x.src_ied} (stale binding after a rename?)"))
            continue
        if x.src_ied not in doc.ieds:
            out.append(Issue(ERROR, "unknown_source_ied", where, f"source IED {x.src_ied} is not in the station"))
            continue
        if not x.src_cb:
            out.append(Issue(WARNING, "no_source_cb", where, "bound to data but not to a control block"))
            continue
        cb = doc.cb(x.src_ied, x.src_ld, x.src_cb)
        if cb is None:
            out.append(Issue(ERROR, "missing_control_block", where,
                             f"{x.src_ied}{x.src_ld}/LLN0.{x.src_cb} does not exist"))
            continue
        svc = {"SV": "SMV"}.get(x.service.upper(), x.service.upper())
        if svc and svc != cb.kind:
            out.append(Issue(ERROR, "service_mismatch", where, f"ExtRef is {x.service}, control block is {cb.kind}"))
        refs = {(f.ld, f.prefix, f.ln_class, f.ln_inst, f.do, f.da) for f in cb.fcdas}
        f = x.fcda
        if f and (f.ld, f.prefix, f.ln_class, f.ln_inst, f.do, f.da) not in refs:
            out.append(Issue(ERROR, "data_not_in_dataset", where, f"{f.ref} is not in {cb.ref} dataset {cb.dataset}"))
        if x.subscriber not in cb.subscribers:
            out.append(Issue(WARNING, "subscriber_not_listed", where,
                             f"{x.subscriber} subscribes to {cb.ref} but is not in its IEDName list"))

    seen: dict[tuple[str, str], list[str]] = defaultdict(list)
    for cb in doc.control_blocks:
        if not cb.address:
            out.append(Issue(ERROR, "no_address", cb.ref, f"{cb.kind} control block has no GSE/SMV address"))
            continue
        for key in ("MAC-Address", "APPID"):
            if cb.address.get(key):
                seen[(key, cb.address[key].upper())].append(cb.ref)
        subscribed = any(x.src_ied == cb.ied and x.src_cb == cb.name for x in doc.extrefs)
        if cb.subscribers and not subscribed:
            out.append(Issue(WARNING, "listed_but_unused", cb.ref, f"lists {cb.subscribers} but no ExtRef uses it"))
    for (key, val), refs in seen.items():
        if len(refs) > 1:
            out.append(Issue(ERROR, f"duplicate_{key.lower()}", ", ".join(refs), f"{key} {val} used by {len(refs)} blocks"))
    return out


def subscriptions(doc: Scl) -> dict[tuple[str, str], int]:
    """(subscriber, publisher control block ref) -> number of bound inputs."""
    out: dict[tuple[str, str], int] = defaultdict(int)
    for x in doc.extrefs:
        if x.bound and x.src_cb:
            out[(x.subscriber, f"{x.src_ied}{x.src_ld}/LLN0.{x.src_cb}")] += 1
    return dict(out)
