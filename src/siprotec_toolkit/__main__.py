"""Command line: python -m siprotec_toolkit <command> ...

  record <file.cfg> [...]     health check, phasors and event list per record
  dz5 <archive.dz5> [--record N ...]
                              what a DIGSI project archive holds; analyse its fault records without DIGSI
  retrieve [folder|zip] [--device NAME] [--log WORDS] [--save [folder]]
                              what SIPROTEC Tools collected per device (configuration, logs, records), checks,
                              and changes between retrieves of one relay; default folder Downloads\\SIPROTEC Tools;
                              --save copies the folders into data/retrieves
  diff <a.teax> <b.teax>      settings that differ between two exports
  find <file.teax> <text>     settings whose name or path contains text
  scl <file.scd>              IEDs, GOOSE/SV control blocks, subscriptions, station checks
  derive <file.teax> <out-dir> [--baseline blank.teax] [--scd station.scd] [--manuals manuals.db]
                              configuration steps and a guide from a finished project
  station-diff <before.scd> <after.scd> [OLD=NEW ...]  control blocks, subscriptions and supervision that changed;
                                             OLD=NEW maps renamed IEDs
  supervision <before.teax> <after.teax>     GOOSE/SV supervision references an import cleared
  diff87t <file.teax> <file.cfg> [...] --sides "MV side=CT 52T,LV side=CT XFMR"
                              independent 87T Idiff/Irest from sampled currents and the settings
  apply-review <guide-dir> [...]             apply review.json corrections, keep screenshots, rebuild
  capture <file.pcapng> [--scd station.scd] [--link 100] [--json out.json]
                              GOOSE/SV/PTP/MMS in a network capture: losses, timing, sync,
                              bandwidth per VLAN, and every stream against the SCD
  mms <device-ip> [--port 102] [--scd station.scd] [--ied NAME] [--ld LD,...] [--no-quality]
      [--json survey.json] [--trace trace.pcap]
                              read-only MMS survey of one live IED (never writes), compared with the SCD
  mms --open survey.json --scd station.scd    compare a saved survey offline
  manuals index <folder> [--db manuals.db]    index the manual PDFs page by page
  manuals search <words> [--db manuals.db]    pages that mention all the words
  knowledge build-issues [PMS.pdf|.txt ...] [--table data/knowledge/known_issues.json]
                              parse the Siemens PMS known-issue list into a local table (git-ignored)
  knowledge issues <file.teax | device-type version> [words] [--all]
                              known issues that may apply to a device (check each prerequisite)
  knowledge advisories <file.teax | product version>   Siemens security advisories that apply (local table)
  knowledge advisories --refresh                  update that table from the public Siemens feed
  knowledge rules [words] [--topic T] [--share]   rules, limits and procedures with their source
  knowledge export <out.json> [--internal]        write the pack; share copy by default
  knowledge share-check <folder>                  what must not leave our own use
  knowledge sv-load [F4800S2I4U4[:svID] ...] [--link 100] [--goose BYTES:MS]
                                                  SV/GOOSE bandwidth and streams per port (60 % rule)
  knowledge fault-calc --z1 Z [--z2 Z] [--z0 Z] [--vf 1.0] [--zf 0] [--type all|3ph|slg|ll|llg] [--mva S --kv V]
                                                  fault currents from sequence impedances (pu, e.g. j0.14 or 0.01+j0.2)
  course check <folder>                       check a training course and what each edition would refuse
  course build <folder> [--edition mine|team|customer] [--names names.json] [--media folder] [--out page.html]
                              one offline HTML page; the customer edition is refused if anything is not public
  setup-ai --client <claude-code|claude-desktop|codex|gemini|vscode|cursor|lmstudio|other> [--write]
                              connect an AI client to the toolkit's MCP server (and copy the workflow skills)
"""

from __future__ import annotations

import sys
from collections import Counter

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.core import scl_checks as sc
from siprotec_toolkit.core import settings_diff as sd
from siprotec_toolkit.formats import comtrade, dz5, scl, teax

