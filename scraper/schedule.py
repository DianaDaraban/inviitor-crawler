"""Adaptive re-crawl: firms that never have jobs are visited less and less often.

Measured on a real pass (phase 0 report): 97% of the firms with a website had no job at all and used 88% of the time.
A firm with jobs is always due. A firm that came back empty several times in a row waits 3, 7, 14 and finally 14/28 days
(28 only when it never had a job). One real find, or any error / truncation / budget flag, puts the firm back to "due":
a visit that could not tell is never counted as "empty".

``schedule.json`` lives in the state root (it survives the new-cycle move of ``out/``).
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

# empty visits in a row -> days to wait before the next visit
WAIT_DAYS = {0: 0, 1: 0, 2: 3, 3: 7, 4: 14}
MAX_WAIT_EVER_JOBS = 14
MAX_WAIT_NEVER_JOBS = 28
# a visit with one of these says nothing about whether the firm hires: it never counts as "empty"
UNSURE_FLAGS = {"truncated", "engine_error", "suspect_zero", "checks_capped", "hard_timeout", "recipe_drift"}


def wait_days(streak: int, ever_jobs: bool) -> int:
    if streak in WAIT_DAYS:
        return WAIT_DAYS[streak]
    return MAX_WAIT_EVER_JOBS if ever_jobs else MAX_WAIT_NEVER_JOBS


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def clean_empty(row: dict) -> bool:
    """True when the visit really looked and found nothing: no jobs, no errors, no unsure flag, a website was read."""
    if row.get("jobs") or row.get("anofm"):
        return False
    if not row.get("site") or row.get("method") not in ("none", None):
        return False
    if set(row.get("flags") or []) & UNSURE_FLAGS:
        return False
    return not any(step.get("state") in ("error", "rejected") for step in row.get("layers") or [])


class Schedule:
    """cif -> {visits, empty_streak, ever_jobs, last, next_due}; thread-safe, saved atomically."""

    def __init__(self, path: str | Path | None, now=lambda: datetime.now(timezone.utc)):
        self.path = Path(path) if path else None
        self.now = now
        self.data: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._dirty = 0
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = loaded
            except (OSError, ValueError):
                self.data = {}

    def due(self, cif: str) -> bool:
        entry = self.data.get(cif)
        if not entry or not entry.get("next_due"):
            return True
        try:
            return self.now() >= datetime.fromisoformat(entry["next_due"])
        except ValueError:
            return True

    def record(self, cif: str, row: dict) -> None:
        """Update the firm after a real visit (never for a skipped one)."""
        with self._lock:
            e = self.data.setdefault(cif, {"visits": 0, "empty_streak": 0, "ever_jobs": False})
            e["visits"] = int(e.get("visits", 0)) + 1
            e["last"] = _iso(self.now())
            if row.get("jobs"):
                e["ever_jobs"], e["empty_streak"] = True, 0
            elif clean_empty(row):
                e["empty_streak"] = int(e.get("empty_streak", 0)) + 1
            else:
                e["empty_streak"] = 0 if int(e.get("empty_streak", 0)) < 2 else e["empty_streak"]  # an unsure visit keeps a long streak
            days = wait_days(int(e["empty_streak"]), bool(e.get("ever_jobs")))
            e["next_due"] = _iso(self.now() + timedelta(days=days)) if days else None
            self._dirty += 1

    def save(self, force: bool = True) -> None:
        if not self.path or not (force or self._dirty >= 200):
            return
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
            self._dirty = 0

    def stats(self) -> dict:
        n = len(self.data)
        cold = sum(1 for c in self.data if not self.due(c))
        return {"known": n, "waiting": cold, "with_jobs": sum(1 for e in self.data.values() if e.get("ever_jobs"))}
