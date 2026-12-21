# #257 follow-up run summary (PR #825)

## Review gate log

| Loop | Head | fr-nfr-reviewer | Code review (high) | Action |
|---|---|---|---|---|
| 1 | db44c88 | FAIL, 3 new | 1 important, 2 nits | Next head: dropped the cache restore from Local Battery (`make ci-pr` rebuilds) and from the library chart job (builds the `charts` image, which needs the warm BuildKit cache); per-push draft-free test derived again from all `pull_request` workflows; stale docs re-pointed (`docs/testing.md`, `platform-tree.md`, `platform-versions.md`, `vilna-service-chart.md`, `README.md`); accepted prime-cancel and week-rollover limits documented in the spec. The reviewer's F-1 came from reading the tree mid-edit; the workflow and test now agree, and all suites pass. |

Residual risk (accepted, follow-up): `scripts/deployment_scopes.py` does not
classify the new `pr-*.yml` files or `.github/actions/dev-image/action.yml`,
just as it did not classify the old `pulumi-*.yml`, `python-quality.yml` and
`bats-tests.yml`. `governance-promotion.yml`, which runs that classifier,
ended in `startup_failure` on every run in the measured week. That governance
mapping is reviewed separately and is not edited here.

## Local validation (final tree)

- `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/bootstrap-infrastructure uv run pytest -q -p no:cacheprovider --no-cov tests/unit`: 10,514 passed, 3 skipped.
- Same for `tests/pulumi`: 271 passed.
- `actionlint .github/workflows/*.yml`, `yamllint -s .github/workflows .github/actions`, `ruff check` and `ruff format --check`: clean.

## First CI run (db44c88)

- 4 `Detect changes` jobs (PR Checks, PR Heavy Suites, Service Publish
  Self-test, Well-Architected).
- `Prime dev image cache` missed and saved the PR-scoped cache in 58 s.