PHASE_CURRENT = (":I A", ":I B", ":I C")


def cmd_record(paths: list[str]) -> None:
    for p in paths:
        _print_record(comtrade.load(p), p)


def _print_record(rec: comtrade.Record, label: str) -> None:
    print(f"# {rec.header.get('Fault number', rec.header.get('record', label))}  {rec.start}  trigger: {rec.header.get('Trigger name', '?')}")
    print(f"  {rec.station} / {rec.device_id}, {rec.n_samples} samples at {rec.rates[0][0]:g} Hz, {rec.line_freq:g} Hz system")

    findings = rh.check_record(rec)
    print(f"\n  Health: {len(findings)} finding(s)")
    grouped: dict[tuple[str, str], list[str]] = {}
    for f in findings:
        grouped.setdefault((f.severity, f.rule), []).append(f.channel)
    for (sev, rule), chans in sorted(grouped.items()):
        print(f"   [{sev}] {rule}: {len(chans)} channel(s), e.g. {chans[0]}")

    names = [c.name for c in rec.analogs if c.name.endswith(PHASE_CURRENT) and c.scaling_is_finite]
    if names:
        print("\n  Phase currents (fundamental RMS, primary)")
        for s in fa.phasor_summary(rec, names):
            print(f"   {s.channel:28s} pre-trigger {s.pre_fault:9.1f} {s.unit}   max {s.peak:9.1f} {s.unit} at {s.peak_t_ms:+.1f} ms")

    events = [e for e in fa.sequence_of_events(rec) if e.t_ms >= 0]
    print(f"\n  Events from trigger ({len(events)})")
    for e in events:
        print(f"   {e.t_ms:+8.1f} ms  {'ON ' if e.state else 'off'}  {e.channel}")
    print()


def cmd_dz5(argv: list[str]) -> None:
    path, numbers = argv[0], [int(n) for n in argv[2:]] if argv[1:2] == ["--record"] else []
    with dz5.Archive(path) as arc:
        if numbers:
            for n in numbers:
                _print_record(arc.record(n), f"record {n}")
            return
        inv = arc.inventory()
        print(f"{inv.project}  (DIGSI {inv.digsi_version or '?'})")
        print(f"  devices with a DIGSI log: {', '.join(inv.device_logs) or 'none'}")
        print(f"  IEC 61850 station files: {', '.join(inv.scd) or 'none'}")
        print(f"  fault records: {len(inv.records)}"
              + (f" (numbers {inv.records[0].number}..{inv.records[-1].number})" if inv.records else ""))
        print("  device settings: in the DIGSI object store (not readable); export a TEA-X per device")


