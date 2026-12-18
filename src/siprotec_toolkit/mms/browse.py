"""Survey a live IED over MMS, read-only, into one JSON-friendly snapshot:
identity, logical devices and their name lists, datasets, control blocks
(report, GOOSE, sampled value, log) with their current values, Mod/Beh/Health
of every logical node, simulation and supervision nodes (LPHD, LGOS, LSVS,
LTMS), time quality of the newest timestamps, and a quality scan.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from siprotec_toolkit.formats import mms_data
from siprotec_toolkit.mms import pdu
from siprotec_toolkit.mms.client import Connection

CB_FCS = {"BR": "buffered report", "RP": "unbuffered report", "GO": "GOOSE", "MS": "sampled values",
          "US": "unicast sampled values", "LG": "log", "SG": "setting group", "GS": "GSSE"}
ENUM_MOD = {1: "on", 2: "on-blocked", 3: "test", 4: "test/blocked", 5: "off"}
ENUM_HEALTH = {1: "ok", 2: "warning", 3: "alarm"}
SUPERVISION_CLASSES = ("LPHD", "LGOS", "LSVS", "LTMS", "LCCH")
LGOS_DIAG = {0: "NoError", 1: "WaitingForTelegram", 2: "ConfRevMismatch", 3: "GoIDMismatch",
             4: "DataSetReferenceMismatch", 5: "NeedsCommissioning", 6: "DataSetMemberMismatch", 7: "Initializing"}


@dataclass
class Options:
    datasets: bool = True
    control_blocks: bool = True
    health: bool = True
    quality: bool = True
    max_quality_per_ld: int = 4000
    domains: list[str] = field(default_factory=list)  # empty = all


def ln_class(ln: str) -> str:
    """LN class from an LN name like 'I01ATCTR1' or 'LLN0': the 4 capitals before the instance number."""
    if ln == "LLN0":
        return "LLN0"
    core = ln.rstrip("0123456789")
    return core[-4:] if len(core) >= 4 else core


def survey(c: Connection, opt: Options | None = None, progress=None) -> dict:
    opt = opt or Options()
    t_start = time.time()
    say = progress or (lambda msg: None)
    snap: dict = {"host": c.host, "port": c.port, "started": t_start, "errors": [], "domains": []}
    try:
        snap["identify"] = c.identify()
    except pdu.MmsError as e:
        snap["identify"] = {}
        snap["errors"].append(f"identify: {e}")
    snap["server_max_pdu"] = c.server_max_pdu
    domains = c.domains()
    if opt.domains:
        domains = [d for d in domains if d in opt.domains]
    newest_t: list[tuple[float, str, list[str], int]] = []
    for d in domains:
        say(f"reading {d}")
        dom: dict = {"name": d, "variables": [], "lns": {}, "datasets": {}, "control_blocks": [],
                     "supervision": [], "quality": [], "quality_checked": 0}
        try:
            names = c.variables(d)
        except pdu.MmsError as e:
            snap["errors"].append(f"{d}: name list: {e}")
            snap["domains"].append(dom)
            continue
        dom["variables"] = names
        nameset = set(names)
        lns = sorted({n.split("$")[0] for n in names})
        for ln in lns:
            dom["lns"][ln] = {"class": ln_class(ln)}

        if opt.datasets:
            try:
                for ds in c.variable_lists(d):
                    try:
                        dom["datasets"][ds] = [f"{dd}/{it}" if dd else it for dd, it in c.list_members(d, ds)]
                    except pdu.MmsError as e:
                        snap["errors"].append(f"{d}/{ds}: members: {e}")
            except pdu.MmsError as e:
                snap["errors"].append(f"{d}: dataset list: {e}")

        if opt.control_blocks:
            dom["control_blocks"] = _control_blocks(c, d, names, snap["errors"])

        if opt.health:
            _health(c, d, nameset, lns, dom, snap["errors"])
            _supervision(c, d, names, dom, snap["errors"], newest_t)

        if opt.quality:
            st_mx = [n for n in names if n.split("$")[1:2] in (["ST"], ["MX"]) and n.count("$") >= 3]
            qs = [n for n in st_mx if n.endswith("$q")][:opt.max_quality_per_ld]
            ts = [n for n in st_mx if n.endswith("$t")][:opt.max_quality_per_ld]
            dom["quality_checked"] = len(qs)
            try:
                for name, r in zip(qs + ts, c.read(d, qs + ts)):
                    if r.value is None:
                        continue
                    if r.value.kind == "bit-string" and name.endswith("$q"):
                        q = mms_data.quality(r.value.v)
                        if not mms_data.quality_ok(q):
                            dom["quality"].append({"ref": f"{d}/{name}", "quality": mms_data.quality_text(q), **q})
                    elif r.value.kind == "utc-time":
                        # the newest time stamp shows the device clock; every one carries the sync flags
                        u = r.value.v
                        if u.seconds:
                            newest_t.append((u.epoch, f"{d}/{name}", u.flags(), u.accuracy_bits))
            except pdu.MmsError as e:
                snap["errors"].append(f"{d}: quality and time stamp scan: {e}")
        snap["domains"].append(dom)

    now = time.time()
    snap["finished"] = now
    snap["requests"] = c.requests
    snap["unsolicited"] = len(c.unsolicited)
    if newest_t:
        ep, ref, flags, acc = max(newest_t)
        snap["time"] = {"newest_timestamp": ref, "epoch": ep, "age_s": round(now - ep, 3), "flags": flags,
                        "accuracy_bits": acc,
                        "not_synchronized": sorted({r for _, r, f, _ in newest_t if "ClockNotSynchronized" in f})[:20]}
    return snap


def _labelled(value: mms_data.Value, ts: pdu.TypeSpec | None) -> dict:
    if value.kind == "structure" and ts and ts.kind == "structure" and len(ts.components) == len(value.v):
        return {n: _labelled(v, t) for (n, t), v in zip(ts.components, value.v)}
    if value.kind in ("structure", "array"):
        return {"value": value.text()}
    return {"value": value.text(), "plain": value.plain()}


def _flat(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and "value" not in v:
            for k2, v2 in _flat(v).items():
                out[f"{k}.{k2}"] = v2
        elif isinstance(v, dict):
            out[k] = v["value"]
    return out


def _control_blocks(c: Connection, d: str, names: list[str], errors: list[str]) -> list[dict]:
    out = []
    cbs = [n for n in names if n.count("$") == 2 and n.split("$")[1] in CB_FCS]
    types: dict[str, pdu.TypeSpec] = {}
    for n in cbs:
        ln, fc, cb = n.split("$")
        entry = {"ref": f"{d}/{n}", "ln": ln, "fc": fc, "kind": CB_FCS[fc], "name": cb, "values": {}}
        if fc == "SG":
            out.append(entry)
            continue
        try:
            if fc not in types:
                types[fc] = c.type_of(d, n)
            r = c.read_one(d, n)
            if r.value is None:
                entry["error"] = r.error
            else:
                entry["values"] = _flat(_labelled(r.value, types[fc]))
        except pdu.MmsError as e:
            entry["error"] = str(e)
            errors.append(f"{d}/{n}: {e}")
        out.append(entry)
    return out


def _health(c: Connection, d: str, nameset: set[str], lns: list[str], dom: dict, errors: list[str]) -> None:
    wanted = []
    for ln in lns:
        for do in ("Mod", "Beh", "Health"):
            item = f"{ln}$ST${do}$stVal"
            if item in nameset:
                wanted.append((ln, do, item))
    try:
        res = c.read(d, [w[2] for w in wanted])
    except pdu.MmsError as e:
        errors.append(f"{d}: Mod/Beh/Health: {e}")
        return
    for (ln, do, _), r in zip(wanted, res):
        if r.value is None:
            continue
        v = r.value.v
        dom["lns"][ln][do] = (ENUM_HEALTH if do == "Health" else ENUM_MOD).get(v, v) if isinstance(v, int) else v


def _supervision(c: Connection, d: str, names: list[str], dom: dict, errors: list[str], newest: list) -> None:
    items = [n for n in names
             if ln_class(n.split("$")[0]) in SUPERVISION_CLASSES and n.count("$") >= 3
             and n.split("$")[1] in ("ST", "SP", "MX", "CF")
             and n.rsplit("$", 1)[1] in ("stVal", "setSrcRef", "setVal", "f", "i")]
    if not items:
        return
    try:
        res = c.read(d, items)
    except pdu.MmsError as e:
        errors.append(f"{d}: supervision nodes: {e}")
        return
    rows: dict[str, dict] = {}
    for n, r in zip(items, res):
        ln = n.split("$")[0]
        parts = n.split("$")
        key = ".".join(parts[2:-1]) if parts[-1] in ("stVal", "setSrcRef", "setVal", "f", "i") else ".".join(parts[2:])
        row = rows.setdefault(ln, {"ln": ln, "class": ln_class(ln), "values": {}})
        if r.value is None:
            row["values"][key] = f"({r.error})"
            continue
        val = r.value.text()
        if key == "DiagErr" and isinstance(r.value.v, int):
            val = f"{r.value.v} {LGOS_DIAG.get(r.value.v, '')}".strip()
        row["values"][key] = val
        if r.value.kind == "utc-time":
            u = r.value.v
            newest.append((u.epoch, f"{d}/{n}", u.flags(), u.accuracy_bits))
    dom["supervision"] = list(rows.values())
