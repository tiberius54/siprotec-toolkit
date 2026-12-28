"""What a time offset between two sample streams does to phasors."""

from __future__ import annotations

import math


def angle_deg(offset_s: float, freq_hz: float) -> float:
    """Phase error between two streams whose clocks differ by offset_s."""
    return 360.0 * freq_hz * offset_s


def false_diff_share(offset_s: float, freq_hz: float) -> float:
    """False differential current, as a share of a through current that enters and leaves equally."""
    return 2 * abs(math.sin(math.radians(angle_deg(offset_s, freq_hz)) / 2))
