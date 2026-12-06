"""Regression tests built from the real rows behind the QA issues (peviitor-scrapers/inviitor-crawler #8-#20).

tests/fixtures/qa/rows.jsonl holds the raw rows the crawler produced for those firms. Each test states what the pipeline
must do with them; if a filter change brings one of these back, this is where it shows.
"""
import json
import re
from pathlib import Path

import pytest

from scraper import go_live

FIXTURE = Path(__file__).parent / "fixtures" / "qa" / "rows.jsonl"


@pytest.fixture(scope="module")
def loaded():
    rows = [json.loads(x) for x in FIXTURE.read_text(encoding="utf-8").splitlines() if x.strip()]
    rejected, reasons = set(), {}
    by = go_live.load_jobs(FIXTURE, rejected, reasons, require_city=False)   # these tests are about titles; the city rule has its own tests
    kept = [j for js in by.values() for j in js]
    return rows, kept, reasons


def _firm(rows, name):
    return {str(r["cif"]).zfill(8) for r in rows if name in r["company"].upper()}


def _kept_of(kept, rows, name):
    cifs = _firm(rows, name)
    return [j for j in kept if j["cif"] in cifs]


@pytest.mark.parametrize("issue,name", [
    ("#8", "CREATEUR"), ("#9", "ADIRA"), ("#10", "EMIDALE"), ("#11", "METROTEHNICA"), ("#12", "SFATUL PARINTILOR"),
    ("#16", "SIENA RESIDENCE"), ("#20", "AMETIST FRIGO"), ("Henkel site menu", "HENKEL")])
def test_firms_that_are_not_job_lists_publish_nothing(loaded, issue, name):
    rows, kept, _ = loaded
    assert _firm(rows, name), f"fixture lost the rows of {name}"
    assert _kept_of(kept, rows, name) == [], f"{issue} {name}: a non-job page is published again"


def test_issue_13_the_result_count_header_is_not_a_job_but_the_real_jobs_stay(loaded):
    rows, kept, _ = loaded
    mine = _kept_of(kept, rows, "RANDSTAD")
    assert len(mine) >= 10
    assert not any(re.search(r"\b\d+\s+(?:joburi|locuri|rezultate)", j["title"], re.I) for j in mine)


def test_issue_14_psihoselect_keeps_the_vacancies_only(loaded):
    rows, kept, _ = loaded
    mine = _kept_of(kept, rows, "PSIHOSELECT")
    assert len(mine) >= 5 and all(j["url"].startswith("https://psihoselect.ro/job-uri/") for j in mine)


def test_issue_15_jobs_abroad_are_not_published_but_the_romanian_ones_are(loaded):
    rows, kept, _ = loaded
    mine = _kept_of(kept, rows, "RECRUITER FAMILY")
    assert mine and not any(re.search(r"/(?:olanda|germania|belgia|austria|franta|danemarca|suedia|norvegia)/", j["url"]) for j in mine)


def test_issue_17_salary_and_work_mode_are_fields_and_the_button_and_phrase_are_off_the_title(loaded):
    rows, kept, _ = loaded
    job = next(j for j in _kept_of(kept, rows, "PARTNERD") if j["url"].endswith("/account-executive-b2b-sales"))
    assert job["title"] == "Sales Account Executive B2B Sales"
    assert job["salary"] == "10000 RON" and job["workmode"] == "on-site"


def test_issue_18_ampersand_is_kept_as_is(loaded):
    rows, kept, _ = loaded
    titles = [j["title"] for j in _kept_of(kept, rows, "RADIO HIT")]
    assert any("F&A" in t for t in titles) and not any("&amp;" in t or "&#" in t for t in titles)


def test_issue_19_salary_is_a_field_not_part_of_the_title(loaded):
    rows, kept, _ = loaded
    job = next(j for j in _kept_of(kept, rows, "INTERMANN") if j["url"].endswith("montator-pardoseli-sportive-2250-e-net"))
    assert job["title"] == "Montator pardoseli sportive" and job["salary"] == "2250 EUR net"


def test_cookie_banner_titles_are_repaired_from_the_url_not_published_as_is(loaded):
    rows, kept, _ = loaded
    bad = {"reject all", "descriere completa", "am inteles", "detalii rol", "detalii despre post"}
    banner_urls = {r["url"] for r in rows if r["title"].strip().lower() in bad}
    assert len(banner_urls) >= 5, "fixture lost the banner rows"
    repaired = [j for j in kept if j["url"] in banner_urls]
    assert len(repaired) >= 3                                   # the real vacancies behind a banner are kept ...
    assert not any(j["title"].lower() in bad for j in repaired)  # ... under the title their URL gives
    assert all(len(j["title"].split()) >= 2 for j in repaired)
