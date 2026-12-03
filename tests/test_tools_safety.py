import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import alert_issue  # noqa: E402
import quality_report  # noqa: E402


def test_alert_render_groups_by_type():
    alerts = [{"type": "suspect_spike", "cif": "1"}, {"type": "suspect_spike", "cif": "2"}, {"type": "cap_upserts", "cap": 500}]
    md = alert_issue.render(alerts)
    assert "**suspect_spike** x2" in md and "**cap_upserts** x1" in md
    assert "cif=1" in md


def test_alert_main_no_alerts_does_nothing(tmp_path, capsys):
    f = tmp_path / "alerts.json"
    f.write_text("[]", encoding="utf-8")
    assert alert_issue.main(["--alerts", str(f), "--repo", "o/r"]) == 0
    assert "no alerts" in capsys.readouterr().out
    assert alert_issue.main(["--alerts", str(tmp_path / "missing.json"), "--repo", "o/r"]) == 0


def test_alert_main_survives_broken_json(tmp_path):
    f = tmp_path / "alerts.json"
    f.write_text("{not json", encoding="utf-8")
    assert alert_issue.main(["--alerts", str(f), "--repo", "o/r"]) == 0


def test_quality_report_counts_window(tmp_path):
    now = datetime(2026, 12, 3, tzinfo=timezone.utc)
    old, new = (now - timedelta(days=30)).isoformat(), (now - timedelta(days=1)).isoformat()
    log = [
        {"at": new, "action": "upload", "jobs": 5, "cif": "1"},
        {"at": old, "action": "upload", "jobs": 99, "cif": "1"},
        {"at": new, "action": "purge", "why": "FOREIGN", "cif": "1", "url": "u"},
        {"at": new, "action": "firm-excluded", "cif": "2"},
        {"at": new, "action": "alert", "type": "suspect_zero"},
        {"at": new, "action": "summary"},
    ]
    (tmp_path / "publish_log.jsonl").write_text("\n".join(json.dumps(r) for r in log) + "\nnot json\n", encoding="utf-8")
    archive = [
        {"at": new, "reason": "REJECTED:FOREIGN", "cif": "1", "url": "u"},
        {"at": new, "reason": "DEAD_LINK", "cif": "1", "url": "v"},
        {"at": old, "reason": "ABSENT_FROM_ATS", "cif": "1", "url": "w"},
    ]
    (tmp_path / "deleted_jobs.jsonl").write_text("\n".join(json.dumps(r) for r in archive), encoding="utf-8")
    (tmp_path / "publish_state.json").write_text(json.dumps({"1": ["a", "b"], "2": []}), encoding="utf-8")
    rep = quality_report.build(tmp_path, None, 7, now=now)
    assert rep["jobs_sent"] == 5 and rep["jobs_purged"] == 1 and rep["firms_excluded"] == 1 and rep["runs"] == 1
    assert rep["jobs_closed"] == 1 and rep["closed_by_reason"] == {"DEAD_LINK": 1}
    assert rep["alerts"] == {"suspect_zero": 1}
    assert rep["published_now"] == 2 and rep["firms_now"] == 1
    assert "Raport calitate" in quality_report.to_markdown(rep)
