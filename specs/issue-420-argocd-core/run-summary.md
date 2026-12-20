# run-summary: issue-420-argocd-core (S4.2)

Updated: 2026-12-18. Source: branch `claude/s4-2-argocd-core-b81dba`, based on `origin/main` at 84a326c (S4.1 merged).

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
- do-sdlc-review: 1/5 reserved and started, owner `claude-session-420-argocd-core`, key `[issue-420,do-sdlc-review,caller,target-1,<no-environment>]`.
- do-sdlc-qa: 1/5, finished PASSED at 39aa43a.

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
| 3 | 7cba69d | CONDITIONAL: no failing requirement; G3-1 Low evidence gap (CI run for the head not inspectable), G3-2 run-summary rows, G3-3 Info QA transcription, G3-4 Low FR-9 flag wording | PASS: 0 findings | G3-1 CI evidence saved to the QA evidence dir; G3-2/G3-4 in this commit; G3-3 evidence.md corrected |

Generated state (`attempts.json`, `attempts.lock`, `initialization-evidence-*`) is never committed.
