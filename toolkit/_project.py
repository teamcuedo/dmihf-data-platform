"""
scripts/_project.py — per-project config loader.

Responsibilities
  - Locate and load projects/<slug>/project.yaml
  - Validate against templates/schemas/project.schema.json (minimal validator,
    stdlib-only — not a full JSON-Schema implementation)
  - Compute derived values (iac_tool, compute_dir, cloud_label, cloud_env_block)
    used by the scaffold renderer
  - Provide the `flatten_context()` helper that returns a flat dict of
    {{placeholder}} substitutions

No external deps beyond PyYAML.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError as e:  # pragma: no cover
    sys.stderr.write(
        "ERROR: PyYAML not installed. Run: "
        "pip install --break-system-packages pyyaml\n"
    )
    raise


TOOLKIT_ROOT = Path(__file__).resolve().parent.parent.parent   # workflow_automate/
PROJECTS_DIR = TOOLKIT_ROOT / "projects"
TEMPLATES_DIR = TOOLKIT_ROOT / "templates"
PROJECT_SCHEMA = TEMPLATES_DIR / "schemas" / "project.schema.json"


# --------------------------------------------------------------------------- #
# Derived values per cloud
# --------------------------------------------------------------------------- #
CLOUD_PROFILES: dict[str, dict[str, str]] = {
    "aws": {
        "label":          "AWS",
        "iac_tool":       "CloudFormation",
        "compute_dir":    "lambdas",
        "scaffold_dirs":  "aws",
        "env_block": (
            "# AWS (used locally by deploy scripts; compute uses IAM role at runtime)\n"
            "AWS_REGION=<region>\n"
            "AWS_PROFILE=<local-aws-profile>\n"
        ),
    },
    "gcp": {
        "label":          "Google Cloud",
        "iac_tool":       "Terraform",
        "compute_dir":    "functions",
        "scaffold_dirs":  "gcp",
        "env_block": (
            "# GCP (used locally by deploy scripts; compute uses workload identity at runtime)\n"
            "GCP_PROJECT=<project-id>\n"
            "GCP_REGION=<region>\n"
        ),
    },
    "azure": {
        "label":          "Microsoft Azure",
        "iac_tool":       "Bicep",
        "compute_dir":    "functions",
        "scaffold_dirs":  "azure",
        "env_block": (
            "# Azure (used locally by deploy scripts; compute uses managed identity at runtime)\n"
            "AZURE_SUBSCRIPTION=<subscription-id>\n"
            "AZURE_LOCATION=<region>\n"
        ),
    },
}


# --------------------------------------------------------------------------- #
# Minimal JSON-Schema-ish validator
# --------------------------------------------------------------------------- #
class ProjectConfigError(Exception):
    pass


def _validate(node: Any, schema: dict, path: str = "$") -> list[str]:
    """Return a list of error strings. Empty = valid."""
    errs: list[str] = []
    if "$ref" in schema:  # project.schema.json is flat — refs not used
        return errs
    t = schema.get("type")
    if t == "object":
        if not isinstance(node, dict):
            errs.append(f"{path}: expected object, got {type(node).__name__}")
            return errs
        for req in schema.get("required", []):
            if req not in node:
                errs.append(f"{path}: missing required key '{req}'")
        allowed = schema.get("properties", {}).keys()
        if schema.get("additionalProperties") is False:
            for k in node:
                if k not in allowed:
                    errs.append(f"{path}: unknown key '{k}'")
        for k, sub in schema.get("properties", {}).items():
            if k in node:
                errs.extend(_validate(node[k], sub, f"{path}.{k}"))
    elif t == "array":
        if not isinstance(node, list):
            errs.append(f"{path}: expected array, got {type(node).__name__}")
            return errs
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(node):
                errs.extend(_validate(item, item_schema, f"{path}[{i}]"))
    elif t == "string" or (isinstance(t, list) and "string" in t):
        if node is None and "null" in (t if isinstance(t, list) else []):
            return errs
        if not isinstance(node, str):
            errs.append(f"{path}: expected string, got {type(node).__name__}")
            return errs
        if "pattern" in schema and not re.fullmatch(schema["pattern"], node):
            errs.append(
                f"{path}: value '{node}' does not match pattern {schema['pattern']!r}"
            )
        if "enum" in schema and node not in schema["enum"]:
            errs.append(f"{path}: value '{node}' not in {schema['enum']}")
        if "minLength" in schema and len(node) < schema["minLength"]:
            errs.append(f"{path}: value too short (min {schema['minLength']})")
        if "maxLength" in schema and len(node) > schema["maxLength"]:
            errs.append(f"{path}: value too long (max {schema['maxLength']})")
    elif t == "boolean":
        if not isinstance(node, bool):
            errs.append(f"{path}: expected boolean, got {type(node).__name__}")
    elif t == "number" or t == "integer":
        if not isinstance(node, (int, float)) or isinstance(node, bool):
            errs.append(f"{path}: expected number, got {type(node).__name__}")
    return errs


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def load_project(slug: str) -> dict:
    """Load and validate projects/<slug>/project.yaml. Returns the config dict."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,39}", slug):
        raise ProjectConfigError(
            f"invalid project slug '{slug}' (must be [a-z0-9][a-z0-9-]{{1,39}})"
        )
    project_dir = PROJECTS_DIR / slug
    cfg_path = project_dir / "project.yaml"
    if not cfg_path.exists():
        raise ProjectConfigError(f"project config not found: {cfg_path}")

    raw = cfg_path.read_text(encoding="utf-8")
    try:
        cfg = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise ProjectConfigError(f"YAML parse error in {cfg_path}: {e}") from e
    if not isinstance(cfg, dict):
        raise ProjectConfigError(f"{cfg_path}: top-level must be a mapping")

    schema = json.loads(PROJECT_SCHEMA.read_text(encoding="utf-8"))
    errs = _validate(cfg, schema)
    if errs:
        raise ProjectConfigError(
            f"project.yaml validation failed ({len(errs)} issues):\n  - "
            + "\n  - ".join(errs)
        )

    # Slug consistency check
    if cfg["project"]["slug"] != slug:
        raise ProjectConfigError(
            f"slug mismatch: project.yaml says '{cfg['project']['slug']}' "
            f"but directory is projects/{slug}/"
        )

    cfg["_project_dir"] = str(project_dir)
    cfg["_toolkit_root"] = str(TOOLKIT_ROOT)

    # Derive cloud-specific values
    cloud = cfg["project"]["cloud"]
    profile = CLOUD_PROFILES.get(cloud)
    if profile is None:
        raise ProjectConfigError(f"unknown cloud '{cloud}'")
    cfg["project"]["cloud_label"] = profile["label"]
    cfg["_derived"] = {
        "iac_tool":        profile["iac_tool"],
        "compute_dir":     profile["compute_dir"],
        "scaffold_dirs":   profile["scaffold_dirs"],
        "cloud_env_block": profile["env_block"],
    }
    # Defaults for optional scaffold fields
    cfg.setdefault("scaffold", {}).setdefault("primary_region", "")
    cfg["scaffold"].setdefault(
        "runtime", {"language": "python", "version": "3.12"}
    )
    cfg["scaffold"].setdefault("encryption", "")
    cfg["scaffold"].setdefault("secrets_store", "")
    cfg.setdefault("hierarchy_file", "hierarchy.yaml")
    return cfg


def flatten_context(cfg: dict) -> dict[str, str]:
    """Flatten the nested config into a dict of {{placeholder}} → string values.

    Placeholders use dotted paths, e.g. 'project.title', 'github.owner',
    'scaffold.runtime.version', 'iac_tool' (from _derived).
    """
    ctx: dict[str, str] = {}

    def _walk(node: Any, prefix: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k.startswith("_"):  # skip internal helpers
                    continue
                _walk(v, f"{prefix}.{k}" if prefix else k)
        elif isinstance(node, list):
            ctx[prefix] = ", ".join(str(x) for x in node)
        elif node is None:
            ctx[prefix] = ""
        else:
            ctx[prefix] = str(node)

    _walk(cfg)
    # Surface derived values at the top level
    for k, v in cfg.get("_derived", {}).items():
        ctx[k] = str(v)
    return ctx


def project_dir(cfg: dict) -> Path:
    return Path(cfg["_project_dir"])


def toolkit_root() -> Path:
    return TOOLKIT_ROOT
