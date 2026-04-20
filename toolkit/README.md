# scripts/toolkit/

Multi-SOW generic delivery pipeline. Each project under `projects/<slug>/`
drives its own Epic → Feature → Story → Task hierarchy and its own GitHub
repo scaffold.

## Pipeline

    SOW file                             templates/scaffold/
         │                                     │
         ▼                                     ▼
    10_sow_to_hierarchy.py             20_bootstrap_project.py
    (Claude Messages API)                      │
         │                                     ▼
         ▼                             projects/<slug>/hierarchy.yaml
    projects/<slug>/hierarchy.yaml           + project.yaml
                                               │
                                               ▼
                                 ┌────────────────────────────┐
                                 │ ADO iteration + work items │
                                 │ GitHub repo + scaffold     │
                                 │ Default branch + protection│
                                 └────────────────────────────┘

## Scripts

| File | What it does |
|------|--------------|
| `10_sow_to_hierarchy.py` | Reads `projects/<slug>/project.yaml` and the referenced SOW file; calls Claude; validates against `hierarchy.schema.json`; writes `hierarchy.yaml` (or `hierarchy.proposed.yaml` if one already exists). |
| `20_bootstrap_project.py` | Runs 6 stages: ensure ADO iteration, create GH repo, commit scaffold to the working branch, set default branch, apply branch protection, post the full work-item tree to ADO with parent links. |

## Shared modules

| File | Purpose |
|------|---------|
| `_project.py` | Loads & validates `projects/<slug>/project.yaml`. Provides `load_project()`, `flatten_context()`, and the `CLOUD_PROFILES` dict keyed by `aws` / `gcp` / `azure`. |
| `_scaffold.py` | Renders `templates/scaffold/common/` + `templates/scaffold/<cloud>/` overlays. Text files get `{{dotted.path}}` substitution; binary files are passed through. |
| `_hierarchy.py` | Loads `hierarchy.yaml`, validates against `hierarchy.schema.json`, and posts work items to ADO (WIQL lookup + JSON-Patch POST with parent link). |
| `_sow_extractor.py` | Reads `.docx` / `.pdf` / `.md` / `.txt` SOWs and calls `https://api.anthropic.com/v1/messages` via the stdlib `http()` helper in `_common.py` — no `anthropic` SDK required. |

## Typical flow for a new SOW

    # 1. Create project scaffold
    mkdir -p projects/<slug>
    cp <your-sow>.docx projects/<slug>/
    # author projects/<slug>/project.yaml (see templates/schemas/project.schema.json)

    # 2. Extract hierarchy from SOW
    python3 scripts/toolkit/10_sow_to_hierarchy.py --project <slug>          # dry-run
    python3 scripts/toolkit/10_sow_to_hierarchy.py --project <slug> --apply  # call Claude

    # 3. Review projects/<slug>/hierarchy.yaml (edit as needed — source of truth)

    # 4. Bootstrap ADO + GitHub
    python3 scripts/toolkit/20_bootstrap_project.py --project <slug>                  # dry-run
    python3 scripts/toolkit/20_bootstrap_project.py --project <slug> --apply          # execute

## Safety rails

* Dry-run by default. `--apply` required for any mutation or API call.
* `10_*` never overwrites an existing `hierarchy.yaml` — it writes
  `hierarchy.proposed.yaml` instead (no-deletion policy).
* Sanity thresholds on extraction: 3-40 features, 5-500 tasks.
* Every extraction run drops `hierarchy.run.<UTC>.json` for audit.
* `20_*` uses WIQL to find existing work items by title and **skips** them
  rather than creating duplicates. Branch protection is a soft-skip on 403
  (GitHub Free limitation on private repos).

## Path bootstrap

Every toolkit module adds `scripts/` (for `_common`) and `scripts/toolkit/`
(for sibling modules) to `sys.path` at import time. This keeps the scripts
runnable directly without installing the toolkit as a package.
