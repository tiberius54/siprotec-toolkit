"""Automatic fault summary: inception, faulted phases, fault type and timing.

Works from the sampled currents (and voltages, when recorded) plus the
binary traces, so it does not depend on the relay's own calculated
channels. The fault type is a suggestion from simple, documented rules,
not a replica of any relay's phase selector:

  * Inception: the first sample where a phase current differs from the
    same sample one cycle earlier by more than the larger of
    3 x pre-fault noise (90th percentile of that difference before the
    trigger) and 10 % of the pre-fault peak, for 3 samples in a row
    (cycle-difference method). The step must also exceed 5 % of the CT
    primary rating (peak), so test-set and A/D noise on a dead CT is
    not a fault.
  * Voltages count only when the pre-fault VT secondary is >= 20 V RMS;
    below that the VT is not measuring (dead line, test injection).
  * Fault window: the largest fundamental RMS within 1 to 6 cycles after
    inception (or until the current clears).
  * A phase is faulted if its fault RMS is >= 1.5 x its pre-fault RMS and
    >= 50 % of the largest phase's fault RMS, or (when voltages exist) its
    voltage fell by more than 10 %.
  * Ground is involved if |3I0| >= 25 % of the largest phase current.
  * Cleared: the first one-cycle window after inception + 1 cycle in which
    every faulted phase is back under max(1.1 x pre-fault, 5 % of its
    fault RMS); the clearing time is that window's start.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.formats.comtrade import Record

NOISE_FACTOR = 3.0
STEP_FRACTION = 0.10
RUN = 3
FAULT_RATIO = 1.5
SHARE_OF_MAX = 0.5
GROUND_SHARE = 0.25
VOLTAGE_DROP = 0.10
NOISE_PERCENTILE = 0.90
CT_FLOOR = 0.05  # of the CT primary rating, as a peak
MIN_VT_SECONDARY = 20.0  # V RMS; nominal phase-to-ground secondaries are 57-69 V


def harmonic_window(rate: float, f: float, max_cycles: int = 10) -> int:
    """Samples in the shortest whole number of cycles that is (nearly) a whole number of samples.

    A one-cycle DFT leaks the fundamental into the harmonics when fs/f is not
    whole (2000 Hz at 60 Hz = 33.3 samples): a 5 % 5th harmonic reads as
    3-7 % depending on phase. Three cycles at 2000 Hz are exactly 100
    samples, so harmonic analysis uses that window instead.
    """
    for m in range(1, max_cycles + 1):
        x = m * rate / f
        if abs(x - round(x)) < 0.01:
            return int(round(x))
    return int(round(rate / f))


def harmonic_series(values: list[float], rate: float, f: float, order: int) -> list[complex | None]:
    """Phasor series (RMS) of one harmonic (order 1 = fundamental), window from harmonic_window."""
    return fa.phasor_series(values, harmonic_window(rate, f), order * f / rate)


def spectrum(values: list[float], end: int, rate: float, f: float, orders: int = 15) -> list[float]:
    """RMS of harmonics 0..orders in the harmonic_window ending before `end` (index 0 = DC)."""
    n = harmonic_window(rate, f)
    window = values[end - n : end] if end >= n else []
    if len(window) < n or any(math.isnan(v) for v in window):
        return [math.nan] * (orders + 1)
    out = [abs(sum(window) / n)]
    for h in range(1, orders + 1):
        out.append(abs(fa.phasor(values, end, n, h * f / rate)))
    return out


def inception_index(currents: list[list[float]], n: int, trigger: int,
                    floors: list[float] | None = None) -> int | None:
    """Earliest sample where any current departs from its one-cycle-earlier value (see module doc)."""
    best = None
    for i, v in enumerate(currents):
        d = [math.nan] * len(v)
        for k in range(n, len(v)):
            d[k] = abs(v[k] - v[k - n])
        pre_end = max(n + 1, trigger - n // 2)
        pre = sorted(x for x in d[n:pre_end] if not math.isnan(x))
        peak = sorted(abs(x) for x in v[:pre_end] if not math.isnan(x))
        peak_v = peak[int(NOISE_PERCENTILE * (len(peak) - 1))] if peak else 0.0
        noise = pre[int(NOISE_PERCENTILE * (len(pre) - 1))] if pre else 0.0
        thr = max(NOISE_FACTOR * noise, STEP_FRACTION * peak_v, floors[i] if floors else 0.0, 1e-9)
        run = 0
        for k in range(n, len(v)):
            if not math.isnan(d[k]) and d[k] > thr:
                run += 1
                if run == RUN:
                    k0 = k - RUN + 1
                    best = k0 if best is None else min(best, k0)
                    break
            else:
                run = 0
    return best


@dataclass
class SetSummary:
    group: str  # values below are primary RMS in the channel unit
    pre_rms: tuple[float, float, float]
    fault_rms: tuple[float, float, float]
    fault_3i0: float
    faulted: tuple[bool, bool, bool]
    ground: bool


@dataclass
class Timing:
    signal: str
    t_ms: float  # from trigger


@dataclass
class FaultSummary:
    inception_ms: float | None  # from trigger
    fault_type: str  # e.g. "CG", "AB", "ABC", "" when no fault found
    current_set: str  # the set the type was taken from
    sets: list[SetSummary] = field(default_factory=list)
    voltage_drop: dict[str, tuple[float, float, float]] = field(default_factory=dict)  # per V set, fraction 0..1
    cleared_ms: float | None = None
    duration_ms: float | None = None
    pickup: Timing | None = None
    operate: Timing | None = None
    trip_command: Timing | None = None
    breaker_open: Timing | None = None
    functions_picked_up: list[str] = field(default_factory=list)
    functions_operated: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def sentence(self) -> str:
        if self.inception_ms is None:
            return "No fault inception found in the phase currents."
        if not self.fault_type:
            return (f"Currents changed at {self.inception_ms:+.1f} ms, but no phase rose to 1.5x its pre-fault value: "
                    "a load change or switching, not a fault.")
        parts = [f"{self.fault_type or 'No'} fault seen on {self.current_set} at {self.inception_ms:+.1f} ms"]
        if self.duration_ms is not None:
            parts.append(f"cleared after {self.duration_ms:.1f} ms")
        if self.operate:
            parts.append(f"operate {self.operate.t_ms - self.inception_ms:.1f} ms after inception")
        elif self.pickup:
            parts.append("pickup without operate")
        return ", ".join(parts) + "."


def _ch(rec: Record, name: str):
    return next(c for c in rec.analogs if c.name == name)


def _to_primary(ch) -> float:
    return ch.primary / ch.secondary if ch.ps == "S" and ch.secondary else 1.0


def _to_secondary(ch) -> float:
    return ch.secondary / ch.primary if ch.ps == "P" and ch.primary else 1.0


def _rms(series: list[complex | None], k: int) -> float:
    z = series[k] if 0 <= k < len(series) else None
    return abs(z) if z is not None else math.nan


def _function_name(channel: str) -> str:
    """'MV side:51-B 1:Def T-1:Pickup:general' -> 'MV side:51-B 1:Def T-1'."""
    parts = channel.split(":")
    for i, p in enumerate(parts):
        if p in ("Pickup", "Operate"):
            return ":".join(parts[:i])
    return channel


def _first_rise(traces: list[fa.BinaryTrace], test, after_ms: float) -> Timing | None:
    hits = [(on[0], t.channel) for t in traces if test(t.channel) for on in t.on if on[0] >= after_ms]
    if not hits:
        return None
    t, ch = min(hits)
    return Timing(ch, t)


def _breaker_open(rec: Record, after_ms: float) -> Timing | None:
    """First 'Position:open' rising or 'Position:closed' falling of a circuit breaker."""
    times = rec.times_s()
    t0 = times[fa.trigger_index(rec)]
    best = None
    for ch in rec.digitals:
        name = ch.name.lower()
        if "circuit break" not in name or "position" not in name:
            continue
        want = 1 if name.endswith("open") else 0 if name.endswith("closed") else None
        if want is None:
            continue
        for i in range(1, len(ch.states)):
            if ch.states[i] == want and ch.states[i - 1] != want:
                t = round((times[i] - t0) * 1000, 3)
                if t >= after_ms and (best is None or t < best.t_ms):
                    best = Timing(ch.name, t)
                break
    return best


def summarize(rec: Record) -> FaultSummary:
    n = fa.samples_per_cycle(rec)
    cps = rec.line_freq / rec.rates[0][0]
    trig = fa.trigger_index(rec)
    times = rec.times_s()
    t0 = times[trig]
    ms = lambda k: round((times[k] - t0) * 1000, 3)  # noqa: E731
    sets = fa.phase_sets(rec)
    isets = [s for s in sets if s.kind == "I"]
    vsets = [s for s in sets if s.kind == "V"]
    traces = fa.binary_traces(rec)
    out = FaultSummary(None, "", "")

    curr = {s.group: [[x * _to_primary(_ch(rec, c)) for x in _ch(rec, c).values()] for c in s.channels] for s in isets}
    usable = {g: v for g, v in curr.items() if all(not all(math.isnan(x) for x in ph) for ph in v)}
    if not usable:
        out.notes.append("No usable three-phase current set (…:I A/B/C) in this record.")
        return out
    floors = [CT_FLOOR * math.sqrt(2) * _ch(rec, c).primary for s in isets if s.group in usable for c in s.channels]
    k0 = inception_index([ph for v in usable.values() for ph in v], n, trig, floors)
    for t in traces:
        fn = _function_name(t.channel)
        if ":Pickup" in t.channel and fn not in out.functions_picked_up and t.on and t.on[-1][1] > -1:
            out.functions_picked_up.append(fn)
        if ":Operate" in t.channel and fn not in out.functions_operated:
            out.functions_operated.append(fn)
    if k0 is None:
        out.notes.append("Phase currents show no step change; the record may have been triggered by a binary or a slow change.")
        first_op = _first_rise(traces, lambda c: ":Operate" in c, (times[0] - t0) * 1000 + 1e-6)
        out.pickup = _first_rise(traces, lambda c: ":Pickup" in c, (times[0] - t0) * 1000 + 1e-6)
        if first_op:
            out.operate = first_op
            out.notes.append(f"{_function_name(first_op.signal)} operated at {first_op.t_ms:+.1f} ms with no fault in the "
                             "phase currents. Check the relay's own measured values.")
        return out
    out.inception_ms = ms(k0)

    pre_k = max(n - 1, k0 - n // 2)  # window ending half a cycle before inception
    best_ratio = -1.0
    clear_k = None
    for g, phases in usable.items():
        ser = [fa.phasor_series(v, n, cps) for v in phases]
        pre = tuple(_rms(s, pre_k) for s in ser)
        lo, hi = min(k0 + n, len(phases[0]) - 1), min(k0 + 6 * n, len(phases[0]) - 1)
        fault = tuple(max((_rms(s, k) for k in range(lo, hi + 1) if not math.isnan(_rms(s, k))), default=math.nan) for s in ser)
        kmax = max(range(lo, hi + 1), key=lambda k: sum(_rms(s, k) or 0 for s in ser))
        zs = [s[kmax] or 0j for s in ser]
        i0 = abs(sum(zs))
        top = max(f for f in fault if not math.isnan(f)) if any(not math.isnan(f) for f in fault) else 0.0
        faulted = tuple(bool(f >= FAULT_RATIO * max(p, 1e-12) and f >= SHARE_OF_MAX * top) for f, p in zip(fault, pre))
        ground = top > 0 and i0 >= GROUND_SHARE * top
        out.sets.append(SetSummary(g, pre, fault, i0, faulted, ground))  # type: ignore[arg-type]
        ratio = top / max(max(pre), 1e-12)
        if any(faulted) and ratio > best_ratio:
            best_ratio = ratio
            out.current_set = g
            # clearing: every faulted phase back under its limit
            for k in range(k0 + n, len(phases[0])):
                if all(not f or _rms(s, k) <= max(1.1 * p, 0.05 * fv)
                       for f, s, p, fv in zip(faulted, ser, pre, fault)):
                    clear_k = k - n + 1
                    break
            else:
                clear_k = None
    for vs in vsets:
        chans = [_ch(rec, c) for c in vs.channels]
        ser = [fa.phasor_series(c.values(), n, cps) for c in chans]
        pre = [_rms(s, pre_k) for s in ser]
        if any(math.isnan(p) or p * _to_secondary(c) * (1000 if c.unit.lower() == "kv" else 1) < MIN_VT_SECONDARY
               for p, c in zip(pre, chans)):
            out.notes.append(f"{vs.group}: no voltage before the fault (VT secondary under {MIN_VT_SECONDARY:g} V), so voltages are not used.")
            continue
        during = [min((_rms(s, k) for k in range(min(k0 + n, len(s) - 1), min(k0 + 6 * n, len(s) - 1) + 1)), default=math.nan) for s in ser]
        if all(p > 0 for p in pre):
            out.voltage_drop[vs.group] = tuple(max(0.0, 1 - d / p) for d, p in zip(during, pre))  # type: ignore[assignment]

    chosen = next((s for s in out.sets if s.group == out.current_set), None)
    if chosen is None:
        out.fault_type = ""
    else:
        phases = [p for p, f in zip("ABC", chosen.faulted) if f]
        for drops in out.voltage_drop.values():
            phases += [p for p, d in zip("ABC", drops) if d > VOLTAGE_DROP and p not in phases]
        phases.sort()
        out.fault_type = "ABC" if len(phases) == 3 else "".join(phases) + ("G" if chosen.ground else "")
        if out.voltage_drop and not any(max(d) > VOLTAGE_DROP for d in out.voltage_drop.values()):
            out.notes.append("Voltages did not drop: a remote fault, a load or inrush event, or a test injection.")
    if clear_k is not None:
        out.cleared_ms = ms(clear_k)
        out.duration_ms = round(out.cleared_ms - out.inception_ms, 3)

    # first change after the record starts (signals already on at the first sample are states, not events)
    start = (times[0] - t0) * 1000 + 1e-6
    out.pickup = _first_rise(traces, lambda c: ":Pickup" in c, start)
    out.operate = _first_rise(traces, lambda c: ":Operate" in c, start)
    out.trip_command = _first_rise(traces, lambda c: "trip" in c.lower() and "cmd" in c.lower() or c.lower().endswith(":trip"), start)
    out.breaker_open = _breaker_open(rec, start)
    if out.pickup and not out.operate:
        out.notes.append("Protection picked up but nothing operated in this record.")
    first_op = out.operate
    if first_op and (out.inception_ms is None or not out.fault_type or first_op.t_ms < out.inception_ms - 1000 / rec.line_freq):
        out.notes.append(f"{_function_name(first_op.signal)} operated at {first_op.t_ms:+.1f} ms with no fault in the "
                         "phase currents at that time. Check the relay's own measured values.")
    return out


def harmonic_ratio_series(values: list[float], rate: float, f: float, order: int,
                          floor: float = 0.0) -> list[float | None]:
    """Harmonic RMS as a fraction of the fundamental, per sample (None while the fundamental is under `floor`)."""
    h1 = harmonic_series(values, rate, f, 1)
    hh = harmonic_series(values, rate, f, order)
    return [abs(b) / abs(a) if a is not None and b is not None and abs(a) > max(floor, 1e-12) else None
            for a, b in zip(h1, hh)]


def settings_for_functions(doc, functions: list[str]) -> list[dict]:
    """TEA-X settings of the recorded functions.

    A record names a function as 'MV side:51-B 1:Def T-1'; the TEA-X path of
    the same block is 'MV side > 51-B 1 > Def T-1'. Group indications are
    summaries, not blocks, so they are skipped.
    """
    rows, seen = [], set()
    for fn in functions:
        if "Group indicat." in fn:
            continue
        prefix = " > ".join(fn.split(":"))
        for st in doc.settings:
            if (st.path == prefix or st.path.startswith(prefix + " > ")) and st.uid not in seen and st.visible:
                seen.add(st.uid)
                rows.append({"function": fn, "path": st.path, "name": st.name, "unit": st.unit,
                             "values": {str(k): v for k, v in sorted(st.values.items())}, "uid": st.uid})
    return rows
