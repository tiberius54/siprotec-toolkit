import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from siprotec_toolkit.__main__ import main
from siprotec_toolkit.core import network_load as nl
from siprotec_toolkit.courses import build as cb
from siprotec_toolkit.courses import editions as ed
from siprotec_toolkit.courses import model
from siprotec_toolkit.knowledge import pack

ROOT = Path(__file__).parents[1]
PILOT = ROOT / "courses" / "process-bus-bay"


def make(tmp_path, blocks, **course):
    d = tmp_path / "c"
    (d / "figures").mkdir(parents=True, exist_ok=True)
    (d / "course.json").write_text(json.dumps({
        "schema_version": 1, "id": "t", "mark": "public", "title": "T", "summary": "S", "audience": "A", "goals": ["G"],
        "lessons": [{"title": "One", "file": "one.json"}, {"title": "Two"}], **course}), encoding="utf-8")
    (d / "one.json").write_text(json.dumps({
        "id": "one", "mark": "public", "title": "One", "summary": "S", "minutes": 5, "goals": ["G"], "blocks": blocks}), encoding="utf-8")
    return d


def payload(path):
    page = Path(path).read_text(encoding="utf-8")
    return json.loads(re.search(r'id="course">(.*?)</script>', page, re.S)[1])


TEXT = {"type": "text", "mark": "public", "md": "hello"}


# ---- format

def test_pilot_loads():
    c = model.load(PILOT)
    assert c.id == "process-bus-bay"
    assert len(c.data["lessons"]) == 8


@pytest.mark.parametrize("block,word", [
    ({"type": "rule", "id": "no.such.rule"}, "no.such.rule"),
    ({"type": "check", "q": "q", "options": ["a", "b"], "answer": 2, "why": "w"}, "answer 2"),
    ({"type": "video"}, "video"),
    ({"type": "text"}, "md"),
])
def test_bad_blocks_are_named(tmp_path, block, word):
    with pytest.raises(model.CourseError, match=re.escape(word)):
        model.load(make(tmp_path, [block]))


def test_lesson_path_cannot_leave_the_folder(tmp_path):
    with pytest.raises(model.CourseError, match="leaves"):
        model.load(make(tmp_path, [TEXT], lessons=[{"title": "x", "file": "../../x.json"}]))


# ---- editions

RESTRICTED = next(e for e in pack.load(share=False) if e.restricted)


@pytest.mark.parametrize("block,word", [
    ({**TEXT, "mark": "internal"}, "marked internal"),
    ({"type": "text", "md": "x"}, "no mark"),
    ({"type": "rule", "id": RESTRICTED.id, "mark": "public"}, "internal rule"),
    ({"type": "figure", "mark": "public", "kind": "digsi", "src": "a.png", "alt": "a", "caption": "c"}, "no recorded approval"),
])
def test_customer_refuses(tmp_path, block, word):
    out = tmp_path / "o.html"
    with pytest.raises(cb.EditionRefused, match=word):
        cb.build(make(tmp_path, [TEXT, block]), "customer", out, names={})
    assert not out.exists()
    cb.build(tmp_path / "c", "mine", out)
    cb.build(tmp_path / "c", "team", out, names={})


def test_customer_refuses_unmarked_quiz_and_course(tmp_path):
    q = {"id": "q", "lesson": "one", "q": "q", "options": ["a", "b"], "answer": 0, "why": "w"}
    with pytest.raises(cb.EditionRefused) as e:
        cb.build(make(tmp_path, [TEXT], quiz=[q], mark="internal"), "customer", tmp_path / "o.html", names={})
    assert "quiz q" in str(e.value) and "course.json" in str(e.value)


@pytest.mark.parametrize("edition", ["team", "customer"])
def test_names_file_is_required(tmp_path, edition):
    with pytest.raises(cb.EditionRefused, match="blocked-names"):
        cb.build(make(tmp_path, [TEXT]), edition, tmp_path / "o.html")


def test_excluded_blocks_and_notes_leave_the_page(tmp_path):
    d = make(tmp_path, [TEXT, {"type": "note", "mark": "public", "md": "TEACHERONLY"},
                        {"type": "text", "mark": "internal", "editions": ["mine", "team"], "md": "LABONLY"}])
    cb.build(d, "customer", tmp_path / "c.html", names={})
    page = (tmp_path / "c.html").read_text(encoding="utf-8")
    assert "TEACHERONLY" not in page and "LABONLY" not in page
    cb.build(d, "mine", tmp_path / "m.html")
    page = (tmp_path / "m.html").read_text(encoding="utf-8")
    assert "TEACHERONLY" in page and "LABONLY" in page


def test_names_replaced_for_team_and_refused_for_customer(tmp_path):
    d = make(tmp_path, [{**TEXT, "md": "At FOXHILL east, relay R-7."}])
    names = {"Foxhill": "Station A", "Foxhill East": "Bay 1"}
    cb.build(d, "team", tmp_path / "t.html", names=names)
    assert payload(tmp_path / "t.html")["lessons"][0]["blocks"][0]["md"] == "At Bay 1, relay R-7."
    with pytest.raises(cb.EditionRefused, match="Foxhill"):
        cb.build(d, "customer", tmp_path / "c.html", names=names)


