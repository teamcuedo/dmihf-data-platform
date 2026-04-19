# PROJECT_LOG.md — DMI Housing Finance Data Platform

Single source of truth for standing policies, locked decisions, decision log,
and open questions. Updated at the end of every phase.

---

## Standing policy: NO DELETIONS without explicit approval

> Verbatim from project owner:
> *"In this entire project and pipeline don't delete anything without my
> confirmation. Ask for approval if you really need to delete any resource."*

Applies to **every** resource in **every** system: AWS (S3 objects, Redshift
objects, DMS tasks, Lambdas, CFN stacks, IAM roles, Secrets, KMS keys, CW
log groups), Azure DevOps (projects, work items, areas, iterations, repos),
GitHub (repos, branches, files, releases), and local files inside the repo.

Enforcement:
- `scripts/_common.py::http()` blocks HTTP `DELETE` unless called with
  `allow_delete=True`. That flag is only ever set by a CLI flag named
  `--allow-delete` which must be paired with user approval in chat.
- CloudFormation stacks use `DeletionPolicy: Retain` for stateful resources
  (Redshift cluster, S3 buckets, KMS keys, Secrets, IAM roles).
- Retention jobs (90-day Gold snapshot rotation) are implemented as **logical
  soft-deletes** (marking rows inactive) — never `DROP`/`TRUNCATE`.
- Any hard-delete requirement must be raised as a dedicated ADO Task, approved
  in writing, and executed with a witness paste of the pre-delete state.

---

## Locked scope (DEV environment only)

| # | Item | Decision |
|---|------|----------|
| 1 | Environment | **DEV only** in this iteration. UAT/PROD are future phases. |
| 2 | AWS account model | **Single account**, shared DEV workloads. |
| 3 | Primary region | `ap-south-1` (Mumbai). |
| 4 | IaC tool | **AWS CloudFormation** (YAML). Placeholder values in this repo. |
| 5 | Runtime | **Python 3.12** for all Lambdas. |
| 6 | Warehouse | **Amazon Redshift (provisioned)**. Sizing placeholder; tune later. |
| 7 | Ingestion | **AWS DMS** full load + ongoing CDC **direct to Redshift**. No S3 Bronze landing. |
| 8 | Sources in scope | **LOS + LMS** (MySQL on AWS RDS) — ~10 tables total. |
| 9 | Sources OUT of scope | MSSQL (Navision + MSSQL archival) and the CSV archival source. |
| 10 | Architecture | **Medallion** — Bronze (Redshift raw) → Silver (cleansed/conformed) → Gold (datamarts for Tableau). |
| 11 | SLA cadence | **Daily** refresh. No intra-day/streaming. |
| 12 | Retention | **90 days** on Gold snapshots (logical/soft). |
| 13 | Schema drift | **Auto-propagate** from source to Bronze, alert on incompatible changes. |
| 14 | DMS restart on failure | **Manual** (ops-triggered, not auto). |
| 15 | PII access | **No PII reads** by Lambdas/ETL. Mask/hash at Bronze→Silver boundary. |
| 16 | Encryption | **AWS-managed KMS** keys (not customer-managed yet). |
| 17 | Secrets | **AWS Secrets Manager**. Fetched by name at runtime by Python helper. |
| 18 | IAM roles | **User-provided** (DMS role, Lambda exec roles, Redshift COPY role). We reference ARNs via CFN parameters. |
| 19 | CI/CD source of truth | **GitHub** (not ADO Repos). ADO = work tracking only. |
| 20 | Default branch | `workflow-automate` (protected). Switched from `main`. |
| 21 | Feature branches | `feature/AB-<WorkItemId>-<slug>` — one branch = one work item = one PR. |
| 22 | Merge rule | 1 approving review, no stale reviews, all conversations resolved, required checks green. |
| 23 | PR title | `[AB#<WorkItemId>] <Task Title>`. |
| 24 | Commit style | **Conventional Commits** (`feat:`, `fix:`, `chore:`, `docs:`, `test:`, `refactor:`). |
| 25 | CODEOWNERS | `* @teamcuedo` (single owner for DEV). |
| 26 | ADO org | `cuedoanalytics`. |
| 27 | ADO project | `dmi-hf-data-platform` (process: Agile, VCS: Git, visibility: private). |
| 28 | ADO area path | `dmi-hf-data-platform\Platform`. |
| 29 | ADO iteration | `Sprint 1` — 2026-04-20 → 2026-05-03 (2-week window). |
| 30 | GitHub repo | `teamcuedo/dmihf-data-platform` (private). |
| 31 | Boards ↔ GitHub link | Manual one-time OAuth handshake via Azure Boards UI (cannot be automated with PAT). |
| 32 | POC | teamcuedo@gmail.com (sole reviewer/approver for DEV). |

---

## Decision log

| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-04-19 | Adopt the 32-item locked scope above. | Phase 1.2 Confirmation Gate closed — owner answered all clarifying questions in batch. |
| 2026-04-19 | Standing rule: no deletions without approval. | Owner instruction. Encoded in `_common.py::http()` DELETE guard. |
| 2026-04-19 | Run all ADO/GitHub bootstrap scripts **locally** on the owner's machine, not in Cowork sandbox. | Cowork sandbox egress proxy blocks `dev.azure.com`, `vssps.dev.azure.com`, `api.github.com`. Local execution with `.secrets/pats.env` works. |
| 2026-04-19 | Project created on `cuedoanalytics` org (new), not original `Cuedo` org. | Owner consolidated ADO tenancy. |
| 2026-04-19 | DMS writes **directly** to Redshift; no intermediate S3 Bronze. | Keeps pipeline simple for ~10-table DEV scope; fewer moving parts. S3 landing can be retrofitted later if volume grows. |
| 2026-04-19 | Bronze soft-delete retention; no hard `DROP`/`TRUNCATE` anywhere. | Consequence of standing no-deletion policy. |

---

## Open questions (tracked until resolved)

| # | Question | Owner | Status |
|---|----------|-------|--------|
| O-1 | Final list of ~10 source tables (LOS + LMS) with business names and PII columns. | Owner | Pending — need before etl/sql DDL work starts. |
| O-2 | Redshift cluster sizing (node type, node count) for DEV. | Owner | Pending — CFN template uses parameterized placeholder. |
| O-3 | KMS key policy overrides (if any) — currently AWS-managed default. | Owner | Open. |
| O-4 | DMS replication instance sizing (class + storage). | Owner | Pending — CFN placeholder. |
| O-5 | Tableau workspace / project name for Gold consumption. | Owner | Pending — not blocking DEV pipeline. |
| O-6 | CloudWatch alarm notification channels (SNS topic? email? Slack?). | Owner | Pending — alarms currently emit to a parameterized SNS topic ARN. |

---

## Phase status

| Phase | Name | Status |
|-------|------|--------|
| 1.1 | SOW ingest + parse | Done |
| 1.2 | Confirmation Gate (32 Qs) | Done |
| 1.3 | ADO + GitHub bootstrap (project, branch protection, scaffold commit, work-item tree) | In progress |
| 1.4 | CFN skeletons for DMS + Redshift | Not started |
| 1.5 | Bronze → Silver → Gold SQL scaffolding | Not started |
| 2.x | Implementation per Task, one PR each | Not started |
| 3.x | End-to-end DEV smoke test | Not started |

---

*This file is the canonical project memory. If any claim elsewhere contradicts
this file, **this file wins** unless it is updated with a new dated entry.*
