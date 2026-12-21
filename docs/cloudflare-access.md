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
| `enabled: true`, `zoneId` or `accessIdentityProviderId` still `REPLACE_WITH_` | the tunnels and their remote configs only (no hostname resolves) |
| `enabled: true`, everything set | tunnels, configs, the `<stack>-admins` Access policy, one Access application per admin hostname, and one proxied CNAME per hostname |

- The pre-apply guard (`scripts/contabo_preapply_guard.py`) allows these
  five Cloudflare types (tunnel, tunnel config, Access policy, Access
  application, `DnsRecord`) only as create, update or import with `protect`
  and `retainOnDelete`, refuses any delete or replace, and requires each
  `DnsRecord` to be a proxied CNAME of a zone-aware known name whose content is
  strictly `<tunnel id>.cfargotunnel.com` (the unknown placeholder only on a
  create alongside a tunnel create). It also checks the tunnel ingress rules;
  see the public hosts section below.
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
| `contabo-clusters-test-admin` / `-prod-admin` (`CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`, env `contabo-test` / `contabo-prod`) | `pulumi/state-backend` | R2 write, Tunnel Write, Access Apps and Policies Write (account); DNS Write on that environment's zone only | `apply-run` `up --plan` and `reinstall-run` |

Residual risk: Tunnel and Access permissions are account-wide on the one Free
account, so the test token can change prod tunnels and Access objects. Keep
the `contabo-test` approval as strict as `contabo-prod`.

Tunnel tokens are never stored in GitHub or git. `reinstall-run` fetches the
node's host tunnel token (and, for the init node, the ingress token) from the
Cloudflare API during its environment check (finding `RI018` on failure;
`RI008` when `CLOUDFLARE_API_TOKEN` is missing), before any ledger write or
wipe, masks them, and puts them only into the per-node bootstrap object (deleted by
first boot, expires within 24 hours). The init node stores the ingress token
in the Secret `cloudflared/tunnel-token` (etcd secrets encryption is on).

Rotation: rotate the tunnel's secret in the Cloudflare dashboard (Zero Trust,
Networks, Tunnels, the tunnel, Refresh token), then reinstall the node (host
tunnel) or the init node (ingress tunnel). The old connector stops when its
token is invalid.

## Admin use

Prerequisites: membership in the admin GitHub team, and `cloudflared` on the
workstation (pinned in `platform/versions.yaml`, `tools.cloudflared`).

```bash
cloudflared access tcp --hostname kube-rehearsal-1.vilnacrmtest.com --url 127.0.0.1:16443
```

The first connection opens the browser for the GitHub login. Then point a
kubeconfig at `https://127.0.0.1:16443` (the k3s serving certificate covers
`127.0.0.1`). Issuing admin kube credentials is a follow-up; this story gates
the network path only. Use another node's hostname if one node is down.

## Owner steps

1. Zero Trust: create the organization on the Free plan (team domain).
2. Add the GitHub login method (an OAuth app of `VilnaCRM-Org`). Create the
   admin team. Commit its slug as `accessGithubTeam` (the slug, not the
   display name) and the login method id as `accessIdentityProviderId` in both
   stack files.
3. Commit the zone ids in `pulumi/state-backend/Pulumi.state.yaml`
   (`zoneIds.test`, `zoneIds.prod`) once #763 has made the zones active. Run
   `make state-backend-preview`: it must show only creates (two tokens and two
   environment secrets) and no change to an existing token. Then run
   `make state-backend-up`.
4. Confirm that `contabo-test` requires the same reviewer as `contabo-prod`.
5. In a reviewed PR set `zeroTrust.zoneId` and `zeroTrust.enabled: true`
   (rehearsal first), then `/pulumi test preview` and the approved `up`.
   While `enabled` is true, every reinstall is refused until `up` has created
   the tunnels.
6. Reinstall the node (docs/k3s-node-bootstrap.md) to install the host
   connector. For the ingress connector, set `enabled: true` in
   `platform/addons/cloudflared/values-<env>.yaml` after the init node has the
   Secret.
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

## Public hosts (S3.10)

