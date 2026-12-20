# run-summary: issue-420-argocd-core (S4.2)

Updated: 2026-12-20. Source: branch `claude/s4-2-argocd-core-b81dba`, based on `origin/main` at 84a326c (S4.1 merged); `origin/main` at a256546 (S6.1 merged) was merged in at fc07212.

## Identity and scope

- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/420 (adopted; title and both ACs match epics.md S4.2 verbatim; re-fetched OPEN).
- Target: target-1 (root "."), environment `<no-environment>`: local static checks and disposable local k3d/kind clusters only. No live infrastructure.
- Profile: `.claude/devops-sdlc.json` (local, git-excluded), validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, `DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0`. `TRUSTED_PYTHON=/usr/bin/python3` (3.14.4).
- Ledger: hash-verified copy of `tests/ledger_reference` in the session notes folder (`ledger-420/`), two-process flock probe sha256 `b6d5ef93…7d512`.

## Counters (authority: `specs/issue-420-argocd-core/attempts.json`)

- do-sdlc-issue: 1/5, finished PASSED.
- do-sdlc-plan: 1/5, finished PASSED.
- do-sdlc-implement: 1/5, finished PASSED.
- do-sdlc-review: 1/5, finished PASSED (final review gate iteration 4 at d88a397; iteration 5 at b27e014 CONDITIONAL, findings fixed in 825f10b and 96babc8), key `[issue-420,do-sdlc-review,caller,target-1,<no-environment>]`.
- do-sdlc-qa: 1/5, finished PASSED at 39aa43a; re-run PASS at 7cba69d (same reservation history, see below).

## Plan artifacts (sha256)

- research.md `46ca0368e317fadcb3a83d67479e9133d2042b413ac1a4a6dc6d67f9b34cc9ad`
- brief.md `4db964b6787aefe015ba8989999d2bdabf146a1c715f1307f4617adbf6319836`
- prd.md `823229fa88d6d4836388b3223c3cbf980ee339e0e8c78a83056f390384a609ed`
- architecture.md `758696fa86686b3a740bff878d1ecef2e98aa26ad016378c28da51b610c668e8`
- epics-stories.md `d7c30a190bdeadab6213a43c92290ed75f9ddbe2df6ad5437442ddc4b99aff30`
- readiness.md `c2a2a78554e6d058cf1d628d15574f8f71f6556715af162f03bcc327bc1ea725`
- Independent readiness (claude-router:gate, Opus): round 1 REVISE, round 2 READY → PASS.

## Implementation route

- Sonnet subagents implement in this worktree (no Ralph loop: `bmalph run` not executed); Opus reviews. The e2e needs the host Docker socket, which the Coder sandboxes do not mount.

## Review rounds (do-sdlc-review 1/5)

| Round | Head | Reviewers | Verdict | Findings fixed in |
| --- | --- | --- | --- | --- |
| 1 | 03f4e61 | devops-sdlc:security-reviewer, devops-sdlc:fr-nfr-reviewer | FAIL (SEC-1 High; SEC-2, SEC-3, FRN-1, FRN-2 Medium; SEC-4..8, FRN-3..7 Low/Info) | 5b154f3 |
| 2 | 5b154f3 | devops-sdlc:security-reviewer (security + FR/NFR) | FAIL (R2-1, R2-2 Medium; R2-3..6 Low) | 19bd791 |
| 3 | 19bd791 | devops-sdlc:security-reviewer | FAIL (R3-1 High: root Application shape; R3-2 Medium: ApplicationSet template shape; R3-3 Info) | 39aa43a |

CI fixes folded in: xenon rank-C splits and qlty lint (5b154f3), CRD `Established` wait retry for the kind race (5b154f3), CodeQL socket bind to `0.0.0.0` (5b154f3) and CodeQL URL-substring pattern in tests (19bd791). Both CodeQL alerts were fixed in code, not dismissed.

## QA (do-sdlc-qa 1/5, devops-sdlc:qa-infrastructure-tester, head 39aa43a)

All runs in the worktree root, 2026-12-17 UTC, logs under the session scratchpad `qa-420/` (metadata only, no secrets). Clean tree before and after; no `ptree-*` cluster left.

