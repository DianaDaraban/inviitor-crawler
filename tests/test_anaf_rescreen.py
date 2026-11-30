import json
from pathlib import Path

from scraper.sources import Throttle
from tools import anaf_rescreen as ar


def _entry(cui, stare="INREGISTRAT din data 03.05.2004"):
    return {"date_generale": {"cui": cui, "denumire": f"FIRMA {cui} SRL", "stare_inregistrare": stare,
                              "forma_juridica": "SOCIETATE COMERCIALĂ CU RĂSPUNDERE LIMITATĂ", "cod_CAEN": "4711",
                              "adresa": "JUD. CLUJ, MUN. CLUJ-NAPOCA"},
            "stare_inactiv": {"statusInactivi": False}}


def _poster(payload):
    cuis = [p["cui"] for p in payload]
    return {"found": [_entry(c, "RADIERE din data 01.01.2020" if c == 3 else "INREGISTRAT din data 03.05.2004") for c in cuis if c != 99],
            "notFound": [c for c in cuis if c == 99]}


def _throttle():
    return Throttle(0, sleep=lambda s: None)


def test_run_is_resumable_and_flags_invalid(tmp_path: Path):
    cifs = ["00000001", "00000002", "00000003", "00000099"]
    s1 = ar.run(cifs, tmp_path, since="2026-11-01", budget=60, limit=2, poster=_poster, throttle=_throttle(), today="2026-11-30")
    assert s1["checked_now"] == 2 and not s1["finished"]
    s2 = ar.run(cifs, tmp_path, since="2026-11-01", budget=60, poster=_poster, throttle=_throttle(), today="2026-11-30")
    assert s2["checked_now"] == 2 and s2["finished"] and s2["left"] == 0
    rows = ar.load_state(tmp_path)
    assert rows["00000001"]["ok"] is True and rows["00000001"]["name"] == "FIRMA 1 SRL"
    assert rows["00000003"]["ok"] is False  # radiata
    assert rows["00000099"]["ok"] is False  # necunoscuta de ANAF
    assert json.loads((tmp_path / ar.SUMMARY_FILE).read_text(encoding="utf-8"))["finished"] is True


def test_new_month_rechecks_everything(tmp_path: Path):
    cifs = ["00000001", "00000002"]
    ar.run(cifs, tmp_path, since="2026-10-01", budget=60, poster=_poster, throttle=_throttle(), today="2026-10-05")
    s = ar.run(cifs, tmp_path, since="2026-11-01", budget=60, poster=_poster, throttle=_throttle(), today="2026-11-02")
    assert s["checked_now"] == 2 and s["finished"]


def test_unavailable_aborts_after_repeated_failures(tmp_path: Path):
    from scraper.sources import SourceUnavailable

    def bad(payload):
        raise SourceUnavailable("429")

    s = ar.run(["00000001"], tmp_path, since="2026-11-01", budget=60, poster=bad, throttle=_throttle(), today="2026-11-30",
               max_fails=2, fail_pause=0, sleep=lambda x: None)
    assert s["aborted"] and not s["finished"]
