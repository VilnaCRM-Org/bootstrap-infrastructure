# Cloudflare edge TLS and managed WAF (issue 691, S36.9)

Pulumi (`pulumi/clusters/_edge_tls.py`) manages four zone settings and one
managed WAF ruleset for the zone of each environment (`rehearsal` is
`vilnacrmtest.com`, `main` is `vilnacrm.com`). The switches are on in both
stack files; an environment has the settings after its apply.

## What is set

| Resource | Setting | Value |
| --- | --- | --- |
| `edge-always-use-https` | `always_use_https` | `on` |
| `edge-min-tls-version` | `min_tls_version` | `1.2` |
| `edge-tls-1-3` | `tls_1_3` | `on` |
| `edge-browser-cache-ttl` | `browser_cache_ttl` | `0` (respect the origin headers) |
| `edge-waf-managed` | zone ruleset, phase `http_request_firewall_managed` | executes the Cloudflare Free Managed Ruleset (`77454fe2d30c4220b5701f6fdfb893ba`) for all requests of the zone |

Plain `http://` requests get a permanent redirect to HTTPS, and a TLS 1.1
client cannot connect to Cloudflare. The zone id and name come from the
`zeroTrust` stack config object; `edgeTls.enabled` is a separate switch.

The default of `browser_cache_ttl` is 4 hours, and it overrides a shorter
`Cache-Control` of the origin. On 2026-12-23 `https://vilnacrmtest.com/sw.js` came back
with `max-age=14400`, so a browser could keep an old service worker for 4 hours after a
release. With `0` the header of the website reaches the browser unchanged. Check after
the `up`: `curl -sI https://<zone>/sw.js` shows the value of the website server. The
setting needs no new permission: the admin token already has `Zone Settings Write`.

Not managed, on purpose:

- HSTS. S36.9 does not specify it. HSTS with preload belongs to the site
  header baseline (S19.4, S19.12); two sources would drift and a preload
  mistake is hard to undo.
- `http2`. HTTP/2 is always on at the Cloudflare edge and is not editable on
  the Free plan; the probe checks that ALPN negotiates `h2`.
- SSL/TLS mode (`ssl`). The tunnel origin ignores it, and the pre-apply guard
  refuses any `ssl` zone setting.

