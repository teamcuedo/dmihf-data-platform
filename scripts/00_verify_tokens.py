#!/usr/bin/env python3
"""
00_verify_tokens.py — READ-ONLY verification of ADO + GitHub PATs.

Reads PATs from:    ../.secrets/pats.env   (relative to this script)
                or  ./.secrets/pats.env    (if run from project root)

What it does:
  1. GET https://dev.azure.com/{ADO_ORG}/_apis/projects?api-version=7.1
     (lists ADO projects visible to the PAT — no mutation)
  2. GET https://api.github.com/user
     (confirms GitHub PAT identity — no mutation)
  3. GET https://api.github.com/repos/{GITHUB_USER}/{GITHUB_REPO}
     (checks whether the target repo already exists)

What it does NOT do:
  - Nothing is created, modified, or deleted anywhere.
  - PAT values are never printed; only lengths are shown.

Output:
  A JSON report to stdout. Copy the entire JSON block and paste it back.

Run from the workflow_automate/ folder:
    python3 scripts/00_verify_tokens.py
"""
from __future__ import annotations
import json
import os
import ssl
import sys
import shutil
import subprocess
import urllib.request
import urllib.error
import base64
from pathlib import Path

# ---------- locate and load .secrets/pats.env ----------
HERE = Path(__file__).resolve().parent
CANDIDATES = [
    HERE.parent / ".secrets" / "pats.env",
    Path.cwd() / ".secrets" / "pats.env",
]
env_path = next((p for p in CANDIDATES if p.exists()), None)
if env_path is None:
    print(json.dumps({"ok": False, "error": "pats.env not found",
                      "searched": [str(p) for p in CANDIDATES]}, indent=2))
    sys.exit(1)

env: dict[str, str] = {}
for raw in env_path.read_text().splitlines():
    line = raw.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")

required = ["ADO_ORG", "ADO_PAT", "GITHUB_USER", "GITHUB_REPO", "GITHUB_PAT"]
missing = [k for k in required if not env.get(k)]
if missing:
    print(json.dumps({"ok": False, "error": f"missing keys: {missing}",
                      "env_path": str(env_path)}, indent=2))
    sys.exit(1)

ADO_ORG = env["ADO_ORG"]
ADO_PAT = env["ADO_PAT"]
GH_USER = env["GITHUB_USER"]
GH_REPO = env["GITHUB_REPO"]
GH_PAT = env["GITHUB_PAT"]


def _build_ssl_context() -> ssl.SSLContext | None:
    """Try to build an SSLContext with a usable CA bundle. Return None if none found."""
    # 1. certifi, if installed
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    # 2. common system bundles
    for path in (
        "/etc/ssl/cert.pem",              # macOS + many Linux
        "/etc/ssl/certs/ca-certificates.crt",  # Debian/Ubuntu
        "/etc/pki/tls/certs/ca-bundle.crt",     # RHEL/CentOS
    ):
        if os.path.exists(path):
            try:
                return ssl.create_default_context(cafile=path)
            except Exception:
                continue
    # 3. whatever Python ships with (may be empty on some installs)
    try:
        ctx = ssl.create_default_context()
        if ctx.get_ca_certs():
            return ctx
    except Exception:
        pass
    return None


_SSL_CTX = _build_ssl_context()
_CURL = shutil.which("curl")


def _http_get_curl(url: str, headers: dict) -> tuple[int, dict | str]:
    if not _CURL:
        return (0, "curl not found on PATH")
    hdr_args: list[str] = []
    for k, v in headers.items():
        hdr_args += ["-H", f"{k}: {v}"]
    try:
        proc = subprocess.run(
            [_CURL, "-sS", "--max-time", "20",
             "-o", "-", "-w", "\n---HTTP_CODE:%{http_code}---",
             *hdr_args, url],
            capture_output=True, text=True, check=False,
        )
    except Exception as e:
        return (0, f"subprocess_error: {type(e).__name__}: {e}")
    out = proc.stdout or ""
    marker = "\n---HTTP_CODE:"
    code = 0
    body = out
    if marker in out:
        body, tail = out.rsplit(marker, 1)
        try:
            code = int(tail.rstrip("-").rstrip())
        except ValueError:
            code = 0
    if proc.returncode != 0 and code == 0:
        return (0, f"curl_error({proc.returncode}): {(proc.stderr or '').strip()[:300]}")
    try:
        return (code, json.loads(body)) if body.strip() else (code, "")
    except json.JSONDecodeError:
        return (code, body[:400])


