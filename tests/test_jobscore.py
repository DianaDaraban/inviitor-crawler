import json
from pathlib import Path

from scraper import go_live, jobscore


def job(title, url, company="ACME SRL", loc=("Bucuresti",), **kw):
    return {"cif": "00000001", "company": company, "title": title, "url": url, "location": list(loc), **kw}


def test_real_jobs_score_high_even_without_a_known_job_word():
    for title, url in [("Merchandiser TT", "https://scandia.ro/joburi/merchandiser-tt-dolj"),
                       ("Foreman", "https://talentstream.ro/joburi/maistru"),
                       ("Chief Operating Officer", "https://www.edurom.ro/jobs/chief-operating-officer"),
                       ("Operator CNC", "https://acme.ro/cariere/operator-cnc")]:
        assert jobscore.score(job(title, url))[0] >= jobscore.REJECT_BELOW, title


def test_forms_hubs_and_banners_are_rejected():
    for title, url in [("Formular aplicare online", "https://x.ro/cariere/formular-aplicare-online"),
                       ("Candidatura", "https://x.ro/cariere/formular-candidatura"),
                       ("Banda Decorativa", "https://emidale.ro/croitorie/oferte/banda-decorativa-1"),
                       ("Colorado", "https://adira.ro/ro/jobs/location/colorado"),
                       ("Reject all", "https://x.ro/jobs/full-stack-developer.html"),
                       ("Michelin - Targul de Cariere", "https://targuldecariere.ro/companii/michelin")]:
        sc, why = jobscore.score(job(title, url))
        assert sc < jobscore.REJECT_BELOW, (title, sc, why)


def test_team_leader_is_not_a_team_section():
    sc, why = jobscore.score(job("Team Leader Engineering", "https://x.ro/jobs/team-leader-engineering"))
    assert not any("non-job-section" in w for w in why)


def test_ats_host_boosts_and_verdict_bands():
    sc, _ = jobscore.score(job("Backend Engineer", "https://boards.greenhouse.io/acme/jobs/123"))
    assert jobscore.verdict(sc) == "publish"
    assert jobscore.verdict(0.6) == "quarantine" and jobscore.verdict(0.2) == "reject" and jobscore.verdict(0.9) == "publish"


def test_german_title_is_penalised():
    sc, why = jobscore.score(job("LKW-Reifenmonteur (m/w/d) im mobilen Einsatz", "https://jobs.michelin.ro/joburi/lkw"))
    assert any("title-language-de" in w for w in why)


def test_language_guess_is_cautious():
    assert jobscore.guess_language("Operator") is None
    assert jobscore.guess_language("Sales Manager for the Retail team") == "en"
    assert jobscore.guess_language("Specialist vanzari pentru magazin si depozit") == "ro"
    assert jobscore.guess_language("Mitarbeiter fur die Stelle bei Berlin") == "de"


def test_agency_flag():
    assert jobscore.is_agency("DUNGITO RECRUTARE S.R.L.") and jobscore.is_agency("Today Workforce SRL")
    assert not jobscore.is_agency("Kaufland Romania SCS")


def test_dedupe_prefers_ats_then_clean_url():
    a = job("Consultant vanzari (m/f)", "https://mobelhaus.ro/ro/cariere/consultant-vanzari")
    b = job("Consultant vanzari", "https://mobelhaus.ro/cariere/consultant-vanzari")
    c = job("Consultant vanzari", "https://boards.greenhouse.io/mobelhaus/jobs/9")
    other = job("Gestionar", "https://mobelhaus.ro/cariere/gestionar")
    kept, dropped = jobscore.dedupe([a, b, other])
    assert [j["url"] for j in kept] == [b["url"], other["url"]] and dropped == {a["url"]: b["url"]}
    kept, dropped = jobscore.dedupe([a, b, c])
    assert [j["url"] for j in kept] == [c["url"]] and set(dropped) == {a["url"], b["url"]}


def test_dedupe_keeps_same_title_in_different_cities():
    a, b = job("Operator", "https://x.ro/1", loc=("Cluj-Napoca",)), job("Operator", "https://x.ro/2", loc=("Iasi",))
    assert len(jobscore.dedupe([a, b])[0]) == 2


def test_clean_job_why_rejects_low_confidence():
    raw = {"url": "https://x.ro/cariere/formular-candidatura", "title": "Candidatura", "company": "ACME SRL", "cif": "12345678",
           "location": ["Bucuresti"]}
    assert go_live.clean_job_why(raw) == (None, "LOW_CONFIDENCE")


def _write(tmp_path: Path, rows):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return tmp_path / "out" / "jobs.jsonl"


def test_load_jobs_reports_duplicates_and_quarantine_and_strict_gate_holds_back(tmp_path):
    rows = [{"url": "https://x.ro/ro/cariere/consultant", "title": "Consultant vanzari", "company": "ACME SRL", "cif": "12345678", "location": ["Iasi"]},
            {"url": "https://x.ro/cariere/consultant", "title": "Consultant vanzari", "company": "ACME SRL", "cif": "12345678", "location": ["Iasi"]},
            {"url": "https://x.ro/cariere/ucenic-x", "title": "Zzz Qqq", "company": "ACME SRL", "cif": "12345678", "location": ["Iasi"]}]
    path = _write(tmp_path, rows)
    dups, quarantined = {}, {}
    by = go_live.load_jobs(path, dups=dups, quarantined=quarantined)
    assert dups == {("12345678", "https://x.ro/ro/cariere/consultant"): "https://x.ro/cariere/consultant"}
    assert ("12345678", "https://x.ro/cariere/ucenic-x") in quarantined
    assert len(by["12345678"]) == 2                      # default gate: borderline jobs are still sent
    strict = go_live.load_jobs(path, gate="strict")
    assert [j["url"] for j in strict["12345678"]] == ["https://x.ro/cariere/consultant"]
