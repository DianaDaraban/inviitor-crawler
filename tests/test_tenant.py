"""A firm whose jobs sit on another employer's ATS tenant (RADIO HIT FM with 60 Genpact vacancies, 4 employees)."""
from scraper import go_live, jobscore


def _jobs(url_fmt, n, company="RADIO HIT FM S.R.L."):
    return [{"title": f"Associate {i}", "url": url_fmt.format(i=i), "company": company} for i in range(n)]


def test_tenant_tokens():
    assert jobscore.ats_tenant("https://genpact.wd108.myworkdayjobs.com/External_Careers/job/x") == frozenset({"genpact"})
    assert jobscore.ats_tenant("https://boards.greenhouse.io/acme/jobs/1") == frozenset({"acme"})
    assert jobscore.ats_tenant("https://jobs.lever.co/acme-corp/abc") == frozenset({"acme-corp"})


def test_foreign_tenant_is_flagged():
    jobs = _jobs("https://genpact.wd108.myworkdayjobs.com/External_Careers/job/{i}", 60)
    assert jobscore.foreign_tenant_firm(jobs, "RADIO HIT FM S.R.L.", "https://radiohit.ro", 4)


def test_own_tenant_is_not_flagged():
    jobs = _jobs("https://carrefour.wd3.myworkdayjobs.com/en/job/{i}", 60, "CARREFOUR ROMANIA SA")
    assert not jobscore.foreign_tenant_firm(jobs, "CARREFOUR ROMANIA SA", "https://carrefour.ro", 4)
    assert not jobscore.foreign_tenant_firm(jobs, "CARREFOUR ROMANIA SA", "https://carrefour.ro", None)


def test_big_firm_or_few_jobs_are_not_judged():
    jobs = _jobs("https://myhrabc.wd5.myworkdayjobs.com/Global/job/{i}", 60, "ALLIANCE HEALTHCARE ROMANIA S.R.L.")
    assert not jobscore.foreign_tenant_firm(jobs, "ALLIANCE HEALTHCARE ROMANIA S.R.L.", "https://alliance.ro", 1500)   # 60 jobs, 1500 employees
    assert not jobscore.foreign_tenant_firm(jobs[:5], "ALLIANCE HEALTHCARE ROMANIA S.R.L.", "https://alliance.ro", 2)  # too few to judge


def test_load_jobs_rejects_the_whole_firm(tmp_path):
    import json
    rows = [{"url": u["url"], "title": f"Associate - Customer Success {i}", "company": "RADIO HIT FM S.R.L.", "cif": "44631380", "location": ["București"]}
            for i, u in enumerate(_jobs("https://genpact.wd108.myworkdayjobs.com/External_Careers/job/{i}", 12))]
    p = tmp_path / "jobs.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    rejected, reasons = set(), {}
    out = go_live.load_jobs(p, rejected, reasons, firm_info={"44631380": {"website": "https://radiohit.ro", "employees": 4}})
    assert out == {}
    assert set(reasons.values()) == {"ATS_TENANT_MISMATCH"} and len(rejected) == 12
    # unknown head-count: nothing is judged
    out2 = go_live.load_jobs(p, firm_info={"44631380": {"website": "https://radiohit.ro", "employees": None}})
    assert len(out2["44631380"]) == 12


def test_url_that_names_no_employer_is_not_judged():
    # GARMIN SERV: 77 jobs on apply.workable.com/j/<id> (the tenant is not in the URL) were flagged as a foreign tenant ("j")
    jobs = _jobs("https://apply.workable.com/j/A20D59{i:04d}", 77, "GARMIN SERV SRL")
    assert jobscore.ats_tenant(jobs[0]["url"]) == frozenset()
    assert not jobscore.foreign_tenant_firm(jobs, "GARMIN SERV SRL", "https://garmin.ro", 3)
    named = _jobs("https://apply.workable.com/otherco/j/A20D59{i:04d}", 77, "GARMIN SERV SRL")
    assert jobscore.foreign_tenant_firm(named, "GARMIN SERV SRL", "https://garmin.ro", 3)
