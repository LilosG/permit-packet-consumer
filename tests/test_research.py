"""tools/research.py: only quotes found word for word on the fetched page and confirmed by the check are kept."""
import importlib.util
from pathlib import Path

import yaml

SPEC = importlib.util.spec_from_file_location("research", Path(__file__).resolve().parent.parent / "tools" / "research.py")
rs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rs)

PAGE = ("Electrical Permits. A homeowner may obtain an electrical permit for work on a single-family dwelling they own "
        "and occupy. An electrical permit is required to install an electric vehicle charging station. Plans are not "
        "required for residential electrical service upgrades up to 200 amps. The City enforces the 2023 National "
        "Electrical Code effective January 1, 2025.")
URL = "https://www.example-city.gov/electrical-permits"


def test_parse_json_accepts_fenced_and_plain_replies():
    assert rs.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert rs.parse_json('Sure: {"b": [2]} done') == {"b": [2]}
    assert rs.parse_json("no json here") == {}


def test_official_sources_are_decided_in_code():
    houston = frozenset({"houstonpermittingcenter.org"})
    assert rs.official("https://www.houstonpermittingcenter.org/hpwcode1056", houston)
    assert not rs.official("https://www.houstonpermittingcenter.org/hpwcode1056")  # not that city's domain
    assert rs.official("https://www.plano.gov/692/Building-Inspections")
    assert rs.official("https://codelibrary.amlegal.com/codes/ftworth/latest/overview")
    assert rs.official("https://library.municode.com/fl/tampa/codes/code_of_ordinances")
    assert not rs.official("https://www.nfpa.org/education-and-research/codes-adoption")
    assert not rs.official("https://corpuslaw.us/city/AZ-MESA/ordinances/4-1-4-permits")  # third party, not .gov
    assert rs.official("https://www.cityofexample.tx.us/permits")  # government .us pattern
    assert rs.official("https://example-city.org/permits", frozenset({"example-city.org"}))
    assert not rs.official("https://permitmint.com/permits/texas/dallas/ev_charger/")
    assert not rs.official("https://www.google.com/search?q=permit")
    assert not rs.official("https://search.houstontx.gov/texis/search/x")


def test_gaps_lists_only_what_is_not_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "VERIFIED", tmp_path)
    (tmp_path / "x-city.json").write_text(
        '{"who_may_file": {"ok": true, "owner_may_file": true}, "code_edition": {"ok": true},'
        ' "jobs": {"ev_charger": {"permit_required": {"ok": true, "value": "yes"},'
        ' "plans_required_single_family": {"ok": true, "value": "unknown"}}}}')
    missing = rs.gaps("x-city")
    assert "who_may_file" not in missing and "code_edition" not in missing
    assert "ev_charger.permit_required" not in missing and "ev_charger.plans_required" in missing
    assert "generator.permit_required" in missing
    assert len(rs.gaps("never-researched")) == 2 + 2 * len(rs.JOBS)


def test_evidence_file_matches_the_importer_schema():
    doc = rs.to_evidence("x-city", "X", "CA", [
        ("who_may_file", {"value": True, "conditions": "owner-occupied", "quote": "q1  text", "url": URL}),
        ("code_edition", {"value": "2023 NEC", "effective_date": "2025-01-01", "quote": "q2", "url": URL}),
        ("ev_charger.plans_required", {"value": "No", "conditions": "none", "quote": "q3", "url": URL}),
    ])
    assert doc["who_may_file"] == {"owner_may_file": True, "conditions": "owner-occupied", "quote": "q1 text", "url": URL}
    assert doc["code_edition"]["value"] == "2023 NEC"
    assert doc["jobs"]["ev_charger"]["plans_required_single_family"]["value"] == "no"


