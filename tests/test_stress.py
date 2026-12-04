"""Stress tests: hostile input, big volume, a flaky API, kill switches. Nothing here touches the network."""
import json
import random
import time

import pytest

from scraper import go_live, safety


def _raw(i=0, cif="1234567", **kw):
    base = {"url": f"https://x{cif}.ro/j/{i}", "title": f"Sofer categoria B {i}", "company": "acme srl", "cif": cif,
            "location": ["Bucuresti"], "date": "2026-11-19T00:00:00Z", "status": "scraped"}
    base.update(kw)
    return base


def _state(tmp_path, rows, raw_text=None):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    text = raw_text if raw_text is not None else "\n".join(json.dumps(r) for r in rows) + "\n"
    (st / "out" / "jobs.jsonl").write_text(text, encoding="utf-8")
    return st


def _run(st, **kw):
    kw.setdefault("companies", False)
    kw.setdefault("blocked", {})
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("query", lambda c: {"numFound": 0, "docs": []})
    kw.setdefault("upload", lambda jobs: None)
    return go_live.run(st, **kw)


# ---- hostile input -----------------------------------------------------------------------------------------------

JUNK = [None, "", " ", "\x00", "‮​", "A" * 200_000, "<script>alert(1)</script>", "😀" * 500, 0, -1, 10**30, 1.5, True,
        [], [None], ["a"] * 5000, {}, {"a": {"b": [1, 2]}}, "javascript:alert(1)", "http://", "https://", "https://" + "a" * 5000,
        "ünïcödé țșăîâ", "NaN", "1e999"]


def test_clean_job_never_raises_on_random_garbage():
    rnd = random.Random(20261204)
    keys = ["url", "title", "company", "cif", "location", "date", "status", "description", "salary", "workmode", "extra"]
    for _ in range(2500):
        raw = {k: rnd.choice(JUNK) for k in rnd.sample(keys, rnd.randint(0, len(keys)))}
        out = go_live.clean_job_why(raw)
        assert isinstance(out, tuple) and len(out) == 2
        job, why = out
        if job is not None:
            assert job["url"].startswith(("http://", "https://")) and job["title"] and "<" not in job["title"]


def test_clean_job_why_gives_a_reason_when_it_rejects():
    for raw in ({}, {"url": "x"}, _raw(url="ftp://x"), _raw(title=""), _raw(title="<b>x</b>"), _raw(cif="")):
        job, why = go_live.clean_job_why(raw)
        if job is None:
            assert why


def test_corrupt_jobs_file_does_not_crash_the_run(tmp_path):
    good = json.dumps(_raw(1))
    text = "\n".join([good, "{not json", "", "\x00\x01\x02", '{"url": "https://a.ro/1"', "[]", "null", "123", good.replace("/1", "/2")]) + "\n"
    st = _state(tmp_path, [], raw_text=text)
    sent = []
    r = _run(st, upload=lambda j: sent.extend(j))
    assert r["jobs_sent"] == len(sent) and r["jobs_sent"] >= 1


def test_empty_and_missing_jobs_file(tmp_path):
    st = _state(tmp_path, [], raw_text="")
    assert _run(st)["jobs_sent"] == 0
    st2 = tmp_path / "none"
    st2.mkdir()
    with pytest.raises(FileNotFoundError):   # an absent crawl output must fail the workflow loudly, never publish 'nothing'
        _run(st2)


def test_huge_fields_are_accepted_or_rejected_but_never_crash(tmp_path):
    rows = [_raw(1, title="T" * 300_000), _raw(2, location=["Bucuresti"] * 20_000), _raw(3, description="d" * 2_000_000),
            _raw(4, url="https://x.ro/" + "a" * 100_000)]
    sent = []
    r = _run(_state(tmp_path, rows), upload=lambda j: sent.extend(j))
    assert r["jobs_sent"] == len(sent)


# ---- volume ------------------------------------------------------------------------------------------------------

