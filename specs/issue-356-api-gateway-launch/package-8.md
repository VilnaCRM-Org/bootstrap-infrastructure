# Package 8: the alert receiver and the checks from outside

Hand-over to packages 4 and 6. In the code the sealed Slack address and the login of `api` are on for test; for prod the
address is off. The receiver is on for test and off for prod. Nothing was tried on a live cluster or against a live host.

## What is there

| Part | Where | It goes on with |
| --- | --- | --- |
| Carrier of the sealed Slack address | `platform/addons/alert-receiver` and its project; one reviewed exception in `scripts/platform_tree.py` (PT015, PT019) | `enabled: true` and the sealed value |
| The receiver itself | `platform/addons/observability`, ready since S36.17, not changed | `alertmanager.receiver: slack` |
| Checks of `api` from outside | `scripts/_gateway_probe.py`, run by `contabo-site-probe.yml` | `api` in `publicHosts.hosts` of a stack file |
| The same by hand, also behind the login of test | `scripts/gateway_smoke.py` | nothing |

`charts/alert-bridge` was not changed: it writes GitHub issues, and Slack does not need it.

## For package 6

The pin of `alert-receiver` is in `platform/versions.yaml`.

**`platform/addons/observability/values-<env>.yaml`**, only after the Secret exists ([steps](../../docs/observability.md#slack)):

```yaml
alertmanager:
  receiver: slack
  testAlert: true
  slack:
    channel: "#platform-events"
```

**`docs/backend-launch.md`**, "The host api", a last step: "Run the [checks of the gateway](../../docs/cloudflare-access.md#api-gateway). They
need `/api/health` and `/version.json` as anonymous routes and `/api/users` as a route with a login."

The exception in `scripts/platform_tree.py` widens a check. The owner approved it on 2026-12-28.

## For package 4

- The probe asks `api` as soon as a stack file lists it and `serve` is on. List it only when the gateway answers, or the
  probe opens an issue.
- In test the probe accepts `api` only when it redirects to the Access login of our team. Declare that login before the
  host, in a pull request that is applied before.
- That a forged address is ignored cannot be proven from outside alone. The proof is in
  [Edge](../../docs/edge.md#prove-the-client-address-of-the-gateway), with the log of the gateway.

## For package 1

The route list of user-service for prod needs `GET /api/health` (anonymous) and `GET /api/users` (with a login). The list in
api-gateway-service had only the first one on 2026-12-27. Since commit `316d5a6` it has both, and an anonymous `GET /version.json`.

## Only the owner could do

Both are done since 2026-12-28.

1. Make two Slack apps, `VilnaCRM test` and `VilnaCRM prod`, each with a webhook for `#platform-events`, and seal both.
2. Say yes to the exception in `scripts/platform_tree.py`.
