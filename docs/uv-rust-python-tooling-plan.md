# uv and Rust-Native Python Tooling

This document records the implemented Python tooling changes from
[issue #16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/16).

## What changed

- Poetry was removed from the active Python workflow.
- `uv` now owns dependency locking, syncing, and command execution.
- `uv.lock` is committed and used by the Docker image and local development.
- Ruff and Ty were added as CI checks and `make` targets; they now run as steps of the `Python static checks` job.

## Runtime model

The Docker workspace keeps its `uv` virtual environment outside the bind-mounted
repository tree at `/home/dev/.venvs/bootstrap-infrastructure`.

So the host checkout cannot shadow the interpreter with an incompatible local
`.venv`.

If you need a local host-side environment outside Docker, create it the same
way:

```bash
export UV_PROJECT_ENVIRONMENT="${HOME}/.venvs/bootstrap-infrastructure"
uv venv --seed "${UV_PROJECT_ENVIRONMENT}"
uv sync --all-groups
```

## Quality gates

The repository now treats the following commands as the baseline Python quality
surface:

- `make test-ruff`
- `make test-ty`
- `make test-quality`

Ruff is used for linting and formatting drift checks. Ty runs as a step of
the required `Python static checks` job, with a narrow set of explicit ignores in the Makefile.

## CI coverage

GitHub Actions now includes dedicated Python quality jobs in `pr-checks.yml` that runs:

- `make test-ruff`
- `make test-ty`
- `make test-maintainability`
- `make test-architecture`
- `make test-dependency-hygiene`
- `make test-coverage`

Each quality gate is its own step of a required job in `pr-checks.yml`; `make ci-pr`
runs the same non-mutation structural, quality, unit, and CLI
checks locally, and mutation runs only locally through `make ci`.
