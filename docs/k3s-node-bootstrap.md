# k3s node bootstrap and reinstall runbook (S1.8)

This runbook covers the pinned k3s install of a Contabo node through
cloud-init and the reviewed reinstall that triggers it. Design record:
`specs/issue-389-k3s-cloud-init/architecture.md`. Provider background: P4 and
P6 in [docs/contabo-provider.md](contabo-provider.md). First-boot contract of
the platform tree: [docs/platform-tree.md](platform-tree.md).

## What the flow does

- Pulumi keeps `ignoreChanges` on `userData`, `imageId`, `rootPassword` and
  `sshKeys`. It never reinstalls a server (P4, P6).
- A node is reinstalled only by `scripts/contabo_reinstall.py`, called from the
  `reinstall-run` job of `.github/workflows/contabo-pulumi.yml`, after
  `pulumi up` succeeded.
- The trigger is a reviewed change to the node entry in
  `pulumi/clusters/Pulumi.main.yaml` or `Pulumi.rehearsal.yaml`:

  ```yaml
  reinstall:
    generation: 1      # ledger generation + 1
    role: init         # init (first server) or join
    previousMemberRemoved: 2      # optional, equals generation; see "Re-joining a former member"
  ```

  A node is pending when its configured generation differs from the applied
  generation in the ledger. A plain `up` with nothing pending never reinstalls.
- The ledger is one JSON object per stack in the R2 state bucket under
  `contabo-reinstall/<stack>.json`. It records `intent` before the Contabo
  call, then `accepted` (HTTP 200) or `failed` (definite rejection). A network
  error or HTTP 5xx keeps `intent`.
- User data holds no secret. It carries the non-secret k3s config, the
  first-boot script and presigned URLs for a per-node bootstrap object in R2.
  The `GET` and `DELETE` URLs expire within 1 hour. A third URL, a `PUT` for
  the done report, lives 7 days.
- The bootstrap object carries the secrets (cluster token, etcd snapshot keys,
  and for `init` the sealing key and the Argo CD GitHub App credential, plus
  the WireGuard private key). First boot fetches it, deletes it right after,
  installs the pinned k3s (version and SHA-256 from
  `pulumi/clusters/k3s-pin.json`), and uploads a done report.
- When `contabo-clusters:zeroTrust.enabled` is `true` in the committed stack
  file (missing means disabled), the bootstrap object also carries
  `cloudflared: {hostToken, ingressToken}` (`null` when disabled; the ingress
  token is `null` on a `join` node). See "Cloudflare host tunnel" below.
- A node is verified only when the ledger says `accepted` and its done report
  says `"result": "ok"` with the expected sealing fingerprint and k3s version
  (and Applications `root` and `argocd` Synced and Healthy on the init node).

## Prerequisites

All of these must hold before the first rollout PR. The plan refuses the
reinstall with a finding code when one is missing.

Accepted deviation (NFR-389-4): the first-boot script SHA-256-checks every
download it makes itself (k3s, helm, kubectl and the bootstrap object), and the
repo checkout is pinned to a commit. Two things are not hash-pinned: the
cloud-init apt packages (`ca-certificates`, `git`, `nftables`,
`wireguard-tools`), which rely on Ubuntu archive signatures, and the k3s
packaged system images, which are pulled by tag and tied to the pinned k3s
release. Pinning them is a follow-up.

1. S1.3: the module `scripts/contabo_node_network.py` is merged and every node
   has `wireguardIp` and a real `wireguardPublicKey` in its stack file
   (RI009, RI014).
