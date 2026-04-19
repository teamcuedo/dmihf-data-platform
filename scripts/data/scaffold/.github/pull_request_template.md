<!-- PR title MUST be: [AB#<WorkItemId>] <Task Title> -->
<!-- Branch name MUST be: feature/AB-<WorkItemId>-<slug>   -->

## Linked work item

- Azure DevOps: AB#<WorkItemId>
- SOW citation: §<section> / <page or bullet>

## Summary

<!-- 2–4 sentences. What, why, scope boundary. -->

## Changes

- [ ] IaC (CloudFormation)
- [ ] Lambda code (Python 3.12)
- [ ] Redshift DDL / stored proc
- [ ] Docs / runbook
- [ ] CI / repo config
- [ ] Other: _______

## Acceptance criteria

<!-- Copy the Gherkin AC from the ADO task and check each one. -->

- [ ] Given … when … then …
- [ ] Given … when … then …

## Definition of Done

- [ ] Code builds / syntax-checks locally
- [ ] Unit tests added or updated (where applicable)
- [ ] IaC `cfn-lint` clean (where applicable)
- [ ] No hardcoded account IDs, ARNs, or credentials
- [ ] Secrets fetched via AWS Secrets Manager at runtime
- [ ] Encryption at rest = AWS-managed KMS
- [ ] No `DELETE` / `DROP` / `TRUNCATE` added (standing policy)
- [ ] Logging added for the happy path + error path
- [ ] Docs updated (`docs/` or inline docstrings)

## Risk / rollback

<!-- How do we undo this if it misbehaves in DEV? -->

## Reviewer notes

<!-- Anything the reviewer should zoom in on. -->
