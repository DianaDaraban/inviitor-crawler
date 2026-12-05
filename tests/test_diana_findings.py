"""Findings from Diana's test run on her fork (2026-12-05): French ads, listing/brand pages, ANOFM placeholder salaries, dates in titles, lost cities."""
import pytest

from scraper import cleaning, go_live, model


@pytest.mark.parametrize("title", [
    "Technicien de Maintenance F / H (CDI) - Montceau-les-Mines",
    "Technicien de maintenance industriel F/H",
    "Ingenieur qualite H/F",
])
def test_french_ads_are_foreign(title):
    assert cleaning.foreign_reason(title)


@pytest.mark.parametrize("title", ["Operator CNC", "Inginer mecanic", "Responsabil de magazin", "Tehnician mentenanță"])
def test_romanian_titles_are_not_foreign(title):
    assert cleaning.foreign_reason(title) is None


@pytest.mark.parametrize("title", [
    "Roluri disponibile", "Joburi disponibile", "Oportunități de angajare", "Oportunități de carieră",
    "Creștere și dezvoltare", "Beneficii", "Cultura noastră",
])
def test_listing_and_brand_headings_are_not_jobs(title):
    assert cleaning.non_job_title(title)


@pytest.mark.parametrize("title", ["Operator CNC", "Specialist beneficii și salarizare", "Manager dezvoltare business"])
def test_real_titles_survive_heading_rules(title):
    assert cleaning.non_job_title(title) is None


@pytest.mark.parametrize("url", ["https://x.ro/de-ce-bosch/kari-era", "https://x.ro/ro/cariere/povesti-de-succes/ana", "https://x.ro/why-join-us/team"])
def test_brand_urls_are_not_jobs(url):
    assert cleaning.non_job_url(url)


def test_job_url_is_fine():
    assert cleaning.non_job_url("https://x.ro/cariere/job/operator-cnc") is None


@pytest.mark.parametrize("raw", ["1 RON brut", "1-2 RON net", "1-7300 RON brut", ""])
def test_placeholder_salary_is_dropped(raw):
    assert cleaning.sane_salary(raw) is None


@pytest.mark.parametrize("raw", ["4000-5000 RON net", "3500 RON brut", "competitiv"])
def test_real_salary_is_kept(raw):
    assert cleaning.sane_salary(raw) == raw


def test_anofm_salary_of_one_is_none():
    assert model._anofm_salary({"minimum_salary": 1, "maximum_salary": 7300, "salary_type": "gross"}) is None
    assert model._anofm_salary({"minimum_salary": 1, "maximum_salary": 2, "salary_type": "net"}) is None


def test_anofm_real_salary_is_kept():
    assert model._anofm_salary({"minimum_salary": 4000, "maximum_salary": 5000, "salary_type": "net"}) == "4000-5000 RON net"


def test_trailing_date_is_stripped_from_title():
    assert cleaning.clean_title("Cofetar Carrefour Unirii, București 03-12-2026").title == "Cofetar Carrefour Unirii, București"


def test_title_that_is_only_a_date_is_kept_as_is():
    assert cleaning.clean_title("03-12-2026").title


def test_city_from_title_tail():
    assert model.city_from_title("Asistent Vânzări JYSK Borșa") == "Borșa"
    assert model.city_from_title("Agent Vânzări Cluj-Napoca") == "Cluj-Napoca"
    assert model.city_from_title("Vânzări") == ""
    assert model.city_from_title("Operator") == ""


def _firm(titles):
    return {f"u{i}": {"title": t, "location": [go_live.ROMANIA]} for i, t in enumerate(titles)}


def test_firm_with_city_pattern_gets_cities_back():
    d = _firm(["Asistent Vânzări JYSK Borșa", "Vânzător JYSK Aiud", "Casier JYSK Deva", "Manager Vânzări"])
    assert go_live._infer_locations(d) == 3
    assert [v["location"] for v in d.values()] == [["Borșa"], ["Aiud"], ["Deva"], [go_live.ROMANIA]]


def test_small_town_guess_without_pattern_is_not_made():
    d = _firm(["Șofer Borșa", "Operator Aiud"])
    assert go_live._infer_locations(d) == 0
    assert all(v["location"] == [go_live.ROMANIA] for v in d.values())


def test_big_city_guess_without_pattern_is_made():
    d = _firm(["Operator Cluj-Napoca", "Șofer"])
    assert go_live._infer_locations(d) == 1


def test_known_location_is_never_overwritten():
    d = {"a": {"title": "Vânzător Aiud", "location": ["Pitești"]}}
    assert go_live._infer_locations(d) == 0
    assert d["a"]["location"] == ["Pitești"]