2. S1.4: the owner has set these as environment secrets of the GitHub
   Environments `contabo-test` and `contabo-prod` (names only here, never
   values): `K3S_CLUSTER_TOKEN`, `K3S_ETCD_S3_ACCESS_KEY_ID`,
   `K3S_ETCD_S3_SECRET_ACCESS_KEY`, `K3S_SEALING_CERT_PEM`,
   `K3S_SEALING_KEY_PEM`, `ARGOCD_GITHUB_APP_ID`,
   `ARGOCD_GITHUB_APP_INSTALLATION_ID`, `ARGOCD_GITHUB_APP_PRIVATE_KEY`, and
   `CONTABO_WG_PRIVATE_KEY_MAIN_1`, `_MAIN_2`, `_MAIN_3`,
   `_REHEARSAL_1` (RI008). Only the `reinstall-run` job reads them.
   Scope: `CONTABO_WG_PRIVATE_KEY_MAIN_1` to `_MAIN_3` exist only in
   `contabo-prod`, and `CONTABO_WG_PRIVATE_KEY_REHEARSAL_1` only in
   `contabo-test`. Every value differs per environment. No repository-level or
   organization-level secret may use any bootstrap secret name. The helper
   refuses (RI008) when the WireGuard key of another stack is set.
3. S1.5: the etcd snapshot bucket named by `etcdS3Bucket` exists
   (`backups-etcd`, `backups-etcd-rehearsal`). etcd-s3 uses the default
   (non-EU) R2 endpoint `<account>.r2.cloudflarestorage.com`, so create these
   buckets without the EU jurisdiction, or change the endpoint together with
   the buckets.
4. S1.9: the sealing key exists and `sealingCertSha256` in the stack file is
   the SHA-256 of its certificate's DER; the apply also requires that the
   private key matches the certificate's public key (RI010, no value printed).
5. `cluster.nodeCidrs` in `platform/tenancy/values.yaml` equals the sorted set
   of the four live public IPv4 `/32` addresses (RI012). Read them from the
   preview's discover data of `/pulumi test preview` and `/pulumi prod preview`.
6. `image` in the stack file resolves to exactly one Contabo image (RI007).
7. `pulumi/clusters/k3s-pin.json` equals the k3d node image tag in
   `platform/versions.yaml` (RI013).
8. S1.5 (blocking): the 1-day R2 lifecycle expiry rule on the
   `contabo-bootstrap-objects/` prefix of the state bucket exists, on that
   prefix only. Do not run the first live reinstall without it: it is the
   backstop that removes a secret-bearing bootstrap object the helper could
   not delete. Never put an expiry on `contabo-bootstrap/` (done reports).

## Rollout order

One pull request per step. Each step is the same sequence of comments and
approvals; run it on the test stack (`rehearsal`) first where noted, then the
production stack with `prod` in place of `test`.

1. rehearsal-1: add `reinstall: {generation: 1, role: init}` to its node in
   `Pulumi.rehearsal.yaml`.
2. main-1: add `reinstall: {generation: 1, role: init}` in `Pulumi.main.yaml`.
   This wipes the old benchmark data on main-1, which the owner accepted.
3. main-2: add `reinstall: {generation: 1, role: join}`.
4. main-3: add `reinstall: {generation: 1, role: join}`.

Only one `main` node is reinstalled per apply, and `join` needs a verified peer.

A reinstall PR changes only the node `reinstall` entry. It must not also change
`scripts/platform_tree.py`, `platform/` or the k3s, helm or kubectl pins: first
boot runs the platform tree of `main` together with the pins of the PR, so a
mixed change would install a combination nobody reviewed. Land such changes in
their own PR first.

### Re-joining a former member (generation 2 or later)

A `join` of a node whose ledger entry ever reached `accepted` or `intent` was
or may have been a cluster member (RI017). The ledger keeps this as the sticky
`memberGeneration`, so a later `failed` entry does not clear it. Before the reinstall, from a healthy server run
`kubectl delete node <name>`. That removes the k3s node-password Secret and the
etcd member; otherwise the fresh node is rejected or collides with the stale
member. Then set `previousMemberRemoved` in the node's `reinstall` entry to the same
number as its `generation`, in the same reviewed PR. Any other value, including
one left from an earlier generation, keeps RI017 active.
A rebuild of the whole `main` cluster handles RI017 in its own way; see
"Rebuilding the main cluster".

