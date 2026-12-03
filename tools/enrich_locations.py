"""Dry-run location enrichment for an existing inviitor-crawler output file (read-only: only GET/POST reads, nothing is uploaded).

Jobs whose location is just the generic "România" are re-resolved:
* ANOFM jobs: the ANOFM rows of their CIF carry the address (county > municipality > locality) -> ``model.best_city``.
* Own-site jobs: the ad page's ``JobPosting`` JSON-LD ``addressLocality``, kept only if it is a Romanian locality.
Everything else in a job is left untouched. Polite client (robots.txt, per-host spacing, circuit breaker).

    py -m tools.enrich_locations IN.jsonl OUT.jsonl [--interval 3] [--workers 8]
"""
from __future__ import annotations

import argparse
import html as _html
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from scraper import jobs as J
from scraper import model as M
from scraper import net as N

GENERIC = "România"
_ANOFM_ID = re.compile(r"/job/(\d+)")


def jsonld_localities(page_html: str) -> list[str]:
    found = []
    for block in J._LD.findall(page_html or ""):
        try:
            data = json.loads(_html.unescape(block.strip()))
        except ValueError:
            continue
        for node in J._walk(data):
            kind = node.get("@type")
            if kind != "JobPosting" and not (isinstance(kind, list) and "JobPosting" in kind):
                continue
            locs = node.get("jobLocation") or []
            locs = locs if isinstance(locs, list) else [locs]
            for loc in locs:
                addr = (loc or {}).get("address") or {}
                if isinstance(addr, dict) and addr.get("addressLocality"):
                    found.append(str(addr["addressLocality"]).strip())
    return found


def resolve_own(net: N.Net, url: str) -> list[str] | None:
    try:
        page = net.get(url)
    except Exception:  # noqa: BLE001 - blocked / breaker / http error: leave the job as is
        return None
    places = [p for p in jsonld_localities(page) if p]
    valid = [p for p in dict.fromkeys(places) if M.validate_ro_locations([p]) != [GENERIC] or p.lower() in ("romania", "românia")]
    valid = [p for p in valid if p.lower() not in ("romania", "românia")]
    return M.validate_ro_locations(valid) if valid else None


def resolve_anofm(net: N.Net, cif: str) -> dict[str, str]:
    out = {}
    try:
        rows = M.anofm_rows(cif, net.post_json)
    except Exception:  # noqa: BLE001
        return out
    for row in rows:
        parts = [p.strip() for p in (row.get("address_locality_name") or "").split(">")]
        city = M.best_city(parts)
        if city and row.get("id"):
            out[str(row["id"])] = city
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--interval", type=float, default=3.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--own", action="store_true", help="also fetch own-site ad pages (JSON-LD; low yield, most sites have none)")
    a = ap.parse_args(argv)
    jobs = [json.loads(line) for line in open(a.src, encoding="utf-8") if line.strip()]
    net = N.Net(interval=a.interval, timeout=20, retries=1)
    todo = [j for j in jobs if j.get("location") == [GENERIC] and (a.own or "anofm.ro" in j["url"])]
    anofm = defaultdict(list); own = []
    for j in todo:
        (anofm[j["cif"]] if "anofm.ro" in j["url"] else own).append(j)
    stats = Counter(todo=len(todo), anofm_firms=len(anofm), own_jobs=len(own))
    with ThreadPoolExecutor(a.workers) as ex:
        a_res = dict(zip(anofm, ex.map(lambda c: resolve_anofm(net, c), anofm)))
        o_res = dict(zip((j["url"] for j in own), ex.map(lambda j: resolve_own(net, j["url"]), own)))
    for cif, group in anofm.items():
        for j in group:
            m = _ANOFM_ID.search(j["url"])
            city = a_res.get(cif, {}).get(m.group(1)) if m else None
            if city:
                j["location"] = [city]; stats["anofm_fixed"] += 1
    for j in own:
        loc = o_res.get(j["url"])
        if loc and loc != [GENERIC]:
            j["location"] = loc; stats["own_fixed"] += 1
    with open(a.dst, "w", encoding="utf-8", newline="\n") as fh:
        for j in jobs:
            fh.write(json.dumps(j, ensure_ascii=False) + "\n")
    stats["still_generic"] = sum(1 for j in jobs if j.get("location") == [GENERIC])
    stats.update({"net_" + k: v for k, v in net.stats.items()})
    print(dict(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