| Command | Exit | Log sha256 |
| --- | --- | --- |
| `make test-platform-cluster CLUSTER=k3d` (T6, T8, T9) | 0 | `ebaaac46ccd9695e24bda50ca18b5c4636edc6049af25c178b9c8582a475eff7` |
| `make test-platform-cluster CLUSTER=kind` (T7, T8, T9) | 0 | `6d387f2570c7aee9a95158479f15aab05521b9886b9ae5bbf09a0456ea90495d` |
| `uv run python scripts/platform_versions.py fixtures --dir tests/fixtures/platform/policy --repo-root .` (T5) | 0 | empty log |
| `make test-platform-tree` (T1-T3, T10-T13; 100% of `scripts/platform_tree.py`) | 0 | `e6944ed6278f88247d0b3723f1d80020cb0ff0e83ce30913828a955adf98d78c` |
| `make test-platform-versions` (T4) | 0 | `ab499cf8bd57f4b9b2241bdfb9ade9a6293d07cc0e89b4087d8f46e181bd93ef` |
| `make test-unit` (7073 passed, 3 skipped) | 0 | `e210389573492bd67eeb360e50b52eee66ce12be412269a3377841e1c95acec8` |
| `make test-integration` | 0 | `8d3afbe939a4835dd1b310cb81b8b2998b0db47f5c0ef44a9b0c87ca14953b33` |
| `make test-policy` (249 passed) | 0 | `acb3b3b013ced04105681b5e8e8ec890d9991027ea1c961d82e601ebacb30fae` |
| `make test-coverage` (TOTAL 100%) | 0 | `87ad65f9057d3cc3800c4c1b5321f8a4d2ed11ce31c290942925d5347200c396` |
| `make test-guardrails-unprivileged` | 0 | `33663a270967e83138b1bd22e9474fd1c5587b500d2e3e60b9759d1f25af055c` |

Live rejection messages (identical on k3d and kind): tenant and addon escapes "do not match any of the allowed destinations in project", root escape "resource :ConfigMap is not permitted in project platform-root", AppProject injection "resource argoproj.io:AppProject is not permitted in project addon-argocd". Scenario checks: `check` exit 0; `bootstrap` without `--kubeconfig` exit 2; with a missing kubeconfig file exit 2 before any helm/kubectl call. T6/T7 Synced/Healthy is asserted in code (the e2e raises on any non-Synced/Healthy Application) and proven by exit 0.

## Final review gate (owner protocol)

Iterations are recorded below: head SHA, `devops-sdlc:fr-nfr-reviewer` (Opus) verdict, `code-review` (high) verdict, findings fixed.

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed in |
| --- | --- | --- | --- | --- |
| 1 | 48c32a3 | FAIL: G1-2 Medium (FR-9/T9 second-run proof); G1-1, G1-3, G1-8 spec wording; G1-7 log evidence; G1-4/5/6 evidence gaps (repo/dependency hygiene not observed by QA, current-head CI timings, QA at 39aa43a) | FAIL: 1 important (governance promotion scope; dismissed with evidence: the active `Infrastructure Promotion Scope` workflow uses `deployment_scopes.py`, where `platform/` has no stack; `governance_promotion.py` is not wired), 6 nits (templates/ exemption, helm Capabilities, bootstrap deadline, dry-run before apply, daemon process group, source HEAD in e2e output) | 8704399 |
| 2 | f4b27f6 | not run: the code-review FAIL made the head stale before QA finished (QA at f4b27f6 stopped) | FAIL: 1 important (teardown could `killpg` the group of a reaped, possibly reused daemon pid) | 7cba69d |
| 3 | 7cba69d | CONDITIONAL: no failing requirement; G3-1 Low evidence gap (CI run for the head not inspectable), G3-2 run-summary rows, G3-3 Info QA transcription, G3-4 Low FR-9 flag wording | PASS: 0 findings | G3-1 CI evidence saved to the QA evidence dir; G3-2/G3-4 in d88a397; G3-3 evidence.md corrected |
| 4 | d88a397 | PASS (no failures, no evidence gaps; G4-1/G4-2 Info: record the 7cba69d QA and current-head CI here) | PASS: 0 findings | G4-1/G4-2 recorded below |
| 5 | b27e014 | CONDITIONAL: no failing requirement; G5-1 Low (e2e boundary wording in `docs/platform-tree.md` and `architecture.md`), G5-2 Medium (no runtime evidence at the head yet), G5-3 Low (dry-run fails when the CRDs outlive namespace `argocd`) | PASS: 0 findings | G5-1/G5-3 in 825f10b; G5-2 by CI at 96babc8 (below) |

