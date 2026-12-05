"""Applicability gate: a job on a firm's own site is only sent / kept while its page is alive and does not say the position is filled."""
import json
from datetime import datetime, timedelta, timezone

from scraper import go_live as G
from scraper import safety

CIF = "01234567"
EMPTY = lambda c: {"numFound": 0, "docs": []}  # noqa: E731
SITE = "https://acme.ro/cariere/"
ATS = "https://boards.greenhouse.io/acme/jobs/"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def raw(url, title):
    return {"url": url, "title": title, "company": "acme srl", "cif": "1234567", "location": ["Iasi"],
            "date": "2026-11-19T00:00:00Z", "status": "scraped"}


def write(tmp_path, rows):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return st


def go(st, status, **kw):
    kw.update(companies=False, blocked={}, sleep=lambda s: None)
    kw.setdefault("env", {})
    kw.setdefault("query", EMPTY)
    sent, asked = [], []

    def check_live(u):
        asked.append(u)
        return status.get(u, 200)
    kw.setdefault("upload", sent.extend)
    return G.run(st, check_live=check_live, **kw), sent, asked


def test_dead_new_site_jobs_are_skipped_ats_is_never_asked(tmp_path):
    dead, filled, alive, ats = SITE + "1", SITE + "2", SITE + "3", ATS + "4"
    st = write(tmp_path, [raw(dead, "Operator CNC"), raw(filled, "Contabil senior"), raw(alive, "Inginer software"), raw(ats, "Dezvoltator Python")])
    r, sent, asked = go(st, {dead: 404, filled: 410})                          # 410 = Net.status found "position filled" in the page
    assert sorted(j["url"] for j in sent) == sorted([alive, ats])
    assert r["site_dead_skipped"] == 2
    assert ats not in asked


def test_unclear_answer_is_never_a_reason_to_drop(tmp_path):
    a, b = SITE + "1", SITE + "2"
    st = write(tmp_path, [raw(a, "Operator CNC"), raw(b, "Contabil senior")])
    r, sent, _ = go(st, {a: 0, b: 403})
    assert sorted(j["url"] for j in sent) == sorted([a, b])


def test_site_precheck_budget_defers_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(safety, "MAX_SITE_PRECHECKS", 2)
    st = write(tmp_path, [raw(SITE + str(i), "Operator CNC %d" % i) for i in range(5)])
    r, sent, asked = go(st, {})
    assert len(asked) == 2 and len(sent) == 2 and r["site_deferred"] == 3


def test_site_mass_404_switches_the_gate_off_and_sends_nothing_more(tmp_path):
    urls = [SITE + str(i) for i in range(30)]
    st = write(tmp_path, [raw(u, "Operator CNC %d" % i) for i, u in enumerate(urls)])
    r, sent, asked = go(st, {u: 404 for u in urls})
    assert sent == [] and r["alerts"] >= 1 and len(asked) == 20


NOW_ISO = (NOW - timedelta(hours=30)).isoformat()


def _recheck(published, liveness, status, **kw):
    removed, alerts, asked = [], [], []

    def check_live(u):
        asked.append(u)
        return status.get(u, 200)
    n = G._recheck_live(published, {}, liveness, lambda c, u, why: removed.append((c, u, why)),
                        lambda kind, **d: alerts.append(kind), check_live, lambda s: None, now=NOW, **kw)
    return n, removed, alerts, asked


def test_site_job_closes_on_the_second_strike_with_reason_dead_link_and_ats_is_never_checked():
    u1, u2, a = SITE + "1", SITE + "2", ATS + "9"
    pub, lv = {CIF: [u1, u2, a]}, {u1: {"fails": 1, "first": NOW_ISO}}
    n, removed, _, asked = _recheck(pub, lv, {u1: 410})
    assert n == 1 and removed == [(CIF, u1, "DEAD_LINK")] and a not in asked
    assert pub[CIF] == [u2, a]


def test_first_strike_on_a_site_job_only_notes_it():
    u1, u2 = SITE + "1", SITE + "2"
    pub, lv = {CIF: [u1, u2]}, {}
    n, removed, _, _ = _recheck(pub, lv, {u1: 404})
    assert n == 0 and removed == [] and u1 in lv


def test_one_firm_never_loses_more_than_the_uncertain_share_in_one_run():
    urls = [SITE + str(i) for i in range(4)]
    pub, lv = {CIF: list(urls)}, {u: {"fails": 1, "first": NOW_ISO} for u in urls}
    n, removed, _, _ = _recheck(pub, lv, {u: 404 for u in urls})
    # 4 jobs, cap = int(0.5 * 4) = 2, the mass-404 guard only starts at 20 checks
    assert n == 2 and len(removed) == 2 and len(pub[CIF]) == 2
    assert sum(1 for u in urls if u in lv) == 2                                # the others keep their strike for the next run


def test_site_mass_404_closes_nothing_and_does_not_block_anofm():
    urls = [SITE + str(i) for i in range(25)]
    an = "https://mediere.anofm.ro/app/module/mediere/job/1"
    pub, lv = {CIF: urls + [an], "00000002": []}, {u: {"fails": 1, "first": NOW_ISO} for u in urls + [an]}
    n, removed, alerts, _ = _recheck(pub, lv, {**{u: 404 for u in urls}, an: 404})
    assert alerts == ["site_mass_404"] and removed == [(CIF, an, "DEAD_LINK_ANOFM")] and n == 1
    assert all(u in pub[CIF] for u in urls)


def test_run_closes_a_dead_site_job_that_is_still_in_the_scrape_once_two_strikes_are_in(tmp_path):
    u1, u2 = SITE + "1", SITE + "2"
    st = write(tmp_path, [raw(u1, "Operator CNC"), raw(u2, "Contabil senior")])
    (st / "publish_state.json").write_text(json.dumps({CIF: [u1, u2]}), encoding="utf-8")
    deleted = []
    q = lambda c: {"numFound": 2, "docs": [{"url": u1}, {"url": u2}]}  # noqa: E731
    r, _, asked = go(st, {u1: 404}, delete=deleted.append, query=q)
    assert u1 in asked and deleted == []                                       # first strike: noted only
    assert u1 in json.loads((st / "liveness.json").read_text(encoding="utf-8"))
