# Must Coraza be on for the host `api` before its public name?

- **Status: accepted by the owner on 2026-12-28,** under the four conditions below. Story S36.7, work package 4 of the [plan](plan.md).
- **Decision: no.** The public name of `api` does not wait for Coraza, under the conditions below. S36.7 follows directly after it.

## Why it is a question

- ADR-27 asks for Coraza with the OWASP Core Rule Set in blocking mode on every HTTP host. Prod serves the website and the CRM without it today.
- On 2026-12-27 the owner moved S36.7: "it waits until the first backend is live". The gateway and user-service are that first
  backend. The sentence can mean "before the public name" or "right after it".

## What protects the host without Coraza

| Layer | What it does | State |
| --- | --- | --- |
| Cloudflare Free Managed Ruleset | Blocks widespread known attacks, for all hosts of the zone | On for both zones in code ([edge TLS](../../docs/cloudflare-edge-tls.md)). It is much smaller than the Core Rule Set |
| Country block | Blocks the countries the owner chose | On in both stacks |
| Gateway | Passes on only the paths and methods of a reviewed list; its own request rules and limits per address | Switched on in test behind the login, and in prod under its public name. Condition 2 shows the closed paths. Condition 3 shows a limit of user-service; the one of the gateway is 2,000 requests a second for each address and is not reached there |
| user-service | Checks every input itself | Runs behind it |
| Test | Only the team reaches the host | On in the stack of test. Prod has no login |

**What is missing without it:** a second look at request bodies and parameters (injection, path traversal) that does not depend on the
code of the gateway, and its log lines.

## Options

| | For | Against |
| --- | --- | --- |
| **A. Name first, Coraza next (chosen)** | No new component between the first visitor and the first API. One change at a time | A mistake in the gateway or in user-service has only the small rule set of Cloudflare in front of it |
| B. Coraza in blocking mode first | Meets ADR-27 | Traefik has no built-in WAF. It needs a third-party plugin or a proxy of our own, both untested here (ADR-52, open point 3). S36.7 asks for 5 days of work and 7 days in detection mode. It then sits in front of the website and the CRM too, and an error there stops all hosts |
| C. Coraza in detection mode first | Shows false alarms early | Blocks nothing, so the name is not safer, and it costs the same work |

About 77 MiB of memory for each edge pod is an earlier estimate and was not measured. Prod has two edge pods.

## Conditions

The first three must be seen before the public name, the last one directly after:

1. `edge-waf-managed` is active on the zone of prod: `make edge-tls-probe HOST=vilnacrm.com WAF=1` passes.
2. The gateway refuses a path outside its reviewed list, and an injection probe against a real path in test does not reach
   user-service or is refused by it. Package 1 names the test.
3. In test, a member saw the own address in the log of the gateway, one address reached its limit, and the way back was tried:
   the route of the gateway is taken away and the host answers 404.
4. In prod, the client address is proven from outside at once ([steps](../../docs/edge.md#prove-the-client-address-of-the-gateway)). If the proof fails, the route is taken away.

The [gateway check](../../docs/gateway-check.md#the-conditions-before-the-public-name) proves condition 2 and one part of
condition 3 once it has run in test, and names what proves the rest.

### Proposed on 2026-12-29, waits for the owner

**Nothing here is accepted yet. Until the owner answers, the four conditions above hold as they are.** The owner chose to open the name before
user-service works, as the migration session reports. Then the gateway has [no routes](../../docs/backend-launch.md#the-name-before-the-routes) and
answers 404 to everything. For that time only:

| # | Proposal | Why |
| --- | --- | --- |
| P1 | Condition 2, and the limit that one address reaches in condition 3, may follow after the name, but before the routes | Without a route nothing reaches user-service, and no limit can be reached |
| P2 | Whether the own address in the log of test and the trial of the way back may also follow after the name is asked separately | Without them the first proof and the first closing happen in prod |
| P3 | The way back is to [close the host at the edge](../../docs/edge.md#close-the-host-api), in the conditions 3 and 4 | The route cannot be taken away: the chart always renders it, and Argo CD puts it back |
| P4 | **The owner accepts that requests without a matching route have no limit in the gateway.** Traefik and the tunnel are shared with the website and the CRM, so a flood on `api` can slow both | The limits of the gateway start after a route matched. The way back closes the host, but the requests still reach the tunnel and Traefik |
| P5 | The limit of the gateway itself, 2,000 requests a second for each address, is shown in test with `scripts/gateway_limit.py`, before the routes | The limit that the gateway check reaches is the one of user-service |

Then S36.7 starts with the way of loading Coraza in k3d, runs in detection mode in test for 7 days, and blocks after that. Until it blocks,
ADR-27 is not met for any host. The owner accepted this deviation on 2026-12-28.

## Owner decisions of 2026-12-28

- The public name of `api` in prod may open before Coraza blocks, under these four conditions. This is not yet the yes to switch
  the name on: that is the merge and the approved apply.
- `api` may be down while test stands in for a lost prod site ([Site loss](../../docs/runbooks/site-loss.md)), because test has other data.
