# Architecture: issue 389 (S1.8) pinned k3s through cloud-init

## 1. Decision summary

| ID | Decision | Why |
| --- | --- | --- |
| D1 | Pulumi keeps `ignoreChanges` on `userData`, `imageId`, `rootPassword`, `sshKeys` (unchanged `__main__.py`). The reinstall is done by a new helper `scripts/contabo_reinstall.py` called from the approved apply job. | Research R1: a provider-driven reinstall would loop on the changing presigned URL, break the saved plan and hide failures (P6). The S1.8 AC asks for `ignoreChanges`. |
| D2 | Reinstall trigger = per-node `reinstall: {generation: <int>, role: init\|join}` in the committed stack file. A node is pending when its config generation differs from the applied generation in the reinstall ledger. | Only a reviewed config change can reinstall; an unrelated `up` never does; a repeat `up` after success is a no-op. |
| D3 | Ledger = one JSON object per backend stack in the R2 state bucket, `contabo-reinstall/<backend-stack>.json`. Written only by the helper after the Contabo API accepted the reinstall. | Same credentials and bucket the stack already uses; survives across runs; readable at preview. |
| D4 | Pending reinstalls require the PR label `allow-destructive-infra-change` at both apply-plan and apply-run time. The label is an acknowledgement, not an override: every reinstall guard still applies. | Owner rule: the label stays the destructive contract. AGENTS.md: labels never override refusals. |
| D5 | `main` reinstalls at most one node per apply; `rehearsal` has one node and always `role: init`. On `main`, `role: init` is allowed only while the ledger shows no node of the stack ever installed; every later main reinstall is `role: join` to a peer that the ledger shows installed. | AC: a reinstalled first server joins with `--server` and never `--cluster-init`; rehearsal starts a new one-node cluster; owner: main nodes one at a time. |
| D6 | User data holds no secret. It carries the non-secret k3s config, the first-boot script, a presigned R2 `GET` URL and a presigned R2 `DELETE` URL for the per-node bootstrap object (both `X-Amz-Expires` <= 3600), and the object's SHA-256. | AC: only a presigned URL that expires within 1 hour; the script deletes the object. |
| D7 | k3s is pinned in `pulumi/clusters/k3s-pin.json` (version, linux-amd64 binary URL and SHA-256). A guard requires the version to equal the k3d node image tag in `platform/versions.yaml` with `-k3s1` mapped to `+k3s1`. helm and kubectl come from `platform/versions.yaml`. | One version for dev, CI and the cluster; a later SUC Plan reads the same file. |
| D8 | Network seam (agreed with S1.3, its architecture "Revision 2"): an optional module `scripts/contabo_node_network.py` owned by S1.3, function `node_network(stack: str, node: str, environ: Mapping[str, str], peers: Mapping[str, Mapping[str, str]]) -> dict`. `peers` maps every node of the stack, this node included, to `{"publicIpv4", "wireguardIp", "publicKey"}`. It reads the private key from `environ["CONTABO_WG_PRIVATE_KEY_<NODE>"]` (node name upper-cased, `-` -> `_`). It returns `{"files": [{"path", "mode", "content"}], "units": ["vilna-host-firewall", "wg-quick@wg0"], "mask": ["nftables"], "interface": "wg0"}`. First boot writes the files, masks the `mask` units (the distro `nftables.service` would flush the k3s tables) and enables `--now` the `units`. The output goes into the bootstrap object (it carries the private key). While the module is absent, the plan reports `network-seam-missing` and refuses the reinstall. | k3s must listen on WireGuard and never be exposed before nftables exist. We do not edit S1.3 files. |
| D9 | k3s listens on the WireGuard address: `node-ip`, `advertise-address`, `bind-address` = node `wireguardIp`; `flannel-iface: wg0`, `flannel-backend: vxlan`; `kubelet-arg: address=<wireguardIp>`; `tls-san` = `wireguardIp`. First boot waits (bounded) until `wg0` carries that address before installing k3s. | Owner requirement. vxlan over `wg0` keeps pod traffic encrypted without a second WireGuard layer; this deviates from the earlier "Flannel wireguard-native" architecture line and is recorded here. |
| D10 | First-boot script `scripts/k3s_first_boot.py` is Python standard library only, runs as root from cloud-init `runcmd`, and is idempotent through a marker `/var/lib/vilna/first-boot/generation-<n>.done`. | AC: the second run changes nothing; stdlib because the node has only system `python3`. |

