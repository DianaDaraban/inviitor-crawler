# inviitor-crawler

Scraper Python **multi-companie** pentru inviitor, derivat din Brewtality 3:16 (`scraper-py/`).
Stare: **doar local**, nepublicat. Nu exista repo GitHub, nu s-a facut push.

## Ce e gata

- `scraper/company_doc.py`: contractul documentului de companie, **11 campuri**:
  `id`, `company`, `brand`, `status`, `location[]`, `website[]`, `lastScraped`,
  `scraperFile`, `address[]`, `anafData[<un string JSON>]`, `existingJobsCount[<int>]`.
  - `id` = CIF cu zerouri in fata, **8 cifre** (`01559737`), aliniat cu flota.
    Documentele vechi Inviitor sunt nepadate (`1697454`) si produc duplicate.
  - `build_company_doc()` construieste documentul dintr-un record ANAF.
  - `validate_company_doc()` e strict: lipsa oricarui camp = invalid.
- `scraper/sources.py`: sursele de date.
  - **CUIScan** = detalii complete dupa CIF (umple documentul).
  - **CUIFirma** = cautare dupa nume (CIF/nume/status); nu poate umple singur un document.
  - Cautarea dupa nume accepta doar potrivire exacta, niciodata "primul rezultat".
  - CUI-ul intors de CUIScan trebuie sa fie cel cerut.
  - O sursa picata = firma sarita si raportata (`unavailable`), nu document pe jumatate.
  - `Throttle` intre cereri; lotul se opreste dupa N rezultate `unavailable` la rand.
  - Un singur incercari per sursa, fara retry (ca in `scraper.anaf`).
- Teste: `tests/test_company_doc.py` + `tests/test_sources.py` (131), fara retea.

## Ce NU e gata (blocat de raspunsurile lui Sebi)

1. Lista de CIF-uri de parcurs (sursa ei).
2. Sursa joburilor fiecarei firme.
3. Endpoint si autentificare pentru scrierea in Solr.
4. Codul `inviitor-ro-nodejs-scraper` (de portat).
5. Mod "multe firme" in `main.py` (template-ul e pe o singura firma, din `config/company.json`).
6. Limitele de rate si termenii CUIScan/CUIFirma pentru volume mari (de verificat).
7. Decizie `scraperFile`: numele vechi `konig-python-scraper` (ramas doar ca sa migram documentele vechi); flota pune URL-ul raw al yml-ului din repo.

## Reguli pana la publicare

- Dry-run implicit; nu suprascrie documentele create de scraperele per companie.
- La publicare: layout `multi` in `fleet.json`, CODEOWNERS comment-only, Dependabot.

## Test live (2026-11-13, 3 cereri CUIScan + 2 CUIFirma, pauza 3s)

- CUIScan: 3/3 ok (SOBIS 52200796, FARMEC SA 199150 -> id 00199150, Continental 1559737 -> id 01559737).
- CUIFirma: cautarea 'FARMEC SA' intoarce pe primul loc FARMEC SRL (radiata); potrivirea exacta alege corect 00199150.
- Gasit live: CUIScan da adrese 'MUNICIPIUL BUCURESTI' (majuscule, sedila); normalizate la 'Municipiul Bucuresti' (virgula dedesubt). Teste adaugate.
- Nu s-a scris nimic nicaieri (doar GET-uri de citire).

## Regula de ignorare

- O firma care nu indeplineste **minim o conditie** este ignorata (status `ignored`), cu motivul raportat. Conditiile: toate cele 10 campuri cerute prezente si corecte, iar `status` exact `activ` (firma inactiva/suspendata/radiata se ignora).
- `website` nu e conditie (poate fi gol).
- Site picat = `unavailable` (se reia mai tarziu), nu `ignored`: nu e o conditie nerespectata.
- CIF gresit / CUI nepotrivit = `invalid`, tot sarit.


## Rezultate teste de uzura (2026-11-13)

