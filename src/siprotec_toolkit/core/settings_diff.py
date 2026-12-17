"""Compare settings between two TEA-X exports."""

from __future__ import annotations

from dataclasses import dataclass

from siprotec_toolkit.formats.teax import Setting, TeaX


@dataclass(frozen=True)
class Change:
    kind: str  # "changed", "added", "removed"
    key: str
    path: str
    name: str
    group: int | None
    before: str
    after: str


def diff(a: TeaX, b: TeaX) -> list[Change]:
    """Settings that differ from export a to export b, sorted by path."""
    ka, kb = a.by_key(), b.by_key()
    out: list[Change] = []
    for key in ka.keys() - kb.keys():
        s = ka[key]
        out.append(Change("removed", key, s.path, s.name, None, s.display(), ""))
    for key in kb.keys() - ka.keys():
        s = kb[key]
        out.append(Change("added", key, s.path, s.name, None, "", s.display()))
    for key in ka.keys() & kb.keys():
        sa, sb = ka[key], kb[key]
        for g in sorted(sa.values.keys() | sb.values.keys()):
            if sa.values.get(g) != sb.values.get(g):
                out.append(Change("changed", key, sb.path, sb.name, g, sa.display(g), sb.display(g)))
    return sorted(out, key=lambda c: (c.path, c.name, c.group or 0))


def duplicate_keys(doc: TeaX) -> list[str]:
    """Keys that appear more than once; a diff on them would be ambiguous."""
    seen: dict[str, int] = {}
    for s in doc.settings:
        seen[s.key] = seen.get(s.key, 0) + 1
    return sorted(k for k, n in seen.items() if n > 1)


def as_steps(changes: list[Change]) -> list[dict]:
    """Turn changes into step-log verified_changes entries."""
    return [
        {"param": f"{c.path} > {c.name}" + (f" [group {c.group}]" if c.group and c.group > 1 else ""),
         "from": c.before or None, "to": c.after or None}
        for c in changes
    ]


__all__ = ["Change", "Setting", "diff", "duplicate_keys", "as_steps"]
