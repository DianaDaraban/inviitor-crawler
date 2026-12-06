# QA_RULES.md — rules for jobs the crawler may publish

Read this before changing filters, recipes, extraction or upload code.

**Principle:** a job is sent to peViitor only if a person can open its URL and apply to **one concrete, real position
located in Romania**. When in doubt, do not publish. A missing job is cheap; a wrong job damages the site.

Every rule below needs a regression test. A change to a filter without a test is not accepted.

---

## 1. One URL = one concrete posting
1. Reject info, campaign, program, brand and "why us" pages (examples: "Studiu Dual", "Trainee Program",
   "Internship Experience", "Despre X ca angajator", "Oportunități de angajare", "Roluri disponibile").
2. Reject a page that lists several positions. Extract the individual links, never publish the listing itself as a job.
3. A page is a job only if it has JSON-LD `JobPosting`, **or** an apply button/form, **or** a requirements/responsibilities
   block. A title or slug that merely looks like a job is not enough (`scraper/jobs.py::confirm_ad`).
4. A learned recipe (`ad_link_regex`) is trusted only after a sample of its matches passes rule 3, URL by URL. A URL
   pattern alone proves nothing.
5. If more than 30% of a firm's sampled URLs fail rule 3, drop that firm's recipe and raise an alert.

Tests: info page -> rejected; listing page -> rejected; real ad with and without JSON-LD -> accepted.

## 2. Location is in Romania and is a real city
1. Take the location from the posting (JSON-LD `jobLocation`, address block), never from the firm's country.
2. If the posting names a non-Romanian country or a foreign city, reject it (`FOREIGN_LOCATION`). Never output
   "România" for it.
3. Ads written only in a foreign language (for example French) are rejected unless a Romanian city is present.
4. Recover a missing city from the title (`Agent vânzări (Suceava)`), the URL slug or JSON-LD. If it is still unknown,
   do not guess and do not publish; count the job in the report.
5. The country alone ("România") is not a city.

## 3. Foreign-country words in a title
1. Decide on **where the work is done**, not on words in the title.
2. Romanian city in the location + country/market word in the title ("Consultant vânzări piața Germania") -> keep.
3. Work abroad ("Sudor pentru Olanda") with no Romanian location -> reject (`FOREIGN_TITLE`).
4. Write every `FOREIGN_TITLE` rejection (title + URL) to the report so false positives can be audited.

## 4. Titles are clean
Strip dates, ids, "cod:", HTML entities (`R&amp;D` -> `R&D`) and extra whitespace. The title is only the job name.

## 5. Salary
1. A minimum of 1 RON or less is a placeholder, not a salary. Treat the salary as unknown and omit the whole range
   (`1-7300 RON brut`, `1 RON brut`, `1-2 RON net` must not be published).
2. Never publish a salary the source did not state.

## 6. Stored jobs are re-validated
`out/jobs.jsonl` keeps jobs across runs. When filters change, the next run re-applies them to the stored jobs, and
jobs that no longer pass are dropped (and closed once publishing is on). Test: store a job the current filter rejects,
run, assert it is dropped.

## 7. Publish filters must catch what the sample finds
The rejected-at-publish rate was 1.4% (22 of 1620), while a manual sample found many more bad jobs. After adding
a rule above, check the rejection count by reason and sample each reason for false positives.

## 8. Time budget
1. A firm that reaches `hard_timeout` with zero requests is a stuck worker, not a slow site: find the cause, and lower
   the cap when no request was made.
2. Firms with no jobs are re-checked rarely. The `none` method used ~90% of total time and produced 0 jobs.

## 9. Scheduled runs chain themselves
`crawler-run.yml` has an hourly cron and "Next slice" re-dispatches itself. Document how to stop it: repository variable
`CRAWLER_PAUSE=true`, or a STOP file on `run-state`. Forks keep the workflow disabled unless someone is testing.

## 10. Documentation matches the code
When behaviour changes, update README, CRAWLER.md and `ai/` in the same commit. Known contradictions to remove: README
says the crawler "writes nothing" while CRAWLER.md describes publishing; CRAWLER.md says vanished jobs are not deleted
while `_close_vanished` exists.

---

## Checklist for every run reviewed
1. `pip install -e ".[dev]"` and `pytest` is green.
2. Preview/sandbox only.
3. Sample at least 10 jobs per firm from `out/jobs.jsonl` and open the URLs.
4. For each: one concrete posting? Romanian city? clean title? plausible salary?
5. Count rejections by reason and read a sample of each reason.
6. One issue per broken rule, with the URL as evidence and a proposed regression test.
