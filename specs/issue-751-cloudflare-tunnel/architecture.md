# S38.3 (#751) Cloudflare Tunnel, Access and the host-level admin tunnel

Status: design for implementation. Epic #367. Traces FR-20, FR-107, NFR-13.
Planning sources: `specs/issue-307-k8s-native-platform/epics.md` (S38.3, S1.3,
S3.1), `migration-strategy.md` 3.2 and 3.3 (R32, R62), `prd.md` FR-3, FR-20,
NFR-13.

## Goal

Admins reach the kube API of each node through Cloudflare Access over a
host-level cloudflared, with no public SSH or API port. The in-cluster
cloudflared (2 replicas on different nodes in prod, 1 in test) is the only
ingress for public hostnames. The Contabo VNC console is the break-glass path.

## Facts that bind the design

- The repository is public: no personal data (admin e-mail addresses) in git.
- DNS zones `vilnacrm.com` (prod) and `vilnacrmtest.com` (test) are not yet on
  Cloudflare (#763, manual, owner). DNS records and Access applications must
  stay off until the zone is active.
- `pulumi/clusters` uses one explicit `cloudflare.Provider` without
  `api_token`: the token comes from `CLOUDFLARE_API_TOKEN` (preview and plan:
  org secret `CLOUDFLARE_R2_READ_TOKEN`; apply: env secret
  `CLOUDFLARE_R2_ADMIN_TOKEN`). Both tokens are created by the owner-run
  `pulumi/state-backend` stack.
- Cloudflare API: reading a tunnel token
  (`GET /accounts/{a}/cfd_tunnel/{t}/token`) needs `Cloudflare Tunnel Write`;
  `Cloudflare Tunnel Read` cannot read a token. So the read token used by PR
  previews may hold Tunnel Read without exposing connector credentials.
- cloudflared `tunnel run --token-file` exists since 2025.4.0. Pinned:
  2026.12.0 (2026-12-03), the newest release that passes the 14-day release
  age rule PV007 (2026.12.2 of 2026-12-17 is too new).
- Secrets reach a node only in the per-node R2 bootstrap object built by
  `scripts/contabo_reinstall.py apply`; first boot (`scripts/k3s_first_boot.py`)
  consumes and deletes it. User data carries no secret.
- Host nftables: input policy drop; outbound is not filtered. The implementer
  must confirm that replies to outbound connections are accepted (conntrack
  `established,related`), or cloudflared cannot connect.

## Decisions

D1. Tunnels in `pulumi/clusters` (new module `_zero_trust.py`), all
remotely managed (`config_src = "cloudflare"`), protected:

- `<stack>-ingress`: the in-cluster ingress tunnel. Its config has only the
  catch-all `http_status:404` until S3.1 adds the edge Service hostnames.
- `<stack>-host-<node>`: one host tunnel per node. Config: hostname
  `kube-<node>.<zoneName>` to `tcp://127.0.0.1:6443`, then the catch-all
  `http_status:404`. One tunnel per node, so an admin can pick the node and a
  failed node does not hide the others.

Hostnames are first-level names of the zone (Universal SSL on Free covers only
first-level names).

D2. Access (Zero Trust Free):

- One reusable policy per stack `<stack>-admins`, decision `allow`, include
  `github_organization {name: VilnaCRM-Org, team: <accessGithubTeam>,
  identity_provider_id: <accessIdentityProviderId>}`. No e-mail in git.
- One `self_hosted` application per admin hostname: that policy only,
  `allowed_idps = [idp]`, `auto_redirect_to_identity = true`,
  `app_launcher_visible = false`, session duration `8h`. Access denies anyone
  the policy does not include (no service-token or bypass rule).
- Access applications, the policy and DNS records are protected and never use
  `delete_before_replace` (gate R1 finding 8).

D3. DNS: one proxied CNAME per admin hostname to
`<tunnel id>.cfargotunnel.com`, `depends_on` its Access application, so a
hostname never resolves before its application exists (fail closed).

D4. Stack config gate (committed, non-secret), object `zeroTrust`:

```yaml
contabo-clusters:zeroTrust:
  enabled: false
  zoneName: vilnacrmtest.com          # vilnacrm.com in main
  zoneId: REPLACE_WITH_ZONE_ID
  accessIdentityProviderId: 89d9db50-1112-484b-8986-dc05106a906f
  accessGithubTeam: infra-admins
```

- `enabled: false` (committed default): the program declares no Zero Trust
  resource; previews are unchanged.
- `enabled: true` with a `REPLACE_WITH_` zone or IdP id: tunnels and tunnel
  configs only, with a warning; no Access application and no DNS record.
- Everything set: the full set.

D5. Tokens (state-backend, owner-run). Revised after gate R1 (finding 4, 5,
6, 7). The existing tokens are NOT changed:

- The org read token `CLOUDFLARE_R2_READ_TOKEN` stays R2-read only. Previews
  run without `--refresh` and the program has no Zero Trust invoke, so the
  bridged provider diffs from state without an API read. The read token never
  gains any Tunnel permission (Tunnel Write could read connector tokens; PR
  previews run PR-head code without approval).
- Two NEW account-owned tokens, one per environment:
  `contabo-clusters-test-admin` and `contabo-clusters-prod-admin`. Each holds
  `Workers R2 Storage Write` (account), `Cloudflare Tunnel Write` and
  `Access: Apps and Policies Write` (account), and `DNS Write` on only that
  environment's zone id (state-backend config `zoneIds.test|prod`; while a
  zone id is a `REPLACE_WITH_` placeholder the DNS policy is omitted).
  Since #691 merged into this PR, the zone policy also holds Zone Settings
  Write and Zone WAF Write (see `specs/issue-691-edge-tls/architecture.md` D3)
  and the whole zone policy is omitted for a placeholder.
