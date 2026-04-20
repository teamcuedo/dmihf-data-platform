# scripts/

Delivery toolkit source tree. Layout:

    scripts/
    ├── _common.py         # shared helpers (env, http, ADO/GH headers, reporting)
    ├── legacy/            # pre-refactor, DMI-specific scripts (kept for audit)
    │   ├── 00_verify_tokens.py
    │   ├── 01_ado_project.py
    │   ├── 02_run_bootstrap.py
    │   ├── 03_commit_project_to_repo.py
    │   └── data/
    │       ├── ado_hierarchy.py         # hardcoded DMI manifest
    │       └── scaffold/                # hardcoded DMI scaffold
    └── toolkit/           # multi-SOW generic pipeline (current)
        ├── _project.py         # per-project config loader
        ├── _scaffold.py        # template overlay renderer
        ├── _hierarchy.py       # hierarchy.yaml loader + ADO poster
        ├── _sow_extractor.py   # Anthropic Messages API client
        ├── 10_sow_to_hierarchy.py    # SOW → hierarchy.yaml
        └── 20_bootstrap_project.py   # hierarchy.yaml → ADO + GitHub

## Quick start (multi-SOW)

    # 1. Extract hierarchy from a SOW
    python3 scripts/toolkit/10_sow_to_hierarchy.py --project <slug> --apply

    # 2. Bootstrap ADO project + GitHub repo from hierarchy.yaml
    python3 scripts/toolkit/20_bootstrap_project.py --project <slug> --apply

Each project lives under `projects/<slug>/` with its own `project.yaml`,
`hierarchy.yaml`, and SOW file. See `DESIGN.md` at repo root for the full
architecture.

## `_common.py`

Shared stdlib-only helpers. Both `legacy/` and `toolkit/` scripts add
`scripts/` to `sys.path` so they can import from `_common`.
