"""The ledger counted 5,130 'published jobs' for 3,115 distinct URLs: repeats inside a firm's list and one URL claimed by several firms."""
import json

from scraper import go_live as G

A, B = "01234567", "07654321"
EMPTY = lambda c: {"numFound": 0, "docs": []}  # noqa: E731


def row(cif, url, title):
    return {"url": url, "title": title, "company": "acme srl", "cif": cif, "location": ["Iasi"], "date": "2026-11-19T00:00:00Z", "status": "scraped"}


def make(tmp_path, rows, ledger):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    (st / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    (st / "publish_state.json").write_text(json.dumps(ledger), encoding="utf-8")
    return st


def go(st, **kw):
    kw.update(companies=False, blocked={}, sleep=lambda s: None, env={}, query=EMPTY)
    sent = []
    kw.setdefault("upload", sent.extend)
    return G.run(st, **kw), sent


def test_repeats_inside_a_firms_list_are_collapsed(tmp_path):
    u = "https://x.ro/j/operator-cnc"
    st = make(tmp_path, [row(A, u, "Operator CNC")], {A: [u, u, u, u]})
    go(st, query=lambda c: {"numFound": 1, "docs": [{"url": u}]})
    assert json.loads((st / "publish_state.json").read_text(encoding="utf-8"))[A] == [u]


def test_a_url_shared_by_two_firms_is_not_deleted_while_the_other_firm_still_holds_it(tmp_path):
    u = "https://x.ro/cariere/oamenii-bureau-veritas"          # refused today (section heading) for the firm that scraped it
    st = make(tmp_path, [row(A, u, "Oamenii Bureau Veritas")], {A: [u], B: [u]})
    deleted = []
    go(st, purge=True, delete=deleted.append)
    ledger = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert deleted == [] and ledger[A] == [] and ledger[B] == [u]                  # B still holds it: only A lets go


def test_the_last_firm_to_let_go_deletes_the_job(tmp_path):
    u = "https://x.ro/cariere/oamenii-bureau-veritas"
    st = make(tmp_path, [row(A, u, "Oamenii Bureau Veritas"), row(B, u, "Oamenii Bureau Veritas")], {A: [u], B: [u]})
    deleted = []
    go(st, purge=True, delete=deleted.append)
    assert deleted == [u]                                                          # deleted exactly once, by the second holder
    ledger = json.loads((st / "publish_state.json").read_text(encoding="utf-8"))
    assert ledger[A] == [] and ledger[B] == []
