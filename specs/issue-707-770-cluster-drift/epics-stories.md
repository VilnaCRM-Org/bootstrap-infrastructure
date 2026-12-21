# Epics and stories: cluster drift and idempotence

Issues: #707 (S36.25, FR-88) and #770 (S39.10, FR-115, NFR-44). Requirement
ids are those of `prd.md`; the design is `architecture.md`.

## Story A: drift helper (`scripts/contabo_drift.py`)

Subcommands `matrix`, `analyse`, `issue-body`, `gap`, `prod-block`,
`refresh-excludes` (AC A8: prints the `--exclude` URN patterns of the nightly
refresh; a unit test fails when `pulumi/clusters` adds a Cloudflare type that is
neither R2 nor excluded); exit 0
clean, 1 findings, 2 refused input; 100% line and branch coverage in
`tests/unit/test_contabo_drift.py`.

- AC A1 (FR-1): `matrix` equals `contabo_stack.ENVIRONMENT_STACKS`.
- AC A2 (FR-2, FR-4, FR-6): `analyse` reports every non-`same` step and every
  refreshed URN whose state changed (see A2c), as URN, type,
  operation, kind and sorted property names; a reordered firewall rule list is
  named; no value is copied. Refresh changes of the Instance reinstall
  properties are ignored.
- AC A2c (FR-4): drift is detected from real Pulumi shape (refresh `oldState`
  versus the next step's `oldState`, inputs and outputs only; a `create` after a
  refresh is a vanished resource); an unknown op is drift; tests use trimmed real
  captures under `tests/fixtures/contabo_drift/`.
- AC A2b (FR-4): kind `drift` (a refresh changed the URN's state) versus
  `pending` (plan-only difference); status precedence failed (also on any error diagnostic), drift, pending,
  clean; failed, drift and pending exit 1.
- AC A3 (FR-3): a missing or malformed preview, or a non-zero Pulumi status
  with no change, gives status `failed`.
- AC A4 (NFR-3): `issue-body` escapes every value (`|`, `@`, `<`, backticks).
- AC A5 (FR-7): `gap` is no gap for the first scheduled run, a gap for a
  previous run older than the limit or ended cancelled, skipped,
  startup_failure or stale, measured from the current run's `created_at` (else
  `--now`); malformed timestamps exit 2.
- AC A7 (FR-3): error diagnostics are printed scrubbed, escaped and truncated;
  the report keeps only their count and URNs.
- AC A6 (FR-5): `prod-block` exits 1 and names open issues labelled
  `contabo-drift-test`; malformed input exits 2.

## Story B: nightly workflow (`.github/workflows/contabo-drift.yml`)

- AC B1 (FR-2): nightly schedule plus guarded dispatch; `scope` builds the
  matrix; `drift` runs the refreshing `--expect-no-changes` preview per
  environment and never `up`, writing `refresh`, `import`, `stack init` or a
  reinstall.
- AC B2 (FR-3): unset `vars.R2_ACCOUNT_ID`, login or stack-select failure and
  a missing report fail loudly and open or update the issue.
- AC B3 (FR-4): drift or failed keeps one issue per environment
  (`contabo-drift`, `contabo-drift-<environment>`); pending keeps a separate
  issue (`contabo-drift-pending`); each run closes the issue that no longer
  applies; a clean run closes both.
- AC B6 (FR-3): a failed placeholder report is written first; the report job
  downloads only the current attempt's artifact and builds its environment list
  from `matrix`, so a failed scope job or leg still raises issues; one fixed
  concurrency group.
- AC B4 (FR-7): `gap` job and `contabo-drift-gap` issue.
- AC B5 (NFR-1, NFR-2): `drift` has `contents: read`, no environment, the read
  Cloudflare token; `report` has `issues: write` and no secret; default-branch
  checkout; contract tests in `test_contabo_drift_workflow_contract.py`.

## Story C: prod block (`contabo-pulumi.yml`, `apply-plan`)

- AC C1 (FR-5): a prod `up` is refused before any credentialed step while an
  open `contabo-drift-test` issue exists; `test` is unaffected, and a pending
  difference never blocks the promotion of the same PR.

## Story D: idempotence gate (`contabo-pulumi.yml`, `idempotence`)

- AC D1 (FR-6): after `apply-run` succeeds and `reinstall-run` finished or was
  skipped (no contabo-apply group), a second preview of the
  same commit with `--expect-no-changes`, no refresh and no exclude, fails the job on any change and names
  each resource; read token, `contents: read`, no environment.
- AC D2: `apply-report` adds the idempotence result to its comment.

## Story E: documentation

- AC E1: `docs/contabo-provider.md` section "Drift and idempotence" (what runs,
  labels, how to clear a block, residual risk of a disabled schedule);
  `docs/github-actions-secrets.md` and `docs/state-backend.md` list the new
  secret consumers.
