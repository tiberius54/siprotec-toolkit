"""ISO layers under MMS: TPKT (RFC 1006), COTP class 0, session, presentation, ACSE.

Builds the few PDUs a client needs (connect, data, release) and unwraps any
of them back to the MMS PDU inside, for the live client and for captures.
"""

from __future__ import annotations

from dataclasses import dataclass

from siprotec_toolkit.formats import ber
from siprotec_toolkit.formats.ber import tlv

OID_ACSE = "2.2.1.0.1"
OID_BER = "2.1.1"
OID_MMS_AS = "1.0.9506.2.1"  # MMS abstract syntax
OID_MMS_CTX = "1.0.9506.2.3"  # MMS application context
PCI_ACSE, PCI_MMS = 1, 3
TPDU_SIZE_CODE = 0x0A  # 1024 bytes


class IsoError(RuntimeError):
    pass


# ---- TPKT / COTP -------------------------------------------------------------------------

def tpkt(payload: bytes) -> bytes:
    n = len(payload) + 4
    return bytes([3, 0, n >> 8, n & 0xFF]) + payload


def cotp_cr(src_ref: int = 1, calling_tsap: bytes = b"\x00\x01", called_tsap: bytes = b"\x00\x01") -> bytes:
    params = (bytes([0xC0, 1, TPDU_SIZE_CODE]) + bytes([0xC1, len(calling_tsap)]) + calling_tsap
              + bytes([0xC2, len(called_tsap)]) + called_tsap)
    body = bytes([0xE0, 0, 0, src_ref >> 8, src_ref & 0xFF, 0]) + params
    return bytes([len(body)]) + body


def cotp_dt(data: bytes, max_tpdu: int = 1 << TPDU_SIZE_CODE) -> list[bytes]:
    """Data TPDUs, split so each fits the negotiated TPDU size; last one carries EOT."""
    room = max_tpdu - 3
    parts = [data[i:i + room] for i in range(0, len(data), room)] or [b""]
    return [bytes([2, 0xF0, 0x80 if i == len(parts) - 1 else 0x00]) + p for i, p in enumerate(parts)]


@dataclass
class Cotp:
    code: int  # 0xE0 CR, 0xD0 CC, 0xF0 DT, 0x80 DR, 0x70 ER
    eot: bool
    data: bytes
    tpdu_size: int | None = None


def parse_cotp(buf: bytes) -> Cotp:
    if len(buf) < 2:
        raise IsoError("short COTP")
    li = buf[0]
    code = buf[1] & 0xF0
    if code == 0xF0:
        return Cotp(code, bool(buf[2] & 0x80), buf[li + 1:])
    size = None
    if code in (0xE0, 0xD0):
        pos = 7
        while pos + 1 < li + 1:
            p, ln = buf[pos], buf[pos + 1]
            if p == 0xC0 and ln == 1:
                size = 1 << buf[pos + 2]
            pos += 2 + ln
    return Cotp(code, True, buf[li + 1:], size)


def split_tpkts(stream: bytes) -> tuple[list[bytes], bytes]:
    """Complete TPKT payloads in a byte stream, plus the unfinished rest."""
    out, pos = [], 0
    while pos + 4 <= len(stream):
        if stream[pos] != 3:
            raise IsoError(f"not a TPKT at offset {pos}")
        n = (stream[pos + 2] << 8) | stream[pos + 3]
        if n < 4:
            raise IsoError("bad TPKT length")
        if pos + n > len(stream):
            break
        out.append(stream[pos + 4:pos + n])
        pos += n
    return out, stream[pos:]


# ---- session ---------------------------------------------------------------------------

def _spdu(si: int, params: bytes) -> bytes:
    if len(params) < 255:
        return bytes([si, len(params)]) + params
    return bytes([si, 0xFF, len(params) >> 8, len(params) & 0xFF]) + params


def _pi(code: int, value: bytes) -> bytes:
    if len(value) < 255:
        return bytes([code, len(value)]) + value
    return bytes([code, 0xFF, len(value) >> 8, len(value) & 0xFF]) + value


def session_connect(user_data: bytes, calling_ssel: bytes = b"\x00\x01", called_ssel: bytes = b"\x00\x01") -> bytes:
    accept_item = _pi(5, _pi(0x13, b"\x00") + _pi(0x16, b"\x02"))
    params = (accept_item + _pi(0x14, b"\x00\x02") + _pi(0x33, calling_ssel) + _pi(0x34, called_ssel)
              + _pi(0xC1, user_data))
    return _spdu(13, params)


SESSION_DATA = b"\x01\x00\x01\x00"  # give tokens + data transfer


def session_finish(user_data: bytes) -> bytes:
    return _spdu(9, _pi(0xC1, user_data))


SPDU_NAMES = {1: "data", 13: "connect", 14: "accept", 12: "refuse", 9: "finish", 10: "disconnect",
              25: "abort", 8: "not-finished"}


def _len(buf: bytes, pos: int) -> tuple[int, int]:
    n = buf[pos]
    if n == 0xFF:
        return (buf[pos + 1] << 8) | buf[pos + 2], pos + 3
    return n, pos + 1


