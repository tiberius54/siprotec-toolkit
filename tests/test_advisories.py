"""Security advisories: product and version matching, and the refresh from the public Siemens feed (made-up advisories)."""

import json
from datetime import date

import pytest

from siprotec_toolkit.knowledge import advisories as adv

BASE = "https://cert-portal.siemens.com/productcert/csaf/"


def csaf(num, products, *, status="known_affected", remedies=(), score=6.1, title="Made-up vulnerability", updated="2026-06-09"):
    """products: [(name, version range)]; remedies: [(category, text, [product index])]."""
    branches = [{"category": "product_name", "name": n, "branches": [
        {"category": "product_version_range", "name": v, "product": {"name": n, "product_id": str(i)}}]}
        for i, (n, v) in enumerate(products)]
    ids = [str(i) for i in range(len(products))]
    return {
        "document": {"title": f"SSA-{num}: {title}", "tracking": {"id": f"SSA-{num}", "current_release_date": updated + "T00:00:00Z"}},
        "product_tree": {"branches": [{"category": "vendor", "name": "Siemens", "branches": branches}]},
        "vulnerabilities": [{"cve": f"CVE-2026-{num}", "product_status": {status: ids},
                             "scores": [{"cvss_v3": {"baseScore": score}, "products": ids}],
                             "remediations": [{"category": c, "details": d, "product_ids": [str(p) for p in ps]}
                                              for c, d, ps in remedies]}],
    }


@pytest.mark.parametrize("expr,version,want", [
    ("vers:all/*", "V11.00", True),
    ("All versions", "V11.00", True),
    ("vers:intdot/<11.0", "V10.90", True),
    ("vers:intdot/<11.0", "V11.00", False),
    ("vers:intdot/>=7.80|<9.30", "V09.30.01", False),
    ("vers:intdot/>=7.80|<9.30", "V08.90", True),
    ("vers:intdot/>=7.80|<9.30", "V07.50", False),
    ("vers:all/<V9.65", "V09.64", True),
    ("< V8.83", "V8.80", True),
    ("<V5.5.4", "5.5.3", True),
    (">=V7.8<V8.0", "V07.90", True),
    ("vers:intdot/<5.10.1", "5.9.0", True),    # 10 is newer than 9
    ("vers:intdot/<5.10.1", "5.10.1", False),
    ("vers:intdot/<26.20", "V26.20", False),
    ("All versions < V9.14 HF2", "V9.14", None),            # hot fix level not in the version given
    ("All versions with U-Boot < V2016.05RS09", "V5.10", None),
    ("All versions < CPCI85 V5.30 (only with activated debug support)", "V5.20", None),
])
def test_version_ranges(expr, version, want):
    assert adv.version_affected(expr, version) is want


def test_two_separate_ranges():
    expr = "vers:intdot/>=7.80|<8.90|>=9.0|<9.30"
    assert [adv.version_affected(expr, v) for v in ("7.90", "8.95", "9.20", "9.30")] == [True, False, True, False]


def test_siprotec_one_digit_minor_means_tens():
    a = adv.parse_advisory(csaf(100005, [("SIPROTEC 5 7SX85 (CP300)", "vers:intdot/<9.40")]))
    assert adv.match("7SX85", "V9.5", [a]) == []  # V9.5 is V09.50, not V09.05


def test_unreadable_version_is_refused():
    with pytest.raises(ValueError):
        adv.version_affected("vers:intdot/<11.0", "latest")


@pytest.mark.parametrize("query,product,want", [
    ("7SX85", "SIPROTEC 5 7SX85 (CP300)", True),
    ("7sx85 CP300", "SIPROTEC 5 7SX85 (CP300)", True),
    ("7UT85 CP200", "SIPROTEC 5 7UT85 (CP300)", False),
    ("7SX8", "SIPROTEC 5 7SX85 (CP300)", False),
    ("7SX85", "SIPROTEC 5 relays with CPU variants CP300", None),  # family entry: a person has to decide
    ("RST2228", "RUGGEDCOM RST2228P", False),
    ("RST2228", "RUGGEDCOM RST2228", True),
    ("A8000", "CPCI85 Central Processing/Communication", True),
    ("CP-8050", "CPCI85 Central Processing/Communication", True),
    ("CP-8050", "SICORE Base system", False),
    ("S8000", "SICORE Base system", True),
    ("DIGSI 5", "DIGSI 5", True),
    ("DIGSI 5", "DIGSI 4", False),
])
def test_products(query, product, want):
    assert adv.product_matches(query, product) is want


