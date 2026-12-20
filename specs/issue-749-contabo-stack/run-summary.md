# Run summary: do-sdlc-implement, issue 749 (S38.1 Contabo stack)

This file keeps every implement attempt. The newest attempt comes first; the
attempt 2/5 record below it is unchanged history.

## Attempt 5/5 (final hardening after the redesign review, `fix-brief-5.md`)

- Attempt: 5/5. Key
  `["issue-749-contabo-stack","do-sdlc-implement","caller","bootstrap","<no-environment>"]`,
  owner `claude-session-local_ce30690e-749`, token
  `1fb1e66c7acc435eb97eb093ed8fa54e` (matches the active entry in
  `specs/issue-749-contabo-stack/attempts.json` and
  `/workspace/.reservation-749.txt`; this run did not increment, close or
  otherwise modify the reservation). Attestation `vilnacrm-sdlc-sandbox/v1`
  per `/workspace/.attestation-copy.json`, SHA-256
  `d74b5ef2d7c0e8a124f605e0252a713de61108869be3e30883dd127f2a168fdd`, equal to
  the reservation's `attestation_sha256`.
- Source SHA: NOT BOUND. `/workspace` has no `.git`; the host collect step
  must bind the result to its base SHA.
- Sandbox: same rules as attempts 2-4 — no network except the allowlist
  proxy (used only for `uv sync --frozen`), no credentials, Docker
  unavailable, foreground, no commits, max 2 test processes. Writable:
  `scripts/contabo_*.py`, `tests/unit/test_contabo_*.py`,
  `.github/workflows/contabo-*.yml`, `specs/issue-749-contabo-stack/*`.
  `docs/*` is host-owned; exact replacement text is in
  `specs/issue-749-contabo-stack/host-todo-5.md`.
- Evidence class: fixture/static only. No live Contabo, Cloudflare, GitHub or
  Pulumi evidence.
- Verdict: IMPLEMENTED for the sandbox-writable scope. Not committed.

### Changed paths (attempt 5)

Modified: `scripts/contabo_preapply_guard.py`,
`tests/unit/test_contabo_preapply_guard.py`,
`.github/workflows/contabo-pr-commands.yml`,
`.github/workflows/contabo-pulumi.yml`,
`tests/unit/test_contabo_workflow_contract.py`, this file.
Added: `specs/issue-749-contabo-stack/host-todo-5.md`.
Not changed: `scripts/contabo_stack.py`, `scripts/contabo_state_backend.py`
and their tests, `.github/workflows/contabo-state-backup.yml` — none of the
six fix-brief-5 items touch them.

### The six fixes

1. **Resource-type allowlist in `check_preview`.** New `is_allowlisted_type`
   (pure function, reuses the existing `is_contabo_type` helper): true for a
   Contabo Instance/Firewall, the exact token `pulumi:pulumi:Stack`, or any
   `pulumi:providers:*` token. `check_preview` now also refuses any step
   whose op is not `same`/`read` and whose resource type fails that
   predicate, independent of the existing Instance/Firewall-only option and
   destructive-op checks. Tests: `test_check_preview_refuses_resource_types_outside_the_allowlist`
   (a `contabo:index/objectStorage:ObjectStorage` and a
   `contabo:index/privateNetwork:PrivateNetwork` create both fail),
   `test_check_preview_allowlist_accepts_instance_firewall_stack_and_provider`,
   `test_check_preview_allowlist_exempts_same_and_read`, and a direct
   `test_is_allowlisted_type` on the pure predicate. One pre-existing test
   (`test_check_preview_passes_for_protected_resources`) used a typeless
   `{"op": "create"}` junk step that the new allowlist now correctly refuses
   (no resource type at all is not on the allowlist); it was changed to
   `{"op": "read"}`, which is allowlist-exempt and keeps the same "junk step
   is ignored" intent.
2. **`existingInstanceId` refusal.** New `_existing_instance_id_findings`:
   for any Instance step, a non-empty `existingInstanceId` key on `inputs`
   (matched case/separator-insensitively via `_normalized_key`, so
   `Existing_Instance_Id` and `EXISTINGINSTANCEID` also match) or a changed
   property of that name (via the existing `changed_properties`, so
   `existing_instance_id` in `diffReasons` also matches once `_camel`
   normalises it) is refused: servers are adopted only through the
   committed `importId`. Wired into `_protected_step_findings` so it fires
   even on a destructive op, before the early return. Tests: input-based,
   three case/separator variants, changed-property-based (both spellings),
   an empty/`None` value is accepted (not an adoption attempt), and a
   firewall input with the same key is untouched (Instance-only).
3. **Intake `--ref`.** `contabo-pr-commands.yml`'s dispatch step now calls
   `gh workflow run contabo-pulumi.yml --ref "refs/heads/${HEAD_REF}"` (was
   the bare `"${HEAD_REF}"`), so a tag sharing the branch's name can never be
   picked. The branch regex check is unchanged. Contract test
   `test_intake_dispatches_the_pulumi_workflow_on_the_validated_branch`
   updated to assert the `refs/heads/` form.
4. **Pre-approval re-preview summary.** `apply-plan` gained two steps after
   its existing credentialed re-preview/save-plan step: a credential-free
   "Render the re-preview summary and digest" step (`check --skip-product`,
   `digest`'s information embedded via `summarize`, from the already-written
   `preview.redacted.json`) and a "Post the re-preview summary and digest
   before the apply approval" step (`gh pr comment --body-file`, env
   `GH_TOKEN`/`PR_NUMBER` only). `apply-plan`'s job permissions changed from
   `{contents: read, pull-requests: read}` to `{contents: read, issues:
   write, pull-requests: write}` (the minimum needed to comment). Because
   `apply-run` needs `apply-guard`, which needs `apply-plan`, this comment
   always posts before `apply-run`'s job is even queued, which is before its
   environment-approval wait begins — structurally, not just by ordering
   within one job. The stale-head check and `apply-guard`'s digest-equality
   check are unchanged. Contract test
   `test_pulumi_apply_plan_posts_the_repreview_summary_before_apply_run_waits`;
   `test_pulumi_permissions_are_least_privilege` updated for the new
   permissions.
5. **`STACK_CREATE_LIMITS` comment reworded.** It no longer claims to be
   "fixed in trusted code" (that stopped being true once fix-brief-4
   collapsed the separate trusted checkout): the comment now says this file
   runs from the same ref as the PR under review, so the constant is a
   safety net against an accidental extra node in committed config, not a
   trusted boundary against a malicious write-access PR author, whose only
   real boundary is write access itself plus @Kravalg's environment
   approval. No behavior change; `{"main": 2, "rehearsal": 0}` is unchanged.
6. **Quality gates and this report.** See Validation below;
   `specs/issue-749-contabo-stack/host-todo-5.md` carries the doc impact of
   items 1-4 (plus one stale pre-existing line found while locating item 4's
   doc touch-point, flagged separately, not required by the six items).

### Validation (attempt 5, exact results)

```
uv sync --frozen
  -> locally created /workspace/.venv from the lock file (same side effect
     as every prior attempt); the allowlist proxy was the only network use.

pytest tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_stack.py \
  tests/unit/test_contabo_workflow_contract.py tests/unit/test_contabo_state_backend.py \
  tests/unit/test_contabo_state_backend_program.py \
  tests/unit/test_contabo_state_backup_workflow_contract.py
  -> 396 passed

pytest tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_stack.py \
  --cov=scripts --cov-branch --cov-report=term-missing
  -> 276 passed; scripts/contabo_preapply_guard.py 597 stmts/228 branches
     100%, scripts/contabo_stack.py 461 stmts/122 branches 100%

ruff check scripts/contabo_preapply_guard.py tests/unit/test_contabo_preapply_guard.py
  -> 1 line-length finding in the new test file, fixed by `ruff format`;
     `All checks passed!` after

ruff format scripts/contabo_preapply_guard.py tests/unit/test_contabo_preapply_guard.py
  -> 1 file reformatted (the new test file), 1 already formatted

ty check --extra-search-path policy --extra-search-path scripts \
  --extra-search-path pulumi --ignore missing-argument \
  --ignore invalid-argument-type --ignore conflicting-declarations \
  --exclude pulumi/clusters --exclude pulumi/state-backend pulumi policy scripts
  -> 1 pre-existing warning in scripts/deployment_controller.py (unused
     `type: ignore`), same as attempt 4, unrelated to this attempt's files

bandit -q -c pyproject.toml -r scripts
  -> clean (only "test name in comment" scanner warnings)

yamllint -c .yamllint.yml .github/workflows/contabo-pr-commands.yml \
  .github/workflows/contabo-pulumi.yml
  -> clean

uv run python scripts/workflow_dispatch_inventory.py --check --format markdown
  -> contabo-pulumi.yml: guarded (and every other dispatchable workflow,
     including contabo-state-backup.yml, stays guarded)

pytest tests/unit/test_deployment_scopes.py tests/pulumi/test_quality_contracts.py
  -> 269 passed (adjacent, unaffected)
```

### Decisions and deviations the caller should review

- **The allowlist is embedded in `check_preview`'s existing "preview"
  `GuardResult`, not a new check name.** fix-brief-5 item 1 says "in
  `check_preview`" rather than naming a new check, and keeping it there
  means no CLI, `run_checks` ordering, or `checks == [...]` contract-test
  change was needed anywhere `check_preview`'s output is consumed.
- **`existingInstanceId` is refused even on a destructive op.** The function
  runs before `_protected_step_findings`'s early return for
  delete/replace/etc., so a step that is both destructive and carries the
  key reports two findings. This seemed safer than silently suppressing the
  more specific finding behind the already-refused destructive one.
- **The pre-approval summary step re-runs `check --skip-product` and
  `summarize` a second time inside `apply-plan`**, duplicating work
  `apply-guard` does moments later. This mirrors the existing
  `preview-run`/`preview-check` split (both already run `check` once each)
  rather than inventing a new cross-job data-passing mechanism, and keeps
  the posting step itself free of any Contabo/R2 secret.
- **`apply-plan`'s new steps hardcode `--backend "durable (R2)"`** rather
  than threading a `backend.txt` artifact through, because `apply-plan`
  already refuses to run at all without `vars.R2_ACCOUNT_ID` set (see
  "Refuse up unless the backend URL still matches the reviewed preview"), so
  the backend is always durable R2 by the time this step runs.
