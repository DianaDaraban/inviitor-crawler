"""Re-verificare ANAF lunara a tuturor firmelor din evidenta (stare, forma juridica, CAEN, denumire, adresa).

Reluabila si cu buget de timp: o "trecere" = fiecare CIF verificat cel putin o data de la inceputul lunii (``--since``).
Starea sta in ``screened.jsonl.gz`` (un rand per CIF, cu data verificarii) + ``anaf_summary.json``; workflow-ul
``anaf-lunar.yml`` o tine pe branch-ul ``anaf-state`` si o consuma evidenta (scripts/konig_refresh.py).

  python tools/anaf_rescreen.py --cifs-dir <evidenta>/data/konig --state anaf_state [--budget 19000] [--limit 300]

Foloseste serviciul oficial ANAF (PlatitorTvaRest v9, 100 CUI / cerere, max 1 cerere / secunda) si aceleasi porti ca
scraper.quality.assess_anaf (stare activa, nu inactiv fiscal, forma juridica de societate, CAEN != 6420).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import anaf_batch  # noqa: E402
from scraper.quality import assess_anaf  # noqa: E402
from scraper.sources import SourceUnavailable, Throttle  # noqa: E402

STATE_FILE = "screened.jsonl.gz"
SUMMARY_FILE = "anaf_summary.json"
SAVE_EVERY = 400  # batches


def read_cifs(cifs_dir: Path) -> list[str]:
    out: dict[str, None] = {}
    for shard in sorted(Path(cifs_dir).glob("*/*.csv.gz")):
        if shard.name == "toate.csv.gz":
            continue
        with gzip.open(shard, "rt", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                c = (row.get("cif") or "").strip()
                if c.isdigit():
                    out[c.zfill(8)] = None
    return list(out)


def load_state(state: Path) -> dict[str, dict]:
    path = state / STATE_FILE
    rows: dict[str, dict] = {}
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    rows[r["cif"]] = r
    return rows


def save_state(state: Path, rows: dict[str, dict]) -> None:
    state.mkdir(parents=True, exist_ok=True)
    tmp = state / (STATE_FILE + ".tmp")
    with open(tmp, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, compresslevel=9) as z:
        for cif in sorted(rows):
            z.write((json.dumps(rows[cif], ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    os.replace(tmp, state / STATE_FILE)


def to_row(cif: str, rec: dict | None, today: str) -> dict:
    reasons = assess_anaf(rec)
    rec = rec or {}
    return {"cif": cif, "d": today, "ok": not reasons, "reasons": reasons, "name": rec.get("name", ""), "stare": rec.get("stare", ""),
            "forma": rec.get("forma_juridica", ""), "caen": rec.get("caen", ""), "address": rec.get("address", ""),
            "inactive": bool(rec.get("inactive"))}


def run(cifs: list[str], state: Path, *, since: str, budget: float, limit: int = 0, poster=None, throttle: Throttle | None = None,
        today: str | None = None, max_fails: int = 5, fail_pause: float = 30.0, sleep=time.sleep) -> dict:
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = load_state(state)
    universe = set(cifs)
    todo = [c for c in cifs if c not in rows or rows[c]["d"] < since]
    todo.sort(key=lambda c: (rows[c]["d"] if c in rows else "", c))  # never checked first, then the oldest
    if limit:
        todo = todo[:limit]
    throttle = throttle or Throttle(1.1)
    deadline = time.monotonic() + budget
    fails, batches, aborted = 0, 0, False
    i = 0
    while i < len(todo) and time.monotonic() < deadline:
        chunk = todo[i:i + anaf_batch.BATCH]
        throttle.wait()
        try:
            found, _missing = anaf_batch.fetch_batch(chunk, today, poster)
        except SourceUnavailable as exc:
            fails += 1
            print(f"ANAF unavailable ({fails}/{max_fails}): {exc}", file=sys.stderr, flush=True)
            if fails >= max_fails:
                aborted = True
                break
            sleep(fail_pause)
            continue
        fails = 0
        for c in chunk:
            rows[c] = to_row(c, found.get(c), today)
        i += len(chunk)
        batches += 1
        if batches % SAVE_EVERY == 0:
            save_state(state, rows)
            print(f"{i}/{len(todo)} checked", flush=True)
    save_state(state, rows)
    current = sum(1 for c in universe if c in rows and rows[c]["d"] >= since)
    summary = {"since": since, "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "total": len(universe),
               "current": current, "left": len(universe) - current, "checked_now": i, "aborted": aborted,
               "finished": current >= len(universe), "valid": sum(1 for r in rows.values() if r["ok"]),
               "invalid": sum(1 for r in rows.values() if not r["ok"])}
    (state / SUMMARY_FILE).write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cifs-dir", required=True, help="evidence repo folder data/konig (the firm list)")
    ap.add_argument("--state", required=True)
    ap.add_argument("--budget", type=float, default=19000, help="seconds of work in this slice")
    ap.add_argument("--since", default=datetime.now(timezone.utc).strftime("%Y-%m-01"), help="re-check everything last checked before this date")
    ap.add_argument("--limit", type=int, default=0, help="test: only the first N firms to check")
    args = ap.parse_args(argv)
    cifs = read_cifs(Path(args.cifs_dir))
    if not cifs:
        print("empty firm list", file=sys.stderr)
        return 1
    summary = run(cifs, Path(args.state), since=args.since, budget=args.budget, limit=args.limit)
    print(json.dumps(summary), flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"finished={'true' if summary['finished'] else 'false'}\naborted={'true' if summary['aborted'] else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
