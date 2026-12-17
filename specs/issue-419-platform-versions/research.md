# Research: S4.1 `platform/versions.yaml` and its CI (#419)

Date: 2026-12-17. Epic: #316 (E4). Traces: FR-26, NFR-28, NFR-29.
Planning dir: `specs/issue-419-platform-versions/`.

## 1. Requirement sources

| Source | Content that binds this story |
| --- | --- |
| Issue #419 | One pin file (chart version, chart digest, app image digests), 14-day age rule, rendered test/prod diff posted on the PR, `kubeconform`, policy fixtures, Renovate one PR per add-on. Verification: helper unit tests at 100 % branch coverage, CI run on a fixture PR. |
| `issue-307.../prd.md` FR-26 | Floating versions rejected. A version at least 14 days old when adopted. CI fails on floating version or age < 14 days; diff posted on the PR. |
| NFR-28 | One pin file, 14-day age, one PR per add-on. |
| NFR-29 | Make targets, Python helpers (no new bash helpers), 100 % branch coverage, tighten-only gates, `type(#issue): subject`. |
| `migration-strategy.md` 3.3 "Version-pin policy" | Items 1, 2, 6: one file; Renovate PR per add-on; CI renders and diffs test and prod, runs `kubeconform` and policy fixtures; local k3d reads the same pins. |
| `migration-strategy.md` layout | `platform/versions.yaml`; `platform/addons/<addon>/` holds `Chart.yaml` (umbrella pin) and `values-{local,test,prod}.yaml`. |
| `epics.md` S4.2 | Depends on S4.1. Real add-ons, app-of-apps and umbrella charts arrive there, not here. |

## 2. Repository facts that constrain the design

| Area | Fact | Consequence |
| --- | --- | --- |
| Coverage | `test-unit` runs `pytest tests/unit` with `--cov=./scripts` into `.coverage.unit` and fails under 100 % for `pulumi/*,scripts/*`. `.coveragerc` sets `branch = True`. `test-coverage` combines unit, integration and policy data with `TOTAL_COVERAGE_INCLUDE=pulumi/*,policy/*,scripts/*`. | The helper must reach 100 % line and branch coverage from `tests/unit` alone. |
| Main guard | Scripts end with `if __name__ == "__main__":  # pragma: no cover`. | Reuse that pattern. |
| Test import style | Tests insert `scripts/` into `sys.path` and call `importlib.import_module("<name>")`. | No static import of the helper, so deptry sees no new first-party name. |
| deptry | `known_first_party` lists every script module that is imported by name. Editing `pyproject.toml` is out of scope. | One helper module. It imports only stdlib, `yaml` and the listed `_script_support`. |
| Dependencies | `pyyaml` is a runtime dependency. `jsonschema` is dev-only (DEP004). | Use stdlib plus PyYAML. No new dependency and no `uv.lock` change. |
| Complexity | Ruff `C90` max 10. xenon `--max-absolute B --max-modules B --max-average A`. | Each function stays at CC ≤ 7. Rules sit in a table of small functions. |
| Security lint | Bandit runs on `scripts`. `_script_support.run` already carries `# nosec B603`. | Downloads need `# nosec B310` and an https-only check. Tar members are read by name, never with `extractall`. |
| Python | `requires-python >=3.10,<3.12`. The image uses 3.11. | No `datetime.UTC`, no `tarfile` `filter=`. |
| Actions pins | `actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5`, `actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02`, `actions/download-artifact@95815c38cf2ff2164869cbab79da8d1f422bc89e` (the same pair as in `pulumi-pr-guardrails.yml`). | Reuse these exact SHAs. `test_actions_are_pinned_to_full_commit_shas` checks every workflow. |
| Workflow style | Top-level `permissions: contents: read`, `concurrency` per PR, `defaults.run.shell: bash`, `timeout-minutes`, `persist-credentials: false`, then `make start` and a Make target. | Copy this style. |
| Comment precedent | `pulumi-pr-command-runner.yml` posts with `gh api ... issues/<n>/comments --input -` from a job holding `pull-requests: write`, and validates `PR_NUMBER` with a regex. | Reuse the pattern: env-only inputs, a body file, no `${{ }}` inside `run`. |
| Tool install | The Dockerfile installs actionlint, gitleaks and hadolint with `sha256sum -c`. The Dockerfile is out of scope. | Install helm and kubeconform from the helper with sha256 checks. |
| Lint scope | `YAML_LINT_PATHS` includes `.github/workflows` but not `platform/`. `test-actionlint` lints all workflows. | The new workflow must pass yamllint and actionlint. The helper parses `versions.yaml` strictly on its own. |
| Test discovery | No pytest config file exists, so `pytest -q tests/unit` collects every `tests/unit/test_*.py`. The dev image copies only `pyproject.toml` and `uv.lock`. Compose bind-mounts the repo at `/workspace`, so new tests, `tests/fixtures/platform/`, `.github/` and `Makefile` are visible without Dockerfile or `.dockerignore` edits. Coverage measures only `pulumi/` and `scripts/` (`--cov`), never test files. The image has `make`. The implement sandbox allows only `platform/*`, `renovate.json`, `.github/renovate.json`, `scripts/platform_*.py`, `tests/unit/test_platform_*.py`, `tests/fixtures/platform/*`, `.github/workflows/platform-*.yml`, `Makefile`, `docs/platform-versions.md` and `specs/*`. | Every test file is named `tests/unit/test_platform_*.py`. There is no `.bats` file and no `tests/pulumi` file. No existing file besides the one Makefile hunk needs an edit. |
| CODEOWNERS / governance | `scripts/governance_paths.py` globs `/scripts/`, `/Makefile` and `/.github/workflows/` as governance paths (@Kravalg review). | The PR needs @Kravalg review. |
| Promotion scope | `governance-promotion.yml` runs on `pull_request_target` for `branches: [main]`. It runs main's own copy of `scripts/deployment_scopes.py`, whose path table is hard-coded. Two problems follow. (i) That script raises `ValueError` ("Unclassified changed path requires reviewed scope mapping") for the new paths: `platform/...`, the new script, the new workflow and `.github/renovate.json`. (ii) `Makefile` is listed in `CENTRAL_EXECUTION_FILES`, so a Makefile change selects all three stacks. The PR then stays pending until test and prod apply and drift succeed. | P1 is RESOLVED by option A: PR #779 (commit 32b51a8) adds the class "Kubernetes platform input; no AWS stack", and the planned names match it. Makefile still lists all stacks, but that report is informational only. This PR must not edit `deployment_scopes.py`, and it relies on #779 merging first (see readiness.md). |
| PR #779 overlap | #779 modifies `Makefile` (`.PHONY` line, new `test-dispatch-guards`, `test-battery`, `ci-pr-unprivileged`, `YAML_LINT_PATHS`), `pyproject.toml`, `uv.lock`, `tests/unit/make_targets.bats`, `scripts/deployment_scopes.py` and 20 workflows. It adds a dispatch-guard inventory for `workflow_dispatch`. | Touch none of those files except one new Makefile hunk placed away from #779's hunks. The new workflow has no `workflow_dispatch` trigger. |
| Renovate | No Renovate config exists. `dependabot.yml` covers only pip under `/pulumi`. | The new Renovate config must restrict itself to `versions.yaml` (`enabledManagers`) so it does not overlap Dependabot. |

