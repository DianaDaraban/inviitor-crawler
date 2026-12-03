"""The hand-labelled gold set (tests/fixtures/gold_labels.csv, see tools/goldset.py) must keep its labels: nothing labelled
``bad`` is published, nothing labelled ``ok`` is rejected. It was labelled by one person (and the filters were then fixed
on its errors), so it protects against regressions; it does not prove the precision on unseen data."""
import csv
import json
from pathlib import Path

import pytest

from scraper import go_live, jobscore

ROWS = list(csv.DictReader(open(Path(__file__).parent / "fixtures" / "gold_labels.csv", encoding="utf-8-sig", newline="")))


def test_gold_set_is_present():
    assert len(ROWS) >= 100 and {"ok", "bad"} == {r["label"] for r in ROWS}


@pytest.mark.parametrize("row", ROWS, ids=lambda r: f"{r['label']}:{r['url'][-50:]}")
def test_gold_row(row):
    job, why = go_live.clean_job_why(json.loads(row["raw"]))
    if row["label"] == "ok":
        assert job is not None, f"real job rejected ({why}): {row['title']}"
    elif job is not None:
        assert jobscore.verdict(jobscore.score(job)[0]) != "publish", f"bad row published: {row['title']} {row['url']}"