@pytest.mark.parametrize("edition", ["team", "customer"])
def test_name_inside_a_drawing_is_found(tmp_path, edition):
    d = make(tmp_path, [{"type": "figure", "mark": "public", "kind": "own", "src": "a.svg", "alt": "a", "caption": "c"}])
    (d / "figures" / "a.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><text>Fox<tspan/>hill</text><text>FOXHILL</text></svg>")
    with pytest.raises(cb.EditionRefused, match="Foxhill"):
        cb.build(d, edition, tmp_path / "o.html", names={"Foxhill": "A"})


def test_internal_rule_retyped_as_public_is_found(tmp_path):
    with pytest.raises(cb.EditionRefused, match=re.escape(RESTRICTED.id)):
        cb.build(make(tmp_path, [{**TEXT, "md": "As we say: " + RESTRICTED.text}]), "customer", tmp_path / "o.html", names={})


# ---- page

def test_course_text_cannot_end_the_script(tmp_path):
    evil = "</script><script>alert(1)</script>"
    cb.build(make(tmp_path, [{**TEXT, "md": evil}]), "mine", tmp_path / "o.html")
    page = (tmp_path / "o.html").read_text(encoding="utf-8")
    assert "alert(1)</script>" not in page
    assert payload(tmp_path / "o.html")["lessons"][0]["blocks"][0]["md"] == evil


def test_pictures_are_cropped_compressed_and_missing_ones_pending(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    fig = {"type": "figure", "kind": "digsi", "alt": "a", "caption": "c"}
    d = make(tmp_path, [{**fig, "src": "a.png", "crop": [10, 20, 300, 100]}, {**fig, "src": "gone.png"}])
    media = tmp_path / "media"
    media.mkdir()
    Image.new("RGB", (3000, 400), "white").save(media / "a.png")
    r = cb.build(d, "mine", tmp_path / "o.html", media=media)
    assert r.pending == ["gone.png"]
    import base64
    import io
    blocks = payload(r.path)["lessons"][0]["blocks"]
    im = Image.open(io.BytesIO(base64.b64decode(blocks[0]["data"].split(",")[1])))
    assert im.size == (300, 100) and im.format == "WEBP"
    assert "data" not in blocks[1]


def test_pilot_customer_page_is_clean(tmp_path):
    r = cb.build(PILOT, "customer", tmp_path / "o.html", names={"PR01": "", "MU_PCB101": ""})
    p = payload(r.path)
    assert not r.pending
    items = [b for x in p["lessons"] for b in x["blocks"]] + p["quiz"] + p["cards"] + p["glossary"]
    assert items and all(b["mark"] == "public" for b in items)
    assert "approval" not in json.dumps(p) and ".svg" not in json.dumps(p)


def test_worked_example_matches_core():
    lesson = model.load(PILOT).lessons[0]
    ex = json.dumps(next(b for b in lesson["blocks"] if b["type"] == "example"), ensure_ascii=False)
    m = nl.sv_mbps(4800, 1, 8)
    assert f"{nl.sv_frame_bytes(8)} bytes" in ex and f"{m:.2f} Mbit/s" in ex
    assert f"{nl.streams_per_link(m)} streams fit" in ex and f"{10 * m:.0f} %" in ex


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_lab_formula_matches_core():
    cases = [[r, a, c, s, v, p] for r in (4000, 4800, 12800, 14400) for a in (1, 2, 8) for c in (1, 8, 32)
             for s in (1, 17, 34) for v in (True, False) for p in (True, False)]
    js = ("const L=require(process.argv[1]);const c=JSON.parse(process.argv[2]);"
          "console.log(JSON.stringify(c.map(x=>{const m=L.svMbps(...x);return [m,L.streamsPerLink(m,100,0.6)]})))")
    got = json.loads(subprocess.run(["node", "-e", js, str(cb.HERE / "labs.js"), json.dumps(cases)],
                                    capture_output=True, text=True, check=True).stdout)
    for case, (m, n) in zip(cases, got, strict=True):
        want = nl.sv_mbps(*case)
        assert m == pytest.approx(want, abs=1e-9)
        assert n == nl.streams_per_link(want)


# ---- command line

def test_cli(tmp_path, capsys):
    assert main(["course", "check", str(PILOT)]) == 0
    assert "1 of 8 lessons" in capsys.readouterr().out
    names = tmp_path / "n.json"
    names.write_text("{}")
    assert main(["course", "build", str(PILOT), "--edition", "customer", "--names", str(names), "--out", str(tmp_path / "o.html")]) == 0
    bad = make(tmp_path, [copy.deepcopy(TEXT), {"type": "text", "md": "x"}])
    assert main(["course", "build", str(bad), "--edition", "customer", "--names", str(names), "--out", str(tmp_path / "b.html")]) == 1
    assert "nothing written" in capsys.readouterr().out and not (tmp_path / "b.html").exists()
