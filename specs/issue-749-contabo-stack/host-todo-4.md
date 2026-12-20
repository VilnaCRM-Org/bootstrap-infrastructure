# Host TODO, implement attempt 4/5 (issue 749): host-owned replacements

The sandbox for attempt 4/5 could write only `scripts/contabo_*.py`,
`tests/unit/test_contabo_*.py`, `.github/workflows/contabo-*.yml` and
`specs/issue-749-contabo-stack/*`. `docs/*` and the Makefile are host-owned;
apply each block below as the **exact replacement** of the named section (the
heading line and every line up to, but not including, the next `##` heading
at the same level), or the exact insertion named. Items from `host-todo.md`
(attempt 2) and `host-todo-3.md` (attempt 3) that are not repeated here still
apply unchanged.

This attempt is a CodeQL-driven redesign: `contabo-pr-commands.yml` no longer
checks out or runs anything from a pull request head; it only authorizes a
comment and dispatches the new `contabo-pulumi.yml` (`workflow_dispatch`
only), which is now the one workflow that runs the Contabo Pulumi program,
guarded by `dispatch-guard.yml` plus a fresh `verify` job. See
`scripts/contabo_stack.py` (`authorize`'s new `head_ref` output,
`verify-dispatch`) and the two workflow files for the implementation; both
are already applied in this sandbox tree (writable paths), only the docs
below are host-owned.

## 1. `docs/contabo-provider.md` — replace the `## Workflow and availability`
section (currently lines 201-246) with:

```markdown
## Workflow and availability

- Commands: `/pulumi test preview|up` uses the `rehearsal` stack and the
  `test` environment. `/pulumi prod preview|up` uses the `main` stack and the
  `prod` environment. This mapping is open question OQ-3.
- Two workflows split intake from execution (fix-brief-4, a CodeQL
  redesign): `.github/workflows/contabo-pr-commands.yml` (intake,
  `issue_comment`) never checks out a pull request's own head and never
  runs a line of PR-authored code. `.github/workflows/contabo-pulumi.yml`
  (`workflow_dispatch` only) is the one workflow that runs the Contabo
  Pulumi program.
- Intake accepts only comments on open, unmerged pull requests whose head
  repository is this repository, from commenters with `write`, `maintain` or
  `admin` permission. `up` must come from a maintainer other than @Kravalg.
  It pins the exact head SHA, validates the head branch name with a strict
  regex (`contabo_stack.HEAD_BRANCH`, both in tested Python and again in the
  dispatch step's shell, from an env var only) and dispatches
  `contabo-pulumi.yml` on that branch. A re-run by anyone other than the
  original commenter is skipped. Intake holds no secret of any kind and
  comments "dispatched" on the PR once it starts the run.
- `contabo-pulumi.yml`'s `dispatch-guard` job restricts manual dispatch to
  @Kravalg, @dmytrocraft and `github-actions[bot]` (the intake workflow
  dispatches with its own GitHub token). Its `verify` job then re-checks,
  with a fresh API read and no checkout beyond its own ref, that
  `github.sha` still equals the dispatched `sha` input (a push between
  dispatch and this job's checkout fails closed), that the command/stack are
  one of the declared choices, and that the pull request is still open,
  same-repository and at that exact head SHA
  (`contabo_stack.py verify-dispatch`).
- There is exactly one checkout in every later job of the dispatched
  workflow, always pinned to `github.sha`, never the branch tip, so the
  guards and the Pulumi program both come from that one verified commit.
- Credentialed jobs (`preview-run`, `apply-plan`, `apply-run`) run the
  Pulumi program. `preview-run` and `apply-plan` also run `discover` and the
  full `check` (including the live product and duplicate-server checks)
  inside their credentialed step. They upload only the trusted redacted copy
  of the preview (`redact-preview`) and, for `up`, the saved plan encrypted
  with gpg AES256 under the CI passphrase; never the raw preview and never
  the plan in clear. The credential-free analysis jobs (`preview-check`,
  `apply-guard`) verify the SHA-256 of what they download and run every
  guard, `digest` and `summarize` without any credential.
- `up` needs **two environment approvals** from @Kravalg per request: one
  for `apply-plan` and one for `apply-run`. `apply-plan`, before any secret,
  checks the environment (required reviewer @Kravalg only,
  `prevent_self_review` true, admin bypass off) and that the PR is still open
  at the previewed head, then re-previews and saves the plan. `apply-guard`
  requires the previewed digest. `apply-run` re-verifies the encrypted
  plan's SHA-256, decrypts it and runs `pulumi up --plan` on exactly that
  plan. Its GitHub token is mapped on the artifact download step only.
  Apply concurrency never cancels a run in progress.
- The `test` and `prod` GitHub Environments currently use a custom
  deployment branch policy that allows only `main`. Because
  `contabo-pulumi.yml` runs on the PR's own branch (it is dispatched with
  `--ref`), a run dispatched on a PR branch cannot enter either environment
  as currently configured, so `apply-plan`/`apply-run` fail closed at the
  environment gate. The owner must add a branch pattern admitting PR
  branches (or otherwise widen the policy) to the `test` and `prod`
  environments before any `up` can succeed on a PR branch. This is a
  separate, operator-owned GitHub Environment setting; no code change
  enables it.
- Every value in the PR comment (resource names, operations, type tokens,
  property names, import ids and guard findings) is escaped by one helper so
  it renders as inert text.
- `issue_comment` workflows run only from the default branch, so the intake
  workflow is inert until the owner merges it; `workflow_dispatch` likewise
  runs no code until `contabo-pulumi.yml` exists on the ref it dispatches.
  Before merge, acceptance is static (YAML lint and the contract tests in
  `tests/unit/test_contabo_workflow_contract.py`). All live evidence above
  is PENDING-until-merge, or comes from a read-only operator preview (no
  `up`).
- Residual risk and threat model (accepted by the owner, 2026-12-17): the
  dispatched run still executes the PR's own workflow file
  (`contabo-pulumi.yml` at the PR head) and its own Pulumi program with the
  Contabo and R2 credentials in one credentialed step, so it can read the
  organization secrets like any workflow on a branch. Splitting intake from
  execution and pinning every checkout to `github.sha` closes the specific
  CodeQL finding that an `issue_comment` workflow checked out and ran PR
  code directly; it does not remove credentialed PR-authored-code execution
  itself. The guards now run from the same ref as the program, so they are a
  safety net against mistakes, not a barrier against a malicious PR author
  with write access: there is only one ref, so a tampered guard script
  cannot be bypassed by pointing it at a different "trusted" checkout the
  way the old design's two-checkout layout could, in principle, have been
  confused about. The real controls are: intake limits commands to
  same-repository maintainers with write access, the `dispatch-guard`
  allowlist plus the re-run actor check, the PR head SHA binding
  re-verified at both dispatch and run time, and @Kravalg's environment
  approval for every `up`. Stronger isolation (for example running the
  Pulumi program itself from a trusted, non-PR-authored copy) is a separate
  follow-up.
```

