"""Category pages of a site ("Oferte de munca pentru soferi ...") are not one vacancy (found on dungito.ro: 21 of them were published)."""
import pytest

from scraper import cleaning, go_live

CATEGORY = [
    "Oferte de muncă pentru șoferi autobetonieră",
    "Oferte de munca pentru soferi CE frigorific",
    "Șofer cisternă – oferte actuale de muncă",
    "Locuri de muncă în Cluj",
    "Locuri de munca disponibile",
    "Joburi în străinătate",
    "Joburi pentru studenți",
]
REAL = [
    "Șofer camion",
    "Operator CNC – locuri de muncă disponibile pe schimb 2" + "",   # a real title that merely mentions the words in the middle
    "Specialist oferte clienți",
    "Manager vânzări Cluj",
    "Inginer proiectant",
]


@pytest.mark.parametrize("title", CATEGORY)
def test_category_titles_are_not_jobs(title):
    assert cleaning.non_job_title(title)


@pytest.mark.parametrize("title", REAL)
def test_real_titles_are_kept(title):
    assert not cleaning.non_job_title(title)


def test_clean_job_why_codes_it_as_nonjob_title():
    raw = {"url": "https://dungito.ro/locuri-de-munca/autobetoniera", "title": "Oferte de muncă pentru șoferi autobetonieră",
           "company": "DUNGITO RECRUTARE S.R.L.", "cif": "46108370", "location": ["București"]}
    job, why = go_live.clean_job_why(raw)
    assert job is None and why in ("NONJOB_TITLE", "JUNK_TITLE")