def parse_session(buf: bytes) -> tuple[str, bytes]:
    """(SPDU name, presentation user data)."""
    if len(buf) < 2:
        raise IsoError("short SPDU")
    si = buf[0]
    if si == 1 and buf[1] == 0 and len(buf) >= 4 and buf[2] == 1:
        return "data", buf[4:]
    length, pos = _len(buf, 1)
    end = min(len(buf), pos + length)
    user = b""
    while pos < end:
        code = buf[pos]
        ln, p2 = _len(buf, pos + 1)
        if code == 0xC1 or code == 0xC2:
            user = buf[p2:p2 + ln]
        elif code in (1, 5, 17, 33):  # parameter groups: look inside them too
            pass
        pos = p2 + ln
    return SPDU_NAMES.get(si, f"spdu{si}"), user


# ---- presentation -------------------------------------------------------------------------

def presentation_connect(acse: bytes) -> bytes:
    ctx = (tlv(0x30, tlv(0x02, b"\x01") + tlv(0x06, ber.enc_oid(OID_ACSE)) + tlv(0x30, tlv(0x06, ber.enc_oid(OID_BER))))
           + tlv(0x30, tlv(0x02, b"\x03") + tlv(0x06, ber.enc_oid(OID_MMS_AS)) + tlv(0x30, tlv(0x06, ber.enc_oid(OID_BER)))))
    normal = (tlv(0x81, b"\x00\x00\x00\x01") + tlv(0x82, b"\x00\x00\x00\x01") + tlv(0xA4, ctx)
              + user_data(PCI_ACSE, acse))
    return tlv(0x31, tlv(0xA0, tlv(0x80, b"\x01")) + tlv(0xA2, normal))


def user_data(pci: int, payload: bytes) -> bytes:
    """fully-encoded-data with one PDV list carrying a single ASN.1 value."""
    return tlv(0x61, tlv(0x30, tlv(0x02, bytes([pci])) + tlv(0xA0, payload)))


def parse_presentation(buf: bytes) -> tuple[int | None, bytes]:
    """(presentation context id, payload) from a CP/CPA/data PPDU."""
    top, _ = ber.decode_one(buf)
    if top.tag == 0x61:
        return _pdv(top)
    if top.tag in (0x31, 0x30):  # CP-type / CPA-type
        normal = ber.find(top.children(), 0xA2)
        ud = ber.find(normal.children(), 0x61) if normal else None
        if ud is None:
            raise IsoError("presentation connect without user data")
        return _pdv(ud)
    raise IsoError(f"presentation PPDU {top.tag:#x}")


def _pdv(fed: ber.Tlv) -> tuple[int | None, bytes]:
    pdv = fed.children()[0]
    pci = None
    for k in pdv.children():
        if k.tag == 0x02:
            pci = ber.to_uint(k.value)
        if k.tag == 0xA0:
            return pci, k.value
    raise IsoError("PDV list without a value")


# ---- ACSE -----------------------------------------------------------------------------------

def acse_aarq(mms_initiate: bytes) -> bytes:
    ext = tlv(0x28, tlv(0x02, b"\x03") + tlv(0xA0, mms_initiate))
    return tlv(0x60, tlv(0xA1, tlv(0x06, ber.enc_oid(OID_MMS_CTX)))
               + tlv(0xA2, tlv(0x06, ber.enc_oid("1.1.1.999.1"))) + tlv(0xA3, tlv(0x02, b"\x0c"))
               + tlv(0xA6, tlv(0x06, ber.enc_oid("1.1.1.999"))) + tlv(0xA7, tlv(0x02, b"\x0c"))
               + tlv(0xBE, ext))


def acse_rlrq() -> bytes:
    return tlv(0x62, tlv(0x80, b"\x00"))


ACSE_NAMES = {0x60: "AARQ", 0x61: "AARE", 0x62: "RLRQ", 0x63: "RLRE", 0x64: "ABRT"}


@dataclass
class Acse:
    kind: str
    result: int | None  # AARE: 0 accepted, 1 rejected permanent, 2 rejected transient
    diagnostic: str
    user: bytes  # MMS PDU in user-information, if any


def parse_acse(buf: bytes) -> Acse:
    top, _ = ber.decode_one(buf)
    kind = ACSE_NAMES.get(top.tag, f"acse{top.tag:#x}")
    result, diag, user = None, "", b""
    for k in top.children():
        if k.tag == 0xA2 and kind == "AARE":
            result = ber.to_int(k.children()[0].value)
        elif k.tag == 0xA3 and kind == "AARE":
            src = k.children()[0]
            diag = f"{'user' if src.tag == 0xA1 else 'provider'} diagnostic {ber.to_int(src.children()[0].value)}"
        elif k.tag == 0xBE:
            ext = k.children()[0]
            enc = ber.find(ext.children(), 0xA0)
            if enc:
                user = enc.value
    return Acse(kind, result, diag, user)


# ---- one call that goes from a COTP data payload down to MMS ----------------------------------

def unwrap(session_bytes: bytes) -> tuple[str, bytes]:
    """('data'|'connect'|'accept'|...|'AARE' etc., MMS PDU bytes or b'') for one reassembled SPDU."""
    kind, ppdu = parse_session(session_bytes)
    if not ppdu:
        return kind, b""
    pci, payload = parse_presentation(ppdu)
    if pci == PCI_ACSE or (payload[:1] and payload[0] in ACSE_NAMES):
        a = parse_acse(payload)
        return a.kind, a.user
    return kind, payload