def test_match_reports_fix_and_missing_fix():
    old = adv.parse_advisory(csaf(100001, [("SIPROTEC 5 7SX85 (CP300)", "vers:intdot/<11.0")],
                                  remedies=[("vendor_fix", "Update to V11.0 or later version", [0])]))
    open_ = adv.parse_advisory(csaf(100002, [("SIPROTEC 5 7SX85 (CP300)", "vers:all/*"), ("SIPROTEC 5 7UT85 (CP300)", "vers:all/*")],
                                    remedies=[("none_available", "Currently no fix is available", [0]),
                                              ("mitigation", "Use role based access control", [0]),
                                              ("mitigation", "Only for the other device", [1])], score=7.5))
    hits = adv.match("7SX85", "V10.00", [old, open_])
    assert [(h.id, h.status) for h in hits] == [("SSA-100002", "affected"), ("SSA-100001", "affected")]  # worst first
    assert hits[0].fixes == [] and hits[0].mitigations == ["Use role based access control"]
    assert hits[1].fixes == ["Update to V11.0 or later version"]
    assert hits[1].cves == ["CVE-2026-100001"] and hits[1].url.endswith("/html/ssa-100001.html")
    assert [h.id for h in adv.match("7SX85", "V11.00", [old, open_])] == ["SSA-100002"]


def test_undecided_products_are_shown_not_dropped():
    fam = adv.parse_advisory(csaf(100003, [("SIPROTEC 5 relays with CPU variants CP300", "< V8.80")]))
    inv = adv.parse_advisory(csaf(100004, [("SIPROTEC 5 7SX85 (CP300)", "vers:all/*")], status="under_investigation"))
    assert {(h.id, h.status) for h in adv.match("7SX85", "V08.70", [fam, inv])} == {("SSA-100003", "check"), ("SSA-100004", "check")}
    assert [h.id for h in adv.match("7SX85", "V09.00", [fam, inv])] == ["SSA-100004"]


class Site:
    """The feed and its documents, served from memory; records what was asked for."""

    def __init__(self, *docs):
        self.docs, self.asked, self.broken = {d["document"]["tracking"]["id"]: d for d in docs}, [], set()

    def __call__(self, url):
        self.asked.append(url)
        if url == adv.FEED:
            return json.dumps({"feed": {"updated": "2026-12-21T00:00:00Z", "entry": [
                {"id": i, "title": d["document"]["title"], "updated": d["document"]["tracking"]["current_release_date"],
                 "link": [{"rel": "self", "href": f"{BASE}{i.lower()}.json"}]} for i, d in self.docs.items()]}}).encode()
        ident = url.rsplit("/", 1)[1][:-5].upper()
        if ident in self.broken:
            raise OSError("timed out")
        return json.dumps(self.docs[ident]).encode()


def test_refresh_reads_every_advisory_and_keeps_our_products(tmp_path):
    site = Site(csaf(100001, [("SIPROTEC 5 7SX85 (CP300)", "vers:all/*"), ("SIMATIC S7-1500", "vers:all/*")],
                     title="Library flaw in Siemens Products"),  # nothing in the title says SIPROTEC
                csaf(100002, [("SIMATIC S7-1500", "vers:all/*")]))
    table = tmp_path / "advisories.json"
    result = adv.refresh(table, fetch=site, today=date(2026, 12, 29))
    assert (result.total, result.kept, result.failed) == (2, 1, [])
    data = adv.load(table)
    assert data.checked == "2026-12-29" and [a.id for a in data.advisories] == ["SSA-100001"]
    assert [r.product for r in data.advisories[0].rows] == ["SIPROTEC 5 7SX85 (CP300)"]


