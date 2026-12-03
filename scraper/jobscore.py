"""Quality layer on top of the hard filters in ``cleaning``: a confidence score, a logical key for de-duplication,
a light language guess and an agency flag.

The hard filters (foreign place, non-job title, product page, ...) answer yes/no. This layer answers "how sure are we that
this is a real, current job of a Romanian employer?" with a number in [0, 1] and the reasons, so the borderline cases can
be held back (quarantine) instead of being published or deleted blindly:

    score >= PUBLISH_AT   publish
    REJECT_BELOW <= score < PUBLISH_AT   quarantine: not sent, kept in the report for a human or a later LLM pass
    score < REJECT_BELOW  rejected with code LOW_CONFIDENCE

The weights are a first calibration from the measurements in the run-state; ``tools/eval_gold.py`` recalculates precision
and recall on the labelled gold set, and the thresholds are the only numbers that need to move.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from . import cleaning

PUBLISH_AT = 0.75
REJECT_BELOW = 0.45

# Hosts of applicant tracking systems: a job on them is a structured record from the employer, not text scraped from a page.
ATS_HOSTS = ("greenhouse.io", "lever.co", "workable.com", "ashbyhq.com", "smartrecruiters.com", "recruitee.com",
             "bamboohr.com", "personio.de", "personio.com", "teamtailor.com", "breezy.hr", "jobs.eu", "myworkdayjobs.com",
             "eightfold.ai", "icims.com", "taleo.net", "successfactors.com", "join.com", "hirehive.com", "pinpointhq.com")

# Official public job boards: every record is a vacancy registered with the state (ANOFM) or a public-sector competition (ANFP).
OFFICIAL_HOSTS = ("mediere.anofm.ro", "posturi.gov.ro")

_JOB_PATH = re.compile(r"/(?:cariere|cariera|career|careers|jobs?|job-|locuri?-de-munca|angajam\w*|posturi|post|vacan\w*|oportunit\w*|"
                       r"recrutare|lowongan|apply|position|opening)\b", re.I)
# URL sections that are about something other than one vacancy (offers, products, company pages, location hubs, fairs).
_HUB_PATH = re.compile(r"/(?:oferte|oferta|produse|produs|servicii|serviciu|companii|companie|targ\w*|evenimente|eveniment|location|locatii|"
                       r"categorii|categorie|despre|about|contact|blog|noutati|stiri|echipa|team|galerie)(?:/|$)", re.I)
# A title that is a form / generic page, not a vacancy.
_FORM_TITLE = re.compile(r"^(?:formular\w*|proces(?:ul)?\s+de\b|(?:posturi|pozitii|joburi|locuri\s+de\s+munca|oportunitati)\s+(?:disponibile|vacante|deschise|libere)|open\s+positions|candidatur|aplic(?:are|a)\b|apply\b|application\s+form|trimite\s+cv|cv\b|alatura|"
                         r"fa\s+parte|despre\b|prezentare|echipa\b|contact\b|cariere\b|careers?\b|joburi\b|jobs\b|vezi\b|toate\b|"
                         r"reject\s+all|accept\b|am\s+inteles|descriere\b|detalii\b|citeste\b|read\s+more|setari|settings\b|cookie|"
                         r"aici\W*$|aplicati\b|descoperi\w*\s+mai|portofoliu\b|solutii\b|how\s+we\b|why\s+(?:join|us)\b|de\s+ce\b)")
_GERMAN_MARK = re.compile(r"\bm\s*/\s*w\s*/\s*d\b", re.I)
_AGENCY_WORDS = re.compile(
    r"\b(?:recrutare|recruitment|recruiting|staffing|human\s+resources|resurse\s+umane|headhunt\w*|manpower|workforce|"
    r"interim|intermediere|munca\s+temporara|temporary\s+work|outsourcing|personal\s+solutions|hr\s+(?:solutions|consulting|services))\b", re.I)

# Stopwords for a light language guess (enough to tell a Romanian/English job title from a German/Hungarian/French one).
_STOP = {
    "ro": {"si", "de", "la", "cu", "pentru", "in", "pe", "din", "un", "o", "sau", "care", "se", "al", "ale", "cel", "cea", "post", "angajam",
           "specialist", "operator", "muncitor", "sofer", "inginer", "vanzator", "responsabil", "lucrator", "magazin", "depozit"},
    "en": {"and", "the", "of", "for", "to", "in", "with", "a", "an", "manager", "engineer", "developer", "specialist", "assistant",
           "senior", "junior", "lead", "officer", "analyst", "sales", "support", "intern"},
    "hu": {"es", "egy", "a", "az", "munkatars", "vezeto", "szakember", "allas", "ber", "keresunk", "ugyfel"},
    "de": {"und", "der", "die", "das", "fur", "mit", "ein", "eine", "mitarbeiter", "stelle", "gesucht", "bei", "zur", "zum", "m/w/d"},
    "fr": {"et", "le", "la", "les", "pour", "avec", "un", "une", "poste", "recherche", "chez", "des", "du"},
}


# Job words that the hard filter's list (cleaning._JOB_WORDS) does not carry; used only for scoring, never to waive a hard rule.
_EXTRA_JOB_WORDS = re.compile(
    r"\b(?:conducator\w*|dispecer\w*|ingrijitor\w*|functionar\w*|transportator\w*|supraveghetor\w*|valet|angajat|sortator\w*|"
    r"agronom\w*|freight|forwarder|merchandiser|foreman|brutar\w*|desenator\w*|electromecanic\w*|ucenic\w*|tinichigiu|tipograf\w*|"
    r"ambalator\w*|confectioner|arhitect\w*|analist\w*|cumparator\w*|biolog|chimist|fotograf\w*|videograf\w*|tehnolog\w*|"
    r"officer|executive|associate|representative|coordinator|supervisor|technician|operator\w*|dispatcher|accountant|assistant|"
    r"specialist\w*|inspector|planner|buyer|trainer|stagiar\w*|ofiter\w*|ifronist\w*|ajutor|vanzari|vanzator\w*|gestionar(?:i)?|mecanic\w*|"
    r"colector\w*|architect|expert\w*|consilier\w*|macelar\w*|preparator\w*|tehnician\w*|profesor\w*|arhivar\w*|facilitator\w*|"
    r"engineer|analyst|infirmier\w*|manager\w*|inginer\w*|director\w*|consultant\w*|developer\w*|designer\w*|contabil\w*|economist\w*)\b")


# Cookie-banner / UI text that a scraper picked up instead of the real heading (the URL still names the vacancy).
_BANNER_TITLE = re.compile(r"^(?:(?:aplica|apply|candideaza)(?:\s+(?:acum|now|aici|online))?\W*$|afla\s+mai\s+mult|vezi\s+detalii|reject\s+all|accept\b|am\s+inteles|descriere\b|detalii\b|citeste\b|read\s+more|setari|settings\b|cookie)")
_SLUG_JUNK = re.compile(r"\b(?:formular|candidatur|aplic\w*|apply|cariere|careers?|contact|location|despre|cookie|trimite|toate|vezi)\b")


def repair_title(title: str, url: str) -> str | None:
    """A banner / UI string as the title, but a vacancy-like slug in the URL: the slug as the title (first letter capitalised).
    None when the title is fine or the slug is not good enough."""
    if not _BANNER_TITLE.match(cleaning.fold(title or "")):
        return None
    seg = (urlparse(url).path or "").rstrip("/").rsplit("/", 1)[-1]
    seg = re.sub(r"\.(?:html?|php|aspx?)$", "", seg, flags=re.I)
    seg = re.sub(r"[-_]+\d+$", "", seg)
    words = [w for w in re.split(r"[-_+ ]+", seg) if w]
    text = " ".join(words)
    f = cleaning.fold(text)
    if (len(words) < 2 and not has_job_word(f)) or len(text) < 8 or not re.search(r"[a-z]{3}", f) or _SLUG_JUNK.search(f):
        return None
    return text[:1].upper() + text[1:]


def has_job_word(folded_title: str) -> bool:
    return bool(cleaning._JOB_WORDS.search(folded_title) or _EXTRA_JOB_WORDS.search(folded_title))


def firm_incoherent(jobs: list[dict], min_jobs: int = 5, share: float = 0.8) -> bool:
    """A firm whose pages are (almost) all without a job word in the title and not on an ATS is not a list of vacancies: it is a
    catalogue, a set of venues or the site's own menu (FAQ, "Life at ...", departments). Needs several pages to judge."""
    if len(jobs) < min_jobs:
        return False
    bare = sum(1 for j in jobs if not has_job_word(cleaning.fold(str(j.get("title") or ""))) and not host_is_ats(str(j.get("url") or "")))
    return bare / len(jobs) >= share


