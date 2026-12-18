"""One-page fault report: a self-contained HTML file that prints cleanly to PDF.

Everything in it is computed by ``core`` (summary, phasors, sequence
components, events, record health, optional 87T recompute and TEA-X
settings); this module only lays it out. Plots are inline SVG, so the file
needs no network and no scripts.

``scrub`` replaces names (station, device, anything else) with neutral
placeholders everywhere in the report, for reports that leave the company.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field
from datetime import timedelta

from siprotec_toolkit.core import diff87t as d87
from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import fault_summary as fs
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.formats.comtrade import Record

PHASE_COLORS = ("#257de0", "#f47230", "#00b894")
OTHER_COLORS = ("#7a5195", "#5e6070", "#2f4b7c", "#a05195")
MAX_POINTS = 1200  # per trace in a plot
MAX_EVENTS = 300


@dataclass
class ReportOptions:
    title: str | None = None
    from_ms: float | None = None  # plot window, from trigger; None = automatic
    to_ms: float | None = None
    at_ms: float | None = None  # phasor instant; None = 1.5 cycles after inception
    primary: bool = True
    scrub: list[str] = field(default_factory=list)  # names to hide, in order: station, device, others
    teax_doc: object | None = None  # a parsed TEA-X: adds the settings of the recorded functions
    d87: tuple[list[d87.Side], d87.Characteristic] | None = None
    analyst_notes: str = ""
    source: str = ""  # file name shown in the footer


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _fmt(v: float | None, d: int = 1) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    a = abs(v)
    if a >= 1e5:
        return f"{v:,.0f}"
    return f"{v:,.{d}f}" if a >= 1 or a == 0 else f"{v:.3g}"


def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return [lo]
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step) * step
    out, v = [], first
    while v <= hi + 1e-9 * step:
        out.append(round(v, 10))
        v += step
    return out


def _factor(c, primary: bool) -> float:
    if primary:
        return c.primary / c.secondary if c.ps == "S" and c.secondary else 1.0
    return c.secondary / c.primary if c.ps == "P" and c.primary else 1.0


def _ms(rec: Record) -> list[float]:
    times = rec.times_s()
    t0 = times[fa.trigger_index(rec)]
    return [(t - t0) * 1000 for t in times]


def _window(ms: list[float], s: fs.FaultSummary, o: ReportOptions) -> tuple[float, float]:
    lo, hi = ms[0], ms[-1]
    if o.from_ms is not None or o.to_ms is not None:
        a = lo if o.from_ms is None else max(lo, o.from_ms)
        b = hi if o.to_ms is None else min(hi, o.to_ms)
        if b <= a:
            raise ValueError("the plot window holds no samples")
        return a, b
    if hi - lo <= 1000:
        return lo, hi
    c = s.inception_ms if s.inception_ms is not None else 0.0
    end = c + max(300.0, (s.duration_ms or 0) + 150)
    return max(lo, c - 100), min(hi, end)


def _plot(title: str, traces: list[tuple[str, str, list[float], list[float]]], unit: str, lo: float, hi: float,
          marks: list[tuple[float, str]]) -> str:
    """traces: (label, colour, t_ms, y). A small SVG strip with a shared time axis."""
    W, H, Lm, Rm, T, B = 760, 170, 64, 10, 18, 24
    ys = [y for _, _, t, v in traces for x, y in zip(t, v) if lo <= x <= hi and math.isfinite(y)]
    if not ys:
        return ""
    ymin, ymax = min(ys), max(ys)
    if ymin == ymax:
        ymin, ymax = ymin - 1, ymax + 1
    pad = (ymax - ymin) * 0.06
    ymin, ymax = ymin - pad, ymax + pad

    def X(t):
        return Lm + (t - lo) / (hi - lo) * (W - Lm - Rm)

    def Y(v):
        return T + (ymax - v) / (ymax - ymin) * (H - T - B)

    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{_e(title)}">',
           f'<text x="{Lm}" y="12" class="pt">{_e(title)} [{_e(unit)}]</text>']
    for v in _ticks(ymin, ymax, 4):
        out.append(f'<line x1="{Lm}" x2="{W - Rm}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="g"/>'
                   f'<text x="{Lm - 5}" y="{Y(v) + 3:.1f}" class="ax" text-anchor="end">{_fmt(v, 0)}</text>')
    for v in _ticks(lo, hi, 8):
        out.append(f'<line x1="{X(v):.1f}" x2="{X(v):.1f}" y1="{T}" y2="{H - B}" class="g"/>'
                   f'<text x="{X(v):.1f}" y="{H - B + 13}" class="ax" text-anchor="middle">{_fmt(v, 0)}</text>')
    for j, (t, label) in enumerate(sorted(m for m in marks if lo <= m[0] <= hi)):
        out.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{T}" y2="{H - B}" class="mk"/>'
                   f'<text x="{X(t) + 3:.1f}" y="{T + 9 + 10 * (j % 4)}" class="mkt">{_e(label)}</text>')
    lx = Lm + 7 * len(title) + 7 * len(unit) + 40
    for label, col, t, v in traces:
        idx = [i for i, x in enumerate(t) if lo <= x <= hi]
        step = max(1, -(-len(idx) // MAX_POINTS))
        pts, seg = [], []
        for i in idx[::step]:
            if math.isfinite(v[i]):
                seg.append(f"{X(t[i]):.1f},{Y(v[i]):.1f}")
            elif seg:
                pts.append(seg)
                seg = []
        if seg:
            pts.append(seg)
        for s in pts:
            out.append(f'<polyline points="{" ".join(s)}" fill="none" stroke="{col}" stroke-width="1.1"/>')
        out.append(f'<rect x="{lx}" y="5" width="10" height="3" fill="{col}"/>'
                   f'<text x="{lx + 13}" y="10" class="ax">{_e(label)}</text>')
        lx += 14 + 6.5 * len(label) + 12
    out.append(f'<rect x="{Lm}" y="{T}" width="{W - Lm - Rm}" height="{H - T - B}" class="fr"/></svg>')
    return "".join(out)


def _binaries(traces: list[fa.BinaryTrace], lo: float, hi: float) -> str:
    rows = [t for t in traces if any(a < hi and b > lo for a, b in t.on)]
    if not rows:
        return ""
    W, Lm, Rm, ROW, T = 760, 230, 10, 15, 4
    H = T + ROW * len(rows) + 20

    def X(t):
        return Lm + (min(max(t, lo), hi) - lo) / (hi - lo) * (W - Lm - Rm)

    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Binary signals">']
    for r, tr in enumerate(rows):
        y = T + r * ROW
        if r % 2:
            out.append(f'<rect x="0" y="{y}" width="{W}" height="{ROW}" fill="#f7f8f9"/>')
        name = tr.channel if len(tr.channel) <= 40 else "…" + tr.channel[-39:]
        out.append(f'<text x="{Lm - 6}" y="{y + 11}" class="ax" text-anchor="end">{_e(name)}</text>')
        for a, b in tr.on:
            if a < hi and b > lo:
                out.append(f'<rect x="{X(a):.1f}" y="{y + 3}" width="{max(1.0, X(b) - X(a)):.1f}" height="{ROW - 6}" fill="#009999"/>')
    for v in _ticks(lo, hi, 8):
        out.append(f'<line x1="{X(v):.1f}" x2="{X(v):.1f}" y1="{T}" y2="{H - 20}" class="g"/>'
                   f'<text x="{X(v):.1f}" y="{H - 7}" class="ax" text-anchor="middle">{_fmt(v, 0)}</text>')
    out.append("</svg>")
    return "".join(out)


def _phasor_svg(title: str, vals: list[tuple[str, complex, str]]) -> str:
    W, C, Rr = 220, 110, 84
    mx = max((abs(z) for _, z, _ in vals), default=0) or 1.0
    out = [f'<svg viewBox="0 0 {W} {W}" role="img" aria-label="{_e(title)} phasors" class="ph">',
           f'<circle cx="{C}" cy="{C}" r="{Rr}" fill="none" stroke="#d9dbe0"/>',
           f'<line x1="{C - Rr}" x2="{C + Rr}" y1="{C}" y2="{C}" class="g"/><line y1="{C - Rr}" y2="{C + Rr}" x1="{C}" x2="{C}" class="g"/>']
    for label, z, col in vals:
        x, y = C + z.real / mx * Rr, C - z.imag / mx * Rr
        out.append(f'<line x1="{C}" y1="{C}" x2="{x:.1f}" y2="{y:.1f}" stroke="{col}" stroke-width="2"/>'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.5" fill="{col}"/>'
                   f'<text x="{x + (6 if x >= C else -6):.1f}" y="{y + (12 if y >= C else -4):.1f}" class="ax" '
                   f'text-anchor="{"start" if x >= C else "end"}">{_e(label)}</text>')
    out.append(f'<text x="4" y="12" class="pt">{_e(title)}</text></svg>')
    return "".join(out)


def _mag_ang(z: complex | None, f: float, d: int = 1) -> str:
    if z is None:
        return "–"
    return f"{_fmt(abs(z) * f, d)} ∠ {math.degrees(math.atan2(z.imag, z.real)):+.1f}°"


def _table(head: list[str], rows: list[list[str]], cls: str = "") -> str:
    h = "".join(f"<th>{_e(x)}</th>" for x in head)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>'


def _scrub(text: str, names: list[str]) -> str:
    placeholders = ["Station", "Device"]
    for i, name in enumerate(n for n in names if n and n.strip()):
        ph = placeholders[i] if i < len(placeholders) else f"Name {i - 1}"
        for form in {name, _e(name)}:
            text = re.sub(re.escape(form), ph, text, flags=re.IGNORECASE)
    return text


CSS = """
:root{--ink:#000028;--petrol:#009999;--muted:#5e6070;--line:#d9dbe0;--bad:#c0262d;--warn:#b26a00}
*{box-sizing:border-box}body{font:13px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1b1b2b;margin:0;background:#fff}
header{background:var(--ink);color:#fff;padding:14px 24px;border-bottom:4px solid var(--petrol)}
header h1{font-size:19px;margin:0 0 4px}header .sub{color:#c9d3e0;font-size:12px}
main{padding:12px 24px;max-width:820px}h2{font-size:14px;color:var(--ink);border-bottom:1px solid var(--line);padding-bottom:3px;margin:18px 0 8px}
.lead{font-size:15px;font-weight:600;margin:8px 0}.note{color:var(--warn)}.muted{color:var(--muted)}
table{border-collapse:collapse;width:100%;margin:4px 0 8px;font-size:12px}th,td{text-align:left;padding:3px 6px;border-bottom:1px solid #eef0f3;vertical-align:top}
th{color:var(--muted);font-weight:600}td.n,th.n{text-align:right}.kv td:first-child{color:var(--muted);width:34%}
svg{width:100%;height:auto;display:block;margin:2px 0 6px}svg.ph{width:220px;display:inline-block;margin-right:8px}
.g{stroke:#eef0f3}.fr{fill:none;stroke:var(--line)}.mk{stroke:var(--bad);stroke-dasharray:3 3}.mkt{font-size:9px;fill:var(--bad)}
.ax{font-size:9.5px;fill:var(--muted)}.pt{font-size:11px;fill:#1b1b2b;font-weight:600}
.bad{color:var(--bad);font-weight:600}.ok{color:#007a3d;font-weight:600}
footer{color:var(--muted);font-size:11px;padding:10px 24px 24px;border-top:1px solid var(--line);margin-top:16px}
.notes{white-space:pre-wrap;border-left:3px solid var(--petrol);padding:4px 10px;background:#f5fafa}
@media print{header{-webkit-print-color-adjust:exact;print-color-adjust:exact}h2{break-after:avoid}svg,table{break-inside:avoid}main{max-width:none}}
@page{size:A4;margin:12mm}
"""


def build(rec: Record, opts: ReportOptions | None = None) -> str:
    o = opts or ReportOptions()
    s = fs.summarize(rec)
    ms = _ms(rec)
    lo, hi = _window(ms, s, o)
    rate, f = rec.rates[0][0], rec.line_freq
    n = fa.samples_per_cycle(rec)
    cps = f / rate
    trig = fa.trigger_index(rec)
    unit_tag = "" if o.primary else " sec"

    # instant for phasors: 1.5 cycles after inception (fully in the fault), else 1 cycle after trigger
    # (no fault found: at the trigger, the state the relay reacted to)
    if o.at_ms is not None:
        at = o.at_ms
    elif s.inception_ms is not None and s.fault_type:
        at = s.inception_ms + 1.5 * 1000 / f
    else:
        at = 0.0
    k_at = min(range(len(ms)), key=lambda i: abs(ms[i] - at))
    k_at = max(k_at, n - 1)
    at = ms[k_at]

    marks = [(0.0, "trigger")]
    if s.inception_ms is not None:
        marks.append((s.inception_ms, "inception"))
    if s.trip_command:
        marks.append((s.trip_command.t_ms, "trip"))
    if s.breaker_open:
        marks.append((s.breaker_open.t_ms, "CB open"))
    marks.append((at, "phasors"))

    # ---- header facts
    start = rec.start
    trig_time = rec.trigger or (start + timedelta(seconds=rec.pretrigger_s or 0) if start else None)
    title = o.title or f"Fault report – {rec.device_id or 'record'}"
    facts = [
        ["Station / device", f"{_e(rec.station)} / {_e(rec.device_id)}"],
        ["Trigger time", _e(trig_time.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]) if trig_time else "–"],
        ["Record", f"{_fmt(ms[-1] - ms[0], 0)} ms, {_fmt(-ms[0], 0)} ms before trigger, "
                   f"{_fmt(rate, 0)} Hz sampling, {_fmt(f, 0)} Hz system"],
        ["Channels", f"{len(rec.analogs)} analog, {len(rec.digitals)} binary"],
        ["Values in", "primary units" if o.primary else "secondary units"],
    ]

    # ---- summary + timing
    timing = []
    for label, t in (("Fault inception", s.inception_ms), ("Fault cleared", s.cleared_ms)):
        if t is not None:
            timing.append([label, "", f'<span class="n">{t:+.1f} ms</span>'])
    for label, tm in (("First pickup", s.pickup), ("First operate", s.operate),
                      ("Trip command", s.trip_command), ("Breaker open", s.breaker_open)):
        if tm:
            timing.append([label, _e(tm.signal), f"{tm.t_ms:+.1f} ms"])
    if s.duration_ms is not None:
        timing.append(["Fault duration", "", f"{s.duration_ms:.1f} ms"])

    sets_rows = []
    for st in s.sets:
        ph = "".join(p for p, b in zip("ABC", st.faulted) if b)
        tag = (ph + (" + ground" if st.ground else "")) if ph else "none faulted"
        sets_rows.append([_e(st.group), " / ".join(_fmt(v) for v in st.pre_rms), " / ".join(_fmt(v) for v in st.fault_rms),
                          _fmt(st.fault_3i0), _e(tag)])
    vdrop = [[_e(g), " / ".join(f"{v * 100:.0f} %" for v in d)] for g, d in s.voltage_drop.items()]

    # ---- plots
    by_name = {c.name: c for c in rec.analogs}
    plots = []
    used = set()
    for ps in fa.phase_sets(rec):
        chs = [by_name[x] for x in ps.channels]
        if not all(c.scaling_is_finite for c in chs):
            continue
        used.update(ps.channels)
        tr = [(c.name.rpartition(":")[2], PHASE_COLORS[i], ms, [v * _factor(c, o.primary) for v in c.values()])
              for i, c in enumerate(chs)]
        plots.append(_plot(f"{ps.group} – {'currents' if ps.kind == 'I' else 'voltages'}", tr, chs[0].unit + unit_tag, lo, hi, marks))
    others = [c for c in rec.analogs if c.name not in used and c.scaling_is_finite]
    if not fa.phase_sets(rec):  # no SIPROTEC groups: plot channels one strip per unit, max 3 per strip
        by_unit: dict[str, list] = {}
        for c in others:
            by_unit.setdefault(c.unit, []).append(c)
        for unit, chs in by_unit.items():
            for j in range(0, len(chs), 3):
                part = chs[j:j + 3]
                tr = [(c.name, (PHASE_COLORS if len(part) == 3 else OTHER_COLORS)[i], ms,
                       [v * _factor(c, o.primary) for v in c.values()]) for i, c in enumerate(part)]
                plots.append(_plot(", ".join(c.name for c in part), tr, unit + unit_tag, lo, hi, marks))
    traces = fa.binary_traces(rec)
    bin_svg = _binaries(traces, lo, hi)

    # ---- phasors and sequence at the chosen instant
    ph_svgs, seq_rows = [], []
    for ps in fa.phase_sets(rec):
        chs = [by_name[x] for x in ps.channels]
        if not all(c.scaling_is_finite for c in chs):
            continue
        k = fa.phasor_series  # local alias
        zs = [k(c.values()[k_at - n + 1:k_at + 1], n, cps)[-1] for c in chs]
        if any(z is None for z in zs):
            continue
        fac = _factor(chs[0], o.primary) / math.sqrt(2)  # peak phasor -> RMS
        ph_svgs.append(_phasor_svg(ps.group + (" I" if ps.kind == "I" else " V"),
                                   [(p, z * fac, PHASE_COLORS[i]) for i, (p, z) in enumerate(zip("ABC", zs))]))
        z0, z1, z2 = fa.symmetrical(*zs)
        nm = ("I0", "I1", "I2") if ps.kind == "I" else ("V0", "V1", "V2")
        seq_rows.append([_e(ps.group), _e(chs[0].unit + unit_tag)] + [_mag_ang(z, fac) for z in zs] +
                        [f"{nm[0]} {_mag_ang(z0, fac)}", f"{nm[1]} {_mag_ang(z1, fac)}", f"{nm[2]} {_mag_ang(z2, fac)}"])

    # ---- events
    ev = [e for e in fa.sequence_of_events(rec) if lo <= e.t_ms <= hi]
    more = len(ev) - MAX_EVENTS
    ev_rows = [[f"{e.t_ms:+.1f}", _e(e.channel), "on" if e.state else "off"] for e in ev[:MAX_EVENTS]]

    # ---- health
    health = rh.check_record(rec)
    h_rows = [[f'<span class="{"bad" if x.severity == "error" else "note"}">{_e(x.severity)}</span>',
               _e(x.channel), _e(x.rule), _e(x.detail)] for x in health]

    # ---- settings + 87T
    settings_html = ""
    if o.teax_doc is not None:
        fns = sorted(set(s.functions_operated) | set(s.functions_picked_up))
        rows = fs.settings_for_functions(o.teax_doc, fns)
        if rows:
            groups = sorted({k for r in rows for k in r["values"]})
            settings_html = _table(["Function", "Setting"] + [f"Group {g}" for g in groups],
                                   [[_e(r["function"]), _e(r["name"])] +
                                    [_e(f'{r["values"].get(g, "")} {r["unit"] or ""}'.strip()) for g in groups] for r in rows])
        else:
            settings_html = '<p class="muted">No TEA-X settings match the functions in this record.</p>'
    d87_html = ""
    if o.d87 is not None:
        sides, char = o.d87
        step = max(1, -(-rec.n_samples // 4000))
        pts = d87.evaluate(rec, sides, step=step)
        sm = d87.summarize("record", pts, char)
        verdict = ('<span class="bad">inside the operate region</span>' if sm.operate_points
                   else '<span class="ok">stays below the characteristic</span>')
        d87_html = _table(["", "Phase A", "Phase B", "Phase C"], [
            ["Pre-fault Idiff (I/Iref)"] + [_fmt(v, 3) for v in sm.pre_idiff],
            ["Max Idiff (I/Iref)"] + [_fmt(v, 3) for v in sm.max_idiff],
            ["at (ms)"] + [f"{v:+.1f}" for v in sm.max_idiff_t_ms],
        ]) + (f"<p>Recomputed from the phase currents of {', '.join(_e(x.name) for x in sides)}: the largest Idiff / "
              f"operate level is <b>{_fmt(sm.max_margin, 3)}</b> at {sm.max_margin_t_ms:+.1f} ms, so the differential "
              f"{verdict} (threshold {_fmt(char.threshold, 2)} I/Iref, {sm.operate_points} windows above).</p>")

    # ---- assemble
    parts = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{_e(title)}</title>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'><style>{CSS}</style></head><body>",
             f"<header><h1>{_e(title)}</h1><div class='sub'>Relay Engineering Toolkit · fault report</div></header><main>",
             f"<p class='lead'>{_e(s.sentence())}</p>"]
    parts += [f"<p class='note'>{_e(x)}</p>" for x in s.notes]
    if o.analyst_notes.strip():
        parts.append(f"<h2>Analyst notes</h2><div class='notes'>{_e(o.analyst_notes.strip())}</div>")
    parts.append("<h2>Record</h2>" + _table(["Item", "Value"], facts, "kv"))
    if timing:
        parts.append("<h2>Timing (from trigger)</h2>" + _table(["Event", "Signal", "Time"], timing))
    if s.functions_operated or s.functions_picked_up:
        parts.append("<h2>Protection functions</h2>" + _table(["", "Functions"], [
            ["Operated", _e(", ".join(s.functions_operated) or "none")],
            ["Picked up", _e(", ".join(s.functions_picked_up) or "none")]], "kv"))
    if sets_rows:
        parts.append(f"<h2>Currents (RMS{unit_tag or ', primary'})</h2>" +
                     _table(["Set", "Pre-fault A / B / C", "Fault A / B / C", "3I0", "Phases"], sets_rows))
    if vdrop:
        parts.append("<h2>Voltage dip (fault / pre-fault)</h2>" + _table(["Set", "A / B / C"], vdrop))
    parts.append(f"<h2>Waveforms ({_fmt(lo, 0)} to {_fmt(hi, 0)} ms)</h2>" + "".join(plots))
    if bin_svg:
        parts.append("<h2>Binary signals</h2>" + bin_svg)
    if ph_svgs:
        parts.append(f"<h2>Phasors at {at:+.1f} ms (RMS{unit_tag})</h2>" + "".join(ph_svgs) +
                     _table(["Set", "Unit", "A", "B", "C", "Zero", "Positive", "Negative"], seq_rows))
    if d87_html:
        parts.append("<h2>Transformer differential, recomputed</h2>" + d87_html)
    if settings_html:
        parts.append("<h2>Settings of the recorded functions (TEA-X)</h2>" + settings_html)
    if ev_rows:
        parts.append("<h2>Sequence of events</h2>" + _table(["ms", "Signal", "State"], ev_rows) +
                     (f"<p class='muted'>{more} more events not shown.</p>" if more > 0 else ""))
    parts.append("<h2>Record health</h2>" + (_table(["Severity", "Channel", "Check", "Detail"], h_rows) if h_rows
                                              else "<p class='ok'>No problems found in the analog channels.</p>"))
    parts.append(f"</main><footer>Computed by the Relay Engineering Toolkit from {_e(o.source or 'the COMTRADE record')}. "
                 "Phasors use a one-cycle DFT; differential values are recomputed from the recorded currents, "
                 "not read from the relay.</footer></body></html>")
    out = "".join(parts)
    return _scrub(out, o.scrub) if o.scrub else out
