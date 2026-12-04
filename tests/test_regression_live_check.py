"""Regression tests from a manual walk through live peViitor jobs (2026-12-05): what a visitor found that the filters let through."""
import pytest

from scraper import cleaning, go_live


@pytest.mark.parametrize("title", [
    "Oamenii Bureau Veritas",            # careers section page of a company, not a vacancy
    "posturile disponibile",             # Contexpert
    "Despre noi",
    "Alatura-te echipei",
])
def test_section_headings_are_not_jobs(title):
    assert cleaning.non_job_title(title), title


@pytest.mark.parametrize("title", [
    "Operator CNC",
    "Specialist posturi vacante intern",     # a real title that merely contains the words
    "Manager Echipa Vanzari",
    "Asistent Project Manager",
    "Consultant Vanzari - Valcea",
    "Controlor de calitate",
])
def test_real_titles_still_pass(title):
    assert cleaning.non_job_title(title) is None, title


def test_wix_placeholder_page_is_refused():
    page = cleaning.fold("Controlor de calitate. This is placeholder text. To change this content, double-click on the element and click Change Content.")
    assert cleaning.placeholder_page(page)
    assert cleaning.placeholder_page(cleaning.fold("Controleaza fiecare colet de parchet. Limba engleza.")) is None


def test_company_name_entities_are_decoded():
    job, why = go_live.clean_job_why({"title": "Gestionar depozit", "url": "https://mobelhaus.ro/cariere/gestionar-depozit",
                                      "cif": "12345678", "company": "M&amp;V MOBELHAUS SRL", "location": ["Cluj-Napoca"]})
    assert why == "" and job["company"] == "M&V MOBELHAUS SRL"
    doc = go_live.make_company_doc("12345678", {"name": "M&amp;V MOBELHAUS SRL", "address": "Cluj"}, "https://mobelhaus.ro", 1)
    assert "&amp;" not in str(doc)


def test_banner_title_is_repaired_from_the_slug():
    job, why = go_live.clean_job_why({"title": "Descriere completa", "url": "https://unitip.ro/cariere/asistent-project-manager",
                                      "cif": "12345678", "company": "UNITIP SRL", "location": ["București"]})
    assert why == "" and job["title"] == "Asistent project manager"
