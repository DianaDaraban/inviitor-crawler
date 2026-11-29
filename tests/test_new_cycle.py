import json

from scraper import actions_run as ar


def _state(tmp_path, finished):
    st = tmp_path / "state"
    (st / "out").mkdir(parents=True)
    (st / "docs.jsonl").write_text('{"id": "1"}\n', encoding="utf-8")
    (st / "docs_site.jsonl").write_text('{"id": "1"}\n', encoding="utf-8")
    (st / "out" / "jobs.jsonl").write_text('{"u": 1}\n', encoding="utf-8")
    (st / "firms_active.jsonl.gz").write_bytes(b"x")
    (st / "run_summary.json").write_text(json.dumps({"finished": finished}), encoding="utf-8")
    (st / "run_log.json").write_text(json.dumps({"runs": 22}), encoding="utf-8")
    return st


def test_new_cycle_moves_results_and_resets_counter(tmp_path):
    st = _state(tmp_path, True)
    assert ar.new_cycle(st) == {"started": True, "cycle": 2}
    assert not (st / "docs.jsonl").exists() and not (st / "out").exists()
    assert (st / "prev" / "docs.jsonl").exists() and (st / "prev" / "out" / "jobs.jsonl").exists()
    assert (st / "firms_active.jsonl.gz").exists()
    log = json.loads((st / "run_log.json").read_text(encoding="utf-8"))
    assert log["runs"] == 0 and log["cycle"] == 2


def test_new_cycle_only_keeps_the_last_previous_pass(tmp_path):
    st = _state(tmp_path, True)
    ar.new_cycle(st)
    (st / "docs.jsonl").write_text('{"id": "2"}\n', encoding="utf-8")
    (st / "run_summary.json").write_text(json.dumps({"finished": True}), encoding="utf-8")
    assert ar.new_cycle(st)["cycle"] == 3
    assert (st / "prev" / "docs.jsonl").read_text(encoding="utf-8") == '{"id": "2"}\n'


def test_new_cycle_does_nothing_while_a_pass_is_running(tmp_path):
    st = _state(tmp_path, False)
    assert ar.new_cycle(st)["started"] is False
    assert (st / "docs.jsonl").exists() and not (st / "prev").exists()
