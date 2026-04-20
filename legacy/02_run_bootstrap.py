#!/usr/bin/env python3
"""
02_run_bootstrap.py — one-shot bootstrap for Phase 1.3.

Picks up where 01_ado_project.py left off and completes everything else:

  A. ADO: retry default-team iteration attachment (Sprint 1)
  B. GitHub: commit scaffold to workflow-automate branch via Git Data API
  C. GitHub: switch default branch main → workflow-automate
  D. GitHub: apply branch protection to workflow-automate
  E. ADO: create Epic → Feature → Story → Task hierarchy from
        scripts/data/ado_hierarchy.py, with parent links, area path,
        iteration path, description, AC, tags.
  F. Emit a single JSON report with all IDs, URLs, and statuses.

Everything is IDEMPOTENT — re-running is safe:
  - Git refs: skip if already present
  - Default branch switch: skip if already workflow-automate
  - Branch protection: PUT is declarative (overwrites its own state)
  - ADO work items: skip if a work item with the same title already exists
        under the project (WIQL lookup)
  - ADO iteration attach: skip if already attached

Policy guardrails (cannot be bypassed):
  - No HTTP DELETE anywhere (enforced by _common.http())
  - No forks, deletions, or destructive rewrites
  - PATs never printed

Usage (run locally from workflow_automate/):
    python3 scripts/02_run_bootstrap.py               # dry-run (plan only)
    python3 scripts/02_run_bootstrap.py --apply       # execute mutations

Flags:
    --apply             execute mutations (default: dry-run)
    --project NAME      override ADO project (default: dmi-hf-data-platform)
    --only STAGE        run only one stage: ado-iter | gh-repo | gh-protect | ado-tree
                        (comma-separate for multiple)
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

# Path bootstrap: scripts/ root (for _common) + own dir (for legacy siblings).
_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here.parent))
sys.path.insert(0, str(_here))
from _common import (  # type: ignore  # noqa: E402
    load_env, require, http, ado_headers, gh_headers,
    print_plan, print_report,
)

# Load the declarative hierarchy manifest (legacy data/ alongside this script)
sys.path.insert(0, str(_here / "data"))
import ado_hierarchy  # type: ignore  # noqa: E402


# --------------------------------------------------------------------------- #
# ADO helpers
# --------------------------------------------------------------------------- #
def ado_url(org: str, path: str, api: str = "7.1") -> str:
    sep = "&" if "?" in path else "?"
    return f"https://dev.azure.com/{org}{path}{sep}api-version={api}"


def ado_get(org: str, pat: str, path: str, api: str = "7.1"):
    return http("GET", ado_url(org, path, api), ado_headers(pat))


def ado_post(org: str, pat: str, path: str, body, api: str = "7.1",
             content_type: str = "application/json"):
    h = dict(ado_headers(pat))
    h["Content-Type"] = content_type
    url = ado_url(org, path, api)
    # http() handles json-dumping for dicts; for patch docs we need a list-body,
    # which also json-dumps cleanly because http() does json.dumps on any body.
    return http("POST", url, h, body=body)


def ado_patch(org: str, pat: str, path: str, body, api: str = "7.1",
              content_type: str = "application/json-patch+json"):
    h = dict(ado_headers(pat))
    h["Content-Type"] = content_type
    return http("PATCH", ado_url(org, path, api), h, body=body)


def ado_find_item_by_title(org: str, pat: str, project: str, title: str,
                           item_type: str) -> int | None:
    """WIQL lookup — returns work-item ID if a matching item already exists."""
    wiql = {
        "query": (
            "Select [System.Id] From WorkItems "
            f"Where [System.TeamProject] = '{project}' "
            f"And [System.WorkItemType] = '{item_type}' "
            f"And [System.Title] = '{title.replace(chr(39), chr(39)*2)}'"
        )
    }
    code, body = ado_post(org, pat, f"/{project}/_apis/wit/wiql", wiql)
    if code == 200 and isinstance(body, dict):
        ids = [w.get("id") for w in body.get("workItems", []) if w.get("id")]
        if ids:
            return int(ids[0])
    return None


def ado_create_work_item(org: str, pat: str, project: str, item_type: str,
                         fields: list[dict]) -> dict:
    """POST a JSON-Patch doc to create a work item of the given type."""
    # URL-encode project + type (type names like 'User Story' have a space)
    proj_q = urllib.parse.quote(project, safe="")
    type_q = urllib.parse.quote(item_type, safe="")
    code, body = ado_post(org, pat,
                          f"/{proj_q}/_apis/wit/workitems/${type_q}",
                          fields,
                          content_type="application/json-patch+json")
    if code not in (200, 201):
        raise RuntimeError(f"create {item_type} failed: HTTP {code} body={body}")
    if not isinstance(body, dict):
        raise RuntimeError(f"create {item_type}: unexpected body: {body}")
    return body


def _field_op(op: str, path: str, value) -> dict:
    return {"op": op, "path": path, "value": value}


def _build_fields(item_type: str, node: dict, parent_url: str | None,
                  project: str, use_tags: bool = False) -> list[dict]:
    area = f"{project}\\Platform"
    iteration = f"{project}\\Sprint 1"

    title = node["title"]
    desc = node.get("description", "")
    sow_ref = node.get("sow_ref", "")
    tech_notes = node.get("tech_notes", "")
    labels: list[str] = list(node.get("labels", []))

    # Compose description HTML (ADO renders limited HTML in Description)
    html_desc = f"<p>{desc}</p>"
    if sow_ref:
        html_desc += f"<p><b>SOW citation:</b> {sow_ref}</p>"
    if tech_notes:
        html_desc += f"<p><b>Tech notes:</b> {tech_notes}</p>"
    if labels and not use_tags:
        # Embed labels in description when tags are disabled (e.g. due to
        # missing 'Create tag definition' permission — TF401289).
        html_desc += ("<p><b>Labels:</b> "
                      + ", ".join(labels) + "</p>")

    ops: list[dict] = [
        _field_op("add", "/fields/System.Title", title),
        _field_op("add", "/fields/System.AreaPath", area),
        _field_op("add", "/fields/System.IterationPath", iteration),
        _field_op("add", "/fields/System.Description", html_desc),
    ]

    # Gherkin AC → Microsoft.VSTS.Common.AcceptanceCriteria (HTML)
    ac = node.get("ac")
    if ac:
        ac_html = "<ul>" + "".join(f"<li>{line}</li>" for line in ac) + "</ul>"
        ops.append(_field_op("add",
                             "/fields/Microsoft.VSTS.Common.AcceptanceCriteria",
                             ac_html))

    # Tags only if explicitly enabled (requires 'Create tag definition' ACL).
    if labels and use_tags:
        ops.append(_field_op("add", "/fields/System.Tags", "; ".join(labels)))

    # DoD → append to description for Task-type items
    if item_type == "Task":
        dod_html = "<p><b>Definition of Done:</b></p><ul>"
        for d in ado_hierarchy.STANDARD_DOD:
            dod_html += f"<li>{d}</li>"
        dod_html += "</ul>"
        # append to description
        # (re-emit the whole description)
        for op in ops:
            if op["path"] == "/fields/System.Description":
                op["value"] += dod_html
                break

    # Parent link (Epic has none; Feature→Epic; Story→Feature; Task→Story)
    if parent_url:
        ops.append({
            "op": "add",
            "path": "/relations/-",
            "value": {
                "rel": "System.LinkTypes.Hierarchy-Reverse",
                "url": parent_url,
                "attributes": {"comment": "parent link"},
            },
        })

    return ops


def ado_ensure_item(org: str, pat: str, project: str, item_type: str,
                    node: dict, parent_url: str | None,
                    use_tags: bool = False) -> dict:
    """Idempotent: create if missing, else reuse existing."""
    existing_id = ado_find_item_by_title(org, pat, project, node["title"], item_type)
    if existing_id is not None:
        # fetch to get _links + url
        code, body = ado_get(org, pat,
                             f"/{project}/_apis/wit/workitems/{existing_id}")
        if code == 200 and isinstance(body, dict):
            return {"existed": True, "item": body}
    fields = _build_fields(item_type, node, parent_url, project, use_tags=use_tags)
    created = ado_create_work_item(org, pat, project, item_type, fields)
    return {"existed": False, "item": created}


# --------------------------------------------------------------------------- #
# GitHub helpers
# --------------------------------------------------------------------------- #
def gh_url(path: str) -> str:
    return f"https://api.github.com{path}"


def gh_get(pat: str, path: str):
    return http("GET", gh_url(path), gh_headers(pat))


def gh_post(pat: str, path: str, body):
    return http("POST", gh_url(path), gh_headers(pat), body=body)


def gh_patch(pat: str, path: str, body):
    return http("PATCH", gh_url(path), gh_headers(pat), body=body)


def gh_put(pat: str, path: str, body):
    return http("PUT", gh_url(path), gh_headers(pat), body=body)


def gh_repo_info(pat: str, owner: str, repo: str) -> dict:
    code, body = gh_get(pat, f"/repos/{owner}/{repo}")
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"repo get failed: HTTP {code} body={body}")
    return body


def gh_get_branch_sha(pat: str, owner: str, repo: str, branch: str) -> str | None:
    code, body = gh_get(pat, f"/repos/{owner}/{repo}/git/refs/heads/{branch}")
    if code == 200 and isinstance(body, dict):
        return body.get("object", {}).get("sha")
    return None


def gh_create_blob(pat: str, owner: str, repo: str, content_bytes: bytes) -> str:
    payload = {
        "content": base64.b64encode(content_bytes).decode("ascii"),
        "encoding": "base64",
    }
    code, body = gh_post(pat, f"/repos/{owner}/{repo}/git/blobs", payload)
    if code not in (200, 201) or not isinstance(body, dict):
        raise RuntimeError(f"blob create failed: HTTP {code} {body}")
    return body["sha"]


def gh_create_tree(pat: str, owner: str, repo: str, entries: list[dict],
                   base_tree: str | None) -> str:
    payload = {"tree": entries}
    if base_tree:
        payload["base_tree"] = base_tree
    code, body = gh_post(pat, f"/repos/{owner}/{repo}/git/trees", payload)
    if code not in (200, 201) or not isinstance(body, dict):
        raise RuntimeError(f"tree create failed: HTTP {code} {body}")
    return body["sha"]


def gh_create_commit(pat: str, owner: str, repo: str, message: str,
                     tree_sha: str, parents: list[str]) -> str:
    payload = {"message": message, "tree": tree_sha, "parents": parents}
    code, body = gh_post(pat, f"/repos/{owner}/{repo}/git/commits", payload)
    if code not in (200, 201) or not isinstance(body, dict):
        raise RuntimeError(f"commit create failed: HTTP {code} {body}")
    return body["sha"]


def gh_create_or_update_ref(pat: str, owner: str, repo: str, branch: str,
                            commit_sha: str) -> dict:
    # Try create first
    code, body = gh_post(pat, f"/repos/{owner}/{repo}/git/refs",
                         {"ref": f"refs/heads/{branch}", "sha": commit_sha})
    if code in (200, 201):
        return {"existed": False, "ref": body}
    # If already exists, update (force=false → fast-forward required;
    # we never force-update to respect no-deletion policy)
    if code == 422:
        code2, body2 = gh_patch(pat, f"/repos/{owner}/{repo}/git/refs/heads/{branch}",
                                {"sha": commit_sha, "force": False})
        if code2 in (200, 201):
            return {"existed": True, "ref": body2, "updated": True}
        return {"existed": True, "warning": f"ref update HTTP {code2}: {body2}"}
    raise RuntimeError(f"ref create failed: HTTP {code} {body}")


def gh_put_contents(pat: str, owner: str, repo: str, path: str,
                    content_bytes: bytes, message: str, branch: str) -> dict:
    """Put a single file via the Contents API. This endpoint is the ONLY way
    to seed a freshly-created (zero-commit) repo — the Git Data API endpoints
    return HTTP 409 'Git Repository is empty.' until at least one commit
    exists. Idempotent: if the file already exists with the same content,
    GitHub returns 200 and no-ops."""
    payload = {
        "message": message,
        "content": base64.b64encode(content_bytes).decode("ascii"),
        "branch": branch,
    }
    # If the file already exists on the branch we must include its sha
    code, existing = gh_get(pat, f"/repos/{owner}/{repo}/contents/{path}?ref={branch}")
    if code == 200 and isinstance(existing, dict) and existing.get("sha"):
        payload["sha"] = existing["sha"]
    code, body = gh_put(pat, f"/repos/{owner}/{repo}/contents/{path}", payload)
    if code not in (200, 201):
        raise RuntimeError(f"contents PUT failed for {path}: HTTP {code} {body}")
    return body if isinstance(body, dict) else {}


def gh_switch_default_branch(pat: str, owner: str, repo: str, branch: str) -> dict:
    info = gh_repo_info(pat, owner, repo)
    if info.get("default_branch") == branch:
        return {"already_default": True}
    code, body = gh_patch(pat, f"/repos/{owner}/{repo}", {"default_branch": branch})
    if code not in (200, 201) or not isinstance(body, dict):
        raise RuntimeError(f"default_branch switch failed: HTTP {code} {body}")
    return {"already_default": False, "new_default": body.get("default_branch")}


def gh_apply_protection(pat: str, owner: str, repo: str, branch: str) -> dict:
    """Apply the team's standard protection to a branch. Idempotent.
    Degrades gracefully on the Free plan (HTTP 403 'Upgrade to GitHub Pro
    or make this repository public') — reports skipped but does NOT fail
    the pipeline."""
    body = {
        "required_status_checks": None,
        "enforce_admins": False,
        "required_pull_request_reviews": {
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": True,
            "required_approving_review_count": 1,
            "require_last_push_approval": False,
        },
        "restrictions": None,
        "required_linear_history": True,
        "allow_force_pushes": False,
        "allow_deletions": False,
        "required_conversation_resolution": True,
        "lock_branch": False,
        "allow_fork_syncing": False,
    }
    code, resp = gh_put(pat, f"/repos/{owner}/{repo}/branches/{branch}/protection", body)
    if code in (200, 201):
        return {"ok": True, "http": code}
    # Graceful degrade: Free plan on private repo
    if code == 403:
        msg = str(resp).lower()
        if "upgrade" in msg or "private" in msg or "public" in msg:
            return {"ok": True, "skipped": True, "http": code,
                    "reason": ("branch protection blocked by GitHub plan on a "
                               "private repo — make the repo public OR upgrade "
                               "to GitHub Pro/Team to enable. Pipeline not "
                               "failed; protection can be applied later by "
                               "re-running: python3 scripts/02_run_bootstrap.py "
                               "--apply --only gh-protect"),
                    "raw": str(resp)[:300]}
    return {"ok": False, "http": code, "error": str(resp)[:300]}


# --------------------------------------------------------------------------- #
# Stage A: retry team-iteration attach
# --------------------------------------------------------------------------- #
def stage_ado_iter_attach(org: str, pat: str, project: str) -> dict:
    # 1. resolve Sprint 1 iteration GUID (URL-encode name — it has a space)
    proj_q = urllib.parse.quote(project, safe="")
    iter_name_q = urllib.parse.quote("Sprint 1", safe="")
    code, body = ado_get(
        org, pat,
        f"/{proj_q}/_apis/wit/classificationnodes/iterations/{iter_name_q}")
    if code != 200 or not isinstance(body, dict):
        return {"ok": False, "error": f"lookup iteration HTTP {code}: {body}"}
    iter_guid = body.get("identifier") or body.get("id")
    if not iter_guid:
        return {"ok": False, "error": f"no iteration GUID in response: {body}"}

    team = f"{project} Team"
    team_q = urllib.parse.quote(team, safe="")

    # 2. idempotent check
    code, body = ado_get(org, pat,
                         f"/{proj_q}/{team_q}/_apis/work/teamsettings/iterations")
    if code == 200 and isinstance(body, dict):
        for it in body.get("value", []):
            if it.get("id") == iter_guid:
                return {"ok": True, "existed": True, "iteration_id": iter_guid}

    # 3. attach
    code, resp = ado_post(org, pat,
                          f"/{proj_q}/{team_q}/_apis/work/teamsettings/iterations",
                          {"id": iter_guid})
    if code in (200, 201):
        return {"ok": True, "existed": False, "iteration_id": iter_guid}
    return {"ok": False, "http": code, "error": str(resp)[:300],
            "iteration_id": iter_guid}


# --------------------------------------------------------------------------- #
# Stage B + C + D: GitHub repo bootstrap
# --------------------------------------------------------------------------- #
def _walk_scaffold(scaffold_root: Path) -> list[tuple[str, bytes]]:
    """Return list of (repo-relative-path, content-bytes) for every file under
    scripts/data/scaffold/, preserving the tree exactly as it mirrors the repo."""
    out: list[tuple[str, bytes]] = []
    for root, dirs, files in os.walk(scaffold_root):
        # deterministic order
        dirs.sort()
        files.sort()
        for name in files:
            full = Path(root) / name
            rel = full.relative_to(scaffold_root).as_posix()
            out.append((rel, full.read_bytes()))
    return out


def stage_gh_commit_scaffold(pat: str, owner: str, repo: str,
                             branch: str, scaffold_root: Path) -> dict:
    """Commit the scaffold tree to `branch`. Three cases handled:
       1) branch already exists        → skip (idempotent).
       2) `main` exists on the repo    → new commit on top of main's tree.
       3) repo has ZERO commits        → seed via Contents API (creates the
                                         first commit + the branch in one
                                         request), then layer the remaining
                                         files in a second commit via Git
                                         Data API. The Git Data API cannot
                                         be used on a truly empty repo — it
                                         returns HTTP 409 'Git Repository
                                         is empty.' for blob creation.
    """
    # 1. If workflow-automate already exists, skip (idempotent)
    existing_sha = gh_get_branch_sha(pat, owner, repo, branch)
    if existing_sha:
        return {"ok": True, "existed": True, "branch_sha": existing_sha}

    # 2. Gather scaffold files
    files = _walk_scaffold(scaffold_root)
    if not files:
        return {"ok": False, "error": f"no files under {scaffold_root}"}

    main_sha = gh_get_branch_sha(pat, owner, repo, "main")

    # ------------------------------------------------------------------ #
    # CASE 3: totally empty repo — Contents API seed + Git Data API layer
    # ------------------------------------------------------------------ #
    if main_sha is None:
        seed_rel = "README.md"
        file_map = dict(files)
        seed_content = file_map.get(seed_rel)
        if seed_content is None:
            return {"ok": False,
                    "error": f"seed file {seed_rel} not found under scaffold"}

        # Seed: creates 1st commit + workflow-automate branch in one shot.
        seed_resp = gh_put_contents(
            pat, owner, repo, seed_rel, seed_content,
            "chore: initialize repository on workflow-automate\n\n"
            "Seed commit via Contents API (Git Data API cannot operate on an "
            "empty repo). Remaining scaffold follows in the next commit.",
            branch,
        )
        seed_commit = seed_resp.get("commit") if isinstance(seed_resp, dict) else None
        seed_commit_sha = (seed_commit or {}).get("sha") if isinstance(seed_commit, dict) else None

        # Resolve the new tip of workflow-automate
        branch_sha_now = gh_get_branch_sha(pat, owner, repo, branch) or seed_commit_sha
        if not branch_sha_now:
            return {"ok": False,
                    "error": f"seed commit succeeded but could not resolve {branch} sha"}

        # Fetch tree of the seed commit — used as base_tree for the layer commit
        code, commit_body = gh_get(pat, f"/repos/{owner}/{repo}/git/commits/{branch_sha_now}")
        if code != 200 or not isinstance(commit_body, dict):
            return {"ok": False,
                    "error": f"get seed commit HTTP {code}: {commit_body}"}
        base_tree_sha = commit_body.get("tree", {}).get("sha")

        # Build blobs for the REMAINING 9 files (skip the seed file)
        tree_entries: list[dict] = []
        for rel_path, content in files:
            if rel_path == seed_rel:
                continue
            blob_sha = gh_create_blob(pat, owner, repo, content)
            tree_entries.append({
                "path": rel_path, "mode": "100644",
                "type": "blob", "sha": blob_sha,
            })

        tree_sha = gh_create_tree(pat, owner, repo, tree_entries, base_tree_sha)
        commit_sha = gh_create_commit(
            pat, owner, repo,
            "chore: seed workflow-automate with project scaffold\n\n"
            "Adds PROJECT_LOG, .gitignore, .env.example, CODEOWNERS, PR "
            "template, and the folder skeleton (iac/cloudformation, lambdas, "
            "etl/sql, docs).\n"
            "No secrets, no ARNs, no account IDs.\n"
            "\nBootstrap mode: empty-repo (Contents API seed + Git Data API layer)"
            "\nCo-authored-by: teamcuedo <teamcuedo@gmail.com>",
            tree_sha, [branch_sha_now],
        )
        ref_result = gh_create_or_update_ref(pat, owner, repo, branch, commit_sha)
        return {"ok": True, "existed": False,
                "branch": branch,
                "bootstrap_mode": "empty-repo-seed-then-layer",
                "seed_commit_sha": seed_commit_sha,
                "final_commit_sha": commit_sha,
                "file_count": len(files),
                "ref_result": ref_result}

    # ------------------------------------------------------------------ #
    # CASE 2: main exists — normal Git Data API flow, branch from main's tree
    # ------------------------------------------------------------------ #
    tree_entries = []
    for rel_path, content in files:
        blob_sha = gh_create_blob(pat, owner, repo, content)
        tree_entries.append({
            "path": rel_path, "mode": "100644",
            "type": "blob", "sha": blob_sha,
        })

    code, commit_body = gh_get(pat, f"/repos/{owner}/{repo}/git/commits/{main_sha}")
    if code != 200 or not isinstance(commit_body, dict):
        return {"ok": False, "error": f"get main commit HTTP {code}: {commit_body}"}
    base_tree_sha = commit_body.get("tree", {}).get("sha")

    tree_sha = gh_create_tree(pat, owner, repo, tree_entries, base_tree_sha)
    commit_sha = gh_create_commit(
        pat, owner, repo,
        "chore: seed workflow-automate with project scaffold\n\n"
        "Initial scaffold: README, PROJECT_LOG, CODEOWNERS, PR template,\n"
        "folder skeleton (iac/cloudformation, lambdas, etl/sql, docs).\n"
        "No secrets, no ARNs, no account IDs.\n"
        "\nBootstrap mode: from-main"
        "\nCo-authored-by: teamcuedo <teamcuedo@gmail.com>",
        tree_sha, [main_sha],
    )
    ref_result = gh_create_or_update_ref(pat, owner, repo, branch, commit_sha)
    return {"ok": True, "existed": False,
            "branch": branch,
            "commit_sha": commit_sha,
            "file_count": len(files),
            "bootstrap_mode": "from-main",
            "ref_result": ref_result}


def stage_gh_default_branch(pat: str, owner: str, repo: str, branch: str) -> dict:
    return gh_switch_default_branch(pat, owner, repo, branch)


def stage_gh_protection(pat: str, owner: str, repo: str, branch: str) -> dict:
    return gh_apply_protection(pat, owner, repo, branch)


# --------------------------------------------------------------------------- #
# Stage E: create ADO hierarchy
# --------------------------------------------------------------------------- #
def _item_url(item: dict) -> str | None:
    # ADO work-item URLs used for parent linking
    return item.get("url") or item.get("_links", {}).get("self", {}).get("href")


def stage_ado_tree(org: str, pat: str, project: str,
                   use_tags: bool = False) -> dict:
    report: dict = {"epic": None, "features": [], "use_tags": use_tags, "totals": {
        "epics_created": 0, "epics_reused": 0,
        "features_created": 0, "features_reused": 0,
        "stories_created": 0, "stories_reused": 0,
        "tasks_created": 0, "tasks_reused": 0,
    }}

    # Epic
    epic_result = ado_ensure_item(org, pat, project, "Epic",
                                  ado_hierarchy.EPIC, parent_url=None,
                                  use_tags=use_tags)
    epic_item = epic_result["item"]
    epic_url = _item_url(epic_item)
    if epic_result.get("existed"):
        report["totals"]["epics_reused"] += 1
    else:
        report["totals"]["epics_created"] += 1
    report["epic"] = {
        "id": epic_item.get("id"),
        "title": ado_hierarchy.EPIC["title"],
        "existed": epic_result.get("existed", False),
        "url": epic_url,
    }

    # Features → Stories → Tasks
    for f in ado_hierarchy.FEATURES:
        f_result = ado_ensure_item(org, pat, project, "Feature", f, epic_url,
                                   use_tags=use_tags)
        f_item = f_result["item"]
        f_url = _item_url(f_item)
        if f_result.get("existed"):
            report["totals"]["features_reused"] += 1
        else:
            report["totals"]["features_created"] += 1
        f_rec = {
            "id": f_item.get("id"),
            "title": f["title"],
            "existed": f_result.get("existed", False),
            "url": f_url,
            "stories": [],
        }

        for s in f.get("stories", []):
            s_result = ado_ensure_item(org, pat, project, "User Story", s, f_url,
                                       use_tags=use_tags)
            s_item = s_result["item"]
            s_url = _item_url(s_item)
            if s_result.get("existed"):
                report["totals"]["stories_reused"] += 1
            else:
                report["totals"]["stories_created"] += 1
            s_rec = {
                "id": s_item.get("id"),
                "title": s["title"],
                "existed": s_result.get("existed", False),
                "url": s_url,
                "tasks": [],
            }

            for t in s.get("tasks", []):
                t_result = ado_ensure_item(org, pat, project, "Task", t, s_url,
                                           use_tags=use_tags)
                t_item = t_result["item"]
                if t_result.get("existed"):
                    report["totals"]["tasks_reused"] += 1
                else:
                    report["totals"]["tasks_created"] += 1
                s_rec["tasks"].append({
                    "id": t_item.get("id"),
                    "title": t["title"],
                    "existed": t_result.get("existed", False),
                    "url": _item_url(t_item),
                })
                # be polite to ADO
                time.sleep(0.05)

            f_rec["stories"].append(s_rec)
        report["features"].append(f_rec)

    return report


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def build_plan(project: str, gh_owner: str, gh_repo: str,
               branch: str, counts: dict) -> list[tuple[str, str]]:
    return [
        ("ADO",    f"attach 'Sprint 1' iteration to default team of '{project}' (idempotent)"),
        ("GITHUB", f"bootstrap branch '{branch}' on {gh_owner}/{gh_repo} from 'main' with scaffold files (idempotent)"),
        ("GITHUB", f"switch default branch to '{branch}' (idempotent)"),
        ("GITHUB", f"apply branch protection to '{branch}' (required review=1, no force push, no deletion, linear history, conversation resolution, CODEOWNERS)"),
        ("ADO",    f"create hierarchy: {counts['epics']} Epic + {counts['features']} Features + {counts['stories']} Stories + {counts['tasks']} Tasks = {counts['total']} items (idempotent)"),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="execute mutations")
    ap.add_argument("--project", default="dmi-hf-data-platform")
    ap.add_argument("--only", default="",
                    help="comma-separated stages: ado-iter,gh-repo,gh-default,gh-protect,ado-tree")
    ap.add_argument("--tags", action="store_true",
                    help=("enable ADO System.Tags on work items. "
                          "Requires the 'Create tag definition' permission on "
                          "the ADO project — otherwise creation fails with "
                          "TF401289. Default OFF: labels are embedded in the "
                          "description instead."))
    args = ap.parse_args()

    env = load_env(__file__)
    require(env, ["ADO_ORG", "ADO_PAT", "GITHUB_USER", "GITHUB_REPO", "GITHUB_PAT"])
    org = env["ADO_ORG"]
    ado_pat = env["ADO_PAT"]
    gh_user = env["GITHUB_USER"]
    gh_repo = env["GITHUB_REPO"]
    gh_pat = env["GITHUB_PAT"]

    branch = "workflow-automate"
    scaffold_root = Path(__file__).resolve().parent / "data" / "scaffold"

    counts = ado_hierarchy.counts()
    print_plan("02_run_bootstrap.py",
               build_plan(args.project, gh_user, gh_repo, branch, counts))

    stages_requested = {s.strip() for s in args.only.split(",") if s.strip()} or {
        "ado-iter", "gh-repo", "gh-default", "gh-protect", "ado-tree",
    }

    if not args.apply:
        print("\nDRY-RUN — no mutations performed. Re-run with --apply to execute.\n")
        print(f"Scaffold files that would be committed (count): "
              f"{sum(1 for _ in scaffold_root.rglob('*') if _.is_file())}")
        print(f"Work items that would be created: {counts['total']}")
        return 0

    report: dict = {"ok": True, "org": org, "project": args.project,
                    "gh": f"{gh_user}/{gh_repo}", "branch": branch,
                    "stages": {}}

    # ------- A ------- #
    if "ado-iter" in stages_requested:
        try:
            report["stages"]["ado_iter_attach"] = stage_ado_iter_attach(
                org, ado_pat, args.project)
        except Exception as e:
            report["stages"]["ado_iter_attach"] = {"ok": False,
                                                   "error": f"{type(e).__name__}: {e}"}

    # ------- B ------- #
    if "gh-repo" in stages_requested:
        try:
            report["stages"]["gh_scaffold"] = stage_gh_commit_scaffold(
                gh_pat, gh_user, gh_repo, branch, scaffold_root)
        except Exception as e:
            report["stages"]["gh_scaffold"] = {"ok": False,
                                               "error": f"{type(e).__name__}: {e}"}

    # ------- C ------- #
    if "gh-default" in stages_requested:
        try:
            report["stages"]["gh_default_branch"] = stage_gh_default_branch(
                gh_pat, gh_user, gh_repo, branch)
        except Exception as e:
            report["stages"]["gh_default_branch"] = {"ok": False,
                                                     "error": f"{type(e).__name__}: {e}"}

    # ------- D ------- #
    if "gh-protect" in stages_requested:
        try:
            report["stages"]["gh_protection"] = stage_gh_protection(
                gh_pat, gh_user, gh_repo, branch)
        except Exception as e:
            report["stages"]["gh_protection"] = {"ok": False,
                                                 "error": f"{type(e).__name__}: {e}"}

    # ------- E ------- #
    if "ado-tree" in stages_requested:
        try:
            report["stages"]["ado_hierarchy"] = stage_ado_tree(
                org, ado_pat, args.project, use_tags=args.tags)
        except Exception as e:
            report["stages"]["ado_hierarchy"] = {"ok": False,
                                                 "error": f"{type(e).__name__}: {e}"}

    # overall: any stage whose ok is explicitly False fails the run.
    # Stages that succeed or that gracefully skip (ok=True + skipped=True)
    # do NOT fail the overall run.
    for k, v in report["stages"].items():
        if isinstance(v, dict) and v.get("ok") is False:
            report["ok"] = False

    print_report(report)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
