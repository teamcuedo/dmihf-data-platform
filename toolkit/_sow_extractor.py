"""
scripts/_sow_extractor.py — Anthropic Messages API client for SOW extraction.

Reads a SOW document (.docx / .pdf / .md / .txt), sends it to Claude with the
prompt at templates/prompts/sow_to_hierarchy.md, and returns a parsed hierarchy
dict ready to be written to hierarchy.yaml.

No dependency on the `anthropic` SDK — uses the existing _common.http() helper
which already handles SSL fallback and curl fallback.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from pathlib import Path

# Defensive path bootstrap so this module is importable from anywhere.
_here = Path(__file__).resolve().parent
if str(_here) not in sys.path:
    sys.path.insert(0, str(_here))
if str(_here.parent) not in sys.path:
    sys.path.insert(0, str(_here.parent))

from _common import http  # type: ignore  # noqa: E402
from _project import TOOLKIT_ROOT  # type: ignore  # noqa: E402

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-opus-4-6"
DEFAULT_MAX_TOKENS = 16000

PROMPT_PATH = TOOLKIT_ROOT / "templates" / "prompts" / "sow_to_hierarchy.md"


class SOWExtractionError(Exception):
    pass


# --------------------------------------------------------------------------- #
# SOW text extraction
# --------------------------------------------------------------------------- #
def extract_sow_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if not path.exists():
        raise SOWExtractionError(f"SOW file not found: {path}")
    if suffix in (".md", ".txt"):
        return path.read_text(encoding="utf-8")
    if suffix == ".docx":
        return _extract_docx(path)
    if suffix == ".pdf":
        return _extract_pdf(path)
    raise SOWExtractionError(
        f"unsupported SOW format '{suffix}' "
        f"(supported: .docx, .pdf, .md, .txt)"
    )


def _extract_docx(path: Path) -> str:
    try:
        import docx  # python-docx
    except ImportError:
        sys.stderr.write(
            "ERROR: python-docx not installed. Run: "
            "pip install --break-system-packages python-docx\n"
        )
        raise
    doc = docx.Document(str(path))
    lines: list[str] = []
    for para in doc.paragraphs:
        if para.text.strip():
            lines.append(para.text)
    # Tables are often where scope/deliverable grids live
    for tbl in doc.tables:
        for row in tbl.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append(" | ".join(cells))
    return "\n".join(lines)


def _extract_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # pypdf >= 4
    except ImportError:
        sys.stderr.write(
            "ERROR: pypdf not installed. Run: "
            "pip install --break-system-packages pypdf\n"
        )
        raise
    reader = PdfReader(str(path))
    return "\n\n".join(
        page.extract_text() or "" for page in reader.pages
    )


# --------------------------------------------------------------------------- #
# Anthropic API call
# --------------------------------------------------------------------------- #
def _call_claude(api_key: str, system_prompt: str, user_content: str,
                 model: str, max_tokens: int) -> dict:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_content}],
    }
    code, resp = http("POST", ANTHROPIC_URL, headers, body=body)
    if code != 200:
        snippet = (str(resp)[:500]) if resp else "(no body)"
        raise SOWExtractionError(
            f"Anthropic API call failed: HTTP {code}: {snippet}"
        )
    if not isinstance(resp, dict):
        raise SOWExtractionError(
            f"Anthropic API returned non-JSON body: {str(resp)[:400]}"
        )
    return resp


def _extract_assistant_text(resp: dict) -> str:
    content = resp.get("content", [])
    parts = [blk.get("text", "")
             for blk in content if isinstance(blk, dict)
             and blk.get("type") == "text"]
    text = "\n".join(p for p in parts if p)
    if not text.strip():
        raise SOWExtractionError(f"empty assistant response: {json.dumps(resp)[:400]}")
    return text


_JSON_OBJECT = re.compile(r"\{[\s\S]*\}")


def _parse_hierarchy_json(text: str) -> dict:
    # Strip optional ```json fences
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        # Fall back to the first top-level {...} object the model emitted.
        m = _JSON_OBJECT.search(t)
        if not m:
            raise SOWExtractionError(
                f"could not find JSON object in response: {t[:400]}"
            )
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError as e:
            raise SOWExtractionError(
                f"JSON parse error: {e}; first 400 chars: {t[:400]}"
            )


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def extract_hierarchy(api_key: str, project_cfg: dict, sow_text: str,
                      standard_dod: list[str], *,
                      model: str = DEFAULT_MODEL,
                      max_tokens: int = DEFAULT_MAX_TOKENS) -> tuple[dict, dict]:
    """Run the SOW-to-hierarchy extraction.

    Returns (hierarchy_dict, run_audit) where run_audit captures input hash,
    model, token usage, and timestamps for the audit log.
    """
    if not PROMPT_PATH.exists():
        raise SOWExtractionError(f"prompt template not found: {PROMPT_PATH}")
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8")

    project_context = {
        "title": project_cfg["project"]["title"],
        "short_description": project_cfg["project"]["short_description"],
        "cloud": project_cfg["project"]["cloud"],
        "cloud_label": project_cfg["project"]["cloud_label"],
        "primary_region": project_cfg["scaffold"].get("primary_region"),
        "runtime": project_cfg["scaffold"].get("runtime", {}),
        "secrets_store": project_cfg["scaffold"].get("secrets_store"),
        "encryption": project_cfg["scaffold"].get("encryption"),
    }

    user_content = (
        "PROJECT_CONTEXT:\n"
        + json.dumps(project_context, indent=2)
        + "\n\nSTANDARD_DOD:\n"
        + json.dumps(standard_dod, indent=2)
        + "\n\nSOW_TEXT:\n<<<SOW_START>>>\n"
        + sow_text
        + "\n<<<SOW_END>>>"
    )

    input_hash = hashlib.sha256(
        (system_prompt + "|" + user_content).encode("utf-8")
    ).hexdigest()

    t0 = time.time()
    resp = _call_claude(api_key, system_prompt, user_content,
                        model=model, max_tokens=max_tokens)
    t1 = time.time()

    text = _extract_assistant_text(resp)
    hierarchy = _parse_hierarchy_json(text)

    audit = {
        "model": resp.get("model", model),
        "stop_reason": resp.get("stop_reason"),
        "usage": resp.get("usage", {}),
        "input_sha256": input_hash,
        "elapsed_sec": round(t1 - t0, 2),
        "sow_bytes": len(sow_text),
        "response_bytes": len(text),
        "prompt_path": str(PROMPT_PATH),
    }
    return hierarchy, audit


# --------------------------------------------------------------------------- #
# Standard DoD helper — single source of truth
# --------------------------------------------------------------------------- #
DEFAULT_STANDARD_DOD: list[str] = [
    "Code builds and syntax-checks locally",
    "Unit tests added or updated where applicable",
    "IaC lint clean for any infra changes",
    "No hardcoded account/project IDs, ARNs, PATs, or credentials",
    "Secrets fetched via the project's secrets store at runtime",
    "Encryption at rest per project.yaml",
    "No DELETE / DROP / TRUNCATE added (standing no-deletion policy)",
    "Logging added for happy path and error path",
    "Docs updated in docs/ or inline docstrings",
    "PR title is [AB#<WorkItemId>] <Task Title>",
    "Branch named feature/AB-<WorkItemId>-<slug>",
    "1 approving review + required checks green",
]
