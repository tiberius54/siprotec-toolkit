"""What each edition may contain, and the checks that enforce it.

mine      everything
team      blocked names replaced, internal facts labelled
customer  public items only; the build is refused otherwise

An item leaves an edition only when its `editions` list says so. An internal
item that nobody excluded is a refusal, not a silent cut, so a customer page
never loses content without someone deciding it.
"""

from __future__ import annotations

import copy
import html
import json
import re
from collections.abc import Iterator
from pathlib import Path

from siprotec_toolkit.courses.model import MARKED, Course, block_lists, iter_items
from siprotec_toolkit.knowledge import pack

EDITIONS = ("mine", "team", "customer")
SHINGLE = 7        # this many words in a row from an internal rule count as a leak,
SHINGLE_LETTERS = 26  # if they are more than a run of short words and numbers


def is_internal(item: dict) -> bool:
    if item.get("type") == "rule":
        e = pack.get(item["id"], share=False)
        return e is None or e.restricted
    return item.get("mark") != "public"


def _kept(item: dict, edition: str) -> bool:
    if item.get("type") == "note" and edition == "customer":
        return False                       # instructor notes never go to customers
    return edition in item.get("editions", EDITIONS)


def select(course: Course, edition: str) -> Course:
    """A copy of the course with the items this edition holds."""
    if edition not in EDITIONS:
        raise ValueError(f"edition must be one of {', '.join(EDITIONS)}")
    c = copy.deepcopy(course)
    for key in MARKED:
        if key in c.data:
            c.data[key] = [x for x in c.data[key] if _kept(x, edition)]
    for _, blocks in block_lists(c):
        blocks[:] = [b for b in blocks if _kept(b, edition)]
    return c


def problems(selected: Course, edition: str, names: dict[str, str] | None) -> list[str]:
    """Reasons to refuse this edition. `selected` comes from select()."""
    if edition == "mine":
        return []
    if names is None:
        return [f"the {edition} edition needs a blocked-names file (--names), even if it is an empty {{}}"]
    if edition == "team":
        return []
    out = []
    if selected.data.get("mark") != "public":
        out.append("course.json: title, summary and goals are not marked public")
    for lesson in selected.lessons:
        if lesson.get("mark") != "public":
            out.append(f"{lesson['id']}: title, summary and goals are not marked public")
    for where, item in iter_items(selected):
        if is_internal(item):
            why = "internal rule" if item.get("type") == "rule" else (
                "marked internal" if item.get("mark") == "internal" else "no mark, so treated as internal")
            out.append(f"{where}: {why}")
        if "steplog" in item and not item.get("approval"):
            out.append(f"{where}: DIGSI screenshots without a recorded approval")
        if item.get("type") == "figure" and item["kind"] != "own" and not item.get("approval"):
            out.append(f"{where}: {item['kind']} picture {item['src']} has no recorded approval")
    return out


def load_names(path: str | Path) -> dict[str, str]:
    """Blocked names and what replaces each in the team edition: {"Real name": "Station A"}."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) for k, v in doc.items()):
        raise ValueError(f"{path}: expected {{\"name\": \"replacement\", ...}}")
    return doc


def _name_re(name: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I)


def replace_names(value, names: dict[str, str]):
    """Replace blocked names in every string of a nested structure (longest name first)."""
    if isinstance(value, str):
        for k in sorted(names, key=len, reverse=True):
            value = _name_re(k).sub(lambda _m, v=names[k]: v, value)
        return value
    if isinstance(value, list):
        return [replace_names(v, names) for v in value]
    if isinstance(value, dict):
        return {k: replace_names(v, names) for k, v in value.items()}
    return value


def _strings(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _shingles(text: str) -> set[tuple[str, ...]]:
    w = _words(text)
    runs = (tuple(w[i:i + SHINGLE]) for i in range(len(w) - SHINGLE + 1))
    return {r for r in runs if sum(map(len, r)) >= SHINGLE_LETTERS}


def scan(texts: list[str], edition: str, names: dict[str, str]) -> list[str]:
    """Look for blocked names and internal knowledge in the finished page's text."""
    if edition == "mine":
        return []
    plain = [html.unescape(re.sub(r"<[^>]+>", " ", t)) for t in texts]
    out = [f"finished page contains the blocked name {n!r}" for n in names
           if any(_name_re(n).search(t) for t in (*texts, *plain))]
    if edition == "customer":
        page: set[tuple[str, ...]] = set()
        for t in plain:
            page |= _shingles(t)
        entries = pack.load(share=False)
        public: set[tuple[str, ...]] = set()
        for e in entries:
            if not e.restricted:
                public |= _shingles(f"{e.title}. {e.text}")
        for e in entries:
            hit = page & (_shingles(e.text) - public) if e.restricted else set()
            if hit:
                out.append(f"finished page repeats wording of the internal rule {e.id}: \"{' '.join(min(hit))}\"")
    return out


def page_texts(payload: dict, shell: str, svgs: list[str]) -> list[str]:
    """Everything a reader could find in the page as text."""
    return [*_strings(payload), shell, *svgs]