## 2. Files

| Path | Story | Role |
| --- | --- | --- |
| `pulumi/clusters/k3s-pin.json` | A | k3s pin |
| `scripts/contabo_cloud_init.py` | A | pure renderer: `NodeSpec`, `render_user_data`, `render_k3s_config`, `scan_user_data` |
| `scripts/k3s_first_boot.py` | A | node-side first-boot script (embedded in user data) |
| `scripts/contabo_reinstall.py` | B | trigger parsing, ledger, plan, R2 SigV4 presign/get/put, Contabo reinstall client, bootstrap object builder, CLI `plan`, `apply` |
| `scripts/contabo_preapply_guard.py` | B | accept node keys `reinstall`, `wireguardIp`; stack keys `image`, `etcdS3Bucket`, `sealingKeyFingerprint`, `sshKeySecretIds` |
| `scripts/contabo_stack.py` | B | `summarize` shows the reinstall plan as a DESTRUCTIVE block |
| `pulumi/clusters/Pulumi.main.yaml`, `Pulumi.rehearsal.yaml` | B | new non-secret keys; no `reinstall` entry yet (the rollout PRs add them) |
| `.github/workflows/contabo-pulumi.yml` | C | plan in preview-run and apply-plan, label check, apply in apply-run |
| `docs/k3s-node-bootstrap.md`, `docs/contabo-provider.md`, `docs/platform-tree.md` | C | runbook, P6, reinstall contract |
| `tests/unit/test_contabo_cloud_init.py`, `test_k3s_first_boot.py`, `test_contabo_reinstall.py`, updated contabo tests | A-C | 100% line and branch |

## 3. Stack config contract

```yaml
config:
  contabo-clusters:image: ubuntu-24.04            # Contabo standard image name; resolved to exactly one imageId
  contabo-clusters:etcdS3Bucket: backups-etcd      # rehearsal: backups-etcd-rehearsal (S1.5 names)
  contabo-clusters:sealingKeyFingerprint: REPLACE_WITH_SEALING_KEY_SHA256   # S1.9; sha256 of the cert DER, lowercase hex
  contabo-clusters:sshKeySecretIds: []             # optional Contabo secret ids (break-glass), integers
  contabo-clusters:nodes:
    - name: main-1
      importId: "203850598"
      wireguardIp: 10.89.0.1
      wireguardPublicKey: REPLACE_WITH_WG_PUBLIC_KEY   # S1.3; 44-char base64, non-secret
      reinstall:            # absent until a rollout PR adds it
        generation: 1
        role: init
```

Validation (guard `nodes`/`unset`): `wireguardIp` IPv4 inside `10.89.0.0/16`,
unique across both stacks; `wireguardPublicKey` 44-char base64 ending
in `=` or a `REPLACE_WITH_` placeholder (placeholder blocks a pending
reinstall); `generation` int 1..1000; `role` in {init, join};
`image` matches `[a-z0-9][a-z0-9.-]{0,63}`; `sealingKeyFingerprint` 64 lowercase
hex or a `REPLACE_WITH_` placeholder (placeholder blocks a pending reinstall,
not a preview). Unknown keys are refused as today.

Addresses: main-1..3 `10.89.0.1`..`10.89.0.3`, rehearsal-1 `10.89.1.1`,
accepted by S1.3 on 2026-12-21. On the public address only UDP 51820 from the
peers is open; 6443, 2379-2380, 10250 and UDP 8472 only on `wg0`. There is no
SSH rule: after a reinstall admin access is Cloudflare Access (S38.3) or the
Contabo VNC console, so `sshKeySecretIds` is only for the console/rescue path.

## 4. Reinstall plan (`contabo_reinstall.py plan`)

Inputs: stack config, ledger JSON (absent = empty), discover output (instances
with id, ipv4), image list result, environment-variable presence (names only),
network seam presence, label acknowledgement flag.

Output `reinstall-plan.json` (no secret):