Sequence for each step:

1. Comment `/pulumi test preview` (or `/pulumi prod preview`). The PR comment
   shows the `DESTRUCTIVE: reinstall wipes the disk` block with node,
   generation and role, or `Reinstall: none`. Findings are listed under it.
2. Add the label `allow-destructive-infra-change`. It is an acknowledgement:
   every guard still applies, and the label never overrides a finding.
3. Comment `/pulumi test up` (or `/pulumi prod up`).
4. Approve the `apply-run` environment gate after reading the posted
   re-preview and reinstall block. `pulumi up` runs.
5. Approve the second gate, the `reinstall-run` environment, after `up`
   finished. The job re-checks the PR and the label, verifies the plan hash,
   and starts the reinstall.

Do the production step only after the matching test-stack step is verified.

## Rebuilding the main cluster

Use this only when the whole `main` cluster is replaced and nothing on it is
worth keeping (issue 751). The owner chose this on 2026-12-22 so that main-1,
main-2 and main-3 get the Cloudflare host connector. The reasons:

- All three nodes were verified at generation 1.
- Prod has no admin path to run `kubectl delete node`.
- The cluster held only k3s, Argo CD and the platform add-ons.

Without the exception, RI004 refuses a new `init` while a node is verified,
and RI017 refuses a former member that re-joins.

### The `clusterRebuild` exception

The reviewed trigger is the stack key `contabo-clusters:clusterRebuild: N` in
`Pulumi.main.yaml`. N is the rebuild number, an integer from 1 to 1000. Use 1
for the first rebuild and a higher number for each restart. Pulumi rewrites
top-level config values as strings during a preview, so the parser also accepts
the exact decimal string (`"1"`) and refuses any other string. The stack file
parser refuses the key in any other stack, so `rehearsal` keeps its rules.

The rebuild in force is N while the key is set. Without the key, it is the
highest `rebuildMember` in the ledger, so a recorded rebuild stays in force
when the key is removed. Without either, the rules above apply unchanged.

An `intent` or `accepted` ledger write made while a rebuild N is in force
records `rebuildMember: N` on that node's entry. Like `memberGeneration`, the
value is sticky, and a `failed` write never changes it. The plan entry
carries `rebuild: N`, so the marker is part of the reviewed plan hash. While
rebuild N is in force:

- Only entries marked `rebuildMember: N` can be verified. Every other
  verification belongs to a cluster that the rebuild replaces, whatever its
  generation. This applies to peer selection, RI004, RI019 and the
  `Verified nodes` line.
- RI004: a node can run `init` while no node of rebuild N is verified and no
  other node has an `init` entry of rebuild N in `intent` or `accepted`.
  The init creates the new cluster. No other node may be pending.
- RI005: a `join` needs a peer verified under N, so every join enters the new
  cluster. `joinServer` is the lowest-named such peer.
- RI017 is satisfied for a node whose entry is not marked `rebuildMember: N`.
  That node never joined the rebuilt cluster, so the cluster holds no node
  object and no etcd member of it. A node marked N may be a member, so RI017
  applies to it as usual.
- RI021 refuses a key value below a `rebuildMember` already in the ledger. It also
  refuses an `init` once another node is marked `rebuildMember: N`. A flag
  left in place therefore cannot wipe the rebuilt cluster, and only a
  reviewed higher N starts another rebuild. The init node's own entry does
  not count, so a failed init can retry.

Why RI017 is satisfied automatically instead of through
`previousMemberRemoved`: that key states that someone ran
`kubectl delete node` against the cluster the node joins. During a rebuild
nobody runs that command. Setting the key would be a false statement and
would weaken its meaning for later re-joins. The exception comes instead
from the reviewed flag and the ledger marker. It covers only nodes that the
ledger shows never joined the rebuilt cluster.