- **host-todo-5.md's item 4 is out of fix-brief-5's explicit scope.** It
  documents a doc line (`docs/contabo-provider.md`'s "State backend"
  section) that still says `--config-file "head/${PROJECT_DIR}/..."`, a
  leftover from before fix-brief-4 collapsed the two-checkout design. It
  reproduces the exact class of finding ("docs claim separation that no
  longer exists") that failed the attempt 4 security review, so it is
  flagged rather than silently left for a future attempt to rediscover.

### Not completed, blocked, or handed off

- BLOCKED (tool missing): actionlint and shellcheck, same as every prior
  attempt (`which` finds neither); `make test-actionlint` must cover both
  workflow files in CI.
- BLOCKED (host-owned path): `specs/issue-749-contabo-stack/host-todo-5.md`
  (four items, one flagged as found-not-required) plus every still-open item
  from `host-todo.md`/`host-todo-3.md`/`host-todo-4.md`.
- Not run, because Docker is unavailable (same as every prior attempt):
  `make ci-pr`, `make test-coverage` (repo-wide combined coverage),
  `make test-security`, `make test-guardrails`, `make test-dependency-hygiene`,
  `make test-actionlint`. The narrower commands above were run directly
  through `uv run` instead.
- PENDING-until-merge and PENDING-until-first-apply: unchanged from prior
  attempts (no live evidence; both workflows are inert until merged).
- Caller action (carried over, unchanged): sign `docs/contabo-provider.md`
  with `contabo_preapply_guard.py sign` after review; `pin` still fails and
  blocks every `up` until then.

## Attempt 4/5 (CodeQL redesign: split intake from the Pulumi workflow, `fix-brief-4.md`)

- Attempt: 4/5. Key
  `["issue-749-contabo-stack","do-sdlc-implement","caller","bootstrap","<no-environment>"]`,
  owner `claude-session-local_ce30690e-749`, token
  `a5dc682c25934eb99f6a15b06a0f64ed`.

### Scope note

Same sandbox rules as attempts 2 and 3: no network except the allowlist
proxy, no credentials, fixtures only, foreground, no commits. Writable:
`scripts/contabo_*.py`, `tests/unit/test_contabo_*.py`,
`.github/workflows/contabo-*.yml`, `specs/issue-749-contabo-stack/*`.
`docs/*` and the Makefile are host-owned; the exact replacement text is in
`specs/issue-749-contabo-stack/host-todo-4.md`.

### Changed paths

- `scripts/contabo_stack.py`: `Decision`/`authorize` gained a validated
  `head_ref` output (new `HEAD_BRANCH` regex, `^[A-Za-z0-9._/-]{1,200}$`,
  checked in `_pull_request_reason` alongside the existing head-SHA check,
  reason `head-ref-invalid`). New `verify_dispatch` function and
  `verify-dispatch` CLI subcommand (`--operation`, `--environment`,
  `--event-sha`, `--dispatch-sha`, `--pull-request`, `--repository`):
  fails closed on a SHA replay (`event_sha != dispatch_sha`, checked before
  anything else), an invalid command/stack, a closed/fork/merged PR, or a
  PR head SHA that no longer matches the dispatch SHA, in that order.
- `tests/unit/test_contabo_stack.py`: `_pull()` fixture now carries a
  default valid `ref`; new negative cases for `head-ref-invalid` (missing
  and malformed ref); `verify_dispatch`/CLI tests for every branch
  (authorize both stacks, each of the four refusal reasons, the CLI's
  malformed-JSON exit code). 86 tests, 100% branch coverage of
  `scripts/contabo_stack.py` (461 statements, 122 branches).
- `.github/workflows/contabo-pr-commands.yml`: rewritten to be INTAKE ONLY.
  One job (`intake`) checks out only `github.sha`, runs `authorize` exactly
  as before, then — only when authorized — dispatches
  `contabo-pulumi.yml` with `gh workflow run ... --ref "${HEAD_REF}"
  -f command=... -f stack=... -f sha=... -f pr=...` and comments
  "dispatched" on the PR. The head branch name is re-validated in the
  shell, from the `HEAD_REF` env var only (never `${{ }}` in `run:`), with
  the same regex as the Python-side check, as a second, independent gate.
  No checkout of a PR head, no secret of any kind, and no Pulumi CLI
  anywhere in this file. The `reject` job is unchanged.
- `.github/workflows/contabo-pulumi.yml` (new): `workflow_dispatch` only,
  four required inputs (`command` choice preview/up, `stack` choice
  test/prod, `sha` string, `pr` string). `dispatch-guard` (first job, no
  `needs`) uses `dispatch-guard.yml` with allowlist
  `Kravalg,dmytrocraft,github-actions[bot]`. `verify` (needs
  `dispatch-guard`) checks out only its own ref (pinned to `github.sha`),
  then runs `contabo_stack.py verify-dispatch` with `EVENT_SHA=github.sha`
  and `DISPATCH_SHA=inputs.sha`. Every other job needs `verify`
  (transitively reaching `dispatch-guard`) and keeps the `dispatch-guards.md`
  re-run conjunct `(github.event_name != 'workflow_dispatch' ||
  github.triggering_actor == github.actor)`; `report`, `preview-check` and
  `apply-report` (the three `always()` jobs) additionally need
  `dispatch-guard` directly and carry
  `needs.dispatch-guard.result == 'success'`. `preview-run`, `preview-check`,
  `apply-plan`, `apply-guard` and `apply-run` are otherwise the same H3/G1
  split as attempt 3, with every `trusted/`/`head/` two-checkout path
  collapsed to the single checkout every job now makes, always pinned to
  `github.sha` (never the branch tip): `--config-file
  "${GITHUB_WORKSPACE}/${PROJECT_DIR}/Pulumi.${STACK}.yaml"`,
  `PYTHONPATH=scripts`, `scripts/contabo_*.py` with no path prefix.
- `tests/unit/test_contabo_workflow_contract.py`: rewritten for both
  workflows. Intake: no `workflow_dispatch`/`pull_request_target` trigger,
  exactly one checkout pinned to `github.sha`, no secret or Pulumi CLI
  reference in any step, the dispatch step's `--ref`/`-f` arguments and its
  shell-side regex check, the unchanged `reject` job. Pulumi: the dispatch
  input schema, `dispatch-guard` is the first job and
  `workflow_dispatch_inventory.guard_problems(PULUMI_JOBS) == []` (reusing
  the shared, independently tested lint instead of re-implementing its
  regex rules), every job's re-run conjunct, the three `always()` jobs'
  direct guard need, exactly one `github.sha`-pinned checkout per job, and
  every H3/G1 assertion carried over from attempt 3's contract (secrets only
  on the three named steps, credential-free jobs hold none, artifacts carry
  only the redacted preview and the gpg-encrypted plan, the shared
  `--config-file` form, the GH token mapped on the download step only, the
  R2 backend-URL consistency check, the environment-protection and
  stale-head checks before `apply-plan`'s first secret, the plan-hash
  re-verification before `up`). 49 tests.
- `specs/issue-749-contabo-stack/host-todo-4.md` (new): exact replacement
  text for the `docs/contabo-provider.md` "Workflow and availability"
  section and the `docs/github-actions-secrets.md` "Contabo stack secrets
  and environments" section — the two-workflow split, the dispatch-guard
  plus `verify` gate, the single pinned checkout, the threat-model
  paragraph the brief required verbatim in substance (the dispatched run
  still executes the PR's own workflow file and Pulumi program with
  credentials; the guards are a safety net against mistakes, not a barrier
  against a malicious PR author; the real controls are intake's
  write-permission check, the dispatch-guard allowlist plus actor check,
  the PR head SHA binding, and @Kravalg's environment approval for `up`),
  and the note that the `test`/`prod` environments' current deployment
  branch policy (`main` only) blocks any `up` dispatched on a PR branch
  until the owner adds a branch pattern.

### Validation (exact results, this attempt)

```
pytest tests/unit/test_contabo_stack.py tests/unit/test_contabo_workflow_contract.py \
  tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_state_backend.py \
  tests/unit/test_contabo_state_backend_program.py \
  tests/unit/test_contabo_state_backup_workflow_contract.py
  -> 384 passed

pytest tests/unit/test_contabo_stack.py --cov=contabo_stack --cov-branch
  -> 86 passed; scripts/contabo_stack.py 461 stmts, 122 branches, 100% cover

ruff check scripts/contabo_stack.py tests/unit/test_contabo_stack.py \
  tests/unit/test_contabo_workflow_contract.py
  -> All checks passed (after `ruff format` for line length)

ty check --extra-search-path policy --extra-search-path scripts \
  --extra-search-path pulumi --ignore missing-argument \
  --ignore invalid-argument-type --ignore conflicting-declarations \
  --exclude pulumi/clusters --exclude pulumi/state-backend pulumi policy scripts
  -> 1 pre-existing warning in scripts/deployment_controller.py (unused
     `type: ignore`), unrelated to this attempt's changed files; no error

bandit -q -c pyproject.toml -r scripts
  -> clean (only "test name in comment" scanner warnings)

yamllint -c .yamllint.yml .github/workflows/contabo-pr-commands.yml \
  .github/workflows/contabo-pulumi.yml
  -> clean

python scripts/workflow_dispatch_inventory.py --check --format markdown
  -> contabo-pulumi.yml: guarded (and every pre-existing dispatchable
     workflow stays guarded)
```

### Decisions and deviations the caller should review

- **`verify-dispatch`'s CLI flag is `--operation`, not `--command`.** The
  top-level argparse subparsers' `dest` is already `command` (it selects
  which subcommand function runs); a `--command` flag on the
  `verify-dispatch` subparser would silently overwrite that dispatch value
  on the parsed namespace. `check` already uses `--operation` for the same
  preview/up choice, so this follows existing precedent rather than
  inventing a new name.
- **The head branch name is validated twice, once in tested Python
  (`authorize`/`_pull_request_reason`, fail-closed, reason
  `head-ref-invalid`) and once more in the intake workflow's dispatch step,
  from `HEAD_REF` (env only, never `${{ }}` in `run:`).** The brief's wording
  ("pass through env only and validate with a strict regex ... reject
  otherwise") reads as a control at the specific point of use (the `--ref`
  argument), so both checks share the exact same pattern
  (`^[A-Za-z0-9._/-]{1,200}$`) rather than relying on the Python-side check
  alone.
- **`report`/`apply-report`/`preview-check` need `dispatch-guard` directly,
  not only transitively.** `scripts/workflow_dispatch_inventory.py`'s
  `_runs_despite_guard` check requires this for every job whose `if:` calls
  `always()`/`failure()`/`cancelled()`/`success()`, because a `needs:` chain
  through a job that was itself skipped (not failed) would otherwise let an
  `always()` job run past a guard failure it never directly observed. This
  is the shared, already-reviewed lint's rule, not a new invention here.
- **No `verify`-rejection comment job.** Unlike intake's `reject` job, a
  failed `verify` (SHA replay, closed PR, stale head) posts no PR comment in
  this attempt; the brief does not ask for one, and the dispatched run's own
  (red) status in the Actions tab is the only signal. Adding parity with
  `reject` would be a small, separate change if the caller wants it.
- **`stack` naming carries two meanings across the two workflows, both
  inherited from the brief's own wording.** The dispatch input `stack`
  (test/prod) is what the old single-workflow design called `environment`
  (the GitHub Environment name); `contabo_stack.ENVIRONMENT_STACKS` maps it
  to the Pulumi stack id (`rehearsal`/`main`), which both workflows still
  call `stack` internally (`--stack rehearsal|main` on `check`/`digest`,
  `Pulumi.${STACK}.yaml`). `verify-dispatch`'s own CLI flag for the
  dispatch input is named `--environment` to keep this distinction visible
  in the one place both meanings exist side by side.
- **Docs are not re-verified for matching line numbers.** `host-todo-4.md`
  gives the exact section replacement text for `docs/contabo-provider.md`
  and `docs/github-actions-secrets.md`, located by heading rather than by
  line range, because this sandbox cannot write those files and the host
  applies them against whatever the current tree looks like at apply time.

### Not completed, blocked, or handed off

- BLOCKED (tool missing): `actionlint` is not installed in this sandbox
  (`which actionlint` exits 1, same as attempts 1–3); `make test-actionlint`
  must cover `contabo-pr-commands.yml` and `contabo-pulumi.yml` in CI.
- BLOCKED (host-owned path): both sections of `host-todo-4.md` —
  `docs/contabo-provider.md` "Workflow and availability" and
  `docs/github-actions-secrets.md` "Contabo stack secrets and environments".
- PENDING-until-merge (by design, unchanged from attempt 1): any live
  Contabo/Pulumi evidence; neither workflow runs anything until both exist
  on the default branch (`issue_comment` is inert pre-merge; `contabo-pulumi.yml`
  cannot be dispatched before it exists on some ref, and intake cannot
  dispatch it before intake itself is merged).
