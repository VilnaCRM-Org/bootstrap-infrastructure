# Run summary: do-sdlc-implement, issue 749 (S38.1 Contabo stack)

- Attempt: 1/5 (`attempts.json` key `["issue-749-contabo-stack","do-sdlc-implement","caller","bootstrap","<no-environment>"]`, owner `claude-session-local_ce30690e-749`, reservation token matches `.reservation-749.txt`). The implementer did not increment or close the reservation; the caller owns that.
- Verdict: IMPLEMENTED with open items (below). Not committed.
- Sandbox: `vilna-sbx-s38-1-contabo` (attestation `vilnacrm-sdlc-sandbox/v1`). No credentials, no Docker, network only through the allowlist proxy (used only for `uv sync --frozen` of the locked dependencies).
- Source SHA: NOT BOUND. `/workspace` is not a git repository and the attestation names no source SHA. The host collect step must bind the result to its base SHA.
- Evidence class: everything below is fixture/static evidence. There is no live Contabo, GitHub or Pulumi evidence (PENDING-until-merge by design).

## Changed paths

Added:

- `scripts/contabo_stack.py`
- `tests/unit/test_contabo_stack.py`
- `tests/unit/test_contabo_workflow_contract.py`
- `.github/workflows/contabo-pr-commands.yml`
- `spikes/contabo-provider/Pulumi.main.yaml`
- `spikes/contabo-provider/Pulumi.rehearsal.yaml`
- `specs/issue-749-contabo-stack/run-summary.md` (this file)

Modified:

- `scripts/contabo_preapply_guard.py`
- `tests/unit/test_contabo_preapply_guard.py`
- `spikes/contabo-provider/Pulumi.yaml`
- `spikes/contabo-provider/__main__.py`
- `spikes/contabo-provider/requirements.txt`
- `spikes/contabo-provider/.gitignore`
- `docs/spikes/contabo-provider.md`

Deleted (exactly the three named):

- `scripts/contabo_spike_run.py`
- `tests/unit/test_contabo_spike_run.py`
- `.github/workflows/contabo-provider-spike.yml`

Local artifacts outside the owned paths: `/workspace/.venv` (from `uv run --frozen`). It was left in place so validation can be re-run, and the host collect step ignores it. `.coverage` and the `__pycache__` directories were removed.

## Validation (exact results)

| Command | Result |
| --- | --- |
| `uv run --frozen pytest -p no:cacheprovider tests/unit/test_contabo_*.py --cov=scripts --cov-branch --cov-report=term-missing` | `248 passed`. `scripts/contabo_preapply_guard.py 561 stmts, 0 miss, 208 branches, 0 partial, 100%`. `scripts/contabo_stack.py 364 stmts, 0 miss, 84 branches, 0 partial, 100%` |
| `uv run --frozen ruff check` (6 owned .py files) | `All checks passed!` (C90 mccabe max 10, line length 88 from pyproject) |
| `uv run --frozen ruff format --check` (same 6 files) | `6 files already formatted` |
| `uv run --frozen ty check --extra-search-path scripts` (both scripts and the 3 test files, default rules) | `All checks passed!` |
| `uv run --frozen ty check` with the `make test-ty` flags, on both scripts | `All checks passed!` |
| `uv run --frozen ty check` on `spikes/contabo-provider/__main__.py` | 1 diagnostic: `unresolved-import pulumi_contabo`. The SDK is generated in CI and never committed. See the open items. |
| `uv run --frozen bandit -c pyproject.toml scripts/contabo_preapply_guard.py scripts/contabo_stack.py spikes/contabo-provider/__main__.py` | `No issues identified` (0 at every severity; the two `# nosec B310` fixed-URL annotations are kept from the reviewed spike client) |
| `uv run --frozen yamllint -c .yamllint.yml` (workflow and 3 stack YAML files) | clean |
| `uv run --frozen deptry .` | `Success! No dependency issues found.` |
| `uv run --frozen vulture --min-confidence 80` (both scripts) | clean |
| `uv run --frozen pytest tests/unit/test_deployment_scopes.py tests/pulumi/test_quality_contracts.py` (adjacent, not owned) | `269 passed` |
| `contabo_preapply_guard.py nodes` / `firewall --stack-config` on the committed stack files | ok |
| `contabo_preapply_guard.py unset --operation up` on `Pulumi.main.yaml` | exit 1 (`unset-import` and `unset-product` fire, as intended) |
| `contabo_preapply_guard.py pin` on the committed record | exit 1: record unsigned (empty `reviewed_by`, `reviewed_on`, `content_sha256`). This is expected; the caller signs. |
| `grep ack_manual_cancel\|ack-manual-cancel\|workflow_dispatch\|"PUT"\|"PATCH"\|"DELETE"` over `scripts/contabo_*.py` and `.github/workflows/contabo-*.yml` | no match |
| actionlint, shellcheck | NOT RUN: neither is installed in the sandbox, and installing them is not authorized. `make test-actionlint` must cover the workflow in CI. |