- Each is written to the env secret `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` of its
  own GitHub environment (`contabo-test` / `contabo-prod`).
- Permission groups are matched by name AND scope (`com.cloudflare.api.account`
  or `com.cloudflare.api.account.zone`), exactly once each.
- Residual risk (recorded): Tunnel and Access permissions are account-wide on
  one Free account, so the test token can still change prod tunnels and Access
  objects. The test environment approval must be as strict as prod's (owner
  check). The old shared `CLOUDFLARE_R2_ADMIN_TOKEN` is retired by a follow-up
  after the new secrets exist.
- Workflow: the `apply-run` `up --plan` step and the `reinstall-run` step use
  `secrets.CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`, falling back to
  `secrets.CLOUDFLARE_R2_ADMIN_TOKEN` only for `up` until the owner runs
  `make state-backend-up` (R2 resources keep working; Zero Trust stays
  disabled meanwhile). The reinstall step gets no fallback.

D6. Token distribution (no token in git, no Pulumi output, no GitHub secret):

- Pulumi never sets `tunnel_secret`; Cloudflare generates it.
- `contabo_reinstall.py apply`, only when the stack's `zeroTrust.enabled` is
  true, fetches the tokens in the environment check (a new RI finding), before
  any ledger write or wipe: the node's host tunnel token, and for an `init`
  node the ingress tunnel token. Lookup by exact name
  (`GET .../cfd_tunnel?name=<n>&is_deleted=false`, exactly one), then
  `.../token`. Credentials: `CLOUDFLARE_API_TOKEN` (=
  `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`) and `R2_ACCOUNT_ID`. A failure is a
  blocking finding: nothing is written.
- Every fetched token and `CLOUDFLARE_API_TOKEN` join `ctx.hidden`, the
  top-level redaction set and a `::add-mask::` line before any other output.
  No Cloudflare response body ever appears in an error; a test proves a
  failing token GET that echoes the token prints nothing of it.
- The tokens go only into the bootstrap object section
  `cloudflared: {hostToken, ingressToken}` (`null` when disabled). Exposure
  record: the bootstrap object lives at most 24 h in the state bucket; the init
  node stores the ingress token in a k8s Secret (etcd secrets encryption on).
- Rotation: rotate the tunnel secret in Cloudflare (or replace the tunnel),
  then reinstall the node (host) or the init node (ingress). Documented in
  `docs/cloudflare-access.md` and `docs/cluster-secrets.md` (runtime-fetched
  values section).

D7. Host connector (first boot, every node):

- Pin `tools.cloudflared` (version, linux-amd64 URL on github.com and sha256)
  in `platform/versions.yaml`; cloud-init passes the pin like kubectl.
