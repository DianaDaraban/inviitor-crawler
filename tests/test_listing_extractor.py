"""Listing pages whose ads have no usable h1 (msg systems) or live on the group's job board (Romcim -> jobs.crh.com)."""
from scraper import cleaning
from scraper import jobs as J

SITE = "https://msg.example.ro"
LIST_URL = SITE + "/ro/careers/roluri-disponibile"
BODY = ("<p>We are looking for a person to join the team. Responsibilities: build and run the platform. Requirements: 3 years of "
        "experience. Apply now by email. We offer a flexible schedule and benefits.</p>")


def _msg_detail(h3: str) -> str:
    """The real msg layout: no h1, the title in an h3, the banner "msg Romania | Roluri disponibile" in <title> and og:title."""
    return (f'<html><head><title>msg Romania | Roluri disponibile</title><meta property="og:title" content="msg Romania | Roluri disponibile">'
            f"</head><body><nav>Cariere Roluri disponibile</nav><h3>{h3}</h3>{BODY}<h3>Your point of contact</h3></body></html>")


def _msg_list(slugs):
    return "<html><body><h1>Roluri disponibile</h1>" + "".join(f'<div><a href="/ro/careers/roluri-disponibile/{s}/">Mai multe detalii</a></div>' for s in slugs) + "</body></html>"


def test_title_comes_from_the_heading_that_matches_the_slug_not_the_banner():
    url = SITE + "/ro/careers/roluri-disponibile/sap-abap-developer/"
    assert J._ad_title(_msg_detail("SAP ABAP Developer (mid &amp; senior level)"), url) == "SAP ABAP Developer (mid & senior level)"  # noqa: SLF001


def test_first_h1_is_kept_when_it_names_the_job():
    url = SITE + "/cariere/operator-cnc"
    assert J._ad_title("<h1>Operator CNC</h1><h2>Despre noi</h2>", url) == "Operator CNC"  # noqa: SLF001


def test_numeric_slug_keeps_the_h1():
    assert J._ad_title("<h1>Operator CNC</h1><h3>Alt titlu</h3>", SITE + "/job/12345") == "Operator CNC"  # noqa: SLF001


def test_listing_without_h1_ads_yields_every_job():
    slugs = ["sap-abap-developer", "senior-aws-architect", "it-operations-specialist"]
    titles = {"sap-abap-developer": "SAP ABAP Developer", "senior-aws-architect": "Senior AWS Architect", "it-operations-specialist": "IT Operations Support Specialist"}
    pages = {SITE: "<html></html>", LIST_URL: _msg_list(slugs)}

    def get(url):
        return _msg_detail(titles[url.rstrip("/").rsplit("/", 1)[-1]])

    jobs = J.extract_listing_ads("msg", pages, SITE, get)
    assert sorted(j["job_title"] for j in jobs) == sorted(titles.values())
    assert all("/roluri-disponibile/" in j["job_link"] for j in jobs)


def test_the_listing_page_itself_is_not_a_job():
    pages = {SITE: "<html></html>", LIST_URL: _msg_list(["sap-abap-developer"])}
    jobs = J.extract_listing_ads("msg", pages, SITE, lambda u: _msg_detail("SAP ABAP Developer"))
    assert all(j["job_link"] != LIST_URL for j in jobs)


# ---------- external board vouched for by the careers page ----------

RSITE = "https://www.romcim.example"
RLIST = RSITE + "/cariere/oportunitati-de-angajare"


def _board_list(links):
    return "<html><body><h1>Oportunități de angajare</h1>" + "".join(f'<a href="{h}">{t}</a>' for h, t in links) + "</body></html>"


def _board_ad(title):
    return f"<html><head><title>{title} Job Details | CRH</title></head><body><h1>{title}</h1>{BODY}</body></html>"


BOARD = [("https://jobs.board.example/default/job/HR-Business-Partner/525458-en_US", "Trimite CV"),
         ("https://jobs.board.example/default/job/Senior-Accountant-Fixed-Assets-&amp;amp;-General-Accounting/529350-en_US", "Trimite CV"),
         ("https://jobs.board.example/default/job/General-Application-CRH-Romania/525651-en_US", "Trimite CV")]


def test_host_with_two_job_links_is_vouched():
    pages = {RSITE: "<html></html>", RLIST: _board_list(BOARD)}
    assert J.vouched_hosts(pages, RSITE) == {"jobs.board.example"}


def test_single_stray_link_is_not_a_board():
    pages = {RSITE: "<html></html>", RLIST: _board_list(BOARD[:1])}
    assert J.vouched_hosts(pages, RSITE) == set()


def test_links_on_the_home_page_do_not_vouch():
    pages = {RSITE: _board_list(BOARD), RLIST: "<html></html>"}
    assert J.vouched_hosts(pages, RSITE) == set()


def test_board_jobs_are_extracted_and_spontaneous_application_is_not_a_job():
    pages = {RSITE: "<html></html>", RLIST: _board_list(BOARD)}
    seen = []

    def get(url):
        seen.append(url)
        slug = url.rsplit("/", 2)[-2]
        return _board_ad(slug.replace("-&-", " & ").replace("-", " "))

    jobs = J.extract_listing_ads("Romcim", pages, RSITE, get)
    titles = sorted(j["job_title"] for j in jobs)
    assert titles == ["HR Business Partner", "Senior Accountant Fixed Assets & General Accounting"]
    assert all("&amp;" not in u for u in seen)                       # the page escaped the link twice: fetched as the browser would


def test_no_external_job_is_taken_without_a_vouched_board():
    pages = {RSITE: "<html></html>", RLIST: _board_list(BOARD[:1])}
    assert J.extract_listing_ads("Romcim", pages, RSITE, lambda u: _board_ad("HR Business Partner")) == []


def test_spontaneous_application_is_not_a_title():
    for t in ("General Application CRH Romania", "Candidatură spontană", "Open application", "Aplicație generală"):
        assert cleaning.non_job_title(t), t
    assert cleaning.non_job_title("Application Developer") is None
