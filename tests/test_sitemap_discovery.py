from scraper import engine as E
from scraper import jobs as J

SITEMAP = """<?xml version="1.0"?><urlset>
<url><loc>https://www.alfa.ro/</loc></url>
<url><loc>https://alfa.ro/cariere/dev-backend-123</loc></url>
<url><loc>https://alfa.ro/cariere</loc></url>
<url><loc>https://alfa.ro/despre-noi</loc></url>
<url><loc>https://evil.example/cariere</loc></url>
<url><loc><![CDATA[https://alfa.ro/joburi]]></loc></url>
</urlset>"""

INDEX = """<sitemapindex><sitemap><loc>https://alfa.ro/sitemap-pages.xml</loc></sitemap>
<sitemap><loc>https://alfa.ro/sitemap-blog.xml</loc></sitemap></sitemapindex>"""


def test_sitemap_career_urls_same_host_shallow_first():
    pages, subs = J.sitemap_career_urls(SITEMAP, "https://www.alfa.ro/", limit=4)
    assert pages[0] in ("https://alfa.ro/cariere", "https://alfa.ro/joburi")
    assert "https://alfa.ro/cariere/dev-backend-123" in pages and pages.index("https://alfa.ro/cariere/dev-backend-123") == 2
    assert all("evil.example" not in p and "despre" not in p for p in pages) and subs == []


def test_sitemap_index_returns_page_sitemaps_only():
    pages, subs = J.sitemap_career_urls(INDEX, "https://alfa.ro", limit=4)
    assert pages == [] and subs == ["https://alfa.ro/sitemap-pages.xml"]


def test_sitemap_junk_and_entities_are_harmless():
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa">]><urlset><url><loc>&a;</loc></url></urlset>'
    assert J.sitemap_career_urls(bomb, "https://alfa.ro") == ([], [])
    assert J.sitemap_career_urls("", "https://alfa.ro") == ([], [])


def _ctx(pages):
    def fetch(url):
        if url in pages:
            return pages[url]
        raise OSError("404")
    return E.FirmCtx("1", "Alfa", "https://alfa.ro/", fetch, None, max_requests=20, max_seconds=60)


def test_crawl_falls_back_to_sitemap_when_homepage_has_no_careers_link():
    ctx = _ctx({"https://alfa.ro/": "<html><body>Bun venit</body></html>",
                "https://alfa.ro/sitemap.xml": SITEMAP,
                "https://alfa.ro/cariere": "<html>Cariere</html>"})
    E.crawl(ctx)
    assert "https://alfa.ro/cariere" in ctx.pages


def test_crawl_keeps_homepage_links_and_skips_sitemap():
    ctx = _ctx({"https://alfa.ro/": '<a href="/cariere">Cariere</a>', "https://alfa.ro/cariere": "x"})
    E.crawl(ctx)
    assert "https://alfa.ro/sitemap.xml" not in ctx.pages and ctx.requests == 2


def test_sitemap_through_index_and_missing_sitemap():
    ctx = _ctx({"https://alfa.ro/": "<p>nimic</p>", "https://alfa.ro/sitemap.xml": INDEX,
                "https://alfa.ro/sitemap-pages.xml": SITEMAP, "https://alfa.ro/cariere": "ok"})
    E.crawl(ctx)
    assert "https://alfa.ro/cariere" in ctx.pages
    ctx2 = _ctx({"https://alfa.ro/": "<p>nimic</p>"})
    E.crawl(ctx2)  # no sitemap at all: no error
    assert ctx2.requests >= 1
