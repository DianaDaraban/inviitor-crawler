import json

from scraper import go_live as publish


def _raw(**kw):
    base = {"url": "https://x.ro/j/1", "title": "  Sofer   categoria B ", "company": "acme srl", "cif": "1234567",
            "location": ["Bucuresti"], "date": "2026-11-19T00:00:00Z", "status": "scraped"}
    base.update(kw)
    return base


def test_clean_job_standardizes_company_cif_location_and_title():
    j = publish.clean_job(_raw())
    assert j["company"] == "ACME SRL" and j["cif"] == "01234567"
    assert j["location"] == ["București"] and j["title"] == "Sofer categoria B"
    assert j["status"] == "scraped" and "workmode" not in j


def test_clean_job_unknown_location_becomes_romania_and_bad_workmode_is_dropped():
    j = publish.clean_job(_raw(location=["Nowhereville"], workmode="telework"))
    assert j["location"] == ["România"] and "workmode" not in j
    assert publish.clean_job(_raw(workmode="Remote"))["workmode"] == "remote"


def test_clean_job_rejects_bad_url_and_html_title():
    assert publish.clean_job(_raw(url="ftp://x")) is None
    assert publish.clean_job(_raw(title="<b>x</b>")) is None
    assert publish.clean_job(_raw(url="")) is None


def _write(tmp_path, rows):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return st


def test_run_uploads_dedups_and_remembers(tmp_path):
    st = _write(tmp_path, [_raw(), _raw(), _raw(url="https://x.ro/j/2", title="Contabil")])
    sent = []
    r = publish.run(st, companies=False, blocked={"99999999": "x"}, query=lambda c: {"numFound": 0, "docs": []},
                    upload=lambda jobs: sent.extend(jobs), sleep=lambda s: None)
    assert r["firms_published"] == 1 and r["jobs_sent"] == 2 and len(sent) == 2
    state = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert sorted(state["01234567"]) == ["https://x.ro/j/1", "https://x.ro/j/2"]
    sent.clear()
    r2 = publish.run(st, companies=False, blocked={}, query=lambda c: {"numFound": 2, "docs": [{"url": u} for u in state["01234567"]]},
                     upload=lambda jobs: sent.extend(jobs), sleep=lambda s: None)
    assert r2["jobs_sent"] == 0 and sent == []


