# Lists for the owner: progress, issues to close, stories to drop

Written by `scripts/story_register.py write` from `story-register.json`, state of
2026-12-27. Change the register, not this page.

## Progress

A share counts stories, not days of work. Dropped stories are left out of it.

| Epic | Stories | Done | Merged, with a rest | In an open pull request | Not started | Dropped | Done | At least partly on main |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E0 | 12 | 1 | 10 | 0 | 1 | 1 | 8 % | 91 % |
| E1 | 14 | 5 | 9 | 0 | 0 | 0 | 35 % | 100 % |
| E2 | 11 | 0 | 8 | 0 | 3 | 0 | 0 % | 72 % |
| E3 | 4 | 0 | 4 | 0 | 0 | 8 | 0 % | 100 % |
| E4 | 11 | 4 | 7 | 0 | 0 | 0 | 36 % | 100 % |
| E5 | 6 | 0 | 6 | 0 | 0 | 0 | 0 % | 100 % |
| E6 | 8 | 4 | 4 | 0 | 0 | 0 | 50 % | 100 % |
| E7 | 13 | 6 | 7 | 0 | 0 | 0 | 46 % | 100 % |
| E8 | 11 | 4 | 7 | 0 | 0 | 0 | 36 % | 100 % |
| E9 | 11 | 2 | 9 | 0 | 0 | 1 | 18 % | 100 % |
| E10 | 5 | 0 | 5 | 0 | 0 | 0 | 0 % | 100 % |
| E11 | 5 | 0 | 5 | 0 | 0 | 4 | 0 % | 100 % |
| E12 | 12 | 9 | 1 | 0 | 2 | 0 | 75 % | 83 % |
| E13 | 7 | 4 | 3 | 0 | 0 | 0 | 57 % | 100 % |
| E14 | 17 | 7 | 10 | 0 | 0 | 1 | 41 % | 100 % |
| E15 | 8 | 1 | 6 | 0 | 1 | 1 | 12 % | 87 % |
| E16 | 17 | 1 | 14 | 0 | 2 | 1 | 5 % | 88 % |
| E17 | 10 | 0 | 4 | 0 | 6 | 0 | 0 % | 40 % |
| E18 | 11 | 1 | 9 | 0 | 1 | 1 | 9 % | 90 % |
| E19 | 14 | 7 | 7 | 0 | 0 | 0 | 50 % | 100 % |
| E20 | 4 | 1 | 3 | 0 | 0 | 0 | 25 % | 100 % |
| E21 | 6 | 2 | 4 | 0 | 0 | 0 | 33 % | 100 % |
| E22 | 4 | 1 | 3 | 0 | 0 | 0 | 25 % | 100 % |
| E23 | 6 | 2 | 4 | 0 | 0 | 0 | 33 % | 100 % |
| E24 | 5 | 0 | 3 | 0 | 2 | 0 | 0 % | 60 % |
| E25 | 6 | 1 | 5 | 0 | 0 | 0 | 16 % | 100 % |
| E26 | 4 | 2 | 1 | 0 | 1 | 1 | 50 % | 75 % |
| E27 | 5 | 0 | 5 | 0 | 0 | 0 | 0 % | 100 % |
| E28 | 5 | 0 | 4 | 0 | 1 | 0 | 0 % | 80 % |
| E29 | 8 | 1 | 6 | 0 | 1 | 0 | 12 % | 87 % |
| E30 | 4 | 2 | 1 | 0 | 1 | 2 | 50 % | 75 % |
| E31 | 5 | 0 | 5 | 0 | 0 | 0 | 0 % | 100 % |
| E32 | 5 | 3 | 1 | 0 | 1 | 1 | 60 % | 80 % |
| E33 | 11 | 6 | 4 | 0 | 1 | 1 | 54 % | 90 % |
| E34 | 4 | 3 | 1 | 0 | 0 | 0 | 75 % | 100 % |
| E35 | 0 | 0 | 0 | 0 | 0 | 4 | - | - |
| E36 | 42 | 4 | 37 | 0 | 1 | 2 | 9 % | 97 % |
| E37 | 21 | 0 | 19 | 0 | 2 | 1 | 0 % | 90 % |
| E38 | 12 | 1 | 10 | 0 | 1 | 0 | 8 % | 91 % |
| E39 | 14 | 2 | 10 | 0 | 2 | 0 | 14 % | 85 % |
| M-WEB | 61 | 32 | 29 | 0 | 0 | 0 | 52 % | 100 % |
| All | 378 | 87 | 261 | 0 | 30 | 30 | 23 % | 92 % |