Gate passed at iteration 4. Iteration 5 was needed because the CodeRabbit review of e94a355 (rate-limited until then) led to code fixes in b27e014. It is the last allowed iteration. Its FR/NFR verdict was CONDITIONAL; every finding was then fixed or evidenced (825f10b, 96babc8, CI below), but no sixth independent pass is allowed, so a final FR/NFR PASS on 96babc8 was an owner item; it is settled by the post-merge gate below (PASS at fec5f82). 96babc8 only moves the PT009 per-image check into `_image_problem` (xenon rank fix, same messages).

Earlier note: `git diff --stat 7cba69d d88a397`: only `specs/issue-420-argocd-core/prd.md` (1 line) and `run-summary.md` (3 lines) changed, so the QA run at 7cba69d covers all code, manifests, tests and workflows at d88a397.

### QA re-run at 7cba69d (devops-sdlc:qa-infrastructure-tester, PASS, T1-T13)

2026-12-20 UTC, worktree root, clean tree before and after, no `ptree-*` cluster left. Logs in the session scratchpad `qa-420-7cba69d/`.

| Command | Exit | Log sha256 |
| --- | --- | --- |
| `make test-platform-cluster CLUSTER=k3d` (6m19s) | 0 | `9016244a3034c2e1a800f963df5beca8a52945b1e1524ffd525f2bffc8662f38` |
| `make test-platform-cluster CLUSTER=kind` (4m28s) | 0 | `2b59c37df15e31fa362cc81722e02e82e181261167492ae6f46fa1a4a9ff9f2e` |
| `make test-platform-tree` (318 passed, 100%) | 0 | `071a9bfbdd13897b74c72e5174cd0dc83cd9d3768e133ef2b633f09ef4bceddb` |
| `make test-platform-versions` | 0 | `9cffd5cac17027f0ab806a21110e70e0918396e4cfdb6b170ff8d70a09297d36` |
| `make test-unit` (7095 passed) | 0 | `8deeb50b70093f9f5619cd1bdcebc8db95274c645362a2f402419cc9e5754f97` |
| `make test-integration` | 0 | `35d8437eb6b4b41c8816fe62bde7e83a9a86f1327912b473ae71aca19f566206` |
| `make test-policy` | 0 | `ca0d551099fdc0ba1ff985bea71c54591ba8905e13b5e3ef5e8db964dc6d2bfd` |
| `make test-coverage` (100%) | 0 | `f242b79c617d9f78f8d947fd0f5e072e17cc1de23b877ada5efb99dff0c2cf69` |
| `make test-guardrails-unprivileged` | 0 | `36c150a1003d48f6cf3678111a1d4a7a38ea3aba82217e4dbac48ed1269474b4` |
| `make test-repo-hygiene` | 0 | `18c09681ac475a9a9d321e6bcda18dc4eef276add24cc3fa2d690a48258aa126` |
| `make test-dependency-hygiene` | 0 | `4d5247716ce949937d68e08d837a6a352a0a34154ce8527aa00e6e60b13c1eb6` |

Both e2e logs show `source HEAD 7cba69d… (clean)`, root and argocd Synced/Healthy, five workloads at replicas=1 with digest-pinned images, `bootstrap run 2 changed nothing (8 objects compared)` and the four rejections.

### CI at d88a397

All 32 PR checks pass (`ci-pr-checks-d88a397.txt`, sha256 `f85504ac4d9147abc99388adff78d3c1982206c9d8b580adcda4c5a394d44dbc`). Platform CI run 50562662057 (`ci-platform-run-d88a397.json`, sha256 `565fb16df78093de216738a17b76afe3baf1fff19484f58c17ab68aaafb894b9`): e2e k3d 5m46s, e2e kind 5m59s, Platform tree checks success.

### CI at 96babc8

All 32 PR checks pass; CodeRabbit shows `skipping` (`ci-pr-checks-96babc8.txt`, sha256 `d1a57acbf713cacf3f9fc984c063f8e1b15bd50c3759c4fd6eb0e9a192d20f2f`). Platform CI run 50587289781 (`ci-platform-run-96babc8.json`, sha256 `6f4afbc372b077a40b053c66b1fadfeccc0b168bc99553899a868a1f33c6d59f`): e2e k3d 5m10s, e2e kind 4m07s, Platform tree checks success. Both e2e logs show `bootstrap run 2 changed nothing (8 objects compared)` with the post-run-2 reconciliation boundary, and all four negative cases rejected with their expected messages. Locally at 96babc8: `make test-platform-tree` 334 passed at 100% coverage, `make test-maintainability` exit 0, `make test-platform-versions` exit 0, ruff clean.

