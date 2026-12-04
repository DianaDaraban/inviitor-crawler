"""The fleet audit judges the individual scrapers with the crawler's own rules, offline."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fleet_audit", ROOT / "tools" / "fleet_audit.py")
fa = importlib.util.module_from_spec(spec)
sys.modules["fleet_audit"] = fa
spec.loader.exec_module(fa)


def job(title, url="https://firma.ro/cariere/job-1", **kw):
    return {"title": title, "url": url, "company": "FIRMA SRL", "location": ["București"], **kw}


@pytest.mark.parametrize("j", [
    job("Software Engineer"), job("Inginer mecanic"), job("Operator CNC", "https://firma.ro/cariere/operator-cnc"),
    job("Asistent medical generalist", "https://firma.ro/job/asistent-medical"),
])
def test_real_jobs_pass(j):
    assert fa.judge(j) == ""


@pytest.mark.parametrize("j, code", [
    (job("🐍 Python Training"), "DECORATED"),
    (job("Ausbildung zum Kaufmann (m/w/d) für Digitalisierungsmanagement"), "FOREIGN_TITLE"),
    (job("Specialist", "https://firma.ro/locuri_de_munca/olanda/specialist"), "FOREIGN_URL"),
    (job("Cele mai bune oferte", "https://firma.ro/products/oferte"), "NONJOB_URL"),
])
def test_known_junk_is_caught(j, code):
    assert fa.judge(j) == code


def test_malformed_job_never_crashes():
    assert fa.judge({"title": None, "url": None}) in ("", "LOW_CONFIDENCE", "MALFORMED", "NONJOB_TITLE")
    assert fa.judge({"title": 123, "url": ["x"]}) in ("", "LOW_CONFIDENCE", "MALFORMED", "NONJOB_TITLE", "NONJOB_URL")


def row(repo, mine, bad_n=0):
    return {"repo": repo, "cif": "1", "live": mine, "mine": mine, "bad": {}, "bad_n": bad_n, "examples": []}


def test_alert_rules():
    rows = [row("clean", 50, 1), row("junky", 10, 4), row("tiny-junk", 2, 2), row("flood", 400), row("grew", 60), {"repo": "x", "skip": "no CIF"}]
    got = {(a["type"], a["repo"]) for a in fa.alerts_for(rows, {"grew": 5, "clean": 50})}
    assert got == {("JUNK_SHARE", "junky"), ("FLOOD", "flood"), ("SPIKE", "grew")}


def test_no_alert_for_a_healthy_fleet():
    assert fa.alerts_for([row("a", 100, 2), row("b", 0), row("c", 30, 0)], {"a": 90}) == []


def test_find_cif_reads_all_three_layouts(monkeypatch):
    files = {
        "a": {"scraper/config/company.json": {"id": "123"}, "scraper/config/scraper.json": {"ownJobUrlPrefix": "https://a.ro/job/"}},
        "b": {"config/company.json": {"cif": "456"}},
    }
    monkeypatch.setattr(fa, "repo_file", lambda repo, path: files.get(repo, {}).get(path))
    monkeypatch.setattr(fa, "gh_json", lambda path: {"description": "Scraper Python pentru ofertele X SA (CUI 11438007), din ANOFM."})
    assert fa.find_cif("a") == ("123", "https://a.ro/job/")
    assert fa.find_cif("b") == ("456", "")
    assert fa.find_cif("c") == ("11438007", "")


def test_template_placeholder_is_not_a_cif(monkeypatch):
    monkeypatch.setattr(fa, "repo_file", lambda repo, path: {"id": "{{CIF}}"} if path.endswith("company.json") else None)
    monkeypatch.setattr(fa, "gh_json", lambda path: {"description": "template"})
    assert fa.find_cif("t")[0] == ""


def test_audit_repo_only_counts_its_own_urls(monkeypatch):
    monkeypatch.setattr(fa, "find_cif", lambda repo: ("9", "https://own.ro/job/"))
    monkeypatch.setattr(fa, "live_jobs", lambda cif: [job("Inginer", "https://own.ro/job/1"), job("Contabil", "https://other.ro/x/1"),
                                                       job("🐍 Python Training", "https://own.ro/job/2")])
    r = fa.audit_repo("r")
    assert (r["live"], r["mine"], r["bad_n"]) == (3, 2, 1)


def test_api_down_is_skipped_not_judged(monkeypatch):
    monkeypatch.setattr(fa, "find_cif", lambda repo: ("9", ""))
    monkeypatch.setattr(fa, "live_jobs", lambda cif: None)
    assert fa.audit_repo("r")["skip"] == "api error"
