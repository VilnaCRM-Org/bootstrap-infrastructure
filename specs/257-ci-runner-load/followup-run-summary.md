# #257 follow-up run summary (PR #825)

## Review gate log

| Loop | Head | fr-nfr-reviewer | Code review (high) | Action |
|---|---|---|---|---|
| 1 | db44c88 | FAIL, 3 new | 1 important, 2 nits | Next head: dropped the cache restore from Local Battery (`make ci-pr` rebuilds) and from the library chart job (builds the `charts` image, which needs the warm BuildKit cache); per-push draft-free test derived again from all `pull_request` workflows; stale docs re-pointed (`docs/testing.md`, `platform-tree.md`, `platform-versions.md`, `vilna-service-chart.md`, `README.md`); accepted prime-cancel and week-rollover limits documented in the spec. The reviewer's F-1 came from reading the tree mid-edit; the workflow and test now agree, and all suites pass. |
| 2 | a004670 | PASS, 1 new (low: the spec's expected numbers predate the exclusions) | PASS, no findings | Fixed in the next head: the spec now states the measured numbers and the library-chart exclusion |
| 3 | 0fabcb1 | PASS, 1 new (low: draft job saving said 8; 7 at that head) | Not re-run: specs-only delta over a004670 | Security review FAIL, F1 Medium: an earlier commit of a PR could save a tampered image in the PR cache scope that a later clean head loads. F2 Low: UID/GID missing from the key. Fixed in b54a9bb: PRs never write, restore checks the PR scope through the cache API, Mutation never restores, key v2 with UID/GID. |
| 4 | b54a9bb, then 77360bc | FAIL, 4 new (low/medium spec and evidence wording: job saving 10 not 9; setup saving not measurable before merge; key-input limit not short; this log incomplete) | 1 important (API calls before and after the restore in every job spent the shared 1,000-per-hour `GITHUB_TOKEN` budget the deploy workflows use), 1 nit (F7 stale, kept as labelled history) | 77360bc: one cache-API call per hit, after the download and before `docker load`. Security re-review of 77360bc: no Medium or higher defect; R2 (non-main base scope) and R3 (key inputs) fixed in the next head; R1 (same-repo deletion race) accepted as Low; its blocked evidence B1-B4 run by the author (SHA, contabo diff empty, privileged-trigger workflows check out `github.sha`, live required contexts equal the tested 23). Spec and this log fixed in the next head. |

Residual risk (accepted, follow-up): `scripts/deployment_scopes.py` does not
classify the new `pr-*.yml` files or `.github/actions/dev-image/action.yml`,
just as it did not classify the old `pulumi-*.yml`, `python-quality.yml` and
`bats-tests.yml`. `governance-promotion.yml`, which runs that classifier,
ended in `startup_failure` on every run in the measured week. That governance
mapping is reviewed separately and is not edited here.

## Local validation (77360bc tree plus the R2/R3 and wording changes)

- `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/bootstrap-infrastructure uv run pytest -q -p no:cacheprovider --no-cov tests/unit`: 10,516 passed, 3 skipped.
- Same for `tests/pulumi`: 271 passed.
- `actionlint .github/workflows/*.yml`, `yamllint -s .github/workflows .github/actions`, `ruff check` and `ruff format --check`: clean.

## First CI run (db44c88)

- 4 `Detect changes` jobs (PR Checks, PR Heavy Suites, Service Publish
  Self-test, Well-Architected).
- `Prime dev image cache` missed and saved the PR-scoped cache in 58 s.

## Second CI run (a004670)

- 42 checks passed, 1 skipped (Edge Spike, outside its paths).
- Dev image cache: `Cache restored from key: dev-image-v1-Linux-X64-dev-cd6733...-2026-W52-00e9dd...`
  in 17 of 17 PR Checks restores, plus Mutation and Integration. The log line
  `Loaded cached dev image bootstrap-infrastructure-pulumi:latest` appears 17
  times.
- Before/after numbers are in the spec, F7.