The marker matters more than the generation. A node of the old cluster can
already sit at a higher generation, for example after a rolling replacement.
Its verification is still void, so a join can never be sent to the old
cluster.

After the rebuild, every node is marked N. Removing the key then changes
nothing, because the ledger keeps rebuild N in force: later joins are marked
N, so RI017 applies to every member, and a node that was never rebuilt stays
unverified. Start any new rebuild with a higher number.

### What first boot does during a rebuild

- **No etcd restore.** The `init` node renders `cluster-init: true` and
  starts a plain `k3s server`, never with `cluster-reset` or a restore path.
  The old cluster's snapshots under `main/` in `etcdS3Bucket` are never
  restored. k3s snapshot retention works per node name, so the new nodes may
  prune old snapshots that carry their names.
- **Same secrets.** The sealing key is applied again from
  `K3S_SEALING_CERT_PEM` and `K3S_SEALING_KEY_PEM`, so `sealingCertSha256`
  does not change. Secrets sealed with that certificate still decrypt.
  `K3S_CLUSTER_TOKEN` does not change either.
- **Same peers and firewall.** WireGuard peers come from the stack file, not
  from the ledger, so every node keeps the same peer set (RI014). The
  firewall stays attached and its preview step stays `same`, so RI018 and
  RI019 do not fire. A preview that re-targets the firewall during the
  rebuild is refused, because the old nodes now count as unverified.
- **Old nodes keep running.** A node keeps running the old cluster until it
  is wiped. After step 1, main-2 and main-3 still hold the old etcd quorum.
  After step 2, main-3 runs alone without quorum. The old etcd members reject
  the new main-1 because its cluster ID differs. Run the three steps without
  long pauses.

### Prerequisites

- Every prerequisite above still holds (RI007 to RI014).
- Do not change `k3s-pin.json`, `platform/` or `scripts/platform_tree.py`
  during the rebuild. RI016 compares the pin with the new main-1 report.
- For the host connector, `zeroTrust.enabled: true` must already be committed
  and applied on `main`. Then the tunnels exist (RI020) and
  `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` is set in `contabo-prod`; see
  docs/cloudflare-access.md. Otherwise the nodes come back without the
  connector.
- The ledger shows all three nodes `accepted` at generation 1.

### Steps

Use one PR per step. Each step is a production rollout step and uses the
sequence above: the label, `/pulumi prod preview`, `/pulumi prod up` and both
approvals. Each PR also updates the committed-config assertion in
`tests/unit/test_contabo_preapply_guard.py`.

1. Add `contabo-clusters:clusterRebuild: 1` and set main-1 to
   `reinstall: {generation: 2, role: init}`.
   - The preview shows `Verified nodes: none` and no finding.
   - Wait for the main-1 done report with `"result": "ok"`. A new preview
     then shows `Verified nodes: main-1`.
2. Set main-2 to `reinstall: {generation: 2, role: join}`.
   - The plan shows `joinServer` `10.89.0.1`.
   - Wait until the verified set is main-1 and main-2.
3. Set main-3 to `reinstall: {generation: 2, role: join}`. Wait until all
   three nodes are verified.
4. Optional cleanup: remove `clusterRebuild` in a reviewed PR. The ledger
   keeps rebuild N in force, so this changes no plan.

### When a step fails

| Situation | Action |
| --- | --- |
| Refused before any write (exit 2) | Fix the cause and preview again. Nothing changed. |
| The rebuild init is `failed`, `intent`, or `accepted` without an `ok` report | Bump that node's generation and keep its role `init` and the flag. RI021 ignores the init node's own entry. |
| A join `failed` by definite rejection (no marker) | Bump that node's generation and keep its role `join` and the flag. RI017 stays satisfied. |
| A join is `intent`, or `accepted` without an `ok` report | The node may now be a member of the new cluster, so RI017 applies to it. With no admin path, restart: raise `clusterRebuild` to N + 1 and give this node the next generation with role `init`. RI015 makes it the next node to move anyway. Then the other nodes join at their next generation, one per PR. |

