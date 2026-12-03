"""Quality layer inside go_live.run: duplicates, banner titles, incoherent firms, the purge cap alert."""
import json

from scraper import go_live as G
from scraper import jobscore

CIF = "01234567"
EMPTY = lambda c: {"numFound": 0, "docs": []}  # noqa: E731


def raw(url, title, **kw):
    base = {"url": url, "title": title, "company": "acme srl", "cif": "1234567", "location": ["Iasi"],
            "date": "2026-11-19T00:00:00Z", "status": "scraped"}
    base.update(kw)
    return base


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


def test_repair_title_uses_the_slug_only_for_banner_text_with_a_good_slug():
    assert jobscore.repair_title("Reject all", "https://x.ro/jobs/senior-network-engineer.html?rCH=-2") == "Senior network engineer"
    assert jobscore.repair_title("Descriere completa", "https://unitip.ro/cariere/asistent-project-manager-2") == "Asistent project manager"
    assert jobscore.repair_title("Detalii rol", "https://bepco.ro/cariere-bepco/electrician-exploatare-centrale") == "Electrician exploatare centrale"
    assert jobscore.repair_title("Operator CNC", "https://x.ro/jobs/operator-cnc") is None                 # a real title is left alone
    assert jobscore.repair_title("Reject all", "https://x.ro/cariere/formular-candidatura") is None        # the slug is a form: no repair
    assert jobscore.repair_title("Reject all", "https://x.ro/jobs/42") is None                             # nothing to build a title from


def test_firm_incoherent_needs_several_pages_and_no_ats():
    menu = [{"title": t, "url": f"https://x.ro/c/{i}"} for i, t in enumerate(["FAQ", "Viata la noi", "Despre", "Beneficii", "Echipa"])]
    assert jobscore.firm_incoherent(menu)
    assert not jobscore.firm_incoherent(menu[:4])                                                          # too few to judge
    ats = [{"title": t["title"], "url": f"https://boards.greenhouse.io/x/jobs/{i}"} for i, t in enumerate(menu)]
    assert not jobscore.firm_incoherent(ats)                                                               # structured records
    real = [{"title": f"Operator {i}", "url": f"https://x.ro/j/{i}"} for i in range(6)]
    assert not jobscore.firm_incoherent(real)


def test_duplicate_is_retired_only_when_the_preferred_url_is_already_live(tmp_path):
    keep, dup = "https://x.ro/cariere/consultant-vanzari", "https://x.ro/ro/cariere/consultant-vanzari"
    st = write(tmp_path, [raw(keep, "Consultant vanzari"), raw(dup, "Consultant vanzari")])
    (st / "publish_state.json").write_text(json.dumps({CIF: [dup]}), encoding="utf-8")
    deleted = []
    r, sent = go(st, purge=True, delete=deleted.append)
    assert deleted == [] and "jobs_deduped" not in r                       # the preferred URL is not live yet: keep the old one
    assert [j["url"] for j in sent] == [keep]
    st2 = write(tmp_path / "b", [raw(keep, "Consultant vanzari"), raw(dup, "Consultant vanzari")])
    (st2 / "publish_state.json").write_text(json.dumps({CIF: [dup, keep]}), encoding="utf-8")
    deleted = []
    r, sent = go(st2, purge=True, delete=deleted.append, query=lambda c: {"numFound": 2, "docs": [{"url": dup}, {"url": keep}]})
    assert deleted == [dup] and r["jobs_deduped"] == 1
    archived = [json.loads(x) for x in (st2 / "deleted_jobs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert archived[0]["reason"] == "DUPLICATE_OF:" + keep and archived[0]["url"] == dup


def test_no_dedupe_when_deletes_are_paused(tmp_path):
    keep, dup = "https://x.ro/cariere/a-b", "https://x.ro/ro/cariere/a-b"
    st = write(tmp_path, [raw(keep, "Consultant vanzari"), raw(dup, "Consultant vanzari")])
    (st / "publish_state.json").write_text(json.dumps({CIF: [dup, keep]}), encoding="utf-8")
    deleted = []
    r, _ = go(st, purge=True, delete=deleted.append, env={"CRAWLER_PAUSE_DELETE": "1"})
    assert deleted == []


def test_purge_over_the_cap_is_aborted_with_an_alert(tmp_path):
    n = G.PURGE_MIN_GUARD + 40
    good = [raw(f"https://x.ro/j/{i}", f"Contabil nivel {i}", cif=str(i + 1)) for i in range(n)]
    junk_urls = [f"https://x.ro/oferte/p{i}" for i in range(n)]
    junk = [raw(u, f"Apartament {i} Camere", cif=str(i + 1)) for i, u in enumerate(junk_urls)]
    st = write(tmp_path, good + junk)
    published = {str(i + 1).zfill(8): [good[i]["url"], junk_urls[i]] for i in range(n)}   # half of what is live is junk
    (st / "publish_state.json").write_text(json.dumps(published), encoding="utf-8")
    deleted = []
    r, _ = go(st, purge=True, delete=deleted.append)
    assert deleted == [] and r["alerts"] >= 1
    assert "purge_aborted" in {a["type"] for a in json.loads((st / "alerts.json").read_text())}


def test_incoherent_firm_is_not_published_and_its_live_jobs_are_purged(tmp_path):
    menu = [raw(f"https://x.ro/c/{i}", t) for i, t in enumerate(["Viata la noi", "Beneficiile noastre", "Cultura companiei", "Valorile noastre", "Povestea noastra", "Locul tau aici"])]
    st = write(tmp_path, menu)
    (st / "publish_state.json").write_text(json.dumps({CIF: [m["url"] for m in menu[:2]]}), encoding="utf-8")
    deleted = []
    r, sent = go(st, purge=True, delete=deleted.append)
    assert sent == [] and sorted(deleted) == sorted(m["url"] for m in menu[:2])
