# VilnaCRM infrastructure

[![SWUbanner](https://raw.githubusercontent.com/vshymanskyy/StandWithUkraine/main/banner2-direct.svg)](https://supportukrainenow.org/)

[![PR Checks](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/workflows/pr-checks.yml/badge.svg)](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/workflows/pr-checks.yml)
[![PR Heavy Suites](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/workflows/pr-heavy.yml/badge.svg)](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/workflows/pr-heavy.yml)

This repository holds the servers, the Kubernetes platform and the release automation of
VilnaCRM, as code.

## What is inside

- `pulumi/clusters`: the Contabo servers, the Cloudflare tunnel, DNS and Access of the
  test and the prod cluster. `pulumi/state-backend`: the R2 buckets for the Pulumi state.
- `platform/`: everything that Argo CD installs in the clusters, with the tenants, their
  limits and the admission policies.
- `charts/vilna-service`: the library chart that each service uses.
- `scripts/`: the guards, the platform checks and the release automation.
- `.github/workflows`: the pull request checks, the deploy workflows and the reusable
  workflows of the services.

A change goes to test first, then to prod. A person approves each change of a server.

## License

This software is distributed under the [Creative Commons Zero v1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/deed) license. Please read [`LICENSE`](LICENSE) for details.

## Documentation

All project docs live under `docs/` to keep everything version controlled. Start with the handbook and jump directly to common topics:

- [Quick Start](docs/README.md#quick-start)
- [Local Tooling](docs/README.md#local-tooling)
- [Development Environment](docs/README.md#development)
- [PyCharm Autocomplete](docs/pycharm-autocomplete.md)
- [CI/CD and Secrets](docs/README.md#cicd-and-secrets)
- [CI Quality Gates](docs/ci-quality-gates.md)
- [CI Guardrails](docs/ci-guardrails.md)
- [CI Architecture](docs/ci-architecture.md)
- [Security Baseline](docs/security-baseline.md)
- [uv and Rust-native Python tooling](docs/uv-rust-python-tooling-plan.md)
- [SRE Operations](docs/sre-operations.md)
- [Testing and Validation](docs/README.md#testing-and-validation)
- [Kubernetes Platform](docs/README.md#kubernetes-platform)
- [Security](docs/README.md#security)
- [Contributing](docs/README.md#contributing)
- [Sponsorship](docs/README.md#sponsorship)

Community Q&A lives under the [`vilnacrm` tag on Stack Overflow](https://stackoverflow.com/questions/tagged/vilnacrm). For questions or feature requests, open an issue.

## Local test suites

Docker Compose CLI 2.24.0+ is required because `docker-compose.yml` uses the
`env_file.required` flag (older Compose releases fail to parse it).

## Environment files

The Makefile resolves the effective env file as the first existing file from
`.env` and `.env.empty`.

- `.env` is git-ignored and should hold local secrets or developer-specific overrides.
- `.env.empty` is committed and acts as the minimal fallback so Docker Compose and `make` targets still run in a fresh clone.
- `.env.dist` remains an optional example/template file you can copy from when you want a fuller starting point; unlike `.env.empty`, it is not the automatic fallback used by the Makefile.

For onboarding, create or update `.env` with any local overrides you need, keep
`.env.empty` safe to commit, and refresh `.env.dist` only when the example
values or documented setup flow changes.

If you want a local `uv` environment outside Docker, create it once:

```sh
export UV_PROJECT_ENVIRONMENT="${HOME}/.venvs/bootstrap-infrastructure"
uv venv --seed "${UV_PROJECT_ENVIRONMENT}"
uv sync --all-groups
```

The Docker workspace already ships with an isolated seeded environment outside
the bind-mounted repository tree, so the `make` targets remain the recommended
way to run the test suites (see `docker-compose.yml` for
the canonical workspace layout):

```sh
# Build the dev image used by the local and CI batteries
make build

# Configuration validation
make test-pulumi

# Rust-based quality gates
make test-quality

# Tests of the guard that each server change must pass
make test-policy

# Unit tests of the scripts and the Pulumi programs
make test-unit

# Combined branch coverage
make test-coverage

# Mutation analysis (time-consuming)
make test-mutation
```

Use the local batteries that match the scope of your change:

- `make test` runs the faster structural, policy, quality, repo-hygiene, unit, coverage, and CLI battery.
- `make test-security` and `make test-guardrails` focus on the safety controls.
- `make ci-pr` runs the whole non-mutation pull-request battery locally before merge; GitHub runs it as separate jobs.
- `make ci` runs the full local superset, including the prerequisite check, image build, guard run, security scans, and mutation suite. Mutation runs only locally, never in GitHub CI.
- `make report-quality` generates the scheduled Wily, Vulture, docstring-coverage, and SBOM reports locally.

Run `make doctor` when you need a fast prerequisite check before debugging local
Docker or Compose behavior.

Nobody applies a change of a server from a laptop. A maintainer writes
`/pulumi test preview` or `/pulumi test up` in the pull request, see
[Contabo provider](docs/contabo-provider.md) and
[GitHub Actions Secrets and Variables](docs/github-actions-secrets.md).

## Security

Please disclose any vulnerabilities found responsibly – report security issues to the maintainers privately.
