# Epic and stories: S4.1 `platform/versions.yaml` and its CI (#419)

Parent: E4 (#316), story S4.1. One branch and one PR. The stories run in
order: each one builds on the module from the previous one. Case ids (U-, F-,
C-, B-, E-) refer to the test plan in prd.md. Rule ids refer to
architecture.md section 5.

Rules shared by every story:

- Write only the files listed under "Owns".
- Never edit `pyproject.toml`, `uv.lock`, the Dockerfile, existing workflows,
  existing tests or existing docs.
- Never touch `tests/k3d/edge-spike/` or `spikes/contabo-provider/`.
- Run Python through `uv run` or Make.
- Commits take the form `type(#419): subject` and keep hooks on.
- Never commit the generated state files in this directory: `attempts.json`,
  `attempts.lock` and `initialization-evidence-*`.

## Story 1: pin file, schema and version-policy validator

**Owns:**

- `platform/versions.yaml`
- `scripts/platform_versions.py`, the `check`, `fixtures` and `digest` parts only
- `tests/fixtures/platform/policy/**`
- `tests/unit/test_platform_versions.py`

**Work:**

- Create `versions.yaml` with the header, `schema_version: 1`, the `tools`
  block and `addons: {}`.
  - Tools: pin Helm 3.x and kubeconform. Each release must be at least 14 days
    old. Set `adopted` to the implementation commit date in UTC. It must not
    be later than the UTC date of the CI run, or PV006 fails it as a future
    date.
  - Take sha256 values from the upstream checksum files and confirm them with
    one local download.
  - For kubeconform, pin a schema commit SHA and set `kubernetes_version` to
    the k3s minor planned in E1. Until E1 fixes it, use the newest minor that
    exists at the pinned commit.
- Build the strict loader: a `SafeLoader` subclass that raises on duplicate
  keys, plus a 1 MiB cap.
- Implement rules PV001–PV011 and PV030, the tree digest, the injectable clock,
  and the `main()` dispatcher with exit codes 0, 1 and 2.
- Add the policy fixtures.
  - `pass/`: `age-14-days.yaml` and `age-15-days.yaml` (fixture mode), and
    `real-cert-manager-style-v-prefix.yaml` (real mode).
  - `fail/`: `PV003-chart-latest.yaml`, `PV003-chart-v1.yaml`, `PV003-chart-range.yaml`,
    `PV004-image-latest.yaml`, `PV005-chart-digest-missing.yaml`,
    `PV005-image-digest-missing.yaml`, `PV005-digest-uppercase.yaml`,
    `PV006-adopted-future.yaml` (uses 2999-01-01), `PV007-age-13-days.yaml`,
    `PV011-duplicate-addon.yaml`, `PV001-missing-version.yaml`.
  - Fixture dates must not depend on the clock. Only the future fixture uses
    the clock, and its date is far ahead.

**Acceptance:**

- `check` on `platform/versions.yaml` exits 0.
- `fixtures` exits 0. It exits 1 when any fail fixture is copied into `pass/`
  (proved by a unit test).
- Cases U-01 to U-33, U-35 and U-36 pass.
- `make test-unit` reports 100 % for the module, and
  `make test-ruff test-ty test-maintainability test-dependency-hygiene test-bandit`
  are green.

**Commit:** `feat(#419): add platform pin file and version policy validator`

## Story 2: tool install, fixture render, diff, kubeconform and Make target

**Owns:**

- `scripts/platform_versions.py`: the `install-tools`, `render`, `kubeconform`,
  `diff` and `ci` parts, and PV020–PV022
- `tests/fixtures/platform/versions.yaml`
- `tests/fixtures/platform/charts/fixture-echo/**`
- `tests/unit/test_platform_versions_cli.py`
- `tests/unit/test_platform_workflow_contracts.py`: the B-52 Makefile check
- The single `Makefile` hunk from architecture.md section 8

**Work:**

- **Installer.** Use hard-coded https URL templates, read only the expected
  tar member, check sha256, and write mode 0755. Set a timeout and a size cap.
  Exit 3 on any integrity or arch problem.
- **Fixture chart.**
  - Deployment: non-root, read-only root filesystem, resources set, and the
    image `ghcr.io/vilnacrm-org/fixture-echo:1.0.0@sha256:<fixture hex>`.
  - Service, plus a ConfigMap carrying `environment`.
  - Test values: 1 replica, `logLevel: debug`. Prod values: 2 replicas,
    `logLevel: info`.
- **Fixture pin file.** `fixture-echo` 0.1.0, released 2026-11-02, adopted
  2026-11-20, with the computed digest.
- **Render.** Use isolated Helm homes. Redact Secret `data` and `stringData`.
- **kubeconform.** Pass `-strict -summary -output json`, the pinned version, the
  pinned schema location and a cache under the output dir.
- **Diff.** Write the pin-change table, then per add-on and env a
  `<details>` block with a dynamic fence. Cap at 60 000 characters.
- **`ci`.** Run all stages, collect every finding, write `report.json`, and
  exit 1 if any finding exists.

**Acceptance:**

- Cases U-34 and U-40 to U-48 pass, and B-52 passes under `make test-unit`.
- `make test-platform-versions` passes locally with no base.
- With `PLATFORM_VERSIONS_BASE_ROOT` pointing at a checkout of `main`, it
  produces `diff.md`.
- 100 % branch coverage holds, and `make test-coverage` is green.
- `make test-ruff test-ty test-maintainability test-bandit` are green.

**Commit:** `feat(#419): render fixture add-on diffs and run kubeconform`

## Story 3: workflow, Renovate config, contracts and docs

**Owns:**

- `.github/workflows/platform-versions.yml`
- `.github/renovate.json`
- `scripts/platform_versions.py`: PV012 and PV013 only
- `tests/unit/test_platform_workflow_contracts.py`: C-50 and C-51
- Additions to `tests/unit/test_platform_versions_cli.py` for case U-49
- `docs/platform-versions.md`

**Work:**

- Write the workflow per architecture.md section 6, using the existing action
  SHAs from research.md section 2.
- Write `renovate.json` per architecture.md section 7.
- **Renovate parity (PV012/PV013).** Convert JS `(?<` to Python `(?P<`, reject
  lookbehind or flags the conversion cannot map, and compare the extracted deps
  with the parsed pins.
- **Contract tests C-50 and C-51.**
- **Docs.** Cover how to bump an add-on: Renovate PR, then set the chart
  digest, `released` and `adopted`. State that `released` is self-attested and
  CI cannot verify it offline. Only Renovate's `minimumReleaseAge` enforces
  real release age. On manual bumps the reviewer checks `released` against the
  upstream release page. Also cover running `digest`, opening a
  fixture PR, the exit codes, the network egress list, and the fork behaviour.

**Acceptance:**

- C-50, C-51 and U-49 pass.
- `make test-repo-hygiene` (actionlint, yamllint) and `make test-unit` (100 %) are green.
- `make test-pulumi` is green, including the SHA-pin check
  `test_actions_are_pinned_to_full_commit_shas` on every workflow.
- `make test-secrets` (gitleaks) is green on all the 64-hex digests. If it
  flags them, escalate: `.gitleaks.toml` is outside the sandbox.
- `make test-ruff test-ty test-maintainability test-bandit` are green.
- `make test-dependency-hygiene` is green with no `pyproject.toml` edit.

**Commit:** `ci(#419): add platform versions workflow and Renovate config`

## Story 4: fixture PR verification

This story is a verification run, not code.

**Owns:**

- A throwaway branch `test/419-fixture-bump`, based on the S4.1 branch.
- An evidence note added to `specs/issue-419-platform-versions/` after the run.

**Steps:**

1. Open a draft PR from the same repo whose base is the S4.1 branch. Use main
   as the base only after S4.1 has merged. The PR bumps `fixture-echo` from
   0.1.0 to 0.1.1: add one label to `deployment.yaml`, recompute the digest,
   set `released` to 2026-11-25, and set `adopted` to the UTC commit date (at
   least 14 days after `released`, not in the future).
2. Expect E-53: green CI, one sticky comment with test and prod hunks, and
   kubeconform and the fixtures in the log.
3. Push a second commit with a tiny values change. A values file is part of
   the chart tree, so recompute `digest` and update the pin. The same comment must be
   edited, not duplicated.
4. Push a negative commit that sets the image tag to `latest`. Expect E-37: red
   CI with PV004.
5. Revert it, then close the PR without merging and delete the branch.

**Acceptance:**

- The evidence note records the run URLs, the comment URL and the head SHAs.
  It holds no secrets and no raw logs.
- The PR is closed unmerged and the branch is deleted.

**Commit (evidence only):** `docs(#419): record fixture PR verification evidence`

## Dependency order and handoff

- Story 1 comes before Story 2, and Story 2 before Story 3.
- Story 4 needs all three stories.
  - With the S4.1 branch as base, nothing blocks it. Infrastructure Promotion
    Scope triggers only for `branches: [main]`, and the fixture PR never merges.
  - The merge of S4.1 to main waits for #779 to merge (P1 resolved) and for the
    CODEOWNERS review (P3). The S4.1 PR body must say it relies on #779 merging
    first. It must not edit `scripts/deployment_scopes.py` and must keep the
    planned file names (readiness.md).
- Hand-off to S4.2:
  - Append per-add-on `packageRules`.
  - Add Renovate annotations.
  - Extend `render` for umbrella charts that have upstream dependencies.
  - Add CRD schemas for kubeconform.
  - Decide where the digest is enforced at install time.
