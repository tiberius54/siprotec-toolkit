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


# ---- Viewer support: phasor series, symmetrical components, binary intervals --

A = cmath.exp(2j * math.pi / 3)
_RESYNC = 256  # recompute a window exactly this often so float error can't build up


def phasor_series(values: list[float], n: int, cycles_per_sample: float) -> list[complex | None]:
    """Fundamental phasor (RMS) of the one-cycle window ending at each sample.

    Element k is the phasor of values[k-n+1 .. k], or None for the first n-1
    samples and for any window that holds a NaN. Same result as `phasor`,
    computed with a sliding DFT so long records stay fast.
    """
    w = 2 * math.pi * cycles_per_sample
    back = cmath.exp(1j * w)
    last = cmath.exp(-1j * w * (n - 1))
    scale = math.sqrt(2) / n
    out: list[complex | None] = [None] * len(values)
    acc: complex | None = None
    for end in range(n, len(values) + 1):
        new, old = values[end - 1], values[end - n - 1] if end > n else 0.0
        if acc is None or (end - n) % _RESYNC == 0 or math.isnan(new) or math.isnan(old):
            window = values[end - n : end]
            if any(math.isnan(v) for v in window):
                acc = None
                continue
            acc = sum(v * cmath.exp(-1j * w * k) for k, v in enumerate(window))
        else:
            acc = (acc - old) * back + new * last
        out[end - 1] = acc * scale
    return out


def symmetrical(a: complex, b: complex, c: complex) -> tuple[complex, complex, complex]:
    """Zero, positive and negative sequence of three phase phasors (ABC rotation)."""
    return ((a + b + c) / 3, (a + A * b + A * A * c) / 3, (a + A * A * b + A * c) / 3)


@dataclass(frozen=True)
class PhaseSet:
    group: str  # e.g. "CT XFMR"
    kind: str  # "I" or "V"
    channels: tuple[str, str, str]  # full names of phases A, B, C


def phase_sets(rec: Record) -> list[PhaseSet]:
    """Three-phase groups named '<group>:I A/B/C' or '<group>:V A/B/C' (SIPROTEC 5 export names)."""
    names = {c.name for c in rec.analogs}
    out = []
    for c in rec.analogs:
        head, sep, tail = c.name.rpartition(":")
        if sep and tail in ("I A", "V A"):
            kind = tail[0]
            trio = tuple(f"{head}:{kind} {p}" for p in "ABC")
            if all(t in names for t in trio):
                out.append(PhaseSet(head, kind, trio))  # type: ignore[arg-type]
    return out


@dataclass(frozen=True)
class BinaryTrace:
    channel: str
    initial: int
    on: list[tuple[float, float]]  # (start_ms, end_ms) relative to trigger, for every stretch at 1


def binary_traces(rec: Record, only_active: bool = True) -> list[BinaryTrace]:
    """Stretches at state 1 for each digital channel, in record order.

    With only_active, channels that stay 0 for the whole record are left
    out; SIPROTEC records carry 100+ binaries and most never move.
    """
    times = rec.times_s()
    if not times:
        return []
    t0 = times[trigger_index(rec)]
    ms = [round((t - t0) * 1000, 3) for t in times]
    end_ms = ms[-1] + (ms[-1] - ms[-2] if len(ms) > 1 else 0.0)
    out = []
    for ch in rec.digitals:
        on, start = [], None
        for i, s in enumerate(ch.states):
            if s and start is None:
                start = ms[i]
            elif not s and start is not None:
                on.append((start, ms[i]))
                start = None
        if start is not None:
            on.append((start, end_ms))
        if on or not only_active:
            out.append(BinaryTrace(ch.name, ch.states[0] if ch.states else 0, on))
    return out
