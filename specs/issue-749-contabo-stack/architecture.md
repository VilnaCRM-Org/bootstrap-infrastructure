# Architecture: Contabo hosting stack

## Layout

| Path | Role |
| --- | --- |
| `pulumi/clusters/Pulumi.yaml`, `__main__.py`, `requirements.txt`, committed non-secret `Pulumi.main.yaml`, `Pulumi.rehearsal.yaml` (nodes, import ids, productId, region) | Pulumi Python project. `packages:` pins `contabo/contabo` 0.1.44 exactly. `__main__.py` declares N instances (`contabo.Instance`) from stack config (`nodes`: list of `{name, import_id?}`, `productId`, `region`), a firewall with a non-empty `src_cidr`, all with `protect=True`, `retain_on_delete=True`, `ignore_changes=["userData","imageId","rootPassword","sshKeys"]`. A node with `import_id` uses `ResourceOptions(import_=id)`. |
| `scripts/contabo_preapply_guard.py` | Kept from the spike and reduced: `pin`, `sign`, `firewall`, `product`, `preview` (delete/replace refusal, `ignoreChanges`, node cap). Block-list and object firewall shapes; exact `ignoreChanges` compare; atomic signing. |
| `scripts/contabo_stack.py` | Read-only Contabo API client (OAuth2 password grant, `GET /v1/compute/instances`, `GET /v1/firewalls`; fixed https base URLs, no redirects, no mutating method) and subcommands: `discover` (list instances with id, name, product id, region, status, primary IPv4; prints counts only; ids are written only to `--output`), `check` (guards against the committed stack files and the API; node cap across both), `digest` (SHA-256 over sorted entries `(op, type, urn, sorted changed-property names, import id)` of a preview JSON), `summarize` (redacted PR-comment text), `authorize` (actor permission and command parsing). |
| `.github/workflows/contabo-pr-commands.yml` | `issue_comment` intake only (authorize and dispatch), see below. |
| `docs/contabo-provider.md` | Signed record: pin, P1 to P5 with method (preview or documented), wrapper-script fallback, state-backend decision, import procedure, cost. |
| `docs/github-actions-secrets.md` | Contabo secrets model (organization secrets scoped to this repo, accepted risk; `test` and `prod` environments only as approval and branch gate). |

Removed: `spikes/contabo-provider/`, `scripts/contabo_spike_run.py` and its tests, `.github/workflows/contabo-provider-spike.yml`, the destroy, cancel-reversal and reinstall scenarios, the always-cancel cleanup, the 4-server order cap logic (replaced by the declared-node cap). `docs/spikes/contabo-provider.md` moves to `docs/contabo-provider.md`; CODEOWNERS and `scripts/governance_paths.py` globs follow (`/pulumi/clusters/`, `/docs/contabo-provider.md`; `/spikes/` and `/docs/spikes/` are dropped).

## Workflows `contabo-pr-commands.yml` (intake) and `contabo-pulumi.yml` (dispatched)

CodeQL flagged a privileged `issue_comment` workflow that checked out and ran PR code, so the work is split in two.

**`contabo-pr-commands.yml`** (`issue_comment: created`, no secrets, no PR checkout). One `intake` job checks out only the default-branch `github.sha`, runs `scripts/contabo_stack.py authorize` (comment body, permission and PR data through `env:`), and requires: an open, same-repository PR, commenter permission `write` or higher, a valid `/pulumi (test|prod) (preview|up)` command, and for `up` a commenter other than @Kravalg. It resolves the exact head SHA and the head branch name, validates the branch name with a strict regex, and dispatches `contabo-pulumi.yml` with `--ref refs/heads/<branch>` and the inputs command, stack, sha and pr, then comments on the PR.

**`contabo-pulumi.yml`** (`workflow_dispatch` only; first job `dispatch-guard`, allowlist `Kravalg,dmytrocraft,github-actions[bot]`, every later job carries the re-run actor condition). Every job makes one checkout pinned to `github.sha`. Jobs:

