"""Build synthetic GOOSE, SV, PTP and MMS frames for capture tests."""

from __future__ import annotations

import struct

from siprotec_toolkit.formats import ber, mms_data
from siprotec_toolkit.formats.ber import tlv
from siprotec_toolkit.mms import iso

MU_MAC = bytes.fromhex("0200000000a1")
GM_MAC = bytes.fromhex("0200000000f0")


def macb(text: str) -> bytes:
    return bytes.fromhex(text.replace("-", "").replace(":", ""))


def eth(dst: bytes, src: bytes, ethertype: int, payload: bytes, vlan: int | None = None, prio: int = 4) -> bytes:
    tag = struct.pack(">HH", 0x8100, (prio << 13) | vlan) if vlan is not None else b""
    frame = dst + src + tag + struct.pack(">H", ethertype) + payload
    return frame + b"\x00" * max(0, 60 - len(frame))


def _gse(appid: int, apdu: bytes, sim: bool = False) -> bytes:
    return struct.pack(">HHHH", appid, 8 + len(apdu), 0x8000 if sim else 0, 0) + apdu


def goose(st: int, sq: int, *, t: float, appid: int = 0x10, gocb: str = "MU1CTRL/LLN0$GO$GoCB1",
          dataset: str = "MU1CTRL/LLN0$DS_Pos", go_id: str = "MU1/CTRL/GoCB1", tal: int = 2000, conf_rev: int = 2,
          test: bool = False, sim: bool = False, nds: bool = False, pos: str = "10", vlan: int | None = 10,
          prio: int = 4, dst: str = "01-0C-CD-01-00-10", tq: int = 0x0A) -> bytes:
    data = [mms_data.Value("bit-string", pos), mms_data.Value("bit-string", "0000000000000")]
    body = (tlv(0x80, gocb.encode()) + tlv(0x81, ber.enc_int(tal)) + tlv(0x82, dataset.encode())
            + tlv(0x83, go_id.encode()) + tlv(0x84, ber.enc_utc(ber.utc_from_epoch(t, tq)))
            + tlv(0x85, ber.enc_int(st)) + tlv(0x86, ber.enc_int(sq)) + tlv(0x87, b"\xff" if test else b"\x00")
            + tlv(0x88, ber.enc_int(conf_rev)) + tlv(0x89, b"\xff" if nds else b"\x00")
            + tlv(0x8A, ber.enc_int(len(data))) + tlv(0xAB, b"".join(mms_data.encode(v) for v in data)))
    return eth(macb(dst), MU_MAC, 0x88B8, _gse(appid, tlv(0x61, body), sim), vlan, prio)


def sv(smp_cnt: int, *, appid: int = 0x4001, sv_id: str = "MU1SV01", conf_rev: int = 1, synch: int = 2,
       channels: int = 8, quality: int = 0, sim: bool = False, gm: bytes | None = None, smp_rate: int | None = None,
       vlan: int | None = 20, prio: int = 4, dst: str = "01-0C-CD-04-00-01", asdus: int = 1) -> bytes:
    seq = b""
    for k in range(asdus):
        sample = b"".join(struct.pack(">iI", 1000 * (i + 1), quality) for i in range(channels))
        a = tlv(0x80, sv_id.encode()) + tlv(0x82, struct.pack(">H", (smp_cnt + k) % 65536)) \
            + tlv(0x83, struct.pack(">I", conf_rev)) + tlv(0x85, bytes([synch]))
        if smp_rate is not None:
            a += tlv(0x86, struct.pack(">H", smp_rate))
        a += tlv(0x87, sample)
        if gm is not None:
            a += tlv(0x89, gm)
        seq += tlv(0x30, a)
    apdu = tlv(0x60, tlv(0x80, ber.enc_int(asdus)) + tlv(0xA2, seq))
    return eth(macb(dst), MU_MAC, 0x88BA, _gse(appid, apdu, sim), vlan, prio)


def _ptp_header(mtype: int, length: int, seq: int, clock: bytes, flags: int = 0, corr_ns: float = 0.0,
                log_int: int = 0, domain: int = 0) -> bytes:
    return (bytes([mtype & 0x0F, 2]) + struct.pack(">H", length) + bytes([domain, 0]) + struct.pack(">H", flags)
            + struct.pack(">q", int(corr_ns * 65536)) + b"\x00" * 4 + clock + struct.pack(">H", 1)
            + struct.pack(">H", seq) + bytes([0, log_int & 0xFF]))


def _ts(t: float) -> bytes:
    s = int(t)
    return s.to_bytes(6, "big") + int(round((t - s) * 1e9)).to_bytes(4, "big")


def ptp_announce(seq: int, *, gm: bytes, clock_class: int = 6, domain: int = 0, vlan: int | None = None,
                 utc_offset: int = 37) -> bytes:
    body = (_ts(0) + struct.pack(">h", utc_offset) + b"\x00" + bytes([128, clock_class, 0x21])
            + struct.pack(">H", 0x4E5D) + bytes([128]) + gm + struct.pack(">H", 0) + bytes([0x20]))
    msg = _ptp_header(0xB, 64, seq, gm, domain=domain, log_int=0) + body
    return eth(macb("01-1B-19-00-00-00"), GM_MAC, 0x88F7, msg, vlan)


def ptp_sync_pair(seq: int, *, gm: bytes, origin_tai: float, corr_ns: float = 0.0) -> tuple[bytes, bytes]:
    sync = _ptp_header(0, 44, seq, gm, flags=0x0200) + _ts(0)
    fup = _ptp_header(8, 44, seq, gm, corr_ns=corr_ns) + _ts(origin_tai)
    return (eth(macb("01-1B-19-00-00-00"), GM_MAC, 0x88F7, sync),
            eth(macb("01-1B-19-00-00-00"), GM_MAC, 0x88F7, fup))


def tcp(src: tuple[str, int], dst: tuple[str, int], seq: int, payload: bytes, flags: int = 0x18) -> bytes:
    seg = struct.pack(">HHIIBBHHH", src[1], dst[1], seq, 0, 5 << 4, flags, 65535, 0, 0) + payload
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(seg), 0, 0x4000, 64, 6, 0,
                     bytes(int(x) for x in src[0].split(".")), bytes(int(x) for x in dst[0].split(".")))
    return eth(b"\x02\x00\x00\x00\x00\x02", b"\x02\x00\x00\x00\x00\x01", 0x0800, ip + seg)


def mms_data_tpkt(mms_pdu: bytes) -> bytes:
    return iso.tpkt(iso.cotp_dt(iso.SESSION_DATA + iso.user_data(iso.PCI_MMS, mms_pdu))[0])


def write_pcapng(path, frames: list[tuple[float, bytes]]) -> None:
    def block(btype: int, body: bytes) -> bytes:
        body += b"\x00" * (-len(body) % 4)
        n = len(body) + 12
        return struct.pack("<II", btype, n) + body + struct.pack("<I", n)

    shb = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    # if_tsresol = 9 (nanoseconds)
    idb = block(1, struct.pack("<HHI", 1, 0, 65535) + struct.pack("<HHB3x", 9, 1, 9) + struct.pack("<HH", 0, 0))
    out = shb + idb
    for t, data in frames:
        ticks = int(round(t * 1e9))
        out += block(6, struct.pack("<IIIII", 0, ticks >> 32, ticks & 0xFFFFFFFF, len(data), len(data)) + data)
    with open(path, "wb") as f:
        f.write(out)