## What was implemented

1. Pulumi project (`spikes/contabo-provider/`):
   - `Pulumi.yaml` (`contabo-clusters`, `packages.contabo` pinned to `terraform-provider [contabo/contabo, 0.1.44]`).
   - `__main__.py`: a `contabo.Instance` per config node with `protect=True`, `retain_on_delete=True`, `ignore_changes` on the four reinstall fields and `import_` from `importId`, plus an unattached protected firewall in the block-list shape that refuses an empty source list.
   - Stack files: main has 3 nodes, the first with `REPLACE_WITH_BENCHMARK_INSTANCE_ID`; rehearsal has 1 node.
   - `requirements.txt` pins `pulumi==3.223.0`. `.gitignore` no longer ignores `Pulumi.*.yaml`.
2. Guard:
   - `ack_manual_cancel` and the override flag are removed.
   - The preview check refuses delete, replace, create-replacement, delete-replaced, import-replacement, discard and discard-replaced on instances and firewalls. It refuses `userData`, `imageId`, `rootPassword` or `sshKeys` among the changed properties (`diffReasons`, `replaceReasons`, `diffs`, `detailedDiff`) on any step. It requires `protect` and `retainOnDelete`, and an exact four-name `ignoreChanges`.
   - New: stack-config parsing (refuses `secure:` values), `nodes` (at most 4 in total, main 3, rehearsal 1, each stack exactly once, no instance imported twice), `creates` (creates at most the declared non-imported nodes; refuses a create in place of an import), and `unset-import`/`unset-product`, which fire only for `up`.
   - The CLI now prints a JSON list of results.
3. `scripts/contabo_stack.py`:
   - `PROJECT_DIR` constant. `OAuthTokenSource` (password grant). `ContaboReadClient`: GET only, two allow-listed paths, fixed host, redirects refused, one token refresh on 401, full pagination.
   - Redaction. Subcommands `discover`, `check`, `digest`, `summarize` and `authorize`.
   - The AST and runtime tests assert that the client sends only GET and that the only POST is the token request to `AUTH_URL`.
4. Workflow:
   - Jobs: `intake`, `reject`, `preview`, `report`, `apply`, `apply-report`. `issue_comment: created` is the only trigger, and `permissions: {}` is set at workflow level.
   - There are no `${{ }}` expressions in `run:` blocks. Secrets appear only on the three named credential steps.
   - Trusted/head double checkout with `persist-credentials: false`.
   - In `apply`, the protection check runs as step 0, before any secret. The stale-head check, the backend fail-closed check, every guard and the digest equality all run before `up --plan`.
   - Apply concurrency is `contabo-apply` with `cancel-in-progress: false`. Re-runs by anyone but the commenter are skipped.
5. Record: rewritten as the stack record with empty signature fields. It covers the pin and bump procedure, P1 to P5 (method and status), the wrapper-fallback decision, the import procedure, ADR-49 as OPEN, inert-until-merge and cost.