def cmd_retrieve(argv: list[str]) -> int:
    import tempfile
    from pathlib import Path

    from siprotec_toolkit.core import retrieve as rt

    argv, save = list(argv), None
    if "--save" in argv:
        i = argv.index("--save")
        has_dest = i + 1 < len(argv) and not argv[i + 1].startswith("--")
        save = Path(argv[i + 1]) if has_dest else rt.DEFAULT_COPY_ROOT
        del argv[i:i + 1 + has_dest]
    device, words = _opt(argv, "--device").lower(), _opt(argv, "--log")
    with tempfile.TemporaryDirectory(prefix="siprotec-retrieve-") as tmp:
        try:
            found = rt.scan(argv[0] if argv else rt.default_folder(), Path(tmp))
        except ValueError as e:
            print(e)
            return 2
        found = [r for r in found if device in f"{r.name} {r.serial}".lower()]
        for r in found:
            s = rt.summary(r)
            print(f"# {s['name']}  {s['ip']}  retrieved {s['time'] or '?'}")
            print(f"  {s['device_type'] or 'type unknown'}  serial {s['serial'] or 'unknown'}  "
                  f"configuration {s['firmware'] or '?'}  function points {s['function_points'] or '?'}")
            print(f"  product code {s['product_code'] or 'unknown'}")
            for i in s["interfaces"]:
                print(f"  {i['name']}: {i['ip']}")
            print("  logs: " + (", ".join(f"{g['name']} ({g['entries']})" for g in s["logs"]) or "none")
                  + f"; records: {len(s['records'])}; PQ files: {len(s['pq_files'])}")
            for f in s["faults"]:
                print(f"  fault {f['entry']} at {f['time']}: operated {', '.join(f['operated']) or 'nothing'}")
            for p in s["records"]:
                print(f"  record {p}")
            for f in s["findings"]:
                print(f"  [{f['severity']}] {f['detail']}")
            if words:
                hits = rt.log_events(r, words=words)
                print(f"  {hits['total']} log event(s) with \"{words}\"")
                for e in hits["events"]:
                    print(f"    {e['time']}  {e['signal']} = {e['value']}")
            print()
        for h in rt.history(found):
            print(f"# Same relay retrieved more than once: {' / '.join(h['names'])} ({h['serial'] or 'by name'})")
            for st in h["steps"]:
                print(f"  {st['from']} to {st['to']}: " + (f"{len(st['changes'])} change(s)" if st["changes"]
                      else "no change found" if st["comparable"] else "can't compare, a configuration is missing"))
                for c in st["changes"]:
                    print(f"    {c['what']}: {c['before']} -> {c['after']}")
        if save is not None:
            new, there = rt.save_copy(found, save)
            print(f"{len(new)} device folder(s) copied to {save}, {len(there)} already there")
        return 0 if found else 1


def cmd_diff(a: str, b: str) -> None:
    changes = sd.diff(teax.load(a), teax.load(b))
    print(f"{len(changes)} difference(s): {dict(Counter(c.kind for c in changes))}")
    for c in changes:
        g = f" [group {c.group}]" if c.group and c.group > 1 else ""
        print(f"  {c.kind:8s} {c.path} > {c.name}{g}: {c.before!r} -> {c.after!r}")


def cmd_find(path: str, text: str) -> None:
    for s in teax.load(path).find(text):
        print(f"  {s.uid:22s} {s.path} > {s.name} = {s.display()}")


def cmd_scl(path: str) -> None:
    doc = scl.load(path)
    print(f"{doc.header_id} v{doc.header_version} rev {doc.header_revision} ({doc.tool})")
    for i in doc.ieds.values():
        print(f"  IED {i.name}: {i.type} {i.config_version}")
    for c in doc.control_blocks:
        a = c.address
        print(f"  {c.kind:5s} {c.ref}  dataset {c.dataset} ({len(c.fcdas)} items)  "
              f"MAC {a.get('MAC-Address', '?')} APPID {a.get('APPID', '?')}  subscribers {c.subscribers}")
    for (sub, cb), n in sc.subscriptions(doc).items():
        print(f"  {sub} <- {cb}: {n} input(s)")
    issues = sc.check(doc)
    print(f"  {len(issues)} issue(s)")
    for i in issues:
        print(f"   [{i.severity}] {i.rule}: {i.where}: {i.detail}")


def _opt(argv: list[str], name: str, default: str = "") -> str:
    if name in argv:
        i = argv.index(name)
        value = argv[i + 1]
        del argv[i:i + 2]
        return value
    return default


def cmd_derive(argv: list[str]) -> None:
    from pathlib import Path

    from siprotec_toolkit.capture import steplog
    from siprotec_toolkit.core import derive
    from siprotec_toolkit.formats import teax_model
    from siprotec_toolkit.generators import guide
    from siprotec_toolkit.knowledge import manuals, review

    baseline = _opt(argv, "--baseline")
    scd = _opt(argv, "--scd")
    db = _opt(argv, "--manuals", str(manuals.default_db()))
    overrides = _opt(argv, "--overrides", str(review.DEFAULT_OVERRIDES))
    template_name = _opt(argv, "--template-name", "")
    src, out = argv
    dev = teax_model.load(src)
    log = derive.derive(
        teax.load(src), dev,
        baseline=teax.load(baseline) if baseline else None,
        baseline_dev=teax_model.load(baseline) if baseline else None,
        scd=scl.load(scd) if scd else None,
        refs=manuals.ref_finder(db, dev.device_type),
        ref_overrides=review.load_overrides(overrides),
        template_name=template_name,
    )
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    steplog.save(log, d / "steplog.json")
    html = guide.write(d)
    refs = sum(1 for s in log["steps"] if s.get("manual_refs"))
    print(f"{len(log['steps'])} steps ({refs} with manual references) -> {html}")