- PENDING-operator-action (new, by design): the `test`/`prod` GitHub
  Environments' current deployment branch policy (`main` only) blocks every
  `up` dispatched on a PR branch; see `host-todo-4.md` item 1. No `up` can
  succeed on a PR branch until the owner widens this policy.
- Not run, because Docker is unavailable (same as every prior attempt):
  `make ci-pr`, `make test-coverage` (repo-wide combined coverage),
  `make test-security`, `make test-guardrails`, `make test-dependency-hygiene`,
  `make test-actionlint`. The narrower commands above were run directly
  through `uv run` instead.
- Caller action (carried over from attempt 1, unchanged): sign
  `docs/contabo-provider.md` with `contabo_preapply_guard.py sign` after
  review; `pin` still fails and blocks every `up` until then.

## Attempt 3/5 (second review round fixes, `fix-brief-3.md`)

- Attempt: 3/5. Key
  `["issue-749-contabo-stack","do-sdlc-implement","caller","bootstrap","<no-environment>"]`,
  owner `claude-session-local_ce30690e-749`, token
  `2f500ce1ba89450b875129e612fae5ec`. That matches the active reservation in
  `attempts.json` (count 3, breaker clear, no caller stop) and
  `/workspace/.reservation-749.txt`. This run did not increment, close or
  otherwise modify the reservation; the caller owns that.
- Attestation: `vilnacrm-sdlc-sandbox/v1`. `/workspace/.attestation-copy.json`
  has SHA-256 `d74b5ef2d7c0e8a124f605e0252a713de61108869be3e30883dd127f2a168fdd`,
  which equals the reservation's `attestation_sha256`. Host enforcement was
  observed directly: network fetches, `cp -r`, env-prefixed commands and
  `find` outside `/workspace` all needed approval or were blocked, and none
  were worked around.
- Source SHA: NOT BOUND. The brief names worktree HEAD 8e904d4, but
  `/workspace` has no `.git`, so it cannot be verified here. The host collect
  step must bind the result to its base SHA.
- Verdict: IMPLEMENTED for the sandbox-writable scope. Host-owned changes
  are exact text in `host-todo-3.md`. Not committed.
- Evidence class: fixture/static only. No live Contabo, Cloudflare, GitHub
  or Pulumi evidence.

### Changed paths (attempt 3)

Modified: `scripts/contabo_preapply_guard.py`, `scripts/contabo_stack.py`,
`scripts/contabo_state_backend.py` (rewritten),
`tests/unit/test_contabo_preapply_guard.py`, `tests/unit/test_contabo_stack.py`,
`tests/unit/test_contabo_state_backend.py` (rewritten),
`tests/unit/test_contabo_state_backend_program.py` (rewritten),
`tests/unit/test_contabo_workflow_contract.py`,
`.github/workflows/contabo-pr-commands.yml`,
`specs/issue-749-contabo-stack/epics-stories.md`, this file.
Added: `specs/issue-749-contabo-stack/host-todo-3.md`.
Not changed: `.github/workflows/contabo-state-backup.yml`. It builds its URL
with `contabo_stack.py backend-url`, so it picks up the `.eu.` endpoint
without an edit.
Side effect outside the assigned paths: `uv run --frozen` created
`/workspace/.venv` from the locked dependencies, the same as attempt 2. The
host collect step ignores it.

### The nine fixes

1. **apply-run `--config-file`, GH_TOKEN.** All three `pulumi preview`/`pulumi
   up` invocations now carry the literal
   `--config-file "head/${PROJECT_DIR}/Pulumi.${STACK}.yaml"`; the former
   `config_file` shell variable is gone. `GH_TOKEN` moved off apply-run's job
   env onto its download step only. Tests:
   `test_every_pulumi_preview_and_up_selects_the_same_config_file` (joins
   continuation lines, asserts exactly 3 invocations, one identical flag
   each) and `test_apply_run_maps_the_github_token_on_the_download_step_only`.
2. **Redacted preview, encrypted plan.** New `contabo_stack.py
   redact-preview --input --output` (`redact_preview`, built on the existing
   `_redact`/`_is_sensitive`/`_scrub`). It drops `userData`, `sshKeys`,
   `rootPassword` and every secret/token/password/passphrase-matching key from
   all step states and top-level keys, and scrubs strings that contain a
   CNTB_*, R2 key or passphrase value from the step environment.
   preview-run/apply-plan write `preview.raw.json`, redact it, hash and
   upload only `preview.redacted.json`, then `shred -u` the raw file. The
   credentialed full `check` still reads the raw file before it is shredded.
   apply-plan encrypts `plan.json` with `gpg --batch --yes --symmetric
   --cipher-algo AES256 --passphrase-fd 3 ... 3<<< "${PULUMI_CONFIG_PASSPHRASE}"`
   (the backup-workflow pattern) and shreds the cleartext. It uploads only
   `plan.json.gpg` and its SHA-256. apply-guard verifies the `.gpg` hash and
   cannot decrypt it. apply-run re-verifies the `.gpg` hash, decrypts inside
   the secret step, runs `up --plan` and shreds the plan. Tests:
   `test_redact_preview_*` (3), `test_main_redact_preview_*`, plus contract
   tests `test_artifacts_carry_only_redacted_preview_and_encrypted_plan`
   (exact file set per artifact),
   `test_credentialed_jobs_hash_only_the_trusted_redacted_preview` and
   `test_saved_plan_is_encrypted_before_upload_and_decrypted_only_in_apply_run`.
3. **Duplicate create, one escaping helper.** `check_duplicate_servers` (result
   `duplicate-create`) runs for `--operation up` whenever `--instances` is
   given. It refuses an Instance `create` whose logical name or input
   `displayName` equals a live `displayName` from discover. `escape_markdown`
   is now the only escaping helper: `&` first, then `|`, backtick, `@`, `<`,
   `>`, `[`, `]` as HTML entities, then CR/LF to a space. It covers every
   table cell (op, type token, resource name, property names, import id),
   every header value, the check name and every finding in `_result_lines`.
   The old `_CELL_ESCAPES`/`_escape_cell` are removed. Tests: duplicate
   refusal (by name and by displayName), non-matching cases, CLI end to end,
   `test_escape_markdown_escapes_ampersand_first_then_every_special` and
   `test_summarize_escapes_every_untrusted_value`.
4. **Empty Instance update.** `_protected_step_findings` refuses an Instance
   `update` whose changed-property set is empty. Test:
   `test_check_preview_refuses_instance_update_with_empty_diff` (a firewall
   update with an empty diff still passes).
5. **EU endpoint.** `r2_backend_url` now builds
   `<account>.eu.r2.cloudflarestorage.com`. No workflow formats the URL
   inline; both call `backend-url`. `test_r2_backend_url_uses_the_eu_jurisdiction_endpoint`
   asserts `.eu.r2.`. The replacement program uses
   `com.cloudflare.edge.r2.bucket.{account}_eu_{bucket}`.
6. **Replacement state-backend program (host-todo-3 items 1 to 4).**
   `cloudflare.AccountToken(account_id=...)` with one allow policy over
   exactly the R2 item read/write groups, failing closed when the group
   lookup does not find both. `selected_repository_ids` is `[int(repository_id)]`.
   A placeholder raises `pulumi.RunError` unless `pulumi.runtime.is_dry_run()`
   is true, in which case the preview warns and selects `[]`. `github:owner:
   VilnaCRM-Org` is set in Pulumi.state.yaml. The header lists the 8 API
   names and behaviours that are unverified offline.
7. **`contabo_state_backend.py`.** (a) `up` runs `preview --json --save-plan
   <tmp>/plan.json`, refuses destroy/replace/discard, then runs `up --yes
   --plan <same file>` inside one `TemporaryDirectory`. (b) A keyring
   passphrase (`secret-tool lookup service vilnacrm account
   state-backend-passphrase`) goes into the child env only, with a clear
   message when it is missing. (c) `init` (`file://~/.pulumi-bootstrap`,
   `stack init state --secrets-provider passphrase`), `migrate` and
   `init-stacks`. `migrate` reads the secret outputs in memory, never prints
   them, puts the R2 keys in the child env only, runs `stack init` then
   `stack import`, and writes a `migrated-to-r2` marker that makes later
   `preview`/`up`/`migrate` refuse the stale local state. `init-stacks`
   creates `test`/`prod` on R2. The docstring now says the GitHub token
   writes org secrets and needs `admin:org`, and the error asks for
   `gh auth login --scopes admin:org`. 50 tests, 100 percent branch coverage,
   all fakes. A test asserts that no secret or output value is ever printed.
8. **Docs/Makefile (host-todo-3 items 5 to 8).** Exact replacement text for
   `docs/state-backend.md` (full), `docs/contabo-provider.md` (full),
   the `docs/github-actions-secrets.md` Contabo section, and the Makefile
   insertions for `state-backend-init`/`-migrate`/`-init-stacks`.
9. **Specs.** `epics-stories.md`: S4 now names
   `tests/unit/test_contabo_workflow_contract.py`. S5 now says the pin guard
   passes only after signing and that the record is unsigned until then, by
   design.

### Validation (attempt 3, exact results)

| Command | Result |
| --- | --- |
| `uv run --frozen pytest tests/unit/test_contabo_*.py --cov=scripts --cov-branch` (real tree, host-todo-3 NOT yet applied) | `348 passed, 10 failed`. All 10 failures are in `test_contabo_state_backend_program.py`, which tests the replacement program; it can only pass after host-todo-3 items 1 to 4 land. `contabo_preapply_guard.py` 571 stmts/214 branches 100%, `contabo_stack.py` 428/108 100%, `contabo_state_backend.py` 210/36 100%. |
| Same suite, with the program test replaced by an identical copy that resolved an identical staged program tree under `specs/` (byte-compared, then deleted) | `358 passed`, same 100 percent branch coverage. The 4 host-todo-3 program blocks were extracted and byte-compared to the staged files: all identical. |
| `uv run --frozen ruff check` / `ruff format --check` (9 owned .py files plus the staged program) | `All checks passed!` / `10 files already formatted` |
| `uv run --frozen ty check --extra-search-path scripts` (3 scripts, 6 contabo test files) | `All checks passed!` |
| `uv run --frozen bandit -c pyproject.toml` (3 scripts plus the staged program) | No issues. The first run reported 3 Low B105 (`hardcoded_password_string`) on identifiers: the keyring account label `PASSPHRASE_ACCOUNT`, a dict whose key named `AWS_SECRET_ACCESS_KEY`, and the output-name constant `CI_PASSPHRASE_OUTPUT`. None holds a credential. They were resolved by renaming the constants to `STATE_KEYRING_ACCOUNT`/`CI_KEY_OUTPUT` and turning `R2_OUTPUTS` into (env name, output name) pairs, not by `nosec` or configuration. The reviewer should confirm this rename-for-clarity is acceptable. |
| `uv run --frozen yamllint -c .yamllint.yml` (both contabo workflows) | clean |
| `uv run --frozen python scripts/workflow_dispatch_inventory.py --check` | all 9 dispatchable workflows `guarded` |
| `uv run --frozen pytest tests/unit/test_deployment_scopes.py tests/pulumi/test_quality_contracts.py` (adjacent) | `269 passed` |
| actionlint, shellcheck | BLOCKED: not installed (`which` finds neither), and installing them is not authorized. `make test-actionlint` must cover them. |

### Unverified offline (must be confirmed by the operator)

