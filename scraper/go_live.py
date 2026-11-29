"""Publish Konig's jobs to peViitor (api.peviitor.ro), with guards.

    python -m scraper.go_live --state state_repo [--max-firms N] [--preview]

Uses ``api.upsert_jobs`` (POST /v1/scraper/jobs/upload/, no key, like the Brewtality scrapers).
What it publishes: ``out/jobs.jsonl`` from the run state, cleaned to the peViitor standard
(company in capitals, 8-digit CIF, location = exact Romanian locality with comma diacritics or ``Romania``,
workmode only remote/on-site/hybrid, one job per URL, title without HTML and at most 200 characters).

Company documents (ON by default, ``--no-companies`` turns them off): for every firm it publishes jobs for, Konig first makes sure the company exists in peViitor.
A company that already exists is NEVER overwritten (GET /v1/company/?cif=). A missing one is created (PUT /firme/company/add/)
from ANAF (name, address, status) plus the website Konig found; inactive or invalid companies are not written and their
jobs are not sent. A failure creating the company skips the firm for this run (it is retried on the next one).

Guards (a firm that fails one is skipped and written to the log, nothing is sent for it):
- the firm has a scraper in the fleet, or somebody reserved it (``evidenta_firme_peviitor.csv`` of the evidence repo);
  if that list cannot be read, nothing is published;
- peViitor already holds jobs for the CIF whose URL is not one Konig published earlier (another scraper owns the firm);
- the API query for the firm fails.

Every upload is a line in ``publish_log.jsonl`` (the ledger folder, default the state dir); ``publish_state.json`` remembers what was published,
so a second run sends only what is new and never touches a firm it does not own.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import anaf_batch, api, model
from .company_doc import build_company_doc, meets_conditions
from .validate import validate_job

log = logging.getLogger("scraper.go_live")

COMPANY_URL = "https://api.peviitor.ro/v1/company/"
_HEADERS = {"origin": "https://peviitor.ro", "referer": "https://peviitor.ro/",
            "User-Agent": "Konig-peViitor/0.2 (volunteer project; github.com/peviitor-scrapers/Konig)"}
EVIDENCE_CSV = "https://raw.githubusercontent.com/peviitor-scrapers/peviitor-evidenta/main/data/evidenta_firme_peviitor.csv"
BATCH = 50          # jobs per upload
PAUSE = 1.0         # seconds between calls (the Solr runs on a small board)
WORKMODES = {"remote", "on-site", "hybrid"}
ROMANIA = "România"
_CANON: dict[str, str] = {}
_BUCHAREST = re.compile(r"^bucuresti(\s+(sect(or|\.)?|sector)\s*\d)?$")


def _canon_map() -> dict[str, str]:
    if not _CANON:
        for name in list(model._LOCALITIES) + list(model.ROMANIAN_CITIES):
            key = model._fold(name)
            if key not in _CANON or model._spelling_score(name) > model._spelling_score(_CANON[key]):
                _CANON[key] = name
    return _CANON


def canonical_location(loc: str) -> str | None:
    """Standard spelling of a Romanian locality, or None when it is not one."""
    key = model._fold(loc)
    if not key:
        return None
    if key == "romania":
        return ROMANIA
    if _BUCHAREST.match(key):
        return _canon_map().get("bucuresti", "București")
    for prefix in model._PREFIXES:
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    return _canon_map().get(key)


# Titles that are page furniture or listing pages, not a job (found in Konig's first run: cookie buttons, "read more" links,
# listing pages, tour offers). Compared folded (no diacritics, lower case).
_JUNK_TITLE = re.compile(
    r"^(accept( all)?|accepta( toate)?|respinge|cookies?|citeste mai mult|read more|afla mai mult|vezi (mai mult|toate|detalii)|"
    r"aplica( acum)?|apply( now)?|cariere|careers|joburi|jobs|locuri de munca|toate joburile|candidatii.*)\W*$"
    r"|^locuri de munca\b.*(anunturi|oferte)|anunturi oferte|^\W*(citeste mai mult|read more)")
_AGGREGATORS = ("anuntul.ro", "ejobs.ro", "bestjobs.eu", "olx.ro", "publi24.ro", "hipo.ro", "undelucram.ro", "jooble.org",
                "ro.jooble.org", "lucrativ.ro", "joblist.ro", "jobzz.ro")
_EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF]")


def is_junk(title: str, url: str) -> bool:
    """True for a 'job' that is not one: button/link text, a listing page, an aggregator page or an emoji-titled offer."""
    folded = model._fold(title)
    if len(folded) < 4 or not re.search(r"[a-z]", folded) or _JUNK_TITLE.search(folded) or _EMOJI.search(title):
        return True
    host = urlparse(url).netloc.lower()
    return any(host == a or host.endswith("." + a) for a in _AGGREGATORS)


def clean_job(raw: dict) -> dict | None:
    """One raw Konig job -> job in the peViitor standard, or None when it cannot be made valid."""
    try:
        locs: list[str] = []
        for loc in raw.get("location") or []:
            c = canonical_location(str(loc))
            if c and c not in locs:
                locs.append(c)
        locs = [x for x in locs if x != ROMANIA] or [ROMANIA]
        title = re.sub(r"\s+", " ", str(raw["title"])).strip()
        wm = str(raw.get("workmode") or "").strip().lower()
        job = model.to_job_model(
            {"url": str(raw["url"]).strip(), "title": title, "location": locs,
             "workmode": wm if wm in WORKMODES else None,
             "expirationdate": raw.get("expirationdate")},
            raw["cif"], raw["company"])
    except (KeyError, TypeError, ValueError):
        return None
    job["location"] = locs
    ok, _ = validate_job(job)
    if not ok or urlparse(job["url"]).scheme not in ("http", "https") or is_junk(job["title"], job["url"]):
        return None
    if not (job["cif"].isdigit() and len(job["cif"]) == 8) or not job["company"]:
        return None
    return job


_LEGAL = {"srl", "sa", "sc", "s.r.l.", "s.a.", "snc", "scs", "pfa", "ra", "impex", "group", "grup", "romania", "international"}


def _name_score(company: str, url: str) -> int:
    """How well the firm name appears in the URL host (the firm that owns the site)."""
    host = model._fold(urlparse(url).netloc).replace("-", "").replace(".", "")
    words = [w for w in re.split(r"[^a-z0-9]+", model._fold(company)) if len(w) >= 4 and w not in _LEGAL]
    return sum(len(w) for w in words if w in host)


def _owners(by_cif: dict[str, dict[str, dict]]) -> dict[str, str]:
    """One job URL is one job in peViitor (the URL is the unique key): when several firms of one group share a site,
    the URL goes to the firm whose name best matches the host, else to the lowest CIF."""
    holders: dict[str, list[str]] = {}
    for cif, d in by_cif.items():
        for url in d:
            holders.setdefault(url, []).append(cif)
    owners = {}
    for url, cifs in holders.items():
        cifs.sort()
        company = {c: by_cif[c][url]["company"] for c in cifs}
        owners[url] = max(cifs, key=lambda c: (_name_score(company[c], url), -int(c)))
    return owners


def load_jobs(path: Path) -> dict[str, list[dict]]:
    """Cleaned jobs grouped by CIF, one per URL."""
    by_cif: dict[str, dict[str, dict]] = {}
    dropped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        job = clean_job(raw)
        if job is None:
            dropped += 1
            continue
        by_cif.setdefault(job["cif"], {}).setdefault(job["url"], job)
    owners = _owners(by_cif)
    moved = 0
    out: dict[str, list[dict]] = {}
    for cif, d in by_cif.items():
        mine = [j for u, j in d.items() if owners[u] == cif]
        moved += len(d) - len(mine)
        if mine:
            out[cif] = mine
    log.info("jobs cleaned: %d firms, %d dropped as invalid, %d duplicate URLs left with one firm", len(out), dropped, moved)
    return out


def blocked_cifs() -> dict[str, str]:
    """CIF (8 digits) -> reason, for firms that have a fleet scraper or an active reservation. Raises when unreadable."""
    r = requests.get(EVIDENCE_CSV, timeout=30)
    r.raise_for_status()
    out: dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))):
        cif = (row.get("cif") or "").strip().zfill(8)
        if (row.get("scraper_repo") or "").strip():
            out[cif] = "has a scraper in the fleet"
        elif (row.get("stare_alocare") or "").strip() in ("rezervat", "in_lucru"):
            out[cif] = "reserved for a scraper"
    if not out:
        raise RuntimeError("evidence list is empty: refusing to publish")
    return out


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def existing_jobs(cif: str) -> dict:
    """Jobs peViitor holds for a CIF. The API answers 404 'No jobs for CIF ...' for a firm without jobs: that is empty,
    not an error. Any other failure raises (the firm is then skipped)."""
    try:
        return api.query_solr(cif)
    except RuntimeError as exc:
        if "404" in str(exc) and "No jobs for CIF" in str(exc):
            return {"numFound": 0, "docs": []}
        raise


def company_exists(cif: str) -> bool:
    """True when peViitor already has a company document for the CIF (it is then never overwritten)."""
    r = requests.get(COMPANY_URL, params={"cif": cif}, headers=_HEADERS, timeout=30)
    if r.status_code == 404:
        return False
    if not r.ok:
        raise RuntimeError(f"company lookup {r.status_code}")
    return bool((r.json() or {}).get("company"))


def anaf_records(cifs: list[str], today: str, sleep=time.sleep, fetch=anaf_batch.fetch_batch) -> dict[str, dict]:
    """ANAF records for the CIFs (100 per request). A failed request leaves its CIFs out: they are retried next run."""
    out: dict[str, dict] = {}
    for i in range(0, len(cifs), anaf_batch.BATCH):
        try:
            found, _missing = fetch(cifs[i:i + anaf_batch.BATCH], today)
        except Exception as exc:  # SourceUnavailable and network errors
            log.warning("ANAF batch failed: %s", exc)
            continue
        out.update(found)
        sleep(2.0)
    return out


def load_websites(state: Path) -> dict[str, str]:
    """CIF -> first website, from the documents the run found (``docs_site.jsonl``)."""
    out: dict[str, str] = {}
    path = state / "docs_site.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            sites = d.get("website") or []
            if d.get("id") and sites:
                out[str(d["id"]).zfill(8)] = str(sites[0])
    return out


def make_company_doc(cif: str, rec: dict, website: str, jobs_count: int) -> dict:
    """11-field company document from an ANAF record (``scraperFile`` as set by company_doc)."""
    anaf = {"cui": cif, "name": rec.get("name", ""), "address": rec.get("address", ""), "inactive": rec.get("inactive", False)}
    return build_company_doc(anaf, website=website, jobs_count=jobs_count)


def run(state: str | Path, *, max_firms: int | None = None, preview: bool = False, jobs_file: str | None = None,
        blocked: dict[str, str] | None = None, ledger: str | Path | None = None, companies: bool = True, query=existing_jobs, upload=api.upsert_jobs,
        exists=company_exists, anaf=None, put_company=api.upsert_company, sleep=time.sleep) -> dict:
    st = Path(state)
    jobs_by_cif = load_jobs(Path(jobs_file) if jobs_file else st / "out" / "jobs.jsonl")
    blocked = blocked_cifs() if blocked is None else blocked
    led = Path(ledger) if ledger else st
    led.mkdir(parents=True, exist_ok=True)
    pub_path, log_path = led / "publish_state.json", led / "publish_log.jsonl"
    published: dict[str, list[str]] = _load(pub_path, {})
    comp_path = led / "companies_state.json"
    comp_done: set[str] = set(_load(comp_path, []))
    stats = {"firms_seen": len(jobs_by_cif), "firms_published": 0, "firms_skipped": 0, "jobs_sent": 0,
             "companies_created": 0, "companies_existing": 0, "preview": preview}
    websites = load_websites(st) if companies else {}
    recs: dict[str, dict] | None = None

    def note(**kw):
        kw["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(kw, ensure_ascii=False) + "\n")

    for cif, jobs in sorted(jobs_by_cif.items()):
        if max_firms is not None and stats["firms_published"] >= max_firms:
            break
        if cif in blocked:
            stats["firms_skipped"] += 1
            note(cif=cif, action="skip", reason=blocked[cif])
            continue
        try:
            existing = {d.get("url") for d in query(cif)["docs"] if d.get("url")}
        except Exception as exc:  # the API could not tell us: do not write for this firm
            stats["firms_skipped"] += 1
            note(cif=cif, action="skip", reason=f"query failed: {exc}")
            continue
        foreign = existing - set(published.get(cif, []))
        if foreign:
            stats["firms_skipped"] += 1
            note(cif=cif, action="skip", reason=f"peViitor already has {len(foreign)} job(s) of another scraper")
            continue
        if companies and cif not in comp_done:
            try:
                if exists(cif):
                    comp_done.add(cif)
                    stats["companies_existing"] += 1
                elif preview:
                    note(cif=cif, action="preview-company")
                else:
                    if recs is None:
                        todo = sorted(c for c in jobs_by_cif if c not in blocked and c not in comp_done)
                        recs = (anaf or anaf_records)(todo, datetime.now(timezone.utc).date().isoformat())
                    if cif not in recs:
                        raise RuntimeError("not found in ANAF (or ANAF unavailable)")
                    doc = make_company_doc(cif, recs[cif], websites.get(cif, ""), len(jobs))
                    verdict = meets_conditions(doc)
                    if not verdict["ok"]:
                        raise RuntimeError("company document not valid: " + "; ".join(verdict["reasons"]))
                    put_company(doc)
                    comp_done.add(cif)
                    stats["companies_created"] += 1
                    note(cif=cif, company=doc["company"], action="company", website=doc["website"], location=doc["location"])
                    comp_path.write_text(json.dumps(sorted(comp_done)), encoding="utf-8")
                    sleep(PAUSE)
            except Exception as exc:  # no company, no jobs for this firm in this run
                stats["firms_skipped"] += 1
                note(cif=cif, action="skip", reason=f"company: {exc}")
                continue
        new = [j for j in jobs if j["url"] not in existing]
        if not new:
            continue
        if preview:
            note(cif=cif, action="preview", jobs=len(new))
        else:
            for i in range(0, len(new), BATCH):
                chunk = new[i:i + BATCH]
                upload(chunk)
                published.setdefault(cif, []).extend(j["url"] for j in chunk)
                note(cif=cif, company=chunk[0]["company"], action="upload", jobs=len(chunk), urls=[j["url"] for j in chunk])
                pub_path.write_text(json.dumps(published), encoding="utf-8")
                sleep(PAUSE)
        stats["firms_published"] += 1
        stats["jobs_sent"] += len(new)
        sleep(PAUSE / 2)
    if companies and not preview:
        comp_path.write_text(json.dumps(sorted(comp_done)), encoding="utf-8")
    note(action="summary", **stats)
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="publish Konig jobs to peViitor (guarded)")
    ap.add_argument("--state", required=True)
    ap.add_argument("--max-firms", type=int, default=None)
    ap.add_argument("--preview", action="store_true", help="do everything except the upload")
    ap.add_argument("--no-companies", action="store_true", help="jobs only: do not create company documents")
    ap.add_argument("--jobs", default=None, help="jobs.jsonl (default: <state>/out/jobs.jsonl)")
    ap.add_argument("--ledger", default=None, help="folder for publish_state.json and publish_log.jsonl (default: the state folder)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stats = run(args.state, max_firms=args.max_firms, preview=args.preview, jobs_file=args.jobs, ledger=args.ledger,
                 companies=not args.no_companies)
    print(json.dumps(stats), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
