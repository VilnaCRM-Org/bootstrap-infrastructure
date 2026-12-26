# CI Guardrails

This page lists what stops a dangerous change before it reaches a server, a cluster or
prod. The checks for code quality are in [CI quality gates](ci-quality-gates.md), the
workflow files in [CI architecture](ci-architecture.md).

## Before a merge

| Guard | Local command | What it stops |
| --- | --- | --- |
| `Local Battery` | `make ci-guardrails` | A pre-apply guard that refuses a committed stack file, or that accepts a dangerous preview |
| `Unit, policy and coverage` | `make test-policy` | A change of the guard that its tests do not cover |
| `Python static checks` | `make test-pulumi && make test-dispatch-guards` | A workflow without pins, minimal rights, a time limit or the dispatch guard |
| `Security scans` | `make test-secrets` | A committed secret, in every commit of the pull request |
| `Security scans`, `CodeQL (python)`, `CodeQL (actions)` | `make test-bandit` | Known unsafe patterns in code and workflows |
| `Security scans`, `Dependency Review` | `make test-deps-security` | A package with a known vulnerability |
| `Platform checks` | `make test-platform-tree && make test-platform-tenancy && make test-platform-guardrails` | Too many rights for a tenant or an add-on, an unpinned chart, a wrong Argo CD project, a stateful object that Argo CD could delete |

The names of the required checks are in
[CI architecture](ci-architecture.md#required-checks).

## The pre-apply guard

`scripts/contabo_preapply_guard.py` reads the preview of a Pulumi stack and refuses a
plan that may cost money or lose a server: a deleted, replaced or reinstalled server, a
server without protection, more servers than the cost record allows, a second cloud
provider, or an open port in the firewall. The deploy workflow runs it on each preview
and again on the saved plan before each `up`. No label and no comment turns it off.
See [Contabo provider](contabo-provider.md).

Two required checks keep the guard itself honest, and both run without a secret:

- `make test-policy` runs its unit tests and requires 100% line coverage of the guard.
- `Local Battery` runs the real command line of the guard in the CI image,
  `scripts/contabo_guard_battery.py`. The committed stack files and a good preview must
  pass. Each bad preview in `tests/fixtures/contabo_guard/` must be refused for its own
  reason. A guard that refuses everything or accepts everything fails.

When you add a rule to the guard, add a refused preview for it.

## Before an apply

- `/pulumi test|prod preview` and `up` in a pull request start the deploy workflow. It
  reads the pull request again and works on that exact commit.
- `up` waits for a reviewer of the environment `contabo-test` or `contabo-prod`, and
  applies only the saved plan that the guard checked.
- A nightly drift run compares the servers and the Cloudflare edge with the code.

The secrets of these steps are in
[GitHub Actions secrets and variables](github-actions-secrets.md).

## Before a release reaches prod

The release App alone may move `deploy/prod`, and only to a commit that ran in test
long enough and whose image has a valid signature. In the cluster the new version gets
little traffic first, and goes back alone when the measured errors or times are worse.
See [Service release](service-release.md) and [Release drills](release-drills.md).

## History

Until December 2026 this repository also had checks for AWS stacks (preview,
destructive diff, cost proxy, IAM validation, the governance promotion). The AWS
accounts are gone, and the code was deleted with
[issue 768](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/768).