- New first-boot step `host_tunnel`, after `network` and before `k3s`, so the
  admin path exists even when k3s fails: install the binary
  (`/usr/local/bin/cloudflared`, sha256 checked), write the token to
  `/etc/vilna/cloudflared/host.token` (0600 root), write and enable
  `vilna-host-tunnel.service` with `DynamicUser=yes`,
  `LoadCredential=token:/etc/vilna/cloudflared/host.token` and
  `cloudflared tunnel --no-autoupdate --metrics 127.0.0.1:20241 run
  --token-file ${CREDENTIALS_DIRECTORY}/token`, `Restart=always`, systemd
  hardening. Skipped when the section is `null`.
- Init node, after `k3s` and before the `cleanup` step: namespace
  `cloudflared` and Secret `tunnel-token` (key `token`) from `ingressToken`,
  applied like the Argo CD repo-creds.

D8. In-cluster connector: Argo CD add-on `platform/addons/cloudflared`
(local Helm chart, AppProject `addon-cloudflared` with no cluster-scoped
kinds):

- `enabled: false` in every env at first (a reviewed one-line flip after the
  init node has the Secret); disabled renders zero objects (the ApplicationSet
  creates an Application for every add-on directory). The AppProject joins
  `platform/projects/kustomization.yaml`.
- Deployment `cloudflared`: image `cloudflare/cloudflared:<tag>@sha256:<digest>`
  pinned in `platform/versions.yaml`; args `tunnel --no-autoupdate --metrics
  $(POD_IP):2000 run --token-file /etc/cloudflared/token` (Secret
  `tunnel-token` mounted read-only as a file); readiness
  `/ready` on 2000; non-root, read-only root filesystem, drop ALL, no service
  account token.
- prod: `replicas: 2`, required pod anti-affinity on
  `kubernetes.io/hostname`, PodDisruptionBudget `minAvailable: 1`. test:
  `replicas: 1`. A rendering test fails if prod loses either rule.
- NetworkPolicy: no ingress; egress to DNS (kube-dns) and to the internet on
  TCP/UDP 7844 and TCP 443.

D9. Docs: new `docs/cloudflare-access.md` (design, hostnames, admin use with
`cloudflared access tcp`, owner steps, failover test, Access deny test, and the
break-glass VNC runbook for T38.3.3); short updates in `docs/contabo-provider.md`,
`docs/k3s-node-bootstrap.md`, `docs/r2-buckets.md` / `docs/state-backend.md`,
and `docs/platform-tree.md` if it lists add-ons.

## Out of scope (follow-ups)

- Admin credentials for the kube API (an admin kubeconfig issuance path). The
  tunnel and Access gate the network path only.
- SSH over Access with short-lived certificates.
- Edge hostnames on the ingress tunnel (S3.1) and attaching the Contabo
  firewall (#792). Note: #792 has since attached the rehearsal firewall; owner
  step 6 in docs/cloudflare-access.md checks the connector under it.

## Owner steps (after merge)

1. Done 2026-12-21: Zero Trust organization (Free plan, team domain
   `billowing-feather-7733.cloudflareaccess.com`).
2. Done 2026-12-21: GitHub login method and team `infra-admins`; both are
   committed in the stack files (`accessIdentityProviderId`,
   `accessGithubTeam`).
3. Commit the zone ids in `pulumi/state-backend/Pulumi.state.yaml` and
   `zeroTrust.zoneId` in both clusters stack files in one PR (a unit test
   requires them to match; `enabled` stays false), run
   `make state-backend-preview` (only creates for the two new tokens and their
   env secrets on the first run) then `make state-backend-up`.
3a. Confirm the GitHub team slug (not display name) matches
   `accessGithubTeam`, and that `contabo-test` needs the same reviewer
   approval as `contabo-prod`.
4. In a later PR set `zeroTrust.enabled: true` (test first), `/pulumi test preview`, `up`.
   Note: with `enabled: true`, every reinstall is refused until `up` has
   created the tunnels.
5. Reinstall a node to install the host connector; flip the cloudflared add-on
   on after the init node has the Secret.
6. Live checks: Access deny test (a GitHub user outside the team is denied),
   the failover probe and the VNC break-glass drill
   (`docs/cloudflare-access.md`).

## Acceptance mapping

| AC | Evidence in this PR | Live proof (after owner steps) |
| --- | --- | --- |
| One replica stopped, no request fails | prod rendering test: 2 replicas, anti-affinity, PDB | failover probe in `docs/cloudflare-access.md` |
| User without policy is denied | unit tests: every app has only the admins policy, DNS depends on the app | Access deny test in the doc |
| Access down, VNC reaches a node | break-glass runbook | drill record |
