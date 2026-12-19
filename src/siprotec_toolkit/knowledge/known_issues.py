"""Known-issue check from the Siemens SIPROTEC 5 product information (PMS) list.

The PMS document lists functional limitations as blocks:

    ID: 284555                                  Area: transformer protection
    <title, one or two lines>
    Affected devices         7UT, 7UM
    Affected component       Firmware (FW)
    Affected releases        all before V08.90, V09.20 - V09.6x
    Prerequisite             ...
    Functional limitations   ...
    Remedy                   Firmware update to V09.70 or V08.90 ...

parse_text() turns the text of that document (pdftotext -layout, or pypdf in
layout mode) into Issue rows. The table is Siemens material, so build() writes
it to data/knowledge/known_issues.json (git-ignored); only this parser lives in
the repo.

match() answers "which issues may apply to this device type and version". It
only narrows the list by device type and release: the prerequisite (a setting,
a function in use) still has to be checked against the device's settings, so
every hit carries it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_TABLE = Path("data") / "knowledge" / "known_issues.json"
SOURCE = "PMS Product Information for SIPROTEC 5 devices"

FIELDS = {
    "Affected devices": "devices",
    "Affected device": "devices",
    "Affected component": "component",
    "Affected components": "component",
    "Affected releases": "releases",
    "Affected release": "releases",
    "Affected function": "function",
    "Prerequisite": "prerequisite",
    "Prerequisites": "prerequisite",
    "Functional limitations": "limitation",
    "Functional limitation": "limitation",
    "Description": "limitation",
    "Expected functionality": "expected",
    "Remedy": "remedy",
    "Workaround": "workaround",
    "Note": "note",
}

_ID = re.compile(r"^\s*ID:\s*(\d{4,7})\b\s*(?:Area:\s*(.*?))?\s*$")
_FIELD = re.compile(r"^\s{0,3}(" + "|".join(sorted(map(re.escape, FIELDS), key=len, reverse=True)) + r")(?:\s{2,}(.*))?$")
_NOISE = re.compile(r"^\s*(?:\w+ \d{1,2}, \d{4}\s+Restricted\s+\d+|Product Information for SIPROTEC 5 devices|"
                    r"\d+(?:\.\d+)+\s+\S.*)\s*$")
_VER = re.compile(r"V?\s?(\d{1,2})\.(\d?x|\d{1,2})", re.I)


@dataclass
class Issue:
    id: str
    area: str = ""
    title: str = ""
    devices: str = ""
    component: str = ""
    releases: str = ""
    function: str = ""
    prerequisite: str = ""
    limitation: str = ""
    expected: str = ""
    remedy: str = ""
    workaround: str = ""
    note: str = ""
    fixed_in: list[str] = field(default_factory=list)
    page: int | None = None


# ---------------------------------------------------------------- parsing

def parse_text(text: str) -> list[Issue]:
    """Issue blocks from the PMS text. The first copy of an ID wins (the document repeats some)."""
    issues: dict[str, Issue] = {}
    cur: Issue | None = None
    key = ""
    page = 1
    for raw in text.split("\n"):  # splitlines() would eat the form feeds that count pages
        page += raw.count("\f")
        line = raw.replace("\f", "").rstrip()
        m = _ID.match(line)
        if m:
            cur = None
            if m.group(1) not in issues:
                cur = Issue(id=m.group(1), area=(m.group(2) or "").strip(" -"), page=page)
                issues[cur.id] = cur
            key = "title"
            continue
        if cur is None:
            continue
        if not line.strip():
            if key == "title" and cur.title:
                key = "_title_done"
            continue
        if _NOISE.match(line):
            continue
        f = _FIELD.match(line)
        if f:
            key = FIELDS[f.group(1)]
            _append(cur, key, f.group(2) or "")
            continue
        if key in ("title", "_title_done") and not cur.devices:
            if key == "title":
                _append(cur, "title", line)
            continue
        if key and key not in ("title", "_title_done"):
            if line.startswith(" " * 6):  # continuation of the field value
                _append(cur, key, line)
            else:  # unknown text at the left margin ends the block
                cur, key = None, ""
    out = list(issues.values())
    for i in out:
        i.fixed_in = fixed_versions(i.remedy)
    return out


def _append(issue: Issue, key: str, text: str) -> None:
    text = " ".join(text.split())
    if not text:
        return
    old = getattr(issue, key)
    if old.endswith("-") and not old.endswith(" -"):
        setattr(issue, key, old[:-1] + text)  # word split across lines: "overfunc-" + "tion"
    else:
        setattr(issue, key, f"{old} {text}".strip())


def fixed_versions(remedy: str) -> list[str]:
    """Versions named as fixes in a remedy ("Firmware update to V09.70 or V08.90")."""
    short = len(remedy) < 40  # older chapters write just "with V07.00"
    if not short and not re.search(r"update|upgrade|remedied|fixed|corrected|solved|with V\d", remedy, re.I):
        return []
    found = []
    for m in re.finditer(r"V(\d{1,2})\.(\d{2})", remedy):
        v = f"V{int(m.group(1)):02d}.{m.group(2)}"
        if v not in found:
            found.append(v)
    return found


def pdf_text(path: str | Path) -> str:
    """Text of the PMS PDF, pages separated by form feeds. pdftotext -layout when installed, else pypdf."""
    path = Path(path)
    exe = shutil.which("pdftotext")
    if exe:
        return subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=True).stdout
    from pypdf import PdfReader  # optional dependency: pip install .[manuals]

    pages = []
    for page in PdfReader(str(path)).pages:
        try:
            pages.append(page.extract_text(extraction_mode="layout") or "")
        except Exception:
            pages.append("")
    return "\f".join(pages)


def build(sources: list[str | Path], table: str | Path = DEFAULT_TABLE) -> list[Issue]:
    """Parse one or more PMS documents (.pdf or extracted .txt) and write the table."""
    issues: dict[str, Issue] = {}
    for src in sources:
        src = Path(src)
        text = src.read_text(encoding="utf-8", errors="replace") if src.suffix.lower() == ".txt" else pdf_text(src)
        for i in parse_text(text):
            issues.setdefault(i.id, i)
    out = sorted(issues.values(), key=lambda i: int(i.id))
    table = Path(table)
    table.parent.mkdir(parents=True, exist_ok=True)
    table.write_text(json.dumps({"source": SOURCE, "restricted": True, "issues": [asdict(i) for i in out]},
                                indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def find_pms(start: Path | None = None) -> list[Path]:
    """PMS Part 1 PDF in a Resources folder next to or above the working directory (Part 2 has no issue list)."""
    start = start or Path.cwd()
    for base in (start, *start.parents):
        for folder in (base / "Resources", base / "data" / "Resources", base / "data" / "resources"):
            if folder.is_dir():
                found = [p for p in sorted(folder.glob("PMS*SIPROTEC5*Devices*.pdf"))
                         if not re.search(r"_2\.pdf$|part ?2", p.name, re.I)]
                if found:
                    return found[:1]
    return []


def default_table() -> Path:
    env = os.environ.get("SIPROTEC_KNOWN_ISSUES")
    if env:
        return Path(env)
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / DEFAULT_TABLE).is_file():
            return base / DEFAULT_TABLE
    return DEFAULT_TABLE


def load(table: str | Path | None = None) -> list[Issue]:
    p = Path(table) if table else default_table()
    if not p.is_file():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return [Issue(**i) for i in data.get("issues", [])]


# ---------------------------------------------------------------- versions

def parse_version(text: str) -> tuple[int, int] | None:
    """'V09.30.01', '9.30', 'V9.3' -> (9, 30). Two-digit minor as written in SIPROTEC releases."""
    m = re.search(r"V?\s?(\d{1,2})\.(\d{1,2})", text or "", re.I)
    if not m:
        return None
    minor = m.group(2)
    return int(m.group(1)), int(minor) * (10 if len(minor) == 1 else 1)


def _bound(text: str, upper: bool) -> tuple[int, int] | None:
    """One version in a release expression; 'V09.6x' is 9.60 as a lower bound and 9.69 as an upper one."""
    m = _VER.search(text)
    if not m:
        return None
    major, minor = int(m.group(1)), m.group(2).lower()
    if minor == "x":
        return (major, 99) if upper else (major, 0)
    if minor.endswith("x"):
        d = int(minor[0])
        return (major, d * 10 + 9) if upper else (major, d * 10)
    return major, int(minor) * (10 if len(minor) == 1 else 1)


def release_matches(releases: str, version: tuple[int, int]) -> bool | None:
    """True / False when the expression says, None when it cannot be read."""
    expr = releases.strip()
    if not expr:
        return None
    if re.fullmatch(r"all(?: versions| releases)?\.?", expr, re.I):
        return True
    answer: bool | None = False
    understood = False
    for part in re.split(r",|;|\band\b", expr):
        part = part.strip()
        if not part:
            continue
        low = part.lower()
        hi = _bound(part, upper=True)
        lo = _bound(part, upper=False)
        if hi is None:
            continue
        if re.search(r"\b(before|below|prior to|older than|<)\s*v?\d", low):
            understood, hit = True, version < lo
        elif re.search(r"\b(until|up to|incl\.?|inclusive|including|<=)\s*v?\d", low):
            understood, hit = True, version <= hi
        elif re.search(r"(and higher|and later|or higher|or later|onwards|>=)", low):
            understood, hit = True, version >= lo
        elif re.search(r"\d\s*(?:-|–|to)\s*v?\s?\d", low):
            pieces = re.split(r"\s*(?:-|–|\bto\b)\s*(?=v?\s?\d)", part, maxsplit=1, flags=re.I)
            if len(pieces) != 2:
                continue
            a, b = pieces
            lo_a, hi_b = _bound(a, upper=False), _bound(b, upper=True)
            if lo_a is None or hi_b is None:
                continue
            understood, hit = True, lo_a <= version <= hi_b
        else:
            understood, hit = True, lo <= version <= hi
        if hit:
            return True
    return answer if understood else None


def fixed_matches(fixed_in: list[str], version: tuple[int, int]) -> bool | None:
    """When no releases are listed: affected if below every fix of the same major line, and below the newest fix."""
    fixes = [v for v in (parse_version(f) for f in fixed_in) if v]
    if not fixes:
        return None
    if any(f[0] == version[0] and version >= f for f in fixes):
        return False
    return version < max(fixes)


# ---------------------------------------------------------------- devices

_CODE = re.compile(r"\b(\d[A-Z]{2}\d{0,3}x{0,2})\b")


def device_matches(devices: str, device_type: str) -> bool | None:
    """'7UT85' against 'Affected devices'. None when the text is a condition, not a list of types."""
    text = devices.strip()
    dt = device_type.upper().strip()
    if not text:
        return None
    low = text.lower()
    codes = _expand(text)
    if low.startswith("all") or low.startswith("every"):
        m = re.search(r"\bexcept\b(.*)", text, re.I)
        if m:
            return not any(_code_hit(c, dt) for c in _expand(m.group(1)))
        if re.fullmatch(r"(all|every)( siprotec ?5)?( devices?| device types| protection devices)?\.?", low):
            return True
        return True if not codes else (any(_code_hit(c, dt) for c in codes) or None)
    if codes:
        return any(_code_hit(c, dt) for c in codes)
    return None


def _expand(text: str) -> list[str]:
    """Device codes in text, with '7SA86 / 87' read as 7SA86 and 7SA87."""
    out: list[str] = []
    for m in re.finditer(r"(\d[A-Z]{2})(\d{0,3}x{0,2})((?:\s*/\s*\d{2,3})*)", text):
        out.append(m.group(1) + m.group(2))
        for extra in re.findall(r"\d{2,3}", m.group(3)):
            out.append(m.group(1) + extra)
    return out


def _code_hit(code: str, dt: str) -> bool:
    return dt.startswith(code.upper().rstrip("X"))


# ---------------------------------------------------------------- matching

@dataclass
class Hit:
    issue: Issue
    status: str  # "affected" | "check": device or release could not be decided from the text
    why: str


def match(device_type: str, version: str, issues: list[Issue] | None = None, words: str = "") -> list[Hit]:
    """Issues that may apply to a device type and firmware/configuration version.

    words narrows to issues whose text contains every word (for example "differential test")."""
    want = [w.lower() for w in words.split() if w]
    v = parse_version(version)
    if v is None:
        raise ValueError(f"can't read a version from {version!r}")
    hits = []
    for i in issues if issues is not None else load():
        if want:
            hay = " ".join((i.id, i.area, i.title, i.prerequisite, i.limitation, i.function)).lower()
            if not all(w in hay for w in want):
                continue
        dev = device_matches(i.devices, device_type)
        if dev is False:
            continue
        rel = release_matches(i.releases, v) if i.releases else None
        basis = f"releases: {i.releases}" if i.releases else ""
        if rel is None and (not i.releases or i.fixed_in):
            fx = fixed_matches(i.fixed_in, v)
            if fx is not None:
                rel, basis = fx, f"fixed in {', '.join(i.fixed_in)}"
        if rel is False:
            continue
        status = "affected" if (dev and rel) else "check"
        why = "; ".join(x for x in (f"devices: {i.devices}" if i.devices else "", basis or "release not stated") if x)
        hits.append(Hit(i, status, why))
    hits.sort(key=lambda h: (h.status != "affected", h.issue.area, int(h.issue.id)))
    return hits
