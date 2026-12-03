"""Deterministic firm sharding: ``--shard K/N`` makes N parallel runners (e.g. a GitHub Actions matrix) each take a
disjoint 1/N of the firms. A firm always lands in the same shard (CRC32 of its zero-padded CIF), so recipes, schedule
and page cache of one runner stay valid between runs. Not used by the scheduled workflow (one runner): it is the switch
to flip when a single 6-hour slice is no longer enough. Each runner must use its own state (``--out``, ``--schedule``),
or the results merged afterwards."""
from __future__ import annotations

import json
import zlib
from pathlib import Path


def parse_shard(text: str) -> tuple[int, int]:
    """'2/4' -> (2, 4); raises ValueError for anything else (K is 1-based)."""
    try:
        k, n = (int(x) for x in str(text).split("/"))
    except ValueError:
        raise ValueError(f"--shard must look like K/N, got {text!r}") from None
    if not (1 <= k <= n):
        raise ValueError(f"--shard K/N needs 1 <= K <= N, got {text!r}")
    return k, n


def shard_of(cif, n: int) -> int:
    """0-based shard index of a firm."""
    return zlib.crc32(str(cif).strip().zfill(8).encode()) % n


def in_shard(cif, k: int, n: int) -> bool:
    return n <= 1 or shard_of(cif, n) == k - 1


def filter_docs(src: str | Path, dst: str | Path, k: int, n: int) -> tuple[int, int]:
    """Copy the JSONL rows of firm ``src`` that belong to shard K/N into ``dst``; returns (kept, total)."""
    kept = total = 0
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(src, encoding="utf-8") as fin, open(dst, "w", encoding="utf-8", newline="\n") as fout:
        for line in fin:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            total += 1
            if in_shard(row.get("cif", ""), k, n):
                fout.write(line if line.endswith("\n") else line + "\n")
                kept += 1
    return kept, total