```json
{"stack": "main", "pending": [{"node": "main-2", "instanceId": "203859931",
  "generation": 1, "role": "join", "joinServer": "10.89.0.1",
  "imageId": "<uuid>", "k3sVersion": "v1.34.13+k3s1", "publicIpv4": "..."}],
 "findings": [], "nodeCidrs": ["a.b.c.d/32", ...]}
```

Findings (each refuses `up` when anything is pending; with nothing pending the
plan is empty and passes):

| Code | Condition |
| --- | --- |
| RI001 | config generation is not ledger generation + 1 (skip or decrease) |
| RI002 | more than one pending node on `main` |
| RI003 | `rehearsal` node with `role: join` |
| RI004 | `main` `role: init` while the ledger shows any node installed, or with another node pending |
| RI005 | `main` `role: join` with no other installed node in the ledger |
| RI006 | node not live (id absent from discover) or `importId` placeholder |
| RI007 | `image` resolves to zero or several images |
| RI008 | missing bootstrap input variables (names listed) |
| RI009 | `network-seam-missing` (no `scripts/contabo_node_network.py`) |
| RI010 | `sealingKeyFingerprint` placeholder, or the cert in the input does not match it |
| RI011 | label `allow-destructive-infra-change` absent |
| RI012 | `platform/tenancy/values.yaml` `cluster.nodeCidrs` differs from the sorted live public IPv4 `/32` set of both stacks |
| RI013 | k3s pin differs from the k3d node image tag |
| RI014 | a node of the stack (needed in `peers`) has a placeholder `wireguardPublicKey` or no live public IPv4 |

Required input variables (GitHub environment secrets of `contabo-test` /
`contabo-prod`, set by the owner per S1.4; never echoed): `K3S_CLUSTER_TOKEN`,
`K3S_ETCD_S3_ACCESS_KEY_ID`, `K3S_ETCD_S3_SECRET_ACCESS_KEY`,
`K3S_SEALING_CERT_PEM`, `K3S_SEALING_KEY_PEM`, `ARGOCD_GITHUB_APP_ID`,
`ARGOCD_GITHUB_APP_INSTALLATION_ID`, `ARGOCD_GITHUB_APP_PRIVATE_KEY`, and
`CONTABO_WG_PRIVATE_KEY_<NODE>` for the pending node (S1.3). R2
access reuses `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` and `vars.R2_ACCOUNT_ID`.

## 5. Reinstall apply (`contabo_reinstall.py apply`)

Runs in apply-run after `pulumi up` succeeded. Steps per pending node (at most
one on main):

1. Recompute the plan; refuse unless its canonical JSON SHA-256 equals the
   approved plan from apply-plan (stale ledger, label removed, config drift).
2. Delete leftover objects under `contabo-bootstrap-objects/<stack>/<node>/` (never `.done.json` reports).
3. Build the bootstrap object (JSON: token, etcd-s3 keys, sealing cert/key for
   init only, GitHub App credential for init only, network seam output), PUT it
   to `contabo-bootstrap-objects/<stack>/<node>/<random-128-bit>.json`.
4. Presign GET and DELETE (expiry 3600 s), render user data, run
   `scan_user_data` (refuses any secret value, any URL other than the two
   presigned ones, any expiry > 3600).
5. `PUT https://api.contabo.com/v1/compute/instances/<id>` with
   `{imageId, userData, sshKeys?}`; require HTTP 200 and `data[0].instanceId`
   equal to the id. Any other response: exit non-zero, the ledger is not
   written.
6. Write the ledger entry `{generation, role, instanceId, imageId,
   k3sVersion, appliedAt}`.

The helper prints only node names, ids, generation and the object key, never
the URL, the user data or any input value. The Contabo write client lives only
in this module; a unit test pins its verbs to `GET` and one `PUT` path pattern
`/v1/compute/instances/<digits>`, plus the token `POST`, and forbids any
`cancel`, `delete` on Contabo, `create`, `order` or `POST /v1/compute/instances`.

## 6. User data and first boot

