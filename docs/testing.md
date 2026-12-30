# Testing and Validation

Run `make doctor` first when Docker or Compose may be the problem.

The unit suite and the policy suite each need 100% line coverage of the code that they
measure. `make test-coverage` combines their data and needs 100% branch coverage. A
test run below a limit fails, locally and on GitHub.

## Structural tests

```bash
make test-pulumi
make test-dispatch-guards
```

They check the workflows (pins, rights, time limits, draft rules), the Makefile, the
Dockerfile, Compose, the project files and the links between the docs. They also check
that `pulumi/` holds only the two live projects.

## Unit tests

```bash
make test-unit
```

They cover the scripts and both Pulumi programs. A Pulumi program runs against mocks,
so no provider and no credential is needed.

## Policy tests

```bash
make test-policy
make test-guardrails
```

`make test-policy` tests the pre-apply guard and its offline run.
`make test-guardrails` runs the command line of the guard on the committed stack files
and on bad previews. See [CI guardrails](ci-guardrails.md#the-pre-apply-guard).

## Coverage

```bash
make test-unit
make test-policy
make test-coverage
```

The last command reads `.coverage.unit` and `.coverage.policy`, so run the others
first.

## Quality checks

```bash
make test-quality
make test-repo-hygiene
make test-security
```

Ruff, Ty, Radon, Xenon and Bandit read `pulumi` and `scripts`; Ruff also reads `tests`.
Ty skips the two Pulumi projects, because their SDKs are installed per project.
[CI quality gates](ci-quality-gates.md) has the limits.

## Platform tests

```bash
make test-platform-tree
make test-platform-tenancy
make test-library-chart
make test-platform-versions
```

They render and check everything that Argo CD installs, without a cluster.
`make test-platform-cluster CLUSTER=k3d|kind|canary` starts a throw-away cluster on
your machine. See [Platform tree](platform-tree.md).

## Mutation tests

```bash
make test-mutation
```

The run changes the code that decides about prod (`scripts/_canary_gate.py`,
`scripts/_holds.py`, `scripts/_soak.py`) and expects a test to fail each time. It is
slow and runs only locally. Run it when you change one of these files. The variables
`MUTATION_PATHS`, `MUTATION_TEST_TARGETS`, `MUTATION_COVERAGE_TARGETS` and
`MUTATION_RUNNER` select other files; an empty variable is ignored.

## CLI tests

```bash
make test-cli
```

Bats checks each Make target in a dry run or by its help text.

## k3d edge harness

`make test-edge-spike` runs the S26.1 k3d edge harness on the host (Docker,
k3d, kubectl and helm required). It is not part of `make test`, `make ci-pr`
or `make ci`; GitHub runs it nightly and on demand only. Run one k3d cluster at a time. See
[k3d edge harness](edge-spike.md).

## Local cluster

`make stack-test` checks a running local cluster, and
`uv run python tests/e2e/local_cluster_e2e.py start|tilt|faults|backends|hooks` starts one, checks it and
deletes it (Docker required). Neither is part of `make test`, `make ci-pr` or `make ci`. See
[Local development cluster](local-cluster.md).

## Components

The Go and Rust programs under `components/` have their own targets on the host:

- `make test-github-verify`: the metric plugin of the canary, with the race detector. It needs Go
  and a C compiler ([README](../components/github-verify/README.md)).
- `make test-edge-waf`: the firewall of the edge with its request samples. It needs Go and a C compiler. `make prove-edge-waf`
  runs it behind the real Traefik, by hand ([record](../tests/docker/edge-waf/README.md)).
- `make test-ab-analysis`: the A/B analysis job. It needs `rustup`
  ([README](../components/ab-analysis/README.md)).
- `make test-alert-bridge`: the program that turns alerts into issues. It needs `rustup`, too.
  `make prove-alert-bridge` runs it with the real vmalert and Alertmanager, by hand
  ([record](../tests/docker/alert-bridge/README.md)).

GitHub and the metrics store are stubs. None of them is part of `make test`, `make ci-pr` or
`make ci`. GitHub runs the four tests as steps of `Lint and test library chart`, only for a pull request that changes `components/**`.

`make test-flag-events` runs the pipeline and the alerts of the prepared chart [flag-events](flag-events.md) in Vector and
vmalert-tool. `make test-platform-tenancy` runs it too.

## Experiments

The rules for flag files, the kill and the registry have unit tests with a fake GitHub (`test_flags_lint.py`,
`test_flag_kill.py`, `test_experiments_registry.py`). The time of a kill needs a cluster, see
[the drill](experiments.md#the-drill).

## QA hooks

`tests/k3d/qa-hooks/stub_client.py` prints the calls of a QA client. It sends nothing without
`--live`, and only the [rehearsal](qa-hooks.md#rehearsal) uses that.

## Which battery to run

| Command | Content |
| --- | --- |
| `make test` | Structural, policy, quality, hygiene, unit, coverage and CLI tests |
| `make ci-pr` | `make test`, plus the image build, the security scans and the guard run |
| `make ci` | `make ci-pr`, plus the mutation tests |

GitHub runs the targets of `make ci-pr` as steps of the joined jobs.
[CI architecture](ci-architecture.md) describes them.
