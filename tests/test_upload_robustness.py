"""Upload robustness (Diana): jobs we sent but the ledger forgot are adopted, not mistaken for another scraper's; one firm's failed
upload does not end the run; a fork / copy of the repository never writes to peViitor."""
import json

from scraper import go_live as G
from scraper import safety
from scraper.company_doc import ACTIONS_PAGE_FILE, SCRAPER_FILE

CIF = "01234567"
SITE = "https://acme.ro/cariere/"
EMPTY = lambda c: {"numFound": 0, "docs": []}  # noqa: E731


def raw(url, title, cif="1234567"):
    return {"url": url, "title": title, "company": "acme srl", "cif": cif, "location": ["Iasi"],
            "date": "2026-11-19T00:00:00Z", "status": "scraped"}


def write(tmp_path, rows):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return st


def go(st, **kw):
    kw.update(companies=False, blocked={}, sleep=lambda s: None)
    kw.setdefault("env", {})
    kw.setdefault("query", EMPTY)
    sent = []
    kw.setdefault("upload", sent.extend)
    return G.run(st, **kw), sent


def live(*urls):
    return lambda c: {"numFound": len(urls), "docs": [{"url": u} for u in urls]}


def test_jobs_we_were_about_to_send_are_adopted_when_the_ledger_lost_them(tmp_path):
    a, b = SITE + "1", SITE + "2"
    st = write(tmp_path, [raw(a, "Operator CNC"), raw(b, "Contabil senior")])
    (st / "pending_uploads.json").write_text(json.dumps({CIF: [a]}), encoding="utf-8")
    r, sent = go(st, query=live(a))                                           # a is live, the ledger is empty
    assert r["jobs_adopted"] == 1 and r["firms_skipped"] == 0
    assert [j["url"] for j in sent] == [b]                                     # b was never sent: it goes now
    ledger = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert sorted(ledger[CIF]) == sorted([a, b])
    assert json.loads((st / "pending_uploads.json").read_text(encoding="utf-8")) == {}


def test_jobs_of_a_firm_whose_company_document_is_ours_are_adopted_if_we_scraped_them(tmp_path):
    a = SITE + "1"
    st = write(tmp_path, [raw(a, "Operator CNC")])
    r, _ = go(st, query=live(a), owner_doc=lambda c: {"id": c, "scraperFile": SCRAPER_FILE})
    assert r["jobs_adopted"] == 1 and r["firms_skipped"] == 0
    r2, _ = go(write(tmp_path / "x", [raw(a, "Operator CNC")]), query=live(a), owner_doc=lambda c: {"id": c, "scraperFile": ACTIONS_PAGE_FILE})
    assert r2["jobs_adopted"] == 1                                             # the old Actions-page link is still ours


def test_foreign_jobs_keep_the_firm_skipped(tmp_path):
    a, other = SITE + "1", "https://other.ro/job/9"
    st = write(tmp_path, [raw(a, "Operator CNC")])
    r, sent = go(st, query=live(a, other), owner_doc=lambda c: {"id": c, "scraperFile": SCRAPER_FILE})
    assert r["firms_skipped"] == 1 and sent == []                              # `other` is not in our scrape: someone else's job
    st2 = write(tmp_path / "y", [raw(a, "Operator CNC")])
    r2, sent2 = go(st2, query=live(a), owner_doc=lambda c: {"id": c, "scraperFile": "https://raw.githubusercontent.com/peviitor-scrapers/x/main/.github/workflows/scrape.yml"})
    assert r2["firms_skipped"] == 1 and sent2 == [] and not r2.get("jobs_adopted")   # the company belongs to another scraper
    st3 = write(tmp_path / "z", [raw(a, "Operator CNC")])
    r3, _ = go(st3, query=live(a))                                             # no owner lookup, no pending: unchanged behaviour
    assert r3["firms_skipped"] == 1


def test_a_failed_upload_does_not_end_the_run_and_the_next_run_recovers(tmp_path):
    bad, ok = "https://bad.ro/j/1", "https://good.ro/j/1"
    st = write(tmp_path, [raw(bad, "Operator CNC", cif="1111111"), raw(ok, "Contabil senior", cif="2222222")])
    sent = []

    def upload(chunk):
        if any("bad.ro" in j["url"] for j in chunk):
            raise RuntimeError("API 500")
        sent.extend(chunk)
    r, _ = go(st, upload=upload)
    assert r["firms_failed"] == 1 and [j["url"] for j in sent] == [ok]
    assert r["alerts"] >= 1
    pending = json.loads((st / "pending_uploads.json").read_text(encoding="utf-8"))
    assert pending == {"01111111": [bad]} or pending == {"1111111": [bad]} or list(pending.values()) == [[bad]]
    ledger = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert bad not in [u for v in ledger.values() for u in v]


def test_the_api_down_stops_sending_after_five_firms_in_a_row(tmp_path, monkeypatch):
    monkeypatch.setattr(safety, "MAX_FAILED_FIRMS_IN_A_ROW", 3)
    rows = [raw("https://f%d.ro/j/1" % i, "Operator CNC %d" % i, cif=str(1000000 + i)) for i in range(8)]
    st = write(tmp_path, rows)
    calls = []

    def upload(chunk):
        calls.append(chunk)
        raise RuntimeError("API down")
    r, _ = go(st, upload=upload)
    assert len(calls) == 3 and r["firms_failed"] == 3


def test_a_fork_or_copy_never_writes():
    assert safety.writes_allowed(None) and safety.writes_allowed("")
    assert safety.writes_allowed("TheTatu13/inviitor-crawler") and safety.writes_allowed("thetatu13/Inviitor-Crawler")
    assert not safety.writes_allowed("peviitor-scrapers/inviitor-crawler")
    assert not safety.writes_allowed("DianaDaraban/inviitor-crawler")
    assert not safety.writes_allowed("TheTatu13/inviitor-crawler-sandbox")


def test_main_forces_preview_inside_a_fork(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(G, "run", lambda *a, **kw: seen.update(kw) or {"ok": 1})
    monkeypatch.setenv("GITHUB_REPOSITORY", "DianaDaraban/inviitor-crawler")
    G.main(["--state", str(tmp_path), "--no-liveness"])
    assert seen["preview"] is True
    seen.clear()
    monkeypatch.setenv("GITHUB_REPOSITORY", "TheTatu13/inviitor-crawler")
    monkeypatch.delenv("CRAWLER_SANDBOX", raising=False)
    G.main(["--state", str(tmp_path), "--no-liveness"])
    assert seen["preview"] is False
