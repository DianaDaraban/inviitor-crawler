import json

from scraper import jobs as J

ASHBY = {"apiVersion": "1", "jobs": [
    {"title": "Backend Engineer", "location": "Bucharest, Romania", "isRemote": False, "isListed": True,
     "jobUrl": "https://jobs.ashbyhq.com/alfa/aaa-111", "secondaryLocations": [], "workplaceType": "Hybrid",
     "address": {"postalAddress": {"addressLocality": "Bucharest", "addressCountry": "Romania"}}},
    {"title": "Support Agent", "location": "Remote", "isRemote": True, "isListed": True,
     "jobUrl": "https://jobs.ashbyhq.com/alfa/bbb-222",
     "secondaryLocations": [{"location": "Cluj-Napoca, Romania"}]},
    {"title": "Hidden", "location": "Bucharest, Romania", "isListed": False,
     "jobUrl": "https://jobs.ashbyhq.com/alfa/ccc-333"},
    {"title": "Abroad", "location": "Berlin, Germany", "isListed": True,
     "jobUrl": "https://jobs.ashbyhq.com/alfa/ddd-444"},
]}


def test_parse_ashby_filters_unlisted_and_foreign():
    out = J.parse_ashby("Alfa", ASHBY)
    assert [j["job_title"] for j in out] == ["Backend Engineer", "Support Agent"]
    assert out[0]["remote"] == ["hybrid"] and out[0]["city"] == "Bucuresti"
    assert out[1]["remote"] == ["remote"]


def test_parse_ashby_bad_payload():
    assert J.parse_ashby("Alfa", {}) == [] and J.parse_ashby("Alfa", None) == []
    assert J.parse_ats("ashby", "Alfa", "alfa", "not json") == []


def test_ashby_and_lever_eu_detection_and_urls():
    assert J.detect_ats("https://jobs.ashbyhq.com/alfa") == ("ashby", "alfa")
    assert J.detect_ats("https://jobs.eu.lever.co/beta/abc") == ("lever_eu", "beta")
    assert J.detect_ats("https://jobs.lever.co/beta") == ("lever", "beta")
    assert J.ats_url("ashby", "alfa").startswith("https://api.ashbyhq.com/posting-api/job-board/alfa")
    assert J.ats_url("lever_eu", "beta") == "https://api.eu.lever.co/v0/postings/beta?mode=json"


def test_parse_ats_dispatch_lever_eu_and_ashby():
    lv = [{"text": "Dev", "hostedUrl": "https://jobs.eu.lever.co/beta/abc", "categories": {"location": "Cluj-Napoca"}}]
    assert J.parse_ats("lever_eu", "Beta", "beta", json.dumps(lv))[0]["job_title"] == "Dev"
    assert len(J.parse_ats("ashby", "Alfa", "alfa", json.dumps(ASHBY))) == 2
