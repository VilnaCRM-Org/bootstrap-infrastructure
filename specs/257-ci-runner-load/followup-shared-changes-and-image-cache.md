# #257 follow-up: one shared `Detect changes` job and a cached dev image

Follow-up to PR #822 (merged 2026-12-21 18:54Z). Pure CI scheduling and
caching; no required check is removed, renamed or softened.

## Inputs measured before the change

- `make start` in CI takes about 55 s per job on a fresh runner (base image
  and apt about 10 s, pinned tools about 5 s, `uv sync` about 10 s, layer
  export about 15 s; Unit job of run 50858483425). About 21 PR jobs per push
  run `make start`.
- `docker save | zstd -3` of the dev image is about 300 MB (1.45 GB
  uncompressed).
- 14 workflows each start their own `Detect changes` job.

## Decisions

F1. **Consolidate by trigger profile, keep job names.** Required contexts are
bare job names, so jobs can move between workflow files without changing
their check names. Reusable workflows are rejected because they rename checks
to `caller / job`.
- `.github/workflows/pr-checks.yml` ("PR Checks", `push` to main plus
  `pull_request` with default types) takes the per-push jobs from
  bats-tests, platform-ci (`static`), platform-library-chart,
  platform-versions, pulumi-policy, pulumi-structural, pulumi-unit,
  python-quality and security-scans.
- `.github/workflows/pr-heavy.yml` ("PR Heavy Suites", `push` to main plus
  `pull_request` with `ready_for_review`) takes Mutation, Integration, Local
  Battery and the Argo CD e2e matrix with the #822 draft semantics
  unchanged: required jobs keep the failing draft stub, the e2e matrix skips
  on drafts, and `Detect changes` is skipped on drafts.
- They stay separate because `ready_for_review` must not re-run the fast jobs
  (36 jobs) once per PR. Skipping them on that event instead would let a newer
  skipped run mask an older failure.

F2. **Workflows that stay separate.**
- `service-publish-selftest.yml`: its jobs hold `packages: write` and
  `id-token: write`. Keep that trust surface isolated.
- `well-architected-evidence.yml`: it has schedule and dispatch triggers, a
  dispatch guard and its own concurrency.
- `codeql.yml`: no `Detect changes` job.
- `k8s-edge-spike.yml`: workflow-level `paths`, informational.

F3. **Detect-changes jobs per push go from 14 to 4** (PR Checks, PR Heavy
Suites, Service Publish Self-test, Well-Architected). On drafts they go from
11 to 3, because the heavy one is skipped.

F4. **Dev image cache.** Use `actions/cache/restore` and `actions/cache/save`,
pinned to v6.1.0 `55cc8345863c7cc4c66a329aec7e433d2d1c52a9`, with a zstd
`docker save` tarball. It is loaded before the unchanged `make start`, so
`docker compose up -d` finds the image and skips the build.
- Local parity: `make start` and the Makefile are unchanged. Locally the image
  comes from the developer's Docker cache, exactly as before.
- Key: `dev-image-v2-<os>-<arch>-<target>-u<uid>-g<gid>-<base image digest>-<ISO week>-<hashFiles(Dockerfile, .dockerignore, pyproject.toml, uv.lock, docker-compose*.yml, .env.empty, scripts/prepare_docker_context.py)>`
  (v2 and UID/GID added by F8).
  - The base digest is read from the pinned `ARG BASE_IMAGE` line in the
    Dockerfile and also listed in the key on its own.
  - The ISO week forces a weekly rebuild, so unpinned apt packages pick up
    security updates.
  - Exact match only, with no `restore-keys`, so a stale image is never used.
- Writes happen only in one `dev_image` job in PR Checks, only on `push` to
  main, and only on a cache miss. Pull requests never write (F8 replaced the
  first same-repository-PR write rule).
- Consumers restore read-only, and on pull requests only when the PR cache
  scope holds no entry for the key (F8). On a miss they build as today.
- A loaded image must carry the expected tag. If the load fails, the step
  removes the partial image and `make start` builds as today, so the cache can
  only save time and never fails a job.
- Not used for `Lint and test library chart`: it builds the separate
  `charts` image, which needs the BuildKit cache that a real `make start`
  build warms.
- Not used for Local Battery: `make ci-pr` runs `make build`, which would
  rebuild a loaded image from scratch (a loaded image gives BuildKit no layer
  cache), so building in `make start` and reusing the warm cache is faster.
- Not used for Mutation (F8).
- Accepted limits:
  - After each ISO-week rollover, PR jobs build as before until the next main
    push primes the new key. Main pushes happen many times a day, so this
    window is short.
  - A PR that changes a key input (a dependency bump, a Dockerfile or Compose
    change) builds the image in every restoring job for its whole life,
    because pull requests never prime. That is the pre-#257 cost, not a
    regression.
