import csv
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import site_data  # noqa: E402


def _shard(folder, category, county, rows):
    d = folder / category
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / f"{county}.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["categorie", "cif", "firma", "angajati", "cifra_afaceri", "caen", "forma_juridica", "stare_anaf", "judet", "site"])
        for r in rows:
            w.writerow(r)


def test_build_makes_jobs_and_firms_with_county(tmp_path):
    st = tmp_path / "st"
    (st / "out").mkdir(parents=True)
    job = {"url": "https://acme.ro/j/1", "title": "Sofer", "company": "acme srl", "cif": "1234567", "location": ["Sibiu"],
           "date": "2026-11-19T10:00:00Z", "status": "scraped"}
    (st / "out" / "jobs.jsonl").write_text(json.dumps(job) + "\n", encoding="utf-8")
    sites = [{"id": "01234567", "company": "ACME SRL", "employees": 50, "website": ["https://acme.ro"]},
             {"id": "07654321", "company": "BETA SRL", "employees": 500, "website": ["https://beta.ro"]},
             {"id": "00000009", "company": "INVALID SRL", "employees": 9, "website": ["https://inv.ro"]}]
    (st / "docs_site.jsonl").write_text("\n".join(json.dumps(s) for s in sites) + "\n", encoding="utf-8")
    kd = tmp_path / "konig"
    kd.mkdir()
    (kd / "summary.json").write_text(json.dumps({"total": 519072}), encoding="utf-8")
    _shard(kd, "SCRAPUITA_CU_JOBURI", "sibiu", [["x", "01234567", "ACME SRL", "50", "1000", "4939", "SRL", "ok", "Sibiu", "https://acme.ro"]])
    _shard(kd, "SCRAPUITA_FARA_JOBURI", "cluj", [["x", "07654321", "BETA SRL", "500", "5000", "6201", "SRL", "ok", "Cluj", "https://beta.ro"]])
    _shard(kd, "INVALIDA", "cluj", [["x", "00000009", "INVALID SRL", "9", "", "", "SRL", "radiat", "Cluj", ""]])
    out = tmp_path / "out"
    meta = site_data.build(st, kd, out)
    assert meta["firms_checked"] == 519072 and meta["firms_with_site"] == 2 and meta["firms_with_jobs"] == 1 and meta["jobs"] == 1
    firms = json.loads((out / "firms.json").read_text(encoding="utf-8"))["rows"]
    assert [f[1] for f in firms] == ["BETA SRL", "ACME SRL"]            # biggest first, invalid left out
    assert firms[1][2] == "Sibiu" and firms[1][6] == 1
    jobs = json.loads((out / "jobs.json").read_text(encoding="utf-8"))["rows"]
    assert jobs[0][1] == "ACME SRL" and jobs[0][7] == "Sibiu" and jobs[0][6] == "2026-11-19"


def test_effective_state_uses_prev_while_cycle_unfinished(tmp_path):
    from tools import site_data
    (tmp_path / "prev" / "out").mkdir(parents=True)
    (tmp_path / "prev" / "docs_site.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "prev" / "out" / "jobs.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "run_summary.json").write_text('{"finished": false}', encoding="utf-8")
    assert site_data.effective_state(tmp_path) == tmp_path / "prev"
    (tmp_path / "run_summary.json").write_text('{"finished": true}', encoding="utf-8")
    assert site_data.effective_state(tmp_path) == tmp_path
