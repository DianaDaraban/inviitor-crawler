"""Regression tests born from the first real canary (2026-12-04).

1. The package must import in a workflow that installs nothing (exclusion.yml has no `requests`): that broke the first three
   [scoate-firma] issues.
2. The exclusion tool must work end to end in such an environment.
3. The tenant check must catch the real case (178 Genpact jobs published under a radio station) and spare a firm on its own ATS.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# a python that cannot import requests, whatever is installed on this machine
NO_REQUESTS = "import sys; sys.modules['requests'] = None; sys.path.insert(0, %r); "


def _run(code: str, *args: str, cwd: Path = ROOT):
    return subprocess.run([sys.executable, "-I", "-c", code, *args], capture_output=True, text=True, cwd=cwd, encoding="utf-8")


def test_package_imports_without_requests():
    r = _run(NO_REQUESTS % str(ROOT) + "import scraper, scraper.exclusions, scraper.sandbox; print('ok')")
    assert r.returncode == 0, r.stderr
    assert "ok" in r.stdout


def test_sandbox_still_guards_urllib_without_requests():
    code = NO_REQUESTS % str(ROOT) + (
        "import os, urllib.request; os.environ['CRAWLER_SANDBOX']='true'; import scraper\n"
        "from scraper.sandbox import SandboxError\n"
        "try:\n"
        "    urllib.request.urlopen(urllib.request.Request('https://api.peviitor.ro/v1/x', data=b'{}', method='POST'))\n"
        "except SandboxError:\n"
        "    print('refused')\n")
    r = _run(code)
    assert "refused" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("title, assoc, expect_code", [
    ("[scoate-firma] 39486713", "COLLABORATOR", 0),
    ("[scoate-firma] 17838541", "OWNER", 0),
    ("[scoate-firma] 44515629", "MEMBER", 0),
])
def test_exclusion_tool_runs_without_requests(tmp_path, title, assoc, expect_code):
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    code = NO_REQUESTS % str(ROOT) + (
        "import runpy; sys.argv = ['apply_exclusion.py', '--ledger', %r, '--title', %r, '--body', 'plasament', "
        "'--by', 'TheTatu13', '--assoc', %r, '--issue', '99']; runpy.run_path(%r, run_name='__main__')"
        % (str(ledger), title, assoc, str(ROOT / "tools" / "apply_exclusion.py")))
    r = _run(code)
    assert r.returncode == expect_code, r.stdout + r.stderr
    data = json.loads((ledger / "exclusions.json").read_text(encoding="utf-8"))
    assert title.split()[-1] in data["firms"]


def test_exclusion_refused_for_a_stranger(tmp_path):
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    code = NO_REQUESTS % str(ROOT) + (
        "import runpy; sys.argv = ['apply_exclusion.py', '--ledger', %r, '--title', '[scoate-firma] 111', '--by', 'rando', "
        "'--assoc', 'NONE', '--issue', '98']; runpy.run_path(%r, run_name='__main__')" % (str(ledger), str(ROOT / "tools" / "apply_exclusion.py")))
    r = _run(code)
    assert r.returncode != 0
    p = ledger / "exclusions.json"
    assert not p.exists() or "111" not in json.loads(p.read_text(encoding="utf-8")).get("firms", {})


def _genpact(n):
    return [{"url": f"https://genpact.wd108.myworkdayjobs.com/External_Careers/job/6102-G-Romania-Cluj/Role-{i}_R{i}",
             "title": f"Sr Associate {i}", "company": "RADIO HIT FM S.R.L."} for i in range(n)]


def test_tenant_mismatch_catches_the_radio_station():
    from scraper import jobscore
    assert jobscore.foreign_tenant_firm(_genpact(178), "RADIO HIT FM S.R.L.", "https://radiohit.ro", 12) is True


def test_tenant_mismatch_spares_a_firm_on_its_own_ats():
    from scraper import jobscore
    jobs = _genpact(178)
    assert jobscore.foreign_tenant_firm(jobs, "GENPACT ROMANIA S.R.L.", "https://genpact.com", 9000) is False


def test_tenant_mismatch_needs_headcount_and_volume():
    from scraper import jobscore
    assert jobscore.foreign_tenant_firm(_genpact(178), "RADIO HIT FM S.R.L.", "https://radiohit.ro", None) is False
    assert jobscore.foreign_tenant_firm(_genpact(5), "RADIO HIT FM S.R.L.", "https://radiohit.ro", 12) is False
    # more vacancies than the firm has employees is the trigger; a big firm with the same tenant is left alone
    assert jobscore.foreign_tenant_firm(_genpact(50), "RADIO HIT FM S.R.L.", "https://radiohit.ro", 500) is False


@pytest.mark.parametrize("workflow", sorted((ROOT / ".github" / "workflows").glob("*.yml")))
def test_every_python_entry_point_of_a_light_workflow_imports_without_requests(workflow):
    """A workflow that never runs pip install must not call a python entry point that needs third-party packages."""
    text = workflow.read_text(encoding="utf-8")
    if "pip install" in text or "requirements" in text:
        pytest.skip("installs its dependencies")
    if "python " not in text:
        pytest.skip("no python")
    # the light workflows only call tools/*.py: each of them must at least import with requests blocked
    import re
    for tool in sorted(set(re.findall(r"python (tools/[\w./-]+\.py)", text))):
        r = _run(NO_REQUESTS % str(ROOT) + "import runpy, sys; sys.argv=[%r, '--help']; runpy.run_path(%r, run_name='__main__')"
                 % (tool, str(ROOT / tool)))
        assert "ModuleNotFoundError" not in r.stderr, f"{workflow.name}: {tool}: {r.stderr[-300:]}"


def test_every_workflow_dispatched_by_another_exists_and_can_be_dispatched():
    """exclusion.yml called `gh workflow run site.yml` after site.yml was removed: the three issues ended red."""
    import re
    wf = ROOT / ".github" / "workflows"
    for f in sorted(wf.glob("*.yml")):
        for target in re.findall(r"gh workflow run ([\w.-]+\.yml)", f.read_text(encoding="utf-8")):
            p = wf / target
            assert p.exists(), f"{f.name} dispatches {target}, which does not exist"
            assert "workflow_dispatch" in p.read_text(encoding="utf-8"), f"{target} has no workflow_dispatch trigger"

def test_next_slice_does_not_depend_on_reading_a_variable_with_the_workflow_token():
    """`gh variable get` with the workflow token returns nothing, so the old check never paused anything: the pause lives in the gate."""
    text = (ROOT / ".github" / "workflows" / "crawler-run.yml").read_text(encoding="utf-8")
    assert "gh variable get" not in text
    assert 'vars.CRAWLER_PAUSE }}" = "true"' in text            # the gate at the start of every run
    nxt = text.split("- name: Next slice")[1].split("- name: Fail the job")[0]
    assert "steps.gate.outputs.go == 'true'" in nxt              # a paused run never chains
    assert "inputs.canary == ''" in nxt                          # a canary never chains