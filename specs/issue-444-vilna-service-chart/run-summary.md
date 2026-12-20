# run-summary: issue-444-vilna-service-chart (S7.1)

Updated: 2026-12-18. Source: branch claude/s7-1-vilna-service-chart-036dba rebased onto origin/main 84a326c (PR #781 merged 2026-12-17T20:35Z); the PR targets main.

## Identity and scope
- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/444 (OPEN), epic #319.
- Destination binding: origin git@github.com:VilnaCRM-Org/bootstrap-infrastructure.git = profile project.repo = authorized task repository. Authorization basis: the coordinating session's task brief (adopt #444, no live infrastructure).
- Target: target-1 (pulumi, root "."), environment: <no-environment> (local static checks only; no cloud, no cluster).
- Profile: .claude/devops-sdlc.json (local, git-excluded), validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0; plugin.json 44602cf5..., devops.py 0ea3a8d6... (same hashes as the S4.1 verified record).
- TRUSTED_PYTHON=/usr/bin/python3 (3.14.4).
- Ledger package: side-session notes ledger-444/ledger_reference (byte hashes equal to the plugin copy), two-process flock probe ledger-444/probe.txt sha256 b6d5ef93...

## Issue adoption (do-sdlc-issue)
Clause-by-clause match between #444 and epics.md S7.1:
- Story statement (skeleton, values.schema.json, thin `include "vilna-service.all"`, helm-unittest harness): identical.
- AC1 minimal values renders with `helm template` and passes the schema: identical.
- AC2 missing required key rejected with the key name: identical.
- Verification helm-unittest and `helm lint`; Depends on S4.1; Traces FR-41, NFR-28: identical.
Outcome: PASSED (re-fetched 2026-12-18, title/body/state verified).

## Plan (do-sdlc-plan)
- Directory specs/issue-444-vilna-service-chart/. bmalph 2.x initialized at the worktree root (git-ignored _bmad/, .ralph/, bmalph/), _bmad/config.yaml output_folder and planning_artifacts set to specs.
- Artifact sha256: research.md 7908e6c1..., brief.md d0793ff9..., prd.md a265deda..., architecture.md 3f6dafda..., epics-stories.md a71eb6e8..., readiness.md a598c9cc...
- Independent readiness review: claude-router:gate (Opus), round 1, READY; findings 1-2 (P2) and 3-10 (P3) folded in. Outcome PASSED.

## Implement (do-sdlc-implement)
record: actual, checkpoint stage-complete, source_SHA f5a11b8, commits e65a00b (Story A), c5fee82 (Story B), e3f7d45 (Stories C, D), f5a11b8 (deptry fix).
reservation_reference: specs/issue-444-vilna-service-chart/attempts.json, [issue-444-vilna-service-chart,do-sdlc-implement,caller,target-1,<no-environment>], owner claude-session-s7-1-vilna-service-chart, token a5f3b160...
budget: do-sdlc-implement, 1/5 used, 4 remaining, PASSED.
backend_transition: none -> claude (Claude Code), fallback_reason none.
driver_mapping: `bmalph run --driver claude-code` unexecuted; parent handoff instead: devops-sdlc:infrastructure-implementer (Sonnet) per story (A and B in parallel, then C+D), each verified by the caller.
provenance: plugin devops-sdlc 0.1.0; requested_model sonnet for implementers, opus for caller.
tests (in the dev container unless noted):
- make test-library-chart: exit 0; report .artifacts/platform-library-chart/report.json LC001-LC009 0 findings.
- make test-unit: 6768 passed, 1 failed, 100% line/branch coverage TOTAL; the failure tests/unit/test_deployment_worker_runtime.py::test_isolated_process_ignores_hostile_cwd_and_pythonpath was a 60 s subprocess TimeoutExpired under machine load, unrelated module; re-run alone: 1 passed (21 s).
- make test-platform-versions: exit 0. make test-repo-hygiene: exit 0. make test-dispatch-guards: exit 0.
- make test-quality: first run exit 2 (deptry DEP001 platform_versions); fixed in f5a11b8; re-run exit 0.
- Planning artifacts edited after readiness: adopted date 2026-12-18 -> 2026-12-17 (UTC clock; PV006), no requirement change.
escalation: none.

## Review (do-sdlc-review)
- Round 1 at 2ef77a5: devops-sdlc:fr-nfr-reviewer (Opus) static PASS / overall BLOCKED on evidence (FRN-1..7); devops-sdlc:security-reviewer (Opus) PASS with SEC-1..8 (low/info). state-migration-reviewer not applicable: no backend, state, import or stack change.
- Fixes: 250dd9c (deptry contract test), ddd8b02 (SEC-1..4, SEC-6, SEC-7, FRN-1, FRN-3 deferred to S7.2, FRN-4..6, qlty duplication). SEC-5 (urlopen redirect to non-https) deferred: pre-existing S4.1 code, sha256 still enforced. SEC-8 recorded as notes for later stories in docs/vilna-service-chart.md.
- Round 2 at ddd8b02: claude-router:audit (Opus) REFUTED with RR-1 (P3), RR-2 (P4), RR-3 (P4). Fixed in f366858.
- Round 3 at f366858: same auditor CONFIRMED, zero unresolved findings (414 targeted tests, 100% branch coverage of both helpers, end-to-end run rc=0 on a git archive copy).
- Outcome PASSED at f366858.

## QA (do-sdlc-qa)
devops-sdlc:qa-infrastructure-tester at ddd8b02c6f01b36c5a4d79905c40f9cd2d03d48b; evidence directory /tmp/claude-1000/s/014428635874/scratchpad/qa (local scratch, sha256 below).

| check | command | exit | evidence sha256 | verdict |
| --- | --- | --- | --- | --- |
| start | make start | 0 | c039487b... | PASSED |
| library chart | make test-library-chart | 0 | cad84b14... (report.json 688daa69...) | PASSED |
| unit | make test-unit | 0 | 39773ad1... (6796 passed, TOTAL 100%) | PASSED |
| quality | make test-quality | 0 | ef980ddb... | PASSED |
| platform versions | make test-platform-versions | 0 | 0d566fef... | PASSED |
| repo hygiene | make test-repo-hygiene | 0 | 876ece8b... | PASSED |
| dispatch guards | make test-dispatch-guards | 0 | 6729855a... | PASSED |

Black-box: AC1 PASS (minimal.yaml renders exactly one ServiceAccount, stderr empty); AC2 PASS (all 7 invalid fixtures exit 1 naming the key, e.g. `- at '/image': missing property 'digest'`; an ad-hoc fixture also names `digest`); helm unittest 14/14; helm lint --strict on the library PASS.
f366858 changes after QA are limited to error handling, the plugin command match and the output-dir guard; re-verified by 414 targeted unit tests and the auditor's end-to-end run (rc=0). CI on the PR head is the final runtime gate.

## Final review gate (owner protocol)

### Iteration 1 at 11bbd3e (CI 30 pass, 1 skipping)
- devops-sdlc:fr-nfr-reviewer (Opus): BLOCKED. FRN-3 deferral to S7.2 ACCEPTED. FRN-8 (P4, T8 test title claimed the deferred subset) and FRN-9 (P2, QA evidence at ddd8b02 stale for the head, truncated hashes).
- code-review skill (high): 3 nits: commonLabels/annotation keys and label values not validated; closed_env dropped proxy/CA variables for kubeconform; T8 title (same as FRN-8).
- Fixed in d02cc09: label key/value schema validation with new invalid fixture and 4 helm-unittest cases; proxy/CA passthrough for kubeconform with tests; T8 renamed; S7.2 obligation added to epics-stories.md. FRN-9 closed by the QA re-run below.

### Iteration 2 at bf1fdd8 (CI 30 pass, CodeRabbit pending)
- code-review skill (high): PASS, zero findings.
- devops-sdlc:fr-nfr-reviewer (Opus): FAIL. FRN-3 deferral ACCEPTED; FRN-8 and FRN-9 CLOSED. New: FRN-10 (P4, label/annotation rules not in FR4 or any T case) and FRN-11 (P4, key prefix over 253 characters accepted).
- Fixed in the next commit: FR4 text and new T17 in prd.md, traceability row in epics-stories.md, tests retagged to T17; propertyNames now also require a prefix of at most 253 and a name of at most 63 characters, with a rejecting (254) and an accepting (253) helm-unittest case (helm-unittest run locally with pinned helm 3.22.1 / helm-unittest 1.3.0; superseded by iteration 3); docs list the lower-case proxy variables.

### Iteration 3 at 87d78dd (CI all pass, CodeRabbit skipping; make test-library-chart exit 0, report.json LC001-LC009 all 0, sha256 688daa69fed8d0e916e340eba46bc83cb3e2e52037e9b6f3b8116faacaa5b0f1, log ecf8a6b2bf47cdcb7b330f5b6e6bbf0c66481fedaea5b6a915e3aba0a6cede23)
- code-review skill (high): 1 finding (important): label key prefix segments were unbounded, so a single 253-character DNS label was accepted. Fixed in 2540a41: segments bounded to 63 characters (RFC 1123; stricter than the API server's IsDNS1123Subdomain, stated as the FR4 contract), accepting case uses a dotted 253-character prefix, new case rejects a 64-character segment.
- devops-sdlc:fr-nfr-reviewer (Opus), told of 2540a41: FAIL. FRN-3 deferral ACCEPTED; FRN-10 and FRN-11 CLOSED. New FRN-12 (P4): docs schema table lacked the segment rule. Fixed in the next commit. Runtime evidence at 2540a41 pending.

### Iteration 4 at 3e180defa4f1e3afe20d3efbbe628e30c4faa747 (CI all pass, bound to headRefOid; CodeRabbit skipping)
- code-review skill (high): PASS, zero findings.
- devops-sdlc:fr-nfr-reviewer (Opus): PASS. FRN-12 CLOSED, FRN-3 deferral ACCEPTED, no evidence gaps, no new findings.
- Independent QA at the same SHA (/tmp/claude-1000/s/014428635874/scratchpad/qa-3e180de): make start, test-library-chart (a4073a445140f14c12dd4b116b875536298ee8556ca2604cac1f1184ed63e6c0; report.json 688daa69fed8d0e916e340eba46bc83cb3e2e52037e9b6f3b8116faacaa5b0f1, LC001-LC009 all 0), test-unit (7eeab8aa977e1f2c8143e4eefd1ec79dbe814744082b00cda2320541ae31f886; 6804 passed, TOTAL 100%), test-quality (7d51b093de8a40322876a8697342d31b88b4bc14dd90d08d08c740fda3adfd25), test-platform-versions, test-repo-hygiene, test-dispatch-guards all exit 0; AC1 one ServiceAccount; AC2 8/8 fixtures exit 1 naming the key; helm unittest 21/21 (4226688e13addf42f13de70d644da75add082b93d8da1b77407a1c096ce84cbe); label key boundaries 253 dotted accepted, 254 and 64-character segment rejected; ci.txt 095f033d67030a0e941e4abafecfd3c8d662eb5f3a4e80383b3c863f559ca1a1.
- Gate result: both reviews PASS at 3e180de; loop stopped after iteration 4 of 5. The commit that records this is docs-only (run-summary.md).

### CodeRabbit review at 8bb2b93 (changes requested), fixed in the next commit
- helm.sh/chart label truncated to 63 characters with every trailing `-`, `.` or `_` removed (regexReplaceAll, after a CodeRabbit re-check found `-.` could survive trimSuffix), with two helm-unittest cases.
- A null `serviceAccount` falls back to the default (create true) instead of a nil-pointer render error.
- ServiceAccount name/namespace and selector label values are quoted, so a name like `true` stays a string.
- `run_ci` maps an output-directory creation failure to a tool error (exit 3) instead of a traceback.
- Tool, usage and OS errors now carry the active check and its source path (for example `LC003 charts/vilna-service: helm timed out ...`), per S71-NFR7.
- FR3 text distinguishes structured objects, constrained maps and the free-form `global`.
- Architecture notes: stale `work/` and `render/` are removed before tool install, so a failed install cannot leave old outputs next to a new report; the helm-unittest binary is written before its `plugin.yaml`, so the new manifest only appears after the new binary.

### Final gate iteration 5 (after the CodeRabbit fixes)
- Head c274389: CI 31 pass. QA re-run PASS: make start, test-library-chart (LC001-LC009 all 0), AC1, AC2 (8/8 name the key), helm unittest 25/25, helm lint --strict, test-unit 6806 passed with 100% coverage, test-quality, test-platform-versions, test-repo-hygiene, test-dispatch-guards. Evidence: /tmp/claude-1000/s/014428635874/scratchpad/qa-c274389/.
- Code review (high): 1 nit. The LC007 tool-error label named the default output directory even with a custom `--output-dir`. Fixed in the next commit: the label is now `<output-dir>/render`, covered by a unit test.

- FR/NFR reviewer at d14a59f: FAIL. FRN-13 (P2, no runtime evidence at d14a59f), FRN-14 (P4, FR6/FR7 and architecture.md silent on label truncation, null serviceAccount and quoting; four helm-unittest cases untagged), FRN-15 (P4, `error:` line format undocumented; LC007 error named a placeholder). FRN-3 deferral still accepted.
- Fixed in the next commit: FR6/FR7, architecture.md and the docs now state the truncation, null-serviceAccount and quoting rules; new T18 tags the four cases and is in the traceability table; LC007 errors name the real `<output-dir>/render` path (unit test asserts it); the docs and architecture document the `error: LC0nn <path>: <message>` line. FRN-13 is closed by the CI run bound to the new head (QA was last re-run at c274389; the later commits change docs, test titles and one error label).
- Gate budget: iteration 5 was the last of the 5 allowed. Decision (owner directive, recommended option): apply the fixes, then run one verification-only re-check of FRN-13 to FRN-15 on the new head instead of a sixth iteration, and record the result below.

- Verification re-check at 6bb9e99 (not a new iteration, budget stays 5/5): FR/NFR PASS. FRN-13 closed (CI at headRefOid 6bb9e99: 30 pass, CodeRabbit skipping), FRN-14 closed, FRN-15 closed, FRN-3 deferral still accepted. Two P4 record-keeping notes (NF-1 wording of this summary, NF-2 Story B test list in epics-stories.md) fixed in the next docs commit. Code review at d14a59f had 1 nit, fixed and covered by a unit test.

### CodeRabbit full review at a9e6dcb (changes requested), fixed in the next commit
- Requested on 2026-12-20 at the coordinator's request; the first try hit the hourly fair-usage limit, the retry after the window produced the review.
- Inline (docs): the service-chart guide now says where the chart lives so the `file://` path resolves, and runs `helm dependency build` before `helm template`.
- Inline (`_check_plugin_command`): a list or mapping `command` in plugin.yaml is now rejected as a tool error (exit 3) instead of raising TypeError; two new cases in the plugin-manifest test.
- Architecture (credentials): `make test-library-chart` now runs in a new `charts` Compose service with only the checkout mounted: no `~/.aws` mount, no `.env` file, no cloud variables. A Compose profile keeps it out of `make start`. Contract tests pin both the service and the Make target. Verified: `/home/dev/.aws` is absent in that container.
- Architecture (concurrency): the helper takes an exclusive non-blocking lock on `<output-dir>/.lock`, so a second run on the same directory exits 3. LC007 now checks exactly the renders LC006 wrote in this run and reports any that are missing instead of passing silently. Unit tests cover both.

### CodeRabbit full review at d7e1b85 (changes requested), fixed in the next commit
- Try 3 of the review requests; the earlier inline docs thread was confirmed by CodeRabbit at d7e1b85.
- Architecture (minor, checkout secrets): the `charts` service no longer mounts the whole checkout. It mounts `pyproject.toml`, `uv.lock`, `scripts/`, `platform/`, `charts/` and `tests/charts/` read-only plus the output directory; the Make target creates that directory first. Verified in the container: `/workspace/.env`, `/home/dev/.aws`, `/workspace/.git` and `/workspace/pulumi` are absent; `make test-library-chart` exit 0 with LC001-LC009 all 0.
- Inline (architecture.md recipe): now uses `$(CHARTS_COMPOSE_SERVICE)` and states the mount set.
- Additional (docs exit code): only files the helper reads itself are a tool error (exit 3); a non-UTF-8 `Chart.yaml` is parsed by Helm and is a lint finding (exit 1). Checked with the pinned helm: `cannot load Chart.yaml ... incomplete UTF-8 octet sequence`, exit 1.
- Trivial (plugin rollback): docs/platform-versions.md now says to remove `<dest>/helm-plugins/unittest` or stop pointing `HELM_PLUGINS` at it, and how to verify with `helm plugin list`.
- Trivial (Platform Versions render depends on the plugin pin): not changed. Decision: `platform/versions.yaml` is one pin contract and the policy fails closed on any invalid entry; keeping render evidence when a pin is broken is not a goal of S4.1 or S7.1.

### Merge of main (#784 service-publish pins) at 5f7bec1
- Conflicts in `scripts/platform_versions.py`, `platform/versions.yaml` and `docs/platform-versions.md` resolved by keeping both sides: `TOOL_NAMES = (helm, kubeconform, helm-unittest)` stays required and installable, `CI_TOOL_NAMES = (helm, kubeconform)`, `PUBLISH_TOOL_NAMES = (syft, buildx)` stays optional. The two #784 tool fixtures (`pass/build-images-and-publish-tools.yaml`, `fail/PV007-syft-young.yaml`) gained the required helm-unittest pin; the `TOOL_NAMES` assertion includes helm-unittest.
- Local evidence at the merged tree (identical to 5f7bec1): 887 affected tests passed; both helpers 100% branch coverage; `make test-platform-versions` exit 0 (log sha256 d3cf33d70020400f...); `make test-library-chart` exit 0, LC001-LC009 all 0 (log 8513479d9b047f2a...); `make test-quality` exit 0 (c14f06c0e013bc23...); `make test-repo-hygiene` exit 0 (c9732f55a503f5ee...). The 71e8c9f container check (log 319fed75316deedc...) is superseded by these runs and the CI run below.
- CI bound to headRefOid 5f7bec1: 32 check runs success (34 pass in `gh pr checks`), `Lint and test library chart` success, CodeRabbit skipping.

### Local review gate (owner decision 2026-12-20: replaces CodeRabbit approval, max 5 iterations)
#### Iteration 1 at 5f7bec1 (CI green)
- FR/NFR reviewer (Opus, static): FAIL with three P4 record findings. FRN-16: architecture.md LC007 row, the output-dir lock and prd FR12 (charts service) lagged the code. FRN-17: epics-stories Story B missed `bad-label-value.yaml`, Story C missed `docker-compose.yml` and `test_delivery_contracts.py`, NFR6 row lacked the charts-service contract test. FRN-18: no SHA-bound evidence for 5f7bec1. FR1-FR13, NFR1-NFR7, AC1, AC2 trace correctly; FRN-3 deferral still accepted.
- Code review (high): FAIL with four nits. `kubeconform-cache/` survived the output-dir reset; a `*.yml` fixture was skipped silently; the user docs did not say `commonLabels` cannot override standard labels; the `charts` service mounts only the default output directory.
- Fixed in the next commit: `_install` also removes `kubeconform-cache/` (unit test extended); any non-`.yaml` file in `values/valid` or `values/invalid` is an LC006/LC008 finding (two new parametrized tests); docs state the label precedence and the default-output-dir limit; FRN-16/17 spec text updated; FRN-18 recorded above.

#### Iteration 2 at a33c53c (CI bound to a33c53c: all pass, CodeRabbit skipping)
- Code review (high): PASS, zero findings (delta since iteration 1 plus full re-scan); the four iteration-1 nits are fixed.
- FR/NFR reviewer (Opus, static): FAIL. FRN-16, FRN-17, FRN-18 CLOSED; FRN-3 deferral accepted. Three new P4 findings: FRN-19 (architecture.md and the user docs said every nested object is strict, while the maps and `global` are not; architecture §2 lacked the key and value rules); FRN-20 (prd FR9/NFR5/T13/T16 and story C2 did not cover the stray-fixture rule and the `kubeconform-cache/` reset; new tests untagged); FRN-21 (no regression test for the symlink refusal at `kubeconform-cache/`).
- Fixed in the next commit: strictness sentences and §2 rows corrected; FR9, NFR5, T13, T16 and C2 extended; stray-fixture tests tagged T13; `kubeconform-cache` added to the symlink-refusal parametrization (exit 3, victim untouched).

#### Iteration 3 at ab17a80 (CI bound to ab17a80: all pass, CodeRabbit skipping)
- Code review (high): PASS, zero findings (delta was docs, specs and one test parametrization).
- FR/NFR reviewer (Opus, static): FAIL. FRN-19, FRN-20, FRN-21 CLOSED; FRN-3 deferral accepted. New FRN-22 (P4): the T17 "prefix longer than 253" case used one undotted 254-character segment, which the 63-character segment rule already rejects, so the 253-character total rule (second `allOf` pattern) had no test that would fail if it were removed.
- Fixed in the next commit: the T17 case now uses a dotted 254-character prefix whose segments are all valid (63.63.63.62); a matching annotation case and a 253-character accept case were added (the accept case repeats one already in `serviceaccount_test.yaml`; kept as extra coverage). Local `make test-library-chart` exit 0, LC001-LC009 all 0 (log sha256 bfe2a87f6a8450e4...). Mutation check: with the length pattern removed from both maps, LC009 (`helm unittest`) failed, report.json exit_code 1, make exit 2 (log 864a7daac8752b26...); the schema was restored afterwards.

#### Iteration 4 at a9c0fa5 (CI bound to a9c0fa5: all pass, CodeRabbit skipping)
- Code review (high): PASS, zero findings. Test key prefixes measured: 254 (63.63.63.62) for both maps, 253 (63.63.63.61) accepted.
- FR/NFR reviewer (Opus, static): PASS. FRN-22 CLOSED; no new findings; FRN-3 deferral (T8 selectorLabels subset to S7.2) accepted.
- Result: local gate PASSED in 4 of 5 iterations. Per the owner decision of 2026-12-20 this replaces CodeRabbit approval; the PR is marked ready. Merge stays with @Kravalg.

### Merge of main (#785 platform tree and Argo CD) after d2bf790
Conflicts in Makefile, docs/platform-versions.md, platform/versions.yaml, scripts/platform_versions.py, 4 policy fixtures and 3 unit-test files; both sides kept:
- `TOOL_NAMES` = helm, kubeconform, helm-unittest, kubectl, k3d, kind; main's `DEFAULT_INSTALL_TOOLS` (helm, kubeconform) and `--only` stay. `_TOOL_URLS` uses main's `{os}`/`{arch}` templates with this branch's multi-file entries; member `None` means the download is the binary. The verify-all-then-write install and plugin checks are kept. `ci` installs `DEFAULT_INSTALL_TOOLS`; the library chart helper passes `CHART_TOOLS` (helm, kubeconform, helm-unittest).
- versions.yaml, fixtures, Makefile and the workflow-contract tests are unions. Six of main's seven new tool fixtures got the helm-unittest pin in the merge; the seventh (`PV001-node-image-missing`) was fixed after merge gate iteration 1 (FRN-25). The CLI test install helper passes `--only helm,kubeconform,helm-unittest`.
- docs: intro, status, file layout and refresh steps name all six tools; the install layout says `install-tools` follows `--only` (default helm,kubeconform).
- Local: 946 affected tests passed; platform_versions.py, platform_library_chart.py and platform_tree.py at 100% branch coverage; ruff clean. Make exit 0 (log sha256 prefix): test-library-chart e6081f40d5a3ad51, test-platform-versions e6bacbae0c5329fc, test-platform-tree 47d2235dbb332776, test-quality 17d17e9fe5a3d179, test-repo-hygiene f87c46ee6a032595.

#### Merge gate iteration 1 at 0699de0 (CI bound to 0699de0: all pass, CodeRabbit skipping)
- Code review (high): 1 nit. architecture.md still said `install-tools` installs every tool by default.
- FR/NFR reviewer (Opus, static): FAIL. The merged code keeps both sides (FR11 pin, hook-free plugin install, verify-all-then-write, `CHART_TOOLS`; #785 `TOOL_NAMES`, `DEFAULT_INSTALL_TOOLS`, `--only`, `ci` on helm and kubeconform). Findings:
  - FRN-23 (P3): architecture §4 and Story A used the pre-merge `names=` contract.
  - FRN-24 (P3): docs/platform-versions.md said five required tools, left helm-unittest out of the `--only` list and named only `<dest>/bin`.
  - FRN-25 (P3): fixture `PV001-node-image-missing` lacked the helm-unittest pin, so it yielded two PV001 findings.
  - FRN-26 (P4): no unit test asserted that the helper passes `CHART_TOOLS`.
- Fixed in the next commit:
  - specs and docs corrected (this also closes the code-review nit);
  - the fixture pinned (`check --fixture-mode` now reports only `tools.kind.node_image`);
  - `installs[0][3]` asserted (a mutation dropping `CHART_TOOLS` fails the test).
- Local: 580 tests passed, both helpers at 100% branch coverage. Make exit 0: test-platform-versions feff42af3ed06bfd, test-quality 4138e764c76d2ffb, test-repo-hygiene a6a48d1771e4be7b.

#### Merge gate iteration 2 at a19e6f3 (CI bound to a19e6f3: all pass, CodeRabbit skipping)
- Code review (high): PASS, zero findings. The iteration-1 nit is fixed.
- FR/NFR reviewer (Opus, static): FAIL. FRN-23, FRN-24, FRN-25 and FRN-26 are CLOSED, and no code, test or user-doc mismatch remains. Two new P4 spec-text findings:
  - FRN-27: epics-stories.md Ordering still named the `names` parameter.
  - FRN-28: architecture §4 listed only the two pre-merge fixtures as if complete.
- Fixed in the next commit (spec text only).

#### Merge gate iteration 3 at 06e2a3e (CI bound to 06e2a3e: all pass, CodeRabbit skipping)
- Code review (high): PASS, zero findings.
- FR/NFR reviewer (Opus, static): PASS. FRN-27 and FRN-28 CLOSED; no new findings; 11 policy fixtures with a `tools:` block all carry the helm-unittest pin; FRN-3 deferral accepted.
- Result: merge gate PASSED in 3 of 5 iterations. The PR stays ready for review; merge stays with @Kravalg.

### Decisions taken without the owner (owner directive 2026-12-20)
- CodeRabbit's fair-usage limit blocked reviews from 2026-12-17; it reviewed later (8bb2b93, a9e6dcb) once a window opened.
- The credential-free runner is a new profiled Compose service rather than a change to the `pulumi` service, so the existing developer and deploy workflow keeps its mounts.
- FRN-3 (T8 selectorLabels subset) is deferred to S7.2, accepted by the FR/NFR reviewer.
- Label key prefix segments are bounded to 63 characters (RFC 1123), stricter than the API server's IsDNS1123Subdomain; stated in FR4.
- SEC-5 (urlopen redirect to non-https in S4.1 code) stays deferred; sha256 still enforced.

### QA re-run at d02cc091c8db1a2a5139428c2053250f5288aa7d
devops-sdlc:qa-infrastructure-tester; evidence directory /tmp/claude-1000/s/014428635874/scratchpad/qa-d02cc09; exit codes captured inside each log.

| check | command | exit | full sha256 | verdict |
| --- | --- | --- | --- | --- |
| start | make start | 0 | 2bcf085dd153d3134d5df4a9bdd17dce4176059e3a5ce0e9a871af07a801048d | PASSED |
| library chart | make test-library-chart | 0 | 7bd99fa7cae6692efb344f751617dcb5bd6d442071602fb601ad3969339cab9a | PASSED |
| report.json (LC001-LC009 all 0) | - | exit_code 0 | 688daa69fed8d0e916e340eba46bc83cb3e2e52037e9b6f3b8116faacaa5b0f1 | PASSED |
| AC1 helm template minimal | helm template | 0 | a672b90f328cc4354841366181606035c55c3451287b72afbbc19cb934bf545a | PASS |
| AC2 8 invalid fixtures | helm template | 1 each | /tmp/claude-1000/s/014428635874/scratchpad/qa-d02cc09/bb-sha256.txt | PASS |
| ad-hoc missing digest | helm template | 1 | 3e4da279eb5a009e542df27ce9a927ea14cee8c74a24b15312e1c54c7f9ba49d | PASS |
| ad-hoc bad label key | helm template | 1 | b570010c0a2517c5e9fe6c5497f6bcb0ed5bca8c5fb1d1264f9da2c6e36403c9 | PASS |
| helm unittest (18/18) | helm unittest | 0 | d28456873c1e223a0eae703ed277ab364226009a7ec5a767deec9be1ac2ef575 | PASSED |
| helm lint --strict library | helm lint | 0 | 44d4e0e1e93f599fb22e7a66b34409671dada20abf2da0495850e58726251d28 | PASSED |
| unit (6804 passed, TOTAL 100%) | make test-unit | 0 | 3b5ea2d09991bad95abe5d08605505f42dea42c4a2b8e1d39d1eabcd8be9c637 | PASSED |
| quality | make test-quality | 0 | 3bf3840db1ed3f57b4fe0647dc65462a7d5f185e10b780e76f1341320e573a1a | PASSED |
| platform versions (no tool output) | make test-platform-versions | 0 | 483dae8ec3deaceb1dafbcf6f5b84765862915d4f84b2431d4273bee3a8b67f7 | PASSED |
| repo hygiene | make test-repo-hygiene | 0 | 53e979bfbacbbf256b0b31917f7f37b1d171acd9381a2a4b04a001a1bd94a9e2 | PASSED |
| dispatch guards | make test-dispatch-guards | 0 | 23360e97a1a59386b65095ed1a374aa2b73f6a52815a8f7b0be891dcea1f9830 | PASSED |
| diff stat (46 files) | git diff --stat origin/main(84a326c)..HEAD | - | 0c54794a9486b80a085155359ce429b339d2e2e42843d9c20b3f15d4ff7358a0 | - |

Note: for a bad property name Helm's validator reports the propertyNames failure with a misleading parent path (`at '/serviceAccount'`) but names the key (`invalid propertyName 'bad key'`); the tests assert on the key name.

## Acceptance
| item | evidence | status |
| --- | --- | --- |
| AC1 | LC006, serviceaccount_test.yaml T1, QA black-box | PASSED |
| AC2 | LC008, schema_test.yaml T2-T6, QA black-box | PASSED |
| S71-FR1..FR13 | fr-nfr-reviewer traceability (static PASS), QA runs | PASSED |
| S71-NFR1 | sha256-first install, hook-free plugin, platformCommand check; T14 | PASSED |
| S71-NFR2 | LC005, T12 | PASSED |
| S71-NFR3 | make test-unit 100% line+branch, make test-quality exit 0 | PASSED |
| S71-NFR4 | T15 workflow contract tests, actionlint/yamllint in test-repo-hygiene | PASSED |
| S71-NFR5 | T16 + reset tests | PASSED |
| S71-NFR6 | no credentials, cluster or registry in any step | PASSED |
| S71-NFR7 | exit-code and report tests incl. RR-1 | PASSED |
| T8 selectorLabels subset | deferred to S7.2 by prd.md | SKIPPED (justified) |
| A1-A6, B1-B3, C1-C4, D1-D2 | QA table and unit tests above | PASSED |

## Counters (authority: specs/issue-444-vilna-service-chart/attempts.json)
- do-sdlc-issue: 1/5, key [issue-444-vilna-service-chart,do-sdlc-issue,caller,target-1,<no-environment>], PASSED.
- do-sdlc-plan: 1/5, key [issue-444-vilna-service-chart,do-sdlc-plan,caller,target-1,<no-environment>], PASSED.
- do-sdlc-implement: 1/5, key [issue-444-vilna-service-chart,do-sdlc-implement,caller,target-1,<no-environment>], PASSED.
- do-sdlc-review: 1/5, key [issue-444-vilna-service-chart,do-sdlc-review,caller,target-1,<no-environment>], PASSED at f366858 (three internal review rounds within one attempt).
- do-sdlc-qa: 1/5, key [issue-444-vilna-service-chart,do-sdlc-qa,caller,target-1,<no-environment>], PASSED.

Generated state (attempts.json, attempts.lock, initialization-evidence-*) is never committed.