## 3. External tool behaviour (verify versions at implementation time)

- **Renovate.** Custom managers use `customType: "regex"` and `managerFilePatterns`, which replaced `fileMatch` in v41. Capture groups: `datasource`, `depName`, `packageName`, `currentValue`, `currentDigest`, `registryUrl`, `versioning`, `depType`. Patterns are JavaScript/RE2 regexes. Named groups are written `(?<name>)`; Python needs `(?P<name>)`. `minimumReleaseAge` together with `internalChecksFilter: "strict"` holds a branch back until the release is old enough. Upgrades that share a `groupName` share one branch and one PR. The `helm` datasource returns no chart digests, so chart digests are maintained by hand. The `docker` datasource updates `currentDigest`.
- **Helm.** `helm template` of a local chart without dependencies makes no network calls. `lookup` returns empty without a cluster. Argo CD 3.x embeds Helm 3, so pin Helm 3.x to avoid output drift between CI and Argo CD.
- **kubeconform.** The default schema location fetches from a moving `master` branch. Pass `-schema-location` with a URL pinned to a commit SHA, plus `-strict`, `-summary` and `-output json`. Never pass `-ignore-missing-schemas`.
- **GitHub.** `pull_request` from a fork gets a read-only token and no secrets. `pull_request_target` with a checkout of PR code is a known injection vector and is excluded. Comment bodies are limited to 65 536 characters. The step summary is limited to 1 MiB. An artifact downloaded inside the same run needs no `actions: read`.

## 4. Options weighed (decisions are in architecture.md)

| Question | Options | Chosen |
| --- | --- | --- |
| Fixture placement | (a) a marked fixture entry in `platform/versions.yaml`; (b) empty `addons: {}` plus a fixture pin file under `tests/fixtures/` | (b). The real file feeds S4.2 consumers and local k3d (strategy 3.3 item 6), so a fixture entry there could leak into a cluster. |
| Helper layout | one module or several private modules | One module, because of the deptry `known_first_party` constraint. |
| Tool install | Dockerfile, a marketplace setup action, or the Python helper | The Python helper. The Dockerfile is out of scope, and a setup action adds a third-party trust root. |
| Digest verification | Online registry checks or offline | Offline only. CI never calls a registry. |
| One PR per add-on | per-add-on `packageRules` with `groupName`, or a templated `branchTopic` | Per-add-on `packageRules`, with a parity check in the helper. Template support for `branchTopic` is less certain. |
| Diff comment | `pull_request_target`, `workflow_run`, or a split job inside `pull_request` | A split job inside `pull_request`, for same-repo PRs only. Forks get the step summary and an artifact. |

## 5. Open questions (carried to readiness.md)

1. Q1: Is the two-date age rule (`released`, `adopted`) the intended reading of "adoption date"? See architecture ADR-3.
2. Q2: Resolved. The owner chose option A: path mapping in PR #779, which merges first (P1 in readiness.md).
3. Q3: Install the Renovate app (Mend-hosted or self-hosted) on this repository (P2).
4. Q4: Renovate commit prefix `deps(platform):` versus the NFR-29 form `type(#issue)`. Dependabot already uses `deps(pulumi)`.