`render_user_data(spec, urls)` returns `#cloud-config` with:
- `write_files`: `/etc/rancher/k3s/config.yaml` (0600, non-secret flags of D9 plus
  `secrets-encryption: true`, `etcd-s3: true`, endpoint
  `<account>.r2.cloudflarestorage.com`, bucket, folder `<stack>`,
  `etcd-snapshot-schedule-cron: "0 */6 * * *"`, `etcd-snapshot-retention: 56`,
  `write-kubeconfig-mode: "0600"`, `cluster-init: true` or
  `server: https://<joinServer>:6443`), `/usr/local/lib/vilna/k3s_first_boot.py`
  (0700), `/etc/vilna/first-boot.json` (0600: generation, role, stack, env,
  k3s pin, helm/kubectl pins, repo URL, bootstrap GET/DELETE URLs, object
  SHA-256, expected sealing fingerprint, wireguard address and interface).
- `runcmd`: `python3 -I /usr/local/lib/vilna/k3s_first_boot.py --config /etc/vilna/first-boot.json`.

First boot (idempotent; each step checks before it changes):

1. If marker for this generation exists: verify only (step 9) and exit 0 with
   `first-boot: no change`.
2. Fetch the bootstrap object (GET URL) unless already consumed; verify SHA-256.
3. Write network seam files, mask the `mask` units, enable `--now` the
   `units`, wait (<= 300 s) for `wg0` to carry
   `wireguardIp`.
4. Write `/etc/rancher/k3s/config.yaml.d/10-secrets.yaml` (0600: token,
   etcd-s3 keys).
5. Install the pinned k3s binary (SHA-256 verified) and the systemd unit if
   the installed version differs; start; wait for the node Ready.
6. Sealing key: if the active key Secret exists, its cert fingerprint must equal
   the expected one, else exit 3 with `sealing key mismatch` and apply nothing
   further. On init with no key, apply it (server-side, stdin) as Secret
   `sealing-key-bootstrap` of type `kubernetes.io/tls` in `kube-system` with
   label `sealedsecrets.bitnami.com/sealed-secrets-key: active` (the
   Sealed Secrets controller default; S4.3 installs the controller there).
7. Init only: apply the GitHub App `repo-creds` Secret in `argocd`; clone `main`
   (`--depth 1`); install pinned helm and kubectl; run
   `platform_tree.py bootstrap --env <env>`.
8. Delete the bootstrap object (DELETE URL; 204 or 404 is success).
9. Verify: Applications `root` and `argocd` Synced and Healthy (bounded wait),
   every node's kubelet version equals the pin, sealing fingerprint matches.
10. Write the marker.

Join nodes skip 6-apply and 7 but still verify 6 and 9.

## 7. Workflow (`contabo-pulumi.yml`)

- verify: also outputs `destructive_ack` from the PR labels.
- preview-run: after `check`, run `contabo_reinstall.py plan` (R2 ledger read,
  image GET) and upload `reinstall-plan.json` with the redacted preview.
- preview-check / report: summary shows a `DESTRUCTIVE: reinstall wipes the
  disk` block listing node, generation, role, or `Reinstall: none`.
- apply-plan: recompute plan with `--operation up`; refuse on findings; record
  its SHA-256 next to the saved plan.
- apply-guard: compare plan SHA-256 of preview-run and apply-plan.
- apply-run: after `up`, `contabo_reinstall.py apply --approved-plan`.

## 8. Rollout (runbook `docs/k3s-node-bootstrap.md`)

Prerequisites: S1.3 seam module merged, S1.4 secrets set, S1.5 bucket, S1.9 key
and fingerprint, nodeCidrs filled, image resolved. Then one PR per step:

1. rehearsal-1 `generation: 1, role: init` -> `/pulumi test preview`, label,
   `/pulumi test up`, approve; verify root Healthy on rehearsal.
2. main-1 `generation: 1, role: init` (wipes benchmark data; accepted).
3. main-2 `generation: 1, role: join`.
4. main-3 `generation: 1, role: join`.
Later reinstalls bump `generation` and use `role: join` on main.

## 9. Revision 1 (readiness gate round 1, 2026-12-21)

These rules replace the matching text above where they differ.

### 9.1 Secrets and the reinstall job (gate finding 1)

- The bootstrap inputs (`K3S_*`, `ARGOCD_GITHUB_APP_*`,
  `CONTABO_WG_PRIVATE_KEY_<NODE>`) are **environment secrets** of
  `contabo-test` and `contabo-prod`.
- A new job `reinstall-run` (needs `verify`, `apply-run`; `environment:
  contabo-<env>`; runs only when the approved plan has a pending node) is the
  only job that reads them. It is a second, destructive-specific approval: the
  reviewer approves the wipe after `pulumi up` finished. Plain `up` keeps one
  approval.
