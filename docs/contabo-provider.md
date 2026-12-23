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
each reported provider problem (P1 to P6) is verified or guarded, the
wrapper-script fallback decision, the import procedure, the state backend and
the cost.

| Path | Role |
| --- | --- |
| `pulumi/clusters/` (Pulumi project `contabo-clusters`) | `Pulumi.yaml` with the exact pin, `__main__.py`, committed non-secret `Pulumi.main.yaml` and `Pulumi.rehearsal.yaml` |
| `scripts/contabo_preapply_guard.py` | Pre-apply guards: `pin`, `sign`, `firewall`, `product`, `preview`, `nodes`, `unset` |
| `scripts/contabo_stack.py` | Read-only Contabo API client and the `discover`, `delegation`, `verify-dispatch`, `backend-url`, `check`, `redact-preview`, `digest`, `summarize` and `authorize` subcommands |
| `scripts/contabo_reinstall.py` | The only code that reinstalls a node (issue 389): `fetch` and `plan` (read-only, in `preview-run` and `apply-plan`) and `apply` (in `reinstall-run` only). See [docs/k3s-node-bootstrap.md](k3s-node-bootstrap.md) |
| `scripts/contabo_network_check.py` | Read-only external TCP probe of the node addresses (issue 792, `make contabo-network-check`); no credential |
| `scripts/contabo_cloud_init.py`, `scripts/k3s_first_boot.py`, `pulumi/clusters/k3s-pin.json` | Cloud-init renderer and scanner, node-side first-boot script, and the k3s pin. The per-node bootstrap object (secrets) lives under `contabo-bootstrap-objects/` in the state bucket; done reports stay under `contabo-bootstrap/` |
| `.github/workflows/contabo-pr-commands.yml` | Intake for `/pulumi test\|prod preview\|up` PR comments: authorizes the commenter and dispatches `contabo-pulumi.yml`; no PR checkout, no secrets |
| `.github/workflows/contabo-pulumi.yml` | `workflow_dispatch` workflow that verifies the dispatch, previews, and applies after approval |

No script or workflow in this repository orders a server on its own, and none
cancels or deletes one. The only reinstall is
`scripts/contabo_reinstall.py apply`, run by the `reinstall-run` job after
`pulumi up`, behind the label `allow-destructive-infra-change`, a second
environment approval and a reviewed per-node `reinstall` generation in the
stack file (P6; runbook in [docs/k3s-node-bootstrap.md](k3s-node-bootstrap.md)).
An approved `/pulumi prod up` can create the
two declared `main` servers that are not imports. The API client sends only `GET` requests to
`https://api.contabo.com`. Its only other request is the OAuth2 password-grant
token request. RFC 6749 requires that request to be a `POST` to the fixed
identity-provider URL, and it reads or changes no Contabo resource. A unit
test fails if the client gains any other verb or any cancel, delete,
reinstall, order or create function. The reinstall helper has its own client
whose verbs a unit test pins to `GET`, one `PUT` on
`/v1/compute/instances/<digits>` and the token `POST`.

## Signature status

The review signature (`reviewed_by`, `reviewed_on`, `content_sha256`) is
optional (owner decision 2026-12-20). The `pin` guard only requires that
`provider_version` in this file's front matter equals the exact pin in
`Pulumi.yaml`. `contabo_preapply_guard.py sign` still records a review when
someone wants one. CODEOWNERS review at merge is the control that involves a
second person. The environment approval for `up` is a human approval, but it
can come from the person who posted `up`.

## Pin and bump procedure

The provider is pinned in the project `Pulumi.yaml` under `packages.contabo`,
with `source: terraform-provider` and `parameters: [contabo/contabo, 0.1.44]`.
Ranges and operators (`>=`, `^`, `~`) are rejected. The `pin` guard passes
only when the pinned version equals `provider_version` in this file's front matter.
It does not read the signature fields (see "Signature status").

It also reads `pulumi/clusters/requirements.txt` and refuses a line that is not an
exact `name==x.y.z` pin.

The `apply-guard` job of the workflow runs `pin` before every `up`, so a record
of another provider version blocks every apply. An unsigned record does not.

To bump the provider:

1. Change the version in `Pulumi.yaml`. The `pin` guard now fails.
2. Re-read this record and the provider changelog for changes to P1 to P6,
   to the `Instance` or `Firewall` schema, and to which properties force a
   reinstall or replacement.
3. Run `/pulumi test preview` and `/pulumi prod preview` on the bump PR and
   compare the operation digests and changed properties with the previous
   pin. A bump must not turn any step into `replace`, `delete` or a change of
   `userData`, `imageId`, `rootPassword` or `sshKeys`. The guard refuses
   those in any case.
4. Update the P1 to P6 table below where the evidence changed.
5. Set `provider_version` in the front matter to the new version. Optional: `sign`
   does it and records the review (only @Kravalg or a reviewer @Kravalg names):

   ```bash
   uv run python scripts/contabo_preapply_guard.py sign \
     --pulumi-yaml <project dir>/Pulumi.yaml \
     --record <this record> \
     --reviewed-by <github-handle> --reviewed-on <YYYY-MM-DD>
   ```

   `sign` needs a new `reviewed_by`/`reviewed_on` pair. It rewrites
   `provider_version`, `reviewed_by`, `reviewed_on` and `content_sha256`
   through a temporary file, so a failed write leaves the record unchanged.
   `content_sha256` is the SHA-256 of `provider_version`, a newline and the body
   after the front matter, so it shows which text was reviewed. No guard compares it.
   This record is CODEOWNERS-reviewed.