def test_a_city_run_keeps_only_verified_and_supported_quotes(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "EVIDENCE", tmp_path)
    monkeypatch.setattr(rs, "ROOT", tmp_path)
    monkeypatch.setattr(rs, "gaps", lambda key: ["who_may_file", "code_edition", "ev_charger.permit_required",
                                                  "service_upgrade.plans_required", "generator.plans_required"])
    monkeypatch.setattr(rs, "find_pages", lambda *a, **k: [URL])
    monkeypatch.setattr(rs, "fetch", lambda url: PAGE)
    monkeypatch.setattr(rs, "fetch_in_browser", lambda urls: {})
    monkeypatch.setattr(rs, "crawl_links", lambda url, domains, limit=15: [])
    monkeypatch.setattr(rs, "extract", lambda *a, **k: {"facts": [
        {"fact": "who_may_file", "value": True, "conditions": "owner-occupied",
         "quote": "A homeowner may obtain an electrical permit for work on a single-family dwelling they own and occupy.",
         "url": URL},
        {"fact": "ev_charger.permit_required", "value": "yes",
         "quote": "An electrical permit is required to install an electric vehicle charging station.", "url": URL},
        {"fact": "service_upgrade.plans_required", "value": "no",
         "quote": "Plans are not required for residential electrical service upgrades up to 200 amps.", "url": URL},
        {"fact": "generator.plans_required", "value": "yes",            # invented: not on the page
         "quote": "Plans are required for all standby generators in the city.", "url": URL},
        {"fact": "code_edition", "value": "2023 NEC",                    # on the page, but the check rejects it
         "quote": "The City enforces the 2023 National Electrical Code effective January 1, 2025.", "url": URL},
    ]})
    seen_context = []
    monkeypatch.setattr(rs, "judge", lambda model, city, fact, item, context="":
                        (seen_context.append(context) or fact != "code_edition", "test"))

    result = rs.research_city("san-diego-ca", "m", "j")

    found = {a[0] for a in result["accepted"]}
    assert found == {"who_may_file", "ev_charger.permit_required", "service_upgrade.plans_required"}
    reasons = dict(result["rejected"])
    assert "word for word" in reasons["generator.plans_required"]
    assert "check failed" in reasons["code_edition"]
    written = yaml.safe_load((tmp_path / result["file"]).read_text())
    assert written["jurisdiction_key"] == "san-diego-ca"
    assert written["who_may_file"]["owner_may_file"] is True
    assert "generator" not in written["jobs"]
    assert all("Electrical Permits" in c for c in seen_context)  # the check sees the page around the quote


def test_context_around_finds_the_quote_in_the_page():
    quote = "Plans are not required for residential electrical service upgrades up to 200 amps."
    around = rs.context_around(PAGE, quote, chars=40)
    assert quote in around and len(around) < len(PAGE)
    assert rs.context_around(PAGE, "words that are not on the page at all") == ""


def test_pages_are_ranked_per_group():
    pages = {"https://a.gov/solar": "solar photovoltaic battery storage permit " * 5,
             "https://a.gov/owner": "homeowner affidavit owner occupied " * 5}
    assert list(rs.rank_pages(pages, rs.GROUP_WORDS["generator_and_solar"]))[0] == "https://a.gov/solar"
    assert list(rs.rank_pages(pages, rs.GROUP_WORDS["filing_and_code"]))[0] == "https://a.gov/owner"


def test_every_fact_is_in_exactly_one_group():
    grouped = [f for facts in rs.GROUPS.values() for f in facts]
    assert sorted(grouped) == sorted(rs.gaps("never-researched")) and len(grouped) == len(set(grouped))


def test_the_importer_verifies_what_the_research_tool_writes():
    spec = importlib.util.spec_from_file_location("ie", Path(__file__).resolve().parent.parent / "tools" / "import_evidence.py")
    ie = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ie)
    doc = rs.to_evidence("x-city", "X", "CA", [
        ("who_may_file", {"value": True, "conditions": "none", "url": URL,
                          "quote": "A homeowner may obtain an electrical permit for work on a single-family dwelling"}),
        ("service_upgrade.plans_required", {"value": "no", "conditions": "up to 200 A", "url": URL,
                                            "quote": "Plans are not required for residential electrical service upgrades"}),
    ])
    doc["jobs"] = ie.resolve_same_as(doc["jobs"])
    stats = {"seen": set(), "good": set(), "rewrites": set()}
    ie.verify_file(doc, [URL], {URL: {"text": ie.normalize(PAGE), "error": ""}}, stats)
    assert doc["who_may_file"]["ok"] is True
    assert doc["jobs"]["service_upgrade"]["plans_required_single_family"]["ok"] is True
    assert ie.known_value(doc["jobs"]["service_upgrade"]["plans_required_single_family"])


def gate(fact, quote, value="yes"):
    return rs.quote_gate(fact, {"quote": quote, "value": value})


