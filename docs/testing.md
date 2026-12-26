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

## Rust programs

`make test-alert-bridge` checks and tests `components/alert-bridge` on the host; it needs rustup, and
`rust-toolchain.toml` pins the compiler. It is not part of `make test`, `make ci-pr` or `make ci`. GitHub runs it in the job
`Components (Rust)`, only for a pull request that changes `components/**`. `make prove-alert-bridge` runs the program with the
real vmalert and Alertmanager, by hand ([record](../tests/docker/alert-bridge/README.md)).

## Which battery to run

| Command | Content |
| --- | --- |
| `make test` | Structural, policy, quality, hygiene, unit, coverage and CLI tests |
| `make ci-pr` | `make test`, plus the image build, the security scans and the guard run |
| `make ci` | `make ci-pr`, plus the mutation tests |

GitHub runs the parts of `make ci-pr` as separate jobs.
[CI architecture](ci-architecture.md) describes them.