- `reinstall-plan.json` has no field that depends on secret presence.
  RI008 (inputs) and RI009/RI014 parts that need the seam's environment are
  checked only in `reinstall-run`, before any write.
- The workflow contract test asserts each `K3S_*`/`ARGOCD_*`/`CONTABO_WG_*`
  secret appears only on the `reinstall-run` apply step and that job has the
  `environment:`.

### 9.2 Two-phase ledger and verification (gate finding 2)

Ledger entry per node: `{generation, role, instanceId, imageId, k3sVersion,
status, objectKey, updatedAt}`, `status` in `intent | accepted | failed`.

1. `reinstall-run` writes `status: intent` (conditional PUT with the ledger
   ETag, `If-Match`; a mismatch aborts) **before** the Contabo PUT.
2. After HTTP 200 with the matching `instanceId` it writes `accepted`; after a
   definite API rejection (4xx) it writes `failed`; a network error or 5xx
   leaves `intent` (outcome unknown) and exits 1.
3. Verification is automatic: user data carries a third presigned URL, a `PUT`
   for `contabo-bootstrap/<stack>/<node>/<nonce>.done.json` (expiry 3600 s).
   First boot uploads a done report (node, generation, k3s version, sealing
   fingerprint, root/argocd health; no secret) as its last step. A node is
   **verified** when the ledger says `accepted` and the done report for that
   generation and object key exists. The plan reads both.
4. Rules: main `init` is allowed while no node of the stack is verified;
   `join` requires a verified peer (the join server is the lowest-named
   verified peer). A node whose ledger generation equals config generation
   with status `intent` gives RI015 (outcome unknown) in the summary; the only
   way forward is a reviewed bump to generation + 1 after checking the Contabo
   panel (runbook). A plain `up` with nothing pending is never blocked.
5. First boot keeps per-step markers under
   `/var/lib/vilna/first-boot/g<generation>/<step>.done`. Order: fetch object,
   network, secrets file, k3s, sealing key, init-only Argo CD, **delete object**,
   verify, done report, final marker. A rerun skips every marked step, so a
   rerun after the object is gone works. A step that needs the object when the
   object is gone and unmarked exits 4 `bootstrap object unavailable; bump the
   generation` (expired URL or partial first boot). Runbook covers it.

### 9.3 Instance identity (gate finding 3)

RI006 becomes: the pending node's `instanceId` must equal (a) its numeric
`importId`, (b) the id that the redacted preview shows Pulumi state tracking
for that node name (`_state_tracked_by_name`), (c) the previous ledger
`instanceId` when one exists, and (d) no other node of either stack file may
use the same id. Negative tests: main-2 `importId` set to rehearsal-1's id;
an untracked live id.

### 9.4 Join version (gate finding 4)

- Before installing k3s on `join`, first boot reads
  `https://<joinServer>:6443/version` (TLS verified against the CA from
  `https://<joinServer>:6443/cacerts`, whose SHA-256 must equal the hash in the
  `K10` cluster token). On HTTP 200 it refuses unless `gitVersion` equals the
  pin. On 401/403 (anonymous access disabled) it continues and relies on the
  post-join check.
- After k3s starts, verify requires every node's kubelet version to equal each
  other and the pin; on a mismatch it stops `k3s` and exits 5 before any later
  step.
- Runbook: the pin file is the only version source; a system-upgrade-controller
  Plan reads it, so every upgrade is a pin bump and a later join uses it.

### 9.5 nodeCidrs (gate finding 5)

Story C owns `platform/tenancy/values.yaml`: `cluster.nodeCidrs` gets the four
public IPv4 `/32` addresses from the preview's discover artifact (read-only
`/pulumi test preview` and `/pulumi prod preview` on the PR). RI012 compares
the committed list with discover output.

### 9.6 Non-blocking items taken

- Bootstrap objects live in the R2 state bucket under `contabo-bootstrap-objects/` (Revision 3).
  Readers: holders of the R2 state key (CI jobs and the owner). The sealing
  private key stays there for at most the first-boot time, and
  `reinstall-run` deletes leftovers of earlier generations.
- RI008 lists `CONTABO_WG_PRIVATE_KEY_<NODE>` itself; the S1.3 seam needs no
  `required_env()`.
