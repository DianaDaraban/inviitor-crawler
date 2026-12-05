"""Polite, resilient HTTP for inviitor-crawler (the safety net under every layer).

* one request at a time PER HOST, at least ``interval`` seconds apart (hosts run in parallel),
* retry with full-jitter exponential backoff on timeouts / connection errors / 429 / 5xx (``Retry-After`` honoured),
* circuit breaker per host: after ``breaker_threshold`` consecutive transient failures the host is skipped for the
  rest of the run (``CircuitOpen``) instead of burning time on timeouts,
* robots.txt respected for page fetches (``Blocked``); a missing/unreadable robots.txt means allowed,
* body size cap, optional on-disk cache (reruns and resumes do not refetch).

The transport is injectable (``opener``), so everything here is tested offline.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

USER_AGENT = "inviitor-crawler/0.1 (volunteer project; github.com/thetatu13)"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_READ = 64_000_000

# Brewtality's expiry phrases + Romanian ones
EXPIRED_MARKERS = (
    "sorry, this position is no longer available", "position is no longer available", "job is no longer available",
    "this vacancy is no longer available", "no longer accepting applications", "this position has been filled",
    "job expired", "the page you are looking for doesn't exist",
    "anuntul a expirat", "anunțul a expirat", "postul a fost ocupat", "nu mai este disponibil", "pagina nu a fost gasita",
    "pagina nu a fost găsită", "pozitia a fost ocupata", "poziția a fost ocupată",
)


def _fold(text: str) -> str:
    """Lower-case + strip diacritics (ț/ţ/t, ă/a ...), so markers match with or without them."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


_FOLDED_MARKERS = tuple(dict.fromkeys(_fold(m) for m in EXPIRED_MARKERS))
_INVISIBLE = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>|<!--.*?-->", re.I | re.S)


def page_says_expired(raw: bytes) -> bool:
    """True when the VISIBLE text of the whole page carries an expiry phrase (not just its first 20 kB:
    a long <head>/menu pushed 'position filled' banners out of view). Script/style blocks are ignored so a
    translation bundle containing the phrase does not kill a live job."""
    html = _INVISIBLE.sub(" ", raw.decode("utf-8", "replace"))
    text = _fold(re.sub(r"<[^>]+>", " ", html))
    text = re.sub(r"\s+", " ", text)
    return any(m in text for m in _FOLDED_MARKERS)


class NetError(Exception):
    """Base for every network-layer failure."""


class HTTPFail(NetError):
    """HTTP status >= 400 (carries `.status`)."""
    def __init__(self, status: int, url: str):
        super().__init__(f"HTTP {status} {url}")
        self.status = status


class Blocked(NetError):
    """robots.txt disallows this URL."""


class CircuitOpen(NetError):
    """Host skipped: too many consecutive failures this run."""


ROBOTS_TTL = 24 * 3600   # RFC 9309: a cached robots.txt is not used for more than 24 hours
ROBOTS_RETRY = 30 * 60   # a robots.txt that could not be read is asked for again after half an hour

Opener = Callable[[urllib.request.Request, float], "tuple[int, dict, bytes]"]


