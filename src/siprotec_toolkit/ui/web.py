"""Local web UI for the toolkit.

    siprotec-ui [--port 8765] [--sessions sessions] [--guides data/guides] [--no-browser]

Serves one page on http://127.0.0.1:<port> (loopback only). Files chosen in
the browser are sent to this process, processed with the toolkit and kept in
a temporary folder that is deleted on exit. Nothing here writes to a relay.
The only live connection is the MMS tab: a read-only MMS client (see
siprotec_toolkit.mms) that connects only when the page sends the device
address with an explicit confirmation.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import re
import shutil
import tempfile
import threading
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from siprotec_toolkit import __version__
from siprotec_toolkit.capture import steplog
from siprotec_toolkit.core import calc
from siprotec_toolkit.core import capture_checks as capc
from siprotec_toolkit.core import mms_compare
from siprotec_toolkit.core import diff87t as d87
from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import fault_summary as fsum
from siprotec_toolkit.core import history as hist
from siprotec_toolkit.core import overlay as ov
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.core import retrieve as rt
from siprotec_toolkit.core import scl_checks as sc
from siprotec_toolkit.core import settings_diff as sd
from siprotec_toolkit.formats import comtrade, dz5, scl, teax
from siprotec_toolkit.formats import comtrade_write as cw
from siprotec_toolkit.formats.teax_write import edit_file
from siprotec_toolkit.generators import fault_report as fr
from siprotec_toolkit.mms import browse as mms_browse
from siprotec_toolkit.mms.client import Connection as MmsConnection
from siprotec_toolkit.mms.trace import Trace as MmsTrace

MAX_BODY = 200 * 1024 * 1024
WAVE_POINTS = 1200
VIEWER_POINTS = 60000  # above this the viewer gets every k-th sample


def _sig(v: float | None, digits: int = 6) -> float | None:
    """Round to significant digits to keep the JSON small; NaN/inf/None become None."""
    if v is None or not math.isfinite(v):
        return None
    return float(f"{v:.{digits}g}")


def _clean(obj):
    """JSON-safe: NaN/inf become None."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


class Workspace:
    """Uploaded files live here, named by the browser's file name."""

    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="siprotec-ui-"))
        self.archives: dict[str, Path] = {}  # opened .dz5 files, read in place, never written
        self.retrieves: dict[str, list[rt.Retrieve]] = {}  # SIPROTEC Tools folders, read in place
        self.records: dict[str, comtrade.Record] = {}  # viewer records by id
        self.teax: dict[str, object] = {}  # TEA-X loaded for a viewer record, by record id
        self.mms: dict[str, dict] = {}  # MMS surveys by id: snapshot and trace

    def record(self, rid: str) -> comtrade.Record:
        if rid not in self.records:
            raise ValueError("record not open any more; open it again")
        return self.records[rid]

    def save(self, f: dict, sub: str = "") -> Path:
        name = Path(f["name"]).name  # strip any path the browser sent
        d = self.dir / sub if sub else self.dir
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_bytes(base64.b64decode(f["b64"]))
        return p

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


# ---- API handlers (plain functions, tested directly) -------------------------

def api_record(ws: Workspace, body: dict) -> dict:
    sub = f"rec{len(list(ws.dir.glob('rec*')))}"
    paths = [ws.save(f, sub) for f in body["files"]]
    cfg = next((p for p in paths if p.suffix.lower() == ".cfg"), None)
    if not cfg:
        raise ValueError("choose the .cfg and .dat files of a record (and the .hdr if you have it)")
    return _record_view(comtrade.load(cfg))


