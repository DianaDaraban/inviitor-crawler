"""Workflow guard rails: they parse, they do not depend on the evidence repo, and the kill switches reach the publish step."""
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"
FILES = sorted(WF.glob("*.yml"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_workflow_parses_and_has_jobs(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(doc, dict) and doc.get("jobs"), path.name


def test_no_workflow_depends_on_the_evidence_repo():
    for p in FILES:
        text = p.read_text(encoding="utf-8")
        assert "white-gate" not in text and "evidenta" not in text.lower().replace("evidentei", ""), p.name


def test_publish_step_receives_every_kill_switch():
    doc = yaml.safe_load((WF / "crawler-run.yml").read_text(encoding="utf-8"))
    steps = [s for job in doc["jobs"].values() for s in job["steps"]]
    publish = [s for s in steps if "scraper.go_live" in str(s.get("run", ""))]
    assert len(publish) == 1
    env = publish[0].get("env") or {}
    for name in ("CRAWLER_PAUSE_PUBLISH", "CRAWLER_PAUSE_DELETE", "CRAWLER_PUBLISH", "CRAWLER_QUALITY_GATE", "CRAWLER_SANDBOX"):
        assert name in env, f"{name} is not passed to the publish step"


def test_publish_step_never_fails_the_slice_silently():
    doc = yaml.safe_load((WF / "crawler-run.yml").read_text(encoding="utf-8"))
    steps = [s for job in doc["jobs"].values() for s in job["steps"]]
    assert any("publish" in str(s.get("if", "")) and "failure" in str(s.get("if", "")) for s in steps), "a failed publish must turn the run red"


def test_a_canary_run_never_chains_the_next_slice():
    """The next slice is dispatched without the canary input: a canary run that chained would publish on every firm."""
    doc = yaml.safe_load((WF / "crawler-run.yml").read_text(encoding="utf-8"))
    steps = [s for j in doc["jobs"].values() for s in j["steps"] if s.get("name") == "Next slice"]
    assert steps and "inputs.canary == ''" in steps[0]["if"]