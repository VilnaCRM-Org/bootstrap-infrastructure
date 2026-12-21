# S3.10 (#416) Public hosts: app, apex, www and the restricted flags route

Status: design for implementation. Epic #315. Traces FR-22 (with FR-23, FR-107
through S3.7). Planning sources: `specs/issue-307-k8s-native-platform/epics.md`
(S3.10, S3.7, S3.1, S39.12), `architecture.md` ADR-43, `docs/edge-spike.md`.
Base: PR #808 (S38.3, Cloudflare Tunnel and Access, not yet merged). This
branch is cut from its head `49110ad` and adds one commit set on top.

## Goal

The apex, `www`, `app` and `flags` of `vilnacrm.com` (stack `main`, prod) and
`vilnacrmtest.com` (stack `rehearsal`, test) resolve to Cloudflare (proxied
CNAMEs to the stack's ingress tunnel), and the ingress tunnel sends them to
the in-cluster edge Service. `flags` is restricted at the tunnel to the OFREP
evaluation paths; every other `flags` path gets a 404 from cloudflared before
the edge. Everything stays off until the owner enables it.

## Scope split (scheduling note PA9 of S3.10)

| Part | In this PR | Why |
| --- | --- | --- |
| DNS records apex/`www`/`app`/`flags` (per zone) | yes | needed by S19.6 first serve, S36.9, S7.8 |
| Ingress-tunnel rules for those hosts to the edge Service | yes | the only public entry is the tunnel (ADR-43) |
| Tunnel-level `flags` path restriction (OFREP only) | yes | defence in depth; holds even before the edge route exists |
| HTTPRoutes for apex/`www`/`app` | no | the website chart HTTPRoute is S7.8 (#451); the holding-page route is S39.12; the edge install (Gateway, Traefik) is S3.1 |
| `flags` HTTPRoute with POST-only, local rate limit, CORS | no | second part of S3.10; waits for the relay of S9.6 (M-WEB note) |

Until the second part, `flags.<domain>` reaches the edge only on the OFREP
paths, and the edge has no route for it, so every `flags` request answers 404
(fourth criterion of S3.10: "the edge answers an error and no flag definition
is exposed").

## Facts that bind the design

- #808's `_zero_trust.py` declares one ingress tunnel per stack
  (`<main|rehearsal>-ingress`) with a catch-all `http_status:404`, guarded by
  `zeroTrust.enabled` (false in both stacks). Its DNS records are created only
  when `zoneId` is not a `REPLACE_WITH_` placeholder.
- The pre-apply guard (#808) allows `DnsRecord` create, update and import only
  with `protect` and `retainOnDelete`, as a proxied CNAME to
  `*.cfargotunnel.com`; every delete and replace is refused.
- The edge is Traefik in namespace `edge` with a ClusterIP Service
  (`docs/edge-spike.md`, H9). S3.1 has not installed it yet, so the Service
  name is a committed config value, not a discovered one.
- Universal SSL on the Free plan covers the apex and first-level names only;
  all four hosts are first-level.
- The zones moved to Cloudflare on 2026-12-21 by hand. The apex has no A
  record (the AWS site is gone). Mail records (MX, TXT) at the apex must stay
  untouched. Whether `www`, `app` or `flags` already exist is unknown here
  (this session reads no Cloudflare state and holds no token).
- `pulumi-cloudflare==6.15.0`: tunnel config ingress entries take
  `hostname`, `path` (regular expression), `service`, `origin_request`;
  `DnsRecord` import id is `<zone_id>/<record_id>`.

## Decisions

D1. **Two more switches.** New sub-object `zeroTrust.publicHosts` with
`enabled: false` and `serve: false`. With `zeroTrust.enabled` and
`publicHosts.enabled` true, the four DNS records are declared. With `serve`
also true, the ingress rules are declared too. `serve` without `enabled` is
refused (raises). The emergency take-down is `serve: false`: one tunnel-config
update back to the catch-all 404, while the records stay (the guard refuses
every DNS delete, so dropping `enabled` after an `up` fails the preview by
design; removing a record is a reviewed owner step, gate R1 finding 3). First
enable sets both to true in one PR. Reason: the admin tunnels of #808 can be
enabled before the edge exists; public hosts need the edge (S3.1) and the
in-cluster cloudflared, otherwise Cloudflare answers 502 to the public.

D2. **Fixed host list in code.** Labels `@` (apex), `www`, `app`, `flags`,
not configurable. Reason: the set is spec-defined (S3.10, S3.7); a config list
would allow a typo or an extra host (for example a platform UI) to go public.

D3. **Edge Service in config, exact allowlist.** `publicHosts.edgeService`,
committed as `http://traefik.edge.svc.cluster.local:80` in both stacks. The
program full-matches the value against an allowlist of exactly one string,
`http://traefik.edge.svc.cluster.local:80`, with plain
string equality (no URL parsing, so `user@host`, paths, other ports such as
the Traefik dashboard `:8080`/`:9000` and other `edge` Services are refused).
Anything else raises, so the preview fails. Reason: the tunnel must never
point a public host at the kube API, a dashboard or another namespace (second
criterion of S3.10). S3.1 must name its Service `traefik` in `edge`; a
different name needs a reviewed change of the allowlist (gate R1 finding 1).
The `https://traefik.edge.svc.cluster.local:443` form is not allowed: origin
TLS to a cluster-local name needs an `originRequest` setting
(`originServerName` or `caPool`), which the guard refuses. S3.2 (the FR-22 gap)
must add the https form and the guard's `originRequest` allowance together in
one reviewed change.

D4. **Ingress rules order** (ingress tunnel only; host tunnels unchanged):
apex, `www`, `app` to the edge; `flags` with path
`^/ofrep/v1/evaluate/flags(/[A-Za-z0-9][A-Za-z0-9._-]*)?$` to the edge;
`flags` (any other path) to `http_status:404`; catch-all `http_status:404`.
Reason: OFREP defines only the bulk and single-flag evaluate endpoints; the
first key character excludes `.` and `..` segments. Method, CORS and rate
limit cannot be expressed at the tunnel and stay with the second part.

D5. **Records.** One proxied CNAME per host, `ttl: 1` (automatic), content
`<ingress tunnel id>.cfargotunnel.com`, name the FQDN (the apex is the zone
name; Cloudflare flattens it). Each record `depends_on` the ingress tunnel
config, so a name never resolves before its rule exists. Protected and
retained (guard rule). No Access application: these hosts are public.
Declared only when `zoneId` is set; with a placeholder zone id only the
ingress rules are declared, plus a warning.

D6. **Existing records: import, never replace.** Optional map
`publicHosts.importIds` (`<label>: <record id>`). When a label has an id, the
record is declared with `import_=<zoneId>/<recordId>`; an `importIds` key
outside the four labels raises, as does a wrongly typed `publicHosts` or
`importIds`. Pulumi imports only when the live record matches the declared
inputs exactly. Import mismatch, one behaviour: the preview shows the diff or
warning, `up` fails, and nothing is overwritten. Without an id, `up` creates; Cloudflare refuses a create when a
conflicting A/AAAA/CNAME already exists at that name, so nothing is replaced
silently. In practice a legacy record (an A record or a CNAME to an old target) never
matches a tunnel CNAME, so it must be deleted by hand; `importIds` only adopts
a record the owner already pointed at the tunnel. Mail records are never declared. Creating the tunnel and importing a public
record in the same preview is refused (the id is not known yet), so it is not a
valid path.
Owner step: look up the four names
in each zone before enabling; delete or keep a conflicting record by hand
(a live DNS change is the owner's decision).

D7. **Zone ids stay owner steps.** Zone ids are not credentials, but this
session cannot read them (no Cloudflare token), and #808 already defines
`zeroTrust.zoneId` as the owner's commit. No new zone-id key is added.

D7b. **Guard rules (gate R1 finding 2; zone-aware and fail-closed after the
post-implementation review).** `scripts/contabo_preapply_guard.py` maps the
stack in the resource URN (`main`/`prod` to `vilnacrm.com`, `rehearsal`/`test`
to `vilnacrmtest.com`, in step with `_r2_layout.STACK_LAYOUTS` and the committed
`zoneName`; a unit test keeps both in sync); an unknown stack is a finding.
Every create/update/import of a `ZeroTrustTunnelCloudflaredConfig` is checked:
every entry but the last has a non-empty string hostname; the last is exactly
`http_status:404` with no hostname and no path; a non-mapping entry is refused.
Public hostnames are the exact names of the stack zone (apex, `www.`, `app.`,
`flags.`) and are allowed only in `zt-config-<stack file name>-ingress`; their
service is `http_status:404` or one of the two edge services, with no path and
no `originRequest`/`origin_request` key (so no `bastionMode`, `httpHostHeader`
or `originServerName`). The `config` must be a mapping whose only key is
`ingresses` (a config-level `originRequest`, `warpRouting` or any other key is
refused, even as the unknown placeholder), and `originRequest`/`origin_request`
is refused on every rule, the catch-all and `kube-` rules included. The `flags.` rule is either the 404 or an edge service
whose `path` equals `OFREP_PATH` exactly (mirrored from `_zero_trust.py`; a
test keeps them equal). A `kube-<node>.<zone>` hostname (`<node>` is
`[a-z0-9-]+`) has service `tcp://127.0.0.1:6443` and appears only in
`zt-config-host-<node>`; wildcards and any other hostname are refused. Unknown
(preview placeholder) config, ingresses, hostname, service or path values are
findings: the guard fails closed. A `DnsRecord` name must be exactly the zone,
`www.`, `app.`, `flags.` or `kube-<node>.` of the stack zone, and its content
must match `<36 hex-or-dash characters>.cfargotunnel.com`. The unknown
placeholder is accepted as content only for a `create` step in a preview that
also creates a `ZeroTrustTunnelCloudflared` (first enable, tunnel id not yet
known); on update, import or without a tunnel create the id is known and must be
concrete. Binding `zoneId` and the tunnel id to the committed values is deferred
until the zone ids are committed (follow-up).

D7c. **Ownership with S3.7.** S3.7 (#413) reuses these resource names
(`zt-dns-public-apex`, `-www`, `-app`, `-flags`) and adds only `api` and
`shadow-api`; a second declaration of the same names would collide at
Cloudflare (gate R1 finding 5). S3.7 must extend the guard's DNS name allowlist
with `api.` and `shadow-api.` in the same change; until then the guard refuses
those names.

D7d. **Requirement handed to S3.1 and S7.8.** Every HTTPRoute on the public
Gateway lists explicit `hostnames`; cloudflared keeps the original Host, so a
route without hostnames would be served on the apex, `www` and `app`
(gate R1 finding 8).

D8. **Export.** `publicHosts` (list of FQDNs) is exported when declared.

## Enable order (owner)

1. Merge #808, do its owner steps (Zero Trust org, tokens, `zoneId`,
   `zeroTrust.enabled: true` on rehearsal, `up`).
2. S3.1 installs the edge (Service `edge/traefik`, or update `edgeService`);
   S39.12 or S7.8 provides the route that answers the apex, `www` and `app`.
3. Enable the in-cluster cloudflared (`platform/addons/cloudflared`,
   `values-test.yaml`), confirm it is connected.
4. Check each name in the zone; confirm that no MX target and no SPF `a`
   or `a:<name>` mechanism depends on the apex, `www`, `app` or `flags`
   (proxying changes their A/AAAA answers to Cloudflare addresses); for a matching record commit its id in
   `importIds`, delete or keep a conflicting one by hand.
5. Set `publicHosts.enabled: true` and `serve: true` on rehearsal, `/pulumi test preview`
   (expect: 1 tunnel-config update, 4 DnsRecord creates or imports, no
   delete or replace), approved `up`; run the checks below. Then repeat on
   main with `/pulumi prod preview`.

## Verification

- Unit: disabled declares nothing new and the ingress config stays the #808
  catch-all; enabled declares the rules in order and four records with the
  apex at the zone name; placeholder zone declares rules only and warns;
  `importIds` sets `import_`; bad `edgeService` values raise; no public rule
  targets 6443 or a host tunnel; the program's own options pass
  `check_preview`; the flags regex accepts the two OFREP paths and rejects
  `/`, `/ofrep/v1/evaluate/flags/..`, `/ofrep/v1/flags`, `/admin`,
  `//ofrep/v1/evaluate/flags`, `/OFREP/v1/evaluate/flags`,
  `/ofrep/v1/evaluate/flags/`, `/ofrep/v1/evaluate/flags/a/b`; the flags 404
  rule precedes the catch-all; `serve: false` with `enabled: true` keeps the
  records and the catch-all-only config; `serve` without `enabled` raises; an
  unknown `importIds` key raises; each new guard rule has a pass and a fail
  test.
- After enable (owner/coordinator, not in CI): `dig +short` returns
  Cloudflare addresses for the four names; `curl -sI https://flags.<zone>/`
  gives 404; `curl -s -X POST https://flags.<zone>/ofrep/v1/evaluate/flags`
  gives 404 (no route) until S9.6; `https://<zone>/`, `www`, `app` answer from
  the holding-page route; an external scan of the four names finds no Argo CD,
  Grafana or kube API.

## Rollback

`serve: false` in a reviewed PR, preview, approved `up`: the ingress tunnel
answers 404 for every host within seconds; DNS is untouched. Deleting a record
is a manual owner step in the dashboard followed by `pulumi state delete` of
the protected resource, never a Pulumi delete.

## Risks

- R1: a CNAME at the apex next to MX/TXT is accepted by Cloudflare (CNAME
  flattening), not verified here; confirmed at the first `up`.
- R2: tunnel path regex semantics (Go RE2 against the URL path, without the
  query) are from cloudflared docs, not proven live.
- R4: the Cloudflare provider (Terraform bridge) may emit extra config keys in
  the preview. At config level the guard ignores null values and the bridge
  bookkeeping key `__defaults` and refuses any other key but `ingresses`. At
  rule level it checks `hostname`, `service`, `path` and refuses a non-null
  `originRequest`; other rule keys are not inspected (the 6.15.0 ingress schema
  has no other field). The first `/pulumi test preview` with public hosts on
  confirms what the provider emits.
- R3: `importIds` requires exact input equality; an owner-made record with a
  comment or another TTL shows a diff in the preview, makes `up` fail and
  is not overwritten; fix it by hand first.
