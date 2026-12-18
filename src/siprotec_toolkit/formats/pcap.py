"""Read pcap and pcapng captures (Wireshark, tcpdump, dumpcap); write simple pcap.

Frames come out in file order with their capture time in seconds since the
epoch. Only the link types seen on substation captures are kept apart:
Ethernet, Linux cooked (SLL, SLL2). Others are returned with their link type
so the caller can skip them.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

LINK_ETHERNET, LINK_SLL, LINK_SLL2 = 1, 113, 276


@dataclass(frozen=True)
class Frame:
    index: int  # 1-based, as Wireshark numbers frames
    ts: float  # seconds since 1970 (capture clock)
    data: bytes
    linktype: int
    orig_len: int
    iface: int = 0


class PcapError(ValueError):
    pass


def read(path: str | Path) -> Iterator[Frame]:
    with open(path, "rb") as f:
        magic = f.read(4)
        f.seek(0)
        if magic == b"\x0a\x0d\x0d\x0a":
            yield from _read_pcapng(f)
        elif magic in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d"):
            yield from _read_pcap(f)
        else:
            raise PcapError("not a pcap or pcapng file")


def _read_pcap(f: BinaryIO) -> Iterator[Frame]:
    hdr = f.read(24)
    if len(hdr) < 24:
        raise PcapError("truncated pcap header")
    magic = hdr[:4]
    e = "<" if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
    nano = magic in (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
    linktype = struct.unpack(e + "I", hdr[20:24])[0] & 0x0FFFFFFF
    div = 1e9 if nano else 1e6
    n = 0
    while True:
        rh = f.read(16)
        if len(rh) < 16:
            return
        sec, frac, incl, orig = struct.unpack(e + "IIII", rh)
        data = f.read(incl)
        if len(data) < incl:
            return  # truncated last packet: stop quietly, like Wireshark
        n += 1
        yield Frame(n, sec + frac / div, data, linktype, orig)


def _read_pcapng(f: BinaryIO) -> Iterator[Frame]:
    e = "<"
    ifaces: list[tuple[int, float]] = []  # (linktype, seconds per tick)
    n = 0
    while True:
        head = f.read(8)
        if len(head) < 8:
            return
        btype = struct.unpack(e + "I", head[:4])[0]
        if btype == 0x0A0D0D0A:  # section header: byte order lives in the body
            bom = f.read(4)
            e = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
            blen = struct.unpack(e + "I", head[4:8])[0]
            f.read(blen - 12)
            ifaces = []
            continue
        blen = struct.unpack(e + "I", head[4:8])[0]
        if blen < 12:
            raise PcapError("bad pcapng block length")
        body = f.read(blen - 8)
        if len(body) < blen - 8:
            return
        body = body[:-4]  # trailing length copy
        if btype == 1:  # interface description
            linktype = struct.unpack(e + "H", body[:2])[0]
            ifaces.append((linktype, _tsresol(body[8:], e)))
        elif btype == 6:  # enhanced packet
            iid, th, tl, cap, orig = struct.unpack(e + "IIIII", body[:20])
            lt, tick = ifaces[iid] if iid < len(ifaces) else (LINK_ETHERNET, 1e-6)
            n += 1
            yield Frame(n, ((th << 32) | tl) * tick, body[20:20 + cap], lt, orig, iid)
        elif btype == 3:  # simple packet (no time stamp)
            orig = struct.unpack(e + "I", body[:4])[0]
            lt = ifaces[0][0] if ifaces else LINK_ETHERNET
            n += 1
            yield Frame(n, 0.0, body[4:4 + orig], lt, orig)


def _tsresol(opts: bytes, e: str) -> float:
    pos = 0
    while pos + 4 <= len(opts):
        code, ln = struct.unpack(e + "HH", opts[pos:pos + 4])
        if code == 0:
            break
        val = opts[pos + 4:pos + 4 + ln]
        if code == 9 and ln >= 1:
            r = val[0]
            return 2.0 ** -(r & 0x7F) if r & 0x80 else 10.0 ** -r
        pos += 4 + ln + (-ln % 4)
    return 1e-6


def ethernet_payload(fr: Frame) -> bytes | None:
    """The frame as an Ethernet frame (dst, src, type...), or None for other links.
    Linux cooked captures get a made-up MAC header so one decoder serves all."""
    if fr.linktype == LINK_ETHERNET:
        return fr.data
    if fr.linktype == LINK_SLL and len(fr.data) >= 16:
        addr = fr.data[6:12].ljust(6, b"\x00")
        return b"\x00" * 6 + addr + fr.data[14:16] + fr.data[16:]
    if fr.linktype == LINK_SLL2 and len(fr.data) >= 20:
        addr = fr.data[12:18]
        return b"\x00" * 6 + addr + fr.data[0:2] + fr.data[20:]
    return None


class Writer:
    """Classic little-endian pcap with microsecond stamps, Ethernet link."""

    def __init__(self, path: str | Path) -> None:
        self.f = open(path, "wb")
        self.f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, LINK_ETHERNET))

    def write(self, ts: float, data: bytes) -> None:
        sec = int(ts)
        usec = int(round((ts - sec) * 1e6))
        if usec >= 1_000_000:
            sec, usec = sec + 1, usec - 1_000_000
        self.f.write(struct.pack("<IIII", sec, usec, len(data), len(data)) + data)

    def close(self) -> None:
        self.f.close()

    def __enter__(self) -> "Writer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
