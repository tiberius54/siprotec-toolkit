"""Page-level search over the SIPROTEC and DIGSI manuals.

The manuals are Siemens documents, so they stay on the machine (default
index location data/manuals.db, git-ignored). Each PDF page becomes one row
in an SQLite FTS5 table, so a search returns the document, the printed
manual page, the section heading and a snippet, ready to drop into a step
log's manual_refs.

Large manuals are sometimes split into page-range files such as
"7SX82-85_V11_PDFpp2721-2760.pdf". Those are indexed as one document,
"7SX82-85 V11", with page numbers counted from the start of the full manual.

An optional sources.json next to the PDFs maps file names to links, for
example a Drive URL: {"7SX82-85_V11_PDFpp2721-2760.pdf": "https://..."}.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_DB = Path("data") / "manuals.db"


def default_db() -> Path:
    """Where the index is, whatever the working directory.

    An MCP client starts the server in its own folder, so the relative data/manuals.db finds nothing there.
    Order: $SIPROTEC_MANUALS_DB, then data/manuals.db in the working directory, then in any folder above this
    package (the repo root for an editable or .venv install)."""
    env = os.environ.get("SIPROTEC_MANUALS_DB")
    if env:
        return Path(env)
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / DEFAULT_DB).is_file():
            return base / DEFAULT_DB
    return DEFAULT_DB

_SPLIT = re.compile(r"^(?P<doc>.+?)[ _-]*PDFpp(?P<first>\d+)-(?P<last>\d+)$", re.I)
_HEADING = re.compile(r"^\s*(\d+(?:\.\d+){1,5})\s+([A-Z][^\n]{2,80})$", re.M)


@dataclass(frozen=True)
class Hit:
    doc: str
    page: int
    section: str
    snippet: str
    url: str
    file: str
    score: float

    def as_ref(self) -> dict:
        """A manual_refs entry for a step log."""
        ref: dict = {"doc": self.doc, "page": self.page}
        if self.section:
            ref["section"] = self.section
        if self.url:
            ref["url"] = self.url
        return ref


def doc_and_offset(pdf_name: str) -> tuple[str, int]:
    """Document title and page offset for a file name (offset 0 unless it is a page-range split)."""
    stem = Path(pdf_name).stem
    m = _SPLIT.match(stem)
    if m:
        return _tidy(m.group("doc")), int(m.group("first")) - 1
    return _tidy(stem), 0


def _tidy(stem: str) -> str:
    return re.sub(r"[_]+", " ", stem).strip(" -")


def connect(db: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS files(file TEXT PRIMARY KEY, doc TEXT, mtime REAL, pages INTEGER, url TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
            text, section, doc UNINDEXED, page UNINDEXED, file UNINDEXED, url UNINDEXED,
            tokenize = 'porter unicode61'
        );
        """
    )
    return con


def add_pages(con: sqlite3.Connection, file: str, doc: str, pages: Iterable[tuple[int, str]], url: str = "") -> int:
    """Index already-extracted text, one (page number, text) pair per page. Replaces the file's old rows."""
    con.execute("DELETE FROM pages WHERE file = ?", (file,))
    n = 0
    section = ""
    for page, text in pages:
        heads = _HEADING.findall(text)
        if heads:
            section = f"{heads[0][0]} {heads[0][1].strip()}"
        con.execute(
            "INSERT INTO pages(text, section, doc, page, file, url) VALUES (?,?,?,?,?,?)",
            (text, section, doc, page, file, url),
        )
        n += 1
    return n


def _pdf_pages(path: Path, offset: int) -> Iterable[tuple[int, str]]:
    from pypdf import PdfReader  # optional dependency: pip install .[manuals]

    reader = PdfReader(str(path))
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:  # a damaged page should not stop the whole manual
            text = ""
        yield offset + i + 1, text


