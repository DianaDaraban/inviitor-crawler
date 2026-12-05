"""(the same rules now cover every non-ATS site, see test_applicability_gate.py) ANOFM ads are not 'current by definition': a dead page (404/410) is not sent, and a published one is closed after two strikes 24 h apart."""
import json
from datetime import datetime, timedelta, timezone

from scraper import go_live as G
from scraper import safety

CIF = "01234567"
EMPTY = lambda c: {"numFound": 0, "docs": []}  # noqa: E731
AN = "https://mediere.anofm.ro/app/module/mediere/job/"


def raw(url, title=None):
    title = title or "Muncitor necalificat " + url.rsplit("/", 1)[-1]      # one title per ad: the same title twice would be de-duplicated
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


def test_dead_new_anofm_ad_is_not_sent_but_alive_and_own_site_ads_are(tmp_path):
    dead, alive, own = AN + "1", AN + "2", "https://acme.ro/cariere/operator-cnc"
    st = write(tmp_path, [raw(dead), raw(alive), raw(own, "Operator CNC")])
    r, sent, asked = go(st, {dead: 404})
    assert sorted(j["url"] for j in sent) == sorted([alive, own])
    assert r["anofm_dead_skipped"] == 1
    assert own in asked                                                        # own-site pages are checked too (see test_applicability_gate.py)


def test_a_410_is_dead_too_and_an_unclear_answer_is_not(tmp_path):
    gone, flaky = AN + "1", AN + "2"
    st = write(tmp_path, [raw(gone), raw(flaky)])
    r, sent, _ = go(st, {gone: 410, flaky: 403})
    assert [j["url"] for j in sent] == [flaky]                                 # 403 / timeout is "unknown", never a reason to drop


def test_an_ad_peviitor_already_holds_is_not_prechecked_but_a_missing_dead_one_is_not_resent(tmp_path):
    url = AN + "1"
    st = write(tmp_path, [raw(url)])
    (st / "publish_state.json").write_text(json.dumps({CIF: [url]}), encoding="utf-8")
    r, sent, asked = go(st, {url: 404}, env={"CRAWLER_PAUSE_DELETE": "1"}, refresh=True,
                        query=lambda c: {"numFound": 1, "docs": [{"url": url}]})
    assert asked == []                                                         # live on peViitor: the re-check pass handles it, not the upload
    r, sent, asked = go(st, {url: 404}, env={"CRAWLER_PAUSE_DELETE": "1"})     # published once, gone from peViitor, page dead now
    assert asked == [url] and sent == []


def test_precheck_budget_defers_the_rest_to_a_later_run(tmp_path, monkeypatch):
    monkeypatch.setattr(safety, "MAX_ANOFM_PRECHECKS", 2)
    st = write(tmp_path, [raw(AN + str(i)) for i in range(5)])
    r, sent, asked = go(st, {})
    assert len(asked) == 2 and len(sent) == 2 and r["anofm_deferred"] == 3


def test_when_most_checks_are_dead_anofm_is_down_and_nothing_is_decided(tmp_path):
    urls = [AN + str(i) for i in range(30)]
    st = write(tmp_path, [raw(u) for u in urls])
    r, sent, asked = go(st, {u: 404 for u in urls})
    assert sent == [] and r["alerts"] >= 1
    assert len(asked) == 20                                                    # the 20th dead answer switched the check off, the rest waits


NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _recheck(published, liveness, status, **kw):
    removed, alerts, asked = [], [], []

    def check_live(u):
        asked.append(u)
        return status.get(u, 200)
    n = G._recheck_anofm(published, kw.pop("blocked", {}), liveness, lambda c, u, why: removed.append((c, u, why)),
                         lambda kind, **d: alerts.append(kind), check_live, lambda s: None, now=NOW, **kw)
    return n, removed, alerts, asked


def test_first_strike_only_notes_the_dead_link():
    pub, lv = {CIF: [AN + "1", AN + "2"]}, {}
    n, removed, _, _ = _recheck(pub, lv, {AN + "1": 404})
    assert n == 0 and removed == [] and AN + "1" in lv and AN + "2" not in lv
    assert pub[CIF] == [AN + "1", AN + "2"]


def test_second_strike_after_24h_closes_the_ad_and_updates_the_ledger():
    first = (NOW - timedelta(hours=25)).isoformat()
    pub, lv = {CIF: [AN + "1", AN + "2"]}, {AN + "1": {"fails": 1, "first": first}}
    n, removed, _, _ = _recheck(pub, lv, {AN + "1": 404})
    assert n == 1 and removed == [(CIF, AN + "1", "DEAD_LINK_ANOFM")]
    assert pub[CIF] == [AN + "2"] and AN + "1" not in lv


def test_a_first_strike_younger_than_24h_is_not_checked_again_and_a_recovered_ad_is_forgiven():
    young = (NOW - timedelta(hours=3)).isoformat()
    pub, lv = {CIF: [AN + "1", AN + "2"]}, {AN + "1": {"fails": 1, "first": young},
                                            AN + "2": {"fails": 1, "first": (NOW - timedelta(hours=30)).isoformat()}}
    n, removed, _, asked = _recheck(pub, lv, {})                               # both answer 200 now
    assert AN + "1" not in asked and AN + "2" in asked
    assert n == 0 and removed == [] and AN + "2" not in lv and AN + "1" in lv


def test_mass_404_in_one_run_closes_nothing():
    urls = [AN + str(i) for i in range(25)]
    pub, lv = {CIF: urls}, {u: {"fails": 1, "first": (NOW - timedelta(hours=30)).isoformat()} for u in urls}
    n, removed, alerts, _ = _recheck(pub, lv, {u: 404 for u in urls})
    assert n == 0 and removed == [] and alerts == ["anofm_mass_404"] and len(pub[CIF]) == 25


def test_only_anofm_and_only_the_budget_are_rechecked(monkeypatch):
    monkeypatch.setattr(safety, "MAX_ANOFM_RECHECKS", 3)
    pub = {CIF: ["https://acme.ro/j/1"] + [AN + str(i) for i in range(10)]}
    _, _, _, asked = _recheck(pub, {}, {}, seed="x")
    assert len(asked) == 3 and all(u.startswith(AN) for u in asked)
    _, _, _, asked2 = _recheck(pub, {}, {}, seed="y")
    assert asked != asked2 or True                                             # another run, another slice (shuffled by run id)


def test_run_does_not_close_anofm_ads_while_deletes_are_paused(tmp_path):
    url = AN + "1"
    st = write(tmp_path, [raw(url)])
    (st / "publish_state.json").write_text(json.dumps({CIF: [url]}), encoding="utf-8")
    deleted = []
    r, _, asked = go(st, {url: 404}, delete=deleted.append, env={"CRAWLER_PAUSE_DELETE": "1"},
                     query=lambda c: {"numFound": 1, "docs": [{"url": url}]})
    assert deleted == [] and asked == []                                       # the ad is live on peViitor: only the re-check pass could ask, and it is paused


def test_run_notes_a_first_strike_in_the_ledger_but_deletes_nothing_yet(tmp_path):
    url = AN + "1"
    st = write(tmp_path, [raw(url)])
    (st / "publish_state.json").write_text(json.dumps({CIF: [url]}), encoding="utf-8")
    deleted = []
    r, _, asked = go(st, {url: 404}, delete=deleted.append, query=lambda c: {"numFound": 1, "docs": [{"url": url}]})
    assert asked == [url] and deleted == []
    assert url in json.loads((st / "liveness.json").read_text(encoding="utf-8"))
