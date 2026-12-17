"""Fault record analysis: fundamental phasors and sequence of events."""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass

from siprotec_toolkit.formats.comtrade import AnalogChannel, Record


def samples_per_cycle(rec: Record) -> int:
    """Samples in one power-system cycle, rounded (2000 Hz at 60 Hz gives 33)."""
    return int(round(rec.rates[0][0] / rec.line_freq))


def phasor(values: list[float], end: int, n: int, cycles_per_sample: float | None = None) -> complex:
    """Full-cycle DFT phasor (RMS) of the n samples ending before `end`.

    cycles_per_sample = f / fs. When fs is not a whole multiple of f
    (SIPROTEC 5 records at 2000 Hz on 60 Hz systems) the window is the
    nearest whole number of samples; magnitude ripple stays near 1 %.
    """
    if end < n:
        raise ValueError("not enough samples for one cycle")
    w = 2 * math.pi * (cycles_per_sample if cycles_per_sample is not None else 1 / n)
    window = values[end - n : end]
    acc = sum(v * cmath.exp(-1j * w * k) for k, v in enumerate(window))
    return acc * math.sqrt(2) / n


def rms_series(ch: AnalogChannel, rec: Record) -> list[float]:
    """Fundamental RMS magnitude, one value per sample (NaN for the first cycle)."""
    n = samples_per_cycle(rec)
    cps = rec.line_freq / rec.rates[0][0]
    v = ch.values()
    out = [math.nan] * min(n - 1, len(v))
    for end in range(n, len(v) + 1):
        out.append(abs(phasor(v, end, n, cps)))
    return out


def trigger_index(rec: Record) -> int:
    pre = rec.pretrigger_s
    if pre is None:
        return 0
    return min(int(round(pre * rec.rates[0][0])), rec.n_samples - 1)


@dataclass(frozen=True)
class Event:
    t_ms: float  # relative to trigger
    channel: str
    state: int


def sequence_of_events(rec: Record) -> list[Event]:
    """Every digital state change, plus channels already at 1 when the record starts.

    The CFG "normal state" field is not used: SIPROTEC exports set it to 1
    for every channel, which would flag all of them as abnormal.
    """
    times = rec.times_s()
    t0 = times[trigger_index(rec)] if times else 0.0
    events = []
    for ch in rec.digitals:
        prev = None
        for i, s in enumerate(ch.states):
            if s != prev and (prev is not None or s == 1):
                events.append(Event(round((times[i] - t0) * 1000, 3), ch.name, s))
            prev = s
    return sorted(events, key=lambda e: (e.t_ms, e.channel))


@dataclass(frozen=True)
class PhasorSummary:
    channel: str
    unit: str
    pre_fault: float
    peak: float
    peak_t_ms: float


def phasor_summary(rec: Record, name_parts: list[str], primary: bool = True) -> list[PhasorSummary]:
    """Pre-fault (one cycle before trigger) and peak fundamental RMS per channel."""
    n = samples_per_cycle(rec)
    trig = trigger_index(rec)
    times = rec.times_s()
    out = []
    for part in name_parts:
        ch = rec.analog(part)
        rms = rms_series(ch, rec)
        ratio = 1.0
        if ch.ps == "S" and primary:
            ratio = ch.primary / ch.secondary
        elif ch.ps == "P" and not primary:
            ratio = ch.secondary / ch.primary
        pre = rms[trig - 1] * ratio if trig >= n else math.nan
        finite = [(r, i) for i, r in enumerate(rms) if not math.isnan(r)]
        peak, at = max(finite) if finite else (math.nan, 0)
        out.append(PhasorSummary(ch.name, ch.unit, pre, peak * ratio, round((times[at] - times[trig]) * 1000, 2)))
    return out
