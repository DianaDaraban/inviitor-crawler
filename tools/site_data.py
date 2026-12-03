"""Data for the inviitor-crawler site (static, GitHub Pages).

    python tools/site_data.py --state state_repo --firms-dir evidenta/data/konig --out site/data

Reads the inviitor-crawler run state (``out/jobs.jsonl``, ``docs_site.jsonl``) and the evidence repo's per-county firm lists
(``data/konig/<category>/<county>.csv.gz``, ANAF-checked), and writes three small files the page loads:
``jobs.json`` (jobs found, cleaned to the peViitor standard, one firm per URL), ``firms.json`` (firms with a website)
and ``meta.json`` (counts and dates). No personal data: firms and public job ads only.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import exclusions, go_live  # noqa: E402

EXCLUDED_CATEGORIES = {"INVALIDA"}


def read_jsonl(path: Path) -> list[dict]:
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def load_firm_info(firms_dir: Path, wanted: set[str]) -> tuple[dict[str, dict], set[str], int]:
    """CIF -> {judet, angajati, cifra, caen} for the wanted CIFs; CIFs marked invalid; total firms checked."""
    info: dict[str, dict] = {}
    invalid: set[str] = set()
    total = 0
    summary = firms_dir / "summary.json"
    if summary.exists():
        total = int(json.loads(summary.read_text(encoding="utf-8")).get("total") or 0)
    for shard in sorted(firms_dir.glob("*/*.csv.gz")):
        category = shard.parent.name
        with gzip.open(shard, "rt", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                cif = (row.get("cif") or "").strip().zfill(8)
                if cif not in wanted:
                    continue
                if category in EXCLUDED_CATEGORIES:
                    invalid.add(cif)
                    continue
                info[cif] = {"judet": (row.get("judet") or "").strip(), "angajati": _int(row.get("angajati")),
                             "cifra": _int(row.get("cifra_afaceri")), "caen": (row.get("caen") or "").strip()}
    return info, invalid, total


def _int(value) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def effective_state(state: Path) -> Path:
    """The site shows the last *finished* pass: while a new cycle is still running (it starts from zero),
    state/prev holds the complete previous pass."""
    try:
        finished = json.loads((state / "run_summary.json").read_text(encoding="utf-8")).get("finished")
    except (OSError, ValueError):
        finished = True
    prev = state / "prev"
    if finished is False and (prev / "docs_site.jsonl").exists() and (prev / "out" / "jobs.jsonl").exists():
        return prev
    return state


def build(state: Path, firms_dir: Path, out: Path, exclusions_path: Path | None = None) -> dict:
    state = effective_state(state)
    excl = exclusions.load(exclusions_path) if exclusions_path else {"firms": {}, "jobs": {}}
    jobs_by_cif = go_live.load_jobs(state / "out" / "jobs.jsonl")
    # the day inviitor-crawler found each ad (the cleaned job carries the cleaning day, which would always read "today")
    found_on: dict[str, str] = {}
    for raw in read_jsonl(state / "out" / "jobs.jsonl"):
        day = str(raw.get("date") or "")[:10]
        if raw.get("url") and day and (raw["url"] not in found_on or day < found_on[raw["url"]]):
            found_on[str(raw["url"]).strip()] = day
    sites = read_jsonl(state / "docs_site.jsonl")
    wanted = {str(d["id"]).zfill(8) for d in sites if d.get("id")} | set(jobs_by_cif)
    info, invalid, total_checked = load_firm_info(firms_dir, wanted)

    firms = []
    for d in sites:
        cif = str(d.get("id", "")).zfill(8)
        if not d.get("id") or cif in invalid or cif in excl["firms"]:
            continue
        i = info.get(cif, {})
        site = (d.get("website") or [""])[0]
        employees = d.get("employees") if isinstance(d.get("employees"), int) else i.get("angajati")
        firms.append([cif, d.get("company", ""), i.get("judet", ""), employees, i.get("cifra"), site, len(jobs_by_cif.get(cif, []))])
    firms.sort(key=lambda r: (-(r[3] or 0), r[1]))

    jobs = []
    for cif, js in jobs_by_cif.items():
        if cif in invalid or cif in excl["firms"]:
            continue
        judet = info.get(cif, {}).get("judet", "")
        for j in js:
            if exclusions.is_excluded(excl, cif, j["url"]):
                continue
            jobs.append([j["title"], j["company"], cif, j["location"], j["url"], j.get("workmode", ""), found_on.get(j["url"], ""), judet])
    jobs.sort(key=lambda r: (r[6], r[0]), reverse=True)

    out.mkdir(parents=True, exist_ok=True)
    (out / "jobs.json").write_text(json.dumps({"cols": ["titlu", "firma", "cif", "locatii", "url", "workmode", "data", "judet"], "rows": jobs},
                                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "firms.json").write_text(json.dumps({"cols": ["cif", "firma", "judet", "angajati", "cifra", "site", "joburi"], "rows": firms},
                                               ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "firms_checked": total_checked,
            "firms_with_site": len(firms), "firms_with_jobs": sum(1 for f in firms if f[6]), "jobs": len(jobs)}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--firms-dir", required=True, help="evidence repo folder data/konig")
    ap.add_argument("--out", required=True)
    ap.add_argument("--exclusions", default=None, help="exclusions.json of the ledger (firms / jobs removed by hand)")
    args = ap.parse_args(argv)
    print(json.dumps(build(Path(args.state), Path(args.firms_dir), Path(args.out), Path(args.exclusions) if args.exclusions else None)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
