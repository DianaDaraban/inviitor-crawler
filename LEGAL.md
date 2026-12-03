# Note legale (nu e sfat juridic)

Crawlerul citeste doar pagini publice de cariere ale firmelor din Romania si pagini publice ale ATS-urilor (API-uri publice de joburi).

- **robots.txt** (RFC 9309): respectat per gazda; un `Disallow` inseamna ca pagina nu se citeste. Un 5xx la robots.txt opreste gazda temporar, nu o deschide.
- **Politete**: cereri rare per gazda (pacing, retry cu backoff, circuit breaker), user agent clar `inviitor-crawler/... (volunteer project; github.com/peviitor-scrapers/inviitor-crawler)`, buget de cereri si de timp pe firma.
- **Ce se pastreaza**: titlu, link, firma (CIF), localitate, salariu/mod de lucru cand sunt afisate public. Nu se pastreaza date personale ale candidatilor si nu se intra in zone cu autentificare. Daca un anunt contine un nume sau un contact personal, nu se copiaza in camp.
- **Date despre persoane fizice**: firmele cu forma PFA/II/IF si firmele excluse prin ANAF/evidenta nu se publica; datele personale din anunturi cad sub GDPR chiar daca sunt publice (temei: interes legitim, scop limitat; vezi EDPB/CNIL despre scraping si CJUE C-762/19 despre baze de date).
- **Retragere**: o firma care cere sa nu mai fie listata se pune in lista de excluderi si joburile ei se sterg la urmatoarea publicare (`firm-excluded`); stergerile sunt arhivate si reversibile.
- **Sursa**: linkul fiecarui job duce la anuntul original; crawlerul nu inlocuieste pagina firmei.

Pentru un caz neclar (o firma care obiecteaza, un site cu termeni care interzic explicit citirea automata) decide un om, nu crawlerul. Consulta un jurist inainte de a extinde la date personale.