1. `verify`: `github.sha` must equal the `sha` input, and PR `pr` must be open, same-repository and at exactly that head SHA (`contabo_stack.py verify-dispatch`).
2. `preview-run` (credentialed): pinned uv and Pulumi 3.223.0; `pulumi install` generates the bridged SDK from the exact `packages` pin and `Pulumi.yaml` must stay byte-identical; log in to the R2 backend; discover, preview with `--config-file`, run the full guards and `check`; upload only the redacted preview with a checksum.
3. `preview-check` (credential-free): verify the checksum, run `check --skip-product`, `digest` and `summarize`, and post the summary and digest to the PR.
4. For `up` only: `apply-plan` (credentialed, `environment: test|prod`, after a secret-free protection check of the environment: reviewer @Kravalg only, `prevent_self_review` true, admin bypass off) re-previews, saves the plan with `--save-plan`, and uploads it gpg-encrypted; `apply-guard` (credential-free) requires the digest of the reviewed preview; `apply-run` (credentialed, environment approval) verifies the plan's SHA-256, re-checks that the PR is still open at the dispatched head, repeats the live inventory checks and runs `pulumi up --plan` on exactly that plan.

Secrets (`CONTABO_*` mapped to `CNTB_OAUTH2_*`, `R2_*` mapped to `AWS_*`, `PULUMI_CONFIG_PASSPHRASE`) appear only on named credentialed steps. The dispatched run executes the PR branch's own workflow file and Pulumi program, so against a malicious write-access author the only boundary is write access; see `docs/contabo-provider.md`.

## Workflow availability

`issue_comment` workflows run only from the default branch, so this workflow is inert until the owner merges the PR. Pre-merge acceptance is static (actionlint, yamllint, contract tests in `tests/unit/test_contabo_workflow_contract.py`). Live evidence (import preview, P1 to P5) is deferred until after merge or produced by a read-only operator preview; the PR makes no live claim.

## Safety model

- Protected types are never deleted or replaced: the guard rejects any preview op `delete`, `replace`, `delete-replaced` or `create-replacement` on instances or firewalls; `protect` plus `retain_on_delete` make Pulumi itself refuse a destroy and keep the server if state is removed.
- Order is possible only through `pulumi up --plan` after an approved `up` whose preview shows a `create` for a declared node; the guard caps declared nodes at 4 across both example configs and rejects previews with more than the declared count of creates. Nothing in this PR's CI orders a server.
- API client is GET-only (asserted by a unit test that fails if any non-GET method name exists or if a request uses another verb). Credentials come only from `CNTB_OAUTH2_*` env vars and are never logged or written to evidence.

## State backend (decided 2026-12-17: Cloudflare R2)

Pulumi state lives in one EU-jurisdiction R2 bucket, `vilnacrm-pulumi-state`, through Pulumi's S3 backend, with the stacks `test` and `prod`, a passphrase secrets provider, and a daily encrypted `pulumi stack export` backup artifact (`contabo-state-backup.yml`). The bucket, its bucket-scoped token, the passphrase and the GitHub organization secrets and variable (`R2_ACCOUNT_ID`) are created by the bootstrap project `pulumi/state-backend/`; the only manual seed is one short-lived Cloudflare bootstrap token in the Linux keyring. The AWS KMS rule for shared backends does not apply because the AWS accounts are empty; the R2 choice is a recorded owner exception. Runbook: `docs/state-backend.md`.

## Decisions

D1 One Contabo-only intake workflow instead of resurrecting the AWS-bound `pulumi-pr-commands.yml` of the old repository root. D2 Re-preview inside the approved job, save the plan, encrypt it with gpg under the CI passphrase and pass only that ciphertext between jobs with a SHA-256 check and a digest equality check, because a saved plan can carry secret material and run artifacts of a public repository are readable by any signed-in user. D3 Keep one pre-apply guard module; remove everything that mutates servers from scripts.