def index_folder(folder: str | Path, db: str | Path = DEFAULT_DB, *, progress=print) -> dict[str, int]:
    """Index every PDF under folder. Files unchanged since the last run are skipped."""
    folder = Path(folder)
    sources_file = folder / "sources.json"
    sources = json.loads(sources_file.read_text(encoding="utf-8")) if sources_file.exists() else {}
    con = connect(db)
    done: dict[str, int] = {}
    for pdf in sorted(folder.rglob("*.pdf")):
        key = str(pdf.relative_to(folder))
        mtime = pdf.stat().st_mtime
        row = con.execute("SELECT mtime FROM files WHERE file = ?", (key,)).fetchone()
        if row and row[0] == mtime:
            continue
        doc, offset = doc_and_offset(pdf.name)
        url = sources.get(pdf.name, "")
        n = add_pages(con, key, doc, _pdf_pages(pdf, offset), url)
        con.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?)", (key, doc, mtime, n, url))
        con.commit()
        done[key] = n
        if progress:
            progress(f"  {doc}: {n} page(s) from {key}")
    con.close()
    return done


def _fts_query(text: str) -> str:
    """Plain words -> an FTS5 query: every word must appear; quoted phrases kept."""
    phrases = re.findall(r'"([^"]+)"', text)
    rest = re.sub(r'"[^"]+"', " ", text)
    words = [w for w in re.findall(r"[\w./-]+", rest) if len(w) > 1]
    terms = [f'"{p}"' for p in phrases] + [f'"{w}"' for w in words]
    return " AND ".join(terms)


def search(query: str, db: str | Path = DEFAULT_DB, *, limit: int = 5, doc: str = "") -> list[Hit]:
    """Best matching pages. doc narrows to documents whose title contains that text."""
    q = _fts_query(query)
    if not q or not Path(db).exists():
        return []
    con = connect(db)
    sql = (
        "SELECT doc, page, section, snippet(pages, 0, '[', ']', ' … ', 24), url, file, bm25(pages, 1.0, 4.0) "
        "FROM pages WHERE pages MATCH ?"
    )
    args: list = [q]
    if doc:
        sql += " AND doc LIKE ?"
        args.append(f"%{doc}%")
    sql += " ORDER BY bm25(pages, 1.0, 4.0) LIMIT ?"
    args.append(limit)
    try:
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    return [Hit(r[0], int(r[1]), r[2], " ".join(r[3].split()), r[4], r[5], float(r[6])) for r in rows]


def documents(db: str | Path = DEFAULT_DB) -> list[tuple[str, int]]:
    """(document, page count) for everything indexed."""
    if not Path(db).exists():
        return []
    con = connect(db)
    try:
        return con.execute("SELECT doc, SUM(pages) FROM files GROUP BY doc ORDER BY doc").fetchall()
    finally:
        con.close()


def search_any(query: str, db: str | Path = DEFAULT_DB, *, limit: int = 5, doc: str = "") -> list[Hit]:
    """Like search, but when every word together finds nothing, rank pages by any of the words."""
    hits = search(query, db, limit=limit, doc=doc)
    if hits or not Path(db).exists():
        return hits
    words = [w for w in re.findall(r"[\w./-]+", query) if len(w) > 2]
    if len(words) < 2:
        return []
    con = connect(db)
    q = " OR ".join(f'"{w}"' for w in words)
    sql = ("SELECT doc, page, section, snippet(pages, 0, '[', ']', ' … ', 24), url, file, bm25(pages, 1.0, 4.0) "
           "FROM pages WHERE pages MATCH ?" + (" AND doc LIKE ?" if doc else "") +
           " ORDER BY bm25(pages, 1.0, 4.0) LIMIT ?")
    args: list = [q] + ([f"%{doc}%"] if doc else []) + [limit]
    try:
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    return [Hit(r[0], int(r[1]), r[2], " ".join(r[3].split()), r[4], r[5], float(r[6])) for r in rows]


def ref_finder(db: str | Path = DEFAULT_DB, device_type: str = "", per_step: int = 1):
    """A callback for core.derive: (query, "device" | "digsi") -> manual_refs.

    "device" prefers the device manual (title containing e.g. "7SX8" for a
    7SX85), "digsi" prefers a DIGSI 5 manual or help; either falls back to
    any document.
    """
    family = device_type[:4]

    def find(query: str, prefer: str) -> list[dict]:
        order = [family, "DIGSI", ""] if prefer == "device" else ["DIGSI", family, ""]
        for d in order:
            hits = search_any(query, db, limit=per_step, doc=d)
            if hits:
                return [h.as_ref() for h in hits]
        return []

    return find
