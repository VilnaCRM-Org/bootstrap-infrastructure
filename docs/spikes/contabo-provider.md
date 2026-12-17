---
provider_version: 0.1.44
reviewed_by: ""
reviewed_on: ""
content_sha256: ""
---

# Contabo provider spike (issue 749, S38.1)

## Purpose

The E1 Pulumi stacks are planned on the Contabo Terraform provider
(`contabo/contabo`) bridged into Pulumi as a parameterized package. Five
problems are reported for that provider. This record states, for each one,
whether a live run on scratch servers reproduced it or ruled it out, and which
guard or manual step covers it. It also records the wrapper-script fallback.

The scratch program is `spikes/contabo-provider/`. The runner is
`scripts/contabo_spike_run.py`. The pre-apply guards are
`scripts/contabo_preapply_guard.py`. The manual workflow is
`.github/workflows/contabo-provider-spike.yml`.

## Pin and bump procedure

The provider is pinned in `spikes/contabo-provider/Pulumi.yaml` under
`packages.contabo`, with `source: terraform-provider` and
`parameters: [contabo/contabo, 0.1.44]`. Ranges and operators (`>=`, `^`, `~`)
are rejected. The `pin` guard passes only when all of the following hold:

- The pinned version equals `provider_version` in this file's front matter.
- `reviewed_by` and `reviewed_on` are filled in.
- `content_sha256` equals the SHA-256 of `provider_version`, a newline and
  this file's body, which is everything after the front matter. Because the
  hash covers the version, changing only `provider_version` in the front
  matter, even together with the pin, fails until the record is signed again.

To bump the provider:

1. Change the version in `Pulumi.yaml`. The `pin` guard now fails.
2. Re-read this record and the provider changelog.
3. Re-run the affected spike scenarios through the workflow and update the
   evidence below.
4. Sign the record:

   ```bash
   uv run python scripts/contabo_preapply_guard.py sign \
     --pulumi-yaml spikes/contabo-provider/Pulumi.yaml \
     --record docs/spikes/contabo-provider.md \
     --reviewed-by <github-handle> --reviewed-on <YYYY-MM-DD>
   ```

   `sign` needs a new `reviewed_by`/`reviewed_on` pair. It rewrites
   `provider_version`, `reviewed_by`, `reviewed_on` and `content_sha256`. Any
   later edit to the body or to `provider_version` invalidates the signature.
   This record is CODEOWNERS-reviewed.

The generated SDK is not committed. CI runs
`pulumi package add terraform-provider contabo/contabo 0.1.44` and
`pulumi install` in the scratch program. It then fails if that step rewrote
the pin in `Pulumi.yaml`.

The `terraform-provider` bridge plugin is not pinned separately. It is the
version that the pinned Pulumi CLI (3.223.0) resolves. The workflow saves
`pulumi plugin ls --json`, and the runner records each plugin's name, kind and
version in the evidence field `pulumiPlugins`. Bridge plugin version used by
the live run: PENDING live run.

## Workflow prerequisites

- The four secrets `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`,
  `CONTABO_API_USER` and `CONTABO_API_PASSWORD` live only in the protected
  GitHub Environment `contabo`. That environment needs @Kravalg as
  required reviewer, with self-review prevented, and `main`-only deployments
  through a custom deployment branch rule.
- Organization or repository copies of the same secret names must be removed
  or de-scoped before the first dispatch. Otherwise a workflow copy that omits
  `environment:` would still resolve them without review.
- An owner creates the environment before the first dispatch, because GitHub
  creates an unknown environment unprotected on first use.
- The `live` job also requires `github.ref == 'refs/heads/main'`, in addition
  to the environment's branch rule.
- Only the `live` job uses the environment. Only the steps that call the
  Contabo API (the scenario step and the always-run cleanup step) get the
  `CNTB_OAUTH2_*` variables. The `static` job gets no secrets.
- The `live` job runs `uv sync --frozen` before any step has credentials. The
  steps with credentials use `uv run --frozen --no-sync`, so no dependency is
  built or installed while the secrets are present.

## Problems P1-P5

