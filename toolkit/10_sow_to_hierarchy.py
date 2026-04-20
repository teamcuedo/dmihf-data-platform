#!/usr/bin/env python3
"""
10_sow_to_hierarchy.py — SOW → hierarchy.yaml via Claude Messages API.

Reads projects/<slug>/project.yaml and the referenced SOW file, sends both to
Claude with the prompt at templates/prompts/sow_to_hierarchy.md, validates the
result against hierarchy.schema.json, and writes hierarchy.yaml.

Safety rails
  - Dry-run by default (prints plan, skips the API call).
  - If hierarchy.yaml already exists, new output is written to
    hierarchy.proposed.yaml and we NEVER overwrite (per no-deletion policy).
  - Sanity thresholds: <3 or >40 features → abort.
  - Every run writes an audit record to hierarchy.run.<UTC>.json.

Usage
  python3 scripts/10_sow_to_hierarchy.py --project dmihf                 # dry-run
  python3 scripts/10_sow_to_hierarchy.py --project dmihf --apply         # call Claude
  python3 scripts/10_sow_to_hierarchy.py --project dmihf --apply --model claude-sonnet-4-6
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

# Path bootstrap: scripts/ (for _common) + scripts/toolkit/ (for sibling modules).
_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here.parent))
sys.path.insert(0, str(_here))

import yaml  # type: ignore  # noqa: E402

from _common import load_env, print_plan, print_report  # type: ignore  # noqa: E402
from _project import load_project, project_dir, ProjectConfigError  # type: ignore  # noqa: E402
from _hierarchy import load_hierarchy, counts, HierarchyError  # type: ignore  # noqa: E402
from _sow_extractor import (  # type: ignore  # noqa: E402
    extract_sow_text, extract_hierarchy, DEFAULT_STANDARD_DOD,
    DEFAULT_MODEL, SOWExtractionError,
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True, help="project slug under projects/")
    ap.add_argument("--apply", action="store_true",
                    help="call the Anthropic API (without this flag it's a dry-run)")
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help=f"Claude model (default {DEFAULT_MODEL})")
    ap.add_argument("--max-tokens", type=int, default=16000)
    args = ap.parse_args()

    try:
        cfg = load_project(args.project)
    except ProjectConfigError as e:
        print(json.dumps({"ok": False, "error": str(e)}, indent=2))
        return 2

    pdir = project_dir(cfg)
    sow_path = pdir / cfg["sow"]["source_file"]
    hierarchy_path = pdir / cfg["hierarchy_file"]
    proposed_path = pdir / "hierarchy.proposed.yaml"

    steps = [
        ("LOAD", f"project config projects/{args.project}/project.yaml"),
        ("READ", f"SOW document {sow_path.name}"),
        ("CALL", f"Claude {args.model} (max_tokens={args.max_tokens})"),
        ("CHECK", "schema + codes + sanity thresholds"),
        ("WRITE", f"hierarchy.yaml (or hierarchy.proposed.yaml if existing)"),
        ("AUDIT", f"hierarchy.run.<UTC>.json in projects/{args.project}/"),
    ]
    print_plan(f"10_sow_to_hierarchy.py --project {args.project}", steps)

    # Preflight: SOW must exist, env key must be present if --apply
    if not sow_path.exists():
        print(json.dumps({"ok": False,
                          "error": f"SOW not found: {sow_path}"}, indent=2))
        return 2

    report: dict = {
        "ok": True,
        "project": args.project,
        "cloud": cfg["project"]["cloud"],
        "sow_file": str(sow_path.relative_to(pdir.parent.parent)),
        "hierarchy_target": str(hierarchy_path.relative_to(pdir.parent.parent)),
        "stages": {},
    }

    # Dry-run exits here with the plan printed
    if not args.apply:
        print("\nDRY-RUN — no API call performed. Re-run with --apply to execute.\n")
        report["stages"]["dry_run"] = {"ok": True, "skipped": True}
        print_report(report)
        return 0

    env = load_env(__file__)
    api_key = env.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        print(json.dumps({"ok": False,
                          "error": "ANTHROPIC_API_KEY missing from .secrets/pats.env"},
                         indent=2))
        return 2

    # 1. Extract SOW text
    try:
        sow_text = extract_sow_text(sow_path)
    except SOWExtractionError as e:
        report["ok"] = False
        report["stages"]["read"] = {"ok": False, "error": str(e)}
        print_report(report)
        return 2
    report["stages"]["read"] = {"ok": True, "bytes": len(sow_text),
                                "lines": sow_text.count("\n") + 1}

    # 2. Call Claude
    try:
        hierarchy, audit = extract_hierarchy(
            api_key, cfg, sow_text, DEFAULT_STANDARD_DOD,
            model=args.model, max_tokens=args.max_tokens)
    except SOWExtractionError as e:
        report["ok"] = False
        report["stages"]["call"] = {"ok": False, "error": str(e)}
        print_report(report)
        return 2
    report["stages"]["call"] = {"ok": True, **audit}

    # 3. Persist audit record BEFORE validating — so even a failed extraction
    # leaves a trace on disk.
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    audit_path = pdir / f"hierarchy.run.{ts}.json"
    audit_payload = {
        "timestamp_utc": ts,
        "project": args.project,
        "model": args.model,
        "audit": audit,
        "raw_hierarchy": hierarchy,
    }
    audit_path.write_text(json.dumps(audit_payload, indent=2), encoding="utf-8")
    report["stages"]["audit"] = {"ok": True,
                                 "path": str(audit_path.relative_to(pdir.parent.parent))}

    # 4. Write to proposed path first (atomic), then validate
    write_path = hierarchy_path if not hierarchy_path.exists() else proposed_path
    # Use a tmp path so we don't leave a partially-written file behind.
    tmp_path = write_path.with_suffix(write_path.suffix + ".tmp")
    tmp_path.write_text(
        yaml.safe_dump(hierarchy, sort_keys=False, width=100),
        encoding="utf-8",
    )
    try:
        loaded = load_hierarchy(tmp_path)
    except HierarchyError as e:
        report["ok"] = False
        report["stages"]["validate"] = {
            "ok": False,
            "error": str(e),
            "kept_for_inspection": str(tmp_path.relative_to(pdir.parent.parent)),
        }
        print_report(report)
        return 2

    # 5. Sanity thresholds
    c = counts(loaded)
    if c["features"] < 3 or c["features"] > 40 or c["tasks"] < 5 or c["tasks"] > 500:
        report["ok"] = False
        report["stages"]["validate"] = {
            "ok": False,
            "error": (f"sanity threshold breach: features={c['features']} "
                      f"tasks={c['tasks']} (expected 3-40 features, 5-500 tasks)"),
            "kept_for_inspection": str(tmp_path.relative_to(pdir.parent.parent)),
        }
        print_report(report)
        return 2

    # 6. Commit the tmp to its final name (no-delete: we rename over tmp only,
    # never delete an existing hierarchy.yaml)
    tmp_path.replace(write_path)
    report["stages"]["validate"] = {"ok": True, "counts": c}
    report["stages"]["write"] = {
        "ok": True,
        "path": str(write_path.relative_to(pdir.parent.parent)),
        "target_was_existing": write_path.name == "hierarchy.proposed.yaml",
    }

    print_report(report)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
