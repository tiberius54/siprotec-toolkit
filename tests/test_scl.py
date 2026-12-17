from pathlib import Path

from siprotec_toolkit.core import scl_checks as sc
from siprotec_toolkit.formats import scl

SCD = Path(__file__).parent / "fixtures" / "scl" / "station.scd"


def test_load():
    d = scl.load(SCD)
    assert set(d.ieds) == {"PUB", "SUB"}
    g = d.cb("PUB", "LD1", "GCB1")
    assert g.kind == "GOOSE" and g.subscribers == ["SUB"] and g.address["APPID"] == "0001"
    assert len(d.extrefs) == 4 and sum(x.bound for x in d.extrefs) == 3


def test_subscriptions():
    assert sc.subscriptions(scl.load(SCD)) == {("SUB", "PUBLD1/LLN0.GCB1"): 2, ("SUB", "PUBMU/LLN0.SV1"): 1}


def test_checks():
    rules = sorted((i.rule, i.where) for i in sc.check(scl.load(SCD)))
    assert ("data_not_in_dataset", "SUB/CB1 wrong data") in rules
    assert ("subscriber_not_listed", "SUB/CB1 sv") in rules
    assert ("unbound_extref", "SUB/CB1 placeholder") in rules
    assert any(r == "duplicate_mac-address" for r, _ in rules)
    assert not any(w == "SUB/CB1 good" for _, w in rules)


def test_edition_from_schema_version(tmp_path):
    from siprotec_toolkit.formats import scl as s

    for attrs, ed in [('version="2007" revision="C" release="5"', "IEC 61850 Edition 2.1"),
                      ('version="2007" revision="B" release="4"', "IEC 61850 Edition 2.1"),
                      ('version="2007" revision="A"', "IEC 61850 Edition 2"),
                      ('', "")]:
        f = tmp_path / "x.scd"
        f.write_text(f'<SCL xmlns="http://www.iec.ch/61850/2003/SCL" {attrs}/>')
        assert s.load(f).edition == ed
