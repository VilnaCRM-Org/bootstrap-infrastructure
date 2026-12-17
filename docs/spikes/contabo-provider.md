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

The generated SDK is not committed. CI reads the exact version from
`Pulumi.yaml` with the guard's `read_pinned_version`, which rejects ranges
and missing pins. It then runs
`pulumi package add terraform-provider contabo/contabo <that version>` and
`pulumi install` in the scratch program, so a bump needs only the
`Pulumi.yaml` change. It fails if that step rewrote the pin in
`Pulumi.yaml`.

The `terraform-provider` bridge plugin is not pinned separately. It is the
version that the pinned Pulumi CLI (3.223.0) resolves. The workflow saves
`pulumi plugin ls --json`, and the runner records each plugin's name, kind and
version in the evidence field `pulumiPlugins`. Bridge plugin version used by
the live run: PENDING live run.

## Workflow prerequisites

- The four secrets `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`,
  `CONTABO_API_USER` and `CONTABO_API_PASSWORD` are organization secrets with
  visibility limited to this repository. Any workflow in this repository can
  read them from any branch without an approval, and fork pull requests do not
  receive them. The owner accepted this risk on 2026-12-17, because only
  maintainers with write access can push.
- The `live` job declares `environment: test`. That adds the environment's
  required-reviewer approval and deployment-branch gate to the deploy step. It
  does not protect the secrets.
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
| P1 | Empty firewall `src_cidr` is reported to panic the provider | PENDING live run | PENDING live run (`firewall` scenario: `previewPanicSeen`, `upPanicSeen`, `upExitCode`; a failed preview without a panic marker is recorded as `inconclusive`) | `contabo_preapply_guard.py firewall` rejects a missing `src_cidr`, empty lists or strings, invalid networks, and `0.0.0.0/0` or `::/0` without `--allow-open-cidr`, in both the object and the block-list rule shape |
| P2 | A `product_id` change is reported as silently ignored | PENDING live run (preview-only, never applied) | PENDING live run (`all` scenario: `product-preview` phase preview operation and API `productId`) | `contabo_preapply_guard.py product` fails when the desired product differs from the API product |
| P3 | Destroy is reported to return HTTP 422 | PENDING live run | PENDING live run (`destroy` phase: `destroyExitCode`, `http422Seen`, cancellation HTTP codes; a failed destroy without HTTP 422 evidence is recorded as `inconclusive`) | `contabo_preapply_guard.py preview` rejects an instance delete or replace without `--ack-manual-cancel`; cancellation is a manual API step |
| P4 (`userData`) | A `user_data` change is reported to reinstall the server | Per-field verdict: PENDING live run | PENDING live run (`reinstall` phase entries with `field: "userData"`, once with and once without `ignoreChanges`: `planOps`, `instanceIdKept`, `serverChanged`, status after apply; `imageId` stays unchanged) | `contabo_preapply_guard.py preview` requires the whole entries `userData` and `imageId` in `ignoreChanges` (nested paths such as `userData[0]` do not count) and rejects changes to `userData`, `imageId`, `rootPassword` or `sshKeys` |
| P4 (`imageId`) | An `image_id` change is reported to reinstall the server | Per-field verdict: PENDING live run | PENDING live run (`reinstall` phase entries with `field: "imageId"`, once with and once without `ignoreChanges`: `planOps`, `instanceIdKept`, `serverChanged`, status after apply; `userData` stays at its applied value) | Same `preview` guard as the `userData` row |
| P5a | A cancellation cannot be reversed | PENDING live run for `cancelDate`. That no uncancel call exists is documented API behaviour (source: Contabo API reference, no uncancel operation), not observed | PENDING live run (`cancel-reversal` phase: `cancelDate` after cancel, `uncancelEndpoint: null`, `uncancelEndpointSource: "documented"`) | The runner cancels only ids it created; manual steps below |
| P5b | cloud-init `user_data` works only on Contabo default images, not on custom images | Not observable through the API (`cloudInit: "not-observable-via-api"`). Default image: PENDING manual observation during the observation hold. Custom image: not tested, no custom image is ordered | PENDING live run (`reinstall` phase: `cloudInitPayloadMatches` per instance, which compares the API read-back `userData` with the request or is `null` when the API does not return it, plus `imageId`; `observation-hold` phase entry) | Manual observation runbook below; custom images need a manual bootstrap |

## Replace versus reinstall verdict

The `reinstall` phase runs four attempts, one field at a time, so each field
gets its own verdict:

1. `userData` only, with `ignoreChanges`.
2. `userData` only, without `ignoreChanges`. `imageId` stays at the current
   image.
3. `imageId` only, with `ignoreChanges`.
4. `imageId` only, without `ignoreChanges`. `userData` keeps the value that
   attempt 2 applied. If attempt 2 failed, `userData` is left out.

Each attempt records `field`, `ignoreChanges`, `planOps` (the instance plan
operations, for example `update` or `replace`), `instanceIdKept`,
`serverChanged` and the instance status after apply. `installing` with the
same id means reinstall. A new id means replace. A failed `up` that left the
server unchanged (same id, image and status) is recorded as `inconclusive`
and fails the run.

