---
provider_version: 0.1.44
reviewed_by: ""
reviewed_on: ""
content_sha256: ""
---

# Contabo hosting stack record (issue 749, S38.1)

## Purpose

This record covers the permanent Contabo stack. It replaces the earlier
"order, test and cancel" spike. The stack declares the servers the platform
keeps, on the Contabo Terraform provider (`contabo/contabo`) bridged into
Pulumi as a parameterized package. It states how the provider is pinned, how
each reported provider problem (P1 to P5) is verified or guarded, the
wrapper-script fallback decision, the import procedure, the open state-backend
decision and the cost.

| Path | Role |
| --- | --- |
| `pulumi/clusters/` (Pulumi project `contabo-clusters`) | `Pulumi.yaml` with the exact pin, `__main__.py`, committed non-secret `Pulumi.main.yaml` and `Pulumi.rehearsal.yaml` |
| `scripts/contabo_preapply_guard.py` | Pre-apply guards: `pin`, `sign`, `firewall`, `product`, `preview`, `nodes`, `unset` |
| `scripts/contabo_stack.py` | Read-only Contabo API client and the `discover`, `check`, `digest`, `summarize` and `authorize` subcommands |
| `.github/workflows/contabo-pr-commands.yml` | `/pulumi test|prod preview|up` PR-comment workflow |

No script or workflow in this repository orders, cancels, deletes or
reinstalls a Contabo server. The API client sends only `GET` requests to
`https://api.contabo.com`. Its only other request is the OAuth2 password-grant
token request. RFC 6749 requires that request to be a `POST` to the fixed
identity-provider URL, and it reads or changes no Contabo resource. A unit
test fails if the client gains any other verb or any cancel, delete,
reinstall, order or create function.

## Pin and bump procedure

The provider is pinned in the project `Pulumi.yaml` under `packages.contabo`,
with `source: terraform-provider` and `parameters: [contabo/contabo, 0.1.44]`.
Ranges and operators (`>=`, `^`, `~`) are rejected. The `pin` guard passes
only when all of the following hold:

- The pinned version equals `provider_version` in this file's front matter.
- `reviewed_by` and `reviewed_on` are filled in.
- `content_sha256` equals the SHA-256 of `provider_version`, a newline and
  this file's body, which is everything after the front matter. Because the
  hash covers the version, changing only `provider_version` in the front
  matter, even together with the pin, fails until the record is signed again.

The `apply` job of the workflow runs `pin` before every `up`, so an unsigned
or stale record blocks every apply.

To bump the provider:

1. Change the version in `Pulumi.yaml`. The `pin` guard now fails.
2. Re-read this record and the provider changelog for changes to P1 to P5,
   to the `Instance` or `Firewall` schema, and to which properties force a
   reinstall or replacement.
3. Run `/pulumi test preview` and `/pulumi prod preview` on the bump PR and
   compare the operation digests and changed properties with the previous
   pin. A bump must not turn any step into `replace`, `delete` or a change of
   `userData`, `imageId`, `rootPassword` or `sshKeys`. The guard refuses
   those in any case.
4. Update the P1 to P5 table below where the evidence changed.
5. Sign the record:

   ```bash
   uv run python scripts/contabo_preapply_guard.py sign \
     --pulumi-yaml <project dir>/Pulumi.yaml \
     --record <this record> \
     --reviewed-by <github-handle> --reviewed-on <YYYY-MM-DD>
   ```

   `sign` needs a new `reviewed_by`/`reviewed_on` pair. It rewrites
   `provider_version`, `reviewed_by`, `reviewed_on` and `content_sha256`
   through a temporary file, so a failed write leaves the record unchanged.
   Any later edit to the body or to `provider_version` invalidates the
   signature. This record is CODEOWNERS-reviewed.

The generated SDK is not committed. CI reads the exact version from
`Pulumi.yaml` with the guard's `read_pinned_version`, runs
`pulumi package add terraform-provider contabo/contabo <that version>` and
`pulumi install` in the PR-head program directory, and fails if that step
rewrote `Pulumi.yaml`. The `terraform-provider` bridge plugin is the version
that the pinned Pulumi CLI 3.223.0 (checksum-verified) resolves.

## Provider facts P1 to P5

Nothing is verified by destroying, cancelling or reinstalling a server.
`method` is either a preview or other non-destructive check, or documented
behaviour plus the guard that enforces it. `PENDING-until-merge` marks
evidence that needs a live preview. The workflow cannot run before merge (see
"Workflow availability"), and that evidence is not a merge precondition.