def test_volume_respects_caps_drains_and_ends_idempotent(tmp_path):
    firms, per = 400, 6
    rows = [_raw(i, cif=str(1000000 + f)) for f in range(firms) for i in range(per)]
    st = _state(tmp_path, rows)
    live: dict[str, set] = {}

    def query(cif):
        return {"numFound": len(live.get(cif, ())), "docs": [{"url": u} for u in live.get(cif, ())]}

    def upload(jobs):
        for j in jobs:
            live.setdefault(j["cif"], set()).add(j["url"])

    started = time.time()
    total, runs, per_run = 0, 0, []
    while runs < 60:
        r = _run(st, query=query, upload=upload)
        runs += 1
        per_run.append(r["jobs_sent"])
        total += r["jobs_sent"]
        if r["jobs_sent"] == 0:
            break
    assert time.time() - started < 120, "volume run too slow"
    assert max(per_run) <= safety.MAX_NEW_FIRMS_PER_RUN * per    # new firms are admitted gradually, never the whole fleet at once
    assert max(per_run) <= safety.MAX_UPSERTS_PER_RUN + per
    assert total == firms * per, (total, per_run)
    assert per_run[-1] == 0                                       # idempotent once drained
    assert sum(len(v) for v in live.values()) == firms * per      # no duplicate, nothing lost


# ---- a flaky API -------------------------------------------------------------------------------------------------

def test_query_failures_block_writes_for_those_firms_only(tmp_path):
    rows = [_raw(1, cif=str(2000000 + f)) for f in range(60)]
    st = _state(tmp_path, rows)
    sent = []

    def query(cif):
        if int(cif) % 3 == 0:
            raise RuntimeError("HTTP 500")
        return {"numFound": 0, "docs": []}

    r = _run(st, query=query, upload=lambda j: sent.extend(j))
    bad = {j["cif"] for j in sent if int(j["cif"]) % 3 == 0}
    assert not bad and sent and r["firms_skipped"] >= 20


def test_a_firm_of_another_scraper_is_never_written(tmp_path):
    st = _state(tmp_path, [_raw(1), _raw(2)])
    sent = []
    r = _run(st, query=lambda c: {"numFound": 1, "docs": [{"url": "https://someone-else.ro/job"}]}, upload=lambda j: sent.extend(j))
    assert sent == [] and r["firms_skipped"] == 1


def test_upload_that_raises_does_not_corrupt_the_ledger(tmp_path):
    rows = [_raw(i, cif=str(3000000 + i)) for i in range(30)]
    st = _state(tmp_path, rows)
    calls = {"n": 0}
    live = []

    def flaky(jobs):
        calls["n"] += 1
        if calls["n"] % 3 == 0:
            raise RuntimeError("HTTP 503")
        live.extend(j["url"] for j in jobs)

    try:
        _run(st, upload=flaky)
    except Exception:
        pass  # a run may stop; what matters is what the ledger says
    ledger = json.loads((st / "publish_state.json").read_text(encoding="utf-8")) if (st / "publish_state.json").exists() else {}
    recorded = {u for v in ledger.values() for u in v}
    assert recorded <= set(live), "ledger claims jobs that were never accepted by the API"


def test_delete_that_raises_keeps_the_job_in_the_ledger(tmp_path):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    keep = _raw(1)
    bad = _raw(2, title="Oferte de munca pentru contabil in Cluj")  # a listing page: rejected today
    (st / "out" / "jobs.jsonl").write_text(json.dumps(keep) + "\n" + json.dumps(bad) + "\n", encoding="utf-8")
    pub = {"01234567": [keep["url"], bad["url"]]}
    (st / "publish_state.json").write_text(json.dumps(pub), encoding="utf-8")

    def boom(url):
        raise RuntimeError("HTTP 500")

    try:
        _run(st, purge=True, delete=boom, query=lambda c: {"numFound": 2, "docs": [{"url": u} for u in pub["01234567"]]})
    except Exception:
        pass
    ledger = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert bad["url"] in ledger["01234567"], "a failed delete must not be forgotten"


# ---- kill switches and caps --------------------------------------------------------------------------------------

