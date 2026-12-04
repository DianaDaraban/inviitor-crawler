"""inviitor-crawler: a self-healing job crawler for Romanian firms.

The Python counterpart of the *-nodejs-scraper template. Same output contract
(jobs upserted to api.peviitor.ro), same self-healing selector cascade, plus an
optional adaptive layer via Scrapling.
"""

__version__ = "0.1.0"

from . import sandbox as _sandbox  # noqa: E402

_sandbox.install()   # CRAWLER_SANDBOX=true: no write to *.peviitor.ro goes out through requests or urllib
