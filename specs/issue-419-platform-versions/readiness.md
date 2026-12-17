# Readiness: S4.1 `platform/versions.yaml` and its CI (#419)

Self-assessment date: 2026-12-17. An independent reviewer still has to check it.
Artifacts: research.md, brief.md, prd.md, architecture.md, epics-stories.md.

## 1. Traceability

| Parent | Local requirements | Stories | Evidence |
| --- | --- | --- | --- |
| FR-26 one pin file, floating versions rejected | FR-419-01 to 05, 09, 10 | 1 | U-01 to U-15, U-23 to U-29, U-33, U-35; F fixtures |
| FR-26 ≥ 14 days at adoption | FR-419-06, 08 | 1 | U-16 to U-22, U-31, U-32; F-16, F-19 |
| FR-26 chart and image digests | FR-419-05, 07, 14 | 1, 2 | U-11 to U-15, U-30, U-34 |
| FR-26 render test/prod, diff on the PR | FR-419-13, 16, 17 | 2, 3 | U-40 to U-46, C-50, E-53 |
| FR-26 kubeconform and policy fixtures | FR-419-11, 15 | 1, 2 | U-43, F set, E-53 log |
| FR-26 / NFR-28 Renovate, one PR per add-on, 14 days | FR-419-18, 19 | 3 | U-49, C-51 |
| NFR-29 Make, Python, coverage, commit form | FR-419-20, NFR-419-03, 04 | 1 to 3 | B-52, `make test-unit`, `make test-coverage` |
| AC1 | see above | 2 to 4 | E-53 |
| AC2 | see above | 1, 4 | F set, E-37 |
| AC3 | NFR-419-03 | 1 to 4 | coverage report and fixture PR evidence |

## 2. Risks and mitigations

