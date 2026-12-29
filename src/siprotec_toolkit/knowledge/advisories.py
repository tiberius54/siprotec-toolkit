"""Siemens ProductCERT security advisories that apply to a device and firmware version.

Siemens publishes every advisory as a machine-readable CSAF document, listed in
one public feed. refresh() reads them all, because a title such as
"... in Siemens Products" does not say that SICAM or SIPROTEC is affected, and
keeps the products this toolkit is about in data/knowledge/advisories.json.
Later runs fetch only what changed. The device you ask about is never sent
anywhere: match() works on the local table.

A hit means the product and version are in the affected range. Whether the
weakness matters also depends on the settings, the network and the mitigations
in place, so read the advisory before advising a customer.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

FEED = "https://cert-portal.siemens.com/productcert/csaf/ssa-feed-tlp-white.json"
_HOST = "https://cert-portal.siemens.com/"
DEFAULT_TABLE = Path("data") / "knowledge" / "advisories.json"
MAX_AGE_DAYS = 30

PRODUCTS = re.compile(r"SIPROTEC|DIGSI|SICAM|CPCI85|SICORE|SIGRA|Reyrolle|RUGGEDCOM|SCALANCE|SINEC|SITIPE|IEC 61850", re.I)

# Firmware names used in the advisories for the device a user would name (SSA-229470 lists them).
_ALIASES = {
    "A8000": ("CPCI85", "SICORE"), "CP8031": ("CPCI85",), "CP8050": ("CPCI85",), "EGS": ("CPCI85",),
    "CP8010": ("SICORE",), "CP8012": ("SICORE",), "S8000": ("SICORE",),
}


@dataclass
class Row:
    """One product and version range in an advisory."""
    product: str
    versions: str
    status: str = "affected"  # or "check": Siemens is still investigating
    cvss: float = 0.0
    cves: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    mitigations: list[str] = field(default_factory=list)


@dataclass
class Advisory:
    id: str
    title: str
    updated: str
    rows: list[Row] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"{_HOST}productcert/html/{self.id.lower()}.html"


@dataclass
class Table:
    checked: str = ""
    advisories: list[Advisory] = field(default_factory=list)
    seen: dict[str, str] = field(default_factory=dict)  # every advisory read -> its date, ours or not
    failed: list[str] = field(default_factory=list)


@dataclass
class Refresh:
    total: int
    kept: int
    fetched: int
    failed: list[str]


# ---------------------------------------------------------------- reading an advisory

def parse_advisory(doc: dict) -> Advisory:
    tracking = doc["document"]["tracking"]
    title = re.sub(r"^SSA-\d+:\s*", "", doc["document"]["title"])
    out = Advisory(tracking["id"], title, tracking["current_release_date"][:10])
    products: dict[str, tuple[str, str]] = {}
    _walk(doc.get("product_tree", {}).get("branches", []), "", products)
    rows: dict[str, Row] = {}
    for v in doc.get("vulnerabilities", []):
        for key, status in (("known_affected", "affected"), ("under_investigation", "check")):
            for pid in v.get("product_status", {}).get(key, []):
                name, versions = products.get(pid, ("", ""))
                if not PRODUCTS.search(name):
                    continue
                row = rows.setdefault(pid, Row(name, versions, status))
                if status == "affected":
                    row.status = status
                _append(row.cves, v.get("cve", ""))
                for s in v.get("scores", []):
                    if pid in s.get("products", []):
                        row.cvss = max(row.cvss, s.get("cvss_v3", {}).get("baseScore", 0.0))
                for r in v.get("remediations", []):
                    if pid in r.get("product_ids", []):
                        text = " ".join(re.sub(r"<[^>]+>", " ", r.get("details", "")).split())
                        if r["category"] == "vendor_fix":
                            _append(row.fixes, text)
                        elif r["category"] in ("mitigation", "workaround"):
                            _append(row.mitigations, text)
    out.rows = list(rows.values())
    return out


def _walk(branches: list[dict], name: str, products: dict[str, tuple[str, str]]) -> None:
    for b in branches:
        here = b["name"] if b.get("category") == "product_name" else name
        if "product" in b:
            versions = b["name"] if b.get("category", "").startswith("product_version") else ""
            products[b["product"]["product_id"]] = (here or b["product"]["name"], versions)
        _walk(b.get("branches", []), here, products)


def _append(items: list[str], text: str) -> None:
    if text and text not in items:
        items.append(text)


# ---------------------------------------------------------------- versions and products

def _parts(text: str, two_digit: bool) -> tuple[int, ...]:
    nums = text.split(".")
    if two_digit and len(nums) > 1 and len(nums[1]) == 1:
        nums[1] += "0"  # SIPROTEC 5 writes V9.5 for V09.50
    out = [int(n) for n in nums]
    while len(out) > 1 and out[-1] == 0:
        out.pop()  # 11.0 and 11.00.0 are the same release
    return tuple(out)


def version_affected(expr: str, version: str, two_digit: bool = False) -> bool | None:
    """Whether a version is in an advisory's range. None when the range names something else, such as a hot fix."""
    m = re.search(r"\d+(?:\.\d+)+", version or "")
    if not m:
        raise ValueError(f"can't read a version from {version!r}")
    v = _parts(m.group(), two_digit)
    text = re.sub(r"^vers:\w+/", "", expr.strip())
    if text == "*" or re.fullmatch(r"all versions", text, re.I):
        return True
    text = re.sub(r"^all versions\s*(?=[<>=])", "", text, flags=re.I)
    bound = re.compile(r"\s*\|?\s*(>=|<=|<|>|=)?\s*V?(\d+(?:\.\d+)*)(?![\w.])", re.I)
    pos, low, hit, found = 0, True, False, False
    while pos < len(text):
        b = bound.match(text, pos)
        if not b:
            return None
        op, n, pos, found = b.group(1) or "=", _parts(b.group(2), two_digit), b.end(), True
        if op in (">=", ">"):
            low = v >= n if op == ">=" else v > n
            if not re.match(r"\s*\|?\s*<", text[pos:]):  # no upper end
                hit = hit or low
        elif op == "=":
            hit = hit or v == n
        else:
            hit = hit or (low and (v < n if op == "<" else v <= n))
            low = True
    return hit if found else None