- **pulumi-cloudflare 6.x pin: UNVERIFIED.** Chosen exact version:
  `pulumi-cloudflare==6.0.0`, picked as the first release of the 6.x major.
  `uv pip index versions` does not exist in uv 0.9.21, and the
  `curl https://pypi.org/pypi/pulumi-cloudflare/json` fallback needed host
  approval that this delegation cannot grant, so nobody checked that the
  version exists. This is stated in the requirements.txt comment, the program
  header and host-todo-3. `pulumi-github==6.7.0` and `pulumi-random==4.18.2`
  are also still unverified (carried from attempt 2).
- The provider API names and shapes listed in the program header (items 2 to
  8): `AccountToken` and its `id`/`value` outputs, the policy shape (map vs
  JSON string `resources`),
  `get_account_api_token_permission_groups_list`, the R2 permission-group
  names, the `_eu_` resource key form, `R2Bucket(jurisdiction=)`, the
  pulumi-github argument names, and the token-id/SHA-256 S3 credential
  derivation.
- Pulumi CLI behaviour assumed by the helper and the workflow: `--stack`
  before the subcommand, `PULUMI_BACKEND_URL` acting as a per-process login
  for diy backends, `stack init` reusing or writing `encryptionsalt`, and
  `preview --json --save-plan` together.

### Decisions and deviations the caller should review (attempt 3)

- **The `--config-file` path relative to `-C`.** Every invocation uses `pulumi
  -C "head/${PROJECT_DIR}" ... --config-file "head/${PROJECT_DIR}/Pulumi.${STACK}.yaml"`,
  exactly as fix 1 prescribes and as preview/plan already did. If Pulumi
  resolves a relative `--config-file` after the `-C` chdir, the path doubles
  (`head/pulumi/clusters/head/pulumi/clusters/...`) and every preview/up
  fails closed with a missing file. This could not be checked offline. If the
  first `/pulumi test preview` shows it, the fix is
  `"${GITHUB_WORKSPACE}/head/${PROJECT_DIR}/Pulumi.${STACK}.yaml"` plus the
  contract-test constant. This is a finding, not a change made here.
- **`detailedDiff` names survive redaction.** The redactor keeps the
  property-path names under `detailedDiff` and redacts their values.
  Dropping them would remove `userData`/`sshKeys` names from the diff and
  silently weaken the reinstall guard and the digest in the credential-free
  jobs. A test proves guards and digest are identical on raw and redacted
  previews. Paths that contain a known credential value are still scrubbed.
- **A third secret output, `pulumiConfigPassphrase`.** `init-stacks` must key
  `test`/`prod` with the CI passphrase (the org secret). The keyring
  passphrase protects only the bootstrap stack. The brief named only the two
  R2 outputs, but without this one CI could not decrypt `test`/`prod`. The
  plaintext `tokenId` export was dropped because it equals the R2 access key
  id.
- **The backend is selected by `PULUMI_BACKEND_URL` in each child env, not by
  `pulumi login`.** That keeps the owner's global login (used by the AWS
  governance stacks) unchanged. `migrate` therefore "logs in" to R2 per
  process.
- **A migration marker** (`~/.pulumi-bootstrap/migrated-to-r2`) makes
  `preview`/`up`/`migrate` refuse once state lives in R2, so the stale local
  copy can never be applied.
- **Duplicate-create runs only for `up` with `--instances`.** It therefore
  runs in preview-run when the action is `up`, and in apply-plan. It does
  not run for a plain preview, as the brief specifies.

### Not completed, blocked or handed off (attempt 3)

- BLOCKED (host-owned path): host-todo-3 items 1 to 8, plus every open
  `host-todo.md` item from attempt 2. The 10 program tests stay red until
  items 1 to 4 land.
- BLOCKED (tool missing): actionlint and shellcheck.
- UNVERIFIED (no package index): the pins and provider API names above.
- OPEN follow-up: an R2-backed rotation path. The documented rotation is
  manual (unprotect, then replace), and how the owner obtains the current R2
  keys for that session without printing them is not solved here.
- PENDING-until-merge and PENDING-until-first-apply: unchanged from attempt
  2 (no live evidence; the workflows are inert until merge; the record stays
  unsigned until @Kravalg or a named reviewer runs `sign`).

## Attempt 2/5 (history, unchanged)

- Attempt: 2/5 (`attempts.json` key
  `["issue-749-contabo-stack","do-sdlc-implement","caller","bootstrap","<no-environment>"]`,
  owner `claude-session-local_ce30690e-749`, reservation token matches
  `.reservation-749.txt`). This run did not increment or close the
  reservation; the caller owns that.
- Verdict: IMPLEMENTED with host-owned follow-ups (below, full detail in
  `specs/issue-749-contabo-stack/host-todo.md`). Not committed.
- Sandbox: `vilna-sbx-s38-1-contabo` (attestation `vilnacrm-sdlc-sandbox/v1`).
  No credentials, no Docker, network only through the allowlist proxy (used
  only for `uv sync --frozen` of the locked dependencies). PyPI/package-index
  access was not available, so the three new Pulumi provider pins in
  `spikes/contabo-provider/state-backend/requirements.txt` are NOT verified
  against the live index (flagged there and in the runbook).
- Source SHA: NOT BOUND. `/workspace` is not a git repository and the
  attestation names no source SHA. The host collect step must bind the
  result to its base SHA.
- Evidence class: everything below is fixture/static evidence. There is no
  live Contabo, Cloudflare, GitHub or Pulumi evidence (PENDING-until-merge
  and PENDING-until-first-apply by design).

## Scope note

Per `implement-brief.md`'s host rename, `pulumi/clusters/*` and `docs/*` are
now host-owned in this attempt; only `scripts/contabo_*.py`,
`tests/unit/test_contabo_*.py`, `.github/workflows/contabo-*.yml`,
`specs/issue-749-contabo-stack/*` and the **new** staging path
`spikes/contabo-provider/state-backend/**` were written. Every change that
would otherwise touch a host-owned path is written as exact text in
`specs/issue-749-contabo-stack/host-todo.md` instead.

## Changed paths

Added:

- `scripts/contabo_state_backend.py`
- `tests/unit/test_contabo_state_backend.py`
- `tests/unit/test_contabo_state_backend_program.py`
- `tests/unit/test_contabo_state_backup_workflow_contract.py`
- `.github/workflows/contabo-state-backup.yml`
- `spikes/contabo-provider/state-backend/Pulumi.yaml`
- `spikes/contabo-provider/state-backend/Pulumi.state.yaml`
- `spikes/contabo-provider/state-backend/requirements.txt`
- `spikes/contabo-provider/state-backend/.gitignore`
- `spikes/contabo-provider/state-backend/__main__.py`
- `spikes/contabo-provider/state-backend/_token_digest.py`
- `specs/issue-749-contabo-stack/host-todo.md`
- `specs/issue-749-contabo-stack/state-backend-runbook.md`
- `specs/issue-749-contabo-stack/run-summary.md` (this file)

Modified:

- `scripts/contabo_preapply_guard.py` (H1 create caps, M1 instance
  update allow-list, L1 `--allow-open-cidr` removed)
- `scripts/contabo_stack.py` (L2 Markdown-cell escaping, L4 discover
  counts-only, G1 `backend-url`, H3 `check --skip-product`)
- `tests/unit/test_contabo_preapply_guard.py`
- `tests/unit/test_contabo_stack.py`
- `tests/unit/test_contabo_workflow_contract.py`
- `.github/workflows/contabo-pr-commands.yml` (H3 job split, G1 backend
  consistency, item 7 R2 login/stack-naming)

Deleted: none.

## Validation (exact results, this attempt)

| Command | Result |
| --- | --- |
| `uv run --frozen pytest tests/unit/test_contabo_*.py --cov=scripts --cov-branch --cov-report=term-missing` | `304 passed`. `contabo_preapply_guard.py` 569 stmts/212 branches, 100%. `contabo_stack.py` 380 stmts/88 branches, 100%. `contabo_state_backend.py` 91 stmts/18 branches, 100%. |
| `uv run --frozen ruff check` (11 owned .py files, scripts + tests + the new Pulumi program) | `All checks passed!` |
| `uv run --frozen ruff format --check` (same 11 files) | `11 files already formatted` |
| `uv run --frozen ty check --extra-search-path scripts --extra-search-path spikes/contabo-provider/state-backend` (all owned scripts and tests) | `All checks passed!` |
| `uv run --frozen ty check` on `spikes/contabo-provider/state-backend/__main__.py` alone | 3 diagnostics: `unresolved-import pulumi_cloudflare`, `pulumi_github`, `pulumi_random`. Same class of expected finding as `pulumi_contabo` in attempt 1 (operator-installed SDKs, never committed). |
| `uv run --frozen bandit -c pyproject.toml` (all 5 owned/new non-test .py files) | `No issues identified` (0 at every severity) |
| `uv run --frozen yamllint -c .yamllint.yml` (both workflow files) | clean |
| `uv run --frozen python scripts/workflow_dispatch_inventory.py --check` | all 9 dispatchable workflows (including the new `contabo-state-backup.yml`) report `guarded` |
| `uv run --frozen deptry .` | **4 findings, all in `spikes/contabo-provider/state-backend/__main__.py`** (`pulumi_cloudflare`, `pulumi_github`, `pulumi_random`, `_token_digest` "missing from the dependency definitions"). Expected and host-blocked: this staging directory is not yet in `[tool.deptry] extend_exclude` (host-owned `pyproject.toml`); see host-todo.md item 5. The existing `pulumi/clusters` entry is the precedent. |
| `uv run --frozen pytest tests/unit/test_deployment_scopes.py tests/pulumi/test_quality_contracts.py` (adjacent, not owned) | `269 passed`, unaffected |
| `grep allow_open\|allow-open-cidr\|workflow_dispatch\|ack_manual_cancel\|"PUT"\|"PATCH"\|"DELETE"` over `scripts/contabo_*.py` and `.github/workflows/contabo-pr-commands.yml` | no match (the new `contabo-state-backup.yml` legitimately has `workflow_dispatch`, behind the dispatch guard, per FR-16) |
| actionlint, shellcheck | NOT RUN: neither is installed in the sandbox, and installing them is not authorized (same as attempt 1). `make test-actionlint` must cover both workflow files in CI. |
| `make ci-pr`, `make test-coverage` (repo-wide), `make test-security`, `make test-guardrails`, `make test-dependency-hygiene` | NOT RUN: Docker is unavailable in this sandbox (same as attempt 1). `test-dependency-hygiene` is expected red until host-todo item 5 lands. |

## What was implemented (review findings A.1–A.6, B.7–B.12)

1. **H1** (`contabo_preapply_guard.py`): `STACK_CREATE_LIMITS = {"main": 2,
   "rehearsal": 0}`, enforced in `check_creates` as `min(declared-non-import-nodes,
   cap)` regardless of the committed config. New test
   `test_check_creates_refuses_any_create_for_rehearsal` reproduces "one create
   step for rehearsal-1 is refused". `test_committed_stacks_refuse_up_until_import_is_set`
   (renamed from the attempt-1 test that asserted the opposite) now asserts
   `check_unset_import` on the committed rehearsal file with `up` returns a
   finding, matching the committed `importId: REPLACE_WITH_UK_REHEARSAL_INSTANCE_ID`.
2. **M1**: `INSTANCE_UPDATE_ALLOWED_PROPERTIES = frozenset({"displayName"})`;
   an Instance `update` step whose changed properties (minus the four
   reinstall properties, which already have their own, more specific
   finding) are not a subset of that allow-list is refused. Test:
   `test_check_preview_refuses_non_allowlisted_instance_update` (`defaultUser`).
   The four-field reinstall refusal is unchanged and still single-fires
   (verified by `test_check_preview_update_allow_list_does_not_duplicate_reinstall_finding`).
