"""Build one offline HTML page from a course folder."""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

from siprotec_toolkit.core import network_load as nl
from siprotec_toolkit.courses import editions as ed
from siprotec_toolkit.courses.model import Course, CourseError, load
from siprotec_toolkit.knowledge import pack

HERE = Path(__file__).parent
MAX_WIDTH = 1600
LINK_MBPS = 100.0


class EditionRefused(CourseError):
    """This edition may not be published; the message lists every reason."""


@dataclass
class BuildResult:
    path: Path
    size: int
    pending: list[str] = field(default_factory=list)   # pictures not found, shown as pending


def golden() -> list[list]:
    """Load figures from core for the page's own check of its lab formula."""
    out = []
    for rate, asdus in ((4000, 1), (4000, 2), (4800, 1), (4800, 2), (12800, 8), (14400, 6), (15360, 8)):
        for ch, svid, vlan, prp in ((8, 10, True, True), (12, 15, True, True), (4, 17, False, True), (32, 34, True, False)):
            m = nl.sv_mbps(rate, asdus, ch, svid, vlan, prp)
            out.append([rate, asdus, ch, svid, vlan, prp, m, nl.streams_per_link(m, LINK_MBPS)])
    return out


def _find(name: str, course: Course, media: Path | None) -> Path | None:
    for base in (course.folder / "figures", media):
        if base is None:
            continue
        p = (base / name).resolve()
        if p.is_relative_to(base.resolve()) and p.is_file():
            return p
    return None


def _picture(path: Path, crop: list[int] | None) -> str:
    """Data URI. SVG as is; everything else re-encoded, which also drops metadata."""
    if path.suffix.lower() == ".svg":
        return "data:image/svg+xml;base64," + base64.b64encode(path.read_bytes()).decode()
    try:
        from PIL import Image
    except ImportError:
        raise CourseError("pictures need Pillow: pip install -e .[courses]") from None
    with Image.open(path) as im:
        im = im.convert("RGB")
        if crop:
            x, y, w, h = crop
            if w == 0 or h == 0 or x + w > im.width or y + h > im.height:
                raise CourseError(f"{path.name}: crop {crop} is outside the {im.width} x {im.height} picture")
            im = im.crop((x, y, x + w, y + h))
        if im.width > MAX_WIDTH:
            im = im.resize((MAX_WIDTH, round(im.height * MAX_WIDTH / im.width)))
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=82, method=4)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def _load_rows(b: dict) -> dict:
    """Turn a load_table block into a plain table with figures from core."""
    ch, svid = b.get("channels", 8), b.get("svid_len", 10)
    rows = []
    for rate, asdus in b["rates"]:
        m = nl.sv_mbps(rate, asdus, ch, svid)
        rows.append([f"{rate:,} Hz", str(asdus), str(nl.sv_frame_bytes(ch, asdus, svid)), f"{rate // asdus:,}",
                     f"{m:.2f}", str(nl.streams_per_link(m, LINK_MBPS))])
    return {**b, "type": "table", "rows": rows,
            "head": ["Sampling rate", "Samples per frame", "Bytes on the wire", "Frames per second",
                     "Mbit/s per stream", f"Streams within {nl.LINK_LIMIT:.0%}"]}


def _resolve(course: Course, media: Path | None, svgs: list[str], pending: list[str]) -> None:
    for lesson in course.lessons:
        for i, b in enumerate(lesson["blocks"]):
            if b["type"] == "rule":
                e = pack.get(b["id"], share=False)
                lesson["blocks"][i] = {**b, "title": e.title, "text": e.text, "cite": e.cite(),
                                       "mark": "internal" if e.restricted else "public"}
            elif b["type"] == "load_table":
                lesson["blocks"][i] = _load_rows(b)
            elif b["type"] == "figure":
                p = _find(b["src"], course, media)
                if p is None:
                    pending.append(b["src"])
                else:
                    b["data"] = _picture(p, b.get("crop"))
                    if p.suffix.lower() == ".svg":
                        svgs.append(p.read_text(encoding="utf-8"))


def _payload(course: Course, edition: str, today: dt.date) -> dict:
    written = {x["id"]: x for x in course.lessons}
    outline = []
    ids = iter(written)
    for ref in course.data["lessons"]:
        outline.append({"title": ref["title"], "id": next(ids) if "file" in ref else None})
    return {**{k: v for k, v in course.data.items() if k != "lessons"},
            "edition": edition, "built": today.isoformat(), "outline": outline, "lessons": course.lessons,
            "labs": {"golden": golden(), "link": LINK_MBPS, "limit": nl.LINK_LIMIT}}


def _script_json(value) -> str:
    """JSON that cannot end the script element it sits in."""
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _shell() -> dict[str, str]:
    return {n: (HERE / n).read_text(encoding="utf-8") for n in ("player.html", "player.css", "labs.js", "player.js")}


def build(folder: str | Path, edition: str, out: str | Path, *, media: str | Path | None = None,
          names: dict[str, str] | None = None, today: dt.date | None = None) -> BuildResult:
    """Write the page. Raises EditionRefused, and writes nothing, if the edition may not hold the content."""
    course = ed.select(load(folder), edition)
    found = ed.problems(course, edition, names)
    if found:
        raise EditionRefused("\n".join(found))
    names = names or {}
    svgs: list[str] = []
    pending: list[str] = []
    _resolve(course, Path(media) if media else None, svgs, pending)
    payload = _payload(course, edition, today or dt.date.today())
    if edition == "team":
        data = {k: payload.pop(k) for k in ("labs",)}
        payload = {**_without_pictures(payload, names), **data}
    if edition != "mine":                      # file names are for the author
        for lesson in payload["lessons"]:
            for b in lesson["blocks"]:
                b.pop("src", None)
                b.pop("approval", None)
    shell = _shell()
    # Data URIs are pictures; their text (SVG) is scanned from the source instead.
    visible = _drop_pictures(payload)
    found = ed.scan(ed.page_texts(visible, "\n".join(shell.values()), svgs), edition, names)
    if found:
        raise EditionRefused("\n".join(found))
    page = shell["player.html"]
    for mark, text in (("/*CSS*/", shell["player.css"]), ("/*LABS*/", shell["labs.js"]),
                       ("/*PLAYER*/", shell["player.js"]), ("/*COURSE*/", _script_json(payload))):
        page = page.replace(mark, text, 1)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return BuildResult(out, out.stat().st_size, pending)


def _drop_pictures(value):
    if isinstance(value, dict):
        return {k: _drop_pictures(v) for k, v in value.items() if k != "data"}
    if isinstance(value, list):
        return [_drop_pictures(v) for v in value]
    return value


def _without_pictures(payload: dict, names: dict[str, str]) -> dict:
    """Replace names everywhere except inside encoded pictures."""
    def walk(v):
        if isinstance(v, dict):
            return {k: (x if k in ("data", "id", "lesson") else walk(x)) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return ed.replace_names(v, names)
    return walk(payload)
