# Gateway check: real requests through the API gateway

A Job in the test cluster signs up, signs in and asks for accounts through the API gateway, as an app does. It runs after each
release of api-gateway-service or user-service. When a step fails, the sync fails, the [release report](release-report.md) never
calls the release `healthy`, and it cannot go to prod.

**It is off.** It exists only for test: the chart refuses it in any namespace that does not end in `-test`.

The script is `charts/vilna-service/files/gateway-check.js`, in the [library chart](vilna-service-chart.md) from version 0.15.0 on,
so both services run the same one. It talks to the gateway inside the cluster, with the name of the API in the `Host` header, so it
needs no public name.

A new user has no role in the gateway, and there is no basic role at the launch (owner decision of 2026-12-29). So the gateway passes on
only the calls that user-service judges alone: the anonymous ones, among them GraphQL, and `POST /api/signout` and `POST` and `DELETE`
`/api/users/{id}/avatar`. Every other REST route answers 403; the check tries three of them. **When signed-in users get a role later, change
the step `REST routes without a role` in the same release.**

## Steps

| Step | Must be |
| --- | --- |
| `health without a login`, `version without a login` | 204 and 200 |
| `sign-up`, `confirmation mail`, `confirmation`, `sign-in` | Two new accounts with the token from the [mail catcher](backend-launch.md#the-mail-catcher): 201, a mail within 60 seconds, 200, 200 with a token |
| `own account`, `other account` | The same question over `POST /api/graphql`, as the CRM asks it: the own id, and 403 of user-service for the other account |
| `photo of the own account`, `photo of the other account` | `DELETE /api/users/{id}/avatar` 204 for the own one; `DELETE` and `POST` 403 of user-service for the other. The check never stores a photo |
| `REST routes without a role` | `GET` for the own account, `/api/users` and `/api/passkeys`: 403 of the gateway |
| `sign-out`, `old token after the sign-out` | `POST /api/signout` 204; after it the same token gets 401 over GraphQL and for the photo |
| `no login on a closed route`, `no login on a route without a role` | 401 |
| `path outside the list`, `method outside the list` | 404 for `/healthz`, which user-service would answer with 200, and for `DELETE /version.json`, which it would answer with 405 |
| `injection in a sign-in`, `injection in a path`, `path traversal`, `injection in GraphQL` | 400, 401, 403, 404 or 422; over GraphQL one of these or no such account; within 10 seconds, without a token or a text of the database |
| `preflight of the app`, `preflight of a foreign origin` | Accepted for the origin of the app; 403 without `Access-Control-Allow-Origin` for another |
| `request limit` | Sign-ins with a wrong password from one address: first 401, at last 429 |
| `request limit spares others` | At the same moment another address gets 401 and not 429, and `/api/health` 204 |
| `accounts removed` | Both accounts are deleted over GraphQL, also after a failed step. When that fails, the step fails |

- **Accounts that stay:** at most two for each attempt, and only when the removal fails or the pod is killed. An account that was never
  confirmed goes with the reaper of user-service. A confirmed one stays in test; it has no role and nobody knows its password. To find
  such accounts, look for `gateway-check-` below `example.test` in the database of test.
- **What it prints:** only the names of the steps and, for a failed one, a status or a fixed word. The log of k6 is off, because its
  warnings hold whole addresses. The accounts have random names below `example.test`, which cannot receive mail.
- **Client addresses:** each run takes new addresses from the range for documentation, `2001:db8::/32`, and sends them as
  `CF-Connecting-IP`. The gateway believes this header from every pod that may reach its port. So the limit falls on an address that
  nobody has.
- **The load of a canary** comes through the edge without an address and has a counter of its own. The check does not use it up.
- **Which limit answers 429:** the one of user-service for sign-ins, 10 in a minute for each address. It proves that the client address
  passes through the gateway, because otherwise all clients would share one counter. **The limit of the gateway itself is not reached:** it
  allows 2,000 requests in a second for each address, and a check after a release must not send so many.
  [Another test](#the-limit-of-the-gateway-itself) reaches it, by hand.

## Switch it on

In this order, each step with a pull request and the approval of its repository:

1. user-service registers its routes in the gateway of test, with the three calls above open to users without a role. Without routes the
   check ends at `health without a login`. While the three calls need a role, the steps for the photo and the sign-out fail.
2. In `platform/tenancy/tenants/`, `gateway-check` is in `egress` of user-service, and `gateway-check` and `mail` are in `egress` of
   api-gateway. Done with the merge that adds this line.
3. Each service chart moves to library chart 0.15.0 and sets this in `values-test.yaml` only:

   ```yaml
   vilna-service:
     gatewayCheck:
       enabled: true
       host: api.vilnacrmtest.com
       origin: https://app.vilnacrmtest.com
   ```

   Neither chart uses `vilna-service.all`, so each also includes `vilna-service.gatewaycheck` in a template, for the gateway with the
   values of `iam-gateway`. **Without the include, `enabled: true` does nothing,** so look at the rendered Job in the pull request.

To switch it off, set `enabled: false`. A failed release is repaired as [any other](service-release.md). The last failed Job stays for a day,
and its log names the step.

**A failed check runs again.** Argo CD tries a failed sync up to five more times, and one attempt that passes makes the release `healthy`.
So a fault that comes and goes can get through, as with every other Job after a sync. Each attempt replaces the Job and the log of the one before.

**Both releases depend on both services.** While the gateway or user-service is broken in test, no release of the other one gets
through. A release that repairs one of them works, because the check runs after it.

## The conditions before the public name

The conditions are in [Must Coraza be on](../specs/issue-356-api-gateway-launch/coraza.md#conditions). Since 2026-12-30 condition 2 and the trial
of the way back may follow the name.

| Condition | Proven by | Not proven here |
| --- | --- | --- |
| 1. The WAF of Cloudflare is active on the zone of prod | Nothing here. The check never leaves the cluster | `make edge-tls-probe HOST=vilnacrm.com WAF=1`, from outside |
| 2. A path outside the list is refused, and an injection probe is refused | `path outside the list`, `method outside the list`, `injection in a sign-in`, `injection in a path`, `path traversal`, `injection in GraphQL` | - |
| 3a. A member saw the own address in the log of the gateway | Nothing here. The check sends made-up addresses | [Prove the client address](edge.md#prove-the-client-address-of-the-gateway), by a member with a login |
| 3b. One address reached its limit | `request limit`, `request limit spares others`, for the limit of user-service | The limit of the gateway itself |
| 3c. The way back was tried: the route is taken away and the host answers 404 | Nothing here. The check never changes the gateway | By hand in test |

A condition counts as met only after a run in the test cluster. So far the check has run only on one machine, with the released images of
both services: [proof](../tests/k3d/gateway-check/README.md).

## Rights

- Network: the class `gateway-check` opens port 8080 of the gateway, and `mail` the mail catcher. The gateway of test admits only pods with
  the label of the class; the one of prod has no such rule ([tenancy](platform-tenancy.md)).
- In prod the same two classes render a policy too, because a tenant has one list for both environments. They open nothing there: the check
  renders no pod in prod, the gateway there lets nobody in with the label, and the namespace `mail` does not exist.
- A pod with this label can send any `CF-Connecting-IP`. So a service of test can choose the address that the gateway of test writes into
  its log and counts for its limits. In prod it cannot.
- No Secret, no token of a ServiceAccount and no right in the cluster.

## The limit of the gateway itself

`scripts/gateway_limit.py` shows by hand that the gateway of **test** lets one address send about 2,000 requests in a second and answers the
rest with 429. **Run it only when** `api.vilnacrmtest.com` is applied, the gateway check has passed, and no release of the gateway is running.
It needs Docker, and a login as for the [other checks by hand](cloudflare-access.md#api-gateway):

```bash
cloudflared access login --quiet https://api.vilnacrmtest.com
```

```bash
CF_ACCESS_TOKEN="$(cloudflared access token -app=https://api.vilnacrmtest.com)" uv run python scripts/gateway_limit.py https://api.vilnacrmtest.com
```

- **What it sends:** `GET /api/users` without a user, about 79,000 times in 40 seconds, at most 2,600 in a second. The gateway counts each
  request and answers 401 or 429 itself, so user-service gets none.
- **Where it can go:** only to this host. The address stands fixed in both files, every other one is refused, and it follows no redirect.
- **When it stops:** at the first answer that is neither the 401 nor the limit of the gateway, and in any case after 70 seconds.
- **Side effects:** people behind the same public address also get 429 while it runs. The gateway writes a log line for each request, and
  alerts of test can fire.

It prints the reached rate, the admitted rate, the share of 429 of the gateway, p95 and the result:

| Exit code | Meaning |
| --- | --- |
| 0 | The gateway limits this address at 1,800 to 2,200 requests in a second |
| 1 | The gateway limits at another rate or not at all, or an error stopped the run |
| 3 | Something else was the limit: Cloudflare (it answered 429 or 403 itself), the sender, or a slow way to the gateway. Or too few requests arrived to judge the limit |

A sender with a slow line cannot reach 2,000 in a second; then use a computer with a better one. The Cloudflare rule `rateLimit` of
[Edge and logs](edge-and-logs.md#turn-on-the-cloudflare-rules) is not declared. Once it is on, it answers first, and this test can no
longer reach the gateway.

**Each pod of the gateway counts alone.** Test has one pod. Prod has two, so there one address can reach up to 4,000 in a second.

**Proven on 2026-12-29** with the released gateway on Docker Compose, behind a stand-in for Cloudflare, which is
not in this repository. It has not run against the real host.