@pytest.mark.parametrize("env", [{"CRAWLER_PAUSE_PUBLISH": "true"}, {"CRAWLER_PAUSE_PUBLISH": "1"}, {"CRAWLER_PUBLISH": "false"},
                                 {"CRAWLER_PAUSE_PUBLISH": "yes", "CRAWLER_PUBLISH": "true"}])
def test_pause_switches_write_nothing(tmp_path, env):
    st = _state(tmp_path, [_raw(i, cif=str(4000000 + i)) for i in range(10)])
    sent, deleted = [], []
    r = _run(st, env=env, purge=True, upload=lambda j: sent.extend(j), delete=lambda u: deleted.append(u))
    assert sent == [] and deleted == [] and r.get("paused")


def test_pause_delete_still_publishes_but_never_deletes(tmp_path):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    bad = _raw(2, title="Oferte de munca pentru contabil in Cluj")
    (st / "out" / "jobs.jsonl").write_text(json.dumps(_raw(1)) + "\n" + json.dumps(bad) + "\n", encoding="utf-8")
    (st / "publish_state.json").write_text(json.dumps({"01234567": [bad["url"]]}), encoding="utf-8")
    deleted = []
    _run(st, env={"CRAWLER_PAUSE_DELETE": "1"}, purge=True, delete=lambda u: deleted.append(u),
         query=lambda c: {"numFound": 1, "docs": [{"url": bad["url"]}]})
    assert deleted == []


def test_purge_that_would_wipe_most_of_the_catalogue_is_aborted(tmp_path):
    n = go_live.PURGE_MIN_GUARD + 40
    cif = "5000001"
    urls = [f"https://x.ro/j/{i}" for i in range(n)]
    rows = [_raw(i, cif=cif, url=u, title="Oferte de munca pentru contabil in Cluj") for i, u in enumerate(urls)]
    st = _state(tmp_path, rows)
    (st / "publish_state.json").write_text(json.dumps({"05000001": urls}), encoding="utf-8")
    deleted = []
    r = _run(st, purge=True, delete=lambda u: deleted.append(u), query=lambda c: {"numFound": n, "docs": [{"url": u} for u in urls]})
    assert deleted == [] and r["jobs_purged"] == 0


def test_max_upserts_cap_is_honoured(tmp_path):
    rows = [_raw(i, cif=str(6000000 + i)) for i in range(200)]
    sent = []
    _run(_state(tmp_path, rows), caps={"upserts": 20}, upload=lambda j: sent.extend(j))
    assert 0 < len(sent) <= 20 + 5


def test_preview_is_read_only_whatever_the_flags(tmp_path):
    st = _state(tmp_path, [_raw(i, cif=str(7000000 + i)) for i in range(15)])
    sent, deleted, companies = [], [], []
    _run(st, preview=True, purge=True, refresh=True, companies=True, exists=lambda c: False, anaf=lambda c, d: {},
         put_company=lambda d: companies.append(d), upload=lambda j: sent.extend(j), delete=lambda u: deleted.append(u))
    assert sent == [] and deleted == [] and companies == []
    assert not (st / "publish_state.json").exists()


def test_two_previews_in_a_row_give_the_same_numbers(tmp_path):
    st = _state(tmp_path, [_raw(i, cif=str(8000000 + i % 7)) for i in range(40)])
    a = _run(st, preview=True)
    b = _run(st, preview=True)
    for k in ("firms_seen", "firms_published", "jobs_sent", "jobs_purged", "quarantined"):
        assert a[k] == b[k]


def test_ledger_is_written_atomically_and_always_parses(tmp_path, monkeypatch):
    st = _state(tmp_path, [_raw(i, cif=str(9000000 + i)) for i in range(12)])
    seen = []
    real = safety.save_json

    def spy(path, data):
        real(path, data)
        assert not path.with_suffix(path.suffix + ".tmp").exists()   # the temp file is renamed, never left behind
        seen.append(path.name)

    monkeypatch.setattr(go_live.safety, "save_json", spy)
    _run(st)
    assert "publish_state.json" in seen
    assert json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert not list(st.glob("*.tmp"))