- Not used for the Bats job: `COMPOSE_TARGET=test` with `run --build`
  rebuilds regardless.

F5. **Deploy workflows are untouched.** `contabo-pulumi.yml`,
`contabo-pr-commands.yml` and `contabo-drift.yml` do not use the new
workflows, jobs, action or cache, so they cannot get slower or depend on PR
jobs.

F6. **Scope classification is unchanged in kind.** In
`scripts/deployment_scopes.py` the old `pulumi-*.yml`, `python-quality.yml`
and `bats-tests.yml` paths were already "unclassified". `platform-*.yml` and
`security-scans.yml` were classified. The new `pr-*.yml` paths and the
composite action are also unclassified. That file is a reviewed governance
mapping and is not edited here; a follow-up should add explicit
validation-only entries for the CI workflow files.

F7. **Measured effect per non-draft push (PR #825 head a004670 against #822
head ec668fa).** Both heads had all change groups enabled. Edge Spike is left
out of the "before" figures because this PR does not trigger it.

| Metric | Before (ec668fa) | After (a004670) |
|---|---|---|
| Runner jobs per push | 48 | 39 (-9) |
| `Detect changes` jobs | 14 | 4 (+1 prime job) |
| `make start` setup per job | 59 s mean, 22 jobs | 13 s mean, plus a 15 s cache restore in 19 jobs |
| Setup runner-minutes per push (`make start` + restore + detect + prime) | 22.9 | 10.2 (-12.7, -55 %) |
| Cache result | none | 17 of 17 PR Checks restores hit; prime job hit in 6 s |
| Total runner-minutes per push | 74.5 | 72.3 |

The total moved less than the setup saving because the test steps got longer
on the newer base. a004670 sits on a main with about 700 more unit tests, and
runner variance adds to that. Local Battery, which has no cache step, went
from 430 s to 593 s in its test step, and Unit from 332 s to 559 s. The
setup rows isolate what this change controls. At equal test load, a004670
saved about 12.7 runner-minutes and 9 jobs per non-draft push.

These a004670 numbers used the first cache design, where the PR primed its own
PR-scoped entry. F8 removed that write path. Since then:
- The job saving is 10 per non-draft push and about 8 per draft push, because
  the prime job no longer runs on pull requests.
- The setup saving cannot be measured on this PR. Only a push to main writes a
  `dev-image-v2-*` entry, so every restore on this PR's heads misses and
  `make start` builds as before. The runner-minute saving is measured after
  merge, on the first PR that restores main's entry, and recorded in
  issue #257.

F8. **Security review F1/F2 fix (cache poisoning within one PR).** The security
review of 0fabcb1 found that GitHub lets a PR run read its own PR cache scope
before `main`'s. Code in an earlier commit of the same PR can save a tampered
image under the key that a later, clean head computes; the clean head then
runs required checks inside that image. Fixes:
- Pull requests never write: `dev_image` runs only on `push`, and the prime
  step saves only for a `push` to `refs/heads/main`.
- On `pull_request`, after the download and before any `docker load`, the
  load step queries
  `GET /repos/{repo}/actions/caches?key=<key>&ref=refs/pull/<n>/merge`
  (`actions: read` at workflow level in `pr-checks.yml` and `pr-heavy.yml`).
  It loads only when the count is zero; otherwise, or if the API fails, it
  loads nothing and `make start` builds as before. An entry the restore could
  have used is still listed then, so one call per cache hit is enough. The
  first version of this fix (b54a9bb) called the API before and after the
  restore in every job; the local code review found that up to about 36 calls
  per push spend the shared 1,000-per-hour `GITHUB_TOKEN` budget that the
  deploy workflows also use, so it was cut to one call per hit.
- Mutation no longer restores at all. It is the one required Docker check
  that Local Battery's fresh `make build` does not repeat.
- F2: the key now holds the runner UID and GID (image build arguments), and
  the prefix moved to `v2` so no `v1` entry is ever read.
- Security re-review of 77360bc (R2, R3, fixed): restore is used only for pull
  requests into `main`, because another base branch's scope can hold entries
  saved by PR-branch code (for example a `contabo-pulumi.yml` dispatch on that
  branch). The key adds `docker-compose*.yml` (override files), `.env.empty`
  (the Compose env file in CI) and `scripts/prepare_docker_context.py`.
- Residual, accepted (security re-review R1, Low): a PR author with push access
  could add a workflow that deletes its own PR-scope entry in the seconds
  between the download and the check. That needs `actions: write` from a same-repository PR (fork tokens
  are read-only), and Local Battery still rebuilds the image from scratch and
  runs every non-mutation suite, so a faked per-job result does not hide a
  failure from the required battery.
