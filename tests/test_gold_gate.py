"""Regression gate: the filters must not get worse on the hand-labelled gold set (tests/fixtures/gold_labels.csv).

A change to cleaning.py / jobscore.py / go_live.py that lets a labelled-bad row through (precision) or drops labelled-good rows
(recall) fails here, before it reaches a publish. Attribution (a firm that shows another firm's board) is a firm-level rule and is
covered by tests/test_tenant.py, not by this per-row set.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import eval_gold  # noqa: E402

GOLD = ROOT / "tests" / "fixtures" / "gold_labels.csv"
PUBLISH_AT = 0.75  # jobscore.PUBLISH_AT, the production threshold


def test_gold_set_is_big_enough_and_has_both_labels():
    rows = eval_gold.load(str(GOLD))
    assert len(rows) >= 100
    assert {r["label"] for r in rows} == {"ok", "bad"}


def test_precision_at_the_publish_threshold():
    res = eval_gold.evaluate(eval_gold.load(str(GOLD)), PUBLISH_AT)
    assert res["precision"] >= 0.98, res
    assert res["fp"] <= 1, res


def test_recall_at_the_publish_threshold():
    res = eval_gold.evaluate(eval_gold.load(str(GOLD)), PUBLISH_AT)
    assert res["recall"] >= 0.88, res  # measured 0.927 when the gate was added; a drop means real jobs are being lost


def test_no_labelled_bad_row_is_published_at_any_threshold_from_the_production_one_up():
    rows = eval_gold.load(str(GOLD))
    for t in (0.75, 0.85, 0.95):
        assert eval_gold.evaluate(rows, t)["fp"] == 0, t
