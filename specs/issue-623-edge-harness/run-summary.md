# Run summary: issue #623 (S26.1 k3d edge harness)

- Task: VilnaCRM-Org/bootstrap-infrastructure#623; branch `claude/623-edge-harness-efe9e8`; source SHA at start `94ab8123c53c5f99385299057af49438b91511d6`.
- Plugin root: `/home/kravtsov/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0` (installed commit e65e760). `TRUSTED_PYTHON=/usr/bin/python3`.
- Authority for the helper hashes: the user's chat instruction "Fix it and run anyway the plugin" (2026-12-17); hashes are those of the installed cache files (manifest 44602cf5…0564, devops.py 0ea3a8d6…c248, agent_cli.py 4aa187fc…81f6, automation_coverage.py 128ce6df…c3). A simplified four-file hash check (not the guide's fixed reader) returned VERIFIED; this deviation is recorded.
- Profile: `.claude/devops-sdlc.json` (local, git-excluded, copied from a sibling worktree), `validate-profile` VALID, target `target-1` (pulumi, root `.`), no environment.
- Backend: claude (this session), no CLI fallback used.
- Ledger: canonical `attempts.json` in this directory; caller driver and hash-bound `ledger_reference/` copy in `/home/kravtsov/.config/Claude/side-session-notes/local_ce30690e-5c90-46b8-aed0-2f33a1fbee86/ledger-623/` (hashes in `ledger-hashes.txt`; two-process flock probe `probe.txt` sha256 444133369172683de4ba114c705dd039b7c4539bf716315cddd8aa3163ff0754). Host write isolation is same-user read-only mode only (recorded limitation).
- bmalph: present (`bmalph --help` OK); `_bmad` and `.ralph` not initialised; planning used the plugin's BMAD skill artifacts directly (no BMALPH init, nothing vendored).

## Stages

| Stage | Status | Attempts (copied from attempts.json) | Evidence |
| --- | --- | --- | --- |
| plan | PASSED | plan 1/5, key ["issue-623","plan","caller","target-1","<no-environment>"] | research.md, brief.md, prd.md, architecture.md, epics-stories.md, readiness.md |
cfe46301c915697ec9ee9ad5bde566e0de800317d9a2f3b34217998ca057ffac  architecture.md
617f941d4a99a29ee5e8afe74bacb39047550ec292d50e215015a3bc2b0504a9  brief.md
7470524acd6ad7d48b229187b8835c65aa65bacdb3ac66a9fd283c0a1044751c  epics-stories.md
f07220df30d87484984492378e9950b0527a21ddc766e80cdf82a35410943156  prd.md
4ad7c2f59c552a6c12ebd2bce1e2836ce60b9844013b3341984cd96ab8e141e3  readiness.md
4f634ffc77889933e30f242a190fe2c95e26874699b75a40933b4dce35fd6aaf  research.md
4206b12314688f092c181cf3517733534c30ffdd88d5680165a61979f9671e92  run-summary.md

| implement | PASSED (local) | implement 1/5, key ["issue-623","implement","caller","target-1","<no-environment>"] | see below |

### Implement record
- Implementer: `devops-sdlc:infrastructure-implementer` (Sonnet) twice, under the caller's recorded attestation (worktree, SHA 94ab8123…, assigned paths, allowed argv). BMALPH/Ralph (`bmalph implement/run`) was NOT launched: it would create `_bmad/` and `.ralph/` state that AGENTS.md forbids committing, and the loop cannot safely drive k3d/Docker on the shared 4-core host. Recorded deviation; the parent (caller) delegated stories directly.
- Files: tests/k3d/edge-spike/**, scripts/k8s_edge_spike.py, scripts/_k8s_edge_spike_*.py, tests/unit/{edge_spike_fakes,test_edge_spike_*}.py, tests/pulumi/test_edge_spike_workflow.py, .github/workflows/k8s-edge-spike.yml, docs/edge-spike.md, small additive edits to Makefile, pyproject.toml, docs/README.md, docs/testing.md, tests/unit/make_targets.bats, tests/pulumi/test_quality_contracts.py, scripts/deployment_scopes.py (+test: classifies the new files as validation-only, required by the scope check).
- Tests: host `pytest tests/unit` with `--cov=./scripts --cov=./pulumi --cov-branch`: 6431 passed, 1 failed, coverage TOTAL 100% (16030 stmts, 4020 branches, 0 miss). The failure `test_well_architected_evidence_data::test_selected_question_data_is_consistent_without_claiming_acceptance` is date-based (framework verification older than 30 days) and unrelated to this change.

| review | FAILED (loop-back) | review 1/5, key ["issue-623","review","caller","target-1","<no-environment>"] | audit REFUTED, fr-nfr CHANGES REQUIRED, security PASS (minor) |
| implement | in progress | implement 2/5 (loop-back from review) | fix batch |

## Stage results (final)

| Stage | Status | Attempts (from attempts.json) | Evidence |
| --- | --- | --- | --- |
| plan | PASSED | plan 1/5 | readiness.md |
| implement | PASSED | implement 3/5 (loop-backs from review 1 and 2) | commits 093f5c4, 2524e8c, bfba423 |
| review | PASSED | review 3/5 | audit CONFIRMED, security PASS, FR/NFR PASS on code and evidence; N1 evidence pending the CI strict run |
| qa | PASSED | qa 1/5 | independent live run at bfba423 (dirty=false), edge verdict pass, 505 tests, 100% edge coverage |
| finish-pr | in progress | finish-pr 1/5 | PR link below |

QA weak spots, accepted as non-blocking: H4 evidence lists two summary lines, not each forged header variant (exercised in the helper, unit-tested); H2 abort evidence does not print the HTTPRoute canary weight (checked in the verdict logic); H7a evidence embeds raw response bytes (pod name and cluster IP only).

Automation inventory (frozen before execution; each row one operation task): plan, implement, review, qa and finish-pr stages of this repository/target-1/no-environment, plus live harness run. Denominator 6, numerator 5 completed end to end with observed evidence at this point; finish-pr pending.

## Naming and scope dependency (attempt 4)

The harness modules, the CLI and the workflow file use the `k8s_edge_spike` naming (`scripts/k8s_edge_spike.py`, `scripts/_k8s_edge_spike_*.py`, `.github/workflows/k8s-edge-spike.yml`); the workflow display name `Edge Spike (k3d)`, the make targets and `tests/k3d/edge-spike/` are unchanged. `scripts/deployment_scopes.py` and its test are reverted to `main`: PR #779 owns the scope mapping, and the scope check for the new names is covered by #779's k8s class. #780 therefore depends on #779 merging first; this change adds no harness paths to `VALIDATION_ONLY_FILES`.

## Plugin provenance

Preflight values (TRUSTED_PYTHON=/usr/bin/python3, Python 3.14.4, and the sha256 of plugin.json, devops.py, agent_cli.py and automation_coverage.py) were verified against VilnaCRM-Org/claude-plugins@e65e760 by the coordinating session. They equal the hashes this run used from the installed cache, which supersedes the earlier cache-only check recorded as a deviation.
