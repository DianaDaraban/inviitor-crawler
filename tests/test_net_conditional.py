import os
import time

from scraper import net as N


class Server:
    """Origin with an ETag: answers 304 when If-None-Match matches, counts bodies served."""

    def __init__(self, body=b"v1", etag='"e1"', last_modified=""):
        self.body, self.etag, self.lm, self.calls, self.seen = body, etag, last_modified, 0, []

    def __call__(self, req, timeout):
        self.calls += 1
        hdrs = {k.lower(): v for k, v in req.header_items()}
        self.seen.append(hdrs)
        if self.etag and hdrs.get("if-none-match") == self.etag:
            return 304, {"ETag": self.etag}, b""
        out = {"ETag": self.etag}
        if self.lm:
            out["Last-Modified"] = self.lm
        return 200, out, self.body


def _age(tmp_path, seconds=7200):
    old = time.time() - seconds
    for p in tmp_path.iterdir():
        os.utime(p, (old, old))


def test_stale_entry_is_revalidated_and_304_reuses_the_body(tmp_path):
    srv = Server()
    n = N.Net(opener=srv, cache_dir=tmp_path, cache_ttl=60, interval=0, respect_robots=False)
    assert n.get("https://a.ro/p") == "v1"
    _age(tmp_path)
    assert n.get("https://a.ro/p") == "v1"
    assert srv.seen[-1].get("if-none-match") == '"e1"'
    assert n.stats["not_modified"] == 1 and srv.calls == 2
    # the entry was refreshed: next call is a plain cache hit, no network
    assert n.get("https://a.ro/p") == "v1" and srv.calls == 2 and n.stats["cache_hits"] == 1


def test_changed_page_replaces_the_cache(tmp_path):
    srv = Server()
    n = N.Net(opener=srv, cache_dir=tmp_path, cache_ttl=60, interval=0, respect_robots=False)
    n.get("https://a.ro/p")
    _age(tmp_path)
    srv.body, srv.etag = b"v2", '"e2"'
    assert n.get("https://a.ro/p") == "v2" and n.stats["not_modified"] == 0
    _age(tmp_path)
    assert n.get("https://a.ro/p") == "v2" and n.stats["not_modified"] == 1


def test_if_modified_since_sent_when_only_last_modified(tmp_path):
    lm = "Wed, 21 Oct 2026 07:28:00 GMT"
    srv = Server(etag="", last_modified=lm)
    n = N.Net(opener=srv, cache_dir=tmp_path, cache_ttl=60, interval=0, respect_robots=False)
    n.get("https://a.ro/p")
    _age(tmp_path)
    n.get("https://a.ro/p")
    assert srv.seen[-1].get("if-modified-since") == lm


def test_no_validators_means_plain_refetch(tmp_path):
    srv = Server(etag="")
    n = N.Net(opener=srv, cache_dir=tmp_path, cache_ttl=60, interval=0, respect_robots=False)
    n.get("https://a.ro/p")
    _age(tmp_path)
    n.get("https://a.ro/p")
    assert "if-none-match" not in srv.seen[-1] and n.stats["not_modified"] == 0 and srv.calls == 2
