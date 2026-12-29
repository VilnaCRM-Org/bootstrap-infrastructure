# Cloudflare Tunnel and Access (admin path and ingress)

Issue #751 (S38.3). Design: `specs/issue-751-cloudflare-tunnel/architecture.md`.
Owner: Kravalg. Traces FR-20, FR-107, NFR-13.

No node opens an inbound public port for SSH, the kube API or an application.
Two kinds of outbound cloudflared connectors replace them:

| Connector | Where it runs | Tunnel | Routes |
| --- | --- | --- | --- |
| Host connector | systemd unit `vilna-host-tunnel` on every node, installed by first boot | `<stack>-host-<node>` (one per node) | `kube-<node>.<zone>` to `tcp://127.0.0.1:6443` |
| Ingress connector | Argo CD add-on `cloudflared` (namespace `cloudflared`), 2 replicas on different nodes in prod, 1 in test | `<stack>-ingress` | catch-all 404 until S3.1 adds the edge hostnames |

The host connector does not depend on Kubernetes, so a broken cluster or a
broken ingress does not remove admin access (strategy R32). The Contabo VNC
console is the break-glass path when Cloudflare or Access is down.

Zones: `vilnacrmtest.com` (stack `rehearsal`, environment `contabo-test`) and
`vilnacrm.com` (stack `main`, environment `contabo-prod`). Example admin
hostname: `kube-rehearsal-1.vilnacrmtest.com`.

## What Pulumi manages

`pulumi/clusters/_zero_trust.py`, driven by the committed stack object
`contabo-clusters:zeroTrust`:

| `zeroTrust` state | Declared |
| --- | --- |
| `enabled: false` (committed default) | nothing |
| `enabled: true`, `zoneId`, `accessIdentityProviderId` or `accessGithubTeam` still `REPLACE_WITH_` | the tunnels and their remote configs only (no hostname resolves) |
| `enabled: true`, everything set | tunnels, configs, the `<stack>-admins` Access policy, one Access application per admin hostname, and one proxied CNAME per hostname |

- The pre-apply guard (`scripts/contabo_preapply_guard.py`) allows these
  five Cloudflare types (tunnel, tunnel config, Access policy, Access
  application, `DnsRecord`) only as create, update or import with `protect`
  and `retainOnDelete`, refuses any delete or replace, and requires each
  `DnsRecord` to be a proxied CNAME ending in `.cfargotunnel.com`. Its
  `zero-trust` check (below) also pins the contents of every such step and
  refuses any input key the program does not set. With `publicHosts` (below)
  the same check expects the public records and ingress rules the committed
  config declares and nothing else, and so it does for the status page, the
  uptime page and the cluster view.
- The policy allows only members of the GitHub team `accessGithubTeam` in the
  organization `VilnaCRM-Org`, signed in through the GitHub login method
  `accessIdentityProviderId`. No e-mail address is in git (the repository is
  public).
- Each application has only that policy, no bypass and no service-token rule,
  so everyone else is denied.
- Each DNS record depends on its application, and the application on the
  policy, so a hostname never resolves before Access protects it. Access
  objects and records are protected and are never replaced delete-first.
- Pulumi never sets a tunnel secret; Cloudflare generates it. No tunnel token
  is a Pulumi output.

## Tokens

