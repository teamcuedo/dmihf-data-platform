# scripts/legacy/

Pre-refactor, DMI-specific scripts. Kept on disk as an audit trail of the
original delivery run. **No longer the active code path** — new work goes
through `scripts/toolkit/`.

## Contents

| File | Purpose |
|------|---------|
| `00_verify_tokens.py` | Probe ADO PAT and GitHub PAT with a read-only call. |
| `01_ado_project.py` | Create the `cuedoanalytics/dmi-hf-data-platform` ADO project. |
| `02_run_bootstrap.py` | DMI-specific orchestrator (hardcoded to `data/ado_hierarchy.py` and `data/scaffold/`). |
| `03_commit_project_to_repo.py` | Commit a local directory tree to a GitHub branch. Still useful for committing the toolkit itself to GitHub. |
| `data/ado_hierarchy.py` | Python manifest: 1 Epic + 11 Features + 26 Stories + 42 Tasks for DMI. |
| `data/scaffold/` | DMI-specific scaffold tree (was committed to `teamcuedo/dmihf-data-platform`). |

## What superseded these

The DMI manifest (`data/ado_hierarchy.py`) was converted to
`projects/dmihf/hierarchy.yaml` — the source of truth going forward — by
`migrate_dmihf.py` in the scratch workspace. Going forward,
`scripts/toolkit/10_sow_to_hierarchy.py` generates `hierarchy.yaml` from any
SOW via the Anthropic Messages API.

The DMI scaffold (`data/scaffold/`) was generalized into
`templates/scaffold/{common,aws,gcp,azure}/` with `{{placeholder}}`
substitution, rendered per-project by `scripts/toolkit/_scaffold.py`.

The DMI-specific orchestrator (`02_run_bootstrap.py`) was generalized into
`scripts/toolkit/20_bootstrap_project.py` which reads `project.yaml` +
`hierarchy.yaml` for any project slug.

## Running legacy scripts

The legacy scripts still work if invoked directly — they add both `scripts/`
(for `_common`) and their own dir to `sys.path` at startup.

    python3 scripts/legacy/00_verify_tokens.py
    python3 scripts/legacy/02_run_bootstrap.py --dry-run
    python3 scripts/legacy/03_commit_project_to_repo.py --apply --ab-id 0 --branch feature/... --message "..."
