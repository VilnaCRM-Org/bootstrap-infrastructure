# Host-owned follow-ups (issue 749, S38.1, attempt 2)

Everything below needs a change to a host-owned path (`pulumi/clusters/*`,
`docs/*`, `Makefile`, `pyproject.toml`, `AGENTS.md`, `.github/CODEOWNERS`,
`scripts/governance_paths.py`). This attempt did not edit any of them. Each
item gives the exact text or change to apply.

## 1. H3 residual-risk note for docs/contabo-provider.md

Add, in the "Workflow and availability" section (or a new subsection right
after it):

> **Residual risk (H3):** splitting the workflow into a credentialed job
> (runs the Pulumi program) and a credential-free job (runs `check`,
> `digest`, `summarize`) removes the credential from the analysis step, but
> `preview`/`up` in the credentialed job still execute the PR-head Pulumi
> program with live Contabo and R2 credentials in that one job's
> environment. A malicious `__main__.py` in a same-repository PR (the only
> kind intake accepts) could still exfiltrate those credentials from within
> that job. Mitigations already in place: intake restricts commands to
> write-permission maintainers on same-repository, open PRs; every
> destructive/reinstall operation shown in the preview is refused by the guard
> (effects outside the Pulumi plan are not covered); `up` additionally requires @Kravalg's environment
> approval and a digest match against the previously reviewed preview. No
> further mitigation is implemented in this PR; a stronger isolation (for
> example, running the credentialed step in a dedicated, network-restricted
> runner) is a separate, reviewed follow-up.

## 2. docs/github-actions-secrets.md — replace the Contabo section

Replace the paragraph that currently reads "The four credentials are
organization secrets ... The durable Pulumi backend comes from the
repository variable `PULUMI_BACKEND_URL` (open owner decision, see
`docs/contabo-provider.md`). The workflow does nothing until the owner
merges it." with:

> The four Contabo credentials are organization secrets with visibility
> limited to `VilnaCRM-Org/bootstrap-infrastructure`. Any workflow in this
> repository can read them from any branch without an approval, and fork
> pull requests do not receive them. The owner accepted this risk on
> 2026-12-17, because only maintainers with write access can push. No
> environment secrets and no migration are planned.
>
> The state backend is Cloudflare R2 (FR-12, supersedes the
> `PULUMI_ACCESS_TOKEN`/Pulumi Cloud option): organization secrets
> `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `PULUMI_CONFIG_PASSPHRASE`
> (same visibility and risk acceptance as above) and organization variable
> `R2_ACCOUNT_ID` (not secret). They are mapped to
> `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`PULUMI_CONFIG_PASSPHRASE`
> only on the login, preview and up steps of `contabo-pr-commands.yml` and
> on the one export step of `contabo-state-backup.yml`; `check`, `digest`
> and `summarize` never see them. `PULUMI_ACCESS_TOKEN` and
> `vars.PULUMI_BACKEND_URL` are no longer read anywhere. See
> `docs/state-backend.md` for the bootstrap procedure.
>
> `issue_comment` workflows always run from the default branch, so a
> deployment branch policy gates nothing. The approval for `up` is the
> required reviewer of the `test` and `prod` GitHub environments. Required
> settings for both environments: required reviewer `@Kravalg` only,
> prevent self-review on, admin bypass off. The apply-plan job reads
> `GET /repos/{repo}/environments/{env}` before any secret-bearing step and
> fails closed unless those settings hold. The environments do not protect
> the secrets. The workflow touches no AWS account and writes no secret
> into evidence or state.

## 3. docs/README.md — disambiguate the retired `/pulumi` path

Immediately after the existing sentence "The PR-comment deployment path
(`/pulumi test plan`, `/pulumi test up`, `/pulumi prod plan`, and
`/pulumi prod up`) is retired: its workflows were deleted with AWS and these
comments no longer start anything in this repository.", add:

> A separate, narrower `/pulumi test|prod preview|up` comment path exists
> only for the Contabo hosting stack (issue 749,
> `.github/workflows/contabo-pr-commands.yml`): it uses `preview`/`up`, not
> `plan`, and it only ever touches the Contabo `pulumi/clusters` project and
> the R2 state backend, never an AWS account. See
> `docs/contabo-provider.md`.

## 4. Makefile targets

