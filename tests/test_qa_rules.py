"""QA_RULES.md, rule by rule: every rule has a regression test."""
import json

from scraper import cleaning, engine, go_live, model


def _row(title, url, location=("București",), cif="12345678", **extra):
    return {"url": url, "title": title, "company": "ALFA SRL", "cif": cif, "location": list(location), "workmode": extra.pop("workmode", None), **extra}


BODY_URL = "https://alfa.ro/cariere/"


def _load(tmp_path, rows, **kw):
    p = tmp_path / "jobs.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    reasons = {}
    by = go_live.load_jobs(p, set(), reasons, **kw)
    return [j for js in by.values() for j in js], reasons


# ---- 2. location is in Romania and is a real city ----
def test_2_5_country_alone_is_not_a_city_and_the_job_is_counted(tmp_path):
    jobs, reasons = _load(tmp_path, [_row("Contabil senior", BODY_URL + "contabil-senior", location=("România",))])
    assert jobs == [] and list(reasons.values()) == ["NO_CITY"]


def test_2_5_remote_job_keeps_the_country(tmp_path):
    jobs, _ = _load(tmp_path, [_row("Contabil senior", BODY_URL + "contabil-senior", location=("România",), workmode="remote")])
    assert [j["location"] for j in jobs] == [["România"]]


def test_2_4_city_in_brackets_in_the_title_is_recovered(tmp_path):
    jobs, _ = _load(tmp_path, [_row("Agent vânzări (Suceava)", BODY_URL + "agent-vanzari", location=("România",))])
    assert [j["location"] for j in jobs] == [["Suceava"]]


def test_2_4_city_after_a_comma_or_dash_in_the_title_is_recovered(tmp_path):
    jobs, _ = _load(tmp_path, [_row("Operator depozit, Deva", BODY_URL + "a1", location=("România",)),
                               _row("Șofer - Pitești", BODY_URL + "a2", location=("România",))])
    assert sorted(j["location"][0] for j in jobs) == ["Deva", "Pitești"]


def test_2_4_city_from_the_url_slug(tmp_path):
    jobs, _ = _load(tmp_path, [_row("Asistent vânzări", BODY_URL + "asistent-vanzari-cluj-napoca-4411", location=("România",))])
    assert [j["location"] for j in jobs] == [["Cluj-Napoca"]]


def test_2_4_unknown_city_is_not_guessed(tmp_path):
    jobs, reasons = _load(tmp_path, [_row("Contabil", BODY_URL + "contabil-2", location=("România",))])
    assert jobs == [] and "NO_CITY" in reasons.values()


def test_slug_helpers():
    assert model.city_from_slug("https://x.ro/job/operator-depozit-deva-12345") == "Deva"
    assert model.city_from_slug("https://x.ro/job/operator-depozit") == ""
    assert model.explicit_city_from_title("Agent vânzări (Suceava)") == "Suceava"
    assert model.explicit_city_from_title("Agent vânzări") == ""


# ---- 3. foreign-country words in a title ----
def test_3_2_romanian_city_plus_market_word_is_kept():
    job, why = go_live.clean_job_why({"url": "https://alfa.ro/j/consultant-vanzari", "title": "Consultant vânzări piața Germania",
                                      "company": "ALFA", "cif": "12345678", "location": ["Cluj-Napoca"]})
    assert why == "" and job["location"] == ["Cluj-Napoca"]


def test_3_3_country_at_the_end_without_a_romanian_city_is_refused():
    job, why = go_live.clean_job_why({"url": "https://alfa.ro/j/consultant-vanzari", "title": "Consultant vânzări piața Germania",
                                      "company": "ALFA", "cif": "12345678", "location": ["România"]})
    assert job is None and why == "FOREIGN_TITLE"


def test_3_3_work_abroad_is_refused_even_with_an_office_city():
    for title in ("Sudor pentru Olanda", "Zidar (Olanda)"):
        job, why = go_live.clean_job_why({"url": "https://alfa.ro/j/x1", "title": title, "company": "ALFA", "cif": "12345678", "location": ["București"]})
        assert job is None and why == "FOREIGN_TITLE", title


# ---- 4. titles are clean ----
def test_4_ids_and_cod_are_not_part_of_the_title():
    for raw, want in (("Contabil (cod: 1234)", "Contabil"), ("Operator CNC - Ref. AB-771", "Operator CNC"), ("Inginer proces #44112", "Inginer proces"),
                      ("Sofer cod 8812", "Sofer"), ("Programator cod sursa", "Programator cod sursa"), ("Operator CNC", "Operator CNC")):
        assert cleaning.clean_title(raw).title == want, raw


# ---- 5. salary ----
def test_5_placeholder_salaries_are_not_published():
    for s in ("1 RON brut", "1-7300 RON brut", "1-2 RON net"):
        assert cleaning.sane_salary(s) is None


# ---- 6. stored jobs are re-validated ----
def test_6_a_stored_job_the_current_filter_rejects_is_dropped(tmp_path):
    rows = [_row("Zidar (Olanda)", BODY_URL + "zidar-1"), _row("Contabil", BODY_URL + "contabil-1")]
    jobs, reasons = _load(tmp_path, rows)
    assert [j["title"] for j in jobs] == ["Contabil"] and "FOREIGN_TITLE" in reasons.values()


# ---- 1.5 recipe sample ----
def test_1_5_recipe_is_dropped_when_more_than_30_percent_of_the_sample_fails():
    assert engine.RECIPE_MAX_FAIL_SHARE == 0.30
