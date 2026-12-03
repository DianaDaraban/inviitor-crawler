"""Manual exclusions: "scoate firma" / "scoate jobul" (scraper/exclusions.py, tools/apply_exclusion.py, go_live, site_data)."""
import json

import pytest

from scraper import exclusions as X
from scraper import go_live as G
from tests.test_safety import CIF, EMPTY, go, ledger, raw, write
from tools import apply_exclusion as A
from tools import site_data


def test_apply_exclude_and_include_roundtrip():
    d = {"firms": {}, "jobs": {}}
    assert "exclus" in X.apply(d, "exclude", "firm", "1234567", reason="nu e firma de joburi", by="mihai", issue=7)
    assert "01234567" in d["firms"] and d["firms"]["01234567"]["by"] == "mihai"
    assert "deja exclus" in X.apply(d, "exclude", "firm", "01234567")
    assert "reactivat" in X.apply(d, "include", "firm", "01234567")
    assert "nu era exclus" in X.apply(d, "include", "firm", "01234567")
    X.apply(d, "exclude", "job", "http://Firma.ro/j/1/?utm_source=x#a")
    assert "https://firma.ro/j/1" in d["jobs"]
    assert X.is_excluded(d, "5", "https://firma.ro/j/1") == "job"


@pytest.mark.parametrize("kind,key", [("firm", "abc"), ("firm", "123456789012"), ("job", "ftp://x"), ("job", "not a url")])
def test_apply_rejects_bad_keys(kind, key):
    with pytest.raises(ValueError):
        X.apply({"firms": {}, "jobs": {}}, "exclude", kind, key)


def test_parse_title_and_reason():
    assert A.parse_title("[scoate-firma] 1234567") == ("exclude", "firm", "1234567")
    assert A.parse_title("[Reactiveaza-job] https://x.ro/j") == ("include", "job", "https://x.ro/j")
    assert A.parse_title("Buna ziua") is None and A.parse_title("[scoate-firma]") is None
    assert A.parse_reason("Firma: X\nMotiv: nu e angajator\n") == "nu e angajator"
    assert A.parse_reason("fara motiv") == ""


def test_only_trusted_authors_are_obeyed(tmp_path):
    code, msg = A.handle(tmp_path, "[scoate-firma] 1234567", "", "random", "NONE", 3)
    assert code == 3 and "Nu s-a schimbat nimic" in msg and not (tmp_path / "exclusions.json").exists()
    code, msg = A.handle(tmp_path, "[scoate-firma] 1234567", "Motiv: spam", "mihai", "OWNER", 4)
    assert code == 0 and X.load(tmp_path / "exclusions.json")["firms"]["01234567"]["reason"] == "spam"
    code, _ = A.handle(tmp_path, "[scoate-firma] xyz", "", "mihai", "COLLABORATOR", 5)
    assert code == 3
    code, _ = A.handle(tmp_path, "salut", "", "mihai", "OWNER", 6)
    assert code == 4
    code, msg = A.handle(tmp_path, "[reactiveaza-firma] 1234567", "", "mihai", "MEMBER", 7)
    assert code == 0 and X.load(tmp_path / "exclusions.json")["firms"] == {}


def test_excluded_job_is_deleted_and_never_sent_again(tmp_path):
    st = write(tmp_path, [raw(1), raw(2)])
    ledger(st, {CIF: ["https://x.ro/j/1", "https://x.ro/j/2"]})
    X.save(st / "exclusions.json", {"firms": {}, "jobs": {"https://x.ro/j/2": {"reason": "x"}}})
    deleted = []
    r, sent = go(st, delete=deleted.append)
    assert deleted == ["https://x.ro/j/2"] and r["jobs_excluded"] == 1
    assert all(j["url"] != "https://x.ro/j/2" for j in sent)
    assert json.loads((st / "publish_state.json").read_text())[CIF] == ["https://x.ro/j/1"]
    assert "MANUAL_EXCLUDED_JOB" in (st / "deleted_jobs.jsonl").read_text(encoding="utf-8")  # archived: restorable


def test_excluded_firm_loses_every_job_and_sends_nothing(tmp_path):
    st = write(tmp_path, [raw(1), raw(2), raw(3, cif="777", url="https://y.ro/j/1")])
    ledger(st, {CIF: ["https://x.ro/j/1", "https://x.ro/j/2"]})
    X.save(st / "exclusions.json", {"firms": {CIF: {"reason": "x"}}, "jobs": {}})
    deleted = []
    r, sent = go(st, delete=deleted.append)
    assert sorted(deleted) == ["https://x.ro/j/1", "https://x.ro/j/2"]
    assert [j["url"] for j in sent] == ["https://y.ro/j/1"]
    assert json.loads((st / "publish_state.json").read_text())[CIF] == []


def test_exclusion_respects_pause_delete_and_preview(tmp_path):
    st = write(tmp_path, [raw(1)])
    ledger(st, {CIF: ["https://x.ro/j/1"]})
    X.save(st / "exclusions.json", {"firms": {CIF: {}}, "jobs": {}})
    deleted = []
    r, _ = go(st, env={"CRAWLER_PAUSE_DELETE": "1"}, delete=deleted.append)
    assert deleted == [] and "jobs_excluded" not in r
    r, _ = go(st, preview=True, delete=deleted.append)
    assert deleted == [] and r["jobs_excluded"] == 1


def test_site_data_hides_excluded(tmp_path):
    state, firms_dir, out = tmp_path / "s", tmp_path / "f", tmp_path / "o"
    (state / "out").mkdir(parents=True)
    firms_dir.mkdir()
    rows = [raw(1), raw(2, cif="777", url="https://y.ro/j/1", title="Sofer categoria C")]
    (state / "out" / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (state / "docs_site.jsonl").write_text("\n".join(json.dumps({"id": c, "company": "F" + c, "website": ["https://x.ro"]}) for c in ("1234567", "777")), encoding="utf-8")
    ex = tmp_path / "exclusions.json"
    X.save(ex, {"firms": {CIF: {}}, "jobs": {}})
    site_data.build(state, firms_dir, out, ex)
    assert {r[2] for r in json.loads((out / "jobs.json").read_text(encoding="utf-8"))["rows"]} == {"00000777"}
    assert [r[0] for r in json.loads((out / "firms.json").read_text(encoding="utf-8"))["rows"]] == ["00000777"]
