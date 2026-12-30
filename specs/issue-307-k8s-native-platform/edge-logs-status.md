# Edge and log stories: state and proposals

State of 2026-12-27 for S9.3, S36.7, S36.8, S36.10, S36.12, S36.13, S36.15, S36.16 and S36.43.
The stories in `epics.md` and the ADRs in `architecture.md` are unchanged: a proposal below counts
only after the owner has decided it. How to turn each part on is in `docs/edge-and-logs.md`.

"Prepared" is a kind of "partly": written, tested and off, so only the switch-on is missing.
The programs were tested on one machine. The rules for Cloudflare ran only in the Pulumi mocks
and in the pre-apply guard. Memory is per node; M is measured, E is an estimate.

| Story | Criterion | State | What is there, what is missing | Memory per node |
| --- | --- | --- | --- | --- |
| S9.3 logs | line with trace id searchable | on, not yet seen to work | add-on `platform/addons/logs`, on in test and prod, tested in a local k3s. The owner approved the Pod Security level on 2026-12-28 (proposal 9). Not seen on the cluster of test yet. System logs are not collected (proposal 10) | store 10 to 28 MiB, 156 in a burst (M), one node only |
| | from the text of the story: the store takes the push of the API gateway | partly | the owner decided against the push. Network rule `gateway.enabled` for the reading of `iam-control`, on in test and refused in prod; a query of its form worked with the store (M). Needs changes in api-gateway-service (`docs/edge-and-logs.md`, "Let the API gateway read") | not measured under its load |
| | Vector down: pods go on, alert | prepared | pod kept running, lines caught up, also from a rotated file; alert rule tested, but no alert reaches a person yet (`docs/observability.md`) | Vector 60 MiB, 171 in a burst (M), every node |
| S36.7 WAF | probe gets 403 and a log line | partly | the free managed rules of Cloudflare are on (S36.9). Coraza is prepared in detection mode (`docs/edge-waf.md`); `make prove-edge-waf` shows the line, and the 403 in blocking mode | 0 |
| | sign-up and sign-in not blocked | partly | a set of addresses of visitors, sign-in and sign-up passes the own rule in a unit test, and the rule never reads a body; the samples of Coraza have both and pass; the run of the e2e suite needs the backend | 0 |
| | ADR says why the edge inspects all hosts, and that the gateway rules stay | partly | ADR-43 and ADR-27 say the first; no ADR says the second (proposal 1) | 0 |
| | inside the memory budget | partly | fits in test; prod needs about 100 MB more for the share of `edge` before the switch-on | 41 MiB, 70 in a flood (M), for each pod; requests 48 |
| S36.8 limits | 429 above 10000 in 5 minutes | partly | prepared as 333 in 10 seconds, blocked for 10 seconds; the Free plan has no longer window | 0 |
| | 9999 in 5 minutes not limited | partly | true when spread out (333.3 in 10 seconds just touches the limit); a burst above 333 in 10 seconds is limited | 0 |
| | own limit per client address | prepared | Cloudflare counts the visitor's address, not the tunnel's | 0 |
| | blocked country gets 403 and a line | partly | Russia, on in both stack files, works after the apply (`docs/edge-and-logs.md`); until S36.10 the line is only in the dashboard | 0 |
| | alert for an old country database | no longer sensible | Cloudflare keeps the database | 0 |
| S36.10 edge logs | one line with host, status, trace id | prepared | access log with a fixed list of fields; the ray id is the trace id | 0 seen (M) |
| | blocked request with rule and country | prepared | one pod reads the events from the free analytics API of Cloudflare; ran in a local k3s against a stand-in, and in a load run each of 7000 events came once, also after an outage. Needs a token right (below) | 56 to 64 MiB (M), one node only |
| | per-host 5xx and blocked counters | prepared | 5xx metrics exist (S9.1); blocked and rate-limited requests by host, action and source from the same pod | in that pod |
| S36.12 cache | plan shows cache rules, no AWS | prepared | `edgeCdn` with mode `cloudflare` | 0 |
| | `none` plans nothing | met | tested | 0 |
| | record change rehearsed | partly | steps and way back are in `docs/website-launch.md` and `docs/crm-launch.md`; the prod run is not recorded yet | 0 |
| | cached file served while the origin is down | open | only a drill in the test zone can show it | 0 |
| | degraded page documented for HTML | prepared | what a visitor sees and the drill are in `docs/edge-and-logs.md` | 0 |
| | short edge time for HTML | no longer sensible | the shortest time of the Free plan is 2 hours, longer than a canary | 0 |
| S36.13 buckets | delete denied inside the period | partly | locks of 400 and 30 days in code since S1.5. They stop every token for objects, but a holder of the account-wide R2 admin token can remove a lock, so "including an administrator" cannot be met on R2; the delete attempt is an owner step in prod (`docs/r2-buckets.md`), because the test stack has no locked bucket | 0 |
| | plan shows period and token scope | partly | period yes; the token is made by hand | 0 |
| | shorter period fails the check | met | the pre-apply guard allows only the exact period | 0 |
| S36.15 archive | each kind in the bucket, counts equal | partly | edge, block, gateway, auth and audit prepared; 500 of 500 edge and 927 of 927 audit lines against a local S3 server. user-service still has to write its lines (S14.18) by the contract in `docs/edge-and-logs.md`. The gateway must write its decisions to its own output (S16.15, proposal 13); today it does not. Needs a token right (below) | inside Vector |
| | bucket away: queue on disk, alert | prepared | 2000 of 2000 lines after an outage and a restart; alert tested | 0; up to 512 MiB of disk |
| | line from a year ago can be found | prepared | runbook tried with made-up lines | 0 |
| S36.16 audit | secret read gives a line | prepared, with less content than the story asks (proposal 8) | tried in k3s v1.34.13; in the bucket only after S36.15 is on | 0 seen (M) |
| | first boot twice: no change | prepared | the user data holds the whole policy file and no time or random value, so a second run writes the same; not tried on a node | 0 |
| | too much volume fails the check | prepared | files are capped at 250 MB; alert at 40 MB an hour | 0 |
| S36.43 PostgreSQL | role change gives a line | part | the add-on `databases` logs it with `log_statement: ddl`; without the password only when nobody writes one into a statement ([contract](postgres-logging-contract.md), decision 11) | no difference seen (M) |
| | statement above 500 ms is logged | prepared | the add-on `databases` sets 500 ms; the route of the collector is open | 0 |

