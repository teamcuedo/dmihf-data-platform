#!/usr/bin/env python3
"""
20_bootstrap_project.py — project-agnostic 6-stage bootstrap orchestrator.

Reads projects/<slug>/project.yaml and projects/<slug>/hierarchy.yaml, then
idempotently provisions the ADO iteration, GitHub repo, scaffold commit,
default branch, branch protection, and Epic/Feature/Story/Task tree.

Supersedes the DMI-specific scripts/02_run_bootstrap.py and
scripts/data/ado_hierarchy.py (those remain in place per the no-deletion policy).

Usage
  python3 scripts/20_bootstrap_project.py --project dmihf                 # dry-run
  python3 scripts/20_bootstrap_project.py --project dmihf --apply
  python3 scripts/20_bootstrap_project.py --project dmihf --apply \\
          --only gh-repo,gh-scaffold

Flags
  --project SLUG       projects/<slug>/ to operate on
  --apply              perform mutations (without this flag it's a plan)
  --only CSV           run only these stages (default: all)
  --tags               POST System.Tags alongside description (needs ADO perm)
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.parse
from pathlib import Path

# Path bootstrap: scripts/ (for _common) + scripts/toolkit/ (for sibling modules).
_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here.parent))
sys.path.insert(0, str(_here))

from _common import (  # type: ignore  # noqa: E402
    http, load_env, ado_headers, gh_headers, print_plan, print_report,
)
from _project import load_project, project_dir, ProjectConfigError  # type: ignore  # noqa: E402
from _hierarchy import load_hierarchy, counts, post_hierarchy, HierarchyError  # type: ignore  # noqa: E402
from _scaffold import build_scaffold, scaffold_summary, ScaffoldError  # type: ignore  # noqa: E402


ALL_STAGES = ("ado-iter", "gh-repo", "gh-scaffold", "gh-default",
              "gh-protect", "ado-tree")


# --------------------------------------------------------------------------- #
# ADO helpers
# --------------------------------------------------------------------------- #
def ado_base(org: str) -> str:
    return f"https://dev.azure.com/{org}"


def stage_ado_iter(pat: str, cfg: dict) -> dict:
    org = cfg["ado"]["org"]
    project = cfg["ado"]["project"]
    iter_name = cfg["ado"]["iteration"]

    # GET first — idempotent
    name_q = urllib.parse.quote(iter_name, safe="")
    url = (f"{ado_base(org)}/{urllib.parse.quote(project)}/_apis/wit/"
           f"classificationnodes/iterations/{name_q}?api-version=7.1")
    code, body = http("GET", url, ado_headers(pat))
    if code == 200 and isinstance(body, dict) and body.get("id"):
        return {"ok": True, "existed": True,
                "id": body["id"], "name": body.get("name")}
    # Create
    create_url = (f"{ado_base(org)}/{urllib.parse.quote(project)}/_apis/wit/"
                  f"classificationnodes/iterations?api-version=7.1")
    code, body = http("POST", create_url, ado_headers(pat),
                      body={"name": iter_name})
    if code not in (200, 201):
        return {"ok": False, "error": f"HTTP {code}: {str(body)[:400]}"}
    return {"ok": True, "existed": False, "id": body.get("id"),
            "name": body.get("name")}


class ADOClient:
    """Duck-typed client consumed by _hierarchy.post_hierarchy."""

    def __init__(self, pat: str, org: str, project: str):
        self.pat = pat
        self.org = org
        self.project = project
        self._base = (f"{ado_base(org)}/{urllib.parse.quote(project)}"
                      f"/_apis/wit")

    def find_by_title(self, title: str) -> int | None:
        wiql = {
            "query": ("Select [System.Id] From WorkItems Where "
                      f"[System.TeamProject] = '{self.project}' And "
                      f"[System.Title] = '{title.replace(chr(39), chr(39)*2)}'")
        }
        url = f"{self._base}/wiql?api-version=7.1"
        code, body = http("POST", url, ado_headers(self.pat), body=wiql)
        if code != 200 or not isinstance(body, dict):
            return None
        ids = [w.get("id") for w in body.get("workItems", [])]
        return ids[0] if ids else None

    def create(self, wi_type: str, fields: dict,
               parent_id: int | None = None) -> int:
        patch: list[dict] = [
            {"op": "add", "path": f"/fields/{k}", "value": v}
            for k, v in fields.items()
        ]
        if parent_id is not None:
            patch.append({
                "op": "add",
                "path": "/relations/-",
                "value": {
                    "rel": "System.LinkTypes.Hierarchy-Reverse",
                    "url": f"{self._base}/workItems/{parent_id}",
                },
            })
        url = (f"{self._base}/workitems/${urllib.parse.quote(wi_type)}"
               f"?api-version=7.1")
        headers = dict(ado_headers(self.pat))
        headers["Content-Type"] = "application/json-patch+json"
        code, body = http("POST", url, headers, body=patch)
        if code not in (200, 201) or not isinstance(body, dict):
            raise RuntimeError(
                f"ADO create({wi_type}) failed HTTP {code}: {str(body)[:400]}"
            )
        return int(body["id"])


# --------------------------------------------------------------------------- #
# GitHub helpers
# --------------------------------------------------------------------------- #
GH_API = "https://api.github.com"


def gh_get(pat: str, path: str):
    return http("GET", GH_API + path, gh_headers(pat))


def gh_post(pat: str, path: str, body):
    return http("POST", GH_API + path, gh_headers(pat), body=body)


def gh_patch(pat: str, path: str, body):
    return http("PATCH", GH_API + path, gh_headers(pat), body=body)


def gh_put(pat: str, path: str, body):
    return http("PUT", GH_API + path, gh_headers(pat), body=body)


def stage_gh_repo(pat: str, cfg: dict) -> dict:
    owner = cfg["github"]["owner"]
    repo = cfg["github"]["repo"]
    visibility = cfg["github"]["visibility"]
    code, body = gh_get(pat, f"/repos/{owner}/{repo}")
    if code == 200 and isinstance(body, dict):
        return {"ok": True, "existed": True, "url": body.get("html_url")}
    # Create under the authenticated user (assumes owner == auth'd user).
    code, body = gh_post(pat, "/user/repos", {
        "name": repo,
        "description": cfg["project"]["title"],
        "private": visibility == "private",
        "auto_init": False,
        "has_issues": True,
        "has_wiki": False,
    })
    if code not in (200, 201) or not isinstance(body, dict):
        return {"ok": False, "error": f"HTTP {code}: {str(body)[:400]}"}
    return {"ok": True, "existed": False, "url": body.get("html_url")}


def gh_branch_sha(pat: str, owner: str, repo: str, branch: str) -> str | None:
    code, body = gh_get(pat, f"/repos/{owner}/{repo}/git/refs/heads/{branch}")
    if code == 200 and isinstance(body, dict):
        return body.get("object", {}).get("sha")
    return None


def gh_put_contents(pat: str, owner: str, repo: str, branch: str,
                    path: str, content: bytes, message: str) -> dict:
    # Contents API: create-or-update a file on a branch. Works on empty repos
    # (creates the branch + first commit in one call).
    b64 = base64.b64encode(content).decode("ascii")
    body = {"message": message, "content": b64, "branch": branch}
    code, resp = gh_put(pat, f"/repos/{owner}/{repo}/contents/{path}", body)
    return {"code": code, "resp": resp}


def gh_create_blob(pat: str, owner: str, repo: str, content: bytes) -> str:
    code, body = gh_post(pat, f"/repos/{owner}/{repo}/git/blobs", {
        "content": base64.b64encode(content).decode("ascii"),
        "encoding": "base64",
    })
    if code not in (200, 201) or not isinstance(body, dict):
        raise RuntimeError(f"blob create failed HTTP {code}: {str(body)[:400]}")
    return body["sha"]


def gh_create_tree(pat: str, owner: str, repo: str,
                   entries: list[dict], base_tree: str | None) -> str:
    body = {"tree": entries}
    if base_tree:
        body["base_tree"] = base_tree
    code, resp = gh_post(pat, f"/repos/{owner}/{repo}/git/trees", body)
    if code not in (200, 201) or not isinstance(resp, dict):
        raise RuntimeError(f"tree create failed HTTP {code}: {str(resp)[:400]}")
    return resp["sha"]


def gh_create_commit(pat: str, owner: str, repo: str, message: str,
                     tree_sha: str, parents: list[str]) -> str:
    code, resp = gh_post(pat, f"/repos/{owner}/{repo}/git/commits", {
        "message": message, "tree": tree_sha, "parents": parents,
    })
    if code not in (200, 201) or not isinstance(resp, dict):
        raise RuntimeError(f"commit create failed HTTP {code}: {str(resp)[:400]}")
    return resp["sha"]


def gh_upsert_ref(pat: str, owner: str, repo: str, branch: str,
                  commit_sha: str) -> dict:
    existing = gh_branch_sha(pat, owner, repo, branch)
    if existing is None:
        code, body = gh_post(pat, f"/repos/{owner}/{repo}/git/refs",
                             {"ref": f"refs/heads/{branch}", "sha": commit_sha})
        if code not in (200, 201):
            raise RuntimeError(f"ref create failed HTTP {code}: {str(body)[:400]}")
        return {"existed": False}
    code, body = gh_patch(pat,
                          f"/repos/{owner}/{repo}/git/refs/heads/{branch}",
                          {"sha": commit_sha, "force": False})
    if code not in (200, 201):
        return {"existed": True,
                "warning": f"fast-forward failed HTTP {code}: {str(body)[:400]}"}
    return {"existed": True, "updated": True}


def stage_gh_scaffold(pat: str, cfg: dict,
                      scaffold_files: list[tuple[str, bytes]]) -> dict:
    owner = cfg["github"]["owner"]
    repo = cfg["github"]["repo"]
    default_branch = cfg["github"]["default_branch"]

    if gh_branch_sha(pat, owner, repo, default_branch):
        return {"ok": True, "existed": True, "branch": default_branch}

    # Check if repo has any commits at all (i.e. does 'main' exist?)
    main_sha = gh_branch_sha(pat, owner, repo, "main")
    seed_report: dict = {}

    if main_sha is None:
        # Truly empty repo — seed README via Contents API to create first commit
        # + default_branch in one shot.
        readme_entry = next(
            ((rel, content) for rel, content in scaffold_files if rel == "README.md"),
            None,
        )
        if not readme_entry:
            # Fall back: use the first file
            readme_entry = scaffold_files[0]
        seed_res = gh_put_contents(
            pat, owner, repo, default_branch,
            readme_entry[0], readme_entry[1],
            f"chore: seed {default_branch} with initial README",
        )
        if seed_res["code"] not in (200, 201):
            return {"ok": False,
                    "error": (f"Contents API seed failed HTTP {seed_res['code']}: "
                              f"{str(seed_res['resp'])[:400]}")}
        main_sha = gh_branch_sha(pat, owner, repo, default_branch)
        seed_report = {"seeded_via_contents_api": True,
                       "seed_commit": main_sha}
        # Remove the seeded file from our layering set so we don't double-write it
        scaffold_files = [(r, c) for r, c in scaffold_files if r != readme_entry[0]]

    # Source branch exists (either pre-existing main or freshly-seeded
    # default_branch). Layer the rest via Git Data API.
    base_sha = gh_branch_sha(pat, owner, repo, default_branch) or main_sha
    # If default_branch doesn't yet exist but main does, use main as base.
    src_branch_sha = base_sha

    # Load the base tree so we preserve the seeded README
    code, commit_body = gh_get(pat,
                               f"/repos/{owner}/{repo}/git/commits/{src_branch_sha}")
    if code != 200 or not isinstance(commit_body, dict):
        return {"ok": False,
                "error": f"could not load base commit: HTTP {code}"}
    base_tree_sha = commit_body.get("tree", {}).get("sha")

    # Create blobs for every remaining file
    entries = []
    for rel, content in scaffold_files:
        blob_sha = gh_create_blob(pat, owner, repo, content)
        entries.append({"path": rel, "mode": "100644",
                        "type": "blob", "sha": blob_sha})

    new_tree = gh_create_tree(pat, owner, repo, entries, base_tree_sha)
    new_commit = gh_create_commit(
        pat, owner, repo,
        f"chore: bootstrap {cfg['project']['slug']} scaffold "
        f"({len(scaffold_files)} files, {cfg['project']['cloud_label']})",
        new_tree, [src_branch_sha],
    )
    ref_res = gh_upsert_ref(pat, owner, repo, default_branch, new_commit)

    return {"ok": True, "existed": False,
            "branch": default_branch,
            "files": len(scaffold_files),
            "final_commit": new_commit,
            "ref": ref_res,
            **seed_report}


def stage_gh_default(pat: str, cfg: dict) -> dict:
    owner = cfg["github"]["owner"]
    repo = cfg["github"]["repo"]
    want = cfg["github"]["default_branch"]
    code, body = gh_get(pat, f"/repos/{owner}/{repo}")
    if code != 200 or not isinstance(body, dict):
        return {"ok": False, "error": f"HTTP {code}: {str(body)[:400]}"}
    current = body.get("default_branch")
    if current == want:
        return {"ok": True, "already_default": True, "branch": current}
    code, body = gh_patch(pat, f"/repos/{owner}/{repo}", {"default_branch": want})
    if code != 200:
        return {"ok": False, "error": f"HTTP {code}: {str(body)[:400]}"}
    return {"ok": True, "already_default": False,
            "previous": current, "branch": want}


def stage_gh_protect(pat: str, cfg: dict) -> dict:
    owner = cfg["github"]["owner"]
    repo = cfg["github"]["repo"]
    results = {}
    for branch in cfg["github"].get("protected_branches") or [cfg["github"]["default_branch"]]:
        rule = {
            "required_status_checks": None,
            "enforce_admins": False,
            "required_pull_request_reviews": {
                "required_approving_review_count": 1,
                "require_code_owner_reviews": True,
                "dismiss_stale_reviews": True,
                "require_last_push_approval": False,
            },
            "restrictions": None,
            "allow_force_pushes": False,
            "allow_deletions": False,
            "required_linear_history": True,
            "required_conversation_resolution": True,
        }
        code, body = gh_put(pat,
                            f"/repos/{owner}/{repo}/branches/{branch}/protection",
                            rule)
        if code == 403:
            results[branch] = {"ok": True, "skipped": True,
                               "reason": "403 — likely GitHub Free private repo; "
                                         "make the repo public or upgrade to Pro"}
            continue
        if code not in (200, 201):
            results[branch] = {"ok": False,
                               "error": f"HTTP {code}: {str(body)[:400]}"}
            continue
        results[branch] = {"ok": True, "protected": True}
    all_ok = all(v.get("ok") for v in results.values())
    return {"ok": all_ok, "by_branch": results}


def stage_ado_tree(pat: str, cfg: dict, hierarchy: dict) -> dict:
    client = ADOClient(pat, cfg["ado"]["org"], cfg["ado"]["project"])
    try:
        tree = post_hierarchy(hierarchy, use_tags=cfg["ado"].get("use_tags", False),
                              ado_client=client)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    total = counts(hierarchy)
    created = {"epic": 0, "features": 0, "stories": 0, "tasks": 0}
    existed = {"epic": 0, "features": 0, "stories": 0, "tasks": 0}
    created["epic"] = 0 if tree["epic"]["existed"] else 1
    existed["epic"] = 1 if tree["epic"]["existed"] else 0
    for f in tree["features"]:
        (existed if f["existed"] else created)["features"] += 1
        for s in f["stories"]:
            (existed if s["existed"] else created)["stories"] += 1
            for t in s["tasks"]:
                (existed if t["existed"] else created)["tasks"] += 1
    return {"ok": True, "totals": total, "created": created,
            "existed": existed,
            "epic_id": tree["epic"]["id"]}


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--only", default="", help="comma-sep subset of stages")
    ap.add_argument("--tags", action="store_true",
                    help="POST System.Tags (requires ADO Create-tag perm)")
    args = ap.parse_args()

    try:
        cfg = load_project(args.project)
    except ProjectConfigError as e:
        print(json.dumps({"ok": False, "error": str(e)}, indent=2))
        return 2
    if args.tags:
        cfg["ado"]["use_tags"] = True

    pdir = project_dir(cfg)
    hierarchy_path = pdir / cfg["hierarchy_file"]
    try:
        hierarchy = load_hierarchy(hierarchy_path)
    except HierarchyError as e:
        print(json.dumps({"ok": False, "error": str(e)}, indent=2))
        return 2

    try:
        scaffold_files = build_scaffold(cfg)
    except ScaffoldError as e:
        print(json.dumps({"ok": False, "error": str(e)}, indent=2))
        return 2

    stages = tuple(s.strip() for s in args.only.split(",") if s.strip()) or ALL_STAGES
    unknown = [s for s in stages if s not in ALL_STAGES]
    if unknown:
        print(json.dumps({"ok": False,
                          "error": f"unknown stage(s): {unknown}",
                          "allowed": list(ALL_STAGES)}, indent=2))
        return 2

    plan = [
        ("ADO",  f"ensure iteration '{cfg['ado']['iteration']}' exists in "
                 f"{cfg['ado']['org']}/{cfg['ado']['project']}"),
        ("GH",   f"create repo {cfg['github']['owner']}/{cfg['github']['repo']} "
                 f"({cfg['github']['visibility']}) if absent"),
        ("GH",   f"commit {len(scaffold_files)} scaffold files "
                 f"to '{cfg['github']['default_branch']}'"),
        ("GH",   f"set default branch to '{cfg['github']['default_branch']}'"),
        ("GH",   f"apply protection to {cfg['github'].get('protected_branches') or [cfg['github']['default_branch']]}"),
        ("ADO",  f"post {counts(hierarchy)['total']} work items "
                 f"(Epic + {counts(hierarchy)['features']} Features + "
                 f"{counts(hierarchy)['stories']} Stories + "
                 f"{counts(hierarchy)['tasks']} Tasks)"),
    ]
    print_plan(f"20_bootstrap_project.py --project {args.project}", plan)
    print(f"\n  cloud:    {cfg['project']['cloud_label']}")
    print(f"  scaffold: {scaffold_summary(scaffold_files)['file_count']} files")

    if not args.apply:
        print("\nDRY-RUN — no mutations performed. Re-run with --apply to execute.\n")
        return 0

    env = load_env(__file__)
    missing = [k for k in ("ADO_PAT", "GITHUB_PAT") if not env.get(k)]
    if missing:
        print(json.dumps({"ok": False,
                          "error": f"missing keys in .secrets/pats.env: {missing}"},
                         indent=2))
        return 2

    report: dict = {"ok": True, "project": args.project,
                    "cloud": cfg["project"]["cloud"],
                    "github": f"{cfg['github']['owner']}/{cfg['github']['repo']}",
                    "ado": f"{cfg['ado']['org']}/{cfg['ado']['project']}",
                    "stages": {}}

    if "ado-iter" in stages:
        report["stages"]["ado-iter"] = stage_ado_iter(env["ADO_PAT"], cfg)
    if "gh-repo" in stages:
        report["stages"]["gh-repo"] = stage_gh_repo(env["GITHUB_PAT"], cfg)
    if "gh-scaffold" in stages:
        report["stages"]["gh-scaffold"] = stage_gh_scaffold(
            env["GITHUB_PAT"], cfg, scaffold_files)
    if "gh-default" in stages:
        report["stages"]["gh-default"] = stage_gh_default(env["GITHUB_PAT"], cfg)
    if "gh-protect" in stages:
        report["stages"]["gh-protect"] = stage_gh_protect(env["GITHUB_PAT"], cfg)
    if "ado-tree" in stages:
        report["stages"]["ado-tree"] = stage_ado_tree(
            env["ADO_PAT"], cfg, hierarchy)

    for v in report["stages"].values():
        if isinstance(v, dict) and v.get("ok") is False:
            report["ok"] = False

    print_report(report)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
