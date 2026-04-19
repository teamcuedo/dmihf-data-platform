# DMI Housing Finance — Data Platform (AWS → Amazon Redshift)

Centralized data platform that consolidates DMI HF's operational data into a Redshift warehouse powering Tableau dashboards and analytics.

## Links

- **Azure DevOps:** https://dev.azure.com/cuedoanalytics/dmi-hf-data-platform
- **SOW:** tracked internally (single source of truth)
- **Primary region:** `ap-south-1` (Mumbai)

## Current scope (DEV environment only)

- **Sources:** LOS and LMS (MySQL on AWS RDS). ~10 tables total.
- **Pipeline:** DMS (full + CDC) → Redshift Bronze → Silver (in-Redshift ETL) → Gold (datamarts).
- **Cadence:** daily.
- **Retention:** 90 days on Gold snapshots.
- **IaC:** CloudFormation.
- **Runtime:** Python 3.12 for Lambdas.
- **Encryption:** AWS-managed KMS keys.
- **Secrets:** AWS Secrets Manager, fetched at runtime by name.

MSSQL sources (Navision, MSSQL archival) and the CSV archival source are **out of scope** for the current iteration. See `PROJECT_LOG.md` for the full decision log.

## Repository layout

```
iac/cloudformation/   # All CFN templates (networking, DMS, Redshift, Lambda, observability)
lambdas/              # Python 3.12 Lambda handlers
etl/sql/              # Redshift DDL + ETL stored procedures (Bronze → Silver → Gold)
docs/                 # Architecture notes, runbooks, data dictionary
scripts/              # One-off bootstrap/ops scripts (local-run)
.github/              # PR template, CODEOWNERS, Actions workflows
```

## Branch & PR policy

- **Default branch:** `workflow-automate` (protected).
- **Feature branches:** `feature/AB-<WorkItemId>-<slug>` — one branch = one work item = one PR.
- **Merge rule:** 1 approving review, no stale reviews, all conversations resolved, required status checks green.
- **PR title:** `[AB#<WorkItemId>] <Task Title>`.
- **PR body:** uses `.github/pull_request_template.md`.
- **Commits:** Conventional Commits (`feat:`, `fix:`, `chore:`, `docs:`, `test:`, `refactor:`).

## Secrets policy

- `.secrets/` is ignored and never committed.
- Production secrets live in AWS Secrets Manager and are fetched by name at runtime.
- No ARNs, account IDs, PATs, or credentials are hardcoded anywhere in this repo.

## Standing policy: no deletions without explicit approval

See `PROJECT_LOG.md`.