Turned on in prod with three servers, the logs request 352 MiB in the whole cluster (3 x 64 for
Vector, 96 for the store, 64 for the reader of the blocks) and may use up to 1152 MiB. In test
with one server it is 224 MiB and up to 640 MiB, and that is also the most that one node of prod
has when the store and the reader run on it. The strategy plans 0.40 GB for the logs: the
requests fit, the limits of prod are above it.

## Rights of Cloudflare tokens

Two stories need new tokens, three in total. The owner makes them by hand and seals them; no
existing token gets a new right. The names of the rights are those of the dashboard.

| Story | Token | Right | Limited to | Kept in |
| --- | --- | --- | --- | --- |
| S36.10 | `edge-blocks-reader-prod` and `edge-blocks-reader-test` | **Zone > Analytics > Read**, nothing else | the zone `vilnacrm.com`, and `vilnacrmtest.com` | SealedSecret `edge-blocks-token`, namespace `logs`, one per cluster |
| S36.15 | `log-archive-writer` | R2 **Object Read & Write**, nothing else | the bucket `log-archive` (prod only) | SealedSecret `log-archive-r2`, namespace `logs` |

- A reader token can see the full address of blocked visitors in the API. The pod does not ask
  for it.
- The writer can also read the archive, because Cloudflare has no right to write only. The lock
  keeps it from changing or deleting a line for 400 days.
- To search the archive, make a further token when it is needed: **Object Read** on `log-archive`,
  with an end date.
- S36.7, S36.8 and S36.12 need **no** new right: the two admin tokens already have Zone WAF Write
  and Cache Settings Write, and the drift tokens the matching reads (`docs/cloudflare-access.md`).

## Proposals for the owner

