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


def test_guard_covers_requests_and_urllib_directly(monkeypatch):
    """The old publish.py uses urllib and some code calls requests.post: both are refused at the lowest level, not only through fetch."""
    import urllib.request

    import requests

    from scraper import sandbox

    monkeypatch.setenv("CRAWLER_SANDBOX", "true")
    with pytest.raises(sandbox.SandboxError):
        requests.post("https://api.peviitor.ro/v1/scraper/jobs/upload/", data="[]")
    with pytest.raises(sandbox.SandboxError):
        requests.delete("https://api.peviitor.ro/v1/cleanjobs/")
    with pytest.raises(sandbox.SandboxError):
        urllib.request.urlopen(urllib.request.Request("https://solr.peviitor.ro/solr/jobs/update", data=b"{}", method="POST"))
    with pytest.raises(sandbox.SandboxError):
        urllib.request.urlopen("https://api.peviitor.ro/x", data=b"a=1")
    with pytest.raises(sandbox.SandboxError):
        requests.Session().put("https://api.peviitor.ro/v1/firme/company/add/", data="{}")


def test_guard_does_not_get_in_the_way(monkeypatch, requests_mock):
    import requests

    monkeypatch.setenv("CRAWLER_SANDBOX", "true")
    requests_mock.get("https://api.peviitor.ro/v1/company/", json={"ok": 1})
    requests_mock.post("https://example.com/hook", json={"ok": 1})
    assert requests.get("https://api.peviitor.ro/v1/company/").json() == {"ok": 1}      # reads are allowed
    assert requests.post("https://example.com/hook", data="x").json() == {"ok": 1}      # other hosts are not touched
    requests_mock.post("https://notpeviitor.ro/x", json={"ok": 1})
    assert requests.post("https://notpeviitor.ro/x", data="x").status_code == 200       # look-alike host is not peviitor.ro
    monkeypatch.delenv("CRAWLER_SANDBOX")
    requests_mock.post("https://api.peviitor.ro/v1/scraper/jobs/upload/", json={"count": 0})
    assert requests.post("https://api.peviitor.ro/v1/scraper/jobs/upload/", data="[]").status_code == 200   # switch off: normal
