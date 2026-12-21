# Cloudflare edge TLS and managed WAF (issue 691, S36.9)

Pulumi (`pulumi/clusters/_edge_tls.py`) manages three zone settings and one
managed WAF ruleset for the zone of each environment (`rehearsal` is
`vilnacrmtest.com`, `main` is `vilnacrm.com`). Everything is off until the
owner steps below are done.

## What is set

| Resource | Setting | Value |
| --- | --- | --- |
| `edge-always-use-https` | `always_use_https` | `on` |
| `edge-min-tls-version` | `min_tls_version` | `1.2` |
| `edge-tls-1-3` | `tls_1_3` | `on` |
| `edge-waf-managed` | zone ruleset, phase `http_request_firewall_managed` | executes the Cloudflare Free Managed Ruleset (`77454fe2d30c4220b5701f6fdfb893ba`) for `<zone>` and `www.<zone>` |

Plain `http://` requests get a permanent redirect to HTTPS, and a TLS 1.1
client cannot connect to Cloudflare. The zone id and name come from the
`zeroTrust` stack config object; `edgeTls.enabled` is a separate switch.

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
tunnel over plain HTTP until S3.2 adds the HTTPS origin listener. The hand-over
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
   prod.

If a zone entry-point ruleset for `http_request_firewall_managed` already
exists, the create fails. Before importing it, read its expression
(`GET /zones/<zone id>/rulesets/phases/http_request_firewall_managed/entrypoint`,
read-only). If it already runs the Free Managed Ruleset on all traffic, keep
that wider coverage: change the program expression and the guard together in
the reviewed import PR instead of narrowing the WAF to apex and `www`.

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
  301 carries a short HTML stub, so a body up to 512 bytes counts as "no
  content".
- A TLS 1.1 handshake is refused. The attempt runs in the system
  `openssl s_client -tls1_1` (fixed argv, no shell, no request sent); the probe
  never builds a TLS 1.1 context itself. Only a TLS-level refusal (protocol
  version alert, unsupported protocol, wrong version number, handshake failure)
  passes. Any other result (an `openssl` that cannot offer TLS 1.1, unknown
  output) is marked `skipped` and fails the probe; a network error fails it as
  an error.
- TLS 1.2 succeeds with certificate verification and ALPN `h2`.
- `Strict-Transport-Security` presence, as information only.
- With `WAF=1` (apex and `www` only): one harmless Log4Shell-shaped query
  string whose lookup target is `probe.invalid` (never resolves) must get a 403
  that carries `server: cloudflare` and `cf-ray`.

Exit code 0 means every check passed.

Negative control for the WAF (AC4): before the first `up` with
`edgeTls.enabled: true`, run `make edge-tls-probe HOST=<apex> WAF=1` and keep
the output; the `waf-blocks` check must fail. After `up` the same command must
pass. Also run it once against a public host of the zone outside the apex and
`www` expression (for example `app.<zone>`): `waf-blocks` must fail there.
A valid negative control is a `waf-blocks` entry with `ok: false`,
`byCloudflare: true` and a status other than 403. A network error (output with
only `"error"`) or a missing `waf-blocks` entry is not a control; the hosts
need their public records (S3.10) first. `byCloudflare` cannot tell a WAF block
from an origin 403 passed through Cloudflare; the origin (Traefik) has no WAF
until S36.7.

A `handshake failure` alert also comes back for an unknown SNI, so
`tls11-refused` alone is not proof for a host without a Cloudflare
certificate; the probe still fails overall there because `tls12-h2` fails.

The story's verification names `testssl`; this probe covers the same three
assertions (redirect, TLS 1.1 refused, TLS 1.2 with `h2`) without a container
download. For a fuller report, `testssl.sh --protocols --server-defaults <host>`
can be run by hand from any machine; it is not wired into CI.

## Rollback

Every resource has `protect` and `retainOnDelete`, so setting `enabled: false`
does not revert anything; the live settings stay. To change a setting, change it
in a reviewed PR. The pre-apply guard allows only the strict values above, so
loosening a value also needs a guard change in the same review. The guard also refuses
any zone setting or WAF ruleset change while the committed `edgeTls.enabled`
is not `true`, so the switch gates the apply as well as the program.

## Residual risks

- The guard constrains only declared resources. Apply-job PR-head code holds
  the environment token, so `Zone Settings Write` and `Zone WAF Write` on that
  zone could be used directly. The control is review plus environment approval.
- The WAF covers the apex and `www` only; other hosts follow S36.7.
- No HSTS is sent between the first serve and S19.4/S19.12 (PM-84, PM-91);
  those stories should name HSTS (max-age, includeSubDomains, preload)
  explicitly.
- Names and scopes of the two permission groups, the Free Managed Ruleset id
  and the absence of an existing entry-point ruleset are not verified against
  Cloudflare; confirm them at the first apply.
