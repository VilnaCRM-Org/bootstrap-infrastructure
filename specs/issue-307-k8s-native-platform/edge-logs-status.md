# Edge and log stories: state and proposals

State of 2026-12-24 for S9.3, S36.7, S36.8, S36.10, S36.12, S36.13, S36.15 and S36.16. The
stories in `epics.md` and the ADRs in `architecture.md` are unchanged: a proposal below counts
only after the owner has decided it. How to turn each part on is in `docs/edge-and-logs.md`.

"Prepared" is a kind of "partly": written, tested and off, so only the switch-on is missing. The programs were tested on one machine. The rules for
Cloudflare ran only in the Pulumi mocks and in the pre-apply guard. Memory is per node; M is measured, E
is an estimate.

| Story | Criterion | State | What is there, what is missing | Memory per node |
| --- | --- | --- | --- | --- |
| S9.3 logs | line with trace id searchable | prepared | chart `charts/platform-logs`, tested in a local k3s. To turn it on, the add-on `namespaces` first needs a reviewed exception for the Pod Security level (proposal 9). System logs are not collected (proposal 10) | store 10 to 28 MiB, 156 in a burst (M), one node only |
| | Vector down: pods go on, alert | prepared | pod kept running, lines caught up, also from a rotated file; alert rule tested, but no alert reaches a person yet (`docs/observability.md`) | Vector 60 MiB, 171 in a burst (M), every node |
| S36.7 WAF | probe gets 403 and a log line | partly | the free managed rules of Cloudflare are on (S36.9); own probe rule prepared; line only in Security Events | 0 |
| | sign-up and sign-in not blocked | open | needs the backend; the own rule never reads a body | 0 |
| | ADR says why the edge inspects all hosts | met | ADR-43 and ADR-27 | 0 |
| | inside the memory budget | open | Coraza with the core rules: 77 MiB in a native program (M), more as a Traefik plugin (E); ADR-27 plans 0.35 GB in prod (E) | 77 MiB or more for each Traefik pod |
| S36.8 limits | 429 above 10000 in 5 minutes | partly | prepared as 333 in 10 seconds, blocked for 10 seconds; the Free plan has no longer window | 0 |
| | 9999 in 5 minutes not limited | partly | true when spread out; a burst above 333 in 10 seconds is limited | 0 |
| | own limit per client address | prepared | Cloudflare counts the visitor's address, not the tunnel's | 0 |
| | blocked country gets 403 and a line | partly | rule prepared; the line is only in Security Events, sampled | 0 |
| | alert for an old country database | no longer sensible | Cloudflare keeps the database | 0 |
| S36.10 edge logs | one line with host, status, trace id | prepared | access log with a fixed list of fields; the ray id is the trace id | 0 seen (M) |
| | blocked request with rule and country | partly | in Security Events, sampled, at most 31 days; no line in the store | 0 |
| | per-host 5xx and blocked counters | partly | 5xx metrics exist (S9.1); blocked only at Cloudflare | 0 |
| S36.12 cache | plan shows cache rules, no AWS | prepared | `edgeCdn` with mode `cloudflare` | 0 |
| | `none` plans nothing | met | tested | 0 |
| | record change rehearsed | partly | steps and way back are in `docs/website-launch.md` and `docs/crm-launch.md`; the prod run is not recorded yet | 0 |
| | cached file served while the origin is down | open | only a drill in the test zone can show it | 0 |
| | degraded page documented for HTML | prepared | what a visitor sees and the drill are in `docs/edge-and-logs.md` | 0 |
| | short edge time for HTML | no longer sensible | the shortest time of the Free plan is 2 hours, longer than a canary | 0 |
| S36.13 buckets | delete denied inside the period | partly | locks of 400 and 30 days in code since S1.5. They stop every token for objects, but a holder of the account-wide R2 admin token can remove a lock, so "including an administrator" cannot be met on R2; the delete attempt is an owner step in prod (`docs/r2-buckets.md`), because the test stack has no locked bucket | 0 |
| | plan shows period and token scope | partly | period yes; the token is made by hand | 0 |
| | shorter period fails the check | met | the pre-apply guard allows only the exact period | 0 |
| S36.15 archive | each kind in the bucket, counts equal | partly | edge and audit prepared, 500 of 500 and 467 of 467 lines against a local S3 server; gateway and auth lines come with those programs | inside Vector |
| | bucket away: queue on disk, alert | prepared | 2000 of 2000 lines after an outage and a restart; alert tested | 0; up to 512 MiB of disk |
| | line from a year ago can be found | prepared | runbook tried with made-up lines | 0 |
| S36.16 audit | secret read gives a line | prepared | tried in k3s v1.34.13; in the bucket only after S36.15 is on | 0 seen (M) |
| | first boot twice: no change | prepared | the user data holds the whole policy file and no time or random value, so a second run writes the same; not tried on a node | 0 |
| | too much volume fails the check | prepared | files are capped at 250 MB; alert at 40 MB an hour | 0 |

Turned on in prod with three servers, the logs request 288 MiB in the whole cluster (3 x 64 for
Vector, 96 for the store) and may use up to 1 GiB. In test with one server it is 160 MiB and up
to 512 MiB.

## Proposals for the owner

1. **S36.7: no Coraza now.** Keep the free managed rules and add the own probe rule. Look at
   Coraza again when the first backend that takes input is served, because then an exact rule
   set and the sign-in test set mean something. This changes ADR-27.
2. **S36.8: Cloudflare instead of a plugin and a country database.** 333 requests in 10 seconds
   is the same rate as 10000 in 5 minutes. It is stricter for a burst and milder afterwards,
   because the block lasts 10 seconds. It drops the DB-IP licence, the update job and its alert.
3. **S36.10: block lines stay at Cloudflare.** The alternative, Logpush, costs money.
4. **S36.12: no rule for HTML.** Brotli and IPv6 need no resource: Cloudflare has both on.
5. **S36.13: one bucket and a token for one bucket.** Cloudflare has no write-only token. With
   the lock, a token for `log-archive` only can add and read, and cannot change or delete. The
   400-day bucket also covers the 365 days of the access lines, so no second bucket.
6. **S36.13: accept that an administrator can remove a lock** (risk R1 in `docs/r2-buckets.md`), or
   change the text of the criterion.
7. **S36.13: a lifecycle rule that deletes archive lines after 401 days.** Today nothing deletes
   them, so they would stay for ever and cost money above the free 10 GB of the account.
8. **S36.16: metadata level for reads and changes of Secrets.** The text of the story asks for
   request level, which would write passwords into a locked bucket.
9. **S9.3: one namespace with the Pod Security level `privileged`.** The collector reads
   directories of the node, and every lower level refuses that. The pod runs as root without a
   capability and without a token for the API.
10. **S9.3: no system logs for now.** The architecture names the logs of k3s and of the node. They
   are in journald, which needs a further directory of the node, and nothing has asked for them.
   The audit log covers who changed what.
