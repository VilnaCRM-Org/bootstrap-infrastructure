# S36.9 (#691): Always Use HTTPS, TLS 1.2 floor and invalid-header handling

Times are Asia/Tbilisi (UTC+4). Planning output for issue 691, story S36.9 of
`specs/issue-307-k8s-native-platform/epics.md` (FR-82, FR-24, PM-86).

## Scope

| AC / task | Where | This PR |
| --- | --- | --- |
| AC1 `http://` gets a permanent redirect to HTTPS, no content (T36.9.1) | Cloudflare zone setting `always_use_https = on` | Code, gated off until the zone id is committed |
| AC2 TLS 1.1 client to Cloudflare fails (T36.9.1) | Cloudflare zone setting `min_tls_version = 1.2`, plus `tls_1_3 = on` | Code, gated |
| AC4 Free managed WAF on apex and `www` (T36.9.4) | Zone ruleset, phase `http_request_firewall_managed`, rule `execute` of the Cloudflare Free Managed Ruleset, expression on apex and `www` | Code, gated |
| AC3 TLS 1.1 to the origin listener of the edge fails; ALPN `h2,http/1.1` (T36.9.2) | The edge (S3.1, #407), not yet in the repo | Moved to S3.2 (#408) acceptance criteria in `epics.md` |
| Invalid-header handling (title; PM-86 / US-P-20 `drop_invalid_header_fields`) | The edge listener (Traefik, S3.1/S3.2) | Moved to S3.2 (#408) acceptance criteria; Cloudflare has no zone setting for it |
| T36.9.3 route tests and `testssl` | `scripts/edge_tls_probe.py` (read-only external probe), run by the owner or a later job after `up` | Code and unit tests |

## Decisions

| ID | Decision | Reason |
| --- | --- | --- |
| D1 | Zone settings live in `pulumi/clusters` (stack `test` = `rehearsal` = `vilnacrmtest.com`, stack `prod` = `main` = `vilnacrm.com`), module `_edge_tls.py` | Settings are per environment and change with the website; the clusters stack already owns the zone through `zeroTrust` (#808) and is applied through the reviewed `/pulumi` flow with environment approval. `pulumi/state-backend` is the owner-run, account-level token factory; putting edge config there would make routine edge changes owner-only local applies. |
| D2 | The zone identity is read once from the existing `zeroTrust.zoneId` / `zoneName`; a separate `edgeTls.enabled` switch gates the new resources | One source of truth for the zone id; the edge switch is independent of the tunnel switch. |
| D3 | Token: add `Zone Settings Write` and `Zone WAF Write` (zone scope) to the zone policy of the per-environment `contabo-clusters-<env>-admin` token (#808) | Same token-scope model as DNS Write: each environment's token can change only its own zone. The shared `CLOUDFLARE_R2_ADMIN_TOKEN` is not widened (it reaches both zones). The read token used by previews is not widened (previews run PR-head code without approval; a preview of creates needs no zone read). |
| D4 | No HSTS at Cloudflare | S36.9 does not specify HSTS; HSTS with preload belongs to the site header baseline (S19.4, S19.12, PM-84, PM-91). Two HSTS sources would drift, and a preload mistake is hard to undo. |
| D5 | No `http2` zone setting | HTTP/2 is always on at the Cloudflare edge and is not editable on the Free plan; the probe checks ALPN `h2`. HTTP/3 off belongs to S3.2. |
| D6 | WAF expression covers all requests of the zone (changed 2026-12-23; it was apex and `www` only) | Cloudflare already runs the ruleset on every host of a free zone, so a narrower rule could take protection away. Deeper rules follow with S36.7 (in-cluster Coraza). |
| D7 | Every resource `protect` + `retainOnDelete`; the pre-apply guard allows only `ZoneSetting` with the three exact `(settingId, value)` pairs and `Ruleset` with the exact phase, kind, action and managed ruleset id; any destructive step is refused | Matches the R2 / Zero Trust guard model; a PR cannot silently weaken TLS. |
| D8 | Branch stacked on #808 (base `claude/751-cloudflare-tunnel-62d68e`), retargeted to `main` after #808 merges (superseded: the owner merged #820 into the #808 branch as b319c65, so #808 delivers both) | The per-environment token and the `zeroTrust` zone config exist only in #808; an off-`main` copy would duplicate and conflict with them. |

## Owner steps (exact)

1. Merge #808 (it carries #820 as b319c65).
2. Commit the zone ids: `zeroTrust.zoneId` in `pulumi/clusters/Pulumi.rehearsal.yaml`
   (vilnacrmtest.com) and `Pulumi.main.yaml` (vilnacrm.com), and `zoneIds.test` /
   `zoneIds.prod` in `pulumi/state-backend/Pulumi.state.yaml`
   (Cloudflare dashboard, zone Overview, "Zone ID"; not secret).
3. `make state-backend-preview`, then `make state-backend-up`: creates the two
   per-environment admin tokens with Zone Settings Write and Zone WAF Write (or
   updates them in place if they already exist).
4. In a reviewed PR set `edgeTls.enabled: true` in the rehearsal file;
   `/pulumi test preview`, `/pulumi test up`; run the probe; then the same for prod.

## Hand-over contract to S3.1 (#407)

The edge is Traefik (S3.10 note, 2026-12-21: the tunnel origin is
`http://traefik.edge.svc.cluster.local:80` until S3.2 adds HTTPS). When the
HTTPS origin listener lands, it must refuse TLS below 1.2 (Traefik `TLSOption`
`minVersion: VersionTLS12`), offer ALPN `h2` and `http/1.1` (`alpnProtocols`),
and reject or drop header fields whose names are not `[-A-Za-z0-9]+`, matching
ALB `drop_invalid_header_fields`. AC3 is verified by the S3.1/S3.2 conformance
suite. S3.10 (#416) owns the public host records and does not touch zone
settings; this story owns them.

## Runtime behaviour not verified

API names checked against `pulumi-cloudflare==6.15.0` on 2026-12-21; nothing
ran against Cloudflare. Confirm at the first test `up`: permission group names
`Zone Settings Write` / `Zone WAF Write` with zone scope; the Free Managed
Ruleset id `77454fe2d30c4220b5701f6fdfb893ba`; and that no zone entry-point
ruleset for `http_request_firewall_managed` already exists (if it does, the
create fails and the entry point must be imported in a reviewed PR).

## Security gate R1 (Opus, 2026-12-21): REVISE, folded in

| Finding | Resolution |
| --- | --- |
| Zone Settings/WAF Write is broader than the three settings; apply-job PR-head code holds the token | Residual risk, documented; control is review plus `contabo-test`/`contabo-prod` approval. Token-scope test fails on any extra group or non-own-zone resource |
| Guard must pin exact pairs, zone, ruleset shape, no overrides, no account id | D7 tightened: exact `(settingId, value)` pairs; Ruleset kind/phase/one enabled `execute` rule/managed id/exact apex+`www` expression/no `overrides`/no `accountId`; same checks on import; destructive steps refused |
| Zone id committed twice (clusters and state-backend) | Cross-file test: `zoneIds.test` = rehearsal `zeroTrust.zoneId`, `zoneIds.prod` = main |
| Entry-point ruleset may already exist on a Free zone | Expected case at first `up`; a reviewed follow-up imports it under the same guard checks |
| HSTS absent at the edge | Probe reports HSTS as information only; open dependency on S19.4/S19.12 |
| SSL/TLS mode unmanaged | Tunnel origin ignores the mode; the guard refuses any `ssl` ZoneSetting |
| CODEOWNERS does not cover the guard, workflow and helper scripts | Pre-existing gap outside this story; proposed as a follow-up (owner decision on CODEOWNERS) |