| Id | Problem | Result | Evidence | Guard or manual step |
| --- | --- | --- | --- | --- |
| P1 | Empty firewall `src_cidr` is reported to panic the provider | PENDING live run | PENDING live run (`firewall` scenario: `previewPanicSeen`, `upPanicSeen`, `upExitCode`) | `contabo_preapply_guard.py firewall` rejects a missing `src_cidr`, empty lists or strings, invalid networks, and `0.0.0.0/0` or `::/0` without `--allow-open-cidr` |
| P2 | A `product_id` change is reported as silently ignored | PENDING live run (preview-only, never applied) | PENDING live run (`all` scenario: `product-preview` phase preview operation and API `productId`) | `contabo_preapply_guard.py product` fails when the desired product differs from the API product |
| P3 | Destroy is reported to return HTTP 422 | PENDING live run | PENDING live run (`destroy` phase: `destroyExitCode`, `http422Seen`, cancellation HTTP codes) | `contabo_preapply_guard.py preview` rejects an instance delete or replace without `--ack-manual-cancel`; cancellation is a manual API step |
| P4 | A `user_data`/`image_id` change is reported to reinstall the server | PENDING live run | PENDING live run (`reinstall` phase: plan op, `instanceIdKept`, status after apply, with and without `ignoreChanges`) | `contabo_preapply_guard.py preview` requires `userData` and `imageId` in `ignoreChanges` and rejects changes to `userData`, `imageId`, `rootPassword` or `sshKeys` |
| P5a | A cancellation cannot be reversed | PENDING live run for `cancelDate`. That no uncancel call exists is documented API behaviour (source: Contabo API reference, no uncancel operation), not observed | PENDING live run (`cancel-reversal` phase: `cancelDate` after cancel, `uncancelEndpoint: null`, `uncancelEndpointSource: "documented"`) | The runner cancels only ids it created; manual steps below |
| P5b | cloud-init `user_data` works only on Contabo default images, not on custom images | Not observable through the API (`cloudInit: "not-observable-via-api"`). Default image: PENDING manual observation. Custom image: not tested, no custom image is ordered | PENDING live run (`reinstall` phase: `cloudInitPayloadMatches` per instance, which compares the API read-back `userData` with the request or is `null` when the API does not return it, plus `imageId`) | Manual observation below; custom images need a manual bootstrap |

## Replace versus reinstall verdict

- `userData` change: PENDING live run. Records the plan op (`replace` or
  `update`), whether the instance id stayed the same, and whether the status
  went to `installing` (reinstall) or a new id appeared (replace).
- `imageId` change: PENDING live run. Recorded the same way.
- `ignoreChanges` verdict: PENDING live run. The guard already requires
  `ignoreChanges: [userData, imageId]` on every instance, and the scratch
  program sets it by default. The verdict states whether the guarded attempt
  produced no change.

## Cost and cleanup record

- Approved by the owner: at most 4 Cloud VPS 8 NVMe servers in the EU. The
  runner enforces the cap and counts cancelled servers. Cloud VPS 12 is never
  ordered.
- Product id: the owner supplies the Cloud VPS 8 NVMe product id. They take
  it from the read-only `list` scenario output (`productId` of the existing
  instances) and the Contabo product catalogue. The runner checks only the
  format of the id. Ordering cost stays bounded by the 4-instance cap and by
  the `confirm_order` phrase `ORDER-APPROVED-BY-OWNER`. After every order, the
  runner reads the new instance back through the API. If its `productId`
  differs from the requested id, the runner cancels it and fails the run.
- Cap accounting: the cap counts `spike-749-` instances in the API listing,
  cancelled ones included. A cancelled instance can leave the listing after
  its term ends, so the listing alone undercounts repeated runs. Every live
  run must therefore be added to the cost ledger below, and the owner checks
  the ledger total before approving another order.
- Price: 12.70 EUR net a month per server, plus 20 percent VAT, which is
  15.24 EUR a month. The planned 2 servers cost 30.48 EUR including VAT. The
  cap of 4 costs 60.96 EUR including VAT. Setup fee: PENDING live run.
- Servers ordered: PENDING live run (instance ids from the evidence artifact).
- Cancellations: PENDING live run (HTTP status per instance id).
- Final listing of active non-cancelled `spike-749-` instances: PENDING live
  run (must be empty).
- Firewalls: the runner deletes only the `spike-749-` firewalls this run
  created. A firewall counts as created by this run when it carries the
  planned name and was not in the pre-run listing. The evidence reports
  `createdFirewallIds`, `firewallDeletions` and `finalSpikeFirewalls`, and
  `list` prints the remaining `spike-749-` firewalls. Result: PENDING live
  run (must be empty).
- A cancelled server bills to the end of its one-month term.

### Cost ledger

Add one row per live workflow run that ordered servers, including failed and
interrupted runs. The total across all rows must never exceed 4 servers.

| Run (workflow run id) | Date | Scenario | Instance ids ordered | Servers this run | Cumulative servers | Cancelled (HTTP status) | Cost incl. VAT |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PENDING live run | | | | | | | |