def http_get(url: str, headers: dict) -> tuple[int, dict | str]:
    # Strategy 1: urllib if we have a usable SSL context
    if _SSL_CTX is not None:
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=20, context=_SSL_CTX) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                code = resp.status
            try:
                return (code, json.loads(body)) if body else (code, "")
            except json.JSONDecodeError:
                return (code, body[:400])
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            try:
                return (e.code, json.loads(body)) if body else (e.code, "")
            except json.JSONDecodeError:
                return (e.code, body[:400])
        except Exception:
            pass  # fall through to curl
    # Strategy 2: curl subprocess (uses system trust store; works on macOS out of the box)
    return _http_get_curl(url, headers)


# ---------- 1. ADO: list projects ----------
ado_basic = base64.b64encode(f":{ADO_PAT}".encode()).decode()
ado_headers = {
    "Authorization": f"Basic {ado_basic}",
    "Accept": "application/json",
    "User-Agent": "dmihf-verify/1.0",
}
ado_url = f"https://dev.azure.com/{ADO_ORG}/_apis/projects?api-version=7.1"
ado_code, ado_body = http_get(ado_url, ado_headers)

ado_ok = ado_code == 200 and isinstance(ado_body, dict)
ado_projects = []
if ado_ok:
    for p in ado_body.get("value", []):
        ado_projects.append({
            "id": p.get("id"),
            "name": p.get("name"),
            "state": p.get("state"),
            "url": p.get("url"),
        })

# ---------- 2. GitHub user ----------
gh_headers = {
    "Authorization": f"Bearer {GH_PAT}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "dmihf-verify/1.0",
}
gh_user_code, gh_user_body = http_get("https://api.github.com/user", gh_headers)
gh_user_ok = gh_user_code == 200 and isinstance(gh_user_body, dict)
gh_user_info = {}
if gh_user_ok:
    gh_user_info = {
        "login": gh_user_body.get("login"),
        "name": gh_user_body.get("name"),
        "type": gh_user_body.get("type"),
        "id": gh_user_body.get("id"),
    }

# ---------- 3. GitHub repo ----------
gh_repo_url = f"https://api.github.com/repos/{GH_USER}/{GH_REPO}"
gh_repo_code, gh_repo_body = http_get(gh_repo_url, gh_headers)
gh_repo_exists = gh_repo_code == 200 and isinstance(gh_repo_body, dict)
gh_repo_info: dict = {}
if gh_repo_exists:
    gh_repo_info = {
        "full_name": gh_repo_body.get("full_name"),
        "private": gh_repo_body.get("private"),
        "default_branch": gh_repo_body.get("default_branch"),
        "html_url": gh_repo_body.get("html_url"),
    }

# ---------- report ----------
report = {
    "ok": ado_ok and gh_user_ok,
    "env_path": str(env_path),
    "ssl_strategy": "certifi/system" if _SSL_CTX is not None else "curl-fallback",
    "pat_lengths": {"ADO_PAT": len(ADO_PAT), "GITHUB_PAT": len(GH_PAT)},
    "ado": {
        "org": ADO_ORG,
        "api_url": ado_url,
        "http_status": ado_code,
        "project_count": len(ado_projects),
        "projects": ado_projects,
        "error": None if ado_ok else str(ado_body)[:300],
    },
    "github_user": {
        "http_status": gh_user_code,
        "info": gh_user_info,
        "error": None if gh_user_ok else str(gh_user_body)[:300],
    },
    "github_repo": {
        "expected": f"{GH_USER}/{GH_REPO}",
        "http_status": gh_repo_code,
        "exists": gh_repo_exists,
        "info": gh_repo_info,
    },
}
print(json.dumps(report, indent=2, default=str))
sys.exit(0 if report["ok"] else 2)
