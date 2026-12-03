"""The middle band (quarantine) of the confidence score: official sources and plain job titles must not sit in it,
and link text / section headings must not be published as vacancies. Rows are real ones from the 2026-12-03 run."""
import pytest

from scraper import jobscore


def _job(title, url, **kw):
    return {"title": title, "url": url, "company": kw.pop("company", "ACME SRL"), "location": kw.pop("location", ["București"]), **kw}


@pytest.mark.parametrize("title,url", [
    ("Operator Introducere Validare si Prelucrare Date", "https://mediere.anofm.ro/app/module/mediere/job/3421781"),
    ("Arhivar", "https://mediere.anofm.ro/app/module/mediere/job/3406534"),
    ("Referent", "https://posturi.gov.ro/anunt/12345"),
])
def test_official_sources_are_published(title, url):
    sc, why = jobscore.score(_job(title, url))
    assert sc >= jobscore.PUBLISH_AT, (sc, why)
    assert "official-source" in " ".join(why)


def test_official_host_must_be_the_host_not_a_substring():
    sc, why = jobscore.score(_job("Arhivar", "https://evil.example/mediere.anofm.ro/job/1"))
    assert "official-source" not in " ".join(why)
    assert not jobscore.host_is_official("https://mediere.anofm.ro.evil.example/job/1")


@pytest.mark.parametrize("title,url", [
    ("aici", "https://www.henkel.ro/cariere/programe-pentru-talente"),
    ("Descoperiți mai multe recunoașteri", "https://www.henkel.ro/cariere/de-ce-henkel"),
    ("Portofoliu de soluții", "https://connect44.ro/cariere/job-uri"),
    ("How We Work From Raw Material to Delivery, Under One Roof", "https://steiger.ro/work-with-us/how-we-work"),
    ("Aplicati - Globema RO", "https://globema.ro/cariere/aplicati"),
])
def test_link_text_and_headings_are_rejected(title, url):
    sc, why = jobscore.score(_job(title, url))
    assert jobscore.verdict(sc) == "reject", (sc, why)


@pytest.mark.parametrize("title,url", [
    ("Quality Engineer", "https://talentstream.ro/joburi/inginer-calitate"),
    ("Colector Comenzi Online", "https://carrefour.ro/corporate/cariere/detalii/6887"),
    ("Azure Cloud Architect - Generative AI Platform", "https://bearingpoint.ro/en-ro/careers/open-roles/offer?id=T8745204"),
    ("Expert Achizitii Publice", "https://scandia.ro/joburi/expert-achizitii-publice"),
])
def test_plain_occupation_titles_are_not_held_back(title, url):
    sc, why = jobscore.score(_job(title, url))
    assert jobscore.verdict(sc) == "publish", (sc, why)