def urllib_opener(req: urllib.request.Request, timeout: float) -> tuple[int, dict, bytes]:
    """Default network opener: (status, headers, body); the body is read up to MAX_READ."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read(MAX_READ)  # the per-request cap is Net.max_bytes (applied after); this is only a hard ceiling
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, b""


class Net:
    """Polite HTTP client: per-host spacing, robots.txt, retries with backoff, circuit breaker, size cap and an optional disk cache."""
    def __init__(self, *, opener: Opener = urllib_opener, interval: float = 3.0, timeout: float = 12.0,
                 max_bytes: int = 2_000_000, retries: int = 2, backoff_base: float = 1.0, backoff_max: float = 20.0,
                 breaker_threshold: int = 4, respect_robots: bool = True, cache_dir: str | Path | None = None,
                 cache_ttl: float = 24 * 3600, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, user_agent: str = USER_AGENT, rng=random.random):
        self.opener, self.interval, self.timeout, self.max_bytes = opener, interval, timeout, max_bytes
        self.retries, self.backoff_base, self.backoff_max = retries, backoff_base, backoff_max
        self.breaker_threshold, self.respect_robots, self.user_agent = breaker_threshold, respect_robots, user_agent
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_ttl, self._sleep, self._clock, self._rng = cache_ttl, sleep, clock, rng
        self._lock = threading.Lock()
        self._host_locks: dict[str, threading.Lock] = {}
        self._last: dict[str, float] = {}
        self._fails: dict[str, int] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.host_stats: dict[str, dict] = {}
        self.stats = {"requests": 0, "retries": 0, "cache_hits": 0, "not_modified": 0, "blocked": 0, "circuit_open": 0}
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ---- plumbing ----
    def _host_lock(self, host: str) -> threading.Lock:
        with self._lock:
            return self._host_locks.setdefault(host, threading.Lock())

    def _pace(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = self.interval - (self._clock() - last)
            if gap > 0:
                self._sleep(gap)
        self._last[host] = self._clock()

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), self.backoff_max)
            except ValueError:
                pass
        return self._rng() * min(self.backoff_max, self.backoff_base * (2 ** attempt))

    def _note_host(self, host: str, seconds: float, status: int | None) -> None:
        """Per-host totals (requests, errors = network failures and 429/5xx, seconds): the measurement behind the crawl report."""
        h = self.host_stats.setdefault(host, {"requests": 0, "errors": 0, "seconds": 0.0})
        h["requests"] += 1
        h["seconds"] = round(h["seconds"] + seconds, 3)
        if status is None or status in RETRY_STATUS:
            h["errors"] += 1

    def dump_host_stats(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.host_stats, separators=(",", ":")), encoding="utf-8")

    def _request(self, method: str, url: str, body: bytes | None = None, headers: dict | None = None) -> tuple[int, bytes]:
        status, _hdrs, data = self._request3(method, url, body, headers)
        return status, data

    def _request3(self, method: str, url: str, body: bytes | None = None, headers: dict | None = None) -> tuple[int, dict, bytes]:
        host = urlsplit(url).netloc.lower()
        if self._fails.get(host, 0) >= self.breaker_threshold:
            self.stats["circuit_open"] += 1
            raise CircuitOpen(host)
        hdrs = {"User-Agent": self.user_agent, "Accept": "text/html,application/json,*/*", **(headers or {})}
        last_err: Exception | None = None
        retry_after = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.stats["retries"] += 1
                self._sleep(self._backoff(attempt - 1, retry_after))
            with self._host_lock(host):
                self._pace(host)
                self.stats["requests"] += 1
                t_start = time.monotonic()
                try:
                    status, resp_headers, data = self.opener(urllib.request.Request(url, data=body, headers=hdrs, method=method), self.timeout)
                except Exception as exc:  # noqa: BLE001 - timeout / DNS / reset: transient
                    self._note_host(host, time.monotonic() - t_start, None)
                    last_err, retry_after = exc, None
                    continue
                self._note_host(host, time.monotonic() - t_start, status)
            if status in RETRY_STATUS and attempt < self.retries:
                last_err, retry_after = HTTPFail(status, url), {k.lower(): v for k, v in resp_headers.items()}.get("retry-after")
                continue
            if status in RETRY_STATUS:
                self._fails[host] = self._fails.get(host, 0) + 1
                raise HTTPFail(status, url)
            self._fails[host] = 0
            return status, {k.lower(): v for k, v in resp_headers.items()}, data[: self.max_bytes]
        self._fails[host] = self._fails.get(host, 0) + 1
        raise NetError(f"{host}: {last_err.__class__.__name__ if last_err else 'failed'}")

    # ---- robots ----
    def allowed(self, url: str) -> bool:
        """True when robots.txt (cached per host) allows fetching this URL."""
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        host = parts.netloc.lower()
        entry = self._robots.get(host)
        if entry is None or self._clock() >= entry[1]:
            rp, ttl = urllib.robotparser.RobotFileParser(), ROBOTS_TTL
            try:
                status, data = self._request("GET", f"{parts.scheme}://{host}/robots.txt")
                if status == 200:
                    rp.parse(data.decode("utf-8", "replace").splitlines())
                elif status >= 500:  # RFC 9309 2.3.1.4: the server is failing -> assume everything is disallowed (for a short while)
                    rp.disallow_all, ttl = True, ROBOTS_RETRY
                else:  # 404 and other 4xx: no robots.txt, everything is allowed
                    rp = None
            except NetError:  # unreachable (timeout, reset, circuit open): same as a failing server, retried soon
                rp.disallow_all, ttl = True, ROBOTS_RETRY
            entry = self._robots[host] = (rp, self._clock() + ttl)
        rp = entry[0]
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    # ---- public API ----
    def get(self, url: str) -> str:
        """GET a page as text (cache, robots.txt and retries applied); raises HTTPFail on errors."""
        cached = self._cache_read(url)
        if cached is not None:
            self.stats["cache_hits"] += 1
            return cached
        if not self.allowed(url):
            self.stats["blocked"] += 1
            raise Blocked(url)
        stale, meta = self._cache_stale(url)
        extra = {}
        if stale is not None:  # expired entry: ask the server whether it changed (304 = no body, no load)
            if meta.get("etag"):
                extra["If-None-Match"] = meta["etag"]
            if meta.get("last_modified"):
                extra["If-Modified-Since"] = meta["last_modified"]
        status, hdrs, data = self._request3("GET", url, None, extra or None)
        if status == 304 and stale is not None:
            self.stats["not_modified"] += 1
            self._cache_touch(url)
            return stale
        if status >= 400:
            raise HTTPFail(status, url)
        text = data.decode("utf-8", "replace")
        self._cache_write(url, text, {"etag": hdrs.get("etag", ""), "last_modified": hdrs.get("last-modified", ""),
                                      "sha1": hashlib.sha1(data).hexdigest()})
        return text

    def post_json(self, url: str, body: dict) -> dict:
        """POST a JSON body and return the decoded JSON answer."""
        status, data = self._request("POST", url, json.dumps(body).encode(), {"Content-Type": "application/json"})
        if status >= 400:
            raise HTTPFail(status, url)
        return json.loads(data.decode("utf-8", "replace") or "{}")

    def status(self, url: str) -> int:
        """Live check as Brewtality does it: GET + content scan (HEAD lies on some sites). 0 = dead/unreachable."""
        try:
            status, data = self._request("GET", url)
        except NetError:
            return 0
        if status >= 400:
            return status
        if page_says_expired(data):
            return 410
        return status

    # ---- cache ----
    def _cache_path(self, url: str) -> Path | None:
        return self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".html") if self.cache_dir else None

    def _cache_read(self, url: str) -> str | None:
        p = self._cache_path(url)
        if p and p.exists() and (time.time() - p.stat().st_mtime) < self.cache_ttl:
            try:
                return p.read_text(encoding="utf-8")
            except OSError:
                return None
        return None

    def _meta_path(self, url: str) -> Path | None:
        p = self._cache_path(url)
        return p.with_suffix(".meta.json") if p else None

    def _cache_stale(self, url: str) -> tuple[str | None, dict]:
        """An expired cache entry and its validators (ETag / Last-Modified), for a conditional GET."""
        p, m = self._cache_path(url), self._meta_path(url)
        if not (p and m and p.exists() and m.exists()):
            return None, {}
        try:
            meta = json.loads(m.read_text(encoding="utf-8"))
            if not (meta.get("etag") or meta.get("last_modified")):
                return None, {}
            return p.read_text(encoding="utf-8"), meta
        except (OSError, ValueError):
            return None, {}

    def _cache_touch(self, url: str) -> None:
        p = self._cache_path(url)
        if p:
            try:
                os.utime(p, None)
            except OSError:
                pass

    def _cache_write(self, url: str, text: str, meta: dict | None = None) -> None:
        p = self._cache_path(url)
        if p:
            try:
                tmp = p.with_suffix(".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(p)
                m = self._meta_path(url)
                if meta and (meta.get("etag") or meta.get("last_modified")):
                    m.write_text(json.dumps(meta), encoding="utf-8")
                elif m.exists():
                    m.unlink()
            except OSError:
                pass