1. **S36.7: no Coraza before the first backend is live. Decided by the owner on 2026-12-27.** Since 2026-12-29 it is prepared and
   off (`docs/edge-waf.md`). Still open: the own probe rule (`probeBlock`), recommended as the next step after the
   country block. The free managed rules stay. Look at Coraza again when the first backend that takes input is served, because then an exact rule
   set and the sign-in test set mean something. This changes ADR-27, which should then also say
   that the rules of the gateway stay as a second layer.
2. **S36.8: Cloudflare instead of a plugin and a country database.** The country block is decided:
   on 2026-12-27 the owner chose to block Russia at Cloudflare. The rate limit is still open, and not declared: prod already has a rate limiting rule that is not ours ("Leaked credential check"), and the Free plan has one. 333 requests in 10 seconds
   is the same rate as 10000 in 5 minutes. It is stricter for a burst and milder afterwards,
   because the block lasts 10 seconds. Cloudflare counts in each data centre on
   its own. It drops the DB-IP licence, the update job and its alert.
3. **S36.10: read the blocked requests from the free analytics API** with one small pod and the
   token above. It replaces the earlier proposal to leave them in the dashboard. Logpush costs
   money. Without the token everything else still works.
4. **S36.12: no rule for HTML.** Brotli and IPv6 need no resource: Cloudflare has both on.
5. **S36.13: one bucket and a token for one bucket.** Cloudflare has no write-only token. With
   the lock, a token for `log-archive` only can add and read, and cannot change or delete. The
   400-day bucket also covers the 365 days of the access lines, so no second bucket.
6. **S36.13: accept that an administrator can remove a lock** (risk R1 in `docs/r2-buckets.md`), or
   change the text of the criterion.
7. **S36.13: a lifecycle rule that deletes archive lines after 401 days.** Today nothing deletes
   them, so they would stay for ever and cost money above the free 10 GB of the account.
8. **S36.16: less than request level.** The story asks for request level on reads of a Secret and
   on every change. The policy has metadata level for Secrets, because request level would write
   passwords into a locked bucket. It keeps the content only of changes to RBAC, network
   policies, admission rules, Argo CD projects and namespaces; other changes have who, what and
   when. Reads by nodes and service accounts, leases, events and token reviews have no line.
9. **S9.3: an own namespace `logs` with the Pod Security level `privileged`.** Approved by the owner on 2026-12-28. The architecture
   puts the logs into `observability`, which would then lose its level. The collector reads
   directories of the node, and every lower level refuses that. The pod runs as root without a
   capability and without a token for the API. The add-on `namespaces` can set the level since
   pull request 903; PT014 has a reviewed exception for `logs` only.
10. **S9.3: no system logs for now.** The architecture names the logs of k3s and of the node. They
   are in journald, which needs a further directory of the node, and nothing has asked for them.
   The audit log covers who changed what.
11. **S36.43: use the `standard` image of PostgreSQL.** Only it has pgaudit, and without
    pgaudit a role change is either not logged or logged with its password. Today it is logged, and
    [Databases](../../docs/databases.md#audit-log) forbids a password in a statement. It costs about 0.6 GB
    of disk on each node with a database.
12. **S14.18: keep only the network of the source address.** The story asks for the address, and
    the rule for our logs is that none holds a full address of a visitor.
13. **S9.3, S16.15: how the API gateway uses the store. Decided on 2026-12-26:** it does not push. It writes to
    its own output, and only `iam-control` reads: in test directly, in prod only through a small proxy with a login.
    The chart has both, and PT017 refuses the direct way in prod.
    Every other program writes to its own output.
14. **S16.15: settled by proposal 13.** The collector shortens the address of the visitor in the
    decisions of the gateway, so the gateway writes the full one, by the contract.
15. **S36.8 against S37.15: the tests are limited like everybody.** S37.15 wants no rate limit for
    requests with a QA token. A rate limit of the Free plan may look at the path only, so it cannot
    see the token. Recommended: accept the limit for the tests, because 333 requests in
    10 seconds from one address should be more than they need; it is an estimate, nobody has measured the load suite. The other way is to leave the key `rateLimit` out.