### F0 (inchisa)
- **Simulat, 100.000 firme** (+ intrari murdare si duplicate): 10,8 s, varf de memorie 124 MB,
  0 id-uri duplicate. Rezultate: 81.812 ok, 4.943 not_found, 5.106 unavailable, 8.139 ignored, 2 invalid;
  fara abort la blip-uri izolate.
- **Live, 25 firme din `fleet.json`** (pauza 3 s): 25/25 ok. p50 0,66 s, p95 ~6 s (cateva raspunsuri lente).
- **Gasit:** memoria creste liniar cu numarul de firme cand rezultatele se tin in RAM
  (`process_cifs`); rezolvat in F2 prin scriere in flux (`batch.py`).
- **Gasit live:** adrese de tip `Sat Recea Com. Varsolt` -> acum `Comuna Varsolt`
  (la fel `Mun.`/`Ors.`); `MUNICIPIUL BUCURESTI` cu sedila -> `Municipiul Bucuresti`.

### F2 (inchisa, cu rezerve)
Mod multi-firma: `py -m scraper.crawler --cifs lista.txt --out folder` (doar local, dry-run).
- **Test live:** 56 intrari (46 CIF-uri din flota + murdarii + duplicate), proces ucis dupa 45 s
  (15 firme facute), reluat: 15 sarite, 0 refacute, 0 pierdute, 46 documente unice, toate cu id pe 8 cifre
  si status activ; 'abc' si '12-34' raportate invalid.
- **Gasit 1:** CUIScan raspunde `400` pentru un CIF care nu trece verificarea (testat cu CIF `1`);
  era tratat ca sursa picata (retry la infinit, numarat spre abort). Acum = `not_found`, final.
- **Gasit 2:** `0001559737` nu era recunoscut ca `01559737` (firma ceruta de doua ori, document dublat).
  Acum zerourile in plus se elimina inainte de padding.
- **Rezerve:** testul a avut 46 de firme reale, nu 200 (nu avem lista); abortul la cadere de sursa
  e testat doar cu simulare; `existingJobsCount` e inca 0 (placeholder pana la F3/F4);
  liniile goale din lista sunt sarite, nu raportate.
- 343 teste unit trec.



## Faza 4, partea offline: reconciliere cu documentele existente (2026-11-13)

`scraper/reconcile.py` decide ce s-ar face cu fiecare firma fata de documentele deja existente
(doar planificare; nu citeste si nu scrie in Solr). Folosire:
`py -m scraper.crawler --cifs lista.txt --out folder --existing existente.jsonl` => `plan.jsonl` + `plan` in `report.json`.

Reguli, in ordine:
1. niciun document pentru acest CUI -> `create`
2. exista doar un document **nepadat** (`1697454`) -> `conflict_unpadded` (un `01697454` nou ar dubla firma)
3. mai multe documente cu acelasi id -> `review`
4. documentul existent nu are `scraperFile` -> `review` (proprietar necunoscut)
5. apartine altui scraper (flota scrie URL-ul workflow-ului) -> `skip_foreign` (nu se suprascrie niciodata)
6. al nostru / Inviitor, fara diferente -> `skip_unchanged` (`lastScraped` si `existingJobsCount` nu conteaza)
7. al nostru / Inviitor, cu diferente -> `update` + lista campurilor

**De decis cu Sebi:** documentele create de Inviitor (`inviitor-ro-nodejs-scraper`) sunt acum considerate
actualizabile (inviitor-crawler ii preia rolul). Daca nu, se scot din `DEFAULT_UPDATABLE`.

**Test de uzura F4 (simulat, nu pe Solr real):** 1.000 firme CUI pe 7 cifre, 6 situatii amestecate:
0 decizii diferite de adevarul-de-referinta, 0 documente straine care ar fi modificate, 0 dubluri create
peste documente nepadate, 0,09 s. Rezerva: adevarul-de-referinta l-am scris eu; lipseste testul pe un export real.
Pasii ramasi din F4 (scriere reala, citire inapoi) cer endpoint si autentificare Solr.



## Pipeline complet, dry-run (2026-11-13)

