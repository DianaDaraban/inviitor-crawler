"""Measurement (phase 0): where the time of a pass goes and why jobs are rejected.

    python -m scraper.report --state state_repo [--out reports] [--summary $GITHUB_STEP_SUMMARY]

Reads ``out/jobs_by_firm.jsonl`` (one row per firm: method, layers, requests, renders, seconds, flags) and
``out/jobs.jsonl`` (raw jobs), writes ``reports/crawl_report.json`` and ``reports/ats_inventory.csv`` next to the state and
prints a Markdown summary. Pure reading: it never touches the network.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path

ATS_NAMES = {"greenhouse", "lever", "lever_eu", "workable", "recruitee", "smartrecruiters", "personio", "workday", "ashby"}


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _n(f: dict) -> int:
    j = f.get("jobs")
    return len(j) if isinstance(j, list) else int(j or 0)


def _method_group(method: str) -> str:
    m = (method or "none").removeprefix("js:")
    return "ats" if m in ATS_NAMES else m


def time_report(firms: list[dict]) -> dict:
    """Seconds, requests and renders by method, the slowest firms and how much of the total the slowest 10% take."""
    total = sum(float(f.get("seconds") or 0) for f in firms) or 0.0
    by_method: dict[str, dict] = {}
    for f in firms:
        g = by_method.setdefault(_method_group(f.get("method", "none")), {"firms": 0, "seconds": 0.0, "requests": 0, "renders": 0, "jobs": 0})
        g["firms"] += 1
        g["seconds"] += float(f.get("seconds") or 0)
        g["requests"] += int(f.get("requests") or 0)
        g["renders"] += int(f.get("renders") or 0)
        g["jobs"] += _n(f)
    slow = sorted(firms, key=lambda f: -float(f.get("seconds") or 0))
    top10 = slow[: max(1, len(slow) // 10)] if slow else []
    return {
        "firms": len(firms), "seconds_total": round(total, 1), "requests_total": sum(int(f.get("requests") or 0) for f in firms),
        "renders_total": sum(int(f.get("renders") or 0) for f in firms),
        "slowest_10pct_share": round(sum(float(f.get("seconds") or 0) for f in top10) / total, 3) if total else 0.0,
        "by_method": {k: {**v, "seconds": round(v["seconds"], 1)} for k, v in sorted(by_method.items(), key=lambda kv: -kv[1]["seconds"])},
        "slowest": [{"cif": f.get("cif"), "company": f.get("company"), "method": f.get("method"), "seconds": f.get("seconds"),
                     "requests": f.get("requests"), "flags": f.get("flags")} for f in slow[:20]],
        "flags": dict(Counter(fl for f in firms for fl in (f.get("flags") or [])).most_common()),
        "with_jobs": sum(1 for f in firms if _n(f)),
    }


def ats_inventory(firms: list[dict], recipes_dir: Path | None) -> list[dict]:
    """Firms whose jobs came from a known ATS (method) or whose recipe names one: the ones that can use the public JSON API."""
    out = []
    for f in firms:
        method = (f.get("method") or "").removeprefix("js:")
        ats, slug = (method if method in ATS_NAMES else ""), ""
        if recipes_dir and f.get("cif"):
            try:
                r = json.loads((recipes_dir / f"{f['cif']}.json").read_text(encoding="utf-8"))
                if r.get("ats") in ATS_NAMES:
                    ats, slug = r["ats"], str(r.get("slug") or "")
            except (OSError, ValueError):
                pass
        if ats:
            out.append({"cif": f.get("cif"), "company": f.get("company"), "site": f.get("site") or "", "ats": ats, "slug": slug,
                        "jobs": _n(f)})
    return sorted(out, key=lambda r: (r["ats"], str(r["cif"])))


def rejection_report(jobs_path: Path) -> dict:
    """Why raw jobs are rejected by the publish cleaning: counts by reason code and the worst firms."""
    from . import go_live  # local import: go_live pulls in requests, the rest of this module does not need it

    why: Counter = Counter()
    per_firm: dict[str, Counter] = {}
    total = 0
    for raw in read_jsonl(jobs_path):
        total += 1
        job, code = go_live.clean_job_why(raw)
        if job is None:
            why[code] += 1
            per_firm.setdefault(str(raw.get("cif", "")).zfill(8), Counter())[code] += 1
    worst = sorted(per_firm.items(), key=lambda kv: -sum(kv[1].values()))[:15]
    return {"raw_jobs": total, "rejected": sum(why.values()), "reject_rate": round(sum(why.values()) / total, 4) if total else 0.0,
            "by_reason": dict(why.most_common()), "worst_firms": [{"cif": c, "rejected": sum(k.values()), "reasons": dict(k)} for c, k in worst]}


def build(state: Path) -> dict:
    firms = read_jsonl(state / "out" / "jobs_by_firm.jsonl")
    rep = {"time": time_report(firms), "rejections": rejection_report(state / "out" / "jobs.jsonl")}
    host_stats = state / "out" / "host_stats.json"
    if host_stats.exists():
        try:
            hs = json.loads(host_stats.read_text(encoding="utf-8"))
            rep["hosts_worst"] = sorted(({"host": h, **v} for h, v in hs.items()), key=lambda r: -(r.get("errors", 0)))[:15]
        except ValueError:
            pass
    return rep


def to_markdown(rep: dict) -> str:
    t, r = rep["time"], rep["rejections"]
    lines = ["## Raport de masurare (inviitor-crawler)", "",
             f"- firme: **{t['firms']}** ({t['with_jobs']} cu joburi), timp total **{t['seconds_total'] / 3600:.1f} h**, "
             f"cereri **{t['requests_total']}**, randari **{t['renders_total']}**",
             f"- cele mai lente 10% din firme iau **{t['slowest_10pct_share'] * 100:.0f}%** din timp",
             f"- joburi brute **{r['raw_jobs']}**, respinse la publicare **{r['rejected']}** ({r['reject_rate'] * 100:.1f}%)", "",
             "### Timp pe metoda", "", "| metoda | firme | secunde | cereri | randari | joburi |", "|---|---:|---:|---:|---:|---:|"]
    for k, v in t["by_method"].items():
        lines.append(f"| {k} | {v['firms']} | {v['seconds']} | {v['requests']} | {v['renders']} | {v['jobs']} |")
    lines += ["", "### Motive de respingere", "", "| cod | joburi |", "|---|---:|"] + [f"| {k} | {v} |" for k, v in r["by_reason"].items()]
    lines += ["", "### Primele 10 firme dupa timp", "", "| firma | metoda | s | cereri | steaguri |", "|---|---|---:|---:|---|"]
    for f in t["slowest"][:10]:
        lines.append(f"| {f['company']} | {f['method']} | {f['seconds']} | {f['requests']} | {', '.join(f['flags'] or [])} |")
    if t["flags"]:
        lines += ["", "### Steaguri", "", ", ".join(f"{k}: {v}" for k, v in t["flags"].items())]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="crawl measurement report (reads the run state, no network)")
    ap.add_argument("--state", required=True)
    ap.add_argument("--out", default=None, help="folder for crawl_report.json and ats_inventory.csv (default: <state>/reports)")
    ap.add_argument("--summary", default=None, help="append the Markdown to this file (e.g. $GITHUB_STEP_SUMMARY)")
    args = ap.parse_args(argv)
    st = Path(args.state)
    out = Path(args.out) if args.out else st / "reports"
    out.mkdir(parents=True, exist_ok=True)
    rep = build(st)
    (out / "crawl_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    inv = ats_inventory(read_jsonl(st / "out" / "jobs_by_firm.jsonl"), st / "recipes")
    with (out / "ats_inventory.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["cif", "company", "site", "ats", "slug", "jobs"])
        w.writeheader()
        w.writerows(inv)
    md = to_markdown(rep)
    target = args.summary or os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(md)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
