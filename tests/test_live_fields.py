"""What the manual walk through peViitor found beyond the filters: ANOFM expiry / salary / work regime, records that still show an older
(worse) title, company names with an HTML entity."""
import json
from datetime import date

from scraper import go_live as G
from scraper import model as M
from scraper.company_doc import SCRAPER_FILE

CIF = "01234567"


def row(**kw):
    base = {"id": 1, "occupation": "MUNCITOR", "address_locality_name": "Iasi > MUNICIPIUL IASI > IASI"}
    base.update(kw)
    return base


TODAY = date(2026, 12, 5)


def test_anofm_expiry_salary_and_work_regime_are_carried():
    job = M.parse_anofm({"rows": [row(job_expiry_date="2026-12-31", minimum_salary="5000.00", maximum_salary="7000.00",
                                      salary_type="net", work_regime_name="Hibrid - sediu + telemuncă")]}, today=TODAY)[0]
    assert job["expirationdate"] == "2026-12-31T23:59:59.000Z"
    assert job["salary"] == "5000-7000 RON net" and job["workmode"] == "hybrid"


def test_anofm_single_salary_and_plain_regimes():
    a = M.parse_anofm({"rows": [row(minimum_salary="4325.00", maximum_salary="4325.00", salary_type="gross", work_regime_name="Sediu")]}, today=TODAY)[0]
    assert a["salary"] == "4325 RON brut" and a["workmode"] == "on-site"
    b = M.parse_anofm({"rows": [row(work_regime_name="Telemuncă")]}, today=TODAY)[0]
    assert b["workmode"] == "remote" and "salary" not in b and "expirationdate" not in b


def test_anofm_expired_ad_is_left_out_and_today_is_still_valid():
    rows = [row(id=1, job_expiry_date="2026-12-04"), row(id=2, job_expiry_date="2026-12-05"), row(id=3)]
    assert [j["url"][-1] for j in M.parse_anofm({"rows": rows}, today=TODAY)] == ["2", "3"]


def test_anofm_zero_or_absurd_salary_is_not_published():
    for lo in ("0.00", "", None, "abc", "9999999"):
        assert "salary" not in M.parse_anofm({"rows": [row(minimum_salary=lo, maximum_salary="1000")]}, today=TODAY)[0]


def _raw(title="R&D Specialist", url="https://x.ro/j/1"):
    return {"url": url, "title": title, "company": "acme srl", "cif": "1234567", "location": ["Iasi"],
            "date": "2026-11-19T00:00:00Z", "status": "scraped"}


def _st(tmp_path, rows):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    (st / "publish_state.json").write_text(json.dumps({CIF: [r["url"] for r in rows]}), encoding="utf-8")
    return st


def _run(st, docs):
    sent = []
    G.run(st, companies=False, blocked={}, query=lambda c: {"numFound": len(docs), "docs": docs}, upload=sent.extend, sleep=lambda s: None)
    return sent


def test_a_record_with_an_older_title_is_re_sent_once_per_filter_version(tmp_path):
    st = _st(tmp_path, [_raw()])
    stale = [{"url": "https://x.ro/j/1", "title": "R&amp;D Specialist", "workmode": ""}]
    assert [j["title"] for j in _run(st, stale)] == ["R&D Specialist"]
    assert _run(st, stale) == []                                      # peViitor still shows the old one: no endless re-sending
    assert json.loads((st / "refreshed.json").read_text(encoding="utf-8"))["https://x.ro/j/1"]


def test_a_record_that_matches_is_left_alone_and_an_unknown_title_is_not_a_drift(tmp_path):
    st = _st(tmp_path, [_raw()])
    assert _run(st, [{"url": "https://x.ro/j/1", "title": "R&D  specialist", "workmode": ""}]) == []   # case / spaces do not count
    st2 = _st(tmp_path / "b", [_raw()])
    assert _run(st2, [{"url": "https://x.ro/j/1"}]) == []                                                 # API did not show a title: nothing to compare


def test_a_work_mode_the_record_lacks_is_filled_once(tmp_path):
    r = _raw("Operator CNC", "https://x.ro/j/2")
    r["workmode"] = "hybrid"
    st = _st(tmp_path, [r])
    docs = [{"url": "https://x.ro/j/2", "title": "Operator CNC", "workmode": ""}]
    assert [j["workmode"] for j in _run(st, docs)] == ["hybrid"]
    assert _run(st, docs) == []


def test_company_repair_also_fixes_our_documents_whose_name_has_an_entity(tmp_path):
    led = tmp_path / "led"
    led.mkdir()
    (led / "companies_state.json").write_text(json.dumps([CIF, "00000002"]), encoding="utf-8")
    live = {CIF: {"id": CIF, "company": "M&amp;V MOBELHAUS SRL", "brand": "M&amp;V MOBELHAUS SRL", "scraperFile": SCRAPER_FILE, "website": ["https://x.ro"]},
            "00000002": {"id": "00000002", "company": "ACME SRL", "scraperFile": SCRAPER_FILE}}      # ours, clean name: untouched
    put = []
    rec = {CIF: {"name": "M&amp;V MOBELHAUS SRL", "address": "Municipiul Arad, Arad", "inactive": False}}
    r = G.repair_companies(led, fetch=lambda c: live[c], anaf=lambda cifs, today: rec, put_company=put.append, sleep=lambda s: None)
    assert (r["mine"], r["repaired"]) == (1, 1) and "&amp;" not in json.dumps(put[0], ensure_ascii=False)
