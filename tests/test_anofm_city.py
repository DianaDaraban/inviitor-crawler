from scraper import model as M


def test_best_city_bucharest_sector_and_municipality():
    assert M.best_city(["Municipiul București", "MUNICIPIUL BUCURESTI", "BUCURESTI SECT 1"]).lower().startswith("bucure")
    assert M.best_city(["Argeș", "Municipiul Pitești", "PITESTI"]).lower().startswith("pite")
    assert M.best_city(["Cluj", "Municipiul Cluj-Napoca", "CLUJ-NAPOCA"]) == "Cluj-Napoca"


def test_best_city_recognizes_any_romanian_locality():
    # communes/villages are real Romanian places (GeoNames RO list), not only the ~60 big cities
    assert M.best_city(["Arge\u0219", "Comuna Bascov", "BASCOV"]) == "Ba\u0219cov"


def test_best_city_unknown_place_falls_back_empty():
    assert M.best_city(["Veneto", "Padova"]) == ""


def test_validate_ro_locations_keeps_small_localities_and_drops_foreign():
    assert M.validate_ro_locations(["Prejmer", "Padova"]) == ["Prejmer"]
    assert M.validate_ro_locations(["Padova"]) == ["Rom\u00e2nia"]
    assert M.validate_ro_locations([]) == ["Rom\u00e2nia"]


def test_company_is_uppercased_in_job_model():
    job = M.to_job_model({"url": "https://x.ro/1", "title": "T"}, "5045437", "Von Consulting Srl")
    assert job["company"] == "VON CONSULTING SRL"
    assert job["cif"] == "05045437"


def test_parse_anofm_uses_the_best_city():
    row = {"id": "1", "occupation": "X", "address_locality_name": "Municipiul București > MUNICIPIUL BUCURESTI > BUCURESTI SECT 1"}
    job = M.parse_anofm({"rows": [row]})[0]
    assert job["location"][0].lower().startswith("bucure")


def test_best_city_prefers_comma_below_spelling():
    # ANOFM sends cedilla (s-cedilla) forms; Solr/standard wants comma-below
    assert M.best_city(["Comuna Başcov"]) == "Bașcov"
    assert M._spelling_score("Bașcov") > M._spelling_score("Başcov") > M._spelling_score("Bascov")