The origin listener (TLS floor, ALPN, invalid-header dropping) belongs to the
edge stories S3.1 (#407) and S3.2: the edge is Traefik, reached through the
tunnel over plain HTTP. The HTTPS origin listener exists and is off
([HTTPS to the origin](edge.md#https-to-the-origin)). The hand-over
contract is in `specs/issue-691-edge-tls/architecture.md`.

## Owner steps

1. Merge PR #808 (it delivers #751 and this story together).
2. Commit the zone ids (Cloudflare dashboard, zone Overview, "Zone ID"; not
   secret): `zeroTrust.zoneId` in `pulumi/clusters/Pulumi.rehearsal.yaml` and
   `Pulumi.main.yaml`, and `zoneIds.test` / `zoneIds.prod` in
   `pulumi/state-backend/Pulumi.state.yaml`. A unit test requires them to match.
3. `make state-backend-preview`, then `make state-backend-up`. This creates
   the two per-environment admin tokens with `Zone Settings Write` and
   `Zone WAF Write` next to `DNS Write`, on that environment's zone only, or
   updates them in place if they already exist (docs/cloudflare-access.md
   owner step 3 is the same step).
4. In a reviewed PR set `edgeTls.enabled: true` in the rehearsal file, then
   `/pulumi test preview` and `/pulumi test up`; run the probe; repeat for
   prod. The names of prod do not exist before its public hosts are open, so run the
   probe there after that step ([Website launch](website-launch.md), steps 18 and 19).

If a zone entry-point ruleset for `http_request_firewall_managed` already
exists, the create fails. Before importing it, read its expression
(`GET /zones/<zone id>/rulesets/phases/http_request_firewall_managed/entrypoint`,
read-only) and keep any wider coverage.

The rule covers all requests on purpose. On 2026-12-23 the probe got a 403 from
the WAF on the apex and on `app` of `vilnacrmtest.com` before the first `up`:
Cloudflare already runs this ruleset on every host of a free zone. A rule for the
apex and `www` only could have taken it away from the other hosts.

Steps 2 and 4 change committed config that unit tests read. The tests accept a
real 32-hex zone id in place of the placeholder, and `edgeTls.enabled: true`
only once the stack's `zeroTrust.zoneId` is real.

## Probe

```bash
make edge-tls-probe HOST=vilnacrmtest.com WAF=1
```

`scripts/edge_tls_probe.py` is read-only, uses no credentials and no
Cloudflare API, and contacts only the given host. It checks:

- `http://` returns 301 or 308 to the same path over HTTPS. Cloudflare's own
  301 carries a short HTML stub, and Cloudflare Web Analytics adds its script
  to it (534 bytes measured on 2026-12-23). So a body up to 1024 bytes counts
  as "no content".
- A TLS 1.1 handshake is refused. The attempt runs in the system
  `openssl s_client -tls1_1` (fixed argv, no shell, no request sent); the probe
  never builds a TLS 1.1 context itself. Only a TLS-level refusal (protocol
  version alert, unsupported protocol, wrong version number, handshake failure)
  passes. Any other result (an `openssl` that cannot offer TLS 1.1, unknown
  output) is marked `skipped` and fails the probe; a network error fails it as
  an error.
- TLS 1.2 succeeds with certificate verification and ALPN `h2`.
- `Strict-Transport-Security` presence, as information only.
- With `WAF=1`: one harmless Log4Shell-shaped query
  string whose lookup target is `probe.invalid` (never resolves) must get a 403
  that carries `server: cloudflare` and `cf-ray`.

Exit code 0 means every check passed.

In test, before and after the first `up` with `edgeTls.enabled: true`, run the probe with
`WAF=1` for the apex and for `app.<zone>`. Before it, `http-redirect` and
`tls11-refused` fail; `waf-blocks` may already pass (see above), so it is no
negative control for this program. Afterwards every check passes on both hosts. If
`waf-blocks` changes from 403 to another status, the `up` took protection away.
`byCloudflare` cannot tell a WAF block from an origin 403 passed through
Cloudflare; the origin (Traefik) has no WAF until S36.7.

A `handshake failure` alert also comes back for an unknown SNI, so
`tls11-refused` alone is not proof for a host without a Cloudflare
certificate; the probe still fails overall there because `tls12-h2` fails.

The story's verification names `testssl`; this probe covers the same three
assertions (redirect, TLS 1.1 refused, TLS 1.2 with `h2`) without a container
download. For a fuller report, `testssl.sh --protocols --server-defaults <host>`
can be run by hand from any machine; it is not wired into CI.

## Rollback

Every resource has `protect` and `retainOnDelete`, so setting `enabled: false`
does not revert anything; the live settings stay, and after an apply the preview fails on
the protected deletes. To change a setting, change it
in a reviewed PR. The pre-apply guard allows only the strict values above, so
loosening a value also needs a guard change in the same review. The guard also refuses
any zone setting or WAF ruleset change while the committed `edgeTls.enabled`
is not `true`, so the switch gates the apply as well as the program.

## Static 404 cache rule (issue 694)

static-web-server answers every request under `/_next/static/` with
`Cache-Control: public, max-age=31536000, immutable`, 404s included. During a
rollout Cloudflare could cache such a 404 for a year. One Cache Response Rule
per zone prevents it (`pulumi/clusters/_edge_cache.py`, resource
`edge-cache-static-no-store`, zone ruleset in phase
`http_response_cache_settings`): when the host is the zone apex or `www`, the
path starts with `/_next/static/` and the response code is 400 or more, action
`set_cache_control` sets `no-store` and removes `public`, `immutable` and
`max-age`.

Cache Response Rules are available on the Free plan (10 rules per zone; the
rule uses one) and the provider pin `pulumi-cloudflare==6.15.0` has the
`set_cache_control` action and the `no_store`, `public`, `immutable` and
`max_age` parameters of `Ruleset`. The rule only matches proxied hostnames, so
it takes effect once the public records of S3.10 exist.

The rule owns the zone's whole ruleset for the `http_response_cache_settings`
phase: do not add cache response rules in the dashboard, because the next
`up` would overwrite or conflict with them. Add further rules in this program
and the guard together.

The switch is `contabo-clusters:edgeCache: {enabled: true}` in each stack file,
separate from `edgeTls`. The rule is `protect`ed, so the switch alone never removes it:
once the rule is applied, every preview without it fails, also a preview of `main` before
the pull request is merged. Merge on the day of the apply. The pre-apply guard refuses any ruleset step of this
phase while the switch is off, and otherwise requires exactly this zone, the
exact expression, one enabled `set_cache_control` rule with exactly these four
directives and nothing else, `protect` and `retainOnDelete`. The nightly drift
edge pass already refreshes every `Ruleset`.

Owner step: the clusters admin token needs the zone permission group
`Cache Settings Write` and the edge read token `Cache Settings Read`
(dashboard names `Cache Rules Edit` and `Cache Rules Read`) on the zone, next
to the groups above. The live tokens do not have them yet: `make state-backend-up`
has not run since the permission came into `pulumi/state-backend/__main__.py`. After it,
run `/pulumi test preview` (one Ruleset create) and `/pulumi test up` on the pull request that turns
the rule on, then the same for prod ([Website launch](website-launch.md), steps 3, 4 and 12). Check while
the website, not the holding page, serves the host, because the holding page
never sends `immutable`. First purge the cache of the zone once (dashboard, Caching,
Configuration, "Purge Everything"): the rule does not remove a 404 that is already
cached, and such a 404 can stay for a year. Run
`curl -sI https://<zone>/_next/static/does-not-exist.js` twice: both answers
must be a 404 with `no-store` and without `immutable`, and the second one must
not have `cf-cache-status: HIT`.

The purge does not reach the browsers of visitors, and `curl` cannot see them. A browser
that stored such a 404 before the rule was active can keep it for a year. The file name
contains a hash of its content, so a release that changes the content of the chunk gives it
a new name and repairs the page. Until then the visitor must clear the browser cache of the
site. Prod avoids this only if the rule is active before the website serves its first page.

### Second rule for the CRM app (`app`)

The switch `contabo-clusters:edgeCache: {enabled: true, app: true}` adds a second
rule to the same ruleset (a phase has one ruleset per zone). The rule matches
`http.host eq "app.<zone>"`, a path under `/static/` (rsbuild puts the hashed
files of the CRM there) and a response code of 400 or more, with the same
`no-store` action. Only the literal `true` counts, and only while `enabled` is
true. The export `edgeCache.hosts` then lists `app.<zone>` too. The switch is
off in both stacks: the committed files render one rule and nothing changes
until a pull request sets `app: true`. The pre-apply guard then requires
exactly the two rules in this order, and with `app` off exactly the one rule.

The ruleset is updated in place on `up` (one new rule, no replace). Turn the
switch on before the CRM serves the host, because a 404 that was cached before
cannot be removed by the rule. Merge it on the day of the apply, like the
first rule: the nightly drift check compares the live ruleset with `main`.
Check with `curl -sI https://app.<zone>/static/js/does-not-exist.js` twice:
both answers must be a 404 with `no-store` and without `immutable`, and no
answer may have `cf-cache-status: HIT`.

## Residual risks

- The guard constrains only declared resources. Apply-job PR-head code holds
  the environment token, so `Zone Settings Write` and `Zone WAF Write` on that
  zone could be used directly. The control is review plus environment approval.
- The Free Managed Ruleset is small; deeper rules follow with S36.7.
- No HSTS is sent between the first serve and S19.4/S19.12 (PM-84, PM-91);
  those stories should name HSTS (max-age, includeSubDomains, preload)
  explicitly.
- Names and scopes of the two permission groups, the Free Managed Ruleset id
  and the absence of an existing entry-point ruleset are not verified against
  Cloudflare; confirm them at the first apply.
