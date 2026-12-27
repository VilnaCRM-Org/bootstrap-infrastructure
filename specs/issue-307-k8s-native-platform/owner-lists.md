# Lists for the owner: progress, issues to close, stories to drop

Written by `scripts/story_register.py write` from `story-register.json`, state of
2026-12-26. Change the register, not this page.

## Progress

A share counts stories, not days of work. Dropped stories are left out of it.

| Epic | Stories | Done | Merged, with a rest | In an open pull request | Not started | Dropped | Done | At least partly on main |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E0 | 12 | 1 | 10 | 0 | 1 | 1 | 8 % | 91 % |
| E1 | 14 | 4 | 10 | 0 | 0 | 0 | 28 % | 100 % |
| E2 | 11 | 0 | 8 | 0 | 3 | 0 | 0 % | 72 % |
| E3 | 4 | 0 | 4 | 0 | 0 | 8 | 0 % | 100 % |
| E4 | 11 | 4 | 5 | 1 | 1 | 0 | 36 % | 81 % |
| E5 | 6 | 0 | 6 | 0 | 0 | 0 | 0 % | 100 % |
| E6 | 8 | 4 | 4 | 0 | 0 | 0 | 50 % | 100 % |
| E7 | 13 | 6 | 5 | 0 | 2 | 0 | 46 % | 84 % |
| E8 | 11 | 4 | 5 | 0 | 2 | 0 | 36 % | 81 % |
| E9 | 11 | 2 | 4 | 5 | 0 | 1 | 18 % | 54 % |
| E10 | 5 | 0 | 0 | 5 | 0 | 0 | 0 % | 0 % |
| E11 | 5 | 0 | 5 | 0 | 0 | 4 | 0 % | 100 % |
| E12 | 12 | 0 | 2 | 0 | 10 | 0 | 0 % | 16 % |
| E13 | 7 | 0 | 0 | 7 | 0 | 0 | 0 % | 0 % |
| E14 | 17 | 7 | 10 | 0 | 0 | 1 | 41 % | 100 % |
| E15 | 8 | 1 | 6 | 0 | 1 | 1 | 12 % | 87 % |
| E16 | 17 | 1 | 14 | 0 | 2 | 1 | 5 % | 88 % |
| E17 | 10 | 0 | 3 | 1 | 6 | 0 | 0 % | 30 % |
| E18 | 11 | 1 | 9 | 0 | 1 | 1 | 9 % | 90 % |
| E19 | 14 | 5 | 7 | 0 | 2 | 0 | 35 % | 85 % |
| E20 | 4 | 1 | 3 | 0 | 0 | 0 | 25 % | 100 % |
| E21 | 6 | 2 | 4 | 0 | 0 | 0 | 33 % | 100 % |
| E22 | 4 | 1 | 3 | 0 | 0 | 0 | 25 % | 100 % |
| E23 | 6 | 2 | 4 | 0 | 0 | 0 | 33 % | 100 % |
| E24 | 5 | 0 | 1 | 1 | 3 | 0 | 0 % | 20 % |
| E25 | 6 | 1 | 5 | 0 | 0 | 0 | 16 % | 100 % |
| E26 | 4 | 2 | 1 | 0 | 1 | 1 | 50 % | 75 % |
| E27 | 5 | 0 | 5 | 0 | 0 | 0 | 0 % | 100 % |
| E28 | 5 | 0 | 4 | 0 | 1 | 0 | 0 % | 80 % |
| E29 | 8 | 1 | 6 | 0 | 1 | 0 | 12 % | 87 % |
| E30 | 4 | 2 | 1 | 0 | 1 | 2 | 50 % | 75 % |
| E31 | 5 | 0 | 5 | 0 | 0 | 0 | 0 % | 100 % |
| E32 | 5 | 2 | 2 | 0 | 1 | 1 | 40 % | 80 % |
| E33 | 11 | 6 | 4 | 0 | 1 | 1 | 54 % | 90 % |
| E34 | 4 | 2 | 2 | 0 | 0 | 0 | 50 % | 100 % |
| E35 | 4 | 0 | 0 | 0 | 4 | 0 | 0 % | 0 % |
| E36 | 44 | 4 | 24 | 12 | 4 | 0 | 9 % | 63 % |
| E37 | 22 | 0 | 1 | 18 | 3 | 0 | 0 % | 4 % |
| E38 | 12 | 1 | 9 | 1 | 1 | 0 | 8 % | 83 % |
| E39 | 14 | 2 | 8 | 2 | 2 | 0 | 14 % | 71 % |
| M-WEB | 61 | 31 | 30 | 0 | 0 | 0 | 50 % | 100 % |
| All | 385 | 69 | 209 | 53 | 54 | 23 | 17 % | 72 % |