- The first-boot script and its config are embedded with cloud-init
  `encoding: gz+b64`; `scan_user_data` decodes them before scanning and the
  renderer refuses user data above 32 KiB.
- The sealing check covers every Secret labelled
  `sealedsecrets.bitnami.com/sealed-secrets-key=active` in `kube-system`.

## 10. Revision 2 (readiness gate round 2, 2026-12-21)

These rules replace the matching text of sections 4, 6 and 9.

1. **Single init (gate finding 1).** On `main`, `role: init` is allowed only
   when (a) no node of the stack is verified and (b) no *other* node has a
   ledger entry with `role: init` and status `intent` or `accepted`. The same
   node may re-init only at generation + 1. RI004 covers both. Test: main-1
   init `accepted` and unverified, then main-2 `init` is refused.
2. **Durable verification (gate finding 2).**
   - The done-report URL is a presigned `PUT` for exactly
     `contabo-bootstrap/<stack>/<node>/<nonce>.done.json` with expiry
     604800 s (7 days, the SigV4 maximum). It is not secret and AC3 limits
     only the bootstrap-object URLs. `scan_user_data` allows that one URL with
     method `PUT`, that key suffix and expiry <= 604800, and still refuses
     > 3600 on the `GET` and `DELETE` URLs of the bootstrap object.
   - A node counts as verified only when the ledger is `accepted` for its
     generation and the done report for that generation and nonce says
     `"result": "ok"`, the sealing fingerprint equals the config, all kubelet
     versions equal its `k3sVersion`, and (on the init node) Applications
     `root` and `argocd` are `Synced`/`Healthy`. A report with any other value
     does not verify. First boot uploads the report also on a verify failure
     (`"result": "failed"`, with the failing check name) so the summary can
     show it.
   - Recovery when a node never verifies: a reviewed bump to generation + 1
     (runbook). No operator override, so a node is never marked healthy by hand.
