"""Build one offline HTML page from a course folder."""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from siprotec_toolkit.capture import steplog
from siprotec_toolkit.core import capture_checks, test_mode
from siprotec_toolkit.core import network_load as nl
from siprotec_toolkit.courses import editions as ed
from siprotec_toolkit.courses.model import Course, CourseError, block_lists, inside, load
from siprotec_toolkit.formats import scl
from siprotec_toolkit.knowledge import pack

HERE = Path(__file__).parent
MAX_WIDTH = 1920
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


def golden_test_mode() -> list[list]:
    """Every combination of the test-mode lab, answered by core."""
    out = []
    flags = (None, False, True)
    for beh in test_mode.BEHAVIOUR:
        for sim in (False, True):
            for real in flags:
                for simulated in flags:
                    r = test_mode.receive(beh, sim, real, simulated)
                    out.append([beh, sim, real, simulated, r.source, r.data, r.acts, r.contact, r.sends])
    return out


def golden_sv() -> list[list]:
    return [[a, b, test_mode.sv_used(a, b)] for a in test_mode.BEHAVIOUR for b in test_mode.BEHAVIOUR]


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


def _capture(b: dict, course: Course, cache: dict) -> dict:
    """Turn a capture block into a table with what the toolkit reads from the capture and the station file."""
    key = (b["file"], b["scd"])
    if key not in cache:
        paths = [inside(course.folder, n) for n in key]
        for p in paths:
            if not p.is_file():
                raise CourseError(f"{p.name}: not found in the course folder")
        cache[key] = (capture_checks.analyze(paths[0], scd=paths[1]), scl.load(paths[1]))
    a, station = cache[key]
    show = b["show"]
    if show == "streams":
        head = ["Stream", "Type", "Frames", "Lost", "Revision", "Channels", "Sync", "Clock"]
        rows = [[s["sv_id"], "Sampled values", str(s["frames"]), str(s["lost_samples"]), _join(s["conf_rev"]), str(s["channels"]),
                 _join(sorted(s["smp_synch"])), _join(s["gm_identity"])] for s in a["sv"]]
        rows += [[g["gocb_ref"], "GOOSE", str(g["frames"]), str(g["lost_frames"]), _join(g["conf_rev"]), "", "", ""] for g in a["goose"]]
    elif show == "clock":
        head = ["Grandmaster", "Clock class", "Meaning"]
        rows = [[g["gm_identity"], _join(g["clock_class"]), _join(g["clock_class_text"])] for g in a["ptp"]["grandmasters"]]
    elif show == "station":
        head = ["Stream", "Type", "Revision"]
        rows = [[cb.app_id if cb.kind == "SMV" else cb.mms_ref, "Sampled values" if cb.kind == "SMV" else "GOOSE", cb.conf_rev]
                for cb in station.control_blocks if cb.kind in ("SMV", "GOOSE")]
    else:
        head = ["Severity", "Area", "Where", "Finding"]
        rows = [[f["severity"], f["area"], f["where"], re.sub(r" \(T[TG] \d+\)|, T[TG] \d+", "", f["detail"])] for f in a["findings"]]
    return {**{k: v for k, v in b.items() if k not in ("file", "scd", "show")}, "type": "table", "head": head, "rows": rows}


def _join(values) -> str:
    return ", ".join(map(str, values))


def _resolve(course: Course, media: Path | None, svgs: list[str], pending: list[str]) -> None:
    captures: dict = {}
    for _, blocks in block_lists(course):
        for i, b in enumerate(blocks):
            if b["type"] == "rule":
                e = pack.get(b["id"], share=False)
                blocks[i] = {**b, "title": e.title, "text": e.text, "cite": e.cite(), "table": e.table,
                             "mark": "internal" if e.restricted else "public"}
            elif b["type"] == "load_table":
                blocks[i] = _load_rows(b)
            elif b["type"] == "capture":
                blocks[i] = _capture(b, course, captures)
            elif b["type"] == "figure":
                p = _find(b["src"], course, media)
                if p is None:
                    pending.append(b["src"])
                else:
                    b["data"] = _picture(p, b.get("crop"))
                    if p.suffix.lower() == ".svg":
                        svgs.append(p.read_text(encoding="utf-8"))
    for w in course.data.get("walkthroughs", []):
        _walkthrough(w, course, media, pending)


def _walkthrough(w: dict, course: Course, media: Path | None, pending: list[str]) -> None:
    """Replace the step-log reference with chapters of steps and their pictures."""
    p = _find(w.pop("steplog"), course, media)
    crop, crops = w.pop("crop", None), w.pop("crops", {})
    w["chapters"] = []
    if p is None:
        pending.append(f"step log of walkthrough {w['id']}")
        return
    try:
        log = steplog.load(p)
    except (steplog.StepLogError, ValueError) as e:
        raise CourseError(f"walkthrough {w['id']}: {e}") from None
    for s in log["steps"]:
        stage = s.get("stage") or "Steps"
        if not w["chapters"] or w["chapters"][-1]["title"] != stage:
            w["chapters"].append({"title": stage, "steps": []})
        step = {"n": s["n"], "action": s["action"], "path": s.get("ui_path") or "", "why": s.get("why") or "", "notes": s.get("notes") or "",
                "changes": [[c["param"], *("" if c.get(k) is None else str(c[k]) for k in ("from", "to"))] for c in s.get("verified_changes") or []],
                "refs": [", ".join(x for x in (r["doc"], f"p. {r['page']}" if r.get("page") else "", r.get("section") or "") if x)
                         for r in s.get("manual_refs") or []]}
        name = (s.get("screens") or {}).get("after")
        shot = _find(name, course, p.parent) if name else None
        if shot:
            step["data"] = _picture(shot, crops.get(str(s["n"]), crop))
        else:
            pending.append(f"{w['id']} step {s['n']}")
        w["chapters"][-1]["steps"].append(step)


def _payload(course: Course, edition: str, today: dt.date) -> dict:
    written = {x["id"]: x for x in course.lessons}
    outline = []
    ids = iter(written)
    for ref in course.data["lessons"]:
        outline.append({"title": ref["title"], "id": next(ids) if "file" in ref else None})
    return {**{k: v for k, v in course.data.items() if k != "lessons"},
            "edition": edition, "built": today.isoformat(), "outline": outline, "lessons": course.lessons,
            "labs": {"golden": golden(), "link": LINK_MBPS, "limit": nl.LINK_LIMIT, "test": golden_test_mode(), "sv": golden_sv()}}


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
    for w in payload.get("walkthroughs", []):
        w.pop("approval", None)
    if edition != "mine":                      # file names are for the author
        for _, blocks in block_lists(Course(course.folder, payload, payload["lessons"])):
            for b in blocks:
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
