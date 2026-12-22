# S3.10 (#416) Public hosts: app, apex, www and the restricted flags route

Status: design for implementation. Epic #315. Traces FR-22 (with FR-23, FR-107
through S3.7). Planning sources: `specs/issue-307-k8s-native-platform/epics.md`
(S3.10, S3.7, S3.1, S39.12), `architecture.md` ADR-43, `docs/edge-spike.md`.
Base: `main` (PR #808, S38.3, merged; main merged into this branch).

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

**M-WEB scope (ADR-51): the fourth criterion is deferred to S9.6.** The
criterion expects an unlisted `flags` path to get an error from the edge. For
M-WEB `flags` is out of scope until S9.6, and the committed `hosts` list is
`[apex, www, app]`, so the `flags` name has no record and does not resolve at
all (no error page either). The tunnel-level OFREP rule, the `flags` record
and the check of the criterion arrive when `flags` is added to `hosts` in
S9.6.

Until the second part, `flags.<domain>` (once listed) reaches the edge only on the OFREP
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
design; removing a record is a reviewed owner step, gate R1 finding 3). They
are turned on in two steps: `enabled` first, check the 404, then `serve`. Reason: the admin tunnels of #808 can be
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
name; Cloudflare flattens it). The content references the ingress tunnel id, so a record
depends on the tunnel but not on its config (the program lint pins one
`_tunnel` shape). The owner enables in two steps, `enabled` (records, every
host answers 404 from cloudflared) and then `serve` (rules), so a name never
reaches the edge before its rule exists. Protected and
retained (guard rule). No Access application: these hosts are public.
Declared only when `zoneId` is set; with a placeholder zone id only the
ingress rules are declared, plus a warning.

D6. **Existing records: delete then create; no import.** An earlier design
had `publicHosts.importIds`. It was removed: preview and plan run with the R2
read token (`CLOUDFLARE_R2_READ_TOKEN`, `contabo-pulumi.yml`), which has no DNS
permission by design, so an import could not read the live record, and no
token is widened. Cloudflare refuses a create while a conflicting A/AAAA/CNAME
exists, so nothing is replaced silently; a legacy record is deleted by hand
(the owner's live DNS decision) before the create. Mail records are never
declared. Unknown keys under `publicHosts` (including `importIds`) are refused
by the program and the guard, also while the switches are off, and `hosts` is
required once `enabled` is true.
Owner step: look up the listed names in each zone before enabling.

D7. **Zone ids stay owner steps.** Zone ids are not credentials, but this
session cannot read them (no Cloudflare token), and #808 already defines
`zeroTrust.zoneId` as the owner's commit. No new zone-id key is added.

D7b. **Guard rules (updated after #808, #827 to #834 merged).** Main's
exact-match Zero Trust model in `scripts/contabo_preapply_guard.py` replaces
the earlier per-rule checks of this PR. `parse_stack_config` reads
`zeroTrust.publicHosts` (`enabled` and `serve` only when the boolean `true`,
as the program tests `is True`; a string is off in both; `hosts`; and the
exact `edgeService` when serving) into `public_hosts`, `public_serve` and
`public_edge`. `zero_trust_expected` then adds the records
`zt-dns-public-<key>` (proxied CNAME of the zone's name, content the ingress
tunnel id, which needs only a committed `zoneId`) and, when serving, the
ingress config as exactly the public rules in program order plus the
catch-all 404. The flags rule is the OFREP path (mirrored `OFREP_PATH`, kept
equal by a test). Any other record, rule, key or `originRequest` is refused by
the exact comparison; with the switches off the ingress config must be the
bare 404. A parity test feeds the program's own resources for each switch
combination through the guard builder and `check_zero_trust`.

D7e. **`hosts` subset (M-WEB).** `flags` is out of scope for M-WEB until S9.6.
`publicHosts.hosts` (required once `enabled` is true) lists the declared
hosts; the committed value is `[apex, www, app]`, so enabling creates no
`flags` record and no `flags` rule. Adding `flags` later is a reviewed config
change. The edge target stays `http://traefik.edge.svc.cluster.local:80`.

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
   (proxying changes their A/AAAA answers to Cloudflare addresses); delete a
   conflicting record by hand (no import path, see D6).
5. Set `publicHosts.enabled: true` on rehearsal, `/pulumi test preview`
   (expect 3 DnsRecord creates with `hosts: [apex, www, app]`, no delete or
   replace), approved `up`; every host answers 404.
6. Set `serve: true`, preview (expect 1 tunnel-config update only), approved
   `up`; run the checks below. Then repeat steps 4 to 6 on main with
   `/pulumi prod preview`.

## Verification

- Unit: disabled declares nothing new and the ingress config stays the #808
  catch-all; enabled declares the rules in order and four records with the
  apex at the zone name; placeholder zone declares rules only and warns;
  bad `edgeService` values raise; no public rule
  targets 6443 or a host tunnel; the program's own options pass
  `check_preview`; the flags regex accepts the two OFREP paths and rejects
  `/`, `/ofrep/v1/evaluate/flags/..`, `/ofrep/v1/flags`, `/admin`,
  `//ofrep/v1/evaluate/flags`, `/OFREP/v1/evaluate/flags`,
  `/ofrep/v1/evaluate/flags/`, `/ofrep/v1/evaluate/flags/a/b`; the flags 404
  rule precedes the catch-all; `serve: false` with `enabled: true` keeps the
  records and the catch-all-only config; `serve` without `enabled` raises; an
  unknown `publicHosts` key and a missing `hosts` raise; each new guard rule has a pass and a fail
  test.
- After enable (owner/coordinator, not in CI): `dig +short` returns
  Cloudflare addresses for the hosts listed in `hosts`; `https://<zone>/`,
  `www`, `app` answer from the holding-page route. Only when `flags` is listed
  (S9.6): `curl -sI https://flags.<zone>/` gives 404 and `curl -s -X POST
  https://flags.<zone>/ofrep/v1/evaluate/flags` gives 404 until its route
  exists. An external scan of the listed names finds no Argo CD,
  Grafana or kube API.

## Rollback

`serve: false` in a reviewed PR, preview, approved `up`: the ingress tunnel
answers 404 for every host within seconds; DNS is untouched. Removing a record
is a manual owner step, never a Pulumi delete: `pulumi state unprotect` and
`pulumi state delete` of the resource, a PR that removes the host from
`hosts`, then the delete in the dashboard (docs/cloudflare-access.md).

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
- R3: a record the owner leaves in place at a listed name makes the create
  fail at Cloudflare; nothing is overwritten. Delete it by hand first (D6).
