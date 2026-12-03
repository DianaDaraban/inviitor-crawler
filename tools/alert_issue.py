"""Open (or update) ONE GitHub issue when a publish run raised alerts: caps hit, a firm that jumped 5x or fell to zero, ...

    python tools/alert_issue.py --alerts pub_repo/alerts.json --repo owner/name

One open issue labelled ``crawler-alert`` at a time: a new alert becomes a comment on it, so a noisy week stays one thread.
Needs ``GH_TOKEN`` and ``issues: write``. Does nothing when the file is missing or empty.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

LABEL = "crawler-alert"
HELP = {
    "cap_upserts": "limita de joburi trimise intr-o rulare a fost atinsa; restul se trimit la rularea urmatoare",
    "cap_new_firms": "limita de firme noi intr-o rulare a fost atinsa",
    "suspect_spike": "o firma are de 5x mai multe joburi decat de obicei: nu s-au publicat joburile noi (de verificat reteta)",
    "purge_aborted": "filtrele resping prea multe dintre joburile publicate (peste plafon): nu s-a sters nimic; verifica daca e o regula gresita sau o curatare reala, apoi ridica plafonul sau corecteaza regula",
    "suspect_zero": "o firma care avea joburi are acum zero: nu s-a sters nimic pentru ea (site schimbat sau reteta stricata)",
}


def render(alerts: list[dict]) -> str:
    counts = Counter(a.get("type", "?") for a in alerts)
    lines = ["Alerte la ultima rulare de publicare:", ""]
    for kind, n in counts.most_common():
        lines.append(f"- **{kind}** x{n}: {HELP.get(kind, '')}")
    lines += ["", "Detalii:", ""]
    for a in alerts[:30]:
        lines.append("- " + ", ".join(f"{k}={v}" for k, v in a.items()))
    lines += ["", "Nu se sterge si nu se publica nimic automat pentru firmele din alerte. Dupa verificare, inchide issue-ul."]
    return "\n".join(lines)


def gh(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--alerts", required=True)
    ap.add_argument("--repo", required=True)
    args = ap.parse_args(argv)
    path = Path(args.alerts)
    try:
        alerts = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except ValueError:
        alerts = []
    if not alerts:
        print("no alerts")
        return 0
    body = render(alerts)
    gh("label", "create", LABEL, "--repo", args.repo, "--color", "d93f0b", "--description", "alerta automata a crawlerului")
    found = gh("issue", "list", "--repo", args.repo, "--label", LABEL, "--state", "open", "--json", "number", "--limit", "1")
    existing = json.loads(found.stdout or "[]") if found.returncode == 0 else []
    if existing:
        out = gh("issue", "comment", str(existing[0]["number"]), "--repo", args.repo, "--body-file", "-", stdin=body)
    else:
        out = gh("issue", "create", "--repo", args.repo, "--title", "Alerta: inviitor-crawler a oprit ceva din siguranta",
                 "--label", LABEL, "--body-file", "-", stdin=body)
    print(out.stdout.strip() or out.stderr.strip())
    return 0 if out.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