def product_matches(query: str, product: str) -> bool | None:
    """Every word of the query as a whole word of the product name. None: the entry covers SIPROTEC 5 as a family."""
    have = set(re.findall(r"\w+", product.upper()))
    words = re.findall(r"[\w-]+", query.upper())
    if not words:
        return False
    for w in words:
        names = _ALIASES.get(w.replace("-", ""), ())
        if not (set(w.split("-")) <= have or any(n in have for n in names)):
            break
    else:
        return True
    if re.match(r"\d[A-Z]{2}\d", words[0]) and re.search(r"SIPROTEC 5", product, re.I) \
            and not re.search(r"\b\d[A-Z]{2}\d", product):
        return None
    return False


# ---------------------------------------------------------------- matching

@dataclass
class Hit:
    id: str
    title: str
    updated: str
    url: str
    product: str
    versions: str
    status: str  # "affected" | "check"
    cvss: float
    cves: list[str]
    fixes: list[str]
    mitigations: list[str]


def match(product: str, version: str, advisories: list[Advisory]) -> list[Hit]:
    """Advisories for a product and version, worst first. "check" marks what the text leaves open."""
    hits = []
    for a in advisories:
        for r in a.rows:
            named = product_matches(product, r.product)
            if named is False:
                continue
            inside = version_affected(r.versions, version, bool(re.search("SIPROTEC|DIGSI", r.product, re.I)))
            if inside is False:
                continue
            status = "affected" if named and inside and r.status == "affected" else "check"
            hits.append(Hit(a.id, a.title, a.updated, a.url, r.product, r.versions, status, r.cvss,
                            r.cves, r.fixes, r.mitigations))
    hits.sort(key=lambda h: (h.status != "affected", -h.cvss, h.id, h.product))
    return hits


def names_product(product: str, advisories: list[Advisory]) -> bool:
    """False when no advisory names the product at all, which may just mean a misspelt name."""
    return any(product_matches(product, r.product) for a in advisories for r in a.rows)


# ---------------------------------------------------------------- local table

def default_table() -> Path:
    env = os.environ.get("SIPROTEC_ADVISORIES")
    if env:
        return Path(env)
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / DEFAULT_TABLE).is_file():
            return base / DEFAULT_TABLE
    return DEFAULT_TABLE


def load(table: str | Path | None = None) -> Table:
    p = Path(table) if table else default_table()
    if not p.is_file():
        return Table()
    d = json.loads(p.read_text(encoding="utf-8"))
    d["advisories"] = [Advisory(**{**a, "rows": [Row(**r) for r in a["rows"]]}) for a in d["advisories"]]
    return Table(**d)


def age_note(table: Table, today: date | None = None) -> str:
    days = ((today or date.today()) - date.fromisoformat(table.checked)).days
    return f"last checked {days} days ago; run: siprotec knowledge advisories --refresh" if days > MAX_AGE_DAYS else ""


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read()


def refresh(table: str | Path | None = None, *, fetch: Callable[[str], bytes] = _get, today: date | None = None) -> Refresh:
    """Bring the table up to date. An advisory that can't be read keeps its old entry and is listed as failed."""
    path = Path(table) if table else default_table()
    old = load(path)
    kept = {a.id: a for a in old.advisories}
    entries = json.loads(fetch(FEED))["feed"]["entry"]
    todo = [e for e in entries if old.seen.get(e["id"]) != e["updated"]]

    def read(e: dict) -> Advisory | None:
        try:
            url = next(k["href"] for k in e["link"] if k.get("rel") == "self")
            return parse_advisory(json.loads(fetch(url))) if url.startswith(_HOST) else None
        except (OSError, ValueError, KeyError, StopIteration):
            return None

    seen, failed = dict(old.seen), []
    with ThreadPoolExecutor(8) as pool:
        for e, a in zip(todo, pool.map(read, todo)):
            if a is None:
                failed.append(e["id"])
                continue
            seen[e["id"]] = e["updated"]
            kept.pop(e["id"], None)
            if a.rows:
                kept[e["id"]] = a
    new = Table((today or date.today()).isoformat(), sorted(kept.values(), key=lambda a: a.id), seen, sorted(failed))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(new), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return Refresh(len(entries), len(kept), len(todo) - len(failed), new.failed)