## Decisions and deviations the caller should review

- OAuth token POST. The delegation message said "no POST anywhere". The brief file says "GET only; OAuth password grant". The password grant requires a POST to the token endpoint (RFC 6749 sections 3.2 and 4.3). So there is exactly one POST, isolated in `OAuthTokenSource` and sent to the fixed `AUTH_URL`; every Contabo API request is GET. A unit test pins this. If a strict zero-POST rule is required, a pre-issued token flow is needed instead, which is a design change.
- `productId` is a placeholder (`REPLACE_WITH_CLOUD_VPS_8_NVME_PRODUCT_ID`) in both stacks, because the real product id is unknown to this run. A new `unset-product` guard refuses `up` until it is set from `discover`. As a result, the rehearsal file is not fully placeholder-free.
- The rehearsal region `UK` is a proposal (OQ-2).
- The firewall source is `212.90.121.155/32`, on TCP 22 and 6443, and the firewall is not attached to any instance. Final sources and attachment are a separate reviewed change.
- A placeholder `importId` is skipped by `__main__.py` with a warning, so previews still run and show a `create`, which the create cap allows. `up` is refused by `unset-import`.
- A second renamed path, the record, is referenced through one constant `RECORD_PATH` in `contabo_stack.py` and one workflow env `RECORD_PATH`.
- State backend: only `PULUMI_ACCESS_TOKEN` (option A) is mapped. Option B would need static `AWS_*`-named storage keys in a workflow, which AGENTS.md rule 13 forbids without an owner decision, so it is left as a documented follow-up. `up` fails closed without `vars.PULUMI_BACKEND_URL` in both the preview and apply jobs.
- `check` reads the `discover --output` file instead of calling the API itself, so only `discover` touches the network.
- The contract test lives in `tests/unit/` (per the brief) rather than `tests/pulumi/` (per epics-stories S4).
- Residual GitHub behaviour: a newer pending run in the same concurrency group replaces an older pending one even with `cancel-in-progress: false`. A queued second `up` can supersede a first one that is waiting in the queue. A running apply is never cancelled.

## Not completed, blocked, or handed off

- BLOCKED (tool missing): actionlint and shellcheck on the workflow. Required check not satisfied; run `make test-actionlint` in CI.
- PENDING-until-merge (by design): the live import preview (P4), P2 drift evidence, and any `discover` output. No live claim is made.
- Caller action: sign `docs/spikes/contabo-provider.md` with `contabo_preapply_guard.py sign` after review. Until then, `pin` fails and blocks every `up`.
- Host handoff, outside the ownership boundary:
  - `pyproject.toml` `known_first_party` still lists `contabo_spike_run` and lacks `contabo_stack`, and `tests/pulumi/test_quality_contracts.py` mirrors that list. Both pass today but are stale.
  - CODEOWNERS and the governance globs (`scripts/governance_paths.py`).
  - `docs/github-actions-secrets.md`: the new `PULUMI_ACCESS_TOKEN` secret, `vars.PULUMI_BACKEND_URL`, and the `test`/`prod` environment settings.
- Host rename handoff: when moving `spikes/contabo-provider` to `pulumi/clusters` and the record to `docs/contabo-provider.md`, update:
  - `PROJECT_DIR` and `RECORD_PATH` in `scripts/contabo_stack.py`;
  - the workflow env `PROJECT_DIR` and `RECORD_PATH`;
  - the path mentions in the record body and in the `Pulumi.yaml` description, then re-sign.
- Host risk after the rename: `make test-ty` scans `pulumi/`, so the uncommitted generated `pulumi_contabo` import in `pulumi/clusters/__main__.py` will fail ty (`unresolved-import`). The repo bandit, vulture and coverage targets will also start including that program. A reviewed scope decision is needed (for example, an explicit exclude for the generated-SDK program). No suppression was added here.
- Not run, because Docker is unavailable: `make ci-pr`, `make test-coverage` (repo-wide combined coverage), `make test-security`, `make test-guardrails`.
