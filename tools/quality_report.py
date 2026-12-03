"""Weekly quality report from the publish ledger (publish_log.jsonl) and the crawl report.

    python tools/quality_report.py --ledger pub_repo [--state state_repo] [--days 7]

Counts, over the last N days: jobs sent, jobs purged (by rejection code), jobs closed (absent / dead link), firms excluded,
alerts, runs; and the share of rejected raw jobs from the latest crawl report. A rising rejection or closure rate, or a
growing number of alerts, is the signal to look at the filters. Prints Markdown (and appends to $GITHUB_STEP_SUMMARY).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path


def read_jsonl(path: Path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def build(ledger: Path, state: Path | None, days: int, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    sent = purged = closed = excluded = runs = 0
    purge_reasons: Counter = Counter()
    closed_reasons: Counter = Counter()
    alert_types: Counter = Counter()
    for r in read_jsonl(ledger / "publish_log.jsonl"):
        try:
            at = datetime.fromisoformat(r["at"])
        except (KeyError, ValueError):
            continue
        if at < since:
            continue
        a = r.get("action")
        if a == "upload":
            sent += int(r.get("jobs", 0))
        elif a == "purge":
            purged += 1
            purge_reasons[r.get("why") or "?"] += 1
        elif a == "firm-excluded":
            excluded += 1
        elif a == "alert":
            alert_types[r.get("type", "?")] += 1
        elif a == "summary":
            runs += 1
    for r in read_jsonl(ledger / "deleted_jobs.jsonl"):
        try:
            at = datetime.fromisoformat(r["at"])
        except (KeyError, ValueError):
            continue
        if at >= since and not str(r.get("reason", "")).startswith("REJECTED"):
            closed += 1
            closed_reasons[r["reason"]] += 1
    rep = {"days": days, "runs": runs, "jobs_sent": sent, "jobs_purged": purged, "purged_by_reason": dict(purge_reasons.most_common()),
           "jobs_closed": closed, "closed_by_reason": dict(closed_reasons.most_common()), "firms_excluded": excluded,
           "alerts": dict(alert_types.most_common())}
    if state and (state / "reports" / "crawl_report.json").exists():
        try:
            rep["reject_rate"] = json.loads((state / "reports" / "crawl_report.json").read_text(encoding="utf-8"))["rejections"]["reject_rate"]
        except (ValueError, KeyError):
            pass
    published = {}
    try:
        published = json.loads((ledger / "publish_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    rep["published_now"] = sum(len(v) for v in published.values())
    rep["firms_now"] = sum(1 for v in published.values() if v)
    return rep


def to_markdown(rep: dict) -> str:
    lines = [f"## Raport calitate - ultimele {rep['days']} zile", "",
             f"- joburi publicate acum: **{rep['published_now']}** la **{rep['firms_now']}** firme",
             f"- rulari: {rep['runs']}, joburi trimise: {rep['jobs_sent']}, sterse (respinse de filtre): {rep['jobs_purged']}, "
             f"inchise (disparute / link mort): {rep['jobs_closed']}, firme excluse: {rep['firms_excluded']}"]
    if "reject_rate" in rep:
        lines.append(f"- rata de respingere a joburilor brute (ultimul ciclu): **{rep['reject_rate'] * 100:.1f}%**")
    for title, key in (("Sterse dupa motiv", "purged_by_reason"), ("Inchise dupa motiv", "closed_by_reason"), ("Alerte", "alerts")):
        if rep[key]:
            lines += ["", f"### {title}", ""] + [f"- {k}: {v}" for k, v in rep[key].items()]
    lines += ["", "Verificare manuala: ia 50 de joburi publicate la intamplare si numara cate sunt reale (tinta >= 98%)."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--state", default=None)
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args(argv)
    md = to_markdown(build(Path(args.ledger), Path(args.state) if args.state else None, args.days))
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(md)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
