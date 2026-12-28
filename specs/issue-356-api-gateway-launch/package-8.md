# Package 8: the alert receiver and the checks from outside

Hand-over to packages 4 and 6. Everything is off. Nothing was tried on a live cluster or against a live host.

## What is there

| Part | Where | It goes on with |
| --- | --- | --- |
| Carrier of the sealed Slack address | `platform/addons/alert-receiver` and its project; one reviewed exception in `scripts/platform_tree.py` (PT015, PT019) | `enabled: true` and the sealed value |
| The receiver itself | `platform/addons/observability`, ready since S36.17, not changed | `alertmanager.receiver: slack` |
| Checks of `api` from outside | `scripts/_gateway_probe.py`, run by `contabo-site-probe.yml` | `api` in `publicHosts.hosts` of a stack file |
| The same by hand, also behind the login of test | `scripts/gateway_smoke.py` | nothing |

`charts/alert-bridge` was not changed: it writes GitHub issues, and Slack does not need it.

## For package 6

**`platform/versions.yaml`**, before `api-gateway-access`. Without it `platform_versions.py check`, `platform_tree.py check` and
their unit tests fail on this branch. With it they pass:

```yaml
  alert-receiver:
    chart:
      name: alert-receiver
      source: local
      path: platform/addons/alert-receiver
      upstream: false
      version: 0.1.0
      digest: sha256:2e9cfab83b5b0bf739a3d5b161d5c61950699357895e83c5c234cd02b2b2f929
    # Own chart without images; released is the date of the pinned Kubernetes
    # 1.34.13, the only upstream it depends on.
    released: 2026-10-28
    adopted: 2026-12-27
    images: []
```

**`platform/addons/observability/values-<env>.yaml`**, only after the Secret exists ([steps](../../docs/observability.md#slack)):

```yaml
alertmanager:
  receiver: slack
  testAlert: true
  slack:
    channel: "#platform-events"
```

**`docs/backend-launch.md`**, "The host api", a last step: "Run the [checks of the gateway](cloudflare-access.md#api-gateway). They
need `/api/health` as an anonymous route and `/api/users` as a route with a login."

The exception in `scripts/platform_tree.py` widens a check. It needs the yes of the owner.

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

## Only the owner can do

1. Make two Slack apps, `VilnaCRM test` and `VilnaCRM prod`, each with a webhook for `#platform-events`, and seal both.
2. Say yes to the exception in `scripts/platform_tree.py`.
