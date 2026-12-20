# run-summary: issue-445-vilna-service-workload (S7.2)

Updated: 2026-12-20 (Asia/Tbilisi). Branch feat/445-vilna-service-workload on origin/main 99fb010 (#783 S7.1 merged).

## Identity and scope
- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/445 (OPEN), epic #319. Authorization basis: coordinating session brief (implement S7.2, no live infrastructure).
- Target: target-1 (pulumi, root "."), environment: <no-environment> (local static checks only; no cloud, no cluster).
- Profile: .claude/devops-sdlc.json (local, git-excluded), validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0; plugin.json 44602cf5..., devops.py 0ea3a8d6...
- TRUSTED_PYTHON=/usr/bin/python3. Ledger package: side-session notes ledger-445/ledger_reference (hashes equal to the plugin copy). Counter authority: specs/issue-445-vilna-service-workload/attempts.json (git-excluded).

## Issue adoption
#445 title, story, AC1-AC3, verification and traces are identical to epics.md S7.2. PASSED.

## Plan (do-sdlc-plan 1/5)
- Planner: infra-complex (Opus). Prototype experiments E1-E13 with pinned helm 3.22.1, helm-unittest 1.3.0, kubeconform 0.8.0 (research.md).
- Independent readiness gate: claude-router:gate (Opus). Round 1 REVISE (P2 Qlty yamllint on vendored CRD, P3 slow unit tests, P4 CRD kind path check, P4 empty probe path). Fixed in the bundle (CRD under tests/charts/vendor/, which Qlty already excludes; .qlty/qlty.toml unchanged). Round 2 READY with one P4 note (synthetic CRD fixture not autouse), applied in Story C. PASSED at 29e4b0a.

## Implement (do-sdlc-implement 1/5)
- backend: claude (Claude Code); driver mapping `bmalph run --driver claude-code` not executed; parent handoff to devops-sdlc:infrastructure-implementer (Sonnet): A+B and C in parallel, then D.
- Commits: d4de574 (A values contract and fixtures), ec1b852 (B templates and suites), 675aeb9 (C vendored CRD and LC007 CRD schema step), bf1b70c (D docs).
- Local Docker cannot create networks ("all predefined address pools have been fully subnetted"; 32 networks owned by other sessions, left untouched), so make targets could not run locally. Inner commands run instead:
  - `uv run python scripts/platform_library_chart.py ci --repo-root . --output-dir .artifacts/platform-library-chart`: exit 0 at 675aeb9, all LC001-LC009 zero findings; helm-unittest 9 suites, 128 tests passed.
  - tests/unit full with .coveragerc: 7459 passed, 3 skipped, 100% line and branch. ruff, xenon, lint-imports, ty, deptry, uv lock --check, yamllint, actionlint, hadolint, gitleaks: exit 0.
- CI on the PR head is the runtime gate for the make targets.
- PASSED.

## Review (do-sdlc-review 1/5)
- Round 1 at 1b6f32e: devops-sdlc:fr-nfr-reviewer (Opus) FAIL (P2 consumer `null` removed defaults; P3 ConfigMap keys unquoted; P3 evidence not at head; P4 admission-fixture check). devops-sdlc:security-reviewer (Opus) FAIL (F1 medium unquoted `whenUnsatisfiable`/ConfigMap keys with alias or `--skip-schema-validation` bypass; F2 identity-binding SA annotations; F3 removable memory limit; F4 CRD TypeError; F5 CRD provenance; two info notes documented). Qlty: `_strict` complexity, `\d`, file complexity.
- Fixes in 92f26e3 (all of the above; CRD parsing moved to scripts/platform_library_chart_crd.py; admission-fixture check recorded as deferred in epics-stories.md).
- 9d23a19: merged origin/main (#780) so the new Edge Spike check finds its files.
- Round 2: claude-router:audit (Opus) REFUTED at 92f26e3 (P3 alias guard failed open with a stray top-level key; P4 no guard test; P4 docs required column; P4 HPA switch-over not documented; P4 NaN in CRD JSON). Fixed in c360ab6 (alias guard, aliased test consumer and LC010, docs, `allow_nan=False`).
- Round 3: same auditor CONFIRMED at c360ab6; no consumer-only bypass (disabled dependency, `name:` rename, undeclared copy all fail or validate). Its two P4 notes applied in 552d5d8: the guard checks `.Subcharts` for `vilna-service`, so an alias or renamed library copy fails and other aliased dependencies still render (verified by hand with the auditor's charts).
- PASSED at 552d5d8.

## QA (do-sdlc-qa 1/5)
devops-sdlc:qa-infrastructure-tester (Opus) at 552d5d86d35deec687315dbee53070e3aff3d477. Evidence: session scratchpad `qa/` (local; hashes below). Local Docker networking is broken, so inner commands ran instead of `make`.

| check | command | exit | evidence sha256 | verdict |
| --- | --- | --- | --- | --- |
| library chart | `uv run python scripts/platform_library_chart.py ci --repo-root . --output-dir <qa>/lc` | 0 | report.json 0e76aa66876265320c370743ffc2c494864c6b9d033d206436e146b0c946aa1a (LC001-LC010 0 findings) | PASSED |
| helm-unittest | `helm unittest .` on the staged consumer | 0 | 02-unittest.log cd46ea9a... (9 suites, 139 tests) | PASSED |
| kubeconform | pinned `-strict` k8s 1.34.0 + Rollout CRD schema on 9 renders | 0 | 07-kubeconform.log 83fbd190... (39 valid, 0 invalid) | PASSED |
| unit (library) | `uv run pytest tests/unit/test_platform_library_chart.py --cov-branch --cov-fail-under=100` | 0 | 08-pytest.log 68b58158... (103 passed, 100%) | PASSED |
| unit (full) | `uv run pytest tests/unit --cov=./pulumi --cov=./scripts --cov-branch` at c360ab6 (552d5d8 changes only a Helm template) | 0 | 7827 passed, 3 skipped, TOTAL 100% line and branch | PASSED |
| ruff, xenon, deptry | as in the Makefile quality target | 0 | 09-11 logs | PASSED |
| protected files | `git diff --stat origin/main -- platform/versions.yaml scripts/platform_versions.py Makefile docker-compose.yml .github/workflows .qlty/qlty.toml` | 0 | empty | PASSED |

Black-box: AC1 PASS (minimal: 4 kinds, replicas 2, PDB maxUnavailable 1, hostname spread DoNotSchedule, grace 45 > 10 + 20, canary maxUnavailable 0; test-replicas: 1). AC2 PASS (host, URL, exec, tcpSocket, unknown port, `//`, `..`, empty path each fail naming the cause). AC3 PASS (overrides: probe paths, exec preStop, Service ports 80 and 9000 plus metrics 9464, kubeconform-valid). Edges PASS (HPA on: 5 kinds, no spec.replicas; config: ConfigMap, envFrom, checksum; null defaults named; aliased consumer rejected).
PR CI on the head is the remaining runtime gate; results are recorded under the final review gate.

## Final review gate (owner protocol)

### Iteration 1 at 0d6360d (code equal to 552d5d8; CI pending)
- devops-sdlc:fr-nfr-reviewer (Opus): PASS, 3 P4. Prior findings from 1b6f32e all closed. F1 admission-fixture deferral named S6.x instead of S7.11; F2 architecture §2 lacked the shipped `resources.limits`/`limits.memory` and identity-annotation rules; F3 overrides fixture set every probe default, so the "defaults kept" test proved nothing.
- code-review skill (high): 0 important, 5 nits: `helm.sh/chart` on pod labels restarts every service on a chart bump; VS02/VS03 rejected TCP+UDP on one port; VS09 rejected maxReplicas == replicas; CRD conversion walked `default`/`example`/`enum`/`const` data; `commonLabels` accepted `rollouts-pod-template-hash`.
- All 8 fixed in 4113c9e: `vilna-service.podLabels` (no `helm.sh/chart`), ports keyed by port/protocol, VS09 `>=`, `_DATA_KEYS` skip, controller label keys rejected, S7.11 owner, architecture/prd/epics updated, overrides probes trimmed to paths with default timings asserted. Local: helper ci exit 0 (LC001-LC010 0 findings), helm-unittest 9 suites 149 passed, library unit tests 104 passed 100% line and branch, ruff and xenon exit 0.

### Iteration 2 at 85cfaf1 (code at 4113c9e)
- code-review skill (high): PASS, zero findings.
- devops-sdlc:fr-nfr-reviewer (Opus): PASS, all 8 iteration-1 items closed; 3 new P4: N1 prd.md FR3 and readiness risk 8 still said pod labels equal `labels`; N2 new tests cited T11/T16/T17 without matching PRD text; N3 VS02/VS03 messages omitted the protocol. Runtime rows pending CI.
- ddd56f2 merged origin/main (#749; branch was BEHIND). 61db3c1 fixed N1-N3 (FR3 = podLabels, T11/T16 extended, new T26 for controller-owned label keys, messages `port N/PROTO`).

### Runtime evidence at 61db3c1 (local; Docker networking broken, inner commands of the make targets)
| check | command | exit | evidence sha256 |
| --- | --- | --- | --- |
| library chart | `uv run python scripts/platform_library_chart.py ci --repo-root . --output-dir <ev>/lc` | 0 | report.json 0e76aa66876265320c370743ffc2c494864c6b9d033d206436e146b0c946aa1a (LC001-LC010 0 findings) |
| helm-unittest | pinned helm-unittest 1.3.0 on the staged consumer | 0 | unittest.log f0c30506602e3c5aed85158589ee980cd84463dbd3760bd918e3324b41239664 (9 suites, 149 tests) |
| unit (full) | `uv run pytest -q tests/unit --cov=./pulumi --cov=./scripts --cov-branch --cov-config=.coveragerc` | 0 | unit.log eec93e30e08b3a2ef2d793cb14b4d83d3eea8130296884513dd0517bd5991fff (8260 passed, 3 skipped, TOTAL 100% line and branch) |
| quality | ruff check, ruff format --check, xenon B/B/A, deptry, lint-imports (11 kept) | 0 | quality.log 48f2eb40... (its trailing ty call lacked the Makefile search paths; re-run below) |
| ty | `test-ty` recipe flags | 0 | ty.log a53785bc890127fd5638467ea0e5b0f4b940f2b3c497c6d1884197e3d2bae34d (1 pre-existing warning outside this change) |
| secrets | `gitleaks git . --log-opts=origin/main..HEAD --redact` | 0 | gitleaks.log 36100b7edfb87449db48a526391b12ae684e294c90dd75f452b828e39cccb66e |

### Iteration 3 at 6ce707b (code at 61db3c1)
- code-review skill (high): PASS, zero findings (the only chart change since iteration 2 is the VS02/VS03 message text).
- devops-sdlc:fr-nfr-reviewer (Opus): PASS, 0 P1-P3; N1-N3 closed; local runtime evidence at 61db3c1 accepted (FR12, FR15, NFR4, NFR8 local PASS; PR CI pending). 3 P4 documentation and test-ID items: FR3 wording omitted `managed-by`/`part-of`; T26 cited T17 for S7.1's case, and F2/F3/null-default cases had no PRD row; T26 listed before T25 and the suite table missed T26.
- P4 items closed in the next commit: FR3 wording, T26 cites S7.1 T17, new T27 (security F2, F3 and null defaults) with tagged schema_test cases and a traceability row, table order and suite table fixed. Only spec text and test titles changed (no template, schema, fixture or Python change); `platform_library_chart.py ci` re-run exit 0, LC001-LC010 0 findings.
- Gate result: PASS at iteration 3/5.
