"""peViitor job model exactly as the Brewtality 3:16 template builds it (api.peviitor.ro/v1).

Job: {url, title, company, cif (8 digits), location[], workmode, expirationdate?, date, status:"scraped"}.
ANOFM gives each CIF's public postings for free (no website needed).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from typing import Callable

API_BASE = "https://api.peviitor.ro/v1"
ANOFM_URL = "https://mediere.anofm.ro/api/entity/vw_public_job_posting"

ROMANIAN_CITIES = [
    'Bucharest', 'București', 'Bucuresti', 'Cluj-Napoca', 'Cluj Napoca', 'Timișoara', 'Timisoara', 'Iași', 'Iasi',
    'Brașov', 'Brasov', 'Constanța', 'Constanta', 'Craiova', 'Bacău', 'Sibiu', 'Târgu Mureș', 'Targu Mures', 'Oradea',
    'Baia Mare', 'Satu Mare', 'Ploiești', 'Ploiesti', 'Pitești', 'Pitesti', 'Arad', 'Galați', 'Galati', 'Brăila',
    'Braila', 'Drobeta-Turnu Severin', 'Râmnicu Vâlcea', 'Ramnicu Valcea', 'Buzău', 'Buzau', 'Botoșani', 'Botosani',
    'Zalău', 'Zalau', 'Hunedoara', 'Deva', 'Suceava', 'Bistrița', 'Bistrita', 'Tulcea', 'Călărași', 'Calarasi',
    'Giurgiu', 'Alba Iulia', 'Slatina', 'Piatra Neamț', 'Piatra Neamt', 'Roman', 'Dumbrăvița', 'Dumbravita',
    'Voluntari', 'Popești-Leordeni', 'Popesti-Leordeni', 'Chitila', 'Mogoșoaia', 'Mogosoaia', 'Otopeni', 'Dâmbovița',
    'Dambovita', 'Sighișoara', 'Sighisoara', 'Sovata', 'Reghin', 'Târnăveni', 'Tarnaveni',
]
_CITY_SET = {c.lower() for c in ROMANIAN_CITIES}


def _load_localities() -> list[str]:
    """All Romanian place names (GeoNames RO, CC BY 4.0, see data/NOTICE.md); empty list if the file is missing."""
    path = os.path.join(os.path.dirname(__file__), "data", "ro_localities.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return [n for n in json.load(fh) if isinstance(n, str)]
    except (OSError, ValueError):
        return []


_LOCALITIES = _load_localities()
_LOCALITY_SET = {n.lower() for n in _LOCALITIES}


def pad_cif(cif) -> str:
    """CIF as the 8-digit zero-padded string the job model expects."""
    return str(cif).zfill(8)


def validate_ro_locations(locations: list[str] | None) -> list[str]:
    """Keep 'România' and known Romanian cities; anything else is dropped. Falls back to ['România'] when nothing valid is left."""
    valid = []
    for loc in locations or []:
        lower = (loc or "").lower().strip()
        if lower in ("romania", "românia"):
            valid.append("România")
        elif lower in _CITY_SET or lower in _LOCALITY_SET:
            valid.append(loc.strip())
    return valid or ["România"]


def normalize_workmode(workmode: str | None) -> str | None:
    """'remote' if it says remote, 'on-site' if it mentions office/site, otherwise 'hybrid'; None when empty."""
    if not workmode:
        return None
    lower = workmode.lower()
    if "remote" in lower:
        return "remote"
    if "office" in lower or "on-site" in lower or "site" in lower:
        return "on-site"
    return "hybrid"


def iso_z(dt: datetime) -> str:
    """UTC ISO-8601 with milliseconds and a trailing Z."""
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def to_job_model(raw: dict, cif, company: str, now: datetime | None = None) -> dict:
    """``raw`` = {url,title,location?,workmode?,expirationdate?}. None-valued keys are dropped."""
    job = {
        "url": raw["url"], "title": raw["title"], "company": (company or "").strip().upper(), "cif": pad_cif(cif),
        "location": validate_ro_locations(raw.get("location")),
        "workmode": normalize_workmode(raw.get("workmode")),
        "salary": (str(raw["salary"]).strip() or None) if raw.get("salary") else None,
        "expirationdate": raw.get("expirationdate") or None,
        "date": iso_z(now or datetime.now(timezone.utc)), "status": "scraped",
    }
    return {k: v for k, v in job.items() if v is not None}


def from_legacy(job: dict) -> dict:
    """Own-site scraper output (jobs.py: job_title/job_link/city/remote) -> raw dict for ``to_job_model``."""
    remote = job.get("remote") or []
    raw = {"url": job["job_link"], "title": job["job_title"],
           "location": [job["city"]] if job.get("city") else None,
           "workmode": remote[0] if remote else None}
    if job.get("salary"):
        raw["salary"] = job["salary"]
    return raw


def anofm_rows(cif, post: Callable[[str, dict], dict]) -> list[dict]:
    """Raw ANOFM rows for one CIF (``post(url, json_body) -> dict`` is injected and throttled by the caller)."""
    body = {"current": 1, "rowCount": 250, "sort": {"created_at": "desc"}, "employer_tax_code": str(cif).lstrip("0") or "0"}
    return (post(ANOFM_URL, body) or {}).get("rows") or []


_PREFIXES = ("municipiul ", "orasul ", "oras ", "comuna ", "sectorul ", "judetul ")
_FOLDED_CITIES = {}
_AS_LISTED = {c.lower(): c for c in ROMANIAN_CITIES}


_COMMA_BELOW = "".join(chr(c) for c in (0x218, 0x219, 0x21a, 0x21b))  # correct Romanian s/t with comma below


def _spelling_score(name: str) -> int:
    """Prefer the standard spelling (comma-below diacritics) over cedilla or ASCII variants of the same place."""
    if any(ch in _COMMA_BELOW for ch in name):
        return 2
    return 0 if name.isascii() else 1


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()).strip()


def best_city(parts: list[str]) -> str:
    """Most specific part of an ANOFM address ('County > Municipiul X > X SECT 1') that is a city peViitor's model accepts.

    Bucharest sectors ('BUCURESTI SECT 1') count as Bucharest. Returns '' when no part is an accepted city
    (the model then falls back to 'Romania'); the contract only allows its list of cities."""
    if not _FOLDED_CITIES:
        for c in ROMANIAN_CITIES:
            _FOLDED_CITIES.setdefault(_fold(c), c)
        for c in _LOCALITIES:
            key = _fold(c)
            if key not in _FOLDED_CITIES or _spelling_score(c) > _spelling_score(_FOLDED_CITIES[key]):
                _FOLDED_CITIES[key] = c
    for part in reversed([p for p in parts if p]):
        if part.strip().lower() in _CITY_SET:  # already an accepted spelling: use the list's own casing
            return _AS_LISTED[part.strip().lower()]
        folded = _fold(part)
        for prefix in _PREFIXES:
            if folded.startswith(prefix):
                folded = folded[len(prefix):]
        if folded.startswith("bucuresti"):
            folded = "bucuresti"
        if folded in _FOLDED_CITIES:
            return _FOLDED_CITIES[folded]
    return ""


_ANOFM_WORKMODE = (("hibrid", "hybrid"), ("telemunc", "remote"), ("distan", "remote"), ("domiciliu", "remote"), ("sediu", "on-site"))


def _anofm_salary(row: dict) -> str | None:
    """'5000-7000 RON net' / '4325 RON brut' from the ANOFM minimum / maximum salary (None when the ad states none)."""
    try:
        lo, hi = float(row.get("minimum_salary") or 0), float(row.get("maximum_salary") or 0)
    except (TypeError, ValueError):
        return None
    if not 100 <= lo <= 200000:                       # ANOFM stores 1 (or 0) when the ad does not name a pay: that is no salary
        return None
    hi = hi if lo <= hi <= 200000 else lo
    amount = f"{lo:.0f}" if hi == lo else f"{lo:.0f}-{hi:.0f}"
    kind = {"gross": " brut", "net": " net"}.get(str(row.get("salary_type") or "").lower(), "")
    return f"{amount} RON{kind}"


def parse_anofm(data: dict, today=None) -> list[dict]:
    """ANOFM response rows -> raw jobs (url, title, city via `best_city`, expiry, salary, work mode). An ad whose expiry
    date has passed is not a vacancy any more: it is left out."""
    out = []
    today = (today or datetime.now(timezone.utc).date()).isoformat()
    for row in (data or {}).get("rows") or []:
        expiry = str(row.get("job_expiry_date") or "")[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", expiry) and expiry < today:
            continue
        parts = [p.strip() for p in (row.get("address_locality_name") or "").split(">")]
        location = best_city(parts)
        job_id = row.get("id")
        if not job_id or not row.get("occupation"):
            continue
        job = {"url": f"https://mediere.anofm.ro/app/module/mediere/job/{job_id}",
               "title": row["occupation"], "location": [location] if location else None}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", expiry):
            job["expirationdate"] = f"{expiry}T23:59:59.000Z"
        if _anofm_salary(row):
            job["salary"] = _anofm_salary(row)
        regime = _fold(str(row.get("work_regime_name") or ""))
        mode = next((w for k, w in _ANOFM_WORKMODE if k in regime), None)
        if mode:
            job["workmode"] = mode
        out.append(job)
    return out


def search_anofm(cif, post: Callable[[str, dict], dict]) -> list[dict]:
    """All ANOFM jobs of one CIF."""
    return parse_anofm({"rows": anofm_rows(cif, post)})


# --- website discovery: the firm's own mail domain from ANOFM contact_email, verified on its homepage ---
FREE_MAIL = {"gmail.com", "yahoo.com", "yahoo.ro", "yahoo.co.uk", "hotmail.com", "hotmail.co.uk", "outlook.com", "live.com",
             "icloud.com", "me.com", "mail.com", "mail.ru", "gmx.com", "gmx.net", "protonmail.com", "proton.me", "zoho.com",
             "aol.com", "k.ro", "email.ro", "clicknet.ro", "upcmail.ro", "rdslink.ro", "xnet.ro", "gmail.ro", "mailinator.com"}
_LEGAL = {"srl", "sa", "sc", "snc", "scs", "pfa", "ii", "if", "srld", "sra", "ra", "the", "com", "romania", "romanian", "group", "grup",
          "compania", "nationala", "societatea", "societate", "comercial", "comerciala", "filiala", "sucursala", "international"}


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def core_tokens(company: str) -> list[str]:
    """Distinctive words of a company name (no legal form), ascii, len >= 3."""
    return [t for t in re.findall(r"[a-z0-9]+", _ascii(company)) if t not in _LEGAL and len(t) >= 3]


def candidate_domains(rows: list[dict]) -> list[str]:
    """Own-domain candidates from ANOFM contact emails, most frequent first; free-mail domains excluded."""
    counts: dict[str, int] = {}
    for row in rows:
        for m in re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)", (row.get("contact_email") or "").lower()):
            if m not in FREE_MAIL:
                counts[m] = counts.get(m, 0) + 1
    return sorted(counts, key=lambda d: (-counts[d], d))



SUBPAGES = ("/contact", "/contact/", "/despre-noi", "/despre", "/termeni-si-conditii", "/politica-de-confidentialitate")


def _cif_with_context(text: str, cif: str) -> bool:
    """CIF written as 'CUI/CIF/C.U.I./Cod fiscal/RO' + number (a bare number anywhere proves nothing)."""
    return re.search(r"(?:cui|cif|c\.u\.i\.?|cod\s+(?:de\s+)?(?:identificare\s+)?fiscal|\bro)\s*[:.\-]?\s*(?:ro)?\s*0*" + re.escape(cif) + r"(?!\d)", text) is not None


def _cif_on_subpages(base_url: str, cif: str, get: Callable[[str], str]) -> bool:
    if not cif:
        return False
    for path in SUBPAGES:
        try:
            page = get(base_url.rstrip("/") + path)
        except Exception:  # noqa: BLE001 - a missing page is the normal case
            continue
        text = _ascii(re.sub(r"<[^>]+>", " ", page))
        if _cif_with_context(text, cif):
            return True
    return False



def verify_site(domain: str, company: str, get: Callable[[str], str], *, strict_cif: str | None = None) -> str | None:
    """Return ``https://domain`` only if the homepage loads AND belongs to the company.

    Normal mode (domain comes from the firm's own contact email): the domain label or the page text contains the
    company's distinctive name. Strict mode (``strict_cif`` given: the domain was only GUESSED from the name): the
    label proves nothing, so the page must show the full distinctive name AND either the firm's CIF or a Romanian
    signal (``.ro`` domain + 'romania' in the text)."""
    tokens = core_tokens(company)
    if not tokens:
        return None
    label = _ascii(domain.split(".")[0])
    full = " ".join(tokens)
    for host in (domain, "www." + domain):
        url = f"https://{host}"
        try:
            html = get(url)
        except Exception:  # noqa: BLE001
            continue
        text = _ascii(re.sub(r"<[^>]+>", " ", html))
        flat = re.sub(r"\s+", " ", text)
        if strict_cif is not None:
            cif = str(strict_cif).lstrip("0")
            named = full in flat or (len(tokens) > 1 and all(t in text for t in tokens))
            has_cif = bool(cif) and re.search(r"(?<!\d)(ro)?\s*" + re.escape(cif) + r"(?!\d)", text) is not None
            others = {n.lstrip("0") for n in re.findall(r"(?<![\w])(?:cui|cif|c\.u\.i\.?|ro)\s*:?\s*(\d{3,10})(?!\d)", text)}
            foreign_cif = bool(others) and cif not in others  # the page states another firm's CUI: same name, other firm
            if named and not foreign_cif and (has_cif or (domain.endswith(".ro") and "romania" in text)):
                return url
            if not foreign_cif and (named or any(t in label for t in tokens)):
                # the CIF is rarely on the homepage: Romanian sites state it on contact / terms / privacy pages
                if _cif_on_subpages(url, cif, get):
                    return url
            continue
        if any(t in label for t in tokens) or full in flat or (len(tokens) > 1 and all(t in text for t in tokens)):
            return url
    return None


def guess_domains(company: str, limit: int = 4) -> list[str]:
    """Plausible own domains from the distinctive name only (verified strictly before use)."""
    tokens = core_tokens(company)
    if not tokens:
        return []
    joined, dashed = "".join(tokens), "-".join(tokens)
    names = [joined] + ([dashed] if dashed != joined else []) + ([tokens[0]] if len(tokens) > 1 and len(tokens[0]) >= 5 else [])
    out = []
    for n in names:
        for tld in (".ro", ".com"):
            d = n + tld
            if d not in out:
                out.append(d)
    return out[:limit]


def guess_website(company: str, cif: str, get: Callable[[str], str], max_tries: int = 3) -> str | None:
    """Verified website guessed from the firm's name, else None."""
    for domain in guess_domains(company)[:max_tries]:
        site = verify_site(domain, company, get, strict_cif=cif)
        if site:
            return site
    return None


def discover_website(rows: list[dict], company: str, get: Callable[[str], str], max_tries: int = 2) -> str | None:
    """Verified website derived from the contact e-mail domains in the ANOFM rows, else None."""
    for domain in candidate_domains(rows)[:max_tries]:
        site = verify_site(domain, company, get)
        if site:
            return site
    return None


def city_from_title(title: str) -> str:
    """The city a title ends with ("Asistent Vanzari JYSK Borsa", "Operator depozit, Deva"), or ''. Needs capitals and a title that is
    longer than the place itself; the caller decides when a guess is safe (see go_live._infer_locations)."""
    words = str(title or "").strip().split()
    for n in (2, 1):
        if len(words) <= n:
            continue
        cand = " ".join(words[-n:]).strip(" ,.;:()[]-\u2013|/")
        if len(cand) >= 3 and cand[0].isupper():
            city = best_city([cand])
            if city:
                return city
    return ""


_EXPLICIT_CITY = re.compile(r"[(\[]\s*([^()\[\]]{3,40}?)\s*[)\]]\s*$|[,\u2013\u2014|]\s*([^,\u2013\u2014|]{3,40}?)\s*$|\s-\s([^-]{3,40}?)\s*$")


def explicit_city_from_title(title: str) -> str:
    """A city the title names on purpose: "Agent vanzari (Suceava)", "Operator depozit, Deva", "Sofer - Pitesti". Safe without
    other evidence because the author marked it as the place (QA_RULES 2.4)."""
    m = _EXPLICIT_CITY.search(str(title or "").strip())
    if not m:
        return ""
    cand = next(g for g in m.groups() if g).strip(" .;:")
    return best_city([cand]) if cand and cand[0].isupper() else ""


def city_from_slug(url: str) -> str:
    """The city a URL slug ends with (".../asistent-vanzari-jysk-borsa", ".../operator-depozit-deva-12345"), or ''."""
    from urllib.parse import urlsplit
    seg = urlsplit(str(url or "")).path.rstrip("/").rsplit("/", 1)[-1]
    words = [w for w in re.split(r"[-_]+", seg) if w]
    while words and re.fullmatch(r"\d+|[a-f0-9]{8,}", words[-1], re.I):
        words.pop()
    cased = [w.capitalize() for w in words]
    for n in (2, 1):                                       # "cluj-napoca" is one city, "vanzari-deva" is a word and a city
        if len(cased) > n:
            for joiner in ("-", " "):
                city = best_city([joiner.join(cased[-n:])])
                if city and len(city) >= 3:
                    return city
    return ""