def test_generic_and_off_topic_quotes_are_rejected_by_the_gate():
    # real quotes the model offered for Plano and Orlando that must never count
    assert gate("generator.permit_required", "Electrical work. (Repair work such as replacing switches, plugs and ballasts is exempt).")
    assert gate("solar_storage.permit_required", "Electrical work. (Repair work such as replacing switches, plugs and ballasts is exempt).")
    assert gate("service_upgrade.permit_required", "A homeowner may personally install electrical conductors or equipment within his place of residence if the owner applies for and receives a permit")
    assert gate("subpanel.permit_required", "A homeowner may personally install electrical conductors or equipment within his place of residence if the owner applies for and receives a permit")
    assert gate("service_upgrade.permit_required", "ELE ELE ELE Sewer Disconnect Fee Electrical Board of Appeal Application Change of Service")
    assert gate("subpanel.plans_required", "Electrical Plans: Any electrical system requiring an aggregate service capacity greater than 400 amperes, or the value of work exceeds", "depends")


def test_specific_quotes_pass_the_gate():
    assert not gate("generator.plans_required", "Generators Site Plan Location and Dimensions: Plan indicating location of proposed generator and all dimensions to property lines", "yes")
    assert not gate("service_upgrade.plans_required", "Electrical Plans: Any electrical system requiring an aggregate service capacity greater than 400 amperes, or the value of work exceeds", "depends")
    assert not gate("ev_charger.permit_required", "A permit is required to install an electric vehicle charging station at a one- or two-family dwelling.")
    assert not gate("who_may_file", "Homeowners may obtain permits for their private residence without being registered, however a contractor must be licensed.", True)
    assert not gate("code_edition", "The 2023 Edition of the National Electrical Code, as published by NFPA, is hereby adopted as the electrical code.", "2023 NEC")
    assert gate("code_edition", "The National Electrical Code as published by NFPA is hereby adopted as the electrical code of the city.", "2023 NEC")


def test_a_run_that_finds_nothing_removes_an_older_file(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "EVIDENCE", tmp_path)
    monkeypatch.setattr(rs, "gaps", lambda key: ["generator.permit_required"])
    monkeypatch.setattr(rs, "find_pages", lambda *a, **k: [URL])
    monkeypatch.setattr(rs, "fetch", lambda url: PAGE)
    monkeypatch.setattr(rs, "fetch_in_browser", lambda urls: {})
    monkeypatch.setattr(rs, "crawl_links", lambda url, domains, limit=15: [])
    monkeypatch.setattr(rs, "extract", lambda *a, **k: {"facts": [
        {"fact": "generator.permit_required", "value": "yes", "url": URL,
         "quote": "An electrical permit is required to install an electric vehicle charging station."}]})
    old = tmp_path / f"san-diego-ca.auto-{rs.TODAY}.yaml"
    old.write_text("jurisdiction_key: san-diego-ca\n")
    result = rs.research_city("san-diego-ca", "m", "j")
    assert result["accepted"] == [] and not old.exists()
    assert "not specific enough" in dict(result["rejected"])["generator.permit_required"]


def test_scanned_pdf_falls_back_to_ocr_when_pdftotext_is_empty(monkeypatch):
    class _Done:
        stdout = b""
    monkeypatch.setattr(rs.subprocess, "run", lambda *a, **k: _Done())
    monkeypatch.setattr(rs, "_ocr_pdf_text", lambda path: "Electrical permits are required for EV chargers " * 15)
    out = rs.page_text(b"%PDF-1.4 scanned-image-only", "application/pdf")
    assert "Electrical permits are required for EV chargers" in out


def test_import_and_ship_does_not_auto_merge_by_default(monkeypatch, tmp_path):
    cmds = []
    monkeypatch.setattr(rs, "run", lambda cmd: cmds.append(cmd))
    monkeypatch.setattr(rs, "pin_last_verified", lambda: None)
    report = tmp_path / "report.md"
    report.write_text("# report\n")
    rs.import_and_ship(["aurora-co"], report)
    assert any("gh pr create" in c for c in cmds)
    assert not any("gh pr merge" in c for c in cmds)


def test_quote_gate_accepts_licensed_electrician_only_and_dedicated_job_pdfs():
    assert not rs.quote_gate("who_may_file", {
        "value": False,
        "quote": "Only a Massachusetts licensed electrician may obtain an electrical permit in the City.",
        "url": "https://www.boston.gov/electrical-permits",
    })
    assert not rs.quote_gate("solar_storage.plans_required", {
        "value": "yes",
        "quote": "Submit site plan, three-line diagram, and equipment specification sheets for plan review.",
        "url": "https://bellevuewa.gov/sites/default/files/media/pdf_document/B-10_SolarElectricPV_rooftop_sf_res.pdf",
    })
