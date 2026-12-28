"""Load and check a course folder.

    <folder>/course.json          title, goals, lesson order, quiz, flashcards, glossary
    <folder>/lessons/*.json       one lesson each, a list of blocks
    <folder>/figures/             our own drawings (SVG)

Screenshots and other lab files are not in the repo: they are looked up in the
git-ignored media folder given at build time.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import jsonschema

from siprotec_toolkit.knowledge import pack

SCHEMA = json.loads(Path(__file__).with_name("course.schema.json").read_text(encoding="utf-8"))


class CourseError(ValueError):
    """The course folder is not usable; the message lists every problem."""


@dataclass
class Course:
    folder: Path
    data: dict              # course.json
    lessons: list[dict]     # written lessons, in order

    @property
    def id(self) -> str:
        return self.data["id"]


def _validate(doc: object, kind: str, where: str) -> list[str]:
    schema = {"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{kind}"}
    return [f"{where}: {'/'.join(map(str, e.absolute_path)) or 'file'}: {e.message}"
            for e in jsonschema.Draft202012Validator(schema).iter_errors(doc)]


def _read(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CourseError(f"{path} not found") from None
    except json.JSONDecodeError as e:
        raise CourseError(f"{path.name}: not valid JSON (line {e.lineno}: {e.msg})") from None


def _inside(folder: Path, name: str) -> Path:
    p = (folder / name).resolve()
    if not p.is_relative_to(folder.resolve()):
        raise CourseError(f"{name}: path leaves the course folder")
    return p


def load(folder: str | Path) -> Course:
    folder = Path(folder)
    data = _read(folder / "course.json")
    problems = _validate(data, "course", "course.json")
    if problems:
        raise CourseError("\n".join(problems))
    lessons = []
    for ref in data["lessons"]:
        if "file" not in ref:
            continue            # planned, not written yet
        lesson = _read(_inside(folder, ref["file"]))
        found = _validate(lesson, "lesson", ref["file"])
        problems += found
        if not found:
            lessons.append(lesson)
    problems += _references(data, lessons)
    if problems:
        raise CourseError("\n".join(problems))
    return Course(folder, data, lessons)


def _references(data: dict, lessons: list[dict]) -> list[str]:
    out = []
    ids = [x["id"] for x in lessons]
    out += [f"lesson id {i!r} used twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
    rules = {e.id for e in pack.load(share=False)}
    seen: set[str] = set()
    for lesson in lessons:
        for n, b in enumerate(lesson["blocks"], 1):
            where = f"{lesson['id']} block {n}"
            if b["type"] == "rule" and b["id"] not in rules:
                out.append(f"{where}: no knowledge entry {b['id']!r}")
            if b["type"] == "check" and b["answer"] >= len(b["options"]):
                out.append(f"{where}: answer {b['answer']} is not one of the options")
            if b["type"] == "takeaway":
                if b["id"] in seen:
                    out.append(f"{where}: takeaway id {b['id']!r} used twice")
                seen.add(b["id"])
    for key in ("quiz", "cards"):
        used = [x["id"] for x in data.get(key, [])]
        out += [f"{key} id {i!r} used twice" for i in sorted({i for i in used if used.count(i) > 1})]
    for q in data.get("quiz", []):
        if q["lesson"] not in ids:
            out.append(f"quiz {q['id']}: no lesson {q['lesson']!r}")
        if q["answer"] >= len(q["options"]):
            out.append(f"quiz {q['id']}: answer {q['answer']} is not one of the options")
    return out


def iter_items(course: Course) -> Iterator[tuple[str, dict]]:
    """Every item that carries a mark, with a readable location."""
    for lesson in course.lessons:
        for n, b in enumerate(lesson["blocks"], 1):
            yield f"{lesson['id']} block {n} ({b['type']})", b
    for key in ("quiz", "cards", "glossary"):
        for x in course.data.get(key, []):
            yield f"{key} {x.get('id') or x.get('term')}", x
