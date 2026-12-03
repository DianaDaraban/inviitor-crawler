"""Rollback: put back the jobs a run deleted.

    python -m scraper.restore --ledger pub_repo --run-id 20261203T150000Z [--cif 01234567] [--reason DEAD_LINK] [--dry-run]

``go_live`` appends every deleted job, with its payload, to ``deleted_jobs.jsonl`` in the ledger. This re-sends those payloads
(upsert by URL, so running it twice is harmless) and puts the URLs back in ``publish_state.json``. A deletion whose payload
was not known (the job was published before the archive existed) is listed and skipped: it comes back on its own when the
site shows the ad again.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import api, safety

BATCH = 50


def restore(ledger: str | Path, run_id: str, *, cif: str | None = None, reason: str | None = None, dry_run: bool = False,
            upload=api.upsert_jobs) -> dict:
    led = Path(ledger)
    rows = [r for r in safety.read_archive(led / "deleted_jobs.jsonl") if r.get("run_id") == run_id
            and (not cif or r.get("cif") == cif) and (not reason or str(r.get("reason", "")).startswith(reason))]
    with_payload = [r for r in rows if isinstance(r.get("job"), dict)]
    out = {"run_id": run_id, "matched": len(rows), "restorable": len(with_payload), "no_payload": len(rows) - len(with_payload),
           "restored": 0, "dry_run": dry_run}
    if dry_run or not with_payload:
        return out
    for i in range(0, len(with_payload), BATCH):
        upload([r["job"] for r in with_payload[i:i + BATCH]])
    state_path = led / "publish_state.json"
    published = safety.load_json(state_path, {})
    for r in with_payload:
        known = published.setdefault(r["cif"], [])
        if r["url"] not in known:
            known.append(r["url"])
    state_path.write_text(json.dumps(published), encoding="utf-8")
    out["restored"] = len(with_payload)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="restore the jobs deleted by one run")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--cif", default=None)
    ap.add_argument("--reason", default=None, help="only reasons starting with this (REJECTED, ABSENT_FROM_ATS, DEAD_LINK)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    print(json.dumps(restore(args.ledger, args.run_id, cif=args.cif, reason=args.reason, dry_run=args.dry_run)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
