from pathlib import Path

from siprotec_toolkit.core import supervision as sv
from siprotec_toolkit.formats import scl, teax

FIX = Path(__file__).parent / "fixtures"
SCD = FIX / "scl" / "station.scd"


def test_scd_refs_resolve_uid_and_flag_unsupervised_sv():
    refs = sv.scd_supervision(SCD)
    assert [(r.instance, r.ref) for r in refs] == [("ComSup/LGOS1", "PUBLD1/LLN0.GCB1"), ("ComSup/LSVS1", "")]
    found = sv.unsupervised(scl.load(SCD), refs)
    assert [(f.rule, f.where) for f in found] == [("unsupervised_subscription", "SUB")]
    assert "PUBMU/LLN0.SV1" in found[0].detail


def test_scd_diff_reports_cleared_reference_and_lost_subscription(tmp_path):
    after = tmp_path / "after.scd"
    text = SCD.read_text()
    text = text.replace("<Val>#UIDu-pub-ld1.GCB1</Val>", "<Val />")
    text = text.replace('srcCBName="SV1"/>', 'srcCBName=""/>')
    after.write_text(text)
    rules = [(f.severity, f.rule) for f in sv.scd_diff(SCD, after)]
    assert ("error", "supervision_cleared") in rules and ("error", "subscription_removed") in rules
    assert rules[0][0] == "error"
    assert sv.scd_diff(SCD, SCD) == [f for f in sv.scd_diff(SCD, SCD) if f.rule == "unsupervised_subscription"]


def test_teax_cleared(tmp_path):
    src = (FIX / "teax" / "device.teax").read_text()
    ref = ('<siprotec5:FunctionGroup applicationLibItemName="FGType_ComSupervision" displayName="Com. supervision" id="cs">'
           '<siprotec5:Function displayName="GOOSE supervis." applicationLibItemName="FNType_GOOSESupervision" id="g">'
           '<siprotec5:FunctionBlock displayName="Subscription 1"><siprotec5:Setting displayName="Ref. GOOSE CB" '
           'internalName="GoCBRef" type="GENERIC" visibleUniqueId="9.1.1"><siprotec5:Group index="1" value="PUBLD1/LLN0.GCB1" />'
           '</siprotec5:Setting></siprotec5:FunctionBlock></siprotec5:Function></siprotec5:FunctionGroup>')
    before = src.replace("</siprotec5:FunctionalApplication>", ref + "</siprotec5:FunctionalApplication>")
    (tmp_path / "a.teax").write_text(before)
    (tmp_path / "b.teax").write_text(before.replace('value="PUBLD1/LLN0.GCB1"', 'value=""'))
    a, b = teax.load(tmp_path / "a.teax"), teax.load(tmp_path / "b.teax")
    assert [r.ref for r in sv.teax_refs(a)] == ["PUBLD1/LLN0.GCB1"]
    f = sv.teax_cleared(a, b)
    assert [(x.severity, x.rule) for x in f] == [("error", "supervision_cleared")]
    assert sv.teax_cleared(a, a) == []


def test_scd_diff_with_rename_map_and_self_subscription(tmp_path):
    from siprotec_toolkit.core import scl_checks

    after = tmp_path / "after.scd"
    after.write_text(SCD.read_text().replace('name="PUB"', 'name="PUB2"').replace('iedName="PUB"', 'iedName="PUB2"'))
    plain = {f.rule for f in sv.scd_diff(SCD, after)}
    assert {"control_block_removed", "subscription_removed"} <= plain
    mapped = [f for f in sv.scd_diff(SCD, after, {"PUB": "PUB2"}) if f.rule != "unsupervised_subscription"]
    assert mapped == []
    # a stale binding: the subscriber renamed to the publisher's old name points at itself
    selfsub = tmp_path / "self.scd"
    selfsub.write_text(SCD.read_text().replace('name="PUB"', 'name="PUB2"').replace('name="SUB"', 'name="PUB"'))
    assert "self_subscription" in {i.rule for i in scl_checks.check(scl.load(selfsub))}
