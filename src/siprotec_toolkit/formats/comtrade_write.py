"""Export part of a record: CSV, or a new ASCII COMTRADE (IEEE C37.111-1999) file pair.

Exports never touch the source files. Values are written in primary or
secondary units as asked; analog channels whose scaling is not finite are
left out (they hold no usable samples).
"""

from __future__ import annotations

import math
from datetime import timedelta

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.formats.comtrade import AnalogChannel, Record


def _factor(c: AnalogChannel, primary: bool) -> float:
    if primary:
        return c.primary / c.secondary if c.ps == "S" and c.secondary else 1.0
    return c.secondary / c.primary if c.ps == "P" and c.primary else 1.0


def _window(rec: Record, from_ms: float | None, to_ms: float | None) -> tuple[list[int], list[float]]:
    times = rec.times_s()
    t0 = times[fa.trigger_index(rec)]
    ms = [(t - t0) * 1000 for t in times]
    idx = [i for i, t in enumerate(ms) if (from_ms is None or t >= from_ms - 1e-9) and (to_ms is None or t <= to_ms + 1e-9)]
    if not idx:
        raise ValueError("the time window holds no samples")
    return idx, ms


def _pick(rec: Record, channels: list[str] | None) -> list[AnalogChannel]:
    ok = [c for c in rec.analogs if c.scaling_is_finite]
    if channels is None:
        return ok
    by = {c.name: c for c in ok}
    missing = [n for n in channels if n not in by]
    if missing:
        raise ValueError(f"not in the record or not usable: {', '.join(missing)}")
    return [by[n] for n in channels]


def to_csv(rec: Record, channels: list[str] | None = None, from_ms: float | None = None,
           to_ms: float | None = None, primary: bool = True, digitals: bool = True) -> str:
    """Time from trigger (ms), the chosen analogs, then every digital that changes."""
    idx, ms = _window(rec, from_ms, to_ms)
    an = _pick(rec, channels)
    dig = [t.channel for t in fa.binary_traces(rec)] if digitals else []
    dmap = {d.name: d for d in rec.digitals}
    unit = lambda c: c.unit  # noqa: E731
    head = ["time_ms"] + [f"{c.name} [{unit(c)}{'' if primary else ' sec'}]" for c in an] + dig
    vals = [[v * _factor(c, primary) for v in c.values()] for c in an]
    q = lambda s: '"' + s.replace('"', '""') + '"' if any(x in s for x in ',"\n') else s  # noqa: E731
    lines = [",".join(q(h) for h in head)]
    for i in idx:
        row = [f"{ms[i]:.4f}"] + ["" if math.isnan(v[i]) else f"{v[i]:.6g}" for v in vals]
        row += [str(dmap[d].states[i]) for d in dig]
        lines.append(",".join(row))
    return "\n".join(lines) + "\n"


def to_comtrade(rec: Record, channels: list[str] | None = None, from_ms: float | None = None,
                to_ms: float | None = None, station: str | None = None, device: str | None = None,
                digitals: bool = True) -> tuple[str, str]:
    """(cfg text, dat text) of a new ASCII COMTRADE 1999 record holding the window and channels.

    Analogs keep their own primary/secondary flag and ratios; samples are
    re-quantised to 32-bit integer codes with a per-channel scale.
    """
    idx, ms = _window(rec, from_ms, to_ms)
    an = _pick(rec, channels)
    dig_names = [t.channel for t in fa.binary_traces(rec)] if digitals else []
    dmap = {d.name: d for d in rec.digitals}
    dig = [dmap[n] for n in dig_names]
    rate = rec.rates[0][0]
    times = rec.times_s()
    start = (rec.start + timedelta(seconds=times[idx[0]])) if rec.start else None
    trig = rec.trigger or (rec.start + timedelta(seconds=rec.pretrigger_s or 0) if rec.start else None)

    vals, scales = [], []
    for c in an:
        v = [c.values()[i] for i in idx]
        peak = max((abs(x) for x in v if not math.isnan(x)), default=0.0)
        a = peak / 2_000_000_000 if peak > 0 else 1.0
        vals.append(v)
        scales.append(a)

    def stamp(t):
        return t.strftime("%d/%m/%Y,%H:%M:%S.%f") if t else "01/01/1970,00:00:00.000000"

    cfg = [f"{station if station is not None else rec.station},{device if device is not None else rec.device_id},1999",
           f"{len(an) + len(dig)},{len(an)}A,{len(dig)}D"]
    for k, (c, a) in enumerate(zip(an, scales), 1):
        cfg.append(f"{k},{c.name},{c.phase},{c.circuit},{c.unit},{a:.9e},0,{c.skew},-2147483647,2147483647,"
                   f"{c.primary:g},{c.secondary:g},{c.ps}")
    for k, d in enumerate(dig, 1):
        cfg.append(f"{k},{d.name},{d.phase},{d.circuit},{d.normal}")
    cfg += [f"{rec.line_freq:g}", "1", f"{rate:f},{len(idx)}", stamp(start), stamp(trig), "ASCII", "1"]
    dat = []
    for n, i in enumerate(idx):
        us = round((times[i] - times[idx[0]]) * 1e6)
        codes = ["" if math.isnan(v[n]) else str(round(v[n] / a)) for v, a in zip(vals, scales)]
        dat.append(",".join([str(n + 1), str(us)] + codes + [str(d.states[i]) for d in dig]))
    return "\n".join(cfg) + "\n", "\n".join(dat) + "\n"
