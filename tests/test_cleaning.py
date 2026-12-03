"""Regression tests for the QA issues #7-#19 (peviitor-scrapers/inviitor-crawler): every case below is a real title or page from the report."""
import pytest

from scraper import cleaning as C
from scraper import go_live as G
from scraper import jobs as J


# ---- #18 entities, #17 button / salary / work mode, #19 salary in title, #14 "Location:" ----------------------------

def test_entities_are_decoded():
    assert C.clean_title("Specialist - F&amp;A - AP 4A").title == "Specialist - F&A - AP 4A"
    assert C.clean_title("R&amp;amp;D Engineer").title == "R&D Engineer"


def test_button_copied_into_title_is_removed():
    t = C.clean_title("Account Executive B2B Sales Aplică →")
    assert t.title == "Account Executive B2B Sales"
    assert C.clean_title("Apply now →").title == ""  # nothing left: the caller drops it


def test_salary_leaves_the_title_and_becomes_a_field():
    t = C.clean_title("Montator pardoseli sportive 2250 € net")
    assert (t.title, t.salary) == ("Montator pardoseli sportive", "2250 EUR net")
    t = C.clean_title("Montator pardoseli sportive 2250 E NET")
    assert (t.title, t.salary) == ("Montator pardoseli sportive", "2250 EUR net")
    t = C.clean_title("Sofer categoria C (3.000 - 4.000 RON brut)")
    assert (t.title, t.salary) == ("Sofer categoria C", "3000-4000 RON brut")
    assert C.clean_title("Operator CNC").salary is None


def test_workmode_leaves_the_title_when_delimited():
    t = C.clean_title("Account Executive B2B Sales - Remote")
    assert (t.title, t.workmode) == ("Account Executive B2B Sales", "remote")
    t = C.clean_title("Gestionar (La sediu)")
    assert (t.title, t.workmode) == ("Gestionar", "on-site")
    t = C.clean_title("Software Engineer | Hibrid")
    assert (t.title, t.workmode) == ("Software Engineer", "hybrid")


def test_bare_workmode_word_inside_the_title_only_sets_the_field():
    t = C.clean_title("Remote Sales Agent")
    assert (t.title, t.workmode) == ("Remote Sales Agent", "remote")


def test_location_suffix_is_split_off():
    t = C.clean_title("Sales Engineer – Location: Cluj / Bihor County")
    assert t.title == "Sales Engineer"
    assert "Cluj-Napoca" in t.locations
    t = C.clean_title("Senior Financial Controller – Location: Bucharest")
    assert (t.title, t.locations) == ("Senior Financial Controller", ["București"])
    t = C.clean_title("Account Manager - Location: Remote")
    assert (t.title, t.workmode, t.locations) == ("Account Manager", "remote", [])


def test_all_together_like_issue_17():
    t = C.clean_title("Account Executive B2B Sales &amp; Partnerships Remote 3000-4000 EUR net Aplică →")
    assert t.title == "Account Executive B2B Sales & Partnerships"
    assert (t.workmode, t.salary) == ("remote", "3000-4000 EUR net")


# ---- #8 #10 #11 #12 #14 #16 not jobs --------------------------------------------------------------------------------

@pytest.mark.parametrize("title", [
    "23 Iulie 2026", "10 Iulie 2026", "12.11.2025",                                  # Psihoselect: dates
    "3.74 Lei + Tva/Metru", "7.26 Lei + Tva/Metru", "15.40 Lei + Tva/Metru",          # Emidale: prices
    "Set 100 Snur Argintiu Metalic", "Rola Sfoara Iuta Subtire 2,5Mm X 155M",        # Createur: products
    "Etichete Din Hartie Dreptunghiulare Simple 4X7.5cm - Kraft",
    "Octavia Selection 1.5 Tsi Dsg Mhev 150 Cp 2025",                                # Metrotehnica: cars
    "Apartament 2 Camere", "Apartament Tip Studio", "Garsoniera Tip 4 Bloc 8",       # Siena: real estate
    "Apartament cu 3 Camere Direct Dezvoltator [Tip 13]",
    "7 Cheltuieli Neprevazute Care Pot Aparea Intr-O Familie",                       # Sfatul Parintilor: blog
    "Cea Mai Puternica Rugaciune Ca Sa Atragi Banii! Citeste-O Acum",
    "Cand Bugetul Familiei Este Pus la Incercare: Cum Gestionezi Cheltuielile",
    "Scrisoare de Intentie. Ce Trebuie Sa Contina Scrisoarea de Intentie",
    "1 loc de munca gasit pentru Bancar, asigurari",                                  # Randstad: result-count header
    "12 joburi gasite",
])
def test_not_a_job_title(title):
    assert C.non_job_title(title), title