Fluxul, fiecare pas local si reluabil (`--out run_discovery`):
1. `--discover` : CUIFirma si CUIScan se completeaza (snowball). CUIFirma da `is_active`; CUIScan nu are status de incredere in cautare.
2. `--screen` : ANAF v9, 100 CUI/cerere, 1 cerere la 1,5 s. Porti: stare activa, nu inactiv fiscal, forma juridica de societate,
   nu PFA/II/IF/AF/PF (dupa nume), CAEN != 6420/6820 (`scraper/quality.py`). Scrie `screened.jsonl`, `cifs_screened.txt`.
3. `--financials` : CUIScan `financials` (nrAngajati, cifraAfaceri). Poarta: >= 1 salariat, cifra de afaceri > 0, bilant din ultimii 3 ani.
   O cerere / 60 s (limita CUIScan 100/ora/IP, bugetul e comun cu descoperirea). Scrie `financials.jsonl`, `cifs_final.txt`.
4. `--cifs run_discovery/cifs_final.txt --out run_docs` : documentul de firma (CUIScan `company`) + regula "doar active".

Regula de ordine: ANAF (ieftin) inaintea CUIScan (scump). `company` nu are salariatii; doar `financials`.
Descoperirea si verificarea de salariati impart bugetul CUIScan: nu rulează simultan.

Rezultat live (primul lot, 2.622 firme descoperite din 103 interogari):
- 2.308 trimise la ANAF (restul = deja radiate dupa CUIFirma), 496 trec (21%).
- Motive de picare: stare (radiate etc.) 1.454, forma juridica 584, PFA/II dupa nume 408, inactiv fiscal 260, CAEN 6420/6820 48.
- Salariati: in curs (1 cerere/minut), ~8 ore pentru 496 firme.

Decizii Mihai: prag >= 1 salariat; firmele fara joburi se scrapeaza oricum; CAEN 6420 si 6820 excluse; lent si sigur.
Ramas: endpoint Solr + schema job (Sebi), sursa de joburi (ATS + JobPosting + pagina de cariere), `website`.


## Joburi + publicare (2026-11-13), offline, 404 teste trecute

- `scraper/jobs.py`: parsere ATS (Greenhouse, Lever, Workable, Recruitee, SmartRecruiters, Personio), detectie ATS din paginile
  de cariere, `JobPosting` JSON-LD, gasire pagina de cariere, formatul fleet (`job_title`, `job_link`, `company`, `country`,
  `city`, `county`, `remote`). Linkul anuntului e obligatoriu: normalizat (https, fara tracking), nu poate fi pagina-lista
  (`/careers`), iar la `JobPosting` fara `url` se foloseste adresa paginii doar daca e pagina unui singur anunt.
- `scraper/publish.py`: `run_jobs` (joburi + verificare ca linkul raspunde < 400 + `existingJobsCount` real; firmele fara joburi
  raman cu `[0]`), `payloads_by_company` (forma POST a flotei), `send_jobs` (refuza fara `confirm=True` si variabile
  `DOMAIN/TOKEN_ROUTE/ADD_JOBS_ROUTE/EMAIL`; netestat pe API real).
- CLI: `--jobs DOCS_JSONL [--websites cif,website.csv]`.
- Format preluat din repo-urile flotei (based_scraper_py, scrapers.js): vezi `ats_common.py` acolo.
- Oprit manual: rularea live de noapte (descoperire + salariati) a fost oprita la cererea lui Mihai; `run_discovery/` pastreaza
  2.622 firme descoperite, 496 trecute de ANAF, 2 verificate la salariati.

Neverificat live: formele Workable/Recruitee/SmartRecruiters/Personio; sursa de `website`; endpointul real peViitor.

## Publicare in peViitor (2026-11-29, `scraper/go_live.py`)