def test_run_skips_blocked_firms_and_firms_of_other_scrapers(tmp_path):
    st = _write(tmp_path, [_raw(), _raw(cif="2", url="https://y.ro/1")])
    sent = []
    r = publish.run(st, companies=False, blocked={"00000002": "has a scraper in the fleet"},
                    query=lambda c: {"numFound": 1, "docs": [{"url": "https://other/1"}]},
                    upload=lambda jobs: sent.extend(jobs), sleep=lambda s: None)
    assert sent == [] and r["firms_skipped"] == 2
    log = [json.loads(l) for l in (st / "publish_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any("another scraper" in x.get("reason", "") for x in log)


def test_run_does_not_write_when_the_api_query_fails(tmp_path):
    st = _write(tmp_path, [_raw()])

    def boom(c):
        raise RuntimeError("api down")

    sent = []
    r = publish.run(st, companies=False, blocked={}, query=boom, upload=lambda jobs: sent.extend(jobs), sleep=lambda s: None)
    assert sent == [] and r["firms_skipped"] == 1


def test_preview_sends_nothing(tmp_path):
    st = _write(tmp_path, [_raw()])
    sent = []
    r = publish.run(st, preview=True, companies=False, blocked={}, query=lambda c: {"numFound": 0, "docs": []},
                    upload=lambda jobs: sent.extend(jobs), sleep=lambda s: None)
    assert sent == [] and r["firms_published"] == 1 and not (st / "publish_state.json").exists()


def test_existing_jobs_treats_404_no_jobs_as_empty_and_other_errors_as_errors(monkeypatch):
    def no_jobs(cif):
        raise RuntimeError('API jobs query error: 404 - {"error":"No jobs for CIF 06818298"}')

    monkeypatch.setattr(publish.api, "query_solr", no_jobs)
    assert publish.existing_jobs("06818298") == {"numFound": 0, "docs": []}

    def broken(cif):
        raise RuntimeError("API jobs query error: 500 - boom")

    monkeypatch.setattr(publish.api, "query_solr", broken)
    try:
        publish.existing_jobs("06818298")
    except RuntimeError:
        return
    raise AssertionError("a 500 must not be treated as empty")


def test_ledger_folder_is_separate_from_the_state(tmp_path):
    st = _write(tmp_path, [_raw()])
    led = tmp_path / "ledger"
    publish.run(st, ledger=led, companies=False, blocked={}, query=lambda c: {"numFound": 0, "docs": []},
                upload=lambda jobs: None, sleep=lambda s: None)
    assert (led / "publish_state.json").exists() and (led / "publish_log.jsonl").exists()
    assert not (st / "publish_state.json").exists()


def _co_run(tmp_path, exists, recs, put, rows=None):
    st = _write(tmp_path, rows or [_raw(cif="1234567")])
    (st / "docs_site.jsonl").write_text(json.dumps({"id": "01234567", "website": ["https://acme.ro"]}) + "\n", encoding="utf-8")
    sent = []
    r = publish.run(st, blocked={}, query=lambda c: {"numFound": 0, "docs": []}, upload=lambda jobs: sent.extend(jobs),
                    exists=exists, anaf=lambda cifs, today: recs, put_company=put, sleep=lambda s: None)
    return st, sent, r


REC = {"01234567": {"name": "Acme SRL", "address": "Str. X, Municipiul Sibiu, Sibiu", "inactive": False}}


def test_missing_company_is_created_from_anaf_then_jobs_are_sent(tmp_path):
    put = []
    st, sent, r = _co_run(tmp_path, lambda c: False, REC, put.append)
    assert r["companies_created"] == 1 and len(put) == 1 and len(sent) == 1
    d = put[0]
    assert d["id"] == "01234567" and d["company"] == "ACME SRL" and d["status"] == "activ"
    assert d["website"] == ["https://acme.ro"] and d["existingJobsCount"] == [1] and d["location"]
    assert json.loads((st / "companies_state.json").read_text(encoding="utf-8")) == ["01234567"]


def test_existing_company_is_never_overwritten(tmp_path):
    put = []
    _, sent, r = _co_run(tmp_path, lambda c: True, {}, put.append)
    assert put == [] and r["companies_existing"] == 1 and len(sent) == 1


def test_inactive_or_unknown_company_blocks_the_firms_jobs(tmp_path):
    put = []
    bad = {"01234567": {**REC["01234567"], "inactive": True}}
    _, sent, r = _co_run(tmp_path, lambda c: False, bad, put.append)
    assert put == [] and sent == [] and r["firms_skipped"] == 1
    _, sent2, r2 = _co_run(tmp_path / "b", lambda c: False, {}, put.append)
    assert put == [] and sent2 == [] and r2["firms_skipped"] == 1


def test_company_failure_skips_the_firm_but_not_the_run(tmp_path):
    def boom(doc):
        raise RuntimeError("PUT failed")

    _, sent, r = _co_run(tmp_path, lambda c: False, REC, boom)
    assert sent == [] and r["firms_skipped"] == 1 and r["companies_created"] == 0


def test_a_url_shared_by_several_firms_goes_to_one_firm_only(tmp_path):
    rows = [_raw(cif="1", company="ALPHA SRL", url="https://acme.ro/jobs/1"),
            _raw(cif="2", company="ACME SRL", url="https://acme.ro/jobs/1"),
            _raw(cif="2", company="ACME SRL", url="https://acme.ro/jobs/2", title="Contabil sef"),
            _raw(cif="3", company="OTHER SRL", url="https://x.ro/a"), _raw(cif="4", company="OTHER2 SRL", url="https://x.ro/a")]
    st = _write(tmp_path, rows)
    by = publish.load_jobs(st / "out" / "jobs.jsonl")
    urls = {c: sorted(j["url"] for j in js) for c, js in by.items()}
    assert urls["00000002"] == ["https://acme.ro/jobs/1", "https://acme.ro/jobs/2"]   # name matches the host
    assert "00000001" not in urls                                                       # lost its only (shared) job
    assert urls["00000003"] == ["https://x.ro/a"] and "00000004" not in urls            # no name match: lowest CIF


def test_junk_titles_and_aggregator_pages_are_not_jobs():
    for title in ["Accept all", "\u00bb Cite\u0219te mai mult\u2026", "candida\u021bii entry-level", "Locuri de Munca - Anunturi Oferte Joburi Full Time",
                  "\U0001F9C2\u26EA Din ad\u00e2ncurile Salinei", "ab", "Cariere"]:
        assert publish.clean_job(_raw(title=title)) is None, title
    assert publish.clean_job(_raw(url="https://www.ejobs.ro/user/locuri-de-munca/x")) is None
    for ok in ["Contabil", "Operator produc\u021bie", "Sales Engineer", "Aplicant suport clien\u021bi"]:
        assert publish.clean_job(_raw(title=ok)) is not None, ok


# --- QA issues #7-#19: purge, refresh, repair ---------------------------------------------------------------------------

def _state(st, published):
    (st / "publish_state.json").write_text(json.dumps(published), encoding="utf-8")


def _noop_upload(jobs):
    return None


def test_purge_deletes_only_published_jobs_that_the_cleaning_now_rejects(tmp_path):
    st = _write(tmp_path, [_raw(), _raw(url="https://x.ro/j/2", title="Apartament 2 Camere")])
    _state(st, {"01234567": ["https://x.ro/j/1", "https://x.ro/j/2", "https://x.ro/j/gone"]})
    deleted = []
    r = publish.run(st, companies=False, blocked={}, purge=True, delete=deleted.append,
                    query=lambda c: {"numFound": 1, "docs": [{"url": "https://x.ro/j/1"}]}, upload=_noop_upload, sleep=lambda s: None)
    assert deleted == ["https://x.ro/j/2"] and r["jobs_purged"] == 1  # "gone" vanished from the site: inviitor-crawler never deletes those
    state = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert state["01234567"] == ["https://x.ro/j/1", "https://x.ro/j/gone"]


def test_purge_preview_deletes_nothing_and_blocked_firms_are_never_purged(tmp_path):
    st = _write(tmp_path, [_raw(title="Apartament 2 Camere")])
    _state(st, {"01234567": ["https://x.ro/j/1"]})
    deleted = []
    r = publish.run(st, companies=False, blocked={}, purge=True, preview=True, delete=deleted.append,
                    query=lambda c: {"numFound": 0, "docs": []}, upload=_noop_upload, sleep=lambda s: None)
    assert deleted == [] and r["jobs_purged"] == 1
    r = publish.run(st, companies=False, blocked={"01234567": "reserved"}, purge=True, delete=deleted.append,
                    query=lambda c: {"numFound": 0, "docs": []}, upload=_noop_upload, sleep=lambda s: None)
    assert deleted == [] and r["jobs_purged"] == 0


def test_firm_with_only_junk_left_is_excluded_and_logged(tmp_path):
    st = _write(tmp_path, [_raw(title="Apartament 2 Camere"), _raw(url="https://x.ro/j/2", title="Apartament 3 Camere")])
    _state(st, {"01234567": ["https://x.ro/j/1", "https://x.ro/j/2"]})
    deleted = []
    r = publish.run(st, companies=False, blocked={}, purge=True, delete=deleted.append,
                    query=lambda c: {"numFound": 0, "docs": []}, upload=_noop_upload, sleep=lambda s: None)
    assert sorted(deleted) == ["https://x.ro/j/1", "https://x.ro/j/2"] and r["firms_excluded"] == 1 and r["jobs_sent"] == 0
    log = (st / "publish_log.jsonl").read_text(encoding="utf-8")
    assert '"firm-excluded"' in log


def test_purge_aborts_when_a_rule_would_wipe_out_a_big_share(tmp_path):
    urls = [f"https://x.ro/j/{i}" for i in range(60)]
    st = _write(tmp_path, [_raw(url=u, title="Apartament 2 Camere") for u in urls])
    _state(st, {"01234567": urls})
    deleted = []
    r = publish.run(st, companies=False, blocked={}, purge=True, delete=deleted.append,
                    query=lambda c: {"numFound": 0, "docs": []}, upload=_noop_upload, sleep=lambda s: None)
    assert deleted == [] and r["jobs_purged"] == 0
    assert '"purge-aborted"' in (st / "publish_log.jsonl").read_text(encoding="utf-8")


def test_refresh_resends_published_jobs_with_the_cleaned_fields(tmp_path):
    st = _write(tmp_path, [_raw(title="Operator CNC - Remote 3000 EUR net")])
    _state(st, {"01234567": ["https://x.ro/j/1"]})
    docs = {"numFound": 1, "docs": [{"url": "https://x.ro/j/1"}]}
    sent = []
    publish.run(st, companies=False, blocked={}, query=lambda c: docs, upload=sent.extend, sleep=lambda s: None)
    assert sent == []  # default: an already published job is left alone
    publish.run(st, companies=False, blocked={}, refresh=True, query=lambda c: docs, upload=sent.extend, sleep=lambda s: None)
    assert [(j["title"], j["workmode"], j["salary"]) for j in sent] == [("Operator CNC", "remote", "3000 EUR net")]
    assert json.loads((st / "publish_state.json").read_text(encoding="utf-8"))["01234567"] == ["https://x.ro/j/1"]


def test_refresh_never_touches_jobs_of_another_scraper(tmp_path):
    st = _write(tmp_path, [_raw()])
    sent = []
    publish.run(st, companies=False, blocked={}, refresh=True, query=lambda c: {"numFound": 1, "docs": [{"url": "https://x.ro/j/1"}]},
                upload=sent.extend, sleep=lambda s: None)  # nothing published by us: the existing job belongs to somebody else
    assert sent == []


def test_repair_companies_only_touches_documents_with_the_old_konig_name(tmp_path):
    led = tmp_path / "led"
    led.mkdir()
    (led / "companies_state.json").write_text(json.dumps(["01234567", "00000002"]), encoding="utf-8")
    live = {"01234567": {"id": "01234567", "scraperFile": "konig-python-scraper", "website": ["https://x.ro"]},
            "00000002": {"id": "00000002", "scraperFile": "https://github.com/x/y/actions/workflows/scrape.yml"}}
    put = []
    rec = {"01234567": {"name": "ACME SRL", "address": "Municipiul Arad, Arad", "inactive": False}}
    r = publish.repair_companies(led, fetch=lambda c: live[c], anaf=lambda cifs, today: rec, put_company=put.append, sleep=lambda s: None)
    assert (r["checked"], r["mine"], r["repaired"]) == (2, 1, 1)
    assert put[0]["id"] == "01234567" and put[0]["website"] == ["https://x.ro"]
    assert put[0]["scraperFile"] == "https://raw.githubusercontent.com/peviitor-scrapers/inviitor-crawler/main/.github/workflows/crawler-run.yml"
    put.clear()
    r = publish.repair_companies(led, fetch=lambda c: live[c], preview=True, put_company=put.append, sleep=lambda s: None)
    assert put == [] and r["mine"] == 1 and r["repaired"] == 0
