# Proof of the gateway check

`prove.py` starts api-gateway-service and user-service with Docker Compose, in the images of their `deploy/chart/release.yaml`, and runs
the script of the [gateway check](../../../docs/gateway-check.md) against them. It is run by hand, not in CI, because it needs both
repositories. It needs Docker with Compose, `openssl`, about 6 GB of memory and a checkout of both repositories on `main`:

```bash
uv run python tests/k3d/gateway-check/prove.py --user-service ../user-service --api-gateway-service ../api-gateway-service --state "$(mktemp -d)"
```

It takes about 8 minutes, prints the result of each case, ends with exit code 1 when one differs, and removes everything that it started.
With the name of a case it runs only that one. The keys are new in each run and stay in the folder of `--state`.

What stands for the real thing:

- The routes are the reviewed file of the gateway, `deploy/routes/test/user-service.json`. `prove.py` writes them as an administrator, because
  user-service does not register them yet.
- Both services trust the addresses of Docker instead of those of the pods.

## Result on 2026-12-29

| Case | What is wrong in it | Result |
| --- | --- | --- |
| `good` | Nothing | Every step passes, no account is left |
| `role-for-all` | `POST /api/signout` and the two calls for the photo need a role | Both steps for the photo, `sign-out` and `old token after the sign-out` fail |
| `open-rest` | `GET /api/passkeys` is open at the gateway | `REST routes without a role` fails |
| `open-path` | `/healthz` is on the list | `path outside the list` fails with 200 |
| `open-method` | `DELETE /version.json` is on the list | `method outside the list` fails with 405 |
| `error-without-status` | user-service answers the injection over GraphQL with an error that has no status | `injection in GraphQL` fails |
| `error-with-text` | The same, with a text as the status | `injection in GraphQL` fails, and the text is not in the output |
| `lost-sign-out` | The sign-out works, but its answer gets lost | `sign-out` fails, and the removal signs in again |
| `wide-cors` | A foreign origin is allowed | `preflight of a foreign origin` fails |
| `no-limit` | user-service allows 1,000 sign-ins in a minute | `request limit` fails |
| `lost-address` | user-service does not believe the gateway, so all clients share one address | `request limit spares others` fails |

In every case no account was left. `prove.py` looked for tokens, mail addresses, client addresses and ids of accounts in the output. There were none.

**In a cluster,** on 2026-12-28 and by hand, with the steps before the change for users without a role: k3s v1.34.13 with the rendered
tenancy of both services, the class `gateway-check` in their `egress`, and the admission policies of test in the mode `Deny`. The Services
of the gateway and of the mail catcher led to the stack above.

| Job | Result |
| --- | --- |
| In `user-service-test` and in `api-gateway-test` | Admitted, every step of that version passes, about 60 seconds |
| Without the class in the tenant, as the tenants are today | Fails after 67 seconds: `health without a login (0)` |
| Without the rule `ingress-gateway-check` of the gateway | Fails after 68 seconds in the same way |

Not proven: the run in the real test cluster, and that Argo CD stops the release there.