def cmd_manuals(argv: list[str]) -> None:
    from siprotec_toolkit.knowledge import manuals

    db = _opt(argv, "--db", str(manuals.default_db()))
    if argv[0] == "index":
        done = manuals.index_folder(argv[1], db)
        print(f"indexed {len(done)} file(s); {len(manuals.documents(db))} document(s) in {db}")
    else:
        for h in manuals.search_any(" ".join(argv[1:]), db, limit=10):
            print(f"  {h.doc}, p. {h.page}  {h.section}\n      {h.snippet}")


def cmd_knowledge(argv: list[str]) -> int:
    from siprotec_toolkit.knowledge import known_issues as ki
    from siprotec_toolkit.knowledge import pack

    sub, rest = argv[0], argv[1:]
    if sub == "build-issues":
        table = _opt(rest, "--table", str(ki.DEFAULT_TABLE))
        if not rest:
            rest = [str(p) for p in ki.find_pms()]
            if not rest:
                print("no PMS PDF given and none found in a Resources folder; run:\n"
                      "  siprotec knowledge build-issues <path to PMS_SIPROTEC5_Devices_EN.pdf>")
                return 2
            print(f"using {rest[0]}")
        issues = ki.build(rest, table)
        if not issues:
            print(f"0 issues parsed from {', '.join(rest)}: is this the PMS Part 1 PDF?")
            return 1
        print(f"{len(issues)} known issue(s) -> {table}")
        return 0
    if sub == "issues":
        show_all = "--all" in rest
        rest = [a for a in rest if a != "--all"]
        table = _opt(rest, "--table", "")
        if rest and rest[0].lower().endswith((".teax", ".tea-x")):
            from siprotec_toolkit.formats import teax_model
            dev = teax_model.load(rest[0])
            device_type, version = dev.device_type, dev.app_version
            words = rest[1:]
        elif len(rest) >= 2:
            device_type, version, words = rest[0], rest[1], rest[2:]
        else:
            print("usage: knowledge issues <file.teax | device-type version> [words] [--all]")
            return 2
        issues = ki.load(table or None)
        if not issues:
            print("no known-issue table yet: run  siprotec knowledge build-issues <PMS Part 1 PDF>")
            return 1
        hits = ki.match(device_type, version, issues, " ".join(words))
        shown = hits if show_all else [h for h in hits if h.status == "affected"]
        print(f"{device_type} {version}: {sum(h.status == 'affected' for h in hits)} affected, "
              f"{sum(h.status == 'check' for h in hits)} to check by hand (device or release not clear)")
        for h in shown:
            i = h.issue
            print(f"\n  [{h.status}] {i.id}  {i.area}: {i.title}")
            if i.prerequisite:
                print(f"      prerequisite: {i.prerequisite}")
            print(f"      {h.why}" + (f"; remedy: {i.remedy}" if i.remedy else ""))
        return 0
    if sub == "advisories":
        return _advisories(rest)
    if sub == "rules":
        topic = _opt(rest, "--topic", "")
        share = True if "--share" in rest else None
        words = " ".join(a for a in rest if a != "--share")
        for e in pack.find(words, topic=topic, share=share):
            print(f"\n  {e.id}  [{e.kind}, {e.topic}] {e.title}\n      {e.text}\n      source: {e.cite()}")
            for row in e.table:
                print("        " + " | ".join(row))
        return 0
    if sub == "sv-load":
        return _sv_load(rest)
    if sub == "fault-calc":
        return _fault_calc(rest)
    if sub == "export" and rest:
        internal = "--internal" in rest
        out = [a for a in rest if a != "--internal"][0]
        n = pack.export(out, share=not internal)
        print(f"{n} entr{'y' if n == 1 else 'ies'} -> {out}" + ("" if internal else " (share copy, no restricted entries)"))
        return 0
    if sub == "share-check" and rest:
        problems = pack.share_check(rest[0])
        for p in problems:
            print("  " + p)
        print("clean: nothing internal found" if not problems else f"{len(problems)} item(s) must be removed before sharing")
        return 1 if problems else 0
    print(__doc__)
    return 2


