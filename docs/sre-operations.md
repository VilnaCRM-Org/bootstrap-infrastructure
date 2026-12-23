# SRE Operations Guide

This page is the entry for daily work and for faults. Each topic has its own runbook;
this page says which one.

## Daily work

```bash
make doctor
make test
```

`make doctor` checks Docker and Compose and prints the paths that the Makefile uses. It
prints no secret. Run `make ci-pr` before you push a change of the infrastructure, the
Docker files or the workflows.

## Change a server, DNS or the edge

Nobody runs `pulumi up` by hand. A maintainer writes a comment in the pull request:

1. `/pulumi test preview`, and read the summary in the pull request.
2. `/pulumi test up`, and approve the environment `contabo-test`.
3. The same two steps with `prod`.

The [pre-apply guard](ci-guardrails.md#the-pre-apply-guard) refuses a plan that deletes
or reinstalls a server. A real reinstall has its own way, see
[k3s node bootstrap](k3s-node-bootstrap.md). The commands and faults of the workflow are
in [Contabo provider](contabo-provider.md).

## Change something in a cluster

Argo CD installs what `main` holds. Merge a pull request; do not use `kubectl apply`.
The way back is to revert the pull request. See [Platform tree](platform-tree.md).

## Release or roll back a service

A release to prod moves the branch `deploy/prod` of the service. See
[Service release](service-release.md) for the release, the rollback and the stop
switch, and [Release drills](release-drills.md) for the exercises.

## When something looks wrong

| Signal | Start here |
| --- | --- |
| The site is down or slow | [Status page](status-page.md) for test, [Observability](observability.md) for the metrics |
| The new version is bad | The rollback in [Service release](service-release.md) |
| The tunnel or admin access fails | [Cloudflare Tunnel and Access](cloudflare-access.md), with the console way in |
| A node does not come back | [k3s node bootstrap](k3s-node-bootstrap.md) |
| The nightly drift issue opens | [Contabo provider](contabo-provider.md) |
| A backup is missing or old | [R2 buckets](r2-buckets.md) and [State backend](state-backend.md) |
| A nightly workflow fails | The issue that `nightly-failure-alert.yml` opened |

Collect names, times and links to workflow runs. Never put a stack export, a token or
the content of a secret into an issue.

## CI Troubleshooting

Run the local command of the failed check:

- `Structural` -> `make test-pulumi && make test-dispatch-guards`
- `Policy` -> `make test-policy`
- `Ruff` -> `make test-ruff`
- `Ty` -> `make test-ty`
- `Maintainability` -> `make test-maintainability`
- `Architecture` -> `make test-architecture`
- `Dependency Hygiene` -> `make test-dependency-hygiene`
- `Unit` -> `make test-unit`
- `Coverage` -> `make test-unit && make test-policy && make test-coverage`
- `Run Bats Tests` -> `make test-cli`
- `Local Battery` -> `make ci-guardrails`
- `Secrets Scan` -> `make test-secrets`
- `Dependency Audit` -> `make test-deps-security`
- `Bandit` -> `make test-bandit`
- `Actionlint` -> `make test-actionlint`
- `Yamllint` -> `make test-yaml`
- `Hadolint` -> `make test-dockerfile`
- `Platform tree checks` -> `make test-platform-tree && make test-platform-tenancy`
- `Lint and test library chart` -> `make test-library-chart`
- `Validate pins and render diff` -> `make test-platform-versions`
- `CodeQL` and `Dependency Review` -> GitHub-native only

If the local command passes, the fault is probably in the workflow file.

## Cleanup

`make clean` removes the Compose state and the Python caches. It changes nothing in a
cloud account.
