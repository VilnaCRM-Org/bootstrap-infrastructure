# Records of the last P0 stories (S21.6, S26.2 to S26.4, S30.3, S30.5, S37.22)

State of 2026-12-25. Each part says what is proven, where the proof is, and what is missing.
Nothing here was accepted by the owner unless a line names the decision and its date.

## Edge trials: S26.2, S26.3 and S26.4

Traefik is the edge. The owner accepted it on 2026-12-22 ([ADR-52](architecture.md)), it passed
every blocking criterion in run 50618658685
([report](../issue-623-edge-harness-traefik/evidence/report.md)), and it carries the website in
prod since 2026-12-23. The trials were planned to choose an edge, and that choice is made.

| Story | Proposal | Why |
| --- | --- | --- |
| S26.2 agentgateway | Drop | It passed the blocking criteria too, but its other results would change nothing. If Traefik ever has to go, the harness is still there |
| S26.4 Envoy Gateway | Close as not needed. This needs no decision | Its own second criterion: an earlier candidate passed. Two did |
| S26.3 Traefik | Keep, one test left | ADR-52 asks for four tests on Traefik before the P1 exit. Three of them can go, see below |

ADR-52 names four tests. The proposal needs a short amendment of ADR-52, which only the owner
decides:

| Test of ADR-52 | Proposal | Why |
| --- | --- | --- |
| A stream that stays open (SSE) | **Test it** | No run covers it, and the notifications depend on it. Cloudflare and Traefik each have their own idle limit |
| Rate limit in the edge | Leave to S36.8 | The limit is prepared at Cloudflare instead, in open pull request 925. Its test is in that guide |
| Images for arm64 | Leave to S24.1 | All our servers are amd64. It matters only for a client with arm64 |
| Gateway API conformance | Drop | The harness and the end-to-end test cover the features that we use: hosts, weights, filters and refused routes |

The test that is left, before the first backend with a stream (S17.7, S16.11) goes to prod:

1. Open a stream through the real tunnel and Traefik in test, with a heartbeat every 15 seconds.
   It stays open for at least 10 minutes.
2. Repeat it with the heartbeat off. Note after how many seconds it is cut, and by whom.
3. Repeat step 1 while one Traefik pod restarts. The client connects again and misses no event.

Two more open points of the edge belong to other stories: the proof that Cloudflare replaces a
`CF-Connecting-IP` that a client sends (S3.1, S16.11), and the errors just after a weight change
(open point 4 of ADR-52).

## ORM spike: S21.6

The spike had to show, before the move, that both PHP services can leave MongoDB for PostgreSQL
19 with Doctrine ORM. The move is over: core-service uses Doctrine ORM since
[core-service#436](https://github.com/VilnaCRM-Org/core-service/pull/436), and user-service was
written anew in Rust with sqlx in
[user-service#622](https://github.com/VilnaCRM-Org/user-service/pull/622). So this record lists
results of the real code, not of a spike.

| Case | Result | Proof |
| --- | --- | --- |
| Partial unique index on the e-mail address (S21.2) | Works | user-service, `crates/identity/user/infrastructure/tests/integration/users.rs` |
| Expired rows go, live rows stay (S21.2) | Works | user-service, `reaper.rs` in the same folder |
| Two writers with one guard, one wins (S21.3) | Works, with eight writers | user-service, `refresh_tokens.rs` in the same folder |
| UUID and list types through the ORM, OAuth adapters (S21.3) | Void | user-service has no ORM any more |
| 1000 rows by cursor, a bad cursor answers 400 (S21.4) | Works | core-service, `tests/Integration/CustomerLargeCollectionTest.php` and `CustomerMalformedCursorTest.php` |
| Suites through PgBouncer in transaction mode (S21.5) | user-service passed 742 of 742 in a second run; in the first, 2 of 736 failed, and the record calls that transient. core-service has the target, but no recorded run | user-service, `specs/621-rust-rewrite/evidence/gate-runs.md` |
| A login of one service is refused by the database of another (S21.5) | Works in k3d, not on main | [pull request 905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905), spike record |
| Migrations go past the Pooler (S21.5) | To be shown with the first backend in test | S14.13, S15.8 |

Estimates: they were asked for so that the owner could decide on scope and time before the moves
E32 and E33. Both are on `main` of their repositories, so there is nothing left to estimate. The
effort was not measured, so the comparison with the planned 16 and 43 days cannot be made. Because
no live store exists, S32.5 and S33.11 (export, import, comparison) can go; see
[the lists for the owner](owner-lists.md).

Missing: the owner accepts this record in place of the spike report.

## Every service starts empty: S30.3

The owner decided on 2026-12-12 that no data of the AWS time exists or is moved (ADR-47;
"Every service starts empty" in [the M-WEB record](../../docs/m-web-record.md)).

| Service | Starts |
| --- | --- |
| user-service | Empty |
| core-service | Empty |
| api-gateway-service | Empty |
| notification-service | Empty |
| website, crm | They have no store, only static files |

Missing:

- A check that fails when a service later claims data to restore. The readiness check of the story
  does not exist. Proposal: drop this criterion, because every restore now starts from a backup
  that the platform itself wrote.
- Keep or drop of the load test scripts for AWS, `tests/Load/aws-execute-load-tests.sh` and the
  files next to it. They are still in php-service-template, core-service and rust-service-template; user-service has
  removed them. Proposal: drop, because they start AWS servers and the accounts are gone.

## Memory of the platform: S30.5

**No measurement over 24 hours exists.** These figures are known today:

| Figure | Value | Kind |
| --- | --- | --- |
| Plan for the whole platform | 17.5 GB steady, 21 GB at peak, on three nodes with 24 GB each | Plan (R27 in [the architecture](architecture.md)) |
| Sum of the memory requests | Calculated by `scripts/platform_budget.py` in open [pull request 924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924) | Requests, not usage |
| One PostgreSQL connection | 2.5 MB | Measured in k3d, pull request 905 |
| PostgreSQL operator, backup plugin, Pooler, idle | 24 to 32 MB, 18 to 26 MB, 21 to 41 MB | Measured in k3d, pull request 905 |
| CPU steal, time of an fsync | None | Missing |

A scratch node is not needed any more: the same add-ons run in test and prod, with metrics since
2026-12-23. PostgreSQL, Kafka and the flags are still off, so a measurement now covers only a part.

1. Now, on test and prod: the working set of each namespace over 24 hours, from the metrics store.
2. Again after the data services are on, before the P1 exit (S0.9 needs these figures for the cost
   check).
3. In both runs also the CPU steal of each node and the time of an fsync on its disk (S38.11).

Reading the metrics needs access to the clusters, which sessions do not have. A person runs the
queries, or a scheduled workflow writes the figures into an issue.

## Owner principles in the service repositories: S37.22

The texts of the eight issues and their order are ready in `adoption-issues.md` of open
[pull request 927](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/927). None is
opened. This list only says who has to record the principles; `phase-gates.json` holds the links,
and the P2 gate names every repository without one.

1. website
2. crm
3. rust-service-template
4. php-service-template
5. user-service
6. api-gateway-service
7. core-service
8. notification-service, only by the session that owns it, after S17.1

Expected of each frontend: static pages, one routing source, assets compressed before the release,
caching, HTTP/3, a budget for the critical path, performance targets that only rise, and Web Vitals
of real users.