def _record_view(rec: comtrade.Record) -> dict:
    times = rec.times_s()
    trig = fa.trigger_index(rec)
    t0 = times[trig] if times else 0.0
    step = max(1, rec.n_samples // WAVE_POINTS)
    phases = [c for c in rec.analogs if c.name.endswith((":I A", ":I B", ":I C")) and c.scaling_is_finite]
    waves = [
        {"name": c.name, "unit": c.unit, "y": c.values()[::step]}
        for c in rec.analogs if c.scaling_is_finite and c.unit in ("A", "kV", "V")
    ]
    return _clean({
        "station": rec.station, "device": rec.device_id, "start": str(rec.start), "header": rec.header,
        "samples": rec.n_samples, "rate_hz": rec.rates[0][0], "line_hz": rec.line_freq,
        "health": [asdict(f) for f in rh.check_record(rec)],
        "phasors": [asdict(p) for p in fa.phasor_summary(rec, [c.name for c in phases])] if phases else [],
        "events": [asdict(e) for e in fa.sequence_of_events(rec)],
        "wave": {"t_ms": [(t - t0) * 1000 for t in times[::step]], "series": waves},
    })


def api_viewer(ws: Workspace, body: dict) -> dict:
    """Everything the Fault viewer tab draws: samples, phasors and sequence
    components per sample, and the binaries that change. All math is in
    core.fault_analysis; the page only indexes and rotates for display."""
    sub = f"view{len(list(ws.dir.glob('view*')))}"
    paths = [ws.save(f, sub) for f in body["files"]]
    cfg = next((p for p in paths if p.suffix.lower() == ".cfg"), None)
    if not cfg:
        raise ValueError("choose the .cfg and .dat files of a record (and the .hdr if you have it)")
    out = _viewer_payload(ws, comtrade.load(cfg), sub)
    out["name"] = cfg.stem
    return out


def _new_id(ws: Workspace, prefix: str) -> str:
    n = 0
    while f"{prefix}{n}" in ws.records or (ws.dir / f"{prefix}{n}").exists():
        n += 1
    return f"{prefix}{n}"


def _viewer_payload(ws: Workspace, rec: comtrade.Record, sub: str) -> dict:
    ws.records[sub] = rec
    times = rec.times_s()
    trig = fa.trigger_index(rec)
    t0 = times[trig] if times else 0.0
    step = max(1, -(-rec.n_samples // VIEWER_POINTS))
    rate, line_f = rec.rates[0][0], rec.line_freq
    n = fa.samples_per_cycle(rec)
    cps = rec.line_freq / rec.rates[0][0]
    health: dict[str, list[str]] = {}
    for f in rh.check_record(rec):
        health.setdefault(f.channel, []).append(f.rule)

    series: dict[str, list[complex | None]] = {}
    channels = []
    for c in rec.analogs:
        head, _, tail = c.name.rpartition(":")
        ok = c.scaling_is_finite
        v = c.values()
        ph = fa.phasor_series(v, n, cps) if ok else [None] * len(v)
        series[c.name] = ph
        ratio = c.primary / c.secondary if c.secondary else 1.0
        channels.append({
            "name": c.name, "group": head or c.name, "label": tail or c.name, "unit": c.unit, "ps": c.ps,
            "to_primary": ratio if c.ps == "S" else 1.0, "to_secondary": 1.0 / ratio if c.ps == "P" and ratio else 1.0,
            "ok": ok, "health": health.get(c.name, []),
            "y": [_sig(x) for x in v[::step]] if ok else [],
            "re": [_sig(z.real) if z is not None else None for z in ph[::step]] if ok else [],
            "im": [_sig(z.imag) if z is not None else None for z in ph[::step]] if ok else [],
        })
    sets = []
    for ps in fa.phase_sets(rec):
        a, b, c = (series[x] for x in ps.channels)
        seq: dict[str, list] = {k: [] for k in ("re0", "im0", "re1", "im1", "re2", "im2")}
        for k in range(0, rec.n_samples, step):
            if a[k] is None or b[k] is None or c[k] is None:
                for lst in seq.values():
                    lst.append(None)
                continue
            for i, z in enumerate(fa.symmetrical(a[k], b[k], c[k])):
                seq[f"re{i}"].append(_sig(z.real))
                seq[f"im{i}"].append(_sig(z.imag))
        sets.append({"group": ps.group, "kind": ps.kind, "channels": list(ps.channels), **seq})
    # 2nd and 5th harmonic, % of fundamental, for every phase current (floor: 5 % of CT rating)
    harmonics = []
    by_name = {c.name: c for c in rec.analogs}
    for ps in fa.phase_sets(rec):
        if ps.kind != "I":
            continue
        for order in (2, 5):
            for name in ps.channels:
                c = by_name[name]
                if not c.scaling_is_finite:
                    continue
                floor = 0.05 * (c.secondary if c.ps == "S" else c.primary)
                r = fsum.harmonic_ratio_series(c.values(), rate, line_f, order, floor)
                harmonics.append({"group": f"{ps.group}: {order}{'nd' if order == 2 else 'th'} harmonic",
                                  "label": name.rpartition(":")[2], "order": order, "source": name,
                                  "y": [_sig(x * 100, 4) if x is not None else None for x in r[::step]]})
    summ = fsum.summarize(rec)
    summary = asdict(summ)
    summary["sentence"] = summ.sentence()
    return _clean({
        "rec": sub, "summary": summary, "harmonics": harmonics,
        "station": rec.station, "device": rec.device_id, "start": str(rec.start), "header": rec.header,
        "samples": rec.n_samples, "rate_hz": rec.rates[0][0], "line_hz": rec.line_freq, "step": step,
        "digitals": len(rec.digitals),
        "t_ms": [round((t - t0) * 1000, 4) for t in times[::step]],
        "channels": channels, "sets": sets,
        "binaries": [asdict(b) for b in fa.binary_traces(rec)],
    })


def api_viewer_dz5(ws: Workspace, body: dict) -> dict:
    """Open one record of an opened .dz5 archive in the viewer."""
    with _archive(ws, str(body["id"])) as arc:
        rec = arc.record(int(body["number"]))
    out = _viewer_payload(ws, rec, _new_id(ws, "dzv"))
    out["name"] = f"record {int(body['number'])}"
    return out


def api_viewer_history_open(ws: Workspace, body: dict) -> dict:
    """Open a record from a history file set in the viewer."""
    cfg = _hist_cfg(ws, body["hist"], body["cfg"])
    out = _viewer_payload(ws, comtrade.load(cfg), _new_id(ws, "hv"))
    out["name"] = cfg.stem
    return out


def _hist_cfg(ws: Workspace, sub: str, name: str) -> Path:
    folder = (ws.dir / str(sub)).resolve()
    cfg = (folder / Path(str(name)).name).resolve()
    if folder != cfg.parent or not cfg.exists():
        raise ValueError("record not found; load the history again")
    return cfg


def _load_other(ws: Workspace, body: dict) -> tuple[comtrade.Record, str]:
    if body.get("hist"):
        cfg = _hist_cfg(ws, body["hist"], body["cfg"])
        return comtrade.load(cfg), cfg.stem
    if body.get("dz5"):
        with _archive(ws, str(body["dz5"]["id"])) as arc:
            n = int(body["dz5"]["number"])
            return arc.record(n), f"record {n}"
    sub = _new_id(ws, "ovl")
    paths = [ws.save(f, sub) for f in body["files"]]
    cfg = next((p for p in paths if p.suffix.lower() == ".cfg"), None)
    if not cfg:
        raise ValueError("choose the .cfg and .dat files of the record to compare")
    return comtrade.load(cfg), cfg.stem


def api_viewer_overlay(ws: Workspace, body: dict) -> dict:
    """A second record's analogs and binaries on the open record's time axis (see core.overlay)."""
    a = ws.record(body["rec"])
    b, name = _load_other(ws, body)
    off = ov.b_offset_ms(a, b, body.get("mode", "trigger"), float(body.get("offset_ms") or 0))
    ta = a.times_s()
    t0a = ta[fa.trigger_index(a)]
    step = max(1, -(-a.n_samples // VIEWER_POINTS))
    t_dst = [(t - t0a) * 1000 for t in ta[::step]]
    tb = b.times_s()
    t0b = tb[fa.trigger_index(b)]
    t_src = [(t - t0b) * 1000 + off for t in tb]
    n = fa.samples_per_cycle(b)
    cps = b.line_freq / b.rates[0][0]
    tag = body.get("tag") or "B"
    channels = []
    for c in b.analogs:
        if not c.scaling_is_finite:
            continue
        head, _, tail = c.name.rpartition(":")
        k = c.primary / c.secondary if c.ps == "S" and c.secondary else 1.0
        v = [x * k for x in c.values()]
        rms = [abs(z) if z is not None else None for z in fa.phasor_series(v, n, cps)]
        channels.append({"name": f"{tag} · {c.name}", "group": f"{tag} · {head or c.name}", "label": tail or c.name,
                         "unit": c.unit, "y": [_sig(x) for x in ov.resample(t_src, v, t_dst)],
                         "yr": [_sig(x) for x in ov.resample(t_src, rms, t_dst)]})
    binaries = []
    for bt in fa.binary_traces(b):
        binaries.append({"channel": f"{tag} · {bt.channel}", "initial": bt.initial,
                         "on": [(s0 + off, s1 + off) for s0, s1 in bt.on]})
    summ = fsum.summarize(b)
    return _clean({"name": name, "tag": tag, "offset_ms": off, "mode": body.get("mode", "trigger"),
                   "start": str(b.start), "rate_hz": b.rates[0][0], "sentence": summ.sentence(),
                   "channels": channels, "binaries": binaries})


def api_viewer_calc(ws: Workspace, body: dict) -> dict:
    """A calculated channel from a formula over the open record (see core.calc), in primary values."""
    rec = ws.record(body["rec"])
    chans = {}
    for c in rec.analogs:
        if c.scaling_is_finite:
            k = c.primary / c.secondary if c.ps == "S" and c.secondary else 1.0
            chans[c.name] = [x * k for x in c.values()]
    try:
        y, used = calc.evaluate(str(body["formula"]), calc.Context(chans, rec.rates[0][0], rec.line_freq))
    except calc.FormulaError as e:
        raise ValueError(str(e)) from None
    step = max(1, -(-rec.n_samples // VIEWER_POINTS))
    rms = fa.phasor_series(y, fa.samples_per_cycle(rec), rec.line_freq / rec.rates[0][0])
    return _clean({"name": str(body.get("name") or body["formula"])[:80], "formula": body["formula"],
                   "used": list(dict.fromkeys(used)),
                   "y": [_sig(x) for x in y[::step]],
                   "yr": [_sig(abs(z)) if z is not None else None for z in rms[::step]]})


def api_history(ws: Workspace, body: dict) -> dict:
    """One row per record, from a set of COMTRADE files or an opened .dz5 archive."""
    rows, errors, note = [], [], ""
    if body.get("id") is not None and body.get("id") != "":
        note = ("Records read from a .dz5 hold the measured channels only. The relay's calculated channels "
                "(such as 87T Idiff and Irest) are only in COMTRADE exports, so their health is not checked here.")
        with _archive(ws, str(body["id"])) as arc:
            for r in arc.record_list():
                try:
                    row = hist.record_row(f"record {r['number']}", arc.record(int(r["number"])))
                    row["open"] = {"dz5": {"id": str(body["id"]), "number": int(r["number"])}}
                    rows.append(row)
                except Exception as e:  # noqa: BLE001 - one bad record must not stop the history
                    errors.append(f"record {r['number']}: {type(e).__name__}: {e}")
    else:
        sub = _new_id(ws, "hist")
        paths = [ws.save(f, sub) for f in body["files"]]
        for cfg in sorted(p for p in paths if p.suffix.lower() == ".cfg"):
            try:
                row = hist.record_row(cfg.stem, comtrade.load(cfg))
                row["open"] = {"hist": sub, "cfg": cfg.name}
                rows.append(row)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{cfg.name}: {type(e).__name__}: {e}")
        if not rows and not errors:
            raise ValueError("choose the .cfg and .dat files of the records (all of them at once)")
    return _clean({"rows": hist.sort_rows(rows), "errors": errors, "note": note})


def api_viewer_spectrum(ws: Workspace, body: dict) -> dict:
    """Harmonics 0-15 of one channel in the window ending at a sample (sample = full-resolution index)."""
    rec = ws.record(body["rec"])
    c = next(x for x in rec.analogs if x.name == body["channel"])
    end = min(max(int(body["index"]) + 1, 1), rec.n_samples)
    rate, f = rec.rates[0][0], rec.line_freq
    sp = fsum.spectrum(c.values(), end, rate, f, 15)
    ratio = c.primary / c.secondary if c.ps == "S" and body.get("primary", True) else (
        c.secondary / c.primary if c.ps == "P" and not body.get("primary", True) else 1.0)
    fund = sp[1] if len(sp) > 1 else math.nan
    floor = 0.05 * (c.secondary if c.ps == "S" else c.primary) if c.unit == "A" else 0.0
    ok = math.isfinite(fund) and fund > max(floor, 1e-12)
    return _clean({"channel": c.name, "unit": c.unit, "window_samples": fsum.harmonic_window(rate, f),
                   "rms": [x * ratio for x in sp], "pct": [100 * x / fund if ok else math.nan for x in sp],
                   "too_small": not ok})


def api_viewer_teax(ws: Workspace, body: dict) -> dict:
    """Transformer sides, 87T characteristic and the settings of the recorded functions, from a TEA-X."""
    rec = ws.record(body["rec"])
    doc = teax.load(ws.save(body["file"], body["rec"] + "_teax"))
    ws.teax[body["rec"]] = doc
    out: dict = {"name": body["file"]["name"], "sides": [], "characteristic": None, "notes": []}
    for fg in d87.transformer_sides(doc):
        try:
            sd_ = d87.side_from_teax(doc, fg, "")
            out["sides"].append({"name": fg, "rated_current": sd_.rated_current, "vector_group": sd_.vector_group,
                                 "eliminate_i0": sd_.eliminate_i0})
        except (KeyError, ValueError) as e:
            out["notes"].append(f"{fg}: {e}")
    try:
        out["characteristic"] = asdict(d87.characteristic_from_teax(doc))
    except (KeyError, ValueError):
        pass
    summ = fsum.summarize(rec)
    fns = list(dict.fromkeys(summ.functions_operated + summ.functions_picked_up))
    out["settings"] = fsum.settings_for_functions(doc, fns)
    return _clean(out)


def api_viewer_diff87t(ws: Workspace, body: dict) -> dict:
    """Computed Idiff/Irest per phase over the record, the characteristic, and the relay's own values."""
    rec = ws.record(body["rec"])
    sides = [d87.Side(s.get("name") or s["mp"], (f"{s['mp']}:I A", f"{s['mp']}:I B", f"{s['mp']}:I C"),
                      float(s["rated_current"]), int(s["vector_group"]), bool(s["eliminate_i0"]))
             for s in body["sides"]]
    if len(sides) < 2:
        raise ValueError("choose at least two sides")
    char = d87.Characteristic(**{k: float(v) for k, v in body["char"].items()})
    step = max(1, -(-rec.n_samples // 4000))
    pts = d87.evaluate(rec, sides, step=step)
    irest_max = max([max(p.irest) for p in pts] + [char.intersection2 * 1.3])
    relay = {}
    times = rec.times_s()
    t0 = times[fa.trigger_index(rec)]
    for c in rec.analogs:
        low = c.name.lower()
        for key, tag in (("idiff", "i diff."), ("irest", "i restr.")):
            if tag in low and low[-1] in "abc" and low.rstrip("abc").endswith("phs "):
                relay.setdefault(key, {})["ABC".index(low[-1].upper())] = (c.name, c.values() if c.scaling_is_finite else None)
    idx = [min(max(int(round((t / 1000 + t0) * rec.rates[0][0])), 0), rec.n_samples - 1) for t in (p.t_ms for p in pts)]
    relay_out = {k: [{"channel": v[i][0], "y": [_sig(v[i][1][j]) for j in idx] if v[i][1] else None} if i in v else None
                     for i in range(3)] for k, v in relay.items()}
    return _clean({
        "t_ms": [p.t_ms for p in pts],
        "idiff": [[_sig(p.idiff[i], 5) for p in pts] for i in range(3)],
        "irest": [[_sig(p.irest[i], 5) for p in pts] for i in range(3)],
        "curve": d87.characteristic_curve(char, irest_max * 1.1),
        "characteristic": asdict(char), "relay": relay_out,
        "summary": asdict(d87.summarize("record", pts, char)),
    })


def _opt_ms(body: dict, key: str) -> float | None:
    v = body.get(key)
    return None if v in (None, "") else float(v)


def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "record"


def api_viewer_report(ws: Workspace, body: dict) -> dict:
    """The one-page fault report (HTML that prints to PDF) of an open record."""
    rec = ws.record(body["rec"])
    d87_in = None
    if body.get("sides") and body.get("char"):
        sides = [d87.Side(s.get("name") or s["mp"], (f"{s['mp']}:I A", f"{s['mp']}:I B", f"{s['mp']}:I C"),
                          float(s["rated_current"]), int(s["vector_group"]), bool(s["eliminate_i0"]))
                 for s in body["sides"]]
        if len(sides) >= 2:
            d87_in = (sides, d87.Characteristic(**{k: float(v) for k, v in body["char"].items()}))
    scrub = [x for x in body.get("scrub") or [] if str(x).strip()]
    opts = fr.ReportOptions(
        title=body.get("title") or None, from_ms=_opt_ms(body, "from_ms"), to_ms=_opt_ms(body, "to_ms"),
        at_ms=_opt_ms(body, "at_ms"), primary=bool(body.get("primary", True)), scrub=scrub,
        teax_doc=ws.teax.get(body["rec"]) if body.get("settings", True) else None, d87=d87_in,
        analyst_notes=str(body.get("notes") or ""), source=str(body.get("name") or ""))
    page = fr.build(rec, opts)
    base = "fault_report" if scrub else _safe_name(f"fault_report_{body.get('name') or rec.device_id}")
    return {"filename": base + ".html", "html": page}


def api_viewer_export(ws: Workspace, body: dict) -> dict:
    """CSV, or a new COMTRADE pair, of the chosen channels and time window. Source files are not touched."""
    rec = ws.record(body["rec"])
    chans = body.get("channels") or None
    lo, hi = _opt_ms(body, "from_ms"), _opt_ms(body, "to_ms")
    base = _safe_name(str(body.get("name") or rec.device_id or "record"))
    if body.get("format") == "comtrade":
        station = body.get("station")
        device = body.get("device")
        cfg, dat = cw.to_comtrade(rec, chans, lo, hi, station=station or None, device=device or None)
        return {"files": [{"name": base + "_export.cfg", "text": cfg}, {"name": base + "_export.dat", "text": dat}]}
    text = cw.to_csv(rec, chans, lo, hi, primary=bool(body.get("primary", True)))
    return {"files": [{"name": base + ".csv", "text": text}]}


def api_diff(ws: Workspace, body: dict) -> dict:
    a, b = ws.save(body["a"], "diff_a"), ws.save(body["b"], "diff_b")
    da, db = teax.load(a), teax.load(b)
    changes = sd.diff(da, db)
    return {"a": {"name": a.name, "project": da.project, "settings": len(da.settings)},
            "b": {"name": b.name, "project": db.project, "settings": len(db.settings)},
            "changes": [asdict(c) for c in changes]}


def api_find(ws: Workspace, body: dict) -> dict:
    p = ws.save(body["file"], "find")
    d = teax.load(p)
    hits = d.find(body.get("text", ""))[:300]
    return {"project": d.project, "version": d.app_config_version, "hardware": d.hardware,
            "total": len(d.settings),
            "settings": [{"uid": s.uid, "path": s.path, "name": s.name, "value": s.display(),
                          "raw": s.values.get(1, ""), "read_only": s.read_only} for s in hits]}


def api_edit(ws: Workspace, body: dict) -> dict:
    src = ws.save(body["file"], "edit_src")
    changes = {k: str(v) for k, v in body["changes"].items() if str(v).strip() != ""}
    if not changes:
        raise ValueError("no values to change")
    out_name = body.get("out_name") or f"{src.stem}_edited{src.suffix}"
    out = ws.dir / "edit_out" / Path(out_name).name
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    edit_file(src, out, list(changes.items()))
    diff = sd.diff(teax.load(src), teax.load(out))
    return {"name": out.name, "b64": base64.b64encode(out.read_bytes()).decode(),
            "changes": [asdict(c) for c in diff]}


def api_scl(ws: Workspace, body: dict) -> dict:
    return _scl_view(ws.save(body["file"], "scl"))


def _scl_view(p: Path) -> dict:
    doc = scl.load(p)
    return {
        "header": {"id": doc.header_id, "version": doc.header_version, "revision": doc.header_revision, "tool": doc.tool},
        "ieds": [asdict(i) for i in doc.ieds.values()],
        "control_blocks": [{"ref": c.ref, "kind": c.kind, "dataset": c.dataset, "items": len(c.fcdas),
                            "subscribers": c.subscribers, "address": c.address, "app_id": c.app_id}
                           for c in doc.control_blocks],
        "subscriptions": [{"subscriber": s, "control_block": cb, "inputs": n}
                          for (s, cb), n in sc.subscriptions(doc).items()],
        "issues": [asdict(i) for i in sc.check(doc)],
    }


# ---------- DIGSI project archives (.dz5), read only ----------

def _archive(ws: Workspace, aid: str) -> dz5.Archive:
    if aid not in ws.archives:
        raise ValueError("open the archive again")
    return dz5.Archive(ws.archives[aid])


def api_dz5_open(ws: Workspace, body: dict) -> dict:
    """Open a .dz5 by its path on this computer, or as an uploaded file."""
    if body.get("path"):
        p = Path(str(body["path"]).strip().strip('"')).expanduser()
        if p.suffix.lower() != ".dz5" or not p.is_file():
            raise ValueError(f"not a .dz5 file: {p}")
    else:
        p = ws.save(body["file"], f"dz5_{len(ws.archives)}")
    aid = str(len(ws.archives))
    ws.archives[aid] = p
    with dz5.Archive(p) as arc:
        inv = arc.inventory()
        logs = arc.logs()
        records = arc.record_list()
    return {"id": aid, "name": p.name, "project": inv.project, "digsi_version": inv.digsi_version,
            "devices": [{"name": d, "log": logs.get(d, [])} for d in inv.device_logs],
            "scd": inv.scd, "records": records, "has_object_store": inv.has_object_store}


def api_dz5_record(ws: Workspace, body: dict) -> dict:
    with _archive(ws, str(body["id"])) as arc:
        return _record_view(arc.record(int(body["number"])))


def api_dz5_station(ws: Workspace, body: dict) -> dict:
    with _archive(ws, str(body["id"])) as arc:
        name = str(body["scd"])
        if name not in arc.inventory().scd:
            raise ValueError(f"{name} is not a station file in this archive")
        out = ws.dir / f"dz5_scd_{body['id']}" / Path(name).name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(arc.read(name))
    return _scl_view(out)


# ---------- SIPROTEC Tools retrieve folders, read only ----------

def _retrieved(ws: Workspace, body: dict) -> list[rt.Retrieve]:
    if str(body.get("id")) not in ws.retrieves:
        raise ValueError("open the folder again")
    return ws.retrieves[str(body["id"])]


def _device(ws: Workspace, body: dict) -> rt.Retrieve:
    found, k = _retrieved(ws, body), int(body["device"])
    if not 0 <= k < len(found):
        raise ValueError("no such device")
    return found[k]


def _issue_count(r: rt.Retrieve, issues: list) -> int | None:
    from siprotec_toolkit.knowledge import known_issues as ki

    if not issues or not r.device_type or ki.parse_version(r.firmware) is None:
        return None
    return sum(h.status == "affected" for h in ki.match(r.device_type, r.firmware, issues))


def api_retrieve_open(ws: Workspace, body: dict) -> dict:
    """Open a folder (or zip) that SIPROTEC Tools wrote, by its path on this computer."""
    from siprotec_toolkit.knowledge import known_issues as ki

    path = str(body.get("path") or "").strip() or str(rt.default_folder())
    rid = str(len(ws.retrieves))
    found = rt.scan(path, ws.dir / f"retrieve{rid}")
    ws.retrieves[rid] = found
    issues = ki.load()
    return _clean({"id": rid, "path": path, "copy_root": str(rt.DEFAULT_COPY_ROOT.resolve()),
                   "devices": [{**rt.summary(r), "known_issues": _issue_count(r, issues)} for r in found],
                   "history": [{**h, "steps": [{**s, "from": str(s["from"] or ""), "to": str(s["to"] or "")}
                                               for s in h["steps"]]} for h in rt.history(found)]})


def api_retrieve_log(ws: Workspace, body: dict) -> dict:
    return rt.log_events(_device(ws, body), str(body.get("log") or ""), str(body.get("words") or ""))


def api_retrieve_save(ws: Workspace, body: dict) -> dict:
    """Copy the opened device folders into the toolkit's git-ignored data folder."""
    new, there = rt.save_copy(_retrieved(ws, body), rt.DEFAULT_COPY_ROOT)
    return {"copied": len(new), "already_there": len(there), "folder": str(rt.DEFAULT_COPY_ROOT.resolve())}


def api_viewer_retrieve(ws: Workspace, body: dict) -> dict:
    """Open one retrieved COMTRADE record in the viewer."""
    r, k = _device(ws, body), int(body["record"])
    if not 0 <= k < len(r.records):
        raise ValueError("no such record")
    out = _viewer_payload(ws, comtrade.load(r.records[k]), _new_id(ws, "rtv"))
    out["name"] = f"{r.name} {r.records[k].stem}"
    return out


# ---------- Network capture (pcap/pcapng), read only ----------

def api_capture(ws: Workspace, body: dict) -> dict:
    if body.get("path"):
        p = Path(str(body["path"]).strip().strip('"')).expanduser()
        if p.suffix.lower() not in (".pcap", ".pcapng", ".cap") or not p.is_file():
            raise ValueError(f"not a .pcap or .pcapng file: {p}")
    else:
        p = ws.save(body["file"], "capture")
    scd = ws.save(body["scd"], "capture_scd") if body.get("scd") else None
    link = float(body.get("link_mbps") or 100)
    return _clean(capc.analyze(p, scd, link_mbps=link))


# ---------- Live MMS (read only) ----------

_HOST = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")


def _survey_view(sid: str, entry: dict) -> dict:
    snap = entry["snapshot"]
    doms = []
    for d in snap.get("domains", []):
        doms.append({"name": d["name"], "variables": len(d.get("variables", [])), "lns": d.get("lns", {}),
                     "datasets": d.get("datasets", {}), "control_blocks": d.get("control_blocks", []),
                     "supervision": d.get("supervision", []), "quality": d.get("quality", [])[:200],
                     "quality_bad": len(d.get("quality", [])), "quality_checked": d.get("quality_checked", 0)})
    out = {"id": sid, "host": snap.get("host"), "port": snap.get("port"), "identify": snap.get("identify", {}),
           "duration_s": round(snap.get("finished", 0) - snap.get("started", 0), 2), "requests": snap.get("requests"),
           "server_max_pdu": snap.get("server_max_pdu"), "time": snap.get("time"), "errors": snap.get("errors", []),
           "domains": doms, "has_trace": entry.get("trace") is not None}
    if entry.get("compare"):
        out["compare"] = entry["compare"]
    return _clean(out)


def api_mms_survey(ws: Workspace, body: dict) -> dict:
    """Connect to one device, read it (no writes of any kind), disconnect."""
    if body.get("confirm") is not True:
        raise ValueError("tick the confirmation first: this reads a live device over MMS")
    host = str(body.get("host", "")).strip()
    if not _HOST.match(host):
        raise ValueError("enter the device's IP address")
    port = int(body.get("port") or 102)
    opt = mms_browse.Options(quality=bool(body.get("quality", True)),
                             domains=[x.strip() for x in str(body.get("domains") or "").split(",") if x.strip()])
    trace = MmsTrace()
    with MmsConnection(host, port, timeout=float(body.get("timeout") or 10), trace=trace) as c:
        snap = mms_browse.survey(c, opt)
    sid = str(len(ws.mms))
    ws.mms[sid] = {"snapshot": snap, "trace": trace}
    if body.get("scd"):
        ws.mms[sid]["compare"] = mms_compare.compare(snap, ws.save(body["scd"], f"mms_scd_{sid}"),
                                                     body.get("ied") or None)
    return _survey_view(sid, ws.mms[sid])


def api_mms_open(ws: Workspace, body: dict) -> dict:
    """Open a saved survey (JSON from the Download button) for review and SCD comparison."""
    snap = json.loads(base64.b64decode(body["file"]["b64"]))
    if "domains" not in snap:
        raise ValueError("not a saved MMS survey")
    sid = str(len(ws.mms))
    ws.mms[sid] = {"snapshot": snap, "trace": None}
    if body.get("scd"):
        ws.mms[sid]["compare"] = mms_compare.compare(snap, ws.save(body["scd"], f"mms_scd_{sid}"),
                                                     body.get("ied") or None)
    return _survey_view(sid, ws.mms[sid])


def api_mms_compare(ws: Workspace, body: dict) -> dict:
    entry = ws.mms.get(str(body["id"]))
    if not entry:
        raise ValueError("read the device again")
    entry["compare"] = mms_compare.compare(entry["snapshot"], ws.save(body["scd"], f"mms_scd_{body['id']}"),
                                           body.get("ied") or None)
    return _survey_view(str(body["id"]), entry)


def api_mms_names(ws: Workspace, body: dict) -> dict:
    entry = ws.mms.get(str(body["id"]))
    if not entry:
        raise ValueError("read the device again")
    dom = next((d for d in entry["snapshot"]["domains"] if d["name"] == body["domain"]), None)
    if dom is None:
        raise ValueError("unknown logical device")
    text = str(body.get("filter") or "").lower()
    names = [n for n in dom.get("variables", []) if text in n.lower()]
    return {"domain": dom["name"], "total": len(names), "names": names[:2000]}


def api_mms_download(ws: Workspace, body: dict) -> dict:
    sid = str(body["id"])
    entry = ws.mms.get(sid)
    if not entry:
        raise ValueError("read the device again")
    host = _safe_name(str(entry["snapshot"].get("host", "device")))
    what = body.get("what")
    if what == "snapshot":
        return {"name": f"mms_{host}.json", "b64": base64.b64encode(json.dumps(entry["snapshot"], indent=1).encode()).decode()}
    if entry.get("trace") is None:
        raise ValueError("no trace for a survey opened from a file")
    out = ws.dir / f"mms_trace_{sid}.pcap"
    if what == "trace_json":
        entry["trace"].save_json(out.with_suffix(".json"))
        return {"name": f"mms_trace_{host}.json", "b64": base64.b64encode(out.with_suffix(".json").read_bytes()).decode()}
    entry["trace"].save_pcap(out)
    return {"name": f"mms_trace_{host}.pcap", "b64": base64.b64encode(out.read_bytes()).decode()}


def api_sessions(root: Path, guides_root: Path | None = None) -> dict:
    """Recorded sessions (root) and derived guides (guides_root). key = "<kind>/<folder>"."""
    out = []
    for kind, base in (("recorded", root), ("derived", guides_root)):
        if base is None or not base.exists():
            continue
        for log_path in sorted(base.glob("*/steplog.json")):
            key = f"{kind}/{log_path.parent.name}"
            try:
                log = steplog.load(log_path)
            except Exception as e:  # noqa: BLE001 - show broken logs, don't hide them
                out.append({"id": log_path.parent.name, "key": key, "kind": kind, "error": str(e)})
                continue
            s = log["session"]
            review = _load_review(log_path.parent)
            out.append({"id": s["id"], "key": key, "kind": kind, "title": s["title"], "device": s.get("device", ""),
                        "started": s.get("started", ""), "steps": len(log["steps"]),
                        "screens": sum(1 for st in log["steps"] if st.get("screens", {}).get("after")),
                        "reviewed": len(review), "flagged": sum(1 for r in review.values() if r["verdict"] != "ok"),
                        "guide": (log_path.parent / "guide.html").exists()})
    return {"root": str(root.resolve()), "guides_root": str(guides_root.resolve()) if guides_root else "",
            "sessions": out}


# ---------- guide review ----------

REVIEW_FILE = "review.json"
VERDICTS = {"ok", "wrong_ref", "wrong_step"}


def _load_review(folder: Path) -> dict[str, dict]:
    f = folder / REVIEW_FILE
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _guide_folder(roots: dict[str, Path | None], key: str) -> Path:
    kind, _, name = key.partition("/")
    base = roots.get(kind)
    if base is None or not name or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError("unknown guide")
    folder = (base / name).resolve()
    if base.resolve() not in folder.parents or not (folder / "steplog.json").exists():
        raise ValueError("unknown guide")
    return folder


def api_review_get(roots: dict[str, Path | None], key: str) -> dict:
    folder = _guide_folder(roots, key)
    log = steplog.load(folder / "steplog.json")
    steps = [{"n": st["n"], "stage": st["stage"], "action": st["action"], "ui_path": st.get("ui_path", ""),
              "manual_refs": st.get("manual_refs", []), "screen": st.get("screens", {}).get("after", ""),
              "changes": len(st.get("verified_changes", []))} for st in log["steps"]]
    return {"key": key, "title": log["session"]["title"], "steps": steps, "review": _load_review(folder)}


def api_review_save(roots: dict[str, Path | None], body: dict) -> dict:
    """Save one step's verdict. Corrections land in review.json next to the guide; nothing else changes."""
    folder = _guide_folder(roots, body["guide"])
    n = int(body["n"])
    log = steplog.load(folder / "steplog.json")
    if not 1 <= n <= len(log["steps"]):
        raise ValueError(f"no step {n}")
    verdict = body["verdict"]
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {sorted(VERDICTS)}")
    entry: dict = {"verdict": verdict, "action": log["steps"][n - 1]["action"],
                   "comment": str(body.get("comment", ""))[:2000]}
    if verdict == "wrong_ref":
        cr = body.get("correct_ref") or {}
        ref = {k: cr[k] for k in ("doc", "section", "url") if cr.get(k)}
        if cr.get("page"):
            ref["page"] = int(cr["page"])
        entry["correct_ref"] = ref
        entry["was"] = log["steps"][n - 1].get("manual_refs", [])
    review = _load_review(folder)
    review[str(n)] = entry
    (folder / REVIEW_FILE).write_text(json.dumps(review, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"saved": n, "reviewed": len(review)}


def api_knowledge_rules(ws: Workspace, body: dict) -> dict:
    from siprotec_toolkit.knowledge import pack

    entries = pack.find(body.get("query", ""), topic=body.get("topic", ""), kind=body.get("kind", ""))
    return {"share": pack.share_mode(), "topics": sorted({e.topic for e in pack.load()}),
            "entries": [pack.as_dict(e) for e in entries]}


def api_knowledge_issues(ws: Workspace, body: dict) -> dict:
    from siprotec_toolkit.knowledge import known_issues as ki

    if body.get("file"):
        from siprotec_toolkit.formats import teax_model
        dev = teax_model.load(ws.save(body["file"], "knowledge"))
        device_type, version = dev.device_type, dev.app_version
    else:
        device_type, version = body.get("device_type", "").strip(), body.get("version", "").strip()
    if not device_type or not version:
        raise ValueError("Give a device type and version, or a TEA-X export.")
    issues = ki.load()
    if not issues:
        return {"device_type": device_type, "version": version, "table": False, "issues": []}
    hits = ki.match(device_type, version, issues, body.get("words", ""))
    return {"device_type": device_type, "version": version, "table": True,
            "affected": sum(h.status == "affected" for h in hits),
            "unclear": sum(h.status == "check" for h in hits),
            "issues": [{**asdict(h.issue), "status": h.status, "why": h.why} for h in hits[:400]]}


def api_knowledge_svload(ws: Workspace, body: dict) -> dict:
    from siprotec_toolkit.agent import tools

    streams = [x.strip() for x in str(body.get("streams", "")).replace(",", " ").split() if x.strip()]
    return tools.sv_load(streams, link_mbps=float(body.get("link_mbps") or 100), limit=float(body.get("limit") or 0.6),
                         goose_bytes=int(body.get("goose_bytes") or 0), goose_min_ms=float(body.get("goose_min_ms") or 0))


def api_knowledge_search(ws: Workspace, body: dict) -> dict:
    from siprotec_toolkit.knowledge import manuals

    db = manuals.default_db()
    hits = manuals.search_any(body.get("query", ""), db, limit=int(body.get("limit", 10)), doc=body.get("doc", ""))
    return {"indexed": [d for d, _ in manuals.documents(db)], "hits": [asdict(h) for h in hits]}


ROUTES = {"/api/record": api_record, "/api/viewer": api_viewer,
          "/api/viewer/spectrum": api_viewer_spectrum, "/api/viewer/teax": api_viewer_teax,
          "/api/viewer/diff87t": api_viewer_diff87t, "/api/viewer/dz5": api_viewer_dz5,
          "/api/viewer/history_open": api_viewer_history_open, "/api/viewer/overlay": api_viewer_overlay,
          "/api/viewer/calc": api_viewer_calc, "/api/viewer/report": api_viewer_report,
          "/api/viewer/export": api_viewer_export, "/api/history": api_history, "/api/diff": api_diff, "/api/find": api_find,
          "/api/edit": api_edit, "/api/scl": api_scl, "/api/dz5/open": api_dz5_open,
          "/api/dz5/record": api_dz5_record, "/api/dz5/station": api_dz5_station,
          "/api/retrieve/open": api_retrieve_open, "/api/retrieve/log": api_retrieve_log,
          "/api/retrieve/save": api_retrieve_save, "/api/viewer/retrieve": api_viewer_retrieve,
          "/api/capture": api_capture, "/api/mms/survey": api_mms_survey, "/api/mms/open": api_mms_open,
          "/api/mms/compare": api_mms_compare, "/api/mms/names": api_mms_names,
          "/api/mms/download": api_mms_download,
          "/api/knowledge/rules": api_knowledge_rules, "/api/knowledge/issues": api_knowledge_issues,
          "/api/knowledge/search": api_knowledge_search, "/api/knowledge/svload": api_knowledge_svload}


def make_handler(ws: Workspace, sessions_root: Path, guides_root: Path | None = None):
    roots = {"recorded": sessions_root, "derived": guides_root}
    page = resources.files("siprotec_toolkit.ui").joinpath("index.html").read_bytes()
    viewer_js = resources.files("siprotec_toolkit.ui").joinpath("viewer.js").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        server_version = f"siprotec-ui/{__version__}"

        def log_message(self, fmt, *args):  # quiet console
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                return self._send(200, page, "text/html; charset=utf-8")
            if path == "/viewer.js":
                return self._send(200, viewer_js, "text/javascript; charset=utf-8")
            if path == "/api/info":
                return self._json(200, {"version": __version__})
            if path == "/api/sessions":
                return self._json(200, api_sessions(sessions_root, guides_root))
            if path == "/api/review":
                try:
                    key = parse_qs(urlparse(self.path).query).get("g", [""])[0]
                    return self._json(200, api_review_get(roots, key))
                except Exception as e:  # noqa: BLE001
                    return self._json(404, {"error": str(e)})
            if path.startswith("/guides/"):
                # /guides/<kind>/<folder>/guide.html or /guides/<kind>/<folder>/screens/NNN.png
                parts = [unquote(x) for x in path.split("/")[2:]]
                if len(parts) >= 3:
                    try:
                        folder = _guide_folder(roots, f"{parts[0]}/{parts[1]}")
                    except ValueError:
                        return self._json(404, {"error": "not found"})
                    f = (folder / "/".join(parts[2:])).resolve()
                    types = {".html": "text/html; charset=utf-8", ".png": "image/png"}
                    if folder in f.parents and f.exists() and f.suffix in types:
                        return self._send(200, f.read_bytes(), types[f.suffix])
            if path.startswith("/sessions/") and path.endswith("/guide.html"):  # older links
                sid = unquote(path.split("/")[2])
                f = (sessions_root / sid / "guide.html").resolve()
                if sessions_root.resolve() in f.parents and f.exists():
                    return self._send(200, f.read_bytes(), "text/html; charset=utf-8")
            self._json(404, {"error": "not found"})

        def do_POST(self):
            fn = ROUTES.get(urlparse(self.path).path)
            if urlparse(self.path).path == "/api/review":
                fn = lambda _ws, body: api_review_save(roots, body)  # noqa: E731
            if not fn:
                return self._json(404, {"error": "not found"})
            if self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}"):
                return self._json(403, {"error": "cross-origin request refused"})
            n = int(self.headers.get("Content-Length", 0))
            if n > MAX_BODY:
                return self._json(413, {"error": "file too large"})
            try:
                body = json.loads(self.rfile.read(n))
                self._json(200, fn(ws, body))
            except Exception as e:  # noqa: BLE001 - report to the page
                self._json(400, {"error": f"{type(e).__name__}: {e}"})

    return Handler


def main() -> None:
    p = argparse.ArgumentParser(description="Local web UI for siprotec-toolkit")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--sessions", default="sessions", help="folder with recorded sessions")
    p.add_argument("--guides", default=str(Path("data") / "guides"), help="folder with derived guides")
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()

    ws = Workspace()
    httpd = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(ws, Path(a.sessions), Path(a.guides)))
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Toolkit UI on {url}  (Ctrl+C to stop)")
    if not a.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        ws.close()


if __name__ == "__main__":
    main()
