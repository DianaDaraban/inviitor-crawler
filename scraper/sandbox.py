"""CRAWLER_SANDBOX=true: a private copy of the crawler may READ peViitor but must never write to it.

The guard sits at the lowest level there is, so no code path can go around it (the old ``publish.py`` uses urllib, the rest uses
requests): ``requests.Session.request`` (what ``requests.post`` / ``put`` / ``delete`` call) and ``urllib.request.OpenerDirector.open``
(what ``urlopen`` calls) refuse every request that is not a read (GET / HEAD / OPTIONS) to a ``peviitor.ro`` host while the
switch is on. It is installed when the package is imported and looks at the environment on every call.
"""
from __future__ import annotations

import os
import urllib.request
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # a workflow that only edits json (exclusion.yml) has no requests installed: nothing to guard there
    requests = None  # type: ignore[assignment]

READ_METHODS = ("GET", "HEAD", "OPTIONS")


class SandboxError(RuntimeError):
    """A write to peViitor was attempted while CRAWLER_SANDBOX is on."""


def enabled() -> bool:
    return (os.environ.get("CRAWLER_SANDBOX") or "").strip().lower() in ("1", "true", "yes")


def _is_peviitor(url: str) -> bool:
    host = (urlparse(str(url)).hostname or "").lower()
    return host == "peviitor.ro" or host.endswith(".peviitor.ro")


def check(method: str, url: str) -> None:
    if enabled() and str(method).upper() not in READ_METHODS and _is_peviitor(url):
        raise SandboxError(f"sandbox: refusing {str(method).upper()} {url}")


_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    _installed = True
    if requests is not None:
        orig_request = requests.Session.request

        def guarded_request(self, method, url, *args, **kwargs):
            check(method, url)
            return orig_request(self, method, url, *args, **kwargs)

        requests.Session.request = guarded_request  # type: ignore[method-assign]

    orig_open = urllib.request.OpenerDirector.open

    def guarded_open(self, fullurl, data=None, *args, **kwargs):
        if isinstance(fullurl, urllib.request.Request):
            method, url = fullurl.get_method(), fullurl.full_url
            if data is not None and method == "GET":
                method = "POST"
        else:
            method, url = ("POST" if data is not None else "GET"), fullurl
        check(method, url)
        return orig_open(self, fullurl, data, *args, **kwargs)

    urllib.request.OpenerDirector.open = guarded_open  # type: ignore[method-assign]
