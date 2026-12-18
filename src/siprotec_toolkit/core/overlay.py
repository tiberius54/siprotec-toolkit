"""Put a second record on the first record's time axis (overlay and comparison).

Alignment modes, all expressed as the time of record B's trigger on record
A's axis (A's trigger = 0 ms):

  * "trigger": both triggers at 0 ms (the usual comparison of two faults).
  * "absolute": B's trigger at (B trigger time - A trigger time), from the
    COMTRADE time stamps; use it for two relays that saw the same event and
    whose clocks are synchronised.
  * a manual offset in ms is added on top of either mode.

Samples are linearly interpolated onto A's sample times, so records with
different sampling rates line up. Outside B's span the result is None.
"""

from __future__ import annotations

import bisect
import math

from siprotec_toolkit.formats.comtrade import Record


def trigger_time(rec: Record):
    return rec.trigger or rec.start


def b_offset_ms(a: Record, b: Record, mode: str = "trigger", manual_ms: float = 0.0) -> float:
    """Where B's trigger lands on A's axis, in ms."""
    if mode == "trigger":
        base = 0.0
    elif mode == "absolute":
        ta, tb = trigger_time(a), trigger_time(b)
        if ta is None or tb is None:
            raise ValueError("a record has no time stamp, so absolute alignment is not possible")
        base = (tb - ta).total_seconds() * 1000
    else:
        raise ValueError(f"unknown alignment mode {mode!r}")
    return base + manual_ms


def resample(t_src: list[float], y_src: list[float | None], t_dst: list[float]) -> list[float | None]:
    """Linear interpolation of (t_src, y_src) at t_dst; None outside the source span or next to a gap."""
    out: list[float | None] = []
    n = len(t_src)
    for t in t_dst:
        if n == 0 or t < t_src[0] or t > t_src[-1]:
            out.append(None)
            continue
        i = bisect.bisect_left(t_src, t)
        if i < n and t_src[i] == t:
            v = y_src[i]
            out.append(None if v is None or (isinstance(v, float) and math.isnan(v)) else v)
            continue
        a, b = y_src[i - 1], y_src[i]
        if a is None or b is None or math.isnan(a) or math.isnan(b):
            out.append(None)
            continue
        f = (t - t_src[i - 1]) / (t_src[i] - t_src[i - 1])
        out.append(a + f * (b - a))
    return out
