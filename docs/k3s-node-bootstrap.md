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

## Verify

- The `reinstall-run` log prints node names, ids, generation and the object key
  only. The PR comment of `apply-report` shows `reinstall=success`.
- The ledger `contabo-reinstall/<stack>.json` shows the node `accepted` at the
  new generation.
- The done report `contabo-bootstrap/<stack>/<node>/<nonce>.done.json` shows
  `"result": "ok"`. A later preview of the PR (or the next one) lists the node
  as verified and `Reinstall: none`.
- Application `root` and `argocd` are Synced and Healthy on the init node.

## Cloudflare host tunnel (issue 751, S38.3)

Only when `contabo-clusters:zeroTrust.enabled` is `true` for the stack.

- Finding RI018 (apply, environment check): before any ledger write, R2 write
  or Contabo call, `contabo_reinstall.py apply` reads the connector token of the
  tunnel `<stack>-host-<node>` (and, for role `init`, of `<stack>-ingress`) with
  `CLOUDFLARE_API_TOKEN` and `R2_ACCOUNT_ID`: `GET .../cfd_tunnel?name=<name>&is_deleted=false`
  must return exactly one tunnel, then `GET .../cfd_tunnel/<id>/token`. Any
  other answer (zero or several tunnels, a non-200 status, a transport error)
  refuses the apply with RI018 and nothing is written. Errors carry a status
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

There is no SSH. After a reinstall, access the node through Cloudflare Access
(S38.3) or the Contabo VNC console. `sshKeySecretIds` only supports the
console and rescue path.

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
  etcd restore (out of scope here), not through a new `init`.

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

`pulumi/clusters/k3s-pin.json` is the only version source. A later
system-upgrade-controller Plan reads it, so every upgrade is a pin bump and a
later join uses the same pin. RI016 refuses a join unless the pin equals the
`k3sVersion` of the newest verified done report of every verified peer. After a
pin bump and a controller upgrade those reports still show the old version, so
RI016 refuses joins until the controller story writes an upgrade record that
RI016 reads, or relaxes RI016 to "pin >= newest report version and the cluster
upgraded".