def _advisories(rest: list[str]) -> int:
    """siprotec knowledge advisories [--refresh] [<file.teax> | <product> <version>]"""
    from siprotec_toolkit.agent.tools import security_advisories
    from siprotec_toolkit.knowledge import advisories as adv

    code = 0
    if "--refresh" in rest:
        rest = [a for a in rest if a != "--refresh"]
        r = adv.refresh()
        print(f"{r.total} advisories in the Siemens feed, {r.fetched} new or changed, {r.kept} name our products")
        if r.failed:
            print(f"could not read {', '.join(r.failed)}: run --refresh again")
            code = 1
        if not rest:
            return code
    if len(rest) == 1 and rest[0].lower().endswith((".teax", ".tea-x")):
        res = security_advisories(teax_file=rest[0], limit=1000)
    elif len(rest) >= 2:
        res = security_advisories(" ".join(rest[:-1]), rest[-1], limit=1000)
    else:
        print("usage: knowledge advisories [--refresh] <file.teax | product version>")
        return 2
    if "error" in res:
        print(res["error"])
        return 1
    print(f"{res['product']} {res['version']}: {res['affected']} affected, {res['to_check']} to check by hand "
          f"(Siemens feed of {res['checked']})")
    if res["note"]:
        print(f"note: {res['note']}")
    for h in res["advisories"]:
        print(f"\n  [{h['status']}] {h['id']}  CVSS {h['cvss']}  {h['title']}\n      {h['product']}, {h['versions']}\n"
              f"      fix: {'; '.join(h['fixes']) or 'no fix named'}")
        for m in h["mitigations"]:
            print(f"      mitigation: {m}")
        print(f"      {h['url']}")
    return code


def _sv_load(rest: list[str]) -> int:
    """siprotec knowledge sv-load [TYPE[:svID] ...] [--link 100] [--limit 0.6] [--goose BYTES:MS]"""
    from siprotec_toolkit.core import network_load as nl

    link = float(_opt(rest, "--link", "100"))
    limit = float(_opt(rest, "--limit", str(nl.LINK_LIMIT)))
    goose = _opt(rest, "--goose", "")
    no_prp = "--no-prp" in rest
    types = [a for a in rest if a != "--no-prp"]
    if goose:
        size, ms = goose.split(":")
        print(f"GOOSE {size} bytes at {ms} ms minimum time: {nl.goose_peak_mbps(int(size), float(ms)):.3f} Mbit/s peak")
    if not types and not goose:
        print(f"{'rate':>6} {'ASDU':>4} {'frame B':>8} {'Mbit/s':>8} {'@60%':>5} {'@80%':>5}   (8 channels, 10-char svID, VLAN + PRP, {link:g} Mbit/s link)")
        for r in nl.table(link_mbps=link):
            print(f"{r['sample_rate']:>6} {r['asdus']:>4} {r['frame_bytes']:>8} {r['mbps']:>8.3f} {r['streams_60']:>5} {r['streams_80']:>5}")
        return 0
    total = 0.0
    for t in types:
        stype, _, svid = t.partition(":")
        try:
            rate, asdus, i, u = nl.parse_stream_type(stype)
        except ValueError as e:
            print(e)
            return 2
        s = nl.SvStream(stype, rate, asdus, i, u, svid=svid)
        m = nl.stream_mbps(s, prp=not no_prp)
        total += m
        print(f"  {stype:<16} {s.channels:>2} ch  {m:7.3f} Mbit/s  ({nl.streams_per_link(m, link, limit)} per {link:g} Mbit/s at {limit:.0%})")
    if len(types) > 1:
        share = total / link
        print(f"  total {total:.3f} Mbit/s = {share:.1%} of {link:g} Mbit/s " + ("OK" if share <= limit else f"OVER the {limit:.0%} limit"))
        return 0 if share <= limit else 1
    return 0