| Token | Holder | Scope | Used by |
| --- | --- | --- | --- |
| `contabo-clusters-r2-read` (`CLOUDFLARE_R2_READ_TOKEN`, org) | unchanged | R2 read | preview and plan; it has no Tunnel, Access or DNS permission, because preview runs PR-head code and Tunnel Write can read connector tokens |
| `contabo-clusters-test-admin` / `-prod-admin` (`CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`, env `contabo-test` / `contabo-prod`) | `pulumi/state-backend` | R2 write, Tunnel Write, Access Apps and Policies Write (account); DNS Write, Zone Settings Write, Zone WAF Write (#691) and Cache Settings Write (#694) on that environment's zone only | `apply-run` `up --plan` and `reinstall-run` |
| `contabo-clusters-test-edge-read` / `-prod-edge-read` (`CLOUDFLARE_EDGE_READ_TOKEN`, env `contabo-test-drift` / `contabo-prod-drift`) | `pulumi/state-backend` | read only: Cloudflare Tunnel Read and Access: Apps and Policies Read (account); Zone Read, DNS Read, Zone Settings Read, Zone WAF Read and Cache Settings Read (#694) on that environment's zone only. No write group, no R2 group, never Tunnel Write (it can read connector tokens) | only the edge pass of the nightly `drift` job of `contabo-drift.yml`, on the default branch |

The two `-drift` environments have no required reviewer, so the nightly runs
unattended, and their only deployment branch policy is the default branch
(`main`), with administrator bypass off. GitHub enforces that policy before a
job starts, so a pull request branch, or a dispatch of `contabo-drift.yml` from
any other ref, cannot read the edge token; that is the control. The drift job
also checks both settings through the API before it reads the token, but that
step runs from the workflow file of the run's own ref, so it only detects a
misconfigured environment on a default-branch run. The
`contabo-test`/`contabo-prod` environments are not used for it: their
required reviewer would hold every nightly run. Tunnel Read and Access Read
exist only at account scope, so the test edge token can also read (never
change) prod tunnels and Access objects; it cannot fetch a connector token.
Zone Read is held at the owner's request; no refreshed type is known to need
it, so it may be dropped if the first live nightly passes without it.

### Test token reach and its mitigations

What can and cannot be narrowed (Cloudflare API token model; confirm at the
first `make state-backend-preview`):

| Grant | Narrowed? | Why |
| --- | --- | --- |
| DNS, Zone Settings, Zone WAF, Cache Settings Write | yes, to that environment's zone | zone-scoped policy |
| Workers R2 Storage Write | no | bucket-scoped tokens cover only object read/write; the clusters stack creates buckets and lifecycle rules, which needs the account-level group |
| Cloudflare Tunnel Write, Access: Apps and Policies Write | no | these groups exist only at account scope; Cloudflare has no per-tunnel or per-application token scope |

So a run in `contabo-test` holds a token that could, by direct API calls,
change prod tunnels, Access objects or R2 buckets. The controls that remain:

- Every `/pulumi test up` replays a reviewed saved plan, and the pre-apply
  guard (`scripts/contabo_preapply_guard.py`, check `zero-trust`) compares each
  Zero Trust step with an expected set it builds from the committed
  `Pulumi.<stack>.yaml` alone (account id, `zeroTrust`, the stack's nodes; not
  from the program it checks):
  - a step must be one of the expected (type, name) pairs: tunnels
    `<stack>-ingress` and `<stack>-host-<node>`, their configs, policy
    `<stack>-admins`, and per declared node one application and one DNS record
    on `kube-<node>.<zone>`. `zeroTrust.enabled: false` expects nothing, and a
    placeholder `zoneId`, identity provider or team expects tunnels and
    configs only; a placeholder `cloudflareAccountId` or `zoneName` expects
    nothing;
  - it must be a top-level resource of project `contabo-clusters` in this
    stack's URN segment (`main`/`prod`, `rehearsal`/`test`), appear once, and
    not be a read or external resource;
  - every create, update or import carries exactly the expected inputs, no
    more and no fewer: an `allow` policy with only the `VilnaCRM-Org` /
    team / identity-provider include, an application with the pinned settings
    and one `{id, precedence: 1}` policy entry (no inline rules), the reviewed
    ingress rules, a proxied CNAME on the committed zone, the committed
    account id. Any other key (destination, session or approval setting,
    comment, `tunnelSecret`, or an origin request other than the login check
    of the status page and of the cluster view) fails closed; snake/camel
    twins are refused;
  - the config `tunnelId`, the DNS content and the application's policy id
    must be the real id of the paired expected resource (only the record of the
    [uptime page](#uptime-page) has a committed id instead), or the unknown
    placeholder only on a create while that resource is created in the same
    preview and the step's `propertyDependencies` entry for that input (else
    its `dependencies`) lists the target. That shows only that the value
    depends on the target, not that the applied value is the target's id: a
    crafted computed value such as `tunnel.id.apply(lambda _: "<other id>")`
    is caught by the apply approver's review of the program diff on
    first-enable and add-node applies, and by the next
    preview, which compares the `same` step with its literal ids. A unit test
    lints, by `ast`, the three reference fields of
    `pulumi/clusters/_zero_trust.py` (config `tunnel_id`, application
    `policies[0].id`, DNS `content`) against accidental or careless changes: it
    flags rebinding of `tunnel`, `policy` or `hosts`, extra `return`s in the
    pinned functions, `.apply`, lambdas, some dynamic access, a
    `pulumi.Output.<x>` call spelled through the module other than the one
    `Output.format` the program uses, and Zero Trust or DNS constructors in
    other `pulumi/clusters` modules. It
    is a best-effort lint, not a security boundary: deliberate Python
    indirection defeats it. The apply-time boundaries are the runtime
    exact-match guard, `same`-step detection on the next preview and the
    `contabo-<env>` environment approval of the apply (below);
  - findings never print an input's actual value (the check runs on the raw
    preview): they give the property path, the expected value from the
    committed config and the actual value's type, and for references only
    "is not the id of <target>";
  - CI checks the redacted preview, so redaction keeps a secret- or
    token-named key with the value `[redacted]` rather than dropping it. The one
    value it shows is `accessTokenLifetime` with a plain duration such as `15m`,
    because the guard compares it.
  `same` steps are compared like the rest (inputs from the new state, else
  the old state; none is refused) with literal ids, so a value that differs
  from the committed config in the Pulumi state shows in the next preview.
  The PR preview and the post-apply idempotence preview do not refresh, so
  they compare the program with the state only and never see an out-of-band
  change of a live Cloudflare object. The live verification is the edge pass
  of the nightly drift check (`contabo-drift.yml`, see
  `docs/contabo-provider.md`, "Drift and idempotence"): it refreshes every
  tunnel, tunnel config, Access policy and application, DNS record, WAF
  ruleset and zone setting with the read-only edge token and opens the drift
  issue on any difference (a `test` drift issue also blocks `/pulumi prod
  up`). R2 steps are limited to the stack's own
  bucket (`R2_STACK_BUCKETS`), and every destructive Cloudflare step is
  refused.
- What the guard trusts. `/pulumi test|prod up` dispatches
  `contabo-pulumi.yml` at the PR head ref, so plan and apply run the
  unmerged PR-head program and the PR-head `Pulumi.<stack>.yaml`. The guard's
  "committed config" is therefore the PR head's stack file: a PR can change
  `zoneName`, `accessGithubTeam`, the nodes or the account id, and the guard
  follows it. CODEOWNERS and branch protection are a merge gate only. The
  apply-time boundaries are the runtime exact-match guard and the
  `contabo-<env>` environment approval of the apply (required reviewer), which
  is meaningful only if the approver reviews the PR diff including the
  `Pulumi.<stack>.yaml` diff before approving. The guard itself
  (`scripts/`) and the workflows (`.github/workflows/`) also run from the PR
  head, so the approver must review changes there too; against a
  write-access author the environment approval is the only boundary.
- The token lives only in the `contabo-test` environment secret, read only by
  jobs that need the environment's approval.
- Owner decision, 2026-12-21 (applied live by the owner, not by this PR):
  Kravalg is the sole required reviewer on both `contabo-test` and
  `contabo-prod`; dmytrocraft was removed from `contabo-prod`. Both admin
  tokens reach the whole Cloudflare account, so both environments hold the
  same bar. "Prevent self-review" stays off by owner choice, because one
  person runs every apply; administrator bypass stays on; no
  deployment-branch policy is set. A `main`-only deployment-branch rule would
  block every apply, because applies run from the PR head branch. To review:
  Settings, Environments, `<env>`, "Required reviewers".
- A separate Cloudflare account for test removes the cross-environment reach;
  it is listed under follow-ups.

Tunnel tokens are never stored in GitHub or git. `reinstall-run` fetches the
node's host tunnel token (and, for the init node, the ingress token) from the
Cloudflare API during its environment check (finding `RI020` on failure;
`RI008` when `CLOUDFLARE_API_TOKEN` is missing), before any ledger write or
wipe, masks them, and puts them only into the per-node bootstrap object (deleted by
first boot, expires within 24 hours). The init node stores the ingress token
in the Secret `cloudflared/tunnel-token` (etcd secrets encryption is on).

Namespace: the add-on's Argo CD Application exists in every environment, and
every template is gated by `enabled`. Test and prod are enabled and render the
Deployment and NetworkPolicy, plus a PodDisruptionBudget in prod; local stays
disabled and renders nothing. The
`cloudflared` namespace is created by first boot on the init node together
with the Secret (step `tunnel_secret`), before the add-on is enabled, so the
shared add-on ApplicationSet needs no `CreateNamespace` option. If the add-on
were enabled on a cluster without that namespace, the sync fails visibly in
Argo CD rather than creating an empty namespace without the Secret.

Origin: besides DNS and the Cloudflare endpoints, the connector's NetworkPolicy
allows TCP 8000 on pods labelled `app.kubernetes.io/name: traefik` in namespace
`edge`, and TCP 8080 on the pods of the [cluster view](#cluster-view). Test also
allows TCP 8080 on the status page and the uptime page. The tunnel target of the
public hosts is the
Service `traefik.edge.svc.cluster.local:80`; the policy names the pod port,
because k3s checks a NetworkPolicy after the Service address is translated. The
rule matches nothing until the edge add-on (S3.1) runs, and changing the policy
does not restart the connector pods.

Rotation: rotate the tunnel's secret in the Cloudflare dashboard (Zero Trust,
Networks, Tunnels, the tunnel, Refresh token), then reinstall the node (host
tunnel) or the init node (ingress tunnel).

**The refresh alone does not stop a connector that already runs.** The old token
only opens no new connection
([Cloudflare: tunnel tokens](https://developers.cloudflare.com/tunnel/advanced/tunnel-tokens/)).
After a leak, disconnect all connectors of the tunnel right after the refresh: in
the dashboard, or with the connection cleanup of the Cloudflare API without a
connector id. Then reinstall, and check in the dashboard that the tunnel lists only
the connectors of our nodes.

## Admin use

Prerequisites: membership in the admin GitHub team, and `cloudflared` on the
workstation (pinned in `platform/versions.yaml`, `tools.cloudflared`).

```bash
cloudflared access tcp --hostname kube-rehearsal-1.vilnacrmtest.com --url 127.0.0.1:16443
```

The first connection opens the browser for the GitHub login. Then point a
kubeconfig at `https://127.0.0.1:16443` (the k3s serving certificate covers
`127.0.0.1`). Use another node's hostname if one node is down.

### Personal kube credentials

For emergencies. The daily view of a cluster needs none: [Looking into the clusters](kube-access.md).

Access opens the network path. The API server then asks for a client certificate. Each
admin has a personal one: `CN` is the GitHub login, so the audit log names the person, and
`O` is the group `vilna:infra-admins`. It runs for 30 days, because Kubernetes cannot
revoke a certificate. To shut a person out, remove them from the GitHub team
`infra-admins` and revoke their Access session. That closes the Access path for new
connections. The certificate stays valid until it ends for anybody who reaches port 6443
in another way, and the binding is for the whole group. The full cut-off for the
whole group has two steps in this order: remove the file `vilna-infra-admins.yaml` from
`/var/lib/rancher/k3s/server/manifests/` on the node that has it, because k3s applies it
again at every start, then delete the ClusterRoleBinding `vilna-infra-admins`. A rebuild
of the cluster with a new CA also ends every certificate. `scripts/contabo_kube_access.py` makes the files on the workstation of the admin.
The key never leaves it.

**Every admin, for each environment:**

1. `uv run python scripts/contabo_kube_access.py request --environment test --login <login>`
   writes the key and the request to `~/.config/vilna-kube`.
2. `uv run python scripts/contabo_kube_access.py manifest --environment test --login <login>`
   prints a Kubernetes signing request. It holds no secret. Send it to an admin who
   already has access.
3. That admin checks the login and the group (`openssl req -noout -subject` on the
   decoded `spec.request`), applies it with
   `kubectl --kubeconfig ~/.config/vilna-kube/test-<approver>.yaml apply -f <file>` and approves it:
   `kubectl --kubeconfig ~/.config/vilna-kube/test-<approver>.yaml certificate approve admin-<login>`
   (the login in lower case; `<approver>` is the login of the approving admin). The certificate is in
   `status.certificate` (base64). Delete the signing request afterwards.
4. Save the certificate as `~/.config/vilna-kube/test-<login>.crt` and the cluster CA as
   `~/.config/vilna-kube/test-ca.crt`. The other admin sends their own `test-ca.crt`, or
   reads it with
   `kubectl --kubeconfig ~/.config/vilna-kube/test-<approver>.yaml -n default get configmap kube-root-ca.crt -o jsonpath='{.data.ca\.crt}'`.
   Never send a kubeconfig or a `.key` file.
5. `uv run python scripts/contabo_kube_access.py kubeconfig --environment test --login <login> --ca ~/.config/vilna-kube/test-ca.crt`
   refuses a certificate of another key, person or group and writes the kubeconfig.
6. Start `cloudflared access tcp` (above), then
   `kubectl --kubeconfig ~/.config/vilna-kube/test-<login>.yaml auth whoami`.

Before the 30 days end, `contabo_kube_access.py renew` makes a new key and lets the cluster sign it.

**The first admin of a cluster** has nobody to approve the request. The owner signs it once
through the rescue system with a reviewed script:
[Emergency access](kube-access.md#emergency-access). This is also the break-glass drill below,
so record it there. Not tried yet: do `rehearsal-1` first.

A reinstall that builds a new cluster has a new CA and no binding: then repeat this. A
login with OpenID Connect instead of certificates needs new API server flags, thus a
rebuild of every node; it can come with the next rebuild.

## Owner steps

1. Done 2026-12-21: Zero Trust organization on the Free plan, team domain
   `billowing-feather-7733.cloudflareaccess.com` (account
   `fb15399f7f93bedd6ccff4e5b0f27f43`).
2. Done 2026-12-21: GitHub login method (an OAuth app of `VilnaCRM-Org`,
   connection test passed) and the admin team `infra-admins`. Both stack files
   carry `accessGithubTeam: infra-admins` (the slug, not the display name) and
   `accessIdentityProviderId: 89d9db50-1112-484b-8986-dc05106a906f`. None of
   these values is secret.
3. Done 2026-12-21 (#823, `make state-backend-up`: 4 created, 5 updated in
   place). Once #763 has made the zones active, commit the zone ids in one reviewed
   PR, in both places a unit test requires to match: `zoneIds.test` /
   `zoneIds.prod` in `pulumi/state-backend/Pulumi.state.yaml` and
   `zeroTrust.zoneId` in `pulumi/clusters/Pulumi.rehearsal.yaml` /
   `Pulumi.main.yaml` (keep `enabled: false`). Then run
   `make state-backend-preview`: the first run shows only creates (two tokens
   and two environment secrets) and no change to an existing token. Then run
   `make state-backend-up`. If the tokens were already created while the ids
   were placeholders (no zone grants), this preview instead updates the two
   admin tokens in place to add the zone grants.
4. Done 2026-12-21: the owner set Kravalg as the sole required reviewer on both environments (see "Test token reach and its mitigations").
5. Rehearsal done 2026-12-22 (#824). Prod: in a reviewed PR set `zeroTrust.enabled: true` in `Pulumi.main.yaml`, then `/pulumi prod preview` and the approved `up`.
   While `enabled` is true, every reinstall is refused until `up` has created
   the tunnels.
6. Reinstall the node (docs/k3s-node-bootstrap.md) to install the host
   connector. The rehearsal Contabo firewall is attached (#792), so first
   prove the connector under it: on rehearsal-1, `cloudflared tunnel info`
   (or the dashboard) must show connected edge connections; record the
   protocol (QUIC on UDP 7844, or http2 on TCP 7844/443). If QUIC fails, note
   it in the issue and keep the add-on disabled until it is understood.
   For the ingress connector, set `enabled: true` in
   `platform/addons/cloudflared/values-<env>.yaml` after the init node has the
   Secret, test before prod. Test was enabled first and its connector was
   Healthy in Cloudflare on 2026-12-22; prod is enabled after that proof (#751).
7. Run the three checks below and record the results in the issue.

## Checks

### Access deny test

1. From a browser not signed in, open `https://kube-<node>.<zone>`: the Access
   login page appears; no response comes from the node.
2. Sign in with a GitHub account outside the admin team: Access shows
   "That account does not have access".
3. Run `cloudflared access tcp` with that account: the connection is refused.
4. With a team member, the same command connects.

### Failover test (ingress, prod)

1. `kubectl -n cloudflared get pods -o wide`: two pods on two nodes.
2. Run a probe loop against a public hostname of the ingress tunnel (after
   S3.1), for example
   `while true; do curl -s -o /dev/null -w '%{http_code}\n' https://<host>/; sleep 0.2; done`.
3. `kubectl -n cloudflared delete pod <one pod>`, or cordon and drain its node.
4. Pass: no probe returns 5xx or a connection error. Cloudflare routes to the
   other connector; the PodDisruptionBudget keeps one replica during a drain.

### Break-glass drill (Access or Cloudflare unavailable)

Use this when the admin hostnames do not answer, the Access login fails, or
Cloudflare reports an incident.

Nodes have no console password by design: the reinstall sends no
`rootPassword` and cloud-init creates no login. The VNC console therefore
reaches a shell only through the Contabo rescue system, which boots a
temporary Linux on the server with a root password the owner sets in the
panel at that moment. Nothing about it is stored in this repository.

1. Sign in to the Contabo customer panel (owner account, with its second
   factor).
2. Open the server (`main-N` or `rehearsal-1`) and start its rescue system
   (Contabo panel, the server, Rescue System), setting a one-time root
   password there. This reboots the node: on `main`, do it on one node at a
   time so etcd keeps quorum.
3. Open the VNC console of the server and log in to the rescue system as root
   with that password.
4. Mount the node's root filesystem (for example `mount /dev/sda1 /mnt`; check
   with `lsblk`) and inspect:
   `journalctl -D /mnt/var/log/journal -u vilna-host-tunnel --since -2h`,
   `-u k3s`, and `cat /mnt/etc/systemd/system/vilna-host-tunnel.service`.
5. Repair on the mounted disk if needed (for example a corrected unit file),
   unmount, and leave the rescue system from the panel so the node boots
   normally. If the node cannot be repaired, reinstall it
   (docs/k3s-node-bootstrap.md).
6. Record the drill: date, node, who, time to the rescue shell prompt,
   outcome.

The drill passes when the VNC console reaches a root shell on the server and
the node's disk is readable without any Cloudflare service. A console login
on the running node itself (a reviewed `rootPassword` or user path) is a
follow-up decision for the owner.

## Withdrawal (reverting `zeroTrust`)

Owner: Kravalg (the sole approver of `contabo-test` and `contabo-prod`, and
the holder of the Cloudflare account and the Contabo panel). Nobody else runs
these steps; the agent or maintainer who opened the revert PR prepares it and
hands over. Record each step with date and outcome in the issue.

A revert is never just `zeroTrust.enabled: false`. Every Zero Trust object and
DNS record is `protect`ed and `retainOnDelete`, and the pre-apply guard
refuses every Cloudflare delete, so with the objects still in the Pulumi state
a preview of the revert fails on the protected deletes, and with them removed
from the state the live objects stay as they are. Both sides below are
explicit, ordered owner steps. Work on `test` (`rehearsal`) first, then
`prod` (`main`).

### Pause instead of withdraw

If the goal is only to stop the admin path for a while, disable the host
connectors and keep everything else: through the rescue system (step 2,
second option) delete only the link
`/mnt/etc/systemd/system/multi-user.target.wants/vilna-host-tunnel.service`
and boot normally; the unit stays installed but does not start. The
hostnames keep their Access applications, so nothing becomes reachable; they
answer with a Cloudflare tunnel error. Connector state is not drift (the
nightly ignores a tunnel's connection outputs). The same rule means the
nightly does not notice a rogue connector run elsewhere with a leaked tunnel
token; that residual risk is watched only in the dashboard (the tunnel's
connector origins) and closed by rotating the tunnel secret **and** disconnecting
all connectors (Rotation, above). Re-create the link
(pointing to `/etc/systemd/system/vilna-host-tunnel.service`) the same way
to resume.

### Withdraw

1. **Freeze.** Make sure no `/pulumi <env> up` or reinstall is queued or
   waiting for approval, and run `contabo-state-backup.yml` by hand so a fresh
   encrypted export of the stack exists.
2. **Connectors.** First the ingress connector, while the admin path still
   works: set `enabled: false` in
   `platform/addons/cloudflared/values-<env>.yaml` (reviewed PR). The disabled
   chart renders no objects, and Argo CD's automated prune refuses to empty an
   Application's whole live set (`allowEmpty` is not set), so the pods stay.
   Argo CD runs in core mode, with no UI or API server, so start the manual
   sync with prune through the Application itself. `<context>` is the kubectl
   context of the cluster being withdrawn; name it in every command:

   ```bash
   kubectl --context <context> -n argocd patch application cloudflared --type merge \
     -p '{"operation":{"initiatedBy":{"username":"owner"},"sync":{"prune":true,"syncOptions":["ServerSideApply=true"]}}}'
   kubectl --context <context> -n argocd get application cloudflared \
     -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
   ```

   Wait for `Succeeded` at the merge commit of the disable PR or a later one.
   Confirm that `kubectl --context <context> -n cloudflared get pods` shows
   none and that the `<stack>-ingress`
   connector shows no connections in Cloudflare. Then delete the Secret
   `cloudflared/tunnel-token`. Then the host connectors: each node runs the
   systemd unit `vilna-host-tunnel.service`, installed by first boot
   (`scripts/k3s_first_boot.py`, step `host_tunnel`), with the binary
   `/usr/local/bin/cloudflared`, the unit file
   `/etc/systemd/system/vilna-host-tunnel.service` and the token file
   `/etc/vilna/cloudflared/host.token`. Remove them on every node, one node at
   a time on `main` so etcd keeps quorum, either:
   - through the rescue system of the break-glass drill (below): mount the
     root filesystem and delete
     `/mnt/etc/systemd/system/multi-user.target.wants/vilna-host-tunnel.service`,
     `/mnt/etc/systemd/system/vilna-host-tunnel.service` and
     `/mnt/etc/vilna/cloudflared/host.token`, then boot normally; or
   - by a reinstall (`docs/k3s-node-bootstrap.md`) once steps 3 and 5 are
     done: with `enabled: false` the reinstall fetches no tunnel token and
     first boot skips `host_tunnel`, so the new system has no connector. On
     this route, do step 4's tunnel deletions only after the reinstalls.

   The admin path through Access ends here; from now on a node is reached
   only through the Contabo console. In the dashboard (Zero Trust, Networks,
   Tunnels) every `<stack>-host-<node>` and `<stack>-ingress` tunnel must
   show no active connector before its deletion in step 4.
3. **Pulumi state.** On the owner's workstation, in a shell prepared like the
   manual session of `docs/state-backend.md` section 5 but for the stack
   `test` or `prod` on the R2 backend (R2 S3 keys and the CI passphrase as
   environment variables, never typed on a command line), for each Zero
   Trust and DNS URN of the stack (`pulumi stack --show-urns`), DNS records
   first (the public `zt-dns-public-*` records and `zt-dns-uptime-page` included), then applications, the policy, the tunnel configs and the tunnels:
   `pulumi state unprotect <urn>`, then `pulumi state delete <urn>`. These
   change only the state; no Cloudflare API call is made and the live
   objects stay.
4. **Live Cloudflare objects.** In the Cloudflare dashboard, in this order,
   delete each object that step 3 removed from the state: the proxied CNAME
   records `kube-<node>.<zone>` and, if public hosts were enabled
   ([Public hosts](#public-hosts-s310)), the public records
   `zt-dns-public-<key>` (apex, `www.`, `app.`; DNS), in the stack `main` also `zt-dns-uptime-page`
   (`uptime.vilnacrm.com`), then the Access applications for those
   hostnames, then the reusable Access policy `<stack>-admins`, then the
   tunnels `<stack>-host-<node>` and `<stack>-ingress` (a tunnel can be
   deleted only without an active connector, hence step 2 first). Deleting
   the DNS record first means no hostname resolves while Access is being
   removed. **For `rehearsal`,** take the record `zt-dns-uptime-page` out of the stack `main` first
   ([Turn it off](uptime-page.md#turn-it-off)), because it leads to the tunnel that goes. To keep objects, keep a dependency-closed set and record it in the
   issue: never delete an Access application while its DNS record is kept
   (the hostname would route to the tunnel without the Access gate), and keep
   a tunnel only after rotating its secret (Rotation, above), because the old
   token still sits on node disks and in etcd snapshots. A kept object is
   unmanaged and the nightly no longer watches it.
5. **Revert PR.** Merge the reviewed PR that sets `zeroTrust.enabled: false`
   in `pulumi/clusters/Pulumi.<stack>.yaml`. `/pulumi <env> preview` on it
   must show no Cloudflare Zero Trust or DNS step. If the Pulumi state step
   came first, the nightly between steps 3 and 5 reports at most pending
   creates, which do not block prod; if the PR merges first, the nightly
   fails on the protected deletes and a `test` failure blocks prod.
6. **Verify.** The next nightly `contabo-drift.yml` (or a manual dispatch)
   is clean for the environment, the dashboard lists none of the objects of
   step 4, and `kube-<node>.<zone>` no longer resolves.

## Public hosts (S3.10)

Issue #416. Design: `specs/issue-416-public-hosts/architecture.md`. The apex,
`www`, `app`, `api`, `shadow-api` and `flags` of each zone can resolve to Cloudflare and
reach the edge Service through the ingress tunnel. The host of the
[uptime page](#uptime-page) is not one of them. Everything is off until the owner
enables it. The object is `zeroTrust.publicHosts` in the stack file:

| Key | Meaning |
| --- | --- |
| `enabled` | Declares one proxied CNAME per listed host to the ingress tunnel. Needs `zeroTrust.enabled` and a real `zoneId` (not the Access IdP or team). Only the boolean `true` counts; the switches sit inside `zeroTrust`, so Pulumi's string rewrite of top-level values does not touch them. |
| `hosts` | Required once `enabled` is true: a non-empty list from `apex`, `www`, `app`, `flags`, `api`, `shadow-api` (order is ignored). Exposing a host is always an explicit choice. The committed value is `[apex, www, app, api]` in both stacks: `flags` stays out until S9.6, and `shadow-api` until its service exists. A host that is not listed does not resolve at all. Adding one later is one reviewed change that adds its record and its rules (two for `flags`). |
| `serve` | Also routes the hosts in the ingress tunnel config. `flags` accepts only the OFREP evaluation paths; any other `flags` path gets a 404 from cloudflared. `serve` without `enabled` fails the preview. |
| `edgeService` | `http://traefik.edge.svc.cluster.local:80`. Any other value, the https form included, fails the preview. |

Two more keys, `standInFor` in the test stack and `standInTunnel` in the prod stack, let the test
cluster answer for a lost prod site. They are unset in normal times: [Site loss](runbooks/site-loss.md).

`apiLogin` belongs to the test stack only: [The host api](#the-host-api).

Any other key under `publicHosts` (a typo such as `host`, or the removed
`importIds`) is refused by the program and the guard, also while the switches
are off. There is no import path: the preview and plan jobs run with the R2
read token (`CLOUDFLARE_R2_READ_TOKEN`, `contabo-pulumi.yml`), which by design
has no DNS permission, so an import could not read the live record. A
conflicting record is deleted by hand first, then Pulumi creates the record.

The six names are fixed in code; `hosts` only selects among them. The HTTPRoutes for these hosts belong to other
stories (S3.1, S7.8, S39.12); each one must list explicit `hostnames`.

Enable order. Test was opened this way. Prod opens after the website runs there, first with
`www` and with both switches in one apply: [Website launch](website-launch.md), steps 18 and 19.

1. Finish the owner steps above and enable the ingress `cloudflared` add-on.
2. Install the edge Service (S3.1) and a route that answers the apex, `www`
   and `app`. At first this is the holding page (docs/holding-page.md), enabled
   before these hosts. Check that its HTTPRoute is `Accepted` and `ResolvedRefs`.
3. In the Cloudflare dashboard, look up the listed names. Delete any
   conflicting A, AAAA or CNAME record by hand (a live DNS change; for the
   current site this is the cutover, so the owner picks the moment); Cloudflare
   refuses the create while one exists. Do not touch MX or TXT records, and
   check that no MX target or SPF `a` mechanism uses one of the names
   (proxying changes their A and AAAA answers).
4. Step one, records: set `enabled: true` (keep `serve: false` and
   `hosts: [apex, www, app]`), run `/pulumi <env> preview` (expect three
   record creates, no delete or replace), then the approved `up`. Check:
   `dig +short` returns Cloudflare addresses and every host answers 404 from
   cloudflared (no rule yet). `flags.<zone>` has no record and does not
   resolve.
5. Step two, routes: set `serve: true`, preview (expect one tunnel config
   update only), approved `up`. Check: `app` answers from the
   CRM, the apex and `www` from the website (see [edge](edge.md#enable)); an
   external scan of the names finds no Argo CD,
   Grafana or kube API. With `flags` listed (S9.6): `curl -sI
   https://flags.<zone>/` gives 404 and `curl -s -o /dev/null -w
   '%{http_code}' -X POST https://flags.<zone>/ofrep/v1/evaluate/flags` gives
   404 until the relay route exists.

### Hosts without a backend: `api`, `shadow-api` and `flags` (S3.7)

Issue #413. The code, the guard and the tests know these hosts. Both stacks list `api`; the
others have no record and do not resolve. A unit test refuses them in a stack file:
the pull request that opens one changes that test too. Open a host only when:

- **`api`:** the gateway runs behind a route of the edge, and the steps of [The host api](#the-host-api) are done.
- **`shadow-api`:** only in prod. In test the program and the guard refuse it, because it leads to the gateway without a login.
  As `api`, and the gateway checks the shadow token, answers with
  `Cache-Control: no-store`, and Cloudflare bypasses the cache for the host (S37.8).
- **`flags`:** the flag relay runs behind a route of the edge (S9.6).

Expected preview for hosts that are added to `[apex, www, app]` with `serve: true`:

| Added to `hosts` | Creates | Updates | Resources |
| --- | --- | --- | --- |
| One host | 1 | 1 | `zt-dns-public-<key>`, and `zt-config-<stack>-ingress` |
| All three | 3 | 1 | Three records, and the same tunnel config |

What a host answers after the apply, while it has no backend:

| Request | Answer |
| --- | --- |
| `api` or `shadow-api`, any path | 404 with the text `404 page not found`, from Traefik: no route for the host. The edge has a listener for `api`, for the gateway only |
| `flags`, an OFREP evaluation path | The same 404 from Traefik |
| `flags`, any other path | 404 without a text, from the connector |

The site probe (`contabo-site-probe.yml`) asks the uptime page, the hosts with a page (apex, `www`, `app`) and `api`, which must
answer like the [API gateway](#api-gateway) in prod and ask for the login in test. So list `api` only when the gateway answers. The story that opens another
host also adds its check.

Rollback: set `serve: false`, preview, approved `up`. The ingress tunnel then
answers 404 for every host and DNS is untouched.

The preview and the `up` first ask `cloudflare-dns.com` for the name servers of the zone (S39.3). While that service does
not answer, they stop after three attempts, and **this rollback is blocked as well**. The message says that the zone cannot
be checked. Run the command again. There is no switch to skip the gate. If it cannot wait, the owner removes the public
hosts from the ingress tunnel in the Zero Trust dashboard; this way was never tried. Prod then differs from `main`: the
nightly drift check reports it. An `up` from an unchanged config does not see the change and does not open the hosts again,
because it compares the config only with the stored state. So apply `serve: false` as soon as the service answers, and
to open the hosts again apply `serve: true` after that.

Removing a record (one host, or all): the records are `protect`ed and
`retainOnDelete`, and the pre-apply guard refuses every Cloudflare delete, so
dropping the host from the config alone fails the preview. There is no
reviewed helper for state edits; use the owner's manual session of
`docs/state-backend.md` section 5 and the same `pulumi state unprotect <urn>`
and `pulumi state delete <urn>` as Withdrawal step 3, on the URN
`zt-dns-public-<key>`. In order: (1) only when all hosts go, apply `serve: false` first, since it
takes every host offline; (2) the state step for the record; (3) open the PR that removes the host from
`hosts` (and `serve`/`enabled` if all go). Its preview must show no step for
that record; for one served host it shows one tunnel config update. Run the
approved `up` while the PR is still open, because the apply job refuses a
closed PR, and check that the host now answers 404. Only then merge. Without this config change the next `up` creates the record
again. (4) Delete the record in the Cloudflare dashboard. A kept record is
unmanaged and the nightly no longer watches it.

The pre-apply guard builds the
expected set from the committed config (`public_hosts`, `public_serve`,
`public_edge`): the records `zt-dns-public-<key>` of the listed hosts as
proxied CNAMEs of the zone's names that point at the ingress tunnel id, and
the ingress tunnel config as exactly the public rules in program order
(apex, `www`, `app`, `api`, `shadow-api`, then for `flags` the OFREP-path rule and a 404
for the rest of that host) followed by the catch-all 404. Any other record, rule,
service, path or `originRequest` key is refused; with `publicHosts` off the
ingress config must be the bare 404. The nightly drift edge pass already
covers `DnsRecord` and tunnel config URNs, so the new resources are checked
without a change to the token.

### The host api

S16.5 and S16.11. On in test, behind the login, and in prod, where `api.vilnacrm.com` is public. In test only the team may reach
`api.vilnacrmtest.com`, through Cloudflare Access (owner, 2026-12-26).

`zeroTrust.publicHosts.apiLogin` holds exactly two keys, `enabled` and `teamDomain`. With `enabled: true` Pulumi declares
the Access application `zt-app-api`, with the policy, login and session of the other hosts. The program and the pre-apply guard both
refuse:

- `api` in `hosts` of the test stack without this login, or with an incomplete Access configuration;
- `apiLogin` in the prod stack, because a login there would look like protection and stop every client.

The record of the host waits for the application. The tunnel rule carries the login check with the audience of exactly this
application, so the connector refuses a request without a login even if the application disappears.

**Test, two pull requests, each applied before the next one.** The guard refuses a route in the same apply that creates its application, because the
audience is not known yet. Apply while the pull request is open, because `/pulumi` refuses a closed one, and merge before the
next drift check, which runs at 01:43 UTC. Else it opens an issue, and `/pulumi prod up` is refused until a good run has closed it:

1. `apiLogin.enabled: true`. The preview shows one create, `zt-app-api`. Approved `up`.
2. The listener and the route of the gateway work inside ([edge](edge.md#the-host-api)). Then add `api` to `hosts`, and change the
   unit test that refuses it there. The preview shows one create, `zt-dns-public-api`, and one update,
   `zt-config-rehearsal-ingress`. Approved `up`.
3. From outside, without a login, `https://api.vilnacrmtest.com/` leads to the login page of our team. The site probe asks
   for this from then on. After the login, `/version.json` answers.

**A browser client of another host cannot call the API of test.** Its request carries no login of this host, and the preflight
request of CORS never carries one. Tests from outside that need this ask the owner first.

**Prod, one pull request, only after the yes of the owner to the public name:** the listener is in prod, the gateway serves
its reviewed list of routes, and test has worked. Read the [decision record on Coraza](../specs/issue-356-api-gateway-launch/coraza.md)
first, and [what must be seen before the apply](backend-launch.md#the-host-api). Then add `api` to `hosts`, and in this order:

1. The pull request that [closes the host](edge.md#close-the-host-api) is ready, green and approved.
2. [Stop the promotions](service-release.md#before-the-api-is-public) of both services.
3. Approved `up`, while the pull request is open. The preview shows the same two steps for `main`.
4. [Prove the client address](edge.md#prove-the-client-address-of-the-gateway) at once. **If the proof fails, close the host**, because
   every limit per address could then be passed by.
5. Run the [checks of the gateway](#api-gateway), and merge the same day, before the drift check at 01:43 UTC. **Merge also after a failed proof**, once
   the host is closed: the record exists, and without the merge the drift check fails and the next preview of prod too.
6. Start the promotions of the gateway again, **not those of user-service** ([why](service-release.md#before-the-api-is-public)).

Way back, in both: `api` cannot simply leave `hosts`, since its record is protected. **[Close the host](edge.md#close-the-host-api)
at the edge:** it answers 404. That restarts Traefik once, for all hosts. In test only a request with a login sees that 404. Without one the login page still comes, and so the site probe reports nothing. To remove the name, use the steps for a record above.
Keep `apiLogin.enabled: true` in test as long as the record exists. Alone, the login opens nothing, so it can stay. Its
application is protected as well: only a [withdrawal](#withdrawal-reverting-zerotrust) removes it.

While test [stands in for a lost prod site](runbooks/site-loss.md), `api.vilnacrm.com` is not served: the API of test has other data
and a login.

## Uptime page

Issue #475. `zeroTrust.uptimePage: {enabled, tunnelId}` opens `uptime.vilnacrm.com`, the public
[uptime page](uptime-page.md). It is the only host of one zone that leads to the tunnel of the other stack:
the page runs in test and stands under the domain of prod. The stack `rehearsal` declares only the rule of its ingress
tunnel, the stack `main` only the proxied CNAME `zt-dns-uptime-page` to `<tunnelId>.cfargotunnel.com`. So
each token still writes only its own zone, and prod has no route.

The guard admits exactly this host, zone, stack and tunnel. It compares `tunnelId` between both files
in every run, and with the real tunnel `rehearsal-ingress` in every preview of test. The steps, the
expected previews, the risks of the parent domain and the way back are in
[uptime page](uptime-page.md#the-address).

## Status page (test only)

Issue #384. `zeroTrust.statusPage: {enabled: true}` adds one host, `status.<zone>`, to the
ingress tunnel: an Access application with the same policy, login method and session as the
kube API hosts (`zt-app-status-page`), a proxied CNAME that depends on it
(`zt-dns-status-page`), and a tunnel rule to the Service of the add-on. The rule goes past
Traefik, so the page also answers while the edge is broken.

With `teamDomain` (`<team>.cloudflareaccess.com`, the public host of the login page) the rule also carries
`originRequest.access`: the connector itself refuses a request without a valid login for
this application. The program takes the audience tag from the provider output `aud`. The
guard compares it with the `aud` in the outputs of `zt-app-status-page` in the same
preview. If that application is new or changes in the same preview, its tag is unknown
and the guard refuses an update of an existing tunnel config. Then set `teamDomain` in a
second change, after the `up` that created the application.

It is on for test. Only the boolean `true` counts, any other key is refused, and the program and
the pre-apply guard refuse it for the stack `main`. While a `REPLACE_WITH_` value is left,
neither the host nor the rule exists. The enable order and the way back are in
[status page](status-page.md).

## Cluster view

Issue #375. `zeroTrust.clusterView` adds one host, `cluster.<zone>`, to the ingress tunnel: the read-only
[view of the cluster](kube-access.md) for the GitHub team `infra-admins` and its AI agents. Both stacks have
the tool, the login and the route. The steps below name test; [for prod](#cluster-view-in-prod) other names count.

| Key | Adds |
| --- | --- |
| `enabled: true` | The Access application `zt-app-cluster-view` with the same policy, login method and session as the kube API hosts, and the record. Whoever passes the login gets a 404 |
| `serve: true` | The tunnel rule to the Service of the add-on, past Traefik. **This makes the view reachable behind the login** |
| `teamDomain` | The login check of the connector. Required as soon as `enabled` is true, so a route without the check cannot be written |

The guard refuses `serve` in the same apply that makes the application, because its audience tag is not known yet. So it takes two pull
requests:

1. **Login.** `enabled: true`, `serve: false`. `/pulumi test up` before the merge, then merge. Argo CD starts the tool about 3 minutes later.
2. **Prove the login, before the second pull request.** The page is still a 404 for everybody who passes.
   - A member of `infra-admins` opens `https://cluster.vilnacrmtest.com`, logs in and gets a 404.
   - **A GitHub account outside the team must be refused by Cloudflare.** If it sees the 404, stop: the login is open.
   - `curl -sI https://cluster.vilnacrmtest.com` must answer 302 to our own team domain, or 401 with `WWW-Authenticate`. Never 200 or 404.
     The same for `/mcp-readonly`.
   - In the Cloudflare dashboard, in the OAuth settings of this application, **"Allow device authorization" must be off.** Git does not control
     it: the provider has no such field, so neither the guard nor a drift check sees it. With it, somebody could get a login approved by a member and use
     it on another computer.
3. **Prepare the route.**
   - Run the workflow `Contabo Drift` by hand on `main`. Test must be clean. It compares the login with the dashboard, which no preview
     of a pull request does. It failed on 2026-12-25, after the first apply and before the merge.
   - `https://status.vilnacrmtest.com` must show the Applications `cluster-view`, `namespaces` and `cloudflared` as Synced and Healthy. The 404
     of the host says nothing about it. If the first sync failed because the namespace was not there yet, the next commit on `main` starts it
     again. The [manual sync](platform-tree.md#if-the-first-sync-fails), with `application cluster-view`, needs the emergency access first.
   - Set up the [emergency access](kube-access.md#emergency-access) for test now. A check of step 4 needs it, and setting it up takes the
     test server away for some minutes.
4. **Route.** Hard condition: the login is proven, all of step 2. Radar has no login of its own and warns at each start that remote clients need none.
   That warning is expected; Cloudflare Access and the check in the connector are the only login. Then `serve: true` in
   `pulumi/clusters/Pulumi.rehearsal.yaml`, and `"serve": True` for `rehearsal` in the test
   `test_committed_cluster_view_is_served_behind_the_login` (`tests/unit/test_contabo_preapply_guard.py`), which pins it.
   `/pulumi test up`, and these checks in this order. **Nobody uses the view and no agent is connected before all of them are good.**
   When they are, merge on the same day: the nightly drift check compares the cluster with `main`. If one fails, set `serve: false`, or [close it faster](../specs/issue-375-cluster-view/architecture.md#closing-it-the-fastest-first).
   1. **At once, in the browser:** a member opens a node and reads its annotation `k3s.io/node-args`. The cluster token and the S3 keys must show as
      `********`. If one is readable, set `serve: false`, replace that secret, and take `nodes` off the rights: the core group in
      `platform/addons/cluster-view/templates/rbac.yaml`, the same in `platform/rbac/cluster-view.yaml` (one list for every environment), the row
      `("", "nodes")` of `WANTED` in `tests/unit/test_cluster_view.py`, and the new digest of `cluster-view` in `platform/versions.yaml`.
   2. Repeat the checks of step 2: the member now sees the cluster, and the others see no change.
   3. Through the view, Kubernetes must refuse three things with `forbidden`: one harmless write (set a Deployment to the number of replicas that it
      already has), one Secret, and the log of one pod. If Radar hides one of them itself, its answer proves nothing about the rights. Then ask
      Kubernetes over the [emergency access](kube-access.md#emergency-access), with its tunnel open and `ME` set to your login:

      ```bash
      export KUBECONFIG=~/.config/vilna-kube/test-$ME.yaml
      as=system:serviceaccount:cluster-view:cluster-view
      kubectl auth can-i list pods -A --as="$as"                               # yes
      kubectl auth can-i patch deployments --subresource=scale -A --as="$as"   # no
      kubectl auth can-i get secrets -A --as="$as"                             # no
      kubectl auth can-i get pods --subresource=log -A --as="$as"              # no
      ```

      The first answer must be `yes`. If it is `no`, the name or the cluster is wrong, and the other answers prove nothing. Afterwards run `unset KUBECONFIG` and stop the tunnel:
      no agent may run beside an open admin tunnel.

      In the local trial Kubernetes refused the write and the log, but Radar itself refused the Secret, so do ask for that one.
   4. Open the pages `issues`, `helm` and `resources/services`. Each hung once in the automatic browser of the local trial, probably because of the test script.
5. **After a day of real use** look at the memory of the pod. The numbers of the trial are in the
   [design note](../specs/issue-375-cluster-view/architecture.md#measured).

**Way back:** `serve: false` in both files of step 4, `/pulumi test up`, and merge on the same day. Keep `enabled`: the application and the record are protected, so a preview without them
fails. Faster ways to close it are in the [design note](../specs/issue-375-cluster-view/architecture.md#closing-it-the-fastest-first).

The application also has **managed OAuth**, for clients that are no browser. Access then is the OAuth server: an agent opens the browser once, and
gets a token of 15 minutes that it renews for at most 8 hours. Access asks the policy again at each renewal. A client can register itself only with
an address on the computer of the user. The provider calls this beta, and nobody has tried it here yet.

### Cluster view in prod

The same steps, with these differences:

| Step | In prod |
| --- | --- |
| All | Host `cluster.vilnacrm.com`, stack file `pulumi/clusters/Pulumi.main.yaml`, command `/pulumi prod up`. It is refused while an open issue has the label `contabo-drift-test`. Merge on the day of the apply |
| 2, the login | Prove all four points again on this host, with `/` and `/mcp-readonly`. It is an application of its own, and git does not see its "Allow device authorization" |
| 3, the drift check | Prod must be clean as well |
| 3, Synced and Healthy | Prod has no status page. So look right after the route, in the view itself, at the Applications `cluster-view`, `namespaces` and `cloudflared`. If the tool does not run, a member gets an error of the connector after the login |
| 4, the route | The row `main` of the same test. Before it, the [conditions of the design note](../specs/issue-375-cluster-view/architecture.md#order) are met. After it, before people use the view of prod: `k3s.io/node-args` on **all three** nodes, and through the view a refused write and a refused pod log. `kubectl auth can-i` is deferred, see the owner decision there. It is no reason to start a prod node in the rescue system. Agents wait for it |

## External probe

`contabo-site-probe.yml` asks every published name from outside, without a secret (issue
392). Its schedule asks for two runs an hour; GitHub can start them late or drop some, so a
short outage can pass unseen. The list comes from the stack files, so a new host is probed
when its switch is merged. A served public host must answer 200, `api` of prod like the [API gateway](#api-gateway), and so must `uptime.vilnacrm.com` while the test
stack has its route. A `kube-<node>`, `status` or `cluster`
host, and `api` in test, must send a visitor without a login to the login page of our own Access team. For `cluster` the 401 of
managed OAuth is good as well; it does not name the team. Its path `/mcp-readonly` is asked too. The
team comes from `teamDomain` of `statusPage` or `clusterView`, and it counts for every stack of the same
Cloudflare account. After three failed tries the job opens the
issue "A published hostname fails the external probe" and updates its text; the next good
run closes it.

The job `watch` of the same workflow opens the issue "A scheduled check stopped or the state
backup is late" when GitHub does not run a workflow of this repository, or when no scheduled
state backup was good in the last 30 hours. If somebody disables this workflow itself,
nothing reports it.

By hand: `uv run python scripts/contabo_site_probe.py pulumi/clusters/Pulumi.*.yaml`.

### API gateway

For prod these checks start by themselves when its stack file has `api` in `publicHosts.hosts`. For test the site probe asks
only for the login; run the checks by hand as shown below. They only read, and send no password. Every answer must have the header `X-IAM-Policy-Version`, which the gateway adds, and must
come through Cloudflare and not from a cache.

| Request | Good answer |
| --- | --- |
| A path that does not exist | 404 of the gateway |
| `GET /api/health`, a route of user-service without a login | 204 |
| `GET /version.json`, the same | 200 |
| `GET /api/users` without a login | 401 |
| The same with a forged `X-Forwarded-For`, `X-Real-IP`, `True-Client-IP` and `Forwarded` | 401 |
| The same with a forged `CF-Connecting-IP` | 401, or 403 of Cloudflare itself |

**The last two do not prove that a forged address is ignored.** They show that it opens nothing and breaks nothing. No answer
says which address the gateway believes; its access log does. The proof is
[Prove the client address of the gateway](edge.md#prove-the-client-address-of-the-gateway), directly after the apply in prod. In
test, a member runs the same proof with a login before prod opens
([conditions](../specs/issue-356-api-gateway-launch/coraza.md#conditions)).

While a host is in `WITHOUT_ROUTES` of `scripts/_gateway_probe.py`, every one of these requests must answer 404, or 403 of Cloudflare for the last
one. Today that is prod ([why](backend-launch.md#the-name-before-the-routes)).

The routes that the gateway has for user-service must have `GET /api/health` and `GET /version.json` as anonymous and
`GET /api/users` with a login. Its reviewed lists for test and prod have all three.

Prod by hand:

```bash
uv run python scripts/gateway_smoke.py prod
```

In test `api` must be behind the Access login, which has to be declared before the host is listed. The scheduled probe
counts it as good only when it asks for the login of our team; a gateway open to everyone is a problem. A person who may log in
runs all checks. Log in first:

```bash
cloudflared access login --quiet https://api.vilnacrmtest.com
```

```bash
CF_ACCESS_TOKEN="$(cloudflared access token -app=https://api.vilnacrmtest.com)" uv run python scripts/gateway_smoke.py test
```

The token is your own login. `--quiet` keeps the first command from printing it, and the script sends it only to this host and
never prints it.

## Follow-ups

- The first personal kube certificate of each cluster (owner, "Personal kube
  credentials").
- A console login on running nodes (reviewed `rootPassword` or user path).
- A separate Cloudflare account (or narrower grants) for the test environment.
- SSH over Access with short-lived certificates.
- Edge Service and routes for the public hosts (S3.1, S7.8, S39.12); `flags`
  host and OFREP relay (S9.6).
- Retire the shared `CLOUDFLARE_R2_ADMIN_TOKEN` after the new secrets exist.
- Edge TLS settings and managed WAF: see [Cloudflare edge TLS](cloudflare-edge-tls.md).
