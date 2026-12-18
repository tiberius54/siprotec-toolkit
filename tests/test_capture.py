from pathlib import Path

import netgen
import pytest

from siprotec_toolkit.core import capture_checks as cc
from siprotec_toolkit.formats import ber, mms_data, netframes, pcap
from siprotec_toolkit.formats.ber import tlv
from siprotec_toolkit.mms import pdu

SCD = Path(__file__).parent / "fixtures" / "scl" / "process_bus.scd"
T0 = 1_766_000_000.0
GM = bytes.fromhex("0011223344556677")


def _station(lost_sv_at=(1000,), wrap_loss=True, goose_loss=True):
    frames = []
    # GOOSE: heartbeat 1 s, change at 3.0 s with fast repeats, one lost repeat, then a 2.5 s silence (> TAL 2 s)
    st, sq = 1, 0
    for k in range(3):
        frames.append((T0 + k, netgen.goose(st, sq, t=T0)))
        sq += 1
    st, sq = 2, 0
    for dt in (0.0, 0.004, 0.008, 0.016, 0.032):
        if goose_loss and dt == 0.008:
            sq += 1
            continue
        frames.append((T0 + 3 + dt, netgen.goose(st, sq, t=T0 + 3)))
        sq += 1
    frames.append((T0 + 5.6, netgen.goose(st, sq, t=T0 + 3)))
    # SV: 4800 samples/s for 1.5 s
    rate = 4800
    for i in range(int(rate * 1.5)):
        cnt = i % rate
        if i in lost_sv_at or (i + 1) in lost_sv_at or (i + 2) in lost_sv_at:
            continue
        if wrap_loss and cnt in (rate - 1,):
            continue
        frames.append((T0 + 0.2 + i / rate, netgen.sv(cnt, gm=GM)))
    # PTP: announce + two-step sync each second; capture clock 25 us ahead of TAI-37
    for k in range(6):
        frames.append((T0 + k + 0.5, netgen.ptp_announce(k, gm=GM)))
        s, f = netgen.ptp_sync_pair(k, gm=GM, origin_tai=T0 + k + 0.6 + 37 - 25e-6, corr_ns=500)
        frames.append((T0 + k + 0.6, s))
        frames.append((T0 + k + 0.6001, f))
    frames.sort(key=lambda x: x[0])
    return frames


def _write(tmp_path: Path, frames, name="cap.pcap") -> Path:
    p = tmp_path / name
    with pcap.Writer(p) as w:
        for t, d in frames:
            w.write(t, d)
    return p


def test_pcap_and_pcapng_read_the_same(tmp_path):
    frames = [(T0 + 0.000123456, netgen.goose(1, 0, t=T0)), (T0 + 1, netgen.sv(5))]
    a = list(pcap.read(_write(tmp_path, frames)))
    netgen.write_pcapng(tmp_path / "c.pcapng", frames)
    b = list(pcap.read(tmp_path / "c.pcapng"))
    assert [f.data for f in a] == [f.data for f in b]
    assert abs(b[0].ts - (T0 + 0.000123456)) < 1e-6
    assert b[1].index == 2


def test_decode_goose_sv_ptp():
    g = netframes.decode(pcap.Frame(1, T0, netgen.goose(7, 3, t=T0, test=True), 1, 100))
    assert g.proto == "GOOSE" and g.vlan == 10 and g.priority == 4
    assert (g.goose.st_num, g.goose.sq_num, g.goose.conf_rev, g.goose.test) == (7, 3, 2, True)
    assert g.goose.gocb_ref == "MU1CTRL/LLN0$GO$GoCB1" and g.goose.tal_ms == 2000
    assert g.goose.data[0].v == "10" and g.goose.t.leap_seconds_known is False

    s = netframes.decode(pcap.Frame(1, T0, netgen.sv(4799, gm=GM, sim=True, quality=0x801), 1, 120))
    a = s.sv.asdus[0]
    assert s.proto == "SV" and s.sv.simulation and a.smp_cnt == 4799 and a.smp_synch == 2
    assert len(a.values) == 8 and a.values[1] == 2000 and a.gm_identity == GM.hex()
    q = netframes.sv_quality(a.qualities[0])
    assert q["validity"] == "invalid" and q["test"]

    p = netframes.decode(pcap.Frame(1, T0, netgen.ptp_announce(3, gm=GM, clock_class=7), 1, 64))
    assert p.proto == "PTP" and p.ptp.name == "Announce" and p.ptp.clock_class == 7 and p.ptp.gm_identity == GM.hex()


def test_prp_trailer_and_hsr_tag():
    base = netgen.goose(1, 0, t=T0, vlan=None)
    lsdu = len(base) - 14 + 6  # payload after the EtherType, trailer included
    prp = base + bytes([0, 5, 0xA0 | (lsdu >> 8), lsdu & 0xFF, 0x88, 0xFB])
    p = netframes.decode(pcap.Frame(1, T0, prp, 1, len(prp)))
    assert p.prp_lan == "A" and p.prp_seq == 5 and p.goose.st_num == 1
    hsr = base[:12] + b"\x89\x2f\x00\x40\x00\x09" + base[12:]
    h = netframes.decode(pcap.Frame(1, T0, hsr, 1, len(hsr)))
    assert h.hsr_seq == 9 and h.proto == "GOOSE"


