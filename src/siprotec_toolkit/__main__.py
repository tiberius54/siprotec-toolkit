"""Command line: python -m siprotec_toolkit <command> ...

  record <file.cfg> [...]     health check, phasors and event list per record
  diff <a.teax> <b.teax>      settings that differ between two exports
  find <file.teax> <text>     settings whose name or path contains text
  scl <file.scd>              IEDs, GOOSE/SV control blocks, subscriptions, station checks
"""

from __future__ import annotations

import sys
from collections import Counter

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.core import scl_checks as sc
from siprotec_toolkit.core import settings_diff as sd
from siprotec_toolkit.formats import comtrade, scl, teax

PHASE_CURRENT = (":I A", ":I B", ":I C")


def cmd_record(paths: list[str]) -> None:
    for p in paths:
        rec = comtrade.load(p)
        print(f"# {rec.header.get('Fault number', p)}  {rec.start}  trigger: {rec.header.get('Trigger name', '?')}")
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


def main(argv: list[str]) -> int:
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