@pytest.mark.parametrize("title", [
    "Specialist - F&A - AP 4A", "Account Executive B2B Sales", "Montator pardoseli sportive", "Manager Tehnic Constructii",
    "Angajam Bucatar si Ajutor Bucatar la Pensiunea Koronka!", "Sr. Developer Python", "Operator CNC", "Studio Manager",
    "Contabil sef", "Sofer categoria C", "Inginer 3D", "Vanzator magazin",
])
def test_real_titles_are_kept(title):
    assert C.non_job_title(title) is None, title


# ---- #9 #15 foreign jobs --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("title", [
    "Montare Ferestre pentru Olanda", "Tamplari pentru Olanda", "Procesare Porumb Olanda", "Fierar Betonist pentru Olanda",
    "Grand Teton Lodge Company", "Santa Cruz California Joburi Work And Travel", "Pelican Brewing Company Oregon Summer Jobs",
    "Sofer in Germania", "Au pair Italia",
])
def test_foreign_job_title(title):
    # the first lodge/brewery titles carry only a US place name: they are caught through the work-and-travel / state words
    reason = C.foreign_reason(title)
    if title in ("Grand Teton Lodge Company", "Pelican Brewing Company"):
        assert reason is None  # nothing in the title: the page must say it (see test_us_seasonal_page_is_rejected)
    else:
        assert reason, title


def test_foreign_location_is_refused_even_when_the_title_is_clean():
    assert C.foreign_reason("Software Engineer", ["Berlin"])
    assert C.foreign_reason("Software Engineer", ["Springfield, TX"])
    assert C.foreign_reason("Software Engineer", ["Cluj-Napoca", "România"]) is None
    assert C.foreign_reason("Vanzator Roma", None) is None  # "Roma" is not Rome


def test_us_seasonal_page_is_rejected():
    page = ("<html><h1>Grand Teton Lodge Company</h1><p>J-1 Work and Travel USA summer jobs in Wyoming. "
            "Responsabilitati: housekeeping. Cerinte: engleza. Oferim cazare. Aplica acum.</p></html>")
    assert J.confirm_ad("ADIRA MOB ART SRL", "https://adira.ro/job/grand-teton-lodge-company", page) is None


# ---- pages: product / article / real estate are not job ads, even with generic job words --------------------------

def _page(title, body):
    return f"<html><body><h1>{title}</h1>{body}</body></html>"


JOBWORDS = " Responsabilitati cerinte oferim beneficii aplica experienta candidat."


def test_product_page_is_not_an_ad():
    html = _page("Set 100 Snur Argintiu Metalic", "<p>Pret 25 lei. Adauga in cos. Livrare in 24h." + JOBWORDS + "</p>")
    assert J.confirm_ad("CREATEUR", "https://createur.ro/produs/set-100-snur-argintiu-metalic", html) is None


def test_blog_article_is_not_an_ad():
    html = _page("Bugetul familiei: cum acoperi o cheltuiala", "<p>Publicat de Ana. Comentarii (3). Citeste si altele." + JOBWORDS + "</p>")
    assert J.confirm_ad("SFATUL PARINTILOR", "https://sfatul.ro/cariere/bugetul-familiei-cum-acoperi-o-cheltuiala", html) is None


