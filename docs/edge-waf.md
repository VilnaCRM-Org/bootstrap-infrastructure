# Web application firewall of the edge

Story S36.7 (issue 689). `components/edge-waf` runs [Coraza](https://github.com/corazawaf/coraza) with the
[OWASP Core Rule Set](https://github.com/coreruleset/coreruleset), both Apache-2.0, for every host behind Traefik: the website, the
CRM and the API gateway. **It is off in test and prod, and its image is not published yet.** It starts in detection mode: its rules
write what they would refuse and refuse nothing. Two limits of size and number do refuse ([below](#when-it-cannot-answer)). The rules of Cloudflare and of the gateway stay; this is a second look, not a replacement.

## How it works

```text
visitor -> Cloudflare -> cloudflared -> Traefik (web, websecure, load) -> route -> service
                                          |  ^ 200, or 403 in the mode block
                                          v  |
                      Traefik's own entry point 127.0.0.1:8002 -> edge-waf
                                          '-> no answer or an error: 200
```

- The middleware `waf@file` belongs to the entry points, so no route can leave it out. It sends a copy of the request with its body
  to the firewall and waits for the answer. The request itself goes on unchanged.
- The way through the loopback entry point is there for one reason: there Traefik turns every answer but a clear 403 into a yes. The
  port listens on 127.0.0.1 of the pod.
- Traefik must hold each body in memory for this. So for each router at most 50 requests of one address, and
  100 in all, are in flight in a pod, and Traefik gets a memory limit of 512 MiB instead of 256. Traefik counts for each router alone,
  and each rule of a route is at least one router. **The proof has 16 routers. Repeat it with more before the edge has more.**
- The firewall may reach nothing, has no token, writes no file, and only Traefik may reach it (ED013).
- Paranoia level 1 and a threshold of 5, the defaults of the rule set. Rules for responses do not run.

**Why a program of our own.** Traefik has no firewall. A plugin loads third-party code into Traefik itself, where an error stops all
hosts. The ready image of the project writes the address, the path and the matched text of a visitor to its log, and that cannot be
turned off for each part. Our program is a small HTTP handler around the library.

## When it cannot answer

A firewall that is down does not take the website down: the request passes, in both modes. The price is that it can be passed by.

| What happens | Effect on the visitor |
| --- | --- |
| Stopped, no pod ready, or an error of the engine | None |
| Hangs | One second more for each request |
| Two requests are inspected already | Waits up to 0.3 seconds for a place, then passes. Counted as `skipped` |
| **One request that takes the rules more than a second** | **Passes, also in the mode `block`.** Counted as `late` |
| Headers clearly longer than 128 KiB | Passes without a look and is not counted. Cloudflare allows no more than 128 KiB |

**So a patient attacker can get past it, and cheaply.** An injection beside about 45 KB of quotes and angle brackets, in a body, a cookie or another
header, takes more than a second on the test machine; on a slower server less is enough. And one 60 KB cookie a second from one address
keeps the places busy: 27 of 40 attacks of somebody else then passed in the mode `block`, and others waited 0.3 seconds. The firewall
stops the usual scanner, not somebody who knows it. The services must check their input as if it was not there. Growing `skipped` or
`late` numbers are a sign of such an attack.

Two limits do refuse a request, and exist only while the firewall is on:

| What happens | Effect on the visitor |
| --- | --- |
| Body longer than 64 KiB | Traefik answers 401. No route of the gateway allows more so far. Raise the four equal limits (`_helpers.tpl`, `tests/values/waf.yaml`, `--max-body` in `waf.yaml`, the values of the environment) before a route takes an upload, and prove the memory again |
| More than 50 requests of one address in flight on one router, or 100 in all | 429. Without a limit 500 bodies at once got Traefik killed. **About 100 uploads that stall on purpose, from a few addresses, lock the others out of that route** until they end; before, Traefik had room for thousands. The rate limit of Cloudflare ([open decision](edge-and-logs.md#turn-on-the-cloudflare-rules)) is the answer to that. Open streams count too |

## What it writes

One line for a request that a rule matched, and one summary each minute, also when nothing came:

```json
{"time":"2026-12-29T10:00:00Z","event":"waf_finding","mode":"detect","host":"app.vilnacrmtest.com","method":"POST","trace_id":"0123456789abcdef-FRA","would_block":true,"blocked":false,"matches":[{"rule":942100,"severity":"critical","attack":"sqli","parts":["ARGS:variables"]}]}
{"time":"2026-12-29T10:01:00Z","event":"waf_summary","mode":"detect","inspected":310,"findings":1,"would_block":1,"blocked":0,"skipped":0,"late":0,"unlogged":0,"mean_ms":2,"slowest_ms":9}
```

- **Never in it:** a path, query, body, header value, cookie, token, address, the matched text, or a name that a visitor chose.
  `host` is one of the listeners or `other`. `parts` comes from a fixed list; anything else is only `ARGS`, `REQUEST_COOKIES` or `REQUEST_HEADERS`.
- `trace_id` is the Ray ID of Cloudflare. The access log of the edge has the same one.
- At most 120 findings a minute; the rest is counted as `unlogged`.
- The collector of the add-on `logs` stores these lines like those of any program.

## Exceptions

The headers with the address and the Ray ID, and those that Traefik sets itself, are not inspected; an exact list in `waf.go` has their names.
`internal/waf/exclusions.conf` has three exceptions. For each excluded rule a test proves that a normal request fails without it:

1. On a path that ends in `/graphql`, five rules for shell and SQL do not read the **text** of the query. All rules read the variables.
2. No rule reads a field that is named exactly like a password (`password`, or with `old`, `new`, `current` or `confirm` before it), at the top of a
   body or in the variables of a GraphQL query, also in a batch. Any other name or place is read.
3. One shell rule does not read the path below `/_next/static/`, because Next.js writes `[locale]` into file names.

The samples in `internal/waf/testdata/requests.json` are requests of the website, the CRM and the gateway, and attacks. Of 528 GraphQL
texts in the tests of the gateway 516 pass. **The other 12 are administration calls of the gateway itself** that write JSON into the
text of the query (`loadOpenapiSpec`, `validateAccess`; rule 942550). They stay as they are: these calls should use
variables, and they must not come over the public host.

A new exception needs a sample that fails without it. Never exclude a rule for a whole host.

## Cost

Measured on one machine with the memory limit of the chart (96 MiB), one CPU and the pinned Traefik:

| | Value |
| --- | --- |
| Added to a small request | about 2 to 5 ms |
| Added to a body made to be slow | 0.3 s for 16 KB, 0.9 s for 64 KB |
| Memory at rest, and most in the floods of the proof | 41 MiB, 71 % of the limit |
| Traefik in the same floods, with 16 routers | 44 % of its 512 MiB. Stronger floods reached 87 %, and 9000 stalled uploads 94 %, so there is no room for higher amounts |

A pod requests 48 MiB and 50m CPU. The higher limit of Traefik changes no request. Test has room: 155 of the 210 MB for `edge` in the [memory plan](observability.md#memory). **Prod has
none:** its two Traefik pods use the 210 already, so the owner must raise the share by about 100 MB before two firewall pods
start there. The nodes have the memory: all requests together are 33 % of prod.

## Switch on in test

Each step is a reviewed pull request, and the owner merges it.

1. **Owner:** decide how the images of `components/` are published and signed. `alert-bridge`, `github-verify` and this one wait for
   the same decision.
2. The host `api` is public, and the add-on `logs` stores lines of the namespace `edge`.
3. Pin the image under `edge` in `platform/versions.yaml`, and allow it in the [admission policies](admission-policies.md#images).
4. Merge the content of `platform/addons/edge/tests/values/waf.yaml` into `values-test.yaml`, with the real digest. Keep the
   middlewares and arguments that are there. The render and `platform_edge.py check` fail when a part is missing.
5. This restarts Traefik: follow [Restart Traefik](edge.md#restart-traefik), with no canary running.
6. Send the [probe](#probe).

## Probe

```bash
curl -s -o /dev/null -D - "https://vilnacrmtest.com/?id=1%27%20OR%20%271%27%3D%271" | grep -iE "^(HTTP|cf-ray|server)"
```

In detection mode the page answers as always. Take the value of `cf-ray` and [search the log](edge-and-logs.md#turn-on-the-log-store) for
`trace_id:"<ray>"`: one line of `edge-waf` with `"would_block":true` and `"attack":"sqli"`. A 403 in detection mode comes from Cloudflare,
which refused the probe before the edge; then the line is missing, and `?file=../../etc/passwd` is the second one to try.

Without a cluster, `make prove-edge-waf` does the same with the real Traefik and the values of the chart, in both modes, and also
stops, pauses and floods the firewall ([record](../tests/docker/edge-waf/README.md)).

## Before it blocks

**Seven whole days in detection mode in test, then seven in prod**, each with these signs. A change of the rules, the exceptions or the
version starts the seven days again.

| Sign | Must be |
| --- | --- |
| Summary line | One each minute from each pod. **A gap means that nothing was inspected**, because a failing firewall lets requests pass |
| Real use inside the seven days | Sign-up, sign-in, a changed password, the usual work in the CRM, the website in each language, the GraphQL and REST calls of the gateway, and a complete run of each e2e suite against the host. `inspected` grows with each |
| `would_block` | Zero for these. Each line is explained: an attack, a probe of ours, or a false alarm that became a sample and an exception |
| `skipped`, `late` and `unlogged` | 0, except in a load test |
| `mean_ms`, `slowest_ms` | Below 10, and below 250. A real body of many KB may take longer: look at it, and measure on the node |
| 401 and 429 of Traefik | None for normal use; the dashboard Edge shows 4xx |
| Restarts, memory | No restart, and below 80 MiB |
| Probe | Found on the first and on the last day |

Few visitors come to test, so seven quiet days alone prove little: the second row counts more than the calendar.

The owner must also accept in writing what the firewall [cannot stop](#when-it-cannot-answer), or ask for more first. Two things must be built before. The alerts for blocked requests and for "nothing was inspected" are not there yet; until then
somebody has to read the summary. And somebody must know how a blocked person reports it: a refused person sees only the word
`Forbidden`, so the Ray ID of Cloudflare in the response header is the only clue.

Then `waf.mode: block`, first in test. The probe gets 403 and `"blocked":true`. Until prod blocks, ADR-27 is not met there; the owner accepted that
[on 2026-12-28](../specs/issue-356-api-gateway-launch/coraza.md).

## Way back

| Wish | Change | Effect |
| --- | --- | --- |
| Stop blocking | `waf.mode: detect` | New firewall pods. Traefik does not restart |
| Take it out | Revert the pull request of step 4 | Traefik restarts. The render refuses leftovers. The objects `edge-waf` stay until somebody [prunes](edge.md#withdraw) them, and nothing asks them |

Both need a merge and a sync, a few minutes. There is no faster way without kubectl.

## Update

Dependabot proposes new versions of Coraza and of the rule set after 14 days. `make test-edge-waf` runs the samples. New rules mean new
false alarms: go back to `detect` in test first, for seven days.
