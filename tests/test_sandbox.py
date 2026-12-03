"""CRAWLER_SANDBOX: a private copy may read peViitor but must never write to it."""
import pytest

from scraper import api, fetch, go_live


def test_sandbox_blocks_writes_to_peviitor(monkeypatch):
    monkeypatch.setenv("CRAWLER_SANDBOX", "true")
    for call in (lambda: api.upsert_jobs([{"cif": "1", "url": "https://x.ro/a"}]),
                 lambda: api.delete_job_by_url("https://x.ro/a"),
                 lambda: api.delete_jobs_by_cif("1"),
                 lambda: api.upsert_company({"id": "1"})):
        with pytest.raises(fetch.SandboxError):
            call()


def test_sandbox_allows_reads_and_other_hosts(monkeypatch):
    monkeypatch.setenv("CRAWLER_SANDBOX", "true")
    fetch._guard("GET", "https://api.peviitor.ro/v1/x")
    fetch._guard("POST", "https://example.com/hook")


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("CRAWLER_SANDBOX", raising=False)
    assert not fetch.sandbox()
    fetch._guard("POST", "https://api.peviitor.ro/v1/scraper/jobs/upload/")


def test_sandbox_forces_preview(monkeypatch, tmp_path):
    monkeypatch.setenv("CRAWLER_SANDBOX", "1")
    seen = {}
    monkeypatch.setattr(go_live, "run", lambda *a, **k: seen.update(k) or {})
    go_live.main(["--state", str(tmp_path), "--no-liveness"])
    assert seen["preview"] is True
