"""Trace of an MMS session: every TPKT sent and received, with time and a
decoded summary. Saves as JSON (for the UI) and as pcap that Wireshark opens
with full MMS decoding (made-up Ethernet/IP/TCP headers around the real bytes).
"""

from __future__ import annotations

import json
import struct
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from siprotec_toolkit.formats import pcap


@dataclass
class Event:
    ts: float
    dir: str  # "out" to the server, "in" from it
    data: bytes
    note: str


class Trace:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self.local = ("10.0.0.1", 50000)
        self.remote = ("10.0.0.2", 102)

    def open(self, local: tuple, remote: tuple) -> None:
        self.local = (str(local[0]), int(local[1]))
        self.remote = (str(remote[0]), int(remote[1]))

    def add(self, direction: str, data: bytes, note: str) -> None:
        self.events.append(Event(time.time(), direction, data, note))

    def annotate_last(self, note: str) -> None:
        for e in reversed(self.events):
            if e.dir == "in":
                if not e.note:
                    e.note = note
                return

    def close(self) -> None:
        pass

    def rows(self) -> list[dict]:
        t0 = self.events[0].ts if self.events else 0.0
        return [{"t_ms": round((e.ts - t0) * 1000, 3), "dir": e.dir, "bytes": len(e.data), "note": e.note,
                 "hex": e.data.hex()} for e in self.events]

    def save_json(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps({"local": self.local, "remote": self.remote, "events": self.rows()},
                                         indent=1), encoding="utf-8")

    def save_pcap(self, path: str | Path) -> None:
        seq = {"out": 1000, "in": 5000}
        remote = (self.remote[0], 102)  # Wireshark decodes TPKT/MMS on port 102
        with pcap.Writer(path) as w:
            for e in self.events:
                src, dst = (self.local, remote) if e.dir == "out" else (remote, self.local)
                other = "in" if e.dir == "out" else "out"
                w.write(e.ts, _frame(src, dst, seq[e.dir], seq[other], e.data))
                seq[e.dir] += len(e.data)


def _ip(a: str) -> bytes:
    try:
        return bytes(int(x) for x in a.split("."))
    except ValueError:
        return b"\x7f\x00\x00\x01"


def _frame(src: tuple, dst: tuple, seq: int, ack: int, payload: bytes) -> bytes:
    tcp = struct.pack(">HHIIBBHHH", src[1], dst[1], seq, ack, 5 << 4, 0x18, 65535, 0, 0) + payload
    total = 20 + len(tcp)
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, total, 0, 0x4000, 64, 6, 0, _ip(src[0]), _ip(dst[0]))
    mac_s, mac_d = b"\x02\x00\x00\x00\x00\x01", b"\x02\x00\x00\x00\x00\x02"
    if src[1] == 102:
        mac_s, mac_d = mac_d, mac_s
    return mac_d + mac_s + b"\x08\x00" + ip + tcp


def event_dict(e: Event) -> dict:
    d = asdict(e)
    d["data"] = e.data.hex()
    return d