## Issues that can be closed (12)

Every criterion is met on `main`, or a recorded decision moved or changed it.
`uv run python scripts/story_register.py close` prints the commands and
closes nothing. With `--run` and the names of the stories, or `all`, it
closes them.

| Story | Issue | Title | Evidence |
| --- | --- | --- | --- |
| S1.1 | [#382](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/382) | Pulumi project `pulumi/clusters` skeleton | pulumi/clusters has the stacks main and rehearsal with exact provider pins and a pin guard (#782); unit tests run at 100% branch coverage. |
| S23.2 | [#607](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/607) | Denial, provision and flag evaluation tests | PR #903 merged the denial test in platform-ci.yml. The flag test is there too, and PR #960 added the kafka-provision test. |
| S26.4 | [#626](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/626) | Envoy Gateway matrix | Closed as not needed by its own second criterion: both earlier candidates passed every blocking criterion (ADR-52, p0-records.md). |
| S33.9 | [#671](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/671) | No session state under the Pooler | make pooler-safety refuses SET and advisory locks; the suite passed 742 of 742 through PgBouncer in a second run, after 734 of 736 in the first (gate-runs.md), and runs on a schedule. |
| S34.3 | [#677](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/677) | Citus CI guard | The workflow citus-guard.yml distributes the migrated tables on Citus with PostgreSQL 18 and proves that broken tables fail. |
| S35.1 | [#679](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/679) | Roadmap brief and acceptance | The owner moved it out of this migration on 2026-12-27 (owner-decisions.md). It goes on as a feature of core-service in core-service#400. |
| S35.2 | [#680](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/680) | JSONB attributes, field definitions and indexes | The owner moved it out of this migration on 2026-12-27 (owner-decisions.md). It goes on as a feature of core-service in core-service#400. |
| S35.3 | [#681](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/681) | `AttributeFilter` and `AttributeOrderFilter` | The owner moved it out of this migration on 2026-12-27 (owner-decisions.md). It goes on as a feature of core-service in core-service#400. |
| S35.4 | [#682](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/682) | Performance and shard checks | The owner moved it out of this migration on 2026-12-27 (owner-decisions.md). It goes on as a feature of core-service in core-service#400. |
| S36.33 | [#715](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/715) | Pulumi runner image moves to GHCR | The owner dropped it on 2026-12-27 (owner-decisions.md): it exists only to remove ECR, and the AWS accounts are gone. |
| S36.41 | [#723](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/723) | Reviewer gate on prod promotion | The owner dropped it on 2026-12-27 (owner-decisions.md): promotion stays automatic; the soak, the canary and the watch of prod stay. |
| S37.14 | [#740](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/740) | Version-level A/B for the frontends (cookie-keyed canary route) | The owner dropped it on 2026-12-27 (owner-decisions.md): experiments with flags cover the need of the frontends. |

## Stories proposed for a drop

Nothing is dropped until the owner says so. After a yes, write the
decision and its date into `evidence`, empty `missing` and `proposeDrop`, and
write the pages again. `close` then lists the issue.

### The whole story (6)

Set the state to `dropped` and link the decision in `dropRecords` of
`phase-gates.json`. A row of the parity matrix that then rests on a dropped
story needs the same link in `parityExceptions`.

| Story | Issue | Title | Reason |
| --- | --- | --- | --- |
| S0.5 | [#373](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/373) | Merge the MERGE-FIRST pull requests one at a time | The old list of 12 is void: the platform pull requests were closed unmerged and website-infrastructure#126 has no use. What can be merged now is in clean-up-list.md. Merge php-service-template#211 and ui-toolkit#220 first: they move the App key that must go by 2026-12-31. |
| S26.2 | [#624](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/624) | agentgateway matrix: SSE, rate limit, arm64, conformance | Traefik is the edge (ADR-52) and serves prod, so results for agentgateway change nothing. ADR-52 asks for four tests on Traefik: the stream stays in S26.3, and p0-records.md proposes what to do with the other three. Matrix row PM-95 then needs an exception. |
| S28.2 | [#634](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/634) | PHP OpenFeature provider | user-service is in Rust now, so a PHP provider for it has no subject. S15.5 still asks for flags in core-service, which is in PHP: widen that story. |
| S32.5 | [#661](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/661) | Export, import and dual-read tooling | No live data exists and every database starts empty (owner decision 2026-12-12, ADR-47). docs/security-blockers.md recommends to close it after the seed-data criterion is dropped. The third criterion, a run on seed data, needs an explicit yes of the owner. |
| S33.11 | [#673](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/673) | Export tool and dual-read verifier | No live data exists (owner decision 2026-12-12, ADR-47), and user-service is in Rust with sqlx since user-service#622, so there is no old store to read. The third criterion, a run on seed data, needs an explicit yes of the owner. |
| S36.20 | [#702](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/702) | Frontend pull-request previews in test | e36-test-gates-status.md proposes it: previews need unsigned images, a wildcard host and looser tree checks on one small test server. Reviewers lose the preview link; it names a static export on its own host as a cheaper way, which has no story yet. Matrix rows PM-158 and PM-159 then need an exception. |

### Only the rest of it (6)

The main part is merged. Set the state to `done`.

| Story | Issue | Title | Reason |
| --- | --- | --- | --- |
| S14.2 | [#514](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/514) | Idempotent consumers (#531) | Only the rest: the static check was for PHP handlers. In Rust the claim stands before every handler, so the owner can drop that criterion and close the story. |
| S16.6 | [#545](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/545) | Certificate mount and reload on renewal verified | Only if the owner accepts ADR 0040 of api-gateway-service (still proposed): the gateway then has no certificate to renew. It also means that tokens and cookies travel unencrypted inside the cluster, from the tunnel to the pod. |
| S21.3 | [#598](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/598) | Guarded conditional update, OAuth adapters and custom types | The rest is void: user-service is in Rust with sqlx since user-service#622, so there are no ORM types and no League OAuth adapters. The guarded update is done in Rust. |
| S33.1 | [#663](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/663) | Behaviour-pinning tests before the move | Void as written: user-service is in Rust with sqlx since user-service#622, so there is no Doctrine code to move. The kept feature files protect the behaviour. |
| S33.5 | [#667](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/667) | League OAuth persistence adapters ported | Void as written: user-service is in Rust with sqlx since user-service#622, so there is no Doctrine code to move. The two behaviours of the criteria are tested in Rust. |
| S37.9 | [#735](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/735) | Optional GET-only mirroring for static frontends (capability check) | The Gateway API plugin ignores `setMirrorRoute`, so a chart that uses it looks right and does nothing. The smoke test and deployed-verify.yml ask the canary before the first visitor. |

## Closed on GitHub, but not finished (2)

Open these issues again, or decide about the rest.

| Story | Issue | Title | Missing |
| --- | --- | --- | --- |
| S38.3 | [#751](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/751) | Cloudflare Tunnel, Access and the host-level admin tunnel | Stop of one connector (owner step 16) and the VNC break-glass drill (step 15); issue 751 is closed already. |
| S38.5 | [#753](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/753) | Shared-cluster isolation: quotas, priority and NetworkPolicy | No test shows that test pods go first when memory runs out, and docs/platform-tenancy.md names a case where they do not. An owner line or a test settles it. |
