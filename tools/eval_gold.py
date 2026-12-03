"""Precision / recall of the pipeline against a hand-labelled gold set (made with tools/goldset.py).

    python tools/eval_gold.py gold.csv [--target-precision 0.98]

"Published" means: accepted by the hard filters and, for each publish threshold, a confidence score at or above it. A row counts
as a true positive when it is published and labelled ``ok``. The sweep shows, for every candidate PUBLISH_AT, the precision
(how many published jobs are real: the number QA feels) and the recall (how many real jobs still get through), and picks the
lowest threshold that reaches the target precision. The strata are sampled evenly, so each stratum is re-weighted by its true
size when ``--population`` (the stratum sizes written by goldset.py as a JSON object) is given; without it the figures are
those of the sample and are only indicative.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper import go_live, jobscore  # noqa: E402


def load(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as fh:  # Excel saves a BOM
        for r in csv.DictReader(fh):
            lab = (r.get("label") or "").strip().lower()
            if lab in ("ok", "bad"):
                rows.append({**r, "label": lab})
    return rows


def evaluate(rows: list[dict], publish_at: float, weights: dict[str, float] | None = None) -> dict:
    tp = fp = fn = tn = 0.0
    for r in rows:
        w = (weights or {}).get(r["stratum"], 1.0)
        raw = json.loads(r["raw"])
        job, _ = go_live.clean_job_why(raw)
        published = job is not None and jobscore.score(job)[0] >= publish_at
        real = r["label"] == "ok"
        if published and real:
            tp += w
        elif published:
            fp += w
        elif real:
            fn += w
        else:
            tn += w
    return {"publish_at": publish_at, "precision": tp / (tp + fp) if tp + fp else 1.0, "recall": tp / (tp + fn) if tp + fn else 1.0,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def sweep(rows: list[dict], weights=None, steps=(0.0, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95)) -> list[dict]:
    return [evaluate(rows, t, weights) for t in steps]


def pick(results: list[dict], target: float) -> dict | None:
    ok = [r for r in results if r["precision"] >= target]
    return min(ok, key=lambda r: r["publish_at"]) if ok else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gold")
    ap.add_argument("--target-precision", type=float, default=0.98)
    ap.add_argument("--population", default=None, help="JSON file {stratum: size in the crawl}, to weight the sample")
    args = ap.parse_args(argv)
    rows = load(args.gold)
    if not rows:
        print("no labelled rows: fill the `label` column with ok / bad first")
        return 1
    weights = None
    if args.population:
        pop = json.loads(Path(args.population).read_text(encoding="utf-8"))
        n = {}
        for r in rows:
            n[r["stratum"]] = n.get(r["stratum"], 0) + 1
        weights = {s: pop.get(s, n[s]) / n[s] for s in n}
    res = sweep(rows, weights)
    print(f"{len(rows)} labelled rows, {sum(1 for r in rows if r['label'] == 'ok')} ok")
    print("publish_at  precision  recall")
    for r in res:
        print(f"   {r['publish_at']:.2f}      {r['precision']:.3f}     {r['recall']:.3f}")
    best = pick(res, args.target_precision)
    print(f"\nlowest PUBLISH_AT with precision >= {args.target_precision}: " + (f"{best['publish_at']:.2f} (recall {best['recall']:.3f})" if best else "none: fix the filters before raising the bar"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
