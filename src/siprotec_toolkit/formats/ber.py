"""Minimal ASN.1 BER for IEC 61850: GOOSE, sampled values and MMS.

Only what those protocols use: one-byte and multi-byte tags, definite and
indefinite lengths, integers, strings, bit strings, IEEE floats and the
8-byte UtcTime with its time quality.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime, timezone


class BerError(ValueError):
    pass


@dataclass(frozen=True)
class Tlv:
    tag: int  # whole identifier as an int, e.g. 0xa1, 0xbf22 for long tags
    value: bytes
    constructed: bool

    @property
    def number(self) -> int:
        """Tag number without class and constructed bits (context tags: [n])."""
        if self.tag <= 0xFF:
            return self.tag & 0x1F
        b = self.tag.to_bytes((self.tag.bit_length() + 7) // 8, "big")[1:]
        n = 0
        for x in b:
            n = (n << 7) | (x & 0x7F)
        return n

    @property
    def cls(self) -> int:
        """0 universal, 1 application, 2 context, 3 private."""
        first = self.tag if self.tag <= 0xFF else self.tag >> (8 * ((self.tag.bit_length() - 1) // 8))
        return first >> 6

    def children(self) -> list["Tlv"]:
        return decode_all(self.value)


def _read_tag(buf: bytes, pos: int) -> tuple[int, bool, int]:
    if pos >= len(buf):
        raise BerError("truncated tag")
    first = buf[pos]
    constructed = bool(first & 0x20)
    tag = first
    pos += 1
    if first & 0x1F == 0x1F:
        while True:
            if pos >= len(buf):
                raise BerError("truncated long tag")
            b = buf[pos]
            tag = (tag << 8) | b
            pos += 1
            if not b & 0x80:
                break
    return tag, constructed, pos


def _read_len(buf: bytes, pos: int) -> tuple[int | None, int]:
    if pos >= len(buf):
        raise BerError("truncated length")
    b = buf[pos]
    pos += 1
    if b < 0x80:
        return b, pos
    if b == 0x80:
        return None, pos  # indefinite
    n = b & 0x7F
    if n > 4 or pos + n > len(buf):
        raise BerError("bad length")
    return int.from_bytes(buf[pos:pos + n], "big"), pos + n


def decode_one(buf: bytes, pos: int = 0) -> tuple[Tlv, int]:
    tag, constructed, pos = _read_tag(buf, pos)
    length, pos = _read_len(buf, pos)
    if length is None:
        if not constructed:
            raise BerError("indefinite length on a primitive")
        start = pos
        while True:
            if buf[pos:pos + 2] == b"\x00\x00":
                return Tlv(tag, bytes(buf[start:pos]), True), pos + 2
            _, pos = decode_one(buf, pos)
    end = pos + length
    if end > len(buf):
        raise BerError(f"length {length} runs past the end ({len(buf) - pos} bytes left)")
    return Tlv(tag, bytes(buf[pos:end]), constructed), end


def decode_all(buf: bytes) -> list[Tlv]:
    out, pos = [], 0
    while pos < len(buf):
        if buf[pos:pos + 2] == b"\x00\x00":  # end-of-contents left over
            pos += 2
            continue
        t, pos = decode_one(buf, pos)
        out.append(t)
    return out


def find(items: list[Tlv], tag: int) -> Tlv | None:
    return next((t for t in items if t.tag == tag), None)


# ---- primitive values -------------------------------------------------------

def to_int(b: bytes) -> int:
    return int.from_bytes(b, "big", signed=True) if b else 0


def to_uint(b: bytes) -> int:
    return int.from_bytes(b, "big", signed=False) if b else 0


def to_str(b: bytes) -> str:
    return b.decode("utf-8", errors="replace")


def to_float(b: bytes) -> float:
    """MMS floating-point: one byte exponent width, then IEEE 754."""
    if len(b) == 5:
        return struct.unpack(">f", b[1:])[0]
    if len(b) == 9:
        return struct.unpack(">d", b[1:])[0]
    if len(b) == 4:
        return struct.unpack(">f", b)[0]
    raise BerError(f"floating point of {len(b)} bytes")


def to_bits(b: bytes) -> str:
    """Bit string as '0'/'1' text, first bit first (bit 0 = leftmost)."""
    if not b:
        return ""
    unused = b[0]
    s = "".join(f"{x:08b}" for x in b[1:])
    return s[:len(s) - unused] if unused else s


@dataclass(frozen=True)
class UtcTime:
    seconds: int
    fraction: int  # 24-bit fraction of a second
    quality: int  # TimeQuality byte

    @property
    def epoch(self) -> float:
        return self.seconds + self.fraction / 2**24

    @property
    def leap_seconds_known(self) -> bool:
        return bool(self.quality & 0x80)

    @property
    def clock_failure(self) -> bool:
        return bool(self.quality & 0x40)

    @property
    def clock_not_synchronized(self) -> bool:
        return bool(self.quality & 0x20)

    @property
    def accuracy_bits(self) -> int:
        """Number of significant fraction bits (31 = unspecified)."""
        return self.quality & 0x1F

    def iso(self) -> str:
        if self.seconds == 0 and self.fraction == 0:
            return ""
        try:
            return datetime.fromtimestamp(self.epoch, tz=timezone.utc).isoformat(timespec="microseconds")
        except (OverflowError, OSError, ValueError):
            return f"{self.epoch}"

    def flags(self) -> list[str]:
        out = []
        if self.clock_not_synchronized:
            out.append("ClockNotSynchronized")
        if self.clock_failure:
            out.append("ClockFailure")
        if not self.leap_seconds_known:
            out.append("LeapSecondsUnknown")
        return out


def to_utc(b: bytes) -> UtcTime:
    if len(b) != 8:
        raise BerError(f"UtcTime of {len(b)} bytes")
    return UtcTime(int.from_bytes(b[:4], "big"), int.from_bytes(b[4:7], "big"), b[7])


# ---- encoding ---------------------------------------------------------------

def enc_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag: int, value: bytes) -> bytes:
    t = tag.to_bytes(max(1, (tag.bit_length() + 7) // 8), "big")
    return t + enc_len(len(value)) + value


def enc_int(v: int) -> bytes:
    n = max(1, (v.bit_length() + 8) // 8)
    return v.to_bytes(n, "big", signed=True)


def enc_uint(v: int) -> bytes:
    """Unsigned as BER INTEGER content (leading zero if the top bit is set)."""
    return enc_int(v)


def enc_bits(bits: str) -> bytes:
    unused = (8 - len(bits) % 8) % 8
    s = bits + "0" * unused
    return bytes([unused]) + bytes(int(s[i:i + 8], 2) for i in range(0, len(s), 8))


def enc_utc(t: UtcTime) -> bytes:
    return t.seconds.to_bytes(4, "big") + t.fraction.to_bytes(3, "big") + bytes([t.quality])


def utc_from_epoch(epoch: float, quality: int = 0x0A) -> UtcTime:
    s = int(epoch)
    return UtcTime(s, int(round((epoch - s) * 2**24)) & 0xFFFFFF, quality)


def enc_oid(oid: str) -> bytes:
    parts = [int(x) for x in oid.split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        p >>= 7
        while p:
            chunk.append(0x80 | (p & 0x7F))
            p >>= 7
        out += bytes(reversed(chunk))
    return bytes(out)