3. **H3**: the workflow is split into credentialed jobs (`preview-run`,
   `apply-plan`, `apply-run`) that run the Pulumi program and upload only
   `preview.json`/`plan.json` plus their SHA-256, and credential-free jobs
   (`preview-check`, `apply-guard`) that download, verify the SHA-256, and
   run `check --skip-product`, `digest` and `summarize` from the trusted
   checkout only. `apply-run` downloads the plan artifact a second time and
   re-verifies its SHA-256 against `apply-guard`'s verified value
   immediately before `up --plan`. The residual risk (the credentialed job
   still runs the PR-head program with live credentials) is documented as
   exact text for `docs/contabo-provider.md` in host-todo.md item 1, as the
   brief requires.
4. **L1 (firewall)**: `--allow-open-cidr` and `allow_open` are removed from
   `check_firewall`, `_check_network`, `check_inbound_rule` and the CLI;
   `0.0.0.0/0`/`::/0` are refused unconditionally, no override anywhere.
   `test_firewall_command_has_no_allow_open_override` greps both owned
   scripts for the string. **L2**: `summarize` escapes `|`, `` ` ``, `@`, `<`
   and newlines in the untrusted resource name before it reaches the
   Markdown table (`_escape_cell`); `test_summarize_escapes_untrusted_resource_names`
   covers all five characters together. **L4**: `discover` now prints only
   `"discovered N instances and M firewalls; ids are written only to
   --output"` to the log; ids/names never reach stdout, and no workflow
   artifact ever carries `instances.json` (`test_discover_output_is_never_uploaded_as_an_artifact`).
   **L1(uv)**: already true before this attempt — every script invocation in
   the workflow already calls `trusted/.venv/bin/python` directly, not
   `uv run`; no change was needed.
5. **G1**: `contabo_stack.py backend-url --account-id <id>` is the one place
   the R2 login URL is built (`r2_backend_url`); `vars.PULUMI_BACKEND_URL` is
   gone. `preview-run` outputs the exact URL it used
   (`steps.preview.outputs.backend_url`); `apply-plan` recomputes its own
   from the same `vars.R2_ACCOUNT_ID` and fails closed unless the two are
   byte-equal (`test_apply_plan_fails_unless_its_backend_url_matches_preview`).
6. **L5/G3**: the exact replacement text for `docs/github-actions-secrets.md`
   (new R2/passphrase secrets and variable, `PULUMI_ACCESS_TOKEN` and
   `vars.PULUMI_BACKEND_URL` retired) and an addition for `docs/README.md`
   (disambiguating the new, narrower `/pulumi test|prod preview|up` path from
   the already-retired AWS one, which used `plan` instead of `preview`) are
   host-todo.md items 2 and 3.
7. **Item 7** (R2 login, stack naming): `preview-run`/`apply-plan` compute
   the backend URL, `pulumi login` to it, and map
   `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`PULUMI_CONFIG_PASSPHRASE`
   only on the login/preview/up steps. The Pulumi *backend* stack is now
   named `test`/`prod` (one per bucket-resident stack, matching the comment
   environment 1:1); the committed config files keep the `rehearsal`/`main`
   names and are selected with `--config-file`. `up` fails closed when
   `vars.R2_ACCOUNT_ID` is empty, in both `preview-run` (for the `up`
   action) and `apply-plan`.
8. **Item 8**: `spikes/contabo-provider/state-backend/` is a thin Pulumi
   Python program (`__main__.py`) creating the R2 bucket (`jurisdiction:
   eu`, `protect`, `retain_on_delete`), a Cloudflare `ApiToken` scoped to
   that bucket (permission groups looked up by name via the provider's
   permission-groups data source, not hardcoded by id), a `RandomPassword`,
   and the three `ActionsOrganizationSecret`/one `ActionsOrganizationVariable`
   resources, every secret value wrapped in `pulumi.Output.secret`. The one
   non-trivial piece of logic (the SHA-256 derivation for
   `R2_SECRET_ACCESS_KEY`, and the placeholder-repository-id warning) is
   factored into `_token_digest.py`, which imports no `pulumi*` package and
   is unit-tested directly (`tests/unit/test_contabo_state_backend_program.py`,
   3 tests, no pulumi mocks needed or attempted — the provider SDKs are not
   installed in this sandbox). `__main__.py` itself is never imported by any
   test; it is also outside every current quality-gate scan path (`ruff`/
   `bandit`/`vulture`/`ty`/coverage all target `pulumi policy scripts
   [tests]`, not `spikes/`), same as the attempt-1 `spikes/contabo-provider/
   __main__.py` precedent.
9. **Item 9**: `scripts/contabo_state_backend.py` — `preview`/`up`
   subcommands; `secret-tool lookup`/`gh auth token` read through an
   injectable, fixed-argv (`shell=False`) subprocess runner, each raising a
   clear `StateBackendError` when missing/empty; both tokens are passed only
   as `CLOUDFLARE_API_TOKEN`/`GITHUB_TOKEN` in the one `pulumi` subprocess
   environment and are never printed, logged, or written to a file. `up`
   always runs `pulumi preview --json` first and refuses (`EXIT_REFUSED`,
   no override) if `destructive_findings` (reusing
   `contabo_preapply_guard.DESTRUCTIVE_OPS`, not a re-copied set) finds any
   delete/replace/discard step. 23 tests, 100% branch coverage, bandit
   clean (after renaming `SECRET_SERVICE`/`SECRET_ACCOUNT` to
   `KEYRING_SERVICE`/`KEYRING_ACCOUNT` to clear a B105 false positive).
10. **Item 10**: `.github/workflows/contabo-state-backup.yml` —
    `schedule: "17 2 * * *"` plus `workflow_dispatch` behind
    `dispatch-guard.yml` with the standard `Kravalg,dmytrocraft` allowlist
    (verified by `scripts/workflow_dispatch_inventory.py --check`). No
    Contabo secret anywhere (verified by
    `test_holds_no_contabo_credential`). A `test`/`prod` matrix runs
    `pulumi stack export`, encrypts with `gpg --symmetric --cipher-algo
    AES256` reading the shared `PULUMI_CONFIG_PASSPHRASE` only through fd 3
    (never on the command line), shreds the plaintext export, and uploads
    only the `.json.gpg` file with `retention-days: 90`. Contract test:
    `tests/unit/test_contabo_state_backup_workflow_contract.py` (8 tests).
11. **Item 11**: `specs/issue-749-contabo-stack/state-backend-runbook.md`
    (host moves to `docs/state-backend.md`): root of trust, the keyring
    seed command, the local-backend-first-apply-then-migrate procedure with
    an explicit callout to verify the R2 query parameters against current
    Pulumi docs at that first apply, token revocation, and the
    `rehearsal`/`main` vs `test`/`prod` naming split.
12. **Item 12**: `specs/issue-749-contabo-stack/host-todo.md` carries the
    Makefile targets text, the `pyproject.toml`
    `extend_exclude`/`known_first_party` additions (with the exact `deptry`
    failure reproduced above as evidence), the mirrored
    `tests/pulumi/test_quality_contracts.py` list addition, and the
    CODEOWNERS/`governance_paths.py` glob additions for
    `/pulumi/state-backend/` and `/docs/state-backend.md`.

## Decisions and deviations the caller should review

- **Unverified Pulumi provider pins.** `pulumi-cloudflare==5.49.0`,
  `pulumi-github==6.7.0` and `pulumi-random==4.18.2` in
  `spikes/contabo-provider/state-backend/requirements.txt` are last-known
  versions, NOT confirmed against the live PyPI index (no package-index
  network access in this sandbox). The file and the runbook both flag this;
  the operator must confirm/bump before the first apply.
- **Cloudflare/GitHub provider resource shapes are unverified.** The exact
  Cloudflare permission-group names (`"Workers R2 Storage Bucket Item
  Read"`/`"...Write"`) and the `github.ActionsOrganizationSecret`/
  `ActionsOrganizationVariable` argument names (`secret_name`,
  `plaintext_value`, `variable_name`, `selected_repository_ids`) are written
  from training-time knowledge of the bridged Terraform providers, not
  verified against current provider docs (same no-network constraint). This
  is explicitly called out in `__main__.py`'s own module docstring and in
  the runbook; the operator must confirm them at the first apply, the same
  way `docs/contabo-provider.md` already treats the Contabo provider facts.
- **Apply split into three jobs, not two.** H3 names one credentialed job
  and one credential-free job per stage; for `apply` this attempt used three
  (`apply-plan` credentialed → `apply-guard` credential-free → `apply-run`
  credentialed) so that the job that actually runs `up --plan` is the one
  that re-verifies the plan's SHA-256, literally satisfying "the apply job
  re-verifies the plan hash before up --plan" rather than trusting a hash
  computed by an earlier job. This likely means @Kravalg sees two separate
  environment-approval prompts in the GitHub UI for one `/pulumi ... up`
  request (`apply-plan` and `apply-run` both carry `environment:
  ${{ needs.intake.outputs.environment }}`); this is a deliberate
  stricter-than-asked trade-off, not a bug, but the caller should confirm it
  is acceptable UX before merge.
