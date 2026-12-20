# run-summary: issue-422-tenancy-templates (S4.4)

Updated: 2026-12-20. Source: branch `claude/422-tenancy-templates-b72a3b`, based on `origin/main` at 7827555 (S4.1 #781, S6.1 #784 and S4.2 #785 merged).

## Identity and scope

- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/422 (adopted; title and ACs match epics.md S4.4).
- Target: target-1 (root "."), environment `<no-environment>`: local static checks and disposable local k3d/kind clusters only. No live infrastructure, no AWS.
- Profile: `.claude/devops-sdlc.json` (local, git-excluded), validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, `DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0`. `TRUSTED_PYTHON=/usr/bin/python3`.
- Ledger: hash-verified copy of the S4.2 ledger reference in the session notes folder (`ledger-422/`); the sidecar `attempts.json` stays local and untracked.

## Counters (authority: `specs/issue-422-tenancy-templates/attempts.json`)

- do-sdlc-issue: 1/5, finished PASSED.
- do-sdlc-plan: 1/5, finished PASSED.
- do-sdlc-implement: 1/5, finished PASSED (stories A-D).
- do-sdlc-review: 1/5, finished PASSED (security rounds 1-5, FR/NFR rounds 1-3; the rounds below ran inside this one reservation).
- do-sdlc-qa: 1/5, finished PASSED.

## Planning

- Planner: Opus subagent. Independent readiness gate: `claude-router:gate` (Opus).
- Round 1 REVISE: runtime RBAC escalation (high), cross-story contracts not recorded (high), e2e snapshot order (medium), tenant name collisions (medium).
- Round 2 REVISE: the S6.5 runtime RBAC AC was a deny-list and warn-only until S6.6.
- Round 3 READY. Two non-blocking wording notes fixed by the caller (Story E bullet, S6.5 Verification line).
- Cross-story amendments, dated 2026-12-20, in `specs/issue-307-k8s-native-platform/epics.md` (S6.5, S7.3, S8.1, traceability rows) and `prd.md` (FR-29 row).

## Implementation route

- Sonnet subagents implement in this worktree (no Ralph loop); Opus reviews and verifies. The e2e needs the host Docker socket.

## Implementation (Sonnet subagents)

- Story A and C in parallel, then B, then D: e9a8080 (chart, catalog, projects, validator), 9c2f6ac, b58ad39, 6392471 (stage, e2e phase, docs).
- Merges of `origin/main`: b642cca (S7.1 #783; Makefile and pyproject conflicts), 9e37ce5 (S7.x #780, #782; no conflicts).

## Review rounds (do-sdlc-review 1/5)

Reviewers: `devops-sdlc:security-reviewer` and `devops-sdlc:fr-nfr-reviewer`, both on Opus.

| Round | Head | Security | FR/NFR | Fixed in |
| --- | --- | --- | --- | --- |
| 1 | 6392471 | FAIL: SEC-1 kafka project scope, SEC-2 render differs from Argo CD, SEC-3 externalIPs (Medium); SEC-4 to SEC-6 Low | CONDITIONAL: FRN-1 runtime evidence, FRN-2 nodeCidrs owner (Medium); FRN-3, FRN-4 Low | 5f22df8, cbf1d1a, 5c30357, 3c4da0a (code); a9b30c2 (S5.3, S6.5, S1.8, S38.5 amendments) |
| 2 | 9e37ce5 | FAIL: SEC-12 template ban bypass through `index $` | CONDITIONAL: FRN-8 weak T33 check (Medium); FRN-9 to FRN-12 Low | 5b88046, 95e3f22, 9dd6076, a101ac2 |
| 3 | a101ac2 | FAIL: SEC-14 `. \| dict \| include` bypass; SEC-15 `crds/`; SEC-16 live extra keys | CONDITIONAL: FRN-13 current-head runtime evidence; FRN-14, FRN-15 Low | 6881d1d, 438449d, e961bc8, 998cbf8, ea60ad4 |
| 4 | ea60ad4 | FAIL: SEC-17 define named after a template file | not rerun (code-only change) | fe884e5 |
| 5 | fe884e5 | PASS | (FRN-13 closed by CI run 50651003418 at fe884e5) | - |

The live T22c checks (`_assert_applications`, `_assert_resources`, `_assert_live`) run; only a live rejection of a Namespace escape through `platform-tenancy` is absent, because Argo CD does not check destinations for cluster-scoped kinds. The guard is the reviewed chart path plus the live `status.resources` and spec comparison.

## CI fixes

- deptry first-party contract (5f22df8); CodeQL `py/incomplete-url-substring-sanitization` in a test, fixed by parsing the YAML (5b88046 batch, not dismissed); workflow contract after `-rs` (922f80b).
- qlty: yamllint indentation (compact patch fixtures); trivy KSV039/KSV040 fire on any LimitRange or ResourceQuota manifest and then on every manifest in the scanned set, so pass renders became `{tenant, objects}` envelopes and the T19b ResourceQuota is generated at stage time; hardened the escape fixture Deployments. No `.qlty` or ignore changes.

## QA (do-sdlc-qa 1/5, `devops-sdlc:qa-infrastructure-tester` on Opus, head 922f80b)

- Local targets, all exit 0: test-platform-tree (706 passed, 100% line and branch on both scripts), test-platform-tenancy, test-platform-versions, test-maintainability, test-ruff, test-repo-hygiene, test-dependency-hygiene, test-pulumi.
- 37 static scenarios on disposable copies (`qa-cases.log`, sha256 `808c82db9347b8ddb1b25682cf69bff40499b87142777a756c8577578de68bc0`): 36 exact; F1 (Low) a non-contract policy allowing `169.254.169.254/32` was rejected as TN005 only. Fixed afterwards so TN008 also fires.
- Runtime evidence (CI, disposable clusters): Platform CI run 50651003418 at fe884e5 (`platform-ci.log` sha256 `9305467ce5cb7e8720465c6751054976185685d7a59b2bc7eba1290ea5da6879`). k3d about 6m40s: 54 netpol probes with expected == got, T13, T18-T24, T27, T28, T33, T35 live checks. kind: same without the matrix, with the skip line. `netpol.txt` artifacts carry `source HEAD <merge sha> (clean); snapshot <sha>; cluster <k3d|kind>`.
- Local cluster e2e was not run in the final rounds: the host disk is at 96% and kubelet evicts pods. Evidence class: CI disposable clusters (real runtime), static fixtures (local).
- AC1 PASS, AC2 PASS, AC3 PASS.

## Automation inventory

Frozen rows (target-1, `<no-environment>`): plan, implement, review, QA, CI green, final gate. Result at the final gate: 6/6 applicable rows completed with observed evidence (100%); no exclusions. Live deployment is out of scope (no environment).

## Final review gate

Iterations: head SHA, `devops-sdlc:fr-nfr-reviewer` (Opus) verdict, `code-review` (high) verdict, findings fixed.

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed in |
| --- | --- | --- | --- | --- |
| 1 | 92049e6 | PASS (static traceability complete; runtime rows pending current-head CI). F1 Low: PRD R13 and architecture TN002 render flags out of date. F2 Info: T22c wording. | PASS (0 important, 5 nits). Nit 1 (security): a manual cascade delete of a tenancy Application removes default-deny while the namespace stays. Nits 2-5: rule attribution for extra policies, fixture-project detection by byte equality, PT007/PT008 exemption from invalid catalog stems, ingress `from` mapping iteration. All are non-blocking: nits 2, 4 and 5 are still rejected by another rule, nit 1 needs a manual operator action, and nit 3 only affects the disposable e2e snapshot when a real catalog file is byte-identical to a fixture. | F1, F2 and the nit 1 operator warning (docs/platform-tenancy.md Limits) in the next commit; nits 2-5 deferred as follow-ups |
| 2 | 169a18d | PASS. F1 and F2 closed. All R1-R16, N1-N7 and AC1-AC3 pass against current-head CI: Platform CI run 50662030508 (merge ref bcb85bc; log sha256 8c6ede2d…f3da1; k3d netpol 54/54 expected=got, netpol.txt sha256 3e63bc1a…ccbe; kind skip line), Python Quality Checks run 50662030389 (xenon B/B/A, 100% coverage) and 38 PR checks (37 SUCCESS, CodeRabbit SKIPPED). Open, non-blocking: four helm-dependent unit tests skip in CI (no helm in the test container); radon MI rank C for the two scripts (report only). | PASS (0 important, 2 doc nits): the removal paragraph did not mention cascade deletes, and the iteration-1 row overstated nit 3. | Both doc nits and this row in the next commit (docs only) |
