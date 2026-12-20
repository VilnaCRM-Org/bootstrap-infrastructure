# Brief: S4.1 `platform/versions.yaml` and its CI (#419)

Epic #316 (E4) · Phase P1 · Milestone M-WEB · Size 2 days · Depends on: none.
Traces: FR-26, NFR-28, NFR-29.

## Problem

The k3s platform will run upstream add-ons such as Argo CD, cert-manager and
Sealed Secrets. Without one reviewed pin file, any of them could reach a
cluster on a floating tag, a moving chart range or a release that is days old.
There is also no CI that shows reviewers what a version bump changes in test
and prod.

## Goal

Before any add-on lands (S4.2 onward), deliver:

1. **The pin file.** `platform/versions.yaml` is the single pin file. Each add-on
   entry has a chart version, a chart digest, app image digests and dates.
2. **The helper.** A Python helper, run with `uv run`, that:
   - rejects floating or inexact versions, missing or malformed digests, and
     versions under 14 days old at adoption;
   - renders the test and prod output of a fixture add-on and diffs it against
     the base branch;
   - runs `kubeconform` and the pin-policy fixtures.
3. **The workflow.** `.github/workflows/platform-versions.yml` runs the helper
   through one Make target. It posts the diff on same-repo PRs. On fork PRs the
   diff goes to the job summary and an artifact.
4. **Renovate.** A Renovate config that opens one PR per add-on, with
   `minimumReleaseAge` set to 14 days and scoped to `versions.yaml` only.

## Users

- Platform maintainers (@dmytrocraft, @Kravalg) review the bump PRs.
- S4.2 and later stories add real add-ons through this contract.
- Renovate is the producer of bump PRs.

## In scope

The scope is new files plus one new Make target:

- `platform/versions.yaml` with a header, `schema_version`, `tools`, and an
  empty `addons: {}`.
- `scripts/platform_versions.py`, with tests in `tests/unit/test_platform_*.py` only.
- The fixture chart and the fixture pin file under
  `tests/fixtures/platform/`.
- The pin-policy fixtures under `tests/fixtures/platform/policy/`.
- `.github/workflows/platform-versions.yml`.
- `.github/renovate.json`.
- `docs/platform-versions.md`.
- The Make target `test-platform-versions`.

## Out of scope

The owner fixed this scope. Do not widen it.

- Real add-ons, umbrella charts, app-of-apps and `platform/addons/*`. S4.2 and
  later stories add these.
- Edits to existing files other than the one Makefile hunk. This excludes
  `pyproject.toml`, `uv.lock`, the Dockerfile, `docs/README.md`, CODEOWNERS,
  `scripts/deployment_scopes.py`, `tests/unit/make_targets.bats` and every
  workflow that PR #779 changes.
- `tests/k3d/edge-spike/` and `spikes/contabo-provider/`.
- Online digest checks against registries, and signature verification
  (cosign). Both are later E4 stories.
- Kubernetes admission policies under `platform/policies/` (ValidatingAdmissionPolicy
  and ClusterImagePolicy). In this story "policy fixtures" means the
  pin-policy fixtures only.
- Licence tables (R23) and adding the target to `make test-battery` / `ci-pr`.
  Both are follow-ups (readiness.md).

## Hard constraints

- No AWS calls, no AWS credentials, no OIDC, no `id-token` permission.
- Python plus Make only. No new bash helper scripts. Inline `run:` steps stay
  small and data-only.
- Use `uv run` for Python.
- The helper keeps 100 % branch coverage from `tests/unit`, and
  `make test-coverage` stays green.
- The ruff, ty, xenon/radon, import-linter, deptry, bandit, yamllint and
  actionlint gates stay green.
- Actions are pinned by full commit SHA, with least-privilege `permissions`.
- No `pull_request_target`. A job that holds a write token never runs PR code.
- `helm` and `kubeconform` come from pinned versions with sha256 verification.
  No `curl | bash`.
- The 14-day floor is a code constant and can only be tightened.

## Success measures

| Measure | Target |
| --- | --- |
| Fixture bump PR | CI renders test and prod, posts one sticky diff comment, and runs kubeconform and the fixtures. Green. |
| Negative fixture commit | A floating tag, a 13-day age or a missing digest turns CI red with the rule id. |
| Helper coverage | 100 % line and branch in `.coverage.unit`. |
| AWS footprint | Zero. No `aws`, OIDC or role variables in the workflow or the target. |
| Registry calls in CI | Zero. Only `get.helm.sh`, GitHub release downloads and the SHA-pinned schema URL. |

## Delivery

Three implementation stories in one PR, plus one verification story that uses a
throwaway fixture PR (epics-stories.md). Commits use `type(#419): subject`,
for example `feat(#419): add platform pin file and version policy validator`.
