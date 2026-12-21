# Architecture: cluster drift and idempotence

## Helper `scripts/contabo_drift.py` (new, credential-free logic)

Subcommands, all pure file-in/file-out, exit 0 clean, 1 findings, 2 refused
(malformed input):

- `matrix`: prints the JSON matrix `{"include": [{"environment": "test",
  "stack": "rehearsal"}, {"environment": "prod", "stack": "main"}]}` from
  `contabo_stack.ENVIRONMENT_STACKS` (the scope map, FR-1).
- `analyse --preview RAW --environment E --pulumi-status N --output REPORT`:
  reads `pulumi preview --json` output, records each change as
  `{urn, type, op, properties}` (sorted changed property names from
  `contabo_preapply_guard.changed_properties`; for `refresh` steps, the
  top-level keys whose old and new outputs or inputs differ). `same` steps and
  unchanged refresh steps are not changes. Status `drift` when changes exist,
  `failed` when the document is unreadable or Pulumi exited non-zero with no
  change to explain it, otherwise `clean`. The report holds names only, never
  values.
- `issue-body --report REPORT --run-url URL`: escaped Markdown body
  (`contabo_stack.escape_markdown`), one table row per resource.
- `gap --runs RUNS --current-run-id ID --now ISO --max-gap-hours 26`: reads
  `GET /actions/workflows/contabo-drift.yml/runs?event=schedule` JSON; finding
  when no earlier scheduled run exists after the first one is recorded, when
  the latest earlier one is older than the limit, or when it concluded
  `cancelled`, `skipped`, `startup_failure` or `stale`.
- `prod-block --issues ISSUES`: exit 1 when any open issue carries
  `contabo-drift-test`.

## Workflow `contabo-drift.yml` (new)

`schedule` (nightly) plus guarded `workflow_dispatch`. Jobs:

1. `dispatch-guard` (allowlist `Kravalg,dmytrocraft`).
2. `scope` (no secrets): `matrix` output.
3. `gap` (`actions: read`, no secrets): `gap` result as output plus redacted
   body artifact.
4. `drift` (matrix, `contents: read` only, no environment): default-branch
   checkout, pinned Pulumi with checksum, refuse unset `R2_ACCOUNT_ID`,
   `pulumi login`, `stack select` (never `stack init`),
   `preview --refresh --expect-no-changes --json --show-sames`, `analyse`,
   shred raw preview, upload report only. Same repo secrets as `preview-run`
   (Contabo OAuth, R2 state keys, passphrase, `CLOUDFLARE_R2_READ_TOKEN`).
   Fails on `drift` or `failed`.
5. `report` (`always()` plus guard success, `issues: write`,
   `actions: read`, no secrets): per environment, open or update the issue
   labelled `contabo-drift` and `contabo-drift-<environment>` on drift or
   failure (also when the report is missing or the matrix leg was skipped or
   cancelled); close it on a clean report; open the gap issue (label
   `contabo-drift-gap`). Fails when any leg was not clean.

## Changes to `contabo-pulumi.yml`

- `apply-plan`: new first-step check for `prod`: list open issues labelled
  `contabo-drift-test` and refuse through `prod-block` (FR-5).
- New job `idempotence` after `apply-run` success (`contents: read`, no
  environment, preview secrets only): same commit, login to the planned
  backend, `preview --expect-no-changes --json --show-sames`, `analyse`; fail
  naming resources (FR-6). `apply-report` adds its result.

## Security notes

Credentialed jobs never get `issues: write`; jobs with `issues: write` never
get a secret. The schedule runs default-branch code. Issue labels are fixed
strings; titles carry the environment from the fixed matrix only.
