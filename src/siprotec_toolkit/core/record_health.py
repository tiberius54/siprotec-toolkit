"""Integrity checks for COMTRADE records.

These answer "can this channel be trusted?" before any protection analysis
uses it. Each finding names the channel, the rule broken and the evidence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from siprotec_toolkit.formats.comtrade import AnalogChannel, Record

CRITICAL = "critical"
WARNING = "warning"

# A channel whose samples sit on its min/max code this often is not measuring.
RAIL_FRACTION = 0.5
# Fewer distinct codes than this over a whole record means no real waveform.
MIN_DISTINCT_CODES = 16


@dataclass(frozen=True)
class Finding:
    severity: str
    channel: str
    rule: str
    detail: str


def check_channel(ch: AnalogChannel) -> list[Finding]:
    out: list[Finding] = []
    codes = [c for c in ch.codes if not math.isnan(c)]
    n = len(codes)

    if not ch.scaling_is_finite:
        out.append(Finding(CRITICAL, ch.name, "non_finite_scaling",
                           f"multiplier a={ch.a!r}, offset b={ch.b!r}; no sample can be converted"))

    if n:
        lo, hi = min(codes), max(codes)
        outside = sum(1 for c in codes if c < ch.min_code or c > ch.max_code)
        if outside:
            out.append(Finding(CRITICAL, ch.name, "code_out_of_range",
                               f"{outside}/{n} samples outside {ch.min_code}..{ch.max_code} "
                               f"(seen {lo:g}..{hi:g})"))
        railed = sum(1 for c in codes if c in (ch.min_code, ch.max_code))
        if railed / n >= RAIL_FRACTION:
            out.append(Finding(CRITICAL, ch.name, "pinned_to_rail",
                               f"{railed}/{n} samples ({railed / n:.0%}) at min or max code"))
        distinct = len(set(codes))
        if n >= 100 and distinct < MIN_DISTINCT_CODES:
            out.append(Finding(WARNING, ch.name, "few_distinct_codes",
                               f"only {distinct} distinct codes over {n} samples"))

    if ch.scaling_is_finite and ch.a != 0 and n:
        span = abs(ch.a) * (ch.max_code - ch.min_code)
        if ch.unit.startswith("I/I") and span > 1e6:
            out.append(Finding(CRITICAL, ch.name, "implausible_full_scale",
                               f"full scale {span:.3g} {ch.unit}; per-unit channels should span tens, not millions"))
    return out


def check_record(rec: Record) -> list[Finding]:
    out: list[Finding] = []
    for ch in rec.analogs:
        out.extend(check_channel(ch))
    expected = rec.rates[-1][1] if rec.rates else None
    if expected and expected != rec.n_samples:
        out.append(Finding(WARNING, "(record)", "sample_count_mismatch",
                           f"CFG declares {expected} samples, DAT has {rec.n_samples}"))
    return out
