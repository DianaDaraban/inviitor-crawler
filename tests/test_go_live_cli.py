"""The command line of go_live is what the workflow runs: exercise main() itself, not only run()."""
import json

from scraper import go_live as G


def _state(tmp_path):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    row = {"url": "https://x.ro/cariere/operator-cnc", "title": "Operator CNC", "company": "acme srl", "cif": "1234567",
           "location": ["Iasi"], "date": "2026-11-19T00:00:00Z", "status": "scraped"}
    (st / "out" / "jobs.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    return st


def test_main_runs_with_default_flags_and_with_the_gate_env(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(G, "run", lambda state, **kw: seen.update(kw) or {"jobs_sent": 0})
    monkeypatch.delenv("CRAWLER_QUALITY_GATE", raising=False)
    assert G.main(["--state", str(_state(tmp_path)), "--ledger", str(tmp_path / "l")]) == 0
    assert seen["gate"] == "reject"
    monkeypatch.setenv("CRAWLER_QUALITY_GATE", "strict")
    G.main(["--state", str(_state(tmp_path / "b")), "--ledger", str(tmp_path / "l")])
    assert seen["gate"] == "strict"
    monkeypatch.setenv("CRAWLER_QUALITY_GATE", "")               # a repo variable that is not set arrives as an empty string
    G.main(["--state", str(_state(tmp_path / "c")), "--ledger", str(tmp_path / "l")])
    assert seen["gate"] == "reject"
    G.main(["--state", str(_state(tmp_path / "d")), "--ledger", str(tmp_path / "l"), "--quality-gate", "strict", "--canary", "20"])
    assert seen["gate"] == "strict" and seen["canary"] == 20
