"""Compare a live MMS survey (mms.browse.survey) with the SCD, and turn the
survey's status values into findings: missing or extra logical devices,
nodes and data, datasets, control block settings, Mod/Beh/Health, LGOS/LSVS
supervision, simulation, quality and time sync.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from siprotec_toolkit.formats import scl, scl_model

ERROR, WARNING, INFO = "error", "warning", "info"
EXAMPLES = 15

TRG_BITS = {"dchg": 1, "qchg": 2, "dupd": 3, "period": 4, "gi": 5}
OPT_BITS = {"seqNum": 1, "timeStamp": 2, "reasonCode": 3, "dataSet": 4, "dataRef": 5, "bufOvfl": 6,
            "entryID": 7, "configRef": 8}


@dataclass
class Finding:
    severity: str
    area: str
    where: str
    detail: str
    examples: list[str] = field(default_factory=list)


def pick_ied(snapshot: dict, scl_path: str | Path) -> str:
    """The SCD IED whose logical devices best match the live domains."""
    live = {d["name"] for d in snapshot.get("domains", [])}
    best, score = "", -1
    for ied in scl_model.iter_ieds(scl_path):
        m = scl_model.load(scl_path, ied)
        s = len(live & set(m.lds))
        if s > score:
            best, score = ied, s
    if score <= 0:
        raise ValueError("no IED in the SCD has logical devices with the live names "
                         f"({', '.join(sorted(live)[:5])}); pick the IED by hand")
    return best


def compare(snapshot: dict, scl_path: str | Path, ied: str | None = None) -> dict:
    ied = ied or pick_ied(snapshot, scl_path)
    model = scl_model.load(scl_path, ied)
    doc = scl.load(scl_path)
    out: list[Finding] = []
    live = {d["name"]: d for d in snapshot.get("domains", [])}

    for dom in sorted(set(model.lds) - set(live)):
        out.append(Finding(ERROR, "model", dom, "logical device is in the SCD but not in the device"))
    for dom in sorted(set(live) - set(model.lds)):
        out.append(Finding(WARNING, "model", dom, "logical device is in the device but not in the SCD"))

    for dom in sorted(set(model.lds) & set(live)):
        ldm, ldl = model.lds[dom], live[dom]
        vars_live = {v for v in ldl["variables"] if not _is_cb(v)}
        vars_scd = {v for v in ldm.names if not _is_cb(v)}
        lns_live = {v.split("$")[0] for v in ldl["variables"]}
        miss_ln, extra_ln = sorted(set(ldm.lns) - lns_live), sorted(lns_live - set(ldm.lns))
        if miss_ln:
            out.append(Finding(ERROR, "model", dom, f"{len(miss_ln)} logical node(s) in the SCD are missing", miss_ln[:EXAMPLES]))
        if extra_ln:
            out.append(Finding(WARNING, "model", dom, f"{len(extra_ln)} logical node(s) not in the SCD", extra_ln[:EXAMPLES]))
        miss = sorted(v for v in vars_scd - vars_live if v.split("$")[0] not in miss_ln)
        extra = sorted(v for v in vars_live - vars_scd if v.split("$")[0] not in extra_ln)
        if miss:
            out.append(Finding(ERROR, "model", dom, f"{len(miss)} data name(s) in the SCD are missing in the device",
                               miss[:EXAMPLES]))
        if extra:
            out.append(Finding(WARNING, "model", dom, f"{len(extra)} data name(s) in the device are not in the SCD",
                               extra[:EXAMPLES]))
        _datasets(out, dom, ldm, ldl)

    _control_blocks(out, doc, ied, live)
    _status(out, snapshot)
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    out.sort(key=lambda f: (order[f.severity], f.area, f.where))
    return {"ied": ied, "findings": [f.__dict__ for f in out],
            "counts": {s: sum(f.severity == s for f in out) for s in (ERROR, WARNING, INFO)},
            "scd_names": model.all_names(), "live_names": sum(len(d["variables"]) for d in live.values())}


def _is_cb(name: str) -> bool:
    parts = name.split("$")
    return len(parts) > 1 and parts[1] in scl_model.CB_FCS


def _datasets(out: list[Finding], dom: str, ldm: scl_model.LdModel, ldl: dict) -> None:
    live = {k.split("$")[-1]: v for k, v in ldl.get("datasets", {}).items()}
    for ds, members in ldm.datasets.items():
        if ds not in live:
            out.append(Finding(ERROR, "dataset", f"{dom}/LLN0${ds}", "dataset is in the SCD but not in the device"))
            continue
        a, b = set(members), set(live[ds])
        if a != b:
            out.append(Finding(ERROR, "dataset", f"{dom}/LLN0${ds}",
                               f"members differ: {len(a - b)} only in the SCD, {len(b - a)} only in the device",
                               [f"SCD only: {x}" for x in sorted(a - b)][:8] + [f"device only: {x}" for x in sorted(b - a)][:8]))
        elif members != live[ds]:
            out.append(Finding(WARNING, "dataset", f"{dom}/LLN0${ds}", "same members in a different order"))
    for ds in sorted(set(live) - set(ldm.datasets)):
        out.append(Finding(INFO, "dataset", f"{dom}/{ds}", "dataset in the device is not in the SCD (dynamic, made by a client?)"))


def _bits(text: str) -> str:
    return text if text and set(text) <= {"0", "1"} else ""


def _control_blocks(out: list[Finding], doc: scl.Scl, ied: str, live: dict) -> None:
    def find(dom: str, fc: str, name: str) -> dict | None:
        for cb in live.get(dom, {}).get("control_blocks", []):
            if cb["fc"] == fc and cb["name"] == name:
                return cb
        return None

    for cb in (c for c in doc.control_blocks if c.ied == ied):
        dom = f"{ied}{cb.ld}"
        fc = "GO" if cb.kind == "GOOSE" else "MS"
        got = find(dom, fc, cb.name)
        where = f"{dom}/LLN0${fc}${cb.name}"
        if got is None:
            if dom in live:
                out.append(Finding(ERROR, "control block", where, f"{cb.kind} control block is not in the device"))
            continue
        v = got.get("values", {})
        if not v:
            continue
        checks = [("DatSet", f"{dom}/LLN0${cb.dataset}"), ("ConfRev", cb.conf_rev)]
        if cb.kind == "GOOSE":
            checks.append(("GoID", cb.app_id))
        else:
            checks.append(("MsvID" if "MsvID" in v else "SvID", cb.app_id))
            if cb.smp_rate is not None:
                checks.append(("SmpRate", str(cb.smp_rate)))
            if cb.nof_asdu is not None:
                checks.append(("noASDU" if "noASDU" in v else "NoASDU", str(cb.nof_asdu)))
        addr = cb.address
        if addr.get("MAC-Address"):
            checks.append(("DstAddress.Addr", addr["MAC-Address"].replace("-", "").lower()))
        if addr.get("APPID"):
            checks.append(("DstAddress.APPID", str(int(addr["APPID"], 16))))
        if addr.get("VLAN-ID"):
            checks.append(("DstAddress.VID", str(int(addr["VLAN-ID"], 16))))
        if addr.get("VLAN-PRIORITY"):
            checks.append(("DstAddress.PRIORITY", addr["VLAN-PRIORITY"]))
        _check_values(out, where, v, checks)
        ena = v.get("GoEna", v.get("SvEna"))
        if ena == "False":
            out.append(Finding(WARNING, "control block", where, f"{cb.kind} publishing is switched off (Ena = false)"))

    for rc in (r for r in doc.reports if r.ied == ied):
        dom = f"{ied}{rc.ld}"
        if dom not in live:
            continue
        found = [find(dom, rc.fc, n) for n in rc.instance_names()]
        if not any(found):
            # some servers name a single instance with 01, or list instances the SCD shows as one
            found = [cb for cb in live[dom].get("control_blocks", [])
                     if cb["fc"] == rc.fc and cb["name"].startswith(rc.name)]
        if not any(found):
            out.append(Finding(ERROR, "report", f"{dom}/{rc.ln}${rc.fc}${rc.name}", "report control block is not in the device"))
            continue
        for got in (g for g in found if g):
            v = got.get("values", {})
            where = got["ref"]
            if not v:
                continue
            checks = [("ConfRev", rc.conf_rev), ("BufTm", str(rc.buf_time)), ("IntgPd", str(rc.intg_pd))]
            if rc.dataset:
                checks.append(("DatSet", f"{dom}/{rc.ln}${rc.dataset}"))
            if rc.rpt_id:
                checks.append(("RptID", rc.rpt_id))
            _check_values(out, where, v, checks, severity=WARNING)
            for attr, names in (("TrgOps", TRG_BITS), ("OptFlds", OPT_BITS)):
                bits = _bits(v.get(attr, ""))
                want = rc.trg_ops if attr == "TrgOps" else rc.opt_fields
                if not bits or not want:
                    continue
                diff = [k for k, i in names.items() if k in want and i < len(bits) and (bits[i] == "1") != want[k]]
                if diff:
                    out.append(Finding(INFO, "report", where, f"{attr} differ from the SCD: {', '.join(diff)} "
                                       "(a client may have changed them)"))

    for dom, d in live.items():
        for cb in d.get("control_blocks", []):
            v = cb.get("values", {})
            if cb["fc"] not in ("BR", "RP") or not v:
                continue
            state = []
            if v.get("RptEna") == "True":
                state.append("enabled")
            if v.get("Resv") == "True" or (v.get("ResvTms") not in (None, "0")):
                state.append("reserved")
            owner = v.get("Owner", "")
            if owner and owner.strip("0"):
                state.append(f"owner {_owner(owner)}")
            if not v.get("DatSet"):
                state.append("no dataset (dynamic report, free for a client)")
            if state:
                out.append(Finding(INFO, "report use", cb["ref"], "; ".join(state)))


def _owner(hexstr: str) -> str:
    """Owner octet string: an IPv4 address in its last four bytes on most servers."""
    try:
        b = bytes.fromhex(hexstr)
    except ValueError:
        return hexstr
    if len(b) >= 4 and any(b[-4:]):
        return ".".join(str(x) for x in b[-4:])
    return hexstr


def _check_values(out: list[Finding], where: str, v: dict, checks: list[tuple[str, str]], severity: str = ERROR) -> None:
    for key, want in checks:
        if key not in v or want in (None, ""):
            continue
        got = v[key]
        if str(got).lower() != str(want).lower():
            out.append(Finding(severity, "control block" if severity == ERROR else "report", where,
                               f"{key} is {got!s} in the device, {want!s} in the SCD"))


def _status(out: list[Finding], snap: dict) -> None:
    for d in snap.get("domains", []):
        dom = d["name"]
        for ln, s in d.get("lns", {}).items():
            beh, health, mod = s.get("Beh"), s.get("Health"), s.get("Mod")
            if health == "alarm":
                out.append(Finding(ERROR, "health", f"{dom}/{ln}", "Health = alarm"))
            elif health == "warning":
                out.append(Finding(WARNING, "health", f"{dom}/{ln}", "Health = warning"))
            if beh and beh != "on":
                out.append(Finding(WARNING, "mode", f"{dom}/{ln}", f"behaviour is {beh} (Mod {mod or '?'})"))
        for row in d.get("supervision", []):
            vals, where = row["values"], f"{dom}/{row['ln']}"
            if row["class"] == "LPHD" and vals.get("Sim") == "True":
                out.append(Finding(WARNING, "simulation", where, "LPHD.Sim is true: the device accepts simulated GOOSE/SV"))
            if row["class"] == "LPHD" and vals.get("PhyHealth") in ("2", "3"):
                out.append(Finding(ERROR if vals["PhyHealth"] == "3" else WARNING, "health", where,
                                   f"PhyHealth = {'alarm' if vals['PhyHealth'] == '3' else 'warning'}"))
            if row["class"] == "LGOS":
                diag = vals.get("DiagErr", "")
                if diag and not diag.startswith("0"):
                    out.append(Finding(ERROR, "GOOSE supervision", where, f"DiagErr {diag}",
                                       [f"GoCBRef {vals.get('GoCBRef', '?')}"]))
                if vals.get("St") == "False":
                    out.append(Finding(ERROR, "GOOSE supervision", where, "subscription not running (St = false)",
                                       [f"GoCBRef {vals.get('GoCBRef', '?')}"]))
                if vals.get("ConfRevNum") and vals.get("RxConfRevNum") and vals["ConfRevNum"] != vals["RxConfRevNum"]:
                    out.append(Finding(ERROR, "GOOSE supervision", where,
                                       f"expects confRev {vals['ConfRevNum']}, receives {vals['RxConfRevNum']}"))
                if vals.get("NdsCom") == "True":
                    out.append(Finding(WARNING, "GOOSE supervision", where, "publisher reports NdsCom (needs commissioning)"))
                if vals.get("SimSt") == "True":
                    out.append(Finding(WARNING, "simulation", where, "receiving simulated GOOSE"))
            if row["class"] == "LSVS":
                if vals.get("St") == "False":
                    out.append(Finding(ERROR, "SV supervision", where, "sampled value subscription not running (St = false)",
                                       [f"SvCBRef {vals.get('SvCBRef', '?')}"]))
                if vals.get("SimSt") == "True":
                    out.append(Finding(WARNING, "simulation", where, "receiving simulated sampled values"))
        bad_q = d.get("quality", [])
        if bad_q:
            kinds: dict[str, int] = {}
            for q in bad_q:
                kinds[q["quality"]] = kinds.get(q["quality"], 0) + 1
            out.append(Finding(WARNING, "quality", dom, f"{len(bad_q)} of {d.get('quality_checked', 0)} values not good: "
                               + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda x: -x[1])),
                               [q["ref"] + " = " + q["quality"] for q in bad_q[:EXAMPLES]]))
    t = snap.get("time")
    if t:
        if "ClockNotSynchronized" in t.get("flags", []):
            out.append(Finding(ERROR, "time sync", t["newest_timestamp"], "newest time stamp says ClockNotSynchronized"))
        if t.get("not_synchronized"):
            out.append(Finding(WARNING, "time sync", "time stamps",
                               f"{len(t['not_synchronized'])} time stamp(s) flagged ClockNotSynchronized",
                               t["not_synchronized"][:EXAMPLES]))
        if "ClockFailure" in t.get("flags", []):
            out.append(Finding(ERROR, "time sync", t["newest_timestamp"], "ClockFailure flag set"))
    if snap.get("unsolicited"):
        out.append(Finding(INFO, "session", snap.get("host", ""),
                           f"{snap['unsolicited']} unsolicited report(s) arrived (not enabled by this client)"))
    for e in snap.get("errors", [])[:EXAMPLES]:
        out.append(Finding(INFO, "read error", snap.get("host", ""), e))