def _fault_calc(rest: list[str]) -> int:
    """siprotec knowledge fault-calc --z1 Z [--z2 Z] [--z0 Z] [--vf 1.0] [--zf 0] [--type all] [--mva S --kv V]"""
    from siprotec_toolkit.core import fault_calc as fc

    try:
        z1 = fc.parse_complex(_opt(rest, "--z1", ""))
        z2 = _opt(rest, "--z2", "")
        z0 = _opt(rest, "--z0", "")
        z2 = fc.parse_complex(z2) if z2 else None
        z0 = fc.parse_complex(z0) if z0 else None
        vf = fc.parse_complex(_opt(rest, "--vf", "1"))
        zf = fc.parse_complex(_opt(rest, "--zf", "0"))
        kind = _opt(rest, "--type", "all")
        results = fc.all_faults(z1, z2, z0, vf, zf) if kind == "all" else [fc.shunt_fault(kind, z1, z2, z0, vf, zf)]
    except (ValueError, ZeroDivisionError) as e:
        print(f"fault-calc: {e}")
        return 2
    mva, kv = _opt(rest, "--mva", ""), _opt(rest, "--kv", "")
    ib = fc.base_current(float(mva), float(kv)) if mva and kv else None
    print(f"Vf {fc.fmt(vf)} pu, Z1 {fc.fmt(z1)}, Z2 {fc.fmt(z2 if z2 is not None else z1)}, "
          f"Z0 {fc.fmt(z0) if z0 is not None else '-'}, Zf {fc.fmt(zf)}"
          + (f", base {ib:.1f} A ({mva} MVA, {kv} kV)" if ib else ""))
    for r in results:
        print(f"\n  {r.name} ({r.kind})")
        for lbl, vals in (("I0 I1 I2", r.seq_i), ("Ia Ib Ic", r.phase_i), ("Va Vb Vc", r.phase_v)):
            cells = []
            for v in vals:
                m, a = fc.polar(v)
                amps = f" = {m * ib:,.0f} A" if ib and lbl.startswith("I") else ""
                cells.append(f"{m:.4f}∠{a:.1f}°{amps}")
            print(f"    {lbl}: " + "   ".join(cells))
    return 0


def cmd_station_diff(a: str, b: str, renames: list[str] | None = None) -> int:
    from siprotec_toolkit.core import supervision as sv

    found = sv.scd_diff(a, b, dict(r.split("=", 1) for r in (renames or [])))
    print(f"{len(found)} finding(s)")
    for f in found:
        print(f"  [{f.severity}] {f.rule}: {f.where}: {f.detail}")
    return 1 if any(f.severity == "error" for f in found) else 0


def cmd_supervision(a: str, b: str) -> int:
    from siprotec_toolkit.core import supervision as sv

    before, after = teax.load(a), teax.load(b)
    for r in sv.teax_refs(after):
        print(f"  {r.kind:5s} {r.ref or '(empty)':45s} {r.instance}")
    found = sv.teax_cleared(before, after)
    print(f"{len(found)} finding(s)")
    for f in found:
        print(f"  [{f.severity}] {f.rule}: {f.where}: {f.detail}")
    return 1 if found else 0


