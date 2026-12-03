import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import eval_gold  # noqa: E402
import goldset  # noqa: E402


def row(i, title, url=None, company="ACME SRL"):
    return {"url": url or f"https://acme.ro/cariere/{title.lower().replace(' ', '-')}-{i}", "title": title, "company": company,
            "cif": "12345678", "location": ["Iasi"], "date": "2026-11-19T00:00:00Z", "status": "scraped"}


def test_sample_is_stratified_and_reproducible(tmp_path):
    rows = [row(i, f"Operator CNC {i}") for i in range(40)] + [row(i, "Formular aplicare online", url=f"https://acme.ro/cariere/f{i}") for i in range(30)]
    a, sizes = goldset.sample(rows, 10, seed=1)
    b, _ = goldset.sample(rows, 10, seed=1)
    assert [r["url"] for r in a] == [r["url"] for r in b]
    by = {}
    for r in a:
        by[r["stratum"]] = by.get(r["stratum"], 0) + 1
    assert max(by.values()) <= 10 and len(by) >= 2
    assert sum(sizes.values()) == len(rows)


def test_cli_writes_csv_and_population(tmp_path):
    jobs = tmp_path / "jobs.jsonl"
    jobs.write_text("\n".join(json.dumps(row(i, f"Contabil nivel {i}")) for i in range(12)), encoding="utf-8")
    out = tmp_path / "gold.csv"
    assert goldset.main(["--jobs", str(jobs), "--out", str(out), "--per-stratum", "5"]) == 0
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert rows and set(rows[0]) == set(goldset.FIELDS) and all(r["label"] == "" for r in rows)
    assert json.loads(Path(str(out) + ".population.json").read_text())


def _labelled(tmp_path, items):
    out = tmp_path / "g.csv"
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=goldset.FIELDS)
        w.writeheader()
        for raw, label in items:
            s, verdict, sc = goldset.stratum_of(raw)
            w.writerow({"stratum": s, "label": label, "why": "", "company": raw["company"], "title": raw["title"], "url": raw["url"],
                        "score": sc or "", "pipeline": verdict, "raw": json.dumps(raw)})
    return out


def test_evaluate_precision_and_recall(tmp_path):
    good = [(row(i, f"Operator CNC {i}"), "ok") for i in range(6)]
    junk_through = [(row(10, "Despre noi companie", url="https://acme.ro/cariere/despre-noi-companie"), "bad")]   # not caught by a hard rule
    junk_caught = [(row(20, "Formular aplicare online", url="https://acme.ro/cariere/formular"), "bad")]
    path = _labelled(tmp_path, good + junk_through + junk_caught)
    rows = eval_gold.load(str(path))
    assert len(rows) == 8
    r = eval_gold.evaluate(rows, 0.0)
    assert r["fn"] == 0 and r["recall"] == 1.0 and 0 < r["precision"] <= 1.0
    strict = eval_gold.evaluate(rows, 1.01)                    # no score reaches such a bar: nothing is published
    assert strict["tp"] == 0 and strict["fn"] == 6 and strict["recall"] == 0.0 and strict["precision"] == 1.0
    assert eval_gold.pick(eval_gold.sweep(rows), 0.5) is not None


def test_unlabelled_rows_are_ignored_and_empty_gold_is_reported(tmp_path, capsys):
    path = _labelled(tmp_path, [(row(1, "Operator CNC"), "")])
    assert eval_gold.load(str(path)) == []
    assert eval_gold.main([str(path)]) == 1
