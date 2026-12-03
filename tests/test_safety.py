"""Safety nets of go_live: kill-switches, caps, anomalies, closed jobs, rollback."""
import json
from datetime import datetime, timedelta, timezone

from scraper import go_live as G
from scraper import restore, safety

CIF = "01234567"
NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
EMPTY = lambda c: {"numFound": 0, "docs": []}  # noqa: E731


def raw(i, **kw):
    base = {"url": f"https://x.ro/j/{i}", "title": f"Contabil nivel {i}", "company": "acme srl", "cif": "1234567", "location": ["Bucuresti"],
            "date": "2026-11-19T00:00:00Z", "status": "scraped"}
    base.update(kw)
    return base


def write(tmp_path, rows, firm_rows=None):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return st


def ledger(st, published=None, history=None):
    if published is not None:
        (st / "publish_state.json").write_text(json.dumps(published), encoding="utf-8")
    if history is not None:
        (st / "firm_history.json").write_text(json.dumps(history), encoding="utf-8")


def go(st, **kw):
    kw.setdefault("companies", False)
    kw.setdefault("blocked", {})
    kw.setdefault("query", EMPTY)
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("env", {})
    sent = []
    kw.setdefault("upload", sent.extend)
    return G.run(st, **kw), sent


def test_pause_publish_writes_nothing(tmp_path):
    st = write(tmp_path, [raw(1)])
    r, sent = go(st, env={"CRAWLER_PAUSE_PUBLISH": "1"})
    assert r["paused"] is True and sent == [] and not (st / "publish_state.json").exists()
    r, sent = go(st, env={"CRAWLER_PUBLISH": "false"})
    assert r["paused"] is True and sent == []


def test_pause_delete_keeps_the_junk_but_still_publishes(tmp_path):
    st = write(tmp_path, [raw(1), raw(2, title="Apartament 2 Camere")])
    ledger(st, {CIF: ["https://x.ro/j/2"]})
    deleted = []
    r, sent = go(st, env={"CRAWLER_PAUSE_DELETE": "1"}, purge=True, delete=deleted.append)
    assert deleted == [] and r["jobs_purged"] == 0 and len(sent) == 1


def test_upload_cap_stops_the_run_and_raises_an_alert(tmp_path):
    rows = [raw(i, cif=str(i + 1)) for i in range(1, 4)]
    st = write(tmp_path, rows)
    r, sent = go(st, caps={"upserts": 2})
    assert r["jobs_sent"] == 2 and r["alerts"] == 1
    assert json.loads((st / "alerts.json").read_text())[0]["type"] == "cap_upserts"


def test_new_firm_cap(tmp_path):
    rows = [raw(i, cif=str(i + 10)) for i in range(1, 4)]
    st = write(tmp_path, rows)
    r, sent = go(st, caps={"new_firms": 1})
    assert r["firms_new"] == 1 and len(sent) == 1 and r["alerts"] >= 1


def test_spike_firm_gets_no_new_jobs_but_keeps_the_old_ones(tmp_path):
    rows = [raw(i) for i in range(25)]
    st = write(tmp_path, rows)
    ledger(st, {CIF: ["https://x.ro/j/0"]}, {CIF: [2, 2, 2]})
    r, sent = go(st, query=lambda c: {"numFound": 1, "docs": [{"url": "https://x.ro/j/0"}]})
    assert sent == [] and r["alerts"] == 1
    assert json.loads((st / "alerts.json").read_text())[0]["type"] == "suspect_spike"


def test_classify():
    assert safety.classify(0, [4, 5, 6]) == "suspect_zero"
    assert safety.classify(0, [1, 2, 1]) == ""
    assert safety.classify(30, [3, 3, 3]) == "suspect_spike"
    assert safety.classify(30, [20, 25, 30]) == ""
    assert safety.classify(5, []) == ""


def healthy(method, **kw):
    return {"cif": CIF, "company": "ACME", "method": method, "flags": [], "layers": [{"layer": "ats", "state": "ok", "n": 3}], **kw}


def test_job_absent_from_a_healthy_ats_answer_is_closed_and_archived(tmp_path):
    st = write(tmp_path, [raw(1)])
    ledger(st, {CIF: ["https://x.ro/j/1", "https://x.ro/j/2"]})
    deleted = []
    r, _ = go(st, firm_rows={CIF: healthy("greenhouse")}, delete=deleted.append, run_id="R1",
              query=lambda c: {"numFound": 2, "docs": [{"url": "https://x.ro/j/1"}, {"url": "https://x.ro/j/2"}]})
    assert deleted == ["https://x.ro/j/2"] and r["jobs_closed"] == 1
    assert json.loads((st / "publish_state.json").read_text())[CIF] == ["https://x.ro/j/1"]
    rows = safety.read_archive(st / "deleted_jobs.jsonl")
    assert rows[0]["reason"] == "ABSENT_FROM_ATS" and rows[0]["run_id"] == "R1"