## Firewall attach

The Contabo firewall `cluster-fw` is attached by `firewallAttach: true` in the
stack file (issue 792). The host `nftables` policy is already in force on every
reinstalled node, so the provider layer is a second layer. Contabo documents a
permanent inbound drop and open outbound traffic, but not whether replies to
outbound connections pass. The order below proves this on a disposable node
first. First boot fetches from R2, GitHub, the Ubuntu archive and the k3s
release assets; it never calls the Contabo API. Only the `reinstall-run` job,
on a GitHub runner, calls the Contabo API, and the firewall does not filter
that.

Order, one change per apply:

1. `rehearsal` attaches first (`/pulumi test up`). Preconditions: rehearsal-1
   is verified (RI019 enforces it) and the VNC console works. The S38.3
   tunnel did not exist at attach time; its check under the attached
   firewall is an owner step in docs/cloudflare-access.md.
2. The `main` rollout continues detached: main-1 init, then main-2 and main-3
   join over WireGuard, each in its own apply.
3. Rehearsal-1 generation 2 reinstall under the attached firewall. A done
   report with `"result": "ok"` proves that first boot survives the firewall.
4. `main` attaches in a separate one-line PR, after all three main nodes are
   verified (RI019 enforces it) and step 3 passed.

Why `main` attaches after the joins:

- A join's first boot needs outbound HTTPS and DNS, and WireGuard to the init
  peer. Attaching first would add an unproven failure mode to the most fragile
  step. A failed join costs a generation bump and an etcd member cleanup
  (RI017).
- During the joins the host policy already drops every public port except UDP
  51820 from peers. A delay of a few applies adds little exposure.
- The S38.3 tunnel exists on a node only after its reinstall.
- One change per apply keeps a failure attributable.

Plan checks (`contabo_reinstall.py plan`):

- RI018: the preview attaches or re-targets the firewall in the same apply as
  a pending reinstall.
- RI019: the preview attaches or re-targets the firewall and a configured node
  of the stack is not verified. One finding per node.

Both refuse an `up` even when no node is pending, and they show in the preview
comment under `Reinstall: none`. Other findings keep the rule that they block
only while a node is pending. A detach is never refused. The `apply-plan` job
log then says `the reinstall plan has findings for a pending node`; read the
RI018 or RI019 lines printed above it, because no node needs to be pending.

Live checks:

| Check | How | When | Proves |
| --- | --- | --- | --- |
| Statefulness, normal traffic | After `/pulumi test up`: Argo CD keeps syncing from GitHub; the Cloudflare tunnel (S38.3) check follows once zeroTrust is enabled (docs/cloudflare-access.md) | Right after the rehearsal attach | Replies to outbound TCP, QUIC/UDP and DNS pass |
| Statefulness, first boot | Rehearsal-1 generation 2 reinstall with the firewall attached; done report `"result": "ok"` | Before the `main` attach | First boot (R2, GitHub, apt, DNS, NTP) survives the firewall |
| External scan | `make contabo-network-check` from a non-peer host | Baseline now; again after each attach | Nothing answers TCP from a non-peer, including 6443 and 10250 |
| Provider layer | Preview after `up` shows `cluster-fw` `same` with the instance ids | After each attach | The Contabo firewall is attached with the reviewed rules |
| Host layer | `kubectl debug node/<node> --profile=sysadmin -it --image=<pinned debug image> -- chroot /host nft list table inet vilna_host` over the Access kube path, once `zeroTrust` is enabled and admin kube credentials exist (docs/cloudflare-access.md follow-ups); record PENDING until then. The rescue system cannot prove it: it does not load the node's ruleset | After each reinstall | `nftables` drops 6443 and 10250 from non-peers on its own |
| WireGuard only (R63) | `tcpdump -ni eth0 'host <main-3 public IPv4> and not udp port 51820'` on main-2 during a pod-to-pod request to main-3 captures no packet | After the `main` joins | Node-to-node traffic is only WireGuard |