| Id | Problem | Method | Status | Guard |
| --- | --- | --- | --- | --- |
| P1 | An empty firewall `src_cidr` is reported to panic the provider | Documented behaviour plus guard enforcement. A panic is never provoked on purpose. | Guard enforced and unit-tested. Live reproduction: not attempted. | `firewall` rejects a missing or empty `src_cidr`, empty or invalid networks and `0.0.0.0/0` or `::/0` (unless `--allow-open-cidr`), in the object and the block-list shape, on the committed stack config and on the preview JSON. `__main__.py` refuses an empty `firewallSourceIpv4`. |
| P2 | A `product_id` change is reported as silently ignored | Preview and non-destructive check. Read-only `discover` reports each instance's `productId`. `check` compares it with the declared `productId`, and a preview with a different `productId` must show no update. | PENDING-until-merge (live preview and `discover`) | `contabo_stack.py check` (`product`) fails on a mismatch for imported nodes (by instance id) and created nodes (by display name). `unset-product` refuses `up` while the product id is a placeholder. A product upgrade is a Contabo-side human step, followed by aligning the config. |
| P3 | Destroy is reported to return HTTP 422 | Documented behaviour plus guard enforcement. Never verified by a destroy. | Guard enforced and unit-tested | Every instance and the firewall have `protect=True` and `retain_on_delete=True`. `preview` refuses `delete`, `replace`, `create-replacement`, `delete-replaced`, `import-replacement`, `discard` and `discard-replaced` on instances and firewalls. There is no override flag. |
| P4 | Changing `userData`, `imageId`, `rootPassword` or `sshKeys` reinstalls (wipes) the server | Documented behaviour plus guard enforcement. Preview check: the import preview of the benchmark VPS must show an `import` step with no change to these fields. | Guard enforced and unit-tested. Import preview: PENDING-until-merge. | Every instance has `ignore_changes` on exactly these four properties. `preview` requires that exact set and refuses any step, including a plain `update`, whose changed properties include one of them. |
| P5 | A cancellation cannot be reversed (no uncancel call) | Documented API behaviour (Contabo API reference: no uncancel operation). Never observed by cancelling. | Documented. Guard enforced. | No code path cancels. The API client is `GET`-only (unit test). `protect` plus `retain_on_delete` keep the server even if state is removed. |

## Wrapper-script fallback (decision, not code)

Decision: keep the bridged provider. A Python wrapper over the Contabo API
would replace the `contabo.Instance` or `contabo.Firewall` resource only if
one of these happens:

- A preview reproduces a panic or silent data loss that no pre-apply guard
  can prevent.
- A provider bump changes P1 to P5 so that saved-plan applies are no longer
  safe. One example is a property that replaces or reinstalls but is not
  reported in the preview diff.
- The import preview of the benchmark VPS cannot be made drift-free on the
  protected fields.

Scope if triggered: the wrapper would validate firewall sources before any
call (P1), compare product ids and refuse a mismatch (P2), and never call a
cancel, reinstall or delete endpoint (P3 to P5). Its mutating endpoints, and
their confirmation and audit design, need their own reviewed issue and PR.
This PR contains no wrapper code and no mutating call. The owner (@Kravalg)
decides the switch. @dmytrocraft may propose it with the preview evidence
attached.

## Import procedure (benchmark VPS into `main`)

The benchmark VPS 8 NVMe (212.90.121.155) was ordered by the owner on
2026-12-16 and is shared with other work. It becomes `main-1` by import. No
second server is ordered for it.

1. Run read-only discovery with the `CNTB_OAUTH2_*` variables set, without
   printing them:

   ```bash
   uv run python scripts/contabo_stack.py discover --output instances.json
   ```

   It prints `instance <id> <displayName>` lines only. The file holds id,
   name, product id, region, status and primary IPv4, and no credential or
   instance secret.
2. In `Pulumi.main.yaml`, replace `REPLACE_WITH_BENCHMARK_INSTANCE_ID` with
   the instance id of 212.90.121.155. Add the same `displayName` that
   `discover` reports, so the import shows no display-name drift. Replace
   `REPLACE_WITH_CLOUD_VPS_8_NVME_PRODUCT_ID` (both stack files) with the
   product id that `discover` reports for that instance.
3. Open the PR and comment `/pulumi prod preview`. The preview must show
   `import` for `main-1` with no change to `userData`, `imageId`,
   `rootPassword` or `sshKeys`, and `create` only for `main-2` and `main-3`.
   The guard refuses a `create` in place of the import, more creates than
   declared nodes, and any delete or replace.
4. Only after the owner decides to order the remaining nodes:
   `/pulumi prod up` from a maintainer other than @Kravalg, then @Kravalg
   approves the `prod` environment. The `apply` job re-previews the same head
   SHA, requires the same operation digest and applies only that saved plan.
5. Until step 2 is done, `unset-import` and `unset-product` refuse `up`. A
   preview still runs. `__main__.py` then skips the placeholder import with a
   warning, so `main-1` appears as a `create`.

## State backend: Cloudflare R2 (owner decision 2026-12-17)

