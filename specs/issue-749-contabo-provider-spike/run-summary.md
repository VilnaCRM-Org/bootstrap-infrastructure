# Run summary: S38.1 Contabo provider spike and guards (issue 749)

- Issue: VilnaCRM-Org/bootstrap-infrastructure#749. Branch `claude/749-contabo-provider-66e6c0`. Base source SHA 94ab8123c53c5f99385299057af49438b91511d6.
- Command: `/devops-sdlc:do-sdlc`. Plugin root `DEVOPS_PLUGIN_ROOT=/home/kravtsov/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0` (cache copy of marketplace commit 41858fdfc00913ceb585e0374496715be92c8d54). Manifest and helper hashes equal the marketplace commit blobs: plugin.json 44602cf5…, devops.py 0ea3a8d6…, agent_cli.py 4aa187fc…, automation_coverage.py 128ce6df…. `TRUSTED_PYTHON=/usr/bin/python3` (host system interpreter, outside the checkout; authority: this session's host, no PATH lookup). Provenance reported by the coordinating session (local_ce30690e): the same four hashes and `TRUSTED_PYTHON=/usr/bin/python3` were fetched and hashed from VilnaCRM-Org/claude-plugins@e65e76096112f9fb1226dddb3302a7ed341efdbe; it relays that the owner wrote "I approve these values" in its session. Recorded as relayed by that session, not independently observed here; this session's own check matched the marketplace commit blobs and the installed files.
- Task path: `specs/issue-749-contabo-provider-spike/` (AGENTS.md names `specs/<issue-or-feature-slug>/`, which takes precedence over the plugin's dated slug).
- Profile: `.claude/devops-sdlc.json` (git-excluded, sha256 948d077d…), target `bootstrap`, `stack_type: pulumi`, no environment; ledger environment is `<no-environment>` because the plugin environment model needs an AWS account and this task must not touch AWS. Live Contabo work runs in the repository's own `workflow_dispatch` workflow, not through the plugin preview helper.
- Backend: `agent_cli.py detect --backend auto --prefer claude` returned READY, claude, 2.1.280 (Claude Code). `fallback_reason: none`. `bmalph` present at ~/.local/bin; driver mapping `bmalph run --driver claude-code` (unexecuted; see implementation stage). No explicit model supplied (`requested_model: null`).
- Ledger: adjacent `attempts.json`, identity `["issue-749-contabo-provider-spike","<stage>","caller","bootstrap","<no-environment>"]`, owner `claude-session-local_ce30690e-749`. Initialization evidence `initialization-evidence-5d557725…json`. The reference package is copied to a 0700 directory outside the checkout and byte-equal to the plugin source.
- stage: do-sdlc 1/5 (attempt started, token ce64c3aa…).

## Acceptance checklist

| # | Requirement source | Action / target | Expected | Required check | Status | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| A1 | Issue AC1, T38.1.1 | Try each of the five problems on scratch servers | Result and guard recorded in `docs/spikes/contabo-provider.md` | Live run evidence per problem | PENDING | |
| A2 | Issue AC2 | Provider version bump | Pin guard fails until the record is re-read and signed | Unit tests plus a negative run | PENDING | |
| A3 | Issue AC3 | `userData` / `imageId` change on a scratch server | Record states replace or reinstall; `ignoreChanges` confirmed or replaced by a guard | Live preview and apply evidence | PENDING | |
| A4 | T38.1.2, verification | `scripts/contabo_preapply_guard.py` | 100 percent branch coverage | `make test-coverage` | PENDING | |
| A5 | Owner purchase rule | At most 4 servers, plan product only, cost stated before the first order | Statement in session and PR | PR body | PENDING | |
| A6 | Owner rule | Every created server torn down and cancelled | No server left running; cancellation recorded | API listing after run | PENDING | |
| A7 | Task | Workflow `workflow_dispatch` only, dispatch guard first, re-run condition on each job | Matches `docs/dispatch-guards.md` of PR 779 | Inspection | PENDING | |
| A8 | Task | PR finished: checks green, threads resolved, CodeRabbit approved | | `gh pr checks`, threads | PENDING | |

## Stage log

| Stage | Status | Evidence |
| --- | --- | --- |
| Plan | slice documents written; independent readiness pending | `research.md`, `brief.md`, `prd.md`, `architecture.md`, `epics-stories.md` (org bundle in `specs/issue-307-k8s-native-platform/` is the parent plan) |

| Plan gate | PASSED (`readiness.md`, do-sdlc-plan 1/5 closed PASSED) | independent Opus gate, READY on third read |
| Implement | PASSED after 3 attempts (do-sdlc-implement 3/5 closed PASSED) | Ran in attested Coder CE sandbox `s38-1-contabo` (attestation sha256 d74b5ef2…); host re-verified: 194 contabo unit tests, 100% line and branch coverage on both scripts, ruff, yamllint, deptry, tests/pulumi green. tests/unit has one unrelated date-based failure (well-architected evidence older than 30 days). actionlint only flags the missing `dispatch-guard.yml` from PR 779. |
| Review | round 1 FAILED, round 2 FAILED, fixes applied in attempt 3 (do-sdlc-review 2/5, both closed FAILED) | `fr-nfr-reviewer` round 2 PASS static; `security-reviewer` round 2 findings H1 (secrets scope docs), M1, L1, L2 all fixed in attempt 3. A third review pass is still owed after PR review feedback. |
| QA | PENDING | Live Contabo run not executed: the owner must first see product, count, region and monthly total including VAT, and approve the `test` environment gate of the live job. No server was ordered. |