Issue #416. Design: `specs/issue-416-public-hosts/architecture.md`. The apex,
`www`, `app` and `flags` of each zone can resolve to Cloudflare and reach the
edge Service through the ingress tunnel. Everything is off until the owner
enables it. The object is `zeroTrust.publicHosts` in the stack file:

| Key | Meaning |
| --- | --- |
| `enabled` | Declares one proxied CNAME per host (apex, `www`, `app`, `flags`) to the ingress tunnel. Needs `zeroTrust.enabled` and a real `zoneId`. |
| `serve` | Also routes the hosts in the ingress tunnel config. `flags` accepts only the OFREP evaluation paths; any other `flags` path gets a 404 from cloudflared. `serve` without `enabled` fails the preview. |
| `edgeService` | `http://traefik.edge.svc.cluster.local:80`. Any other value, the https form included, fails the preview. |
| `importIds` | Existing record ids to adopt, keyed `apex`, `www`, `app`, `flags`. |

The host list is fixed in code. The HTTPRoutes for these hosts belong to other
stories (S3.1, S7.8, S39.12); each one must list explicit `hostnames`.

Enable order, per stack (rehearsal first, then main):

1. Finish the owner steps above and enable the ingress `cloudflared` add-on.
2. Install the edge Service (S3.1) and a route that answers the apex, `www`
   and `app`.
3. In the Cloudflare dashboard, look up the four names. Delete a conflicting
   A, AAAA or CNAME record by hand, or commit the id of a record that already
   points at this tunnel in `importIds`. The import succeeds only when the
   live record matches the declared one exactly; on a mismatch the preview
   shows the diff or warning, `up` fails and nothing is overwritten. Do not touch MX or TXT
   records, and check that no MX target or SPF `a` mechanism uses one of the
   four names (proxying changes their A and AAAA answers).
4. Set `enabled: true` and `serve: true`, run `/pulumi <env> preview` (expect
   one tunnel config update and four record creates or imports, no delete or
   replace), then the approved `up`.
5. Check: `dig +short` returns Cloudflare addresses; `curl -sI
   https://flags.<zone>/` gives 404; `curl -s -o /dev/null -w '%{http_code}'
   -X POST https://flags.<zone>/ofrep/v1/evaluate/flags` gives 404 until the
   relay route of S9.6 exists. The apex, `www` and `app` answer from
   the holding-page route. An external scan of the four names finds no Argo CD,
   Grafana or kube API.

Rollback: set `serve: false`, preview, approved `up`. The ingress tunnel then
answers 404 for every host and DNS is untouched. The pre-apply guard refuses
every DNS delete, so removing a record is a manual dashboard step followed by
`pulumi state delete` of the protected resource. The guard also checks each
tunnel config and fails closed on anything unknown. Names are checked against
the stack zone (`vilnacrm.com` for main/prod, `vilnacrmtest.com` for
rehearsal/test): every rule but the last has a hostname, the last is exactly a
hostless, pathless `http_status:404`, public hosts appear only in the stack's
ingress config and route to 404 or the edge Service (flags: the 404, or the
exact OFREP path) with no `originRequest`, admin hosts only to
`tcp://127.0.0.1:6443` in their own host config. A DNS record must be the zone,
`www.`, `app.`, `flags.` or `kube-<node>.` of the zone and point at
`<tunnel id>.cfargotunnel.com`.

## Follow-ups

- Admin kube credentials (kubeconfig issuance).
- A console login on running nodes (reviewed `rootPassword` or user path).
- A separate Cloudflare account (or narrower grants) for the test environment.
- SSH over Access with short-lived certificates.
- Bind `tunnel_id` and `zone_id` in the guard once the zone ids are committed.
- Origin TLS to the edge (S3.2): the https edge form together with the guard's
  `originRequest` allowance, in one reviewed change.
- Edge installation and routes for the public hosts (S3.1, S7.8, S39.12).
- Attaching the Contabo firewall (#792); check it keeps outbound 7844 and 443.
- Retire the shared `CLOUDFLARE_R2_ADMIN_TOKEN` after the new secrets exist.
