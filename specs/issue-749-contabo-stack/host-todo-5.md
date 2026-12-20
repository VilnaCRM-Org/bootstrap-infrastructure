# Host TODO, implement attempt 5/5 (issue 749): doc impact only

The sandbox for attempt 5/5 could write only `scripts/contabo_*.py`,
`tests/unit/test_contabo_*.py`, `.github/workflows/contabo-*.yml` and
`specs/issue-749-contabo-stack/*`. `docs/*` is host-owned. Every item below is
an **exact replacement** of the named lines in `docs/contabo-provider.md` (the
current, already-applied tree — `host-todo-4.md`'s replacements are present).
Apply item 4 even though it is not required by `fix-brief-5.md`'s six items:
it was found while locating where this attempt's changes touch the doc, not
invented scope creep, and it reproduces the exact "docs claim separation that
no longer exists" class of finding that failed the attempt 4 security review.

## 1. `docs/contabo-provider.md` — "Import procedure" step 3 (currently lines
167-169) — append one sentence so the guard's refusal list stays complete:

Current:

```markdown
   The guard refuses a `create` in place of an import, a `create` whose name
   matches a live server, more creates than allowed, and any delete or
   replace.
```

Replacement:

```markdown
   The guard refuses a `create` in place of an import, a `create` whose name
   matches a live server, more creates than allowed, any delete or replace,
   any step for a resource type outside the Instance/Firewall/Pulumi-stack/
   provider allowlist, and a non-empty `existingInstanceId` anywhere on an
   Instance step (fix-brief-5): servers are adopted only through the
   committed `importId`, never a resource input or a changed property.
```

## 2. `docs/contabo-provider.md` — "Workflow and availability" bullet
beginning "`up` needs **two environment approvals**" (currently lines
242-250) — insert one sentence so the second approver is told a summary
exists before they approve:

Current:

```markdown
- `up` needs **two environment approvals** from @Kravalg per request: one
  for `apply-plan` and one for `apply-run`. `apply-plan`, before any secret,
  checks the environment (required reviewer @Kravalg only,
  `prevent_self_review` true, admin bypass off) and that the PR is still open
  at the previewed head, then re-previews and saves the plan. `apply-guard`
  requires the previewed digest. `apply-run` re-verifies the encrypted
  plan's SHA-256, decrypts it and runs `pulumi up --plan` on exactly that
  plan. Its GitHub token is mapped on the artifact download step only.
  Apply concurrency never cancels a run in progress.
```

Replacement:

```markdown
- `up` needs **two environment approvals** from @Kravalg per request: one
  for `apply-plan` and one for `apply-run`. `apply-plan`, before any secret,
  checks the environment (required reviewer @Kravalg only,
  `prevent_self_review` true, admin bypass off) and that the PR is still open
  at the previewed head, then re-previews and saves the plan. Before
  `apply-run`'s job can even be queued (it needs `apply-guard`, which needs
  `apply-plan`), `apply-plan` itself posts the re-preview summary and digest
  to the PR with a credential-free step (`gh pr comment`, `issues: write` and
  `pull-requests: write` only), so the second approval request already shows
  the approver exactly what will be applied (fix-brief-5). `apply-guard`
  requires the previewed digest. `apply-run` re-verifies the encrypted
  plan's SHA-256, decrypts it and runs `pulumi up --plan` on exactly that
  plan. Its GitHub token is mapped on the artifact download step only.
  Apply concurrency never cancels a run in progress.
```

## 3. `docs/contabo-provider.md` — intake bullet (currently lines 212-220) —
one clause naming the exact `--ref` form, so a same-named tag can never be
picked over the branch:

Current clause: "...and dispatches `contabo-pulumi.yml` on that branch."

Replacement clause: "...and dispatches `contabo-pulumi.yml` with
`--ref \"refs/heads/${HEAD_REF}\"` (fix-brief-5: the `refs/heads/` prefix so a
same-named tag can never be picked instead of the branch)."

## 4. (found, not in fix-brief-5's six items) `docs/contabo-provider.md` —
"State backend" section (currently lines 196-199) still describes the
pre-fix-brief-4 two-checkout layout and is stale:

Current:

```markdown
Backend stack names are `test` and `prod`. The committed config and guard
vocabulary stays `rehearsal` (selected into `test`) and `main` (selected into
`prod`) through `--config-file "head/${PROJECT_DIR}/Pulumi.${STACK}.yaml"`
on every `pulumi preview` and `pulumi up`.
```

Replacement:

```markdown
Backend stack names are `test` and `prod`. The committed config and guard
vocabulary stays `rehearsal` (selected into `test`) and `main` (selected into
`prod`) through `--config-file
"${GITHUB_WORKSPACE}/${PROJECT_DIR}/Pulumi.${STACK}.yaml"` on every `pulumi
preview` and `pulumi up` (fix-brief-4 collapsed the separate `trusted`/`head`
checkouts into the one checkout every job now makes).
```

## Validate after applying

```
make test-actionlint
make test-dispatch-guards
make test-yaml
pytest tests/unit/test_contabo_*.py --cov=scripts --cov-branch
```
