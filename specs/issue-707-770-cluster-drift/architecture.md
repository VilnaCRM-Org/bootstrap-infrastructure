# Architecture: cluster drift and idempotence

## Helper `scripts/contabo_drift.py` (new, credential-free logic)

Subcommands, all pure file-in/file-out, exit 0 clean, 1 findings, 2 refused
(malformed input):

- `matrix`: prints the JSON matrix `{"include": [{"environment": "test",
  "stack": "rehearsal"}, {"environment": "prod", "stack": "main"}]}` from
  `contabo_stack.ENVIRONMENT_STACKS` (the scope map, FR-1).
- `analyse --preview RAW --environment E --pulumi-status N --output REPORT`:
  reads `pulumi preview --refresh --json` output. Real Pulumi 3.223 output
  shows the pre-refresh state in both `oldState` and `newState` of a `refresh`
  step; the refreshed state is the `oldState` of the URN's next non-refresh
  step. The analyser therefore compares, per URN, the `inputs` and `outputs`
  sections (never timestamps) of the refresh step's `oldState` with the next
  step's `oldState`. A difference, or a `create` right after a refresh (the
  resource vanished), is `drift`. The refresh step's own old and new state are
  kept as a harmless fallback. On a contabo Instance the reinstall properties
  (`contabo_preapply_guard.IGNORED_PROPERTIES`) are skipped: a reinstall
  changes them and drift never writes state. Any other non-`same` step is
  `pending` (the code on the checked-out ref differs from state, for example
  an applied but unmerged PR); an operation Pulumi does not document is `drift`
  (fail closed). A URN with drift is drift in every one of its steps.
  Status precedence: `failed` (unreadable document, any error diagnostic, or a
  non-zero Pulumi status that no change explains) over `drift` over `pending`
  over `clean`; changes found stay listed. The report holds names only:
  `{environment, stack, status, changes: [{urn, type, op, kind, properties}],
  pulumi_status, diagnostics_count, diagnostics_urns}`. Error diagnostics are
  printed to the log only, scrubbed of every `PREVIEW_SCRUB_ENV` value,
  escaped, 500 characters each, at most 20.
- `issue-body --report REPORT --run-url URL [--kind drift|gap]`: escaped
  Markdown body (`contabo_stack.escape_markdown`), one table row per resource.
- `gap --runs RUNS --current-run-id ID --now ISO --max-gap-hours 30`: reads
  `GET /actions/workflows/contabo-drift.yml/runs?event=schedule` JSON. The age
  of the latest earlier scheduled run is measured from the current run's own
  `created_at` when the response lists it, else from `--now`. The first
  scheduled run ever (no earlier one) is not a gap. A gap is an earlier run
  older than the limit or concluded `cancelled`, `skipped`, `startup_failure`
  or `stale`.
- `refresh-excludes`: prints the `--exclude` URN patterns (Cloudflare Zero
  Trust, DNS record, ruleset, zone setting) that both read-token previews pass,
  because the R2 read token cannot read those types (merge of #808). Only the
  nightly drift preview uses it; excluded resources show as `same` even for an
  unapplied change, so the nightly does not watch them (follow-up).
- `prod-block --issues ISSUES`: exit 1 when any open issue carries
  `contabo-drift-test`.

## Workflow `contabo-drift.yml` (new)

`schedule` (nightly) plus guarded `workflow_dispatch`, one fixed concurrency
group `contabo-drift` (no cancel). Only the schedule is guaranteed to run
default-branch code; a dispatch runs the workflow file of the chosen ref (the
secrets are repository-level already). Jobs:

1. `dispatch-guard` (allowlist `Kravalg,dmytrocraft`).
2. `scope` (no secrets): `matrix` output.
3. `gap` (`actions: read`, no secrets): `gap` and `detail` job outputs.
4. `drift` (matrix, `contents: read` only, no environment): first writes a
   failed placeholder report, then default-branch checkout, pinned Pulumi with
   checksum, refuse unset `R2_ACCOUNT_ID`, `pulumi login`, `stack select`
   (never `stack init`), `preview --refresh --expect-no-changes --json
   --show-sames`, `analyse` (overwrites the placeholder), shred the raw
   preview, upload the report as `contabo-drift-report-<env>-<attempt>` with
   `if-no-files-found: error`. Same repo secrets as `preview-run` (the read
   Cloudflare token). Fails on anything but `clean`.
5. `report` (`always()` plus guard success, `issues: write`, `actions: read`,
   no secrets): builds the environment list from its own `matrix` call and
   downloads only the exact current-attempt artifact; a missing artifact is a
   failed report. Drift or failed keeps `Contabo drift: stack <env>` (labels
   `contabo-drift`, `contabo-drift-<env>`); pending keeps `Contabo state
   differs from main: stack <env>` (labels `contabo-drift`,
   `contabo-drift-pending`); each run closes the issue that no longer applies
   and a clean run closes both. The gap issue carries `contabo-drift-gap`. One
   environment's failed issue handling sets a flag and does not stop the
   others; the job exits non-zero when anything was not clean.

## Changes to `contabo-pulumi.yml`

- `apply-plan`: a credential-free step before the credentialed steps refuses a
  `prod` up while an open `contabo-drift-test` issue exists (FR-5). It runs at
  plan time only; it is not re-checked while `apply-run` waits for approval.
- New job `idempotence` after `apply-run` and `reinstall-run` (success or
  skipped), `contents: read`, no environment, not in the `contabo-apply` group:
  same commit, login to the planned backend, `preview --expect-no-changes
  --json --show-sames` with no refresh and no exclude (every resource is
  planned), `analyse`; any non-clean status
  fails the job and names the resources (FR-6). `apply-report` adds its result.

## Security notes

The new credentialed jobs (`drift`, `idempotence`) never get `issues: write` (`apply-plan` already had it on main; its new prod-block step only reads issues); jobs with `issues: write` never
get a secret. Issue labels are fixed strings; titles carry the environment from
the fixed matrix only. Labels are maintainer-editable, so the prod block can be
cleared by a maintainer; the `contabo-prod` environment approval still applies.
