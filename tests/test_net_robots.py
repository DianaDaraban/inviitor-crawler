"""robots.txt as RFC 9309 asks: 404 = allowed, failing server = disallowed for a while, cache at most 24 h; per-host stats."""
from urllib.parse import urlsplit

from scraper import net as N


def make(routes, clock):
    calls = []

    def opener(req, timeout):
        path = urlsplit(req.full_url).path
        calls.append(path)
        status, body = routes.get(path, (200, b"<html>ok</html>"))
        return status, {}, body

    return N.Net(opener=opener, interval=0.0, retries=0, sleep=lambda s: None, clock=lambda: clock[0]), calls


def test_missing_robots_means_allowed():
    clock = [1000.0]
    n, _ = make({"/robots.txt": (404, b"")}, clock)
    assert n.allowed("https://a.ro/cariere")


def test_failing_robots_server_means_disallowed_then_retried_after_half_an_hour():
    clock = [1000.0]
    routes = {"/robots.txt": (503, b"")}
    n, calls = make(routes, clock)
    assert not n.allowed("https://a.ro/cariere")
    routes["/robots.txt"] = (200, b"User-agent: *\nAllow: /\n")
    clock[0] += 10 * 60
    assert not n.allowed("https://a.ro/cariere") and calls.count("/robots.txt") == 1   # still the failure answer
    clock[0] += 25 * 60
    assert n.allowed("https://a.ro/cariere") and calls.count("/robots.txt") == 2


def test_robots_rules_are_cached_for_a_day_and_then_asked_again():
    clock = [1000.0]
    n, calls = make({"/robots.txt": (200, b"User-agent: *\nDisallow: /privat\n")}, clock)
    assert n.allowed("https://a.ro/cariere") and not n.allowed("https://a.ro/privat/x")
    assert calls.count("/robots.txt") == 1
    clock[0] += 23 * 3600
    n.allowed("https://a.ro/cariere")
    assert calls.count("/robots.txt") == 1
    clock[0] += 2 * 3600
    n.allowed("https://a.ro/cariere")
    assert calls.count("/robots.txt") == 2


def test_host_stats_count_requests_and_errors(tmp_path):
    clock = [1000.0]
    n, _ = make({"/x": (503, b"")}, clock)
    n.get("https://a.ro/ok") if n.respect_robots is False else None
    n.respect_robots = False
    n.get("https://a.ro/ok")
    try:
        n.get("https://a.ro/x")
    except N.NetError:
        pass
    h = n.host_stats["a.ro"]
    assert h["requests"] == 2 and h["errors"] == 1
    n.dump_host_stats(tmp_path / "h.json")
    assert (tmp_path / "h.json").exists()
