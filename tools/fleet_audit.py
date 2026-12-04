"""Read-only audit of the individual scrapers (the *-scraper repos of the org): what each one has live on peViitor, judged by
inviitor-crawler's own cleaning rules. Writes nothing to peViitor and nothing to the scraper repos.

Alerts (printed, and exit code 2 when any applies, so a workflow can open one issue):
  JUNK_SHARE   a scraper whose live jobs are >= 20% rejected by the rules (and at least 3 of them)
  FLOOD        a scraper with more than 300 live jobs of its own (none has more than ~110 today)
  SPIKE        a scraper whose live count is >= 20 and >= 5x its count in the previous audit (--previous file)
"""
from __future__ import annotations

import argparse
import base64
import collections
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import cleaning, jobscore  # noqa: E402

ORG = "peviitor-scrapers"
API = "https://api.peviitor.ro/v1/scraper/jobs/?cif={cif}&rows=500"
JUNK_SHARE, JUNK_MIN, FLOOD_AT, SPIKE_MIN, SPIKE_X = 0.20, 3, 300, 20, 5


def gh_json(path: str):
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None


def repo_file(repo: str, path: str):
    d = gh_json(f"repos/{ORG}/{repo}/contents/{path}")
    if not d or "content" not in d:
        return None
    try:
        return json.loads(base64.b64decode(d["content"]).decode("utf-8-sig"))
    except Exception:
        return None


def live_jobs(cif: str):
    """The jobs peViitor has for a CIF: a list, [] when it has none, None when the API could not answer."""
    url = API.format(cif=cif.zfill(8) if cif.isdigit() and len(cif) < 8 else cif)
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "job_seeker_ro_spider"}), timeout=40)
        return json.loads(r.read().decode("utf-8")).get("data", [])
    except urllib.error.HTTPError as e:
        return [] if e.code == 404 else None
    except Exception:
        return None


def judge(job: dict) -> str:
    """'' when the job passes, else the reason code (same codes as the crawler's publisher)."""
    title, url = str(job.get("title") or ""), str(job.get("url") or "")
    checks = (("NONJOB_URL", lambda: cleaning.non_job_url(url)), ("FOREIGN_URL", lambda: cleaning.foreign_url(url)),
              ("NONJOB_TITLE", lambda: cleaning.non_job_title(title)),
              ("FOREIGN_TITLE", lambda: cleaning.foreign_reason(title, job.get("location") or [])),
              ("DECORATED", lambda: cleaning.decorated_offer(title)))
    for code, fn in checks:
        try:
            if fn():
                return code
        except Exception:
            return "MALFORMED"
    try:
        score, _ = jobscore.score({"title": title, "url": url, "company": job.get("company"), "location": job.get("location") or []})
        if score < jobscore.REJECT_BELOW:
            return "LOW_CONFIDENCE"
    except Exception:
        pass
    return ""


def find_cif(repo: str):
    """(cif, own url prefix). Three layouts exist: scraper/config/, config/ and, for the python scrapers, the repo description."""
    c = repo_file(repo, "scraper/config/company.json") or repo_file(repo, "config/company.json") or {}
    s = repo_file(repo, "scraper/config/scraper.json") or repo_file(repo, "config/scraper.json") or {}
    cif = str(c.get("id") or c.get("cif") or "").strip()
    if not cif or "{{" in cif:
        desc = (gh_json(f"repos/{ORG}/{repo}") or {}).get("description") or ""
        m = re.search(r"(?:CUI|CIF)\s*:?\s*(?:RO)?\s*(\d{2,10})", desc, re.I)
        cif = m.group(1) if m else ""
    prefix = str(s.get("ownJobUrlPrefix") or "")
    return cif, ("" if "{{" in prefix else prefix)


def audit_repo(repo: str) -> dict:
    cif, prefix = find_cif(repo)
    if not cif:
        return {"repo": repo, "skip": "no CIF"}
    jobs = live_jobs(cif)
    if jobs is None:
        return {"repo": repo, "cif": cif, "skip": "api error"}
    mine = [j for j in jobs if str(j.get("url") or "").startswith(prefix)] if prefix else jobs
    bad, examples = collections.Counter(), []
    for j in mine:
        why = judge(j)
        if why:
            bad[why] += 1
            if len(examples) < 4:
                examples.append([why, j.get("title"), j.get("url")])
    return {"repo": repo, "cif": cif, "live": len(jobs), "mine": len(mine), "bad": dict(bad), "bad_n": sum(bad.values()), "examples": examples}


def alerts_for(rows: list[dict], previous: dict[str, int] | None = None) -> list[dict]:
    out = []
    for r in rows:
        if "skip" in r:
            continue
        if r["bad_n"] >= JUNK_MIN and r["bad_n"] >= JUNK_SHARE * max(r["mine"], 1):
            out.append({"type": "JUNK_SHARE", "repo": r["repo"], "bad": r["bad_n"], "of": r["mine"], "examples": r["examples"][:2]})
        if r["mine"] > FLOOD_AT:
            out.append({"type": "FLOOD", "repo": r["repo"], "jobs": r["mine"]})
        before = (previous or {}).get(r["repo"])
        if before is not None and r["mine"] >= SPIKE_MIN and r["mine"] >= SPIKE_X * max(before, 1):
            out.append({"type": "SPIKE", "repo": r["repo"], "jobs": r["mine"], "before": before})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="fleet_audit.json")
    ap.add_argument("--previous", default="", help="a fleet_audit.json of an earlier audit, for the SPIKE rule")
    args = ap.parse_args(argv)
    names = subprocess.run(["gh", "repo", "list", ORG, "--limit", "500", "--no-archived", "--json", "name", "--jq", ".[].name"],
                           capture_output=True, text=True, encoding="utf-8").stdout.split()
    names = [n for n in names if "scraper" in n and n != "inviitor-crawler"]
    with ThreadPoolExecutor(8) as ex:
        rows = list(ex.map(audit_repo, names))
    previous = None
    if args.previous and Path(args.previous).exists():
        previous = {r["repo"]: r["mine"] for r in json.loads(Path(args.previous).read_text(encoding="utf-8")).get("rows", []) if "mine" in r}
    ok = [r for r in rows if "skip" not in r]
    alerts = alerts_for(rows, previous)
    if names and len(ok) < 0.5 * len(names):   # a token that cannot read the repos would otherwise look like a clean fleet
        alerts.append({"type": "AUDIT_BLIND", "audited": len(ok), "repos": len(names)})
    total, bad = sum(r["mine"] for r in ok), sum(r["bad_n"] for r in ok)
    summary = {"repos": len(names), "audited": len(ok), "skipped": len(rows) - len(ok), "jobs": total, "bad": bad,
               "bad_pct": round(100 * bad / max(total, 1), 2), "alerts": alerts}
    Path(args.out).write_text(json.dumps({**summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 2 if alerts else 0


if __name__ == "__main__":
    raise SystemExit(main())
