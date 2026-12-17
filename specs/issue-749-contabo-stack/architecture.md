# Architecture: Contabo hosting stack

## Layout

| Path | Role |
| --- | --- |
| `pulumi/clusters/Pulumi.yaml`, `__main__.py`, `requirements.txt`, committed non-secret `Pulumi.main.yaml`, `Pulumi.rehearsal.yaml` (nodes, import ids, productId, region) | Pulumi Python project. `packages:` pins `contabo/contabo` 0.1.44 exactly. `__main__.py` declares N instances (`contabo.Instance`) from stack config (`nodes`: list of `{name, import_id?}`, `productId`, `region`), a firewall with a non-empty `src_cidr`, all with `protect=True`, `retain_on_delete=True`, `ignore_changes=["userData","imageId","rootPassword","sshKeys"]`. A node with `import_id` uses `ResourceOptions(import_=id)`. |
| `scripts/contabo_preapply_guard.py` | Kept from the spike and reduced: `pin`, `sign`, `firewall`, `product`, `preview` (delete/replace refusal, `ignoreChanges`, node cap). Block-list and object firewall shapes; exact `ignoreChanges` compare; atomic signing. |
| `scripts/contabo_stack.py` | Read-only Contabo API client (OAuth2 password grant, `GET /v1/compute/instances`, `GET /v1/firewalls`; fixed https base URLs, no redirects, no mutating method) and subcommands: `discover` (list instances with id, name, product id, region, status, primary IPv4; prints ids and names only), `check` (guards against the committed stack files and the API; node cap across both), `digest` (SHA-256 over sorted entries `(op, type, urn, sorted changed-property names, import id)` of a preview JSON), `summarize` (redacted PR-comment text), `authorize` (actor permission and command parsing). |
| `.github/workflows/contabo-pr-commands.yml` | `issue_comment` intake plus jobs, see below. |
| `docs/contabo-provider.md` | Signed record: pin, P1 to P5 with method (preview or documented), wrapper-script fallback, state-backend decision, import procedure, cost. |
| `docs/github-actions-secrets.md` | Contabo secrets model (organization secrets scoped to this repo, accepted risk; `test` and `prod` environments only as approval and branch gate). |

Removed: `spikes/contabo-provider/`, `scripts/contabo_spike_run.py` and its tests, `.github/workflows/contabo-provider-spike.yml`, the destroy, cancel-reversal and reinstall scenarios, the always-cancel cleanup, the 4-server order cap logic (replaced by the declared-node cap). `docs/spikes/contabo-provider.md` moves to `docs/contabo-provider.md`; CODEOWNERS and `scripts/governance_paths.py` globs follow (`/pulumi/clusters/`, `/docs/contabo-provider.md`; `/spikes/` and `/docs/spikes/` are dropped).

## Workflow `contabo-pr-commands.yml`

Trigger `issue_comment: created` only (no `workflow_dispatch`). Jobs:

1. `intake`: comment on an open PR; parse `/pulumi (test|prod) (preview|up)` with `scripts/contabo_stack.py authorize` (comment body through `env:`); require commenter permission `write` or higher; for `up` also require the commenter not to be @Kravalg (self-approval prevented, as in the former flow); reject forks (`head.repo.full_name != github.repository`) and closed or merged PRs; resolve the exact PR head SHA; map `test` to stack `rehearsal`, `prod` to stack `main`; output stack, environment, head SHA, action. Permissions `pull-requests: read`, `contents: read`.
2. `preview`: runs for both actions. Two checkouts without persisted credentials: the trusted `github.sha` (default branch) into `trusted/`, which supplies every guard and `contabo_stack.py` call, and the head SHA into `head/`, used only as the Pulumi program directory; `uv sync --frozen` without secrets; install pinned Pulumi 3.223.0 with checksum; generate the bridged SDK from the pin in `Pulumi.yaml` (`pulumi package add terraform-provider contabo/contabo <pin>`, then `git diff --exit-code` on `Pulumi.yaml`); fail closed when `vars.PULUMI_BACKEND_URL` is unset for `up`; previews, including the import preview, may use a local non-authoritative backend and are labelled so; with the four `CNTB_OAUTH2_*` secrets on the preview step only: `scripts/contabo_stack.py discover` (read-only), `pulumi preview --json`, `scripts/contabo_stack.py check` and `digest`; post a redacted summary and the digest as a PR comment; export the digest and head SHA as job outputs and an `up` request marker.
3. `apply` (only for `up`, `needs: [intake, preview]`, `environment: test` or `prod` chosen by the stack): runs after @Kravalg approves the environment; first runs a secret-free protection check (`GET /repos/{repo}/environments/{env}`: reviewer @Kravalg only, `prevent_self_review` true, admin bypass off), then repeats both checkouts, preview, the full guard, `check` and `digest`; fails unless the digest equals the preview digest and the head SHA is still the PR head; runs `pulumi up --plan <file>` from its own preview with `--save-plan`; no `--yes` bypass of the plan; never passes `--target-dependents`/destroy flags; posts the result. `concurrency: contabo-apply` with `cancel-in-progress: false`.

Every non-intake job carries the dispatch-guard compatible re-run condition where applicable; there is no `workflow_dispatch`, so the inventory lint needs no guard job. Secrets (`CONTABO_*` mapped to `CNTB_OAUTH2_*`, `PULUMI_ACCESS_TOKEN` or backend credentials) appear only on the preview, check and apply steps.

## Workflow availability

`issue_comment` workflows run only from the default branch, so this workflow is inert until the owner merges the PR. Pre-merge acceptance is static (actionlint, yamllint, contract tests in `tests/pulumi/`). Live evidence (import preview, P1 to P5) is deferred until after merge or produced by a read-only operator preview; the PR makes no live claim.

## Safety model

- Protected types are never deleted or replaced: the guard rejects any preview op `delete`, `replace`, `delete-replaced` or `create-replacement` on instances or firewalls; `protect` plus `retain_on_delete` make Pulumi itself refuse a destroy and keep the server if state is removed.
- Order is possible only through `pulumi up --plan` after an approved `up` whose preview shows a `create` for a declared node; the guard caps declared nodes at 4 across both example configs and rejects previews with more than the declared count of creates. Nothing in this PR's CI orders a server.
- API client is GET-only (asserted by a unit test that fails if any non-GET method name exists or if a request uses another verb). Credentials come only from `CNTB_OAUTH2_*` env vars and are never logged or written to evidence.

## State backend (open owner decision)

Option A (ADR-49, accepted earlier): Pulumi Cloud Free under the owner's account, `PULUMI_ACCESS_TOKEN` as a secret. Option B (proposed 2026-12-17): Contabo Object Storage via `s3://<bucket>?endpoint=...&region=...&s3ForcePathStyle=true` with `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` set to Contabo storage keys, a passphrase secrets provider, an age-encrypted stack export for backup (ADR-49 item 5). The workflow reads `vars.PULUMI_BACKEND_URL` and refuses `up` when it is empty. No bucket is created by this PR.

## Decisions

D1 One Contabo-only intake workflow instead of resurrecting the AWS-bound `pulumi-pr-commands.yml` of the old repository root. D2 Re-preview inside the approved job plus a digest equality check instead of passing a saved-plan artifact between jobs, because a saved plan can carry secret material and run artifacts of a public repository are readable by any signed-in user. D3 Keep one pre-apply guard module; remove everything that mutates servers from scripts.