The generated SDK is not committed. Each credentialed job runs
`pulumi install` in `pulumi/clusters`, which generates the SDK from the
`packages` entry of `Pulumi.yaml` (the exact pin), and then fails if that step
rewrote `Pulumi.yaml` (`git diff --exit-code`). The guard's
`read_pinned_version` is used by the `pin` guard in `apply-guard`, which
compares the pin with this record. The `terraform-provider` bridge
plugin is the version that the pinned Pulumi CLI 3.223.0 (checksum-verified)
resolves.

## Provider facts P1 to P6

Nothing is verified by destroying, cancelling or reinstalling a server.
`method` is either a preview or other non-destructive check, or documented
behaviour plus the guard that enforces it. The live evidence is from
[pull request 791](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/791),
2026-12-20. "Open" marks what no run has shown.

| Id | Problem | Method | Status | Guard |
| --- | --- | --- | --- | --- |
| P1 | An empty firewall `src_cidr` is reported to panic the provider | Documented behaviour plus guard enforcement. A panic is never provoked on purpose. | Guard enforced and unit-tested. Live reproduction: not attempted. | `firewall` fails closed (S1.3): it rejects non-list or unknown `rules`, `inbound` and `src_cidr` values, a missing or empty port list, any protocol except `udp`, any port except `51820`, any source that is not a single IPv4 `/32` host (so also `0.0.0.0/0` and `::/0`, no override exists), and an empty `src_cidr`, on the preview JSON. On the committed stack file it requires `firewallAttach`, when present, to be a boolean and refuses the retired `firewallSourceIpv4` key. |
| P2 | A `product_id` change is reported as silently ignored | Preview and non-destructive check. Read-only `discover` reports each instance's `productId`. `check` compares it with the declared `productId`, and a preview with a different `productId` must show no update. | Proven: `discover` reads the live product and `check` accepted all four servers, in the applies of [prod](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50669880306) and [test](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50669867685). Open: no preview with a different `productId` was run, so the silent ignore itself is not reproduced. | `contabo_stack.py check` (`product`) fails on a mismatch, matching each node by durable instance id: the committed `importId`, else the `oldState.id` of its `same`, `update` or `refresh` Instance step in the preview, else its display name (a node not yet in state). For `up`, a node Pulumi already manages must resolve to a live server: a state id the Contabo API does not list, or a `same`, `update` or `refresh` step with no `oldState.id`, is refused, and so is a node with no live server, no state id and no `create` step in the preview, so the product check is never silently skipped. `unset-product` refuses `up` while the product id is a placeholder. A product upgrade is a Contabo-side human step, followed by aligning the config. |
| P3 | Destroy is reported to return HTTP 422 | Documented behaviour plus guard enforcement. Never verified by a destroy. | Guard enforced and unit-tested | Every instance and the firewall have `protect=True` and `retain_on_delete=True`. `preview` refuses `delete`, `replace`, `create-replacement`, `delete-replaced`, `import-replacement`, `discard` and `discard-replaced` on instances and firewalls. There is no override flag. |
| P4 | Changing `userData`, `imageId`, `rootPassword` or `sshKeys` reinstalls (wipes) the server | Documented behaviour plus guard enforcement. Preview check: the import preview of each imported VPS must show an `import` step with no change to these fields. | Guard enforced and unit-tested. Proven: the import previews of [main-1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/791#issuecomment-7889046841), [main-2 and main-3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/791#issuecomment-7893127224) and [rehearsal-1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/791#issuecomment-7893129932) show an `import` step and one `update` of `displayName` only. After the apply every server is `same` ([prod](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/791#issuecomment-7893288302), [test](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/791#issuecomment-7893294614)). Open: a change of these fields without `ignore_changes` was never previewed. | Every instance has `ignore_changes` on exactly these four properties plus `region` (the provider never reads region back, so an import would otherwise always plan a region update; a live server cannot move region). `preview` requires that exact set and refuses any step, including a plain `update`, whose changed properties include one of them. An instance `update` may change only `displayName`, and an `update` that reports no changed property is refused because it cannot prove that. |
| P5 | A cancellation cannot be reversed (no uncancel call) | Documented API behaviour (Contabo API reference: no uncancel operation). Never observed by cancelling. | Documented. Guard enforced. | No code path cancels. The API client is `GET`-only (unit test). `protect` plus `retain_on_delete` keep the server even if state is removed. For `up`, `check` refuses an instance `create` whose name or displayName equals a live server's displayName from `discover`; refuses any Instance `create` while any live instance id is neither declared as an `importId` in a committed stack file nor already tracked in Pulumi state (the `oldState.id` of a `same`, `update` or `refresh` Instance step in the preview), naming the unaccounted id(s); and refuses any Instance `create` when the live account inventory plus the Instance creates would exceed the 4-server cap. Together these stop a lost, tampered or renamed live server from being treated as a fresh create. |
| P6 | The provider swallows reinstall errors: `resourceInstanceUpdate` discards the diagnostics of its reinstall call, so a failed reinstall is reported as a successful update (provider v0.1.44, `resource_instance.go`; research R1 of issue 389) | Source reading of the pinned provider. Never provoked by a live reinstall. | Documented. Guard enforced and unit-tested. | Pulumi never reinstalls: `userData`, `imageId`, `rootPassword` and `sshKeys` stay in `ignore_changes` (P4). A reinstall is done only by `scripts/contabo_reinstall.py apply` in `reinstall-run`, which requires HTTP 200 and the matching `instanceId`, writes a two-phase ledger (`intent`, then `accepted` or `failed`) and treats a network error or HTTP 5xx as outcome unknown. A node counts as verified only after its first-boot done report says `ok`. |

## Network policy (S1.3, issue 384)

The nodes form a WireGuard mesh `wg0` (`10.89.0.0/16`, address plan and k3s
settings owned by S1.8). Two layers share one peer list, derived from the
instance outputs of the same stack (`ip_configs[].v4s[].ip`), never from
committed addresses.

| Layer | Accepts inbound | From |
| --- | --- | --- |
| Contabo firewall (`main`) | UDP 51820 only | The public `/32` addresses of the main nodes |
| Contabo firewall (`rehearsal`) | Nothing (no rule; a one-node cluster has no peers) | - |
| Host `nftables` (`inet vilna_host`) | UDP 51820 | The public peer addresses |
| Host `nftables` | TCP 6443, 2379, 2380, 10250 and UDP 8472 (VXLAN), only on `iifname "wg0"` | The peers' WireGuard addresses |

Preview evidence on PR #793 (head 0cb6d50): `main` plans an in-place
`update` of `cluster-fw` (`rules` only) to UDP 51820 from three `/32` peers
and no `instanceIds`; `rehearsal` shows `same`, because the provider does
not diff an empty `rules` list. The rehearsal firewall keeps Contabo's
default rule (one active `drop` rule with no ports or protocol, and no accept). An empty list therefore
never removes existing accept rules; remove them with a reviewed rule change
instead.

No rule accepts SSH (22), HTTP (80), HTTPS (443) or any other port. All
k3s, etcd, kubelet and pod traffic between nodes is inside WireGuard (R63).
The host table also accepts loopback, established and related traffic, the
pod and service networks, `cni0`, `flannel.1`, and the ICMP and ICMPv6
messages needed for path MTU and neighbour discovery. Its `prerouting` chain
drops new connections to local addresses that are not listed, which closes
NodePorts, hostPorts and ServiceLB on the host layer while the Contabo
firewall is detached. The table never runs `flush ruleset`, has its own unit
`vilna-host-firewall.service` (`DefaultDependencies=no`, before
`network-pre.target`, no `ExecStop`), and the distro `nftables.service` is
masked because its default configuration starts with `flush ruleset`.

Attaching (issue 792): `firewallAttach: true` in `Pulumi.rehearsal.yaml`
attaches the firewall to the rehearsal node. This is the statefulness canary:
Contabo does not document whether replies to outbound connections pass, so the
first attach is on a disposable one-node stack. That stack has no accept rule,
so all inbound traffic is dropped. `Pulumi.main.yaml` sets
`firewallAttach: true` in its own PR, after main-1, main-2 and main-3 are
verified; apply it with `/pulumi prod up` only after the rehearsal generation 2
reinstall under the attached firewall passed. The reinstall plan enforces the order: RI018 refuses an attach in the
same apply as a pending reinstall, and RI019 refuses an attach while a
configured node is not verified. Both block an `up` even when no node is
pending. The order, the live checks and the recovery are in
[docs/k3s-node-bootstrap.md](k3s-node-bootstrap.md#firewall-attach).
`make contabo-network-check` probes the public node addresses from outside.
Hostnetwork exporters scraped across nodes (9100, 10249) are dropped by both
layers; scrape through pods or add peer ports in a reviewed change.

The #791 firewall rule used singular keys (`inbound`, `src_cidr`, `ipv4`) that
the provider ignores silently, so the firewall was created without effective
rules. The guard now accepts only the provider names (`inbounds`, `dest_ports`,
`src_cidrs`, `ipv4s`, `ipv6s`, in either snake or camel case) and refuses the
singular keys and any other non-provider key.

Creating a new node cannot pass the firewall guard in one run: its public
address is unknown at preview, so the rules are an unknown value and the guard
refuses them. Use two phases. First create the instance with the firewall
unchanged. Then update the rules in a second reviewed PR, once the address is
known from the instance outputs.

The `wg0.conf` content returned by `node_network` holds the node's WireGuard
private key. Put the returned files only into the per-node R2 bootstrap object,
never into the Instance `userData`, Pulumi state, preview JSON, logs or PR
comments; anything that reaches a Pulumi input must be wrapped in
`pulumi.Output.secret`. The result also carries systemd drop-ins that make
`k3s` and `wg-quick@wg0` require `vilna-host-firewall.service`, so a failed
firewall load never leaves a running node open. Change the host policy with
`systemctl reload vilna-host-firewall`, never `restart`: the drop-ins `Require`
the unit, so a restart would also restart k3s and wg0.

Admin path: Cloudflare Access over the host tunnel (S38.3, see
`docs/cloudflare-access.md`). Break-glass: the Contabo VNC console of the
server (runbook in the same document).

| Change | Effect on live servers | Lockout risk |
| --- | --- | --- |
| Firewall rules replaced | In-place update of the firewall; on `rehearsal` it is attached and has no accept rule | None while the change adds no accept rule for an admin port |
| Host policy files | Loaded only after S1.8 builds or reinstalls a node | After that: no SSH; admin via Cloudflare Access once `zeroTrust` is enabled, else the rescue system plus VNC |
| `firewallAttach: true` on `rehearsal` (issue 792) | All inbound traffic to the rehearsal node is dropped (no accept rule) | SSH from the internet stops; needs S38.3 (once enabled) or the rescue system plus VNC. Undo: reviewed revert plus `/pulumi test up` (API only) |
| `firewallAttach: true` on `main` (issue 792) | Everything except UDP 51820 from the main peers is dropped | SSH from the internet stops; needs S38.3 (once enabled) or the rescue system plus VNC. RI019 refuses it until all main nodes are verified. Undo: reviewed revert plus `/pulumi prod up` (API only) |

S1.8 consumes the policy through
`scripts/contabo_node_network.node_network(stack, node, environ, peers)`. `peers`
maps every node of the stack to `publicIpv4`, `wireguardIp` and `publicKey`
(non-secret). The private key is read only from
`environ["CONTABO_WG_PRIVATE_KEY_<NODE>"]` (node upper-cased, `-` as `_`) and
appears only in the content of `/etc/wireguard/wg0.conf` (mode 0600). The result
lists five files (`wg0.conf`, `/etc/vilna/host-firewall.nft`, the unit and the
two `Requires=` drop-ins for `k3s.service` and `wg-quick@wg0`),
the units to enable (`vilna-host-firewall`, `wg-quick@wg0`), the unit to mask
(`nftables`) and the interface. A missing key, an address outside the plan, a
duplicate address or a malformed public key raises `ValueError`.

## Wrapper-script fallback (decision, not code)

Decision: keep the bridged provider. A Python wrapper over the Contabo API
would replace the `contabo.Instance` or `contabo.Firewall` resource only if
one of these happens:

- A preview reproduces a panic or silent data loss that no pre-apply guard
  can prevent.
- A provider bump changes P1 to P6 so that saved-plan applies are no longer
  safe. One example is a property that replaces or reinstalls but is not
  reported in the preview diff.
- The import preview of an imported VPS cannot be made drift-free on the
  protected fields.

Scope if triggered: the wrapper would validate firewall sources before any
call (P1), compare product ids and refuse a mismatch (P2), and never call a
cancel, reinstall or delete endpoint (P3 to P5). Its mutating endpoints, and
their confirmation and audit design, need their own reviewed issue and PR.
This PR contains no wrapper code and no mutating call. The owner (@Kravalg)
decides the switch. @dmytrocraft may propose it with the preview evidence
attached.

## Import procedure

Both existing servers are adopted by import, never ordered again: the
benchmark VPS becomes `main-1` in `main`, and the UK VPS becomes
`rehearsal-1` in `rehearsal`. The same procedure applies to each.

The benchmark VPS 8 NVMe (212.90.121.155) was ordered by the owner on
2026-12-16 and is shared with other work. The UK VPS was ordered by hand by
the owner on a monthly term. No second server is ordered for either.

1. Run read-only discovery with the `CNTB_OAUTH2_*` variables set, without
   printing them:

   ```bash
   uv run python scripts/contabo_stack.py discover --output instances.json
   ```

   It prints only the counts (`discovered N instances and M firewalls; ids
   are written only to --output`); no id, name or address reaches the log.
   Read the ids from `instances.json`, which holds id, name, product id,
   region, status and primary IPv4, and no credential or instance secret.
   Never commit or upload that file.
2. For `main-1`: in `Pulumi.main.yaml`, replace
   `REPLACE_WITH_BENCHMARK_INSTANCE_ID` with the instance id of
   212.90.121.155 and add the same `displayName` that `discover` reports, so
   the import shows no display-name drift. For `rehearsal-1`: in
   `Pulumi.rehearsal.yaml`, replace `REPLACE_WITH_UK_REHEARSAL_INSTANCE_ID`
   with the UK VPS's instance id and add its `displayName` the same way.
   Replace `REPLACE_WITH_CLOUD_VPS_8_NVME_PRODUCT_ID` in each stack file with
   the product id `discover` reports for that stack's imported instance.
3. Open the PR and comment `/pulumi prod preview` and `/pulumi test preview`.
   The `main` preview must show `import` for `main-1` with no change to
   `userData`, `imageId`, `rootPassword` or `sshKeys`, and an Instance
   `create` only for `main-2` and `main-3`. The `rehearsal` preview must show
   `import` for `rehearsal-1` and no Instance `create` at all (the
   `rehearsal` create cap is 0). Each stack's first preview also shows one
   `create` for its `cluster-fw` Firewall, which the create caps do not count.
   The guard refuses a `create` in place of an import, more creates than
   allowed, any delete or replace, any step for a resource type outside the
   Instance/Firewall/Pulumi-stack/provider allowlist (plus the Cloudflare R2
   and Zero Trust types of `pulumi/clusters`, never deleted or replaced), and a non-empty
   `existingInstanceId` on an Instance step. On `up` only (not on a preview),
   it also refuses an Instance `create` whose name matches a live server, any
   Instance `create` while a live instance's id is neither recorded as an
   `importId` in the committed stack config nor already tracked in Pulumi
   state (import it first), and a set of Instance creates that would push live
   plus proposed servers over 4 (the `cluster-fw` Firewall create is not
   counted): servers are adopted only through the committed `importId`. A server that Pulumi created stays accounted through its state;
   record its id as `importId` as well so that recovery after a state loss
   works.
4. Only after the owner decides: `/pulumi test up` or `/pulumi prod up` from
   any maintainer with write permission. A required reviewer then approves the
   environment once, for `apply-run`, after `apply-plan` and `apply-guard`
   have finished. See "Workflow and availability".
5. Until step 2 is done, `unset-import` and `unset-product` refuse `up`. A
   preview still runs: `__main__.py` omits a node whose `importId` is still a
   placeholder, with a warning, so the preview shows no `create` for it.

## State backend: Cloudflare R2 (owner decision 2026-12-17)

Pulumi state lives in one EU-jurisdiction Cloudflare R2 bucket,
`vilnacrm-pulumi-state`, through Pulumi's S3 backend at the
`<account-id>.eu.r2.cloudflarestorage.com` endpoint, with the stacks `test`
and `prod` in it and a passphrase secrets provider. This supersedes ADR-49
(Pulumi Cloud Free) for the Contabo stacks. The bucket, its scoped token, the
passphrase and the GitHub organization secrets and variable are created by
the bootstrap project `pulumi/state-backend/`, never by hand.

The repository rule that shared Pulumi backends are KMS-backed (AGENTS.md rule
20) is an AWS rule, and the AWS accounts were emptied on 2026-12-11. For this
Contabo stack the owner chose R2 with a passphrase secrets provider on
2026-12-17; that is a recorded, owner-approved exception to rule 20, not a
new default for other stacks. It is relayed through the coordinating session,
so the owner should confirm it in the pull request.
`docs/state-backend.md` is the runbook and owner setup. The workflow builds
the login URL from the organization variable `R2_ACCOUNT_ID`, maps the R2
keys and the passphrase only on its credentialed steps, and refuses `up`
while `R2_ACCOUNT_ID` is empty. The R2 query parameters must be re-verified
against the Pulumi documentation at the first operator apply. A daily
workflow exports both stacks, encrypts them and keeps them as a 90-day
artifact (`.github/workflows/contabo-state-backup.yml`, no Contabo
credentials).

Backend stack names are `test` and `prod`. The committed config and guard
vocabulary stays `rehearsal` (selected into `test`) and `main` (selected into
`prod`) through `--config-file "${GITHUB_WORKSPACE}/${PROJECT_DIR}/Pulumi.${STACK}.yaml"`
on every `pulumi preview` and `pulumi up`.

## Workflow and availability

- Commands: `/pulumi test preview|up` uses the `rehearsal` stack and the
  `contabo-test` environment. `/pulumi prod preview|up` uses the `main` stack
  and the `contabo-prod` environment. This mapping is open question OQ-3.
- Two workflows split intake from execution (fix-brief-4, a CodeQL
  redesign): `.github/workflows/contabo-pr-commands.yml` (intake,
  `issue_comment`) never checks out a pull request's own head and never
  runs a line of PR-authored code. `.github/workflows/contabo-pulumi.yml`
  (`workflow_dispatch` only) is the one workflow that runs the Contabo
  Pulumi program.
- Intake accepts only comments on open, unmerged pull requests whose head
  repository is this repository, from commenters with `write`, `maintain` or
  `admin` permission. Any of them, including the approver, may request `up`.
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
  full `check` (the live product checks; the duplicate-server and
  live-inventory cap checks run for `up` only) inside their credentialed step,
  and `apply-run` repeats `discover` and the full `check --operation up`
  against the downloaded redacted preview right before `pulumi up`, so a
  retried apply can still be refused there. They upload only the trusted redacted copy
  of the preview (`redact-preview`) and, for `up`, the saved plan encrypted
  with gpg AES256 under the CI passphrase; never the raw preview and never
  the plan in clear. The credential-free analysis jobs (`preview-check`,
  `apply-guard`) verify the SHA-256 of what they download and run every
  static guard (`check --skip-product`) and `digest`, and `preview-check` also runs `summarize`, without any credential.
- `up` needs **one environment approval** from a required reviewer per
  request, on `apply-run` (owner decision 2026-12-20; issue 386 moved the
  gate there from `apply-plan`). `apply-plan` has no environment: it runs
  before the approval with the same code and credentials as the preview. It
  checks that the PR is still open at the previewed head, then re-previews
  and saves the plan, and posts the re-preview summary and digest to the PR
  so the approver sees what will be applied. `apply-run` declares the
  environment; its first step, before any secret, checks the environment (at
  least one required reviewer, drawn only from @Kravalg and @dmytrocraft).
  A pending approval holds the `contabo-apply` concurrency group, so a
  pending test `up` blocks a prod `up`. `apply-guard`
  requires the previewed digest. `apply-run` re-verifies the encrypted
  plan's SHA-256, decrypts it and runs `pulumi up --plan` on exactly that
  plan. Its GitHub token is mapped on three credential-free steps only: the environment check, the pull request re-verify step and the artifact download step. The Cloudflare token `CLOUDFLARE_API_TOKEN` comes from the org secret `CLOUDFLARE_R2_READ_TOKEN` on the Pulumi step of `preview-run` and `apply-plan`, and from the environment secret `CLOUDFLARE_R2_ADMIN_TOKEN` only on the `up --plan` step of `apply-run`. See `docs/r2-buckets.md`.
  Apply concurrency never cancels a run in progress.
- A node reinstall (issue 389) adds a read-only reinstall plan to
  `preview-run` and `apply-plan` and one more job, `reinstall-run`. The plan
  is part of the PR comment (`DESTRUCTIVE: reinstall wipes the disk` or
  `Reinstall: none`). `apply-guard` requires the same plan hash as the reviewed
  preview. `reinstall-run` runs only after `apply-run` succeeded and only when
  a node is pending. It needs a **second environment approval**, re-checks the
  PR and the label `allow-destructive-infra-change`, and is the only job that
  reads the bootstrap secrets (`K3S_*`, `ARGOCD_GITHUB_APP_*`,
  `CONTABO_WG_PRIVATE_KEY_*`). A plain `up` with nothing pending keeps one
  approval.
- `apply-run` uses the dedicated `contabo-test` and
  `contabo-prod` GitHub Environments, never the shared `test` and `prod`
  ones. The shared environments allow only `main`, and `contabo-pulumi.yml`
  runs on the PR's own branch (it is dispatched with `--ref`). The
  dedicated environments admit PR branches without widening the shared
  ones, so no identity that trusts `repo:<repo>:environment:test|prod`
  becomes reachable from a PR branch. Each dedicated environment must
  require a reviewer drawn only from @Kravalg and @dmytrocraft (owner
  decision 2026-12-20: self-review and admin bypass are not enforced, so
  one person can post and approve an `up`); `apply-run` fails closed otherwise.
- Every value in the PR comment (resource names, operations, type tokens,
  property names, import ids and guard findings) is escaped by one helper so
  it renders as inert text.
- `issue_comment` workflows run only from the default branch, so the intake
  workflow is inert until the owner merges it; `workflow_dispatch` likewise
  runs no code until `contabo-pulumi.yml` exists on the ref it dispatches.
  Before merge, acceptance is static (YAML lint and the contract tests in
  `tests/unit/test_contabo_workflow_contract.py`). The live evidence above
  comes from the runs after that merge.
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
  with write access.
  Against a malicious user with write access the only boundary is who has
  write access (plus any push rulesets on `.github/workflows/**`). The
  dispatched run executes the workflow file of the PR branch, so a branch
  author can change the dispatch guard, the `verify` job and the
  `environment:` line, or dispatch a modified copy directly with no pull
  request. Because the Contabo and R2 values are organization secrets, a
  modified job can reach them without @Kravalg's approval; this is the same
  capability a push-triggered workflow on any branch already has, and the
  owner accepted it on 2026-12-17. The following are process controls for
  well-behaved runs, not a defence against a malicious writer: intake limits
  commands to same-repository maintainers with write access, the
  `dispatch-guard` allowlist plus the re-run actor check (both as defined on
  the dispatched ref), the PR head SHA binding re-verified at dispatch and
  run time, the guards (resource-type allowlist, no delete or replace, no
  reinstall fields, create caps, duplicate-server refusal) and @Kravalg's
  environment approval for every `up`. Stronger isolation (for example
  running the Pulumi program from a trusted, non-PR-authored copy, or moving
  the credentials into environment secrets) is a separate follow-up.

## Drift and idempotence

Issues 707 (FR-88) and 770 (FR-115, NFR-44). Two read-only checks prove the
Pulumi stacks and the live servers agree. Neither runs `up`, a writing
`refresh`, `import`, `stack init` or a reinstall.

- **Nightly check** (`.github/workflows/contabo-drift.yml`, 01:43 UTC plus a
  guarded `workflow_dispatch`, one fixed concurrency group). For each
  environment of the scope map (`contabo_stack.ENVIRONMENT_STACKS`: `test`
  with `Pulumi.rehearsal.yaml`, `prod` with `Pulumi.main.yaml`) the `drift`
  job runs `pulumi preview --refresh --expect-no-changes --json --show-sames`
  against the R2 state, in two passes (below). It uses the preview-only
  secrets of `preview-run` (the R2 read Cloudflare token) plus the read-only
  edge token `CLOUDFLARE_EDGE_READ_TOKEN`, with `contents: read` and
  `actions: read`. The edge token is an environment secret of
  `contabo-<env>-drift` (issue 751), an environment with no required reviewer
  whose only deployment branch policy is the default branch, with
  administrator bypass off. GitHub enforces that policy before the job
  starts; the job's own API check of both settings only detects a
  misconfigured environment on a default-branch run. It never uses
  `contabo-test`/`contabo-prod`, whose approval would hold every nightly run.
  Only the schedule is guaranteed to run default-branch code; a manual
  dispatch runs the workflow file of the chosen ref, and the branch policy
  refuses a dispatch of any other ref before the edge token is read (the
  other secrets are repository-level already). The first step writes a
  failed placeholder report, so a leg that dies early reports failed.
  `scripts/contabo_drift.py analyse` writes a report of resource URNs, types,
  operations, kinds and changed property names; values and Pulumi messages are
  never stored (error diagnostics go to the log only, scrubbed and truncated)
  and the raw preview is shredded. An unset `vars.R2_ACCOUNT_ID`, a missing
  stack, a failed login or any Pulumi error fails the job; nothing is skipped.
  Refresh changes of the reinstall properties of an Instance (`userData`,
  `imageId`, `rootPassword`, `sshKeys`, `region`) are ignored, as the program
  ignores them.
- **Drift versus pending.** A change is `drift` when the refresh changed the
  state of its resource (out-of-band change): Pulumi shows the refreshed state
  as the `oldState` of the resource's next step, so the analyser compares the
  `inputs` and `outputs` of the refresh step with that step, and a resource
  that vanished (a `create` after the refresh) counts too. An unknown step
  operation is drift (fail closed). It is `pending` when only a plan
  step differs: the code on the default branch and the state disagree, for
  example a pull request that was applied with `/pulumi test up` but is not
  merged yet, or a merged change not yet applied. The exception is an applied but
  unmerged pull request that created a `protect`ed resource (all Cloudflare edge and DNS
  resources): the default branch does not have it, Pulumi refuses the delete, and the
  status is failed. Status precedence is failed (an
  unreadable preview or any error diagnostic, whatever else was found), then
  drift, then pending, then clean. Failed, drift and pending all keep the
  run red.
- **Issues and labels.** The `report` job (`issues: write`, no secret) uses
  the exact artifact of the current run attempt; a missing artifact is a failed
  report. Drift or failed keeps one issue titled `Contabo drift: stack
  <environment>` with labels `contabo-drift` and `contabo-drift-<environment>`.
  Pending keeps a separate issue `Contabo state differs from main: stack
  <environment>` with labels `contabo-drift` and `contabo-drift-pending`.
  Each run comments on the applicable issue and closes the other one; a clean
  run closes both. The `gap` job opens an issue labelled `contabo-drift-gap`
  when the previous scheduled run is missing, older than 30 hours (measured
  from this run's own start) or ended `cancelled`, `skipped`,
  `startup_failure` or `stale`; a later run without a gap closes it. The report
  job builds its environment list itself, so a failed scope job still raises an
  issue per environment.
- **Prod block.** `apply-plan` of `contabo-pulumi.yml` refuses a `/pulumi prod
  up` while any open issue carries `contabo-drift-test`, which only drift or
  failed on `test` carries; pending does not. So the promotion flow, `/pulumi
  test up` then `/pulumi prod up` on the same PR, is not blocked by the pending
  difference of that unmerged PR, except when it created a protected resource and a
  nightly check ran in between; it is blocked by out-of-band drift or a
  failed test check. The block runs from the dispatched PR head and the labels
  are maintainer-editable, so a maintainer can remove it; this is accepted
  residual risk, and the `contabo-prod` environment approval still applies.
  The block is checked in `apply-plan` only: a test-drift issue opened while
  `apply-run` waits for approval is not re-checked, so the approver must look at
  the open `contabo-drift-test` issues. To
  clear it, fix the drift (reconcile the code or the server), then wait for the
  next clean nightly run or start `contabo-drift.yml` by hand; a clean run
  closes the issue and the next `/pulumi prod up` passes.
- **Idempotence.** After `apply-run` succeeded and `reinstall-run` finished or
  was skipped (so the preview never runs beside a reinstall), the `idempotence`
  job previews the same commit again with `--expect-no-changes` and no refresh
  or exclude (the second run of unchanged code, so every resource is planned)
  against the planned backend, using the read token and no environment. Any
  non-clean status (drift, pending or failed) fails the job and is named in its
  log (URN, type, operation, kind, property names), and the apply comment
  reports `idempotence=<result>`. It does not undo the apply. It is not in the
  `contabo-apply` concurrency group, because a pending approval holds that
  group and GitHub cancels older pending jobs in a group.

Reinstall-managed Instance properties (`userData`, `imageId`, `rootPassword`,
`sshKeys`, `region`) are deliberately not drift: a reinstall changes them and
drift never writes state. The residual risk is that an out-of-band change of
`sshKeys` or `imageId` is not reported.

Residual risks: a schedule that GitHub disables (after 60 days without
repository activity) cannot report its own gap; the gap check covers skipped,
cancelled and late runs only. A nightly preview that overlaps an `up` can see
in-flight changes and open a transient issue that the next clean run closes.
The live nightly run on R2 state is verified by the owner after merge.

To re-run a nightly drift run, use "Re-run all jobs". "Re-run failed jobs"
keeps the passing leg's report under the earlier attempt number, so the report
job counts that leg as failed (fail closed: a test leg would then block prod).
A future `Resource.get` in `pulumi/clusters` would show as a `read` step, which
the analyser counts as pending; revisit the classification before adding one.

The R2 read token never gains a Zone, DNS, Tunnel or Access permission
(`docs/r2-buckets.md`), and a refresh of the Cloudflare edge types would fail
with it. The nightly therefore runs two previews per environment, and each
Pulumi process sees exactly one Cloudflare token:

1. **R2 pass**: the R2 read token, with `--exclude` for the Cloudflare Zero
   Trust, DNS record, ruleset and zone setting resources
   (`contabo_drift.py refresh-excludes`). Excluded resources are neither
   refreshed nor planned in this pass.
2. **Edge pass** (issue 751): the read-only edge token
   `contabo-clusters-<env>-edge-read` as `CLOUDFLARE_API_TOKEN`, with
   `--target` for exactly the same patterns (`contabo_drift.py edge-targets`),
   so only the edge types are refreshed and planned. An out-of-band change of
   a live tunnel, tunnel config, Access policy or application, DNS record, WAF
   ruleset or zone setting is reported as drift, and an unapplied create or
   update of one as pending.

`contabo_drift.py analyse` takes both previews (`--preview` and
`--pulumi-status` in pairs) and writes one report; a pass that is unreadable,
has an error diagnostic or exits non-zero without a change makes the report
failed. The real Pulumi v3.223.0 captures `tests/fixtures/contabo_drift/g.json`
and `h.json` show that `--exclude` and `--target` scope the refresh itself, so
neither pass reads a resource its token cannot read. A missing edge token
fails the leg (fail closed), so it must exist before this runs: see
`docs/state-backend.md`, section 2c. The idempotence preview has no refresh
and no exclude, so it still plans every resource with the R2 read token. A
unit test fails when `pulumi/clusters` adds a Cloudflare type that is neither
R2 nor an edge type, and another when an edge type has no read group of the
edge token.

The edge token's permission groups are the read twins of the admin token's
edge groups: Cloudflare Tunnel Read and Access: Apps and Policies Read on the
account, and Zone Read, DNS Read, Zone Settings Read, Zone WAF Read and Cache Settings Read on only
that environment's zone. It never holds Tunnel Write, which can read connector
tokens, nor any R2 group. Tunnel Read and Access Read exist only at account
scope, so the test edge token can also read prod tunnels and Access objects
(read only; no connector token).

A tunnel's connection-state outputs (`connections`, `connsActiveAt`,
`connsInactiveAt`, `status`) change whenever a connector reconnects, so the
analyser does not count them as drift (`contabo_drift.VOLATILE_PROPERTIES`).
Consequence: a rogue connector run elsewhere with a leaked tunnel token is not
reported by the nightly. The nightly also refreshes only managed objects, so a
new, unmanaged DNS record, Access application or bypass policy in the zone or
account is not reported either.

The first nightly with the edge pass (run 50919380569) also showed four kinds
of refresh noise, which the analyser now ignores, each by its narrowest path:

- a Contabo firewall's `instancesStatuses` changing between two healthy
  lists, the per-node apply status Contabo reports after an attach (the
  provider stores `[]` until it first reads the firewall). A list is healthy
  when every entry has only `instanceId`, `status` and `errorMessage`, status
  `ok` (the API enum: `ok`, `processing`, `deleting`, `error_processing`,
  `error_deleting`) and no error message, and its instance ids are exactly
  the firewall's `instanceIds`. An empty list is healthy in the stored state,
  but in the refreshed state only when no instance is attached. A failed,
  processing, partial or foreign status, or an unknown entry shape, is still
  drift (names only, never the message). `instanceIds` is always compared;
  the provider's read (`terraform-provider-contabo` v0.1.44,
  `AddFirewallToData`) sets it and `rules` from the live firewall, so a
  detach stays drift;
- Contabo's own default inbound rule after the reviewed rules. Contabo reads
  back a trailing rule "Block all traffic" (action `drop`, protocol any, port
  any, source any; its panel states that all inbound traffic is blocked by
  default), so the live prod `rules` were the reviewed UDP 51820 rule plus
  that rule (confirmed read-only in the panel on 2026-12-22). The refreshed
  `rules` are compared without exactly one such trailing rule, and the
  `update` of `rules` the provider then plans is ignored when the live rules
  are the program's plus exactly that rule. This equivalence is the
  nightly's policy only (`analyse --nightly-equivalence`), and it applies
  only when the same preview's refresh produced the trailing rule: a refresh
  step of the firewall precedes the update, its stored rules do not end with
  the default rule, and the refreshed ones do. The post-apply idempotence
  check never passes the flag, so any planned firewall update fails it. Port and source lists are sets
  in the provider schema, so they compare sorted. Every source entry is
  compared with both address families as explicit lists: the provider sends
  an unset family as `[]` (`getSrcCidrIpv6Addresses` returns an empty list)
  and stores both as sets, so the state outputs hold `ipv6s: []` where the
  program sets only `ipv4s`. A missing family therefore counts as `[]`, and
  `None` or any address (`AnyIPv6`, `::/0`) still differs. Any other extra,
  missing, reordered or changed rule, a second default rule, a default rule
  that is not trailing, or a vanished default rule in the stored state is
  still drift. Residual risk: while the stored state holds only the reviewed
  rule, a default rule that disappears from the live firewall is not
  reported (the live rules then equal the stored ones), exactly as before
  this change. The Contabo panel states that inbound traffic is blocked by
  default, so the rule appears to display the policy rather than enforce it;
  a separate check that the attached firewall ends with exactly one default
  rule is a possible follow-up;
- the entries (`obj.ps.<name>` and `obj.renamed.<name>`) in
  `__pulumi_raw_state_delta`, the raw Terraform shape bookkeeping of the
  bridged providers, of the tunnel's volatile properties and of firewall
  statuses and rules whose normalised values are equal. Any other entry of
  the delta is still compared;
- a letter-case-only difference of an R2 bucket's `location`: the program
  sets the lower-case hint `weur`, the Cloudflare API reports locations in
  upper case, and the provider plans no change for it. Another location is
  still drift.

A default-rule `update` still makes `pulumi preview --expect-no-changes` exit
non-zero. The nightly counts that exit as explained, so the report is clean
rather than failed, only when it is provably the expect-no-changes
assertion: the preview JSON is complete (it has `changeSummary` and
`duration`) and has no error diagnostic, and the pass's captured stderr
(`--pulumi-stderr`, never printed by the analyser and shredded afterwards)
holds `no changes were expected but changes were proposed` and no other
line. An interrupted, incomplete or otherwise failed preview, or any other
non-zero exit without a change, is still failed.

A `/pulumi <env> up` previews without `--refresh`, so it plans against the
state, not the live object: it does not undo a live change the nightly found
unless that change is first refreshed into the state.

## Cost

- Existing servers are kept. The benchmark VPS and the UK VPS are already
  paid for and are imported, not ordered again.
- At most 4 servers in total across both stack files: 3 Cloud VPS 8 NVMe in
  `main` (including the imported benchmark VPS) and the 1 imported UK VPS in
  `rehearsal`. The `nodes` guard enforces this on the committed config. The
  `creates` guard limits `main` to its 2 declared, non-imported nodes and
  `rehearsal` to none.
- The prices are those of the order page, read by the owner on 2026-12-16 (issue 649): 17.00
  EUR net a month for a Cloud VPS 8 NVMe on the monthly term, and 3.25 EUR more for the UK
  region of the `rehearsal` node. With 20 percent VAT the 3 `main` servers cost 61.20 EUR a
  month and the `rehearsal` server costs 24.30 EUR. No invoice is recorded yet. The ledger
  with all lines and three price scenarios is in [the M-WEB record](m-web-record.md#cost).
- Nothing is ordered by CI on its own. Through the reviewed workflow, a server can be ordered only by an
  approved `/pulumi prod up` whose reviewed preview shows a `create` for a
  declared, non-imported `main` node that no live server already has. The PR
  that adds this stack orders nothing.

## Open questions

- OQ-1: resolved, Cloudflare R2 (above).
- OQ-2: region of the `rehearsal` node. The committed value `UK` is a
  proposal until the owner confirms it.
- OQ-3: the stack-to-environment mapping (`test` to `rehearsal`, `prod` to
  `main`).
- OQ-4: whether the benchmark VPS is the first `main` node (committed as
  `main-1`).
- Firewall source: resolved by S1.3 (#384). `main` accepts only UDP 51820
  from the main peers (derived from the instance addresses), `rehearsal` has
  no rule. Both stacks attach the firewall (issue 792): `rehearsal` first as
  the canary, `main` after its joins (RI019).
