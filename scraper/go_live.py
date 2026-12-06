"""Publish inviitor-crawler's jobs to peViitor (api.peviitor.ro), with guards.

    python -m scraper.go_live --state state_repo [--max-firms N] [--preview]

Uses ``api.upsert_jobs`` (POST /v1/scraper/jobs/upload/, no key, like the Brewtality scrapers).
What it publishes: ``out/jobs.jsonl`` from the run state, cleaned to the peViitor standard
(company in capitals, 8-digit CIF, location = exact Romanian locality with comma diacritics or ``Romania``,
workmode only remote/on-site/hybrid, one job per URL, title without HTML and at most 200 characters).

Company documents (ON by default, ``--no-companies`` turns them off): for every firm it publishes jobs for, inviitor-crawler first makes sure the company exists in peViitor.
A company that already exists is NEVER overwritten (GET /v1/company/?cif=). A missing one is created (PUT /firme/company/add/)
from ANAF (name, address, status) plus the website inviitor-crawler found; inactive or invalid companies are not written and their
jobs are not sent. A failure creating the company skips the firm for this run (it is retried on the next one).

Guards (a firm that fails one is skipped and written to the log, nothing is sent for it):
- peViitor already holds jobs for the CIF whose URL is not one inviitor-crawler published earlier (another scraper owns the firm);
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
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import anaf_batch, api, cleaning, exclusions, fetch, jobscore, model, safety
from .company_doc import LEGACY_SCRAPER_FILES, SCRAPER_FILE, build_company_doc, meets_conditions
from .validate import validate_job

log = logging.getLogger("scraper.go_live")

COMPANY_URL = "https://api.peviitor.ro/v1/company/"
_HEADERS = {"origin": "https://peviitor.ro", "referer": "https://peviitor.ro/",
            "User-Agent": "inviitor-crawler/0.2 (volunteer project; github.com/TheTatu13/inviitor-crawler)"}
BATCH = 50          # jobs per upload
PAUSE = 1.0         # seconds between calls (the Solr runs on a small board)
PURGE_MAX_SHARE = 0.10   # automatic clean-up never deletes more than this share of what inviitor-crawler published in one run ...
PURGE_MIN_GUARD = 50     # ... (and only checks the share above this many jobs): a bigger swing is a rule bug, not a clean-up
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


# Titles that are page furniture or listing pages, not a job (found in inviitor-crawler's first run: cookie buttons, "read more" links,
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


MOSTLY_NONJOB_CODES = {"NONJOB_TITLE", "NONJOB_URL", "DECORATED_OFFER"}   # hard "this page is not a vacancy" verdicts
MOSTLY_NONJOB_MIN_ROWS = 8      # judge a site only with enough pages ...
MOSTLY_FOREIGN_CODES = {"FOREIGN_URL", "FOREIGN_TITLE"}   # a firm that places people abroad: what looks Romanian in its list is not to be trusted
MOSTLY_FOREIGN_MIN_ROWS = 8
MOSTLY_FOREIGN_SHARE = 0.5      # measured: Silverhand 97%, Recruiter Family 87%, Meisterjob 52%; ordinary firms with a mixed list stay under 35%
MOSTLY_NONJOB_SHARE = 0.65      # ... and when at least this share of them was refused as not-a-job (measured: only SFATUL PARINTILOR on 558 firms)


def clean_job_why(raw: dict) -> tuple[dict | None, str]:
    """One raw crawler job -> (job in the peViitor standard, "") or (None, REASON_CODE) when it cannot be made valid.
    The codes are stable: reports and the quality gold set count rejections by them."""
    try:
        fixed = jobscore.repair_title(str(raw["title"]), str(raw["url"]))
        if fixed:                                             # a cookie banner took the heading's place: the URL slug names the vacancy
            raw = {**raw, "title": fixed}
        cleaned = cleaning.clean_title(raw["title"])          # entities, buttons, "Location:", salary and work mode glued to the title
        raw_locs = [str(x) for x in raw.get("location") or []] + cleaned.locations
        if cleaning.non_job_url(str(raw["url"])):
            return None, "NONJOB_URL"                         # /products/..., /blog/...: not an ad
        if cleaning.foreign_url(str(raw["url"])):
            return None, "FOREIGN_URL"                        # /locuri_de_munca/olanda/...: abroad
        if cleaning.decorated_offer(raw["title"]):
            return None, "DECORATED_OFFER"                    # promo / tour offer dressed up with emoji
        ro_city = any(c and c != ROMANIA for c in (canonical_location(str(x)) for x in raw_locs))   # the posting names a Romanian city: the work is done here
        if cleaning.foreign_reason(cleaning.unescape(raw["title"]), raw_locs, ro_city) or cleaning.foreign_reason(cleaned.title, None, ro_city):
            return None, "FOREIGN_TITLE"                      # a job abroad is not a peViitor (Romania) job
        locs: list[str] = []
        for loc in raw_locs:
            c = canonical_location(str(loc))
            if c and c not in locs:
                locs.append(c)
        locs = [x for x in locs if x != ROMANIA] or [ROMANIA]
        wm = str(raw.get("workmode") or "").strip().lower()
        wm = wm if wm in WORKMODES else cleaned.workmode
        salary = cleaning.sane_salary(str(raw.get("salary") or "").strip() or cleaned.salary) or ""
        job = model.to_job_model(
            {"url": str(raw["url"]).strip(), "title": cleaned.title, "location": locs,
             "workmode": wm, "salary": salary,
             "expirationdate": raw.get("expirationdate")},
            raw["cif"], cleaning.unescape(raw["company"]))
    except Exception:  # a row of any shape (a float company, a list url...) is one refused row, never a crashed publish run
        return None, "MALFORMED"
    job["location"] = locs
    ok, _ = validate_job(job)
    if not ok:
        return None, "INVALID_FIELDS"
    if urlparse(job["url"]).scheme not in ("http", "https"):
        return None, "BAD_URL"
    if is_junk(job["title"], job["url"]):
        return None, "JUNK_TITLE"
    if cleaning.non_job_title(job["title"]):
        return None, "NONJOB_TITLE"
    if not (job["cif"].isdigit() and len(job["cif"]) == 8) or not job["company"]:
        return None, "BAD_FIRM"
    if jobscore.score(job)[0] < jobscore.REJECT_BELOW:
        return None, "LOW_CONFIDENCE"                         # form / hub page / generic heading: see jobscore.score for the reasons
    return job, ""


def clean_job(raw: dict) -> dict | None:
    """One raw crawler job -> job in the peViitor standard, or None when it cannot be made valid."""
    return clean_job_why(raw)[0]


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


def _infer_locations(d: dict[str, dict]) -> int:
    """Jobs that only say "Romania" but whose title ends with a city ("... JYSK Borsa") get that city, when it is safe: the city is one of
    the big cities, or the firm shows the pattern (3+ different places at the end of its titles), so a generic word is not mistaken for a place."""
    only_country = [u for u, j in d.items() if j.get("location") == [ROMANIA]]
    done = 0
    for u in only_country:                                   # the title names the city on purpose ("... (Suceava)", ", Deva"): no other evidence needed
        c = canonical_location(model.explicit_city_from_title(d[u]["title"]))
        if c and c != ROMANIA:
            d[u]["location"] = [c]
            done += 1
    cand = {u: model.city_from_title(d[u]["title"]) or model.city_from_slug(u) for u in only_country if d[u]["location"] == [ROMANIA]}
    cand = {u: canonical_location(c) for u, c in cand.items() if c}
    cand = {u: c for u, c in cand.items() if c and c != ROMANIA}
    big = {u: c for u, c in cand.items() if c in model.ROMANIAN_CITIES}
    pattern = len(set(cand.values())) >= 3 and len(cand) >= 3
    for u, c in (cand if pattern else big).items():
        d[u]["location"] = [c]
        done += 1
    return done


def load_jobs(path: Path, rejected: set[tuple[str, str]] | None = None, reasons: dict | None = None, raws: dict | None = None,
              dups: dict | None = None, quarantined: dict | None = None, gate: str = "reject",
              firm_info: dict | None = None, require_city: bool = True) -> dict[str, list[dict]]:
    """Cleaned jobs grouped by CIF, one per URL. ``rejected`` (optional) collects the (cif, url) of every job the cleaning refused.
    ``dups`` collects {(cif, url): preferred url} for the same vacancy listed under several URLs (only the preferred one is kept).
    ``quarantined`` collects {(cif, url): (score, reasons)} for the borderline jobs; with ``gate="strict"`` they are also held back
    from the upload (never deleted because of it)."""
    by_cif: dict[str, dict[str, dict]] = {}
    dropped = 0
    seen_rows: dict[str, int] = {}      # per firm: rows read / rows the hard filters call "not a job" (see MOSTLY_NONJOB)
    hard_nonjob: dict[str, int] = {}
    foreign_rows: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        job, why = clean_job_why(raw) if isinstance(raw, dict) else (None, "MALFORMED")
        if isinstance(raw, dict):
            fc = str(raw.get("cif", "")).strip().zfill(8)
            seen_rows[fc] = seen_rows.get(fc, 0) + 1
            hard_nonjob[fc] = hard_nonjob.get(fc, 0) + (1 if why in MOSTLY_NONJOB_CODES else 0)
            foreign_rows[fc] = foreign_rows.get(fc, 0) + (1 if why in MOSTLY_FOREIGN_CODES else 0)
        if job is None:
            dropped += 1
            if isinstance(raw, dict):
                key = (str(raw.get("cif", "")).strip().zfill(8), str(raw.get("url", "")).strip())
                if rejected is not None:
                    rejected.add(key)
                if reasons is not None:
                    reasons[key] = why
                if raws is not None:
                    raws[key] = raw
            continue
        by_cif.setdefault(job["cif"], {}).setdefault(job["url"], job)
    for fc, d in by_cif.items():
        _infer_locations(d)
        for u, j in list(d.items()):                         # QA_RULES 2.5: the country alone is not a city; a remote job is the exception (no place to name)
            if require_city and j.get("location") == [ROMANIA] and str(j.get("workmode") or "").lower() != "remote":
                dropped += 1
                if rejected is not None:
                    rejected.add((fc, u))
                if reasons is not None:
                    reasons[(fc, u)] = "NO_CITY"
                del d[u]
    for fc, d in by_cif.items():
        # a site where most pages were already refused as "not a job" (articles, products, offers) is not a vacancy list:
        # what is left of it is almost surely more of the same
        if seen_rows.get(fc, 0) >= MOSTLY_NONJOB_MIN_ROWS and hard_nonjob.get(fc, 0) / seen_rows[fc] >= MOSTLY_NONJOB_SHARE:
            for u, j in list(d.items()):
                dropped += 1
                if rejected is not None:
                    rejected.add((fc, u))
                if reasons is not None:
                    reasons[(fc, u)] = "MOSTLY_NONJOB_FIRM"
                del d[u]
        elif seen_rows.get(fc, 0) >= MOSTLY_FOREIGN_MIN_ROWS and foreign_rows.get(fc, 0) / seen_rows[fc] >= MOSTLY_FOREIGN_SHARE:
            for u, j in list(d.items()):
                if "/romania/" in urlparse(u).path.lower() + "/":   # the site itself files the ad under Romania: kept
                    continue
                dropped += 1
                if rejected is not None:
                    rejected.add((fc, u))
                if reasons is not None:
                    reasons[(fc, u)] = "MOSTLY_FOREIGN_FIRM"
                del d[u]
    by_cif = {c: d for c, d in by_cif.items() if d}
    owners = _owners(by_cif)
    moved = 0
    held = 0
    out: dict[str, list[dict]] = {}
    for cif, d in by_cif.items():
        mine = [j for u, j in d.items() if owners[u] == cif]
        moved += len(d) - len(mine)
        if jobscore.firm_incoherent(mine):
            dropped += len(mine)
            for j in mine:
                key = (cif, j["url"])
                if rejected is not None:
                    rejected.add(key)
                if reasons is not None:
                    reasons[key] = "INCOHERENT_FIRM"
            continue
        info = (firm_info or {}).get(cif) or {}
        if info and jobscore.foreign_tenant_firm(mine, str(mine[0].get("company") or "") if mine else "", info.get("website"), info.get("employees")):
            dropped += len(mine)
            for j in mine:
                key = (cif, j["url"])
                if rejected is not None:
                    rejected.add(key)
                if reasons is not None:
                    reasons[key] = "ATS_TENANT_MISMATCH"
            continue
        mine, dropped_urls = jobscore.dedupe(mine)
        if dups is not None:
            dups.update({(cif, u): k for u, k in dropped_urls.items()})
        if quarantined is not None or gate == "strict":
            keep = []
            for j in mine:
                sc, why = jobscore.score(j)
                if sc < jobscore.PUBLISH_AT:
                    if quarantined is not None:
                        quarantined[(cif, j["url"])] = (sc, why)
                    if gate == "strict":
                        held += 1
                        continue
                keep.append(j)
            mine = keep
        if mine:
            out[cif] = mine
    log.info("jobs cleaned: %d firms, %d dropped as invalid, %d duplicate URLs left with one firm, %d same-vacancy duplicates, %d held for review",
             len(out), dropped, moved, len(dups or {}), held)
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


def load_firm_info(state: Path) -> dict[str, dict]:
    """CIF -> {"website": first site, "employees": head-count or None}, from ``docs_site.jsonl``."""
    out: dict[str, dict] = {}
    path = state / "docs_site.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not d.get("id"):
                continue
            emp = d.get("employees")
            out[str(d["id"]).zfill(8)] = {"website": str((d.get("website") or [""])[0]),
                                          "employees": int(emp) if isinstance(emp, (int, float)) or str(emp).isdigit() else None}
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
    anaf = {"cui": cif, "name": cleaning.unescape(rec.get("name", "")), "address": rec.get("address", ""), "inactive": rec.get("inactive", False)}
    return build_company_doc(anaf, website=website, jobs_count=jobs_count)


def fetch_company(cif: str) -> dict | None:
    """The company document peViitor holds for the CIF, or None."""
    r = requests.get(COMPANY_URL, params={"cif": cif}, headers=_HEADERS, timeout=30)
    if r.status_code == 404:
        return None
    if not r.ok:
        raise RuntimeError(f"company lookup {r.status_code}")
    return (r.json() or {}).get("company") or None


def repair_companies(ledger: str | Path, *, fetch=fetch_company, anaf=None, put_company=api.upsert_company,
                     preview: bool = False, sleep=time.sleep) -> dict:
    """Company documents inviitor-crawler created with the old ``scraperFile`` name get the workflow link (QA issue #7).
    Only documents that still carry inviitor-crawler's own legacy name are touched; anybody else's document is never rewritten."""
    led = Path(ledger)
    done: list[str] = sorted(_load(led / "companies_state.json", []))
    published: dict[str, list[str]] = _load(led / "publish_state.json", {})
    stats = {"checked": 0, "mine": 0, "repaired": 0, "failed": 0, "preview": preview}
    mine: list[tuple[str, dict]] = []
    for cif in done:
        stats["checked"] += 1
        try:
            live = fetch(cif)
        except Exception as exc:  # noqa: BLE001 - one lookup failing must not stop the rest
            log.warning("company %s lookup failed: %s", cif, exc)
            stats["failed"] += 1
            continue
        owner = live.get("scraperFile") if live else None
        owner = owner[0] if isinstance(owner, list) and owner else owner
        owner = str(owner or "").strip()
        entity = bool(live) and any(re.search(r"&[#\w]+;", str(live.get(k) or "")) for k in ("company", "brand"))
        if owner in LEGACY_SCRAPER_FILES or (owner == SCRAPER_FILE and entity):   # ours, still with the old name / a "&amp;" in the name
            mine.append((cif, live))
        sleep(PAUSE / 4)
    stats["mine"] = len(mine)
    if not mine or preview:
        return stats
    recs = (anaf or anaf_records)([c for c, _ in mine], datetime.now(timezone.utc).date().isoformat())
    for cif, live in mine:
        rec = recs.get(cif)
        if not rec:
            stats["failed"] += 1
            continue
        sites = live.get("website") or []
        doc = make_company_doc(cif, rec, str(sites[0]) if sites else "", len(published.get(cif, [])))
        if not meets_conditions(doc)["ok"]:
            stats["failed"] += 1
            continue
        try:
            put_company(doc)
            stats["repaired"] += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("company %s repair failed: %s", cif, exc)
            stats["failed"] += 1
        sleep(PAUSE)
    return stats


def run(state: str | Path, *, max_firms: int | None = None, preview: bool = False, jobs_file: str | None = None,
        blocked: dict[str, str] | None = None, ledger: str | Path | None = None, companies: bool = True, query=existing_jobs, upload=api.upsert_jobs,
        exists=company_exists, owner_doc=None, anaf=None, put_company=api.upsert_company, sleep=time.sleep,
        purge: bool = False, refresh: bool = False, delete=api.delete_job_by_url,
        firm_rows: dict | None = None, check_live=None, env=None, run_id: str | None = None, caps: dict | None = None,
        canary: int | None = None, gate: str = "reject") -> dict:
    """``purge``: delete from peViitor the jobs inviitor-crawler published earlier that the cleaning now rejects (not jobs, abroad, ...).
    ``refresh``: re-send the jobs inviitor-crawler already published, so a better title / salary / work mode replaces the old record."""
    st = Path(state)
    rejected: set[tuple[str, str]] = set()
    reasons: dict = {}
    raws: dict = {}
    dups: dict = {}
    quarantined: dict = {}
    jobs_by_cif = load_jobs(Path(jobs_file) if jobs_file else st / "out" / "jobs.jsonl", rejected, reasons, raws, dups, quarantined, gate,
                            firm_info=load_firm_info(st))
    blocked = {} if blocked is None else blocked  # CIF -> reason; nothing is read from outside: the only ownership guard is the API query below
    in_canary = (lambda c: not canary or int(c) % canary == 0)  # canary=20: only the firms whose CIF is a multiple of 20 (~5%)
    jobs_by_cif = {c: j for c, j in jobs_by_cif.items() if in_canary(c)}
    led = Path(ledger) if ledger else st
    led.mkdir(parents=True, exist_ok=True)
    pub_path, log_path = led / "publish_state.json", led / "publish_log.jsonl"
    published: dict[str, list[str]] = {c: list(dict.fromkeys(us)) for c, us in _load(pub_path, {}).items()}   # one entry per job (older runs left repeats)
    comp_path = led / "companies_state.json"
    comp_done: set[str] = set(_load(comp_path, []))
    sw = safety.switches(env)
    run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    caps = {"upserts": safety.MAX_UPSERTS_PER_RUN, "new_firms": safety.MAX_NEW_FIRMS_PER_RUN,
            "firm_batch": safety.MAX_JOBS_PER_FIRM_PER_RUN, **(caps or {})}
    history = safety.load_json(led / "firm_history.json", {})
    payloads = safety.load_json(led / "payloads.json", {})
    liveness = safety.load_json(led / "liveness.json", {})
    refreshed = safety.load_json(led / "refreshed.json", {})     # url -> filter version it was last re-sent under (no endless re-sends)
    pending_path = led / "pending_uploads.json"                  # write-ahead: cif -> urls about to be sent (adopted if a crash lost the ledger)
    pending: dict[str, list[str]] = {c: list(us) for c, us in safety.load_json(pending_path, {}).items()}
    archive_path = led / "deleted_jobs.jsonl"
    excl = exclusions.load(led / "exclusions.json")  # "scoate firma" / "scoate jobul": never sent again, deleted if live
    jobs_by_cif = {c: kept for c, js in jobs_by_cif.items() if exclusions.norm_cif(c) not in excl["firms"]
                   for kept in [[j for j in js if not exclusions.is_excluded(excl, c, j["url"])]] if kept}
    alerts: list[dict] = []
    stats = {"quarantined": len(quarantined), "firms_seen": len(jobs_by_cif), "firms_published": 0, "firms_skipped": 0, "jobs_sent": 0,
             "companies_created": 0, "companies_existing": 0, "jobs_purged": 0, "firms_new": 0, "jobs_closed": 0, "preview": preview,
             "run_id": run_id}
    websites = load_websites(st) if companies else {}
    recs: dict[str, dict] | None = None

    def note(**kw):
        kw["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        kw["run_id"], kw["fv"] = run_id, safety.FILTER_VERSION
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(kw, ensure_ascii=False) + "\n")

    stats["firms_excluded"] = 0

    def alert(kind: str, **detail):
        if any(a["type"] == kind and a.get("cif") == detail.get("cif") for a in alerts):
            return
        alerts.append({"type": kind, **detail})
        note(action="alert", type=kind, **detail)

    def save_ledgers():
        if preview:
            return
        safety.save_json(led / "firm_history.json", history)
        safety.save_json(led / "payloads.json", payloads)
        safety.save_json(led / "liveness.json", liveness)
        safety.save_json(led / "refreshed.json", refreshed)
        safety.save_json(led / "alerts.json", alerts)
        safety.save_json(led / "quarantine.json", {"run_id": run_id, "gate": gate, "threshold": [jobscore.REJECT_BELOW, jobscore.PUBLISH_AT],
                                                   "count": len(quarantined), "sample": [
                                                       {"cif": c, "url": u, "score": sc, "why": why}
                                                       for (c, u), (sc, why) in sorted(quarantined.items(), key=lambda kv: kv[1][0])[:300]]})

    def remove_job(cif: str, url: str, reason: str) -> None:
        """Delete one job from peViitor after keeping its payload (restore.py can put it back).
        A URL is one job: when another firm's ledger list still holds it (sister companies share one careers site), it is not
        deleted for this firm, only dropped from this firm's list; the last holder to let go deletes it."""
        holders = [c for c, us in published.items() if c != cif and url in us]
        if holders:
            note(cif=cif, action="shared-kept", url=url, also=sorted(holders)[:3], why=reason)
            return
        safety.archive_deleted(archive_path, run_id, reason, cif, url, payloads.get(url) or raws.get((cif, url)))
        delete(url)
        payloads.pop(url, None)

    if sw["publish"]:
        note(action="paused", reason="CRAWLER_PAUSE_PUBLISH or CRAWLER_PUBLISH=false: nothing is written")
        stats["paused"] = True
        note(action="summary", **stats)
        return stats
    if sw["delete"] and purge:
        note(action="delete-paused", reason="CRAWLER_PAUSE_DELETE: nothing is deleted")
        purge = False
    pub_set = {u for v in published.values() for u in v}
    for jobs_of_firm in jobs_by_cif.values():  # the payload of what is live, kept for a rollback
        for j in jobs_of_firm:
            if j["url"] in pub_set:
                payloads[j["url"]] = j
    if (excl["firms"] or excl["jobs"]) and not sw["delete"]:  # explicit decision of a maintainer: no cap, not limited to the canary
        for cif, urls in sorted(published.items()):
            gone = [u for u in urls if exclusions.is_excluded(excl, cif, u)]
            for u in gone:
                kind = exclusions.is_excluded(excl, cif, u)
                if not preview:
                    remove_job(cif, u, "MANUAL_EXCLUDED_" + kind.upper())
                    sleep(PAUSE / 4)
                note(cif=cif, action="preview-exclude" if preview else "exclude", url=u, why=kind)
                stats["jobs_excluded"] = stats.get("jobs_excluded", 0) + 1
            if gone and not preview:
                published[cif] = [u for u in urls if u not in gone]
                safety.save_json(pub_path, published)
    if purge:  # only URLs inviitor-crawler itself published, and only those the cleaning rejects today
        total_pub = sum(len(v) for v in published.values())
        total_bad = sum(1 for c, v in published.items() if c not in blocked and in_canary(c) for u in v if (c, u) in rejected)
        if total_bad > PURGE_MAX_SHARE * total_pub and total_bad > PURGE_MIN_GUARD:
            # a rule that suddenly rejects this much is more likely a bug than a clean-up: delete nothing, say so
            note(action="purge-aborted", would_delete=total_bad, published=total_pub)
            alert("purge_aborted", would_delete=total_bad, published=total_pub, cif="*")
            purge = False
    if purge:
        for cif, urls in sorted(published.items()):
            if not in_canary(cif):
                continue
            bad = [u for u in urls if (cif, u) in rejected and cif not in blocked]
            if bad and len(bad) == len(urls) and cif not in jobs_by_cif:
                # every job the firm has is junk (not jobs / abroad): the firm is excluded, nothing more is sent for it
                stats["firms_excluded"] += 1
                note(cif=cif, action="firm-excluded", reason="no valid job left", jobs=len(bad))
            for u in bad:
                if not preview:
                    remove_job(cif, u, "REJECTED:" + reasons.get((cif, u), ""))
                    sleep(PAUSE / 4)
                note(cif=cif, action="preview-purge" if preview else "purge", url=u, why=reasons.get((cif, u), ""))
            if bad and not preview:
                published[cif] = [u for u in urls if u not in bad]
                safety.save_json(pub_path, published)
            stats["jobs_purged"] += len(bad)

    if not sw["delete"] and dups:
        # the same vacancy published under two URLs: retire the non-preferred one, but only when the preferred one is live already,
        # and at most 10% of what is published per run (a gradual clean-up, never a mass deletion)
        pub_now = {u for v in published.values() for u in v}
        total_pub = max(sum(len(v) for v in published.values()), 1)
        todo = [(c, u) for c, urls in sorted(published.items()) for u in urls
                if (c, u) in dups and c not in blocked and in_canary(c) and dups[(c, u)] in pub_now]
        for c, u in todo[:max(PURGE_MIN_GUARD, int(PURGE_MAX_SHARE * total_pub))]:
            if not preview:
                remove_job(c, u, "DUPLICATE_OF:" + dups[(c, u)])
                published[c] = [x for x in published[c] if x != u]
                sleep(PAUSE / 4)
            note(cif=c, action="preview-dedupe" if preview else "dedupe", url=u, kept=dups[(c, u)])
            stats["jobs_deduped"] = stats.get("jobs_deduped", 0) + 1
        if todo and not preview:
            safety.save_json(pub_path, published)

    failed_in_a_row = 0
    pre = {"checked": {"anofm": 0, "site": 0}, "dead": {"anofm": 0, "site": 0}, "off": {"anofm": False, "site": False},
           "ok": set()}                                                       # applicability checks of NEW jobs in this run (ATS excluded: they have their own feed)
    for cif, jobs in sorted(jobs_by_cif.items()):
        if max_firms is not None and stats["firms_published"] >= max_firms:
            break
        if cif in blocked:
            stats["firms_skipped"] += 1
            note(cif=cif, action="skip", reason=blocked[cif])
            continue
        try:
            live_docs = {d.get("url"): d for d in query(cif)["docs"] if d.get("url")}
            existing = set(live_docs)
        except Exception as exc:  # the API could not tell us: do not write for this firm
            stats["firms_skipped"] += 1
            note(cif=cif, action="skip", reason=f"query failed: {exc}")
            continue
        foreign = existing - set(published.get(cif, []))
        if foreign:
            # jobs live on peViitor that the ledger does not know are not always "another scraper's": a run that crashed / was cancelled /
            # lost its ledger leaves OUR jobs behind. Evidence of ours: (1) we wrote down that we were about to send them, (2) the company
            # document is ours and the URL is in this firm's scrape. Those are adopted; anything else keeps the firm skipped.
            adopt = foreign & set(pending.get(cif, []))
            if foreign - adopt and owner_doc is not None:
                try:
                    doc = owner_doc(cif)
                except Exception:
                    doc = None
                if _doc_is_ours(doc):
                    adopt |= (foreign - adopt) & {j["url"] for j in jobs}
            if adopt:
                foreign -= adopt
                note(cif=cif, action="adopted", jobs=len(adopt), urls=sorted(adopt)[:20])
                stats["jobs_adopted"] = stats.get("jobs_adopted", 0) + len(adopt)
                if not preview:
                    known = published.setdefault(cif, [])
                    known.extend(u for u in sorted(adopt) if u not in known)
                    for j in jobs:
                        if j["url"] in adopt:
                            payloads.setdefault(j["url"], j)
                    safety.save_json(pub_path, published)
        if pending.get(cif) and not preview:
            pending.pop(cif, None)                                  # live ones were adopted above, the rest never reached peViitor
            safety.save_json(pending_path, pending)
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
                    safety.save_json(comp_path, sorted(comp_done))
                    sleep(PAUSE)
            except Exception as exc:  # no company, no jobs for this firm in this run
                stats["firms_skipped"] += 1
                note(cif=cif, action="skip", reason=f"company: {exc}")
                continue
        mine_urls = set(published.get(cif, []))
        anomaly = safety.classify(len(jobs), history.get(cif, []))
        if anomaly == "suspect_spike":  # 5x more than usual: probably a recipe that grabbed products or articles
            alert("suspect_spike", cif=cif, company=jobs[0]["company"], jobs=len(jobs), history=history.get(cif, []))
        new = [j for j in jobs if (j["url"] not in existing or (refresh and j["url"] in mine_urls)
                                   or (j["url"] in mine_urls and refreshed.get(j["url"]) != safety.FILTER_VERSION
                                       and _drifted(j, live_docs.get(j["url"]))))
               and not (anomaly == "suspect_spike" and j["url"] not in mine_urls)]
        if check_live is not None and not preview and any(_kind(j["url"]) != "ats" and j["url"] not in existing for j in new):
            # "the ad is current by definition" is false: ~1 in 5 ANOFM pages was already gone (404) when published, and own-site pages
            # can say "position filled" with a 200. Only a job people can really apply to is sent: check the page first.
            kept = []
            for j in new:
                u = j["url"]
                kind = _kind(u)
                if kind == "ats" or u in existing:             # only what peViitor does not hold yet is (re)sent: check it first
                    kept.append(j)
                    continue
                if pre["off"][kind] or pre["checked"][kind] >= _budget(kind, "PRECHECKS"):
                    stats[kind + "_deferred"] = stats.get(kind + "_deferred", 0) + 1       # checked (and sent) in a later run
                    continue
                pre["checked"][kind] += 1
                status = check_live(u)
                sleep(0.2)
                if status in safety.CLOSED_STATUSES:
                    pre["dead"][kind] += 1
                    if pre["checked"][kind] >= 20 and pre["dead"][kind] / pre["checked"][kind] > safety.MASS_404_SHARE:
                        pre["off"][kind] = True
                        alert(kind + "_mass_404", cif="*", checked=pre["checked"][kind], dead=pre["dead"][kind])
                    stats[kind + "_dead_skipped"] = stats.get(kind + "_dead_skipped", 0) + 1
                    pre["ok"].add(u)                                                  # answered once in this run: not asked again below
                    note(cif=cif, action="skip-dead-link", url=u, status=status)
                    continue
                pre["ok"].add(u)
                kept.append(j)
            new = kept
        if not new:
            continue
        if len(new) > caps["firm_batch"] and not refresh:  # one firm never floods: the rest follows in later runs, a human can look in between
            alert("firm_batch_capped", cif=cif, company=jobs[0]["company"], jobs=len(new), cap=caps["firm_batch"])
            new = new[:caps["firm_batch"]]
        if not preview and not mine_urls and stats["firms_new"] >= caps["new_firms"]:
            alert("cap_new_firms", cap=caps["new_firms"])
            continue
        if not preview and stats["jobs_sent"] + len(new) > caps["upserts"]:
            alert("cap_upserts", cap=caps["upserts"], sent=stats["jobs_sent"])
            break
        sent_now = 0
        if preview:
            note(cif=cif, action="preview", jobs=len(new))
            sent_now = len(new)
        else:
            try:
                for i in range(0, len(new), BATCH):
                    chunk = new[i:i + BATCH]
                    pending.setdefault(cif, []).extend(j["url"] for j in chunk)   # write-ahead: written BEFORE the send
                    safety.save_json(pending_path, pending)
                    upload(chunk)
                    known = published.setdefault(cif, [])
                    known.extend(j["url"] for j in chunk if j["url"] not in known)
                    for j in chunk:
                        payloads[j["url"]] = j
                        refreshed[j["url"]] = safety.FILTER_VERSION
                    note(cif=cif, company=chunk[0]["company"], action="upload", jobs=len(chunk), urls=[j["url"] for j in chunk])
                    sent_now += len(chunk)
                    pending.pop(cif, None)
                    safety.save_json(pub_path, published)
                    safety.save_json(pending_path, pending)
                    sleep(PAUSE)
                failed_in_a_row = 0
            except Exception as exc:     # one firm's failed upload must not end the run: what already went is in the ledger, the rest follows next run
                failed_in_a_row += 1
                stats["firms_failed"] = stats.get("firms_failed", 0) + 1
                alert("upload_failed", cif=cif, company=jobs[0]["company"], sent=sent_now, error=str(exc)[:200])
                if sent_now:
                    stats["jobs_sent"] += sent_now
                    stats["firms_published"] += 1
                if failed_in_a_row >= safety.MAX_FAILED_FIRMS_IN_A_ROW:
                    alert("upload_api_down", cif="*", failed_firms=failed_in_a_row)
                    break
                continue
        stats["firms_published"] += 1
        stats["jobs_sent"] += sent_now
        if not mine_urls:
            stats["firms_new"] += 1
        sleep(PAUSE / 2)
    if companies and not preview:
        safety.save_json(comp_path, sorted(comp_done))
    if firm_rows is not None and not preview and not sw["delete"]:
        stats["jobs_closed"] = _close_vanished(published, jobs_by_cif, firm_rows, blocked, rejected, history, liveness,
                                               remove_job, alert, check_live, sleep, only=in_canary, checked=pre["ok"])
        safety.save_json(pub_path, published)
    if check_live is not None and not preview and not sw["delete"]:
        closed_anofm = _recheck_live(published, blocked, liveness, remove_job, alert, check_live, sleep, only=in_canary, seed=run_id, skip=pre["ok"])  # "ok" = already asked in this run
        if closed_anofm:
            stats["jobs_closed"] = stats.get("jobs_closed", 0) + closed_anofm
            safety.save_json(pub_path, published)
    if not preview:
        for cif, jobs_now in jobs_by_cif.items():
            if firm_rows is None or safety.healthy_firm_row(firm_rows.get(cif)):
                safety.push_history(history, cif, len(jobs_now))
        for cif in published:
            if cif not in jobs_by_cif and firm_rows and safety.healthy_firm_row(firm_rows.get(cif)):
                safety.push_history(history, cif, 0)
    stats["alerts"] = len(alerts)
    save_ledgers()
    note(action="summary", **stats)
    return stats


def _norm_title(t) -> str:
    return cleaning.fold(re.sub(r"\s+", " ", str(t or ""))).strip()


def _drifted(job: dict, doc: dict | None) -> bool:
    """The record peViitor shows differs from today's clean job in a field the search API exposes (title, work mode): an older,
    worse title ("Descriere completa", "R&amp;D") or an ANOFM ad that now knows its work regime. Re-sent once per filter version."""
    if not doc:
        return False
    if doc.get("title") and _norm_title(doc["title"]) != _norm_title(job["title"]):
        return True
    return bool(job.get("workmode")) and "workmode" in doc and str(doc.get("workmode") or "") != job["workmode"]


def _doc_is_ours(doc: dict | None) -> bool:
    """The company document carries inviitor-crawler's own scraperFile (current or legacy), and nobody else's."""
    if not doc:
        return False
    sf = doc.get("scraperFile")
    vals = {str(x) for x in (sf if isinstance(sf, list) else [sf]) if x}
    return bool(vals) and vals <= ({SCRAPER_FILE} | set(LEGACY_SCRAPER_FILES))


def _is_anofm(url: str) -> bool:
    return urlparse(str(url or "")).netloc.lower() == safety.ANOFM_HOST


def _kind(url: str) -> str:
    """Where a job lives: ``anofm`` (public ad pages), ``ats`` (a feed that already knows when a job closes; their pages answer 429
    to a checker, so they are never asked) or ``site`` (the firm's own pages: nobody tells us when they close)."""
    if _is_anofm(url):
        return "anofm"
    return "ats" if jobscore.host_is_ats(str(url or "")) else "site"


def _budget(kind: str, what: str) -> int:
    return getattr(safety, "MAX_%s_%s" % (kind.upper(), what))


def _recheck_live(published, blocked, liveness, remove_job, alert, check_live, sleep, now=None, only=None, seed="", skip=(),
                  kinds=("anofm", "site")) -> int:
    """Published jobs that are still in the scrape can be dead too (the page answers 404 / 410, or says the position is filled, while
    the list still names it). A run re-checks at most MAX_*_RECHECKS published jobs of each kind: the ones with a first strike that is
    24 h old come first, then a shuffled slice of the rest (a different one every run). A dead link must be seen twice, 24 h apart,
    before the job is closed; on own sites one firm loses at most MAX_UNCERTAIN_DELETE_SHARE of its jobs per run.
    If most of the checks of one kind are dead in one run, the checker (or the site) is broken: nothing is decided and an alert is raised."""
    import hashlib
    now = now or datetime.now(timezone.utc)
    buckets = {k: ([], []) for k in kinds}
    sizes = {c: len(v) for c, v in published.items()}
    for cif, urls in sorted(published.items()):
        if cif in blocked or (only and not only(cif)):
            continue
        for u in urls:
            kind = _kind(u)
            if kind not in buckets or u in skip:       # skip: just checked by the pre-upload check / the vanished-jobs pass of this run
                continue
            entry = liveness.get(u)
            if entry is None:
                buckets[kind][1].append((cif, u))
            elif now - datetime.fromisoformat(entry["first"]) >= safety.LIVENESS_GAP:
                buckets[kind][0].append((cif, u))
    closed = 0
    for kind in kinds:
        due, rest = buckets[kind]
        rest.sort(key=lambda cu: hashlib.sha1((seed + cu[1]).encode()).hexdigest())
        verdicts = []
        for cif, u in (due + rest)[:_budget(kind, "RECHECKS")]:
            verdicts.append((cif, u, check_live(u)))
            sleep(0.2)
        dead = sum(1 for _, _, s in verdicts if s in safety.CLOSED_STATUSES)
        if len(verdicts) >= 20 and dead / len(verdicts) > safety.MASS_404_SHARE:
            alert(kind + "_mass_404", cif="*", checked=len(verdicts), dead=dead)
            continue
        per_firm: dict[str, int] = {}
        for cif, u, status in verdicts:
            entry, drop = safety.liveness_verdict(liveness.get(u), status, now)
            if entry is None:
                liveness.pop(u, None)
            else:
                liveness[u] = entry
            if not drop:
                continue
            if kind == "site" and per_firm.get(cif, 0) >= max(1, int(safety.MAX_UNCERTAIN_DELETE_SHARE * sizes.get(cif, 0))):
                continue                                # the strike stays in the ledger; the rest of this firm closes in a later run
            remove_job(cif, u, "DEAD_LINK_ANOFM" if kind == "anofm" else "DEAD_LINK")
            published[cif] = [x for x in published[cif] if x != u]
            liveness.pop(u, None)
            per_firm[cif] = per_firm.get(cif, 0) + 1
            closed += 1
    return closed


def _recheck_anofm(*args, **kw) -> int:
    return _recheck_live(*args, **dict(kw, kinds=("anofm",)))


def _close_vanished(published, jobs_by_cif, firm_rows, blocked, rejected, history, liveness, remove_job, alert, check_live,
                    sleep, now=None, only=None, checked=None) -> int:
    """Retire published jobs that are gone. Absent from a healthy ATS answer = closed at once; any other firm: the dead link
    (404/410) must be seen twice, 24 h apart. A firm under suspicion (zero jobs after having several) is left alone."""
    now = now or datetime.now(timezone.utc)
    closed = checks = 0
    for cif, urls in sorted(published.items()):
        row = firm_rows.get(cif)
        if cif in blocked or not urls or row is None or not safety.healthy_firm_row(row) or (only and not only(cif)):
            continue
        current = {j["url"] for j in jobs_by_cif.get(cif, [])}
        anomaly = safety.classify(len(current), history.get(cif, []))
        if anomaly == "suspect_zero":
            alert("suspect_zero", cif=cif, company=row.get("company"), history=history.get(cif, []))
            continue
        gone = safety.absent_from_ats(urls, current, row, anomaly)
        removed = set()
        for u in gone:
            remove_job(cif, u, "ABSENT_FROM_ATS")
            removed.add(u)
        if check_live is not None and not safety.is_ats(row):
            budget = int(safety.MAX_UNCERTAIN_DELETE_SHARE * len(urls))
            for u in [x for x in urls if x not in current and (cif, x) not in rejected]:
                if checks >= safety.MAX_LIVENESS_CHECKS:
                    break
                checks += 1
                if checked is not None:
                    checked.add(u)                                  # asked in this run: the re-check pass does not ask again
                entry, drop = safety.liveness_verdict(liveness.get(u), check_live(u), now)
                if entry is None:
                    liveness.pop(u, None)
                else:
                    liveness[u] = entry
                if drop and len(removed) < max(budget, 1):
                    remove_job(cif, u, "DEAD_LINK")
                    removed.add(u)
                    liveness.pop(u, None)
                sleep(0.2)
        if removed:
            published[cif] = [u for u in urls if u not in removed]
            closed += len(removed)
    return closed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="publish inviitor-crawler jobs to peViitor (guarded)")
    ap.add_argument("--state", required=True)
    ap.add_argument("--max-firms", type=int, default=None)
    ap.add_argument("--preview", action="store_true", help="do everything except the upload")
    ap.add_argument("--no-companies", action="store_true", help="jobs only: do not create company documents")
    ap.add_argument("--jobs", default=None, help="jobs.jsonl (default: <state>/out/jobs.jsonl)")
    ap.add_argument("--ledger", default=None, help="folder for publish_state.json and publish_log.jsonl (default: the state folder)")
    ap.add_argument("--no-purge", action="store_true", help="do not delete earlier published jobs that the cleaning now rejects (default: delete them on every run)")
    ap.add_argument("--purge-rejected", action="store_true", help="(kept for compatibility: purging is now the default)")
    ap.add_argument("--max-upserts", type=int, default=None, help="cap on jobs sent in one run (default %d; raise it for a one-off --refresh)" % safety.MAX_UPSERTS_PER_RUN)
    ap.add_argument("--max-new-firms", type=int, default=None, help="cap on firms published for the first time in one run (default %d)" % safety.MAX_NEW_FIRMS_PER_RUN)
    ap.add_argument("--quality-gate", choices=("reject", "strict"), default=safety.env_var(os.environ, "QUALITY_GATE") or "reject",
                    help="reject (default): only jobs with a very low confidence score are refused; strict: the borderline ones are also held "
                         "back from the upload (never deleted for it). Calibrate with tools/eval_gold.py first")
    ap.add_argument("--canary", type=int, default=None, metavar="N", help="work only on the firms whose CIF is a multiple of N (20 = about 5%%): try a filter change on a sample first")
    ap.add_argument("--no-liveness", action="store_true", help="do not check the links of published jobs that vanished from the site")
    ap.add_argument("--refresh", action="store_true", help="re-send the jobs inviitor-crawler already published (better title / salary / work mode replace the old record)")
    ap.add_argument("--repair-companies", action="store_true", help="give the company documents inviitor-crawler created the workflow link as scraperFile, then stop")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if fetch.sandbox():
        args.preview = True  # sandbox: read peViitor, never write to it
        logging.getLogger("scraper.go_live").warning("CRAWLER_SANDBOX is on: forcing --preview, no writes to peViitor")
    if not safety.writes_allowed(os.environ.get("GITHUB_REPOSITORY")):
        args.preview = True  # a fork / copy has its own ledger: whatever it wrote would be unknown to the official one
        logging.getLogger("scraper.go_live").warning("run inside %s, not %s: forcing --preview, no writes to peViitor",
                                                     os.environ.get("GITHUB_REPOSITORY"), safety.OFFICIAL_REPO)
    if args.repair_companies:
        print(json.dumps(repair_companies(args.ledger or args.state, preview=args.preview)), flush=True)
        return 0
    from .report import read_jsonl

    rows_path = Path(args.state) / "out" / "jobs_by_firm.jsonl"
    firm_rows = {str(r.get("cif", "")).zfill(8): r for r in read_jsonl(rows_path)} if rows_path.exists() and not args.jobs else None
    check_live = None
    if not args.no_liveness and not args.preview:
        from .net import Net
        check_live = Net(interval=2.0, retries=1, respect_robots=False).status
    caps = {k: v for k, v in (("upserts", args.max_upserts), ("new_firms", args.max_new_firms)) if v is not None}
    stats = run(args.state, max_firms=args.max_firms, preview=args.preview, jobs_file=args.jobs, ledger=args.ledger,
                 companies=not args.no_companies, purge=not args.no_purge, refresh=args.refresh, owner_doc=fetch_company,
                 firm_rows=firm_rows, check_live=check_live, caps=caps, canary=args.canary, gate=args.quality_gate)
    print(json.dumps(stats), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