| # | Risk | Mitigation |
| --- | --- | --- |
| R1 | **Supply chain, tools.** A tampered helm or kubeconform binary. | sha256 per arch sits in a reviewed file. URL templates are hard-coded and https-only. A single tar member is read. A mismatch exits 3. No `curl \| bash` and no marketplace setup action. |
| R2 | **Supply chain, schemas.** kubeconform schemas drift. | The schema location is pinned to a 40-hex commit (PV030). Missing schemas fail. |
| R3 | **Supply chain, actions.** | Only SHAs already used in the repo are reused. `test_actions_are_pinned_to_full_commit_shas` in `tests/pulumi/test_delivery_contracts.py` checks every workflow, the new one included. It runs under `make test-pulumi`, which Story 3's acceptance requires. Related: gitleaks (`make test-secrets`) must pass despite the many 64-hex digests. If it flags them, escalate: `.gitleaks.toml` is outside the implement sandbox, so no allowlist entry may be added in this story. |
| R4 | **Workflow injection.** | No PR-controlled `${{ }}` inside `run`. PR number and SHA arrive through env and are regex-checked. The body is built with `jq --rawfile` and sent with `gh api --input`. No `pull_request_target` and no `workflow_run`. |
| R5 | **Write-token job runs PR code.** | The comment job has no checkout. It holds only `pull-requests: write`, runs only for same-repo PRs, and only reads the artifact as data. |
| R6 | **Comment spoofing or hijack.** | The upsert matches `user.login == github-actions[bot]` and a marker prefix, so user comments are never edited. The header carries the head SHA and the run URL. Reviewers trust the check run and summary over any comment. A human can still post a look-alike; docs say so. |
| R7 | **Markdown and mentions in the diff.** | The helper picks a fence longer than any backtick run, so mentions inside it do not notify. The comment job truncates the body to 60 000 characters itself and does not trust the artifact's size. The fence protection comes from PR code, so it holds only because comments are posted for same-repo PRs, whose authors already have write access. Fork content never reaches a comment. |
| R8 | **Secret leakage via renders.** | Secret `data` and `stringData` are redacted. Raw renders are never uploaded. The workflow has no secrets. |
| R9 | **Renovate regex drift.** A pin escapes Renovate, or the JS/Python regex dialects differ. | PV012 applies the real `renovate.json` regexes to `versions.yaml` in CI. The conversion rejects unsupported syntax. C-51 pins the manager config. |
| R10 | **Renovate leaves the digest and dates stale on a bump.** | PV009 fails until a maintainer sets them. Docs explain the step. |
| R11 | **Renovate option names differ from the hosted version.** `managerFilePatterns` versus `fileMatch`, and `depType` capture. | Story 3 validates once locally with a pinned `renovate-config-validator` (npx, not in CI) and records the version. If `depType` capture is unsupported, key each per-add-on rule on `matchPackageNames` (that add-on's chart and image depNames). PV013 keeps either form in parity. |
| R12 | **Age-rule bypass.** `released` is self-attested data. CI cannot verify it offline, so a wrong date passes PV007. | Only Renovate's `minimumReleaseAge` checks real release age against registry timestamps, and only on Renovate PRs. On manual bumps the reviewer checks `released` against the upstream release page, and docs/platform-versions.md says so. The 14-day floor is a code constant. The clock is injectable only through `main()` and has no CLI flag. A lowered floor is a visible code diff under CODEOWNERS. |
| R13 | **Fixture entry leaks into clusters.** | The real file ships `addons: {}`, and PV010 bans `fixture: true` there. |
| R14 | **Network flakiness** (get.helm.sh, GitHub). | Bounded timeouts. Exit 3 is distinct from policy failures. The kubeconform cache lives under the output dir. Rerunning is safe. |
| R15 | **Merge conflict with PR #779.** | One self-contained Makefile hunk after `test-crossguard` with its own `.PHONY` line. No other shared files. No `workflow_dispatch`. |
| R16 | **Docker bind mount of `~/.aws`** (compose default). | The target passes no AWS env and the workflow sets no AWS variables, so the helper never reads it. |

## 3. Open prerequisites

| Id | Prerequisite | Owner | Blocks |
| --- | --- | --- | --- |
| P1 | **Infrastructure Promotion Scope: RESOLVED (owner chose option A).** `governance-promotion.yml` runs main's copy of `scripts/deployment_scopes.py` on `pull_request_target` for `branches: [main]`. PR #779 (commit 32b51a8) adds a class "Kubernetes platform input; no AWS stack" to that file. The class covers the prefixes `platform/`, `charts/` and `spikes/`; top-level `scripts/k8s_*.py`, `scripts/platform_*.py` and `scripts/contabo_*.py`; `.github/workflows/k8s-*.yml`, `platform-*.yml` and `contabo-*.yml`; and `renovate.json` and `.github/renovate.json`. These paths select no stack but keep execution validation. `Makefile` stays a central execution file, so the scope report lists all stacks. That report is informational only: neither the ruleset nor classic branch protection requires it. Three duties remain for this PR. It must NOT edit `deployment_scopes.py`. It must keep the planned names (`platform/versions.yaml`, `scripts/platform_versions.py`, `.github/workflows/platform-versions.yml`, `.github/renovate.json`) so they match the new class. Its PR body must state that it relies on #779 merging first. | @Kravalg (done) | Merge of S4.1 waits for #779 to merge |
| P2 | **Renovate app.** Install the Renovate GitHub App (Mend-hosted) or a self-hosted runner on this repository, scoped to it. | @Kravalg (OPERATOR) | Live Renovate PRs only. CI acceptance does not depend on it. |
| P3 | **CODEOWNERS review.** The PR touches `/scripts/`, `/Makefile` and `/.github/workflows/`. | @Kravalg | Merge of the S4.1 PR to main only |
| P5 | **Existing-file edits: none needed (verified).** Compose bind-mounts the repo at `/workspace`, and there is no pytest config, so new `tests/unit/test_platform_*.py` files and `tests/fixtures/platform/` are picked up with no Dockerfile, `.dockerignore`, `pyproject.toml` or conftest edit. Coverage measures only `pulumi/` and `scripts/`. The only existing-file change is the one Makefile hunk. If implementation finds otherwise, stop and escalate; do not edit the file. | none | none |
| P4 | **Runner egress.** The runner must reach `get.helm.sh`, `github.com` release assets and `raw.githubusercontent.com`. | none (GitHub-hosted default) | Story 2 and 4 runs |

## 4. Owner questions (non-blocking; defaults chosen)

1. **Q1. Date semantics.** The default is `released` plus `adopted`, with `adopted - released >= 14` (ADR-419-3).
2. **Q2. Renovate commit prefix.** The default is `deps(platform):`. This follows the Dependabot precedent and deviates from the NFR-29 form `type(#issue)`, because Renovate cannot know the issue number.
3. **Q3. Required check.** Should "Platform Versions / validate" become a required status check after merge? It has no path filter, so making it required is safe.

## 5. Follow-ups (outside this scope)

- **F1.** Add `test-platform-versions` to `test-battery` and `ci-pr`. AGENTS rule 8 wants `make ci-pr` to mirror PR CI. This waits for #779 and an owner decision on the network dependency.
- **F2.** Link `docs/platform-versions.md` from `docs/README.md` in a later PR. This story must not edit `docs/README.md`, because it is outside the sandbox and #779 also edits it.
- **F3.** Tool bumps are manual. Add a helper `tools-bump` that fetches upstream checksum files, or a Renovate post-upgrade step on self-hosted Renovate.
- **F4.** Add `platform` to `YAML_LINT_PATHS`.
- **F5.** Add CODEOWNERS entries for `/platform/versions.yaml` and `/.github/renovate.json`.
- **F6.** S4.2: umbrella render with upstream dependencies, CRD schemas, install-time digest enforcement, per-add-on Renovate rules, and the licence table (R23).

## 6. Self-assessed checklist

| # | Check | Result |
| --- | --- | --- |
| 1 | Scope equals the owner's fixed scope. No real add-ons, no edits to existing files except one Makefile hunk. | PASS |
| 2 | Every new file path is named, with one owning story each. | PASS |
| 3 | The `versions.yaml` schema is specified with an example, and the empty-versus-fixture choice is justified. | PASS |
| 4 | CLI subcommands and exit codes (0/1/2/3) are defined. | PASS |
| 5 | Offline versus online digest verification is explicit, with no registry calls in CI. | PASS |
| 6 | Renovate: custom regex manager, one PR per add-on, 14 days plus strict, enabledManagers restricted, parity check. | PASS (R11 verification pending) |
| 7 | Workflow job graph, permissions, fork behaviour and the no-`pull_request_target` rule are defined. | PASS |
| 8 | helm and kubeconform come from pinned versions with sha256, installed by Python. | PASS (values pinned in Story 1) |
| 9 | Make target name and recipe are given. It is the only Makefile change. | PASS |
| 10 | Test plan per AC with boundary cases: 13/14/15 days, `latest`, `v1`, `1.x`, ranges, uppercase and short sha256, missing fields, duplicates, future date. | PASS |
| 11 | The coverage path is verified (tests/unit, then `.coverage.unit`, then `test-coverage`), with no `pyproject.toml` or `uv.lock` change. | PASS |
| 12 | No AWS, no bash helpers, `uv run` only, and the injectable clock is specified. | PASS |
| 13 | Risk list covers supply chain, injection, spoofing and regex drift. | PASS |
| 14 | 2 to 4 ordered stories with ownership, acceptance and a `type(#419)` commit each. | PASS (3 implementation plus 1 verification) |
| 15 | No conflict with PR #779 files, `tests/k3d/edge-spike/` or `spikes/contabo-provider/`. | PASS |
| 16 | The PR can merge to main with all required checks green. | PASS (conditional): P1 is resolved by #779, which must merge first, as the PR body states. P3 (CODEOWNERS review) is pending. |
| 17 | `make ci-pr` mirrors the new PR check (AGENTS rule 8). | DEVIATION, recorded as F1 |

**Verdict:**

- **Stories 1 to 3: PASS.** Ready for implementation now.
- **Story 4: PASS** when the fixture PR's base is the S4.1 branch. The
  promotion-scope workflow is limited to `branches: [main]`, so it does not run
  there. Only P3 remains open, and it gates the merge, not Story 4.
- **Merge of S4.1 to main:** waits for #779 to merge first (P1 resolved) and for
  the CODEOWNERS review (P3).
- **Not blocking:** P2 (Renovate app) and Q1 to Q3.
- **Never committed:** the generated state files `attempts.json`,
  `attempts.lock` and `initialization-evidence-*` in this directory.