`make contabo-network-check` needs no credential. It reads `cluster.nodeCidrs`
from `platform/tenancy/values.yaml` (or repeated `ADDRESS` values), makes one
TCP connect per port (22, 80, 443, 2379, 2380, 6443, 9100, 10249, 10250), and
prints `open`, `closed`, `filtered` or `error` per address. Only a timeout
counts as `filtered`; a local failure such as no route or an egress block is
`error`, because it proves nothing. Exit 0 means every probe is `filtered`.
Exit 1 means something answered. Exit 2 means an input error or an `error`
probe (inconclusive). While the host policy already drops these ports, an
outside probe cannot tell the two layers apart. The preview after `up` proves
the provider layer, and `nft list table` proves the host layer. Set
`OUTPUT=<file>` for a JSON report. UDP 51820 cannot be proven from outside,
because WireGuard never answers an unauthenticated packet. The reviewed rule
set in the preview and the pre-apply firewall guard prove it. The check probes
IPv4 only. The host table is `inet` and drops IPv6 too. The owner checks the
IPv6 path in the Contabo panel.

Recovery: the attach and the detach are Contabo API calls made by Pulumi, so
undoing a wrong attach needs no node access. Open a reviewed PR that reverts
`firewallAttach` to `false` and comment `/pulumi test up` (or `/pulumi prod up`).
If a first boot failed under the firewall, reach the node through the Contabo
rescue system plus the VNC console (docs/cloudflare-access.md). Follow the recovery table below, then bump the generation.

## Verify

- The `reinstall-run` log prints node names, ids, generation and the object key
  only. The PR comment of `apply-report` shows `reinstall=success`.
- The ledger `contabo-reinstall/<stack>.json` shows the node `accepted` at the
  new generation.
- The done report `contabo-bootstrap/<stack>/<node>/<nonce>.done.json` shows
  `"result": "ok"`. A later preview of the PR (or the next one) shows
  `Reinstall: none` and a `Verified nodes: <names>` line (or
  `Verified nodes: none`). The line comes from the `verified` list of the
  reinstall plan: the accepted ledger nodes whose done report passes the plan
  checks (identity, k3s version, application health, sealing fingerprint).
  Because `verified` is part of the hashed plan, a node becoming verified after
  the reviewed preview makes `up` refuse with "the reinstall plan changed";
  run the preview again. `reinstall-run` also refuses with "the live plan
  differs from the approved plan (stale input)" if the verified set changes
  after the approval; it fails closed and nothing is wiped. The plan's
  `joinNodes` list (the ledger's join-role nodes) is hashed the same way and
  changes only with a ledger write. A first-boot rerun that
  flips a report from failed to ok also changes the verified set, so
  re-preview before `up`.
- Application `root` and `argocd` are Synced and Healthy on the init node.
- Every `/pulumi … preview` comment, and the apply re-preview comment posted
  before the apply-run approval, lists the fetched done reports under
  "First-boot reports (as reported by the node; the plan decides
  verification)" (at most 10 nodes; result, allowlisted k3s version, shortened
  sealing fingerprint, root and argocd states; no secret; invalid values show
  as `invalid`). The block can also read `First-boot reports: unreadable` (the
  file is not valid JSON), `First-boot reports: none` (no accepted node),
  and per node `no report yet` or `unreadable`. A join node checks no Argo CD
  Applications, so its report has none; when the reviewed ledger records the
  node with role `join`, the block shows `applications n/a (join)` instead of
  `missing`. The role comes from the plan's `joinNodes` (ledger roles), never
  from the node-written report; an init node without applications still shows
  `missing`, and a malformed applications value shows `invalid/invalid`. The
  7-day preview artifact holds only an allowlisted projection of the reports (`done-reports.json`,
  written by `contabo_stack.py project-reports`) with its
  `done-reports.json.sha256`, which `preview-check` verifies like the
  reinstall plan; the raw node-written file is never uploaded. The
  projection runs in the credentialed step of both the preview and the apply
  re-preview. A projected value that equals or contains a run credential (the
  Contabo OAuth2 values, the R2 keys, the Pulumi passphrase or the Cloudflare
  token, the same set the redacted preview and the summary scrub) is
  `invalid`. A node name that is not a valid node name or holds a credential
  is left out of the projection, so that node does not appear in the
  first-boot reports block. The reinstall-plan block (pending nodes and
  Verified nodes) comes from the reviewed stack config and ledger and does not
  apply this rule. In the Guards list, `firewall` is the preview rule check
  and `firewall-config` the committed stack-file check.