def cmd_diff87t(argv: list[str]) -> None:
    from siprotec_toolkit.core import diff87t as d

    spec = _opt(argv, "--sides")
    mapping = dict(x.split("=", 1) for x in spec.split(",")) if spec else {}
    doc = teax.load(argv[0])
    sides, char = d.from_teax(doc, {k.strip(): v.strip() for k, v in mapping.items()})
    print(f"Characteristic: threshold {char.threshold:g}, slope 1 {char.slope1:g} from {char.intersection1:g}, "
          f"slope 2 {char.slope2:g} from {char.intersection2:g}, fast {char.fast_threshold:g} I/IrObj")
    for s in sides:
        print(f"  {s.name}: Ir {s.rated_current:.1f} A, vector group {s.vector_group}, I0 eliminated: {s.eliminate_i0}")
    for cfg in argv[1:]:
        rec = comtrade.load(cfg)
        r = d.summarize(rec.header.get("Fault number", cfg), d.evaluate(rec, sides, step=2), char)
        f3 = lambda xs: " / ".join(f"{x:.3f}" for x in xs)  # noqa: E731
        print(f"# {r.record}: pre-fault Idiff {f3(r.pre_idiff)}  Irest {f3(r.pre_irest)}  "
              f"max Idiff {f3(r.max_idiff)}  worst Idiff/operate {r.max_margin:.3f} at {r.max_margin_t_ms:+.1f} ms  "
              f"windows in operate region: {r.operate_points}, above fast: {r.fast_points}")


def cmd_apply_review(dirs: list[str]) -> None:
    from siprotec_toolkit.generators import guide
    from siprotec_toolkit.knowledge import review

    for d in dirs:
        r = review.apply(d)
        guide.write(d)
        print(f"{d}: references fixed on steps {r['refs_fixed'] or 'none'}")
        for s in r["steps_to_fix"]:
            print(f"  step {s['n']} flagged as wrong: {s['action']} -- {s['comment']}")


def _opts(argv: list[str], flags: set[str]) -> tuple[list[str], dict[str, str]]:
    pos, opts, i = [], {}, 0
    while i < len(argv):
        a = argv[i]
        if a in flags:
            opts[a] = "1"
        elif a.startswith("--") and i + 1 < len(argv):
            opts[a] = argv[i + 1]
            i += 1
        else:
            pos.append(a)
        i += 1
    return pos, opts


def _print_findings(findings: list[dict]) -> None:
    for f in findings:
        at = f" at {f['t']:.3f} s" if f.get("t") is not None else ""
        print(f"  [{f['severity']}] {f['area']}: {f['where']}{at}: {f['detail']}")
        for x in f.get("examples", [])[:5]:
            print(f"      {x}")


