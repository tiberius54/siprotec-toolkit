"""The knowledge pack: rules, limits, code tables and procedures with their source.

Each entry is written in our own words and names where it comes from
(document, Siemens entry ID, page or section). Checks, the web UI and AI tools
show the entry and its source, never the source document itself.

Entries live in two files next to this module:

    pack/public.json           from public standards and unrestricted documents
    pack/siemens_cleared.json  from Siemens documents marked Restricted that
                               Matthew's Siemens team cleared for our use

A share build (anything handed outside our own use, such as ASU or Google
training) must not carry the second file. load(share=True) or the
environment variable SIPROTEC_SHARE_BUILD=1 leaves it out, export() writes a
pack without it, and share_check() scans a folder before it is handed over.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

PACK_DIR = Path(__file__).with_name("pack")
PUBLIC = "public.json"
CLEARED = "siemens_cleared.json"
KINDS = ("rule", "limit", "code_table", "procedure", "fact")


@dataclass
class Source:
    doc: str
    entry_id: str = ""
    page: int | None = None
    section: str = ""


@dataclass
class Entry:
    id: str
    kind: str
    topic: str
    title: str
    text: str
    source: Source
    restricted: bool = False
    tags: list[str] = field(default_factory=list)
    check: str = ""          # toolkit check that enforces it, if any
    table: list[list[str]] = field(default_factory=list)  # code tables: header row first

    def cite(self) -> str:
        s = self.source
        bits = [s.doc]
        if s.entry_id:
            bits.append(f"entry {s.entry_id}")
        if s.section:
            bits.append(s.section)
        if s.page:
            bits.append(f"p. {s.page}")
        return ", ".join(bits)


def share_mode() -> bool:
    return os.environ.get("SIPROTEC_SHARE_BUILD", "").strip().lower() in ("1", "true", "yes")


def _read(path: Path, restricted: bool) -> list[Entry]:
    if not path.is_file():
        return []
    out = []
    for raw in json.loads(path.read_text(encoding="utf-8"))["entries"]:
        raw = dict(raw)
        src = Source(**raw.pop("source"))
        raw.setdefault("restricted", restricted)
        e = Entry(source=src, **raw)
        if e.kind not in KINDS:
            raise ValueError(f"{path.name}: {e.id} has unknown kind {e.kind!r}")
        out.append(e)
    return out


def load(share: bool | None = None, pack_dir: Path = PACK_DIR) -> list[Entry]:
    """All entries; in share mode only the unrestricted ones."""
    share = share_mode() if share is None else share
    entries = _read(pack_dir / PUBLIC, False)
    if not share:
        entries += _read(pack_dir / CLEARED, True)
    if share:
        entries = [e for e in entries if not e.restricted]
    ids = [e.id for e in entries]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ValueError(f"duplicate knowledge ids: {sorted(dup)}")
    return entries


def find(query: str = "", topic: str = "", kind: str = "", share: bool | None = None,
         entries: list[Entry] | None = None) -> list[Entry]:
    """Entries whose words contain every word of query, optionally narrowed by topic and kind."""
    words = [w.lower() for w in query.split() if w]
    out = []
    for e in entries if entries is not None else load(share):
        if topic and e.topic != topic:
            continue
        if kind and e.kind != kind:
            continue
        hay = " ".join([e.id, e.title, e.text, e.topic, " ".join(e.tags),
                        " ".join(" ".join(r) for r in e.table)]).lower()
        if all(w in hay for w in words):
            out.append(e)
    return out


def get(entry_id: str, share: bool | None = None) -> Entry | None:
    return next((e for e in load(share) if e.id == entry_id), None)


def as_dict(e: Entry) -> dict:
    d = asdict(e)
    d["cite"] = e.cite()
    return d


def export(path: str | Path, share: bool = True) -> int:
    """Write the pack as one JSON file. share=True (the default) leaves out restricted entries."""
    entries = load(share=share)
    Path(path).write_text(json.dumps({"share": share, "entries": [as_dict(e) for e in entries]},
                                     indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(entries)


_SHARE_BLOCK = (CLEARED, "known_issues.json", "manuals.db")


def share_check(folder: str | Path) -> list[str]:
    """Problems that should stop a folder from being shared outside our own use. Empty list = clean."""
    folder = Path(folder)
    problems = []
    for p in folder.rglob("*"):
        rel = p.relative_to(folder)
        if any(part in (".git", ".venv", "__pycache__", "node_modules") for part in rel.parts):
            continue
        if p.name in _SHARE_BLOCK:
            problems.append(f"{rel}: Siemens-cleared knowledge, internal use only")
        elif p.is_dir() and p.name == "data" and any(p.iterdir()):
            problems.append(f"{rel}/: real data folder (customer data, indexes)")
        elif p.suffix.lower() == ".pdf" and "resources" in str(rel).lower():
            problems.append(f"{rel}: source document")
    return sorted(set(problems))