## 2. `docs/github-actions-secrets.md` — replace the `## Contabo stack secrets
and environments` section (currently lines 67-111) with:

```markdown
## Contabo stack secrets and environments

Two workflows implement issue 749 (`/pulumi test|prod preview|up`):
`contabo-pr-commands.yml` (intake, `issue_comment`) holds no secret of any
kind. `contabo-pulumi.yml` (`workflow_dispatch` only, dispatched by intake)
reads four Contabo secrets, `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`,
`CONTABO_API_USER` and `CONTABO_API_PASSWORD`. They map to the provider's
`CNTB_OAUTH2_*` environment variables only on the one credentialed step of
each credentialed job (`preview-run`, `apply-plan`, `apply-run`).

The four Contabo credentials are organization secrets with visibility
limited to `VilnaCRM-Org/bootstrap-infrastructure`. Any workflow in this
repository can read them from any branch without an approval, and fork pull
requests do not receive them (`contabo-pulumi.yml` only ever runs through a
dispatch that already required an open, same-repository pull request). The
owner accepted this risk on 2026-12-17, because only maintainers with write
access can push. No environment secrets and no migration are planned.

The state backend is Cloudflare R2: organization secrets `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY` and `PULUMI_CONFIG_PASSPHRASE` (same visibility and
risk acceptance) and the organization variable `R2_ACCOUNT_ID` (not secret).
The bootstrap project `pulumi/state-backend/` writes them; nobody pastes a
value. They map to `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and
`PULUMI_CONFIG_PASSPHRASE` only on the same credentialed steps of
`contabo-pulumi.yml` and on the export step of `contabo-state-backup.yml`.
`PULUMI_ACCESS_TOKEN` and `vars.PULUMI_BACKEND_URL` are not read. See
`docs/state-backend.md`.

Those credentialed steps are not credential-free: in `preview-run` and
`apply-plan` the same step that runs `pulumi preview` also runs `discover`
and the full `check` (including the live product and duplicate-server
checks) with every Contabo and R2 credential present, and `apply-run` runs
`pulumi up`. Credential-free analysis happens only in the analyze jobs,
`preview-check` and `apply-guard`: they hold no secret, download only the
redacted preview (and, for `up`, the gpg-encrypted plan, which they cannot
decrypt), verify its SHA-256, and run `check --skip-product`, `digest` and
`summarize` from the one checkout `contabo-pulumi.yml` makes of its own
dispatched ref.

`contabo-pulumi.yml` is reachable only through `workflow_dispatch`, gated by
`dispatch-guard.yml` (allowlist `Kravalg,dmytrocraft,github-actions[bot]`,
since intake dispatches with its own GitHub token) and by its own `verify`
job, which re-reads the pull request before any credentialed job runs.
`issue_comment` workflows always run from the default branch, so a
deployment branch policy gates nothing in intake; but `contabo-pulumi.yml`
runs on the dispatched PR branch, and the `test`/`prod` environments'
current deployment branch policy allows only `main` — see
`docs/contabo-provider.md` "Workflow and availability" for the operator
action this requires before any `up` can succeed on a PR branch. The
approval for `up` is the required reviewer of the `test` and `prod` GitHub
environments; each `up` asks for two approvals (`apply-plan` and
`apply-run`). Required settings for both environments: required reviewer
`@Kravalg` only, prevent self-review on, admin bypass off. The `apply-plan`
job reads `GET /repos/{repo}/environments/{env}` before any secret-bearing
step and fails closed unless those settings hold. The environments do not
protect the secrets. The workflow touches no AWS account and writes no
secret into evidence or state. Neither workflow does anything until the
owner merges `contabo-pr-commands.yml` and `contabo-pulumi.yml` both exist on
the default branch.
```

## Validate after applying

```
make test-actionlint
make test-dispatch-guards
make test-yaml
pytest tests/unit/test_contabo_*.py --cov=scripts --cov-branch
```
