"""Manual exclusions: "scoate firma" / "scoate jobul".

``exclusions.json`` lives in the ledger (branch ``publish-state``)::

    {"firms": {"12345678": {"reason": "...", "by": "login", "at": "2026-12-03T10:00:00+00:00", "issue": 12}},
     "jobs":  {"https://firma.ro/job/1": {...}}}

An excluded firm: every job of it is deleted from peViitor and nothing more is sent for it. An excluded job: that URL is
deleted and never sent again. Deletions are archived (``deleted_jobs.jsonl``) so ``scraper.restore`` can undo them, and
the exclusion itself is lifted with the ``[reactiveaza-...]`` issue (see ``tools/apply_exclusion.py``).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import jobs as J

EMPTY = {"firms": {}, "jobs": {}}


def norm_cif(cif) -> str:
    digits = "".join(ch for ch in str(cif or "") if ch.isdigit())
    return digits.zfill(8) if digits else ""


def norm_url(url) -> str:
    return J.normalize_link(str(url or "").strip())


def load(path: str | Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"firms": {}, "jobs": {}}
    return {"firms": dict(data.get("firms") or {}), "jobs": dict(data.get("jobs") or {})} if isinstance(data, dict) else {"firms": {}, "jobs": {}}


def save(path: str | Path, data: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def apply(data: dict, op: str, kind: str, key: str, *, reason: str = "", by: str = "", issue: int | None = None, now: datetime | None = None) -> str:
    """``op`` exclude|include, ``kind`` firm|job. Mutates ``data`` and returns a one-line human result; raises ValueError on a bad key."""
    if op not in ("exclude", "include") or kind not in ("firm", "job"):
        raise ValueError(f"unknown operation {op!r}/{kind!r}")
    if kind == "firm":
        k = norm_cif(key)
        if len(k) != 8:
            raise ValueError(f"CIF invalid: {key!r}")
        bucket = data.setdefault("firms", {})
    else:
        k = norm_url(key)
        if not k.startswith("http"):
            raise ValueError(f"link invalid: {key!r}")
        bucket = data.setdefault("jobs", {})
    if op == "exclude":
        if k in bucket:
            return f"{kind} {k}: deja exclus"
        bucket[k] = {"reason": reason[:300], "by": by, "at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "issue": issue}
        return f"{kind} {k}: exclus"
    if bucket.pop(k, None) is None:
        return f"{kind} {k}: nu era exclus"
    return f"{kind} {k}: reactivat"


def is_excluded(data: dict, cif, url) -> str | None:
    """'firm' / 'job' when this job is excluded, else None."""
    if norm_cif(cif) in data.get("firms", {}):
        return "firm"
    if norm_url(url) in data.get("jobs", {}) or str(url) in data.get("jobs", {}):
        return "job"
    return None