- `userData` verdict: PENDING live run (attempts 1 and 2).
- `imageId` verdict: PENDING live run (attempts 3 and 4).
- `ignoreChanges` verdict per field: PENDING live run. The verdict states
  whether attempts 1 and 3 produced no change. The guard already requires
  the whole entries `ignoreChanges: [userData, imageId]` on every instance,
  and the scratch program sets them by default.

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
  15.24 EUR a month. The planned 2 servers cost 30.48 EUR including VAT. A
  `reinstall` or `all` run orders up to 3 servers (45.72 EUR including VAT)
  if both unguarded attempts replace the server. The cap of 4 costs
  60.96 EUR including VAT. Setup fee: PENDING live run.
- Servers ordered: PENDING live run (instance ids from the evidence artifact).
- Cancellations: PENDING live run (HTTP status per instance id). Every
  cancel response is recorded. A server counts as cancelled only after a
  2xx response or when a read shows its `cancelDate`. Otherwise the next
  cancel pass of the same run (the cleanup pass) retries it.
- Final listing of active non-cancelled `spike-749-` instances: PENDING live
  run (must be empty).
- Firewalls: the runner deletes only the `spike-749-` firewalls this run
  created. A firewall counts as created by this run when it carries this
  run's planned name (with the run tag) and was not in the pre-run listing.
  A rejected DELETE leaves the firewall pending for a retry. The evidence
  reports `createdFirewallIds`, `firewallDeletions`, `finalSpikeFirewalls`
  (every spike firewall, reported only) and `finalCreatedFirewallIds`
  (firewalls of this run that still exist, which fail the run). `list` prints
  the remaining `spike-749-` firewalls. Result: PENDING live run (must be
  empty).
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
  the runner records `cloudInit: "not-observable-via-api"`. P5b observation
  runbook:
  1. Dispatch the workflow with scenario `reinstall` (or `all`) and
     `observation_hold_minutes` set to 5, 15 or 30. The runner option is
     `--hold-seconds` (0 to 1800, default 0). A nonzero hold is refused for
     scenarios without the reinstall phase.
  2. After the reinstall phase, the job log prints
     `observation hold: instance ids <ids>; cleanup starts in <n> s`. It
     prints instance ids only. The evidence gets an `observation-hold` phase
     entry. For `all`, the hold comes before the destroy and cancel phases.
  3. During the hold, an owner or operator opens the Contabo console (VNC)
     or SSH for each printed id. They check that the probe comment
     `# spike-749 reinstall probe` reached the cloud-init user data, for
     example in `/var/lib/cloud/instance/user-data.txt`, and that
     `cloud-init status` reports `done`.
  4. When the hold ends, the remaining phases and cleanup run as usual.
     Cleanup still runs if the hold is interrupted, for example when the
     workflow is cancelled.

  Record the result here: PENDING manual observation.
- Ownership: each run generates a run tag once: 8 random hex digits,
  prefixed with `GITHUB_RUN_ID` when that is set. The tag is stored in the
  evidence as `runTag`. Planned display names are
  `spike-749-<run tag>-<n>` and the planned firewall is
  `spike-749-<run tag>-fw`. Adoption, cancellation and firewall deletion act
  only on names that carry this run's tag. A later run's server or firewall
  with the same index or suffix carries another tag, so it is never adopted,
  cancelled or deleted. The cap still counts every `spike-749-` instance,
  cancelled included, from any run.
- Interrupted runs: before any `pulumi up`, the runner writes the planned
  display names (`plannedDisplayNames`) and the pre-run instance ids
  (`preRunInstanceIds`) to the evidence file. Cleanup, including the
  `cleanup --evidence` command after a crash, also cancels instances that
  carry a planned name and are not in the pre-run ids. The same scope checks
  apply: the `spike-749-` prefix and this run's tag are required, and
  212.90.121.155 is refused. An id that fails these checks is never written
  to `created_instance_ids`.
- `cleanup --evidence` is bound to the evidence file's `runTag`. It refuses
  an evidence file without a valid `runTag`, or one whose planned names lack
  that tag. It also refuses a file that lists an id both as created and as
  pre-run, or that has planned display names but an empty
  `preRunInstanceIds`.
- Evidence writes: the write before any `pulumi up` is mandatory. If it
  fails, no `up` runs. During cleanup, writes are best-effort: errors stay in
  memory, the remaining cleanup actions continue, and a final write is tried
  at the end. If the evidence still cannot be saved, the run exits 1.
- Inconclusive probes: a probe that ends without any of its expected
  outcomes is recorded in `errors` with `class: "inconclusive"`, and the run
  exits 1. This covers a firewall preview that fails without a panic marker,
  a reinstall `up` that fails before changing the server, and a destroy that
  fails without HTTP 422 evidence. Exit codes and the recognized markers are
  still recorded.
- Exit codes: `run` exits 1 when it records an error (inconclusive probes
  included), when a created server is not confirmed cancelled, when a
  created firewall is not confirmed deleted or is still listed, when any
  `spike-749-` instance is still active after cleanup, or when the evidence
  could not be saved. `cleanup --evidence` uses the same completeness rules.
  A spike firewall that this run did not create is only reported. `list`
  prints the instance lines first. If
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
