#!/usr/bin/env python3
"""
01_ado_project.py — Create a new Azure DevOps project + area path + iteration path.

Target:  https://dev.azure.com/{ADO_ORG}/dmi-hf-data-platform
Process: Agile   |   VC: Git   |   Visibility: private (inherits from org)

What this script creates (idempotent — re-running is safe):
  1. Project 'dmi-hf-data-platform' (if not already present)
  2. Area path:      dmi-hf-data-platform\\Platform
  3. Iteration path: dmi-hf-data-platform\\Sprint 1  (2-week window starting
                     the next Monday, inclusive dates)
  4. Adds Sprint 1 to the default team's backlog iterations (so Boards shows it)

What it NEVER does:
  - DELETE anything
  - Modify existing projects (only checks for presence of the target)
  - Print PAT values

Usage (run from the workflow_automate/ folder):
  python3 scripts/01_ado_project.py               # dry-run (prints plan only)
  python3 scripts/01_ado_project.py --apply       # execute mutations

Flags:
  --apply            actually create resources (default: dry-run)
  --project NAME     override project name (default: dmi-hf-data-platform)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import urllib.parse
from pathlib import Path

# Path bootstrap: scripts/ root (for _common) + own dir (for legacy siblings).
_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here.parent))
sys.path.insert(0, str(_here))
from _common import (  # type: ignore  # noqa: E402
    load_env, require, http, ado_headers, print_plan, print_report,
)


# --------------------------------------------------------------------------- #
# ADO REST wrappers
# --------------------------------------------------------------------------- #
def ado_get(org: str, pat: str, path: str, api_version: str = "7.1") -> tuple[int, object]:
    sep = "&" if "?" in path else "?"
    url = f"https://dev.azure.com/{org}{path}{sep}api-version={api_version}"
    return http("GET", url, ado_headers(pat))


def ado_post(org: str, pat: str, path: str, body: dict, api_version: str = "7.1") -> tuple[int, object]:
    sep = "&" if "?" in path else "?"
    url = f"https://dev.azure.com/{org}{path}{sep}api-version={api_version}"
    return http("POST", url, ado_headers(pat), body=body)


def ado_patch(org: str, pat: str, path: str, body: dict, api_version: str = "7.1") -> tuple[int, object]:
    sep = "&" if "?" in path else "?"
    url = f"https://dev.azure.com/{org}{path}{sep}api-version={api_version}"
    return http("PATCH", url, ado_headers(pat), body=body)


def poll_operation(org: str, pat: str, op_url: str, timeout_s: int = 180) -> dict:
    """ADO project creation returns 202 with an operation; poll to completion."""
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        code, body = http("GET", op_url, ado_headers(pat))
        if isinstance(body, dict):
            last = body
            status = body.get("status")
            if status in ("succeeded", "failed", "cancelled"):
                return body
        time.sleep(3)
    return {"status": "timeout", "last": last}


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #
def _fail_on_network(code: int, body: object, url_hint: str) -> None:
    """Raise a loud, accurate error if HTTP code is 0 (network/proxy failure)."""
    if code == 0:
        raise RuntimeError(f"network/proxy failure calling {url_hint}: {body}")


def step_find_project(org: str, pat: str, name: str) -> dict | None:
    code, body = ado_get(org, pat, "/_apis/projects")
    _fail_on_network(code, body, f"https://dev.azure.com/{org}/_apis/projects")
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"list-projects HTTP {code}: {str(body)[:300]}")
    for p in body.get("value", []):
        if p.get("name", "").lower() == name.lower():
            return p
    return None


def step_find_agile_process(org: str, pat: str) -> dict | None:
    code, body = ado_get(org, pat, "/_apis/process/processes")
    _fail_on_network(code, body, f"https://dev.azure.com/{org}/_apis/process/processes")
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"list-processes HTTP {code}: {str(body)[:300]}")
    for p in body.get("value", []):
        if p.get("name", "").lower() == "agile":
            return p
    return None


def step_create_project(org: str, pat: str, name: str, process_id: str) -> dict:
    body = {
        "name": name,
        "description": ("DMI Housing Finance — AWS Data Platform (Redshift). "
                        "Source of truth: SOW v1. Tracked Epic→Feature→Story→Task "
                        "with SOW citations."),
        "visibility": "private",
        "capabilities": {
            "versioncontrol": {"sourceControlType": "Git"},
            "processTemplate": {"templateTypeId": process_id},
        },
    }
    code, resp = ado_post(org, pat, "/_apis/projects", body)
    if code not in (200, 202):
        raise RuntimeError(f"project create failed: HTTP {code} body={resp}")
    op_url = None
    if isinstance(resp, dict):
        op_url = resp.get("url") or resp.get("_links", {}).get("self", {}).get("href")
    if not op_url:
        raise RuntimeError(f"no operation URL in response: {resp}")
    # op URL already contains api-version; pass it straight through
    final = poll_operation(org, pat, op_url)
    return {"op_result": final}


def step_get_project(org: str, pat: str, name: str) -> dict:
    code, body = ado_get(org, pat, f"/_apis/projects/{name}")
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"get project failed: HTTP {code} {body}")
    return body


def step_create_area(org: str, pat: str, project: str, area_name: str) -> dict:
    # idempotent: if exists, return existing
    code, existing = ado_get(org, pat, f"/{project}/_apis/wit/classificationnodes/areas/{area_name}")
    if code == 200 and isinstance(existing, dict):
        return {"existed": True, "node": existing}
    code, resp = ado_post(org, pat, f"/{project}/_apis/wit/classificationnodes/areas",
                          {"name": area_name})
    if code not in (200, 201):
        raise RuntimeError(f"area create failed: HTTP {code} {resp}")
    return {"existed": False, "node": resp}


def step_create_iteration(org: str, pat: str, project: str, iter_name: str,
                          start: dt.date, end: dt.date) -> dict:
    code, existing = ado_get(org, pat, f"/{project}/_apis/wit/classificationnodes/iterations/{iter_name}")
    if code == 200 and isinstance(existing, dict):
        return {"existed": True, "node": existing}
    body = {
        "name": iter_name,
        "attributes": {
            "startDate": f"{start.isoformat()}T00:00:00Z",
            "finishDate": f"{end.isoformat()}T23:59:59Z",
        },
    }
    code, resp = ado_post(org, pat, f"/{project}/_apis/wit/classificationnodes/iterations",
                          body)
    if code not in (200, 201):
        raise RuntimeError(f"iteration create failed: HTTP {code} {resp}")
    return {"existed": False, "node": resp}


def step_add_iteration_to_team(org: str, pat: str, project: str, team: str,
                               iteration_id: str) -> dict:
    # URL-encode project + team (team name commonly contains a space)
    proj_q = urllib.parse.quote(project, safe="")
    team_q = urllib.parse.quote(team, safe="")
    # idempotent: check if already attached
    code, body = ado_get(org, pat,
                         f"/{proj_q}/{team_q}/_apis/work/teamsettings/iterations")
    if code == 200 and isinstance(body, dict):
        for it in body.get("value", []):
            if it.get("id") == iteration_id:
                return {"existed": True, "iteration": it}
    code, resp = ado_post(org, pat,
                          f"/{proj_q}/{team_q}/_apis/work/teamsettings/iterations",
                          {"id": iteration_id})
    if code not in (200, 201):
        return {"existed": False, "warning": f"attach failed HTTP {code}: {resp}"}
    return {"existed": False, "iteration": resp}


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def next_monday(today: dt.date) -> dt.date:
    days_ahead = (0 - today.weekday()) % 7 or 7
    return today + dt.timedelta(days=days_ahead)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="execute mutations")
    ap.add_argument("--project", default="dmi-hf-data-platform", help="project name")
    args = ap.parse_args()

    env = load_env(__file__)
    require(env, ["ADO_ORG", "ADO_PAT"])
    org = env["ADO_ORG"]
    pat = env["ADO_PAT"]

    project = args.project
    area = "Platform"
    iteration = "Sprint 1"
    today = dt.date.today()
    sprint_start = next_monday(today)
    sprint_end = sprint_start + dt.timedelta(days=13)  # 14-day inclusive window

    steps = [
        ("GET",    f"list existing projects in org '{org}' (read-only)"),
        ("GET",    "find Agile process template id (read-only)"),
        ("CREATE", f"project '{project}' (Agile, Git, private) — skipped if exists"),
        ("POLL",   "wait for project-create operation to complete"),
        ("GET",    f"fetch project id for '{project}' (read-only)"),
        ("CREATE", f"area path     '{project}\\{area}'     — skipped if exists"),
        ("CREATE", f"iteration     '{project}\\{iteration}' start={sprint_start} end={sprint_end}"),
        ("ATTACH", f"add iteration to default team '{project} Team' backlog"),
    ]
    print_plan("01_ado_project.py", steps)

    if not args.apply:
        print("\nDRY-RUN — no mutations performed. Re-run with --apply to execute.\n")
        return 0

    report: dict = {"ok": True, "org": org, "project": project,
                    "dry_run": False, "steps": []}

    try:
        # 1. Check if project exists
        existing = step_find_project(org, pat, project)
        if existing:
            report["steps"].append({"step": "find_project", "existed": True,
                                    "id": existing["id"]})
            project_id = existing["id"]
        else:
            # 2. Find Agile process
            agile = step_find_agile_process(org, pat)
            if not agile:
                raise RuntimeError("Agile process template not found in this org")
            report["steps"].append({"step": "find_agile_process",
                                    "process_id": agile["id"]})
            # 3. Create project
            created = step_create_project(org, pat, project, agile["id"])
            report["steps"].append({"step": "create_project", **created})
            op_status = created.get("op_result", {}).get("status")
            if op_status != "succeeded":
                raise RuntimeError(f"project create did not succeed: {created}")
            # Re-fetch to get id
            proj = step_get_project(org, pat, project)
            project_id = proj["id"]
            report["steps"].append({"step": "fetch_project_id", "id": project_id})

        # 4. Area path
        area_result = step_create_area(org, pat, project, area)
        report["steps"].append({"step": "create_area",
                                "path": f"{project}\\{area}",
                                **{k: v for k, v in area_result.items() if k != "node"},
                                "node_id": (area_result.get("node") or {}).get("id")})

        # 5. Iteration path
        iter_result = step_create_iteration(org, pat, project, iteration,
                                            sprint_start, sprint_end)
        node = iter_result.get("node") or {}
        report["steps"].append({"step": "create_iteration",
                                "path": f"{project}\\{iteration}",
                                "start": str(sprint_start),
                                "end": str(sprint_end),
                                **{k: v for k, v in iter_result.items() if k != "node"},
                                "node_id": node.get("identifier") or node.get("id")})

        # 6. Attach iteration to default team
        team = f"{project} Team"  # ADO default-team naming
        iteration_guid = node.get("identifier") or node.get("id")
        if iteration_guid:
            attach = step_add_iteration_to_team(org, pat, project, team, iteration_guid)
            report["steps"].append({"step": "attach_iteration_to_team",
                                    "team": team, **attach})
        else:
            report["steps"].append({"step": "attach_iteration_to_team",
                                    "skipped": "no iteration GUID returned"})

    except Exception as e:
        report["ok"] = False
        report["error"] = f"{type(e).__name__}: {e}"

    print_report(report)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