## Manual steps

- Cancellation is a human step. If `pulumi destroy` fails, for example with
  HTTP 422, an owner cancels through the Contabo API or panel. The runner
  cancels only the ids it created. It hard-refuses the shared benchmark server
  at 212.90.121.155 and any id it did not create.
- A cancellation cannot be undone. That the API has no reversing call is
  documented API behaviour (source: Contabo API reference, no uncancel
  operation), not observed by this spike. Check the instance id and the
  display name before cancelling.
- cloud-init `user_data` works only on Contabo default images. Custom images
  need a manual bootstrap. The API does not report whether cloud-init ran, so
  the runner records `cloudInit: "not-observable-via-api"`. Manual
  observation: after the `reinstall` phase, and before cleanup cancels the
  server, an owner or operator opens the Contabo console (VNC) or SSH for the
  instance id in the evidence. They check that the probe comment
  `# spike-749 reinstall probe` reached the cloud-init user data, for example
  in `/var/lib/cloud/instance/user-data.txt`, and that
  `cloud-init status` reports `done`. Record the result here: PENDING manual
  observation.
- Interrupted runs: before any `pulumi up`, the runner writes the planned
  display names (`plannedDisplayNames`) and the pre-run instance ids
  (`preRunInstanceIds`) to the evidence file. Cleanup, including the
  `cleanup --evidence` command after a crash, also cancels instances that
  carry a planned name and are not in the pre-run ids. The same scope checks
  apply: the `spike-749-` prefix is required, and 212.90.121.155 is refused.
  An id that fails these checks is never written to `created_instance_ids`.
- Run `cleanup --evidence` only with the evidence file of the same run.
  Display names such as `spike-749-2` repeat across runs. An older evidence
  file would therefore cancel a later run's server that reuses one of its
  planned names and is missing from its pre-run ids. Cleanup refuses an
  evidence file that lists an id both as created and as pre-run, or that has
  planned display names but an empty `preRunInstanceIds`.
- Exit codes: `run` exits 1 when it records an error, when any cancel returns
  a non-2xx HTTP status, or when any `spike-749-` instance is still active
  after cleanup. `list` prints the instance lines first. If
  `GET /v1/firewalls` then fails, `list` reports the failure on stderr and
  exits 3. The cleanup step treats exit 3 as a warning, except for the
  `firewall` scenario. A run that cannot have created a firewall records a
  failed final firewall listing as `finalFirewallListingError`, not as a run
  error.
- Backstop: if a runner crashes, the `if: always()` step can be skipped. After
  every live run, an owner lists `spike-749-` instances and firewalls (the
  workflow `list` scenario) and cancels or deletes any that are still active.

## Wrapper-script fallback

1. Problems it covers:
   - P1: validates firewall sources before it calls the API.
   - P2: reads the product id and refuses a mismatch instead of a silent
     no-op. A product upgrade remains a Contabo-side human step.
   - P3: cancels explicitly and records a 422 as state, not as a crash.
   - P4: reinstalls only through an explicit, confirmed call.
   - P5a: refuses to cancel without confirmation, because there is no reversal.
   - P5b: refuses `userData` on a custom image and leaves the bootstrap
     to the documented manual step.
2. Contabo API endpoints it would call:
   - The OAuth2 password grant at
     `https://auth.contabo.com/auth/realms/contabo/protocol/openid-connect/token`.
   - `GET /v1/compute/instances` (every page) and
     `GET /v1/compute/instances/{instanceId}`.
   - `POST /v1/compute/instances` (create).
   - `PUT /v1/compute/instances/{instanceId}` (reinstall with `imageId` and
     `userData`).
   - `PATCH /v1/compute/instances/{instanceId}` (display name).
   - `POST /v1/compute/instances/{instanceId}/cancel`.
   - `GET /v1/compute/images`.
   - The firewall endpoints under `/v1/firewalls`. The runner already uses
     `GET /v1/firewalls` (every page) and `DELETE /v1/firewalls/{firewallId}`
     for cleanup. The live run confirms them (PENDING live run). Confirm the
     remaining paths against the API reference when the wrapper is built.
3. When it replaces the bridge provider:
   - A live run reproduces a panic or silent data loss that no pre-apply guard
     can prevent.
   - A provider bump fails the re-run of this spike.
   - Destroy or replace behaviour makes saved-plan applies unsafe for E1.
4. Who triggers it: the owner (@Kravalg) decides through a reviewed issue and
   PR. @dmytrocraft may propose the switch with the spike evidence attached.
