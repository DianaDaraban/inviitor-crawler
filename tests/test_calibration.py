"""Cases found while labelling the gold set (tools/goldset.py): each one was a wrong decision of the pipeline."""
import pytest

from scraper import cleaning, go_live, jobscore


def raw(title, url, company="Alfa SRL", loc=("Pitesti",)):
    return {"url": url, "title": title, "company": company, "cif": "12345678", "location": list(loc), "date": "2026-11-29T10:00:00Z"}


@pytest.mark.parametrize("title,url,expected", [
    ("Aplică acum", "https://www.alfa.ro/cariere/inginer-automatist", "Inginer automatist"),
    ("Aplică!", "https://www.alfa.ro/job-uri/farmacist-si-asistent-de-farmacie-in-cernavoda", "Farmacist si asistent de farmacie in cernavoda"),
    ("Apply now", "https://www.alfa.ro/careers/senior-backend-engineer", "Senior backend engineer"),
    ("Reject all", "https://alfa.ro/jobs/junior-developer-with-javascript.html?x=1", "Junior developer with javascript"),
])
def test_cta_and_banner_titles_are_repaired_from_the_slug(title, url, expected):
    job, why = go_live.clean_job_why(raw(title, url))
    assert job is not None, why
    assert job["title"] == expected


@pytest.mark.parametrize("title,url", [
    ("PROCESUL DE APLICARE", "https://henkel.ro/cariere/procesul-de-aplicare"),
    ("Posturi disponibile", "https://www.contexpert.ro/cariere/posturi-disponibile"),
    ("formularul general de aplicare online", "https://www.contexpert.ro/cariere/formular-aplicare"),
    ("Open positions", "https://alfa.ro/careers/open-positions"),
])
def test_process_listing_and_form_pages_are_not_published(title, url):
    job, why = go_live.clean_job_why(raw(title, url))
    assert job is None and why == "LOW_CONFIDENCE"


def test_hub_segment_followed_by_career_segment_is_still_a_vacancy():
    for title in ("Specialist SEO", "Web Designer and PHP Web Developer"):
        url = "https://www.fiveplus.ro/companie/cariere/" + cleaning.fold(title).replace(" ", "-")
        job, why = go_live.clean_job_why(raw(title, url))
        assert job is not None and jobscore.score(job)[0] >= jobscore.PUBLISH_AT, why


def test_hub_without_career_segment_stays_rejected():
    job, why = go_live.clean_job_why(raw("Opritori si Catarame", "https://www.emidale.ro/croitorie/oferte/opritori-si-catarame"))
    assert job is None


def test_country_at_the_end_of_the_slug_is_a_job_abroad():
    job, why = go_live.clean_job_why(raw("Operator CNC freză (m/f/d)", "https://meisterjob.ro/job/operator-cnc-freza-m-f-d-austria"))
    assert job is None and why == "FOREIGN_URL"
    assert cleaning.foreign_url("https://alfa.ro/jobs/operator-cnc-pitesti") is None
    assert cleaning.foreign_url("https://alfa.ro/jobs/sofer") is None  # too short to be "<x>-<country>"