def test_real_estate_page_is_not_an_ad():
    html = _page("Apartament 2 Camere", "<p>Suprafata 55 mp, etaj 3, compartimentare decomandata, dezvoltator." + JOBWORDS + "</p>")
    assert J.confirm_ad("SIENA", "https://siena.ro/oferte/apartament-2-camere", html) is None


def test_structured_data_of_a_product_or_article_is_not_an_ad():
    for kind in ("Product", "Article", "BlogPosting", "RealEstateListing"):
        html = ('<html><script type="application/ld+json">{"@type": "%s"}</script><h1>Montator pardoseli sportive</h1>%s</html>' % (kind, JOBWORDS))
        assert J.confirm_ad("X", "https://x.ro/job/montator-pardoseli-sportive", html) is None


def test_real_ad_page_still_works_and_carries_salary_and_workmode():
    html = _page("Montator pardoseli sportive 2250 &euro; net - Remote",
                 "<p>Responsabilitati: montaj. Cerinte: experienta. Oferim contract de munca. Aplica acum.</p>")
    job = J.confirm_ad("INTERMANN WORK", "https://intermann.ro/jobs/montator-pardoseli-sportive-2250-e-net", html)
    assert job is not None
    assert job["job_title"] == "Montator pardoseli sportive"
    assert job["salary"] == "2250 EUR net"
    assert job["remote"] == ["remote"]


def test_salary_stated_on_the_page_is_read_when_the_title_has_none():
    html = _page("Operator CNC", "<p>Responsabilitati: strunjire. Cerinte: experienta. Oferim contract de munca. Salariu: 4.500 lei net / luna. Aplica.</p>")
    job = J.confirm_ad("X", "https://x.ro/cariere/operator-cnc", html)
    assert job and job["salary"] == "4500 RON net"


# ---- go_live: the same rules before anything is published -----------------------------------------------------------

def raw(**kw):
    base = {"url": "https://firma.ro/cariere/job-1", "title": "Operator CNC", "company": "Firma SRL", "cif": "123456", "location": ["Pitesti"]}
    base.update(kw)
    return base


def test_clean_job_applies_the_rules():
    job = G.clean_job(raw(title="Specialist - F&amp;A - AP 4A Aplică →"))
    assert job["title"] == "Specialist - F&A - AP 4A"
    job = G.clean_job(raw(title="Account Executive B2B Sales Remote 3000-4000 EUR net"))
    assert (job["title"], job["workmode"], job["salary"]) == ("Account Executive B2B Sales", "remote", "3000-4000 EUR net")
    job = G.clean_job(raw(title="Sales Engineer – Location: Cluj / Bihor County", location=None))
    assert job["location"] == ["Cluj-Napoca"]


@pytest.mark.parametrize("title", ["23 Iulie 2026", "3.74 Lei + Tva/Metru", "Apartament 2 Camere", "Montare Ferestre pentru Olanda",
                                   "1 loc de munca gasit pentru Bancar, asigurari", "Aplica →"])
def test_clean_job_refuses_non_jobs_and_foreign_jobs(title):
    assert G.clean_job(raw(title=title)) is None


def test_clean_job_refuses_foreign_location():
    assert G.clean_job(raw(location=["Berlin"])) is None
    assert G.clean_job(raw(location=["Pitesti"])) is not None


def test_explicit_workmode_wins_over_the_title():
    job = G.clean_job(raw(title="Operator CNC - Remote", workmode="hybrid"))
    assert job["workmode"] == "hybrid" and job["title"] == "Operator CNC"


# ---- found by running the rules over the real run-state (4.294 jobs) -------------------------------------------------

def test_decorative_emoji_is_removed_but_promo_offers_are_still_dropped():
    assert C.clean_title("Senior Backend Developer (.NET, GraphQL) \U0001F680").title == "Senior Backend Developer (.NET, GraphQL)"
    assert G.clean_job(raw(title="Senior Backend Developer \U0001F680"))["title"] == "Senior Backend Developer"
    assert G.clean_job(raw(title="\U0001F525 Operator CNC"))["title"] == "Operator CNC"
    assert G.clean_job(raw(title="\U0001F9C2⛪ Din adâncurile Salinei Slănic spre mănăstiri")) is None
    assert C.non_job_title("O zi la Targul de Craciun din Brasov - 05.12 / 19.12.2026")