## Cloudflare host tunnel (issue 751, S38.3)

Only when `contabo-clusters:zeroTrust.enabled` is `true` for the stack.

- Finding RI020 (apply, environment check): before any ledger write, R2 write
  or Contabo call, `contabo_reinstall.py apply` reads the connector token of the
  tunnel `<stack>-host-<node>` (and, for role `init`, of `<stack>-ingress`) with
  `CLOUDFLARE_API_TOKEN` and `R2_ACCOUNT_ID`: `GET .../cfd_tunnel?name=<name>&is_deleted=false`
  must return exactly one tunnel, then `GET .../cfd_tunnel/<id>/token`. Any
  other answer (zero or several tunnels, a non-200 status, a transport error)
  refuses the apply with RI020 and nothing is written. Errors carry a status
  or an exception class only, never a response body. `CLOUDFLARE_API_TOKEN`
  (the `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` environment secret) is required only
  when enabled; its absence is RI008. Every fetched token and the API token
  are printed as `::add-mask::` lines first, join the user data scan and the
  top-level redaction.
- First boot step `host_tunnel` (after `network`, before `k3s`, so the admin
  path exists even if k3s fails; skipped when the section is `null`):
  installs `/usr/local/bin/cloudflared` from the pinned `tools.cloudflared`
  entry of `platform/versions.yaml` (SHA-256 checked), writes the token to
  `/etc/vilna/cloudflared/host.token` (mode 0600, root) and enables
  `/etc/systemd/system/vilna-host-tunnel.service`. The unit runs
  `cloudflared tunnel --no-autoupdate --metrics 127.0.0.1:20241 run --token-file
  ${CREDENTIALS_DIRECTORY}/token` as a `DynamicUser` that receives the file
  through `LoadCredential=token:...`, with `Restart=always`, `NoNewPrivileges`,
  `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, an empty
  `CapabilityBoundingSet` and `RestrictAddressFamilies=AF_INET AF_INET6
  AF_UNIX AF_NETLINK`. The step is idempotent: a binary that already matches
  the pin is not downloaded again.
- First boot step `tunnel_secret` (init node only, after `sealing` and before
  Argo CD bootstrap): applies namespace `cloudflared` and Secret
  `tunnel-token` (type `Opaque`, key `token`) from `ingressToken`. The value is
  never logged; it travels on kubectl stdin.
- Rotation: rotate the tunnel secret in Cloudflare (or replace the tunnel),
  then reinstall the node (host token) or the init node (ingress token).

## Admin access

There is no SSH. Cloudflare Access (S38.3) reaches a node only after
`zeroTrust.enabled` is true and the node is reinstalled. Until then, and as
break-glass, use the Contabo rescue system plus the VNC console: nodes have no
console login (docs/cloudflare-access.md). `sshKeySecretIds` only supports the
rescue path.

## Recovery

| Situation | Action |
| --- | --- |
| Ledger `intent` or `failed` at the configured generation (RI015) | Check the Contabo panel for the instance state. Then bump to generation + 1 in a reviewed PR. Nothing else moves on; there is no manual override. |
| Helper exit 1 | Failed, or outcome unknown. This includes `contabo reinstall failed: intent outcome unknown` (the intent write failed with a 5xx or transport error, so the ledger may or may not hold `intent`; nothing was uploaded and Contabo was not called) and a failed token refresh after a 401 (no second reinstall call was sent; the bootstrap object is deleted). The ledger may hold `intent` or `failed`. See the row above. |
| Helper exit 2 | Refused before any write (finding, stale plan, missing label or input), including a ledger conflict (HTTP 412 on the intent write: the ledger changed since the plan). Fix the cause or re-plan; nothing was changed. |
| First boot exit 3 | `sealing key mismatch`: the cluster holds another sealing key than `sealingCertSha256`. Nothing further was applied. Fix the fingerprint or the key, then bump the generation. |
| First boot exit 4 | `bootstrap object unavailable; bump the generation`: the URL expired or a partial first boot left no object. Bump the generation. |
| First boot exit 5 | Post-join k3s version mismatch. First boot stopped k3s and uploaded a failed report. On a healthy server run `kubectl delete node <name>` (k3s removes the etcd member), correct the pin, then bump the generation. |
| Bootstrap object expired | Same as exit 4. |

## Live verification

Rehearsal rebuild: PENDING (owner, after merge). All current evidence is unit
and fixture evidence.

## Accepted risks

- The `reinstall-run` environment approval can come from the person who
  dispatched the run. This is the same owner decision as for `apply-plan`
  (2026-12-20). The guards, the label and the plan hash still apply.
- After a first-boot failure before cleanup, the local copy
  `/var/lib/vilna/first-boot/bootstrap-object.json` (mode 0600, holds keys)
  stays on the node until the next reinstall wipes the disk.
- Once a main node is verified, a total cluster loss is recovered through an
  etcd restore ([runbook](runbooks/etcd-restore-contabo.md)), or through the reviewed one-shot rebuild
  of "Rebuilding the main cluster", which discards all cluster state.

## Notes

- `K3S_CLUSTER_TOKEN` is a plain shared secret. Join traffic runs only over
  WireGuard between authenticated peers, so the CA hash of the long
  `K10<ca-hash>::server:<secret>` form is not pinned. Optional hardening after
  the init node is verified: rotate the token to the `K10` form.
- The first-boot script deletes the R2 bootstrap object right after it fetched
  it. The secret-bearing objects live under
  `contabo-bootstrap-objects/<stack>/<node>/<nonce>.json`, apart from the done
  reports (`contabo-bootstrap/`). The S1.5 1-day R2 lifecycle expiry rule on
  the `contabo-bootstrap-objects/` prefix of the state bucket (a prerequisite
  above) keeps a leftover object from outliving its generation. Never put an
  expiry on `contabo-bootstrap/`: the done reports are read later.
- Contabo user data is readable only by root on the node, and the tenant
  NetworkPolicies already deny `169.254.0.0/16`.
- `reinstall-run` resolves the current `main` commit (`git ls-remote`), prints
  it in its log, passes it as `--repo-revision` (first boot clones that exact
  revision) and the `apply-report` comment shows it as `revision=`.

## Upgrade seam (system-upgrade-controller)

Until that controller exists, upgrades go by hand: [Upgrade k3s](runbooks/k3s-upgrade.md).

`pulumi/clusters/k3s-pin.json` is the only version source. A later
system-upgrade-controller Plan reads it, so every upgrade is a pin bump and a
later join uses the same pin. RI016 refuses a join unless the pin equals the
`k3sVersion` of the newest verified done report of every verified peer. After a
pin bump and a controller upgrade those reports still show the old version, so
RI016 refuses joins until the controller story writes an upgrade record that
RI016 reads, or relaxes RI016 to "pin >= newest report version and the cluster
upgraded".
