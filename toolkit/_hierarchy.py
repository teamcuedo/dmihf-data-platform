"""
scripts/_hierarchy.py — hierarchy.yaml loader, validator, and ADO poster.

Responsibilities
  - Load projects/<slug>/hierarchy.yaml
  - Validate shape, codes, Gherkin AC, count bounds (mirrors hierarchy.schema.json)
  - Post the full hierarchy to Azure DevOps, idempotent via WIQL lookup
    (exists? → skip; not exists? → POST with parent link)

ADO details are delegated to the caller via an `ado_client` object that exposes:
    ado_client.find_by_title(title) -> int | None   (WIQL lookup)
    ado_client.create(wi_type, fields, parent_id) -> int
This keeps _hierarchy.py testable without live ADO.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

# Defensive path bootstrap so this module is importable from anywhere.
_here = Path(__file__).resolve().parent
if str(_here) not in sys.path:
    sys.path.insert(0, str(_here))
if str(_here.parent) not in sys.path:
    sys.path.insert(0, str(_here.parent))

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "ERROR: PyYAML not installed. Run: "
        "pip install --break-system-packages pyyaml\n"
    )
    raise

from _project import TOOLKIT_ROOT  # type: ignore  # noqa: E402

HIERARCHY_SCHEMA = TOOLKIT_ROOT / "templates" / "schemas" / "hierarchy.schema.json"


class HierarchyError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Validator
# --------------------------------------------------------------------------- #
_GHERKIN = re.compile(r"^Given .+ when .+ then .+$")


def _errs_node(node: Any, schema: dict, defs: dict, path: str) -> list[str]:
    errs: list[str] = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            errs.append(f"{path}: unsupported $ref '{ref}'")
            return errs
        return _errs_node(node, defs[ref.rsplit("/", 1)[-1]], defs, path)

    t = schema.get("type")
    if t == "object":
        if not isinstance(node, dict):
            errs.append(f"{path}: expected object, got {type(node).__name__}")
            return errs
        for req in schema.get("required", []):
            if req not in node:
                errs.append(f"{path}: missing required '{req}'")
        allowed = set(schema.get("properties", {}).keys())
        if schema.get("additionalProperties") is False:
            for k in node:
                if k not in allowed:
                    errs.append(f"{path}: unknown key '{k}'")
        for k, sub in schema.get("properties", {}).items():
            if k in node:
                errs.extend(_errs_node(node[k], sub, defs, f"{path}.{k}"))
    elif t == "array":
        if not isinstance(node, list):
            errs.append(f"{path}: expected array, got {type(node).__name__}")
            return errs
        mn, mx = schema.get("minItems"), schema.get("maxItems")
        if mn is not None and len(node) < mn:
            errs.append(f"{path}: too few items ({len(node)} < {mn})")
        if mx is not None and len(node) > mx:
            errs.append(f"{path}: too many items ({len(node)} > {mx})")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(node):
                errs.extend(_errs_node(item, item_schema, defs, f"{path}[{i}]"))
    elif t == "string":
        if not isinstance(node, str):
            errs.append(f"{path}: expected string, got {type(node).__name__}")
            return errs
        if "minLength" in schema and len(node) < schema["minLength"]:
            errs.append(f"{path}: too short (min {schema['minLength']})")
        if "maxLength" in schema and len(node) > schema["maxLength"]:
            errs.append(f"{path}: too long (max {schema['maxLength']})")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], node):
            errs.append(
                f"{path}: value '{node[:60]}' does not match pattern "
                f"{schema['pattern']!r}"
            )
        if "enum" in schema and node not in schema["enum"]:
            errs.append(f"{path}: not in enum {schema['enum']}")
    return errs


# --------------------------------------------------------------------------- #
# Public: load + validate
# --------------------------------------------------------------------------- #
def load_hierarchy(hierarchy_path: Path) -> dict:
    if not hierarchy_path.exists():
        raise HierarchyError(f"hierarchy file not found: {hierarchy_path}")
    try:
        data = yaml.safe_load(hierarchy_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise HierarchyError(f"YAML parse error in {hierarchy_path}: {e}") from e
    if not isinstance(data, dict):
        raise HierarchyError(f"{hierarchy_path}: top-level must be a mapping")

    schema = json.loads(HIERARCHY_SCHEMA.read_text(encoding="utf-8"))
    defs = schema.get("$defs", {})
    errs = _errs_node(data, schema, defs, "$")
    if errs:
        raise HierarchyError(
            f"hierarchy.yaml validation failed ({len(errs)} issues):\n  - "
            + "\n  - ".join(errs)
        )

    # Cross-check: code numbering is sequential and consistent
    features = data["features"]
    for fi, feat in enumerate(features, 1):
        if feat["code"] != f"F{fi}":
            raise HierarchyError(
                f"feature {fi} code '{feat['code']}' expected 'F{fi}'"
            )
        for si, story in enumerate(feat["stories"], 1):
            want = f"S{fi}.{si}"
            if story["code"] != want:
                raise HierarchyError(
                    f"{feat['code']} story {si} code '{story['code']}' "
                    f"expected '{want}'"
                )
            for ti, task in enumerate(story["tasks"], 1):
                want_t = f"T{fi}.{si}.{ti}"
                if task["code"] != want_t:
                    raise HierarchyError(
                        f"{story['code']} task {ti} code '{task['code']}' "
                        f"expected '{want_t}'"
                    )

    return data


def counts(hierarchy: dict) -> dict[str, int]:
    feats = hierarchy["features"]
    stories = sum(len(f["stories"]) for f in feats)
    tasks = sum(len(s["tasks"]) for f in feats for s in f["stories"])
    return {
        "epics": 1,
        "features": len(feats),
        "stories": stories,
        "tasks": tasks,
        "total": 1 + len(feats) + stories + tasks,
    }


# --------------------------------------------------------------------------- #
# Field builders for ADO POST
# --------------------------------------------------------------------------- #
def _labels_html(labels: list[str]) -> str:
    if not labels:
        return ""
    chips = " ".join(
        f'<span style="background:#eef;border-radius:3px;padding:1px 6px;'
        f'margin-right:4px;font-family:monospace;font-size:90%">{l}</span>'
        for l in labels
    )
    return f"<p><strong>Labels:</strong> {chips}</p>"


def _sow_html(sow_ref: str) -> str:
    return f"<p><strong>SOW:</strong> <code>{sow_ref}</code></p>"


def build_description_html(node: dict, *, include_labels: bool,
                           extra_sections: dict[str, str] | None = None) -> str:
    """HTML body used for ADO System.Description. labels embedded when the
    project's ADO user can't create Tag definitions."""
    parts = [_sow_html(node["sow_ref"])]
    if include_labels and node.get("labels"):
        parts.append(_labels_html(node["labels"]))
    parts.append(f"<p>{node['description']}</p>")
    for heading, body in (extra_sections or {}).items():
        parts.append(f"<h4>{heading}</h4>{body}")
    return "\n".join(parts)


def story_extra_sections(story: dict) -> dict[str, str]:
    ac_list = "".join(f"<li>{ac}</li>" for ac in story["ac"])
    sections = {"Acceptance criteria": f"<ul>{ac_list}</ul>"}
    if story.get("tech_notes"):
        sections["Tech notes"] = f"<p>{story['tech_notes']}</p>"
    return sections


def task_extra_sections(standard_dod: list[str]) -> dict[str, str]:
    dod = "".join(f"<li>{d}</li>" for d in standard_dod)
    return {"Definition of Done": f"<ul>{dod}</ul>"}


# --------------------------------------------------------------------------- #
# Poster
# --------------------------------------------------------------------------- #
# ado_client is intentionally a duck-typed dependency — see module docstring.
def post_hierarchy(hierarchy: dict, *, use_tags: bool,
                   ado_client: Any,
                   report_sink: Callable[[dict], None] | None = None) -> dict:
    """Walk Epic → Features → Stories → Tasks and create whatever's missing in ADO.

    Returns a nested report with per-item status (created / existed).
    """
    report: dict = {"epic": None, "features": []}

    epic_node = hierarchy["epic"]
    epic_fields = {
        "System.Title": epic_node["title"],
        "System.Description": build_description_html(
            epic_node, include_labels=not use_tags),
    }
    if use_tags and epic_node.get("labels"):
        epic_fields["System.Tags"] = "; ".join(epic_node["labels"])
    epic_id = ado_client.find_by_title(epic_node["title"])
    if epic_id:
        report["epic"] = {"id": epic_id, "existed": True,
                          "title": epic_node["title"]}
    else:
        epic_id = ado_client.create("Epic", epic_fields, parent_id=None)
        report["epic"] = {"id": epic_id, "existed": False,
                          "title": epic_node["title"]}
    if report_sink:
        report_sink({"node": "epic", **report["epic"]})

    for feat in hierarchy["features"]:
        feat_fields = {
            "System.Title": feat["title"],
            "System.Description": build_description_html(
                feat, include_labels=not use_tags),
        }
        if use_tags and feat.get("labels"):
            feat_fields["System.Tags"] = "; ".join(feat["labels"])
        feat_id = ado_client.find_by_title(feat["title"])
        if feat_id:
            feat_status = {"id": feat_id, "existed": True,
                           "title": feat["title"], "stories": []}
        else:
            feat_id = ado_client.create("Feature", feat_fields,
                                        parent_id=epic_id)
            feat_status = {"id": feat_id, "existed": False,
                           "title": feat["title"], "stories": []}
        if report_sink:
            report_sink({"node": "feature", **{k: feat_status[k]
                                               for k in ("id", "existed", "title")}})

        for story in feat["stories"]:
            story_fields = {
                "System.Title": story["title"],
                "System.Description": build_description_html(
                    story, include_labels=not use_tags,
                    extra_sections=story_extra_sections(story)),
            }
            if use_tags and story.get("labels"):
                story_fields["System.Tags"] = "; ".join(story["labels"])
            story_id = ado_client.find_by_title(story["title"])
            if story_id:
                story_status = {"id": story_id, "existed": True,
                                "title": story["title"], "tasks": []}
            else:
                story_id = ado_client.create("User Story", story_fields,
                                             parent_id=feat_id)
                story_status = {"id": story_id, "existed": False,
                                "title": story["title"], "tasks": []}
            if report_sink:
                report_sink({"node": "story", **{k: story_status[k]
                                                 for k in ("id", "existed", "title")}})

            for task in story["tasks"]:
                task_fields = {
                    "System.Title": task["title"],
                    "System.Description": build_description_html(
                        task, include_labels=not use_tags,
                        extra_sections=task_extra_sections(
                            hierarchy["standard_dod"])),
                }
                if use_tags and task.get("labels"):
                    task_fields["System.Tags"] = "; ".join(task["labels"])
                task_id = ado_client.find_by_title(task["title"])
                if task_id:
                    task_status = {"id": task_id, "existed": True,
                                   "title": task["title"]}
                else:
                    task_id = ado_client.create("Task", task_fields,
                                                parent_id=story_id)
                    task_status = {"id": task_id, "existed": False,
                                   "title": task["title"]}
                if report_sink:
                    report_sink({"node": "task", **task_status})
                story_status["tasks"].append(task_status)

            feat_status["stories"].append(story_status)

        report["features"].append(feat_status)

    return report
