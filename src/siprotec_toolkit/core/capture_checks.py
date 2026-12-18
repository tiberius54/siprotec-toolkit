"""Analyse a substation network capture (pcap/pcapng) and check it against the SCD.

GOOSE: stNum/sqNum continuity, retransmission timing against timeAllowedToLive,
restarts, test/simulation/ndsCom, confRev, datSet, goID, addressing.
Sampled values: smpCnt continuity (lost samples), rate, smpSynch, grandmaster,
confRev, noASDU, optional fields, sample quality, simulation, addressing.
PTP: grandmasters and their clock class, changes, sync and announce intervals,
sequence gaps, tagged PTP, domains, delay mechanism, capture clock offset.
MMS: associations, services used, reports versus polling, writes and controls,
errors and rejects.
Bandwidth per VLAN and per stream against the link speed (60 % rule for SV).

Rule sources are cited by Siemens entry ID (TG 109974719 network load,
TT 109947655 SMV analysis) and IEC standard clauses; no Siemens text is copied.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from siprotec_toolkit.formats import netframes, pcap, scl
from siprotec_toolkit.formats.netframes import Packet
from siprotec_toolkit.mms import iso, pdu

ERROR, WARNING, INFO = "error", "warning", "info"
SV_SHARE_LIMIT = 0.60  # SV share of a link (TG 109974719 sections 2 and 5)
SV_PRIORITY = 4  # VLAN priority for SV and trip GOOSE (TG 109974719 section 4)
FCS_BYTES = 4  # frame check sequence, not in most captures
MAX_EVENTS = 200
# smpCnt wrap values (samples per second) of 9-2 LE and IEC 61869-9 streams
STANDARD_WRAPS = (960, 1200, 2400, 4000, 4800, 9600, 12800, 14400, 15360)


@dataclass
class Finding:
    severity: str
    area: str
    where: str
    detail: str
    t: float | None = None  # seconds from capture start, when it is one moment


@dataclass
class GooseStream:
    key: str
    src: str
    dst: str
    appid: int
    gocb_ref: str
    go_id: str
    dataset: str
    vlan: int | None
    priority: int | None
    frames: int = 0
    bytes: int = 0
    first: float = 0.0
    last: float = 0.0
    st_changes: int = 0
    lost_frames: int = 0  # sqNum gaps
    missed_changes: int = 0  # stNum jumps > 1
    restarts: int = 0
    duplicates: int = 0
    tal_violations: int = 0
    max_gap_ms: float = 0.0
    heartbeat_ms: float | None = None
    tal_ms: set = field(default_factory=set)
    conf_rev: set = field(default_factory=set)
    entries: set = field(default_factory=set)
    test: int = 0
    simulation: int = 0
    nds_com: int = 0
    not_synced: int = 0
    events: list = field(default_factory=list)  # (t, text)
    prev: tuple | None = None  # (stNum, sqNum, ts)
    _gaps: list = field(default_factory=list)
    _seen: dict = field(default_factory=dict)


@dataclass
class SvStream:
    key: str
    src: str
    dst: str
    appid: int
    sv_id: str
    vlan: int | None
    priority: int | None
    frames: int = 0
    bytes: int = 0
    samples: int = 0
    first: float = 0.0
    last: float = 0.0
    lost_samples: int = 0
    loss_events: int = 0
    duplicates: int = 0
    out_of_order: int = 0
    wrap: int = 0  # highest smpCnt + 1 (samples per second if it wraps each second)
    no_asdu: set = field(default_factory=set)
    conf_rev: set = field(default_factory=set)
    smp_synch: Counter = field(default_factory=Counter)
    smp_rate: set = field(default_factory=set)
    gm_identity: set = field(default_factory=set)
    datasets: set = field(default_factory=set)
    optional: set = field(default_factory=set)  # optional fields present: refrTm, smpRate, datSet, smpMod, gmIdentity
    channels: int = 0
    bad_quality: Counter = field(default_factory=Counter)  # channel -> samples not good
    test_samples: int = 0
    simulation: int = 0
    max_gap_ms: float = 0.0
    events: list = field(default_factory=list)
    prev_cnt: int | None = None
    _gaps: list = field(default_factory=list)


def _goose_key(p: Packet) -> str:
    return f"{p.src}|{p.goose.appid:04X}|{p.goose.gocb_ref}"


def _sv_key(p: Packet, a: netframes.SvAsdu) -> str:
    return f"{p.src}|{p.sv.appid:04X}|{a.sv_id}"


def analyze(path: str | Path, scd: str | Path | None = None, link_mbps: float = 100.0,
            max_frames: int | None = None) -> dict:
    findings: list[Finding] = []
    goose: dict[str, GooseStream] = {}
    sv: dict[str, SvStream] = {}
    ptp = _PtpState()
    mms = _MmsState()
    vlan_bytes: dict[str, Counter] = defaultdict(Counter)  # vlan -> second -> bytes
    vlan_proto: dict[str, Counter] = defaultdict(Counter)
    proto_count: Counter = Counter()
    prp_seen: dict[tuple[str, int], set] = {}
    prp_both = 0
    errors: Counter = Counter()
    t0 = None  # first frame's time: the zero of every "seconds from start"
    t_last = 0.0
    n = 0
    total_bytes = 0
    skipped = 0
    for fr in pcap.read(path):
        if max_frames and n >= max_frames:
            break
        p = netframes.decode(fr)
        if p is None:
            skipped += 1
            continue
        n += 1
        if t0 is None:
            t0 = p.ts
        t_last = max(t_last, p.ts)
        rel = p.ts - t0
        wire = p.length + FCS_BYTES
        total_bytes += wire
        vk = "untagged" if p.vlan is None else str(p.vlan)
        vlan_bytes[vk][int(rel)] += wire
        vlan_proto[vk][p.proto] += wire
        proto_count[p.proto] += 1
        if p.error:
            errors[f"{p.proto}: {p.error}"] += 1
            continue
        if p.prp_seq is not None:
            k = (p.src, p.prp_seq)
            lans = prp_seen.setdefault(k, set())
            if lans and p.prp_lan not in lans and {p.prp_lan} | lans >= {"A", "B"}:
                prp_both += 1
            lans.add(p.prp_lan)
            if len(prp_seen) > 200000:
                prp_seen.clear()
        if p.goose:
            _goose_frame(goose, p, rel, wire)
        elif p.sv:
            _sv_frame(sv, p, rel, wire)
        elif p.ptp:
            ptp.add(p, rel)
        elif p.tcp and p.proto == "MMS":
            mms.add(p, rel)

    if t0 is None:
        raise ValueError("the capture holds no Ethernet frames")
    duration = max(t_last - t0, 1e-3)
    mms.finish()

    # ---- per-stream findings ----
    for g in goose.values():
        _goose_findings(g, findings)
    for s in sv.values():
        _sv_findings(s, findings)
    ptp.findings(findings, sv)
    mms.findings(findings)
    if prp_both:
        findings.append(Finding(WARNING, "PRP", "capture",
                                f"{prp_both} frame(s) seen with both LAN A and LAN B trailers on one capture port. "
                                "Either the capture merges both LANs (fine) or LAN A and B are connected somewhere (fault)."))
    for e, cnt in errors.most_common(10):
        findings.append(Finding(WARNING, "decode", "capture", f"{cnt} frame(s) could not be decoded: {e}"))

    # ---- bandwidth ----
    link_bps = link_mbps * 1e6
    vlans = []
    for vk, per_s in sorted(vlan_bytes.items(), key=lambda x: (x[0] != "untagged", x[0].zfill(5))):
        tot = sum(per_s.values())
        peak = max(per_s.values()) * 8
        avg = tot * 8 / duration
        vlans.append({"vlan": vk, "bytes": tot, "avg_mbps": avg / 1e6, "peak_mbps": peak / 1e6,
                      "share_peak": peak / link_bps, "by_proto": {k: v * 8 / duration / 1e6 for k, v in vlan_proto[vk].items()}})
    sv_bps = sum(s.bytes for s in sv.values()) * 8 / duration
    total_peak = 0.0
    secs: Counter = Counter()
    for per_s in vlan_bytes.values():
        secs.update(per_s)
    if secs:
        total_peak = max(secs.values()) * 8
    if sv_bps > SV_SHARE_LIMIT * link_bps:
        findings.append(Finding(ERROR, "bandwidth", "link",
                                f"sampled values use {sv_bps / 1e6:.1f} Mbit/s, {sv_bps / link_bps:.0%} of a {link_mbps:g} Mbit/s "
                                f"link (limit {SV_SHARE_LIMIT:.0%}, TG 109974719)"))
    if total_peak > 0.9 * link_bps:
        findings.append(Finding(ERROR, "bandwidth", "link",
                                f"peak load {total_peak / 1e6:.1f} Mbit/s in one second is above 90 % of {link_mbps:g} Mbit/s"))

    out = {
        "file": Path(path).name, "frames": n, "skipped_non_ethernet": skipped, "duration_s": duration,
        "start_epoch": t0, "link_mbps": link_mbps, "total_mbps": total_bytes * 8 / duration / 1e6,
        "peak_mbps": total_peak / 1e6, "sv_mbps": sv_bps / 1e6, "protocols": dict(proto_count),
        "vlans": vlans,
        "goose": [_goose_row(g, duration) for g in sorted(goose.values(), key=lambda g: g.gocb_ref)],
        "sv": [_sv_row(s, duration) for s in sorted(sv.values(), key=lambda s: s.sv_id)],
        "ptp": ptp.summary(),
        "mms": mms.summary(),
    }
    if scd:
        out["scd"] = _against_scd(scl.load(scd), goose, sv, findings)
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    findings.sort(key=lambda f: (order[f.severity], f.area, f.where))
    out["findings"] = [f.__dict__ for f in findings]
    out["counts"] = {s: sum(f.severity == s for f in findings) for s in (ERROR, WARNING, INFO)}
    return out


# ---------------------------------------------------------------- GOOSE

def _goose_frame(streams: dict[str, GooseStream], p: Packet, rel: float, wire: int) -> None:
    g0 = p.goose
    k = _goose_key(p)
    g = streams.get(k)
    if g is None:
        g = streams[k] = GooseStream(k, p.src, p.dst, g0.appid, g0.gocb_ref, g0.go_id, g0.dataset, p.vlan, p.priority,
                                     first=rel)
    g.frames += 1
    g.bytes += wire
    g.last = rel
    g.tal_ms.add(g0.tal_ms)
    g.conf_rev.add(g0.conf_rev)
    g.entries.add(g0.entries)
    g.test += g0.test
    g.simulation += g0.simulation
    g.nds_com += g0.nds_com
    if g0.t is not None and g0.t.clock_not_synchronized:
        g.not_synced += 1
    st, sq = g0.st_num, g0.sq_num
    if g.prev is None:
        g.prev = (st, sq, rel, g0.tal_ms)
        return
    pst, psq, pts, ptal = g.prev
    gap_ms = (rel - pts) * 1000
    if (st, sq) == (pst, psq):
        g.duplicates += 1  # PRP/HSR duplicate in a merged capture, or a loop
        return
    g.max_gap_ms = max(g.max_gap_ms, gap_ms)
    if ptal and gap_ms > ptal:
        g.tal_violations += 1
        _ev(g, rel, f"{gap_ms:.0f} ms without a frame, more than timeAllowedToLive {ptal} ms")
    if st == pst:
        if sq == psq + 1 or (psq == 0xFFFFFFFF and sq in (0, 1)):
            g._gaps.append(gap_ms)
        elif sq > psq + 1:
            g.lost_frames += sq - psq - 1
            _ev(g, rel, f"sqNum {psq} -> {sq}: {sq - psq - 1} frame(s) lost")
        else:
            g.restarts += 1
            _ev(g, rel, f"sqNum went back {psq} -> {sq} with the same stNum {st}")
    elif st == pst + 1 or (pst == 0xFFFFFFFF and st == 1):
        g.st_changes += 1
        if sq not in (0, 1):
            g.lost_frames += sq
            _ev(g, rel, f"stNum {st} first seen at sqNum {sq}: the first frame(s) of the change were lost")
    elif st > pst + 1:
        g.st_changes += 1
        g.missed_changes += st - pst - 1
        _ev(g, rel, f"stNum {pst} -> {st}: {st - pst - 1} state change(s) not captured")
    else:
        g.restarts += 1
        _ev(g, rel, f"stNum went back {pst} -> {st} (publisher restart or configuration load?)")
    g.prev = (st, sq, rel, g0.tal_ms)


def _ev(s, rel: float, text: str) -> None:
    if len(s.events) < MAX_EVENTS:
        s.events.append((round(rel, 6), text))


def _goose_findings(g: GooseStream, out: list[Finding]) -> None:
    w = g.gocb_ref or g.key
    if g._gaps:
        g.heartbeat_ms = statistics.median(g._gaps)
    if g.lost_frames:
        out.append(Finding(ERROR, "GOOSE", w, f"{g.lost_frames} frame(s) lost (sqNum gaps)"))
    if g.missed_changes:
        out.append(Finding(ERROR, "GOOSE", w, f"{g.missed_changes} state change(s) missing (stNum jumps)"))
    if g.tal_violations:
        out.append(Finding(ERROR, "GOOSE", w, f"{g.tal_violations} time(s) a gap exceeded timeAllowedToLive; "
                                              "a subscriber would have declared the stream lost"))
    if g.restarts:
        out.append(Finding(WARNING, "GOOSE", w, f"{g.restarts} counter restart(s) (publisher reboot or new configuration)"))
    if g.test:
        out.append(Finding(WARNING, "GOOSE", w, f"test flag set in {g.test} frame(s)"))
    if g.simulation:
        out.append(Finding(WARNING, "GOOSE", w, f"simulation bit set in {g.simulation} frame(s)"))
    if g.nds_com:
        out.append(Finding(ERROR, "GOOSE", w, "ndsCom (needs commissioning) is set"))
    if len(g.conf_rev) > 1:
        out.append(Finding(WARNING, "GOOSE", w, f"confRev changed during the capture: {sorted(g.conf_rev)}"))
    if g.not_synced:
        out.append(Finding(WARNING, "GOOSE", w, f"time stamp flagged ClockNotSynchronized in {g.not_synced} frame(s)"))
    if g.vlan is not None and g.priority is not None and g.priority < SV_PRIORITY:
        out.append(Finding(INFO, "GOOSE", w, f"VLAN priority {g.priority}; trip GOOSE should use {SV_PRIORITY} "
                                             "(TG 109974719)"))


def _goose_row(g: GooseStream, duration: float) -> dict:
    return {"gocb_ref": g.gocb_ref, "go_id": g.go_id, "dataset": g.dataset, "src": g.src, "dst": g.dst,
            "appid": f"{g.appid:04X}", "vlan": g.vlan, "priority": g.priority, "frames": g.frames,
            "kbps": g.bytes * 8 / duration / 1e3, "st_changes": g.st_changes, "lost_frames": g.lost_frames,
            "missed_changes": g.missed_changes, "restarts": g.restarts, "duplicates": g.duplicates,
            "tal_ms": sorted(g.tal_ms), "tal_violations": g.tal_violations,
            "heartbeat_ms": g.heartbeat_ms, "max_gap_ms": g.max_gap_ms, "conf_rev": sorted(g.conf_rev),
            "entries": sorted(g.entries), "test": g.test, "simulation": g.simulation, "nds_com": g.nds_com,
            "not_synced": g.not_synced, "events": g.events}


# ---------------------------------------------------------------- sampled values

def _sv_frame(streams: dict[str, SvStream], p: Packet, rel: float, wire: int) -> None:
    n_asdu = len(p.sv.asdus)
    for i, a in enumerate(p.sv.asdus):
        k = _sv_key(p, a)
        s = streams.get(k)
        if s is None:
            s = streams[k] = SvStream(k, p.src, p.dst, p.sv.appid, a.sv_id, p.vlan, p.priority, first=rel)
        if i == 0:
            s.frames += 1
            s.bytes += wire
            if s.frames > 1:
                s.max_gap_ms = max(s.max_gap_ms, (rel - s.last) * 1000)
            s.last = rel
            s.no_asdu.add(n_asdu)
            s.simulation += p.sv.simulation
        s.samples += 1
        s.conf_rev.add(a.conf_rev)
        s.smp_synch[a.smp_synch] += 1
        if a.smp_rate is not None:
            s.smp_rate.add(a.smp_rate)
            s.optional.add("smpRate")
        if a.refr_tm is not None:
            s.optional.add("refrTm")
        if a.dataset:
            s.datasets.add(a.dataset)
            s.optional.add("datSet")
        if a.smp_mod is not None:
            s.optional.add("smpMod")
        if a.gm_identity:
            s.gm_identity.add(a.gm_identity)
            s.optional.add("gmIdentity")
        s.channels = max(s.channels, len(a.values))
        for ch, q in enumerate(a.qualities):
            if q:
                qq = netframes.sv_quality(q)
                if qq["validity"] != "good" or qq["detail"]:
                    s.bad_quality[ch] += 1
                if qq["test"]:
                    s.test_samples += 1
        c = a.smp_cnt
        s.wrap = max(s.wrap, c + 1)
        if s.prev_cnt is not None:
            prev = s.prev_cnt
            if c == prev:
                s.duplicates += 1
                continue
            if c > prev + 1:
                s.lost_samples += c - prev - 1
                s.loss_events += 1
                _ev(s, rel, f"smpCnt {prev} -> {c}: {c - prev - 1} sample(s) lost")
            elif c < prev and prev - c < 50:
                s.out_of_order += 1
                _ev(s, rel, f"smpCnt went back {prev} -> {c}")
            elif c < prev:  # wrap: whether samples were lost is known once the wrap value is
                s._gaps.append((prev, c, round(rel, 6)))
        s.prev_cnt = c


def _sv_findings(s: SvStream, out: list[Finding]) -> None:
    w = s.sv_id or s.key
    # the highest smpCnt may itself be lost: snap to the standard rate just above it
    s.wrap = next((r for r in STANDARD_WRAPS if r * 0.98 <= s.wrap <= r), s.wrap)
    # early wraps: if the stream wraps at s.wrap, samples between prev+1..wrap-1 and 0..c-1 were lost
    for prev, c, at in s._gaps:
        lost = (s.wrap - prev - 1) + c
        if lost > 0:
            s.lost_samples += lost
            s.loss_events += 1
            _ev(s, at, f"smpCnt {prev} -> {c} across the wrap: {lost} sample(s) lost")
    if s.lost_samples:
        rate = s.lost_samples / max(1, s.samples + s.lost_samples)
        out.append(Finding(ERROR, "SV", w, f"{s.lost_samples} sample(s) lost in {s.loss_events} gap(s) ({rate:.3%})"))
    if s.duplicates:
        out.append(Finding(INFO, "SV", w, f"{s.duplicates} duplicate sample(s) (PRP/HSR duplicates in a merged capture?)"))
    if s.out_of_order:
        out.append(Finding(WARNING, "SV", w, f"{s.out_of_order} sample(s) out of order"))
    unsynced = s.smp_synch.get(0, 0)
    if unsynced:
        out.append(Finding(ERROR, "SV", w, f"smpSynch = 0 (not synchronised) in {unsynced} of {s.samples} samples; "
                                           "87T/87L/87B/25 using this stream block"))
    if len(s.smp_synch) > 1:
        out.append(Finding(WARNING, "SV", w, f"smpSynch changed during the capture: {dict(s.smp_synch)}"))
    if len(s.gm_identity) > 1:
        out.append(Finding(WARNING, "SV", w, f"grandmaster identity changed: {sorted(s.gm_identity)}"))
    if len(s.conf_rev) > 1:
        out.append(Finding(WARNING, "SV", w, f"confRev changed during the capture: {sorted(s.conf_rev)}"))
    if s.bad_quality:
        out.append(Finding(WARNING, "SV", w, "samples with quality not good on channel(s) "
                           + ", ".join(f"{ch + 1} ({n})" for ch, n in sorted(s.bad_quality.items()))))
    if s.test_samples:
        out.append(Finding(WARNING, "SV", w, f"test bit set in {s.test_samples} channel sample(s)"))
    if s.simulation:
        out.append(Finding(WARNING, "SV", w, f"simulation bit (Reserved 1, 0x8000) set in {s.simulation} frame(s)"))
    if s.vlan is not None and s.priority is not None and s.priority != SV_PRIORITY:
        out.append(Finding(INFO, "SV", w, f"VLAN priority {s.priority}; {SV_PRIORITY} is recommended for SV (TG 109974719)"))


def _span(s: SvStream) -> float:
    """Seconds the stream was on the wire (one frame interval added so n frames span n intervals)."""
    if s.frames < 2:
        return 1.0
    return (s.last - s.first) * s.frames / (s.frames - 1)


def _sv_row(s: SvStream, duration: float) -> dict:
    return {"sv_id": s.sv_id, "src": s.src, "dst": s.dst, "appid": f"{s.appid:04X}", "vlan": s.vlan,
            "priority": s.priority, "frames": s.frames, "samples": s.samples, "mbps": s.bytes * 8 / _span(s) / 1e6,
            "frames_per_s": s.frames / _span(s), "samples_per_s": s.samples / _span(s), "wrap": s.wrap,
            "no_asdu": sorted(s.no_asdu), "channels": s.channels, "conf_rev": sorted(s.conf_rev),
            "smp_synch": {str(k): v for k, v in s.smp_synch.items()}, "smp_rate": sorted(s.smp_rate),
            "gm_identity": sorted(s.gm_identity), "optional": sorted(s.optional), "datasets": sorted(s.datasets),
            "lost_samples": s.lost_samples, "loss_events": s.loss_events, "duplicates": s.duplicates,
            "out_of_order": s.out_of_order, "bad_quality": {str(k + 1): v for k, v in s.bad_quality.items()},
            "test_samples": s.test_samples, "simulation": s.simulation, "max_gap_ms": s.max_gap_ms,
            "events": s.events}


# ---------------------------------------------------------------- PTP

class _PtpState:
    def __init__(self) -> None:
        self.ports: dict[str, dict] = {}  # clockId:port -> counters
        self.announce: list[tuple[float, netframes.Ptp, bool]] = []
        self.sync: dict[tuple[str, int], tuple[float, netframes.Ptp]] = {}  # (clock, seq) -> Sync seen
        self.offsets: list[tuple[float, float]] = []  # (t, capture - master) seconds
        self.corrections: list[float] = []
        self.tagged = 0
        self.domains: Counter = Counter()
        self.versions: Counter = Counter()
        self.mechanisms: Counter = Counter()
        self.utc_offset: int | None = None
        self.seq_gaps: Counter = Counter()
        self.last_seq: dict[tuple[str, int], int] = {}
        self.gm_events: list[tuple[float, str]] = []
        self._gm: tuple | None = None
        self.transport: Counter = Counter()

    def add(self, p: Packet, rel: float) -> None:
        m = p.ptp
        port = f"{m.clock_id}:{m.port}"
        st = self.ports.setdefault(port, {"clock_id": m.clock_id, "port": m.port, "src": p.src, "counts": Counter(),
                                          "intervals": defaultdict(list), "last": {}, "log_interval": {}})
        st["counts"][m.name] += 1
        if m.name in st["last"]:
            st["intervals"][m.name].append(rel - st["last"][m.name])
        st["last"][m.name] = rel
        st["log_interval"][m.name] = m.log_interval
        self.domains[m.domain] += 1
        self.versions[m.version] += 1
        self.transport["UDP" if p.tcp else "Ethernet"] += 1
        if p.vlan is not None:
            self.tagged += 1
        if m.name in ("Pdelay_Req", "Pdelay_Resp"):
            self.mechanisms["P2P (peer delay)"] += 1
        if m.name in ("Delay_Req", "Delay_Resp"):
            self.mechanisms["E2E (end to end)"] += 1
        if m.name in ("Sync", "Announce", "Follow_Up"):
            key = (port, {"Sync": 0, "Announce": 1, "Follow_Up": 2}[m.name])
            if key in self.last_seq:
                d = (m.seq - self.last_seq[key]) % 65536
                if d > 1:
                    self.seq_gaps[f"{port} {m.name}"] += d - 1
            self.last_seq[key] = m.seq
        if m.name == "Announce":
            self.announce.append((rel, m, p.vlan is not None))
            if m.utc_offset is not None:
                self.utc_offset = m.utc_offset
            gm = (m.gm_identity, m.clock_class, m.clock_accuracy)
            if self._gm and gm != self._gm:
                old = self._gm
                if old[0] != gm[0]:
                    self.gm_events.append((rel, f"grandmaster changed {old[0]} -> {gm[0]}"))
                if old[1] != gm[1]:
                    self.gm_events.append((rel, f"clockClass {old[1]} -> {gm[1]} ({_clock_class(gm[1])})"))
            self._gm = gm
        if m.name == "Sync":
            if not m.two_step and m.timestamp:
                self._offset(rel, p.ts, m.timestamp, m.correction_ns)
            else:
                self.sync[(m.clock_id, m.seq)] = (p.ts, m)
            if m.correction_ns:
                self.corrections.append(m.correction_ns)
        if m.name == "Follow_Up":
            s = self.sync.pop((m.clock_id, m.seq), None)
            if s and m.timestamp:
                self._offset(rel, s[0], m.timestamp, m.correction_ns + s[1].correction_ns)
            if len(self.sync) > 1000:
                self.sync.clear()

    def _offset(self, rel: float, cap_ts: float, origin: float, corr_ns: float) -> None:
        utc = self.utc_offset if self.utc_offset is not None else 37
        self.offsets.append((rel, cap_ts - (origin - utc + corr_ns / 1e9)))

    def summary(self) -> dict:
        ports = []
        for k, st in self.ports.items():
            iv = {n: statistics.median(v) * 1000 for n, v in st["intervals"].items() if v}
            ports.append({"port": k, "src": st["src"], "counts": dict(st["counts"]), "interval_ms": iv,
                          "log_interval": st["log_interval"]})
        gms = {}
        for rel, m, tagged in self.announce:
            g = gms.setdefault(m.gm_identity, {"gm_identity": m.gm_identity, "announced_by": set(), "clock_class": set(),
                                               "accuracy": set(), "priority1": m.gm_priority1, "priority2": m.gm_priority2,
                                               "steps_removed": set(), "time_source": m.time_source, "domain": m.domain,
                                               "first_s": rel, "last_s": rel})
            g["announced_by"].add(f"{m.clock_id}:{m.port}")
            g["clock_class"].add(m.clock_class)
            g["accuracy"].add(m.clock_accuracy)
            g["steps_removed"].add(m.steps_removed)
            g["last_s"] = rel
        for g in gms.values():
            for k in ("announced_by", "clock_class", "accuracy", "steps_removed"):
                g[k] = sorted(g[k])
            g["clock_class_text"] = [_clock_class(c) for c in g["clock_class"]]
        off = [o for _, o in self.offsets]
        return {
            "ports": ports, "grandmasters": list(gms.values()), "events": self.gm_events[:MAX_EVENTS],
            "domains": dict(self.domains), "versions": dict(self.versions), "delay_mechanism": dict(self.mechanisms),
            "transport": dict(self.transport), "tagged_frames": self.tagged, "seq_gaps": dict(self.seq_gaps),
            "utc_offset": self.utc_offset,
            "capture_offset": None if not off else {
                "n": len(off), "median_us": statistics.median(off) * 1e6, "min_us": min(off) * 1e6,
                "max_us": max(off) * 1e6, "stdev_us": statistics.pstdev(off) * 1e6,
                "drift_ppm": _slope(self.offsets) * 1e6 if len(self.offsets) > 2 else None,
                "series": _thin(self.offsets, 600)},
            "correction_ns": None if not self.corrections else {
                "median": statistics.median(self.corrections), "max": max(self.corrections), "n": len(self.corrections)},
        }

    def findings(self, out: list[Finding], sv: dict[str, SvStream]) -> None:
        gms = {m.gm_identity for _, m, _ in self.announce}
        if len(gms) > 1:
            out.append(Finding(WARNING, "PTP", "grandmaster", f"{len(gms)} grandmasters announced: {', '.join(sorted(gms))}"))
        for rel, text in self.gm_events:
            out.append(Finding(WARNING, "PTP", "grandmaster", text, rel))
        classes = {m.clock_class for _, m, _ in self.announce}
        for c in classes:
            if c is not None and c not in (6, 13):
                out.append(Finding(WARNING if c in (7, 14) else ERROR, "PTP", "grandmaster",
                                   f"clockClass {c}: {_clock_class(c)} (6 = locked to GPS, TT 109947655)"))
        if self.tagged:
            out.append(Finding(INFO, "PTP", "VLAN", f"{self.tagged} PTP frame(s) carry a VLAN tag; SIPROTEC 5 sends PTP "
                                                    "untagged and ignores the tag (TG 109974719)"))
        if len(self.domains) > 1:
            out.append(Finding(ERROR, "PTP", "domain", f"more than one PTP domain on the network: {dict(self.domains)}"))
        if len(self.mechanisms) > 1:
            out.append(Finding(WARNING, "PTP", "delay mechanism", "both peer-to-peer and end-to-end delay requests seen; "
                                                                   "the power profile (IEC 61850-9-3) uses peer delay"))
        for k, n in self.seq_gaps.items():
            out.append(Finding(WARNING, "PTP", k, f"{n} message(s) missing (sequenceId gaps)"))
        sv_gms = set()
        for s in sv.values():
            sv_gms |= s.gm_identity
        if sv_gms and gms:
            for g in sorted(sv_gms):
                if g not in gms and g.rjust(16, "0")[-16:] not in gms:
                    out.append(Finding(WARNING, "PTP", "SV grandmaster",
                                       f"a stream names grandmaster {g}, which no Announce in the capture names"))
        if not self.ports and sv:
            out.append(Finding(INFO, "PTP", "capture", "no PTP frames captured (port mirror without PTP, or "
                                                       "the switch handles PTP as a boundary/transparent clock only)"))


def _clock_class(c: int | None) -> str:
    if c is None:
        return ""
    return {6: "locked to primary reference (GPS)", 7: "holdover, within spec", 13: "locked to application source",
            14: "application source holdover", 52: "degraded (alternative A)", 58: "holdover degraded",
            187: "degraded (alternative B)", 193: "holdover degraded (B)", 248: "default, not locked",
            255: "slave only"}.get(c, "see IEEE 1588 clockClass table")


def _slope(pts: list[tuple[float, float]]) -> float:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0


def _thin(pts: list[tuple[float, float]], n: int) -> list[list[float]]:
    step = max(1, len(pts) // n)
    return [[round(t, 4), round(o * 1e6, 3)] for t, o in pts[::step]]


# ---------------------------------------------------------------- MMS

class _MmsState:
    def __init__(self) -> None:
        self.flows: dict[tuple, dict] = {}  # (client, server) -> state

    def add(self, p: Packet, rel: float) -> None:
        t = p.tcp
        to_server = t.dst_port == 102
        client = (t.src_ip, t.src_port) if to_server else (t.dst_ip, t.dst_port)
        server = (t.dst_ip, t.dst_port) if to_server else (t.src_ip, t.src_port)
        f = self.flows.setdefault((client, server), {
            "client": f"{client[0]}:{client[1]}", "server": f"{server[0]}:{server[1]}", "first": rel, "last": rel,
            "bytes": 0, "segs": {True: [], False: []}, "pdus": Counter(), "requests": Counter(), "reports": 0,
            "report_ids": Counter(), "errors": Counter(), "writes": [], "polls": [], "associated": None,
            "released": False, "aborted": False, "decode_errors": 0, "syn": 0, "fin": 0, "rst": 0})
        f["last"] = rel
        f["bytes"] += p.length
        if t.flags & 0x02:
            f["syn"] += 1
        if t.flags & 0x01:
            f["fin"] += 1
        if t.flags & 0x04:
            f["rst"] += 1
        if t.payload:
            f["segs"][to_server].append((t.seq, rel, t.payload))

    def finish(self) -> None:
        for f in self.flows.values():
            for to_server in (True, False):
                stream, times = _reassemble(f["segs"][to_server])
                self._parse(f, stream, times, to_server)
            del f["segs"]

    def _parse(self, f: dict, stream: bytes, times: list[tuple[int, float]], to_server: bool) -> None:
        try:
            tpkts, _ = iso.split_tpkts(stream)
        except iso.IsoError:
            f["decode_errors"] += 1
            return
        pos = 0
        data = b""
        for tp in tpkts:
            at = _time_at(times, pos)
            pos += len(tp) + 4
            try:
                c = iso.parse_cotp(tp)
            except iso.IsoError:
                f["decode_errors"] += 1
                continue
            if c.code != 0xF0:
                continue
            data += c.data
            if not c.eot:
                continue
            spdu, data = data, b""
            try:
                kind, raw = iso.unwrap(spdu)
            except (iso.IsoError, ValueError, IndexError):
                f["decode_errors"] += 1
                continue
            if kind in ("AARQ", "AARE") and f["associated"] is None:
                f["associated"] = at
            if kind in ("RLRQ", "RLRE", "finish"):
                f["released"] = True
            if kind in ("ABRT", "abort"):
                f["aborted"] = True
            if not raw:
                continue
            try:
                m = pdu.decode(raw)
            except (ValueError, IndexError):
                f["decode_errors"] += 1
                continue
            f["pdus"][m.kind] += 1
            if m.kind == "confirmed-request" and to_server:
                f["requests"][m.service] += 1
                if m.service_num in pdu.CHANGING_SERVICES:
                    if len(f["writes"]) < MAX_EVENTS:
                        f["writes"].append((round(at, 6), m.service, _write_target(m)))
                if m.service in ("read", "getNameList") and len(f["polls"]) < 100000:
                    f["polls"].append(at)
            elif m.kind == "unconfirmed" and m.service == "informationReport":
                f["reports"] += 1
                try:
                    name, res = pdu.parse_information_report(m.body)
                    if name == "RPT" and res and res[0].value is not None:
                        f["report_ids"][str(res[0].value.v)] += 1
                except (ValueError, IndexError):
                    pass
            elif m.kind in ("confirmed-error", "reject"):
                f["errors"][m.service or m.kind] += 1

    def summary(self) -> list[dict]:
        out = []
        for f in self.flows.values():
            out.append({k: (dict(v) if isinstance(v, Counter) else v) for k, v in f.items() if k != "polls"}
                       | {"polls_after_60s": sum(1 for t in f["polls"] if t - (f["associated"] or f["first"]) > 60)})
        return sorted(out, key=lambda x: (x["server"], x["client"]))

    def findings(self, out: list[Finding]) -> None:
        for f in self.flows.values():
            w = f"{f['client']} -> {f['server']}"
            for at, svc, target in f["writes"]:
                out.append(Finding(INFO, "MMS", w, f"client sent {svc}" + (f" to {target}" if target else ""), at))
            late = [t for t in f["polls"] if t - (f["associated"] or f["first"]) > 60]
            if late and not f["reports"]:
                out.append(Finding(INFO, "MMS", w, f"client polls ({len(late)} read/name-list requests after the first "
                                                   "minute) and receives no reports"))
            for e, n in f["errors"].items():
                out.append(Finding(WARNING, "MMS", w, f"{n} x {e}"))
            if f["aborted"] or f["rst"]:
                out.append(Finding(WARNING, "MMS", w, "association aborted or TCP reset"))
            if f["decode_errors"]:
                out.append(Finding(INFO, "MMS", w, f"{f['decode_errors']} PDU(s) not decoded (capture started "
                                                   "mid-stream or packets missing)"))


def _write_target(m: pdu.Pdu) -> str:
    try:
        if m.service == "write" and m.body is not None:
            lst = m.body.children()[0]  # variableAccessSpecification, untagged here: listOfVariable [0]
            if lst.tag == 0xA0:
                names = []
                for v in lst.children():
                    on = v.children()[0].children()[0]
                    d, i = pdu.parse_object_name(on)
                    names.append(f"{d}/{i}" if d else i)
                return ", ".join(names[:3])
    except (ValueError, IndexError):
        pass
    return ""


def _reassemble(segs: list[tuple[int, float, bytes]]) -> tuple[bytes, list[tuple[int, float]]]:
    """Byte stream of one TCP direction in sequence order, dropping retransmissions."""
    if not segs:
        return b"", []
    segs = sorted(segs, key=lambda s: s[0])
    out = bytearray()
    times: list[tuple[int, float]] = []
    nxt = segs[0][0]
    for seq, t, data in segs:
        d = (seq - nxt) % (1 << 32)
        if d > (1 << 31):  # starts before nxt: overlap / retransmission
            skip = (nxt - seq) % (1 << 32)
            if skip >= len(data):
                continue
            data = data[skip:]
        elif d > 0:
            break  # a hole: stop here rather than misparse
        times.append((len(out), t))
        out += data
        nxt = (nxt + len(data)) % (1 << 32)
    return bytes(out), times


def _time_at(times: list[tuple[int, float]], pos: int) -> float:
    t = times[0][1] if times else 0.0
    for off, ts in times:
        if off > pos:
            break
        t = ts
    return t


# ---------------------------------------------------------------- SCD comparison

def _against_scd(doc: scl.Scl, goose: dict[str, GooseStream], sv: dict[str, SvStream], out: list[Finding]) -> dict:
    by_gocb = {cb.mms_ref: cb for cb in doc.control_blocks if cb.kind == "GOOSE"}
    by_svid = {cb.app_id: cb for cb in doc.control_blocks if cb.kind == "SMV"}
    matched: set[str] = set()
    rows = []

    def addr_checks(cb: scl.ControlBlock, where: str, dst: str, appid: int, vlan, prio) -> None:
        mac = cb.address.get("MAC-Address", "").upper()
        if mac and mac.replace(":", "-") != dst:
            out.append(Finding(ERROR, "SCD", where, f"destination MAC {dst}, SCD says {mac}"))
        a = cb.appid_int()
        if a is not None and a != appid:
            out.append(Finding(ERROR, "SCD", where, f"APPID {appid:04X}, SCD says {a:04X}"))
        v = cb.vlan()
        if v is not None and v != (vlan or 0):
            out.append(Finding(ERROR, "SCD", where, f"VLAN {vlan if vlan is not None else 'untagged'}, SCD says {v}"))
        p = cb.address.get("VLAN-PRIORITY")
        if p and prio is not None and str(prio) != p:
            out.append(Finding(WARNING, "SCD", where, f"VLAN priority {prio}, SCD says {p}"))

    for g in goose.values():
        cb = by_gocb.get(g.gocb_ref)
        where = g.gocb_ref
        if cb is None:
            out.append(Finding(WARNING, "SCD", where, "GOOSE stream is not in the SCD (another station, a test set, or a renamed IED)"))
            rows.append({"stream": where, "kind": "GOOSE", "in_scd": False})
            continue
        matched.add(cb.ref)
        addr_checks(cb, where, g.dst, g.appid, g.vlan, g.priority)
        if cb.conf_rev and {str(c) for c in g.conf_rev} != {cb.conf_rev}:
            out.append(Finding(ERROR, "SCD", where, f"confRev {sorted(g.conf_rev)}, SCD says {cb.conf_rev}: "
                                                    "subscribers will reject it (TT 109947655)"))
        if cb.app_id and g.go_id != cb.app_id:
            out.append(Finding(ERROR, "SCD", where, f"goID '{g.go_id}', SCD says '{cb.app_id}'"))
        if g.dataset != cb.dataset_ref:
            out.append(Finding(ERROR, "SCD", where, f"datSet '{g.dataset}', SCD says '{cb.dataset_ref}'"))
        if cb.fcdas and g.entries and g.entries != {len(cb.fcdas)}:
            out.append(Finding(ERROR, "SCD", where, f"{sorted(g.entries)} dataset entries, SCD dataset has {len(cb.fcdas)}"))
        if cb.max_time_ms and g.heartbeat_ms and g.heartbeat_ms > 1.5 * cb.max_time_ms:
            out.append(Finding(WARNING, "SCD", where, f"heartbeat {g.heartbeat_ms:.0f} ms, SCD MaxTime {cb.max_time_ms} ms"))
        rows.append({"stream": where, "kind": "GOOSE", "in_scd": True, "control_block": cb.ref})

    for s in sv.values():
        cb = by_svid.get(s.sv_id)
        where = s.sv_id
        if cb is None:
            out.append(Finding(WARNING, "SCD", where, "sampled value stream is not in the SCD"))
            rows.append({"stream": where, "kind": "SV", "in_scd": False})
            continue
        matched.add(cb.ref)
        addr_checks(cb, where, s.dst, s.appid, s.vlan, s.priority)
        if cb.conf_rev and {str(c) for c in s.conf_rev} != {cb.conf_rev}:
            out.append(Finding(ERROR, "SCD", where, f"confRev {sorted(s.conf_rev)}, SCD says {cb.conf_rev} (TT 109947655)"))
        if cb.nof_asdu and s.no_asdu and s.no_asdu != {cb.nof_asdu}:
            out.append(Finding(ERROR, "SCD", where, f"noASDU {sorted(s.no_asdu)}, SCD nofASDU {cb.nof_asdu}"))
        if s.datasets and cb.dataset and s.datasets != {cb.dataset_ref}:
            out.append(Finding(ERROR, "SCD", where, f"datSet {sorted(s.datasets)}, SCD says {cb.dataset_ref}"))
        if cb.smv_opts:
            want = {k for k, on in cb.smv_opts.items() if on}
            seen = s.optional
            pairs = {"refreshTime": "refrTm", "sampleRate": "smpRate", "dataSet": "datSet"}
            diff = [k for k, f in pairs.items() if (k in want) != (f in seen)]
            if diff:
                out.append(Finding(ERROR, "SCD", where, f"optional fields differ from SmvOpts ({', '.join(diff)}); "
                                                        "publisher and subscriber must match (TT 109947655)"))
        if cb.smp_rate and s.wrap and cb.smp_mod in ("", "SmpPerPeriod"):
            if s.wrap not in (cb.smp_rate * 50, cb.smp_rate * 60):
                out.append(Finding(WARNING, "SCD", where, f"smpCnt wraps at {s.wrap}, SCD smpRate {cb.smp_rate} per period "
                                                          f"means {cb.smp_rate * 50} (50 Hz) or {cb.smp_rate * 60} (60 Hz)"))
        rows.append({"stream": where, "kind": "SV", "in_scd": True, "control_block": cb.ref})

    missing = [cb for cb in doc.control_blocks if cb.ref not in matched]
    for cb in missing:
        out.append(Finding(INFO, "SCD", cb.ref, f"{'GOOSE' if cb.kind == 'GOOSE' else 'SV'} stream in the SCD was not "
                                                "seen in this capture (other VLAN/port, publisher off, or not mirrored)"))
    return {"header": doc.header_id, "streams": rows, "not_seen": [cb.ref for cb in missing],
            "matched": len(matched), "in_scd": len(doc.control_blocks)}