Add, near the other `uv run python scripts/...` targets:

```makefile
state-backend-preview: ## Preview the Cloudflare R2 state-backend bootstrap stack.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python scripts/contabo_state_backend.py preview

state-backend-up: ## Preview, then apply the Cloudflare R2 state-backend bootstrap stack.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python scripts/contabo_state_backend.py up
```

Both need `secret-tool` and `gh` available in the Docker image/compose
service that `$(COMPOSE_SERVICE)` resolves to; this is a local/owner-run
target (see `docs/state-backend.md`), not part of `make ci`/`make ci-pr`.

## 5. pyproject.toml

- `[tool.deptry] extend_exclude`: add `"spikes/contabo-provider/state-backend"`
  (the host renames to `"pulumi/state-backend"`) next to the existing
  `"pulumi/clusters"` entry — **verified**: `uv run deptry .` currently
  reports `DEP001` on `pulumi_cloudflare`, `pulumi_github`, `pulumi_random`
  and `_token_digest` from `spikes/contabo-provider/state-backend/__main__.py`
  without this exclude.
- `[tool.deptry] known_first_party`: add `"contabo_state_backend"` next to
  the existing `"contabo_preapply_guard"`/`"contabo_stack"` entries.
- `[tool.bandit] targets`: unchanged; `scripts/contabo_state_backend.py` is
  already covered by the existing `"scripts"` entry.

## 6. tests/pulumi/test_quality_contracts.py

Mirror the same `known_first_party` addition (`"contabo_state_backend"`) in
whatever list this file asserts stays byte-equal to pyproject's
`known_first_party` (it already mirrors `contabo_preapply_guard` and
`contabo_stack`).

## 7. .github/CODEOWNERS and scripts/governance_paths.py

Add, next to the existing `/pulumi/clusters/` and
`/docs/contabo-provider.md` lines:

```
/pulumi/state-backend/                              @Kravalg
/docs/state-backend.md                              @Kravalg
```

And the matching globs in `scripts/governance_paths.py`'s
`GOVERNANCE_PATH_GLOBS` tuple (keep it byte-equal to the CODEOWNERS
`@Kravalg` lines per that module's own docstring):

```python
    "/pulumi/state-backend/",
    "/docs/state-backend.md",
```

`/scripts/` and `/.github/workflows/` are already governance globs, so
`scripts/contabo_state_backend.py` and
`.github/workflows/contabo-state-backup.yml` are already covered.

## 8. Rename handoff (unchanged from attempt 1, still pending)

- `pyproject.toml` `known_first_party` and `tests/pulumi/test_quality_contracts.py`
  already carry `contabo_preapply_guard`/`contabo_stack` from the attempt-1
  rename; add `contabo_state_backend` now too (item 5/6 above).
- When moving `spikes/contabo-provider/state-backend/` to
  `pulumi/state-backend/`, update `PROJECT_DIR` in
  `scripts/contabo_state_backend.py` (currently computed as
  `spikes/contabo-provider/state-backend` relative to the repo root) and the
  path mentions in this runbook and in `Pulumi.yaml`'s description, then
  move `specs/issue-749-contabo-stack/state-backend-runbook.md` to
  `docs/state-backend.md` (update its own self-references).
- `make test-ty`'s `--exclude pulumi/state-backend` already anticipates this
  move (present in the current `Makefile`); no further Makefile change is
  needed there.

## 9. Stack-name mapping note for docs/contabo-provider.md

The "Workflow and availability" section should record: the Pulumi *backend*
stack names are `test`/`prod` (one per R2-bucket object), matching the
comment environment one for one; the *config/guard* stack names stay
`rehearsal`/`main` (FR-1..FR-11's vocabulary) and are selected into the
`test`/`prod` backend stacks with `--config-file`. See
`docs/state-backend.md` ("Ongoing operation") for the detail.

## 10. L1 docstring: `docs/contabo-provider.md` no longer needs the
`--allow-open-cidr` override line

The provider-facts table (P1 row) and any other mention of
`--allow-open-cidr` should be updated to say the firewall guard has no
override at all (the flag and its code no longer exist, `scripts/contabo_*.py`
has no `allow_open`/`allow-open-cidr` string left — see
`tests/unit/test_contabo_preapply_guard.py::test_firewall_command_has_no_allow_open_override`).
