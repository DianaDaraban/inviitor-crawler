"""Central job cleaning and classification (one place, used by every layer and by go_live).

Pure functions, no network. Born from the QA issues #7-#19 of the inviitor-crawler repo: titles that carried the salary,
the work mode, a button ("Aplica ->") or a "Location:" suffix; HTML entities left encoded (``F&amp;A``);
pages that are not jobs at all (products, blog posts, real-estate offers, dates, price tags, "N jobs found" headers);
jobs abroad published as Romanian.

``clean_title``      -> title without the noise + what was found in it (salary, workmode, locations)
``non_job_title``    -> reason string when the title cannot be a job, else None
``foreign_reason``   -> reason string when the job is outside Romania, else None
``non_job_page``     -> reason string when an ad PAGE is a product / article / listing, else None
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field


def fold(text: str) -> str:
    """Lower case, no diacritics."""
    return unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()


_EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200d]")


def unescape(text) -> str:
    """HTML entities decoded (also double-encoded ``&amp;amp;``), tags removed, one-line, no zero-width characters."""
    s = str(text or "")
    for _ in range(3):
        n = html.unescape(s)
        if n == s:
            break
        s = n
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("\xa0", " ").replace("​", "").replace("﻿", "")
    return re.sub(r"\s+", " ", s).strip()


# ----------------------------------------------------------------------------- title cleaning

_ARROW = "→➔➜➡»›>"          # -> arrows used on "Apply" buttons
_CTA = (r"(?:aplic[aăâ](?:\s+acum|\s+aici|\s+la\s+acest\s+(?:job|post|anun[tț]))?|apply(?:\s+now|\s+here)?|"
        r"vezi\s+(?:detalii|jobul|postul|mai\s+mult)|detalii|afl[aă]\s+mai\s+mult|cite[sș]te\s+mai\s+mult|read\s+more|"
        r"view\s+(?:job|role|details|position)|mai\s+multe\s+detalii|more\s+details|cite.te\s+toate\s+detaliile|toate\s+detaliile|candideaz[aă])")
_CTA_END = re.compile(rf"[\s\-–—|:,;]*\b{_CTA}\s*[{re.escape(_ARROW)}]*\s*$", re.I)
_CTA_START = re.compile(rf"^\s*{_CTA}\s*[{re.escape(_ARROW)}]+\s*[\-–—|:]?\s*", re.I)
_ARROW_END = re.compile(rf"[\s{re.escape(_ARROW)}]*[{re.escape(_ARROW)}]\s*$")

_WM_REMOTE = r"(?:remote|work\s+from\s+home|wfh|de\s+acas[aă]|la\s+distan[tț][aă]|telemunc[aă]|100\s*%\s*remote)"
_WM_HYBRID = r"(?:hybrid|hibrid)"
_WM_ONSITE = (r"(?:on[\s-]?site|la\s+sediu(?:l\s+(?:firmei|companiei))?|la\s+birou|[iî]n\s+birou|in\s+office|"
              r"prezen[tț][aă]\s+fizic[aă]|full\s*-?\s*office)")
_WM_ANY = rf"(?:{_WM_REMOTE}|{_WM_HYBRID}|{_WM_ONSITE})"
_SEP = r"[\-–—|/,;:]"
_WM_PAREN = re.compile(rf"\s*[(\[]\s*({_WM_ANY})\s*[)\]]", re.I)
_WM_TRAIL = re.compile(rf"\s*{_SEP}\s*({_WM_ANY})\s*$", re.I)
_WM_LEAD = re.compile(rf"^\s*({_WM_ANY})\s*{_SEP}\s*", re.I)
# a work-mode phrase at the very end, with or without a separator ("... Sales La sediu", "Dealer Bucuresti \u00b7 La sediu")
_WM_BARE_END = re.compile(rf"(?:\s+|\s*[\u00b7\u2022]\s*)({_WM_ANY})\s*$", re.I)
_CONNECTORS = {"de", "la", "din", "pe", "in", "cu", "pentru", "si", "sau", "for", "at", "from", "to", "of", "with", "and", "or"}
_WM_FIND = re.compile(rf"\b({_WM_ANY})(?![a-z])", re.I)

_LOC_KEY = (r"(?:location|locatie|loca[tț]ie|localitate|loc\s+de\s+munc[aă]|locul\s+de\s+munc[aă]|"
            r"city|ora[sș]|workplace)")
_LOCATION = re.compile(rf"\s*(?:{_SEP}\s*)?\b{_LOC_KEY}\s*:\s*(?P<v>[^|()\[\]]+?)\s*(?=$|[|)\]]|\s[–—-]\s)", re.I)

_NUM = r"\d{1,3}(?:[.\s,]\d{3})+|\d{3,6}"
_CUR = r"(?:€|eur(?:o|os)?|ron|lei|leu|usd|\$|e(?=\s*(?:net|brut)\b))"
_SALARY = re.compile(
    rf"(?:(?:salariu|salary|salar)\s*(?:net|brut)?\s*[:\-]?\s*)?"
    rf"(?:(?:de\s+la|p[aâ]n[aă]\s+la|from|up\s+to|peste|[iî]ncep[aâ]nd\s+de\s+la)\s+)?"
    rf"(?P<amt>(?:{_NUM})(?:\s*[-–—]\s*(?:{_NUM}))?)\s*(?P<cur>{_CUR})(?![a-z])\.?"
    rf"(?:\s*(?P<kind>net|brut|gross)\b)?(?:\s*/\s*(?:luna|lun[aă]|ora|month|hour|h)\b)?", re.I)
_SALARY_KIND_FIRST = re.compile(rf"\b(?P<kind>net|brut)\s+(?P<amt>(?:{_NUM})(?:\s*[-–—]\s*(?:{_NUM}))?)\s*(?P<cur>{_CUR})(?![a-z])", re.I)

ALIASES = {"bucharest": "București", "cluj": "Cluj-Napoca", "cluj napoca": "Cluj-Napoca", "timisoara": "Timișoara"}


@dataclass
class Cleaned:
    title: str
    salary: str | None = None
    workmode: str | None = None
    locations: list[str] = field(default_factory=list)


def _wm(word: str) -> str:
    f = fold(word)
    if re.fullmatch(_WM_HYBRID, f):
        return "hybrid"
    if re.fullmatch(_WM_REMOTE, f) or "remote" in f or "acasa" in f or "distanta" in f:
        return "remote"
    return "on-site"


def _salary_text(m: re.Match) -> str:
    amt = re.sub(r"(?<=\d)[.\s,](?=\d{3}(?!\d))", "", m.group("amt"))
    amt = re.sub(r"\s*[–—]\s*", "-", amt).replace(" ", "")
    cur = m.group("cur").lower()
    cur = "EUR" if cur in ("€", "e") or cur.startswith("eur") else "USD" if cur in ("usd", "$") else "RON"
    kind = (m.groupdict().get("kind") or "").lower()
    kind = {"gross": "brut"}.get(kind, kind)
    return f"{amt} {cur}" + (f" {kind}" if kind else "")


def page_salary(text: str) -> str | None:
    """Salary the ad page states next to a 'salariu / salary / remuneratie' label (None when it states none)."""
    t = unescape(text)
    for km in re.finditer(r"\b(?:salariu\w*|salary|remunera[tț]ie|salar)\b", t, re.I):
        m = _SALARY.search(t[km.end():km.end() + 70]) or _SALARY_KIND_FIRST.search(t[km.end():km.end() + 70])
        if m and m.start() <= 40:
            return _salary_text(m)
    return None


def _tidy(s: str) -> str:
    s = re.sub(r"\(\s*\)|\[\s*\]", " ", s)
    s = re.sub(r"\s+", " ", s)
    for _ in range(3):
        s = re.sub(r"^[\s\-–—|:,;/]+", "", s)
        s = re.sub(r"[\s\-–—|:,;/]+$", "", s)
        s = re.sub(r"\(\s*$", "", s).strip()
        if s.count(")") > s.count("("):
            s = re.sub(r"\)\s*$", "", s).strip()
        if s.count("]") > s.count("["):
            s = re.sub(r"\]\s*$", "", s).strip()
    return s


_TRAILING_ID = re.compile(r"[\s,\-\u2013|]*(?:[(\[]\s*)?(?:\b(?:cod|id|ref|referinta|nr)\b\.?\s*[:#]?\s*(?=[a-z0-9\-_/]*\d)[a-z0-9][a-z0-9\-_/]{2,}|#\d{3,})\s*[)\]]?\s*$", re.I)
_TRAILING_DATE = re.compile(r"[\s,\-\u2013|]*\b\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*(?:20)?\d{2}\s*$")


def clean_title(raw) -> Cleaned:
    """Title as a person would write it, plus the salary / work mode / locations that were glued to it."""
    s = re.sub(r"\s+", " ", _EMOJI.sub(" ", unescape(raw))).strip()
    out = Cleaned(title=s)
    # 1. buttons copied into the title ("Account Executive B2B Sales Aplica ->")
    for _ in range(3):
        n = _CTA_START.sub("", s)
        n = _CTA_END.sub("", n)
        n = _ARROW_END.sub("", n)
        if n == s:
            break
        s = n
    # 2. "Location: Cluj / Bihor County" suffix
    m = _LOCATION.search(s)
    if m:
        for part in re.split(r"\s*/\s*|\s*,\s*|\s*&\s*|\s+(?:and|și|si)\s+", m.group("v").strip()):
            part = re.sub(r"\b(county|jude[tț]ul|jud\.?)\b", "", part, flags=re.I).strip(" .-")
            if not part:
                continue
            if _WM_FIND.fullmatch(part):
                out.workmode = out.workmode or _wm(part)
            else:
                out.locations.append(ALIASES.get(fold(part), part))
        s = (s[:m.start()] + " " + s[m.end():]).strip()
    # 3. salary
    m = _SALARY.search(s) or _SALARY_KIND_FIRST.search(s)
    if m:
        out.salary = _salary_text(m)
        s = (s[:m.start()] + " " + s[m.end():]).strip()
        s = re.sub(r"\(\s*(?:net|brut|\+?\s*tva|/\s*luna|lun[aă])?\s*\)", " ", s, flags=re.I)
    # 4. work mode: delimited forms are removed from the title, a bare word inside it only sets the field
    for pat in (_WM_PAREN, _WM_TRAIL, _WM_LEAD):
        m = pat.search(s)
        if m:
            out.workmode = out.workmode or _wm(m.group(1))
            s = (s[:m.start()] + " " + s[m.end():]).strip()
    m = _WM_BARE_END.search(s)
    if m and len(s[:m.start()].split()) >= 2 and fold(s[:m.start()].split()[-1]) not in _CONNECTORS:
        out.workmode = out.workmode or _wm(m.group(1))
        s = s[:m.start()]
    if out.workmode is None:
        m = _WM_FIND.search(s)
        if m:
            out.workmode = _wm(m.group(1))
    s = _TRAILING_ID.sub("", s).strip() if re.search(r"[a-zA-Z]{3,}", _TRAILING_ID.sub("", s)) else s   # "(cod: 1234)", "Ref. AB-77", "#4411"
    trimmed = _TRAILING_DATE.sub("", s).strip()
    if re.search(r"[a-zA-Z]{3,}", trimmed):                  # "Cofetar Carrefour Unirii, Bucuresti 03-12-2026": the posting date is not part of the title
        s = trimmed
    out.title = _tidy(s)
    return out


# ----------------------------------------------------------------------------- is this a job at all?

_MONTHS = ("ianuarie|februarie|martie|aprilie|mai|iunie|iulie|august|septembrie|octombrie|noiembrie|decembrie|"
           "january|february|march|april|may|june|july|august|september|october|november|december")
_DATE_ONLY = re.compile(rf"^(?:\d{{1,2}}\s+)?(?:{_MONTHS})(?:\s+\d{{1,4}})?$|^\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{2,4}}$|^\d{{4}}$")
_EVENT_DATES = re.compile(r"\b\d{1,2}\.\d{1,2}(?:\.\d{2,4})?\s*/\s*\d{1,2}\.\d{1,2}|\b\d{1,2}\.\d{1,2}\.20\d{2}\b")
_EVENT_RANGE = re.compile(rf"\b\d{{1,2}}\s*-\s*\d{{1,2}}\s+(?:{_MONTHS})\s+20\d{{2}}\b")
_PRICE_START = re.compile(r"^\W*\d[\d.,\s]*\s*(?:lei|ron|eur|euro|usd|€|\$)\b|^\W*(?:pret|price)\b")
_PRICE_UNIT = re.compile(r"\b(?:lei|ron|eur|euro)\b.*(?:\+\s*tva|/\s*(?:metru|buc|bucata|kg|mp|set|ml|m))|\+\s*tva\b")
_COUNT_HEADER = re.compile(
    r"^\d+\s+(?:loc(?:uri)?\s+de\s+munca|joburi?|posturi|rezultate?|results?|oferte|anunturi|pozitii|vacancies|jobs?)\b|"
    r"\b(?:gasit|gasite|found)\b.*\b(?:pentru|for|in)\b|^(?:rezultate|results)\b|\bnu\s+(?:am\s+)?(?:gasit|exista)\b")
_UI_TEXT = re.compile(
    r"^(?:pagina\s+\d+|urmatoarea|anterioara|inapoi|incarca\s+mai\s+multe|load\s+more|sorteaza|filtreaza|toate\s+categoriile|"
    r"cauta|search|meniu|menu|acasa|home|contact|despre\s+noi|about(?:\s+us)?|newsletter|abonare|login|autentificare|"
    r"adauga\s+in\s+cos|add\s+to\s+cart|cumpara(?:\s+acum)?|buy\s+now|politica\s+de\s+\w+|termeni\s+si\s+conditii)\W*$")
_REAL_ESTATE = re.compile(
    r"^(?:apartament|apartamente|garsoniera|garsoniere|casa|vila|vile|teren|terenuri|duplex|penthouse|studio|imobil|"
    r"spatiu\s+(?:comercial|de\s+birouri)|proiect\s+rezidential|de\s+vanzare|de\s+inchiriat|vanzare|inchiriere|inchiriez|vand)\b|"
    r"\b(?:\d+\s+camere|tip\s+studio|cu\s+\d+\s+camere|direct\s+dezvoltator|de\s+vanzare|de\s+inchiriat)\b")
_PRODUCT_SPEC = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:mm|cm|ml|kg|buc|mp|cp|tsi|tdi|hp|kw|litri|gr)\b|\b\d+(?:[.,]\d+)?\s?[x*]\s?\d+(?:[.,]\d+)?\s?(?:mm|cm|m)\b|"
                           r"\b(?:set\s+\d+|\d+\s+buc|pachet\s+\d+)\b")
_JOB_WORDS = re.compile(
    r"\b(?:operator|muncitor|sofer|inginer|manager|specialist|consultant|asistent|agent|vanzator|casier|bucatar|ospatar|"
    r"contabil|economist|programator|developer|engineer|analyst|director|coordonator|tehnician|mecanic|electric|instalator|"
    r"sudor|sudur|montator|zugrav|paznic|femeie|barbat|ajutor|livrator|curier|recepti|designer|administrator|reprezentant|"
    r"sef|responsabil|lucrator|depozit|picker|tractorist|macaragiu|croitor|frizer|tamplar|rigipsar|fierar|betonist|zidar|"
    r"instructor|profesor|profesoar|educator|infirmier|medic|farmacist|auditor|controller|recruiter|recrutor|account|sales|support|"
    r"marketing|intern|stagiar|junior|senior|lead|lacatu|strungar|maistr|frezor|reglor|gestionar|magazinier|manipulant|"
    r"stivuitorist|dulgher|fochist|camerist|spalator)\w{0,6}\b|\b(?:hr|post|posturi|concurs)\b")
_ARTICLE_START = re.compile(
    r"^(?:cum\s|de\s+ce\s|ce\s+(?:este|sunt|trebuie|inseamna)\s|cele\s+(?:mai|trei|\d)|cea\s+mai\s|care\s+este|top\s+\d+|"
    r"\d+\s+(?:sfaturi|motive|lucruri|idei|moduri|cheltuieli|metode|trucuri|pasi|greseli|beneficii|intrebari)|"
    r"cand\s|sfaturi\s|ghid\s|ghidul\s|totul\s+despre)")
_SENTENCE_BREAK = re.compile(r"[a-zăâîșț]{4,}[.!?]\s+[A-ZĂÂÎȘȚ]")


# "Oferte de munca pentru soferi ...", "Locuri de munca in Cluj", "Sofer cisterna - oferte actuale de munca": the heading of a category page
_CATEGORY_PAGE = re.compile(
    r"^(?:ofert[ae]|locuri)\s+de\s+munca\s+(?:pentru|in|la|din|de\s+la)\b"
    r"|^joburi\s+(?:pentru|in|la|din)\b"
    r"|\bofert[ae]\s+(?:actuale\s+)?de\s+munca\s*$"
    r"|\blocuri\s+de\s+munca\s+(?:disponibile|vacante|actuale)\s*$")


_CLOSED_TAG = re.compile(r"(?:^|[\s\-|,(])closed\s*$")      # "... Senior Closed": the site keeps expired ads listed
_SITE_PROMO = re.compile(r"\bin\s+cifre\b|^date\s+si\s+cifre\b|^job\s+opportunities$|^oportunitati(?:\s+de\s+cariera)?$|^cariere$|^careers?$|"
                         r"lasa-?\s?ti\s+amprenta")
# "Oamenii Bureau Veritas", "posturile disponibile", "Despre noi": the heading of a company / careers section, not one vacancy
_SECTION_HEADING = re.compile(
    r"^oamenii\b|^(?:posturile|pozitiile|locurile(?:\s+de\s+munca)?|oportunitatile)\s+(?:disponibile|vacante|deschise|libere|active|actuale)\W*$|"
    r"^(?:alatura-?te|join)\s+(?:noua|echipei|us|our\s+team)\W*$|^despre\s+(?:noi|companie|echipa|firma)\W*$|"
    # "Roluri disponibile", "Joburi deschise", "Oportunitati de angajare": the list page of the careers site, not one vacancy
    r"^(?:roluri|joburi|job-uri)(?:\s+de\s+munca)?\s+(?:disponibile|vacante|deschise|libere|active|actuale)\W*$|"
    r"^oportunitati\s+de\s+(?:angajare|cariera|munca)\W*$|"
    # "General Application CRH Romania", "Candidatura spontana": an open invitation to send a CV, not a vacancy
    r"^(?:general|spontaneous|open)\s+application\b|^candidatur[a-z]*\s+spontan|^aplicatie\s+generala|"
    # "Crestere si dezvoltare", "Beneficii", "Cultura noastra": a topic of the employer-brand section
    r"^(?:crestere|dezvoltare|beneficii|cultura|valori|misiune|viziune|diversitate|sustenabilitate)(?:\s+(?:si|and)\s+[a-z]+|\s+noastra?)?\W*$")
_PROMO_VERB = re.compile(r"^(?:descopera|discover|cunoaste|intalneste|afla\s+mai\s+mult)\b")


def non_job_title(title: str) -> str | None:
    """Reason when this text cannot be the title of a job ad (date, price, header, button, offer, article), else None."""
    t = (title or "").strip()
    f = fold(t)
    if len(f) < 4 or not re.search(r"[a-z]", f):
        return "no letters / too short"
    if _DATE_ONLY.match(f):
        return "date, not a title"
    if _PRICE_START.search(f) or _PRICE_UNIT.search(f):
        return "price, not a title"
    if (_EVENT_DATES.search(f) or _EVENT_RANGE.search(f)) and not _JOB_WORDS.search(f):
        return "event / tour offer (dates in the title)"
    if _COUNT_HEADER.search(f):
        return "result-count header of a listing page"
    if _UI_TEXT.match(f):
        return "page furniture"
    if _REAL_ESTATE.search(f) and not _JOB_WORDS.search(f):
        return "real-estate offer"
    has_job_word = bool(_JOB_WORDS.search(f))
    if _PRODUCT_SPEC.search(f) and not has_job_word:
        return "product / specification"
    if _ARTICLE_START.search(f) and not has_job_word:
        return "article title"
    if (_SENTENCE_BREAK.search(t) or t.endswith("?")) and not has_job_word:
        return "article title"
    if _CATEGORY_PAGE.search(f):
        return "category / listing page of a site, not one vacancy"
    if _CLOSED_TAG.search(f):
        return "listing marked Closed (expired vacancy)"
    if _SECTION_HEADING.search(f):
        return "company / careers section heading, not one vacancy"
    if _SITE_PROMO.search(f) or (_PROMO_VERB.search(f) and (not has_job_word or len(f.split()) <= 3)):
        return "site promo / generic heading, not one vacancy"
    if re.match(r"^(?:oferta?\s+(?:de\s+)?(?:locuri\s+de\s+)?munca|aplicare\s+directa|voucher\b|card\s+cadou)", f) or re.search(r"\bvoucher\b", f) and not has_job_word:
        return "page heading / gift voucher"
    if len(t) > 90 and not has_job_word:
        return "long heading, not a job title"
    return None


def decorated_offer(raw_title) -> bool:
    """A title that STARTS with an emoji and names no job at all is a tour / promo offer ("\U0001F9C2 Din adancurile Salinei ...").
    An emoji after a real title ("... \U0001F680") or before one that names a job ("\U0001F525 Operator CNC") is only decoration."""
    s = unescape(raw_title).lstrip()
    return bool(s) and bool(_EMOJI.match(s)) and not _JOB_WORDS.search(fold(_EMOJI.sub(" ", s)))


# ----------------------------------------------------------------------------- jobs abroad

_COUNTRIES = (
    "olanda|netherlands|the netherlands|germania|germany|austria|belgia|belgium|franta|france|spania|spain|italia|italy|"
    "ungaria|hungary|polonia|poland|cehia|czechia|czech republic|slovacia|slovakia|suedia|sweden|norvegia|norway|danemarca|denmark|"
    "finlanda|finland|elvetia|switzerland|anglia|england|uk|marea britanie|united kingdom|irlanda|ireland|portugalia|portugal|"
    "grecia|greece|cipru|cyprus|malta|luxemburg|canada|sua|usa|united states|america|dubai|emirate|qatar|israel|turcia|turkey|"
    "bulgaria|serbia|croatia|slovenia|australia|noua zeelanda|new zealand|japonia|japan|islanda|iceland|estonia|letonia|lituania")
_US_STATES = ("alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|"
              "kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|"
              "new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|"
              "south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|yellowstone")
_FOREIGN_CITIES = ("berlin|munchen|munich|hamburg|frankfurt|amsterdam|rotterdam|london|londra|manchester|paris|madrid|barcelona|milano|milan|"
                   "torino|viena|vienna|bruxelles|brussels|zurich|geneva|praga|prague|budapesta|budapest|varsovia|warsaw|stockholm|"
                   "istanbul|ankara|oslo|copenhaga|copenhagen|dublin|lisabona|lisbon|atena|athens|belgrad|zagreb|chisinau|tel aviv|new york|"
                   "los angeles|chicago|miami|toronto|vancouver|sydney|melbourne")
# a country at the END of the title ("Consultant vanzari piata Germania") is a market word, not proof that the work is abroad: when the posting
# names a Romanian city it is ignored (QA_RULES 3.2); explicit "work abroad" phrases below are not
_MARKET_WORD = re.compile(r"\b(?:piata|pietei|piete|market|markets|clienti|customers|clients|portofoliu|zona)\b")
_ABROAD_TRAILING = re.compile(rf"(?:^|[\s\-–—|,(])(?:{_COUNTRIES})\s*[)]?\s*$")
_ABROAD = re.compile(
    rf"\b(?:pentru|in|la|catre|spre|for|to|at|abroad)\s+(?:{_COUNTRIES}|{_FOREIGN_CITIES})\b|"
    rf"\b(?:{_US_STATES})\b.*\b(?:joburi|jobs|work|lodge|resort|park|summer|travel)\b|\b(?:joburi|jobs|work)\b.*\b(?:{_US_STATES})\b|"
    r"\bwork\s+(?:and|&)\s+travel\b|\bj-?1\b|\bau\s+pair\b|\bsezonier\w*\s+(?:in|la)\s+(?:strainatate|strainatatea)\b|\bstrainatate\b|\bin\s+afara\s+tarii\b")
_ROMANIA_WORDS = re.compile(r"\bromania\b")
# placement agencies write the destination in brackets or between dashes ("Zidar (Olanda) (m / f / nb)", "Ajutor bucatarie - Olanda- McDonalds")
_ABROAD_MARKED = re.compile(rf"\(\s*(?:{_COUNTRIES})\s*\)|[-–—]\s*(?:{_COUNTRIES})\s*[-–—]")
# "(m/w/d)", "(w/m/d)": the German gender tag; Romanian and English ads write (m/f) or (m/f/d)
# French ads on a .ro careers site ("Technicien de Maintenance F / H (CDI) - Montceau-les-Mines"): F/H or H/F, (CDI)/(CDD), French job words
_FRENCH_AD = re.compile(r"\b[fh]\s*/\s*[hf]\b|\(\s*cd[id]\s*\)|\b(?:technicien|ingenieur|alternance|apprenti|charge\s+de|conducteur\s+de)\b")
_GERMAN_AD = re.compile(r"\(\s*(?:m\s*/\s*w|w\s*/\s*m)\s*/\s*[dx]\s*\)|\(\s*m\s*/\s*w\s*\)")


def foreign_reason(title: str, locations: list[str] | None = None, romanian_city: bool = False) -> str | None:
    """Reason when the job is not in Romania (country / foreign city in the title or in a raw location), else None.
    ``romanian_city``: the posting itself names a Romanian city. A country at the end of the title is then a market ("Consultant vanzari piata
    Germania", QA_RULES 3.2) and no longer refuses the job; brackets / dashes ("Zidar (Olanda)"), explicit work-abroad phrases, German / French ad tags
    and foreign locations still do: placement agencies list a Romanian office city for work abroad."""
    f = fold(title)
    if _ABROAD.search(f):
        return "job abroad (country/city in title)"
    if _ABROAD_TRAILING.search(f) and not (romanian_city and _MARKET_WORD.search(f)):
        return "job abroad (country/city in title)"
    if _ABROAD_MARKED.search(f):
        return "job abroad (country in brackets / dashes in the title)"
    if _GERMAN_AD.search(f):
        return "German-language ad (m/w/d)"
    if _FRENCH_AD.search(f):
        return "French-language ad (F/H, CDI, technicien ...)"
    for loc in locations or []:
        lf = fold(loc)
        if not lf or lf == "romania":
            continue
        if re.fullmatch(rf"(?:{_COUNTRIES}|{_FOREIGN_CITIES}|{_US_STATES})", lf):
            return f"foreign location: {loc}"
        if re.search(r",\s*(?:[a-z]{2})$", lf) and not _ROMANIA_WORDS.search(lf):  # "Springfield, TX"
            if re.search(r",\s*(?:al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy)$", lf):
                return f"foreign location: {loc}"
    return None


_ABROAD_PAGE = re.compile(
    rf"\bwork\s+(?:and|&)\s+travel\b|\bj-?1\s+visa\b|\bau\s+pair\b|\bin\s+strainatate\b|"
    rf"\b(?:locul\s+de\s+munca|loc\s+de\s+munca|location|locatie)\s*:\s*(?:{_COUNTRIES}|{_FOREIGN_CITIES})\b|"
    rf"\b(?:pentru|in)\s+(?:{_COUNTRIES})\b.{{0,40}}\b(?:contract|angajam|munc)")


_NON_JOB_SEGMENTS = {"product", "products", "produs", "produse", "shop", "magazin", "store", "blog", "articole", "articol", "stiri",
                     "news", "categorie", "category", "categorii", "cos", "cart", "checkout", "apartamente", "proprietati", "imobile",
                     "colectii", "colectie", "collections", "collection"}


# /de-ce-bosch/..., /why-join-us/..., /povesti-de-succes/, /raftul-cu-experiente: pages that sell the employer, not vacancies
_BRAND_SEGMENT = re.compile(r"^(?:de-ce|why)-|(?:^|-)(?:povesti|experiente|testimoniale|testimonials|stories)(?:-|$)")


def non_job_url(url: str) -> str | None:
    """Reason when the URL lives in a shop / blog / real-estate section (``/products/...``, ``/blog/...``), else None."""
    from urllib.parse import urlsplit
    for seg in re.split(r"/+", urlsplit(str(url or "")).path.lower()):
        if seg in _NON_JOB_SEGMENTS:
            return f"URL is in a non-job section: /{seg}/"
        if _BRAND_SEGMENT.search(seg):
            return f"URL is in an employer-brand section: /{seg}/"
    return None


def foreign_url(url: str) -> str | None:
    """Reason when a path segment of the ad URL is a country (``/locuri_de_munca/olanda/operator-macara``), else None."""
    from urllib.parse import urlsplit
    for seg in re.split(r"/+", urlsplit(str(url or "")).path.lower()):
        if seg and re.fullmatch(_COUNTRIES, fold(seg).replace("_", " ").replace("-", " ")):
            return f"country in the URL path: {seg}"
    last = fold(re.split(r"/+", urlsplit(str(url or "")).path.lower().rstrip("/"))[-1])
    if re.search(rf"[a-z0-9]-[a-z0-9]+-(?:{_COUNTRIES})$", re.sub(r"\.(?:html?|php|aspx?)$", "", last)):  # .../operator-cnc-austria
        return f"country at the end of the URL slug: {last}"
    return None


def foreign_page(text_folded: str) -> str | None:
    """Reason when the ad page itself says the job is abroad (strong markers only: a Romanian firm may mention a country in passing)."""
    m = _ABROAD_PAGE.search(text_folded or "")
    return f"page says the job is abroad ({m.group(0)[:40]})" if m else None


# ----------------------------------------------------------------------------- is this PAGE a job ad?

_BAD_LD = {"product", "article", "newsarticle", "blogposting", "realestatelisting", "apartment", "house", "singlefamilyresidence",
           "residence", "event", "offer", "aggregateoffer", "itemlist", "recipe", "faqpage", "collectionpage", "productgroup"}
_COMMERCE = ("adauga in cos", "add to cart", "cumpara", "buy now", "cos de cumparaturi", "shopping cart", "in stoc", "stoc epuizat",
             "livrare", "cod produs", "sku", "garantie", "retur", "comanda acum", "pret redus", "toate preturile includ tva", "tva inclus")
_ESTATE = (r"\bcamere\b", r"\bsuprafata\b", r"\bmp\b", r"\betaj\b", r"\bdezvoltator\b", r"\bcompartimentare\b", r"\bpret de la\b",
           r"\bapartament", r"\bgarsonier")
_BLOG = ("comentarii", "lasa un comentariu", "publicat de", "scris de", "citeste si", "articole similare", "postari recente",
         "distribuie articolul", "share this post", "leave a reply", "tags:", "etichete:", "categorie:")


_PLACEHOLDER_PAGE = re.compile(r"this is placeholder text\.? to change this content|lorem ipsum dolor sit amet|"
                               r"double-click on the element and click change content")


def placeholder_page(text_folded: str) -> str | None:
    """Reason when the ad page still carries the website builder's dummy text (Wix / WordPress demo copy), else None."""
    m = _PLACEHOLDER_PAGE.search(text_folded or "")
    return f"placeholder text on the page: {m.group(0)[:40]}" if m else None


def non_job_page(page_html: str, text_folded: str | None = None) -> str | None:
    """Reason when a page that looked like a job ad is really a product, article, real-estate offer or listing, else None.
    Only called for pages WITHOUT a JobPosting JSON-LD (a JobPosting is proof by itself)."""
    h = page_html or ""
    for m in re.finditer(r'"@type"\s*:\s*(\[[^\]]*\]|"[^"]+")', h):
        for t in re.findall(r'[A-Za-z]+', m.group(1)):
            if t.lower() in _BAD_LD:
                return f"structured data says {t}"
    mt = re.search(r'property=["\']og:type["\'][^>]*content=["\']([^"\']+)', h, re.I) or re.search(r'content=["\']([^"\']+)["\'][^>]*property=["\']og:type', h, re.I)
    if mt and mt.group(1).lower().strip() in ("product", "product.item", "article", "og:product"):
        return f"og:type {mt.group(1)}"
    text = text_folded if text_folded is not None else fold(unescape(re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S | re.I)))
    if sum(1 for w in _COMMERCE if w in text) >= 2:
        return "shop page (cart / delivery / price words)"
    if sum(1 for w in _ESTATE if re.search(w, text)) >= 3:
        return "real-estate page"
    if sum(1 for w in _BLOG if w in text) >= 2:
        return "blog article"
    return None


def sane_salary(text) -> str | None:
    """A salary text whose RON amounts are placeholders ("1 RON", "1-2 RON net", "1-7300 RON brut": ANOFM stores 1 when the ad names no
    pay) is not a salary: None. Anything else is returned as it was."""
    t = str(text or "").strip()
    if not t:
        return None
    if re.search(r"\b(?:ron|lei)\b", t, flags=re.I):
        nums = [float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", t.replace(" ", "")) if n]
        if nums and min(nums) < 100:
            return None
    return t