Din 2026-11-29 inviitor-crawler scrie joburile in peViitor (nu mai e doar dry-run pentru joburi). Repo-ul e pe contul `TheTatu13` (mutat din organizatia `peviitor-scrapers` pe 2026-12-06, pana se decide cu peViitor unde sta).
- Cum: `python -m scraper.go_live --state <state> --ledger <folder>` (in Actions: pasul „Publish to peViitor" din `crawler-run.yml`, la fiecare felie).
  Foloseste `api.upsert_jobs` (POST /v1/scraper/jobs/upload/, fara cheie, ca scraperele Brewtality).
- Curatare la standard: company MAJUSCULE, CIF pe 8 cifre, locatia = localitate romaneasca exacta cu diacritice cu virgula (altfel `Romania`),
  workmode doar remote/on-site/hybrid, un job per URL, titlu fara HTML si max 200 caractere.
- Protectii (firma sarita si scrisa in log, nu se trimite nimic): are scraper in flota sau rezervare activa (lista din repo-ul evidentei; daca nu se
  poate citi, nu se publica nimic); peViitor are deja joburi pentru CIF cu URL-uri care nu sunt ale lui inviitor-crawler; interogarea API pica.
  API-ul raspunde 404 „No jobs for CIF" pentru o firma fara joburi: asta inseamna firma libera.
- Evidenta: branch-ul `publish-state` (publish_state.json = ce s-a publicat, publish_log.jsonl = fiecare trimitere).
- Oprire: variabila de repo `CRAWLER_PUBLISH=false` (opreste doar publicarea) sau `CRAWLER_PAUSE=true` (opreste tot).
- Documente de companie (decizia lui Mihai, 2026-11-29): inviitor-crawler creeaza si compania, ca din companie sa se ajunga la joburile ei (legatura = CIF: `company.id` = `job.cif`). Compania se face din cautarea lui inviitor-crawler: ANAF (nume, adresa, status) + site-ul gasit; una care exista deja in peViitor (GET /v1/company/?cif=) nu se suprascrie niciodata; firma inactiva sau cu document invalid nu se scrie (nici joburile ei). Oprire: `--no-companies`.
Joburile disparute de pe site sunt inchise de go_live (`_close_vanished`), dar doar cu dovada: raspuns sanatos de la ATS sau link mort vazut de doua ori la 24 h; la fel joburile pe care filtrele curente le resping (epurare, cu plafon de 10%). Regulile de calitate: `QA_RULES.md`.
- Neacoperit: titlurile ALL UPPER (49%, decizie pendinte cu Ale) raman cum sunt pe site.


## Curatare la radacina (2026-12-03, issue-urile QA #7-#19 ale lui ale23yfm)

Un singur modul, `scraper/cleaning.py`, folosit de `go_live.clean_job` (inainte de publicare) si de `jobs.confirm_ad` (cand se accepta o pagina ca anunt):
- **scraperFile** (#7) = linkul RAW al yml-ului din repo (`https://raw.githubusercontent.com/TheTatu13/inviitor-crawler/main/.github/workflows/crawler-run.yml`), nu linkul de repo / Actions (corectat dupa Diana; vechiul link ramane recunoscut ca al nostru si e migrat), ca la toate scraperele din flota. Numele vechi `konig-python-scraper` ramane recunoscut ca „al nostru" si e migrat de `reconcile`; documentele deja create se repara cu `python -m scraper.go_live --state ... --ledger ... --repair-companies`.
- **Titlu** (#17, #18, #19, #14): entitati HTML decodate (`F&amp;A` -> `F&A`), butoane lipite scoase („Aplica ->", „View role", „Vezi detalii"), salariul scos din titlu si pus in campul `salary` (`2250 EUR net`), workmode scos din titlu si pus in `workmode`, „Location: Cluj / Bihor County" taiat din titlu si pus in `location`, emoji decorative scoase. Salariul se citeste si de pe pagina anuntului (langa „salariu").
- **Nu e job** (#8, #10, #11, #12, #14, #16, #13): titlu = data, pret, antet „N locuri de munca gasite pentru ...", produs/specificatie, apartament, articol de blog, oferta de excursie; URL in `/products/`, `/blog/` etc.; pagina cu date structurate Product/Article/RealEstateListing sau cuvinte de magazin/blog/imobiliare. `confirm_ad` cere acum cel putin un cuvant „tare" de anunt (responsabilitati, cerinte, oferim, salariu...), nu doar „aplica"/„experienta".
- **Nu e in Romania** (#9, #15): tara/oras strain in titlu („pentru Olanda", „..., Franta"), in locatie sau in calea URL (`/locuri_de_munca/olanda/`), „work and travel", J-1, au pair.
- Verificat pe 4.294 de joburi reale din `run-state`: 314 respinse (tari straine, produse, apartamente, articole, antete, butoane), 78+ titluri curatate, fara pierderi pe firmele cu anunturi reale (ANOFM, Hidroserv „Concurs extern ... 09.12.2026" pastrate).
- Joburile deja publicate si acum respinse: `python -m scraper.go_live --state ... --ledger ... --purge-rejected [--preview]` (sterge doar URL-uri publicate de inviitor-crawler). Titluri/salariu/workmode mai bune pe joburi deja publicate: `--refresh`. Ambele sunt optionale, nu ruleaza singure.
- Filtre propuse si masurate pe starea reala (2026-12-04), **nu adaugate**: anomalie de volum pe firma (joburi > 2.5 x angajati) ar fi sters 202 joburi reale (Accace, Erbasu, Edurom: angajatii din ANAF nu reflecta grupul); joburi expirate (nicio inregistrare nu are `expirationdate`: nimic de filtrat; paginile ANOFM expirate le inchide verificarea de link); duplicate intre firme (11 grupuri, toate titluri generice ANOFM de la firme diferite: nu sunt duplicate); agentii de recrutare si descrieri generice (nu se pastreaza descrierea si standardul peViitor nu are camp pentru marcaj). Adaugat in schimb: titlurile de pagina de categorie (`Oferte de munca pentru ...`), 30 de titluri, 0 fals-pozitive.
- inviitor-crawler nu mai citeste nicio lista externa de evidenta (decizia lui Mihai, 2026-12-04): singura garda de proprietate e interogarea API (un CIF care are deja joburi cu alt URL decat cele publicate de noi se sare).

### Curatare automata (2026-12-03)
Go_live sterge singur, la fiecare rulare, joburile publicate de inviitor-crawler pe care curatarea le respinge acum (fara flag). O firma ramasa fara niciun job valid e logata ca `firm-excluded` si nu mai primeste nimic. Plafon de siguranta: daca o singura rulare ar sterge peste 10% din ce a publicat inviitor-crawler (si peste 50 de joburi), nu se sterge nimic si se logheaza `purge-aborted` (de obicei e o regula gresita). `--no-purge` opreste stergerea. Documentele de firma deja create nu se sterg automat (API-ul nu are stergere de firma): apar in log ca `firm-excluded`.

## Calitate si plase de siguranta (2026-12-03)

**Scor de incredere** (`scraper/jobscore.py`). Fiecare job curatat primeste un scor 0..1 (semnale: gazda ATS, cuvant de job in titlu, URL de anunt, potrivire titlu-URL, sectiune non-job in URL, titlu de formular/banner, limba, agentie). `< 0.45` = respins (`LOW_CONFIDENCE`); `0.45-0.75` = carantina (se numara in `quarantine.json` din ledger, dar se publica); `>= 0.75` = publicat. `CRAWLER_QUALITY_GATE=strict` (variabila de repo) tine in carantina si joburile din banda de mijloc (nu le sterge). Pragurile sunt o prima calibrare; se recalibreaza cu gold set-ul (vezi mai jos).

**Reguli la nivel de firma** (prind ce un filtru pe titlu nu vede): `INCOHERENT_FIRM` (cel putin 5 pagini, 80% fara cuvant de job si nu pe ATS: meniul unui site, un catalog, o lista de locatii), `MOSTLY_NONJOB_FIRM` (cel putin 8 pagini, 65% deja respinse ca non-job). Titlurile-banner ("Reject all", "Descriere completa", "Detalii rol") se repara din slug-ul URL-ului in loc sa se piarda anuntul.

**Duplicate**: acelasi post (firma + titlu normalizat + localitate) sub mai multe URL-uri se publica o singura data, cu URL-ul preferat (ATS, fara query, cel mai scurt). Cele deja publicate se retrag treptat (max 10% din ce e publicat pe rulare, doar daca URL-ul preferat e deja live), motiv `DUPLICATE_OF:<url>`.

**Plase de siguranta** (`scraper/safety.py`): `CRAWLER_PAUSE_PUBLISH=true` (nu scrie nimic), `CRAWLER_PAUSE_DELETE=true` (nu sterge nimic), plafoane pe rulare (joburi trimise, firme noi), carantina la salt de 5x sau cadere la zero a unei firme, joburi inchise doar la raspuns sanatos de la ATS sau link mort vazut de doua ori la 24 h, plafonul de 10% la epurare (alerta `purge_aborted` daca se depaseste). Fiecare stergere se arhiveaza in `deleted_jobs.jsonl` (ledger): `python -m scraper.restore --ledger pub_repo --run-id <id> [--cif ...] [--dry-run]` o anuleaza. Rulare de proba pe ~5% din firme: workflow_dispatch cu `canary=20` sau `--canary 20`.

**Alerte**: `tools/alert_issue.py` deschide (sau completeaza) UN singur issue cu eticheta `crawler-alert` cand o rulare a oprit ceva din siguranta. **Raport saptamanal**: `quality-weekly.yml` (luni) pune in summary cate joburi s-au trimis / sters / inchis si de ce.

**Gold set**: `python tools/goldset.py --jobs state_repo/out/jobs.jsonl --out gold.csv` scoate un esantion stratificat; completezi coloana `label` (`ok` / `bad`), apoi `python tools/eval_gold.py gold.csv --population gold.csv.population.json` arata precizia si recall-ul pentru fiecare prag si cel mai mic prag cu precizie >= 98%. Etichetarea e munca omului: pana atunci pragurile sunt estimari.

**Teste de regresie**: `tests/fixtures/qa/rows.jsonl` + `tests/test_qa_regression.py` tin randurile reale din issue-urile QA #8-#20; o schimbare de filtru care readuce unul dintre ele pica testul.

## Eficienta si acoperire (ce e activ, ce e oprit)

Activ in rularea programata:

- **ATS**: Greenhouse, Lever (US si EU: `jobs.eu.lever.co` -> `api.eu.lever.co`), Ashby (`api.ashbyhq.com/posting-api`),
  Workable, Recruitee, SmartRecruiters, Personio, Workday. Un feed ATS inlocuieste tot crawl-ul HTML al firmei.
- **Sitemap**: cand pagina principala nu are niciun link de cariere, se citeste `/sitemap.xml` (cel mult 1 index + 1 sub-sitemap,
  doar URL-uri de pe acelasi domeniu, `<loc>` citit cu regex, fara parser XML).
- **GET conditionat**: cache-ul de pagini (`state/cache`, pastrat intre rulari cu `actions/cache`) retine `ETag` /
  `Last-Modified`; dupa expirarea TTL (24h) pagina se reverifica si un `304` nu aduce corp si nu incarca site-ul
  (`net.not_modified` in raport). Intrarile mai vechi de 14 zile se sterg.

Oprit (se porneste explicit, nu e nevoie de el acum):

- **`--shard K/N`**: imparte firmele in N parti stabile (CRC32 pe CIF) pentru runneri paraleli. Folositi-l doar daca o felie
  de 6 ore nu mai ajunge; fiecare runner are propriul `--out`/`--schedule`.
- **Randare JavaScript**: `--no-render` in Actions (nu exista Chrome/Edge garantat); ruleaza doar local cu `CRAWLER_BROWSER`.
- **Filtrul LLM** pe zona de carantina (0.45-0.75): **neconstruit, intentionat**. Masurat pe 2.671 de randuri reale (2026-12-03):
  banda de mijloc avea 115 joburi (4,9%), din care 71 erau ANOFM (sursa oficiala, scor mic doar pentru ca titlurile nu au cuvant de job) si
  inca ~20 aveau titluri de ocupatie simple (Engineer, Architect, Colector...). Dupa corectiile deterministe (sursa oficiala `official-source`,
  mai multe cuvinte de ocupatie, text de link / antete respinse: „aici", „Portofoliu de solutii", „How We Work") banda are **24 de joburi (1%)**,
  iar 7 pagini fara rost au trecut in respinse. Un LLM ar costa o cheie de API, un prompt expus la text necontrolat de pe site-uri si ar decide
  ~1% din joburi: nu merita acum. Se reia daca banda creste peste ~5% dupa un ciclu nou. `--quality-gate strict` tine doar acolo anunturile nesigure.

## Scoate firma / scoate jobul

Pagina publica (GitHub Pages) nu mai e generata (depindea de lista de evidenta). Deschizi singur un issue cu titlul
`[scoate-firma] <CIF>` sau `[scoate-job] <link>` (poti scrie un rand `Motiv: ...` in text). Pentru a anula: acelasi titlu cu `[reactiveaza-firma]` / `[reactiveaza-job]`.

Ce se intampla (`.github/workflows/exclusion.yml`, `tools/apply_exclusion.py`):
- se executa **doar** daca autorul issue-ului e proprietar, membru sau colaborator al repo-ului; altfel primeste un comentariu
  de refuz si nu se schimba nimic. Textul issue-ului trece prin variabile de mediu, nu prin shell.
- cererea ajunge in `exclusions.json` pe branch-ul `publish-state`; issue-ul primeste un comentariu si se inchide; pagina se reconstruieste.
- la urmatoarea rulare de publicare (`go_live`), joburile excluse se sterg din peViitor (arhivate in `deleted_jobs.jsonl`, deci
  `python -m scraper.restore` le poate readuce) si nu se mai trimit niciodata. Nu conteaza plafonul de 10% al epurarii (e o decizie
  explicita); conteaza `CRAWLER_PAUSE_DELETE`. Documentul firmei din peViitor ramane (API-ul nu are stergere de firma), dar fara joburi.

## Punerea in productie si incheierea (2026-12-04)

Starea: codul e gata si testat (suita completa verde, inclusiv `tests/test_stress.py`: date corupte, 2500 de randuri aleatorii, 400 de firme x 6 joburi pe mai multe rulari, API care da 500, upload/delete care pica, toate comutatoarele, scriere atomica a ledgerului). Rularea in sandbox (`CRAWLER_SANDBOX=true`) nu face nicio scriere pe peViitor. **Workflow-ul `inviitor-crawler run` de pe org e inca oprit** si nimic nu s-a scris pe productie din aceasta versiune.

Ordinea, fiecare pas dupa o verificare a celui dinainte:

1. **Preview pe org** (nu scrie nimic): `inviitor-crawler run` > Run workflow cu `canary: 20`, dupa ce ai pus variabila de repo `CRAWLER_SANDBOX=true` (publisherul trece fortat pe `--preview`, orice cerere de scriere spre peViitor e refuzata). In `publish_log.jsonl` (ramura `publish-state`) se citesc `preview-purge` si `preview-*`.
2. **Canary real** (~5% din firme): stergi variabila `CRAWLER_SANDBOX`, rulezi cu `canary: 20` si `max_upserts: 100`. Verifici in peViitor cateva joburi publicate si cateva sterse; abia apoi mai departe.
3. **Toate firmele**: rulezi fara `canary`. Firmele noi intra cate 25 pe rulare (`MAX_NEW_FIRMS_PER_RUN`), deci intrarea e treptata. Epurarea sare automat daca ar sterge peste 10% din ce e publicat si peste 50 de joburi (`purge_aborted` in alerte).
4. **Cron-ul**: se reactiveaza workflow-ul abia dupa pasul 3.

Retragere, in orice moment:
- `CRAWLER_PAUSE_PUBLISH=true`: nu scrie nimic. `CRAWLER_PAUSE_DELETE=true`: nu sterge nimic.
- Tot ce a sters o rulare e in `deleted_jobs.jsonl` cu payload: `python -m scraper.restore --ledger <folder> --run-id <id> [--reason REJECTED] [--dry-run]`.
- O firma sau un job se scot definitiv cu un issue `[scoate-firma] CIF` / `[scoate-job] URL`.

Ce nu se poate verifica din afara productiei: issue-urile QA #7-#18 (ale23yfm) se inchid dupa pasul 2, cand datele live sunt curate, nu inainte.

## Audit pe 2 x 200 de joburi (2026-12-04): cat junk ajunge in peViitor

Metoda: din ce trece de filtre (1679 de joburi, 511 de firme) am tras 200 la intamplare si le-am judecat unul cate unul; dupa reparatii am tras alte 200 cu alt seed (esantion nou, netinut in calcul la reglaj).

| | junk clar | suspect (in plus) |
|---|---|---|
| esantionul 1, inainte de reparatii | 11 / 200 = 5,5% | 10 |
| esantionul 2, dupa reparatii (nou) | 4 / 200 = 2,0% | 7 (toate din 3 firme care plaseaza in strainatate) |

Scurgeri gasite si inchise: anunturi in strainatate cu destinatia in paranteza ("Zidar (Olanda) (m / f / nb)", 30 de joburi Silverhand), eticheta germana (m/w/d), anunturi "Closed" (Edurom), titluri de pagina de prezentare ("Descopera Medicover", "Date si cifre", "Job Opportunities"), firme care plaseaza oameni afara (regula MOSTLY_FOREIGN_FIRM: >= 8 randuri, >= 50% strainatate; raman anunturile cu `/romania/` in URL). Total pe setul curent: de la 1679 la 1616 joburi.

Ramase: Covebo, Eurolife Consulting si Intermann Work plaseaza oameni in Olanda / Europa / Franta (verificat pe site-urile lor), dar nimic din titlu sau URL nu o arata pe fiecare rand; se scot cu `[scoate-firma] <CIF>`. Mai ramas: titluri de articole cu nume de persoana ("... - Medicover Heartbeat"), titluri-sectiune ("Raftul cu experiente", "Figura profesional").

Plafon nou: o firma trimite cel mult 100 de joburi noi pe rulare (`MAX_JOBS_PER_FIRM_PER_RUN`, alerta `firm_batch_capped`), restul vine la rulările urmatoare. Inainte, o firma noua cu 400 de joburi plauzibile le trimitea pe toate intr-o rulare.

## Reguli QA aplicate in cod (2026-12-06, dupa `QA_RULES.md`)

- **Locatie (2.4-2.5):** un job cu doar „Romania” primeste orasul din titlu (`(Suceava)`, `, Deva`, `- Pitesti` fara alta dovada; coada titlului sau slug-ul URL doar pentru orase mari sau cand firma arata tiparul, 3+ locuri diferite). Ce ramane fara oras si nu e remote se respinge cu `NO_CITY` si apare numarat in raportul pe motive.
- **Titlu in alta tara (3.2-3.3):** „Consultant vanzari piata Germania” cu oras romanesc se pastreaza; fara oras romanesc se respinge. Destinatia in paranteze (`Zidar (Olanda)`), „pentru Olanda”, etichetele (m/w/d) si F/H raman respinse chiar cu oras de birou romanesc: agentiile de plasare listeaza un oras romanesc pentru munca in afara.
- **Titlu curat (4):** `cod: 1234`, `Ref. AB-77`, `#4411`, datele de la coada se scot din titlu.
- **Recipe (1.4-1.5):** un recipe invatat e verificat pe un esantion de pana la 5 URL-uri; daca mai mult de 30% nu trec proba de anunt, recipe-ul se arunca si firma primeste `recipe_drift`.
- **Joburi stocate (6):** `load_jobs` aplica filtrele curente la fiecare rulare pe tot `out/jobs.jsonl`; ce nu mai trece se inchide la publicare.
