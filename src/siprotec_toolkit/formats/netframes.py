"""Decode the frames of a substation capture: GOOSE, sampled values (9-2),
PTP (IEEE 1588, layer 2 and UDP) and the TCP traffic that carries MMS.

Handles 802.1Q tags (also stacked), HSR tags and PRP trailers, so a capture
taken on a PRP LAN, an HSR ring or a plain switch port reads the same.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from siprotec_toolkit.formats import ber, mms_data
from siprotec_toolkit.formats.pcap import Frame, ethernet_payload

ETH_VLAN = (0x8100, 0x88A8, 0x9100)
ETH_HSR, ETH_PRP_SUFFIX = 0x892F, 0x88FB
ETH_GOOSE, ETH_SV, ETH_PTP, ETH_IPV4, ETH_ARP = 0x88B8, 0x88BA, 0x88F7, 0x0800, 0x0806
ETH_LLDP, ETH_PRP_SUP = 0x88CC, 0x88FB


def mac(b: bytes) -> str:
    return "-".join(f"{x:02X}" for x in b)


@dataclass
class Goose:
    appid: int
    simulation: bool  # Reserved1 bit 15 (Ed2) or the test flag in the PDU
    gocb_ref: str
    tal_ms: int
    dataset: str
    go_id: str
    t: ber.UtcTime | None
    st_num: int
    sq_num: int
    test: bool
    conf_rev: int
    nds_com: bool
    entries: int
    data: list[mms_data.Value] = field(default_factory=list)


@dataclass
class SvAsdu:
    sv_id: str
    dataset: str
    smp_cnt: int
    conf_rev: int
    smp_synch: int  # 0 none, 1 local, 2 global (Ed2)
    smp_rate: int | None
    smp_mod: int | None
    refr_tm: ber.UtcTime | None
    gm_identity: str
    values: list[int]
    qualities: list[int]


@dataclass
class Sv:
    appid: int
    simulation: bool
    asdus: list[SvAsdu]


@dataclass
class Ptp:
    msg_type: int
    name: str
    version: int
    domain: int
    flags: int
    correction_ns: float
    clock_id: str
    port: int
    seq: int
    log_interval: int
    timestamp: float | None = None  # origin / receive / precise origin, seconds (PTP timescale)
    # Announce
    gm_identity: str = ""
    gm_priority1: int | None = None
    gm_priority2: int | None = None
    clock_class: int | None = None
    clock_accuracy: int | None = None
    variance: int | None = None
    steps_removed: int | None = None
    time_source: int | None = None
    utc_offset: int | None = None
    requesting: str = ""  # requesting port identity (Delay_Resp, Pdelay_Resp...)

    @property
    def two_step(self) -> bool:
        return bool(self.flags & 0x0200)


PTP_NAMES = {0: "Sync", 1: "Delay_Req", 2: "Pdelay_Req", 3: "Pdelay_Resp", 8: "Follow_Up", 9: "Delay_Resp",
             0xA: "Pdelay_Resp_Follow_Up", 0xB: "Announce", 0xC: "Signaling", 0xD: "Management"}


@dataclass
class Tcp:
    src_ip: str
    dst_ip: str
    src_port: int
    dst_port: int
    seq: int
    flags: int
    payload: bytes


@dataclass
class Packet:
    index: int
    ts: float
    length: int  # bytes on the wire as captured (original length)
    src: str
    dst: str
    ethertype: int
    vlan: int | None  # VLAN id of the outer tag, None if untagged
    priority: int | None
    proto: str  # GOOSE, SV, PTP, MMS, TCP, UDP, ARP, LLDP, PRP-supervision, IPv4, other
    prp_lan: str = ""  # "A"/"B" from a PRP trailer
    prp_seq: int | None = None
    hsr_seq: int | None = None
    goose: Goose | None = None
    sv: Sv | None = None
    ptp: Ptp | None = None
    tcp: Tcp | None = None
    error: str = ""


def decode(fr: Frame) -> Packet | None:
    eth = ethernet_payload(fr)
    if eth is None or len(eth) < 14:
        return None
    dst, src = mac(eth[0:6]), mac(eth[6:12])
    et = struct.unpack(">H", eth[12:14])[0]
    pos = 14
    vlan = prio = None
    while et in ETH_VLAN and pos + 4 <= len(eth):
        tci = struct.unpack(">H", eth[pos:pos + 2])[0]
        if vlan is None:
            vlan, prio = tci & 0x0FFF, tci >> 13
        et = struct.unpack(">H", eth[pos + 2:pos + 4])[0]
        pos += 4
    hsr_seq = None
    if et == ETH_HSR and pos + 6 <= len(eth):
        hsr_seq = struct.unpack(">H", eth[pos + 2:pos + 4])[0]
        et = struct.unpack(">H", eth[pos + 4:pos + 6])[0]
        pos += 6
    pkt = Packet(fr.index, fr.ts, fr.orig_len, src, dst, et, vlan, prio, "other", hsr_seq=hsr_seq)
    # PRP trailer: seq(2) lan|size(2) suffix 88FB, at the end of the frame
    if len(eth) >= pos + 6 and eth[-2:] == b"\x88\xfb":
        seq, ls = struct.unpack(">HH", eth[-6:-2])
        size = ls & 0x0FFF
        if size == len(eth) - pos:  # LSDU = everything after the EtherType, trailer included
            pkt.prp_seq, pkt.prp_lan = seq, {0xA: "A", 0xB: "B"}.get(ls >> 12, "?")
    body = eth[pos:]
    try:
        if et == ETH_GOOSE:
            pkt.proto, pkt.goose = "GOOSE", _goose(body)
        elif et == ETH_SV:
            pkt.proto, pkt.sv = "SV", _sv(body)
        elif et == ETH_PTP:
            pkt.proto, pkt.ptp = "PTP", _ptp(body)
        elif et == ETH_IPV4:
            _ipv4(pkt, body)
        elif et == ETH_ARP:
            pkt.proto = "ARP"
        elif et == ETH_LLDP:
            pkt.proto = "LLDP"
        elif et == ETH_PRP_SUP:
            pkt.proto = "PRP-supervision"
    except (ber.BerError, struct.error, IndexError, ValueError) as e:
        pkt.error = f"{type(e).__name__}: {e}"
    return pkt


def _gse_header(body: bytes) -> tuple[int, bool, bytes]:
    appid, length, res1, _res2 = struct.unpack(">HHHH", body[:8])
    if length < 8:
        raise ValueError(f"length field {length}")
    return appid, bool(res1 & 0x8000), body[8:length]


def _goose(body: bytes) -> Goose:
    appid, sim, apdu = _gse_header(body)
    pdu, _ = ber.decode_one(apdu)
    if pdu.tag != 0x61:
        raise ValueError(f"GOOSE PDU tag {pdu.tag:#x}")
    f = {c.tag: c for c in pdu.children()}

    def s(tag):
        return ber.to_str(f[tag].value) if tag in f else ""

    def u(tag):
        return ber.to_uint(f[tag].value) if tag in f else 0

    test = bool(f[0x87].value and f[0x87].value[0]) if 0x87 in f else False
    data = [mms_data.decode(c) for c in f[0xAB].children()] if 0xAB in f else []
    return Goose(appid, sim or test, s(0x80), u(0x81), s(0x82), s(0x83),
                 ber.to_utc(f[0x84].value) if 0x84 in f else None, u(0x85), u(0x86), test, u(0x88),
                 bool(f[0x89].value and f[0x89].value[0]) if 0x89 in f else False, u(0x8A), data)


def _sv(body: bytes) -> Sv:
    appid, sim, apdu = _gse_header(body)
    pdu, _ = ber.decode_one(apdu)
    if pdu.tag != 0x60:
        raise ValueError(f"SV PDU tag {pdu.tag:#x}")
    seq = ber.find(pdu.children(), 0xA2)
    asdus = []
    for a in (seq.children() if seq else []):
        f = {c.tag: c for c in a.children()}
        sample = f[0x87].value if 0x87 in f else b""
        vals, qs = [], []
        for i in range(0, len(sample) - 7, 8):
            v, q = struct.unpack(">iI", sample[i:i + 8])
            vals.append(v)
            qs.append(q)
        asdus.append(SvAsdu(
            sv_id=ber.to_str(f[0x80].value) if 0x80 in f else "",
            dataset=ber.to_str(f[0x81].value) if 0x81 in f else "",
            smp_cnt=ber.to_uint(f[0x82].value) if 0x82 in f else 0,
            conf_rev=ber.to_uint(f[0x83].value) if 0x83 in f else 0,
            smp_synch=ber.to_uint(f[0x85].value) if 0x85 in f else 0,
            smp_rate=ber.to_uint(f[0x86].value) if 0x86 in f else None,
            smp_mod=ber.to_uint(f[0x88].value) if 0x88 in f else None,
            refr_tm=ber.to_utc(f[0x84].value) if 0x84 in f and len(f[0x84].value) == 8 else None,
            gm_identity=f[0x89].value.hex() if 0x89 in f else "",
            values=vals, qualities=qs,
        ))
    return Sv(appid, sim, asdus)


def sv_quality(q: int) -> dict:
    """9-2 LE quality word: validity bits 0-1, detail bits 2-9, source 10, test 11, opBlk 12, derived 13."""
    return {"validity": mms_data.VALIDITY[f"{(q >> 1) & 1}{q & 1}"],
            "detail": [n for i, n in enumerate(mms_data.DETAIL) if q >> (2 + i) & 1],
            "source": "substituted" if q >> 10 & 1 else "process",
            "test": bool(q >> 11 & 1), "operator_blocked": bool(q >> 12 & 1), "derived": bool(q >> 13 & 1)}


def _ts10(b: bytes) -> float:
    sec = int.from_bytes(b[0:6], "big")
    ns = int.from_bytes(b[6:10], "big")
    return sec + ns / 1e9


def _ptp(body: bytes) -> Ptp:
    if len(body) < 34:
        raise ValueError("short PTP header")
    mt = body[0] & 0x0F
    corr = struct.unpack(">q", body[8:16])[0] / 65536.0
    p = Ptp(mt, PTP_NAMES.get(mt, f"type {mt}"), body[1] & 0x0F, body[4], struct.unpack(">H", body[6:8])[0],
            corr, body[20:28].hex(), struct.unpack(">H", body[28:30])[0], struct.unpack(">H", body[30:32])[0],
            struct.unpack(">b", body[33:34])[0])
    rest = body[34:]
    if mt in (0, 1, 2, 3, 8, 9, 0xA, 0xB) and len(rest) >= 10:
        p.timestamp = _ts10(rest[:10])
    if mt in (3, 9, 0xA) and len(rest) >= 20:
        p.requesting = rest[10:18].hex()
    if mt == 0xB and len(rest) >= 30:
        p.utc_offset = struct.unpack(">h", rest[10:12])[0]
        p.gm_priority1 = rest[13]
        p.clock_class, p.clock_accuracy = rest[14], rest[15]
        p.variance = struct.unpack(">H", rest[16:18])[0]
        p.gm_priority2 = rest[18]
        p.gm_identity = rest[19:27].hex()
        p.steps_removed = struct.unpack(">H", rest[27:29])[0]
        p.time_source = rest[29]
    return p


def _ipv4(pkt: Packet, body: bytes) -> None:
    pkt.proto = "IPv4"
    ihl = (body[0] & 0x0F) * 4
    total = struct.unpack(">H", body[2:4])[0]
    proto = body[9]
    src = ".".join(str(x) for x in body[12:16])
    dst = ".".join(str(x) for x in body[16:20])
    seg = body[ihl:total] if total >= ihl else body[ihl:]
    if proto == 6 and len(seg) >= 20:
        sp, dp, seq = struct.unpack(">HHI", seg[:8])
        off = (seg[12] >> 4) * 4
        flags = seg[13]
        pkt.tcp = Tcp(src, dst, sp, dp, seq, flags, bytes(seg[off:]))
        pkt.proto = "MMS" if 102 in (sp, dp) else "TCP"
    elif proto == 17 and len(seg) >= 8:
        sp, dp = struct.unpack(">HH", seg[:4])
        pkt.proto = "UDP"
        if 319 in (sp, dp) or 320 in (sp, dp):
            pkt.proto, pkt.ptp = "PTP", _ptp(seg[8:])
        elif 123 in (sp, dp):
            pkt.proto = "SNTP"
        pkt.tcp = Tcp(src, dst, sp, dp, 0, 0, b"")  # addresses for the per-host view