## Issues that can be closed (59)

Every criterion is met on `main`, or a recorded decision moved or changed it.
`uv run python scripts/story_register.py close` prints the commands and
closes nothing. With `--run` and the names of the stories, or `all`, it
closes them.

| Story | Issue | Title | Evidence |
| --- | --- | --- | --- |
| S0.8 | [#376](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/376) | Phase gate checklists for P1 to P5 | Checklists for P0 to P5 and the gate script with its tests; it names each missing item and never blocks an M-WEB story. |
| S1.1 | [#382](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/382) | Pulumi project `pulumi/clusters` skeleton | pulumi/clusters has the stacks main and rehearsal with exact provider pins and a pin guard (#782); unit tests run at 100% branch coverage. |
| S1.2 | [#383](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/383) | Contabo provider guards and the CrossGuard forbidden-type rule | The type allowlist of contabo_preapply_guard.py refuses EKS, NAT, ECR and RDS and an empty firewall source, with tests; it replaces the policy pack (#782, #887, #898). |
| S1.5 | [#386](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/386) | R2 buckets and protection | All buckets have protect and retainOnDelete, the named ones have locks, and the guard refuses a delete or replace (#798, #804, #887). |
| S1.6 | [#387](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/387) | Rehearsal server in a second region | rehearsal-1 runs in the region UK under the same firewall and cloud-init, and its region fee is in the ledger (#782, #797, #806). The owner closed the sold-out case on 2026-12-26 (hosting-recovery-status.md, decision 8). |
| S4.10 | [#428](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/428) | Edge exposure switch and `hostPort` policy | The hostPort policy is on in test and prod, tunnel mode with ClusterIP is the default, and the edge e2e tries refused pods (#868). |
| S6.1 | [#436](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/436) | `service-publish.yml`: multi-arch build, SBOM, provenance | PR #784 merged; service-publish.yml builds amd64 and arm64 with SBOM and provenance, and a self-test proves that an arm64 failure pushes nothing; website and crm releases use it. |
| S6.3 | [#438](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/438) | Release PR writes only `release.yaml` | release-pr.yml opens release PRs that change only release.yaml, as amended by the owner on 2026-12-22; website#607 and crm#459 were made by it. |
| S6.5 | [#440](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/440) | ValidatingAdmissionPolicies | PRs #868 and #903 merged; the RBAC and externalIPs policies are in Deny in test and prod, the pod and Secret policies warn there and are in Deny in the e2e, as amended. |
| S6.8 | [#443](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/443) | Signature authority for offline clients | PR #903 merged offline_signatures.py, the trusted root and the guide with the expired-certificate case; the guide records a passed drill on 2026-12-23. |
| S7.3 | [#446](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/446) | NetworkPolicy and namespace objects | PR #846 added egress labels by default and the optional NetworkPolicies, namespace objects and peer Role; the tenancy e2e has blocked-connection cases. |
| S7.4 | [#447](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/447) | ServiceMonitor, PrometheusRule and AnalysisTemplates | PRs #873 and #872 added ServiceMonitor, PrometheusRule and the three analysis templates; the schema refuses a missing minimum traffic. |
| S7.9 | [#452](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/452) | `vilna-platform` umbrella chart | PR #903 added the umbrella chart; Platform CI runs the bundle check with kubeconform and digest rules. |
| S8.1 | [#457](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/457) | ApplicationSet discovery | PRs #873 and #872 added the ApplicationSet over the tenant catalog as amended on 2026-12-22; the website runs in test and prod through it. |
| S8.2 | [#458](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/458) | Annotation and digest pin | PR #873 added both annotations and the digest pin; an e2e proves that a moved tag or an unknown digest does not deploy. |
| S8.4 | [#460](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/460) | Commit statuses back to GitHub | As amended on 2026-12-22 the promotion asks /version.json of all hosts; the code is in _site_probe.py and the first promotion used it. |
| S8.5 | [#461](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/461) | `promote.yml` selection logic | PRs #873 and #884 added promote.yml with the amended gates; PR #898 records the promotion of 119d543c to prod on 2026-12-23. |
| S9.1 | [#468](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/468) | VictoriaMetrics, vmagent and operator CRDs | PR #873 added the metrics store, vmagent and the operator; test keeps 3 days and prod 7 days, and check PT016 allows only two CRDs. |
| S9.2 | [#469](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/469) | vmalert, Alertmanager and recording rules | PR #873 added vmalert, Alertmanager, the recording rules and burn-rate alerts with vmalert unit tests. |
| S14.1 | [#513](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/513) | Production-ready image | user-service#622 made a distroless image with user 10001; image-scan (Trivy) runs in tests.yml, and a test covers missing key files. |
| S14.3 | [#515](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/515) | Kafka through the shared transport and `user.events.v1` | user-service#622 writes user.events.v1 through a Rust outbox with the user id as key; tests cover the restart of the relay. The shared PHP transport is void, the service is in Rust. |
| S14.5 | [#517](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/517) | SMTP relay mail and AWS dependency removal | user-service#622 sends mail over SMTP with a test against a mail catcher; deny.toml refuses the AWS crates and make no-legacy the rest. |
| S14.6 | [#518](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/518) | OpenFeature with GO Feature Flag | user-service#622 added the OpenFeature client, a test with the relay down gives the default, and flags-lint fails on a flag that is read but not defined. |
| S14.9 | [#521](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/521) | Behat and integration suites on PostgreSQL 19 | user-service#622 runs the integration and end-to-end (cucumber, not Behat) suites in tests.yml on PostgreSQL 19; make no-legacy fails on MongoDB. |
| S14.16 | [#528](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/528) | Valkey lockout behaviour when the cache is lost | user-service#622: sign-in answers 503 while Valkey is down and the counters start again after it returns, proved by valkey_loss.rs and described in docs/operations.md. |
| S14.17 | [#529](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/529) | Messaging durability: redrive and dead-letter retention | user-service#622 and user-service#627: dead-letter topic with 30 days (story: 14), redrive command with a once-only test, and a tested lag alert. |
| S15.2 | [#532](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/532) | Remove Mercure, plain HTTP and secrets out of the image | core-service#436 removed Mercure and TLS; kubernetes.yml runs make forbid-legacy-stack and make image-check, which refuses .env files and keys. |
| S16.3 | [#542](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/542) | Thin chart and the ADR 0028 invariants as tests | api-gateway-service#71 added deploy/chart on vilna-service; the chart tests check 2 prod replicas, ScheduleAnyway, READINESS_AZ_FLOOR=1 and no node selector, and refuse minDomains. |
| S18.9 | [#576](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/576) | crm publish quality target | crm#452: the job quality of publish.yml runs make ci-publish-gate (lint, TypeScript, unit, integration) before the build; bats shows that a failing test stops it. |
| S19.1 | [#580](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/580) | Runtime-config seam | website#571 and website#581: one image reads a mounted runtime config, lint-runtime-config fails on build-time values, Jest and Playwright specs exist; test and prod use it. |
| S19.3 | [#582](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/582) | Generate server config from one source | website#575: the server config is generated from routes.json and security-headers.json, and lint-serving-config fails on a hand edit. |
| S19.4 | [#583](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/583) | Re-point `verify-edge-allowlist` and `lint-headers` | website#606: verify-edge-allowlist and lint-headers read the generated server config; a missing security header fails the lint. |
| S19.5 | [#584](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/584) | Chart, apex and `www` routes, uptime check | website#587 and website#601: chart with routes for apex and www and its tests; uptime-check.yml runs outside the cluster and opens an issue when it fails. |
| S19.7 | [#586](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/586) | Image on static-web-server, publish and promote (added from repo bundle website) | website#581, website#587, website#597 and website#598: signed static-web-server image, smoke test, files of the two builds before, registry lint, and the suites run on the published image. |
| S20.4 | [#595](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/595) | Not deployable, not discovered | ui-toolkit#221: check-not-deployable.sh fails on a chart, a platform workflow or an image push and holds Storybook on GitHub Pages; runs in CI with bats tests. |
| S21.1 | [#596](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/596) | PostgreSQL 19 compose and CI slices for both PHP services | Both services run PostgreSQL 19 in compose and CI, and CI fails on a MongoDB reference (forbid-legacy-stack in core-service, no-legacy in user-service). |
| S21.2 | [#597](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/597) | Partial unique index and TTL replacement | user-service has the partial unique index and a reaper for pending_two_factor, tested on PostgreSQL 19 in Rust, not with PHPUnit. |
| S22.2 | [#603](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/603) | Drill check script | restore_drill.py compares two clusters by rows, checksum and a smoke query, with unit tests (#924). |
| S23.2 | [#607](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/607) | Denial, provision and flag evaluation tests | PR #903 merged the denial test in platform-ci.yml. The flag test is there too, and PR #960 added the kafka-provision test. |
| S23.6 | [#611](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/611) | Offline signature verification guide | PR #903 merged the guide and the drill: a mirrored image passes offline, changed images and a foreign key fail; the guide records a pass on 2026-12-23. |
| S25.4 | [#620](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/620) | Connection sizing | platform_databases.py size is on main, and the record has the pgbench results (#905). |
| S26.4 | [#626](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/626) | Envoy Gateway matrix | Closed as not needed by its own second criterion: both earlier candidates passed every blocking criterion (ADR-52, p0-records.md). |
| S26.5 | [#627](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/627) | Edge ADR and gateway feature list | ADR-52 is accepted by the owner on 2026-12-22 with the edge, a result per criterion and the features for S16.5 and S16.6. |
| S29.1 | [#638](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/638) | etcd snapshots to R2 | The nodes send etcd snapshots to R2 (contabo_cloud_init.py), and a daily check fails when the newest is older than 13 hours. The owner accepted the unit test of the alert on 2026-12-26 (hosting-recovery-status.md, decision 8). |
| S32.3 | [#659](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/659) | Repositories, cursor pagination and `UlidRangeFilter` | Doctrine ORM repositories and UlidRangeFilter are on main; tests cover 1000 customers, 400 for a bad cursor and 409 for a type or status in use. |
| S32.4 | [#660](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/660) | ODM removal and green suites on PostgreSQL 19 | composer.json has doctrine/orm and no MongoDB package, make forbid-legacy-stack runs in CI, and core-service#436 did not touch the files with the quality thresholds. |
| S33.2 | [#664](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/664) | Schema design and conventions | The architecture of the rewrite lists every table, and dba-review.md reviews keys and indexes; a test checks that per-user tables have an index led by user_id. |
| S33.3 | [#665](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/665) | Entities and expand-only migrations | All tables come from SQL migrations tested on an empty PostgreSQL 19; make migration-lint refuses a drop, rename or narrower type. Entities are Rust, not Doctrine. |
| S33.4 | [#666](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/666) | Seven repositories ported | All repositories are sqlx adapters with integration tests on PostgreSQL 19, and make no-legacy fails on any MongoDB word. Done in Rust, not with Doctrine. |
| S33.6 | [#668](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/668) | Partial unique index on `normalizedEmail` | The index uniq_users_normalized_email excludes empty values; tests cover two registrations of one address and two users with an empty one. |
| S33.7 | [#669](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/669) | `PendingTwoFactor` TTL replacement | service reap removes expired rows and keeps live ones, with tests; the chart has a CronJob every 5 minutes with a render test. |
| S33.9 | [#671](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/671) | No session state under the Pooler | make pooler-safety refuses SET and advisory locks; the suite passed 742 of 742 through PgBouncer in a second run, after 734 of 736 in the first (gate-runs.md), and runs on a schedule. |
| S34.1 | [#675](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/675) | Shard-ready rules | core-service#436 added docs/shard-ready-rules.md and make shard-rules, a CI check for tenant_id in keys and for joins across tenants. |
| S34.3 | [#677](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/677) | Citus CI guard | The workflow citus-guard.yml distributes the migrated tables on Citus with PostgreSQL 18 and proves that broken tables fail. |
| S36.29 | [#711](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/711) | RBAC least-privilege gate | PT015 pins the rights of the pinned add-ons, and GR001 asks for a recorded reason for wildcards, cluster-wide rights and secret reads (#924). |
| S36.35 | [#717](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/717) | Platform security baseline document and checklist | docs/platform-security-baseline.md, the checklist in the pull request template and the check for a removed control are on main (#924). |
| S36.38 | [#720](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/720) | Argo CD health, sync and drift alerts | The Argo CD alerts and their unit tests are on main and on in test and prod (#924). |
| S39.8 | [#768](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/768) | GitHub secrets and variables as code | pulumi/state-backend writes secrets and variables; bootstrap-infrastructure#898 removed the old projects; the owner accepted no import (decision 10c). |
| S39.10 | [#770](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/770) | Idempotence gate and nightly drift check | bootstrap-infrastructure#805, #827 and #830: preview again after each apply, nightly drift check with issues, and a gap issue for a missed run; tests use real previews. |

## Stories proposed for a drop

Nothing is dropped until the owner says so. After a yes, write the
decision and its date into `evidence`, empty `missing` and `proposeDrop`, and
write the pages again. `close` then lists the issue.

### The whole story (10)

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
| S36.20 | [#702](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/702) | Frontend pull-request previews in test | #926 proposes it: previews need unsigned images, a wildcard host and looser tree checks on one small test server. Reviewers lose the preview link; #926 names a static export on its own host as a cheaper way, which has no story yet. Matrix rows PM-158 and PM-159 then need an exception. |
| S36.33 | [#715](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/715) | Pulumi runner image moves to GHCR | It exists only to remove ECR. The AWS accounts are gone and no workflow uses a private image from ECR. Its check that refuses a reference to ECR goes too; Redis of Argo CD still comes from ecr-public.aws.com. Matrix row PM-204 then needs an exception. |
| S36.41 | [#723](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/723) | Reviewer gate on prod promotion | It wants a reviewer for each prod release of user-service and api-gateway-service. The owner chose the automatic promotion of website and CRM, and nothing here brings a gate back. |
| S37.9 | [#735](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/735) | Optional GET-only mirroring for static frontends (capability check) | The Gateway API plugin ignores `setMirrorRoute`, so a chart that uses it looks right and does nothing. The smoke test and deployed-verify.yml ask the canary before the first visitor. |
| S37.14 | [#740](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/740) | Version-level A/B for the frontends (cookie-keyed canary route) | #927 proposes it: experiments with flags cover the need of the frontends. The flag relay is still in an open pull request, so decide after its merge. Matrix row PM-269 then needs an exception. |

### Only the rest of it (6)

The main part is merged. Set the state to `done`.

| Story | Issue | Title | Reason |
| --- | --- | --- | --- |
| S14.2 | [#514](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/514) | Idempotent consumers (#531) | Only the rest: the static check was for PHP handlers. In Rust the claim stands before every handler, so the owner can drop that criterion and close the story. |
| S16.6 | [#545](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/545) | Certificate mount and reload on renewal verified | Only if the owner accepts ADR 0040 of api-gateway-service (still proposed): the gateway then has no certificate to renew. It also means that tokens and cookies travel unencrypted inside the cluster, from the tunnel to the pod. |
| S21.3 | [#598](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/598) | Guarded conditional update, OAuth adapters and custom types | The rest is void: user-service is in Rust with sqlx since user-service#622, so there are no ORM types and no League OAuth adapters. The guarded update is done in Rust. |
| S32.1 | [#657](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/657) | Behaviour-pinning tests for Customer | Only the rest: the old code is gone, so the run cannot be made any more. The tests protect the behaviour from now on. |
| S33.1 | [#663](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/663) | Behaviour-pinning tests before the move | Void as written: user-service is in Rust with sqlx since user-service#622, so there is no Doctrine code to move. The kept feature files protect the behaviour. |
| S33.5 | [#667](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/667) | League OAuth persistence adapters ported | Void as written: user-service is in Rust with sqlx since user-service#622, so there is no Doctrine code to move. The two behaviours of the criteria are tested in Rust. |

## Closed on GitHub, but not finished (3)

Open these issues again, or decide about the rest.

| Story | Issue | Title | Missing |
| --- | --- | --- | --- |
| S1.8 | [#389](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/389) | Pinned k3s through cloud-init and the idempotent first-boot script | Upgrades only through the upgrade controller: main has none, and #924 proposes to do without it. Amend this story together with S4.5. |
| S38.3 | [#751](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/751) | Cloudflare Tunnel, Access and the host-level admin tunnel | Stop of one connector (owner step 16) and the VNC break-glass drill (step 15); issue 751 is closed already. |
| S38.5 | [#753](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/753) | Shared-cluster isolation: quotas, priority and NetworkPolicy | No test shows that test pods go first when memory runs out, and docs/platform-tenancy.md names a case where they do not. An owner line or a test settles it. |