def cmd_capture(argv: list[str]) -> int:
    import json

    from siprotec_toolkit.core import capture_checks as cc

    pos, o = _opts(argv, set())
    r = cc.analyze(pos[0], o.get("--scd"), link_mbps=float(o.get("--link", 100)))
    print(f"{r['file']}: {r['frames']} frames in {r['duration_s']:.2f} s, {r['total_mbps']:.2f} Mbit/s average, "
          f"SV {r['sv_mbps']:.2f} Mbit/s ({r['sv_mbps'] / r['link_mbps']:.0%} of {r['link_mbps']:g} Mbit/s)")
    for v in r["vlans"]:
        print(f"  VLAN {v['vlan']:>8}: {v['avg_mbps']:8.2f} Mbit/s average, peak second {v['peak_mbps']:.2f}")
    for s in r["sv"]:
        print(f"  SV    {s['sv_id']:24s} {s['samples_per_s']:7.0f} samples/s  lost {s['lost_samples']}  "
              f"smpSynch {s['smp_synch']}  confRev {s['conf_rev']}")
    for g in r["goose"]:
        print(f"  GOOSE {g['gocb_ref']:40s} {g['frames']} frames, {g['st_changes']} changes, lost {g['lost_frames']}")
    for gm in r["ptp"]["grandmasters"]:
        print(f"  PTP grandmaster {gm['gm_identity']} clockClass {gm['clock_class']}")
    for m in r["mms"]:
        print(f"  MMS {m['client']} -> {m['server']}: {m['requests']} reports {m['reports']}")
    print(f"\nFindings: {r['counts']}")
    _print_findings(r["findings"])
    if o.get("--json"):
        with open(o["--json"], "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1, default=str)
    return 1 if r["counts"]["error"] else 0


def cmd_mms(argv: list[str]) -> int:
    import json

    from siprotec_toolkit.core import mms_compare
    from siprotec_toolkit.mms import browse
    from siprotec_toolkit.mms.client import Connection
    from siprotec_toolkit.mms.trace import Trace

    pos, o = _opts(argv, {"--no-quality"})
    if o.get("--open"):
        with open(o["--open"], encoding="utf-8") as f:
            snap = json.load(f)
    else:
        host = pos[0]
        trace = Trace()
        print(f"Reading {host} over MMS (read-only; uses one MMS client connection until done)")
        opt = browse.Options(quality="--no-quality" not in o,
                             domains=[x for x in o.get("--ld", "").split(",") if x])
        with Connection(host, int(o.get("--port", 102)), trace=trace) as c:
            snap = browse.survey(c, opt, progress=lambda m: print(f"  {m}"))
        if o.get("--trace"):
            trace.save_pcap(o["--trace"])
        if o.get("--json"):
            with open(o["--json"], "w", encoding="utf-8") as f:
                json.dump(snap, f, indent=1, default=str)
    idn = snap.get("identify", {})
    print(f"{snap.get('host')}: {idn.get('vendor', '')} {idn.get('model', '')} {idn.get('revision', '')}")
    for d in snap["domains"]:
        print(f"  {d['name']}: {len(d['lns'])} nodes, {len(d['variables'])} names, {len(d['datasets'])} datasets, "
              f"{len(d['control_blocks'])} control blocks, {len(d['quality'])} values not good")
    if o.get("--scd"):
        r = mms_compare.compare(snap, o["--scd"], o.get("--ied"))
        print(f"\nAgainst {r['ied']} in the SCD: {r['counts']}")
        _print_findings(r["findings"])
        return 1 if r["counts"]["error"] else 0
    return 0


def main(argv: list[str]) -> int:
    argv = list(argv)
    if argv[:1] == ["setup-ai"]:
        from siprotec_toolkit.agent import setup_ai
        return setup_ai.main(argv[1:])
    if argv[:1] == ["capture"] and len(argv) >= 2:
        return cmd_capture(argv[1:])
    if argv[:1] == ["mms"] and len(argv) >= 2:
        return cmd_mms(argv[1:])
    if argv[:1] == ["apply-review"] and len(argv) >= 2:
        cmd_apply_review(argv[1:])
        return 0
    if argv[:1] == ["diff87t"] and len(argv) >= 3:
        cmd_diff87t(argv[1:])
        return 0
    if len(argv) >= 3 and argv[0] == "station-diff":
        ren = [x for x in argv[3:] if "=" in x]
        return cmd_station_diff(argv[1], argv[2], ren)
    if len(argv) == 3 and argv[0] == "supervision":
        return cmd_supervision(argv[1], argv[2])
    if argv[:1] == ["derive"] and len(argv) >= 3:
        cmd_derive(argv[1:])
        return 0
    if argv[:1] == ["course"]:
        from siprotec_toolkit.courses import cli
        return cli.main(argv[1:])
    if argv[:1] == ["knowledge"] and len(argv) >= 2:
        return cmd_knowledge(argv[1:])
    if argv[:1] == ["manuals"] and len(argv) >= 3 and argv[1] in ("index", "search"):
        cmd_manuals(argv[1:])
        return 0
    if argv[:1] == ["dz5"] and len(argv) >= 2:
        cmd_dz5(argv[1:])
        return 0
    if argv[:1] == ["retrieve"]:
        return cmd_retrieve(argv[1:])
    if len(argv) >= 2 and argv[0] == "record":
        cmd_record(argv[1:])
    elif len(argv) == 3 and argv[0] == "diff":
        cmd_diff(argv[1], argv[2])
    elif len(argv) == 3 and argv[0] == "find":
        cmd_find(argv[1], argv[2])
    elif len(argv) == 2 and argv[0] == "scl":
        cmd_scl(argv[1])
    else:
        print(__doc__)
        return 2
    return 0


def _entry() -> None:
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    _entry()