def test_nothing_is_closed_for_an_unhealthy_or_non_ats_crawl_or_when_most_would_go(tmp_path):
    st = write(tmp_path, [raw(1)])
    ledger(st, {CIF: ["https://x.ro/j/1", "https://x.ro/j/2"]})
    deleted = []
    q = lambda c: {"numFound": 2, "docs": [{"url": "https://x.ro/j/1"}, {"url": "https://x.ro/j/2"}]}  # noqa: E731
    go(st, firm_rows={CIF: healthy("greenhouse", flags=["truncated"])}, delete=deleted.append, query=q)
    go(st, firm_rows={CIF: healthy("listing")}, delete=deleted.append, query=q)
    assert deleted == []
    assert safety.absent_from_ats([f"u{i}" for i in range(10)], {"u1"}, healthy("lever"), "") == []   # 9 of 10 gone: suspicious


def test_dead_link_needs_two_sightings_24_hours_apart():
    pub = {CIF: ["https://x.ro/j/1", "https://x.ro/j/2"]}
    jobs = {CIF: [{"url": "https://x.ro/j/1", "company": "ACME"}]}
    rows = {CIF: healthy("listing")}
    liveness, removed = {}, []
    args = (pub, jobs, rows, {}, set(), {}, liveness, lambda c, u, why: removed.append((u, why)), lambda *a, **k: None)
    G._close_vanished(*args, lambda u: 404, lambda s: None, now=NOW)
    assert removed == [] and liveness["https://x.ro/j/2"]["fails"] == 1
    G._close_vanished(*args, lambda u: 404, lambda s: None, now=NOW + timedelta(hours=2))
    assert removed == []                                                       # same day: not a second strike
    n = G._close_vanished(*args, lambda u: 404, lambda s: None, now=NOW + timedelta(hours=25))
    assert removed == [("https://x.ro/j/2", "DEAD_LINK")] and n == 1
    pub2 = {CIF: ["https://x.ro/j/9", "https://x.ro/j/1"]}
    G._close_vanished(pub2, jobs, rows, {}, set(), {}, liveness, lambda *a: removed.append(a), lambda *a, **k: None, lambda u: 200, lambda s: None, now=NOW)
    assert "https://x.ro/j/9" not in liveness                                  # it answered again: forgotten


def test_suspect_zero_firm_is_left_alone_with_an_alert():
    pub = {CIF: ["https://x.ro/j/1"]}
    removed, alerts = [], []
    G._close_vanished(pub, {}, {CIF: healthy("greenhouse")}, {}, set(), {CIF: [5, 5, 5]}, {},
                      lambda *a: removed.append(a), lambda kind, **k: alerts.append(kind), lambda u: 404, lambda s: None, now=NOW)
    assert removed == [] and alerts == ["suspect_zero"]


def test_restore_puts_back_what_a_run_deleted(tmp_path):
    led = tmp_path
    job = {"url": "https://x.ro/j/2", "title": "Contabil", "company": "ACME", "cif": CIF}
    safety.archive_deleted(led / "deleted_jobs.jsonl", "R1", "DEAD_LINK", CIF, job["url"], job)
    safety.archive_deleted(led / "deleted_jobs.jsonl", "R1", "REJECTED:X", CIF, "https://x.ro/j/3", None)
    safety.archive_deleted(led / "deleted_jobs.jsonl", "R2", "DEAD_LINK", CIF, "https://x.ro/j/4", job)
    sent = []
    dry = restore.restore(led, "R1", dry_run=True, upload=sent.extend)
    assert dry["matched"] == 2 and dry["restorable"] == 1 and dry["no_payload"] == 1 and sent == []
    res = restore.restore(led, "R1", upload=sent.extend)
    assert res["restored"] == 1 and sent == [job]
    assert json.loads((led / "publish_state.json").read_text())[CIF] == ["https://x.ro/j/2"]


def test_only_crawler_variable_names_are_read():
    assert safety.switches({"CRAWLER_PAUSE_PUBLISH": "1"})["publish"] is True
    assert safety.switches({"CRAWLER_PUBLISH": "false"})["publish"] is True
    assert safety.switches({"CRAWLER_PAUSE_DELETE": "true"})["delete"] is True
    assert safety.switches({"KONIG_PAUSE_PUBLISH": "1", "KONIG_PAUSE_DELETE": "1"}) == {"publish": False, "delete": False}
    assert safety.switches({}) == {"publish": False, "delete": False}
    assert safety.env_var({"CRAWLER_X": "new", "KONIG_X": "old"}, "X") == "new"
    assert safety.env_var({"KONIG_X": "old"}, "X") is None
    assert safety.env_var({}, "X") is None