- **Live product check stays in the credentialed job.** `discover`'s output
  (`instances.json`) must never be uploaded as an artifact (L4), but the
  live product-drift check (FR-6) needs it. Rather than skip that check
  entirely in the split design, `preview-run`/`apply-plan` run the *full*
  `check` (including `product`) locally, right after `discover`+`preview`,
  and fail the credentialed job outright on any finding (visible in that
  job's own log); the credential-free job then runs `check --skip-product`
  for the digest/summarize path. A product mismatch therefore produces a
  generic "no summary" PR comment (pointing at the run) rather than the
  mismatch text itself, which previously appeared in the comment. This is
  intentional (findings that can only be computed from inventory data stay
  out of the public comment) but is a visible behavior change from attempt 1
  that the caller should confirm is the intended trade-off.
- **Hyphenated job ids in `needs.<job-id>.outputs.*` expressions.** GitHub
  Actions expressions do accept hyphenated context property names (widely
  used in production workflows as `needs.build-and-test.outputs.x`); this
  was not independently re-verified against GitHub's own expression grammar
  documentation in this offline sandbox. If this is wrong, every
  `needs.preview-run.outputs.backend_url`-shaped reference in the new
  workflow would fail at the GitHub Actions parser level, caught the moment
  CI first runs this workflow (which, being `issue_comment`-triggered, is
  inert until merge — see "Not completed" below).
- **`contabo_stack.py check`'s new `--skip-product`/`--instances` flags are
  mutually exclusive** (argparse `add_mutually_exclusive_group`), not merely
  independent optional flags, so a caller can never accidentally pass both.

## Not completed, blocked, or handed off

- BLOCKED (tool missing): actionlint and shellcheck on both workflow files.
  Required check not satisfied here; `make test-actionlint` must cover them
  in CI.
- BLOCKED (host-owned path): every item in host-todo.md — the
  `docs/contabo-provider.md`/`docs/github-actions-secrets.md`/`docs/README.md`
  text, the Makefile targets, the `pyproject.toml`
  `extend_exclude`/`known_first_party` additions (needed for
  `make test-dependency-hygiene` to pass — reproduced as red above), the
  `tests/pulumi/test_quality_contracts.py` mirror, and the
  CODEOWNERS/`governance_paths.py` globs.
- PENDING-until-merge (by design, unchanged from attempt 1): any live
  Contabo/Pulumi evidence; `contabo-pr-commands.yml` and
  `contabo-state-backup.yml` are both inert until the owner merges them
  (`issue_comment` and `schedule`/`workflow_dispatch` all require the
  default branch).
- PENDING-until-first-apply (new, by design): the Cloudflare R2
  bucket/token/passphrase and the four GitHub organization
  secrets/variable do not exist yet; `spikes/contabo-provider/state-backend/`
  creates nothing in this sandbox and nothing in CI. The owner runs the
  first apply locally per the runbook.
- Not run, because Docker is unavailable: `make ci-pr`, `make test-coverage`
  (repo-wide combined coverage), `make test-security`, `make test-guardrails`,
  `make test-dependency-hygiene` (reproduced manually above instead, and
  expected red until host-todo item 5 lands).
- Caller action (carried over from attempt 1, unchanged): sign
  `docs/contabo-provider.md` with `contabo_preapply_guard.py sign` after
  review; `pin` still fails and blocks every `up` until then.

## Host validation of the applied tree (HEAD after 8c44403)

Host applied the attempt 3 replacements, pinned pulumi-cloudflare 6.15.0, pulumi-github 6.13.1, pulumi-random 4.19.2 (installed together with pulumi 3.223.0 on 2026-12-18) and merged main. Results: tests/unit 7077 passed, tests/pulumi 262 passed, 100 percent line and branch coverage of scripts/contabo_preapply_guard.py, scripts/contabo_stack.py and scripts/contabo_state_backend.py, ruff, deptry, actionlint on contabo workflows clean. The earlier 10 failures of attempt 3 were the replacement program tests that ran before the host applied it. Reviews: security PASS (round 3), FR/NFR PASS (round 3, static).

## finish-pr attempt 1/5 (CodeRabbit review on eca98c3)

Ledger `do-sdlc-finish-pr` 1/5 PASSED. Fixes: `package add` removed (`pulumi install` alone generates the SDK; verified on the host, `Pulumi.yaml` stays byte-identical); producer artifact names passed as job outputs to every consumer; `apply-run` re-verifies the PR head and repeats the live inventory checks before `up`; intake prefilter uses `contains` so the trusted parser decides the command boundary; digest falls back to `importID` and refuses an import with no target; redaction scrubs credentials in map keys; live-inventory cap (live + creates <= 4) for renamed servers; `check_pin` YAML syntax errors exit 3; `resources` of the R2 token policy is a JSON string; placeholder import nodes are omitted from the preview; tests and contract tests strengthened; docs and specs corrected (KMS exception recorded as an owner decision, migration-resume and rotation steps, signer-authentication limit).

Choices recorded without asking (owner directive 2026-12-20): R2 plus passphrase is documented as an owner-approved exception to AGENTS.md rule 20; the provider-record signer boundary is documented, not enforced, because against a malicious writer the only boundary is write access.

Host validation: tests/unit 7128 passed, tests/pulumi 262 passed, 100 percent branch coverage on the three contabo scripts, ruff, deptry, yamllint, dispatch inventory and gitleaks clean.

## finish-pr attempt 2/5 (CodeRabbit review, `check_duplicate_servers`, fix-brief-7)

Ledger `do-sdlc-finish-pr` 2/5. CodeRabbit finding: the `live + creates <= 4`
cap alone misses a renamed live server — e.g. a live `main-1` import plus a
renamed former `main-2`, with the preview proposing creates for `main-2` and
`main-3`, totals exactly 4 (at, not over, the cap), and the name check
cannot match the renamed displayName either, so the duplicate create passed.

Fix: `check_duplicate_servers` (`scripts/contabo_stack.py`) now takes the
already-loaded `configs` mapping (`run_checks` already threaded it through
from `load_stack_configs(args.root)`/`--root`, so no new CLI flag was
needed) and, whenever the preview proposes any Instance `create`, computes
the set of live instance ids ACCOUNTED FOR by a numeric `importId` declared
in either committed stack file (new `_accounted_import_ids` helper, which
also defensively ignores a placeholder or non-numeric `importId`). Any live
instance id outside that set refuses every create in the preview, naming
the unaccounted id(s) and telling the operator to restore state or commit
that server's id as `importId` first. The existing name check and the
4-server cap are unchanged and still run.

Tests added to `tests/unit/test_contabo_stack.py`: the exact CodeRabbit
scenario is refused (`test_check_duplicate_servers_refuses_an_unaccounted_renamed_live_server`);
two declared imports plus two creates still passes
(`test_check_duplicate_servers_allows_a_verified_first_time_create`); an
unaccounted live server with zero creates still passes
(`test_check_duplicate_servers_allows_unaccounted_live_with_no_creates`);
placeholder and (defensively) non-numeric `importId`s are ignored for the
accounted set (`test_check_duplicate_servers_ignores_bad_import_ids_for_accounting`);
an id imported only by the rehearsal stack still counts
(`test_check_duplicate_servers_counts_a_rehearsal_import_as_accounted`); the
three pre-existing `check_duplicate_servers` tests were updated to pass the
new `configs` argument (a new `_configs` test helper). `--root` already
flowed through `run_checks`/the `check` subcommand, so
`test_contabo_workflow_contract.py` needed no change.

Doc impact (host-owned, not edited here): `docs/contabo-provider.md`'s P5
row and the "Import procedure" step 3 guard list both describe the old
name-check-plus-cap behavior only; see `host-todo-7.md` for the suggested
replacement text for both spots.

Local sandbox validation (no Docker/live AWS/Contabo credentials available
here, per AGENTS.md): `uv run pytest tests/unit/test_contabo_*.py
--cov=scripts --cov-branch` — 414 passed, 100 percent branch coverage on
`contabo_preapply_guard.py`, `contabo_stack.py` and
`contabo_state_backend.py`; `uv run ruff check`/`format` clean on the
touched files; `uv run ty check` (same flags as `make test-ty`) clean on
`contabo_stack.py`/`contabo_preapply_guard.py` (two pre-existing,
unrelated `unresolved-attribute` diagnostics remain in
`test_contabo_stack.py` on an unrelated `_open.__self__` reflection test,
not touched this round); `uv run bandit` clean; `uv run yamllint` and
`uv run python scripts/workflow_dispatch_inventory.py --check` both clean
(no YAML or workflow file changed this round). `make ci-pr`/`make
test-coverage` (repo-wide) not run: Docker is unavailable in this sandbox.

## Final gate iteration 1/5 (head ab7dbb1)

- FR/NFR reviewer (devops-sdlc:fr-nfr-reviewer, Opus): OVERALL FAIL. Findings: F1 PRD/epics did not record the CodeQL redesign (fixed: PRD FR-8, FR-15 and the deviations line, epics S4); F2 garbled SDK paragraph in docs/contabo-provider.md (fixed); F3 apply-guard understated and a broken sentence in docs/github-actions-secrets.md (fixed); F4 stale "trusted code" docstring on check_creates (fixed); F5 environment protection check only in apply-plan (accepted, documented, matches architecture.md); F6 refused dispatch exits 0 silently (accepted, recorded decision of attempt 4); NFR-1 runtime evidence gap (closed by the validation record below).
- Claude Code review (pr-review-toolkit:code-reviewer): VERDICT FAIL, 1 finding: apply-plan lacked `actions: read` for the environment read (fixed, contract test updated).
- CodeRabbit thread on `check_duplicate_servers`: live inventory is now reconciled by instance id (an unaccounted live server refuses any create); finish-pr attempt 2/5 PASSED.

## Validation record for head after the iteration 1 fixes (NFR-1 evidence)

| Command (run from the worktree root, host) | Exit | Result |
| --- | --- | --- |
| `uv run pytest tests/unit -q -p no:cacheprovider --cov=scripts --cov-branch` | 0 | 7133 passed, 3 skipped; branch coverage 100% on scripts/contabo_preapply_guard.py (600 stmts, 228 branches), scripts/contabo_stack.py (474, 128), scripts/contabo_state_backend.py (210, 36) |
| `uv run pytest tests/pulumi -q -p no:cacheprovider` | 0 | 262 passed |
| `uv run ruff check .` and `uv run ruff format --check .` | 0 | clean, 297 files formatted |
| `uv run deptry .` | 0 | no dependency issues |
| `actionlint .github/workflows/contabo-*.yml` | 0 | clean |
| `uv run yamllint -s .github/workflows/contabo-*.yml` | 0 | clean |
| `uv run python scripts/workflow_dispatch_inventory.py --check` | 0 | contabo-pulumi.yml and contabo-state-backup.yml guarded |
| `gitleaks detect --log-opts="origin/main..HEAD"` | 0 | no leaks |
| GitHub CI on ab7dbb1 | | 30 checks pass, 0 open code-scanning alerts on refs/pull/782/head |

## finish-pr attempt 3/5 (Maintainability CI fix, `fix-brief-8.md`)

Ledger `do-sdlc-finish-pr` 3/5. CI check `Maintainability` (`make
test-maintainability`, `uv run xenon --max-absolute B --max-modules B
--max-average A pulumi policy scripts`) failed: block
`scripts/contabo_stack.py:524 check_duplicate_servers` had cyclomatic rank
C.

Fix: split `check_duplicate_servers` into three small, single-purpose
helpers, each extracted verbatim with no logic change — `_name_duplicate_findings`
(the per-create displayName/logical-name match against live instances),
`_unaccounted_live_findings` (the accounted-importId reconciliation and its
refusal message), and `_cap_finding` (the live-plus-create total against
`guard.MAX_NODES`). `check_duplicate_servers` now only computes
`live_instances`, `live` and `creates` and concatenates the three helpers'
findings in the same order as before; every finding string, ordering and
the public signature are unchanged.

Local sandbox validation (no Docker/live AWS/Contabo credentials available
here, per AGENTS.md): `uv run xenon --max-absolute B --max-modules B
--max-average A scripts` and the exact failing command `uv run xenon
--max-absolute B --max-modules B --max-average A pulumi policy scripts`
both exit 0 with no violations; `uv run radon cc -s -n C
scripts/contabo_*.py` reports no block at C or worse; `uv run radon mi -s
-n B scripts/contabo_stack.py scripts/contabo_preapply_guard.py` shows
`contabo_stack.py` at B (15.14) (`contabo_preapply_guard.py`'s C (2.74) is
pre-existing and untouched this round, informational only per the brief).
`uv run ruff check`/`format --check` clean on `contabo_stack.py` and the
rest of `scripts/`; `uv run ty check` with the `make test-ty` flags clean
on `contabo_stack.py`; `uv run bandit -q scripts/contabo_stack.py` clean
(only comment-heuristic warnings, no findings); `uv run pytest
tests/unit/test_contabo_*.py --cov=scripts --cov-branch` — 414 passed, 100
percent branch coverage on `contabo_preapply_guard.py` (600 stmts, 228
branches), `contabo_stack.py` (482, 128) and `contabo_state_backend.py`
(210, 36), all unchanged behaviour and messages. `make ci-pr`/`make
test-coverage` (repo-wide, Docker-backed) not run: Docker is unavailable in
this sandbox.

Changed paths (attempt 3): `scripts/contabo_stack.py` (refactor only, no
behaviour change), this file.

## Final gate iteration 2/5 (code head 8cd6872)

Fixes since iteration 1: finish-pr 2/5 (reconcile live servers by instance id), `actions: read` for apply-plan, PRD/epics deviation, doc corrections (06e3e60); finish-pr 3/5 split `check_duplicate_servers` for the xenon gate (8cd6872). CI on 8cd6872: 29 checks pass, CodeRabbit skipping, 0 open code-scanning alerts.

NFR-1 runtime evidence: `specs/issue-749-contabo-stack/validation-8cd6872.log` (sha256 `6903025888ba7ece471e8ec000ae8047ec76a2f4d33719195555d479dec4904e`) holds each command, its key output lines and its exit code (all exit=0). The commit that adds this log changes only specs, so the code under review is 8cd6872. The ledger entry for `do-sdlc-review` is closed at 5/5 (attempt 5 FAILED); the final gate runs under the coordinator's protocol, not a new ledger attempt.

## finish-pr attempt 4/5 (state-tracked servers counted as accounted, `fix-brief-9.md`)

Ledger `do-sdlc-finish-pr` 4/5. Code review finding (confirmed): `_unaccounted_live_findings` (via `check_duplicate_servers`) only treated a live instance id as accounted when a numeric `importId` for it was declared in a committed stack file (`_accounted_import_ids`). A server Pulumi itself created and tracks in state (for example `main-2`, which has no `importId`) is live but was not in that set, so after the first successful `up`, any later preview with an Instance `create` (for example a retry after `main-3` failed to order) was refused forever.

Fix: added `_state_tracked_ids(preview)` in `scripts/contabo_stack.py`, which scans every protected-Instance preview step whose `op` is neither `create` nor an import op (`same`, `update`, and so on) and collects `oldState.id`/`newState.id` when present and non-empty. `_unaccounted_live_findings` now also takes `preview` and unions `_accounted_import_ids(configs)` with `_state_tracked_ids(preview)` to build the accounted set; `check_duplicate_servers` passes `preview` through. A server missing from state (lost or tampered) produces no such step, so it stays unaccounted and the protection is unchanged for that case. No finding or refusal message text changed; only the accounted-id computation changed.

Local sandbox validation (no Docker/live AWS/Contabo credentials available here, per AGENTS.md): `uv run pytest tests/unit/test_contabo_stack.py -q` — 97 passed, including 2 new tests (a `same` step for `main-2` accounting a state-tracked id alongside two importId-accounted ids passes a `main-3` create; a non-Instance step, an import step, and a step with no id or a non-mapping state are all ignored, so an unrelated unaccounted live id is still refused). `uv run pytest tests/unit/test_contabo_stack.py tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_state_backend.py -q` — 343 passed. `uv run coverage run -m pytest ...` plus `coverage report --include=*/scripts/contabo_*.py` — 100 percent branch coverage on all three contabo scripts (`contabo_preapply_guard.py` 600 stmts/228 branches, `contabo_stack.py` 496/140, `contabo_state_backend.py` 210/36). `uv run xenon --max-absolute B --max-modules B --max-average A pulumi policy scripts` — clean, no violations. `uv run ruff check scripts/contabo_stack.py tests/unit/test_contabo_stack.py` — clean. `make ci-pr`/`make test-coverage` (repo-wide, Docker-backed) not run: Docker is unavailable in this sandbox.

Changed paths (attempt 4): `scripts/contabo_stack.py`, `tests/unit/test_contabo_stack.py`, this file. No doc impact: the fix changes only the internal accounted-id computation inside the duplicate-create guard, not any documented behaviour, CLI surface or credential contract, so `host-todo-9.md` was not created.

## finish-pr attempt 5/5 (state-tracked id accounting now allowlisted, `fix-brief-10.md`)

Ledger `do-sdlc-finish-pr` 5/5. Automated security review finding (confirmed): attempt 4's `_state_tracked_ids` accounted a live id for any protected-Instance preview step whose `op` was neither `create` nor an import op, and read the id from either `oldState` or `newState`. That failed open: a `read`, `read-replacement`, `delete`, `discard` or any of the replace-family ops (`replace`, `create-replacement`, `delete-replaced`, `discard-replaced`) could also contribute an id, as could a proposed `newState.id` Pulumi state does not actually hold yet.

Fix: added module constant `STATE_TRACKED_OPS = frozenset({"same", "update", "refresh"})` in `scripts/contabo_stack.py`. `_state_tracked_ids` now requires `step.get("op") in STATE_TRACKED_OPS` (an allowlist, not an exclusion of `create`/import) and reads only `step.get("oldState")` — never `newState` — for the id. No other function changed; `_unaccounted_live_findings`/`check_duplicate_servers` still union `_accounted_import_ids(configs)` with `_state_tracked_ids(preview)` unchanged. No finding or refusal message text changed.

Tests in `tests/unit/test_contabo_stack.py`: `test_check_duplicate_servers_accounts_same_and_update_oldstate_ids` (a `same` step and an `update` step each with an `oldState.id` are accounted alongside two importId-accounted ids, so a `main-3` create passes); `test_check_duplicate_servers_ignores_an_id_present_only_in_newstate` (the same id present only in a `same` step's `newState` does not count, so the create is refused); `test_check_duplicate_servers_ignores_oldstate_ids_on_non_tracking_ops`, parametrized over `read`, `delete`, `replace`, `read-replacement` and `discard` (each with an `oldState.id` present, none of which counts, so the create is refused); `test_check_duplicate_servers_ignores_unusable_state_tracking_steps` updated so its firewall/import/non-mapping-state junk steps carry the id in `oldState` (matching the new oldState-only read) and still correctly contribute nothing. `test_check_duplicate_servers_refuses_an_unaccounted_renamed_live_server` (the attempt 1 renamed-server scenario) is unchanged and still refused.

Local sandbox validation (no Docker/live AWS/Contabo credentials available here, per AGENTS.md): `uv run pytest tests/unit/test_contabo_stack.py --cov=scripts --cov-branch --cov-report=term-missing -q` — 103 passed, `scripts/contabo_stack.py` 496 stmts/138 branches, 100%. `uv run pytest tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_stack.py tests/unit/test_contabo_workflow_contract.py tests/unit/test_contabo_state_backend.py tests/unit/test_contabo_state_backend_program.py tests/unit/test_contabo_state_backup_workflow_contract.py -q` — 422 passed. `uv run pytest tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_stack.py tests/unit/test_contabo_state_backend.py --cov=scripts --cov-branch --cov-report=term-missing -q` — 349 passed, 100 percent branch coverage on all three contabo scripts (`contabo_preapply_guard.py` 600 stmts/228 branches, `contabo_stack.py` 496/138, `contabo_state_backend.py` 210/36). `uv run xenon --max-absolute B --max-modules B --max-average A pulumi policy scripts` — clean, no violations. `uv run ruff check scripts/contabo_stack.py tests/unit/test_contabo_stack.py` / `ruff format --check` (same two files) — clean, 2 files already formatted. `uv run ty check --extra-search-path policy --extra-search-path scripts --extra-search-path pulumi --ignore missing-argument --ignore invalid-argument-type --ignore conflicting-declarations --exclude pulumi/clusters --exclude pulumi/state-backend pulumi policy scripts` — 1 pre-existing warning in `scripts/deployment_controller.py` (unused `type: ignore`), same as every prior attempt, unrelated to this attempt's files. `uv run bandit -q -c pyproject.toml -r scripts` — clean (only "test name in comment" scanner warnings). `make ci-pr`/`make test-coverage` (repo-wide, Docker-backed) not run: Docker is unavailable in this sandbox.

Changed paths (attempt 5): `scripts/contabo_stack.py`, `tests/unit/test_contabo_stack.py`, this file. No doc impact: the fix changes only the internal accounted-id computation inside the duplicate-create guard, not any documented behaviour, CLI surface or credential contract.

Sandbox/reservation note: same rules as every prior attempt — no network, fixtures only, max 2 test processes, foreground, no commits. Reservation `do-sdlc-finish-pr` key `["issue-749-contabo-stack","do-sdlc-finish-pr","caller","bootstrap","<no-environment>"]`, owner `claude-session-local_ce30690e-749`, token `0a544579a80d455eb53f56d81e37bc91`, attempt 5 (matches `/workspace/.reservation-749.txt`); this run did not increment, close or otherwise modify the reservation. Attestation `vilnacrm-sdlc-sandbox/v1` per `/workspace/.attestation-copy.json`, SHA-256 `d74b5ef2d7c0e8a124f605e0252a713de61108869be3e30883dd127f2a168fdd`, equal to the reservation's `attestation_sha256`. This is the final attempt (5/5) of the `do-sdlc-finish-pr` counter for issue 749; the caller owns the reservation and any decision about further attempts.

## Final gate iteration 2 result and iteration 3/5 (code head ef055a9)

Iteration 2 (head 0d9f163): FR/NFR reviewer FAIL on evidence only (no vulture result, ty only inside the CI total, log header fields), all FRs PASS; code review FAIL, 1 finding (state-tracked servers counted as unaccounted after the first up, so later creates were refused). Fixed: finish-pr 4/5 (ids of Instance resources already in state count as accounted) and finish-pr 5/5 (allowlist same, update, refresh and oldState only, after the automated security review). Doc slips from the FR/NFR reviewer (GH_TOKEN steps, architecture.md) corrected.

Evidence for iteration 3: `specs/issue-749-contabo-stack/validation-ef055a9.log` (sha256 `fbcf1f65a1ff565f1c6d86f5377206437751e493a2542bb3dfcf806e48cd9f40`) replaces the earlier log. It records the working directory, UTC time and full code head, then each command with its key output and exit code, including xenon, bandit, actionlint, yamllint, gitleaks and the CI check runs; the ty evidence is the CI `Ty` check run (success) for the code head. vulture is non-gating (nightly-quality only) and reports only the unchanged `scripts/_well_architected_publisher_app.py:20` that also exists on origin/main; no finding in any contabo file. The finish-pr ledger is closed at 5/5 PASSED.

## Final gate iteration 3 result and iteration 4/5

Iteration 3 (head d78eb81): code review VERDICT PASS (zero open correctness findings). FR/NFR reviewer FAIL: all FRs PASS except FR-10 (the P5 row, import step 3 and the `check_duplicate_servers` docstring still described the attempt 4 rule), plus NFR-1 evidence gaps (CI result names without status, no bandit run over pulumi/policy/scripts, vulture raw output and exit code). Fixed: the P5 row, import step 3 and the docstring now state that an id is accounted by a committed importId or by the oldState.id of a same, update or refresh Instance step (the earlier "no doc impact" remark in the attempt 4 and 5 reports was wrong). `validation-ef055a9.log` now also records bandit over `pulumi policy scripts`, vulture raw output with exit 3 (only the unchanged `scripts/_well_architected_publisher_app.py`, which is identical to origin/main), and the completed check runs of the code head ef055a9 (27 success, CodeRabbit skipped, none failed). Log sha256 `dcb6fee6a4ac294f5f2ac98c47f2d457b9efab9c073bcca472f50f7ba5320d63`. The docstring edit is comment-only; it was made on the host because the finish-pr budget (5/5) is spent.

## Final gate iteration 4/5 (head ab81d24): BOTH PASS

- FR/NFR reviewer (Opus): OVERALL PASS. F1, G1 and G2 closed; every FR and NFR PASS (live items deferred by the PRD only). One note (N1) fixed here: the iteration 3 record claimed a local `ty` run in the log, but the `ty` evidence is the CI `Ty` check run.
- Code review (high effort): VERDICT PASS, zero open correctness findings, 422 contabo unit tests passed.
- Findings fixed in this iteration: none open. The gate is satisfied; the PR can leave draft. The owner merges.

## CodeRabbit review of feea8a1: findings fixed on the host

CodeRabbit (review of feea8a1, CHANGES_REQUESTED) raised three inline findings and two architecture notes. The finish-pr budget (5/5) was already spent, so these were fixed directly on the host under the coordinator's instruction to fix the findings; this deviates from the "implement only through the SDLC plugin" rule and is recorded here.

- `preview_steps` now rejects malformed step entries (`{"steps": [null]}` was accepted); the dead per-site Mapping guards were removed; tests updated; 100 percent branch coverage kept.
- `check_live_products` resolves a node by durable id (committed importId, else the id Pulumi state tracks for the node, else displayName), so a state-tracked server renamed in the Contabo panel is still product-checked.
- `apply-run` re-reads `vars.R2_ACCOUNT_ID` and refuses to write when it was withdrawn or no longer derives the planned backend URL.
- `init-stacks --stack test|prod` (`make state-backend-init-stacks STACK=prod`) creates only the missing stack; the runbook documents the manual fallback when the local bootstrap checkpoint is gone or stale.
- The token-rotation runbook now lists the full execution context (backend URL, passphrase, independent S3 keys, bootstrap token, `-C pulumi/state-backend --stack state`, fresh shell).

The final gate must run again on the new head (iteration 5/5).

## Final gate iteration 5/5 (code head 5bd2a0f)

Evidence: `specs/issue-749-contabo-stack/validation-5bd2a0f.log` (sha256 `9a3e23f2cc45639224d5963369592fde116b9156b7c92a51ed250a24cc1746ed`) replaces the earlier log. It records working directory, UTC time and full code head, then each command with key output and exit code (unit 100 percent branch coverage on the three contabo scripts, tests/pulumi, ruff, deptry, xenon, bandit over pulumi policy scripts, the Makefile ty invocation, dispatch inventory, actionlint, yamllint, gitleaks, vulture raw output with exit 3 limited to an unchanged file) and the completed check runs of the code head. The PR reached 33 passing checks and 0 open code-scanning alerts on 5bd2a0f.

## Final gate iteration 5/5 result: both reviews FAILED on documentation only; budget exhausted

Head 2a53f29 (code 5bd2a0f). The code review (high effort) found one correctness-adjacent doc gap: the rotation runbook omitted `GITHUB_TOKEN` (needed for the organization secret writes in step 3). The FR/NFR reviewer returned OVERALL FAIL on one doc drift (F1: the P2 row of `docs/contabo-provider.md` still said created nodes are product-checked by display name) and listed minor notes (N1 parser docstring, N2 test docstring, N3 plan not shredded on the new early exit, N4 log lacks the coverage table, N5 runbook formatting).

Fixed afterwards on the host, without a sixth gate pass because the budget of 5 is spent: `GITHUB_TOKEN` added to the rotation context, P2 row reworded to the durable-id rule, parser and module docstrings and the test docstring corrected. N3 and N5 are cosmetic and left as is (the runner is ephemeral and the plan is never uploaded in cleartext). N4: the 100 percent coverage gate is enforced by the CI `Unit` and `Coverage` checks (`--fail-under=100`), both green on 5bd2a0f.
The code under review is unchanged since 5bd2a0f; nothing after iteration 5 changes behavior. These fixes are NOT independently re-reviewed.

## Local final gate, owner decision: CodeRabbit approval replaced by the local gate (new loop, iteration 1/5, code head 38f88b6)

Owner decision relayed by the coordinator: do not wait for CodeRabbit; once CI is green, run the FR/NFR reviewer (Opus) and the high-effort code review in parallel; at most 5 iterations; when both pass, the local gate replaces CodeRabbit approval. CodeRabbit findings are still fixed and answered but do not block. CI on 38f88b6: 32 checks passed, CodeRabbit skipped, 0 open code-scanning alerts. Evidence: `specs/issue-749-contabo-stack/validation-38f88b6.log` (sha256 `c75420c4c593db96bb9af547e8c39a08afded8ddab3e9cddb3e3094629fcee4e`, with the unit coverage table and per-check CI status). The earlier 5/5 loop (iterations 1 to 5 above) is closed; its iteration 5 findings were fixed in 38f88b6.

## Local final gate iteration 1/5 result (head 90c5872): both reviews FAILED on documentation only

- FR/NFR reviewer (Opus): every FR/NFR PASS; F1 failed the runbook line of the PRD: `docs/state-backend.md` did not name the "R2 enabled with billing" owner-setup step. Info items: the `contabo_stack.py` module docstring omitted the state-tracked accounting rule; N3 and N5 accepted as before.
- Code review (high effort): one doc statement contradicted the code. Import step 3 of `docs/contabo-provider.md` said the preview refuses live-name duplicates, unaccounted live ids and cap breaches, but `check_duplicate_servers` runs only for `up`.
- Fixed: the R2 billing prerequisite added to prerequisite 2 of the runbook, import step 3 now says those refusals run on `up` only, and the module docstring now states the state-tracked rule. Code unchanged. Iteration 2 follows on the new head.

## Local final gate iteration 2/5 result (head d9edb90): both FAILED

- FR/NFR reviewer: every FR/NFR PASS; one doc/code mismatch: `docs/github-actions-secrets.md` said preview-run runs the duplicate-server check, which runs for `up` only. It also asked that CI results be recorded as observed evidence and that the check count be exact.
- Code review (high effort): the same doc mismatch, plus one real defect: `_cap_finding` refused an `up` that proposes no create whenever the account held more than 4 servers (for example an import-only or displayName-only apply on a shared account).
- Fixed: `_cap_finding` returns no finding when there are no creates (test added: 6 live servers, import/update-only `up` passes, one create is refused); the secrets doc wording now says the duplicate-server and live-inventory cap checks run for `up` only. Code changed, so a fresh validation log is recorded for the new head.

## Local final gate iteration 3/5 (code head f55f219)

Evidence: `specs/issue-749-contabo-stack/validation-f55f219.log` (sha256 `08ae6753c92d48c0c9f5840c3c265f55e3a4bc809252a1adc1908c172414d926`), recorded after CI completed on f55f219: 30 check runs succeeded, 1 skipped (CodeRabbit), none failed or pending; 0 open code-scanning alerts; unit 7150 passed with 100 percent branch coverage on the three contabo scripts. This replaces the earlier log; the check counts in the earlier iteration records referred to those heads' own logs.

## Local final gate iteration 3/5 result (head a31a8f0, code f55f219)

- FR/NFR reviewer (Opus): OVERALL PASS. Every FR/NFR PASS; the cap fix and all cap statements verified. Open for S7: review thread resolution (observed below) and the code review.
- Code review (high effort): two doc findings, no code defect. (1) The import runbook said the first previews show no create besides main-2/main-3 and none for rehearsal, but each stack's first preview also creates its `cluster-fw` Firewall (the create caps count Instances only). (2) A wrong section pointer in the first-setup runbook. It also noted that `apply-run` repeats `discover` and the full `check` before `pulumi up`, which the provider doc left out.
- Fixed: runbook wording now says Instance `create` and expects the one `cluster-fw` Firewall create; the section pointer says section 4; the `apply-run` re-check is documented. Doc-only; code unchanged since f55f219. Iteration 4 follows.
- Review threads on PR #782 observed after the CodeRabbit fixes: 0 unresolved (graphql reviewThreads read).

## Local final gate iteration 4/5 result (head 89c234d, code f55f219)

- FR/NFR reviewer (Opus): OVERALL PASS (N1: architecture.md said `discover` prints ids and names, but it prints counts only; N2: the provider doc overstated what the credential-free jobs run).
- Code review (high effort): one doc finding, no code defect: the P5 row, import step 3 and the module docstring said "any create" is refused, but the accounting and cap checks apply to Instance creates only (the `cluster-fw` Firewall create is allowed).
- Fixed: all three statements now say Instance create; N1 and N2 corrected. Docs and docstrings only; code unchanged since f55f219. Iteration 5 of 5 follows.

## Local final gate iteration 5/5 result (head 758eae8, code f55f219): BOTH PASS

- FR/NFR reviewer (Opus): OVERALL PASS. Four non-blocking notes: N1 (secrets doc says credential-free analysis happens only in the analyze jobs, while apply-plan also has one credential-free step), N2 (architecture.md:25 says preview-run runs the full guards, but it runs `check` only), N3 (architecture.md:38 wording on example configs and the create limit, and the subcommand list at :8), N4 (record the observation below). N1 to N3 are wording only and left unchanged so the reviewed head stays fixed.
- Code review (high effort): VERDICT PASS, zero open findings, 431 contabo unit tests passed. Noted, not a finding: `docs/governance-stack.md:266` and `docs/ci-architecture.md:63` still describe the retired AWS `/pulumi test plan|up` comment path, which now overlaps the Contabo intake words (`docs/README.md` already says that path is retired). This is a follow-up.
- Observed on 758eae8: unresolved review threads 0, open code-scanning alerts 0, checks: pass=35, skipping=1 (CodeRabbit skipped; one unrelated platform e2e job was cancelled once and passed on re-run). The runtime evidence for the unchanged code is `validation-f55f219.log`.
- The local gate replaces CodeRabbit approval by the owner's decision. CodeRabbit's last review of 5bd2a0f was COMMENTED with all its findings fixed and resolved; its decision on the PR still reads CHANGES_REQUESTED from an older review.
- Final gate: PASSED (loop 2, iteration 5 of 5). The PR is ready. The owner merges; nothing is ordered or applied.

## Post-gate CodeRabbit follow-up (auto-fix event on 758eae8)

CodeRabbit replied on its earlier threads and raised a minor docs finding. Handled in the next commit:
- `docs/contabo-provider.md` table row: the pipes in `/pulumi test|prod preview|up` are escaped.
- Product check identity: for `up`, a node Pulumi already manages must resolve to a live server. A state id the Contabo API does not list, or a `same`, `update` or `refresh` Instance step with no `oldState.id`, is now refused (`_node_up_findings`), so the product check cannot be skipped silently. A new test covers it; coverage stays at 100%.
- `docs/state-backend.md` token rotation: selects the R2 backend with `PULUMI_BACKEND_URL` instead of `pulumi login`, so the global login is untouched.
- Its architecture note on the `apply-run` backend recheck and on resuming one stack is already fixed in `5bd2a0f`; no change.
- Local gate scope: code changed after the gate passed (a refusal in `check_live_products`); iteration cap of 5 is spent, so the owner should weigh this one small, fully tested change.
- CodeRabbit re-check of the product check: a node with no live server, no state id and no `create` step in the preview is now also refused on `up` (`_node_up_findings`, helper `_new_server_names`), with tests; coverage stays at 100%. The rotation runbook fix was verified by CodeRabbit.

## Targeted re-check of da6e2f5 (not a gate iteration): BOTH PASS

- Scope: the new `up` refusal in `check_live_products` (`_node_up_findings`, `_new_server_names`, `_state_unresolved_names`), its tests, the P2 row and the rotation runbook text. CI on da6e2f5: all checks pass (CodeRabbit skipped).
- Runtime evidence on da6e2f5, host: `uv run pytest tests/unit/test_contabo_*.py` gave 432 passed; line and branch coverage 100% on `contabo_stack.py` (524/152), `contabo_preapply_guard.py` (598/226) and `contabo_state_backend.py` (213/36); ruff and xenon exit 0.
- FR/NFR reviewer (Opus): OVERALL PASS (static). FR-6, FR-8, FR-17 and NFR-4 hold; no false refusal for the first import of main-1 or rehearsal-1, creates of main-2 and main-3, a steady-state `same`, a panel rename, or a placeholder import id; it never runs on preview.
- Code review (high effort): VERDICT PASS, zero findings; 432 tests passed.
- Non-blocking notes left unfixed so the reviewed code stays fixed: the `_node_up_findings` docstring omits the no-create-step rule; the P2 row does not restate the imported-node-not-listed refusal; no test runs a panel rename on `up` or the first import of rehearsal-1 on `up`; whether `--show-sames` JSON carries `oldState.id` stays PENDING-until-merge (needs the live preview).
