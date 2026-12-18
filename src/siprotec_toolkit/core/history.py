"""One row per record for an archive's history: when, what tripped, how big, can it be trusted."""

from __future__ import annotations

import math

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import fault_summary as fsum
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.formats.comtrade import Record


def record_row(label: str, rec: Record) -> dict:
    """Summary of one record. Peak currents are the largest fundamental RMS per current set, primary."""
    summ = fsum.summarize(rec)
    n = fa.samples_per_cycle(rec)
    cps = rec.line_freq / rec.rates[0][0]
    by_name = {c.name: c for c in rec.analogs}
    peaks = {}
    for ps in fa.phase_sets(rec):
        if ps.kind != "I":
            continue
        best = math.nan
        for name in ps.channels:
            c = by_name[name]
            if not c.scaling_is_finite:
                continue
            k = c.primary / c.secondary if c.ps == "S" and c.secondary else 1.0
            ser = fa.phasor_series(c.values(), n, cps)
            m = max((abs(z) for z in ser if z is not None), default=math.nan)
            if not math.isnan(m) and (math.isnan(best) or m * k > best):
                best = m * k
        peaks[ps.group] = best
    health = rh.check_record(rec)
    trig = rec.trigger or rec.start
    return {
        "label": label,
        "trigger_time": trig.isoformat(sep=" ") if trig else "",
        "duration_ms": round(rec.n_samples / rec.rates[0][0] * 1000, 1) if rec.rates and rec.rates[0][0] else None,
        "fault_number": rec.header.get("Fault number", ""),
        "trigger_name": rec.header.get("Trigger name", ""),
        "fault_type": summ.fault_type,
        "sentence": summ.sentence(),
        "inception_ms": summ.inception_ms,
        "duration_fault_ms": summ.duration_ms,
        "operated": summ.functions_operated,
        "picked_up": summ.functions_picked_up,
        "peak_rms": peaks,
        "health_critical": sum(1 for f in health if f.severity == rh.CRITICAL),
        "health_warning": sum(1 for f in health if f.severity == rh.WARNING),
        "health_channels": sorted({f.channel for f in health}),
        "notes": summ.notes,
    }


def sort_rows(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r["trigger_time"] or "~", r["label"]))
