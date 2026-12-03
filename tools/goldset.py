"""Draw a stratified sample of crawled jobs for hand labelling (the gold set).

    python tools/goldset.py --jobs state_repo/out/jobs.jsonl --out gold.csv [--per-stratum 25] [--seed 1]

Strata: a score band (reject / quarantine / publish), the rejection code of the hard filters, and "ATS host" vs "page". Every
stratum gets the same number of rows, so the rare and risky cases (quarantine, rejections) are well represented, which a plain
random sample would not do. Open the CSV, fill the ``label`` column with ``ok`` (a real, current job in Romania) or ``bad``
(anything else), optionally ``why`` in a few words, then run ``python tools/eval_gold.py gold.csv``.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper import go_live, jobscore  # noqa: E402

FIELDS = ["stratum", "label", "why", "company", "title", "url", "score", "pipeline", "raw"]


def stratum_of(raw: dict) -> tuple[str, str, float | None]:
    """(stratum, pipeline verdict, score) for one raw row."""
    job, why = go_live.clean_job_why(raw)
    if job is None:
        return f"rejected:{why}", "reject", None
    sc, _ = jobscore.score(job)
    kind = "ats" if jobscore.host_is_ats(job["url"]) else "page"
    return f"{jobscore.verdict(sc)}:{kind}", jobscore.verdict(sc), sc


def sample(rows: list[dict], per_stratum: int, seed: int) -> tuple[list[dict], dict[str, int]]:
    groups: dict[str, list[tuple[dict, str, float | None]]] = defaultdict(list)
    for raw in rows:
        s, verdict, sc = stratum_of(raw)
        groups[s].append((raw, verdict, sc))
    rng = random.Random(seed)
    out = []
    for s in sorted(groups):
        items = groups[s]
        for raw, verdict, sc in rng.sample(items, min(per_stratum, len(items))):
            out.append({"stratum": s, "label": "", "why": "", "company": raw.get("company", ""), "title": raw.get("title", ""),
                        "url": raw.get("url", ""), "score": "" if sc is None else sc, "pipeline": verdict,
                        "raw": json.dumps(raw, ensure_ascii=False)})
    return out, {s: len(v) for s, v in groups.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-stratum", type=int, default=25)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)
    rows = []
    for line in Path(args.jobs).read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("url"):
            rows.append(r)
    picked, sizes = sample(rows, args.per_stratum, args.seed)
    Path(args.out + ".population.json").write_text(json.dumps(sizes, indent=1), encoding="utf-8")
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(picked)
    strata = defaultdict(int)
    for p in picked:
        strata[p["stratum"]] += 1
    print(f"{len(picked)} rows to label -> {args.out} (stratum sizes: {args.out}.population.json, for eval_gold.py --population)")
    for s, n in sorted(strata.items()):
        print(f"  {s}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
