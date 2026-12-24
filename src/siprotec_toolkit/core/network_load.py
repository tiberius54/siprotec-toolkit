"""Process bus network load: SV stream and GOOSE bandwidth, streams per link.

The frame model follows the IEC 61850-9-2 / IEC 61869-9 telegram layout
(byte counts as used in the Siemens PA-SOL SV data rate sheet and the
"Guideline for Engineering of Process Bus Networks"):

    wire overhead   48 bytes = preamble 7 + SFD 1 + MAC 12 + 802.1Q tag 4
                               + Ethertype 2 + PRP trailer 6 + CRC 4 + IFG 12
    SV header       15 bytes = APPID 2 + length 2 + reserved 4 + savPDU 2
                               + noASDU 3 + sequence of ASDU 2
    per ASDU        27 + len(svID) + 8 x channels
                    (tag/len 2, svID, smpCnt 4, confRev 6, smpSynch 3,
                     sequence of data 2, gmIdentity 10; each channel is a
                     4-byte value and 4-byte quality)

One frame carries `asdus` samples, so frames per second = sample_rate / asdus.

Siemens rule: traffic in the highest switch class (SV, trip GOOSE, PTP) may
use at most about 60 % of a port. The 9-2 LE data set has 8 channels
(4 I + 4 V) and 1 ASDU at 4000 or 4800 Hz.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

WIRE_OVERHEAD = 48          # bytes with VLAN tag and PRP trailer
PRP_TRAILER = 6
VLAN_TAG = 4
SV_HEADER = 15
ASDU_FIXED = 27             # ASDU bytes besides svID and channel data
CHANNEL_BYTES = 8
GOOSE_WIRE_EXTRA = 24       # preamble 8 + FCS 4 + IFG 12 on top of the frame
LINK_LIMIT = 0.60

_TYPE = re.compile(r"^F(\d+)S(\d+)I(\d+)U(\d+)$", re.I)


@dataclass
class SvStream:
    name: str
    sample_rate: int        # samples per second
    asdus: int
    currents: int
    voltages: int
    svid: str = ""
    svid_len: int = 10

    @property
    def channels(self) -> int:
        return self.currents + self.voltages


def parse_stream_type(text: str) -> tuple[int, int, int, int]:
    """IEC 61869-9 stream type such as F4800S2I12U3 -> (4800, 2, 12, 3)."""
    m = _TYPE.match(text.strip())
    if not m:
        raise ValueError(f"not an IEC 61869-9 stream type: {text!r} (expected like F4800S2I4U4)")
    rate, asdus, i, u = (int(g) for g in m.groups())
    if rate <= 0 or asdus <= 0:
        raise ValueError(f"bad stream type {text!r}")
    return rate, asdus, i, u


def sv_frame_bytes(channels: int, asdus: int = 1, svid_len: int = 10,
                   vlan: bool = True, prp: bool = True) -> int:
    """Bytes one SV frame occupies on the wire (incl. preamble and inter-frame gap)."""
    if channels < 1 or asdus < 1 or svid_len < 0:
        raise ValueError("channels and asdus must be at least 1")
    payload = SV_HEADER + asdus * (ASDU_FIXED + svid_len + CHANNEL_BYTES * channels)
    over = WIRE_OVERHEAD - (0 if vlan else VLAN_TAG) - (0 if prp else PRP_TRAILER)
    return payload + over


def sv_mbps(sample_rate: int, asdus: int, channels: int, svid_len: int = 10,
            vlan: bool = True, prp: bool = True) -> float:
    """Data rate of one SV stream in Mbit/s (per LAN when PRP is used)."""
    frames = sample_rate / asdus
    return sv_frame_bytes(channels, asdus, svid_len, vlan, prp) * 8 * frames / 1e6


def stream_mbps(s: SvStream, vlan: bool = True, prp: bool = True) -> float:
    svid_len = len(s.svid) if s.svid else s.svid_len
    return sv_mbps(s.sample_rate, s.asdus, s.channels, svid_len, vlan, prp)


def streams_per_link(mbps: float, link_mbps: float = 100.0, limit: float = LINK_LIMIT) -> int:
    """How many streams of this rate fit a link within the load limit."""
    if mbps <= 0:
        raise ValueError("stream rate must be positive")
    return math.floor(link_mbps * limit / mbps + 1e-9)


def goose_peak_mbps(frame_bytes: int, min_time_ms: float) -> float:
    """Worst-case GOOSE load right after a data change: one frame per minimum repeat time.

    frame_bytes is the Ethernet frame as captured (MAC header to end of data, no FCS).
    """
    if min_time_ms <= 0:
        raise ValueError("minimum time must be positive")
    return (frame_bytes + GOOSE_WIRE_EXTRA) * 8 / (min_time_ms * 1000)


@dataclass
class PortLoad:
    port: str
    link_mbps: float
    mbps: float
    streams: list[str]

    @property
    def share(self) -> float:
        return self.mbps / self.link_mbps

    @property
    def ok(self) -> bool:
        return self.share <= LINK_LIMIT + 1e-9


def port_load(port: str, rates: dict[str, float], subscribed: list[str],
              link_mbps: float = 100.0) -> PortLoad:
    """High-priority load on one switch port: the sum of the streams forwarded to it."""
    missing = [n for n in subscribed if n not in rates]
    if missing:
        raise KeyError(f"unknown streams for {port}: {missing}")
    return PortLoad(port, link_mbps, sum(rates[n] for n in subscribed), list(subscribed))


def table(rates=((4000, 1), (4000, 2), (4800, 1), (4800, 2), (12800, 8), (14400, 6), (15360, 8)),
          channels: int = 8, svid_len: int = 10, link_mbps: float = 100.0) -> list[dict]:
    """Reference table: Mbit/s and streams per link at 60 % and 80 %."""
    out = []
    for rate, asdus in rates:
        m = sv_mbps(rate, asdus, channels, svid_len)
        out.append({"sample_rate": rate, "asdus": asdus, "channels": channels,
                    "frame_bytes": sv_frame_bytes(channels, asdus, svid_len),
                    "mbps": round(m, 4),
                    "streams_60": streams_per_link(m, link_mbps, 0.60),
                    "streams_80": streams_per_link(m, link_mbps, 0.80)})
    return out