# --- a firm whose "jobs" sit on somebody else's ATS tenant ---------------------------------------------------------------
_GENERIC_HOST = {"www", "jobs", "job", "careers", "career", "cariere", "myworkdayjobs", "workday", "boards", "apply", "external", "api",
                 "greenhouse", "lever", "workable", "recruitee", "smartrecruiters", "personio", "ashbyhq", "teamtailor", "join", "com", "eu", "ro"}
_NAME_STOP = {"romania", "group", "international", "services", "solutions", "software", "technologies", "consulting", "holding", "systems"}


def _name_tokens(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", cleaning.fold(text or "")) if len(w) >= 4 and w not in _NAME_STOP}


def ats_tenant(url: str) -> frozenset[str]:
    """The tokens that name the employer on an ATS URL: ``genpact`` for genpact.wd108.myworkdayjobs.com, ``acme`` for boards.greenhouse.io/acme."""
    u = urlparse(url)
    labels = [x for x in (u.netloc or "").lower().split(".") if x]
    if (u.netloc or "").lower().endswith("myworkdayjobs.com"):
        return frozenset(labels[:1])
    toks = {x for x in labels if len(x) >= 3 and x not in _GENERIC_HOST and not re.fullmatch(r"wd\d+", x)}
    seg = (u.path or "").strip("/").split("/", 1)[0].lower()
    if len(seg) >= 3 and seg not in _GENERIC_HOST:   # apply.workable.com/j/ABC123 names no employer: "j" is not a tenant
        toks.add(seg)
    return frozenset(toks)


def foreign_tenant_firm(jobs: list[dict], company: str, website: str | None, employees: int | None, min_jobs: int = 10) -> bool:
    """True when most of a firm's jobs sit on one ATS tenant that is not named like the firm (nor like its website) and the firm is too
    small to have that many vacancies (more jobs than employees): the careers link of a site that points at another employer.
    Needs the head-count; without it nothing is judged."""
    if employees is None:
        return False
    ats = [j for j in jobs if host_is_ats(str(j.get("url") or ""))]
    if len(ats) < min_jobs or len(ats) <= employees:
        return False
    tenants = {ats_tenant(str(j["url"])) for j in ats}
    if len(tenants) != 1:
        return False
    tenant = next(iter(tenants))
    if not tenant:                       # the URL does not name the employer (workable /j/<id>): nothing to compare
        return False
    host = urlparse(website or "").netloc.lower() or (website or "").lower()
    names = _name_tokens(company) | _name_tokens(host.replace("www.", "").split(".")[0])
    return not any(a.startswith(b) or b.startswith(a) for a in tenant for b in names)


def host_is_official(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS)


def host_is_ats(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(host == h or host.endswith("." + h) for h in ATS_HOSTS)


def guess_language(text: str) -> str | None:
    """'ro' / 'en' / 'hu' / 'de' / 'fr' when at least two stopwords agree and clearly lead, else None (do not guess)."""
    words = re.findall(r"[a-z/]+", cleaning.fold(text))
    if len(words) < 3:
        return None
    hits = {lang: sum(1 for w in words if w in sw) for lang, sw in _STOP.items()}
    best = max(hits, key=hits.get)
    ranked = sorted(hits.values(), reverse=True)
    if ranked[0] >= 2 and ranked[0] > ranked[1]:
        return best
    return None


def is_agency(company: str) -> bool:
    return bool(_AGENCY_WORDS.search(cleaning.fold(company or "")))


def _slug_overlap(title_folded: str, url: str) -> float:
    """Share of the title's words (4+ letters) that appear in the last path segment: the page is about that very title."""
    seg = re.sub(r"[^a-z0-9]+", " ", cleaning.fold((urlparse(url).path or "/").rstrip("/").rsplit("/", 1)[-1]))
    toks = [w for w in re.split(r"[^a-z0-9]+", title_folded) if len(w) >= 4]
    if not toks:
        return 0.0
    return sum(1 for w in toks if w in seg) / len(toks)


def score(job: dict) -> tuple[float, list[str]]:
    """Confidence in [0, 1] that ``job`` (already in the standard model) is a real current Romanian job, with the reasons."""
    s, why = 0.55, []

    def add(delta: float, reason: str) -> None:
        nonlocal s
        s += delta
        why.append(f"{'+' if delta >= 0 else ''}{delta:.2f} {reason}")

    title = str(job.get("title") or "")
    url = str(job.get("url") or "")
    f = cleaning.fold(title)
    words = f.split()
    has_word = has_job_word(f)
    ats = host_is_ats(url)
    if ats:
        add(0.25, "ats-host")
    elif host_is_official(url):
        add(0.25, "official-source")
    if has_word:
        add(0.15, "job-word-in-title")
    elif not ats and not host_is_official(url):
        add(-0.05, "no-job-word")
    path = urlparse(url).path or ""
    hub_m = _HUB_PATH.search(path)
    hub = bool(hub_m) and not _JOB_PATH.search(path, hub_m.end() - 1)  # /companie/cariere/<post> is a vacancy
    if hub:
        add(-0.4, "non-job-section-in-url")         # /oferte/, /produse/, /companii/, /location/...: a page about something else
    elif _JOB_PATH.search(path):
        add(0.1, "job-like-url")
    if _FORM_TITLE.match(f):
        add(-0.6, "form-or-generic-title")          # a form / banner / generic heading is never a vacancy, whatever the URL says
    elif not hub and _slug_overlap(f, url) >= 0.6:
        add(0.15, "title-matches-url")
    locs = [x for x in job.get("location") or [] if x and cleaning.fold(str(x)) != "romania"]
    if locs:
        add(0.1, "specific-location")
    if job.get("salary") or job.get("workmode"):
        add(0.05, "salary-or-workmode")
    if len(title) > 90:
        add(-0.1, "long-title")
    if len(words) > 12:
        add(-0.1, "many-words")
    lang = "de" if _GERMAN_MARK.search(title) else guess_language(title)
    if lang in ("hu", "de", "fr"):
        add(-0.2, f"title-language-{lang}")
    if is_agency(str(job.get("company") or "")):
        add(-0.1, "agency")
    return max(0.0, min(1.0, round(s, 2))), why


def verdict(sc: float) -> str:
    return "publish" if sc >= PUBLISH_AT else ("quarantine" if sc >= REJECT_BELOW else "reject")


_NOISE = re.compile(r"\b(?:m\s*/\s*f(?:\s*/\s*d)?|f\s*/\s*m|m\s*/\s*w\s*/\s*d|\(?\s*m\s*/\s*f\s*\)?|nou|urgent|angajam\w*|"
                    r"remote|hybrid|hibrid|full[\s-]?time|part[\s-]?time)\b")


def logical_key(job: dict) -> tuple[str, str, str]:
    """(cif, normalised title, first locality): two URLs with the same key are the same vacancy listed twice."""
    t = _NOISE.sub(" ", cleaning.fold(str(job.get("title") or "")))
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    locs = [cleaning.fold(str(x)) for x in job.get("location") or [] if x]
    locs = [x for x in locs if x != "romania"]
    return (str(job.get("cif")), t, locs[0] if locs else "")


def _pref(job: dict) -> tuple:
    url = str(job.get("url") or "")
    return (0 if host_is_ats(url) else 1, 1 if "?" in url else 0, len(url), url)


def dedupe(jobs: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """One job per logical key; the preferred URL is the ATS one, then a URL without a query string, then the shortest.
    Returns (kept jobs in the original order, {dropped url: kept url})."""
    best: dict[tuple, dict] = {}
    for j in jobs:
        k = logical_key(j)
        if k[1] and (k not in best or _pref(j) < _pref(best[k])):
            best[k] = j
    kept_urls = {j["url"] for j in best.values()}
    dropped: dict[str, str] = {}
    out = []
    for j in jobs:
        k = logical_key(j)
        if not k[1]:
            out.append(j)
        elif j["url"] in kept_urls:
            out.append(j)
        else:
            dropped[j["url"]] = best[k]["url"]
    return out, dropped
