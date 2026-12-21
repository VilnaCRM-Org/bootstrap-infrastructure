# PRD: nightly drift, test-drift gate and idempotence gate for `pulumi/clusters`

Issues: #707 (S36.25, FR-88) and #770 (S39.10, FR-115, NFR-44).
Planning source: `specs/issue-307-k8s-native-platform/epics.md`.

## Context

`pulumi/clusters` runs only through the Contabo PR-comment controller:
`contabo-pr-commands.yml` (intake on `main`) dispatches `contabo-pulumi.yml`
(verify, preview, guard, apply-plan, apply, reinstall). Pulumi stack `test`
uses `Pulumi.rehearsal.yaml` (node rehearsal-1); stack `prod` uses
`Pulumi.main.yaml` (main-1..3). The map is `contabo_stack.ENVIRONMENT_STACKS`.
State lives on Cloudflare R2. There is no drift check and no proof that a
second preview after an apply is empty.

## Functional requirements

| Id | Requirement | Source |
| --- | --- | --- |
| FR-1 | A `/pulumi <test\|prod> preview\|up` comment on a PR that changes `pulumi/clusters` plans the stack the scope map names: `test` with `Pulumi.rehearsal.yaml`, `prod` with `Pulumi.main.yaml`. The nightly matrix comes from the same map. | #707 AC1, T36.25.1 |
| FR-2 | A scheduled workflow runs `pulumi preview --refresh --expect-no-changes` for every stack of the scope map, every night, with the existing preview-only credentials. It never runs `up`, `refresh` (write), `import` or a reinstall. | #707 T36.25.2, #770 |
| FR-3 | A missing state backend (unset `vars.R2_ACCOUNT_ID`, missing stack, failed login) or any preview error fails the run loudly and opens or updates an issue; it never skips or passes. | #707 AC2, NFR-44 |
| FR-4 | Drift found (any step other than `same`, or a refresh step that changed state) fails the run and opens or updates one issue per environment, naming each resource (URN, type, operation, changed property names). Values are never printed. A later clean run closes that issue. | #707 AC3, #770 AC2, FR-115 |
| FR-4a | Changes are classed: `drift` (a refresh changed state outside Pulumi) and `pending` (the code on `main` differs from state with no out-of-band change, for example an applied but unmerged PR). Both fail the run and raise an issue; only `drift` and a failed check carry the blocking label `contabo-drift-<environment>`. Refresh diffs of the reinstall-managed Instance properties (`contabo_preapply_guard.IGNORED_PROPERTIES`: `userData`, `imageId`, `rootPassword`, `sshKeys`, `region`) are not drift. | review round 1 |
| FR-5 | While an open test-drift issue (label `contabo-drift-test`: out-of-band drift or a failed check) exists, a `/pulumi prod up` is refused before the plan is made. A `pending` difference does not block the test-then-prod promotion of one PR. | #707 AC3, T36.25.3 |
| FR-6 | After a successful `up`, the controller runs a second preview of the same commit with `--expect-no-changes`; any change fails the run and names the resource. | #770 AC1, AC2 |
| FR-7 | At the start of each nightly run, a missing, skipped, cancelled or too-old previous scheduled run opens an issue for the gap. | #770 AC3 |

## Non-functional requirements

| Id | Requirement |
| --- | --- |
| NFR-1 | Least privilege: the credentialed preview jobs hold only `contents: read`; issue writes happen in jobs without any secret. No GitHub Environment is added to or widened for drift; the `contabo-test`/`contabo-prod` environments and their protection are untouched. The Cloudflare token is the read token used by the preview path. |
| NFR-2 | The nightly run checks out the default branch only; no PR-authored code runs on schedule. |
| NFR-3 | Every value in an issue body is escaped Markdown; secret-shaped keys and values never leave the credentialed step (raw preview is shredded). |
| NFR-4 | The helper has 100% line and branch coverage; the workflows have contract tests; dispatch-guard inventory stays green. |
| NFR-5 | Avoid conflicting rewrites of shared files (PR #799 edits `contabo-pulumi.yml` and `contabo_stack.py`): new logic lives in a new helper and new jobs/steps. |

## Out of scope

Live runs (owner applies only), environment protection changes, Slack or
other alert channels, drift auto-remediation.

Scope limit (merge of #808): the nightly drift preview (FR-2, FR-4) excludes
the Cloudflare Zero Trust, DNS record, ruleset and zone setting types, because
the only token it may hold (NFR-1) is the R2 read token, which cannot read
them. Those resources are not watched nightly; the idempotence preview (FR-6)
still plans them. Follow-up: a separate read-only Zone, DNS, Tunnel and Access
token for the nightly, before `zeroTrust` or `edgeTls` is enabled.