Pulumi state lives in one Cloudflare R2 bucket, `vilnacrm-pulumi-state`,
through Pulumi's S3 backend, with the stacks `test` and `prod` in it and a
passphrase secrets provider. This supersedes ADR-49 (Pulumi Cloud Free) for
the Contabo stacks. The bucket, its scoped token, the passphrase and the
GitHub organization secrets and variable are created by the bootstrap project
`pulumi/state-backend/`, never by hand. `docs/state-backend.md` is the
runbook and owner setup. The workflow builds the login URL from the
organization variable `R2_ACCOUNT_ID`, maps the R2 keys and the passphrase
only on the login, preview and `up` steps, and refuses `up` while
`R2_ACCOUNT_ID` is empty. The R2 query parameters must be re-verified against
the Pulumi documentation at the first operator apply. A daily workflow
exports both stacks, encrypts them and keeps them as a 90-day artifact
(`.github/workflows/contabo-state-backup.yml`, no Contabo credentials).

Backend stack names are `test` and `prod`. The committed config and guard
vocabulary stays `rehearsal` (selected into `test`) and `main` (selected into
`prod`) through `--config-file`.

## Workflow and availability

- Commands: `/pulumi test preview|up` uses the `rehearsal` stack and the
  `test` environment. `/pulumi prod preview|up` uses the `main` stack and the
  `prod` environment. This mapping is open question OQ-3.
- Intake accepts only comments on open, unmerged pull requests whose head
  repository is this repository, from commenters with `write`, `maintain` or
  `admin` permission. `up` must come from a maintainer other than @Kravalg.
  Intake pins the exact head SHA. A re-run by anyone other than the original
  commenter is skipped.
- Guards and helpers run from the trusted default-branch checkout
  (`github.sha`). The PR-head checkout is used only as the Pulumi program
  directory.
- `apply` runs in the protected environment after @Kravalg approves. Before
  any secret, it checks the environment: required reviewer @Kravalg only,
  `prevent_self_review` true, admin bypass off. It then checks that the PR is
  still open at the previewed head, re-previews, runs every guard, requires
  the preview digest and runs `pulumi up --plan` on its own saved plan.
  Apply concurrency never cancels a run in progress.
- `issue_comment` workflows run only from the default branch, so this
  workflow is inert until the owner merges it. Before merge, its acceptance
  is static (YAML lint and the contract tests in
  `tests/unit/test_contabo_workflow_contract.py`). All live evidence above is
  PENDING-until-merge, or comes from a read-only operator preview (no `up`).
- Residual risk: the workflow is split into credentialed jobs (run the
  Pulumi program) and credential-free jobs (`check`, `digest`, `summarize`),
  but `preview` and `up` still execute the PR-head Pulumi program with the
  Contabo and R2 credentials in that job. A malicious same-repository PR from
  a write-access maintainer could misuse them. Intake limits commands to such
  maintainers, the guard refuses every destructive or reinstall step, and
  `up` needs @Kravalg's environment approval and a matching digest.
  Stronger isolation is a separate follow-up.

## Cost

- Existing servers are kept. The benchmark VPS is already paid for and is
  imported, not ordered again.
- At most 4 Cloud VPS 8 NVMe servers in total across both stack files:
  3 in `main` (including the imported benchmark VPS) and 1 in `rehearsal`.
  The `nodes` guard enforces this on the committed config. The `creates`
  guard limits every preview to the declared, non-imported nodes.
- Price (Cloud VPS 8 NVMe, EU): 12.70 EUR net a month per server plus 20 percent VAT (15.24 EUR).
  The steady state of 4 servers costs 60.96 EUR a month including VAT. The
  the 2 `main` servers still to order cost 30.48 EUR a month including VAT.
  The `rehearsal` node is a UK VPS the owner ordered by hand on a monthly
  term; it is imported, not ordered. The owner's note puts the UK region at
  3.25 EUR, and it is unverified whether that is the region fee or the base
  price. Confirm it against the Contabo order page or the API `discover`
  output before the cost ledger (S30.4) records it.
- Nothing is ordered by CI on its own. A server can be ordered only by an
  approved `/pulumi ... up` whose reviewed preview shows a `create` for a
  declared node. The PR that adds this stack orders nothing.

## Open questions

- OQ-1: resolved, Cloudflare R2 (above).
- OQ-2: region of the `rehearsal` node. The committed value `UK` is a
  proposal until the owner confirms it.
- OQ-3: the stack-to-environment mapping (`test` to `rehearsal`, `prod` to
  `main`).
- OQ-4: whether the benchmark VPS is the first `main` node (committed as
  `main-1`).
- Firewall source: both stack files allow inbound TCP 22 and 6443 only from
  212.90.121.155/32. The firewall is not attached to any instance.
  Attaching it, and the final source list, is a separate reviewed change,
  because attaching restricts inbound traffic on the shared benchmark server.
