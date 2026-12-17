import json

import pytest

from siprotec_toolkit.knowledge import manuals

canvas = pytest.importorskip("reportlab.pdfgen.canvas")
pytest.importorskip("pypdf")


def _pdf(path, pages):
    c = canvas.Canvas(str(path))
    for lines in pages:
        y = 800
        for line in lines:
            c.drawString(50, y, line)
            y -= 16
        c.showPage()
    c.save()


def test_doc_and_offset():
    assert manuals.doc_and_offset("7SX82-85_V11_PDFpp2721-2760.pdf") == ("7SX82-85 V11", 2720)
    assert manuals.doc_and_offset("DIGSI5_Onlinehelp_enUS.pdf") == ("DIGSI5 Onlinehelp enUS", 0)


@pytest.fixture
def db(tmp_path):
    folder = tmp_path / "pdfs"
    folder.mkdir()
    _pdf(folder / "7SX82-85_V11_PDFpp101-102.pdf", [
        ["6.12 Overcurrent Protection, Phases", "The threshold value sets the pickup of the stage."],
        ["Operate delay of the definite-time stage."],
    ])
    _pdf(folder / "DIGSI5_Manual.pdf", [["4.3 Information Routing", "Route signals to the fault log."]])
    (folder / "sources.json").write_text(json.dumps({"DIGSI5_Manual.pdf": "https://example.invalid/digsi"}))
    out = tmp_path / "m.db"
    done = manuals.index_folder(folder, out, progress=None)
    assert len(done) == 2
    assert manuals.index_folder(folder, out, progress=None) == {}  # unchanged files skipped
    return out


def test_search_pages_sections_and_links(db):
    h = manuals.search("threshold pickup", db)[0]
    assert (h.doc, h.page, h.section) == ("7SX82-85 V11", 101, "6.12 Overcurrent Protection, Phases")
    nxt = manuals.search("operate delay", db)[0]
    assert nxt.page == 102 and nxt.section == "6.12 Overcurrent Protection, Phases"  # heading carries over
    r = manuals.search("fault log", db, doc="DIGSI")[0]
    assert r.as_ref() == {"doc": "DIGSI5 Manual", "page": 1, "section": "4.3 Information Routing",
                          "url": "https://example.invalid/digsi"}
    assert manuals.search("threshold", db, doc="DIGSI") == []


def test_search_any_falls_back_to_any_word(db):
    assert manuals.search("threshold nonexistentword", db) == []
    assert manuals.search_any("threshold nonexistentword", db)[0].page == 101


def test_ref_finder_prefers_device_manual(db):
    find = manuals.ref_finder(db, "7SX85")
    assert find("overcurrent protection phases", "device")[0]["doc"] == "7SX82-85 V11"
    assert find("information routing", "digsi")[0]["doc"] == "DIGSI5 Manual"
    assert manuals.ref_finder(db.parent / "missing.db", "7SX85")("x y", "device") == []
