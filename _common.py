"""
scripts/_common.py — shared helpers for all bootstrap scripts.

Responsibilities:
  - Load .secrets/pats.env
  - HTTP client that tries urllib (with certifi/system CA bundle) and
    transparently falls back to /usr/bin/curl on SSL failures
  - Pretty printers for dry-run plans

Design rules (apply to every script that imports this):
  - NEVER issue HTTP DELETE without an explicit --allow-delete flag.
  - NEVER print PAT values to stdout/stderr/logs.
  - Idempotent by default (re-running should be safe).
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


# --------------------------------------------------------------------------- #
# Env loading
# --------------------------------------------------------------------------- #
def load_env(script_file: str) -> dict[str, str]:
    """Find and parse .secrets/pats.env relative to the script or CWD."""
    here = Path(script_file).resolve().parent
    candidates = [
        here.parent / ".secrets" / "pats.env",
        Path.cwd() / ".secrets" / "pats.env",
    ]
    env_path = next((p for p in candidates if p.exists()), None)
    if env_path is None:
        _die({"error": "pats.env not found",
              "searched": [str(p) for p in candidates]})
    env: dict[str, str] = {}
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    env["_ENV_PATH"] = str(env_path)
    return env


def require(env: dict[str, str], keys: list[str]) -> None:
    missing = [k for k in keys if not env.get(k)]
    if missing:
        _die({"error": f"missing required keys: {missing}",
              "env_path": env.get("_ENV_PATH")})


def _die(payload: dict) -> None:
    print(json.dumps({"ok": False, **payload}, indent=2))
    sys.exit(1)


# --------------------------------------------------------------------------- #
# HTTP client with urllib-then-curl fallback
# --------------------------------------------------------------------------- #
def _build_ssl_context() -> ssl.SSLContext | None:
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    for p in ("/etc/ssl/cert.pem",
              "/etc/ssl/certs/ca-certificates.crt",
              "/etc/pki/tls/certs/ca-bundle.crt"):
        if os.path.exists(p):
            try:
                return ssl.create_default_context(cafile=p)
            except Exception:
                continue
    try:
        ctx = ssl.create_default_context()
        if ctx.get_ca_certs():
            return ctx
    except Exception:
        pass
    return None


_SSL_CTX = _build_ssl_context()
_CURL = shutil.which("curl")


def _via_curl(method: str, url: str, headers: dict, body: str | None) -> tuple[int, Any]:
    if not _CURL:
        return 0, "curl not found on PATH"
    args = [_CURL, "-sS", "--max-time", "30", "-X", method,
            "-o", "-", "-w", "\n---HTTP_CODE:%{http_code}---"]
    for k, v in headers.items():
        args += ["-H", f"{k}: {v}"]
    if body is not None:
        args += ["--data-binary", body]
    args.append(url)  # URL MUST be the last positional arg for curl
    try:
        p = subprocess.run(args, capture_output=True, text=True, check=False)
    except Exception as e:
        return 0, f"subprocess_error: {type(e).__name__}: {e}"
    out = p.stdout or ""
    code = 0
    response = out
    marker = "\n---HTTP_CODE:"
    if marker in out:
        response, tail = out.rsplit(marker, 1)
        try:
            code = int(tail.rstrip("-").rstrip())
        except ValueError:
            code = 0
    if p.returncode != 0 and code == 0:
        return 0, f"curl_error({p.returncode}): {(p.stderr or '').strip()[:400]}"
    return _parse(code, response)


def _parse(code: int, body: str) -> tuple[int, Any]:
    if not body.strip():
        return code, ""
    try:
        return code, json.loads(body)
    except json.JSONDecodeError:
        return code, body[:600]


def http(method: str, url: str, headers: dict, body: dict | None = None,
         allow_delete: bool = False) -> tuple[int, Any]:
    """Main HTTP entry point. Returns (status, parsed-body-or-string)."""
    if method.upper() == "DELETE" and not allow_delete:
        _die({"error": "DELETE blocked by policy (standing rule: no deletions "
                       "without explicit --allow-delete and user approval)",
              "url": url})
    headers = dict(headers)
    headers.setdefault("User-Agent", "dmihf-bootstrap/1.0")
    payload = None
    if body is not None:
        payload = json.dumps(body)
        headers.setdefault("Content-Type", "application/json")

    if _SSL_CTX is not None:
        try:
            req = urllib.request.Request(url, method=method.upper(), headers=headers,
                                         data=payload.encode() if payload else None)
            with urllib.request.urlopen(req, timeout=30, context=_SSL_CTX) as resp:
                text = resp.read().decode("utf-8", errors="replace")
                return _parse(resp.status, text)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", errors="replace") if e.fp else ""
            return _parse(e.code, text)
        except Exception:
            pass  # fall through to curl
    return _via_curl(method, url, headers, payload)


# --------------------------------------------------------------------------- #
# Convenience clients
# --------------------------------------------------------------------------- #
def ado_headers(pat: str) -> dict:
    auth = base64.b64encode(f":{pat}".encode()).decode()
    return {"Authorization": f"Basic {auth}", "Accept": "application/json"}


def gh_headers(pat: str) -> dict:
    return {
        "Authorization": f"Bearer {pat}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


# --------------------------------------------------------------------------- #
# Plan-printer helpers (for --dry-run output)
# --------------------------------------------------------------------------- #
def print_plan(title: str, steps: list[tuple[str, str]]) -> None:
    print(f"\n========== PLAN: {title} ==========")
    for i, (action, detail) in enumerate(steps, 1):
        print(f"  {i:>2}. [{action}] {detail}")
    print("=" * (len(title) + 20))


def print_report(report: dict) -> None:
    print("\n--- JSON REPORT (copy the block below and paste back to me) ---")
    print(json.dumps(report, indent=2, default=str))
    print("--- end report ---")
