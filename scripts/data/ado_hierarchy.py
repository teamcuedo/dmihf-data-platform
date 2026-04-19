"""
scripts/data/ado_hierarchy.py — declarative Epic → Feature → Story → Task manifest.

Single source of truth for what the bootstrap creates in Azure DevOps.
Loaded by scripts/02_run_bootstrap.py.

Every work item has:
  - title          : short, imperative-mood
  - description    : HTML-ready description (ADO renders as Markdown-lite)
  - sow_ref        : citation to the SOW (section / bullet / page)
  - ac (stories)   : Gherkin acceptance criteria
  - tech_notes     : implementation hints (authoring team reads this before coding)
  - dod (tasks)    : Definition of Done
  - labels         : ADO tag list (area, layer, risk)

Hierarchy counts (DEV scope, locked):
  Epics     :  1
  Features  : 11
  Stories   : ~26
  Tasks     : ~55   (one branch + one PR per Task)

Nothing in this file is ADO-specific formatting — 02_run_bootstrap.py
converts each node into the right work-item type at create time.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# Common values
# --------------------------------------------------------------------------- #
AREA_PATH = "dmi-hf-data-platform\\Platform"
ITERATION_PATH = "dmi-hf-data-platform\\Sprint 1"

STANDARD_DOD = [
    "Code builds and syntax-checks locally",
    "Unit tests added or updated where applicable",
    "cfn-lint clean for any CloudFormation changes",
    "No hardcoded account IDs, ARNs, PATs, or credentials",
    "Secrets fetched via AWS Secrets Manager at runtime",
    "Encryption at rest uses AWS-managed KMS keys",
    "No DELETE / DROP / TRUNCATE added (standing no-deletion policy)",
    "Logging added for happy path and error path",
    "Docs updated in docs/ or inline docstrings",
    "PR title is [AB#<WorkItemId>] <Task Title>",
    "Branch named feature/AB-<WorkItemId>-<slug>",
    "1 approving review + required checks green",
]


# --------------------------------------------------------------------------- #
# Epic
# --------------------------------------------------------------------------- #
EPIC = {
    "title": "DMI HF — AWS Data Platform on Amazon Redshift (DEV)",
    "description": (
        "Centralized data platform that consolidates DMI Housing Finance's "
        "operational data (LOS + LMS on MySQL/RDS) into an Amazon Redshift "
        "warehouse following the Medallion architecture (Bronze → Silver → Gold), "
        "powering Tableau analytics. Scope of this Epic: DEV environment only, "
        "single AWS account, ap-south-1, daily cadence, ~10 source tables, "
        "CloudFormation IaC, Python 3.12 Lambdas, AWS-managed KMS, AWS Secrets "
        "Manager. MSSQL sources and the CSV archival source are explicitly OUT "
        "of scope for this iteration."
    ),
    "sow_ref": "SOW §1 Overview; §2 Objectives; §3 Scope",
    "labels": ["epic", "dev", "ap-south-1", "redshift", "medallion"],
}


# --------------------------------------------------------------------------- #
# Features (each with nested stories → tasks)
# --------------------------------------------------------------------------- #
FEATURES: list[dict] = [
    # ---------------------------------------------------------------- F1
    {
        "title": "F1 — Repo, branching, and PR governance",
        "description": (
            "Stand up teamcuedo/dmihf-data-platform with workflow-automate as "
            "the default branch, branch protection, CODEOWNERS, PR template, and "
            "Conventional Commits. Wire Azure Boards ↔ GitHub so PRs reference "
            "ADO work items via [AB#<id>]."
        ),
        "sow_ref": "SOW §6 Delivery model; §7 Governance",
        "labels": ["feature", "ci", "governance"],
        "stories": [
            {
                "title": "S1.1 — GitHub repository scaffolded and protected",
                "description": (
                    "As the delivery lead, I want the GitHub repo initialized "
                    "with scaffold files and branch protection so that all code "
                    "changes flow through reviewed PRs."
                ),
                "sow_ref": "SOW §6.1 Source control",
                "ac": [
                    "Given the repo teamcuedo/dmihf-data-platform, when I inspect the default branch, then it is workflow-automate",
                    "Given a direct push to workflow-automate, when the push is attempted, then GitHub rejects it citing branch protection",
                    "Given a new PR, when it is opened, then the PR template populates automatically",
                    "Given a PR without 1 approving review, when merge is attempted, then the merge button is disabled",
                ],
                "tech_notes": (
                    "Use GitHub REST Git Data API to create the initial commit "
                    "(tree + blob + commit) on workflow-automate, then switch "
                    "the default via PATCH /repos/{o}/{r}. Apply protection via "
                    "PUT /repos/{o}/{r}/branches/{b}/protection."
                ),
                "tasks": [
                    {
                        "title": "T1.1.1 — Commit initial scaffold to workflow-automate",
                        "description": "Push README, PROJECT_LOG, .gitignore, CODEOWNERS, PR template, and empty folder placeholders via Git Data API.",
                        "labels": ["task", "ci", "github"],
                    },
                    {
                        "title": "T1.1.2 — Switch default branch to workflow-automate",
                        "description": "PATCH repo to change default_branch from main → workflow-automate.",
                        "labels": ["task", "ci", "github"],
                    },
                    {
                        "title": "T1.1.3 — Apply branch protection to workflow-automate",
                        "description": "Require 1 review, dismiss stale reviews, resolve conversations, required status checks, linear history, no force push, no deletion.",
                        "labels": ["task", "ci", "github", "governance"],
                    },
                ],
            },
            {
                "title": "S1.2 — Azure Boards ↔ GitHub integration",
                "description": (
                    "As a reviewer, I want ADO work items to auto-link from PRs "
                    "so traceability between SOW → Task → PR is automatic."
                ),
                "sow_ref": "SOW §6.2 Traceability",
                "ac": [
                    "Given a PR titled [AB#123] ..., when the PR is created, then the Boards item shows a GitHub PR link in its Development control",
                    "Given a commit message with 'AB#123', when pushed, then the commit appears under the ADO item's Development control",
                ],
                "tech_notes": (
                    "Boards↔GitHub requires a manual OAuth handshake via the "
                    "Azure Boards UI (Project Settings → GitHub connections). "
                    "PAT-only automation is not supported by Microsoft for this "
                    "step — create a one-time ops runbook entry instead."
                ),
                "tasks": [
                    {
                        "title": "T1.2.1 — Runbook: connect Azure Boards to GitHub",
                        "description": "Write docs/runbooks/boards-github-oauth.md with screenshots-ready steps. User performs the click-through once.",
                        "labels": ["task", "docs", "ci"],
                    },
                    {
                        "title": "T1.2.2 — Verify [AB#<id>] auto-link on a sample PR",
                        "description": "Open a trivial doc PR with title [AB#<id>] and confirm the link appears in ADO.",
                        "labels": ["task", "verification", "ci"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F2
    {
        "title": "F2 — Networking and baseline VPC (CloudFormation)",
        "description": (
            "Create the network foundation the pipeline runs on: VPC, private "
            "subnets across 2 AZs, security groups for DMS/Redshift/Lambda, and "
            "the S3 Gateway VPC endpoint so data movement stays off the public "
            "internet."
        ),
        "sow_ref": "SOW §4 Architecture — Networking",
        "labels": ["feature", "iac", "networking"],
        "stories": [
            {
                "title": "S2.1 — Baseline VPC and subnets",
                "description": "Provision a /20 VPC with 2 private subnets for DMS/Redshift/Lambda.",
                "sow_ref": "SOW §4.1 VPC layout",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then the VPC + 2 private subnets + route tables exist",
                    "Given the stack, when described, then subnets span 2 AZs in ap-south-1",
                ],
                "tech_notes": "iac/cloudformation/10-network.yaml. Parameterize CIDR. Tag all resources with Project=dmi-hf-data-platform.",
                "tasks": [
                    {
                        "title": "T2.1.1 — Author 10-network.yaml (VPC + subnets + RT)",
                        "description": "VPC (default /20), 2 private subnets (/24), 1 public subnet (/24) reserved for future NAT, route tables, associations.",
                        "labels": ["task", "iac", "cfn"],
                    },
                    {
                        "title": "T2.1.2 — Add S3 Gateway VPC endpoint",
                        "description": "Gateway endpoint on the route tables used by private subnets.",
                        "labels": ["task", "iac", "cfn", "networking"],
                    },
                ],
            },
            {
                "title": "S2.2 — Security groups for DMS / Redshift / Lambda",
                "description": "Minimal SGs with least-privilege ingress rules.",
                "sow_ref": "SOW §4.2 Security groups",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then 3 SGs exist: sg-dms, sg-redshift, sg-lambda",
                    "Given sg-dms, when describe, then its ingress is empty and its egress is restricted to sg-redshift:5439 and RDS:3306",
                    "Given sg-redshift, when describe, then its ingress allows sg-dms:5439 and sg-lambda:5439 only",
                ],
                "tech_notes": "iac/cloudformation/20-security-groups.yaml. No 0.0.0.0/0 ingress anywhere.",
                "tasks": [
                    {
                        "title": "T2.2.1 — Author 20-security-groups.yaml",
                        "description": "Define the 3 SGs and their ingress/egress with references to the network stack.",
                        "labels": ["task", "iac", "cfn", "security"],
                    },
                    {
                        "title": "T2.2.2 — Parameterize source RDS endpoints + CIDRs",
                        "description": "Add CFN parameters for LOS/LMS RDS endpoint SG IDs and ports.",
                        "labels": ["task", "iac", "cfn"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F3
    {
        "title": "F3 — Secrets Manager + KMS baseline",
        "description": (
            "Stand up Secrets Manager entries (name-based) for MySQL source "
            "credentials and Redshift admin, both encrypted with the AWS-managed "
            "aws/secretsmanager KMS key. Ship a shared Python helper that "
            "fetches secrets by name at runtime."
        ),
        "sow_ref": "SOW §4.3 Secrets + KMS; §5.2 Runtime access",
        "labels": ["feature", "security", "secrets"],
        "stories": [
            {
                "title": "S3.1 — Secrets entries for MySQL sources and Redshift",
                "description": "Provision 3 Secrets Manager entries as placeholders; real values populated out-of-band by ops.",
                "sow_ref": "SOW §4.3",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then secrets dmihf/dev/mysql-los, dmihf/dev/mysql-lms, dmihf/dev/redshift-admin exist",
                    "Given each secret, when described, then KmsKeyId is aws/secretsmanager (AWS-managed)",
                ],
                "tech_notes": "iac/cloudformation/30-secrets.yaml. Use `AWS::SecretsManager::Secret` with no SecretString initially — values are rotated in by ops.",
                "tasks": [
                    {
                        "title": "T3.1.1 — Author 30-secrets.yaml (3 secrets, AWS KMS)",
                        "description": "Three secrets with the canonical names. No literal values.",
                        "labels": ["task", "iac", "cfn", "security"],
                    },
                    {
                        "title": "T3.1.2 — Document ops rotation runbook",
                        "description": "docs/runbooks/secrets-rotation.md describing how to populate and rotate each secret.",
                        "labels": ["task", "docs"],
                    },
                ],
            },
            {
                "title": "S3.2 — Python helper: get_secret(name) with caching",
                "description": "Shared helper used by every Lambda.",
                "sow_ref": "SOW §5.2",
                "ac": [
                    "Given lambdas/common/secrets.py, when get_secret('dmihf/dev/mysql-los') is called, then Secrets Manager is queried via boto3",
                    "Given two calls within the same Lambda invocation, when the second call fires, then the result is served from the in-memory cache",
                    "Given a missing secret, when the call fires, then a descriptive exception is raised (never a raw ClientError)",
                ],
                "tech_notes": "Single file lambdas/common/secrets.py. Unit tests use moto.",
                "tasks": [
                    {
                        "title": "T3.2.1 — Implement lambdas/common/secrets.py with LRU cache",
                        "description": "Function get_secret(name) → dict. Boto3 SecretsManager client. Structured logging.",
                        "labels": ["task", "lambda", "python"],
                    },
                    {
                        "title": "T3.2.2 — Unit tests for secrets helper",
                        "description": "tests/common/test_secrets.py using moto for Secrets Manager mock.",
                        "labels": ["task", "test", "python"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F4
    {
        "title": "F4 — Source connectivity (LOS + LMS MySQL on RDS)",
        "description": (
            "Register the two MySQL source databases (LOS and LMS) as DMS "
            "source endpoints, verify network reachability from the DMS "
            "replication instance, and confirm read-only DB users with "
            "binlog read privilege exist on the source."
        ),
        "sow_ref": "SOW §3.1 Data sources in scope",
        "labels": ["feature", "dms", "sources"],
        "stories": [
            {
                "title": "S4.1 — DMS source endpoints for LOS and LMS",
                "description": "Create source endpoints referencing the Secrets Manager entries.",
                "sow_ref": "SOW §3.1; §4.4 DMS",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then 2 DMS source endpoints exist: los-src, lms-src",
                    "Given each endpoint, when described, then SecretsManagerAccessRoleArn and SecretsManagerSecretId are set (no inline passwords)",
                    "Given DMS Test Connection, when run, then both endpoints return 'successful'",
                ],
                "tech_notes": "iac/cloudformation/40-dms-endpoints.yaml. Engine name=mysql. SSL mode=require.",
                "tasks": [
                    {
                        "title": "T4.1.1 — Author 40-dms-endpoints.yaml (LOS + LMS)",
                        "description": "Two AWS::DMS::Endpoint resources, SecretsManager-backed auth, SSL=require.",
                        "labels": ["task", "iac", "cfn", "dms"],
                    },
                    {
                        "title": "T4.1.2 — Runbook: verify binlog prerequisites on source",
                        "description": "docs/runbooks/mysql-cdc-prereqs.md — binlog_format=ROW, expire_logs_days ≥ 1, REPLICATION SLAVE + REPLICATION CLIENT grants.",
                        "labels": ["task", "docs", "dms"],
                    },
                ],
            },
            {
                "title": "S4.2 — Table manifest confirmed (~10 tables)",
                "description": "Lock down which LOS/LMS tables are in scope and publish the table manifest file.",
                "sow_ref": "SOW §3.1 Data sources; Appendix A Tables",
                "ac": [
                    "Given docs/data-dictionary/tables.yaml, when opened, then every in-scope table lists columns + PII flag + PK + CDC-eligible flag",
                    "Given the manifest, when counted, then the total equals the agreed ~10",
                ],
                "tech_notes": "Pending O-1 in PROJECT_LOG.md — user confirms final list.",
                "tasks": [
                    {
                        "title": "T4.2.1 — Draft docs/data-dictionary/tables.yaml",
                        "description": "Starter manifest with placeholder rows for each expected table. Owner fills in during implementation.",
                        "labels": ["task", "docs", "data-dictionary"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F5
    {
        "title": "F5 — DMS replication instance + tasks (full + CDC)",
        "description": (
            "Provision the DMS replication instance and two replication tasks "
            "(full load + ongoing CDC) that land source rows directly into the "
            "Bronze schema in Redshift, per the locked decision to skip an S3 "
            "intermediate landing zone for the DEV iteration."
        ),
        "sow_ref": "SOW §4.4 DMS replication",
        "labels": ["feature", "dms", "ingestion"],
        "stories": [
            {
                "title": "S5.1 — DMS replication instance",
                "description": "Create the replication instance in the private subnets with sg-dms attached.",
                "sow_ref": "SOW §4.4.1",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then exactly 1 replication instance exists in the stack",
                    "Given the instance, when described, then publiclyAccessible=false and it sits in 2 private subnets",
                ],
                "tech_notes": "iac/cloudformation/50-dms-replication.yaml. Class + storage via parameters (O-4 pending).",
                "tasks": [
                    {
                        "title": "T5.1.1 — Author 50-dms-replication.yaml (instance + subnet group)",
                        "description": "AWS::DMS::ReplicationInstance + AWS::DMS::ReplicationSubnetGroup, parameterized class/storage.",
                        "labels": ["task", "iac", "cfn", "dms"],
                    },
                ],
            },
            {
                "title": "S5.2 — DMS target endpoint: Redshift",
                "description": "Register the Redshift cluster as a DMS target endpoint.",
                "sow_ref": "SOW §4.4.2",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then 1 target endpoint exists: rs-bronze-tgt",
                    "Given Test Connection on rs-bronze-tgt, when run, then it returns 'successful'",
                ],
                "tech_notes": "Add to 40-dms-endpoints.yaml. Engine=redshift. Uses dmihf/dev/redshift-admin secret.",
                "tasks": [
                    {
                        "title": "T5.2.1 — Append Redshift target endpoint to CFN",
                        "description": "AWS::DMS::Endpoint engineName=redshift, SecretsManager-backed.",
                        "labels": ["task", "iac", "cfn", "dms"],
                    },
                ],
            },
            {
                "title": "S5.3 — DMS tasks: full load + CDC for LOS and LMS",
                "description": "Two replication tasks (one per source DB) performing full-load-and-cdc. Table mappings from docs/data-dictionary/tables.yaml.",
                "sow_ref": "SOW §4.4.3",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then 2 replication tasks exist: los-fullcdc, lms-fullcdc",
                    "Given each task, when status is checked, then migrationType=full-load-and-cdc",
                    "Given schema drift in source, when CDC runs, then new columns propagate to Bronze (auto-propagate policy)",
                    "Given a task failure, when detected, then restart is manual via runbook (per locked decision)",
                ],
                "tech_notes": "iac/cloudformation/51-dms-tasks.yaml. TableMappings built from the manifest. Auto-schema-propagation=true. TargetApplyMode=include-with-settings for identity cols.",
                "tasks": [
                    {
                        "title": "T5.3.1 — Author 51-dms-tasks.yaml (LOS + LMS tasks)",
                        "description": "Two AWS::DMS::ReplicationTask resources with table mappings generated from the manifest.",
                        "labels": ["task", "iac", "cfn", "dms"],
                    },
                    {
                        "title": "T5.3.2 — Runbook: manual DMS task restart",
                        "description": "docs/runbooks/dms-restart.md — how to reload/resume a failed task without duplication.",
                        "labels": ["task", "docs", "dms"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F6
    {
        "title": "F6 — Redshift provisioned cluster + schemas",
        "description": (
            "Provision the Redshift cluster and establish Bronze / Silver / Gold "
            "schemas, plus service roles for DMS and Lambda access. Sizing is "
            "parameterized (O-2 pending)."
        ),
        "sow_ref": "SOW §4.5 Redshift",
        "labels": ["feature", "redshift", "iac"],
        "stories": [
            {
                "title": "S6.1 — Redshift cluster (provisioned, private)",
                "description": "Provisioned cluster, private subnets, AWS-managed KMS at rest.",
                "sow_ref": "SOW §4.5.1",
                "ac": [
                    "Given cfn deploy, when the stack finishes, then 1 provisioned cluster exists, publiclyAccessible=false, encrypted=true with AWS-managed KMS",
                    "Given the cluster, when described, then it sits in the ClusterSubnetGroup referencing the 2 private subnets",
                ],
                "tech_notes": "iac/cloudformation/60-redshift-cluster.yaml. Parameterize NodeType, NumberOfNodes. MasterUsername=admin; MasterPassword from Secrets Manager.",
                "tasks": [
                    {
                        "title": "T6.1.1 — Author 60-redshift-cluster.yaml (cluster + subnet group + parameter group)",
                        "description": "Cluster + ClusterSubnetGroup + ClusterParameterGroup with enable_user_activity_logging=true.",
                        "labels": ["task", "iac", "cfn", "redshift"],
                    },
                ],
            },
            {
                "title": "S6.2 — Bronze / Silver / Gold schemas + service roles",
                "description": "DDL bootstrap that creates schemas and grants.",
                "sow_ref": "SOW §4.5.2 Medallion",
                "ac": [
                    "Given the bootstrap SQL, when executed against the cluster, then schemas bronze, silver, gold exist",
                    "Given the DMS role, when granted, then it has USAGE+CREATE on bronze only (not silver/gold)",
                    "Given the Lambda ETL role, when granted, then it has USAGE on bronze, silver and CREATE on silver, gold",
                    "Given the Tableau reader role, when granted, then it has USAGE on gold only (read-only)",
                ],
                "tech_notes": "etl/sql/bootstrap/00_schemas.sql + 01_roles_grants.sql. Idempotent (IF NOT EXISTS).",
                "tasks": [
                    {
                        "title": "T6.2.1 — Author etl/sql/bootstrap/00_schemas.sql",
                        "description": "CREATE SCHEMA IF NOT EXISTS for bronze/silver/gold.",
                        "labels": ["task", "sql", "redshift"],
                    },
                    {
                        "title": "T6.2.2 — Author etl/sql/bootstrap/01_roles_grants.sql",
                        "description": "Role creation + GRANTs per the role matrix.",
                        "labels": ["task", "sql", "redshift", "security"],
                    },
                    {
                        "title": "T6.2.3 — Lambda: apply bootstrap SQL on deploy",
                        "description": "lambdas/bootstrap_rs/ that runs the bootstrap SQL idempotently via redshift-data API.",
                        "labels": ["task", "lambda", "python"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F7
    {
        "title": "F7 — Bronze → Silver ETL",
        "description": (
            "In-Redshift ETL that transforms raw Bronze tables into cleansed, "
            "conformed Silver tables: type coercion, PII masking, deduplication, "
            "surrogate-key minting, slowly-changing-dimension handling where "
            "applicable."
        ),
        "sow_ref": "SOW §4.6 Medallion — Silver layer",
        "labels": ["feature", "etl", "redshift"],
        "stories": [
            {
                "title": "S7.1 — Silver DDL for the ~10 in-scope tables",
                "description": "Target table DDL with conformed types, constraints, sort/dist keys.",
                "sow_ref": "SOW §4.6.1",
                "ac": [
                    "Given etl/sql/silver/ddl/, when inspected, then each in-scope table has a .sql file",
                    "Given each DDL file, when executed twice, then the second run is a no-op (idempotent)",
                ],
                "tech_notes": "One file per table. SORTKEY on business-time column; DISTKEY on FK or EVEN.",
                "tasks": [
                    {
                        "title": "T7.1.1 — Draft Silver DDL skeletons",
                        "description": "Placeholder .sql per table; real column lists pending O-1.",
                        "labels": ["task", "sql", "redshift"],
                    },
                ],
            },
            {
                "title": "S7.2 — Bronze→Silver stored procs (one per table)",
                "description": "MERGE-style upserts with dedup and PII masking at this boundary.",
                "sow_ref": "SOW §4.6.2 Transformations; SOW §5.3 PII masking",
                "ac": [
                    "Given sp_silver_<table>(), when invoked, then Bronze deltas (by last_cdc_ts) land in Silver via MERGE",
                    "Given a row with PII columns, when transformed, then PII values are masked/hashed in Silver (never raw)",
                    "Given a re-run for the same window, when invoked, then row count and checksums in Silver are unchanged (idempotent)",
                ],
                "tech_notes": "etl/sql/silver/procs/. Use staging + MERGE pattern. Track load_id, load_ts.",
                "tasks": [
                    {
                        "title": "T7.2.1 — Author sp_silver_* template + 1 reference impl",
                        "description": "Pick one in-scope table and write the canonical pattern; others follow.",
                        "labels": ["task", "sql", "redshift", "etl"],
                    },
                    {
                        "title": "T7.2.2 — PII masking helper functions",
                        "description": "etl/sql/silver/functions/pii_mask.sql — UDFs for hash + last-4 mask.",
                        "labels": ["task", "sql", "redshift", "security"],
                    },
                ],
            },
            {
                "title": "S7.3 — Daily orchestrator Lambda (Bronze→Silver)",
                "description": "Scheduled Lambda that invokes Silver procs in dependency order.",
                "sow_ref": "SOW §4.6.3 Orchestration",
                "ac": [
                    "Given EventBridge rule (daily), when it fires, then the orchestrator Lambda runs every Silver proc once",
                    "Given any proc failure, when caught, then downstream Gold procs are skipped and the failure is surfaced",
                ],
                "tech_notes": "lambdas/orchestrator_silver/. boto3 redshift-data client. Pulls proc order from etl/sql/silver/order.yaml.",
                "tasks": [
                    {
                        "title": "T7.3.1 — Implement lambdas/orchestrator_silver/",
                        "description": "Handler reads order.yaml; invokes procs; awaits each; emits structured logs.",
                        "labels": ["task", "lambda", "python", "etl"],
                    },
                    {
                        "title": "T7.3.2 — EventBridge daily schedule + CFN",
                        "description": "iac/cloudformation/70-eventbridge.yaml — cron for Silver orchestrator.",
                        "labels": ["task", "iac", "cfn"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F8
    {
        "title": "F8 — Silver → Gold datamarts",
        "description": (
            "Tableau-facing Gold layer: denormalized fact/dimension tables, "
            "90-day logical-snapshot retention (per standing no-deletion policy "
            "— soft retention, not DROP)."
        ),
        "sow_ref": "SOW §4.7 Gold layer; §5.4 Retention",
        "labels": ["feature", "etl", "redshift", "gold"],
        "stories": [
            {
                "title": "S8.1 — Gold DDL (fact + dimension tables)",
                "description": "Star-schema DDL driven by the Tableau use cases.",
                "sow_ref": "SOW §4.7.1",
                "ac": [
                    "Given etl/sql/gold/ddl/, when inspected, then dim_* and fact_* files exist for each mart",
                    "Given each Gold table, when described, then it has valid_from / valid_to / is_current columns for snapshotting",
                ],
                "tech_notes": "etl/sql/gold/ddl/. SORTKEY on date dim FK; DISTKEY on highest-cardinality join column.",
                "tasks": [
                    {
                        "title": "T8.1.1 — Draft Gold DDL skeletons (dim_* + fact_*)",
                        "description": "One file per table; concrete columns follow after O-1.",
                        "labels": ["task", "sql", "redshift"],
                    },
                ],
            },
            {
                "title": "S8.2 — Silver→Gold stored procs with SCD2",
                "description": "Procs that maintain SCD2 on dimensions and insert-only on facts.",
                "sow_ref": "SOW §4.7.2 Transformations",
                "ac": [
                    "Given sp_gold_<table>(), when invoked, then changed dim rows close (is_current=false) and new rows open (is_current=true)",
                    "Given a fact row, when loaded, then it is never updated in place (append-only + superseded flag)",
                    "Given a re-run for the same window, when invoked, then Gold counts and checksums are unchanged (idempotent)",
                ],
                "tech_notes": "etl/sql/gold/procs/. Same staging+MERGE pattern as Silver.",
                "tasks": [
                    {
                        "title": "T8.2.1 — Author sp_gold_dim_* SCD2 template",
                        "description": "Canonical dim proc with open/close of valid_from/valid_to.",
                        "labels": ["task", "sql", "redshift", "etl"],
                    },
                    {
                        "title": "T8.2.2 — Author sp_gold_fact_* template",
                        "description": "Append-only fact proc with natural+load keys.",
                        "labels": ["task", "sql", "redshift", "etl"],
                    },
                ],
            },
            {
                "title": "S8.3 — 90-day logical retention (soft)",
                "description": "Mark Gold snapshot rows inactive after 90 days — never DROP.",
                "sow_ref": "SOW §5.4 Retention",
                "ac": [
                    "Given a daily job, when it runs, then rows older than 90 days have is_current=false and retention_flagged=true",
                    "Given any row, when retention runs, then no DELETE / DROP / TRUNCATE statement executes (verified by query log)",
                ],
                "tech_notes": "etl/sql/gold/procs/sp_gold_retention.sql. UPDATE-only; logs the row count flagged.",
                "tasks": [
                    {
                        "title": "T8.3.1 — Author sp_gold_retention",
                        "description": "Soft-retention proc + its CloudWatch alarm hook.",
                        "labels": ["task", "sql", "redshift", "retention"],
                    },
                ],
            },
            {
                "title": "S8.4 — Gold orchestrator Lambda (daily)",
                "description": "Runs after Silver completes; invokes all Gold procs then retention.",
                "sow_ref": "SOW §4.7.3 Orchestration",
                "ac": [
                    "Given the Silver orchestrator succeeds, when it emits a success event, then the Gold orchestrator Lambda runs",
                    "Given any Gold proc fails, when detected, then retention proc does NOT run (safety ordering)",
                ],
                "tech_notes": "lambdas/orchestrator_gold/. Triggered via EventBridge rule listening to Silver success event.",
                "tasks": [
                    {
                        "title": "T8.4.1 — Implement lambdas/orchestrator_gold/",
                        "description": "Handler, order.yaml, structured logs, error short-circuit before retention.",
                        "labels": ["task", "lambda", "python", "etl"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F9
    {
        "title": "F9 — Observability (CloudWatch + alarms + SNS)",
        "description": (
            "Metrics, logs, and alarms so pipeline health is visible. Failures "
            "page the designated SNS topic (channel pending, O-6)."
        ),
        "sow_ref": "SOW §4.8 Observability",
        "labels": ["feature", "observability"],
        "stories": [
            {
                "title": "S9.1 — CloudWatch log groups + structured logging",
                "description": "One log group per Lambda, 30-day retention, JSON logs.",
                "sow_ref": "SOW §4.8.1",
                "ac": [
                    "Given each Lambda, when deployed, then its log group is /aws/lambda/<name> with retention=30 days",
                    "Given any log event, when parsed, then it is valid JSON with keys ts, level, msg, request_id",
                ],
                "tech_notes": "lambdas/common/logging.py — JSON formatter used by every handler.",
                "tasks": [
                    {
                        "title": "T9.1.1 — Shared JSON logger helper",
                        "description": "lambdas/common/logging.py + unit test.",
                        "labels": ["task", "lambda", "python"],
                    },
                ],
            },
            {
                "title": "S9.2 — Alarms on DMS task failure + ETL proc failure",
                "description": "Alarms publish to an SNS topic.",
                "sow_ref": "SOW §4.8.2 Alerts",
                "ac": [
                    "Given a DMS task error event, when raised, then an alarm transitions to ALARM and SNS publishes",
                    "Given a Silver/Gold proc failure, when surfaced in logs, then a metric filter + alarm fires and SNS publishes",
                ],
                "tech_notes": "iac/cloudformation/90-alarms.yaml. SNS topic ARN is a CFN parameter (O-6 pending).",
                "tasks": [
                    {
                        "title": "T9.2.1 — Author 90-alarms.yaml",
                        "description": "Alarms + metric filters + SNS topic wiring.",
                        "labels": ["task", "iac", "cfn", "observability"],
                    },
                ],
            },
            {
                "title": "S9.3 — CloudWatch dashboard",
                "description": "One dashboard summarizing DMS lag, ETL durations, row counts.",
                "sow_ref": "SOW §4.8.3",
                "ac": [
                    "Given the dashboard, when opened, then widgets for DMS CDC latency, Silver duration, Gold duration, and retention count are visible",
                ],
                "tech_notes": "iac/cloudformation/91-dashboard.yaml.",
                "tasks": [
                    {
                        "title": "T9.3.1 — Author 91-dashboard.yaml",
                        "description": "CFN dashboard JSON with the 4 widgets.",
                        "labels": ["task", "iac", "cfn", "observability"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F10
    {
        "title": "F10 — Runbooks and data dictionary",
        "description": (
            "Human-readable operations manual: architecture overview, deploy "
            "order, DMS restart, secrets rotation, Boards↔GitHub handshake, "
            "retention job, incident log, and the living data dictionary."
        ),
        "sow_ref": "SOW §6 Delivery; §7 Operations",
        "labels": ["feature", "docs"],
        "stories": [
            {
                "title": "S10.1 — Core runbooks",
                "description": "Minimum set of runbooks for DEV ops.",
                "sow_ref": "SOW §7.1",
                "ac": [
                    "Given docs/runbooks/, when listed, then it contains deploy.md, dms-restart.md, secrets-rotation.md, boards-github-oauth.md, retention.md",
                ],
                "tech_notes": "One markdown file per topic. Each < 1 page.",
                "tasks": [
                    {
                        "title": "T10.1.1 — Write docs/runbooks/deploy.md",
                        "description": "CFN deploy order: 10→20→30→40→50→51→60→70→90→91. Parameter table.",
                        "labels": ["task", "docs"],
                    },
                    {
                        "title": "T10.1.2 — Write remaining runbooks",
                        "description": "dms-restart, secrets-rotation, boards-github-oauth, retention.",
                        "labels": ["task", "docs"],
                    },
                ],
            },
            {
                "title": "S10.2 — Living data dictionary",
                "description": "Source-to-Gold lineage for every column.",
                "sow_ref": "SOW §7.2",
                "ac": [
                    "Given docs/data-dictionary/tables.yaml, when inspected, then each column has {source_table, source_column, bronze, silver, gold, pii_flag, description}",
                ],
                "tech_notes": "Machine-readable YAML — future generators can render HTML or publish to wikis.",
                "tasks": [
                    {
                        "title": "T10.2.1 — Scaffold docs/data-dictionary/tables.yaml",
                        "description": "Structure + placeholder entries for the ~10 tables.",
                        "labels": ["task", "docs", "data-dictionary"],
                    },
                ],
            },
        ],
    },

    # ---------------------------------------------------------------- F11
    {
        "title": "F11 — End-to-end DEV smoke test",
        "description": (
            "Prove the pipeline works end-to-end on DEV: mutate a source row, "
            "watch it flow Bronze → Silver → Gold within the daily window, "
            "verify PII is masked, verify no hard-deletes happened."
        ),
        "sow_ref": "SOW §8 Acceptance testing",
        "labels": ["feature", "test", "acceptance"],
        "stories": [
            {
                "title": "S11.1 — End-to-end row trace",
                "description": "Insert + update + (logical) delete a canary row and trace it all the way to Gold.",
                "sow_ref": "SOW §8.1",
                "ac": [
                    "Given an INSERT in source MySQL, when the daily run completes, then the row appears in Bronze, Silver, and the affected Gold mart",
                    "Given an UPDATE on a PII column, when the row reaches Silver, then the PII value is masked",
                    "Given a logical delete (is_active=false) in source, when the row reaches Silver, then it is flagged inactive; Gold SCD2 closes the dim row",
                    "Given the full run, when query history is inspected, then no DELETE / DROP / TRUNCATE occurred",
                ],
                "tech_notes": "lambdas/smoke_test/ — optional; can also be a notebook in docs/.",
                "tasks": [
                    {
                        "title": "T11.1.1 — Author smoke-test runbook + SQL canaries",
                        "description": "docs/runbooks/smoke-test.md + etl/sql/_test/canary_*.sql",
                        "labels": ["task", "docs", "test"],
                    },
                    {
                        "title": "T11.1.2 — Capture the evidence pack",
                        "description": "docs/acceptance/dev-evidence.md — before/after screenshots, query logs, alarm-quiet confirmation.",
                        "labels": ["task", "docs", "acceptance"],
                    },
                ],
            },
        ],
    },
]


# --------------------------------------------------------------------------- #
# Convenience: counts (for dry-run sanity checks)
# --------------------------------------------------------------------------- #
def counts() -> dict[str, int]:
    epics = 1
    features = len(FEATURES)
    stories = sum(len(f["stories"]) for f in FEATURES)
    tasks = sum(len(s["tasks"]) for f in FEATURES for s in f["stories"])
    return {
        "epics": epics,
        "features": features,
        "stories": stories,
        "tasks": tasks,
        "total": epics + features + stories + tasks,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(counts(), indent=2))
