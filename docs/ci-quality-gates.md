# CI Quality Gates

This page describes the checks for code, workflows and dependencies, and their limits.
The guards for servers, clusters and releases are in [CI guardrails](ci-guardrails.md).

## Checks on a pull request

| Check | GitHub job | Local command | Purpose |
| --- | --- | --- | --- |
| `Ruff` | `Python static checks` | `make test-ruff` | Lint, import order, format and McCabe complexity |
| `Ty` | `Python static checks` | `make test-ty` | Static types |
| `Maintainability` | `Python static checks` | `make test-maintainability` | Radon and Xenon limits |
| `Architecture` | `Python static checks` | `make test-architecture` | Import Linter contracts between the scripts |
| `Dependency Hygiene` | `Python static checks` | `make test-dependency-hygiene` | `uv lock --check`, and Deptry for missing, misplaced and unused packages |
| `Structural` | `Python static checks` | `make test-pulumi && make test-dispatch-guards` | Workflows, Makefile, Dockerfile, project files and links in the docs |
| `Unit` | `Unit, policy and coverage` | `make test-unit` | Unit tests with 100% line coverage |
| `Policy` | `Unit, policy and coverage` | `make test-policy` | Tests of the pre-apply guard with 100% line coverage |
| `Coverage` | `Unit, policy and coverage` | `make test-coverage` | Combined branch coverage of the `Unit` and `Policy` data; it does not run the tests again |
| `Local Battery` | its own | `make ci-guardrails` | The pre-apply guard on good and bad previews |
| `Run Bats Tests` | its own | `make test-cli` | The Make targets |
| `Secrets Scan` | `Security scans` | `make test-secrets` | Gitleaks on tracked Git content: all commits of a pull request, the last commit on `main` |
| `Dependency Audit` | `Security scans` | `make test-deps-security` | `pip-audit --strict` |
| `Bandit` | `Security scans` | `make test-bandit` | Security lint for Python |
| `Actionlint` | `Workflow and file lint` | `make test-actionlint` | Workflow syntax |
| `Yamllint` | `Workflow and file lint` | `make test-yaml` | Workflow, stack and platform YAML |
| `Hadolint` | `Workflow and file lint` | `make test-dockerfile` | Dockerfile |
| `Dependency Review` | its own | GitHub-native | New packages against the GitHub advisories |
| `CodeQL (python)`, `CodeQL (actions)` | its own | GitHub-native | Code scanning |

[CI architecture](ci-architecture.md#required-checks) lists which of them are required.
`make ci-pr` runs all local ones. `make ci` adds the mutation tests, which never run on
GitHub.

## Scheduled reports

These reports are visible, but they do not stop a pull request:

| Report | Local command | Purpose |
| --- | --- | --- |
| Wily trends | `make report-maintainability-trends` | Maintainability over the history |
| Vulture | `make report-dead-code` | Code that is probably dead |
| Docstring coverage | `make report-docstrings` | Docstrings of reusable modules |
| CycloneDX SBOM | `make report-sbom` | SBOM of the Python environment, with an artifact attestation in `nightly-quality.yml` |
| `Scorecard` | GitHub-native | OpenSSF repository health |

`make report-quality` runs the four local ones. In a Docker-mounted Git worktree Wily
cannot read the history. Then the report holds the current Radon numbers instead.

## Limits

- Ruff McCabe complexity: at most `10`
- Xenon: block and module at most `B`, average `A`
- Radon maintainability index: at least `B`
- Combined branch coverage: `100%`
- Line coverage of the unit suite and of the policy suite: `100%`
- Vulture confidence: `80`

A lower limit is a design decision of its own. It is not a way to make a check green.

## Architecture contracts

The scripts import each other by file name. Import Linter checks five contracts, and
`pyproject.toml` names their modules:

- The pre-apply guard reads local files only: no network, no other program, no hosting
  client.
- The jobs that hold the release App token need no installed package. They run plain
  Python.
- `ci_changes.py` runs before anything is installed.
- Release code does not import hosting or platform code.
- Platform checks do not import hosting or release code.

A test fails when a contract names a deleted module, or when a new `platform_*` script
is in no contract.

## Dependency rules

- `uv lock --check` fails when `pyproject.toml` and `uv.lock` differ.
- Deptry reports missing, misplaced, transitive and unused packages. Command-line tools
  are excepted by name in `pyproject.toml`, because no code imports them.
- The two Pulumi projects, `pulumi/clusters` and `pulumi/state-backend`, have their own
  `requirements.txt` and virtual environment. Their SDKs are not in `uv.lock`.

## Exceptions

1. Write the reason next to the suppression.
2. Use the smallest rule and the smallest scope.
3. Do not switch off a whole tool.

`.pulumi-backend/` is excluded from Yamllint, because it is local state. Hadolint
ignores `DL3059` everywhere, and `DL3008` only at the package steps of the Dockerfile.