### CodeRabbit (review 6428531420 on e94a355)

Five inline findings and four summary findings were fixed in b27e014 (PT011 exact git keys, PT009 missing images, per-CRD preflight, empty tool mappings, docs hand-over and first-boot wait, FR-10 pipe, post-run-2 boundary). CodeRabbit verified each fix and resolved all five threads. It then reported the Maintainability failure, which 96babc8 fixed. Revision agreement during the first sync is deferred to S1.8.

### Merge with main (fc07212)

`main` at a256546 (S6.1 image-publish pins, #784) was merged into the branch at fc07212; no rebase, no force-push. Conflicted files and resolution:

| File | Resolution |
| --- | --- |
| `platform/versions.yaml` | Both pin sets kept: S4.2 `kubectl`, `k3d`, `kind`, node images and `addons.argocd`; S6.1 `syft`, `buildx` and `build_images`. |
| `docs/platform-versions.md` | Both sides' text, layout example and refresh steps kept and merged. |
| `scripts/platform_versions.py` | `TOOL_NAMES`, `DEFAULT_INSTALL_TOOLS`, `NODE_IMAGE_TOOLS` and `PUBLISH_TOOL_NAMES` kept; per-tool checks moved into `_check_tool` (xenon rank). |
| `tests/unit/test_platform_versions.py`, `tests/unit/test_platform_versions_cli.py` | Both sides' tests kept; S6.1 assertion on `TOOL_NAMES` updated to the five required tools. |

Two S6.1 fixtures with a `tools` block (`fail/PV007-syft-young.yaml`, `pass/build-images-and-publish-tools.yaml`) gained the now-required `kubectl`, `k3d` and `kind` pins; their expected results are unchanged. Still enforced after the merge: S6.1 PV007, PV009 (publish tools and `build_images`), PV011 and PV014; S4.2 node-image rules, PV030 and `install-tools --only`. c9a2e9f extends PV009 to every tool and to the `k3d` and `kind` node images.

### Post-merge gate (owner decision)

On 2026-12-20 the owner (@Kravalg), through the coordinating session "Kubernetes migration and GitHub app permissions", decided: after merging main and getting CI green, run `devops-sdlc:fr-nfr-reviewer` (Opus) and `code-review` (high) on the new head instead of waiting for a CodeRabbit re-review; this pair replaces CodeRabbit approval as the readiness signal, runs at most 5 iterations, and settles the iteration-5 CONDITIONAL above. It is a separate loop: it does not reset or replace the five iterations above or the do-sdlc-review count in `attempts.json`, which is left unchanged. The post-merge iteration count is tracked in this table only.

| Iteration | Head | fr-nfr-reviewer | code-review (high) | Findings fixed in |
| --- | --- | --- | --- | --- |
| 1 | fc07212 | CONDITIONAL: G6-1 Medium (code changed during the review), G6-2 Medium (no runtime proof at the merge head), G6-3 Low (run-summary), G6-4 Info (AC2 says three negative cases) | FAIL: 1 nit (PV009 covered only `syft` and `buildx`; cluster tools and node images unchecked) | c9a2e9f (PV009), 37900d4 (G6-4), CI and local evidence below (G6-2), this section (G6-3) |
| 2 | 37900d4 | CONDITIONAL: no failing requirement; G7-1 Low (repo/dependency hygiene, guardrails and Mutation not saved at the head), G7-2 Low (record this decision), G7-3 Info (PV009 test omits `kubeconform`) | PASS: 0 findings | G7-1 local runs at 9d120ab below and CI at the final head; G7-2 this section; G7-3 9d120ab |
| 3 | fec5f82 | PASS: G7-1 to G7-3 and G6-3 closed; G8-1/G8-2 Low and G8-3 Info are run-summary wording only | PASS: 0 findings | G8-1 to G8-3 in the docs-only commit after fec5f82 (this record) |

The post-merge gate passed at iteration 3. Its evidence is split: local runs at 9d120ab (code-identical to fec5f82) and CI at fec5f82.

### Evidence at 37900d4

Platform CI run 50608794571 (`gate6-37900d4/platform-ci-run.json`, sha256 `f4f8936de789a1e9fe2ffa7c5ffff20858396ae4fe1aa63a87419255d656245f`): headSha 37900d4, conclusion success; e2e k3d 5m09s, e2e kind 6m17s, Platform tree checks success. The e2e source is the PR merge commit 7246713 (parents a256546 and 37900d4; its tree is the 37900d4 tree). Both e2e logs show `bootstrap run 2 changed nothing (8 objects compared)`, root and argocd Synced/Healthy, five workloads at replicas=1 with digest-pinned images, and the four rejections with the messages above. e2e log sha256: k3d `ddedf1e9574243d2571b4e31441e58821d7bdbfd202bf8adc790ae7837da1811`, kind `78915efee79e834778e37605e0dc0438c479dd7a11e6effe892f552a1dec7f67`.

Local runs at 37900d4 (each log starts with `sha=37900d4… dirty=0` and ends with `rc=0`):

| Command | Log sha256 |
| --- | --- |
| `make test-platform-versions` | `0e77fb740112f3903c0039f33cc8f715cbd01b7c4183fb103deeaecfb10b006e` |
| `make test-platform-tree` (334 passed, 100%) | `f6e7ced60cf7efefc53d49b3932f2554501e2252eb3a305f62f25a1e75fad08d` |
| `make test-maintainability` | `fc2f52470509e9dfa1c9c59f3ebc26085185881dda0fd36c981b3d90497a067b` |
| `make test-unit test-integration test-policy test-coverage` (7331 passed, 3 skipped / 167 / 249; 100% total) | `e854417e832240bc1db4983783dd7c836896bdf7412000cca34a4e46a58c3758` |

### Evidence at 9d120ab (G7-1)

9d120ab adds `kubeconform` to the PV009 test only. Local runs (each log starts with `sha=9d120ab… dirty=0` and ends with `rc=0`):

| Command | Log sha256 |
| --- | --- |
| `make test-repo-hygiene` | `32d538a0aef26000b59f18dddef41e442c764ac56330d19558c9ed9f44ba0b3c` |
| `make test-dependency-hygiene` | `77bd47b6f081b77711b96c08a500d0296d6541405209d4bdbca2711700321afb` |
| `make test-guardrails-unprivileged` | `9c37115bc1a0006188f1ac051186fadde9255c3a21feb5193ce80782242dd0d6` |
| `make test-platform-versions` | `78a0f9271daac708b6f425d55d91662b8851d42f0d74d39afe51c6bb68328a66` |
| `make test-unit` (7332 passed, 3 skipped) | `e7090faa42598dcf4a91c64fb9562e572c94d4a93752632e4f41c13b3bc0381c` |

### Evidence at fec5f82

All 35 PR checks pass, CodeRabbit shows `skipping` (`gate6-fec5f82/ci-pr-checks.txt`, sha256 `a659a656e61a2b4e940d34bbe04a72e9df92f224d61c171075b2bf867557846e`): Mutation 9m27s, Coverage 5m49s, Argo CD e2e k3d 5m8s and kind 4m27s. Platform CI run 50610604271 (`gate6-fec5f82/platform-ci-run.json`, sha256 `98cd4204056067af974f49c0ef62f3a8c522baf04452120e4b1dfb58258a82b7`): headSha fec5f82, conclusion success, all three jobs successful. Only the e2e job results were captured at fec5f82; the e2e log content (run 2 changed nothing, Synced/Healthy, four rejections) comes from the 37900d4 logs above, and the only code change since 37900d4 is one unit-test parameter.

### Decisions and owner items

- `bootstrap` dry-runs the AppProjects when their CRD exists and the root Application when its CRD exists; it skips both when namespace `argocd` is absent or neither CRD exists, since nothing can conflict yet.
- `platform/` gets no deployment stack in `deployment_scopes.py`; CODEOWNERS and `GOVERNANCE_PATH_GLOBS` cover it.
- Owner item: the `Infrastructure Promotion Scope` workflow (`pull_request_target`) ends in `startup_failure` on every head; it is not a PR check and needs the `governance-evidence` environment and its GitHub App key, which agents may not change.
- Final review gate iteration 5 (the last allowed) returned FR/NFR CONDITIONAL. That is now settled by the post-merge gate above, which the owner authorised as a separate loop.

Generated state (`attempts.json`, `attempts.lock`, `initialization-evidence-*`) is never committed.