def test_analysis_finds_losses_and_timing(tmp_path):
    r = cc.analyze(_write(tmp_path, _station()), SCD)
    g = r["goose"][0]
    assert g["lost_frames"] == 1 and g["tal_violations"] == 1 and g["st_changes"] == 1
    s = r["sv"][0]
    assert s["wrap"] == 4800
    assert s["lost_samples"] == 3 + 1  # three in a row, plus the one before the wrap
    assert s["smp_synch"] == {"2": s["samples"]}
    ptp = r["ptp"]
    assert ptp["grandmasters"][0]["clock_class"] == [6]
    off = ptp["capture_offset"]
    assert off["n"] == 6 and abs(off["median_us"] - 24.5) < 1.0  # 25 us minus 0.5 us correction
    rules = {(f["area"], f["severity"]) for f in r["findings"]}
    assert ("GOOSE", "error") in rules and ("SV", "error") in rules
    assert r["scd"]["matched"] == 2 and not r["scd"]["not_seen"]
    assert not [f for f in r["findings"] if f["area"] == "SCD" and f["severity"] == "error"]


def test_analysis_against_scd_flags_mismatch(tmp_path):
    frames = [(T0 + i / 4800, netgen.sv(i, conf_rev=3, vlan=21, prio=3)) for i in range(50)]
    frames.append((T0, netgen.goose(1, 0, t=T0, gocb="OTHERCTRL/LLN0$GO$X")))
    r = cc.analyze(_write(tmp_path, frames), SCD)
    details = " | ".join(f["detail"] for f in r["findings"])
    assert "confRev [3], SCD says 1" in details
    assert "VLAN 21, SCD says 20" in details
    assert "GOOSE stream is not in the SCD" in details
    assert any("MU1CTRL/LLN0.GoCB1" in f["where"] for f in r["findings"])  # SCD stream not seen


def test_unsynchronised_sv_and_bandwidth(tmp_path):
    frames = [(T0 + i / 4800, netgen.sv(i % 4800, synch=0, asdus=1, channels=8)) for i in range(4800)]
    r = cc.analyze(_write(tmp_path, frames), link_mbps=1.0)
    d = " | ".join(f["detail"] for f in r["findings"])
    assert "smpSynch = 0" in d and "sampled values use" in d
    assert r["vlans"][0]["vlan"] == "20" and r["sv_mbps"] > 1.0


def test_ptp_grandmaster_change_and_holdover(tmp_path):
    other = bytes.fromhex("aabbccddeeff0011")
    frames = [(T0, netgen.ptp_announce(0, gm=GM)), (T0 + 1, netgen.ptp_announce(1, gm=GM, clock_class=7)),
              (T0 + 2, netgen.ptp_announce(2, gm=other, vlan=5))]
    r = cc.analyze(_write(tmp_path, frames))
    d = " | ".join(f["detail"] for f in r["findings"])
    assert "clockClass 6 -> 7" in d and "grandmaster changed" in d and "VLAN tag" in d


def test_mms_flow_reports_polling_and_writes(tmp_path):
    cli, srv = ("192.168.10.5", 50000), ("192.168.10.20", 102)
    rd = pdu.read(1, [("PROT1PROT", "PTOC1$ST$Op$general")])
    wr = tlv(0xA0, tlv(0x02, b"\x02") + tlv(0xA5, tlv(0xA0, tlv(0x30, tlv(0xA0, tlv(
        0xA1, tlv(0x1A, b"PROT1PROT") + tlv(0x1A, b"LLN0$CO$Mod$Oper"))))) + tlv(0xA0, b"\x83\x01\x01")))
    rpt = tlv(0xA3, tlv(0xA0, tlv(0xA1, tlv(0x80, b"RPT")) + tlv(0xA0, mms_data.encode(
        mms_data.Value("visible-string", "PROT1/Events")))))
    segs = [netgen.mms_data_tpkt(rd), netgen.mms_data_tpkt(wr)]
    frames, seq = [], 1
    for i, s in enumerate(segs):
        frames.append((T0 + i, netgen.tcp(cli, srv, seq, s)))
        seq += len(s)
    # split the report over two TCP segments to exercise reassembly, and repeat one (retransmission)
    r1 = netgen.mms_data_tpkt(rpt)
    frames.append((T0 + 3, netgen.tcp(srv, cli, 100, r1[:10])))
    frames.append((T0 + 3.1, netgen.tcp(srv, cli, 110, r1[10:])))
    frames.append((T0 + 3.2, netgen.tcp(srv, cli, 110, r1[10:])))
    for k in range(3):  # polling after the first minute
        frames.append((T0 + 70 + k, netgen.tcp(cli, srv, seq, netgen.mms_data_tpkt(pdu.read(5 + k, [("D", "X")])))))
        seq += len(netgen.mms_data_tpkt(pdu.read(5 + k, [("D", "X")])))
    r = cc.analyze(_write(tmp_path, frames))
    flow = r["mms"][0]
    assert flow["requests"] == {"read": 4, "write": 1}
    assert flow["reports"] == 1 and flow["report_ids"] == {"PROT1/Events": 1}
    assert flow["writes"][0][1] == "write" and "LLN0$CO$Mod$Oper" in flow["writes"][0][2]
    assert flow["polls_after_60s"] == 3


def test_ber_roundtrip_and_quality():
    for v in (0, 1, 127, 128, -1, -129, 2**31, 65000):
        assert ber.to_int(ber.enc_int(v)) == v
    t, _ = ber.decode_one(ber.tlv(0x84, ber.enc_bits("0100000000010")))
    q = mms_data.quality(ber.to_bits(t.value))
    assert q["validity"] == "invalid" and q["test"] and not mms_data.quality_ok(q)
    big = ber.tlv(0x30, b"\x01" * 300)
    assert ber.decode_one(big)[0].value == b"\x01" * 300
    indef = b"\x30\x80" + ber.tlv(0x02, b"\x05") + b"\x00\x00"
    assert ber.decode_one(indef)[0].children()[0].value == b"\x05"
    with pytest.raises(ber.BerError):
        ber.decode_one(b"\x30\x05\x01")
