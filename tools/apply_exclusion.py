"""Apply one "scoate firma / scoate jobul" issue to the ledger's exclusions.json.

    python tools/apply_exclusion.py --ledger pub_repo --title "$TITLE" --body "$BODY" --by someone --assoc OWNER --issue 12

Issue titles (the site's buttons fill them in)::

    [scoate-firma] 12345678          [reactiveaza-firma] 12345678
    [scoate-job] https://firma.ro/j  [reactiveaza-job] https://firma.ro/j

A line ``Motiv: ...`` in the body is stored as the reason. Only repository owners / members / collaborators are obeyed
(``--assoc``, GitHub's ``author_association``); everybody else gets a refusal. Prints one result line (the comment the
workflow posts) and exits 0 when applied, 3 when refused or invalid, 4 when there is nothing to do.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper import exclusions  # noqa: E402

TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
TITLE = re.compile(r"^\s*\[(scoate|reactiveaza)-(firma|job)\]\s+(\S+)\s*$", re.I)


def parse_title(title: str) -> tuple[str, str, str] | None:
    """(op, kind, key) or None when this is not an exclusion issue."""
    m = TITLE.match(title or "")
    if not m:
        return None
    return ("exclude" if m.group(1).lower() == "scoate" else "include"), ("firm" if m.group(2).lower() == "firma" else "job"), m.group(3)


def parse_reason(body: str) -> str:
    m = re.search(r"^\s*Motiv\s*:\s*(.+)$", body or "", re.I | re.M)
    return m.group(1).strip() if m else ""


def handle(ledger: Path, title: str, body: str, by: str, assoc: str, issue: int | None) -> tuple[int, str]:
    parsed = parse_title(title)
    if parsed is None:
        return 4, "Nu e o cerere de scoatere/reactivare."
    if assoc.upper() not in TRUSTED:
        return 3, f"Cererea vine de la @{by} (drepturi: {assoc or 'niciunul'}); doar proprietarii si colaboratorii repo-ului pot scoate firme sau joburi. Nu s-a schimbat nimic."
    op, kind, key = parsed
    path = ledger / "exclusions.json"
    data = exclusions.load(path)
    try:
        msg = exclusions.apply(data, op, kind, key, reason=parse_reason(body), by=by, issue=issue)
    except ValueError as exc:
        return 3, f"Cerere invalida: {exc}. Nu s-a schimbat nimic."
    exclusions.save(path, data)
    when = ("Joburile se sterg din peViitor la urmatoarea rulare de publicare (cel mult o ora); pagina se reconstruieste acum."
            if op == "exclude" else "Firma/jobul poate fi publicat din nou la urmatoarea rulare; joburile sterse se pot restaura cu `python -m scraper.restore`.")
    return 0, f"{msg}. {when}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--body", default="")
    ap.add_argument("--by", default="")
    ap.add_argument("--assoc", default="")
    ap.add_argument("--issue", type=int, default=None)
    a = ap.parse_args(argv)
    code, msg = handle(Path(a.ledger), a.title, a.body, a.by, a.assoc, a.issue)
    print(msg)
    return code


if __name__ == "__main__":
    sys.exit(main())
