"""Filters added after the 200-job audit of 2026-12-04, and the per-firm batch cap."""
import json

import pytest

from scraper import cleaning, go_live


def _raw(title, url="https://x.ro/j/1", cif="1234567", **kw):
    r = {"url": url, "title": title, "company": "acme srl", "cif": cif, "location": ["Bucuresti"],
         "date": "2026-11-19T00:00:00Z", "status": "scraped"}
    r.update(kw)
    return r


@pytest.mark.parametrize("title", [
    "Tencuitor (Olanda) (m / f / nb)", "Sudor MIG MAG WIG (Germania) (m / f / nb)", "Zidar (Austria)",
    "Lucrator / Ajutor bucatarie - Olanda- Restaurant McDonalds", "LKW-Reifenmonteur (m/w/d) im mobilen Einsatz",
    "Schlosser (w/m/d)"])
def test_jobs_abroad_marked_in_brackets_dashes_or_german_tag_are_refused(title):
    assert go_live.clean_job_why(_raw(title))[1] == "FOREIGN_TITLE"


@pytest.mark.parametrize("title", ["Impiegata/o del Front/Back Office (m/f/d)", "Software Engineer (m/f/d)", "Operator CNC (m/f)",
                                   "Contabil - Cluj - experienta 2 ani", "Inginer (Romania)"])
def test_english_gender_tags_and_ordinary_dashes_are_not_taken_for_abroad(title):
    assert go_live.clean_job_why(_raw(title))[0] is not None


@pytest.mark.parametrize("title", ["Go Developer Hybrid Iasi Mid Closed", "SAP Business Warehouse Developer Remote Senior Closed",
                                   "Job Opportunities", "Descopera Medicover", "Date si cifre Schindler in cifre", "LASA-TI AMPRENTA ASUPRA LUMII"])
def test_closed_listings_and_site_promo_headings_are_refused(title):
    assert go_live.clean_job_why(_raw(title))[0] is None


@pytest.mark.parametrize("title", ["Closed Captioning Specialist", "Descopera cum sa devii inginer software - Senior Backend Engineer",
                                   "Operator Call Center", "Medic specialist cardiolog"])
def test_real_titles_with_look_alike_words_stay(title):
    assert go_live.clean_job_why(_raw(title))[0] is not None


def _state(tmp_path, rows):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return st


def test_a_placement_agency_is_dropped_whole_but_the_ads_filed_under_romania_stay(tmp_path):
    rows = [_raw(f"Zidar (Olanda) {i}", url=f"https://agency.ro/job/zidar-{i}") for i in range(10)]
    rows += [_raw(f"Electrician {i}", url=f"https://agency.ro/job/electrician-{i}") for i in range(4)]       # same firm, nothing says abroad
    rows += [_raw("Bucatar pensiune", url="https://agency.ro/locuri_de_munca/romania/bucatar-pensiune/1")]
    rej, why = set(), {}
    by = go_live.load_jobs(_state(tmp_path, rows) / "out" / "jobs.jsonl", rej, why)
    kept = [j["url"] for js in by.values() for j in js]
    assert kept == ["https://agency.ro/locuri_de_munca/romania/bucatar-pensiune/1"]
    assert sum(1 for v in why.values() if v == "MOSTLY_FOREIGN_FIRM") == 4


def test_a_normal_firm_with_one_or_two_foreign_ads_keeps_the_rest(tmp_path):
    rows = [_raw(f"Contabil {i}", url=f"https://ok.ro/j/{i}") for i in range(10)] + [_raw("Zidar (Olanda)", url="https://ok.ro/j/abroad")]
    by = go_live.load_jobs(_state(tmp_path, rows) / "out" / "jobs.jsonl")
    assert sum(len(js) for js in by.values()) == 10


def test_one_firm_never_sends_more_than_the_batch_cap_in_one_run(tmp_path):
    roles = ["Contabil", "Inginer software", "Sofer", "Electrician", "Vanzator", "Operator", "Manager proiect", "Asistent medical"]
    rows = [_raw(f"{roles[i % 8]} {i}", url=f"https://big.ro/cariere/{i}", cif="7654321") for i in range(400)]
    st = _state(tmp_path, rows)
    sent = []
    r = go_live.run(st, companies=False, blocked={}, sleep=lambda s: None, query=lambda c: {"numFound": 0, "docs": []},
                    upload=lambda j: sent.extend(j))
    assert len(sent) == go_live.safety.MAX_JOBS_PER_FIRM_PER_RUN == r["jobs_sent"]
    alerts = json.loads((st / "alerts.json").read_text(encoding="utf-8"))
    assert any(a["type"] == "firm_batch_capped" and a["jobs"] == 400 for a in alerts)
    # the next runs bring the rest, never more than the cap at a time
    live = {j["url"] for j in sent}
    rounds = 0
    while rounds < 10:
        rounds += 1
        batch = []
        go_live.run(st, companies=False, blocked={}, sleep=lambda s: None,
                    query=lambda c: {"numFound": len(live), "docs": [{"url": u} for u in live]}, upload=lambda j: batch.extend(j))
        assert len(batch) <= go_live.safety.MAX_JOBS_PER_FIRM_PER_RUN
        live |= {j["url"] for j in batch}
        if not batch:
            break
    assert len(live) == 400