def test_second_refresh_only_fetches_changes(tmp_path):
    table = tmp_path / "advisories.json"
    a, b = csaf(100001, [("DIGSI 5", "vers:all/*")]), csaf(100002, [("SIMATIC S7-1500", "vers:all/*")])
    adv.refresh(table, fetch=Site(a, b))
    site = Site(csaf(100001, [("DIGSI 5", "vers:intdot/<11.0")], updated="2026-12-01"), b)
    adv.refresh(table, fetch=site)
    assert site.asked == [adv.FEED, BASE + "ssa-100001.json"]
    assert adv.load(table).advisories[0].rows[0].versions == "vers:intdot/<11.0"


def test_failed_download_is_reported_and_retried(tmp_path):
    table = tmp_path / "advisories.json"
    site = Site(csaf(100001, [("DIGSI 5", "vers:all/*")]), csaf(100002, [("DIGSI 5", "vers:all/*")]))
    site.broken = {"SSA-100002"}
    assert adv.refresh(table, fetch=site).failed == ["SSA-100002"]
    assert adv.load(table).failed == ["SSA-100002"]
    site.broken = set()
    assert adv.refresh(table, fetch=site).failed == []
    assert len(adv.load(table).advisories) == 2


def test_failed_update_keeps_the_old_copy(tmp_path):
    table = tmp_path / "advisories.json"
    adv.refresh(table, fetch=Site(csaf(100001, [("DIGSI 5", "vers:all/*")])))
    site = Site(csaf(100001, [("DIGSI 5", "vers:all/*")], updated="2026-12-01"))
    site.broken = {"SSA-100001"}
    adv.refresh(table, fetch=site)
    data = adv.load(table)
    assert len(data.advisories) == 1 and data.failed == ["SSA-100001"]


def test_links_to_other_hosts_are_not_followed(tmp_path):
    def fetch(url):
        assert url == adv.FEED
        return json.dumps({"feed": {"entry": [{"id": "SSA-1", "title": "t", "updated": "2026-01-01",
                                               "link": [{"rel": "self", "href": "https://example.com/a.json"}]}]}}).encode()
    assert adv.refresh(tmp_path / "t.json", fetch=fetch).failed == ["SSA-1"]


@pytest.fixture
def table(tmp_path, monkeypatch):
    p = tmp_path / "advisories.json"
    adv.refresh(p, fetch=Site(csaf(100001, [("SIPROTEC 5 7SX85 (CP300)", "vers:all/*")])), today=date(2026, 12, 29))
    monkeypatch.setenv("SIPROTEC_ADVISORIES", str(p))
    return p


def test_ai_tool(table, monkeypatch, tmp_path):
    from siprotec_toolkit.agent.registry import REGISTRY
    from siprotec_toolkit.agent import tools
    r = tools.security_advisories("7SX85", "V11.00")
    assert r["affected"] == 1 and r["advisories"][0]["id"] == "SSA-100001" and r["checked"] == "2026-12-29"
    assert REGISTRY["security_advisories"].tier == "read"
    monkeypatch.setenv("SIPROTEC_ADVISORIES", str(tmp_path / "none.json"))
    assert "refresh" in tools.security_advisories("7SX85", "V11.00")["error"]


def test_nothing_known_about_a_product_is_not_a_clean_result(table):
    from siprotec_toolkit.agent import tools
    assert "no advisory names" in tools.security_advisories("7XX99", "V11.00")["note"]


def test_old_table_is_flagged(table):
    assert adv.age_note(adv.load(table), date(2027, 1, 5)) == ""
    assert "38 days" in adv.age_note(adv.load(table), date(2027, 2, 5))


def test_command_line(table, capsys):
    from siprotec_toolkit.__main__ import main
    assert main(["knowledge", "advisories", "7SX85", "V11.00"]) == 0
    out = capsys.readouterr().out
    assert "1 affected" in out and "SSA-100001" in out and "no fix" in out
    assert main(["knowledge", "advisories"]) == 2