def test_trailing_buttons_in_card_text_are_removed():
    assert C.clean_title("Area Sales Manager B2B Vezi detalii").title == "Area Sales Manager B2B"
    assert C.clean_title("Contabila/Secretara Mai multe detalii").title == "Contabila/Secretara"
    t = C.clean_title("Billing Manager Billing Brașov, Romania (on-site) Full-time View role →")
    assert t.title == "Billing Manager Billing Brașov, Romania Full-time" and t.workmode == "on-site"


def test_a_phrase_that_is_part_of_the_sentence_is_not_cut_out_of_the_title():
    t = C.clean_title("Agent vânzări de la birou")
    assert t.title == "Agent vânzări de la birou" and t.workmode == "on-site"


def test_country_after_a_comma_or_a_salary_still_marks_a_job_abroad():
    assert G.clean_job(raw(title="Zidar în Corsica, Franța – 2500 € NET")) is None
    assert G.clean_job(raw(title="Zidari și lucrători în beton, Norvegia")) is None
    assert G.clean_job(raw(title="Instalator Sanitar (Corsica, Franța) – 2200 – 2500 € NET")) is None


def test_urls_in_shop_blog_sections_or_under_a_country_are_not_ads():
    assert G.clean_job(raw(url="https://createur.ro/products/banda-decorativa-craciun", title="Banda decorativa Craciun cu frunze")) is None
    assert G.clean_job(raw(url="https://sfatul.ro/blog/bugetul-familiei", title="Bugetul familiei")) is None
    assert G.clean_job(raw(url="https://recruiterfamily.ro/locuri_de_munca/olanda/operator-macara-tip-pod-rulant/4600", title="Operator macara tip pod rulant")) is None
    assert G.clean_job(raw(url="https://recruiterfamily.ro/locuri_de_munca/romania/spalator-vase-pensiune/586", title="Spalator vase pensiune")) is not None
    html = _page("Banda decorativa Craciun", "<p>" + JOBWORDS + "</p>")
    assert J.confirm_ad("CREATEUR", "https://createur.ro/products/banda-decorativa-craciun", html) is None


def test_gift_vouchers_and_long_headings_are_not_jobs():
    assert C.non_job_title("VOUCHER CADOU")
    assert C.non_job_title("Echilibrul intre viata profesionala si cea personala Acolo unde viata profesionala intalneste viata personala")
    assert C.clean_title("Logistica Manipulant Marfa Bucuresti 40 ore / saptamana Citește toate detaliile").title.endswith("saptamana")
    assert C.non_job_title("ZIUA FEMEII LA ISTANBUL - 02-07 martie 2027")


@pytest.mark.parametrize("title", [
    "SSRH Curtea de Arges – Concurs extern 2 posturi electrician PRAM 09.12.2026",   # real ads with a deadline in the title
    "SSRH Sebes – Concurs extern 2 posturi (strungar si lacatus) 11.11-18.11.2026",
    "Profesoară pentru un program de concentrare prin matematică vizuală și tactilă, copii 6–12 ani",
    "Lăcătuș cu abilități de sudură – construcția de remorci pentru camioane (m / f / nb)",
])
def test_real_ads_with_dates_or_long_titles_survive(title):
    assert C.non_job_title(title) is None, title


@pytest.mark.parametrize("title", [
    "PELERINAJ LA 7 MĂNĂSTIRI – MOLDOVA - 12.12.2026",
    "Excursie de Sfântul Nicolae – credință, tradiție și răsfăț culinar la Curtea de Argeș - 06.12.2027",
    "Ținutul Elfilor și magia sărbătorilor la Craiova 28.11 / 05.12 / 12.12.2026",
])
def test_tour_offers_with_dates_are_dropped(title):
    assert C.non_job_title(title), title
