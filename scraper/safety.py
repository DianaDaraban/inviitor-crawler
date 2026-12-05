"""Safety nets for publishing: kill-switches, caps, per-firm anomalies, closed-job detection, rollback archive.

Pure helpers used by ``go_live.run``; nothing here talks to peViitor except through the callables passed in.

* kill-switches: repo variables ``CRAWLER_PAUSE_PUBLISH`` (no writes at all) and ``CRAWLER_PAUSE_DELETE`` (no deletions). 
  ``CRAWLER_PUBLISH=false`` is the same as "pause publish". Read at the start of the step, not only of the workflow.
* caps per run: uploads, new firms, deletions per firm for the *uncertain* signals (absence, dead link). A rule veto
  (not a job, abroad) is deterministic and only bound by the global purge cap in ``go_live``.
* anomalies: a firm that goes from several jobs to zero (``suspect_zero``) or suddenly shows 5x more (``suspect_spike``)
  is not trusted: nothing is deleted for the first, nothing new is published for the second.
* closed jobs: absent from a healthy ATS answer = closed; a dead link (404/410) counts only twice, 24 h apart.
* rollback: every deleted job is appended with its payload to ``deleted_jobs.jsonl``; ``restore.py`` puts them back.
"""
from __future__ import annotations

import json
import os
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path

FILTER_VERSION = "2026-12-05.1"
MAX_UPSERTS_PER_RUN = 600
MAX_NEW_FIRMS_PER_RUN = 25
MAX_JOBS_PER_FIRM_PER_RUN = 100       # one firm sends at most this many new jobs per run; the rest follows in later runs
MAX_UNCERTAIN_DELETE_SHARE = 0.5      # per firm, for deletions that rest on absence / a dead link
MAX_LIVENESS_CHECKS = 150             # dead-link checks per run
LIVENESS_GAP = timedelta(hours=24)
HISTORY_KEEP = 3
SPIKE_FACTOR, SPIKE_MIN = 5, 20
ZERO_MEDIAN_MIN = 3
CLOSED_STATUSES = (404, 410)
ANOFM_HOST = "mediere.anofm.ro"
MAX_ANOFM_PRECHECKS = 120             # dead-link checks of NEW ANOFM ads per run (an ad whose page is gone is not sent)
MAX_ANOFM_RECHECKS = 120              # re-checks of already published ANOFM ads per run (404/410 seen twice, 24 h apart: closed)
ANOFM_MASS_404_SHARE = 0.6            # more than this share of 20+ checks dead in one run: ANOFM itself is broken, decide nothing
MASS_404_SHARE = ANOFM_MASS_404_SHARE
OFFICIAL_REPO = "peviitor-scrapers/inviitor-crawler"   # only runs of THIS repository write to peViitor: forks and copies only read
MAX_FAILED_FIRMS_IN_A_ROW = 5        # uploads that fail for this many firms in a row: the API is down, stop sending for this run
MAX_SITE_PRECHECKS = 120              # same for NEW jobs on a firm's own site (every non-ATS, non-ANOFM host): a 404/410 or a 'position filled' page is not sent
MAX_SITE_RECHECKS = 120               # re-checks of published jobs on own sites per run (two strikes 24 h apart close them)
ATS_METHODS = {"greenhouse", "lever", "lever_eu", "workable", "recruitee", "smartrecruiters", "personio", "workday", "ashby"}
UNHEALTHY_FLAGS = {"truncated", "engine_error", "suspect_zero", "checks_capped", "hard_timeout", "recipe_drift", "cold_skip"}


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def env_var(env, name: str) -> str | None:
    """The value of CRAWLER_<name>, or None when unset/empty."""
    return env.get("CRAWLER_" + name) or None


def switches(env=None) -> dict[str, bool]:
    env = os.environ if env is None else env
    return {"publish": _truthy(env_var(env, "PAUSE_PUBLISH")) or str(env_var(env, "PUBLISH") or "").strip().lower() == "false",
            "delete": _truthy(env_var(env, "PAUSE_DELETE"))}


def now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


# ---- anomalies --------------------------------------------------------------------------------------------------

def classify(count_now: int, history: list[int]) -> str:
    """'' (normal), 'suspect_zero' or 'suspect_spike', judged against the median of the last visits that worked."""
    if not history:
        return ""
    med = statistics.median(history)
    if count_now == 0 and med >= ZERO_MEDIAN_MIN:
        return "suspect_zero"
    if count_now >= SPIKE_MIN and count_now >= SPIKE_FACTOR * max(med, 1):
        return "suspect_spike"
    return ""


def push_history(history: dict, cif: str, count: int) -> None:
    h = history.setdefault(cif, [])
    h.append(int(count))
    del h[:-HISTORY_KEEP]


# ---- closed jobs ------------------------------------------------------------------------------------------------

def healthy_firm_row(row: dict | None) -> bool:
    """The crawl of this firm in the current pass looked at everything and nothing went wrong."""
    return bool(row) and not (set(row.get("flags") or []) & UNHEALTHY_FLAGS) and not any(
        s.get("state") in ("error", "rejected") for s in row.get("layers") or [])


def is_ats(row: dict | None) -> bool:
    return bool(row) and str(row.get("method") or "").removeprefix("js:") in ATS_METHODS


def absent_from_ats(published_urls: list[str], current_urls: set[str], row: dict | None, status: str) -> list[str]:
    """Published jobs that a healthy, non-empty ATS answer no longer lists: closed. Nothing for a firm under suspicion."""
    if status or not is_ats(row) or not healthy_firm_row(row) or not current_urls:
        return []
    gone = [u for u in published_urls if u not in current_urls]
    return gone if len(gone) <= MAX_UNCERTAIN_DELETE_SHARE * max(len(published_urls), 1) else []


def liveness_verdict(entry: dict | None, status: int, now: datetime) -> tuple[dict | None, bool]:
    """(new ledger entry or None to forget it, delete now?). A closed status (404/410) counts as a second strike only when
    it is seen again at least 24 h after the first; anything else (200, timeout, 403...) wipes the record."""
    if status not in CLOSED_STATUSES:
        return None, False
    if not entry:
        return {"fails": 1, "first": now_iso(now)}, False
    first = datetime.fromisoformat(entry["first"])
    fails = int(entry.get("fails", 1))
    if now - first >= LIVENESS_GAP:
        fails += 1
    return {"fails": fails, "first": entry["first"], "last": now_iso(now)}, fails >= 2


# ---- rollback archive -------------------------------------------------------------------------------------------

def archive_deleted(path: Path, run_id: str, reason: str, cif: str, url: str, job: dict | None) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"run_id": run_id, "at": now_iso(), "reason": reason, "cif": cif, "url": url, "job": job},
                            ensure_ascii=False) + "\n")


def read_archive(path: Path) -> list[dict]:
    rows: list[dict] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def writes_allowed(repo: str | None) -> bool:
    """False for a run inside a fork / copy of the repository (GITHUB_REPOSITORY is set by Actions): it has its own ledger, so whatever
    it wrote to peViitor would be unknown to the official ledger (orphans). No variable: a fork can not switch this on by mistake."""
    return not repo or repo.strip().lower() == OFFICIAL_REPO.lower()
