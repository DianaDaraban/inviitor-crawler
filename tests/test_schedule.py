"""Adaptive re-crawl and the hard per-firm deadline."""
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from scraper import engine as E
from scraper import schedule as S

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def empty_row(**kw):
    return {"jobs": 0, "anofm": 0, "site": "https://x.ro", "method": "none", "flags": [],
            "layers": [{"layer": "ats", "state": "empty", "n": 0}], **kw}


def test_wait_policy_grows_and_never_jobs_waits_longer():
    assert [S.wait_days(n, False) for n in (0, 1, 2, 3, 4, 5, 9)] == [0, 0, 3, 7, 14, 28, 28]
    assert S.wait_days(6, True) == 14


def test_clean_empty_only_for_a_visit_that_really_looked():
    assert S.clean_empty(empty_row())
    assert not S.clean_empty(empty_row(jobs=2))
    assert not S.clean_empty(empty_row(site=None))
    assert not S.clean_empty(empty_row(flags=["truncated"]))
    assert not S.clean_empty(empty_row(flags=["hard_timeout"]))
    assert not S.clean_empty(empty_row(layers=[{"layer": "listing", "state": "error", "n": 0}]))


def test_streak_builds_then_a_job_or_an_unsure_visit_resets(tmp_path):
    now = [T0]
    sch = S.Schedule(tmp_path / "s.json", now=lambda: now[0])
    sch.record("00000001", empty_row())
    assert sch.due("00000001")                      # first empty visit: still due next pass
    sch.record("00000001", empty_row())
    assert not sch.due("00000001")                  # second: waits 3 days
    now[0] = T0 + timedelta(days=4)
    assert sch.due("00000001")
    sch.record("00000001", empty_row())             # third empty: 7 days
    now[0] += timedelta(days=6)
    assert not sch.due("00000001")
    now[0] += timedelta(days=2)
    assert sch.due("00000001")
    sch.record("00000001", empty_row(jobs=3))       # a real find: hot again
    assert sch.due("00000001") and sch.data["00000001"]["ever_jobs"] is True


def test_unsure_visit_does_not_push_a_new_firm_into_waiting(tmp_path):
    sch = S.Schedule(tmp_path / "s.json", now=lambda: T0)
    for _ in range(5):
        sch.record("00000002", empty_row(flags=["truncated"]))
    assert sch.due("00000002")


def test_schedule_survives_a_restart(tmp_path):
    sch = S.Schedule(tmp_path / "s.json", now=lambda: T0)
    sch.record("00000003", empty_row())
    sch.record("00000003", empty_row())
    sch.save()
    again = S.Schedule(tmp_path / "s.json", now=lambda: T0)
    assert not again.due("00000003") and again.stats()["waiting"] == 1


def test_run_all_skips_firms_that_are_waiting_and_writes_a_skipped_row(tmp_path):
    now = [T0]
    sch = S.Schedule(tmp_path / "schedule.json", now=lambda: now[0])
    docs = [{"id": "00000001", "company": "Alfa", "website": ["alfa.ro"]}]
    pages = {"https://alfa.ro": "<html><body>Despre noi</body></html>"}

    def fetch(url):
        if url not in pages:
            raise OSError("404")
        return pages[url]

    kw = dict(fetch=fetch, status=lambda u: 200, anofm_post=lambda u, b: {"rows": []}, schedule=sch, websites={"00000001": "alfa.ro"})
    E.run_all(docs, tmp_path / "p1", **kw)
    E.run_all(docs, tmp_path / "p2", **kw)           # second empty visit: now it waits 3 days
    rep = E.run_all(docs, tmp_path / "p3", **{**kw, "fetch": lambda u: pytest.fail("a waiting firm was fetched")})
    rows = [json.loads(l) for l in (tmp_path / "p3" / "jobs_by_firm.jsonl").read_text().splitlines()]
    assert rows[0]["method"] == "skipped" and rows[0]["flags"] == ["cold_skip"] and rep["firms_left"] == 0
    now[0] = T0 + timedelta(days=4)
    E.run_all(docs, tmp_path / "p4", **kw)
    rows4 = [json.loads(l) for l in (tmp_path / "p4" / "jobs_by_firm.jsonl").read_text().splitlines()]
    assert rows4[0]["method"] == "none"              # due again: visited for real


def test_call_with_deadline_gives_up_on_a_hung_firm_and_passes_results_and_errors():
    block = threading.Event()
    with pytest.raises(E.HardTimeout):
        E._call_with_deadline(lambda: block.wait(5) or {}, 0.2)
    block.set()
    assert E._call_with_deadline(lambda: {"ok": 1}, 2) == {"ok": 1}
    with pytest.raises(ZeroDivisionError):
        E._call_with_deadline(lambda: 1 / 0, 2)
