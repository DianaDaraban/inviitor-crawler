import json

import pytest

from scraper import shard as S


def test_parse_shard():
    assert S.parse_shard("2/4") == (2, 4)
    for bad in ("0/4", "5/4", "x", "1/0", "1-4", ""):
        with pytest.raises(ValueError):
            S.parse_shard(bad)


def test_shards_are_disjoint_complete_and_stable():
    cifs = [str(10_000_000 + i * 7) for i in range(400)]
    n = 4
    parts = [[c for c in cifs if S.in_shard(c, k, n)] for k in range(1, n + 1)]
    assert sorted(sum(parts, [])) == sorted(cifs) and sum(len(p) for p in parts) == len(cifs)
    assert all(60 <= len(p) <= 140 for p in parts)  # roughly balanced
    assert S.in_shard("123", 1, 1)
    assert S.shard_of("123", 4) == S.shard_of("00000123", 4)  # zero-padding does not move a firm


def test_filter_docs(tmp_path):
    src, dst = tmp_path / "docs.jsonl", tmp_path / "sub" / "d.jsonl"
    rows = [{"cif": str(10_000_000 + i), "website": "https://x.ro"} for i in range(50)]
    src.write_text("\n".join(json.dumps(r) for r in rows) + "\n\nnot json\n", encoding="utf-8")
    kept = [S.filter_docs(src, tmp_path / f"{k}.jsonl", k, 3) for k in (1, 2, 3)]
    assert sum(k for k, _ in kept) == 50 and all(t == 50 for _, t in kept)
    assert S.filter_docs(src, dst, 1, 1) == (50, 50)
