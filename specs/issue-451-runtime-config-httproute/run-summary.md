# run-summary: issue-451-runtime-config-httproute (S7.8)

Times in Asia/Tbilisi. Base origin/main 0b73331. Branch claude/451-init-container-httproute-092b8e.

## Plan
- Coordinator (Opus) wrote architecture.md (FR-1..4, NFR-1..4, D1..D8) from #451, epics.md S7.8 and the website S19.1 seam (docs/runtime-config.md in VilnaCRM-Org/website).
- Gateway API v1.7.0 standard-install.yaml downloaded from the pinned release URL; sha256 matches tests/k3d/edge-spike/versions.json. The HTTPRoute CRD document is vendored with its own sha256.
- Cross-session input: S3.10 (#416) routes apex/www to traefik.edge.svc.cluster.local:80 over plain HTTP; the web fixture attaches to Gateway edge/edge, section http.

## Implement
- devops-sdlc:infrastructure-implementer (Sonnet). Conditional requirements use JSON Schema if/then (helm 3.22.1 supports it). Rules VS10-VS12, render check LC011.
- Local evidence: platform_library_chart.py ci rc 0, LC001-LC011 0 findings, helm-unittest 207/207; existing valid fixtures render byte-identical; AC3 mutation (filter removed) fails the X-Robots-Tag test; helper unit tests 100% line and branch.
- Residual: no kind smoke (D8); live proof is S19.5/S19.6 on rehearsal-1.

## Final review gate
(see below)

### Iteration 1
- Code review (high, inline): 3 nits (mountPath shadowing system dirs, VS10/VS11 when disabled, IPv4 hostnames). All fixed in 8dbc0ff.
- FR/NFR (devops-sdlc:fr-nfr-reviewer): FAIL, 5 findings. F1 P3 kind smoke missing; F2-F5 P4 (target path duplicated, VS10 when disabled, duplicate parentRefs, boolean port in LC011). F2-F5 fixed in 8dbc0ff (VS13 added).
- F1: the devops-sdlc implementer refused to write without a host attestation and returned a patch. The coordinator applied it: scripts/platform_chart_smoke.py runs after the tenancy phase of the Platform CI k3d/kind e2e. It server-dry-runs the HTTPRoute against the vendored CRD (CEL included), rejects duplicate parentRefs, and runs the rendered pod template in a PSA restricted namespace, proving an emptyDir write and EROFS on the mount and on /. Unit tests are at 100% line and branch coverage. The live run happens in CI, because this host cannot create Docker networks.
- Local note: tests/unit/test_platform_tree_cluster.py::test_t10_forced_failure_dumps_and_cleans_up fails only in this worktree, because its path contains "secrets". It does not fail in CI.

### Iteration 2 (head 68da944)
- FR/NFR: PASS, 0 P1-P3. P4 notes: F6 smoke wiring untested in platform_tree, F7 system-dir mountPath tests missing (a shell error had dropped them), F8 default ServiceAccount race, F9 evidence lacks the source SHA.
- Code review (claude-router:audit, Opus, high): FAIL with 1 important finding: deptry DEP001 on the smoke's imports (`platform_library_chart`, `platform_tenancy` missing from known_first_party). This broke the Local Battery check. Nits: smoke cleanup is skipped on a parent SIGKILL, no wiring test, hand-written Rollout fixture, misleading retry label, control characters in header values, `$(VAR)` expansion not documented, a temp path in the evidence reason.
- Live CI on 68da944: Argo CD e2e passed on k3d and kind, and the chart smoke passed live (CRD Established, route admitted, duplicate parentRefs rejected by CEL, PSA restricted admitted the pod, EROFS on the mount and on /).
- Fixed: deptry first-party entries, F6 (argument, order and failure tests), F7 tests, F8 (`kubectl wait --for=create serviceaccount/default` before the Pod), header values reject CR/LF/NUL (RE2 `\x00`), docs on `$(VAR)` expansion.
- Accepted as residual (P4/nit): F9 source SHA in the evidence (the job log has it), SIGKILL on a parent timeout (disposable cluster), the hand-written smoke fixture (the live job covers drift), the retry label, the temp path in the evidence reason.

### Iteration 3 (head 02c0b4a): gate PASS
- FR/NFR (devops-sdlc:fr-nfr-reviewer): PASS, 0 new findings. F6, F7 and F8 are closed; F9 is an accepted residual. The live smoke at this head is pending CI.
- Code review (claude-router:audit, Opus, high): PASS, 0 important. The reviewer ran deptry, ruff, xenon (B/B/A), lint-imports, bandit, the PLATFORM_TREE_TESTS suites (736 passed, 100% line and branch) and the library-chart helper plus contract tests (143 passed).
- Nits accepted as residual: the smoke's worst-case slow-failure path can exceed the parent's `timeout*4` budget, and that path only drops evidence on a stalled disposable cluster. Header values still accept C0 control characters other than CR, LF and NUL; injection is blocked, and the Gateway rejects the rest at runtime.
- Before ready: CI must be green on the head that carries this log, including the live k3d and kind smoke.

### Merge of origin/main 3b96cdc (#807, #808, #804, #815, #817)
- The owner paused CI, then asked for this merge. #807 (chart 0.2.0, priorityClassName) merged first, so this change is now chart 0.3.0 (Chart.yaml, both consumer dependencies, docs, README, D7, and the #807 version test).
- Conflicts: charts/vilna-service/values.yaml and tests/unit/test_platform_library_chart.py. Both kept both sides; no logic changed. The templates auto-merged: priorityClassName and initContainers live side by side in _rollout.tpl.
- Local after merge: platform_library_chart.py ci rc 0 (LC001-LC011, helm-unittest green). The library-chart, workflow-contract, quality-contract and chart-smoke unit tests passed (185). ruff and deptry are clean.
- Chart behaviour did not change beyond the merge itself, so the iteration 3 gate verdict stands. CI on the merge head is the remaining proof.

### CodeRabbit review on 9ca7058 (CHANGES_REQUESTED) and security review
- Security review (devops-sdlc:security-reviewer, fresh context) on 9ca7058: PASS, 0 blocking. Lows accepted: L1 route and hostname ownership is platform-owned (edge Gateway story), L2 header modifiers affect only the tenant's own backend, L3 CR/LF/NUL already blocked, L4 a doc follow-up on non-secret runtime env. The head changed after this, so it is rerun on the final head.
- CodeRabbit: 3 valid findings, all fixed in this change. (1) VS13 now compares by effective namespace (an omitted namespace is the release namespace), with 3 new helm-unittest cases. (2) The smoke records namespace ownership only after create succeeds. (3) The smoke creates the CRD instead of applying it and records ownership after a successful create, so a run that loses a race never deletes the CRD. Two new unit tests cover these. Owner rule: no CodeRabbit re-review is requested or awaited.
- Merged origin/main 8ef33ef (#805) without conflicts. Local: platform_library_chart.py ci rc 0, 187 unit tests pass, 100% line and branch on the smoke and the library-chart helper, deptry and ruff clean.

### Final gate iteration 4 on d25e6cc
- FR/NFR (devops-sdlc:fr-nfr-reviewer): PASS. FR-1..4 and NFR-1..4 pass. 3 new P4 findings. Fixed: the VS13 doc row now explains the omitted-namespace rule and why VS13 is stricter than CEL; the #807 doc line no longer pins 0.2.0; "apply" became "create" in the smoke docstrings and D8. Accepted: a client timeout after a create the server already committed can leak the namespace or CRD. This only affects the disposable CI cluster, and the cluster teardown removes it.
- Code review (claude-router:audit, high effort, fresh context): CONFIRMED, PASS, 0 important. Nits: the docstring wording is fixed. Accepted: the outer `timeout*4` budget (same as F9, already accepted; teardown deletes the cluster), the create-timeout leak (same as above), and the "bootstrap did not finish" wording in the shared `Kube.retry` message (a pre-existing helper, out of scope).
- The follow-up commit changes only docs and docstrings; behaviour is unchanged.
