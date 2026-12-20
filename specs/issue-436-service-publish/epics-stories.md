# Epics and stories: S6.1 `service-publish.yml` (#436)

Epic E6 (#318). One story, delivered as one PR stacked on #781, in four ordered
tasks that share files and therefore run sequentially in one implementer.

## Story S6.1

As a release manager, I want a reusable workflow that builds amd64 and arm64
images, generates an SBOM with syft and SLSA provenance and pushes by digest to
GHCR, so that every service publishes the same way.

Acceptance (from #436):

- AC1: Given a service push to `main`, when the workflow runs, then
  `ghcr.io/vilnacrm-org/<svc>@sha256` exists with both architectures and an SBOM.
- AC2: Given a build failure on one architecture, when the workflow ends, then
  nothing is pushed.

### T1 Pin schema and PV014 (SP-FR10, SP-FR11, SP-NFR4, SP-NFR6)

Files: `platform/versions.yaml`, `scripts/platform_versions.py`,
`tests/unit/test_platform_versions*.py`, `tests/fixtures/platform/**`,
`docs/platform-versions.md`.

| Case | Type | Expected |
| --- | --- | --- |
| Real pin file with syft, buildx, three build images | positive | `check` exit 0 |
| `build_images.x.tag: latest` | negative | PV004 |
| `build_images.x.digest` missing or short | negative | PV005 |
| syft adopted 13 days after release | boundary | PV007; 14 days passes |
| unknown key under `build_images.x` | negative | PV001 |
| `build_images` or publish tools absent in a non-real document | boundary | pass (optional keys); existing fixtures and tests unchanged |
| `build_images` absent in the real file | negative | PV014 (missing pin) |
| `tools.syft` version changed vs base with same sha256 | negative | PV009 |
| tag changed vs base without new digest/dates | negative | PV009 |
| workflow env digest differs | negative | PV014 naming key |
| workflow env key missing / workflow file missing | negative | PV014 |
| `fixtures` command and `real-*` policy fixtures | regression | no PV014 findings (PV014 runs only for the real `PINS_PATH`) |
| extra env key in workflow | boundary | pass |
| `install-tools` still installs only helm and kubeconform | regression | existing tests pass |

### T2 Reusable workflow, self-test, fixtures (SP-FR1–SP-FR9, SP-NFR1–3, SP-NFR5, SP-NFR7)

Files: `.github/workflows/service-publish.yml`,
`.github/workflows/service-publish-selftest.yml`,
`tests/fixtures/service-publish/{ok,arm64-fails}/Dockerfile`.

| Case | Type | Expected |
| --- | --- | --- |
| self-test `ok` on the PR | positive (AC1 path) | local registry index with linux/amd64 + linux/arm64, SBOM and provenance each; SPDX artifact with two files; digest output valid |
| self-test `arm64-fails` | negative (AC2) | plain log shows the fixture step failing on linux/arm64 and done on linux/amd64; catalog has no repository; job green |
| fork or non-`vilnacrm-org` main push | negative | effective target local |
| expect-failure with a building fixture | negative | job fails (covered by contract test of the assertion step; not run in CI) |
| GHCR target on `pull_request` | negative | effective target local, no `docker login` |
| input `context: ../x` or `/abs` | negative | resolve step fails before build |
| main push in a service repo | positive (AC1 real) | external evidence after merge: S24.2 workflow test repository run, then S16.2 |

### T3 Scope classification and contract tests (SP-FR12, SP-NFR1, SP-NFR2)

Files: `scripts/deployment_scopes.py`, `tests/unit/test_deployment_scopes.py`,
`tests/unit/test_service_publish_workflow_contracts.py`.

| Case | Type | Expected |
| --- | --- | --- |
| `.github/workflows/service-publish.yml` | positive | execution validation, no stacks |
| `.github/workflows/service-publish-selftest.yml` | positive | same |
| `.github/workflows/nested/service-x.yml` | boundary | unclassified ValueError |
| contract assertions from architecture "Tests" | positive/negative | pass on real files; each assertion fails on a mutated copy where cheap |

### T4 Docs (SP-NFR7)

Files: `docs/service-publish.md` (caller snippet pinned by SHA, inputs/outputs,
targets, caller concurrency with `cancel-in-progress: false` on main, pin refresh, limitations (GHCR login and first-package creation by `GITHUB_TOKEN` are untested until S24.2 and S16.2 and can be blocked by an org package setting), follow-ups S6.2/S6.3/S24.2/S16.2), link from
`docs/platform-versions.md`.

## Validation commands (no cloud credentials)

- `make test-platform-versions`, `make test-unit` (100% coverage), `make test-quality`,
  `make test-repo-hygiene` (actionlint, yamllint), `make test-security`,
  `uv run python scripts/workflow_dispatch_inventory.py --check` (through make),
  `make test-guardrails-unprivileged` where runnable.
- Local smoke of the build command with docker buildx against a local registry
  (optional, one run at a time, machine-wide E2E limit).
- PR CI run of `service-publish-selftest.yml` is the acceptance evidence.

## Dependencies and order

T1 → T2 (PV014 reads the workflow) → T3 → T4. No state, IAM or backend changes;
no Pulumi stack selected.
