"""Command line: python -m siprotec_toolkit <command> ...

  record <file.cfg> [...]     health check, phasors and event list per record
  dz5 <archive.dz5> [--record N ...]
                              what a DIGSI project archive holds; analyse its fault records without DIGSI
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
  manuals index <folder> [--db manuals.db]    index the manual PDFs page by page
  manuals search <words> [--db manuals.db]    pages that mention all the words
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


def main(argv: list[str]) -> int:
    argv = list(argv)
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
    if argv[:1] == ["manuals"] and len(argv) >= 3 and argv[1] in ("index", "search"):
        cmd_manuals(argv[1:])
        return 0
    if argv[:1] == ["dz5"] and len(argv) >= 2:
        cmd_dz5(argv[1:])
        return 0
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