3. **Join version without anonymous access (gate finding 3).**
   - The pre-join `/version` probe is dropped. The plan refuses `join` (RI016)
     unless the pin equals the `k3sVersion` of the newest verified done report
     of every verified peer.
   - `K3S_CLUSTER_TOKEN` is a plain shared secret used by init and join (k3s
     accepts it as `token`). The join traffic runs only on `wg0` between
     WireGuard-authenticated peers, so the missing CA pin of the short token
     form is accepted and recorded; the runbook gives the optional rotation to
     the `K10<ca-hash>::server:<secret>` form after the init node is verified.
   - If the post-join check still finds a version mismatch, first boot stops
     `k3s`, uploads a failed done report and exits 5. The runbook recovery
     runs `kubectl delete node <name>` on a healthy server (k3s removes the
     node's etcd member), then a generation bump with the corrected pin.
4. `reinstall-run` re-checks the `allow-destructive-infra-change` label before
   any write (C3 covers apply-plan, apply-run and reinstall-run).
5. RI015 covers ledger status `intent` and `failed` at the configured
   generation: only a bump to generation + 1 moves on.

### 10.3 Revision 3 (2026-12-21, agreed with S1.5)

The per-node bootstrap object (it holds secrets) moves to the separate prefix
`contabo-bootstrap-objects/<stack>/<node>/<nonce>.json`, so S1.5 can put a
1-day R2 lifecycle expiry on that prefix alone. Done reports stay at
`contabo-bootstrap/<stack>/<node>/<nonce>.done.json`; leftover cleanup and the
expiry never touch them (RI016 reads them later). `scan_user_data` requires the
GET and DELETE path to be exactly
`/<bucket>/contabo-bootstrap-objects/<stack>/<node>/<nonce>.json` and the PUT
path exactly `/<bucket>/contabo-bootstrap/<stack>/<node>/<nonce>.done.json`,
all with the same nonce. The ledger `objectKey` carries the new prefix.
Runbook: S1.5 adds the expiry rule on `contabo-bootstrap-objects/`.

## 11. Recorded seams and risks (gate round 3)

- **Upgrade seam (system-upgrade-controller story).** RI016 reads the version
  of the newest verified done reports. After a pin bump and a controller
  upgrade those reports still show the old version, so RI016 refuses joins
  until the controller story writes an upgrade record that RI016 reads (or
  relaxes RI016 to "pin >= newest report version and the cluster upgraded").
  Named in the runbook and in `docs/platform-tree.md`.
- **Done-report URL on the node.** The 7-day PUT URL stays in
  `/etc/vilna/first-boot.json` (0600, root). Root on the node can overwrite its
  own report until expiry and make the node look verified. Accepted: root on a
  node already controls the cluster member.
- **PR code with credentials.** As for the existing Contabo jobs, the code of
  the approved PR head runs in `reinstall-run` with the bootstrap secrets; the
  environment approval is the control.
- **Accepted deviation from NFR-389-4 (final gate, 2026-12-21).** First boot
  SHA-256-checks every download it makes itself (k3s, helm, kubectl, the
  bootstrap object) and checks out the repository at a pinned commit. Two
  inputs are not hash-pinned: the cloud-init apt packages (`ca-certificates`,
  `git`, `nftables`, `wireguard-tools`), which rely on Ubuntu archive
  signatures, and the k3s packaged system images, which k3s pulls by tag for
  the pinned release. Pinning them is a follow-up; the runbook records the
  same deviation.

## 12. Cross-story code contracts (Story A provides, Story B consumes)

`scripts/contabo_cloud_init.py` (Story A):

```python
@dataclass(frozen=True)
class ToolPin:          # one downloadable, sha256-verified file
    version: str
    url: str
    sha256: str

@dataclass(frozen=True)
class NodeSpec:
    stack: str                 # "main" | "rehearsal"
    env: str                   # "prod" | "test" (platform_tree --env)
    node: str
    generation: int
    role: str                  # "init" | "join"
    wireguard_ip: str
    join_server: str | None    # peer wireguard ip, join only
    k3s: ToolPin               # binary
    helm: ToolPin              # tarball
    kubectl: ToolPin           # binary
    etcd_s3_endpoint: str      # "<account>.r2.cloudflarestorage.com"
    etcd_s3_bucket: str
    sealing_fingerprint: str   # 64 lowercase hex
    repo_url: str              # https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git
    repo_revision: str         # 40 lowercase hex commit of main; first boot fetches exactly this commit

@dataclass(frozen=True)
class BootstrapUrls:
    get_url: str       # presigned GET, expiry <= 3600
    delete_url: str    # presigned DELETE, expiry <= 3600
    done_url: str      # presigned PUT of <nonce>.done.json, expiry <= 604800
    object_sha256: str
    nonce: str

def load_pins(root: Path) -> tuple[ToolPin, ToolPin, ToolPin]: ...   # k3s, helm, kubectl
def check_k3s_pin(root: Path) -> list[str]: ...                       # RI013 messages
def render_user_data(spec: NodeSpec, urls: BootstrapUrls) -> str: ... # raises ValueError > 32 KiB
def scan_user_data(user_data: str, secret_values: Iterable[str]) -> list[str]: ...  # [] = clean
```

Bootstrap object JSON (Story B writes, first boot reads):

```json
{"schema": 1, "stack": "main", "node": "main-2", "generation": 1, "role": "join",
 "k3s": {"token": "...", "etcdS3AccessKeyId": "...", "etcdS3SecretAccessKey": "..."},
 "sealing": {"cert": "PEM", "key": "PEM"},             // init only, else null
 "argocdGithubApp": {"appId": "...", "installationId": "...", "privateKey": "PEM"},  // init only, else null
 "network": {"files": [{"path": "...", "mode": "0600", "content": "..."}],
             "units": ["vilna-host-firewall", "wg-quick@wg0"], "mask": ["nftables"], "interface": "wg0"}}
```

Done report JSON (first boot writes, Story B reads):

```json
{"schema": 1, "stack": "main", "node": "main-2", "generation": 1, "nonce": "<hex>",
 "result": "ok", "failedCheck": null, "k3sVersion": "v1.34.13+k3s1",
 "kubeletVersions": {"main-1": "v1.34.13+k3s1", "main-2": "v1.34.13+k3s1"},
 "sealingFingerprint": "<hex>",
 "applications": {"root": {"sync": "Synced", "health": "Healthy"},
                  "argocd": {"sync": "Synced", "health": "Healthy"}}}
```

`applications` is required on the init node and may be present on join nodes.
