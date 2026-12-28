# Epics and Stories: Kubernetes-native VilnaCRM platform (issue 307)

| Field            | Value                                                                                                                                                                                                                                                                                                                                                             |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Status           | Reviewed; repository-bundle findings folded in (2026-12-06); capability parity added (2026-12-07); owner principles added (2026-12-08); hosting round, greenfield round and website-first round added (2026-12-12)                                                                                                                                                |
| Date             | 2026-12-12                                                                                                                                                                                                                                                                                                                                                        |
| BMAD phase       | 3. Solutioning (create-epics-stories)                                                                                                                                                                                                                                                                                                                             |
| Source           | `migration-strategy.md` v1.5 (website first on the cluster, 2026-12-12, section 10.8; v1.4 greenfield build on empty accounts, 2026-12-12, section 10.7; hosting on Contabo within $125 a month including VAT decided 2026-12-12; v1.0 approved by the product owner on 2026-12-06; parity added 2026-12-07; owner principles added 2026-12-08), sections 5 to 10 |
| Inputs           | `migration-strategy.md`, `product-brief.md`, `prd.md` (FR-1 to FR-124, NFR-1 to NFR-46), `architecture.md` (ADR-1 to ADR-51, R1 to R72, phases P0 to P5), `research.md`, `parity-matrix.md` in this directory                                                                                                                                                     |
| Format reference | `specs/autonomous/2026-11-29-devops-sdlc-k8s-rewrite/epics.md` in the claude-plugins repository                                                                                                                                                                                                                                                                   |
| Next artifact    | implementation readiness review (`/implementation-readiness`)                                                                                                                                                                                                                                                                                                     |

## Overview

This document decomposes the 36 epics E0 to E35 of strategy section 9.3, the parity epic E36 added on 2026-12-07, the owner-principles epic E37 added on 2026-12-08, the hosting epic E38 and the greenfield epic E39 added on 2026-12-12, into **408 stories** (386 active and 22 superseded by the greenfield decision, ADR-47, which keep their ids and carry no work). Every requirement of the PRD (124 FRs and 46 NFRs) is traced to at least one story; the coverage matrix at the end is generated and checked by a script (see Validation).

The website-first round of 2026-12-12 adds no story and no engineer-day. It
adds the milestone M-WEB (planning assumption PA9 and the section "Milestone
M-WEB"), moves five stories of E19 from P4 to P2, and amends the dependency
lines of S0.7, S0.9, S0.10, S0.12, S1.6, S1.8, S3.10, S18.1, S19.1, S19.5,
S19.6, S19.7, S26.5, S30.6 and S36.13. S7.8 and S36.9 join the website path.

Conventions used by every story:

- **Size:** one story is one pull-request-sized unit of 1 to 6 days of work. Sizes are planning values (1, 2, 3 or 5 days, and 4 or 6 days where a repository bundle re-estimated a story), not estimates of calendar time.
- **Ids:** `S<epic>.<n>`, for example S2.1. A story belongs to the epic in its id. The epic's owning repository is the default repository of its stories; a story names another repository where the work happens there (for example the spikes of E21 run in user-service and core-service).
- **Tasks:** stories added on 2026-12-07 and 2026-12-08 (epics E36 and E37 and the parity stories of E0 and E12 to E19) also list tasks `T<epic>.<story>.<n>`; older stories keep their tasks in the repository bundles.
- **Acceptance criteria** use Given, When, Then and include at least one negative or edge case per story.
- **Verification** names the test method: helm-unittest, Pulumi preview, kind or k3d CI, restore drill, k6, PHPUnit and Behat, cargo test, Playwright and so on. All commands run through `make` targets (repository rule); new helper code is Python under `scripts/` with 100 percent branch coverage, not new bash.
- **Human-only** marks steps that the strategy keeps for a human: ownership-changing imports and state removals, prod apply approval, key creation and custody, the first-serve approval (the Cloudflare records of FR-74), the human steps H1 to H8 of strategy 10.7, spike acceptance, phase sign-off and protected-configuration changes. An agent prepares and verifies; a human runs and approves.
- **Milestone** is an optional field next to Phase. `M-WEB` marks the stories
  of the website-first milestone, `after M-WEB` a story that the milestone
  deliberately does not wait for, and `after the website first serve` the
  hardening that follows S19.6 (PA9).
- **Superseded stories:** stories marked "(superseded (greenfield, ADR-47))" assumed a live AWS estate (zone copy, Terraform freeze, IAM, data migration, teardown). They keep their ids, carry size 0 and no dependencies, and no active story depends on them. There are no conditional stories: the A1 branches are void by the owner decision of 2026-12-12 (no production data exists).

Planning assumptions:

> Planning assumption PA1 (PostgreSQL 19 and the R40 gate): local, CI and test run PostgreSQL 19 on CloudNativePG 1.31 from P0. Prod runs PostgreSQL 19 only when 19.1 or later is released and CloudNativePG 1.31 is stable. If the gate is not met when prod data moves (start of P3), prod starts on PostgreSQL 18 and moves to 19 by in-place `pg_upgrade` in a later story, with a restore drill before and after. The decision is story S2.9 (human-only) and the evidence of the spike is S25.5. core-service CI runs the Citus guard on a Citus container at PostgreSQL 18 until Citus supports 19 (S34.3). **Changed:** The owner decided on 2026-12-27 that prod starts on the newest release of 19 without waiting for 19.1, so S2.11 is not applicable: [PostgreSQL 19 in prod](../../docs/databases.md#postgresql-19-in-prod).
>
> Planning assumption PA2 (epic dependencies): the `Depends on` column of the index is the union of the entry dependencies declared by the strategy and the non-redundant cross-epic dependencies of the stories. E1 and E4 are interleaved (S4.2 feeds S1.8); E8 and E9 and E21 and E25 interleave at story level only. The story graph is acyclic, and the generator checks this together with the order of the Pulumi lane. Epic E36 (parity) is interleaved with E12, E18 and E19 at epic level (S12.0 feeds S36.31, S36.1 feeds S12.11, S18.7 and S19.10 feed S36.5); the story graph stays acyclic. Epic E37 (owner principles) is interleaved with E36 (S37.4 feeds S36.2, S36.6 and S36.17 feed S37.6) and with E14, E16, E17, E18 and E19 at story level (S14.14 and S16.14 feed S37.17, S17.1 feeds S37.22, S18.4 and S19.5 feed S37.9 and S37.14; S37.2 feeds S6.3, S8.4 and S9.4).
>
> Planning assumption PA3 (notification-service): E17 has no GitHub issue yet. A separate session owns notification-service pull requests, so every E17 story starts with the coordination of S17.1, and the lint-rule change of S17.2 is a protected-configuration change that only a maintainer makes.
>
> Planning assumption PA4 (one PR at a time): pull requests are finished one at a time across the organisation (see the sequencing plan). Parallel lanes describe parallel preparation, not parallel CI load. Capacity is therefore serial (IR-15, auto-answered with the recommended option; the product owner may override it with a different number of agent sessions and reviewers).
>
> Planning assumption PA5 (issue numbers): GitHub issues are written as `owner/repo#N` text, not links. Issue numbers of the index are those supplied by the product owner on 2026-12-06.
>
> Planning assumption PA6 (owner principles of 2026-12-08): the five principles of the product owner (run as much as possible on GitHub, shadow canaries with automatic rollback, A/B tests with rollback, QA agents that test test and prod in shadow, the fastest website) are planned as epic E37 and as amendments of existing stories. The logic of the QA agents belongs to the team-lead plugin and is out of scope; E37 provides only the hooks. Sizes of E37 are planning values; the runner-minute price is an estimate with the cap decision left to the owner (OQ-RUNNER). The open questions of E37 carry two names: OQ-RUNNER is PRD OQ-8, OQ-SHADOWAPI is OQ-9, OQ-ABSTATS is OQ-10 and OQ-VARIANT is OQ-11 (the PRD ids are the keys). Epic E37 is written directly in this file: the generator named in the validation section is not in this repository, so a later regeneration must start from this text.
>
> Planning assumption PA7 (hosting round of 2026-12-12): the product owner set a hard budget of $125 a month including VAT and moved the hosting to Contabo. Epics E1 and E3 keep their story identifiers and sizes but are re-scoped (Contabo nodes, Cloudflare, R2); epics E2, E5, E29, E30, E31 and E36 amend the affected stories in place; the new epic E38 adds the stories that have no earlier home. Stories that name an AWS service of the earlier design in a legacy or teardown context (the Terraform, CloudFront, S3 and EC2 resources of the old stacks) keep it on purpose. OQ-HOST-1 and OQ-HOST-2 were decided on 2026-12-12 with the recommended options; OQ-HOST-3 and OQ-HOST-4 stay open.
>
> Planning assumption PA8 (greenfield round of 2026-12-12): the AWS test and prod accounts are empty and the owner decided that no production data exists (ADR-47). Twenty-two stories that assumed a live estate are superseded in place with their ids kept; the new epic E39 builds everything from empty Contabo and Cloudflare accounts with one pipeline (ADR-48).
> The IaC tool and the state home are decided in ADR-49 only, so the stories of E39 name them through that ADR. E39 is interleaved with E1 and E3 at story level (S39.2 feeds S1.4, S3.7 and S39.7 feed each other's neighbours); the P1 critical path is now 28 engineer-days because the pipeline chain joins the Pulumi lane, and the readiness report records it.
>
> Planning assumption PA9 (website first, decided by the product owner on
> 2026-12-12): the website is the first service on the new k3s cluster, on
> test and on prod, and crm and the pilots follow. The evidence comes from
> the `Depends on` lines of this file. As written, the closure of S19.6 was
> 212 stories and 534 engineer-days, through three links: S19.1 on S18.1,
> S19.6 on S18.6, and S19.6 on the hardening set (S36.7 to S36.12, S36.44,
> S19.10 to S19.13 and S39.12). Milestone M-WEB is the set of 60 stories and
> 124 engineer-days that remains once those links are cut or reversed; S19.6
> (website first serve on prod, human-only) follows it and depends only on
> it. The first list of the product owner had 58 stories and 121
> engineer-days; the closure check added S36.9 (1 day, the Cloudflare Free
> protections at first serve) and S7.8 (2 days, the `HTTPRoute` and the
> runtime-config init container that S19.5 needs). The stories, their order,
> the deliberate cuts and the critical path are in the section "Milestone
> M-WEB". The core stories of E19 (S19.1, S19.3, S19.7, S19.5 and S19.6)
> move from P4 to P2. The pilots (E16 and E17) stay in P2 and follow the
> website: the website proves the library chart and promotion first, and the
> pilots prove the stateful path (Kafka, Valkey, the databases) and the
> rehearsal of abort, reset and hold on real prod (S17.9). ADR-51 records
> the exception to the phase order.

## Epic Index

| Epic | Title                                                                                                 | Owning repository          | Phase                          | Depends on                                                                                     | FRs and NFRs covered                                                                                                    | GitHub issue                                      | Stories |
| ---- | ----------------------------------------------------------------------------------------------------- | -------------------------- | ------------------------------ | ---------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------- | ------- |
| E0   | Kubernetes-native platform migration (tracking)                                                       | `bootstrap-infrastructure` | P0 (tracks P0 to P5)           | none                                                                                           | FR-77, FR-79, FR-80, FR-90, NFR-33                                                                                      | `VilnaCRM-Org/bootstrap-infrastructure#312`       | 12      |
| E1   | Hosting layer: one Pulumi project, k3s on three Contabo nodes and a rehearsal node                    | `bootstrap-infrastructure` | P1 (stories in P1, P2)         | E0, E30                                                                                        | FR-1 to FR-8, FR-10, FR-11, FR-23, FR-38, FR-104, NFR-2, NFR-3, NFR-10, NFR-12, NFR-13, NFR-16, NFR-23, NFR-29          | `VilnaCRM-Org/bootstrap-infrastructure#313`       | 14      |
| E2   | In-cluster databases: CloudNativePG cluster `pg` (PostgreSQL 19), Pooler, backups, PITR               | `bootstrap-infrastructure` | P1 (stories in P1, P2, P3)     | E4, E9, E25, E31                                                                               | FR-5, FR-12 to FR-18, NFR-6, NFR-7, NFR-12, NFR-15, NFR-22                                                              | `VilnaCRM-Org/bootstrap-infrastructure#314`       | 10      |
| E3   | Edge and DNS: fresh Cloudflare DNS, the tunnel path, origin certificates                              | `bootstrap-infrastructure` | P1 (stories in P0, P1, P2, P3) | E1, E9, E26, E30                                                                               | FR-6, FR-19 to FR-24, FR-70 to FR-72, FR-74, FR-107, NFR-4, NFR-16                                                      | `VilnaCRM-Org/bootstrap-infrastructure#315`       | 4       |
| E4   | In-cluster platform add-ons and version-pin policy                                                    | `bootstrap-infrastructure` | P1                             | E1, E26                                                                                        | FR-7, FR-9, FR-13, FR-20, FR-24, FR-26 to FR-29, FR-37, FR-38, NFR-11 to NFR-13, NFR-19, NFR-28, NFR-29, NFR-31, NFR-32 | `VilnaCRM-Org/bootstrap-infrastructure#316`       | 11      |
| E5   | Kafka and Valkey platform contracts: topic and envelope conventions, ACL isolation, drills            | `bootstrap-infrastructure` | P1                             | E4, E27                                                                                        | FR-29 to FR-34, NFR-8, NFR-15                                                                                           | `VilnaCRM-Org/bootstrap-infrastructure#317`       | 6       |
| E6   | Supply chain: multi-arch publish workflow, cosign, SBOM, policy-controller, admission policies        | `bootstrap-infrastructure` | P1 (stories in P1, P2)         | E4, E37 (S37.2 feeds S6.3; see PA2)                                                            | FR-35 to FR-37, FR-39, FR-40, FR-45, FR-78, NFR-11, NFR-14                                                              | `VilnaCRM-Org/bootstrap-infrastructure#318`       | 8       |
| E7   | Library chart `vilna-service` and umbrella chart `vilna-platform`                                     | `bootstrap-infrastructure` | P1 (stories in P1, P2)         | E4, E6                                                                                         | FR-29, FR-31, FR-41 to FR-43, FR-48, FR-49, FR-78, NFR-5, NFR-14, NFR-24, NFR-28                                        | `VilnaCRM-Org/bootstrap-infrastructure#319`       | 13      |
| E8   | Argo CD discovery, `deploy/prod` promotion and rollback                                               | `bootstrap-infrastructure` | P2 (stories in P1, P2)         | E6, E7, E9, E37 (S37.2 feeds S8.4; see PA2)                                                    | FR-28, FR-37, FR-44 to FR-49, FR-53, NFR-1, NFR-17, NFR-18, NFR-20, NFR-27, NFR-29                                      | `VilnaCRM-Org/bootstrap-infrastructure#320`       | 11      |
| E9   | Observability, alerting and flag guardrails                                                           | `bootstrap-infrastructure` | P2 (stories in P1, P2)         | E4, E7, E28, E37 (S37.2 feeds S9.4; see PA2)                                                   | FR-6, FR-16, FR-22, FR-27, FR-46, FR-48, FR-50 to FR-54, FR-75, NFR-1, NFR-18, NFR-20, NFR-26, NFR-27                   | `VilnaCRM-Org/bootstrap-infrastructure#321`       | 11      |
| E10  | Local whole-product k3d and Tilt                                                                      | `bootstrap-infrastructure` | P2                             | E4, E7, E17                                                                                    | FR-55                                                                                                                   | `VilnaCRM-Org/bootstrap-infrastructure#322`       | 5       |
| E11  | Legacy close-out and archive of five repositories                                                     | `bootstrap-infrastructure` | P5 (stories in P4, P5)         | E3, E9, E14, E15, E16, E18, E19, E22, E30                                                      | FR-6, FR-40, FR-69 to FR-73, FR-76, FR-77, FR-79, NFR-10, NFR-17                                                        | `VilnaCRM-Org/bootstrap-infrastructure#323`       | 5       |
| E12  | Deploy contract in the Rust template                                                                  | `rust-service-template`    | P2 (stories in P1, P2)         | E5, E6, E7, E8                                                                                 | FR-32, FR-63, FR-81, FR-92, NFR-28                                                                                      | `VilnaCRM-Org/rust-service-template#13`           | 12      |
| E13  | Deploy contract in the PHP template and shared Kafka Messenger transport                              | `php-service-template`     | P3                             | E5, E6, E7, E12, E36                                                                           | FR-32, FR-64, FR-81, FR-92, NFR-28                                                                                      | `VilnaCRM-Org/php-service-template#205`           | 7       |
| E14  | Run user-service on Kubernetes                                                                        | `user-service`             | P3                             | E2, E8, E9, E13, E16, E28, E33, E36                                                            | FR-54, FR-58, FR-66, FR-73, FR-75, FR-81, FR-84, FR-85, FR-92, NFR-21                                                   | `VilnaCRM-Org/user-service#573`                   | 17      |
| E15  | Run core-service on Kubernetes (after its security blockers)                                          | `core-service`             | P3                             | E13, E14, E32, E34, E36                                                                        | FR-54, FR-59, FR-67, FR-73, FR-75, FR-81, FR-92, NFR-21                                                                 | `VilnaCRM-Org/core-service#401`                   | 8       |
| E16  | Run api-gateway-service on Kubernetes                                                                 | `api-gateway-service`      | P2 (stories in P2, P3)         | E2, E3, E5, E6, E7, E26, E36                                                                   | FR-21, FR-49, FR-57, FR-73, FR-81, FR-84, FR-85, FR-92, NFR-5, NFR-21                                                   | `VilnaCRM-Org/api-gateway-service#29`             | 17      |
| E17  | Move notification-service onto the library chart and Rollouts                                         | `notification-service`     | P2                             | E5, E6, E7, E8, E12, E16, E36                                                                  | FR-25, FR-43, FR-56, FR-81, FR-92, NFR-5, NFR-21                                                                        | `not yet opened - coordinate with owning session` | 10      |
| E18  | Serve crm from Kubernetes with static-web-server                                                      | `crm`                      | P4                             | E3, E7, E8, E14, E19, E24, E28, E36                                                            | FR-22, FR-25, FR-60, FR-74, FR-75, FR-81, FR-83, FR-89, FR-91                                                           | `VilnaCRM-Org/crm#417`                            | 11      |
| E19  | Serve website from Kubernetes with static-web-server                                                  | `website`                  | P2 (stories in P2 to P5)       | E3, E7, E8, E36, E39                                                                           | FR-22, FR-54, FR-61, FR-74, FR-81, FR-83, FR-90, FR-91                                                                  | `VilnaCRM-Org/website#546`                        | 14      |
| E20  | Sign ui-toolkit releases and automate consumer bumps                                                  | `ui-toolkit`               | P4                             | E6, E8                                                                                         | FR-62                                                                                                                   | `VilnaCRM-Org/ui-toolkit#211`                     | 4       |
| E21  | P0 spike: Doctrine ORM on PostgreSQL                                                                  | `bootstrap-infrastructure` | P0                             | E0, E25                                                                                        | FR-14, FR-65, FR-80                                                                                                     | `VilnaCRM-Org/bootstrap-infrastructure#324`       | 6       |
| E22  | Database operations: restore drills and runbooks                                                      | `bootstrap-infrastructure` | P1 (stories in P1, P2, P3)     | E2, E9                                                                                         | FR-16, NFR-7, NFR-30                                                                                                    | `VilnaCRM-Org/bootstrap-infrastructure#325`       | 4       |
| E23  | Portability and client distribution                                                                   | `bootstrap-infrastructure` | P1 (stories in P1, P2)         | E6, E7, E29                                                                                    | FR-42, FR-78, NFR-24, NFR-30, NFR-31                                                                                    | `VilnaCRM-Org/bootstrap-infrastructure#326`       | 6       |
| E24  | arm64: multi-arch images and base-image verification                                                  | `bootstrap-infrastructure` | P0 (stories in P0, P1, P2, P3) | E0, E10, E13                                                                                   | FR-39, FR-63, FR-64, NFR-25                                                                                             | `VilnaCRM-Org/bootstrap-infrastructure#327`       | 5       |
| E25  | P0 spike: CloudNativePG cluster `pg` on PostgreSQL 19                                                 | `bootstrap-infrastructure` | P0                             | E0                                                                                             | FR-12 to FR-14, FR-17, FR-80, NFR-15                                                                                    | `VilnaCRM-Org/bootstrap-infrastructure#328`       | 6       |
| E26  | P0 spike: edge gateway                                                                                | `bootstrap-infrastructure` | P0                             | E0                                                                                             | FR-19, FR-21, FR-25, FR-80                                                                                              | `VilnaCRM-Org/bootstrap-infrastructure#329`       | 5       |
| E27  | Kafka chart (plain StatefulSet) and `kafka-provision` Job                                             | `bootstrap-infrastructure` | P1                             | E4, E7                                                                                         | FR-30, FR-31, FR-33, NFR-8, NFR-15, NFR-32                                                                              | `VilnaCRM-Org/bootstrap-infrastructure#330`       | 5       |
| E28  | P0 spike: GO Feature Flag and flags in the services                                                   | `bootstrap-infrastructure` | P0                             | E0                                                                                             | FR-52, FR-53, FR-80                                                                                                     | `VilnaCRM-Org/bootstrap-infrastructure#331`       | 5       |
| E29  | k3s operations                                                                                        | `bootstrap-infrastructure` | P1 (stories in P1, P2)         | E1, E2, E4, E27                                                                                | FR-2, FR-8 to FR-11, FR-33, NFR-2, NFR-3, NFR-9, NFR-30                                                                 | `VilnaCRM-Org/bootstrap-infrastructure#332`       | 8       |
| E30  | P0 no-data record and cost baseline                                                                   | `bootstrap-infrastructure` | P0                             | E0, E25                                                                                        | FR-6, FR-69, FR-79, FR-80, NFR-19, NFR-23                                                                               | `VilnaCRM-Org/bootstrap-infrastructure#333`       | 4       |
| E31  | P0 spike: pgBackRest CNPG-I plugin                                                                    | `bootstrap-infrastructure` | P0                             | E25                                                                                            | FR-15, FR-80, NFR-6, NFR-32                                                                                             | `VilnaCRM-Org/bootstrap-infrastructure#334`       | 5       |
| E32  | Move core-service from Doctrine ODM to Doctrine ORM on PostgreSQL                                     | `core-service`             | P3                             | E21, E25, E34                                                                                  | FR-18, FR-67, FR-73                                                                                                     | `VilnaCRM-Org/core-service#398`                   | 5       |
| E33  | Move user-service from Doctrine ODM to Doctrine ORM on PostgreSQL                                     | `user-service`             | P3                             | E21, E25, E30                                                                                  | FR-66, FR-73                                                                                                            | `VilnaCRM-Org/user-service#572`                   | 11      |
| E34  | Shard-ready rules and Citus CI guard                                                                  | `core-service`             | P3                             | E16, E21                                                                                       | FR-18, FR-67, NFR-22                                                                                                    | `VilnaCRM-Org/core-service#399`                   | 4       |
| E35  | core-service roadmap: nested and dynamic per-tenant fields                                            | `core-service`             | roadmap                        | E32, E34                                                                                       | FR-68, NFR-22                                                                                                           | `VilnaCRM-Org/core-service#400`                   | 4       |
| E36  | Capability parity with the legacy infrastructure                                                      | `bootstrap-infrastructure` | P2 (stories in P1, P2, P3, P4) | E1, E2, E3, E4, E5, E6, E7, E8, E9, E10, E30, E38 (interleaved with E12, E18 and E19; see PA2) | FR-24, FR-81 to FR-92, NFR-33 to NFR-35                                                                                 | `not yet opened - a maintainer opens it`          | 44      |
| E37  | Owner principles: shadow canary, GitHub-first verification, experiments and QA hooks                  | `bootstrap-infrastructure` | P2 (stories in P1, P2, P3, P4) | E0, E3, E4, E7, E8, E9, E14, E16, E17, E18, E19, E26, E28 (interleaved with E36; see PA2)      | FR-93 to FR-103, FR-107, NFR-36 to NFR-38                                                                               | `not yet opened - a maintainer opens it`          | 22      |
| E38  | Hosting on Contabo: provider guards, Cloudflare path, R2 backups, rehearsal node and acceptance tests | `bootstrap-infrastructure` | P1 (stories in P0, P1, P2, P3) | E0, E1, E2, E3, E4, E5, E22, E27, E29, E30                                                     | FR-104 to FR-112, NFR-39 to NFR-42                                                                                      | `not yet opened - a maintainer opens it`          | 12      |
| E39  | Greenfield build: one pipeline from empty Contabo and Cloudflare accounts to a serving cluster        | `bootstrap-infrastructure` | P1 (stories in P0, P1, P2, P3) | E1, E3, E14, E22, E30, E36, E38 (interleaved with E1 and E3; see PA2)                          | FR-113 to FR-124, NFR-43 to NFR-46 (and FR-6, FR-23, NFR-10, NFR-16 through the amended stories)                        | `not yet opened - a maintainer opens it`          | 14      |

The owner dropped S36.33, S36.41, S37.14 and E35 on 2026-12-27 ([decisions](owner-decisions.md)); the totals here are those of the plan before that.

Totals: 40 epics, 408 stories of which 22 are superseded (greenfield, ADR-47) and carry no work, 386 active stories, 952 planned engineer-days (the greenfield round adds E39 with 14 stories and 33 engineer-days and supersedes 22 stories of 53 engineer-days; the hosting round added E38 with 12 stories and 30 engineer-days).

Milestone M-WEB (PA9): 60 stories and 124 engineer-days, 12 of them human-only
(19 engineer-days), counted inside the totals above. The website-first round
changes no total; it changes the phase of five stories, the dependency lines
named in the overview and the per-phase tables below.

## Milestone M-WEB: the website first on the k3s cluster

The product owner decided on 2026-12-12 that the website is the first service
on the new k3s cluster, on test and on prod (PA9, ADR-51). M-WEB is the set of
stories that the first serve of the website needs. S19.6, the first serve
itself (1 day, human-only), follows it and depends only on it.

- Size: 60 stories and 124 engineer-days, counted inside the totals; 12
  stories (19 engineer-days) are human-only.
- Marker: each M-WEB story carries `**Milestone:** M-WEB` next to its phase.
- Closure: every `Depends on` id of an M-WEB story is an M-WEB story. The cuts
  below are the only edges that this round removed, and the dependencies that
  it added are listed there too.
- Evidence: the closure of S19.6 as written was 212 stories and 534
  engineer-days (PA9).
- Critical path: 29 engineer-days to the last M-WEB story (S39.8) and 30 with
  S19.6: S30.4 > S38.2 > S39.2 > S39.4 > S0.7 > S1.1 > S1.2 > S1.3 > S1.4 >
  S1.5 > S1.8 > S1.7 > S1.11 > S39.6 > S39.7 > S3.7 > S39.8 > S19.6. The
  promotion chain alone (S4.1 > S4.2 > S4.4 > S7.3 > S7.11 > S8.1 > S8.2 >
  S8.4 > S8.5 > S8.7 > S8.8) is 26 engineer-days.
- Phases: the stories keep their phase labels (P0 to P2). M-WEB stories of P1
  and P2 are gated by S0.7 and by their own M-WEB dependencies, not by the P1
  exit (S0.9) or by the other stories of their phase.

### Human-only steps first

- In dependency order, with the size in days: S0.2 (1), S30.4 (2), S26.5 (1),
  S30.6 (2), S37.2 (1), S38.2 (1), S6.2 (3), S39.2 (2), S39.3 (1), S0.7 (1),
  S1.9 (2), S1.10 (2). The first serve S19.6 (1) is human-only too and is not
  counted in M-WEB.

### Stories in order

A wave is the dependency depth inside M-WEB, so wave 2 starts when the wave 1
stories it needs are merged. Sizes are in days. The Pulumi lane stories still
run one after the other.

- Wave 1: S0.2 (1), S4.1 (2), S19.1 (3), S26.1 (3), S30.4 (2)
- Wave 2: S4.2 (2), S6.1 (3), S7.1 (3), S19.3 (4), S26.5 (1), S30.6 (2), S37.2
  (1), S38.1 (2), S38.2 (1)
- Wave 3: S4.4 (3), S6.2 (3), S7.2 (3), S39.2 (2)
- Wave 4: S6.3 (2), S7.3 (3), S7.4 (2), S7.8 (2), S39.3 (1), S39.4 (2)
- Wave 5: S0.7 (1), S7.11 (2)
- Wave 6: S1.1 (2), S1.9 (2), S8.1 (3), S19.7 (3)
- Wave 7: S1.2 (1), S4.3 (2), S8.2 (2)
- Wave 8: S1.3 (1), S1.10 (2), S4.10 (2), S4.11 (1), S8.4 (1), S9.1 (2)
- Wave 9: S1.4 (2), S3.1 (3), S9.2 (2)
- Wave 10: S1.5 (1), S3.2 (2), S9.9 (2)
- Wave 11: S1.8 (2), S3.10 (2), S8.5 (3), S36.9 (1)
- Wave 12: S1.7 (1), S8.7 (2), S19.5 (2), S38.3 (3)
- Wave 13: S1.11 (1), S8.8 (3)
- Wave 14: S39.6 (2)
- Wave 15: S39.7 (5)
- Wave 16: S3.7 (1)
- Wave 17: S39.8 (2), S39.12 (2)
- After wave 17: S19.6 (1), the website first serve on prod.

### Deliberate cuts and added dependencies

- S26.2 to S26.4 (the gateway comparison spikes): the edge decision of S26.5
  is taken on S26.1 alone, or by the product owner directly. The spikes report
  before S0.9 and confirm or replace the fallback order of ADR-5.
- S24.1 and S24.2 (arm64): Contabo is x86 (ADR-46). S19.7 depends on S6.1 and
  S6.3 without the multi-arch matrix, and arm64 follows later. S24.1 is due
  before S0.9.
- S1.6 (the rehearsal server) moves after M-WEB. S1.8 no longer needs it; it
  needs S1.5 instead (the R2 buckets for the etcd snapshots and the bootstrap
  object). S1.6 now depends on S1.5, S1.8 and S39.8, and S36.13 follows S1.6
  and S19.6 to keep the Pulumi lane in one order.
- S39.1 (the AWS sweep) and S39.5 (the mail spike) leave the S0.7 gate. S0.7
  is the M-WEB gate and both are due before S0.9. The mail relay provisioning
  S39.14 is not in M-WEB.
- S9.6 and E28 (flags): S3.10 serves the `app`, apex and `www` hosts without
  the restricted flags route. The flags route is the second part of S3.10 and
  follows with S9.6 and E28; S0.9 requires S9.6.
- E21, E25 and E31, and S30.5 (the database and memory spikes): not on the
  website path. S0.7 does not wait for S21.6, S25.6, S31.5, S28.5 or S30.5,
  and S30.6 uses planning values for memory until S30.5 reports. All of them
  are due before S0.9.
- S0.6 (backlog clean-up) leaves the S0.7 gate and is due before S0.9; S0.3
  and S0.5 are not in M-WEB.
- S18.1: S19.1 no longer depends on it. The direction is reversed: S18.1
  depends on S19.1, because the runtime-config seam is built in the website
  first and crm reuses it.
- Added to the set: S36.9 (1 day; Always Use HTTPS, the TLS floor and the
  Cloudflare Free managed WAF rules, so that the site is protected at first
  serve) and S7.8 (2 days; the `HTTPRoute` and the runtime-config init
  container of the library chart, which S19.5 needs and which the E19 open
  item OQ-1 already names).

### Stories that follow the website first serve

These stories keep their ids, phases and sizes and nothing is deleted. S19.6
no longer waits for them, and each is marked `after the website first serve`:
S36.7, S36.8, S36.10, S36.11, S36.12, S36.44, S19.4, S19.8a, S19.8b, S19.10,
S19.11, S19.12, S19.13 and S20.2. Their gates stay: S0.10 requires S36.7,
S36.8, S36.10 and S36.11; S0.11 requires S36.12 and S36.44; S0.12 requires
S19.4 and S19.10 to S19.13. The story ids S19.14 to S19.16 exist only in the
website bundle (proposed stories that this plan has not adopted); they follow
S19.5 and S19.10, so they also come after the first serve. S36.9 stays before
it.

### Phases and the pilots

M-WEB runs in P0 to P2. The core stories of E19 (S19.1, S19.3, S19.7, S19.5
and S19.6) move from P4 to P2 and become the first service. The pilots E16
(api-gateway-service) and E17 (notification-service) were the P2 stories that
prove the library chart and, with S17.9, the rehearsal of abort, reset and
hold on real prod. The website now proves the library chart (S7.1 to S7.4,
S7.8, S7.11) and promotion (S8.1 to S8.8) first, on test and then on prod. The
pilots follow and are still needed, because the website is static and
stateless and cannot prove Kafka, Valkey, the databases or the SCRAM users;
S17.9 keeps its criterion and the P2 exit record (S0.10) now also links the
website first serve.

The P4 exit record (S0.12) counts the 7-day window from the last first serve,
which is crm's; the website is watched from its own first serve. crm keeps its
hardened first serve: S18.6 still depends on S36.7 to S36.12, S36.44 and the
verification stories. Only the website takes the earlier, lighter path, as an
exception to the phase order (ADR-51).

## Dependency Graph and Critical Paths

The graph shows epic-level dependencies after transitive reduction (the index lists the declared dependencies of the strategy plus the cross-epic dependencies of the stories). The dotted edges mark the interleaved pairs, where one story of an epic needs a story of a later epic while the epic edge points the other way: the first-boot script of S1.8 needs the root Application tree of S4.2 while E4 needs the cluster of E1; S14.12 needs the flag client of S19.8a while E19 needs E14 through E18; S33.7 and S33.12 need the Job templates of S14.7 while E14 needs the ORM stories of E33; and S16.13 needs the Tilt mechanism of S10.3 while S10.4 needs the gateway chart of S16.3. Stories refine the epic edges: for example S8.5 needs S9.9, and S9.7 needs S9.6 and S9.4 but not S8.x, so E8 and E9 do not form a story-level cycle.

```mermaid
flowchart LR
  subgraph P0G["P0"]
    E0["E0 Kubernetes-native platform migration (tracki..."]
    E21["E21 spike: Doctrine ORM on PostgreSQL"]
    E24["E24 arm64: multi-arch images and base-image veri..."]
    E25["E25 spike: CloudNativePG cluster pg on PostgreSQ..."]
    E26["E26 spike: edge gateway"]
    E28["E28 spike: GO Feature Flag and flags in the serv..."]
    E30["E30 P0 no-data record and cost baseline"]
    E31["E31 spike: pgBackRest CNPG-I plugin"]
  end
  subgraph P1G["P1"]
    E1["E1 Hosting layer: one Pulumi project, k3s on Contabo..."]
    E2["E2 In-cluster databases"]
    E3["E3 Edge and DNS: fresh Cloudflare DNS, tunnel path..."]
    E4["E4 In-cluster platform add-ons and version-pin ..."]
    E5["E5 Kafka and Valkey platform contracts"]
    E6["E6 Supply chain: multi-arch publish workflow, c..."]
    E7["E7 Library chart vilna-service and umbrella cha..."]
    E22["E22 Database operations"]
    E23["E23 Portability and client distribution"]
    E27["E27 Kafka chart (plain StatefulSet) and kafka-pr..."]
    E29["E29 k3s operations"]
  end
  subgraph P2G["P2"]
    E8["E8 Argo CD discovery, deploy/prod promotion and..."]
    E9["E9 Observability, alerting and flag guardrails"]
    E10["E10 Local whole-product k3d and Tilt"]
    E12["E12 Deploy contract in the Rust template"]
    E16["E16 Run api-gateway-service on Kubernetes"]
    E17["E17 Move notification-service onto the library c..."]
    E36["E36 Capability parity with the legacy infrastructure"]
    E37["E37 Owner principles: shadow canary, GitHub-fi..."]
    E38["E38 Hosting on Contabo: guards, Cloudflare, R2, rehearsal"]
    E39["E39 Greenfield build: one pipeline from empty accounts"]
    E19["E19 Serve website from Kubernetes with static-we..."]
  end
  subgraph P3G["P3"]
    E13["E13 Deploy contract in the PHP template and shar..."]
    E14["E14 Run user-service on Kubernetes"]
    E15["E15 Run core-service on Kubernetes (after its se..."]
    E32["E32 Move core-service from Doctrine ODM to Doctr..."]
    E33["E33 Move user-service from Doctrine ODM to Doctr..."]
    E34["E34 Shard-ready rules and Citus CI guard"]
  end
  subgraph P4G["P4"]
    E18["E18 Serve crm from Kubernetes with static-web-se..."]
    E20["E20 Sign ui-toolkit releases and automate consum..."]
  end
  subgraph P5G["P5"]
    E11["E11 Legacy close-out and archive of five repo..."]
  end
  subgraph ROADMAPG["roadmap"]
    E35["E35 core-service roadmap"]
  end
  E30 --> E1
  E9 --> E2
  E31 --> E2
  E9 --> E3
  E1 --> E4
  E26 --> E4
  E27 --> E5
  E4 --> E6
  E6 --> E7
  E9 --> E8
  E7 --> E9
  E28 --> E9
  E17 --> E10
  E15 --> E11
  E19 --> E11
  E22 --> E11
  E5 --> E12
  E8 --> E12
  E12 --> E13
  E13 --> E14
  E16 --> E14
  E33 --> E14
  E14 --> E15
  E32 --> E15
  E2 --> E16
  E3 --> E16
  E5 --> E16
  E12 --> E17
  E16 --> E17
  E14 --> E18
  E24 --> E18
  E19 --> E18
  E8 --> E20
  E25 --> E21
  E2 --> E22
  E29 --> E23
  E10 --> E24
  E13 --> E24
  E0 --> E25
  E0 --> E26
  E7 --> E27
  E0 --> E28
  E2 --> E29
  E27 --> E29
  E25 --> E30
  E25 --> E31
  E34 --> E32
  E21 --> E33
  E30 --> E33
  E16 --> E34
  E21 --> E34
  E32 --> E35
  E4 -.->|S4.2 feeds S1.8| E1
  E19 -.->|S19.8a feeds S14.12| E14
  E14 -.->|S14.7 feeds S33.7| E33
  E10 -.->|S10.3 feeds S16.13| E16
  E1 --> E36
  E3 --> E36
  E8 --> E36
  E9 --> E36
  E36 --> E13
  E36 --> E14
  E36 --> E15
  E36 --> E16
  E36 --> E17
  E36 --> E18
  E36 --> E19
  E12 -.->|S12.0 feeds S36.31| E36
  E36 -.->|S36.1 feeds S12.11| E12
  E18 -.->|S18.7 feeds S36.5| E36
  E19 -.->|S19.10 feeds S36.5| E36
  E9 --> E37
  E1 --> E38
  E3 --> E38
  E22 --> E38
  E29 --> E38
  E30 --> E38
  E38 --> E39
  E14 --> E39
  E22 --> E39
  E30 --> E39
  E36 --> E39
  E39 -.->|S39.2 feeds S1.4| E1
  E39 -.->|S39.6 feeds S1.14| E1
  E39 -.->|S39.7 feeds S3.7| E3
  E3 -.->|S3.7 feeds S39.8| E39
  E1 -.->|S1.4 feeds S39.6| E39
  E39 -.->|S39.12 feeds S18.6| E18
  E39 -.->|S39.12 feeds S19.6| E19
  E39 -.->|S39.7 feeds S36.12| E36
  E39 -.->|S39.7 feeds S0.9| E0
  E38 -.->|S38.10 feeds S36.44| E36
  E38 -.->|S38.10 feeds S0.9| E0
  E8 --> E37
  E26 --> E37
  E3 --> E37
  E36 -.->|S36.6 feeds S37.6| E37
  E37 -.->|S37.4 feeds S36.2| E36
  E14 -.->|S14.14 feeds S37.17| E37
  E16 -.->|S16.14 feeds S37.17| E37
  E17 -.->|S17.1 feeds S37.22| E37
  E18 -.->|S18.4 feeds S37.9| E37
  E19 -.->|S19.5 feeds S37.9| E37
  E37 -.->|S37.2 feeds S6.3| E6
  E37 -.->|S37.2 feeds S8.4| E8
  E37 -.->|S37.2 feeds S9.4| E9
```

Critical path per phase (longest chain of dependent stories inside the phase, by planned engineer-days, computed from the story dependencies):

| Phase   | Calendar window (strategy section 8) | Critical path (engineer-days) | Chain                                                                                                                |
| ------- | ------------------------------------ | ----------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| P0      | 2 weeks                              | 11                            | S0.3 > S0.5 > S0.6                                                                                                   |
| P1      | 3 weeks                              | 30                            | S1.1 > S1.2 > S1.3 > S1.4 > S1.5 > S1.8 > S1.7 > S1.11 > S39.6 > S39.7 > S3.7 > S39.8 > S1.6 > S38.7 > S38.10 > S0.9 |
| P2      | 3 weeks                              | 28                            | S8.1 > S8.2 > S8.4 > S8.5 > S8.7 > S8.8 > S19.6 > S36.13 > S1.12 > S1.13 > S1.14 > S36.25 > S0.10                    |
| P3      | 7 to 9 weeks                         | 32                            | S33.1 > S33.2 > S33.3 > S33.4 > S33.5 > S33.10 > S14.9 > S14.13 > S0.11                                              |
| P4      | about 2 weeks plus a 7-day window    | 15                            | S18.1 > S18.4 > S18.7 > S18.6 > S0.12                                                                                |
| P5      | about 2 weeks, GitHub side only      | 9                             | S11.2 > S11.4 > S11.8 > S11.9                                                                                        |
| roadmap | outside P0 to P5 (3 to 4 weeks)      | 13                            | S35.1 > S35.2 > S35.3 > S35.4                                                                                        |

A critical path in engineer-days longer than five days per calendar week of its window means that the phase can only meet its window if the chain is split or stories are worked in parallel by separate sessions; the readiness review should check these chains first.

The website-first round of 2026-12-12 (PA9) changes four rows. P0 falls from
12 to 11 engineer-days because S0.7 no longer waits for S0.6. P1 rises from 28
to 30 because the rehearsal server S1.6 now follows S39.8 and S38.7 and S39.11
still need it. P2 rises from 22 to 28 because the website first serve S19.6
and the Pulumi lane stories behind it join the phase. P4 falls from 17 to 15
because the core stories of E19 leave it. The path of M-WEB itself is in the
section "Milestone M-WEB"; these rows are the phase paths, and the readiness
report records them (IR-117).

Capacity delta (decided by the product owner on 2026-12-06): the gateway slices of E5, E25 and E26 add 11 engineer-days (E5 7, E25 1, E26 3) that are outside the story sizes above. They are carried by the api-gateway-service lanes and are accepted as part of the timeline, on top of the overrun already recorded in the readiness report (IR-16).

## Epics and Stories

## Epic E0: Kubernetes-native platform migration (tracking)

**Goal:** Hold the phase plan, the entry and exit criteria, the P0 decisions and the one-repository-at-a-time issue clean-up for the whole programme, so that no phase starts early and no phase closes without its exit record.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P0 (tracks P0 to P5)
- **Depends on:** none
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#312`
- **FR and NFR coverage:** FR-77, FR-79, FR-80, FR-90, NFR-33, FR-110
- **Stories:** 12 active, 1 superseded (21 planned engineer-days)
- **Decision:** PR-1 (decided 2026-12-07): the product owner requires the Kubernetes platform to give the same or better capabilities than the AWS infrastructure it replaces. Epic E36, the service parity stories of E12 to E19 and `parity-matrix.md` are tracked here, every phase exit record names the parity stories of its phase (S0.1, S0.8, S0.9 to S0.12), and S0.13 is the parity sign-off.
- **Decision:** C-1 (decided 2026-12-06): rust-service-template owns the Rust provider slice of S28.3 through the S12.9 seam, so every Rust service inherits it; S0.1 records it.
- **Decision:** WF-1 (decided 2026-12-12): the website is the first service on
  the cluster (PA9). The P0 exit is recorded in two parts: S0.7 is the M-WEB
  gate, and the P0 items that M-WEB does not need are due before S0.9. S0.10
  links the website first serve, and S0.12 counts its 7-day window from the
  last first serve.

### S0.1 Tracker epic and phase plan

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want the tracker epic to hold the P0 to P5 phase plan with entry and exit criteria from strategy section 8, so that a phase starts only when its entry criteria are met and ends only on its exit record.

**Acceptance criteria:**

- **Given** the tracker epic E0, **When** a maintainer opens it, **Then** it lists P0 to P5 with entry criteria, exit criteria and the epics of each phase, and links every epic issue of the index
- **Given** a phase whose entry criteria are not all checked, **When** a story of that phase is queued, **Then** the phase gate checklist marks it blocked and names the missing criterion
- **Given** the Rust provider slice of S28.3, **When** the tracker is opened, **Then** it records rust-service-template, through the S12.9 seam, as the owner of the slice, so that every Rust service inherits it (decision C-1)
- **Given** the tracker epic, **When** it is read, **Then** it lists epic E36 and `parity-matrix.md` as part of the plan

**Verification:** Review of the issue body against section 8 of the strategy; link checker over the epic index

**Depends on:** none

**Traces:** FR-80

### S0.2 Extend the org GitHub App permissions

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** yes (org admin changes App permissions (P0 exit item))

As a product owner, I want the org GitHub App to gain contents write on `deploy/prod`, pull request merge, pull request creation, issues write (for `hold-prod`) and statuses write (for `deploy/prod=failure` and the other statuses that workflows set), with its key held only in a protected environment of bootstrap-infrastructure and never in the cluster, so that promotion, release PRs (opened by the workflow `release-pr.yml` of bootstrap-infrastructure), hold issues and the kill PRs opened by `flag-kill.yml` run without a human token.

**Acceptance criteria:**

- **Given** the current App installation, **When** an org admin extends its permissions, **Then** the permission list shows exactly contents write on `deploy/prod`, PR merge, PR creation, issues write and statuses write and nothing broader, and its key is stored only in a protected environment of bootstrap-infrastructure (never in the cluster, never in `qa-hooks`)
- **Given** the permission list of this story, **When** S37.2 later extends it, **Then** it adds exactly environment-secrets write on the allow-listed repositories (no actions write: dispatching is the right of the separate Apps `vilna-dispatch` and `vilna-hook-relay`) and keeps every limit of this story
- **Given** the extended App, **When** it tries to push to `main` of a service repository, **Then** the ruleset rejects the push, because only the release PR path is allowed

**Verification:** Org settings export of the App permissions attached to E0; ruleset dry run

**Depends on:** none

**Traces:** FR-80, NFR-17

### S0.3 Re-triage of website, crm, php-service-template and ui-toolkit backlogs

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the four unread backlogs triaged with the KEEP, REWRITE, MOVE, CLOSE-OBSOLETE, CLOSE-DUPLICATE, MERGE-FIRST and CLOSE-PR rules, so that the issue counts of section 9.2 can be confirmed before any closure.

**Acceptance criteria:**

- **Given** GitHub access to the four repositories, **When** the triage runs, **Then** every open item carries exactly one rule and the counts table is updated in the tracker
- **Given** an item that cannot be classified, **When** the triage meets it, **Then** it is left open with a question for the owner and is not closed

**Verification:** Count reconciliation script over the triage table (Python helper, 100 percent branch coverage)

**Depends on:** none

**Traces:** FR-77

### S0.4 Backups taken and verified restorable (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: no backups of a live estate exist to verify, because the accounts are empty; the first backups are those of the new platform (E22, S39.13).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-80, NFR-10 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S0.5 Merge the MERGE-FIRST pull requests one at a time

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 3 days · **Human-only:** yes (maintainer approves each merge)

As a platform maintainer, I want the MERGE-FIRST pull requests merged serially before new work, so that GitHub Actions is not flooded and surviving-path fixes land first.

**Acceptance criteria:**

- **Given** the list of 12 unconditional MERGE-FIRST PRs, **When** one is being merged, **Then** no other PR branch is pushed or updated until it is merged and green
- **Given** PR 126 of website-infrastructure, **When** the S3-feed decision says prod website deploys need it, **Then** it is merged, otherwise it is closed as superseded and the count becomes 167

**Verification:** GitHub PR queue log attached to E0; CI status per merge

**Depends on:** S0.3

**Traces:** FR-77, FR-80

### S0.6 Issue and pull request clean-up, one repository at a time

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 5 days · **Human-only:** yes (closures and moves are approved per repository; notification-service items only with the owning session)

As a platform maintainer, I want the legacy backlogs rewritten, moved, closed or kept after the greenfield decision (no inventory), so that the real remaining work is visible and no closure precedes the no-data record.

**Acceptance criteria:**

- **Given** the no-data record of S30.3, **When** clean-up of one repository starts, **Then** each closing comment links the strategy section and the epic
- **Given** items that describe ECS, DocumentDB, SQS or VPC peering, **When** the no-data record is not yet written, **Then** they stay open, and they close as obsolete (ADR-47) once it exists
- **Given** the finished clean-up, **When** the counts are compared with section 9.2, **Then** the six infrastructure repositories reconcile or the delta is explained in the tracker
- **Given** the legacy gateway infrastructure repository, **When** the clean-up starts, **Then** it targets `api-gateway-infrastructure` (it exists; IR-25 resolved)

**Verification:** Count reconciliation script; manual spot check of five closing comments per repository

**Depends on:** S0.3, S0.5, S30.3

**Traces:** FR-77

### S0.7 P0 exit record

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** yes (phase approval and exit sign-off)

As a product owner, I want a P0 exit record in two parts, the M-WEB gate (the
human steps, the no-data record, the edge decision, the ledger with no AWS
line and App permissions) and the list of the P0 items that M-WEB does not
need, so that the website path starts only when its own exit criteria of
section 8 are met and no other P0 item is lost (PA9).

**Acceptance criteria:**

- **Given** the edge decision of S26.5 (taken on S26.1 alone, or by the
  product owner directly), the state spike of S39.4, the cost ledger of S30.6,
  the provider spike of S38.1, the human steps S0.2, S38.2, S39.2 and S39.3
  and the no-data record, **When** the M-WEB gate review runs, **Then** the
  record lists the chosen edge, node plan, Contabo provider guards and state
  home and attaches the evidence
- **Given** a missing exit item (for example the ledger over the $125 cap per month including VAT, or no owner and date for the name-server move), **When** the review runs, **Then** P1 is not started and the item is raised to the product owner
- **Given** the repository bundles report sizes above the org estimates (E12,
  E16, E18, E19, E32, E33), **When** the M-WEB gate review runs, **Then** the
  product owner is shown the reconciled total of E19 and decides scope or
  schedule, and the totals of the other epics are shown with S21.6 at S0.9
  (IR-16 and IR-17)
- **Given** the P0 items that M-WEB does not need (S0.6, S21.6, S24.1, S25.6,
  S26.2 to S26.4, S28.5, S30.5, S31.5, S39.1 and S39.5), **When** the M-WEB
  gate review runs, **Then** each is listed with an owner and a date, and S0.9
  requires every one of them before the P1 exit
- **Given** a P1 story outside M-WEB, **When** it is queued before those items
  are recorded, **Then** the gate script of S0.8 marks it blocked and names
  the missing item (the website path is not blocked by them)

**Verification:** Exit checklist review; evidence links resolve

**Depends on:** S0.2, S26.5, S30.6, S38.1, S38.2, S39.2, S39.3, S39.4

**Traces:** FR-80, FR-79

### S0.8 Phase gate checklists for P1 to P5

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want entry and exit checklists for P1 to P5 attached to the tracker with the cost ledger checkpoints at P3 and P5, so that each phase is closed on evidence, not on calendar.

**Acceptance criteria:**

- **Given** the phase table of section 8, **When** the checklists are generated, **Then** each phase has entry items, exit items and the ledger checkpoint where one is due
- **Given** a phase whose exit evidence is missing, **When** the gate script runs, **Then** it exits non-zero and names the missing item
- **Given** a phase checklist, **When** it is reviewed, **Then** it names the parity stories of that phase (E36 and the service parity stories) and the principle stories of E37 for that phase
- **Given** a P1 story outside M-WEB, **When** the gate script runs, **Then**
  it blocks the story until the P0 items listed by S0.7 are recorded, and it
  never blocks an M-WEB story for an item outside M-WEB

**Verification:** Gate script unit tests (cargo-free Python helper, 100 percent branch coverage)

**Depends on:** S0.1

**Traces:** FR-80, FR-79

### S0.9 P1 exit record

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** yes (phase approval and exit sign-off)

As a product owner, I want a P1 exit record with the evidence of every P1 exit criterion of strategy section 8, including 72 hours of healthy test, so that P2 starts only on evidence.

**Acceptance criteria:**

- **Given** the evidence of S2.8, S5.4, S23.2, S29.2, S29.4, S6.4, S8.9, S3.10, S39.7, S39.10, S39.11, S39.12 and the first-week acceptance tests of S38.10, **When** the exit review runs, **Then** each P1 exit criterion links its record, and the test cluster shows 72 consecutive hours with every Application Healthy and no firing critical alert
- **Given** a criterion without evidence or a health gap inside the 72 hours, **When** the gate script of S0.8 runs, **Then** it exits non-zero, P2 stories stay blocked and the item is raised to the product owner
- **Given** a parity story of this phase that is not merged, **When** the exit record is prepared, **Then** it is refused
- **Given** the first-week acceptance tests of S38.10, **When** the exit review runs, **Then** a failed test blocks the P1 exit and keeps the servers on the monthly term
- **Given** the P0 items that the M-WEB gate left open (S0.6, S21.6, S24.1,
  S25.6, S26.2 to S26.4, S28.5, S30.5, S31.5, S39.1 and S39.5) and the flags
  route of S3.10 (S9.6), **When** the exit review runs, **Then** each is
  merged or recorded with its result, and a missing item blocks the P1 exit
- **Given** the memory figures measured by S30.5 and the cost ledger of S30.6,
  which uses planning values for memory, **When** the exit review runs, **Then**
  the ledger is checked again with the measured figures and its total is at or
  under $125 per month including VAT, and a missing re-check blocks the P1 exit

**Verification:** Gate script of S0.8; exit checklist review; evidence links resolve

**Depends on:** S0.8, S2.8, S5.4, S23.1, S23.2, S29.2, S29.4, S6.4, S8.9, S3.10, S36.9, S36.26, S36.27, S36.31, S38.10, S39.7, S39.10, S39.11, S39.12, S0.6, S9.6, S21.6, S24.1, S25.6, S26.2, S26.3, S26.4, S28.5, S30.5, S31.5, S39.1, S39.5

**Traces:** FR-80, FR-110

### S0.10 P2 exit record

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** yes (phase approval and exit sign-off)

As a product owner, I want a P2 exit record covering the website first serve
on prod (the first service, PA9), git-only promotion of both pilots after it,
the blocked failed commit, the revision soak, `deploy/test` statuses, the e2e
suite on test, enforced policies, egress tests, the Helm OCI digest pin and
the gateway capacity, so that P3 starts only on evidence.

**Acceptance criteria:**

- **Given** the evidence of S19.6, S17.8, S17.9, S8.6, S8.4, S6.6, S8.2 and
  S16.10, **When** the exit review runs, **Then** each P2 exit criterion links
  its record
- **Given** an add-on not running under enforcement or a pilot promoted outside git, **When** the review runs, **Then** P3 stays blocked and the item is raised to the product owner
- **Given** a parity story of this phase that is not merged and that the owner has not dropped ([decision](owner-decisions.md#dropped-stories)), **When** the exit record is prepared, **Then** it is refused
- **Given** no rehearsal record of the shadow canary and the QA hooks (S37.21), or a bundle that has not recorded the principles (S37.22), **When** the exit record is prepared, **Then** it is refused
- **Given** the website first serve of S19.6, **When** the exit review runs,
  **Then** the record links the first-serve probes and the date the 7-day
  window of S0.12 started for the website, and lists every website SLO breach
  since then with its fix
- **Given** the post-first-serve hardening of this phase (S36.7, S36.8, S36.10
  and S36.11) not merged, **When** the exit record is prepared, **Then** it is
  refused (they are deferred past the website first serve, not past this exit)

**Verification:** Gate script of S0.8; exit checklist review

**Depends on:** S0.9, S19.6, S37.21, S37.22, S17.8, S17.9, S8.6, S8.4, S6.6, S8.2, S16.10, S16.11, S36.1, S36.2, S36.3, S36.4, S36.6, S36.7, S36.8, S36.10, S36.11, S36.13, S36.14, S36.15, S36.16, S36.17, S36.18, S36.19, S36.25, S36.28, S36.29, S36.30, S36.32, S36.34, S36.35, S36.38, S36.39, S36.40, S36.42, S36.43, S12.11, S17.10

**Traces:** FR-80

### S0.11 P3 exit record

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 1 day · **Human-only:** yes (phase approval and exit sign-off)

As a product owner, I want a P3 exit record covering green end-to-end suites in test, dark promotion of both PHP services, load, soak and memory within budget, both ORM moves on empty databases, the Citus guard, no SQS, EMF or AWS SDK left, egress tests, and the absence of temporary restore roles and Jobs, so that P4 and P5 start only on evidence.

**Acceptance criteria:**

- **Given** the evidence of S14.13, S15.8, S33.10, S32.4, S34.3, S14.5, S15.4, S22.3 and S2.9, **When** the exit review runs, **Then** each P3 exit criterion links its record, including the ledger checkpoint
- **Given** a temporary role or Job of a test rehearsal still present at the P3 exit, **When** the absence check runs, **Then** P4 and P5 stay blocked until it is removed
- **Given** a parity story of this phase that is not merged, **When** the exit record is prepared, **Then** it is refused

**Verification:** Gate script of S0.8; absence check; exit checklist review

**Depends on:** S0.10, S14.13, S15.8, S33.10, S32.4, S34.3, S14.5, S15.4, S22.3, S2.9, S36.12, S36.21, S36.22, S36.23, S36.24, S36.36, S36.37, S36.44, S13.7, S14.14, S14.15, S14.16, S14.17, S14.18, S15.9, S16.14, S16.15, S16.16, S16.17, S16.18

**Traces:** FR-80, FR-79

### S0.12 P4 exit record after the 7-day observation window

**Repository:** `bootstrap-infrastructure` · **Phase:** P4 · **Size:** 1 day · **Human-only:** yes (phase approval and exit sign-off)

As a product owner, I want a P4 exit record that shows 7 days without an SLO
breach after the last first serve (crm in P4; the website serves from P2 and
is watched from its own first serve), so that the programme closes only after
a clean observation window (not a rollback guard: nothing old exists to roll
back to).

**Acceptance criteria:**

- **Given** the first serve of both sites (website in P2, crm in P4) and the
  observation window, **When** day 7 after the last first serve passes with no
  SLO breach of either site, **Then** the record is signed and S11.4 may start
- **Given** an SLO breach of either site inside the window, **When** it is
  recorded, **Then** the window restarts after the fix or the Rollouts abort
  and S11.4 stays blocked
- **Given** a parity story of this phase that is not merged, **When** the exit record is prepared, **Then** it is refused
- **Given** an SLO breach of the website between its first serve and the crm
  first serve, **When** it is recorded, **Then** it is listed with its fix and
  does not restart a window that has not started; the window counts from the
  last first serve
- **Given** the hardening stories that follow the website first serve (S19.4,
  S19.10 to S19.13), **When** the exit record is prepared, **Then** each is
  merged, or the record is refused

**Verification:** Probe and burn-rate alert history for the observation window; exit checklist review

**Depends on:** S0.11, S18.6, S19.4, S19.6, S36.5, S36.20, S18.7, S18.8, S18.9, S18.10, S18.11, S18.12, S19.10, S19.11, S19.12, S19.13

**Traces:** FR-80

### S0.13 Parity sign-off

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 1 day · **Human-only:** yes (the owner signs the parity matrix)

As a product owner, I want every row of `parity-matrix.md` closed (better, parity or an accepted exception with my signature), so that the programme closes on the same-or-better requirement.

**Acceptance criteria:**

- **Given** a matrix row that is weaker and has no merged story or signed exception, **When** the sign-off is prepared, **Then** it is blocked
- **Given** the 16 rows of section 13 of the matrix (owner principles) and the 6 rows of section 14 (greenfield), **When** the matrix check runs, **Then** each names a merged story of E37 or E39
- **Given** PM-199 to PM-201 (GuardDuty, Security Hub, AWS Config, void with the empty accounts) and the greenfield exceptions PM-63, PM-179, PM-184, PM-192, PM-215, PM-275 and PM-277, **When** the sign-off is prepared, **Then** the losses are listed as accepted exceptions for the owner's signature and are not counted as parity
- **Given** every row closed, **When** the owner signs, **Then** the record is stored in the repository

**Tasks:**

- **T0.13.1** Run the matrix check
- **T0.13.2** List the exceptions with their verification step
- **T0.13.3** Collect the signature

**Verification:** Matrix check script; signed record

**Depends on:** S0.12, S36.44

**Traces:** NFR-33, FR-90

## Epic E1: Hosting layer: one Pulumi project, k3s on three Contabo nodes and a rehearsal node

**Goal:** Create the `pulumi/clusters` project with the `main` and `rehearsal` stacks (three Contabo Cloud VPS 8 NVMe nodes in the EU region and one in a second region, firewall, WireGuard, cloud-init with pinned k3s, R2 buckets, no AWS resource) behind CrossGuard and the existing `/pulumi` plan and apply controller, and the idempotent first-boot script that hands the cluster to Argo CD. Amended on 2026-12-12 (hosting round): this epic replaces the earlier AWS design of the same stories (ADR-41, ADR-42). Amended on 2026-12-12 (greenfield round): the state home is that of ADR-49 and the stack is built by the pipeline of E39 from empty accounts (ADR-47).

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1 (stories in P1, P2)
- **Depends on:** E0, E30
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#313`
- **FR and NFR coverage:** FR-1 to FR-8, FR-10, FR-11, FR-23, FR-38, FR-104, NFR-2, NFR-3, NFR-10, NFR-12, NFR-13, NFR-16, NFR-23, NFR-29
- **Stories:** 14 active (23 planned engineer-days)

### S1.1 Pulumi project `pulumi/clusters` skeleton

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a platform maintainer, I want a Python Pulumi project `pulumi/clusters` with `main` and `rehearsal` stacks, the Contabo (through the Terraform bridge), Cloudflare and GitHub providers pinned exactly (no AWS provider), shared components and the tag contract, so that every later hosting story has one place to land and CI can preview it without live credentials;
the state home is the one of ADR-49.

**Acceptance criteria:**

- **Given** the repository, **When** `make` runs the unit and policy suites, **Then** the new project is covered at 100 percent branch coverage and previews against a local backend
- **Given** a provider version that is not pinned exactly, **When** the preview runs, **Then** it fails on the pin guard

**Verification:** pytest with Pulumi mocks; `pulumi preview` on a local backend; `make test-coverage`

**Depends on:** S0.7

**Traces:** FR-1, FR-104, NFR-29

### S1.2 Contabo provider guards and the CrossGuard forbidden-type rule

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As a security reviewer, I want a pre-apply check against the known Contabo provider issues (an empty firewall source CIDR, a silently ignored `product_id` change, a destroy that returns 422) and a CrossGuard rule that forbids EKS, EC2, EBS, NAT, load balancers, managed databases and ECR, so that the accounts can only contain what the plan allows.

**Acceptance criteria:**

- **Given** the stacks, **When** `pulumi preview` runs, **Then** only permitted resource types are listed
- **Given** a firewall rule with an empty source CIDR, **When** the pre-apply check runs, **Then** it fails before the provider can panic (R58)
- **Given** a PR that declares a NAT gateway or an ECR repository, **When** the policy pack runs, **Then** the preview fails with the rule name

**Verification:** Pulumi preview; policy-pack unit tests with fixture resources

**Depends on:** S1.1

**Traces:** FR-1, FR-4, FR-104

### S1.3 Contabo firewall, nftables, WireGuard and Cloudflare Access for admin

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As a security reviewer, I want the Contabo firewall resource and an `nftables` policy that open the inter-node ports only from the three peer addresses, no inbound public port for applications, SSH or the kube API, Flannel `wireguard-native` between the nodes and admin access through Cloudflare Access with the Contabo VNC console as break-glass, so that the cluster has no administrative network surface.

**Acceptance criteria:**

- **Given** the stack outputs, **When** an external port scan runs against the four public addresses, **Then** no application port answers
- **Given** a packet capture between two nodes, **When** a pod-to-pod request runs, **Then** no clear-text pod traffic is seen (R63)
- **Given** a connection to 6443 or 10250 from another address, **When** it is attempted, **Then** both the Contabo firewall and nftables drop it

**Verification:** Pulumi preview; scripted port scan after apply; packet-capture check

**Depends on:** S1.2

**Traces:** FR-3, NFR-13, NFR-16

**Amendment (2026-12-21):** delivered as a WireGuard mesh `wg0` instead of Flannel `wireguard-native`; see `specs/issue-384-contabo-network/architecture.md`, Revision 2.

### S1.4 Credentials: Cloudflare, R2, Contabo API and the state token

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a security reviewer, I want a Cloudflare API token scoped to the zone, the tunnel and R2, R2 access keys per cluster and purpose, and the Contabo API client credentials and the owner's state token held in GitHub environment secrets (ADR-49), so that no application service has cloud access, no plaintext key is in state and no AWS credential exists.

**Acceptance criteria:**

- **Given** the token policies, **When** the review script lists the grants, **Then** they equal the list of FR-5 exactly
- **Given** the Pulumi state export, **When** it is scanned, **Then** it contains no plaintext key material
- **Given** the human steps H1 to H3 (Contabo account, payment and API credentials; Cloudflare account and token; the Pulumi account token), **When** the runbook is read, **Then** each has an owner and a recorded date

**Verification:** Policy diff test; state-export scan

**Depends on:** S1.3, S39.2

**Traces:** FR-5, NFR-16

### S1.5 R2 buckets and protection

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As a platform maintainer, I want the R2 buckets (`backups-etcd` and `backups-pg`, their `-rehearsal` twins, a locked `log-archive` bucket, a locked `backups-copy-locked` bucket for the 30-day copy, `pulumi-state-backup` for the scheduled stack export and a locked `key-escrow` bucket), and `protect` and `retainOnDelete` on servers, zones and buckets,
so that data survives an accidental stack change.

**Acceptance criteria:**

- **Given** a server, bucket or zone, **When** the preview runs, **Then** each carries `protect` and `retainOnDelete`
- **Given** a PR that replaces a protected resource, **When** the policy pack runs, **Then** the preview fails
- **Given** the locked buckets `backups-copy-locked` and `key-escrow`, **When** the preview runs, **Then** each carries bucket lock and `protect`, and no P0-only token exists (S0.4 is superseded, greenfield, ADR-47)

**Verification:** Policy-pack tests; preview with a forced replace fixture; bucket-lock check

**Depends on:** S1.4

**Traces:** FR-4, FR-1, NFR-10

### S1.6 Rehearsal server in a second region

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** after M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want one Cloud VPS 8 NVMe in a second region created by the `rehearsal` stack, with the same firewall and cloud-init as the main nodes, so that cluster-wide changes have a place to be rehearsed and the site-loss restore has a target.

Scheduling note (PA9): this story follows M-WEB in the Pulumi queue, and the
main nodes do not wait for the rehearsal server. It starts after S39.8 and is
queued after S19.6 by rule (IR-120). Until it is applied, cluster-wide changes
are rehearsed in k3d and CI only, which is recorded as a risk of the
website-first order (R72, IR-119).

**Acceptance criteria:**

- **Given** the `rehearsal` stack, **When** the outputs are read, **Then** the server is in a region other than the main one and the location fee is in the ledger (R61)
- **Given** the chosen region sold out, **When** the stack is applied, **Then** the apply fails with the region named and nothing is created

**Verification:** Preview; stack output assertions

**Depends on:** S1.5, S1.8, S39.8

**Traces:** FR-2, FR-105, NFR-23

### S1.7 Main nodes: three Cloud VPS 8 NVMe

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want three Cloud VPS 8 NVMe nodes in the EU region on a monthly term, all k3s servers with embedded etcd, with the placement request to Contabo support recorded, so that one node loss leaves a working cluster.

**Acceptance criteria:**

- **Given** the `main` stack, **When** the stack outputs are read, **Then** sizes, count and term match FR-2
- **Given** a node stopped in the P1 drill, **When** the cluster is observed, **Then** it recovers within the target of NFR-39 (the drill of S29.4 provides the evidence)
- **Given** the answer of Contabo on placement, **When** it is recorded, **Then** R53 names whether the three servers sit on different hosts

**Verification:** Preview; node-loss drill of S29.4

**Depends on:** S1.8

**Traces:** FR-2, FR-10, NFR-2, NFR-23

### S1.8 Pinned k3s through cloud-init and the idempotent first-boot script

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want cloud-init user data that installs the pinned k3s (secrets encryption, embedded NetworkPolicy controller, `--etcd-s3` to R2) and an idempotent first-boot script that applies Argo CD in core mode, AppProjects, the root Application, the GitHub App credential and the sealing key, with the other two servers joining by token, so that a rebuilt cluster reaches a healthy root Application without a manual `kubectl`.

**Acceptance criteria:**

- **Given** a fresh node, **When** the script runs twice, **Then** the second run changes nothing and the root Application is Healthy
- **Given** the sealing key differing from the installed key, **When** the script verifies, **Then** it stops with an error and applies nothing further
- **Given** the user data, **When** it is scanned, **Then** it holds no plaintext secret, only a presigned R2 URL that expires within 1 hour and points to a per-node bootstrap object that the first-boot script deletes
- **Given** the first server reinstalled, **When** cloud-init runs, **Then** it joins the existing cluster with `--server` and the current cluster version, and never runs `--cluster-init`
- **Given** a change of the user data or the image id in code, **When** the preview runs, **Then** no server is replaced (`ignoreChanges` on `userData` and `imageId`) and upgrades go only through the system-upgrade-controller
- Amended on 2026-12-26 by the owner: upgrades go by the runbook and its record, without the system-upgrade-controller
- **Given** a reinstall after the first boot, **When** the reinstall script runs, **Then** it mints a new URL and bootstrap object and the node joins with the current version
- **Given** the rehearsal node reinstalled, **When** the reinstall script runs, **Then** it starts a new one-node cluster and does not try to join
- **Given** the main nodes built for M-WEB before the rehearsal server exists
  (S1.6 follows M-WEB), **When** the first-boot script runs, **Then** it needs
  no rehearsal resource, and the root Application reaches Healthy

- Amended by S4.4 (#422), 2026-12-20: **Given** the node public IPs (and a VPC or private CIDR, if any), **When** the nodes are created, **Then** S1.8 writes each as a `/32` (or the CIDR) into `cluster.nodeCidrs` of `platform/tenancy/values.yaml` in the same reviewed PR, before any tenant with the `external` egress class runs on real nodes; the external class already excludes RFC1918, `100.64.0.0/10` and `169.254.0.0/16`

**Verification:** Script unit tests (Python helper, 100 percent branch coverage); rebuild of the rehearsal cluster

**Depends on:** S1.5, S1.9, S4.2, S38.1

**Traces:** FR-7, FR-8, NFR-12, FR-29, NFR-13

### S1.9 Sealing key generation and custody

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** yes (key creation and custody by the owner as the only custodian, decided 2026-12-27; agents never see plaintext)

As a product owner, I want one bring-your-own sealing key per cluster generated once, held offline by the custodian and stored as an encrypted Pulumi secret, with strict scope (decided 2026-12-12), so that a rebuilt cluster unseals existing SealedSecrets and the main and rehearsal keys differ until a restore.

**Acceptance criteria:**

- **Given** the two clusters, **When** the keys are generated, **Then** they differ and the Pulumi secret equals the offline copy by fingerprint
- **Given** a cluster rebuild, **When** an existing SealedSecret is applied, **Then** it unseals, and a key with the wrong fingerprint is refused by the first-boot check
- **Given** a SealedSecret copied to another namespace, **When** it is applied, **Then** it does not unseal (strict scope)

**Verification:** Fingerprint comparison script; unseal check after the rebuild of S1.13

**Depends on:** S0.7

**Traces:** FR-38, NFR-12

### S1.10 Plan and apply through `/pulumi main` and `/pulumi rehearsal`

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** yes (`main` apply approval in the `infra-main` environment)

As a release manager, I want infrastructure changes to flow through the existing plan and apply controller, `rehearsal` on merge and `main` after human approval in the `infra-main` environment, so that no human runs `pulumi up` in CI.

**Acceptance criteria:**

- **Given** a merged PR, **When** the controller runs, **Then** `rehearsal` applies from the saved plan and `main` waits for approval
- **Given** a `main` apply without the environment approval, **When** it is attempted, **Then** the job does not run

**Verification:** Workflow test on a scratch stack; ruleset export

**Depends on:** S1.2

**Traces:** FR-4, NFR-29

### S1.11 Tunnel and probe outputs in place of Route53 health checks

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want stack outputs for the tunnel and the Better Stack and k6 probes on the public hostnames, so that a dead node or a dead tunnel is detected without Route53 health checks.

**Acceptance criteria:**

- **Given** the stack, **When** the probes are read, **Then** each public hostname has one external probe
- **Given** a stopped cloudflared replica, **When** a client probe runs, **Then** no request fails because the other replica answers

**Verification:** Preview; client probe during the P1 drill

**Depends on:** S1.7

**Traces:** FR-23, FR-54

### S1.12 Grow-rule dry run and the no-AWS audit

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want the add, remove and move paths of a fourth main node (or a move to Cloud VPS 12) drilled in a k3d cluster and on the rehearsal node, never by ordering and cancelling Contabo servers (a cancelled VPS bills to the end of its term and a destroy can return 422, R59), and an audit that no AWS provider or resource type exists in the projects, so that capacity can grow without redesign and the AWS surface stays at nothing (ADR-47).

**Acceptance criteria:**

- **Given** a k3d cluster built from the same join template and the grow flag, **When** a node is added and removed, **Then** it joins with the existing token and leaves cleanly, and the firewall peer list changes in the Pulumi preview
- **Given** the rehearsal node, **When** its server is reinstalled through the reinstall script, **Then** it starts a new one-node cluster and does not join, without a new order or a cancellation; the join of a main node is tested only in the k3d cluster (first criterion), and a real fourth VPS is ordered only when the grow rule triggers
- **Given** any AWS provider or resource type in a project, **When** the audit runs, **Then** it is reported and the PR check fails

**Verification:** Dry run in k3d and on the rehearsal node; audit script tests

**Depends on:** S1.11, S30.6, S3.7, S36.13, S39.8

**Traces:** FR-11, FR-6, NFR-41

### S1.13 Rebuild rehearsal from git and R2

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want a rehearsal that rebuilds a cluster from git and R2 in k3d and on the rehearsal node after a reinstall of its image through the reinstall script (no new order and no cancellation, R59), so that the loss of the cluster has a measured recovery time.

**Acceptance criteria:**

- **Given** the rehearsal stack, **When** it is rebuilt from a reinstalled node (a new one-node cluster started by the reinstall script from the latest etcd snapshot or from git, not a join) and in k3d, **Then** Argo CD syncs the platform and the PITR restore completes, and the elapsed time is recorded (input to NFR-40)
- **Given** the sealing key absent, **When** the rebuild starts, **Then** the first-boot script fails early, never half-applying
- **Given** a rehearsal node that was reinstalled, **When** the rebuild ends, **Then** the weekly copy of the R2 backups (OQ-HOST-2) is re-created and the next weekly job is checked

**Verification:** Timed rehearsal on the rehearsal node and in k3d

**Depends on:** S1.12

**Traces:** NFR-3, NFR-12

### S1.14 State export restore drill

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want a monthly drill that imports the age-encrypted stack export from the R2 bucket `pulumi-state-backup` into a self-managed file or R2 backend with a passphrase secrets provider, never into a Pulumi Cloud scratch stack (ADR-49), so that the state is restorable if the owner's account or token is lost.

**Acceptance criteria:**

- **Given** the latest export in R2, **When** the drill runs, **Then** a file-backend stack imports it with a custodian key, `pulumi preview` shows no difference and every secret decrypts
- **Given** an export older than 24 hours or with a bad checksum, **When** the drill runs, **Then** it fails and raises an alert

**Verification:** Drill script tests; drill record

**Depends on:** S1.13, S39.6

**Traces:** NFR-10

## Epic E2: In-cluster databases: CloudNativePG cluster `pg` (PostgreSQL 19), Pooler, backups, PITR

**Goal:** Turn the spike results of E25 and E31 into the production `databases` add-on: one cluster per environment, one database and login per service, the Pooler, continuous WAL archiving, PITR retention, alerts and the PostgreSQL 19 prod gate.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `user-service`, `core-service`, `api-gateway-service`
- **Phase:** P1 (stories in P1, P2, P3)
- **Depends on:** E4, E9, E25, E31
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#314`
- **FR and NFR coverage:** FR-5, FR-12 to FR-18, NFR-6, NFR-7, NFR-15, NFR-22, FR-108, FR-109, NFR-40
- **Stories:** 11 active (20 planned engineer-days)

### S2.1 `databases` add-on and CloudNativePG operator

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want the `databases` namespace with CloudNativePG 1.31 pinned in `versions.yaml` and synced by Argo CD, so that the operator runs under the platform's rules.

**Acceptance criteria:**

- **Given** the add-on, **When** it syncs, **Then** the operator is Healthy and pinned by digest
- **Given** an unpinned operator chart, **When** CI runs, **Then** it fails

**Verification:** kind install; versions check

**Depends on:** S4.3, S25.6

**Traces:** FR-12, FR-17

### S2.2 Cluster `pg` per environment

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the cluster `pg` with the PostgreSQL 19 settings of the spike, three instances in prod (one per node, anti-affinity, one synchronous standby; decided 2026-12-12) and one in test, `local-path` on the node NVMe, so that the cluster matches the proven configuration and survives the loss of a node (ADR-45).

**Acceptance criteria:**

- **Given** the spec, **When** it is applied, **Then** `SHOW data_checksums` returns `on` and the pod runs on the node labelled `vilna.io/data=true` in prod
- **Given** the prod PostgreSQL 19 gate not met, **When** P3 starts, **Then** the image tag is 18 and a recorded story schedules `pg_upgrade`

**Verification:** Spec diff against the spike; apply on test

**Depends on:** S2.1

**Traces:** FR-12, FR-17

### S2.3 Per-service databases, logins and password copy

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want databases `core`, `users`, `gateway` and one login each declared in the cluster spec, passwords as SealedSecrets copied by the replicator only to the owning namespace, so that services are isolated and a new service needs one entry.

**Acceptance criteria:**

- **Given** each login, **When** it connects to another database, **Then** it is refused
- **Given** the replicator, **When** Secrets are listed, **Then** each password Secret exists in exactly the owning namespace

**Verification:** Isolation test in CI; secret location test

**Depends on:** S2.2

**Traces:** FR-13, NFR-15

### S2.4 Pooler and the gateway's direct connection

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want the CNPG Pooler (PgBouncer, `rw`, transaction mode) for user-service and core-service, the gateway on the instance directly and notification-service with no database, so that pooling matches the spike.

**Acceptance criteria:**

- **Given** the Pooler, **When** a PHP test client runs prepared statements, **Then** they pass
- **Given** the gateway pointed at the Pooler, **When** its advisory-lock test runs, **Then** it fails, and the gateway values use the direct service
- **Given** one Pooler replica stopped under load, **When** clients retry, **Then** no request fails beyond the retry budget (S38.6)

**Verification:** psql tests in CI; values schema check

**Depends on:** S2.3

**Traces:** FR-14, FR-109

### S2.5 Backup plugin configuration and PITR retention

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the chosen backup plugin with WAL archiving and a daily base backup to Cloudflare R2 and PITR retention of 14 days in prod and 3 days in test, so that any point in the retention window can be restored.

**Acceptance criteria:**

- **Given** the plugin, **When** a day passes, **Then** WAL and a base backup exist in the `backups-pg` bucket
- **Given** daily base backups and a 14-day window in prod, **When** retention runs, **Then** the newest base backup older than the window and the WAL after it are kept (`repo1-retention-full-type=time`, `repo1-retention-full=14`, daily full), and the bucket has no expiry rule, only an abort-incomplete-multipart rule
- **Given** R2 unreachable, **When** archiving fails, **Then** the lag alert fires

**Verification:** Backup listing test; fault injection

**Depends on:** S2.2, S31.5

**Traces:** FR-15, NFR-6

### S2.6 Backup access key creation and sealing (R2 tokens)

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** yes (R2 token creation outside Pulumi and sealing by a maintainer)

As a product owner, I want the `cnpg-backup-<env>` access keys and the prod restore-drill user keys created outside Pulumi and sealed, so that no key material is in state or git in plaintext.

**Acceptance criteria:**

- **Given** the R2 tokens of S1.4, **When** a maintainer creates keys and seals them, **Then** SealedSecrets are committed and no plaintext is visible to agents
- **Given** a key found in state or git, **When** the scan runs, **Then** it fails the PR
- **Given** the R2 tokens, **When** their scope is read, **Then** each covers one cluster and one purpose (S38.4)

**Verification:** Secret scan; state scan

**Depends on:** S1.4, S2.1

**Traces:** FR-5, NFR-12, FR-108

### S2.7 Backup and archive alerts

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want alerts for WAL archive lag at 5 minutes, backup age and failed backups, so that failures page the agents like any alert.

**Acceptance criteria:**

- **Given** a forced archive lag, **When** vmalert evaluates, **Then** the alert fires and is routed to Alertmanager
- **Given** a healthy archive, **When** rules evaluate, **Then** nothing fires

**Verification:** vmalert rule unit tests

**Depends on:** S2.5, S9.2

**Traces:** NFR-6, FR-15

### S2.8 First PITR restore to a timestamp in prod and test

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** yes (manual drill in P1)

As an SRE, I want a PITR restore to a chosen timestamp into a scratch cluster, so that the backup chain is proven before data exists.

**Acceptance criteria:**

- **Given** a recorded timestamp, **When** the restore runs, **Then** each service database matches the expected rows
- **Given** a test timestamp 2 days 23 hours old once test holds 3 days of backups, **When** the restore runs, **Then** it succeeds from the base backup that precedes the window (the prod boundary restore is in S22.3)
- **Given** a timestamp outside retention, **When** the restore runs, **Then** it fails clearly

**Verification:** Manual drill record (runbook of S22.1)

**Depends on:** S2.5

**Traces:** FR-15, FR-16, NFR-7

### S2.9 PostgreSQL 19 prod gate decision and `pg_upgrade` path

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 2 days · **Human-only:** yes (gate decision)

As a product owner, I want the gate decision recorded at the start of P3 and an in-place `pg_upgrade` runbook with a dry run on test, so that prod never starts on a PostgreSQL release that fails the gate.

**Acceptance criteria:**

- **Given** 19.1 released and CloudNativePG 1.31 stable, **When** the gate is checked, **Then** prod uses PostgreSQL 19
- **Given** a gate not met, **When** prod data moves, **Then** prod uses 18, the `pg_upgrade` dry run on test is recorded here, and the production upgrade is the separate story S2.11 with a restore drill before and after

**Verification:** Decision record; dry run on test

**Depends on:** S2.2

**Traces:** FR-17

### S2.10 Scale-out path and replica dry run

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the documented scale-out path (replicas, read routing, bigger instance, own cluster, Citus) and a dry run of `instances: 2` in test, so that growth does not need a rewrite.

**Acceptance criteria:**

- **Given** the cluster, **When** `instances` is set to 2 in test, **Then** a replica joins and is removed again without data loss
- **Given** a load below the measured threshold, **When** the doc is read, **Then** no scale-out step is recommended

**Verification:** Dry run; doc review

**Depends on:** S2.4

**Traces:** FR-18, NFR-22

### S2.11 Production upgrade from PostgreSQL 18 to 19 (only if the S2.9 gate failed)

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 3 days · **Human-only:** yes (a human approves and runs the production upgrade)

As a platform maintainer, I want the production in-place `pg_upgrade` from PostgreSQL 18 to 19 as its own story, run only when the gate of S2.9 (planning assumption PA1, R40) was not met at the start of P3 and prod therefore started on 18, with a restore drill before and after, so that prod reaches 19 once 19.1 and CloudNativePG 1.31 are stable, without a dump and restore,
and the test dry run of S2.9 stays a separate record.

**Acceptance criteria:**

- **Given** the gate record of S2.9 says that prod runs PostgreSQL 19, **When** the P3 exit review runs, **Then** this story is recorded as not applicable with that record and no upgrade runs
- **Given** prod on 18 and the gate now met, **When** the upgrade is approved, **Then** a restore drill passes before it (the procedure of S22.1), the in-place `pg_upgrade` runs with the runbook proved by the dry run of S2.9, and a second restore drill passes after it
- **Given** a failed check after the upgrade, **When** it is detected, **Then** prod is restored from the pre-upgrade backup to 18 and the owner is told

**Verification:** Both restore drill records; the upgrade record; the P3 exit record

**Depends on:** S2.9, S22.3

**Traces:** FR-17, FR-16, FR-15

## Epic E3: Edge and DNS: fresh Cloudflare DNS, the tunnel path, origin certificates

**Goal:** Install the chosen edge behind the Cloudflare Tunnel, issue origin certificates by DNS-01, create the Cloudflare zone, the records and the holding page fresh (nothing is copied from Route53), and rehearse the first serve on the test zone. Amended on 2026-12-12 (hosting round): ADR-43 replaces the Route53, ServiceLB and HTTP-01 design. Amended on 2026-12-12 (greenfield round): the zone copy, the Terraspace freeze and the IAM stories are superseded (ADR-47); the name servers are moved by the owner (S39.3).

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `crm`, `website`
- **Phase:** P1 (stories in P0, P1, P2, P3)
- **Depends on:** E1, E9, E26, E30
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#315`
- **FR and NFR coverage:** FR-19 to FR-24, FR-70 to FR-72, FR-74, FR-107, NFR-4, NFR-16
- **Stories:** 4 active, 8 superseded (8 planned engineer-days)

### S3.1 Edge install from the ADR behind the tunnel

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the chosen edge behind the cloudflared tunnel (the edge Service is the only tunnel target), one replica in test and two in prod, so that every host has an entry point and no node port is public.

**Acceptance criteria:**

- **Given** the cluster, **When** the edge is synced, **Then** each public hostname reaches a test backend through Cloudflare and the tunnel, and a direct request to a node address on 80 or 443 gets no answer
- **Given** the edge pod without a PodDisruptionBudget or two prod replicas on different nodes, **When** CI renders, **Then** it fails
- **Given** the edge install, **When** platform values are rendered, **Then** cloudflared runs in its own `cloudflared` namespace (not in `edge`), NetworkPolicies admit ingress to the edge only from that namespace, and the edge always overwrites the client-address header from `CF-Connecting-IP`; no pod CIDR is published (k3s with flannel has one cluster pod CIDR and unstable pod IPs)
- Amended (#375), 2026-12-23: the edge overwrites no client-address header, because Traefik cannot. The owner accepted that a backend reads `CF-Connecting-IP` itself, with the four conditions of `docs/edge.md`, "Client address" (ADR-52, open point 1)

**Verification:** kind and k3d conformance suite; external probe

**Depends on:** S4.10, S26.5

**Traces:** FR-19, FR-20, FR-21

### S3.2 Origin certificates by DNS-01 and the HTTPS policy

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want certificates for origin hostnames issued by cert-manager DNS-01 with the Cloudflare solver (a token scoped to the zone), HTTP to HTTPS redirect and TLS 1.2 or higher at Cloudflare, HTTP/3 off, so that public TLS ends at Cloudflare and every origin hostname that needs a certificate has one.

**Acceptance criteria:**

- **Given** an origin host, **When** a Certificate is requested, **Then** it issues by DNS-01 in test staging first
- **Given** a plain HTTP request to a public host, **When** it reaches Cloudflare, **Then** it is answered with a permanent redirect to HTTPS and no content (S36.9)
- **Given** the solver token, **When** its scope is read, **Then** it covers the zone only
- **Given** a TLS 1.1 client on the HTTPS origin listener of the edge (Traefik `TLSOption` `minVersion: VersionTLS12`), **When** it connects, **Then** the handshake fails, and a TLS 1.2 client negotiates ALPN `h2` or `http/1.1` (moved from S36.9 AC3 on 2026-12-21: the edge had no HTTPS origin listener when S36.9 was built)
- **Given** a request whose header field name is not `[-A-Za-z0-9]+`, **When** it reaches the edge, **Then** the header is dropped or the request is refused, matching ALB `drop_invalid_header_fields` (PM-86, US-P-20; moved from S36.9 on 2026-12-21)

**Verification:** Staging issuance in test; route tests; conformance tests for the origin TLS floor, ALPN and invalid header names

**Depends on:** S3.1, S4.11

**Traces:** FR-24

### S3.3 Route53 zone export and the Cloudflare record file (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no Route53 zone to export; the Cloudflare records are created fresh by the pipeline (S3.7, S39.7).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-70, FR-23 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.4 Test zone copy, comparison and name-server move (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no zone copy to compare; the name servers are moved by the owner by hand (S39.3).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-70, FR-23, FR-71 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.5 Freeze only the Terraspace infra pipeline before the first zone import (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no Terraspace pipeline to freeze.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-71 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.6 Prod zone copy, comparison, name-server move and zone-block removal (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no prod zone copy or zone block to remove; the name-server move is the human step S39.3.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-70, FR-23, FR-71, NFR-16 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.7 Proxied records at the tunnel

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want fresh proxied records for `api`, `flags`, `shadow-api` and their test twins (all first-level names, covered by Universal SSL) that point at the tunnel, and the records of `app`, apex, `www` and their test twins pointing at the holding page until the first serve of S18.6 and S19.6,
all owned by Pulumi and created by the pipeline of S39.7 (nothing is copied from Route53 and no `app-k8s` host exists), so that clients reach the cluster through Cloudflare and a dead node needs no DNS change.

**Acceptance criteria:**

- **Given** the records, **When** `dig` runs, **Then** Cloudflare answers for every proxied host
- **Given** the frontend hosts `app`, apex and `www` (and their test twins), **When** S3.7 is applied, **Then** they serve the holding page of S39.12, and a plan that promotes the route of one of them to the site Rollout before S18.6 or S19.6 is rejected
- **Given** one main node stopped, **When** a client probe runs, **Then** no request fails and no record changes (NFR-4)

**Verification:** dig and probe during the node-loss drill

**Depends on:** S1.11, S39.7

**Traces:** FR-23, FR-107, NFR-4

### S3.8 IAM access inventory and principal disposition (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no IAM estate to inventory (the owner removed it).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-72, NFR-16 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.9 Rebuild the kept IAM principals in bootstrap (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: no IAM principals are rebuilt; human access is the provider accounts only (S36.24).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-72, NFR-16 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.10 Public hosts: app, apex, www and the restricted flags route

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want HTTPRoutes for `app`, apex and `www` and the `flags.<domain>` route limited to `POST /ofrep/v1/evaluate/*` with a local rate limit and CORS, so that no platform UI or flag definition is exposed.

Scheduling note (PA9): for M-WEB this story serves the `app`, apex and `www`
hosts without the restricted flags route. The flags route and its CORS check
(the first and third criteria below) are the second part, which waits for S9.6
after M-WEB; S0.9 requires S9.6 for it, and the P1 exit item is unchanged.

**Acceptance criteria:**

- **Given** the routes (second part, after M-WEB and S9.6), **When** other
  flag paths are requested, **Then** they return an error
- **Given** a scan of public hosts, **When** it runs, **Then** no platform UI or kube API is reachable
- **Given** (second part, after M-WEB and S9.6) a browser page on the app
  origin in test, **When** it posts an OFREP evaluation to `flags.<domain>`,
  **Then** the test flag evaluates, and a request from an unlisted origin is
  refused by CORS (P1 exit item)
- **Given** M-WEB without the flags route, **When** `flags.<domain>` is
  requested, **Then** the edge answers an error and no flag definition is
  exposed, while `app`, the apex and `www` answer from the holding-page route

**Verification:** Route tests; external scan; browser evaluation check

**Depends on:** S3.2

**Traces:** FR-22

### S3.11 Record switch tooling and rollback rehearsal on a test-zone record (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no old distribution to switch from; the first serve is S18.6 and S19.6, rehearsed on the test zone there.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-74, FR-107 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S3.12 SES identity and DKIM ownership (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: SES is gone with the AWS accounts; mail goes through the SMTP relay of S39.14.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-70, FR-6 (kept for history; the active stories of the same requirement are in the coverage matrix)

## Epic E4: In-cluster platform add-ons and version-pin policy

**Goal:** Deliver `platform/versions.yaml`, the app-of-apps tree, the core add-ons, the per-service namespace and tenancy templates, k3s upgrade Plans, licence and language checks, and the memory budget, all installed by Argo CD.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1
- **Depends on:** E1, E26
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#316`
- **FR and NFR coverage:** FR-7, FR-9, FR-13, FR-20, FR-24, FR-26 to FR-29, FR-37, FR-38, NFR-11 to NFR-13, NFR-19, NFR-28, NFR-29, NFR-31, NFR-32, FR-106
- **Stories:** 11 active (22 planned engineer-days)

### S4.1 `platform/versions.yaml` and its CI

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want one pin file with chart version, chart digest and app image digests, a 14-day age rule, rendered diffs, `kubeconform` and policy fixtures, and Renovate with one PR per add-on, so that no floating or fresh version reaches a cluster.

**Acceptance criteria:**

- **Given** a bump PR, **When** CI runs, **Then** it renders test and prod output, posts the diff and runs `kubeconform` and the fixtures
- **Given** a floating tag or a version younger than 14 days, **When** CI runs, **Then** it fails

**Verification:** Python helper unit tests (100 percent branch coverage); CI run on a fixture PR

**Depends on:** none

**Traces:** FR-26, NFR-28, NFR-29

### S4.2 Platform tree, app-of-apps and Argo CD core mode

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want `platform/root`, `platform/projects`, `platform/applicationsets/addons.yaml` and Argo CD core mode installed by first boot, so that everything after first boot is applied by Argo CD.

**Acceptance criteria:**

- **Given** the root Application, **When** it syncs, **Then** every add-on Application is Healthy and values match the table of strategy section 3.3
- **Given** an Application writing outside its AppProject, **When** it syncs, **Then** Argo CD rejects it

**Verification:** kind and k3d install in CI; sync status check

**Depends on:** S4.1

**Traces:** FR-7, FR-27

### S4.3 Core add-ons: Rollouts, cert-manager, Sealed Secrets, replicator, metrics

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want Argo Rollouts with the Gateway API plugin, cert-manager, Sealed Secrets with the fixed key and `--key-renew-period=0`, kubernetes-replicator and metrics-server installed from pins, so that the building blocks of every later story exist.

**Acceptance criteria:**

- **Given** the install, **When** Sealed Secrets starts, **Then** the renew period is 0 and an existing SealedSecret unseals
- **Given** a repository scan, **When** it runs, **Then** no plaintext secret is found

**Verification:** Argo sync check; unseal test; secret scan in CI

**Depends on:** S4.2, S1.9

**Traces:** FR-38, FR-27, FR-24, NFR-12

### S4.4 Namespace and tenancy templates

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a security reviewer, I want per-service namespaces with default-deny NetworkPolicy, the egress template by destination class, ResourceQuota, LimitRange, Pod Security `restricted`, labels and an AppProject limited to its namespace and three kinds in `kafka`, so that every service starts isolated.

**Acceptance criteria:**

- **Given** a service namespace, **When** a denied connection is attempted in CI, **Then** it fails, and the positive egress cases (metrics push, flag evaluation, SMTP, route Job, R2 backup) pass
- **Given** an AppProject write outside its scope, **When** it syncs, **Then** it is rejected, and no rule allows `169.254.169.254`
- **Given** the namespace templates, **When** rendered, **Then** a NetworkPolicy admits ingress to the gateway only from the `edge` namespace (a namespace selector, no CIDR), and the gateway control ingress on port 8081 is a template rule

**Verification:** k3d NetworkPolicy tests with kube-router; AppProject fixtures

**Depends on:** S4.2

**Traces:** FR-29, FR-13, NFR-13

### S4.5 k3s upgrade Plans from git

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want system-upgrade-controller Plans (rehearsal cluster first, main cluster two weeks later, server before agent, one minor at a time) with an etcd snapshot before each main-cluster upgrade and a CI check on the pinned minor age, so that k3s stays within 90 days of the Kubernetes minor.

**Acceptance criteria:**

- **Given** a Plan merged for the rehearsal cluster, **When** the main cluster is queued, **Then** the main-cluster Plan waits two weeks and records the snapshot id
- **Given** the pinned minor older than 90 days, **When** CI runs, **Then** it fails

- Amended, 2026-12-26 (S4.5, #423): no upgrade controller. The runbook and the record of `scripts/k3s_upgrades.py` keep the order, the two weeks and the snapshot.

**Verification:** Plan render tests; age check unit tests

**Depends on:** S4.2

**Traces:** FR-9

### S4.6 Platform tracks `main` and `deploy/prod`

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As a release manager, I want the root Applications of test to track `main` and of prod to track `deploy/prod`, with a soak record template, so that platform changes follow the same model as services.

**Acceptance criteria:**

- **Given** a merged bump, **When** test syncs, **Then** the revision appears in test and prod stays on `deploy/prod`
- **Given** a bump without a soak record, **When** the prod ref move is requested, **Then** the template check fails

- Amended, 2026-12-27 (S4.6, #424): prod stays on `main` for now. The owner looks again before the first service with data runs in prod.

**Verification:** Root Application render test; template lint

**Depends on:** S4.2

**Traces:** FR-28

### S4.7 Licence and language-policy checks

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a security reviewer, I want a reviewed licence table and a component-language table checked on every PR that changes `versions.yaml`, so that SSPL, BSL and unreviewed AGPL components never enter the bundle.

**Acceptance criteria:**

- **Given** a change to `versions.yaml`, **When** CI runs, **Then** the licence table is regenerated and diffed
- **Given** a component with an SSPL or BSL licence or a language outside Rust, Go and the four exceptions, **When** CI runs, **Then** it fails unless a recorded exception exists

**Verification:** Python helper tests with fixture manifests

**Depends on:** S4.1

**Traces:** NFR-31, NFR-32

### S4.8 Add-on exemption register and digest rules

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want a register of documented admission exemptions for upstream add-ons and digest pins for every add-on image, so that add-ons run under enforcement from P2 without silent exceptions.

**Acceptance criteria:**

- **Given** an add-on image that cannot run non-root, **When** it is added, **Then** the register holds its reason and the policy fixtures admit it
- **Given** an add-on image referenced by tag only, **When** CI runs, **Then** it fails

**Verification:** Fixture tests in k3d

**Depends on:** S4.1

**Traces:** FR-37, NFR-11

### S4.9 Memory budget and capacity recheck

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want requests set so that, with one node assumed down, requests stay under 60 % of memory and 70 % of CPU of the remaining nodes (about 17.5 GB steady and 21 GB peak against 72 GB), with the 0.50 GB of api-gateway covering both its decision and control workloads, and a recheck in P3, so that R27 (tight memory) is controlled.

**Acceptance criteria:**

- **Given** the installed add-ons, **When** requests are summed per node, **Then** they stay within the budget
- **Given** a sum over the budget, **When** CI renders, **Then** the check fails and names the add-on
- **Given** the gateway decision and control workloads, **When** their requests are summed, **Then** together they stay within the 0.50 GB of the budget, and the core-service workers are added once the S15.3 measurement is recorded (decision C2)
- **Given** the quotas and PriorityClasses of S38.5, **When** the request totals are checked, **Then** test requests fit the test quota and prod requests alone stay under the grow-rule thresholds

**Verification:** Render sum script tests; measurement report at P3 exit

**Depends on:** S4.3, S30.5

**Traces:** NFR-19, NFR-28, FR-106

### S4.10 Edge exposure switch and `hostPort` policy

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want `edge.mode=tunnel` (a ClusterIP edge behind cloudflared) as the default, `edge.mode=hostPort` and ServiceLB as client switches only, and a ValidatingAdmissionPolicy limiting `hostPort` to 80 and 443 in the `edge` namespace, so that the edge cannot be abused to expose other ports.

**Acceptance criteria:**

- **Given** a pod outside `edge` requesting `hostPort`, **When** it is admitted, **Then** it is rejected
- **Given** the default values, **When** rendered, **Then** `edge.mode=tunnel` with a ClusterIP edge Service is rendered and no ServiceLB or `hostPort` is used; ServiceLB with `externalTrafficPolicy: Local` appears only when a client sets that switch

**Verification:** Policy fixture tests in k3d

**Depends on:** S4.3, S26.5

**Traces:** FR-20

### S4.11 Cert-manager issuers as platform values

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want staging and prod ClusterIssuers that use Cloudflare DNS-01 and reference the zone-scoped solver token in a SealedSecret in `cert-manager` (the only issuers with a secret reference) and a client-configurable issuer set (HTTP-01, private CA) that has none, and a certificate expiry alert 14 days ahead, so that origin certificates issue on Cloudflare and a
client without Cloudflare needs no cloud credentials.

**Acceptance criteria:**

- **Given** the default issuers, **When** rendered, **Then** each of the staging and prod Cloudflare DNS-01 issuers carries exactly one `secretRef`, the same solver token Secret, and the token's scope is the zone only (S3.2)
- **Given** the client-switch issuers (HTTP-01 and private CA), **When** rendered, **Then** no `secretRef` is present
- **Given** a certificate within 14 days of expiry, **When** the rule evaluates, **Then** the alert fires

**Verification:** Render tests; alert rule test with a fixture

**Depends on:** S4.3

**Traces:** FR-24, FR-20

## Epic E5: Kafka and Valkey platform contracts: topic and envelope conventions, ACL isolation, drills

**Goal:** Deliver the shared eventing and cache contracts on top of the Kafka chart: the two Valkey instances with ACL users, the event envelope schema and outbox rules, topic-prefix enforcement and the recovery drills.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `user-service`, `core-service`, `api-gateway-service`, `notification-service`
- **Phase:** P1
- **Depends on:** E4, E27
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#317`
- **FR and NFR coverage:** FR-29 to FR-34, NFR-8, NFR-15, FR-109
- **Stories:** 6 active (12 planned engineer-days)
- **Repo bundle slices:** api-gateway-service `specs/29-k8s-migration/` (Epic 5 slices S5.1 to S5.6 of the gateway)

### S5.1 Valkey standalone and history instances

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want `valkey` standalone with ACL users and prefixes `us:`, `cs:`, `rl:` and `valkey-history` in one-shard cluster mode with prefix `nh:`, each with `maxmemory` about 100 MB, so that caches and history are isolated per consumer.

**Acceptance criteria:**

- **Given** each consumer's ACL user, **When** it touches another prefix, **Then** the command is denied
- **Given** a Valkey outage in test, **When** each consumer runs, **Then** it keeps serving without the cache

**Verification:** kind test with ACL clients; outage test

**Depends on:** S4.3

**Traces:** FR-34, NFR-15

### S5.2 Event envelope schema, naming and outbox rules

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the JSON schema in `contracts/event-envelope/`, the naming rule `<producer-context>.<stream>.v<major>`, UUID v7 ids, retry and DLQ topics (the `user.events` DLQ is stored in PostgreSQL) and the outbox requirement, so that all services speak one event format.

**Acceptance criteria:**

- **Given** an event, **When** the schema lint runs in CI, **Then** a valid envelope passes
- **Given** a breaking change to the schema, **When** CI runs, **Then** it fails because only additive changes are allowed
- **Given** the `user.events.v1` stream, **When** a consumer cannot process an event, **Then** the failed event lands in the PostgreSQL dead-letter store of the consumer and not on a Kafka DLQ topic

**Verification:** Schema lint tests (Python helper)

**Depends on:** S4.1

**Traces:** FR-32

### S5.3 Kafka platform guardrails

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want Kafka namespace and policies plus tests that no operator CRD and no external listener exist, and a render check that rejects topic names without the service prefix, so that the Kafka platform keeps its intended shape.

**Acceptance criteria:**

- **Given** the cluster, **When** the guardrail test runs, **Then** no Strimzi CRD or external listener exists
- **Given** a service chart declaring `orders.x.v1` while named `user-service`, **When** `service-ci.yml` renders, **Then** it fails
- Amended by S4.4 (#422), 2026-12-20: **Given** namespaces `kafka` and `kafka-test`, **When** an object is created or updated whose Argo CD tracking annotation (`argocd.argoproj.io/tracking-id`) names an Application other than the Kafka add-on, **Then** the ValidatingAdmissionPolicy `vilna-kafka-tenant` (bound with `validationActions: [Deny]` from the day it ships) admits it only if: its kind is Job, ConfigMap or SealedSecret; its name is `provision-<svc>` (Job and ConfigMap) or `kafka-user-<svc>` (SealedSecret), with `<svc>` derived from the tracking annotation's Application name; it is not the ConfigMap `kafka-grants`; a Job uses the fixed `serviceAccountName` `kafka-provision` and the pinned Kafka tools image; and every Secret or ConfigMap reference of the Job (volumes, `envFrom`, `env.valueFrom`) names only `provision-<svc>`, `kafka-user-<svc>` or the shared CA ConfigMap. S4.4 rejects `kafka: true` in the real tenant catalog (TN001) until this policy enforces; lifting that block depends on this AC
- Amended (#923), 2026-12-27: the Job is named `provision-<svc>-<10 hexadecimal characters>`, another name for each release, because Argo CD can judge a hook by an older Job with the same name. The ConfigMap keeps `provision-<svc>`. The policy also admits the Job `provision-<svc>` of library charts before 0.14.0, until no service pins one (`docs/vilna-service-chart.md`, "Names of the hook Jobs")

**Verification:** kind test; render test; admission fixtures for `vilna-kafka-tenant`

**Depends on:** S27.1, S7.6

**Traces:** FR-29, FR-30, FR-31, NFR-13

### S5.4 Kafka restore drill

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** yes (manual drill in P1)

As an SRE, I want a drill that deletes the cluster in test, restores from a snapshot or re-produces from the outbox and checks the gateway state, so that R22 is exercised before any data matters.

**Acceptance criteria:**

- **Given** the test cluster, **When** it is deleted and restored, **Then** topics and ACLs return and the gateway state matches
- **Given** a stateful topic without an outbox, **When** restored from a 24-hour-old snapshot, **Then** the data-loss window is recorded as accepted
- **Given** one Kafka broker stopped with producers on `acks=all`, **When** it returns, **Then** it re-replicates and no acknowledged write is lost (S38.6)

**Verification:** Manual drill record in P1

**Depends on:** S27.5, S5.2

**Traces:** FR-33, NFR-8, FR-109

### S5.5 Valkey loss drill

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As an SRE, I want a Valkey loss drill in test, so that the accepted loss of read and delete state is demonstrated.

**Acceptance criteria:**

- **Given** `valkey-history` emptied, **When** a history-consumer fixture restarts (the real notification-service repeats the drill in the P2 rehearsal), **Then** history rebuilds from Kafka
- **Given** read marks stored only in Valkey, **When** the loss occurs, **Then** they reset, which is recorded as accepted

**Verification:** Drill record

**Depends on:** S5.1

**Traces:** FR-34

### S5.6 Cross-service ACL isolation tests

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want Kafka and Valkey isolation tests run in CI for every service entry, so that NFR-15 stays true as services are added.

**Acceptance criteria:**

- **Given** a new service entry, **When** the test runs, **Then** it cannot read another service's topics or keys
- **Given** an ACL widened to wildcard, **When** the test runs, **Then** it fails

**Verification:** CI test

**Depends on:** S27.4, S5.1

**Traces:** NFR-15, FR-29

## Epic E6: Supply chain: multi-arch publish workflow, cosign, SBOM, policy-controller, admission policies

**Goal:** Provide the reusable `service-publish.yml`, dual cosign signing, SBOM and provenance, the `ClusterImagePolicy`, the ValidatingAdmissionPolicies (warn in P1, enforce from P2) and the Trivy and ECR rules.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** all service repositories
- **Phase:** P1 (stories in P1, P2)
- **Depends on:** E4
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#318`
- **FR and NFR coverage:** FR-35 to FR-37, FR-39, FR-40, FR-45, FR-78, NFR-11, NFR-14
- **Stories:** 8 active (22 planned engineer-days)
- **Repo bundle slices:** rust-service-template `specs/13-k8s-deploy-contract/` (S6.1, S6.2 template slices)

### S6.1 `service-publish.yml`: multi-arch build, SBOM, provenance

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a release manager, I want a reusable workflow that builds amd64 and arm64 images, generates an SBOM with syft and SLSA provenance and pushes by digest to GHCR, so that every service publishes the same way.

**Acceptance criteria:**

- **Given** a service push to `main`, **When** the workflow runs, **Then** `ghcr.io/vilnacrm-org/<svc>@sha256` exists with both architectures and an SBOM
- **Given** a build failure on one architecture, **When** the workflow ends, **Then** nothing is pushed

**Verification:** Workflow test repository

**Depends on:** S4.1

**Traces:** FR-35, FR-39

### S6.2 Dual cosign signing, attestation and chart push

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** yes (cosign key custody is a human step)

As a release manager, I want keyless and key cosign signatures of the image and chart, attested SBOM and provenance, and the OCI chart push, so that clients can verify offline with the key and online keylessly.

**Acceptance criteria:**

- **Given** a published digest, **When** both signatures are verified, **Then** they verify, and the attestations are present
- **Given** the key unavailable, **When** the workflow runs, **Then** it fails rather than publishing keyless only

**Verification:** cosign verify in CI

**Depends on:** S6.1

**Traces:** FR-35, FR-78

### S6.3 Release PR writes only `release.yaml`

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a release manager, I want a bootstrap-infrastructure workflow `release-pr.yml` that runs with the org App token and opens a release PR changing only `deploy/chart/release.yaml` with the chart version and digest, triggered by a dispatch of the App `vilna-release-trigger` (actions write on bootstrap-infrastructure only; its key is a secret of the publish environment of each service repository, `main` only) from a dedicated job of the service publish flow that has no checkout and no build steps and only dispatches `release-pr.yml`, passing the service, the digest and the attestation reference, so that git carries only the release record, the org App key never leaves bootstrap-infrastructure and the `vilna-dispatch` key never enters a service repository.

**Acceptance criteria:**

- **Given** a publish, **When** the release PR opens, **Then** it changes only `release.yaml`
- **Given** a newer release, **When** it opens, **Then** older open release PRs are superseded
- **Given** the publish flow, **When** the dedicated trigger job is inspected, **Then** it has no checkout and no build step, it uses only the key of `vilna-release-trigger`, and it dispatches only `release-pr.yml`
- **Given** a dispatch of `release-pr.yml` with the service, the digest and the attestation reference, **When** the workflow runs, **Then** it verifies the attestation before it opens the PR (the attestation subject is `ghcr.io/vilnacrm-org/<service>` and its signer is that service's `service-publish.yml` on `refs/heads/main`), and a dispatch with a missing, invalid or forged reference opens nothing, so a forged dispatch gains nothing
- **Given** a dispatch for service X whose attestation subject or signer belongs to another service, **When** the workflow runs, **Then** it opens nothing (cross-service fixture)
- **Given** a digest whose `source-sha` does not descend from the `source-sha` of the current release, **When** the workflow runs, **Then** it refuses the dispatch and opens nothing (anti-downgrade fixture)
- **Given** a dispatch of `release-pr.yml` by an actor that is not the `vilna-release-trigger` bot or a maintainer, **When** the guard job runs, **Then** the workflow refuses and does nothing (the workflow is on the guarded inventory of S37.2)
- Amended by the owner, 2026-12-22 (S6.3, #438): no App `vilna-release-trigger` and no trigger job. `release-pr.yml` looks for new builds on a schedule, finds them by the registry tags `source-<sha>` and trusts only the verified digests; maintainers may dispatch it with a service and a source commit, never with a digest. The release PR is opened by the App `vilna-release`, whose key lives in the environment `release` of bootstrap-infrastructure. Reasons and the remaining criteria: `specs/issue-438-release-pr/architecture.md`.

**Verification:** Workflow test with fixtures for a cross-service dispatch and for a downgrade

**Depends on:** S6.2, S37.2

**Traces:** FR-45, FR-35

### S6.4 policy-controller and `ClusterImagePolicy`

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 5 days · **Human-only:** no

As a security reviewer, I want policy-controller with a policy verifying the certificate SAN of `service-publish.yml@refs/heads/main`, the GitHub OIDC issuer, the exact repository list, `refs/heads/main` and the `push` trigger, so that only images from approved builds run.

**Acceptance criteria:**

- **Given** a signed image from the main push of a listed repo, **When** admitted, **Then** it is accepted
- **Given** a branch build, an unlisted repo, a `workflow_dispatch` run or an unsigned image, **When** admitted, **Then** each is rejected
- Amended (#439), 2026-12-22: a list of image names comes first, as a part of the add-on `admission-policies`. In a service namespace it admits only the image of that service by digest and a short reviewed list. It checks no signature, so it does not replace this story: both criteria above stay open until policy-controller is there. It starts in `[Warn, Audit]` in test and prod, and TN016 refuses the first service until it is in `Deny` (`docs/admission-policies.md`).
- Amended (#439), 2026-12-23, after the security review of #872: **Given** Argo Rollouts, which may create Jobs in the namespace of the website for the synthetic load (S9.9), **When** it creates a Job there, **Then** the policy `vilna-tenancy-load-jobs` admits it only with the pinned k6 image, `automountServiceAccountToken: false`, the default ServiceAccount, no Secret, no volume except `emptyDir` and the ConfigMap of the load, the arguments, mount paths and variables of the library chart, no `command`, hook or probe, the class `vilna-test`, no choice of a node, and the label of the load as the only label `vilna.io/egress*`; **When** a pod with that label runs another image, **Then** `vilna-tenancy-images` rejects it. Both have the mode of the image list
- **Given** the k6 image, which has no signature of ours, **When** policy-controller checks signatures, **Then** its exemption names exactly the digests in `images.load`, and no tag, wildcard or repository
- Amended (#439), 2026-12-23: the add-on `policy-controller` is prepared and off everywhere. The namespace is `policy-controller`, not `cosign-system`. It selects the service namespaces, no label `policy.sigstore.dev/include`. A policy demands the SLSA provenance of `service-publish.yml` for the right repository, branch and trigger, because v0.15.1 cannot check a signature in the new bundle format. The workflow may be at `main` or at a reviewed commit of `platform/signing/workflow-commits.txt`, since services pin a commit. The owner turns it on: `warn`, then `enforce` (`docs/image-signatures.md`)

**Verification:** k3d admission fixtures; P1 test cluster

**Depends on:** S4.3, S6.2

**Traces:** FR-36, NFR-11

### S6.5 ValidatingAdmissionPolicies

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a security reviewer, I want VAPs for `@sha256` references, no `:latest`, resource requests, non-root, read-only root filesystem and rejection of Secrets with data created by Argo CD from a service repository, so that pod hygiene is enforced, not requested.

**Acceptance criteria:**

- **Given** each fixture, **When** admitted, **Then** it is admitted or denied as expected
- **Given** a Secret with data created by the Argo CD controller from a service repository, **When** applied, **Then** it is rejected
- Amended by S4.4 (#422), 2026-12-20: **Given** a namespace labelled `vilna.io/tier=service`, **When** a RoleBinding is admitted, **Then** the ValidatingAdmissionPolicy `vilna-tenancy-rbac` admits it only if its `roleRef` is a namespaced Role or the ClusterRole `view`; **When** a Role is admitted, **Then** it is rejected if any rule grants a write verb (`create`, `update`, `patch`, `delete`, `deletecollection`, `bind`, `escalate` or `*`) on `networkpolicies`, `resourcequotas`, `limitranges`, `roles` or `rolebindings`, or uses `*` in `resources` or `apiGroups`. Unlike the rest of S6.5, which warns until S6.6, `vilna-tenancy-rbac` is bound with `validationActions: [Deny]` from the day S6.5 ships, and S6.5 must ship before S8.1 deploys the first service. It closes the runtime RBAC path around the S4.4 rule that service AppProjects cannot write NetworkPolicy, ResourceQuota or LimitRange through Argo CD.
- Amended by S4.4 (#422), 2026-12-20: **Given** a namespace labelled `vilna.io/tier=service`, **When** a Service with a non-empty `spec.externalIPs` is created or updated, **Then** the sibling policy `vilna-tenancy-externalips` rejects it (`validationActions: [Deny]` from the day S6.5 ships, like `vilna-tenancy-rbac`), closing CVE-2020-8554 traffic interception
- Amended by S6.5 (#440), 2026-12-22: `vilna-tenancy-rbac` and `vilna-tenancy-externalips` ship first, as the add-on `admission-policies`. They start with `[Warn, Audit]` in test and prod instead of Deny from the first day, because the live objects are checked before a policy may refuse them (`docs/admission-policies.md`). Each environment must be in `Deny` before S8.1 deploys the first service there. `vilna-tenancy-rbac` admits only ServiceAccounts of the same namespace as subjects, plus the exact RoleBindings that the platform writes for Traefik, Argo Rollouts and kube-state-metrics. The same two policies exist for the namespace of the holding page, selected by its name. The other policies of this story are not built yet. Owner decision of 2026-12-22: a third policy, `vilna-route-secrets`, refuses every Secret in the namespaces of the website and the holding page, because Traefik may list Secrets there.
- Amended (#440), 2026-12-23: the policies for pods, holding page, Secrets and platform images are prepared in `[Warn, Audit]` in test and prod, and in `Deny` in the local e2e. The switch to `Deny` is a decision of the owner (`docs/admission-policies.md`)

**Verification:** k3d fixtures; warn mode in P1, except `vilna-tenancy-rbac` (Deny)

**Depends on:** S4.8

**Traces:** FR-37, NFR-14, FR-29, NFR-13

### S6.6 Enforcement flip and the signed-versus-unsigned test on prod

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want policies switched from warn to enforce in both clusters at P2 with every add-on running under enforcement, so that enforcement is proven before the first user.

**Acceptance criteria:**

- **Given** enforce mode, **When** every add-on and service pod is listed, **Then** none is rejected unexpectedly
- **Given** an unsigned image on prod, **When** a Deployment is applied, **Then** it is denied

**Verification:** Admission test on prod; add-on health check

**Depends on:** S6.5

**Traces:** FR-37, NFR-11

### S6.7 Trivy, Renovate coverage and ECR rejection

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want Trivy blocking critical findings, dependency updates for actions, Docker, Helm, cargo, composer, bun and pip, base images pinned by digest, and a policy rejecting ECR images, so that supply-chain hygiene is a gate.

**Acceptance criteria:**

- **Given** a critical finding, **When** CI runs, **Then** the build fails
- **Given** an image from an ECR host, **When** admitted, **Then** it is rejected
- Amended (#442), 2026-12-23: Trivy stops a publish with a critical vulnerability, also without a fixed version. The rule about ECR became the list of platform images: nothing comes from a registry of ours at AWS (ADR-41). The cache of Argo CD, `ecr-public.aws.com/docker/library/redis`, is the one reviewed exception until its chart takes another registry

**Verification:** CI fixtures

**Depends on:** S6.1

**Traces:** FR-40, NFR-14

### S6.8 Signature authority for offline clients

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want a documented key authority and custom trust root so clients without Rekor access can verify, so that air-gapped installs can verify signatures.

**Acceptance criteria:**

- **Given** a client with no Rekor access, **When** it verifies with the key authority, **Then** verification succeeds
- **Given** an expired Fulcio certificate with a valid Rekor entry, **When** verified online, **Then** the case is documented and the key authority is the fallback
- Amended (#443), 2026-12-23: `scripts/offline_signatures.py` mirrors an image with its signatures, checks it without internet access and proves it with a drill (`docs/offline-signatures.md`)

**Verification:** Offline verification test

**Depends on:** S6.2

**Traces:** FR-78

## Epic E7: Library chart `vilna-service` and umbrella chart `vilna-platform`

**Goal:** Build the library chart (Rollout, probes, policies, Jobs, workers, route registration, runtime-config pattern) and the umbrella chart with its portability switches, with helm-unittest and signed OCI publication.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** all service repositories
- **Phase:** P1 (stories in P1, P2)
- **Depends on:** E4, E6
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#319`
- **FR and NFR coverage:** FR-29, FR-31, FR-41 to FR-43, FR-48, FR-49, FR-78, NFR-5, NFR-14, NFR-24, NFR-28
- **Stories:** 13 active (33 planned engineer-days)

### S7.1 `vilna-service` skeleton, schema and test harness

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the library chart skeleton with `values.schema.json`, the thin template `include "vilna-service.all"` and a helm-unittest harness, so that service charts stay a few lines long.

**Acceptance criteria:**

- **Given** a minimal values file, **When** `helm template` runs, **Then** it renders and passes the schema
- **Given** a values file missing a required key, **When** rendered, **Then** the schema rejects it with the key name

**Verification:** helm-unittest; `helm lint`

**Depends on:** S4.1

**Traces:** FR-41, NFR-28

### S7.2 Rollout, Service, HPA, PDB and probes

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a service developer, I want a canary Rollout with `maxUnavailable: 0`, Service (several ports allowed), ServiceAccount, ConfigMap, HPA, PDB, hostname topology spread, startup, readiness and liveness probes with path overrides, an exec or sleep `preStop`, a separate metrics port and a longer grace period, so that the zero-downtime baseline is the default.

**Acceptance criteria:**

- **Given** default values, **When** rendered for prod, **Then** 2 replicas, a PDB, hostname spread and a grace period above preStop plus drain are present
- **Given** a liveness probe that references a downstream service, **When** rendered, **Then** the schema or a unit test fails
- **Given** values that override the probe path, add an exec `preStop`, list two Service ports and a separate metrics port, **When** rendered, **Then** each override appears and the schema rejects a probe path that references a downstream service

**Verification:** helm-unittest

**Depends on:** S7.1

**Traces:** FR-41, FR-43

### S7.3 NetworkPolicy and namespace objects

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a security reviewer, I want NetworkPolicy templates by destination class, the namespace objects (quota, limit range, PSA labels) and a read permission on EndpointSlices where a service needs peer discovery, so that services are isolated by default.

**Acceptance criteria:**

- **Given** a service needing Kafka and the database, **When** rendered, **Then** egress rules name those namespaces and ports only
- **Given** a pod without the `vilna.io/egress=external` label, **When** rendered, **Then** no external egress rule is generated
- **Given** a service that lists peers through EndpointSlices, **When** rendered, **Then** a namespaced read-only Role is created and nothing cluster-wide is granted
- Amended by S4.4 (#422), 2026-12-20: on our clusters the namespace objects and NetworkPolicies come from `platform/tenancy/` (project `platform-tenancy`), and service AppProjects cannot write NetworkPolicy, ResourceQuota or LimitRange through Argo CD. **Given** the default values, **When** rendered, **Then** the chart renders no NetworkPolicy, ResourceQuota or LimitRange and only sets pod labels: `vilna.io/egress: external` and `vilna.io/egress-<class>: "true"` from values, and `vilna.io/egress-gateway-control: "true"` on the route-register Job. **Given** a client cluster that sets the off-by-default switch for chart-owned policies and namespace objects, **When** rendered, **Then** the three criteria above apply.

**Verification:** helm-unittest; k3d denied-connection fixture

**Depends on:** S7.1, S4.4

**Traces:** FR-29, NFR-14

### S7.4 ServiceMonitor, PrometheusRule and AnalysisTemplates

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As an SRE, I want ServiceMonitor, PrometheusRule and the `error-rate`, `latency-p95` and `restarts` AnalysisTemplates on the standard recording rules, so that canaries judge by the same signals everywhere.

**Acceptance criteria:**

- **Given** a service, **When** rendered, **Then** the three templates reference `service:http_error_ratio:rate5m`, `service:http_server_request_duration_seconds:p95_5m` and `service:container_restarts:increase15m` and require minimum traffic
- **Given** a template without a minimum-traffic setting, **When** the schema runs, **Then** it fails

**Verification:** helm-unittest

**Depends on:** S7.2

**Traces:** FR-48, FR-41

### S7.5 PreSync migration Job, workers and flags ConfigMap

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a service developer, I want an expand-only PreSync migration Job, worker Deployments with fixed replicas and an optional flags ConfigMap, so that migrations and workers follow the same pattern in every service.

**Acceptance criteria:**

- **Given** a worker list, **When** rendered, **Then** each worker has its own Deployment with fixed replicas and a CPU HPA bound
- **Given** a migration Job flagged contract, **When** rendered in the same release as code that needs the old column, **Then** the unit test fails (expand first, contract later)

**Verification:** helm-unittest

**Depends on:** S7.2

**Traces:** FR-41, FR-43

### S7.6 `kafka-provision` Job template

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the Job template rendered from `kafka.topics`, `kafka.users` and `kafka.acls` as an Argo CD hook before workloads, with the owning-service prefix check, a per-user byte-rate quota and the sealed-secret pair helper, so that services declare topics without cluster-admin rights.

**Acceptance criteria:**

- **Given** a topic or user named without the service prefix, **When** rendered, **Then** rendering fails
- **Given** a consumer ACL (Read and Describe) on a foreign topic that is listed in `platform/kafka-grants.yaml` (schema: consumer, topic, operations a subset of Read and Describe, group; rendered by the platform chart into ConfigMap `kafka/kafka-grants`), **When** rendered with the grants list as a helm-unittest fixture, **Then** it passes, and the same ACL not listed, or any Write or
  Create on a foreign topic, fails
- **Given** the provisioning Job and a foreign ACL missing from `kafka/kafka-grants`, **When** the Job runs, **Then** it refuses the ACL, and `service-ci.yml` checks out the same file and fails the same declaration
- **Given** the file, **When** S7.6 merges, **Then** it already holds the entry for consumer `notification-service`, topic `iam.events.v1`, operations Read and Describe, group `notification-history`, so that S17.3 can rely on it
- **Given** a valid declaration, **When** rendered, **Then** the hook, the ConfigMap and the two SealedSecret references are present
- **Given** a user declared with a byte-rate quota, **When** the Job runs, **Then** the quota is applied to that user, and a second run changes nothing

**Tasks:**

- **T7.6.1** Write the grants schema, `platform/kafka-grants.yaml` and the template of ConfigMap `kafka/kafka-grants`
- **T7.6.2** Add the entry for `notification-service` on `iam.events.v1` before S17.3

**Verification:** helm-unittest

**Depends on:** S7.1

**Traces:** FR-31, FR-41

### S7.7 `route-register` Job as the last canary step

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the `route-register` Job template that applies `deploy/routes/<service>.json` as an Analysis with a Job metric after `setWeight: 100`, so that routes appear only after the revision is fully promoted.

**Acceptance criteria:**

- **Given** a Rollout, **When** rendered, **Then** the Job metric is the last step after `setWeight: 100`
- **Given** an unchanged route file, **When** the Job runs, **Then** it is a no-op

**Verification:** helm-unittest; kind Rollouts dry run

**Depends on:** S7.2

**Traces:** FR-49, FR-41

### S7.8 Runtime-config init container and `HTTPRoute`

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a service developer, I want the runtime-config init-container pattern (render into an emptyDir, read-only root) and an `HTTPRoute` for edge-routed web services, so that static sites need no writable root and one digest runs everywhere.

**Acceptance criteria:**

- **Given** web values, **When** rendered, **Then** the init container writes to an emptyDir and the root filesystem is read-only
- **Given** an HTTPRoute pointing at a missing Service, **When** the render test runs, **Then** it fails
- **Given** an `HTTPRoute` with a response-header filter (the test `X-Robots-Tag`), **When** rendered, **Then** the filter is present, and a chart that cannot express it fails the test (open item OQ-1 of E19)

**Verification:** helm-unittest; kind smoke

**Depends on:** S7.2

**Traces:** FR-41

### S7.9 `vilna-platform` umbrella chart

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the umbrella chart that installs on any conformant cluster, reads pins from `versions.yaml` and accepts `global.imageRegistry`, so that the same bundle installs on test, prod and client clusters.

**Acceptance criteria:**

- **Given** default values, **When** rendered, **Then** every sub-chart image is a digest from `versions.yaml` under the configured registry
- **Given** a floating image, **When** rendered, **Then** CI fails
- Amended (#452), 2026-12-23: each component is one Helm release in its own namespace, because the components have their own namespaces and Helm has one per release; the chart refuses two. The definitions of custom resources lie beside the chart, as Helm cannot create a definition and an object of it together. Argo CD is not in it: its Redis 8 has no OSI licence. Our own clusters stay on the ApplicationSet

**Verification:** helm template plus kubeconform

**Depends on:** S4.1, S7.1

**Traces:** FR-42, NFR-24

### S7.10 Portability switch matrix

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want switches for storage class, exposure mode, DNS, TLS issuer, backup S3 endpoint, cloud credentials, autoscaler, NetworkPolicy, signatures, flags retriever, messaging and CDN, so that each cloud-specific piece is optional.

**Acceptance criteria:**

- **Given** each switch set to its non-default value, **When** rendered, **Then** the output passes `kubeconform`
- **Given** a switch that enables cloud credentials in a default install, **When** rendered, **Then** the fixture fails
- Amended (#453), 2026-12-23: `charts/vilna-platform/switches.yaml` has every switch, and CI renders each choice and installs three of them. The HTTP-01 issuer and TLS at the edge need more rights than the pinned RBAC gives and are not offered yet. Backup S3 (S2.5), messaging (S7.6) and the flags retriever (S9.6) have no component yet and are marked `pending`; this story is finished when they have one
- Amended (#453), 2026-12-25: the flags retriever came with S9.6 and has its choices. Backup S3, messaging, HTTP-01 and TLS at the edge are open
- Amended (#453), 2026-12-27: `messaging` offers `kafka`. Backup S3 waits for the databases, and HTTP-01 and TLS at the edge for more rights in the cluster; the owner decides on all three

**Verification:** Matrix test in CI

**Depends on:** S7.9

**Traces:** FR-42, FR-78

### S7.11 OCI publish and admission fixtures

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a release manager, I want both charts published signed to the public OCI registry and a minimal service chart passing the admission fixtures, so that services pull charts by digest.

**Acceptance criteria:**

- **Given** a chart release, **When** published, **Then** it verifies with both cosign signatures
- **Given** a minimal service render, **When** admitted in k3d, **Then** it passes, and a render with `:latest` is denied

**Verification:** k3d admission fixtures; cosign verify

**Depends on:** S7.2, S7.3, S6.2

**Traces:** FR-41, NFR-14

### S7.12 Rolling-restart-under-load harness

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a k6 harness that restarts a service under load and counts lost requests, so that NFR-5 is testable for every service.

**Acceptance criteria:**

- **Given** a service at steady load, **When** a rolling restart runs, **Then** no accepted request is lost and the error ratio stays under max(0.5 percent, 2 times baseline)
- **Given** a build with `maxUnavailable` above 0, **When** the harness runs, **Then** it fails
- Amended (#455), 2026-12-23: `scripts/platform_rolling_restart.py` measures one service; a self-test proves that it finds two bad ones. The first run against a real Rollout in test is open (`docs/rolling-restart.md`)

**Verification:** k6 in test

**Depends on:** S7.2

**Traces:** NFR-5, FR-43

### S7.13 Template-sync ignore rules

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want `.templatesyncignore` covering `values-*.yaml`, `release.yaml` and `sealed/` and a P1 sync test, so that chart updates arrive without overwriting service values.

**Acceptance criteria:**

- **Given** a template chart update, **When** template-sync runs on a sandbox repository, **Then** chart files update and values files are untouched
- **Given** a sync that touches `release.yaml`, **When** the check runs, **Then** it fails
- Amended (#456), 2026-12-23: `.templatesyncignore` uses `:(glob)**/`, because the action reads git pathspecs: the plain names of this story protect only the root. `service-rules.yml` refuses a sync that changes a protected file. The run on GitHub is S12.6

**Verification:** Sandbox sync run

**Depends on:** S7.1

**Traces:** NFR-28

## Epic E8: Argo CD discovery, `deploy/prod` promotion and rollback

**Goal:** Implement the ApplicationSet discovery, the release-PR rule, the `deploy/prod` promotion with revision-based soak, abort, `hold-prod`, rollback, status posting and the platform promotion model, and rehearse all of it on real prod.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** all service repositories
- **Phase:** P2 (stories in P1, P2)
- **Depends on:** E6, E7, E9
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#320`
- **FR and NFR coverage:** FR-28, FR-44 to FR-49, NFR-1, NFR-17, NFR-18, NFR-20, NFR-27, NFR-29
- **Stories:** 11 active (28 planned engineer-days)

### S8.1 ApplicationSet discovery

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want an ApplicationSet matrix of the SCM Provider generator (org `VilnaCRM-Org`, read-only App) and a git files generator on `release.yaml` at `main` (test) or `deploy/prod` (prod), so that new services appear by adding a chart and an AppProject.

**Acceptance criteria:**

- **Given** a repository with a release file and an AppProject, **When** the set syncs, **Then** Application `<service>-<env>` exists with the chart version and digest
- **Given** a repository without an AppProject, **When** the set syncs, **Then** it is rejected
- Amended by S4.4 (#422), 2026-12-20: **Given** a service in the tenant catalog `platform/tenancy/tenants/`, **When** the set syncs, **Then** Application `<service>-prod` uses AppProject `<service>` and Application `<service>-test` uses AppProject `<service>-test`. **Given** a service with `kafka: true`, **When** the set syncs, **Then** a second Application per env holds only the Kafka provisioning objects (Job `provision-<service>`, its ConfigMap, SealedSecret `kafka-user-<service>`) in AppProject `<service>-kafka` or `<service>-test-kafka`, because Argo CD kind lists apply to a whole project, not per destination. The allow-list is the set of tenant project files, derived from the catalog.
- Amended by S8.1 (#457), accepted by the owner on 2026-12-22: the first generator of the matrix is a git files generator over the tenant catalog, not the SCM Provider, so no App key enters a cluster. Each cluster creates only the Applications of its own environment (test and prod are separate clusters). A service is deployed only where its catalog file sets `deploy.<env>: true`, which CI refuses (TN016) until the Deny-mode policies of S6.5 render in that environment. The second Application of a `kafka: true` tenant follows with S5.3; until then such a tenant cannot be deployed.

**Verification:** kind test with fixture repositories

**Depends on:** S7.11, S4.2, S6.5 (amended by S4.4 (#422), 2026-12-20: the Deny-mode policy `vilna-tenancy-rbac` must be enforced before the first service is deployed), S1.8 (Amended by S4.4 (#422), 2026-12-20: a tenant with the `external` egress class runs on real nodes only after S1.8 has filled `cluster.nodeCidrs`), S5.3 (Amended by S4.4 (#422), 2026-12-20: a tenant with `kafka: true` needs the Deny-mode `vilna-kafka-tenant` policy)

**Traces:** FR-44

### S8.2 Annotation and digest pin

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the `vilna.io/source-sha` and `vilna.io/artifact-digest` annotations on each Application, both taken from the deployed `release.yaml` and not from the branch head, an SCM-filter-equals-AppProject CI check and a PreSync digest check if Argo CD cannot pin Helm OCI by digest, so that what runs equals what was released.

**Acceptance criteria:**

- **Given** an Application, **When** read, **Then** `vilna.io/source-sha` and `vilna.io/artifact-digest` equal the `source-sha` and the image digest in the deployed `release.yaml`, also when `main` holds a newer code commit whose release PR is not merged
- **Given** a chart whose digest differs from `release.yaml`, **When** the PreSync check runs, **Then** the sync fails
- Amended by S8.2 (#458), 2026-12-22: Argo CD v3.6.3 pins an OCI chart by digest, so there is no PreSync check. The e2e proves that a digest deploys exactly its chart after the version tag has moved, and that an unknown digest deploys nothing. The SCM filter does not exist any more (see S8.1); TN011 and TN015 keep the catalog, the AppProjects and the ApplicationSet equal.

**Verification:** kind test; CI equality check

**Depends on:** S8.1

**Traces:** FR-44

### S8.3 Required `service-ci.yml` and the release-PR rule

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a security reviewer, I want a required workflow that checks the author is the org App bot and only `deploy/chart/release.yaml` changed, with a ruleset requiring a PR for `main`, plus the narrow `flag-kill` case, so that only the App writes releases.

**Acceptance criteria:**

- **Given** a human PR editing `release.yaml`, **When** the check runs, **Then** it fails
- **Given** a `flag-kill` PR authored by the org App that changes only `deploy/flags/<env>.yaml`, and only puts an experiment into the kill shape of FR-45 (default control, non-control percentages 0, every rule serving a non-control variation set to control except a named test-only QA rule, rollout steps removed) or disables a flag, **When** the check runs, **Then** it passes
- **Given** the rulesets of `main`, **When** they are exported, **Then** there are two rulesets on `main`: ruleset A requires a PR and the required checks (`service-ci.yml`, `flags-lint` and the release-PR shape check) and has no bypass actors; ruleset B requires one approving review and has the org App as its only bypass actor, so the App skips only the review while the checks of ruleset A still apply to it
- **Given** a PR authored by the org App that is neither an allowed kill shape nor an allowed release shape (it touches another file, changes anything outside the kill shape of FR-45, enables a flag or changes more than `release.yaml`), **When** the shape check runs, **Then** it fails and ruleset A blocks the merge, although ruleset B lets the App skip the review
- **Given** an App-authored PR, **When** the shape check runs, **Then** it also requires that every commit on the PR branch was made by the App, and the App merges with the expected head SHA, so a human commit pushed onto an App PR branch fails the check and the merge
- **Given** a kill or release PR of an allowed shape authored by the org App, **When** the checks have passed, **Then** the App merges it without an approving review, and a human PR of any shape still needs its review
- **Given** a service chart that renders 2 or more replicas without a PodDisruptionBudget, **When** `service-ci.yml` renders it, **Then** the render-time PDB check fails (FR-37)

- Amended, 2026-12-22 (S8.3, #459): for M-WEB `service-ci.yml` holds only the release-PR shape check. The App is `vilna-release`, not the org App. The kill shape comes with the flags (S19), and the PodDisruptionBudget check with the first service that needs it: the library chart renders the budget itself. The placeholder of a new service may be added by a person. The rulesets are proposed in `docs/service-release.md` and set by the owner.
- Amended, 2026-12-27 (S8.3, #459): the check of a kill judges its content, not who made the commits, because it can only switch flags off.

**Verification:** Workflow tests on fixture PRs (including a kill PR of the allowed shape that passes, and kill PRs that enable a flag, set another variant or touch another file that fail, and a fixture with a human commit pushed onto an App PR branch that fails); ruleset export

**Depends on:** S6.3, S0.2

**Traces:** FR-45, NFR-17, FR-37

### S8.4 Commit statuses back to GitHub

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want Argo CD Notifications in the cluster posting `deploy/test` and `deploy/prod` against the SHA in the annotation, using the status-only App `vilna-status` (statuses write and nothing else; its key is a SealedSecret of the cluster; the org App key never enters the cluster), so that promotion reads real deploy state.

**Acceptance criteria:**

- **Given** a healthy test sync, **When** it completes, **Then** `deploy/test=success` is set on the source SHA
- **Given** a stalled sync, **When** time passes, **Then** the status is pending or failure, never success
- **Given** the credential of the notifications, **When** it is inspected, **Then** it is the `vilna-status` key held as a SealedSecret with statuses write only, no org App key is in the cluster, and `vilna-dispatch` has no statuses write
- Amended by the owner, 2026-12-22 (S8.4, #460): no App `vilna-status` and no GitHub key in any cluster. Each cluster serves a read-only state page for its own services (service, source SHA, image and chart digest, health, since when), and `promote.yml` reads it. A missing, old or malformed page means "not healthy", and a false page alone can never promote something that was not signed and released. The two criteria above about statuses and the key of the notifications no longer apply. S8.5 and S8.7 use the App `vilna-release` where they name the org App.
- Amended again, 2026-12-22 (S8.4, #460): there is no separate state page. `promote.yml` asks the site itself: `/version.json` names the commit of the image. An answer counts only when it is not cached (`no-store`, no Cloudflare hit) and every answer of all hosts names the same released commit. An unknown commit, a gap, a cached or an unclear answer means "not healthy". "The site answers" alone never promotes, see the amendment of S8.5.

**Verification:** kind test with a GitHub mock

**Depends on:** S8.2, S37.2

**Traces:** FR-46, NFR-27

### S8.5 `promote.yml` selection logic

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a release manager, I want a promotion workflow that picks the newest release commit whose source SHA and digest carry `deploy/test=success`, a soaked revision, green org-wide e2e, no open `hold-prod` and no `deploy/prod=failure`, so that prod receives only proven revisions.

**Acceptance criteria:**

- **Given** several eligible commits, **When** it runs, **Then** the newest already-soaked commit is chosen
- **Given** a code commit X on `main` whose release PR is not yet merged, **When** the annotation and the status are read, **Then** they still name the source SHA and digest of the previous artifact, `deploy/test=success` is never posted on X for that older artifact, and `deploy/prod` is moved only to a release commit whose `release.yaml` names the status's source SHA and digest
- **Given** an open `hold-prod` issue or a failed e2e, **When** it runs, **Then** nothing is promoted
- **Given** the statuses it gates on (`deploy/test` and `deploy/prod` created by `vilna-status`; `deploy/verify`, `deploy/test-e2e` and any other gate created by the org App), **When** it reads them, **Then** it verifies that each was created by its expected App and refuses to promote when a creator is another actor
- **Given** a status forged by another actor (a `deploy/test=success` created by a user or by `vilna-dispatch`), **When** it runs, **Then** the commit is not eligible and nothing is promoted
- **Given** a `deploy/prod=failure` status created by a user or by `vilna-dispatch`, **When** it runs, **Then** it does not count as a failure, nothing is promoted and an alert issue asks a human to review the status
- Amended, 2026-12-22 (S8.5, #461): only the release that `main` names now is a candidate, not an older soaked one, so a withdrawn release can never reach prod. The gates are a soak of the last 2 hours seen from outside (S8.4), another release seen in test before it, canary analysis switched on for test and prod in the reviewed chart at the released commit, no open `hold-prod`, newer than everything ever deployed to prod, and the origin and signature checks of S6.3 once more. There are no commit statuses, so the criteria about their creator do not apply; the observations are accepted only from runs of `promote.yml` at a commit of `main`. `deploy/verify` and `deploy/test-e2e` stay out until S37.

**Verification:** Python helper tests (100 percent branch coverage) with fixture histories, including a forged-status fixture that blocks promotion

**Depends on:** S8.4, S9.9

**Traces:** FR-46, NFR-27, NFR-29

### S8.6 Revision-based soak

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a release manager, I want a soak calculation (default 2 hours of healthy AnalysisRuns with minimum traffic, never below 1 hour) where manifest-neutral commits inherit the running revision's soak, so that soak measures the rendered revision, not wall-clock commits.

**Acceptance criteria:**

- **Given** a commit that changes no manifests, **When** evaluated, **Then** it inherits the soak
- **Given** a configuration below 1 hour, **When** validated, **Then** it is rejected

**Verification:** Unit tests with fixtures

**Depends on:** S8.5

**Traces:** FR-46, NFR-27

### S8.7 App fast-forward, tags and the `deploy/prod` ruleset

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want the org App as the only writer of `deploy/prod` (fast-forward only, tag `prod/<YYYYMMDD>.<n>`) with a ruleset forbidding other pushes, PRs and deletion, so that prod moves only by the App.

**Acceptance criteria:**

- **Given** an eligible commit, **When** promotion runs, **Then** `deploy/prod` fast-forwards and the tag is created
- **Given** a human push to `deploy/prod`, **When** attempted, **Then** the ruleset rejects it

**Amended on 2026-12-22 (#463):** `deploy/prod` is a record branch that holds only `deploy/chart/release.yaml`. A promotion or a rollback adds one commit and never moves the branch back. `service-rollback.yml` comes with this story. See `specs/issue-438-release-pr/architecture.md`.

**Verification:** Ruleset export; workflow test

**Depends on:** S8.5, S0.2

**Traces:** FR-46, NFR-17

### S8.8 Abort, rollback, failure status and `hold-prod`

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As an SRE, I want an abort to the stable ReplicaSet on analysis failure, `service-rollback.yml` resetting `deploy/prod` to the previous tag, `deploy/prod=failure` on the bad commit and a `hold-prod` issue, so that a bad commit stays blocked.

**Acceptance criteria:**

- **Given** a failed prod analysis, **When** abort and rollback run, **Then** `deploy/prod` returns to the previous tag within one Argo sync (under 3 minutes)
- **Given** the failure status on a commit, **When** the next scheduled run starts, **Then** that commit and every earlier one are excluded and nothing promotes while a hold is open
- **Given** a `hold-prod` issue closed by a human after a failure on commit X, **When** the next run starts, **Then** X and every earlier commit stay excluded and a newer release commit that passes the gates still promotes

**Amended on 2026-12-22 (#464):** there is no commit status. The history of `deploy/prod` excludes a failed commit and every earlier one. A canary that has not finished after an hour, for example because metrics or load are missing, is rolled back like a failed one. A rollback is watched too, but never rolled back.

The 3 minutes of the first criterion cannot hold from the failed analysis on, because `deploy/prod` is put back from outside the cluster. Two numbers replace them. Before prod, test measures the abort and the way of a commit into the cluster; a rollback itself is measured in prod during the second release, because test has none:

- **In the cluster:** Argo Rollouts aborts a bad canary itself. All visitors get the stable version about a minute after the bad measurement.
- **From outside:** `deploy/prod` names the version before about 10 minutes after an abort (5 minutes of answers, two jobs, and at most 90 seconds until Argo CD sees the commit). For a paused canary it is about 65 minutes. From the commit on, the change is in the cluster in under 3 minutes.

See `docs/service-release.md`, "How fast a bad version is gone".

**Verification:** Rehearsal in P2; unit tests

**Depends on:** S8.7

**Traces:** FR-47, NFR-20, NFR-1

### S8.9 Rollouts analysis dry run

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a dry run proving good, bad and no-data analyses on kind and prod, so that the three outcomes behave as specified.

**Acceptance criteria:**

- **Given** a good revision, **When** analysed, **Then** the run is Successful
- **Given** a bad revision (error ratio above the rollback trigger), **When** analysed, **Then** the run is Failed and the step returns to the stable revision
- **Given** no data or too little traffic, **When** analysed, **Then** the run is Inconclusive, pauses and never promotes

**Verification:** kind dry run in P1; prod dry run in P2

**Depends on:** S7.4, S9.2

**Traces:** FR-48, NFR-18, NFR-27

### S8.10 Platform promotion model

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a release manager, I want bootstrap promotion with a 24-hour soak, every consumer Rollout healthy in test, and a block while any service promotion runs, so that platform and service promotions never overlap.

**Acceptance criteria:**

- **Given** a platform bump and a running service promotion, **When** promotion is requested, **Then** the later one waits
- **Given** an unhealthy consumer Rollout in test, **When** the soak completes, **Then** the platform bump is not promoted

**Verification:** Workflow tests

**Depends on:** S8.5, S4.6

**Traces:** FR-28

### S8.11 Route Job ordering and flag-kill merge drill

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want proof that a route to a path served only by the new revision appears only after promotion, and a forced breach in test ending in a merged kill PR, so that FR-49 and FR-53 work end to end.

**Acceptance criteria:**

- **Given** a new route for a new path, **When** the canary runs, **Then** the route appears only after `setWeight: 100`
- **Given** a forced breach, **When** the guardrail fires, **Then** alert-bridge dispatches `flag-kill.yml`, which opens the kill PR, and the App merges it once `flags-lint` passes, within 10 minutes of the breach alert at the latest (IR-24, auto-answered, overridable) and within 2 minutes in the drill of S37.13

**Verification:** kind and test-cluster run

**Depends on:** S7.7, S9.7, S8.3

**Traces:** FR-49, FR-53, FR-45

## Epic E9: Observability, alerting and flag guardrails

**Goal:** Run VictoriaMetrics, VictoriaLogs, Vector, vmalert and Alertmanager, deliver alert-bridge (Alertmanager to GitHub issue, and the dispatch of `flag-kill.yml`), the flag relay proxy and `flags-lint`, the external probes (the interim AWS alert path is superseded, greenfield, ADR-47).

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** all service repositories
- **Phase:** P2 (stories in P1, P2)
- **Depends on:** E4, E7, E28
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#321`
- **FR and NFR coverage:** FR-6, FR-16, FR-22, FR-27, FR-46, FR-48, FR-50 to FR-54, FR-75, NFR-1, NFR-18, NFR-20, NFR-26, NFR-27, FR-111
- **Stories:** 11 active, 1 superseded (26 planned engineer-days)

### S9.1 VictoriaMetrics, vmagent and operator CRDs

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As an SRE, I want VictoriaMetrics single node, vmagent and the VictoriaMetrics operator (CRDs for `ServiceMonitor` and `PrometheusRule` only) with 7 days retention in prod and 3 in test, so that metrics exist for every service.

**Acceptance criteria:**

- **Given** the add-on, **When** it syncs, **Then** retention values equal the table and a ServiceMonitor is scraped
- **Given** the Prometheus operator CRDs installed by mistake, **When** CI renders, **Then** it fails

**Verification:** Render tests; scrape check

**Depends on:** S4.3

**Traces:** FR-50, FR-27

### S9.2 vmalert, Alertmanager and recording rules

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As an SRE, I want vmalert, Alertmanager, the three recording rules and a burn-rate alert rule per service, so that analysis and alerting use the same signals.

**Acceptance criteria:**

- **Given** a service with traffic, **When** rules evaluate, **Then** the three recording rules produce series
- **Given** no traffic, **When** rules evaluate, **Then** the series is absent and consumers treat it as no data

**Verification:** vmalert unit tests with fixtures

**Depends on:** S9.1

**Traces:** FR-48, NFR-1, NFR-18, NFR-26, NFR-27

### S9.3 VictoriaLogs and Vector

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want VictoriaLogs with 3 days retention in prod and 2 in test, and Vector as the node collector, accepting the Loki push API, so that logs are searchable with trace ids.

**Acceptance criteria:**

- **Given** a service log line, **When** ingested, **Then** it carries the trace id and is searchable
- **Given** Vector down, **When** logs are written, **Then** pods continue and an alert fires

**Verification:** Ingest test; alert test

**Depends on:** S9.1

**Traces:** FR-50

### S9.4 alert-bridge: Alertmanager to GitHub issue

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As a service developer, I want a Rust service that receives the Alertmanager webhook and opens a GitHub issue (with the issues write of the App `vilna-dispatch`, whose key is a SealedSecret of the cluster; S37.2) with the query result and a VictoriaLogs excerpt attached at fire time, so that every alert becomes an issue with evidence.

**Acceptance criteria:**

- **Given** a test alert, **When** delivered, **Then** one issue exists with the query result and the log excerpt
- **Given** the evidence query failing, **When** an alert fires, **Then** the issue still opens with the failure noted

**Verification:** cargo test with mocked GitHub and VictoriaLogs; kind E2E

**Depends on:** S9.2, S9.3, S0.2, S37.2

**Traces:** FR-51, NFR-26

### S9.5 Interim AWS alert path (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: no AWS alert source exists; the alert path is S9.4 with Better Stack and Cloudflare notifications.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-6, FR-51 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S9.6 Flag relay proxy and `flags-lint`

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** after M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the GO Feature Flag relay proxy in `flags` (1 replica, no database, no UI) with the `github` retriever and read-only token SealedSecret, and the `flags-lint` required check, so that flags change only by reviewed PR.

**Acceptance criteria:**

- **Given** a merged flag change, **When** about 60 seconds pass, **Then** evaluations reflect it with no deploy
- **Given** a PR that removes a flag still referenced by code, sets a default variation on, or breaks the schema, **When** `flags-lint` runs, **Then** it fails

**Verification:** k3d test; lint unit tests

**Depends on:** S4.3, S28.5

**Traces:** FR-52, FR-22, FR-27

### S9.7 Guardrail evaluation and `flag-kill` PR

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want vmalert queries on the exposed cohort and alert-bridge dispatching `flag-kill.yml` (with the App `vilna-dispatch`; S37.13), which opens and merges a `flag-kill` PR that puts an experiment into the kill shape of FR-45 (default control, non-control percentages 0, non-control rules set to control, rollout steps removed), or disables a ladder flag in `deploy/flags/<env>.yaml`, so that a breach turns a flag off within 2 minutes (this story builds the evaluation and the alert-bridge call; S37.13 builds the workflow, depends on this story and wires the live dispatch, so until then the call is tested against a stub). The pull request is the audit record; alert-bridge opens no pull request itself.

**Acceptance criteria:**

- **Given** a forced breach in test, **When** the alert fires, **Then** alert-bridge dispatches the stub of `flag-kill.yml` with the right inputs (experiment key, environment and reason); that the PR is opened is checked in T37.13.6
- **Given** a PR that enables a flag or touches other files, **When** it is opened under the `flag-kill` rule, **Then** it is not eligible for auto-merge

**Verification:** kind E2E; cargo test

**Depends on:** S9.4, S9.6

**Traces:** FR-53, NFR-20, NFR-36

### S9.8 External probes and EMF removal

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As an SRE, I want k6 CronJob probes (one request per route per minute in prod), Better Stack uptime checks (free tier) and the website uptime check kept out of cluster, with CloudWatch EMF, Synthetics, dashboards and alarms removed, so that outages are seen from outside.

**Acceptance criteria:**

- **Given** a failed probe, **When** it repeats, **Then** an alert fires
- **Given** a grep of the PHP services, **When** it runs, **Then** no EMF code remains
- **Given** CPU steal above the threshold on a node, **When** vmalert evaluates, **Then** the alert fires from inside the cluster, because Contabo has no alert API (S38.11)

**Verification:** Probe test; grep gate

**Depends on:** S9.2, S1.11

**Traces:** FR-54, FR-111

### S9.9 Continuous synthetic load in test

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As an SRE, I want k6 Jobs per service in test at least twice the AnalysisTemplates' minimum-traffic thresholds within the memory budget, so that analysis and soak always have data.

**Acceptance criteria:**

- **Given** a deployed service, **When** the Job runs, **Then** recording rules show traffic above the threshold
- **Given** a service whose Job is missing, **When** promotion is evaluated, **Then** the gate reports insufficient traffic and never success
- Amended by S38.5 (#753), 2026-12-21: **Given** the off-peak window of S38.5 (01:00-05:00 UTC, k6 Jobs in test namespaces at PriorityClass `vilna-test`), **When** a k6 load run executes in the window, **Then** the prod probes stay within their budget (FR-106 acceptance, handed over from S38.5)
- Amended for M-WEB (#476), 2026-12-22. M-WEB builds the load of a canary, in test and in prod: **Given** a canary of the website, **When** its analysis runs, **Then** a k6 Job of the AnalysisRun gives stable and canary each at least twice `analysis.minRequestRate`, through an entry point that visitors cannot reach, and the Job ends with the canary
- Still open after M-WEB, so #476 stays open: the load all the time in test, which the soak needs (since #898 the project `website-test` and the admission policy allow the CronJob that the chart renders with `syntheticLoad.continuous`; the `website` repository must still switch it on), the proof that the recording rules then show traffic above the threshold, and the proof that a k6 run in the off-peak window keeps the prod probes within their budget

**Verification:** k6 job test; budget check. For the M-WEB part: the [canary run](../../docs/platform-tree.md#canary-run)

**Depends on:** S9.2, S7.4

**Traces:** FR-46, FR-48, NFR-27

### S9.10 Exposure ladder template

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a release manager, I want a flag PR template and scheduled rollout steps for QA, 1, 5, 25, 50 and 100 percent evaluated on the caller side, so that backend exposure uses one reviewable pattern.

**Acceptance criteria:**

- **Given** a ladder flag, **When** its PR merges, **Then** steps are scheduled and `flags-lint` passes
- **Given** a ladder PR that skips a step, for example 1 to 50 percent, **When** `flags-lint` runs, **Then** it fails
- **Given** a flag step above 5 percent and no signed availability record (S36.44), **When** `flags-lint` runs, **Then** it fails
- **Given** a flag that carries an experiment block, **When** `flags-lint` runs, **Then** the experiment rules of S37.10 apply in addition to the ladder rules

**Verification:** k3d test with the relay

**Depends on:** S9.6, S28.5

**Traces:** FR-75, FR-53

### S9.11 Restore-drill reporting

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As an SRE, I want an alert-bridge endpoint that opens or updates a `restore-drill` issue (with the issues write of `vilna-dispatch`, S9.4) and pages on a failed drill, so that drill results are tracked like any alert.

**Acceptance criteria:**

- **Given** a drill report, **When** received, **Then** one `restore-drill` issue is created or updated
- **Given** a failed drill, **When** reported, **Then** an alert fires

**Verification:** cargo test; kind E2E

**Depends on:** S9.4

**Traces:** FR-16

### S9.12 Saturation of the observability stack

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As an SRE, I want retention, disk and memory alerts for the observability stack itself and 10 GB volumes in prod, so that R28 (short retention) is visible.

**Acceptance criteria:**

- **Given** a volume above 80 percent, **When** rules evaluate, **Then** an alert fires
- **Given** retention values changed, **When** CI renders, **Then** the diff is posted

**Verification:** vmalert tests

**Depends on:** S9.1, S9.3

**Traces:** FR-50, NFR-26

## Epic E10: Local whole-product k3d and Tilt

**Goal:** Start the whole product locally in k3d with the slim platform, the same pins as test, seed data and one documented command.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** all service repositories
- **Phase:** P2
- **Depends on:** E4, E7, E17
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#322`
- **FR and NFR coverage:** FR-55
- **Stories:** 5 active (11 planned engineer-days)

### S10.1 Local k3d cluster and registry

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want `local/k3d/cluster.yaml` with a registry and a one-command start, so that a new machine needs one documented command.

**Acceptance criteria:**

- **Given** Docker, **When** the start command runs, **Then** the cluster and registry exist
- **Given** a missing prerequisite, **When** the command runs, **Then** it names it and stops

**Verification:** CI job on a clean runner

**Depends on:** S4.2

**Traces:** FR-55

### S10.2 Slim platform and dev secrets

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the same CloudNativePG, Kafka and Valkey charts and pins with one instance each, seed data and Secrets labelled `vilna.io/dev-secret: "true"`, so that local equals test in shape.

**Acceptance criteria:**

- **Given** local values, **When** pins are compared with test, **Then** they are equal
- **Given** a Secret with data created by Argo CD from a service repository, **When** applied, **Then** admission rejects it

**Verification:** Pin equality test; admission fixture

**Depends on:** S10.1, S7.9

**Traces:** FR-55

### S10.3 Tiltfile and `local/services.yaml`

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a service developer, I want a root Tiltfile that includes each service fragment and a services list with sibling checkout paths, so that services build and reload locally.

**Acceptance criteria:**

- **Given** sibling checkouts, **When** Tilt starts, **Then** each service builds
- **Given** a missing sibling checkout, **When** Tilt starts, **Then** it reports the repository

**Verification:** Tilt CI run with fixtures

**Depends on:** S10.2

**Traces:** FR-55

### S10.4 Hosts, seed data and cold-start time

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want `*.localhost` hosts, seed data and a measured cold start, so that `crm.localhost` and `api.localhost` work.

**Acceptance criteria:**

- **Given** a warm image cache, **When** the whole product starts, **Then** both hosts answer within 15 minutes
- **Given** a host over 15 minutes, **When** measured, **Then** the report records it as an open question OQ-3

**Verification:** Timed run

**Depends on:** S10.3, S16.3, S17.4

**Traces:** FR-55

### S10.5 No AWS needed locally

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a service developer, I want a CI check that the local start needs no AWS credentials, so that contributors need no cloud account.

**Acceptance criteria:**

- **Given** no AWS variables, **When** local start runs, **Then** it succeeds
- **Given** a local manifest referencing an AWS endpoint, **When** the check runs, **Then** it fails

**Verification:** CI job without credentials

**Depends on:** S10.2

**Traces:** FR-55

## Epic E11: Legacy close-out and archive of five repositories

**Goal:** Run the human-only close-out and the archive of the five legacy repositories after the 7-day observation window (GitHub side only, greenfield, ADR-47), and prove that no `terraform` or AWS reference remains and the cost report has no AWS line. The teardown stories of frozen stacks, stores and state backends are superseded.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** legacy infrastructure repositories, `crm`, `website`
- **Phase:** P5 (stories in P4, P5)
- **Depends on:** E3, E9, E14, E15, E16, E18, E19, E22, E30
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#323`
- **FR and NFR coverage:** FR-6, FR-40, FR-69 to FR-73, FR-76, FR-77, NFR-10, NFR-17
- **Stories:** 5 active, 4 superseded (11 planned engineer-days)

### S11.1 Close-out runbook and closing-issue template

**Repository:** `bootstrap-infrastructure` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the ordered close-out runbook (disable the legacy workflows, remove stale AWS secrets and variables, close issues, archive) and a closing-issue template with one checkbox per step, so that each legacy repository is closed the same way and every step is recorded.

**Acceptance criteria:**

- **Given** a legacy repository, **When** its closing issue is created, **Then** it lists the close-out steps in order with a second-reviewer field
- **Given** a step done out of order, **When** the checker reads the issue, **Then** it flags it

**Verification:** Template lint

**Depends on:** S22.4

**Traces:** FR-76, NFR-17

### S11.2 Disable old pipelines and triggers, keep resources

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 2 days · **Human-only:** yes (disabling pipelines is human-only)

As an SRE, I want the remaining legacy workflows and triggers disabled, so that nothing deploys from a legacy repository (there is no old resource to keep).

**Acceptance criteria:**

- **Given** the first serve of both sites, **When** the workflows are disabled, **Then** no legacy deploy workflow can run
- **Given** a pipeline still referenced by a live workflow, **When** disabling, **Then** the step stops

**Verification:** Pipeline state listing

**Depends on:** S18.6, S19.6

**Traces:** FR-76, FR-71

### S11.3 Destroy the frozen crm and website stacks at day 14 (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no frozen stack to destroy.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-76, FR-70, NFR-17 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S11.4 GitHub secrets and variables clean-up (no IAM)

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 3 days · **Human-only:** yes (human sign-off)

As a security reviewer, I want every stale AWS secret and variable and every `github_actions_secret` of the legacy repositories removed only after the consuming workflows are gone, so that no workflow breaks and no AWS credential remains in GitHub.

**Acceptance criteria:**

- **Given** each named human, **When** sign-in to the provider accounts (Contabo, Cloudflare, GitHub) is checked, **Then** they have a working access or an agreed retirement
- **Given** a secret still referenced by a workflow, **When** removal is attempted, **Then** it is blocked

**Verification:** Sign-in checks; workflow grep

**Depends on:** S11.2, S0.12

**Traces:** FR-72, NFR-17

### S11.5 A1-false store teardown (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no A1-false store to tear down.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-73, FR-76 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S11.6 Legacy leftovers: ECR, SQS queue, governance stacks, sample bucket (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no ECR repository, SQS queue, governance stack or sample bucket to delete.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-6, FR-40, FR-70 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S11.7 Delete old state backends (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no old state backend to delete; the state home is that of ADR-49.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** NFR-10, FR-76 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S11.8 Rotate secrets, close issues, archive five repositories

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 2 days · **Human-only:** yes (human archive)

As a product owner, I want the App installations of the legacy repositories rotated or deleted, remaining issues closed and the five legacy repositories archived, so that legacy is closed, not just forgotten.

**Acceptance criteria:**

- **Given** a legacy repository, **When** all earlier steps are recorded, **Then** it is archived
- **Given** an open issue without a rule, **When** closure is attempted, **Then** it needs a recorded rule first

**Verification:** Closing issue complete

**Depends on:** S11.4, S11.2, S0.6

**Traces:** FR-76, FR-77

### S11.9 P5 exit: no active AWS or Terraform-state reference, cost at or under $125 including VAT

**Repository:** `bootstrap-infrastructure` · **Phase:** P5 · **Size:** 2 days · **Human-only:** yes (P5 exit sign-off)

As a product owner, I want an exit check that no active resource, workflow, variable or secret of the platform repositories refers to AWS or to a Terraform state (documented retained-history references and the Contabo Terraform bridge are excluded), and the cost report shows no AWS line with a total under the $125 cap including VAT, so that the programme closes on evidence.

**Acceptance criteria:**

- **Given** the platform repositories, **When** the grep runs, **Then** no active AWS or Terraform-state reference is found, and every remaining mention is listed as retained history (the domain registration is outside the repositories)
- **Given** the cost report over 125 dollars including VAT, **When** reviewed, **Then** the exit is blocked and a plan or sizing action is raised
- **Given** the parity sign-off S0.13 not recorded, **When** the exit is checked, **Then** it is refused

**Verification:** Cost report; grep

**Depends on:** S11.8, S30.6, S0.13

**Traces:** FR-76, FR-69, FR-79, NFR-33

## Epic E12: Deploy contract in the Rust template

**Goal:** Make rust-service-template carry the reference layout of strategy section 4.2: no SQS, Kafka through krafka, `/metrics`, chart, Tilt fragment, workflows and multi-arch images, propagated by template-sync.

- **Owning repository:** `rust-service-template`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P2 (stories in P1, P2)
- **Depends on:** E5, E6, E7, E8
- **GitHub issue:** `VilnaCRM-Org/rust-service-template#13`
- **FR and NFR coverage:** FR-32, FR-63, FR-81, FR-92, NFR-28
- **Stories:** 12 active (21 planned engineer-days)
- **Repo bundle:** `specs/13-k8s-deploy-contract/` in VilnaCRM-Org/rust-service-template (PR VilnaCRM-Org/rust-service-template#14)
- **Repo bundle finding:** Effort: 19 engineer-days (org E12 was 15 for six stories; plus S24.3). The extra days are the split of S12.2, the protected-configuration request and the two small seams.
- **Open item:** Protected configuration: `scripts/check-invariants.sh` rejects reusable-workflow `uses:` pinned to a branch (AD-13). A maintainer either extends the script or approves the SHA-pin fallback; decided in S12.0.

### S12.0 Protected-configuration request (added from repo bundle rust-service-template)

**Repository:** `rust-service-template` · **Phase:** P1 · **Size:** 1 day · **Human-only:** yes (a maintainer approves protected configuration)

As a maintainer, I want one reviewed request that lists every additive change to a protected file that E12 needs, so that no implementation story edits a protected file on its own.

**Acceptance criteria:**

- **Given** the protected-configuration impact table of the repository bundle, **When** a maintainer reviews the request, **Then** each row is approved or rejected with a reason and the pull request carries the label `approved-config-change`
- **Given** a rejected row for `scripts/check-invariants.sh`, **When** the review ends, **Then** the SHA-pin fallback (AD-13) is recorded and S12.5 is re-planned
- **Given** the approved changes, **When** `make ci` runs, **Then** every pre-existing gate keeps its threshold

**Verification:** make validate-configuration with the approval variable; make ci

**Depends on:** none

**Traces:** FR-63

### S12.1 Remove SQS and the `AWS_REGION` requirement from the Rust template

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want SQS, the SQS probe and the `AWS_REGION` requirement removed from the template, so that generated Rust services have no AWS dependency.

**Acceptance criteria:**

- **Given** the template, **When** built and started without AWS variables, **Then** it starts and passes its health check
- **Given** a dependency on an AWS crate, **When** the grep gate runs, **Then** CI fails

**Verification:** cargo test; grep gate

**Depends on:** S5.2, S12.0

**Traces:** FR-63

### S12.2 Kafka publisher through krafka and the envelope

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want events published to Kafka through krafka behind a port (issue 7) with the shared envelope, a UUID v7 event id, the aggregate id as key and a broker-state health probe, so that Rust services speak the platform's event format.

**Acceptance criteria:**

- **Given** an event, **When** produced and consumed, **Then** the envelope validates against the schema and the key is the aggregate id
- **Given** Kafka not configured, **When** the example resource is created, **Then** no Kafka client is built and the health report lists only the database and the cache

**Verification:** cargo test with a Kafka container

**Depends on:** S12.1, S5.2

**Traces:** FR-32, FR-63

### S12.3 `/metrics`, JSON logs and trace ids

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want Prometheus `/metrics`, JSON logs on stdout with the trace id and W3C trace-context propagation, so that the standard recording rules work out of the box.

**Acceptance criteria:**

- **Given** a request, **When** logged, **Then** the line is JSON and carries the trace id
- **Given** a scrape, **When** `/metrics` is read, **Then** the standard histogram names exist, and a handler without a trace id in its log line fails the test

**Verification:** cargo test

**Depends on:** S12.1

**Traces:** FR-63, FR-50

### S12.4 Reference deploy layout

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the layout of strategy section 4.2: thin chart on `vilna-service`, values files, a `release.yaml` placeholder with the image and chart digests and `source-sha`, a Tilt fragment and `.templatesyncignore`, so that new services start in the platform shape.

**Acceptance criteria:**

- **Given** the template, **When** `helm template` runs for test and prod, **Then** it renders and passes the admission fixtures
- **Given** a thick chart template, **When** the thin-chart check runs, **Then** it fails

**Verification:** helm-unittest; render check

**Depends on:** S7.11, S12.1

**Traces:** FR-63, NFR-28

### S12.5 Workflows call the reusable workflows

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a release manager, I want `ci.yml`, `publish.yml` and `promote.yml` calling the bootstrap reusable workflows, with the publish and promote jobs guarded by `github.event.repository.is_template`, so that a generated service passes `service-ci.yml` unmodified.

**Acceptance criteria:**

- **Given** a service generated from the template, **When** `service-ci.yml` runs, **Then** it passes unmodified
- **Given** a PR editing `release.yaml` by a human, **When** the check runs, **Then** it fails
- **Given** a branch-pinned `uses:` of a bootstrap reusable workflow, **When** `scripts/check-invariants.sh` runs without the S12.0 change, **Then** it rejects it, and the SHA-pin fallback of AD-13 applies
- **Given** the template repository itself, **When** a push runs the publish or promote workflow, **Then** the job is skipped because `github.event.repository.is_template` is true

**Verification:** Template CI on a generated repository

**Depends on:** S12.4, S6.3, S8.3, S12.0

**Traces:** FR-63

### S12.6 Template-sync propagation test

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a release manager, I want a sync of the template layout into a sandbox service that leaves values and sealed files intact, and a documented manual step for services that already exist, so that R11 is closed.

**Acceptance criteria:**

- **Given** a template change, **When** sync runs, **Then** the sandbox receives it
- **Given** local `values-test.yaml` edits, **When** sync runs, **Then** they are preserved
- **Given** an existing service whose `.templatesyncignore` is itself ignored by the sync, **When** the sync runs, **Then** the new ignore rules do not arrive, and the documented manual step adds them

**Verification:** Sandbox sync

**Depends on:** S12.5, S7.13

**Traces:** FR-63

### S12.7 Kafka consumer, retry and dead-letter topics (added from repo bundle rust-service-template)

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want a consumer command with retry and dead-letter topics, split out of S12.2, so that a poison message never blocks a stream.

**Acceptance criteria:**

- **Given** a handler that always fails, **When** the message is consumed, **Then** it is re-published to `<topic>.retry` with an incremented attempt header until the limit, then to `<topic>.dlq` with the source topic, partition and offset, and the consumer continues
- **Given** a DLQ record, **When** its headers are read, **Then** they contain no payload content and no secret
- **Given** SIGTERM during processing, **When** the grace period is long enough, **Then** the current message finishes, its offset is committed and the process exits 0

**Verification:** cargo test with a Kafka container

**Depends on:** S12.2

**Traces:** FR-32, FR-63

### S12.8 Transactional outbox and relay (added from repo bundle rust-service-template)

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want an opt-in transactional outbox with a relay, split out of S12.2, so that a topic with stateful consumers is never published from a transaction that rolled back (R8).

**Acceptance criteria:**

- **Given** an aggregate saved and an outbox row appended in one transaction, **When** the transaction rolls back, **Then** neither row exists
- **Given** a crash after publishing and before marking, **When** the relay restarts, **Then** at most that row is published again with the same event id
- **Given** two relay instances, **When** they run together, **Then** no row is claimed by both at the same time

**Verification:** cargo test with PostgreSQL and Kafka containers

**Depends on:** S12.2

**Traces:** FR-32, FR-63

### S12.9 OpenFeature client seam (added from repo bundle rust-service-template)

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a service developer, I want a feature-flag port that defaults to off, with an in-memory implementation and no provider yet, so that new behaviour ships dark and the provider can be chosen after the E28 spike without touching call sites.

**Acceptance criteria:**

- **Given** the flag port, **When** the provider fails or is absent, **Then** the evaluation answers false
- **Given** no Rust provider recorded by E28, **When** the story ends, **Then** no OFREP adapter exists and the extension-seam document says where it goes

**Verification:** cargo test; architecture check

**Depends on:** S12.1

**Traces:** FR-52, FR-63

### S12.10 PostgreSQL 19 and the direct connection (added from repo bundle rust-service-template)

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a service developer, I want local, CI and test runs on PostgreSQL 19 and documentation that deployed services connect directly in session mode, so that the template matches the platform database.

**Acceptance criteria:**

- **Given** the compose files and `.env`, **When** `make start` runs, **Then** the database container is PostgreSQL 19 and the database-backed suites pass
- **Given** a regression that appears only on 19, **When** it is found, **Then** the default stays 19 and the regression is fixed or escalated as a blocker, because the 18 fallback is a prod-only gate (PA1)

**Verification:** make setup-test-db; integration and end-to-end suites

**Depends on:** S12.1

**Traces:** FR-17, FR-63

### S12.11 Verification hooks in the reference layout

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the reference layout to declare the quality target, the suites for `deployed-verify.yml` (S37.3) and the minimal smoke Job inputs, so that every service made from the template meets the CD test gates.

**Acceptance criteria:**

- **Given** a service made from the template, **When** publish runs, **Then** the declared quality target is found and run (S36.1)
- **Given** a template without the declaration, **When** template-sync runs, **Then** the check fails

**Tasks:**

- **T12.11.1** Add the declaration to the contract file
- **T12.11.2** Add the smoke Job values and the suite declaration
- **T12.11.3** Add the sync test

**Verification:** Template tests

**Depends on:** S12.4, S36.1, S37.3

**Traces:** FR-81, FR-92

## Epic E13: Deploy contract in the PHP template and shared Kafka Messenger transport

**Goal:** Make php-service-template carry the same layout plus the shared Messenger Kafka transport (`ext-rdkafka`), outbox and idempotency middleware, a slim image and probes, consumed by user-service and core-service.

- **Owning repository:** `php-service-template`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P3
- **Depends on:** E5, E6, E7, E12, E36
- **GitHub issue:** `VilnaCRM-Org/php-service-template#205`
- **FR and NFR coverage:** FR-32, FR-64, FR-81, FR-92, NFR-28
- **Stories:** 7 active (23 planned engineer-days)
- **Repo bundle:** `specs/205-k8s-deploy-contract/` in VilnaCRM-Org/php-service-template (PR VilnaCRM-Org/php-service-template#206)
- **Repo bundle finding:** Effort: 22 engineer-days over 7 stories (the six org stories of 21 days plus S24.4). Four human or maintainer tasks (H1 to H4).
- **Open item:** the split repository for the shared transport (assumed `VilnaCRM-Org/php-messenger-kafka`) is created by a human (S13.6).
- **Open item:** a tracked `.env` is present in the production image of php-service-template and may also affect user-service and core-service (S13.1, S14.1, S15.2 each carry a negative check).
- **Decision:** k6 harness (decided 2026-12-06): the AWS k6 harness `tests/Load/aws-*` of php-service-template is owned by E30 (inventory and cost baseline), which decides keep or drop with S30.3.

### S13.1 Slim production image and probes

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want a non-root, read-only, slim FrankenPHP image with no composer or git, `/ping` and `/healthz` both served (the chart uses `/ping`, strategy 4.2) and `/api/health` for readiness, so that PHP services share one hardened base.

**Acceptance criteria:**

- **Given** the image, **When** scanned and run, **Then** it runs as non-root with a read-only root and Trivy shows no critical finding
- **Given** a `.env` file in the image, **When** the image check runs, **Then** it fails
- **Given** the database or Kafka down, **When** `/ping`, `/healthz` and `/api/health` are requested, **Then** liveness stays 200 and readiness fails

**Verification:** Image tests; Trivy

**Depends on:** none

**Traces:** FR-64, NFR-14

### S13.2 Shared Messenger Kafka transport

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want a Messenger transport on `ext-rdkafka` with `auto_setup: false`, retry and DLQ topics and keys by aggregate id, so that user-service and core-service share one transport.

**Acceptance criteria:**

- **Given** a message, **When** dispatched, **Then** it lands on the topic with the right key
- **Given** `auto_setup` enabled in a prod config, **When** CI runs, **Then** it fails

**Verification:** PHPUnit with a Kafka container

**Depends on:** S5.2, S27.4

**Traces:** FR-32, FR-64

### S13.3 Outbox, UUID v7 ids and idempotent consumers

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want a transactional outbox, UUID v7 event ids and an idempotency middleware, implemented in the shared `packages/messenger-kafka` package (the template keeps only glue), so that at-least-once delivery does not duplicate side effects (R8).

**Acceptance criteria:**

- **Given** the same event delivered twice, **When** consumed, **Then** the handler's effect happens once
- **Given** a crash between write and publish, **When** the relay restarts, **Then** the outbox holds exactly one row for the event, the relay publishes it at least once to Kafka and the idempotent consumer applies its effect once

**Verification:** PHPUnit integration

**Depends on:** S13.2

**Traces:** FR-32, FR-64

### S13.4 Reference deploy layout and workflows

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a release manager, I want the section 4.2 layout and workflows for the PHP template, so that generated PHP services pass `service-ci.yml` unmodified.

**Acceptance criteria:**

- **Given** a generated service, **When** `service-ci.yml` runs, **Then** it passes
- **Given** a thick template, **When** the check runs, **Then** it fails

**Verification:** Template CI

**Depends on:** S13.1, S12.5

**Traces:** FR-64, NFR-28

### S13.5 Prometheus metrics and JSON logs

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want Prometheus metrics (or OTLP) and JSON logs with the trace id instead of EMF, so that PHP services feed the standard rules.

**Acceptance criteria:**

- **Given** a request, **When** logged, **Then** the line is JSON with a trace id
- **Given** EMF classes in the template, **When** the grep gate runs, **Then** CI fails

**Verification:** PHPUnit; grep gate

**Depends on:** S13.1

**Traces:** FR-64, FR-50

### S13.6 Package and version the shared transport

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 2 days · **Human-only:** yes (a maintainer creates the public split repository (assumed `VilnaCRM-Org/php-messenger-kafka`) and its deploy key or App permission)

As a service developer, I want the transport published as a versioned package consumed by both PHP services, so that both services update together.

**Acceptance criteria:**

- **Given** a version bump, **When** both services update, **Then** their suites pass
- **Given** a breaking change without a major bump, **When** the release check runs, **Then** it fails
- **Given** the split repository does not exist, **When** the release workflow runs, **Then** it fails and names the missing repository (human step H1)

**Verification:** Composer install test in both services

**Depends on:** S13.3

**Traces:** FR-64

### S13.7 Verification hooks in the PHP reference layout

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the PHP template to declare the quality target and verify inputs, so that PHP services meet the CD test gates.

**Acceptance criteria:**

- **Given** a service made from the template, **When** publish runs, **Then** the declared quality target is run
- **Given** a template without the declaration, **When** the check runs, **Then** it fails

**Tasks:**

- **T13.7.1** Add the declaration
- **T13.7.2** Add the smoke Job values and the suite declaration for `deployed-verify.yml`
- **T13.7.3** Add the check

**Verification:** Template tests

**Depends on:** S13.4, S36.1, S37.3

**Traces:** FR-81, FR-92

## Epic E14: Run user-service on Kubernetes

**Goal:** Make user-service production-ready, move it from SQS, EMF and AWS SDK to Kafka, Prometheus metrics and SMTP, add its chart, flags, route and exposure ladder, and run it behind the gateway on an empty database (the A1-false branch is void, ADR-47).

- **Owning repository:** `user-service`
- **Contributing repositories:** `bootstrap-infrastructure`, `php-service-template`, `api-gateway-service`, `crm`, `website`
- **Phase:** P3
- **Depends on:** E2, E8, E9, E13, E16, E28, E33, E36
- **GitHub issue:** `VilnaCRM-Org/user-service#573`
- **FR and NFR coverage:** FR-54, FR-58, FR-66, FR-73, FR-75, FR-81, FR-84, FR-85, FR-92, NFR-21
- **Stories:** 17 active, 1 superseded (46 planned engineer-days)
- **Repo bundle:** `specs/573-k8s-migration-e14-e33/` in VilnaCRM-Org/user-service (PR VilnaCRM-Org/user-service#577)
- **Open item:** Maintainer task, not an agent edit: the stale repository steering of user-service (observability EMF guidance, ODM skills, `php-sdlc.yml`) is updated by a maintainer.
- **Decision:** OQ-7 (decided 2026-12-06, option A): today's behaviour is kept; the ORM does not cascade-delete the tokens of a removed OAuth client and tokens are removed only when they expire. No behaviour change during the migration; the pinning test B19 stays as the guard of S33.5.

### S14.1 Production-ready image

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want a non-root slim runtime image with no composer or git, no baked `.env`, `/healthz` liveness, `/api/health` readiness, timeouts (#533) and keys from a Secret (#532), so that the image can run in a hardened pod.

**Acceptance criteria:**

- **Given** the image, **When** scanned and run, **Then** it is non-root with a read-only root and Trivy shows no critical finding
- **Given** a missing key Secret, **When** the pod starts, **Then** readiness fails and liveness stays up

**Verification:** Image tests; Trivy

**Depends on:** S13.1

**Traces:** FR-58

### S14.2 Idempotent consumers (#531)

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want idempotent consumers for every message handler, so that Kafka's at-least-once delivery has no duplicate effects.

**Acceptance criteria:**

- **Given** a message delivered twice, **When** handled, **Then** the effect happens once
- **Given** a handler without an idempotency key, **When** the static check runs, **Then** it fails

**Verification:** PHPUnit

**Depends on:** S13.3, S33.3

**Traces:** FR-58

### S14.3 Kafka through the shared transport and `user.events.v1`

**Repository:** `user-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want migration to the shared transport with retry and DLQ topics keyed by user id and `user.events.v1` published through the outbox, so that the gateway can consume user events.

**Acceptance criteria:**

- **Given** a user change, **When** saved, **Then** `user.events.v1` carries the event with the user id as key
- **Given** a crash before publish, **When** the relay restarts, **Then** the event is published once

**Verification:** PHPUnit with Kafka; Behat

**Depends on:** S14.2, S13.6, S5.2, S33.4

**Traces:** FR-58

### S14.4 Prometheus metrics, health check and JSON logs

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want EMF replaced by Prometheus metrics (or OTLP), the SQS health check replaced by a Kafka metadata check, `/healthz` routed (it is allow-listed in the firewall but unrouted today) and JSON info logs with PII scrubbing (#471), so that observability follows the platform.

**Acceptance criteria:**

- **Given** a request, **When** logged, **Then** the line is JSON with a trace id and no PII
- **Given** EMF classes, **When** the grep gate runs, **Then** CI fails
- **Given** `/healthz`, **When** it is requested through the Symfony routes, **Then** it answers 200 (today it is allow-listed but has no route)

**Verification:** PHPUnit; grep gate

**Depends on:** S13.5

**Traces:** FR-58, FR-54

### S14.5 SMTP relay mail and AWS dependency removal

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want mail through `MAILER_DSN` (the SMTP relay of ADR-50) and `aws/aws-sdk-php`, `amazon-sqs-messenger` and `amazon-mailer` removed, so that the service has no AWS SDK and no SES dependency.

**Acceptance criteria:**

- **Given** `MAILER_DSN`, **When** a mail is sent in test, **Then** it is delivered
- **Given** any AWS package in `composer.json`, **When** the gate runs, **Then** CI fails

**Verification:** PHPUnit; composer audit

**Depends on:** S14.3

**Traces:** FR-58, FR-54

### S14.6 OpenFeature with GO Feature Flag

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the OpenFeature SDK with the provider chosen in E28 and `deploy/flags/{test,prod}.yaml`, code defaults off, so that new behaviour ships dark.

**Acceptance criteria:**

- **Given** the relay down, **When** a flag is evaluated, **Then** the default off is used
- **Given** `flags-lint`, **When** a flag is removed while referenced, **Then** it fails

**Verification:** PHPUnit; flags-lint

**Depends on:** S9.6, S28.5, S14.1

**Traces:** FR-58, FR-75, FR-52

### S14.7 Chart, values, Tilt, route file, CORS and workflows

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the thin chart, values, Tilt fragment, `deploy/routes/user-service.json`, the `frontendBaseUrl` CORS value and the `ci.yml`, `publish.yml` and `promote.yml` workflows calling the bootstrap reusable workflows, so that the service deploys by the platform pattern.

**Acceptance criteria:**

- **Given** the chart, **When** rendered, **Then** it passes admission fixtures
- **Given** a CORS origin not listed, **When** a browser calls, **Then** it is rejected
- **Given** a push to `main`, **When** the workflows run, **Then** they call the bootstrap reusable workflows and nothing publishes to ECR

**Verification:** helm-unittest; Behat CORS

**Depends on:** S7.11, S14.1, S7.7

**Traces:** FR-58

### S14.8 Workers and PreSync migrations

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want worker Deployments per stream (mail, batch, domain events) with fixed replicas and a PreSync expand-only migration Job, so that background work runs separately.

**Acceptance criteria:**

- **Given** the chart, **When** rendered, **Then** each worker has its own Deployment
- **Given** a contract migration in the same release, **When** reviewed, **Then** it is rejected

**Verification:** helm-unittest

**Depends on:** S14.7, S33.3

**Traces:** FR-58

### S14.9 Behat and integration suites on PostgreSQL 19

**Repository:** `user-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want compose and CI running the suites on PostgreSQL 19, so that the suites prove the ORM move.

**Acceptance criteria:**

- **Given** CI, **When** it runs, **Then** all suites pass on PostgreSQL 19
- **Given** a MongoDB reference in compose, **When** CI runs, **Then** it fails

**Verification:** make ci

**Depends on:** S33.10

**Traces:** FR-58, FR-66

### S14.10 Sealed application keys

**Repository:** `user-service` · **Phase:** P3 · **Size:** 1 day · **Human-only:** yes (a maintainer seals the secrets)

As a product owner, I want JWT, OAuth and 2FA keys generated once per environment and sealed, so that tokens survive a rebuild of the cluster (there is no legacy secret store to copy from).

**Acceptance criteria:**

- **Given** sealed keys, **When** two pods validate a token issued by one, **Then** it validates
- **Given** a key regenerated after the first issue, **When** detected, **Then** the process stops because tokens and 2FA would break

**Verification:** Token validation test

**Depends on:** S14.7, S1.9

**Traces:** FR-58

### S14.11 A1-false dump, import and switch rehearsal (superseded (greenfield, ADR-47))

**Repository:** `user-service` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no data to dump, import or rehearse (owner decision of 2026-12-12).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-73 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S14.12 Exposure ladder rehearsal

**Repository:** `user-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a release manager, I want the flag `user-service.k8s-exposure` rehearsed in test from QA through 100 percent on the caller side, so that exposure is controlled by callers.

**Acceptance criteria:**

- **Given** the flag at QA, **When** callers evaluate, **Then** only the QA cohort calls the route
- **Given** the flag set to 0, **When** callers evaluate, **Then** the route is disabled for them
- **Given** a flag step above 5 percent and no signed availability record (S36.44), **When** `flags-lint` runs, **Then** it fails

**Verification:** Test rehearsal

**Depends on:** S14.6, S9.10, S16.11, S19.8a, S14.14, S14.16, S14.17, S14.18, S16.14, S16.15, S16.16, S16.17, S36.44

**Traces:** FR-75

### S14.13 Dark promotion, budgets and egress tests

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** yes (the protected-configuration and ECR-retirement tasks go to a maintainer under the approval label)

As an SRE, I want dark promotion to prod behind the flag with load and soak within budget, p95 budget alerts and positive egress tests, so that P3 exit criteria are met.

**Acceptance criteria:**

- **Given** prod, **When** promoted dark, **Then** the QA cohort works and others see nothing
- **Given** memory above budget, **When** the soak ends, **Then** promotion is blocked
- **Given** the first GHCR publish, **When** the ECR publisher is retired, **Then** `publish-poc-images.yml` and its scripts are removed by a maintainer and the no-AWS check is clean for workflows
- **Given** the post-deploy gate of S14.14 red or the availability record unsigned, **When** dark promotion is attempted, **Then** it is blocked

**Verification:** k6; egress tests

**Depends on:** S14.8, S14.9, S14.12, S4.9, S14.14, S14.15, S14.16, S14.17, S14.18, S16.14, S16.15, S16.16, S16.17, S36.44

**Traces:** NFR-21, FR-75

### S14.14 Post-deploy gate for user-service

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a release manager, I want the Behat smoke suite (login, registration, OAuth token, password reset), Schemathesis and the k6 smoke run against the deployed service in test through `deployed-verify.yml` (S37.3), dispatched from the Rollout analysis (S37.4), with a minimal smoke Job kept in the cluster, so that a release is proven on the running service.

**Acceptance criteria:**

- **Given** a broken token endpoint in test, **When** the dispatched verification runs, **Then** `deploy/verify` is failure and the release stops
- **Given** the smoke suite, **When** it runs, **Then** it changes only its own test accounts and removes them
- **Given** a k6 smoke run whose p95 or error rate breaches its budget, **When** the verification ends, **Then** `deploy/verify` is failure

**Tasks:**

- **T14.14.1** Select the smoke scenarios
- **T14.14.2** Declare the suite for `deployed-verify.yml` and keep the minimal smoke Job
- **T14.14.3** Add the cleanup
- **T14.14.4** Add the k6 smoke with its budget

**Verification:** Dispatched verification run in test with a seeded fault

**Depends on:** S14.8, S36.2, S37.3

**Traces:** FR-81, FR-92

### S14.15 Operability pack for user-service

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a user-service dashboard, alerts for login failure and token latency, and a runbook, so that operators keep the views and alarms of today.

**Acceptance criteria:**

- **Given** the service, **When** the chart renders, **Then** its dashboard and alert rules exist
- **Given** a rule without a runbook link, **When** CI runs, **Then** it fails

**Tasks:**

- **T14.15.1** Write the alerts
- **T14.15.2** Add the dashboard values
- **T14.15.3** Write the runbook

**Verification:** Rule unit tests; docs check

**Depends on:** S14.4, S36.19, S36.11

**Traces:** FR-92, FR-85

### S14.16 Valkey lockout behaviour when the cache is lost

**Repository:** `user-service` · **Phase:** P3 · **Size:** 1 day · **Human-only:** no

As a security engineer, I want a defined behaviour when Valkey is down (lockout state fails closed for sign-in and the counters restart empty), so that a cache loss is not a bypass.

**Acceptance criteria:**

- **Given** Valkey down, **When** a sign-in is tried, **Then** the documented fail-closed answer is returned
- **Given** Valkey back with empty counters, **When** sign-ins resume, **Then** the counters restart and no error is raised

**Tasks:**

- **T14.16.1** Define the behaviour
- **T14.16.2** Add the scenario

**Verification:** Behat scenario

**Depends on:** S5.5, S36.42

**Traces:** FR-92

### S14.17 Messaging durability: redrive and dead-letter retention

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a dead-letter topic with 14 days retention, a redrive command and a lag alert, so that the SQS dead-letter behaviour is kept.

**Acceptance criteria:**

- **Given** a failing message, **When** retries end, **Then** it lands in the dead-letter topic with its error
- **Given** a dead-lettered message, **When** the redrive runs, **Then** it is processed once
- **Given** consumer lag above the limit, **When** the rule runs, **Then** an alert fires

**Tasks:**

- **T14.17.1** Add the topic settings
- **T14.17.2** Add the redrive command
- **T14.17.3** Add the lag rule

**Verification:** Integration test with the broker

**Depends on:** S5.3, S14.3

**Traces:** FR-92

### S14.18 Auth audit events

**Repository:** `user-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want sign-in, lockout, token and password-reset events written as audit lines and shipped to the audit archive, so that authentication is auditable for 400 days.

**Acceptance criteria:**

- **Given** a failed sign-in, **When** it happens, **Then** an audit line with user id and source address exists in the log store
- **Given** an audit line, **When** it is written, **Then** it holds no password or token

**Tasks:**

- **T14.18.1** Define the event list
- **T14.18.2** Write the logger
- **T14.18.3** Test the redaction

**Verification:** Unit and Behat tests

**Depends on:** S14.4, S36.15

**Traces:** FR-84, FR-92

## Epic E15: Run core-service on Kubernetes (after its security blockers)

**Goal:** Clear the five security blockers, remove Mercure, move to Kafka and Prometheus metrics, add the chart and flags, and promote only after the blockers are closed.

- **Owning repository:** `core-service`
- **Contributing repositories:** `bootstrap-infrastructure`, `php-service-template`, `crm`
- **Phase:** P3
- **Depends on:** E13, E14, E32, E34, E36
- **GitHub issue:** `VilnaCRM-Org/core-service#401`
- **FR and NFR coverage:** FR-54, FR-59, FR-67, FR-73, FR-75, FR-81, FR-92, NFR-21
- **Stories:** 8 active, 1 superseded (23 planned engineer-days)
- **Repo bundle:** `specs/issue-401-k8s-migration/` in VilnaCRM-Org/core-service (PR VilnaCRM-Org/core-service#402)
- **Decision:** C1 (decided 2026-12-06): core-service worker metrics are exported by a sidecar exporter in the worker pods, which serves the worker `/metrics` on port 9464; S15.4 is no longer blocked.
- **Decision:** C2 (decided 2026-12-06): S15.3 measures the two worker Deployments first; one Deployment serves both receivers if it fits the core-service 0.50 GB budget, and the budget is raised only if the measurement shows that one Deployment does not fit. The memory-budget item of the run summary is this same decision.

### S15.1 Security blockers gate

**Repository:** `core-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want a promotion guard that fails while issues 330, 332, 335, 343 and 344 are open, so that core-service cannot reach a public route before they are fixed.

**Acceptance criteria:**

- **Given** any of the five issues open, **When** promotion is evaluated, **Then** it is blocked
- **Given** all five closed, **When** evaluated, **Then** the guard passes

**Verification:** Workflow test with fixtures

**Depends on:** S8.5

**Traces:** FR-59

### S15.2 Remove Mercure, plain HTTP and secrets out of the image

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want Mercure removed (#355), plain HTTP on :8080 and secrets removed from the image (the secrets-out-of-image half of #327; the issue is titled signed, multi-arch, reproducible image), so that the image is hardened and simple.

**Acceptance criteria:**

- **Given** the image, **When** scanned, **Then** no secret is present
- **Given** a Mercure reference, **When** the grep runs, **Then** CI fails
- **Given** a tracked `.env` file in the image, **When** the image check runs, **Then** it fails

**Verification:** Trivy; grep gate

**Depends on:** S13.1

**Traces:** FR-59

### S15.3 Kafka, UUID v7 ids and the worker

**Repository:** `core-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want migration to Kafka (#396) with UUID v7 event ids, `auto_setup: false`, idempotent consumers and the missing worker Deployments (no `messenger:consume` worker exists today; two worker Deployments, one per consumer group, are measured first and become one Deployment for both receivers if it fits the 0.50 GB core-service budget, decision C2), so that events flow with no duplicates.

**Acceptance criteria:**

- **Given** a message delivered twice, **When** consumed, **Then** the effect happens once
- **Given** `auto_setup` on, **When** CI runs, **Then** it fails
- **Given** the two worker Deployments, **When** S15.3 completes, **Then** the memory of each is measured and recorded, together with whether one Deployment for both receivers fits the 0.50 GB core-service budget (decision C2)

**Verification:** PHPUnit with Kafka

**Depends on:** S13.6, S14.3

**Traces:** FR-59

### S15.4 Prometheus metrics and probe cleanup

**Repository:** `core-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want Prometheus metrics instead of EMF (32 `Emf*` files, with a Prometheus adapter behind `BusinessMetricsEmitterInterface`), `/ping` added and the SQS `createQueue` health probe removed, so that no AWS code remains.

**Acceptance criteria:**

- **Given** a scrape, **When** read, **Then** standard names exist
- **Given** EMF or SQS references, **When** the grep runs, **Then** CI fails
- **Given** a worker pod, **When** its metrics are scraped, **Then** the sidecar exporter serves the worker `/metrics` on port 9464 and a stopped sidecar makes the scrape fail visibly (decision C1)
- **Given** a request to `/ping`, **When** the database is down, **Then** it still answers 200, because the old health check depended on SQS

**Verification:** PHPUnit; grep; worker metrics served by the sidecar exporter (decision C1)

**Depends on:** S13.5

**Traces:** FR-59, FR-54

### S15.5 Standalone Valkey and OpenFeature flags

**Repository:** `core-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the cache on the standalone Valkey through a Sentinel-aware DSN (a configuration change, no refactor) and OpenFeature flags with default off, so that core-service follows the platform pattern.

**Acceptance criteria:**

- **Given** the cache, **When** Valkey is down, **Then** requests still succeed
- **Given** a flag removed while referenced, **When** flags-lint runs, **Then** it fails

**Verification:** PHPUnit; outage test

**Depends on:** S5.1, S9.6, S15.2

**Traces:** FR-59

### S15.6 Chart, values, Tilt and route file

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the thin chart, values, Tilt fragment and `deploy/routes/core-service.json`, so that core-service deploys by the platform pattern.

**Acceptance criteria:**

- **Given** the chart with the `core` login through the Pooler, **When** rendered, **Then** it passes admission fixtures
- **Given** an unauthenticated route, **When** the gateway test runs, **Then** it is denied
- **Given** the worker memory measured in S15.3, **When** the chart requests are summed against the budget of S4.9, **Then** one Deployment for both receivers is used if it fits the 0.50 GB core-service budget, and the budget is raised only if the measurement shows that it does not fit (decision C2)

**Verification:** helm-unittest

**Depends on:** S7.11, S15.2, S34.3

**Traces:** FR-59, FR-67

### S15.7 Live store import (if found) (superseded (greenfield, ADR-47))

**Repository:** `core-service` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no live store to import (owner decision of 2026-12-12).

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-73 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S15.8 Exposure ladder, dark promotion and budgets

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a release manager, I want a caller-side flag ladder QA to 100 percent, dark promotion and p95 budgets, so that core-service is exposed only after the gates.

**Acceptance criteria:**

- **Given** the flag at QA, **When** promoted, **Then** only QA callers reach it
- **Given** the five blockers open, **When** exposure is attempted, **Then** it is blocked
- **Given** a flag step above 5 percent and no signed availability record (S36.44), **When** `flags-lint` runs, **Then** it fails

**Verification:** k6; flags

**Depends on:** S15.1, S15.5, S15.6, S14.12, S9.10, S15.9, S16.14, S16.15, S16.16, S16.17, S36.44

**Traces:** FR-75, NFR-21, FR-54

### S15.9 Post-deploy gate and operability pack for core-service

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a release manager, I want the core-service smoke suite, Schemathesis and the k6 smoke through `deployed-verify.yml` (S37.3) dispatched from the Rollout analysis, a minimal smoke Job in the cluster, and a dashboard, alerts and runbook, so that core-service is proven and watched.

**Acceptance criteria:**

- **Given** a seeded fault in test, **When** the dispatched verification runs, **Then** `deploy/verify` is failure
- **Given** a k6 smoke run whose p95 or error rate breaches its budget, **When** the verification ends, **Then** `deploy/verify` is failure
- **Given** a rule without a runbook link, **When** CI runs, **Then** it fails

**Tasks:**

- **T15.9.1** Declare the suite and the k6 smoke with its budget for `deployed-verify.yml`
- **T15.9.2** Write the alerts and dashboard values
- **T15.9.3** Write the runbook

**Verification:** Dispatched verification run; rule tests

**Depends on:** S15.5, S36.2, S36.19, S37.3

**Traces:** FR-81, FR-92

## Epic E16: Run api-gateway-service on Kubernetes

**Goal:** Remove SQS, adopt the publish workflow, build the thin chart with the ADR 0028 invariants as tests, read the client address from `CF-Connecting-IP` behind the Cloudflare Tunnel (PROXY protocol v2 and certificate reload stay as client switches), ServiceAccount-token route registration and the idempotent bootstrap Job, and measure capacity.

- **Owning repository:** `api-gateway-service`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P2 (stories in P2, P3)
- **Depends on:** E2, E3, E5, E6, E7, E26, E36
- **GitHub issue:** `VilnaCRM-Org/api-gateway-service#29`
- **FR and NFR coverage:** FR-21, FR-49, FR-57, FR-73, FR-81, FR-84, FR-85, FR-92, NFR-5, NFR-21
- **Stories:** 17 active, 1 superseded (54 planned engineer-days)
- **Repo bundle:** `specs/29-k8s-migration/` in VilnaCRM-Org/api-gateway-service (PR VilnaCRM-Org/api-gateway-service#31)
- **Repo bundle finding:** Effort: 48 engineer-days against the org 37 (S16.1 +2, S16.4 +3, S16.5 +1, S16.6 +1, S16.7 +1, S16.8 +1, S16.13 +2). The gateway slices of E5, E25 and E26 add 11 engineer-days (E5 7, E25 1, E26 3) that are not in the estimates of those bootstrap-owned epics and are carried by the gateway lanes; the repository total is 59. The product owner accepted these 11 days on 2026-12-06 and they are recorded as a capacity delta on the timeline (see the note under the critical-path table).
- **Repo bundle finding:** PROXY protocol v2 and certificate hot reload already exist in api-gateway-service, so S16.5, S16.6 and S26.5 verify and harden them; the gateway half of risk R25 is retired.
- **Decision:** D-1 is superseded by P-D3 (ADR-29) and S16.15: the access and WAF lanes are archived for 365 days and the audit lane for 400 days in the Object Lock archive. The platform VictoriaLogs keeps only the hot window (3 days prod, 2 days test).
- **Decision:** WF-1 (decided 2026-12-12): this pilot follows the website,
  which is now the first service on the library chart and the first promoted
  on prod (PA9). Its stories keep their phase and the rehearsal of S17.9.

### S16.1 Remove SQS and `AWS_REGION`, add the single-broker Kafka gate level

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As a service developer, I want SQS, its probe and the `AWS_REGION` requirement removed (template first or directly), and an explicit single-broker Kafka gate level, so that the gateway has no AWS dependency.

**Acceptance criteria:**

- **Given** the gateway, **When** started with no AWS variables, **Then** it starts and is ready
- **Given** an AWS crate in the dependency tree, **When** the gate runs, **Then** CI fails
- **Given** the three-broker platform, **When** the gateway runs at the enforce level, **Then** it becomes ready with RF 3 and min ISR 2, and a test platform with one broker (RF 1) is accepted only at the single-broker gate level

**Verification:** cargo test; grep gate

**Depends on:** none

**Traces:** FR-57

### S16.2 Adopt `service-publish.yml`

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a release manager, I want the gateway publishing by digest with signatures instead of the `0.1.0` tag, so that images and charts are signed and pinned.

**Acceptance criteria:**

- **Given** a main push, **When** the workflow runs, **Then** the digest verifies with both signatures
- **Given** a hand-pushed tag, **When** admission runs, **Then** it is rejected

**Verification:** Workflow run; admission fixture

**Depends on:** S6.3

**Traces:** FR-57

### S16.3 Thin chart and the ADR 0028 invariants as tests

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a service developer, I want `deploy/kubernetes/*.yaml` converted to the thin chart with the invariants as helm-unittest tests using the hostname-spread values (2 replicas in prod, `ScheduleAnyway`, `READINESS_AZ_FLOOR=1`), so that the safety properties survive the move.

**Acceptance criteria:**

- **Given** prod values, **When** rendered, **Then** 2 replicas, hostname spread with `ScheduleAnyway`, `READINESS_AZ_FLOOR=1` and no node-pool selector are present
- **Given** a `minDomains: 3` in values, **When** tests run, **Then** they fail

**Verification:** helm-unittest

**Depends on:** S7.11, S16.1

**Traces:** FR-57

### S16.4 Platform YAML moved out, mesh listener dropped, access-decision store on VictoriaLogs

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 6 days · **Human-only:** no

As a platform maintainer, I want Strimzi, Valkey, Loki and Alloy YAML moved out of the repository, topics and users kept, the mesh listener dropped and the access-decision store given a VictoriaLogs adapter (it reads Loki only today), so that the repository holds only the gateway's own deployment.

**Acceptance criteria:**

- **Given** the repository, **When** searched, **Then** no Strimzi, Loki or Alloy manifest remains
- **Given** a NetworkPolicy replacing the mesh, **When** tested, **Then** an unlisted flow is denied
- **Given** the pinned VictoriaLogs, **When** the access-decision query runs, **Then** it reads through a LogsQL adapter and a readiness probe, and the query range is capped at 72h in prod and 48h in test
- **Given** the retention decision of P-D3 (D-1 is superseded), **When** ADR 0036 is written, **Then** it records hot 3 days in prod and 2 in test, archive per S16.15, and the 400-day evidence in the PostgreSQL security audit log

**Verification:** Repo grep; k3d denial test

**Depends on:** S16.3, S27.4

**Traces:** FR-57

### S16.5 Trusted client address from Cloudflare (`CF-Connecting-IP`), PROXY v2 kept as a client switch

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 6 days · **Human-only:** no

As a service developer, I want the edge to always overwrite the client-address header from `CF-Connecting-IP` and the gateway to trust the forwarded client address because only the edge can reach it (the path is cloudflared, edge `HTTPRoute`, gateway; NetworkPolicies admit the edge only from the `cloudflared` namespace and the gateway only from the `edge` namespace; `GATEWAY_PROXY_TRUSTED_CIDRS` stays and holds the cluster pod CIDR as a coarse second check, the NetworkPolicy being the boundary), and with the existing PROXY protocol v2 acceptance verified and kept as a client switch for on-prem installs, so that the gateway sees real client addresses behind the Cloudflare Tunnel.

**Acceptance criteria:**

- **Given** a request through the tunnel with `CF-Connecting-IP`, **When** it arrives, **Then** the logged client address is the header's (and with the PROXY v2 switch on, the PROXY header's)
- **Given** a connection from outside the cluster pod CIDR, **When** it carries a forwarded-address header, **Then** the header is ignored and the connection address is logged
- **Given** a request to the edge, **When** it carries a forged client-address header, **Then** the edge overwrites it from `CF-Connecting-IP` (or strips it when that is absent) before the gateway sees it
- Amended (#375), 2026-12-23: the edge does not overwrite the header. The gateway reads only `CF-Connecting-IP`, never `X-Real-IP` or `X-Forwarded-For`, and trusts it only with the four conditions of `docs/edge.md`, "Client address". This replaces the overwriting in the story and in the criterion above (ADR-52, open point 1)
- **Given** a pod outside the `edge` namespace, **When** it connects to the gateway, **Then** the NetworkPolicy drops the connection
- **Given** a header or PROXY v2 header from an address outside `GATEWAY_PROXY_TRUSTED_CIDRS`, **When** it arrives, **Then** the header is not trusted and the client address is not spoofed

**Verification:** cargo test; edge integration test

**Depends on:** S16.1, S26.5

**Traces:** FR-21, FR-57

### S16.6 Certificate mount and reload on renewal verified

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As a service developer, I want the existing certificate reload verified on a cert-manager Certificate, with a reload-failure metric, so that renewals cause no outage.

**Acceptance criteria:**

- **Given** a renewed certificate, **When** the file changes, **Then** new connections get it with no restart
- **Given** a malformed certificate file, **When** reloaded, **Then** the old certificate stays active and an error is logged

**Verification:** cargo test; kind test with a short-lived certificate

**Depends on:** S16.1

**Traces:** FR-21

### S16.7 ServiceAccount-token route registration

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 6 days · **Human-only:** no

As a service developer, I want management-API acceptance of a gateway-trusted projected ServiceAccount token validated by TokenReview, with the SealedSecret fallback, the one cluster-scoped `tokenreviews` create as an exception to the no-cluster-wide-RBAC rule, and an ingress rule to iam-control on port 8081, so that route registration needs no hand-minted credentials.

**Acceptance criteria:**

- **Given** an allowed ServiceAccount, **When** the route Job calls the API, **Then** routes apply and a repeat is a no-op
- **Given** a ServiceAccount not on the allowed list, **When** it calls, **Then** it is denied
- **Given** a ServiceAccount token of another cluster namespace not on the allowed list, **When** it calls the management API, **Then** it is denied, and the only cluster-scoped permission is `tokenreviews` create

**Verification:** cargo test; kind test

**Depends on:** S16.1, S7.7

**Traces:** FR-49

### S16.8 `iam-bootstrap`, PreSync migrate and direct database

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As a service developer, I want an always-enabled `iam-bootstrap` hook made idempotent first, with `bootstrap.adminUserId`, a PreSync `service migrate` and the gateway's direct session-mode database connection, so that the gateway comes up configured from git.

**Acceptance criteria:**

- **Given** a fresh database, **When** the hooks run, **Then** the admin and principals exist and a second run changes nothing
- **Given** a migration that is not additive, **When** reviewed, **Then** it is rejected (N and N-1 share the topic format)

**Verification:** cargo test; kind test

**Depends on:** S16.3, S2.4

**Traces:** FR-49, FR-57

### S16.9 Drain, grace period and rolling restart under load

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want `service drain` as preStop, a grace period of at least 120 seconds and a rolling-restart-under-load test, so that releases lose no accepted request.

**Acceptance criteria:**

- **Given** steady load, **When** a rolling restart runs, **Then** no accepted request is lost
- **Given** a grace period below 120 seconds, **When** the chart test runs, **Then** it fails

**Verification:** k6 harness of S7.12; helm-unittest

**Depends on:** S16.8, S7.12

**Traces:** NFR-5, FR-57

### S16.10 ADR 0028 amendment and capacity measurement

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the ADR 0028 amendment (no three-AZ topology, no dedicated node pool, Cloudflare as the proxy on the hot path, SSE heartbeat under 100 seconds) and capacity measured on test then prod before exposure, with a p95 budget alert, so that sizing rests on measurement.

**Acceptance criteria:**

- **Given** the test namespaces of the main cluster, **When** the load test runs off peak, **Then** requests are set from the measurement and the p95 budget is stored in the alert rules
- **Given** prod with different capacity, **When** re-measured, **Then** values are adjusted before exposure

**Verification:** k6 on test and prod

**Depends on:** S16.9

**Traces:** FR-57, NFR-21

### S16.11 Cloudflare Tunnel path on prod with the real client address

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As an SRE, I want an end-to-end check on prod that `api.<domain>` reaches the gateway through Cloudflare and the tunnel and the gateway sees the client address from `CF-Connecting-IP`, so that P2 entry criterion R25 is cleared.

**Acceptance criteria:**

- **Given** prod, **When** a client calls `api.<domain>`, **Then** the gateway log shows the client address and the certificate chain is the gateway's
- **Given** the trusted header missing or spoofable, **When** the check runs, **Then** P2 entry is blocked and the edge fallback ADR is used

**Verification:** Prod probe; record

**Depends on:** S16.5, S16.6, S3.7, S3.2, S16.14

**Traces:** FR-21, FR-57

### S16.12 RDS dump and restore branch (A1-false) (superseded (greenfield, ADR-47))

**Repository:** `api-gateway-service` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no RDS instance to dump or restore.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-73 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S16.13 Tilt fragment, local values, documentation and architecture model (added from repo bundle api-gateway-service)

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want a Tilt fragment, `values-local.yaml`, updated documentation and the architecture model for the new deployment of the gateway, so that the gateway starts in the local k3d and the documents match the platform layout.

**Acceptance criteria:**

- **Given** the org local cluster, **When** the Tilt fragment runs, **Then** the gateway answers `GET /ping` on the local host
- **Given** the documents and the architecture model, **When** the documentation gate and the architecture-model gate run, **Then** both pass and no document names a removed command, variable or path

**Verification:** Local k3d run; documentation and architecture-model gates

**Depends on:** S16.3, S16.8, S10.3

**Traces:** FR-55, FR-57

### S16.14 Post-deploy gate for api-gateway-service

**Repository:** `api-gateway-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a release manager, I want the gateway e2e tests, Schemathesis and k6 smoke run against the deployed gateway in test through `deployed-verify.yml` (S37.3), dispatched from the Rollout analysis (S37.4), with a minimal smoke Job kept in the cluster, so that policy and routing are proven before prod.

**Acceptance criteria:**

- **Given** a broken route policy in test, **When** the dispatched verification runs, **Then** `deploy/verify` is failure
- **Given** the verification, **When** it runs, **Then** it uses test routes only (and, in prod, the read-only specs with synthetic tenants of S37.17)

**Tasks:**

- **T16.14.1** Declare the e2e suite for `deployed-verify.yml`
- **T16.14.2** Add Schemathesis and k6 smoke
- **T16.14.3** Add the test-route guard

**Verification:** Dispatched verification run with a seeded fault

**Depends on:** S16.3, S36.2, S37.3

**Traces:** FR-81, FR-92

### S16.15 Access-decision log archive

**Repository:** `api-gateway-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want the access-decision log shipped to the locked archive (365 days access lane, 400 days audit lane, P-D3), so that the retention of today is kept beyond the hot store.

**Acceptance criteria:**

- **Given** an access decision, **When** the day ends, **Then** it is in the matching archive object
- **Given** the hot store at 3 days, **When** the audit endpoint is queried for an older decision, **Then** the runbook retrieves it from the archive

**Tasks:**

- **T16.15.1** Label the two lanes
- **T16.15.2** Add the sink
- **T16.15.3** Write the retrieval steps

**Verification:** Archive count check

**Depends on:** S16.4, S36.15

**Traces:** FR-84, FR-92

### S16.16 Gateway saturation, replica and policy-state alerts

**Repository:** `api-gateway-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As an SRE, I want alerts for saturation, a single ready replica and stale policy state, and a gateway dashboard, so that the gateway is watched.

**Acceptance criteria:**

- **Given** one ready replica in prod, **When** the rule runs, **Then** an alert fires
- **Given** healthy replicas, **When** the rule runs, **Then** nothing fires

**Tasks:**

- **T16.16.1** Write the rules
- **T16.16.2** Add the dashboard values

**Verification:** Rule unit tests

**Depends on:** S16.10, S36.19

**Traces:** FR-92, FR-85

### S16.17 Gateway replicas and autoscaling inside the budget

**Repository:** `api-gateway-service` · **Phase:** P3 · **Size:** 1 day · **Human-only:** no

As an SRE, I want two gateway replicas in prod and an HPA inside the memory budget, so that a pod loss is not an outage.

**Acceptance criteria:**

- **Given** two replicas, **When** one is deleted, **Then** requests continue
- **Given** requests above the budget, **When** CI renders, **Then** the check fails

**Tasks:**

- **T16.17.1** Set replicas and HPA
- **T16.17.2** Run the harness

**Verification:** Rolling-restart harness; budget test

**Depends on:** S4.9, S16.10

**Traces:** FR-92

### S16.18 Scheduled Kafka policy-state drill

**Repository:** `api-gateway-service` · **Phase:** P3 · **Size:** 1 day · **Human-only:** no

As an SRE, I want the Kafka policy-state recovery drill re-run every quarter, so that the one-off drill does not go stale.

**Acceptance criteria:**

- **Given** a quarter end, **When** the schedule runs, **Then** the drill result is recorded
- **Given** a failed drill, **When** it ends, **Then** an issue is opened

**Tasks:**

- **T16.18.1** Add the schedule
- **T16.18.2** Record the result

**Verification:** Scheduled drill run

**Depends on:** S5.4, S16.10

**Traces:** FR-92

## Epic E17: Move notification-service onto the library chart and Rollouts

**Goal:** Move the pilot service onto `vilna-service`, declare its topic and Kafka user, convert it to a canary Rollout, prove zero-downtime restarts and capacity, and promote it by git. All changes are coordinated with the session that owns notification-service pull requests.

- **Owning repository:** `notification-service`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P2
- **Depends on:** E5, E6, E7, E8, E12, E16, E36
- **GitHub issue:** `not yet opened - coordinate with owning session`
- **FR and NFR coverage:** FR-25, FR-43, FR-56, FR-81, FR-92, NFR-5, NFR-21
- **Stories:** 10 active (22 planned engineer-days)
- **Repo bundle:** owned by the notification-service session
- **Decision:** WF-1 (decided 2026-12-12): this pilot follows the website,
  which is now the first service on the library chart and the first promoted
  on prod (PA9). It stays the proof of the stateful path and of S17.9.

### S17.1 Coordination with the owning session

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 1 day · **Human-only:** yes (coordination with the owning session and the user's go-ahead)

As a product owner, I want a recorded handshake with the session that owns notification-service pull requests, so that no change collides with that session's work.

**Acceptance criteria:**

- **Given** the plan, **When** shared with the owning session, **Then** it acknowledges which PRs it keeps and which it hands over
- **Given** no acknowledgement, **When** a notification-service PR is about to open, **Then** it is not opened

**Verification:** Recorded message exchange

**Depends on:** none

**Traces:** FR-56

### S17.2 Protected lint-rule change for chart templates

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 1 day · **Human-only:** yes (protected configuration only a maintainer edits)

As a maintainer, I want one ignore rule for `deploy/chart/templates/**` in the protected lint configuration of each template and of notification-service, so that templates can be named `*.yaml`.

**Acceptance criteria:**

- **Given** the rule PR, **When** a maintainer adds the approval label, **Then** it merges
- **Given** an agent editing the protected configuration, **When** it is attempted, **Then** it is escalated and not edited

**Verification:** PR with approval label

**Depends on:** S17.1

**Traces:** FR-43

### S17.3 Topic `notifications` and the Kafka user

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the topic `notifications` (1 partition; RF 3 and min ISR 2 in prod, RF 1 in test) and a SCRAM user with Read and Describe on `iam.events.v1` and Read on group `notification-history` and Read, Write, Describe on `notifications`, so that the service has exactly the access ADR 0030 needs.

**Acceptance criteria:**

- **Given** the provision Job, **When** it runs twice, **Then** it makes no change
- **Given** the grant of Read and Describe on `iam.events.v1` listed in `platform/kafka-grants.yaml` and rendered into `kafka/kafka-grants` (added in S7.6), **When** the Job runs, **Then** the ACL is created although the topic lacks the service prefix
- **Given** the user writing to another prefix, **When** it tries, **Then** it is denied

**Verification:** kind test

**Depends on:** S17.1, S7.6, S27.4

**Traces:** FR-56

### S17.4 Chart on `vilna-service`

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the chart on the library chart with `values-local`, `values-test`, `values-prod`, `release.yaml` and a Tilt fragment, with `*.yaml.txt` templates renamed after the lint rule, so that the pilot proves the library chart.

**Acceptance criteria:**

- **Given** the chart, **When** rendered, **Then** it passes the admission fixtures for test and prod
- **Given** `*.yaml.txt` files after the rule, **When** CI runs, **Then** it fails if any remain

**Verification:** helm-unittest; render

**Depends on:** S17.2, S7.11, S12.4

**Traces:** FR-56, FR-43

### S17.5 Canary Rollout

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the Deployment converted to a Rollout with canary 25, 50, 100 by replica ratio, analysis between steps, slow scale-down and a 60 second preStop and grace budget, so that releases are safe and reversible.

**Acceptance criteria:**

- **Given** a good revision, **When** promoted, **Then** all steps pass
- **Given** a bad revision, **When** analysed, **Then** it aborts to stable

**Verification:** kind and test run

**Depends on:** S17.4, S8.9

**Traces:** FR-56, FR-43, NFR-5

### S17.6 Rolling restart under load and capacity

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the rolling-restart-under-load test and a capacity measurement on the test namespaces with a p95 budget, so that no events are lost and sizing is measured.

**Acceptance criteria:**

- **Given** steady load, **When** restarted, **Then** no events are lost
- **Given** the capacity limit, **When** measured, **Then** it is recorded (issue 23) and a p95 budget alert is stored

**Verification:** k6; recorded measurement

**Depends on:** S17.5, S7.12

**Traces:** NFR-5, NFR-21, FR-56

### S17.7 SSE idle timeout and reconnect

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want an SSE idle timeout longer than the heartbeat and `Last-Event-ID` reconnect through the edge, so that streams survive canaries.

**Acceptance criteria:**

- **Given** a client, **When** two heartbeats pass, **Then** it stays connected
- **Given** a canary step dropping the connection, **When** the client reconnects, **Then** it resumes from `Last-Event-ID`

**Verification:** Playwright or k6 SSE test

**Depends on:** S17.5, S3.1

**Traces:** FR-25, FR-43

### S17.8 Route registration and prod promotion

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a release manager, I want the route registered by the route Job, e2e (issue 25) green and promotion to prod by ref, so that the pilot reaches prod through git only.

**Acceptance criteria:**

- **Given** a promoted revision, **When** the route Job runs, **Then** the route registers and the CRM can subscribe through `api.<domain>`
- **Given** a failed e2e, **When** promotion runs, **Then** nothing is promoted

**Verification:** e2e on test; promotion record

**Depends on:** S17.6, S16.7, S8.5, S17.10

**Traces:** FR-56

### S17.9 P2 rehearsal on real prod: abort, reset, block, hold

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** yes (a human closes the `hold-prod` issue)

As an SRE, I want abort, reset, block and hold exercised on real prod with the pilots and the App moving the ref, so that the release mechanics are proven before a user exists.

**Acceptance criteria:**

- **Given** a deliberately bad pilot revision, **When** promoted to prod, **Then** analysis fails, prod aborts, the ref resets in under 3 minutes and the next scheduled run does not re-promote it
- **Given** the previous tag missing, **When** a manual rollback is dispatched, **Then** it fails clearly and `deploy/prod` is unchanged

**Verification:** Recorded rehearsal on prod (belongs to E8; run with the E16 and E17 pilots)

**Depends on:** S8.8, S17.6, S16.9, S16.14

**Traces:** FR-47, NFR-1, NFR-20, NFR-17

### S17.10 Verification Job and dashboard for notification-service

**Repository:** `notification-service` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a release manager, I want the notification-service smoke suite through `deployed-verify.yml` (S37.3) with a minimal smoke Job in the cluster, and a dashboard, coordinated through S17.1 because another session owns the repository, so that it meets the CD test gates.

**Acceptance criteria:**

- **Given** the handshake of S17.1, **When** the story starts, **Then** the other session has accepted the change
- **Given** a seeded fault in test, **When** the dispatched verification runs, **Then** `deploy/verify` is failure

**Tasks:**

- **T17.10.1** Agree the change with the owning session
- **T17.10.2** Declare the suite for `deployed-verify.yml`
- **T17.10.3** Add the dashboard values

**Verification:** Dispatched verification run

**Depends on:** S17.1, S36.2, S36.19, S37.3

**Traces:** FR-81, FR-92

## Epic E18: Serve crm from Kubernetes with static-web-server

**Goal:** Package the SPA as a read-only static-web-server image, move flags to OpenFeature, and serve the live site for the first time from the cluster after the in-cluster canary and the asset check pass (no record switch: the zone is fresh).

- **Owning repository:** `crm`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P4
- **Depends on:** E3, E7, E8, E14, E19, E24, E28, E36
- **GitHub issue:** `VilnaCRM-Org/crm#417`
- **FR and NFR coverage:** FR-22, FR-25, FR-60, FR-74, FR-75, FR-81, FR-83, FR-89, FR-91
- **Stories:** 11 active, 1 superseded (29 planned engineer-days)
- **Repo bundle:** `specs/417-k8s-static-web-server/planning-artifacts/` in VilnaCRM-Org/crm (PR VilnaCRM-Org/crm#418)
- **Repo bundle finding:** Effort: 19 engineer-days against the org 15 (S18.1 +1, S18.2 +1, S18.3 +1, S18.4 +1).
- **Decision:** WF-1 (decided 2026-12-12): crm follows the website. S18.1
  reuses the runtime-config seam of S19.1, and the crm first serve keeps its
  hardened order (S18.6 depends on the edge, verification and parity stories).

### S18.1 static-web-server image with runtime config

**Repository:** `crm` · **Phase:** P4 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the SPA packaged on static-web-server with an
init container rendering `index.html` and `serve.json` into an emptyDir and a
read-only root, reusing the runtime-config seam that the website builds first
in S19.1 (PA9), so that one digest runs in test and prod.

**Acceptance criteria:**

- **Given** the image, **When** run with a read-only root, **Then** it serves the site
- **Given** a missing runtime variable, **When** the init container runs, **Then** it fails clearly
- **Given** a new build, **When** the image is built, **Then** it also carries the hashed assets named in the own manifests of the previous two builds only (copied from the previous released digest, so older builds drop out and the image does not grow without bound), so a tab opened before a release can still load its chunks

**Verification:** Container test; Playwright

**Depends on:** S7.8, S24.1, S19.1

**Traces:** FR-60

### S18.2 CSP, header variables and sandbox workflows

**Repository:** `crm` · **Phase:** P4 · **Size:** 3 days · **Human-only:** no

As a service developer, I want localhost removed from the prod CSP, `REACT_APP_CONTINUOUS_DEPLOYMENT_HEADER_*` removed and the sandbox workflows removed (replaced by the test-cluster previews of S36.20), so that no legacy delivery code remains in crm.

**Acceptance criteria:**

- **Given** the prod CSP, **When** linted, **Then** no localhost appears and the Sentry DSN origin stays in the policy (only localhost is dropped)
- **Given** a sandbox workflow, **When** the repository is scanned, **Then** none exists

**Verification:** Header lint; grep

**Depends on:** S18.1, S30.6

**Traces:** FR-60

### S18.3 OpenFeature web SDK and caller-side ladder

**Repository:** `crm` · **Phase:** P4 · **Size:** 4 days · **Human-only:** no

As a service developer, I want the OpenFeature web SDK with the GO Feature Flag web provider replacing the flag source of the HTML-shell runtime block (crm has no GrowthBook) with one flags endpoint setting, and `user-service.k8s-exposure` as the first flag, so that backend exposure is decided in the caller.

**Acceptance criteria:**

- **Given** the flags endpoint, **When** the flag is on for the QA cohort, **Then** the SPA calls the user-service route
- **Given** the relay unreachable, **When** the SPA starts, **Then** defaults (off) apply and the SPA still loads
- **Given** the flag source of the runtime block before the change, **When** the SDK is wired, **Then** the old flag source is removed and `user-service.k8s-exposure` is the only flag shipped, off by default

**Verification:** Jest; Playwright

**Depends on:** S18.1, S9.6, S28.5

**Traces:** FR-60, FR-75

### S18.4 Chart, `HTTPRoute` and the stream end-to-end test

**Repository:** `crm` · **Phase:** P4 · **Size:** 4 days · **Human-only:** no

As a service developer, I want the chart with an HTTPRoute for `app.<domain>`, a Tilt fragment and an end-to-end test of the notification stream that the browser opens directly against `api.<domain>`, so that crm is served by the platform and the stream survives the edge.

**Acceptance criteria:**

- **Given** the chart, **When** rendered, **Then** it passes admission fixtures, and an HTTPRoute pointing at a missing Service fails the render test
- **Given** the stream that the browser opens directly against `api.<domain>`, not through the crm route, **When** it runs across two heartbeats, **Then** it stays connected, and crm owns only this end-to-end test while the idle timeout belongs to E26 and E17

**Verification:** helm-unittest; Playwright

**Depends on:** S18.1, S3.10

**Traces:** FR-22, FR-25

### S18.5 Parallel host and asset check (superseded (greenfield, ADR-47))

**Repository:** `crm` · **Phase:** P4 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no parallel host; the first serve of crm is S18.6.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-74 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S18.6 crm first serve and 7-day observation window

**Repository:** `crm` · **Phase:** P4 · **Size:** 2 days · **Human-only:** yes (first-serve approval and run) · **Lane:** Pulumi single writer

As a product owner, I want one previewed change set (the Cloudflare cache rules of S36.12 in Pulumi and the Git change that promotes the crm route over the holding-page route; the records already point at the tunnel since S3.7) so that the site is served for the first time by the new cluster with zero failed requests (there is no old distribution and the zone is fresh).

**Acceptance criteria:**

- **Given** the approved preview, **When** applied and the crm route is promoted over the holding page, **Then** k6 probes show no failures and the 7-day observation window starts
- **Given** an SLO breach in the window, **When** detected, **Then** the Rollouts abort or a Git revert restores the holding-page route (the route promotion is reverted in Git)
- **Given** any of the stories S36.7 to S36.12, S18.7 to S18.12 or S36.44 is not merged or signed, **When** the switch is attempted, **Then** it is blocked

**Verification:** Pulumi preview; k6; the first serve on the test zone

**Depends on:** S18.4, S14.13, S36.7, S36.8, S36.9, S36.10, S36.11, S36.12, S18.7, S18.8, S18.9, S18.10, S18.11, S18.12, S36.44, S39.12, S39.14

**Traces:** FR-74, FR-83, FR-91

### S18.7 crm deployed-origin suite

**Repository:** `crm` · **Phase:** P4 · **Size:** 5 days · **Human-only:** no

As a frontend developer, I want Playwright e2e and visual, Lighthouse desktop and mobile, memlab, the k6 smoke and the content check run against the deployed test origin through `deployed-verify.yml` (S37.3) on GitHub-hosted runners, dispatched from the Rollout analysis (S37.4), so that every old pipeline test runs again, now on the real origin.

**Acceptance criteria:**

- **Given** a release with a Lighthouse score below its floor, **When** the dispatched verification runs, **Then** `deploy/verify` is failure
- **Given** the four k6 suites (smoke, average, stress and spike), **When** the verification runs, **Then** the smoke runs in `deployed-verify.yml` on GitHub and the other three run as an in-cluster k6 Job in test only, outside the shadow step (S37.3), so all four run and none is dropped
- **Given** a seeded failure in each of e2e, visual, memlab and k6, **When** the dispatched verification runs, **Then** each one makes `deploy/verify` failure on its own
- **Given** a seeded visual diff above its threshold, **When** the dispatched verification runs, **Then** the visual step fails (visual applies to crm only)
- **Given** a run, **When** it ends, **Then** the reports are linked in the status

**Tasks:**

- **T18.7.1** Declare the suites for `deployed-verify.yml`
- **T18.7.2** Point them at the deployed origin
- **T18.7.3** Keep the floors in the crm repository
- **T18.7.4** Publish the reports

**Verification:** Dispatched verification run in test with seeded failures

**Depends on:** S18.4, S36.2, S37.3

**Traces:** FR-91, FR-81

### S18.8 crm deployed-shell check

**Repository:** `crm` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As a release manager, I want a check on every release that matches today's `spa_healthcheck.py` (routes `/`, `/sign-in`, `/sign-in/` and `/sign-up`, the shell, the runtime config, the assets and the release manifest), so that a release with missing chunks or a wrong shell is caught.

**Acceptance criteria:**

- **Given** a hashed asset answering 200 with an HTML page, **When** the check runs, **Then** it fails
- **Given** a coherent release, **When** the check runs, **Then** it passes
- **Given** a later release after the switch, **When** the check runs with the hashed asset URLs of the previous release, **Then** each still returns the file and not an HTML page, and a missing previous chunk fails the check
- **Given** a route whose shell or title differs from `/` (the title is VilnaCRM and there is exactly one `#root`), **When** the check runs, **Then** it fails
- **Given** a runtime config that is missing, is not one JSON object, uses a placeholder host or uses plain HTTP outside localhost, **When** the check runs, **Then** it fails
- **Given** a request for a missing asset path, **When** the check runs, **Then** the answer must be 403 or 404 and any other status fails
- **Given** a served shell whose sha256 differs from the `index_sha256` of the release manifest, **When** the check runs, **Then** it fails

**Tasks:**

- **T18.8.1** Extend the asset check
- **T18.8.2** Add it to the post-sync Job
- **T18.8.3** Add it to the probes
- **T18.8.4** Port the route, shell, runtime-config, missing-asset and manifest checks of `spa_healthcheck.py`

**Verification:** Check script tests

**Depends on:** S18.4, S36.4

**Traces:** FR-91

### S18.9 crm publish quality target

**Repository:** `crm` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As a frontend developer, I want crm to declare unit, lint, TypeScript and integration checks as its quality target, so that publish is binding.

**Acceptance criteria:**

- **Given** a failing unit test on a merged commit, **When** publish runs, **Then** no image is released
- **Given** the declaration, **When** it is read, **Then** the four checks are listed

**Tasks:**

- **T18.9.1** Add the make target
- **T18.9.2** Declare it
- **T18.9.3** Test the failure

**Verification:** Workflow run

**Depends on:** S18.4, S36.1

**Traces:** FR-91, FR-81

### S18.10 crm header and `www.app` host parity

**Repository:** `crm` · **Phase:** P4 · **Size:** 1 day · **Human-only:** no

As a security engineer, I want the CDN header set (HSTS with preload, COOP, COEP, CORP) in the header baseline and a check of whether `www.app.<domain>` is used, so that no header or host is lost silently.

**Acceptance criteria:**

- **Given** the served response, **When** the header test runs, **Then** each header of the baseline is present
- **Given** access logs of 30 days, **When** `www.app` use is checked, **Then** the result decides whether a record is kept, and a kept host is renamed to a first-level host (Universal SSL on the Free plan does not cover `www.app.<domain>`; Advanced Certificate Manager is not planned)

**Tasks:**

- **T18.10.1** Add the headers
- **T18.10.2** Check the logs
- **T18.10.3** Record the decision

**Verification:** Header test; log check

**Depends on:** S18.2

**Traces:** FR-91

### S18.11 crm brotli, metrics and delivery evidence

**Repository:** `crm` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As an SRE, I want brotli and gzip, the static-web-server metrics and the cache classes shown with a measurement of time to first byte from two distant regions, so that the change to the user is known.

**Acceptance criteria:**

- **Given** a request with brotli accepted, **When** it is served, **Then** the answer is brotli
- **Given** the metrics endpoint, **When** scraped, **Then** request and status counters exist for the alerts

**Tasks:**

- **T18.11.1** Enable compression
- **T18.11.2** Check the metrics
- **T18.11.3** Record the measurement

**Verification:** Header test; k6 measurement

**Depends on:** S18.1, S36.11

**Traces:** FR-91, FR-83

### S18.12 crm release runbook and delivery diagram

**Repository:** `crm` · **Phase:** P4 · **Size:** 1 day · **Human-only:** no

As an SRE, I want a release and rollback runbook and a delivery diagram for crm, so that the path is documented.

**Acceptance criteria:**

- **Given** the runbook, **When** a rollback drill follows it, **Then** it ends without an undocumented step
- **Given** the diagram, **When** the docs check runs, **Then** it matches the chart

**Tasks:**

- **T18.12.1** Write the runbook
- **T18.12.2** Draw the diagram

**Verification:** Drill record

**Depends on:** S18.4, S36.34

**Traces:** FR-91, FR-89

## Epic E19: Serve website from Kubernetes with static-web-server

**Goal:** Add the runtime-config seam, generate the static-web-server
configuration from one source, re-point the header lints, and serve the live
site for the first time from the cluster, as the first service of the cluster
(PA9).

- **Owning repository:** `website`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P2 (stories in P2, P3, P4, P5)
- **Depends on:** E3, E7, E8, E36, E39
- **GitHub issue:** `VilnaCRM-Org/website#546`
- **FR and NFR coverage:** FR-22, FR-54, FR-61, FR-74, FR-81, FR-83, FR-90, FR-91
- **Stories:** 14 active (32 planned engineer-days)
- **Repo bundle:** `specs/546-k8s-static-web-server/planning-artifacts/` in VilnaCRM-Org/website (PR VilnaCRM-Org/website#547)
- **Repo bundle finding:** Effort: about 24 engineer-days against the org 10 (the six org stories grow by 5 and the proposed stories S19.7, S19.8a, S19.8b and S19.9 add 9); S20.2 adds 2 in E20.
- **Open item:** OQ-1: does the `vilna-service` library chart support HTTPRoute filters (for the test `X-Robots-Tag`) and probe-path overrides? Answered by S7.2 and S7.8 before S19.5.
- **Decision:** WF-1 (decided 2026-12-12): the website is the first service on
  the cluster, on test and on prod. S19.1, S19.3, S19.7, S19.5 and S19.6 move
  from P4 to P2 and belong to M-WEB (S19.6 follows it). S19.1 has no
  dependency on crm, and crm reuses its seam. S19.4, S19.8a, S19.8b, S19.10 to
  S19.13 and S20.2 follow the first serve.

### S19.1 Runtime-config seam

**Repository:** `website` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a service developer, I want a runtime-config seam built first in website
(crm reuses it later in S18.1), so that one digest runs in test and prod.

**Acceptance criteria:**

- **Given** one image, **When** run with test and prod config, **Then** it serves each correctly
- **Given** a build-time environment variable in the bundle, **When** the check runs, **Then** it fails
- **Given** the greenfield build (no legacy API origin exists), **When** the runtime block is rendered, **Then** it carries no legacy API origin
- **Given** the seam of this story, **When** S18.1 is planned, **Then** it
  reuses the seam and does not build a second one, and this story has no
  dependency on any crm story

**Verification:** Jest; Playwright

**Depends on:** none

**Traces:** FR-61

### S19.2 Fix `*.localhost` for local

**Repository:** `website` · **Phase:** P4 · **Size:** 1 day · **Human-only:** no

As a service developer, I want the website working on `*.localhost`, so that local development matches the platform.

**Acceptance criteria:**

- **Given** local start, **When** `website.localhost` is opened, **Then** the site loads
- **Given** a hard-coded domain, **When** the lint runs, **Then** it fails

**Verification:** Playwright

**Depends on:** S19.1, S10.3

**Traces:** FR-61

### S19.3 Generate server config from one source

**Repository:** `website` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 4 days · **Human-only:** no

As a service developer, I want static-web-server configuration (redirects, rewrites, security headers, cache classes) generated from `config/routes.json` and `config/security-headers.json`, so that the site rules live in one source and CloudFront Functions are never needed (void, ADR-47).

**Acceptance criteria:**

- **Given** the sources, **When** the generator runs, **Then** the config is produced deterministically
- **Given** a hand edit to the generated file, **When** CI runs, **Then** it fails

**Verification:** Generator tests

**Depends on:** S19.1

**Traces:** FR-61

### S19.4 Re-point `verify-edge-allowlist` and `lint-headers`

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 2 days · **Human-only:** no

As a service developer, I want the two lints reading the generated configuration, so that header checks still guard the site.

**Acceptance criteria:**

- **Given** a valid config, **When** the lints run, **Then** they pass
- **Given** a missing security header, **When** linted, **Then** they fail

**Verification:** make lint targets

**Depends on:** S19.3

**Traces:** FR-61

### S19.5 Chart, apex and `www` routes, uptime check

**Repository:** `website` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a service developer, I want the chart with HTTPRoutes for apex and `www` and the scheduled uptime check kept out of cluster, so that website is served by the platform.

**Acceptance criteria:**

- **Given** the chart, **When** rendered, **Then** it passes admission fixtures
- **Given** the uptime check failing, **When** it runs, **Then** an alert is raised
- **Given** the library chart without the `HTTPRoute` of S7.8, **When** the
  website chart is rendered, **Then** the render test fails, because the apex
  and `www` routes need it (open item OQ-1 of E19)

**Verification:** helm-unittest; check run

**Depends on:** S19.3, S3.10, S19.7, S7.8

**Traces:** FR-22, FR-54

### S19.6 website first serve on prod

**Repository:** `website` · **Phase:** P2 · **Milestone:** M-WEB exit (website first serve) · **Size:** 1 day · **Human-only:** yes (first-serve approval and run) · **Lane:** Pulumi single writer

As a product owner, I want the website to be the first service that the new
cluster serves on prod (the site route promoted over the holding-page route;
the records already point at the tunnel) with an asset check, so that the
first real traffic reaches a site proven on test, and there is no old origin
to switch from or to fall back to.

**Acceptance criteria:**

- **Given** the approved preview, **When** applied, **Then** probes show no failures
- **Given** a missing hashed asset, **When** checked, **Then** the first serve
  is blocked
- **Given** the website Rollout in test, **When** the test-zone apex and `www` routes are promoted over the holding page to it, **Then** k6 probes show zero failed requests
- **Given** the first serve has run, **When** a rollback is needed, **Then** a Rollouts abort or a Git revert restores the holding-page route (the route promotion is reverted in Git)
- **Given** any M-WEB story not merged, **When** the first serve is attempted,
  **Then** it is blocked
- **Given** a story that follows the website first serve (S36.7, S36.8, S36.10
  to S36.12, S36.44, S19.4 or S19.10 to S19.13) not yet merged, **When** the
  first serve is attempted, **Then** it is not blocked, and the first-serve
  record lists each open item with its owner, which the product owner accepts
  (PA9)
- **Given** the Cloudflare Free protections of S36.9 (Always Use HTTPS, the
  TLS 1.2 floor and the free managed WAF rules), **When** the first serve is
  attempted with any of them off for the apex or `www`, **Then** it is blocked
- **Given** the first serve has run, **When** day 1 passes, **Then** the
  website SLO and probe alerts of S9.2 are active and the 7-day window of
  S0.12 is open for the website

**Verification:** Pulumi preview; k6; test-zone first-serve record

**Depends on:** S1.10, S8.8, S19.5, S36.9, S38.3, S39.8, S39.12

**Traces:** FR-74, FR-83, FR-91

### S19.7 Image on static-web-server, publish and promote (added from repo bundle website)

**Repository:** `website` · **Phase:** P2 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a release manager, I want the website image on static-web-server from an accepted registry, with a linux/amd64 publish (multi-arch after M-WEB) and promote workflows calling the bootstrap reusable workflows, so that the site is served by a hardened read-only image that the platform publishes and promotes.

**Acceptance criteria:**

- **Given** the image, **When** it runs with a read-only root and a non-root user, **Then** it serves the site and the e2e, visual, a11y, memory, load and Lighthouse suites pass with unchanged baselines
- **Given** a base image from ECR or Docker Hub, **When** the Docker policy lint runs, **Then** it fails unless a maintainer exception is recorded for a test-only image
- **Given** a push to `main`, **When** the publish workflow runs, **Then** a
  linux/amd64 digest is signed and smoke-tested (Contabo is x86; the
  multi-arch matrix of S24.2 and the arm64 smoke test follow after M-WEB)
- **Given** a new build, **When** the image is built, **Then** it also carries the hashed assets named in the own manifests of the previous two builds only, so a tab opened before a release can still load its chunks
- **Given** S24.2 not yet merged, **When** the publish workflow runs for the
  website, **Then** it needs no arm64 builder and does not fail on the missing
  matrix

**Verification:** Container test; full website suites; render fixture with `cosign verify`

**Depends on:** S19.3, S6.1, S6.3, S7.11

**Traces:** FR-61, FR-35

### S19.8a OpenFeature web seam with a build-time flags endpoint (added from repo bundle website)

**Repository:** `website` · **Phase:** P3 · **Milestone:** after the website first serve · **Size:** 2 days · **Human-only:** no

As a service developer, I want an OpenFeature web client in website, initialised after first paint and gating the sign-up submit on `user-service.k8s-exposure`, with the flags endpoint read from a build-time variable, so that website callers decide exposure of the user-service route before P4 runtime config exists.

**Acceptance criteria:**

- **Given** the flag on for the QA cohort, **When** the sign-up form submits, **Then** the Kubernetes route is called
- **Given** the relay unreachable, **When** the site starts, **Then** defaults (off) apply and the page loads
- **Given** the flag off, **When** the form submits, **Then** the Kubernetes route is not called and the unavailable state is shown (no legacy origin exists)

**Verification:** Jest with a mocked provider; Playwright; make test-a11y

**Depends on:** S9.6, S28.5

**Traces:** FR-61, FR-75

### S19.8b Move the flags endpoint to runtime config (added from repo bundle website)

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 1 day · **Human-only:** no

As a service developer, I want the flags endpoint moved from the build-time variable to the runtime-config block, so that one digest runs in test and prod.

**Acceptance criteria:**

- **Given** two runtime configurations, **When** the same image starts with each, **Then** each uses its own flags endpoint
- **Given** a build-time flags variable left in the bundle, **When** the check runs, **Then** it fails

**Verification:** Playwright with two configurations

**Depends on:** S19.1, S19.8a

**Traces:** FR-61, FR-75

### S19.9 Retire the AWS delivery path from the repository and re-point the guardrails (added from repo bundle website)

**Repository:** `website` · **Phase:** P5 · **Size:** 3 days · **Human-only:** yes (a human confirms the last task)

As a platform maintainer, I want the sandbox workflows, the CloudFront and CodePipeline delivery path and their guardrail assertions retired in the order that keeps every assertion armed (the sandbox-workflow task may start at the beginning of P4), so that no CloudFront or CodePipeline reference remains in website outside ADR history.

**Acceptance criteria:**

- **Given** the sandbox workflows are removed, **When** the guardrail suite runs, **Then** assertion G is inverted in the same pull request, because it fails closed once the workflows vanish
- **Given** the first serve of S19.6 has happened, **When** the old deploy action is removed, **Then** `cloudfront_routing.js`, `security_headers.js` and `deploy.yml` are deleted in the same pull request as their replacement guardrails (no frozen stack needs them)
- **Given** each removal pull request, **When** `make lint` runs, **Then** no assertion was deleted without an equal replacement

**Verification:** make lint; make test-bats; grep for CloudFront and CodePipeline

**Depends on:** S30.6, S19.6, S19.3

**Traces:** FR-61

### S19.10 website deployed-origin suite

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 5 days · **Human-only:** no

As a frontend developer, I want Playwright e2e, Lighthouse desktop and mobile, memlab, k6 and the content check (language and route markers) run against the deployed test origin through `deployed-verify.yml` (S37.3) on GitHub-hosted runners, dispatched from the Rollout analysis (S37.4), so that the old tests run on the real origin.

**Acceptance criteria:**

- **Given** a release whose route marker is missing, **When** the dispatched verification runs, **Then** `deploy/verify` is failure
- **Given** a later release after the switch, **When** the dispatched verification requests the hashed asset URLs of the previous release, **Then** each returns the file, and a missing previous chunk makes `deploy/verify` failure
- **Given** a seeded failure in each of e2e, Lighthouse, memlab and k6, **When** the dispatched verification runs, **Then** each one makes `deploy/verify` failure on its own
- **Given** a run, **When** it ends, **Then** the reports are linked in the status

**Tasks:**

- **T19.10.1** Declare the suites for `deployed-verify.yml`
- **T19.10.2** Point them at the deployed origin
- **T19.10.3** Publish the reports

**Verification:** Dispatched verification run with seeded failures

**Depends on:** S19.1, S36.2, S37.3

**Traces:** FR-91, FR-81

### S19.11 website publish quality target

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 2 days · **Human-only:** no

As a frontend developer, I want unit, mutation and lint checks as the website quality target, so that publish runs them on the exact commit.

**Acceptance criteria:**

- **Given** a failing unit test on a merged commit, **When** publish runs, **Then** no image is released
- **Given** the declaration, **When** read, **Then** the checks are listed

**Tasks:**

- **T19.11.1** Add the make target
- **T19.11.2** Declare it
- **T19.11.3** Test the failure

**Verification:** Workflow run

**Depends on:** S19.1, S36.1

**Traces:** FR-91, FR-81

### S19.12 website live header snapshot and baseline

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 2 days · **Human-only:** no

As a security engineer, I want a snapshot of the headers the live site sends today, compared with the baseline (CSP, COOP, COEP, CORP, referrer policy), so that no header is dropped and the sign-up call to the api host still works.

**Acceptance criteria:**

- **Given** the live snapshot, **When** compared with the served headers, **Then** every difference is listed and decided
- **Given** a CSP that blocks the call to the api host, **When** the Playwright sign-up test runs, **Then** it fails

**Tasks:**

- **T19.12.1** Take the snapshot
- **T19.12.2** Compare
- **T19.12.3** Record the decisions

**Verification:** Snapshot diff; Playwright run

**Depends on:** S19.1

**Traces:** FR-91

### S19.13 website runbooks and availability objective

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 1 day · **Human-only:** no

As an SRE, I want release and rollback runbooks and a stated availability target for the site, so that the new path is documented and measured.

**Acceptance criteria:**

- **Given** the target, **When** the probes run, **Then** the monthly figure is reported against it
- **Given** the runbook, **When** a drill follows it, **Then** it ends without an undocumented step

**Tasks:**

- **T19.13.1** Write the runbooks
- **T19.13.2** State the target

**Verification:** Drill record

**Depends on:** S19.1, S36.34, S36.44

**Traces:** FR-91, FR-90

## Epic E20: Sign ui-toolkit releases and automate consumer bumps

**Goal:** Publish cosign-signed release tarballs with provenance and bump pull requests for website and crm, without making ui-toolkit deployable.

- **Owning repository:** `ui-toolkit`
- **Contributing repositories:** `crm`, `website`
- **Phase:** P4
- **Depends on:** E6, E8
- **GitHub issue:** `VilnaCRM-Org/ui-toolkit#211`
- **FR and NFR coverage:** FR-62
- **Stories:** 4 active (8 planned engineer-days)
- **Repo bundle:** `specs/211-signed-releases/` in VilnaCRM-Org/ui-toolkit (PR VilnaCRM-Org/ui-toolkit#212)
- **Repo bundle slices:** crm `specs/417-k8s-static-web-server/planning-artifacts/` and website `specs/546-k8s-static-web-server/planning-artifacts/` (S20.2, S20.3 consumer parts)
- **Repo bundle finding:** crm is already on React 19 and MUI 9, so the ui-toolkit release has no consumer blocker; the CONSUMING.md of ui-toolkit is stale and is corrected by the repository bundle (maintainer-reviewed document). Effort equals the org plan (8 engineer-days).

### S20.1 Signed release tarball with provenance

**Repository:** `ui-toolkit` · **Phase:** P4 · **Size:** 3 days · **Human-only:** yes (the cosign key custody of S6.2 is a human step that gates the merge of the `autorelease.yml` change)

As a release manager, I want ui-toolkit releases that publish a cosign-signed tarball with provenance, with signing and attestation moved into `autorelease.yml` so that the immutable release is created once with every asset, so that consumers can verify what they install.

**Acceptance criteria:**

- **Given** a release, **When** published, **Then** the tarball verifies
- **Given** an unsigned tarball, **When** the consumer check runs, **Then** it fails
- **Given** the cosign key secrets not yet installed (S6.2), **When** the `autorelease.yml` change is ready to merge, **Then** it is not merged, because every release would fail closed

**Verification:** cosign verify in CI

**Depends on:** S6.2

**Traces:** FR-62

### S20.2 Consumer verification step

**Repository:** `website` · **Phase:** P4 · **Milestone:** after the website first serve · **Size:** 2 days · **Human-only:** no

As a service developer, I want website and crm verifying the signature before use, so that the chain is checked end to end.

**Acceptance criteria:**

- **Given** a signed release, **When** consumers install, **Then** verification passes
- **Given** a tampered tarball, **When** consumers install, **Then** it fails

**Verification:** CI in website and crm

**Depends on:** S20.1

**Traces:** FR-62

### S20.3 Automated bump rule

**Repository:** `ui-toolkit` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As a release manager, I want bump pull requests for website and crm through a Renovate preset, so that consumers stay current.

**Acceptance criteria:**

- **Given** a new release, **When** the rule runs, **Then** both consumers get a PR
- **Given** a failing consumer build, **When** a bump PR opens, **Then** it is not merged

**Verification:** Renovate dry run (Dependabot cannot bump pins that are release URLs)

**Depends on:** S20.1

**Traces:** FR-62

### S20.4 Not deployable, not discovered

**Repository:** `ui-toolkit` · **Phase:** P4 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want a check that ui-toolkit has no chart or discovery topic and that Storybook stays on GitHub Pages, so that it is never deployed by the platform.

**Acceptance criteria:**

- **Given** the ApplicationSet, **When** it scans, **Then** ui-toolkit is not discovered
- **Given** a chart path added, **When** CI runs, **Then** it fails

**Verification:** Fixture test

**Depends on:** S8.1

**Traces:** FR-62

## Epic E21: P0 spike: Doctrine ORM on PostgreSQL

**Goal:** Prove the ORM cases of strategy section 3.2 on a slice of each PHP service and confirm or correct the E32 and E33 estimates.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `user-service`, `core-service`
- **Phase:** P0
- **Depends on:** E0, E25
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#324`
- **FR and NFR coverage:** FR-14, FR-65, FR-80
- **Stories:** 6 active (15 planned engineer-days)
- **Repo bundle slices:** user-service `specs/573-k8s-migration-e14-e33/` (S21.1, S21.2, S21.3, S21.5) and core-service `specs/issue-401-k8s-migration/` (S21.4, S21.5)
- **Decision:** C4 (decided 2026-12-06): PreSync migration Jobs connect directly to the CloudNativePG `-rw` service, not the PgBouncer Pooler, because session-level locks and DDL break under transaction pooling.
- **Decision:** OQ-3 (decided 2026-12-06, option A): a malformed ULID cursor returns 400 with a clear error. The product owner confirmed the contract change; S21.4 updates the contract snapshots and the changelog.

### S21.1 PostgreSQL 19 compose and CI slices for both PHP services

**Repository:** `user-service` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a service developer, I want compose and CI of user-service and core-service on PostgreSQL 19, so that the ORM cases run on the target database.

**Acceptance criteria:**

- **Given** a slice branch of each service, **When** `make` starts the compose stack, **Then** PostgreSQL 19 is the database and the slice tests run against it
- **Given** a MongoDB container still referenced by the slice, **When** CI runs, **Then** the job fails so that the slice cannot silently use the old store

**Verification:** Compose smoke in CI of each service

**Depends on:** none

**Traces:** FR-65

### S21.2 Partial unique index and TTL replacement

**Repository:** `user-service` · **Phase:** P0 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the partial unique index on `normalizedEmail` and a replacement for the `PendingTwoFactor` TTL proven, so that the two MongoDB-only features have an ORM answer.

**Acceptance criteria:**

- **Given** two users with the same non-empty normalized email, **When** the second insert runs, **Then** the partial unique index rejects it, and rows with an empty value are excluded from the index
- **Given** a `PendingTwoFactor` row older than its lifetime, **When** the cleanup CronJob or the Valkey TTL path runs, **Then** the row is gone and a live row is untouched

**Verification:** PHPUnit integration on PostgreSQL 19

**Depends on:** S21.1

**Traces:** FR-65

### S21.3 Guarded conditional update, OAuth adapters and custom types

**Repository:** `user-service` · **Phase:** P0 · **Size:** 3 days · **Human-only:** no

As a service developer, I want `UPDATE ... WHERE <guard>` conflict detection, two League OAuth adapters and the custom types on the ORM, so that R4 (behaviour change) is checked early.

**Acceptance criteria:**

- **Given** two writers on one row with the same guard, **When** both update, **Then** exactly one affected row succeeds and zero affected rows is raised as the conflict
- **Given** the UUID type and the list type (user-service has no ULID type), **When** values round-trip through the ORM, **Then** they compare equal and a malformed value is rejected

**Verification:** PHPUnit integration on PostgreSQL 19; Behat slice

**Depends on:** S21.1

**Traces:** FR-65

### S21.4 UlidRangeFilter and cursor pagination

**Repository:** `core-service` · **Phase:** P0 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the custom range filter and cursor pagination on `ulid` rewritten for the ORM on a core-service slice, so that the core-service estimate is confirmed.

**Acceptance criteria:**

- **Given** 1000 Customer rows, **When** a range filter with a cursor is requested, **Then** pages are stable and ordered by `ulid`
- **Given** a malformed cursor, **When** the endpoint is called, **Then** it returns 400 with a clear error and never a 500 (today the cursor is silently ignored, so this is a contract change confirmed by the product owner, decision OQ-3)
- **Given** the 400 response for a malformed cursor, **When** the contract snapshots and the changelog are checked, **Then** both are updated in this story and a stale snapshot fails the contract gate (decision OQ-3)

**Verification:** PHPUnit and Behat on PostgreSQL 19

**Depends on:** S21.1

**Traces:** FR-65

### S21.5 Prepared statements and the ORM paginator behind PgBouncer

**Repository:** `user-service` · **Phase:** P0 · **Size:** 3 days · **Human-only:** no

As a service developer, I want prepared statements through the Pooler in transaction mode for both PHP services, the API Platform ORM paginator on core-service (not applicable to user-service, which sets `doctrine: false` and uses `ArrayPaginator`), and one login blocked from another database, so that the Pooler choice (ADR-4) is proven with both PHP services.

**Acceptance criteria:**

- **Given** the Pooler in transaction mode on PgBouncer 1.21 or later with `max_prepared_statements` above 0, **When** both slices run their suites, **Then** native prepared statements pass with no session state, the core-service pagination passes and the ORM paginator is recorded not applicable for user-service
- **Given** the user-service login, **When** it connects to the `core` database, **Then** the connection is refused
- **Given** a PreSync migration Job, **When** the slice runs it, **Then** it connects directly to the CloudNativePG `-rw` service and never through the PgBouncer Pooler, because session-level locks and DDL break under transaction pooling (decision C4)

**Verification:** Slice suites through the Pooler of S25.3

**Depends on:** S21.2, S21.3, S21.4, S25.3

**Traces:** FR-65, FR-14

### S21.6 E21 spike report and estimates

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 1 day · **Human-only:** yes (acceptance of the spike result and revised estimates)

As a product owner, I want a spike report that lists every case as pass or fail and confirms or corrects the E33 (3 to 4 weeks) and E32 (2 to 3 weeks) estimates, so that the schedule risk R39 is known before P3 starts.

**Acceptance criteria:**

- **Given** the stories S21.2 to S21.5, **When** the report is written, **Then** each case has a result and the revised estimates are stated
- **Given** an estimate that grows beyond the plan of about 20 to 22 weeks to the end of P5 (the real sites serve by about week 17 to 20), **When** the report is reviewed, **Then** the product owner is asked to decide scope or schedule
- **Given** the measured effort of T34.2.0 for E32, **When** it exceeds 3 weeks, **Then** S32.5 is shortened to seed-data tooling only (decision C3; no live store exists)
- **Given** the repository bundle sizes (E33 43 days against 3 to 4 weeks, E32 16 days plus the unsized T34.2.0 against 2 to 3 weeks), **When** the report is written, **Then** it reconciles them with the strategy and shows the gap to the product owner (IR-17, auto-answered, overridable)

**Verification:** Review by maintainers and the product owner

**Depends on:** S21.5

**Traces:** FR-65, FR-80

## Epic E22: Database operations: restore drills and runbooks

**Goal:** Run the manual restore drills in P1, automate the weekly restore drill on the rehearsal node from P3, and keep the PostgreSQL runbooks exercised.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1 (stories in P1, P2, P3)
- **Depends on:** E2, E9
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#325`
- **FR and NFR coverage:** FR-16, NFR-7, NFR-30, FR-105, FR-110, FR-112, NFR-40
- **Stories:** 4 active (10 planned engineer-days)

### S22.1 Manual PostgreSQL restore drill and measured RTO

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** yes (manual drill in P1)

As an SRE, I want a runbook and a manual P1 drill that restores the latest backup into a scratch cluster and runs checks, so that the lost-volume RTO is measured, not assumed.

**Acceptance criteria:**

- **Given** the latest backup, **When** restored to a scratch cluster, **Then** row counts, checksums and a smoke query per service database pass and the RTO is recorded
- **Given** checksums that differ, **When** the drill runs, **Then** it fails and the issue lists the diff
- **Given** the rehearsal node, **When** the latest R2 backup is restored onto it as part of the acceptance tests (S38.10), **Then** the elapsed time is recorded as the site-loss RTO and the recovery point as the RPO

**Verification:** Manual drill record

**Depends on:** S2.5

**Traces:** FR-16, NFR-7, NFR-30, FR-110, NFR-40

### S22.2 Drill check script

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want a script that counts rows, compares checksums and runs a smoke query for each database, so that drills are comparable.

**Acceptance criteria:**

- **Given** two clusters, **When** the script runs, **Then** it prints per-database results
- **Given** an unreachable database, **When** it runs, **Then** it exits non-zero

**Verification:** Python helper tests (100 percent branch coverage)

**Depends on:** S2.3

**Traces:** FR-16

### S22.3 Weekly `databases/restore-drill` CronJob

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a weekly CronJob definition (`databases/restore-drill`) that restores the latest backup from R2 into a scratch cluster, runs the checks of S22.2 and reports to alert-bridge (it is scheduled on the rehearsal cluster by S38.8), so that restores are proven every week.

**Acceptance criteria:**

- **Given** the schedule, **When** it fires, **Then** a scratch cluster restores, the checks pass and the cluster is deleted
- **Given** prod holds at least 15 days of backups, **When** the drill runs, **Then** it also restores a prod target 13 days 23 hours old from the base backup that precedes the window
- **Given** a failed drill, **When** reported, **Then** an issue opens and agents are paged

**Verification:** kind run; failed-drill alert test

**Depends on:** S22.2, S9.11, S22.1

**Traces:** FR-15, FR-16, FR-105

### S22.4 Runbook inventory

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As an SRE, I want runbooks for node loss, etcd restore, sealing key custody and rotation, client install, PostgreSQL restore, site-loss restore onto the rehearsal node, Kafka restore, first-serve rollback, the close-out and break-glass access, so that runbooks exist and were exercised before they are needed.

**Acceptance criteria:**

- **Given** `docs/runbooks`, **When** the index check runs, **Then** every runbook of the list exists with a drill date
- **Given** a runbook never exercised, **When** the check runs, **Then** it is reported
- **Given** the runbook list, **When** the index check runs, **Then** the site-loss restore runbook of S38.9 is on the list with its rehearsal date

**Verification:** Link and date check (Python helper)

**Depends on:** S22.1

**Traces:** NFR-30, FR-112

## Epic E23: Portability and client distribution

**Goal:** Prove the umbrella chart installs on kind and k3d in every platform PR, publish the licence table and the client values guide, and ship the etcd and sealing-key runbooks.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1 (stories in P1, P2)
- **Depends on:** E6, E7, E29
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#326`
- **FR and NFR coverage:** FR-42, FR-78, NFR-24, NFR-30, NFR-31
- **Stories:** 6 active (13 planned engineer-days)

### S23.1 `platform-ci.yml` installs on kind and k3d

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want a CI workflow that installs the umbrella chart on kind with an enforcing CNI and an enforcing CNPG and on k3d, so that portability is proven on every platform PR.

**Acceptance criteria:**

- **Given** a platform PR, **When** the workflow runs, **Then** the umbrella chart installs on both clusters
- **Given** a CNI that does not enforce NetworkPolicy, **When** the workflow runs, **Then** the denial test fails and tells clients to use Calico or Cilium
- Amended (#606), 2026-12-23: `platform-ci.yml` installs ten components on kind and k3d. CloudNativePG is not in the bundle yet; its story adds it here

**Verification:** CI

**Depends on:** S7.9, S7.10

**Traces:** FR-78, NFR-24

### S23.2 Denial, provision and flag evaluation tests

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want tests in the same workflow that a denied connection fails, `kafka-provision` runs twice with no change and a flag evaluates through the relay, so that client installs behave like ours.

**Acceptance criteria:**

- **Given** the installed chart, **When** the tests run, **Then** all three pass
- **Given** the provision Job changing state on the second run, **When** the test runs, **Then** it fails
- Amended (#607), 2026-12-23: only the denial test is there. `kafka-provision` and the flag relay wait for S27.4 and S9.6, so this story stays open
- Amended (#607), 2026-12-25: the flag relay came with S9.6, and `platform-ci.yml` now asks it for a flag. Only `kafka-provision` is open
- Amended (#607), 2026-12-27: `platform-ci.yml` installs Kafka with the example values, runs `kafka-provision` twice and fails when the second run changes something. All three tests are there

**Verification:** CI

**Depends on:** S23.1, S27.4, S9.6

**Traces:** FR-78

### S23.3 Licence table and SBOM per release

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** yes (licence review approval)

As a security reviewer, I want a licence table generated with each release together with the SBOM and a block on non-OSI or AGPL items in the default bundle, so that clients see what they receive.

**Acceptance criteria:**

- **Given** a release, **When** it is cut, **Then** the licence table and SBOM are attached
- **Given** an AGPL component in the default bundle, **When** CI runs, **Then** it fails
- Amended (#608), 2026-12-23: `autorelease.yml` attaches the bundle, `licences.md`, `sbom.spdx.json` and `SHA256SUMS` to each release. The bundle has no signature of its own yet. The SBOM lists the images; the packages inside each image are not listed. The approval of the licence table by a person is open

**Verification:** Generator tests

**Depends on:** S4.7, S6.2

**Traces:** NFR-31, FR-78

### S23.4 Client values guide and on-prem checklist

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a tech writer, I want a values guide with the on-prem checklist, SeaweedFS as the default client backup store and the switches documented, so that a client can install without us.

**Acceptance criteria:**

- **Given** a clean cluster, **When** the guide is followed, **Then** the platform installs
- **Given** a switch missing from the guide, **When** the doc check runs, **Then** it fails
- Amended (#609), 2026-12-23: `docs/client-install.md`. CI installs with the example values of the guide. SeaweedFS is named as the default backup store; its values come with S2.5
- Amended (#609), 2026-12-27: the guide covers Kafka. Values for a backup store are still open, because the bundle has no databases

**Verification:** Doc lint; guided install on k3d

**Depends on:** S7.10, S23.1

**Traces:** FR-78, FR-42

### S23.5 Client bundle runbooks and no AWS SDK

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want the client bundle with the etcd restore and sealing key runbooks, no Pulumi, and a grep gate for the AWS SDK in services, so that the bundle is self-contained.

**Acceptance criteria:**

- **Given** the bundle, **When** listed, **Then** both runbooks are present and no Pulumi file is
- **Given** an AWS SDK in a service dependency list, **When** the gate runs, **Then** it fails
- Amended (#610), 2026-12-23: both runbooks are in the bundle. The etcd restore has not been exercised; that is S29.2

**Verification:** Bundle listing test; grep gate

**Depends on:** S23.4, S29.2

**Traces:** NFR-24, NFR-30, FR-78

### S23.6 Offline signature verification guide

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a security reviewer, I want a guide and a test for offline verification with the key authority, so that air-gapped clients can verify.

**Acceptance criteria:**

- **Given** a mirror registry, **When** verification runs offline, **Then** it passes
- **Given** a tampered image, **When** verified, **Then** it fails
- Amended (#611), 2026-12-23: done together with S6.8

**Verification:** Offline test

**Depends on:** S6.8

**Traces:** FR-78

## Epic E24: arm64: multi-arch images and base-image verification

**Goal:** Verify every base image on arm64 in P0 and keep the multi-arch build and smoke matrix green in the publish workflow and both templates.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `rust-service-template`, `php-service-template`
- **Phase:** P0 (stories in P0, P1, P2, P3)
- **Depends on:** E0, E10, E13
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#327`
- **FR and NFR coverage:** FR-39, FR-63, FR-64, NFR-25
- **Stories:** 5 active (8 planned engineer-days)
- **Repo bundle slices:** rust-service-template `specs/13-k8s-deploy-contract/` (S24.3) and php-service-template `specs/205-k8s-deploy-contract/` (S24.4)

### S24.1 arm64 verification of every base image (portability check, not a cluster gate)

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want FrankenPHP with `ext-rdkafka`, the Rust images, the Node images and static-web-server verified on arm64, so that multi-arch publishing is known to work before P1.

**Acceptance criteria:**

- **Given** each base image, **When** it is built and smoke-tested on an arm64 runner, **Then** it starts, passes its health check and loads its native extension
- **Given** an image without an arm64 manifest, **When** the check runs, **Then** it fails and names the image

**Verification:** arm64 CI matrix or an arm64 developer machine

**Depends on:** none

**Traces:** FR-39, NFR-25

### S24.2 Multi-arch matrix and smoke test in the publish workflow

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** after M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the publish workflow's amd64 and arm64 build matrix with a smoke test per architecture, so that every published image is multi-arch.

**Acceptance criteria:**

- **Given** a service build, **When** `service-publish.yml` runs, **Then** both manifests exist under one digest and both smoke tests pass
- **Given** an arm64 smoke failure, **When** the workflow finishes, **Then** nothing is pushed or signed

**Verification:** Workflow test repository run

**Depends on:** S6.1

**Traces:** FR-39, NFR-25

### S24.3 Rust template multi-arch

**Repository:** `rust-service-template` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a service developer, I want rust-service-template building and smoke-testing multi-arch images, with `smoke-image` a required CI delivery gate, so that generated Rust services are multi-arch by default.

**Acceptance criteria:**

- **Given** the template, **When** its publish workflow runs, **Then** amd64 and arm64 images are produced
- **Given** a dependency that needs a C library missing on arm64, **When** the build runs, **Then** it fails in CI before any push
- **Given** the template CI, **When** it runs on a pull request, **Then** `smoke-image` runs on both architectures as a delivery gate before any push

**Verification:** Template CI run

**Depends on:** S24.2, S12.5

**Traces:** FR-63

### S24.4 PHP template multi-arch

**Repository:** `php-service-template` · **Phase:** P3 · **Size:** 1 day · **Human-only:** no

As a service developer, I want php-service-template building multi-arch FrankenPHP images with `ext-rdkafka`, so that generated PHP services are multi-arch by default.

**Acceptance criteria:**

- **Given** the template, **When** its publish workflow runs, **Then** amd64 and arm64 images are produced with `ext-rdkafka` loaded
- **Given** `ext-rdkafka` failing to build on arm64, **When** CI runs, **Then** the build fails and blocks the release

**Verification:** Template CI run

**Depends on:** S24.2, S13.4

**Traces:** FR-64

### S24.5 Local k3d on amd64 and arm64 hosts

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a service developer, I want the local environment to run on both host architectures, so that developers on either architecture reach `crm.localhost`.

**Acceptance criteria:**

- **Given** an arm64 and an amd64 host, **When** the local start command runs, **Then** all images start natively
- **Given** an image without the host architecture, **When** Tilt builds, **Then** Tilt reports the image and does not fall back silently to emulation

**Verification:** Two-architecture CI job for local start

**Depends on:** S10.1, S24.2

**Traces:** NFR-25

## Epic E25: P0 spike: CloudNativePG cluster `pg` on PostgreSQL 19

**Goal:** Prove the cluster settings, login isolation, the Pooler in transaction mode, the gateway's direct session-mode connection and the PostgreSQL 19 gate, and record the connection sizing.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P0
- **Depends on:** E0
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#328`
- **FR and NFR coverage:** FR-12 to FR-14, FR-17, FR-80, NFR-15
- **Stories:** 6 active (11 planned engineer-days)
- **Repo bundle slices:** api-gateway-service `specs/29-k8s-migration/` (S25.3 gateway part)

### S25.1 CloudNativePG cluster `pg` on PostgreSQL 19

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want a scratch cluster `pg` on PostgreSQL 19 with `io_method = worker`, data checksums and `shared_buffers` at 25 percent of the limit, so that the cluster settings of the plan are proven before they reach the add-on.

**Acceptance criteria:**

- **Given** CloudNativePG 1.31 on a k3d or scratch k3s node, **When** the cluster is applied, **Then** `SHOW data_checksums` returns `on` and `io_method` is `worker`
- **Given** a PostgreSQL image pinned by a floating tag, **When** the spike validation runs, **Then** it fails and requires the full tag

**Verification:** kind or k3d run; SQL checks scripted in a Python helper

**Depends on:** S0.1

**Traces:** FR-12

### S25.2 Login isolation per database

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want one login per database with `CONNECT` revoked from `PUBLIC`, so that no service can read another service's data.

**Acceptance criteria:**

- **Given** databases `core`, `users` and `gateway` with one login each, **When** each login connects to the other two, **Then** every connection is refused
- **Given** a request to hand a superuser password to a service, **When** the Secret templates are rendered, **Then** no superuser Secret is copied to any service namespace

**Verification:** Isolation test script run in the spike cluster

**Depends on:** S25.1

**Traces:** FR-13, NFR-15

### S25.3 Pooler in transaction mode and the gateway's direct session

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want a Pooler in transaction mode for the PHP services and a direct session-mode connection for the gateway, proven by a gateway-side test that runs in P0 independent of S16.8, so that advisory locks and `LISTEN`/`NOTIFY` keep working for the gateway while PHP services pool.

**Acceptance criteria:**

- **Given** the gateway on a direct connection, **When** it takes an advisory lock and receives a `NOTIFY`, **Then** both work
- **Given** the gateway pointed at the Pooler, **When** the same test runs, **Then** it fails, which proves the direct-connection requirement
- **Given** the Pooler, **When** its version and settings are checked, **Then** PgBouncer is 1.21 or later with `max_prepared_statements` above 0, so native prepared statements work in transaction mode

**Verification:** psql scripted tests; Pooler config diff

**Depends on:** S25.1

**Traces:** FR-14

### S25.4 Connection sizing

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want `max_connections` and pool sizes derived for the HA cluster (three instances behind the Pooler), so that open question OQ-CONN is answered with measurement.

**Acceptance criteria:**

- **Given** the three services and their expected replicas, **When** the sizing worksheet runs, **Then** it outputs `max_connections`, pool sizes per service and the memory they cost
- **Given** a worksheet total above the instance limit, **When** the check runs, **Then** it fails and names the service to shrink

**Verification:** Worksheet script tests; load with pgbench

**Depends on:** S25.3

**Traces:** FR-12

### S25.5 PostgreSQL 19 gate and the 18 fallback

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want PostgreSQL 19 in local, CI and test, with the prod gate (19.1 and CNPG 1.31 stable) and the PostgreSQL 18 plus `pg_upgrade` fallback written down, so that risk R40 has a decision rule before prod data moves.

**Acceptance criteria:**

- **Given** compose and CI files of the services, **When** the spike is accepted, **Then** they reference PostgreSQL 19 and CloudNativePG 1.31
- **Given** the gate not met at the start of P3, **When** the decision is recorded, **Then** prod starts on PostgreSQL 18 and the in-place `pg_upgrade` step is the story S2.11

**Verification:** File grep gate in CI; decision record

**Depends on:** S25.1

**Traces:** FR-17

### S25.6 E25 spike record

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 1 day · **Human-only:** yes (maintainers accept the spike result)

As a maintainer, I want the E25 results and chosen settings recorded, so that P0 exit can cite them.

**Acceptance criteria:**

- **Given** stories S25.1 to S25.5, **When** the record is written, **Then** it lists each case as pass or fail with the chosen Pooler settings and connection sizes
- **Given** a failed case, **When** the record is reviewed, **Then** a fallback is named, or the product owner is asked

**Verification:** Review by maintainers

**Depends on:** S25.2, S25.3, S25.4, S25.5

**Traces:** FR-80

## Epic E26: P0 spike: edge gateway

**Goal:** Evaluate agentgateway, then Traefik, then Envoy Gateway against the edge criteria and record the choice as an ADR.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `api-gateway-service`
- **Phase:** P0
- **Depends on:** E0
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#329`
- **FR and NFR coverage:** FR-19, FR-21, FR-25, FR-80
- **Stories:** 5 active (11 planned engineer-days)
- **Repo bundle slices:** api-gateway-service `specs/29-k8s-migration/` (S26.1, S26.2, S26.5 gateway parts)

### S26.1 agentgateway matrix: weights, trusted client address, tunnel origin

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want agentgateway tested for HTTPRoute weights drivable by the Argo Rollouts Gateway API plugin, `CF-Connecting-IP` accepted only from cloudflared and overwritten otherwise (TLSRoute passthrough and PROXY protocol v2 upstream only as client switches), so that the first-choice edge is judged on the blocking criteria.

**Acceptance criteria:**

- **Given** a k3d cluster with agentgateway, **When** a Rollout shifts weights 25, 50, 100, **Then** traffic splits accordingly
- **Given** a request through cloudflared with `CF-Connecting-IP`, **When** it reaches the backend, **Then** the backend sees the real client address and a header from another source is not trusted (the PROXY v2 passthrough case is a client-switch check)

**Verification:** k3d conformance harness (Python helper)

**Depends on:** none

**Traces:** FR-19, FR-21

### S26.2 agentgateway matrix: SSE, rate limit, arm64, conformance

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want agentgateway tested for SSE idle timeouts, a local rate limit, arm64 images and Gateway API conformance level, so that the remaining criteria are recorded.

**Acceptance criteria:**

- **Given** an SSE stream with a 15 second heartbeat, **When** it runs across two heartbeats through the edge, **Then** it stays connected
- **Given** an idle timeout below the heartbeat, **When** the stream runs, **Then** it drops, which proves the timeout is configurable

**Verification:** k3d harness; arm64 image pull on an arm64 runner

**Depends on:** S26.1

**Traces:** FR-19, FR-25

### S26.3 Traefik matrix

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the same matrix run for Traefik if agentgateway fails any blocking criterion, so that the ordered fallback is evaluated.

**Acceptance criteria:**

- **Given** a failed criterion in S26.1 or S26.2, **When** Traefik is tested, **Then** each criterion has a result
- **Given** agentgateway passing everything, **When** the story is reached, **Then** it is closed as not needed with the reason recorded

**Verification:** Same harness

**Depends on:** S26.2

**Traces:** FR-19

### S26.4 Envoy Gateway matrix

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the matrix run for Envoy Gateway only if both other candidates fail, so that the last fallback is evaluated.

**Acceptance criteria:**

- **Given** both earlier candidates failing a blocking criterion, **When** Envoy Gateway is tested, **Then** each criterion has a result
- **Given** an earlier candidate passing, **When** the story is reached, **Then** it is closed as not needed

**Verification:** Same harness

**Depends on:** S26.3

**Traces:** FR-19

### S26.5 Edge ADR and gateway feature list

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** yes (the edge ADR decision)

As a maintainer, I want an ADR with one result per criterion and the chosen edge, and the gateway features that E16 verifies (the trusted client address; PROXY v2 and certificate reload exist already for clients), so that edge fallback R25 is decided before P1.

**Acceptance criteria:**

- **Given** the S26.1 matrix result (the comparison spikes S26.2 to S26.4
  follow after M-WEB and confirm or replace the fallback order of ADR-5),
  **When** the ADR is written, **Then** it names the edge, the per-criterion
  result for the candidates tested and the gateway features that S16.5 and
  S16.6 verify (trusted client address, PROXY v2 switch, certificate reload)
- **Given** a blocking criterion failing for all candidates, **When** the ADR is drafted, **Then** the product owner is asked and the plan marks the affected phase blocked
- **Given** S26.1 inconclusive for the website path, **When** the ADR is
  drafted, **Then** the product owner decides the edge directly, and the ADR
  records that S26.2 to S26.4 are still pending and must report before S0.9

**Verification:** ADR review

**Depends on:** S26.1

**Traces:** FR-19, FR-21, FR-80

## Epic E27: Kafka chart (plain StatefulSet) and `kafka-provision` Job

**Goal:** Deliver the single-broker KRaft chart with SCRAM over TLS and deny-by-default ACLs, and the idempotent provision Job with its tests.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1
- **Depends on:** E4, E7
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#330`
- **FR and NFR coverage:** FR-30, FR-31, FR-33, NFR-8, NFR-15
- **Stories:** 5 active (13 planned engineer-days)

### S27.1 Kafka chart: KRaft combined broker

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want a StatefulSet chart with one KRaft combined broker on the official `apache/kafka` image pinned by digest, heap 512 MB, read-only root, 20 GB data volume per broker, three brokers in prod (one per node, RF 3, min ISR 2) and one in test, internal listeners only, so that the event bus runs without an operator.

**Acceptance criteria:**

- **Given** the chart, **When** rendered, **Then** the pod spec shows the settings and no external listener or Strimzi CRD exists
- **Given** an `apache/kafka-native` image in a prod values file, **When** CI renders, **Then** it fails (local only)

**Verification:** helm-unittest; kind install

**Depends on:** S7.1

**Traces:** FR-30

### S27.2 SCRAM over TLS and deny-by-default ACLs

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a security reviewer, I want TLS listeners with certificates from the cert-manager CA `kafka-ca`, SASL SCRAM-SHA-512 and `StandardAuthorizer` denying by default with a sealed admin bootstrap, so that only declared users can use declared topics.

**Acceptance criteria:**

- **Given** an unauthenticated client, **When** it connects, **Then** it is refused
- **Given** a user without an ACL, **When** it produces, **Then** it is denied

**Verification:** kind test with a client pod

**Depends on:** S27.1, S4.3

**Traces:** FR-31, NFR-15

### S27.3 Provision script and idempotent apply

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the provision logic (tool in Rust or Go) that creates topics and alters configs, creates SCRAM users and adds ACLs, never deletes and never reduces partitions, so that provisioning is repeatable.

**Acceptance criteria:**

- **Given** a declaration, **When** the Job runs twice, **Then** the second run changes nothing
- **Given** a declaration that reduces partitions or deletes a topic, **When** the Job runs, **Then** it refuses

**Verification:** cargo test or go test with a Kafka container; kind run

**Depends on:** S27.2, S7.6

**Traces:** FR-31, NFR-32

### S27.4 ACL and prefix tests

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a security reviewer, I want tests proving a SCRAM login works and a write outside the service prefix is denied, so that the P1 exit test exists.

**Acceptance criteria:**

- **Given** a provisioned service user, **When** it writes to its own prefix, **Then** it succeeds
- **Given** the same user writing to another prefix, **When** it writes, **Then** it is denied

**Verification:** kind CI test

**Depends on:** S27.3

**Traces:** FR-31, NFR-15

### S27.5 Kafka replication drill and the S3 sink toggle

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want a Kafka failure drill (stop one broker with producers on `acks=all`, then rejoin) and the Kafka Connect S3 sink as an off-by-default values toggle, so that recovery uses RF 3 plus outbox replay (the DLM snapshots of the earlier design are removed).

**Acceptance criteria:**

- **Given** one broker stopped, **When** producers keep writing with min ISR 2, **Then** no acknowledged write is lost and the broker re-replicates on return
- **Given** two brokers stopped, **When** a producer writes with `acks=all`, **Then** the write fails (min ISR 2) and an alert fires

**Verification:** Snapshot listing; values test

**Depends on:** S27.1, S1.5

**Traces:** FR-33, NFR-8

## Epic E28: P0 spike: GO Feature Flag and flags in the services

**Goal:** Prove the OpenFeature providers for PHP, Rust and the web, the relay proxy with the `github` retriever, scheduled and progressive rollout, and the data exporter.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** `user-service`, `core-service`, `crm`, `website`
- **Phase:** P0
- **Depends on:** E0
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#331`
- **FR and NFR coverage:** FR-52, FR-53, FR-80
- **Stories:** 5 active (10 planned engineer-days)
- **Repo bundle slices:** user-service (S28.2), crm and website (S28.3 web slice) and core-service (consumer): see their bundles
- **Decision:** C-1 (decided 2026-12-06): the Rust provider slice of S28.3 is owned by rust-service-template through the S12.9 seam (recorded by S0.1).

### S28.1 Relay proxy with the `github` retriever

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the GO Feature Flag relay proxy running in k3d with the `github` retriever and two flag files, so that flag definitions are proven to live in git.

**Acceptance criteria:**

- **Given** `test.yaml` and `prod.yaml` in a scratch repository, **When** the relay polls, **Then** an evaluation reflects a merged change within about 60 seconds
- **Given** the relay unable to reach GitHub, **When** a flag is evaluated, **Then** the code default (off) is returned

**Verification:** k3d harness with a scratch repository

**Depends on:** none

**Traces:** FR-52

### S28.2 PHP OpenFeature provider

**Repository:** `user-service` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the PHP OpenFeature provider (native or OFREP) evaluated on a user-service slice, so that the PHP provider choice is recorded.

**Acceptance criteria:**

- **Given** the relay and a PHP slice, **When** a boolean flag is evaluated, **Then** the slice returns the flag value in under 50 ms from a warm worker
- **Given** the relay down, **When** the slice evaluates, **Then** the default off value is returned and no exception escapes

**Verification:** PHPUnit slice; latency sample

**Depends on:** S28.1

**Traces:** FR-52

### S28.3 Rust and web providers

**Repository:** `crm` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As a service developer, I want the Rust provider and the JS web provider evaluated, so that every language of the product has a recorded provider.

**Acceptance criteria:**

- **Given** a Rust slice and a web slice, **When** each evaluates a flag through OFREP, **Then** both return the flag value
- **Given** a browser origin not on the CORS list, **When** the web provider calls the relay route, **Then** the call is rejected

**Verification:** cargo test slice; Playwright slice

**Depends on:** S28.1

**Traces:** FR-52

### S28.4 Scheduled and progressive rollout, data exporter

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want scheduled rollout steps, a progressive ramp and the data exporter to Kafka topic `flags.evaluations.v1`, so that the exposure ladder and A/B data capture are proven.

**Acceptance criteria:**

- **Given** a flag with scheduled steps 1, 5, 25 percent, **When** the clock passes each step, **Then** the evaluated share moves accordingly
- **Given** the exporter target unavailable, **When** evaluations occur, **Then** evaluation still works and the exporter retries without blocking

**Verification:** k3d harness with a Kafka scratch pod

**Depends on:** S28.1

**Traces:** FR-53

### S28.5 E28 spike record

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 1 day · **Human-only:** yes (maintainers accept the spike result)

As a maintainer, I want a spike record that lists a provider per language and the retriever result, so that E9 and the services know which providers to adopt.

**Acceptance criteria:**

- **Given** S28.2 to S28.4, **When** the record is written, **Then** it names the provider for PHP, Rust and JS
- **Given** a language without a working provider, **When** the record is reviewed, **Then** a fallback or product-owner question is recorded

**Verification:** Review by maintainers

**Depends on:** S28.2, S28.3, S28.4

**Traces:** FR-52, FR-80

## Epic E29: k3s operations

**Goal:** Prove etcd snapshots to R2 and restore, node-loss recovery and the out-of-service taint, k3s upgrades with the rehearsal cluster first, the grow-step runbook and the Kafka replication drill. Amended on 2026-12-12 (hosting round).

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1 (stories in P1, P2)
- **Depends on:** E1, E2, E4, E27
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#332`
- **FR and NFR coverage:** FR-2, FR-8 to FR-11, FR-33, NFR-2, NFR-3, NFR-9, NFR-30, FR-105, FR-112, NFR-39
- **Stories:** 8 active (15 planned engineer-days)

### S29.1 etcd snapshots to R2

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want `--etcd-s3` snapshots every 6 hours to Cloudflare R2, kept for 14 days in prod, with an alert on a missing snapshot, so that control-plane RPO is 6 hours.

**Acceptance criteria:**

- **Given** the main cluster, **When** 6 hours pass, **Then** a snapshot appears in the `backups-etcd` bucket
- **Given** the R2 token losing write access, **When** a snapshot is due, **Then** the alert fires

**Verification:** Listing check; alert test

**Depends on:** S1.8

**Traces:** FR-8, NFR-9

### S29.2 etcd restore runbook and P1 restore

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** yes (etcd restore is a human step)

As an SRE, I want a runbook for `--cluster-reset-restore-path` and a restore into a scratch server, so that the restore is tried before it is needed.

**Acceptance criteria:**

- **Given** a snapshot, **When** restored into a scratch server, **Then** the cluster state matches
- **Given** a corrupt snapshot, **When** restore is attempted, **Then** the runbook points to the previous snapshot

**Verification:** Manual drill record

**Depends on:** S29.1

**Traces:** FR-8, NFR-9, NFR-30

### S29.3 Node-loss runbook and data-pod spreading

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the node-loss runbook (failover, `tolerationSeconds` of 30 s, the out-of-service taint after a human confirms the server is stopped) and data pods spread one per node by anti-affinity, so that the loss of one node recovers within 5 minutes with no data loss.

**Acceptance criteria:**

- **Given** a stopped node confirmed by a human, **When** the taint is applied, **Then** stateless pods move at once
- **Given** a taint applied while the server still runs, **When** detected, **Then** the runbook says remove it
- **Given** the data pods, **When** their placement is read, **Then** no node holds two instances of the same data service

**Verification:** Runbook review; pod placement test

**Depends on:** S1.7, S2.2

**Traces:** FR-10, NFR-30, NFR-39

### S29.4 Node-loss drill on real prod

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** yes (a human stops the nodes and confirms)

As an SRE, I want each main node stopped in turn with the measured recovery recorded, so that NFR-2 and NFR-39 are measured.

**Acceptance criteria:**

- **Given** each main node in turn, **When** stopped, **Then** service recovers within 5 minutes and the PostgreSQL standby loses no write
- **Given** two main nodes stopped at once, **When** the API is unreachable, **Then** the runbook restores the etcd snapshot and does not taint

**Verification:** Drill record; client probe

**Depends on:** S29.3, S1.11

**Traces:** FR-10, FR-2, NFR-2, NFR-39

### S29.5 k3s upgrade rehearsal, rehearsal cluster first

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a Plan-driven upgrade of the rehearsal cluster followed two weeks later by the main cluster with a pre-upgrade snapshot, so that upgrades are routine and tried before they reach prod.

**Acceptance criteria:**

- **Given** a new minor, **When** the Plan runs on the rehearsal cluster, **Then** the server upgrades and the smoke tests pass before the main cluster is touched
- **Given** a failed upgrade, **When** detected, **Then** restore from the pre-upgrade snapshot is documented and tried on the rehearsal cluster

**Verification:** Rehearsal record

**Depends on:** S4.5, S29.2

**Traces:** FR-9, FR-105

### S29.6 Grow-rule runbook: Cloud VPS 12 or a fourth node

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As an SRE, I want a runbook and CI check for the grow step (Cloud VPS 12 or a fourth main node) with no autoscaler installed by default, so that growth is a documented stack change.

**Acceptance criteria:**

- **Given** the runbook, **When** followed on the rehearsal cluster, **Then** a node joins and leaves cleanly
- **Given** an autoscaler in default values, **When** CI renders, **Then** it fails

**Verification:** Dry run on the rehearsal cluster

**Depends on:** S1.12

**Traces:** FR-11, FR-2, NFR-41

### S29.7 Kafka replication failure drill verified

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As an SRE, I want verification that a Kafka broker loss keeps min ISR 2 and that the broker re-replicates on return, so that Kafka recovery is proven as designed (RF 3 plus outbox replay).

**Acceptance criteria:**

- **Given** three brokers, **When** one is stopped under load, **Then** producers with `acks=all` keep writing and nothing acknowledged is lost
- **Given** the broker returns, **When** replication catches up, **Then** the under-replicated alert clears

**Verification:** Failure drill record

**Depends on:** S27.5

**Traces:** FR-33, FR-109, NFR-9

### S29.8 Site-loss restore runbook

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As an SRE, I want a runbook for the restore of prod onto the rehearsal node from R2 with the timing of S1.13 (the timing of S38.9 is added by S38.9 itself after its rehearsal), so that the loss of the EU site has a documented path.

**Acceptance criteria:**

- **Given** the runbook, **When** S1.13 ran, **Then** the recorded rebuild time is included and the runbook is complete without the rehearsal of S38.9
- **Given** a missing runbook step found during a later rehearsal, **When** it is fixed, **Then** the runbook is updated and re-reviewed
- **Given** the rebuild timed in S1.13, **When** the runbook is reviewed, **Then** it names the records to switch (the prepared switch records) and the order of the steps, which S38.9 later rehearses

**Verification:** Runbook review

**Depends on:** S1.13

**Traces:** NFR-3, NFR-30, NFR-40, FR-112

## Epic E30: P0 no-data record and cost baseline

**Goal:** Record the no-data decision per service (owner decision of 2026-12-12; the inventory stories are superseded), build the cost ledger (Contabo prices and R2; no AWS line; $125 cap including VAT) and measure the platform memory.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P0
- **Depends on:** E0, E25
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#333`
- **FR and NFR coverage:** FR-6, FR-69, FR-79, FR-80, NFR-19, NFR-23, FR-111, NFR-41, NFR-42
- **Stories:** 4 active, 2 superseded (8 planned engineer-days)
- **Decision:** k6 harness (decided 2026-12-06): E30 owns the AWS k6 harness `tests/Load/aws-*` of php-service-template and decides keep or drop with S30.3.

### S30.1 Read-only inventory tooling and run (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no estate to inventory read-only.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-69 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S30.2 Legacy data-store and zone inventory (superseded (greenfield, ADR-47))

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no data store or zone to inventory.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-69 (kept for history; the active stories of the same requirement are in the coverage matrix)

### S30.3 No-data decision record per service

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 1 day · **Human-only:** yes (product owner decision, P0 exit item)

As a product owner, I want the owner decision of 2026-12-12 recorded for user-service and api-gateway-service (no production data exists, every service starts empty, the A1 branches are void), so that no clean-up or story assumes a store to restore.

**Acceptance criteria:**

- **Given** the owner decision, **When** the record is written, **Then** it names each service, the date and the statement that the service starts empty
- **Given** a service that later claims data to restore, **When** the readiness check runs, **Then** it fails, because the record says none exists
- **Given** the AWS k6 harness `tests/Load/aws-*` of php-service-template, owned by E30, **When** the cost baseline is reported, **Then** keep or drop is recorded together with the no-data record (decision on the harness owner)

**Verification:** Decision record review; consistency check against the readiness report

**Depends on:** none

**Traces:** FR-69, FR-73, FR-80

### S30.4 Contabo prices and the exchange rate

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** yes (a human reads the Contabo order pages)

As a product owner, I want the Contabo order prices (displayed and crossed-out), the VAT rate (20 percent, owner decision), the exchange rate the second-region fee and any setup fee on the monthly term, so that the ledger baseline is measured, not assumed (there is no AWS bill in the plan).

**Acceptance criteria:**

- **Given** the Contabo order pages, **When** the prices are recorded, **Then** the displayed and crossed-out monthly prices, the second-region fee and any setup fee on the monthly term are in the ledger notes
- **Given** a total above $125 including VAT in any scenario, **When** the ledger is built, **Then** the scenario is flagged with the plan change (fewer nodes, a smaller plan or another provider)

**Verification:** Cost export script tests; order-page record attached

**Depends on:** none

**Traces:** FR-79, NFR-23, NFR-42

### S30.5 Platform memory measurement on a scratch node

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the platform, PostgreSQL and PgBouncer memory measured on one scratch node, so that the grow rule thresholds (60 % memory, 70 % CPU with one node down) are decided with data.

**Acceptance criteria:**

- **Given** the add-on set on a scratch k3s node, **When** memory is sampled for 24 hours, **Then** working-set figures per add-on are recorded and compared with the budget of the architecture (17.5 GB steady, 21 GB peak)
- **Given** a measured total above the budget, **When** the report is written, **Then** it states the first grow step (Cloud VPS 12) and flags the offending add-on
- **Given** the scratch node, **When** CPU steal and fsync latency are sampled for 24 hours, **Then** the figures are recorded for the grow-rule thresholds (S38.11)

**Verification:** Memory report from metrics-server and vmagent exports

**Depends on:** S25.1

**Traces:** NFR-19, NFR-41, FR-111, NFR-41

### S30.6 Cost ledger at or under $125 and decisions D1, D3

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** yes (D1 and D3 are product-owner decisions)

As a product owner, I want the cost ledger file and the D1 and D3 decisions recorded, so that P0 exit can prove the ledger total is at or under $125 per month including VAT with no AWS line.

**Acceptance criteria:**

- **Given** the baseline and the section 10.2 lines, **When** the ledger script sums the Contabo servers and R2, **Then** the total is printed for the three scenarios and the P0 gate passes only at or under $125 including VAT
- **Given** D1 decided as (a) and D3 as (b), **When** the ledger is reviewed, **Then** the new lines are present: the log archive on R2, the previews in the shared cluster, Coraza and Perses memory, with Cloudflare on the free plan, the state at $0 and AWS WAF, SES and runner minutes marked not used
- **Given** the memory measurement of S30.5 not yet recorded (it follows
  M-WEB), **When** the ledger is reviewed for the M-WEB gate, **Then** it uses
  the planning values for memory, marks them as such, and S0.9 requires the
  re-check with the measured figures
- Amended by the owner, 2026-12-23 ([decision](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805)): the budget alert email is dropped, because AWS is gone. The story and its verification need no budget alert and no test email. The ledger, its tests and the decisions D1 and D3 stay.

**Verification:** Ledger script tests

**Depends on:** S30.4

**Traces:** FR-79, FR-6, NFR-23, NFR-19, NFR-33

## Epic E31: P0 spike: pgBackRest CNPG-I plugin

**Goal:** Test PITR, WAL archive lag, the plugin upgrade path and failure behaviour of the pgBackRest plugin, with the Barman Cloud plugin as the recorded fallback.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P0
- **Depends on:** E25
- **GitHub issue:** `VilnaCRM-Org/bootstrap-infrastructure#334`
- **FR and NFR coverage:** FR-15, FR-80, NFR-6, NFR-32, FR-108, NFR-40
- **Stories:** 5 active (8 planned engineer-days)

### S31.1 pgBackRest plugin install and PITR to a timestamp

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the pgBackRest CNPG-I plugin on the PostgreSQL 19 image archiving to an S3-compatible store (Cloudflare R2 in the spike), so that PITR is proven before E2 builds on it.

**Acceptance criteria:**

- **Given** continuous load, **When** a restore to a chosen timestamp runs into a scratch cluster, **Then** the data matches the state at that timestamp
- **Given** a target timestamp older than the retention, **When** a restore is requested, **Then** it fails with a clear error

**Verification:** kind or k3d run with a local S3 store, then a run against R2; row-count and checksum comparison

**Depends on:** S25.1

**Traces:** FR-15, NFR-6

### S31.2 WAL archive lag under write load

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the WAL archive lag measured under write load and an alert at 5 minutes, so that the RPO planning value (OQ-2) is confirmed.

**Acceptance criteria:**

- **Given** a sustained write load, **When** archive lag is sampled, **Then** the lag figures are recorded and the alert rule fires in a forced-lag test
- **Given** the archive target blocked, **When** the lag exceeds 5 minutes, **Then** the alert fires and the report states the data-loss window
- **Given** the archive lag alert at 5 minutes, **When** it is tested under write load, **Then** the full-site recovery point of NFR-40 is confirmed

**Verification:** pgbench plus recorded vmalert rule test

**Depends on:** S31.1

**Traces:** NFR-6, NFR-40

### S31.3 Plugin upgrade path and failure behaviour

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the plugin upgrade path and the three failure cases tested, so that R35 (experimental plugin) has evidence.

**Acceptance criteria:**

- **Given** a plugin upgrade during archiving, **When** it completes, **Then** no WAL is lost and archiving resumes
- **Given** S3 unreachable, a full disk and a killed sidecar in turn, **When** each is injected, **Then** behaviour and recovery are recorded and none corrupts the archive
- **Given** the R2 bucket during the spike, **When** a token without write scope archives WAL, **Then** the failure is recorded and the archive lag alert is the evidence

**Verification:** Fault injection run; recorded timings

**Depends on:** S31.1

**Traces:** FR-15, FR-108

### S31.4 Barman Cloud fallback run

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Size:** 1 day · **Human-only:** no

As an SRE, I want the same test set run with the Barman Cloud plugin, and the language-policy exception recorded if it is chosen, so that a working fallback exists.

**Acceptance criteria:**

- **Given** the Barman Cloud plugin, **When** S31.1 to S31.3 are repeated, **Then** results are recorded side by side with the pgBackRest results
- **Given** Barman chosen, **When** the component table is updated, **Then** a recorded exception names the added Python component (NFR-32)

**Verification:** Same harness as S31.1 to S31.3

**Depends on:** S31.3

**Traces:** NFR-32, FR-15

### S31.5 E31 decision record

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 1 day · **Human-only:** yes (maintainers accept the spike result)

As a maintainer, I want the chosen backup plugin recorded, so that E2 and the P0 exit know which plugin to build.

**Acceptance criteria:**

- **Given** the results of S31.1 to S31.4, **When** maintainers decide, **Then** the record names pgBackRest or Barman with the reason
- **Given** both plugins failing a requirement, **When** the decision is attempted, **Then** the product owner is asked, because this is the only fallback

**Verification:** Review by maintainers

**Depends on:** S31.2, S31.4

**Traces:** FR-80, FR-15

## Epic E32: Move core-service from Doctrine ODM to Doctrine ORM on PostgreSQL

**Goal:** Move Customer, CustomerStatus and CustomerType and the `UlidRangeFilter` to the ORM with behaviour-pinning tests first; the data migration is void because no store holds data (owner decision of 2026-12-12).

- **Owning repository:** `core-service`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P3
- **Depends on:** E21, E25, E34
- **GitHub issue:** `VilnaCRM-Org/core-service#398`
- **FR and NFR coverage:** FR-67, FR-73
- **Stories:** 5 active, 1 superseded (16 planned engineer-days)
- **Repo bundle:** `specs/issue-401-k8s-migration/` in VilnaCRM-Org/core-service (PR VilnaCRM-Org/core-service#402)
- **Repo bundle finding:** Effort: 16 engineer-days against the strategy's 2 to 3 engineer-weeks, with T34.2.0 (ORM packages and migration setup, in S34.2) not yet sized; reconciled at S21.6 (IR-17, decision C3).
- **Decision:** C3 (decided 2026-12-06): if the measured effort of T34.2.0 for E32 exceeds 3 weeks, S32.5 is deferred until the inventory finds a store.

### S32.1 Behaviour-pinning tests for Customer

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want tests that pin the current Customer repository, filter and pagination behaviour, so that R4 is controlled for core-service.

**Acceptance criteria:**

- **Given** the ODM code, **When** the pinning tests run, **Then** they pass
- **Given** changed pagination order, **When** they run after the move, **Then** they fail

**Verification:** PHPUnit; Behat

**Depends on:** S21.6

**Traces:** FR-67

### S32.2 Entities and the first tenant-aware migration

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want Customer, CustomerStatus and CustomerType as ORM entities with ULID ids and `tenant_id` in every key, so that shard-ready rules apply from the first migration.

**Acceptance criteria:**

- **Given** a clean database, **When** the first migration runs, **Then** three tables exist with `tenant_id` keys
- **Given** a table without `tenant_id`, **When** the Citus guard runs, **Then** it fails

**Verification:** PHPUnit on PostgreSQL 19; Citus guard

**Depends on:** S32.1, S34.1, S34.2

**Traces:** FR-67, FR-18

### S32.3 Repositories, cursor pagination and `UlidRangeFilter`

**Repository:** `core-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want ORM repositories, cursor pagination on `ulid` and `UlidRangeFilter` rewritten for the ORM, so that API behaviour is unchanged.

**Acceptance criteria:**

- **Given** 1000 customers, **When** filtered by ulid range with a cursor, **Then** pages are stable
- **Given** a malformed cursor, **When** requested, **Then** a 4xx problem response is returned
- **Given** a customer type or status that customers still reference, **When** it is deleted, **Then** the API answers 409 (contract change tracked as #334)

**Verification:** PHPUnit; Behat

**Depends on:** S32.2

**Traces:** FR-67

### S32.4 ODM removal and green suites on PostgreSQL 19

**Repository:** `core-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want ODM and MongoDB dependencies removed and suites green on PostgreSQL 19 with the Citus guard, so that core-service has one engine.

**Acceptance criteria:**

- **Given** the repository, **When** dependencies are listed, **Then** no MongoDB driver remains
- **Given** the quality thresholds, **When** make ci runs, **Then** none is lowered

**Verification:** make ci in core-service

**Depends on:** S32.3, S34.3

**Traces:** FR-67

### S32.5 Export, import and dual-read tooling

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want a one-off export and import through the ORM mapping with a dual-read script, counts and checksums, so that a live store, if found, moves safely.

**Acceptance criteria:**

- **Given** a fixture store, **When** exported and imported, **Then** counts and checksums match
- **Given** a changed record, **When** verified, **Then** it is reported
- **Given** the owner decision of 2026-12-12 (no live store, every service starts empty), **When** the P3 exit rehearsal is run, **Then** the tool runs on seed data only and its counts and checksums satisfy the migration-test criterion (IR-14, auto-answered, overridable)

**Verification:** PHPUnit; fixture store

**Depends on:** S32.3

**Traces:** FR-73

### S32.6 Data-migration rehearsal sign-off (superseded (greenfield, ADR-47))

**Repository:** `core-service` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no data to rehearse a migration for (owner decision of 2026-12-12); the migration tests run on empty databases.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-73 (kept for history; the active stories of the same requirement are in the coverage matrix)

## Epic E33: Move user-service from Doctrine ODM to Doctrine ORM on PostgreSQL

**Goal:** Move 11 collections and one superclass, 5 custom types, 7 repositories and the 5 League OAuth adapters to the ORM, with behaviour-pinning tests first; the data-migration rehearsal is void because no store holds data (owner decision of 2026-12-12).

- **Owning repository:** `user-service`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P3
- **Depends on:** E21, E25, E30
- **GitHub issue:** `VilnaCRM-Org/user-service#572`
- **FR and NFR coverage:** FR-66, FR-73
- **Stories:** 11 active, 1 superseded (40 planned engineer-days)
- **Repo bundle:** `specs/573-k8s-migration-e14-e33/` in VilnaCRM-Org/user-service (PR VilnaCRM-Org/user-service#577)
- **Repo bundle finding:** Effort: 43 engineer-days in this plan against the strategy's 3 to 4 engineer-weeks (the bundle sums S33.1 to S33.10 to 35 days and adds 8 for the A1-false tooling); the gap is reconciled at S21.6 (IR-17, auto-answered).
- **Open item:** (IR-17): sizing reconciliation at S21.6 (auto-answered, overridable).

### S33.1 Behaviour-pinning tests before the move

**Repository:** `user-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want tests that pin the current behaviour of the five League OAuth persistence adapters and the compare-and-swap before any change, so that R4 is controlled.

**Acceptance criteria:**

- **Given** the current ODM code, **When** the pinning tests run, **Then** they pass
- **Given** a changed behaviour after the move, **When** the same tests run, **Then** they fail

**Verification:** PHPUnit; Behat

**Depends on:** S21.6

**Traces:** FR-66

### S33.2 Schema design and conventions

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want a design of 11 collections and 1 superclass as tables, the 5 custom types and keys by user or organisation id, so that the move has one agreed schema.

**Acceptance criteria:**

- **Given** the design, **When** reviewed, **Then** every collection has a table, a key and an index plan
- **Given** a table keyed by a customer tenant, **When** reviewed, **Then** it is rejected (user-service keys by user or organisation id)

**Verification:** Design review; deptrac stays green

**Depends on:** S33.1

**Traces:** FR-66

### S33.3 Entities and expand-only migrations

**Repository:** `user-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want ORM entities, mappings and the first migrations, so that the schema exists as code.

**Acceptance criteria:**

- **Given** a clean database, **When** migrations run, **Then** all tables exist
- **Given** a migration that drops a column used by the previous release, **When** reviewed, **Then** it is rejected (expand first)

**Verification:** PHPUnit integration on PostgreSQL 19; deptrac

**Depends on:** S33.2

**Traces:** FR-66

### S33.4 Seven repositories ported

**Repository:** `user-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want the 7 repositories implemented on the ORM, so that domain code runs on PostgreSQL.

**Acceptance criteria:**

- **Given** each repository, **When** its integration tests run, **Then** they pass on PostgreSQL 19
- **Given** a raw query using MongoDB operators, **When** the grep gate runs, **Then** it fails

**Verification:** PHPUnit

**Depends on:** S33.3

**Traces:** FR-66

### S33.5 League OAuth persistence adapters ported

**Repository:** `user-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want the 5 League OAuth adapters ported to the ORM, so that OAuth and 2FA keep their behaviour.

**Acceptance criteria:**

- **Given** the pinning tests, **When** run on the ORM adapters, **Then** they pass unchanged
- **Given** a refresh token reused, **When** validated, **Then** it is rejected as before
- **Given** an OAuth client that is removed, **When** the client is removed through the ORM repository, **Then** the ORM does not cascade-delete its tokens, they are removed only when they expire, and the pinning test B19 still passes as the guard (decision OQ-7, behaviour unchanged)

**Verification:** PHPUnit; Behat OAuth scenarios

**Depends on:** S33.4

**Traces:** FR-66

### S33.6 Partial unique index on `normalizedEmail`

**Repository:** `user-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want a partial unique index in PostgreSQL, so that duplicate emails stay impossible.

**Acceptance criteria:**

- **Given** two active users with one normalized email, **When** the second is inserted, **Then** the index rejects it
- **Given** two users whose normalized email is empty, **When** both are stored, **Then** both rows are accepted, because the index covers non-empty values only (it is not a soft-delete rule)

**Verification:** PHPUnit integration

**Depends on:** S33.3

**Traces:** FR-66

### S33.7 `PendingTwoFactor` TTL replacement

**Repository:** `user-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want a CronJob cleanup or a Valkey key with a TTL replacing the TTL index, so that pending 2FA rows expire.

**Acceptance criteria:**

- **Given** an expired row, **When** the cleanup runs, **Then** it is removed
- **Given** a live row, **When** the cleanup runs, **Then** it is kept

**Verification:** PHPUnit; chart render for the CronJob

**Depends on:** S33.3, S21.6, S14.7

**Traces:** FR-66

### S33.8 Compare-and-swap as a guarded conditional `UPDATE`

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want compare-and-swap as a guarded conditional write, `UPDATE ... WHERE <guard>` (user-service has no version column), with the affected-row count as the result and zero updated rows raised as the conflict, so that lost updates cannot happen.

**Acceptance criteria:**

- **Given** two concurrent writers, **When** both update, **Then** one wins and the other gets the conflict
- **Given** a retry after a conflict, **When** it re-reads, **Then** the guard is evaluated on the current state and the retry succeeds

**Verification:** PHPUnit concurrency test

**Depends on:** S33.4

**Traces:** FR-66

### S33.9 No session state under the Pooler

**Repository:** `user-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want a static check and a test through PgBouncer in transaction mode proving no session state or advisory locks are used, so that the Pooler is safe for user-service.

**Acceptance criteria:**

- **Given** the Pooler, **When** the suite runs, **Then** it passes
- **Given** code using `SET` or an advisory lock, **When** the static check runs, **Then** it fails

**Verification:** Static check; integration through the Pooler

**Depends on:** S33.4, S25.3

**Traces:** FR-66

### S33.10 ODM removal and green suites on PostgreSQL 19

**Repository:** `user-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want MongoDB and ODM dependencies removed and Behat and integration suites green on PostgreSQL 19, so that the service has one database engine.

**Acceptance criteria:**

- **Given** the repository, **When** dependencies are listed, **Then** no MongoDB driver or ODM remains
- **Given** a mutation test and the quality gates, **When** run, **Then** thresholds stay at or above current values

**Verification:** make ci in user-service

**Depends on:** S33.5, S33.6, S33.7, S33.8, S33.9

**Traces:** FR-66

### S33.11 Export tool and dual-read verifier

**Repository:** `user-service` · **Phase:** P3 · **Size:** 5 days · **Human-only:** no

As a service developer, I want a one-off export through the ORM mapping and a dual-read verifier with counts and checksums, so that a live MongoDB-compatible store can be moved safely.

**Acceptance criteria:**

- **Given** a fixture store, **When** exported and imported, **Then** counts equal and the dual-read finds no difference
- **Given** a changed record, **When** verified, **Then** the verifier reports it
- **Given** the owner decision of 2026-12-12 (no live store, every service starts empty), **When** the P3 exit rehearsal is run, **Then** the tool runs on seed data only and its counts and checksums satisfy the migration-test criterion (IR-14, auto-answered, overridable)

**Verification:** PHPUnit; fixture store

**Depends on:** S33.4

**Traces:** FR-73

### S33.12 Data-migration rehearsal in test (superseded (greenfield, ADR-47))

**Repository:** `user-service` · **Phase:** P3 · **Size:** 0 days · **Human-only:** no

As a platform maintainer, I note that this story is superseded: there is no data to rehearse a migration for (owner decision of 2026-12-12); the migration tests run on empty databases.

**Acceptance criteria:**

- **Given** the greenfield plan, **When** the story list of a phase is read, **Then** this story carries no work and no engineer-days, and its id stays for traceability
- **Given** a later story that still lists this story as a dependency, **When** the dependency check runs, **Then** the check fails and names the story, because no active story depends on a superseded one

**Verification:** Dependency check of the sequencing plan (no active story depends on a superseded story)

**Depends on:** none

**Traces:** FR-73 (kept for history; the active stories of the same requirement are in the coverage matrix)

## Epic E34: Shard-ready rules and Citus CI guard

**Goal:** Define the shard-ready rules, the single tenant filter and the Citus CI guard that keeps the schema scalable without a rewrite.

- **Owning repository:** `core-service`
- **Contributing repositories:** `bootstrap-infrastructure`
- **Phase:** P3
- **Depends on:** E16, E21
- **GitHub issue:** `VilnaCRM-Org/core-service#399`
- **FR and NFR coverage:** FR-18, FR-67, NFR-22
- **Stories:** 4 active (9 planned engineer-days)
- **Repo bundle:** `specs/issue-401-k8s-migration/` in VilnaCRM-Org/core-service (PR VilnaCRM-Org/core-service#402)
- **Open item:** OQ-1: core-service has no tenant concept today; the tenant comes from the gateway identity context, so S34.2 needs api-gateway-service identity (E16) first.

### S34.1 Shard-ready rules

**Repository:** `core-service` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a service developer, I want written shard-ready rules: `tenant_id` in every key, ULID ids and no cross-tenant joins on request paths, so that the schema can scale out later.

**Acceptance criteria:**

- **Given** a new table, **When** reviewed against the rules, **Then** it carries `tenant_id` in its keys
- **Given** a request-path query joining across tenants, **When** reviewed, **Then** it is rejected

**Verification:** ADR review; static checks

**Depends on:** S21.6

**Traces:** FR-18, FR-67

### S34.2 Single tenant filter

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As a service developer, I want one tenant filter as a Doctrine filter and an API Platform extension, reading the tenant from the gateway identity context, after the ORM packages and migration setup land first (T34.2.0), so that tenant scoping lives in one place.

**Acceptance criteria:**

- **Given** two tenants, **When** a query runs, **Then** only the caller's rows return
- **Given** a repository bypassing the filter, **When** the static check runs, **Then** it fails
- **Given** core-service has no tenant concept today, **When** T34.2.0 lands the ORM packages and the migration setup, **Then** the tenant filter is added only after them and reads the tenant from the gateway identity context (open item OQ-1)

**Verification:** PHPUnit; Behat

**Depends on:** S34.1, S16.8

**Traces:** FR-67, FR-18

### S34.3 Citus CI guard

**Repository:** `core-service` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a required CI job that runs the migrations on `citusdata/citus`, calls `create_distributed_table` and `create_reference_table` and fails if the schema is not shard-ready, so that shard-readiness cannot drift (R38).

**Acceptance criteria:**

- **Given** the migrations, **When** the job runs, **Then** distribution succeeds
- **Given** a table without `tenant_id`, **When** the job runs, **Then** it fails

**Verification:** GitHub Actions job on the newest PostgreSQL major that Citus supports (PostgreSQL 18 until Citus supports 19, planning assumption PA1); negative fixture migration

**Depends on:** S34.1

**Traces:** FR-18

### S34.4 Scale-out path and thresholds

**Repository:** `core-service` · **Phase:** P3 · **Size:** 1 day · **Human-only:** no

As a tech writer, I want the documented scale-out path with measured thresholds that trigger each step, so that scale-out is taken only when measured load needs it.

**Acceptance criteria:**

- **Given** the document, **When** read, **Then** each step lists a trigger metric
- **Given** a step without a trigger, **When** reviewed, **Then** it is rejected

**Verification:** Doc review

**Depends on:** S34.3, S2.10

**Traces:** FR-18, NFR-22

## Epic E35: core-service roadmap: nested and dynamic per-tenant fields

**Not part of this migration** since 2026-12-27 ([decision](owner-decisions.md#custom-fields-leave-this-migration)). It goes on in `VilnaCRM-Org/core-service#400`.

**Goal:** Product feature outside phases P0 to P5: JSONB attributes, field definitions, sort keys, indexes and the attribute filters.

- **Owning repository:** `core-service`
- **Contributing repositories:** none
- **Phase:** roadmap
- **Depends on:** E32, E34
- **GitHub issue:** `VilnaCRM-Org/core-service#400`
- **FR and NFR coverage:** FR-68
- **Stories:** 4 active (13 planned engineer-days)
- **Repo bundle:** `specs/issue-401-k8s-migration/` in VilnaCRM-Org/core-service (PR VilnaCRM-Org/core-service#402)

### S35.1 Roadmap brief and acceptance

**Repository:** `core-service` · **Phase:** roadmap · **Size:** 1 day · **Human-only:** yes (product-owner prioritisation)

As a product owner, I want a product brief for nested and dynamic per-tenant fields, so that the feature is scoped as roadmap work, not migration work.

**Acceptance criteria:**

- **Given** the brief, **When** accepted, **Then** no migration phase depends on it
- **Given** a request to start before E32 and E34 finish, **When** reviewed, **Then** it is deferred

**Verification:** Brief review

**Depends on:** S32.4, S34.3

**Traces:** FR-68

### S35.2 JSONB attributes, field definitions and indexes

**Repository:** `core-service` · **Phase:** roadmap · **Size:** 5 days · **Human-only:** no

As a service developer, I want JSONB `attributes`, `field_definitions`, `customer_sort_keys` with GIN and btree indexes, so that tenants define their own fields.

**Acceptance criteria:**

- **Given** a tenant field definition, **When** a customer is saved, **Then** attributes validate
- **Given** a table without `tenant_id`, **When** the Citus guard runs, **Then** it fails

**Verification:** PHPUnit; Citus guard

**Depends on:** S35.1

**Traces:** FR-68

### S35.3 `AttributeFilter` and `AttributeOrderFilter`

**Repository:** `core-service` · **Phase:** roadmap · **Size:** 5 days · **Human-only:** no

As a service developer, I want the two API Platform filters, so that clients filter and sort on dynamic fields.

**Acceptance criteria:**

- **Given** a filter on a dynamic field, **When** requested, **Then** results match
- **Given** a filter on an undefined field, **When** requested, **Then** a 400 is returned

**Verification:** Behat

**Depends on:** S35.2

**Traces:** FR-68

### S35.4 Performance and shard checks

**Repository:** `core-service` · **Phase:** roadmap · **Size:** 2 days · **Human-only:** no

As an SRE, I want load tests and a Citus run for the new tables, so that the feature does not break scale-out.

**Acceptance criteria:**

- **Given** the indexes, **When** k6 runs, **Then** p95 stays within the budget
- **Given** a non-distributable table, **When** Citus runs, **Then** CI fails

**Verification:** k6; Citus guard

**Depends on:** S35.3

**Traces:** FR-68, NFR-22

## Epic E36: Capability parity with the legacy infrastructure

**Goal:** Close the capability gaps found by six parity audits, so that the Kubernetes platform gives the same or better capabilities than today's AWS infrastructure. The org-level stories are deduplicated across the audits; service-specific fixes sit in the epics of the services (E12 to E19) and are listed in `parity-matrix.md`.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P2 (stories in P1, P2, P3, P4)
- **Depends on:** E1, E2, E3, E4, E5, E6, E7, E8, E9, E10, E30 (interleaved with E12, E18 and E19; see PA2)
- **GitHub issue:** `not yet opened - a maintainer opens it`
- **FR and NFR coverage:** FR-24, FR-81 to FR-92, NFR-33 to NFR-35
- **Stories:** 44 active (122 planned engineer-days)
- **Decision:** P-D1 (decided 2026-12-07): the in-cluster edge protects every host with Coraza and the OWASP Core Rule Set, a per-IP rate limit and the GeoIP block; Cloudflare caching in front of crm and website is a Pulumi value (`edge.cdn`), on for VilnaCRM prod and off on-prem (ADR-27, ADR-43).
- **Decision:** P-D2 (decided 2026-12-07): D3 becomes (b): frontend pull-request previews in the test cluster, at most 3 at once, 72 hour TTL (ADR-28).
- **Decision:** P-D3 to P-D6, P-D8 to P-D10 (decided 2026-12-07): log archive, Slack, Perses, three CD test-gate layers, immutable backup copy, stateful prune safety and the account baseline (ADR-29 to ADR-36).
- **Open item:** P-D7 is settled in favour of HA (ADR-45); the single EU site and the shared cluster stay with the owner. S36.44 records RTO and RPO per service and the owner signs before any flag goes above 5 percent.
- **Closed on 2026-12-27, S36.41 is dropped:** S36.41 (a reviewer on prod promotion) conflicts with automatic promotion. No service has a reviewer on prod promotion.

### S36.1 Publish precondition: the declared quality target on the exact commit

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a release manager, I want `service-publish.yml` to run the quality target a repository declares (`make ci` or its own) on the exact commit before any image is built, signed or pushed, so that no merged commit is released unless it is green.

**Acceptance criteria:**

- **Given** a merged commit whose quality target fails, **When** publish runs, **Then** no image is built or signed and the `deploy/ci` status is red
- **Given** a repository that declares no quality target, **When** publish runs, **Then** it fails and names the missing key, and never skips the step
- **Given** a green commit, **When** publish ends, **Then** the target result is linked in the release pull request

**Tasks:**

- **T36.1.1** Add the `quality_target` input and the step to the reusable workflow
- **T36.1.2** Fail closed when the key is missing
- **T36.1.3** Link the result in the release pull request
- **T36.1.4** Write the fixture tests

**Verification:** Workflow tests with one failing and one passing fixture repository

**Depends on:** S6.1, S8.3

**Traces:** FR-81

### S36.2 Pre-promotion verification Jobs and the `deploy/verify` status

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As a release manager, I want an Argo Rollouts analysis in test before promotion that dispatches the repository suites to GitHub as `deployed-verify.yml` (S37.3, S37.4; frontends: Playwright e2e and visual, Lighthouse desktop and mobile, memlab, k6 smoke and the deployed-origin content check; backends: the Behat or Rust smoke suite, Schemathesis and k6 smoke; all on GitHub-hosted runners) and keeps only a minimal in-cluster smoke Job (content check and headers) that sets a required `deploy/verify` status with report links, so that a red result stops the release.

**Acceptance criteria:**

- **Given** a verification run that fails, **When** the analysis ends, **Then** the Rollout aborts, `deploy/verify` is failure and `deploy/prod` does not advance
- **Given** a verification run that misses its deadline, **When** the deadline passes, **Then** it counts as failure and never as success
- **Given** GitHub unreachable or a dispatch refused, **When** the analysis runs, **Then** the Rollout pauses (Inconclusive, S37.4), `deploy/verify` is not success and `deploy/prod` does not advance; the Rollout is aborted by the reaper at 60 minutes, so the rule of S36.6 holds (never pass)
- **Given** the suites of a release, **When** they run, **Then** they run on GitHub-hosted runners and only the minimal smoke (content check and headers) runs as a Job in the cluster
- **Given** a green run, **When** the status is written, **Then** it carries the links to the test, Lighthouse and visual reports
- **Given** a service with no verify Job declared, **When** `promote.yml` runs, **Then** `deploy/verify` is failure and `deploy/prod` does not advance

**Tasks:**

- **T36.2.1** Add the minimal smoke Job template to `vilna-service` and use the `github-verify` analysis plugin of S37.4
- **T36.2.2** Write the `deploy/verify` status in `promote.yml` with the org App token (the creator that `promote.yml` itself expects, S8.5) and require it on `deploy/prod`
- **T36.2.3** Publish the reports and link them in the status
- **T36.2.4** Add the deadline and fail-closed rule, including the rule for a service with no declared verify Job
- **T36.2.5** Map the Inconclusive pause and its 60-minute bound to the status

**Verification:** k3d run with a green and a red fixture service and a stub of the GitHub API; status test

**Depends on:** S7.1, S7.4, S8.4, S8.5, S8.7, S9.9, S37.4

**Traces:** FR-81, FR-85, FR-93

### S36.3 Org cross-service e2e suite and the `deploy/test-e2e` status

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As a release manager, I want a cross-service end-to-end suite (registration, token, a call through the gateway and a notification event) run on GitHub-hosted runners through `deployed-verify.yml` (S37.3) against test after every service or platform promotion, so that integration faults are found before prod.

**Acceptance criteria:**

- **Given** the services in test, **When** the suite runs, **Then** registration, token, a gateway call and a notification event pass
- **Given** one service down, **When** the suite runs, **Then** `deploy/test-e2e` is failure, names the failing step and blocks `deploy/prod`
- **Given** a failed step, **When** it is retried once and fails again, **Then** the run fails and both attempts are in the report

**Tasks:**

- **T36.3.1** Write the suite as a repository-owned suite that `deployed-verify.yml` runs (no Job image)
- **T36.3.2** Dispatch it after each promotion in test
- **T36.3.3** Write the `deploy/test-e2e` status from a bootstrap-infrastructure workflow with the org App token (the creator that `promote.yml` expects, S8.5)
- **T36.3.4** Document the flows and test accounts

**Verification:** Suite run on GitHub against test with a stopped service

**Depends on:** S8.4, S9.9, S37.3

**Traces:** FR-81

### S36.4 Prod post-sync smoke and synthetic content probes

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a read-only smoke Job after every prod sync and a content probe each minute on every public host (status and a marker text), with a failure aborting the canary and rolling back, so that a broken release is caught in prod.

**Acceptance criteria:**

- **Given** a probe whose marker text is missing, **When** it runs during a canary, **Then** the canary aborts and the Rollout rolls back
- **Given** a smoke Job that tries a write call, **When** it runs, **Then** the template rejects it because the Job is read-only
- **Given** a green prod sync, **When** the smoke Job ends, **Then** the result is posted as a commit status

**Tasks:**

- **T36.4.1** Add the read-only smoke Job to `vilna-service`
- **T36.4.2** Add the one-minute content probes to the external probe set
- **T36.4.3** Wire the probe result into the canary analysis
- **T36.4.4** Test the abort and rollback

**Verification:** k3d run with a broken marker; template test

**Depends on:** S7.4, S8.8, S9.8

**Traces:** FR-81

### S36.5 Nightly frontend full suites against test

**Repository:** `bootstrap-infrastructure` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As a frontend maintainer, I want the full frontend suites (e2e, visual, Lighthouse, memlab, k6) run every night against test as a scheduled workflow on GitHub-hosted runners (`deployed-verify.yml`, S37.3), so that slow regressions show up even when no release happens.

**Acceptance criteria:**

- **Given** a red nightly run, **When** it ends, **Then** an issue with the report link is opened
- **Given** the same failure on the next night, **When** it ends, **Then** the open issue is updated and no duplicate is made

**Tasks:**

- **T36.5.1** Add the nightly schedule per frontend repository, calling `deployed-verify.yml`
- **T36.5.2** Open or update the issue
- **T36.5.3** Publish the reports

**Verification:** Scheduled run with a seeded failure

**Depends on:** S18.7, S19.10, S37.3

**Traces:** FR-81, FR-91

### S36.6 Canary signal source and the low-traffic fallback

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the canary analysis to read request metrics from the edge or the pod and to use the synthetic probes when real traffic is below the minimum, so that a canary neither stalls nor passes on no data.

**Acceptance criteria:**

- **Given** a canary with no real requests, **When** the analysis runs, **Then** the probe traffic supplies the signal and the step passes only above the probe threshold
- **Given** failing probes during that canary, **When** the analysis runs, **Then** the Rollout aborts
- **Given** no data at all, **When** the deadline passes, **Then** the analysis is inconclusive and the Rollout aborts, never passes
- **Given** the GitHub analysis of S37.4 is Inconclusive, **When** the canary analysis runs, **Then** the same fail-closed rule holds: the Rollout pauses, then is aborted by the reaper at 60 minutes, and never passes (the pause is the only difference from the no-data case, and it keeps the stable revision serving)

**Tasks:**

- **T36.6.1** Choose the metric source per service kind
- **T36.6.2** Add the probe fallback to the AnalysisTemplates
- **T36.6.3** Make an empty result inconclusive
- **T36.6.4** Test the three cases

**Verification:** k3d run with zero traffic and with failing probes

**Depends on:** S7.4, S9.8, S9.9

**Traces:** FR-81

### S36.7 Edge WAF with Coraza and the OWASP Core Rule Set

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** after the website first serve · **Size:** 5 days · **Human-only:** no

As a security engineer, I want the Coraza WAF (Apache-2.0) with the OWASP Core Rule Set in blocking mode on every HTTP host of the edge, so that application attacks are blocked as AWS WAF blocks them today.

**Acceptance criteria:**

- **Given** an injection probe on `app.<domain>`, **When** it is sent, **Then** the edge answers 403 and writes a WAF log line
- **Given** the sign-up and sign-in requests of the e2e suite, **When** they run, **Then** none is blocked (false-positive set)
- **Given** the `api` host, **When** the design is read, **Then** the ADR states that since ADR-43 the edge inspects every host, because Cloudflare ends TLS, and the gateway rules stay as a second layer
- **Given** the added memory, **When** requests are summed, **Then** the platform stays inside the S4.9 budget

**Tasks:**

- **T36.7.1** Build the edge with the Coraza module and pin its version
- **T36.7.2** Load the rule set with the legacy exclusions
- **T36.7.3** Run in detection mode in test for 7 days, then switch to blocking
- **T36.7.4** Write the false-positive set and the ADR note

**Verification:** Rule test set in k3d; render budget test

**Depends on:** S3.1, S3.10, S4.9

**Traces:** FR-82

### S36.8 Edge rate limit and GeoIP country block

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** after the website first serve · **Size:** 4 days · **Human-only:** no

As a security engineer, I want a per-IP rate limit at least as strict as 10000 requests per 5 minutes and a GeoIP country block list that keeps the RU block, from the DB-IP Lite country database (CC BY 4.0, monthly), so that these two AWS WAF rules are kept.

**Acceptance criteria:**

- **Given** one IP above 10000 requests in 5 minutes, **When** it continues, **Then** it gets 429 until the window passes
- **Given** one IP at 9999 requests in 5 minutes, **When** it continues, **Then** it is not limited
- **Given** two client addresses behind one cloudflared connection, **When** each sends requests, **Then** each gets its own limit keyed on the trusted `CF-Connecting-IP`, never on the connection address
- **Given** a blocked country, **When** a request arrives, **Then** it gets 403 and a block log line
- **Given** a country database older than 35 days, **When** the check runs, **Then** an alert fires

**Tasks:**

- **T36.8.1** Add the rate-limit plugin per host
- **T36.8.2** Add the GeoIP module and the update job
- **T36.8.3** Record the licence of the database (DB-IP Lite, CC BY 4.0) and add the attribution line it needs
- **T36.8.4** Add the freshness alert

**Verification:** k6 limit test; database freshness test

**Depends on:** S36.7

**Traces:** FR-82

### S36.9 Always Use HTTPS, TLS 1.2 floor and invalid-header handling

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want Always Use HTTPS and a minimum TLS of 1.2 set
at Cloudflare, the edge's own origin TLS floor of 1.2 and HTTP/2 on, and the
Cloudflare Free managed WAF rules on the website hosts from the first serve
(PA9), so that the edge is as strict as the old CloudFront policy (no node
serves port 80 and ACME uses DNS-01).

**Acceptance criteria:**

- **Given** `http://app.<domain>/x`, **When** it is requested, **Then** Cloudflare answers a permanent redirect to the same path on HTTPS and no content
- **Given** a TLS 1.1 client, **When** it connects to Cloudflare, **Then** the handshake fails
- **Given** a TLS 1.1 client on the origin listener of the edge, **When** it connects, **Then** the handshake fails (moved to S3.2 on 2026-12-21 with the invalid-header criterion; the edge had no HTTPS origin listener yet)
- **Given** the Cloudflare Free managed ruleset on the apex and `www`,
  **When** a known attack probe is sent, **Then** Cloudflare blocks it, and
  with the ruleset off the check fails (the in-cluster Coraza WAF of S36.7
  follows the first serve)

**Tasks:**

- **T36.9.1** Set Always Use HTTPS and the minimum TLS at Cloudflare through Pulumi
- **T36.9.2** Set the TLS minimum and ALPN (the origin listener part moved to S3.2 on 2026-12-21; at Cloudflare HTTP/2 is always on)
- **T36.9.3** Test the three cases (redirect, Cloudflare floor, origin floor; the origin floor test moved to S3.2 on 2026-12-21)
- **T36.9.4** Enable the Cloudflare Free managed ruleset for the apex and
  `www` through Pulumi and test it with one probe

**Verification:** Route tests; `testssl` run in test

**Depends on:** S3.1, S3.2 (the Cloudflare part shipped first, on 2026-12-21, gated off until the zone ids are committed)

**Traces:** FR-82, FR-24

### S36.10 Edge request, WAF and block logs and metrics

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** after the website first serve · **Size:** 3 days · **Human-only:** no

As an SRE, I want edge access, WAF and block logs with per-host metrics (requests, 4xx, 5xx, blocked, limited), so that the old CloudFront and WAF logs have a successor.

**Acceptance criteria:**

- **Given** a request, **When** it is served, **Then** one structured access line with host, status and trace id exists in the log store
- **Given** a blocked request, **When** it is logged, **Then** the rule id and the client country are included and the body is not
- **Given** the metrics, **When** scraped, **Then** per-host 5xx and blocked counters exist

**Tasks:**

- **T36.10.1** Configure the edge log format
- **T36.10.2** Add the Vector route and the scrape job
- **T36.10.3** Check that bodies and tokens are never logged

**Verification:** Log and metric tests in k3d

**Depends on:** S36.7, S9.1, S9.3

**Traces:** FR-82, FR-84

### S36.11 Alert parity for edge, traffic and availability

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Milestone:** after the website first serve · **Size:** 3 days · **Human-only:** no

As an SRE, I want rules for the edge 5xx rate above 1 percent for a minute, origin latency above 200 ms, WAF blocked and scanning spikes, country-blocked spikes and a traffic flood or drop, so that every old alarm has a successor.

**Acceptance criteria:**

- **Given** a 5xx rate above 1 percent for a minute, **When** the rule is evaluated, **Then** an alert fires
- **Given** normal traffic, **When** the rules are evaluated, **Then** none fires
- **Given** traffic below a quarter of the same hour a week ago, **When** the rule is evaluated, **Then** a drop alert fires

**Tasks:**

- **T36.11.1** Write the rules as `PrometheusRule` objects
- **T36.11.2** Add promtool-style unit tests
- **T36.11.3** Map each old alarm to a rule in the parity matrix

**Verification:** vmalert rule unit tests

**Depends on:** S9.2, S9.4, S36.10

**Traces:** FR-85, FR-82

### S36.12 Cloudflare cache values switch for the frontends

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Milestone:** after the website first serve · **Size:** 5 days · **Human-only:** yes (plan review, record move and prod apply are run by a human) · **Lane:** Pulumi single writer

As a release manager, I want a Pulumi value `edge.cdn` that, when `cloudflare` (VilnaCRM prod), configures Cloudflare cache rules for crm and website (immutable hashed assets, a short HTML TTL, `no-store` for shadow responses, brotli, IPv6, HTTP to HTTPS) on the Free plan with the cluster edge behind the tunnel as origin, and that creates nothing when `none` (on-prem), so that edge caching and origin-outage cover are kept (`cloudfront.enabled` is retired).

**Acceptance criteria:**

- **Given** `edge.cdn=cloudflare`, **When** the plan is previewed, **Then** it shows the cache rules, the records and no AWS resource
- **Given** `edge.cdn=none`, **When** the plan is previewed, **Then** no Cloudflare cache resource is planned
- **Given** the first serve, **When** it runs, **Then** the proxied records point at the tunnel in one change and the Git revert of that change is rehearsed on a test-zone host first (no old distribution exists)
- **Given** the origin is down, **When** a cached asset is requested inside the stale window, **Then** the cached asset is served and the degraded page is documented for HTML that is not cached

**Tasks:**

- **T36.12.1** Add the value and the component
- **T36.12.2** Define the cache rules, stale serving and compression
- **T36.12.3** Write the record change and its Git revert
- **T36.12.4** Rehearse on a test-zone host
- **T36.12.5** Add the policy check that forbids a CloudFront resource in the new stack

**Verification:** Pulumi preview; test-zone first-serve rehearsal with k6; origin outage drill

**Depends on:** S36.7, S36.9, S36.10, S39.7, S36.16

**Traces:** FR-83, FR-107

### S36.13 Locked R2 buckets for the log archive and the backup copy

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a platform maintainer, I want R2 buckets with bucket lock (access and WAF logs 365 days, audit logs 400 days, and `backups-copy-locked` with the backup copy 30 days), a deny-delete policy and tokens that can only write, so that archives cannot be altered (the second copy outside Cloudflare is the weekly copy to the rehearsal node disk, OQ-HOST-2, decided 2026-12-12).

**Acceptance criteria:**

- **Given** an object written to a bucket, **When** anyone including an administrator deletes it inside its period, **Then** the delete is denied
- **Given** the plan, **When** previewed, **Then** each bucket shows its period and its token scope
- **Given** a retention period shorter than the table, **When** reviewed, **Then** the check fails

**Tasks:**

- **T36.13.1** Add the buckets and the lock configuration
- **T36.13.2** Add the write-only tokens
- **T36.13.3** Test a delete attempt in test

**Verification:** Pulumi preview; delete attempt in test

**Depends on:** S1.5, S1.6, S3.7, S19.6, S39.8

**Traces:** FR-84, NFR-34, NFR-35

### S36.14 Immutable second copy of the database backups and etcd snapshots

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the Barman backups of the databases and the k3s etcd snapshots copied to the locked backup bucket, so that a deleted or encrypted primary backup can still be restored.

**Acceptance criteria:**

- **Given** a new backup object, **When** it is written, **Then** its copy is in the locked bucket within one hour
- **Given** a delete of the locked copy inside 30 days, **When** it is attempted, **Then** it is denied
- **Given** only the locked copy, **When** a restore drill runs, **Then** a PITR restore succeeds
- **Given** the weekly job on the rehearsal node, **When** it runs, **Then** the R2 backups are copied to the rehearsal node disk (the second copy outside Cloudflare, OQ-HOST-2: the latest full backup chain plus the WAL since then, about 10 GB, kept for two weeks, about 20 GB) and the copy is listed in the restore drill; an alert fires at 70 % disk of the rehearsal node, and a reinstall drill re-creates the copy afterwards

**Tasks:**

- **T36.14.1** Add replication or the copy Job
- **T36.14.2** Add the lag alert
- **T36.14.3** Run the drill and record it

**Verification:** Restore drill from the locked copy

**Depends on:** S36.13, S2.5, S1.8

**Traces:** FR-84, NFR-35

### S36.15 Log archive pipeline to the locked buckets

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As a security engineer, I want Vector to ship edge access, WAF, gateway access-decision and auth audit logs to the locked buckets (365 and 400 days) while VictoriaLogs keeps its short hot retention, so that the forensic window of today is kept.

**Acceptance criteria:**

- **Given** a log line of each kind, **When** a day ends, **Then** it is in the matching bucket and the object count matches the line count
- **Given** the archive target is unreachable, **When** shipping fails, **Then** logs queue on disk and an alert fires
- **Given** a one-year-old line, **When** the runbook is followed, **Then** it can be searched

**Tasks:**

- **T36.15.1** Add the Vector sinks per kind
- **T36.15.2** Add the disk buffer and the alert
- **T36.15.3** Write the search runbook

**Verification:** Pipeline test in k3d; count check

**Depends on:** S36.13, S36.10, S9.3

**Traces:** FR-84, NFR-34

### S36.16 k3s API server audit logging

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a security engineer, I want an API server audit policy (secret reads and every change at request level, the rest at metadata level) shipped by Vector to the 400-day audit bucket, so that who changed what in the cluster is known.

**Acceptance criteria:**

- **Given** a secret read through the API, **When** it happens, **Then** an audit line with user and verb exists in the audit bucket
- **Given** the policy file, **When** the first-boot script runs twice, **Then** the node config is unchanged
- **Given** audit volume above the node budget, **When** the check runs, **Then** it fails

**Tasks:**

- **T36.16.1** Write the audit policy
- **T36.16.2** Add it to the first-boot script
- **T36.16.3** Ship the log file

**Verification:** k3d test; first-boot idempotence test

**Depends on:** S36.13, S9.4, S1.8, S9.3, S1.14

**Traces:** FR-84, NFR-34

### S36.17 Slack notifications for deploys, test gates and runtime alerts

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a release manager, I want Argo CD Notifications and Alertmanager to post deploy started, succeeded, failed and rolled back, test-gate failure and runtime alerts to Slack, with GitHub issues kept as the durable record, so that chat parity is kept.

**Acceptance criteria:**

- **Given** a failed test gate, **When** it ends, **Then** a Slack message names the commit author, the run link and the report link
- **Given** a runtime alert, **When** it fires, **Then** a Slack message and a GitHub issue both exist
- **Given** Slack is unreachable, **When** a message fails, **Then** the GitHub issue is still created

**Tasks:**

- **T36.17.1** Add the Slack receiver and the sealed webhook
- **T36.17.2** Add the Argo CD notification templates
- **T36.17.3** Test the failure path

**Verification:** Receiver tests with a stub webhook

**Depends on:** S1.9, S8.4, S9.2, S9.4

**Traces:** FR-85

### S36.18 Perses platform dashboards as code

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As an SRE, I want Perses (Apache-2.0) as a required add-on with edge, database, Kafka, cost and platform dashboards kept as code in git, so that operators keep ready-made views.

**Acceptance criteria:**

- **Given** the add-on, **When** it syncs, **Then** the dashboards load from git and a UI edit is lost on the next sync
- **Given** the memory request, **When** requests are summed, **Then** the budget of S4.9 holds
- **Given** a dashboard query on a missing metric, **When** CI runs, **Then** the check fails

**Tasks:**

- **T36.18.1** Add Perses to the versions file and the add-on
- **T36.18.2** Write the five dashboards
- **T36.18.3** Add the query lint

**Verification:** Render and query lint in CI

**Depends on:** S9.1, S9.2, S4.9

**Traces:** FR-85

### S36.19 Per-service dashboards from the library chart

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a service developer, I want `vilna-service` to render one Perses dashboard per service (request rate, errors, latency, canary state, deploy durations), so that every service has a view without extra work.

**Acceptance criteria:**

- **Given** a service, **When** the chart renders, **Then** one dashboard object exists
- **Given** a service with no metrics port, **When** the chart renders, **Then** the dashboard is skipped and the lint names the service

**Tasks:**

- **T36.19.1** Add the dashboard template
- **T36.19.2** Add the values switch
- **T36.19.3** Write the unit tests

**Verification:** helm-unittest

**Depends on:** S36.18, S7.4

**Traces:** FR-85

### S36.20 Frontend pull-request previews in test

**Repository:** `bootstrap-infrastructure` · **Phase:** P4 · **Size:** 5 days · **Human-only:** no

As a frontend developer, I want an Argo CD ApplicationSet pull-request generator that creates a `pr-<n>` namespace in the test cluster for crm and website only (at most 3 at once, 72 hour TTL, deleted on close) and comments the URL on the pull request, so that reviewers keep a clickable preview.

**Acceptance criteria:**

- **Given** an opened pull request, **When** the image is published, **Then** a preview host answers and the URL is in a comment
- **Given** a fourth open pull request, **When** it is created, **Then** it waits and the comment says the queue is full
- **Given** a closed pull request or 72 hours passed, **When** the generator runs, **Then** the namespace is deleted
- **Given** the preview host, **When** it is requested, **Then** the edge protections apply

**Tasks:**

- **T36.20.1** Add the generator and the cap
- **T36.20.2** Add the TTL job and the comment step
- **T36.20.3** Add the demo-login seam for the preview host
- **T36.20.4** Test the cap and the cleanup

**Verification:** k3d test of the generator; test-cluster rehearsal

**Depends on:** S4.4, S8.1, S18.4, S19.1, S36.9

**Traces:** FR-86

### S36.21 Account baseline as code for the provider accounts and its verification

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no · **Lane:** Pulumi single writer

As a security engineer, I want the baseline of the accounts that remain (Contabo 2FA and API credentials, Cloudflare 2FA, audit log, scoped tokens and Access policies, GitHub branch protection and environment secrets, and the personal Pulumi Cloud account of the owner with 2FA and token rotation) defined as code or as a checked list with a script that verifies it, so that the account baseline is kept and checked. GuardDuty, Config and Security Hub do not exist in the empty accounts (decided 2026-12-12).

**Acceptance criteria:**

- **Given** the stack, **When** previewed, **Then** each item of the baseline is planned or already present
- **Given** a Cloudflare token with a wider scope than the table, **When** the verify script runs, **Then** it fails
- **Given** the empty AWS accounts, **When** the matrix check runs, **Then** PM-199 to PM-201 are listed as accepted exceptions with their verification step and are closed only by the owner's signature of S0.13
- **Given** the cost line, **When** the ledger runs, **Then** the baseline lines are included

**Tasks:**

- **T36.21.1** Add the baseline resources and the checked list
- **T36.21.2** Write the verify script
- **T36.21.3** Add the ledger lines

**Verification:** Pulumi preview; verify script

**Depends on:** S36.16, S1.4, S36.12

**Traces:** FR-87

### S36.22 Control-plane alerts carried over to the remaining services

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a security engineer, I want the control-plane alerts of the old design (key risk, identity risk, state control-plane risk, failed backup) rebuilt for the remaining services (Cloudflare and Better Stack notifications for token misuse, DNS record changes, R2 policy changes and failed backups, with email and a GitHub issue), so that no control-plane alert is lost.

**Acceptance criteria:**

- **Given** a Cloudflare token-misuse or DNS-change event, **When** it is seen, **Then** an email and an issue exist
- **Given** a harmless read event, **When** it is seen, **Then** nothing is sent
- **Given** a failed database backup, **When** it is seen, **Then** the alert fires

**Tasks:**

- **T36.22.1** Port the four rules
- **T36.22.2** Add the email and issue routes
- **T36.22.3** Replay recorded events

**Verification:** Event replay test

**Depends on:** S36.21, S9.4

**Traces:** FR-87

### S36.23 Out-of-cluster watchdog

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want a Better Stack uptime check and a heartbeat alert that do not depend on the cluster, so that a dead cluster still raises an email.

**Acceptance criteria:**

- **Given** the cluster stops, **When** the uptime check fails, **Then** an email is sent
- **Given** the heartbeat alert does not arrive for 10 minutes, **When** checked, **Then** an email is sent

**Tasks:**

- **T36.23.1** Add the uptime check and the email route
- **T36.23.2** Add the heartbeat rule
- **T36.23.3** Run the drill

**Verification:** Stop-the-cluster drill on the rehearsal cluster

**Depends on:** S36.22, S1.11

**Traces:** FR-87

### S36.24 Human access baseline: SSO, MFA and no static user keys

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 3 days · **Human-only:** yes (identity changes are made by a human) · **Lane:** Pulumi single writer

As a security engineer, I want human access to the provider accounts (GitHub, Cloudflare, Contabo, Pulumi Cloud) with MFA and no static user keys, verified by a checked list, so that the identity baseline is kept.

**Acceptance criteria:**

- **Given** the provider accounts, **When** the verify script runs, **Then** it lists no member without MFA and no long-lived personal key outside the documented tokens
- **Given** a human sign-in without MFA, **When** attempted, **Then** it is refused

**Tasks:**

- **T36.24.1** Write the checked list
- **T36.24.2** Remove personal keys
- **T36.24.3** Record the review

**Verification:** Verify script; access review record

**Depends on:** S36.23

**Traces:** FR-87

### S36.25 Controller scope, nightly drift and the test-drift gate for `pulumi/clusters`

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a platform maintainer, I want the pull-request controller to route `pulumi/clusters` and a nightly `preview --refresh --expect-no-changes` per stack that never skips silently, so that drift in the Contabo, Cloudflare and GitHub resources is found.

**Acceptance criteria:**

- **Given** a pull request that changes `pulumi/clusters`, **When** a comment runs the controller, **Then** the right stack is planned
- **Given** a missing state backend, **When** the nightly check runs, **Then** it fails loudly and does not skip
- **Given** drift in test, **When** found, **Then** an issue is opened and the next prod apply is blocked

**Tasks:**

- **T36.25.1** Extend the scope map
- **T36.25.2** Add the nightly workflow
- **T36.25.3** Add the gate

**Verification:** Script tests; seeded drift

**Depends on:** S1.10, S1.14

**Traces:** FR-88

### S36.26 Guardrail and policy-pack parity for the new stack

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want the eight existing policy-pack rules carried to `pulumi/clusters`, with the reviewed IAM pins and the access-analyzer validation recorded as void because no AWS IAM resource exists (accepted exceptions PM-197 and PM-215, ADR-47), so that the guardrails are not weaker than today for the resources that remain.

**Acceptance criteria:**

- **Given** a stack resource without mandatory tags, **When** previewed, **Then** the policy fails
- **Given** a new AWS IAM resource in a preview, **When** the policy pack runs, **Then** the forbidden-type rule of S1.2 fails the preview
- **Given** the register of accepted exceptions, **When** it is read, **Then** PM-197 and PM-215 name the void analyzer step and the story that verifies it

**Tasks:**

- **T36.26.1** Port the eight rules
- **T36.26.2** Record the void IAM pins
- **T36.26.3** Record the void analyzer step and link it to the exceptions

**Verification:** Policy tests

**Depends on:** S1.2, S1.4

**Traces:** FR-88

### S36.27 Stateful prune safety

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 4 days · **Human-only:** no

As an SRE, I want stateful resources to carry `Prune=false,Delete=false`, an admission policy that denies deleting them without an approval label and a CI check that fails a pull request removing them without the `approved-config-change` label, so that a manifest edit cannot delete a database.

**Acceptance criteria:**

- **Given** a pull request removing the `pg` Cluster manifest, **When** CI runs, **Then** it fails without the label
- **Given** a delete of a labelled stateful object without the approval label, **When** it is sent, **Then** admission denies it
- **Given** Argo CD prune, **When** a stateful manifest is gone from git, **Then** the object stays

**Tasks:**

- **T36.27.1** Add the sync options to the charts
- **T36.27.2** Add the admission policy
- **T36.27.3** Add the CI check

**Verification:** Policy tests; k3d prune test

**Depends on:** S2.2, S4.2, S6.5

**Traces:** FR-88, NFR-35

### S36.28 Rendered manifest diff on service pull requests

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 4 days · **Human-only:** no

As a reviewer, I want a rendered manifest diff of the environment posted on every service and release pull request, so that the effect of a digest or values change is visible.

**Acceptance criteria:**

- **Given** a release pull request, **When** CI runs, **Then** a comment shows the rendered diff
- **Given** a render failure, **When** CI runs, **Then** the check fails and names the file

**Tasks:**

- **T36.28.1** Render both sides
- **T36.28.2** Post and update one comment
- **T36.28.3** Test the failure

**Verification:** Workflow test

**Depends on:** S6.3, S8.3

**Traces:** FR-88

### S36.29 RBAC least-privilege gate

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want a check that fails a pull request adding a wildcard verb, a cluster-wide role or secret read without a recorded reason, so that new permissions are reviewed.

**Acceptance criteria:**

- **Given** a new ClusterRole with a wildcard, **When** CI runs, **Then** it fails
- **Given** the known `tokenreviews` exception, **When** CI runs, **Then** it passes

**Tasks:**

- **T36.29.1** Write the rules
- **T36.29.2** Add the exception list
- **T36.29.3** Test

**Verification:** Policy tests

**Depends on:** S8.3

**Traces:** FR-88

### S36.30 OpenSSF Scorecard and manifest scans

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want a nightly OpenSSF Scorecard run with SARIF upload and a manifest scan on pull requests, so that supply-chain health keeps being measured.

**Acceptance criteria:**

- **Given** the nightly run, **When** it ends, **Then** the SARIF report is uploaded
- **Given** a manifest with a critical finding, **When** CI runs, **Then** it fails

**Tasks:**

- **T36.30.1** Add the workflow
- **T36.30.2** Add the manifest scan
- **T36.30.3** Record the baseline score

**Verification:** Workflow run

**Depends on:** S4.7

**Traces:** FR-88

### S36.31 One pin rule for reusable workflows

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want one rule for reusable workflows (pinned by commit SHA and updated by the dependency bot), so that the bundles no longer disagree.

**Acceptance criteria:**

- **Given** a `uses:` ref that is a branch, **When** the check runs, **Then** it fails
- **Given** the protected check script, **When** a change is needed, **Then** it goes to a maintainer under the approval label

**Tasks:**

- **T36.31.1** Write the rule in the contract
- **T36.31.2** File the maintainer request
- **T36.31.3** Add the dependency-bot rule

**Verification:** Check script test

**Depends on:** S6.1, S12.0

**Traces:** FR-88

### S36.32 Ephemeral k3d install on every service pull request

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a service developer, I want the chart, hook Jobs and policies installed in an ephemeral k3d cluster on each pull request, so that a chart fault is found before merge.

**Acceptance criteria:**

- **Given** a pull request that breaks a hook Job, **When** CI runs, **Then** the install fails before merge
- **Given** a green install, **When** CI ends, **Then** the cluster is deleted

**Tasks:**

- **T36.32.1** Add the reusable job
- **T36.32.2** Install chart and policies
- **T36.32.3** Delete the cluster

**Verification:** Workflow run

**Depends on:** S7.9, S8.3, S10.1

**Traces:** FR-86, FR-88

### S36.33 Pulumi runner image moves to GHCR

**Dropped by the owner on 2026-12-27** ([decision](owner-decisions.md#dropped-stories)).

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want the controller runner image built and pulled from GHCR, so that ECR can be removed.

**Acceptance criteria:**

- **Given** the controller, **When** it starts, **Then** it pulls from GHCR
- **Given** a reference to ECR, **When** CI runs, **Then** the no-AWS check fails

**Tasks:**

- **T36.33.1** Build and sign the image
- **T36.33.2** Change the reference
- **T36.33.3** Run the check

**Verification:** Workflow run

**Depends on:** S1.10, S6.7

**Traces:** FR-88

### S36.34 Day-2 runbooks

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As an SRE, I want runbooks for promote, hold-prod and rollback, a stuck or out-of-sync application, a failed certificate, node loss, restore and break-glass access, so that the new model is operable.

**Acceptance criteria:**

- **Given** each runbook, **When** a drill follows it, **Then** the drill ends without an undocumented step
- **Given** a runbook with a missing command, **When** the docs check runs, **Then** it fails

**Tasks:**

- **T36.34.1** Write the runbooks
- **T36.34.2** Drill three of them
- **T36.34.3** Add the docs check

**Verification:** Drill record; docs check

**Depends on:** S2.8, S8.8, S9.4

**Traces:** FR-89

### S36.35 Platform security baseline document and checklist

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a security engineer, I want a written baseline (threat model, built-in controls, extension checklist), so that new add-ons are checked against it.

**Acceptance criteria:**

- **Given** a new add-on pull request, **When** it is reviewed, **Then** the checklist is part of the template
- **Given** the document, **When** a control is removed, **Then** CI requires an ADR link

**Tasks:**

- **T36.35.1** Write the document
- **T36.35.2** Add the checklist
- **T36.35.3** Add the check

**Verification:** Docs check

**Depends on:** S36.13, S36.27

**Traces:** FR-89

### S36.36 Secret rotation cadence and expiry alerts

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want a rotation cadence per secret class and an alert 30 days before expiry, so that rotation stops being ad hoc.

**Acceptance criteria:**

- **Given** a secret within 30 days of its expiry, **When** the rule runs, **Then** an alert fires
- **Given** a secret with no recorded expiry, **When** the check runs, **Then** it fails

**Tasks:**

- **T36.36.1** Write the register
- **T36.36.2** Add the rules
- **T36.36.3** Document the steps

**Verification:** Rule tests

**Depends on:** S1.9, S36.35

**Traces:** FR-89

### S36.37 Evidence collector for the platform layers

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 4 days · **Human-only:** no

As a security engineer, I want a collector that gathers monthly evidence for the k3s, database, Kafka and edge layers and a register of owners, so that the review regime covers the new layers.

**Acceptance criteria:**

- **Given** a month end, **When** the collector runs, **Then** one evidence file per layer is published
- **Given** a layer without an owner, **When** the collector runs, **Then** it fails

**Tasks:**

- **T36.37.1** Define the evidence per layer
- **T36.37.2** Write the collector
- **T36.37.3** Publish the monthly file

**Verification:** Collector run

**Depends on:** S9.11, S36.21, S36.35

**Traces:** FR-89

### S36.38 Argo CD health, sync and drift alerts

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As an SRE, I want alerts for out-of-sync, failed sync and degraded or stuck applications, so that cluster drift is announced.

**Acceptance criteria:**

- **Given** an application stuck out of sync for 15 minutes, **When** the rule runs, **Then** an alert fires
- **Given** a sync in progress, **When** the rule runs, **Then** nothing fires

**Tasks:**

- **T36.38.1** Write the rules
- **T36.38.2** Unit test them

**Verification:** Rule unit tests

**Depends on:** S4.2, S9.2

**Traces:** FR-89, FR-85

### S36.39 Owner and cost-center labels and the cost-by-owner report

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a product owner, I want every workload labelled with owner and cost center and a monthly report by owner, so that cost can be attributed.

**Acceptance criteria:**

- **Given** a workload without the labels, **When** CI runs, **Then** it fails
- **Given** a month end, **When** the report runs, **Then** it lists requests by owner and the ledger total

**Tasks:**

- **T36.39.1** Add the labels to the chart
- **T36.39.2** Write the report
- **T36.39.3** Add the check

**Verification:** Chart tests; report run

**Depends on:** S7.2, S9.1, S30.6

**Traces:** FR-89

### S36.40 Cost delta on Pulumi pull requests and the egress line

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a product owner, I want a monthly cost delta on every Pulumi pull request and an internet egress line in the ledger, so that a change shows its cost before apply.

**Acceptance criteria:**

- **Given** a pull request that adds a resource, **When** the preview runs, **Then** a comment shows the delta
- **Given** a delta that lifts the monthly total over the $125 cap including VAT, **When** reviewed, **Then** the check fails (there is no legacy overlap line)

**Tasks:**

- **T36.40.1** Add the estimate step
- **T36.40.2** Add the egress line
- **T36.40.3** Add the threshold check

**Verification:** Workflow run

**Depends on:** S1.10, S30.6

**Traces:** FR-89

### S36.41 Reviewer gate on prod promotion

**Dropped by the owner on 2026-12-27** ([decision](owner-decisions.md#dropped-stories)).

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a release manager, I want a required reviewer on the `prod` environment for user-service and api-gateway-service, with other services staying automatic, so that auth-critical releases keep a human check. This conflicts with automatic promotion and the owner decides the final set.

**Acceptance criteria:**

- **Given** a promotion of user-service, **When** it is ready, **Then** it waits for a reviewer
- **Given** another service, **When** it is ready, **Then** it promotes automatically

**Tasks:**

- **T36.41.1** Add the environment rule
- **T36.41.2** Add the per-service switch
- **T36.41.3** Record the owner decision

**Verification:** Workflow test

**Depends on:** S8.5, S8.7

**Traces:** FR-88

### S36.42 Valkey TLS and AUTH

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want TLS and AUTH on Valkey with the secret sealed, so that cache and lockout state are protected as before.

**Acceptance criteria:**

- **Given** a client without the password, **When** it connects, **Then** it is refused
- **Given** a plain connection, **When** it is tried, **Then** it is refused

**Tasks:**

- **T36.42.1** Enable TLS and AUTH
- **T36.42.2** Seal the secret
- **T36.42.3** Test both refusals

**Verification:** k3d test

**Depends on:** S1.9, S5.1

**Traces:** FR-92

### S36.43 PostgreSQL audit and slow-statement logging

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a security engineer, I want connection, role-change and slow-statement logging for PostgreSQL shipped to the archive, so that database access is auditable.

**Acceptance criteria:**

- **Given** a role change, **When** it happens, **Then** an audit line exists
- **Given** a statement above 500 ms, **When** it runs, **Then** it is logged

**Tasks:**

- **T36.43.1** Set the parameters
- **T36.43.2** Add the Vector route
- **T36.43.3** Test

**Verification:** k3d test

**Depends on:** S2.2, S9.3

**Traces:** FR-84, FR-92

### S36.44 Availability and recovery record with owner sign-off

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Milestone:** after the website first serve · **Size:** 3 days · **Human-only:** yes (the owner signs the record)

As a product owner, I want per-service RTO and RPO, the remaining trade-offs (single EU site, shared cluster, rehearsal node as warm standby; the HA data tier is settled by ADR-45) and the GHCR image retention recorded and signed, and `flags-lint` to refuse any step above 5 percent without the signature, so that no ramp starts on an unsigned risk.

**Acceptance criteria:**

- **Given** a flag step above 5 percent and no signed record, **When** `flags-lint` runs, **Then** it fails
- **Given** a signed record, **When** `flags-lint` runs, **Then** it passes
- **Given** a service without RTO and RPO, **When** the record is checked, **Then** it fails
- **Given** the record, **When** it is reviewed, **Then** each service row shows the legacy RTO and RPO beside the new ones and the measured node-loss and site-loss figures

**Tasks:**

- **T36.44.1** Draft the record from the drills
- **T36.44.2** Extend `flags-lint`
- **T36.44.3** Collect the sign-off

**Verification:** Lint tests; record review

**Depends on:** S1.13, S2.8, S5.4, S5.5, S9.10, S36.14, S38.10

**Traces:** FR-90, NFR-33, NFR-39, NFR-40

## Epic E37: Owner principles: shadow canary, GitHub-first verification, experiments and QA hooks

**Goal:** Apply the five principles of the product owner of 2026-12-08 to the platform: run as much as possible on GitHub CI; let Argo CD and Argo Rollouts run the end-to-end suites against the real test and prod pods in shadow during every canary and roll back by themselves; run A/B tests with a bounded rollback; give QA agents the hooks to test test and prod in shadow, disable an experiment and open an issue; and set the org-level expectation for the fastest website. The logic of the QA agents belongs to the team-lead plugin and is out of scope: this epic builds only the hooks.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none (the service and frontend follow-ups are tracked by S37.22 and listed in section 10.5 of the strategy)
- **Phase:** P2 (stories in P1, P2, P3, P4)
- **Depends on:** E0, E3, E4, E7, E8, E9, E14, E16, E17, E18, E19, E26, E28 (interleaved with E36; the P1 and P2 stories need only the first group, see PA2)
- **GitHub issue:** `not yet opened - a maintainer opens it`
- **FR and NFR coverage:** FR-93 to FR-103, NFR-36 to NFR-38 (and FR-45, FR-48, FR-53, FR-75, FR-81 through the amended stories), FR-107
- **Stories:** 22 active (72 planned engineer-days)
- **Decision:** PR-2 (decided 2026-12-08): the five principles bind every service and frontend bundle. The infrastructure provides the hooks; each repository adopts them in its own bundle (S37.22, section 10.5 of the strategy).
- **Decision:** PR-3 (decided 2026-12-08): verification suites run on GitHub-hosted runners through `deployed-verify.yml`, dispatched by an Argo Rollouts metric provider plugin (the Job provider cannot return Inconclusive); a minimal smoke stays in the cluster; Inconclusive pauses the Rollout and never promotes (ADR-37).
- **Decision:** PR-4 (decided 2026-12-08): every canary runs a shadow step before any user weight, with tokens per holder validated at the route guard of the edge or the gateway; mirroring stays rejected for services and is an optional GET-only capability check for static frontends (ADR-38, ADR-26).
- **Open item:** OQ-RUNNER (PRD OQ-8): the monthly cap for GitHub-hosted runner minutes is the owner's decision; the default is a separate GitHub ledger line with an alert at 80 percent and no blocking (S37.20).
- **Open item:** OQ-VARIANT (PRD OQ-11): the mechanism that maps the validated forced-variant header into the flag evaluation context (relay extension or targeting rule) is confirmed by the owner; the default for test is per-variant targeting on a `qa-agents` session key (S37.18).
- **Open item:** OQ-SHADOWAPI (PRD OQ-9) and OQ-ABSTATS (PRD OQ-10): the shadow host for the `api` host (S37.8) and the statistical method of the A/B job (S37.12) take the recommended defaults until the owner answers.

### S37.1 Capability check: Gateway API plugin, analysis plugin and token validation

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 4 days · **Human-only:** no

As a platform maintainer, I want a recorded capability check of (a) the Argo Rollouts Gateway API traffic-router plugin on the edge chosen in S26.5 (`setCanaryScale` with `replicas` and with `matchTrafficWeight`, `setHeaderRoute` with the route declared in `trafficRouting.managedRoutes`, a presence match on `x-vilna-shadow` and a cookie match on `vilna_ab_bucket`, `setWeight`, `RequestMirror` and `setMirrorRoute`), (b) the Rollouts metric provider plugin interface (Running, Successful, Failed, Inconclusive with `inconclusiveLimit: 0`), and (c) the token validation: an ext-auth guard attached to the managed canary route that answers 403 for an invalid token and removes the token header for a valid one, and whether the edge can validate before route selection and set an internal header that a route match then uses, so that the shadow canary stands on proven features and each gap has a named fallback. Gateway API filters and authentication run after the route is matched, and a forward-auth step of the edge candidates (ADR-5) runs after router selection, so an internal header set there cannot select the route unless this check proves otherwise.

**Acceptance criteria:**

- **Given** the edge of S26.5 and the pinned plugin, **When** the check runs in k3d, **Then** the record lists each capability as supported or not, with the plugin and edge versions
- **Given** a canary with the managed route that matches the presence of `x-vilna-shadow`, **When** a request carries the header with a wrong token or no valid token, **Then** the guard answers 403 and the canary receives none of it
- **Given** a rule that the plugin creates for the canary, **When** Rollouts adds it and Argo CD syncs the Application, **Then** the guard is present on that rule and survives the sync; the record states how it attaches: on Traefik an `ExtensionRef` filter on each rule, so the plugin must copy the rule's filters to the rule it creates, and on agentgateway a rule-level policy target needs `sectionName`
- **Given** a request with a valid token, **When** the guard passes it, **Then** the token header is removed before the request is forwarded and the token appears nowhere in the access log, the metrics and the traces
- **Given** the chosen edge, **When** the record is written, **Then** it states which mechanism is used and shows the test that proves it: pre-route validation that sets the internal header `x-vilna-shadow-verified` and a route that matches it, or, when the test fails, the default of ADR-38 (presence match plus the guard), which is the recorded fallback
- **Given** the internal-header mechanism is not proven, **When** a client sends `x-vilna-shadow-verified`, **Then** it is removed on every route and no route matches it
- **Given** a capability that is not supported, **When** the record is written, **Then** it names the fallback of S37.7 (a chart-owned header route with the same guard), and no other path is assumed
- **Given** `setMirrorRoute` or `RequestMirror` unsupported, **When** the record is written, **Then** S37.9 closes as not applicable and no gap is recorded
- **Given** the metric provider plugin returns Inconclusive, **When** the check runs in k3d, **Then** the Rollout pauses and does not abort or promote; if the plugin interface cannot do this, the record names the fallback of S37.4 (a Job that publishes a three-valued result to a metric)
- **Given** a header route on the cookie `vilna_ab_bucket`, **When** the check runs, **Then** the record lists whether it works on the chosen edge, and S37.14 follows the result
- **Given** the relay host that the harnesses call, **When** the record is written, **Then** it confirms that the relay is served on the org's own flags host, which is therefore an own host for the header scoping of S37.3

**Tasks:**

- **T37.1.1** Build the k3d harness with a two-revision Rollout, the pinned plugins and the chosen edge
- **T37.1.2** Test the plugin capabilities one by one, including `matchTrafficWeight`, `managedRoutes` and the presence match
- **T37.1.3** Test the metric provider plugin results (Running, Successful, Failed, Inconclusive) and the pause
- **T37.1.4** Test the ext-auth guard on the managed route (403 for a wrong token, token removed for a valid one) and the log redaction
- **T37.1.5** Test whether the edge validates before route selection (the internal-header mechanism) and record the mechanism
- **T37.1.6** Test the cookie match and the guard on a plugin-created rule
- **T37.1.7** Write the capability record and name the fallback for each gap

**Verification:** k3d run; record reviewed by the maintainers

**Depends on:** S26.5, S4.3, S7.8

**Traces:** FR-94, FR-95, FR-96

### S37.2 GitHub identities, dispatch guards and the environments

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** yes (an org admin creates the Apps and the environments)

As a product owner, I want six GitHub identities with split rights, workflow guards that name who may dispatch, and the environments created in the right repositories, so that the new workflows run without a human token and no identity can promote or roll back by accident. The org App of S0.2 keeps contents write on `deploy/prod`, PR merge, PR creation, issues write (for `hold-prod`) and statuses write and gains environment-secrets write on the allow-listed repositories; its key lives only in a protected environment of bootstrap-infrastructure, never in the cluster and never in `qa-hooks`, and the workflows that use it (`release-pr.yml`, `promote.yml`, `service-rollback.yml`, `flag-kill.yml` and the rotation workflow) run in bootstrap-infrastructure, because a reusable workflow called from another repository cannot read that repository's environment secrets. A separate App `vilna-dispatch` holds actions write, issues write and metadata read on the repositories that need them (its key is a SealedSecret of the cluster, for the verify plugin, alert-bridge and the A/B job; alert-bridge opens alert and restore-drill issues with its issues write; it has no statuses write and no key in any service repository). A status-only App `vilna-status` holds statuses write and nothing else, and its key is a SealedSecret of the cluster for Argo CD Notifications, which post `deploy/test` and `deploy/prod`. A trigger App `vilna-release-trigger` holds actions write on bootstrap-infrastructure only, its key is a secret of the publish environment of each service repository (`main` only), and a dedicated job of the publish flow with no checkout and no build steps uses it only to dispatch `release-pr.yml`, which verifies the attestation, so a forged dispatch gains nothing. A separate App `vilna-hook-relay` (actions write, issues write, metadata read; its key lives only in the environment `hook-relay` of `qa-hooks`, and a key revoked on its own leaves `vilna-dispatch` untouched) acts for the hook workflows of the hooks repository `qa-hooks`, which run in `hook-relay` (deployment-branch policy `main` only) and open the issues of `qa-finding.yml` and dispatch `flag-kill.yml`. A QA-agent App `vilna-qa` is installed only on `qa-hooks`, with contents read only (no contents write) and actions write there, and no access to any service repository. `main` of `qa-hooks` is protected by a ruleset (pull request, no direct push), so the QA-agent App cannot change a hook workflow. `actions:write` cannot restrict which workflow is dispatched, so `release-pr.yml`, `promote.yml`, `service-rollback.yml` and `flag-kill.yml` start with a guard job that compares `github.triggering_actor` with an allowlist (for `release-pr.yml`: the `vilna-release-trigger` bot and the maintainers), and each runs in a protected environment.

**Acceptance criteria:**

- **Given** the App installation of S0.2, **When** an org admin extends it, **Then** the permission list shows the S0.2 list plus exactly environment-secrets write on the allow-listed repositories, no actions write, and nothing broader, and its key is found only in a protected environment of bootstrap-infrastructure
- **Given** the App `vilna-dispatch`, **When** its permissions are exported, **Then** they are exactly actions write, issues write and metadata read, on the repositories that need them, and its key is a SealedSecret of the cluster that only the verify plugin, alert-bridge and the A/B job can read, and no service repository holds it
- **Given** the App `vilna-status`, **When** its permissions are exported, **Then** they are exactly statuses write, its key is a SealedSecret of the cluster that only Argo CD Notifications can read, and no other App has statuses write except the org App
- **Given** the App `vilna-release-trigger`, **When** its permissions and installations are exported, **Then** they are exactly actions write on bootstrap-infrastructure, its key is found only in the publish environments of the service repositories (`main` only), and the job that uses it has no checkout and no build step and dispatches only `release-pr.yml`
- **Given** the App `vilna-hook-relay`, **When** its permissions and key are exported, **Then** they are exactly actions write, issues write and metadata read, its key is a secret of the environment `hook-relay` only (readable only by jobs on `main` of `qa-hooks`), and revoking it leaves `vilna-dispatch` working
- **Given** the App `vilna-qa`, **When** its installations are listed, **Then** it is installed on `qa-hooks` only with contents read (no contents write) and actions write, it cannot push or change a hook workflow because `main` is protected by a ruleset, and it can open an issue or dispatch only through the hook workflows of that repository, which run in `hook-relay` as `vilna-hook-relay` and act through allow-listed paths
- **Given** a dispatch of `release-pr.yml`, `promote.yml`, `service-rollback.yml` or `flag-kill.yml` by an actor that is not on that workflow's allowlist (for `release-pr.yml`: the `vilna-release-trigger` bot and the maintainers; for `flag-kill.yml`: the `vilna-dispatch` bot, the `vilna-hook-relay` bot and the maintainers), **When** the guard job runs, **Then** the workflow refuses and does nothing, and no later job starts
- **Given** every workflow with a `workflow_dispatch` trigger in the repositories where `vilna-dispatch`, `vilna-release-trigger` or `vilna-hook-relay` is installed, including the dispatchable workflows of bootstrap-infrastructure itself (the Pulumi, rotation and registry workflows, `release-pr.yml`, the publish workflows and any other), **When** the inventory runs, **Then** each one either carries a `github.triggering_actor` guard with its own allowlist or has lost the dispatch trigger, and a new one without either fails the workflow lint
- **Given** the org audit log, **When** a workflow is disabled or a workflow run is deleted in a repository where an App is installed, **Then** an alert fires
- **Given** a hook workflow, **When** it receives inputs, **Then** the inputs pass only through `env:`, are validated against a schema, and are never interpolated into a `run:` script
- **Given** a dispatch of a hook workflow on a ref of `qa-hooks` other than `main`, **When** the job starts, **Then** the environment `hook-relay` refuses it, the job gets no secret, and nothing is dispatched or opened
- **Given** the extended App, **When** it tries to push to `main` or to `deploy/prod` outside the narrow paths, **Then** the rulesets still reject the push
- **Given** the environments, **When** their settings are exported, **Then** `shadow-token-rotation` lives in bootstrap-infrastructure and requires one maintainer, `qa-agents` lives in `qa-hooks` and holds only the QA tokens and the synthetic account slots, `hook-relay` lives in `qa-hooks` with the deployment-branch policy `main` only, each caller repository has an environment `deployed-verify` that holds only the verify shadow token, and none holds a cloud credential
- Amended by the owner, 2026-12-23 ([decision](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805)): two parts leave M-WEB and move to the later work of E37. They are the extra GitHub Apps (`vilna-dispatch`, `vilna-hook-relay` and `vilna-qa`; `vilna-release-trigger` and `vilna-status` were already dropped on 2026-12-22, see S6.3 and S8.4) and the audit-log alert with T37.2.8, which needs a paid GitHub plan. The decision names no story of E37 for them, so they stay written here. All other criteria stay.

**Tasks:**

- **T37.2.1** List the exact permission delta against S0.2 and the permissions of the five new Apps
- **T37.2.2** Create the Apps and install them on the allow-listed repositories (human step)
- **T37.2.3** Create the environments in their repositories and their protection rules, and the ruleset of `main` in `qa-hooks`
- **T37.2.4** Add the `triggering_actor` guard job and the protected environment to `release-pr.yml`, `promote.yml`, `service-rollback.yml` and `flag-kill.yml`
- **T37.2.5** Export the settings as evidence
- **T37.2.6** Test that a dispatch of a hook workflow on a non-`main` ref of `qa-hooks` gets no secrets
- **T37.2.7** Inventory the `workflow_dispatch` workflows of the installed repositories and guard or remove each trigger
- **T37.2.8** Add the audit-log alert for workflow-disable and run-deletion events
- **T37.2.9** Write the hook-input rule (`env:` only, schema-validated) and its lint

**Verification:** Org settings export attached to E0; ruleset dry run; guard test with an actor that is not on the allowlist; inventory report

**Depends on:** S0.2

**Traces:** FR-99, NFR-37

### S37.3 Reusable `deployed-verify.yml` on GitHub-hosted runners

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As a release manager, I want a reusable org workflow `deployed-verify.yml` that runs every suite of a repository on GitHub-hosted runners against a deployed host (inputs: target host, the name of the shadow token secret, image digest, Rollout name, profile `test` or `prod` and a correlation id), called by a thin `workflow_dispatch` caller in each service repository that `uses:` the reusable workflow pinned by SHA and sets `run-name` to the correlation id, so that no browser suite has to run in the cluster and a dispatch can be found again among concurrent runs. Only the k6 smoke runs on GitHub; the stress and spike k6 scenarios run as an in-cluster k6 Job in test only, outside the shadow step. The caller reads the verify shadow token from its own environment `deployed-verify` (set by the rotation workflow of S37.5), so the reusable workflow never needs an org-wide secret.

**Acceptance criteria:**

- **Given** a dispatch with profile `test`, **When** the workflow runs, **Then** it runs the declared suites against the target with the shadow header (frontends: Playwright e2e and visual, axe route scans, Lighthouse, memlab, k6 smoke and the content check; services: API e2e, Schemathesis and k6 smoke) and publishes the reports
- **Given** profile `prod`, **When** the workflow runs, **Then** it runs only the read-only specs tagged `@prod-safe` (the Playwright `--grep` and the API e2e profile select the tag) with synthetic tenants, and a test without the tag is not run
- **Given** a caller in a service repository, **When** it is dispatched, **Then** it passes the correlation id, uses the reusable workflow at a commit SHA and reads the token from its environment `deployed-verify`, and a caller that is not pinned by SHA fails the workflow lint
- **Given** two dispatches for two Rollouts at the same time, **When** each run is looked up by its correlation id in `run-name`, **Then** each analysis finds only its own run and neither reads the conclusion of the other
- **Given** a dispatch whose digest differs from the digest the target reports, **When** the workflow starts, **Then** it fails before any suite runs
- **Given** a finished run, **When** the analysis reads it, **Then** the conclusion, the run URL and the report links are available as outputs
- **Given** a seeded failure in each suite, **When** the workflow runs, **Then** each failure alone makes the conclusion failure
- **Given** a harness run, **When** it sends requests, **Then** the shadow, synthetic and variant headers go only to the hosts of the service under test and to the relay host, which is the org's own flags host and therefore an own host; a request to any third-party host that carries `x-vilna-shadow` fails the run, and the token search covers the HAR files and trace artifacts
- **Given** the k6 stress and spike scenarios, **When** a release is verified, **Then** they are not part of `deployed-verify.yml` and not part of the shadow step, and they run only as the in-cluster k6 Job in test

**Tasks:**

- **T37.3.1** Define the inputs (including the correlation id) and the profile contract
- **T37.3.2** Add the suite matrix per repository kind (frontend, service) with the `@prod-safe` tag
- **T37.3.3** Add the digest check against the revision reported by the target
- **T37.3.4** Publish the reports and expose the run URL
- **T37.3.5** Write the fixture tests with one green and one red repository, and the two-concurrent-rollouts test
- **T37.3.6** Add host-scoped header injection and the third-party leak check to every suite
- **T37.3.7** Write the thin caller template (pinned by SHA, `run-name`, environment `deployed-verify`) and add it to the follow-up table
- **T37.3.8** Add the in-cluster k6 Job for the stress and spike scenarios (test only)

**Verification:** Workflow tests with fixture repositories; one seeded failure per suite; two concurrent dispatches

**Depends on:** S6.1, S37.2

**Traces:** FR-93, FR-81

### S37.4 GitHub-dispatch analysis plugin and the minimal in-cluster smoke

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As an SRE, I want an Argo Rollouts metric provider plugin `github-verify` (written in Go, pinned by digest) that dispatches the caller of `deployed-verify.yml` with a fresh correlation id and the installation token of the dispatch-only App `vilna-dispatch` (never the key of the S0.2 org App), finds the run again by that id in `run-name`, and returns Running while the run is in progress, Successful on success, Failed on failure, cancelled, timed_out or a missed deadline, and Inconclusive (with `inconclusiveLimit: 0`, so the Rollout pauses) when GitHub is unreachable, the dispatch is refused or a poll errors, beside an independent in-cluster smoke metric on the Job provider (content check and headers), and a small CronJob that ends a pause that lasted too long, so that a GitHub outage can never promote or abort a release by mistake and never leaves one paused for ever. The Job provider alone cannot do this, because it returns only Successful or Failed, and its errors count against `consecutiveErrorLimit` and then fail the analysis.

**Acceptance criteria:**

- **Given** a run that concludes success, **When** the plugin polls it, **Then** the measurement is Successful and carries the run URL; while the run is queued or in progress it is Running
- **Given** a run that fails, is cancelled, times out or misses its deadline, **When** the plugin polls it, **Then** the measurement is Failed
- **Given** GitHub unreachable, a dispatch refused (rate limit or App token error) or a poll that errors, **When** the analysis runs, **Then** the measurement is Inconclusive and the Rollout pauses, never aborts on the error and never passes, while the stable revision keeps serving
- **Given** the metric definitions, **When** the chart renders, **Then** `consecutiveErrorLimit` is set explicitly on every metric, and the plugin maps every GitHub error to Inconclusive itself instead of returning a provider error
- **Given** a Rollout paused by an Inconclusive analysis run, **When** the pause is 15 minutes old, **Then** an alert fires; **When** it is 60 minutes old, **Then** the CronJob `inconclusive-reaper` aborts the Rollout, and its RBAC is limited to get, list and patch on `rollouts` and on `rollouts/status`, and get and list on AnalysisRuns in the namespaces of the services
- **Given** a Rollout that is paused for another reason, or a pause younger than 60 minutes, **When** the CronJob runs, **Then** it does nothing
- **Given** two Rollouts verified at the same time, **When** both plugins poll, **Then** each finds its own run by its correlation id and neither reads the other
- **Given** a green GitHub run and a failing in-cluster smoke, or the reverse, **When** the analysis ends, **Then** the analysis fails, because both metrics are required
- **Given** the plugin, **When** it is scanned and deployed, **Then** it is pinned by digest, runs as non-root with a read-only root file system, and its only write is the `workflow_dispatch` made with the token of `vilna-dispatch` on the repository named in the analysis
- **Given** the capability record says the plugin interface is not usable, **When** the chart renders, **Then** the fallback is used: a Job that publishes a three-valued result to a Prometheus metric that the analysis reads, and the schema test fails if neither is selected

**Tasks:**

- **T37.4.1** Write the metric provider plugin in Go with the four results, the correlation id and the deadline
- **T37.4.2** Register the plugin in the Rollouts configuration and pin it
- **T37.4.3** Add the AnalysisTemplate `github-verify` (with `consecutiveErrorLimit`) and the smoke metric (Job provider) to `vilna-service`
- **T37.4.4** Write the fallback Job and the metric it publishes, behind a values switch
- **T37.4.5** Expose the run URL as measurement metadata for the status of S36.2 and the message of S36.17
- **T37.4.6** Write the `inconclusive-reaper` CronJob, its RBAC and the 15-minute alert
- **T37.4.7** Write the fixture tests for the cases above, including two concurrent Rollouts

**Verification:** k3d run against a stub of the GitHub API (success, failure, timeout, outage, refused dispatch, two concurrent runs); a paused Rollout aborted after 60 minutes (clock-shifted test); helm-unittest; go test

**Depends on:** S37.3, S37.2, S7.4, S9.2

**Traces:** FR-93, FR-48

### S37.5 Shadow tokens: creation, rotation and validation

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 4 days · **Human-only:** yes (the first tokens are created and sealed by a human, and every rotation is approved by a maintainer)

As a security owner, I want one token per holder and purpose, each held in the cluster as a SealedSecret and in the GitHub store of its holder, each accepted, rotated and revoked on its own, so that only authorised test traffic can reach a canary, force a variant or be marked synthetic. The holders are `verify` (the verification workflow) and `qa-agents`; the classes are `shadow` (accepted in `x-vilna-shadow`, routes to the canary) and `synthetic` (sent as the value of `x-vilna-synthetic`, validated on a separate presence-matched route on the stable path, grants the SLO exclusion and the rate-limit allowlist and never canary routing). The verify holder has a shadow token; `qa-agents` has a shadow token and a synthetic token. The default mechanism is the one of ADR-38: the managed canary route matches the presence of `x-vilna-shadow`, an ext-auth guard attached to that route answers 403 for an invalid token and, for a valid one, removes the token header before the request is forwarded (on Traefik, ForwardAuth cannot delete a header, so a Headers middleware is chained after it to remove the token header); when S37.1 proves pre-route validation, the edge sets the internal header `x-vilna-shadow-verified: 1` instead and the route matches it. On the edge-routed hosts (crm, website) the edge validates; behind the `api` host the api-gateway-service validates. Each token has two accepted values during a rotation overlap, is rotated at least every 30 days through the protected environment `shadow-token-rotation` and is never logged.

**Acceptance criteria:**

- **Given** a request with the current or the previous value of a shadow token, **When** it reaches the guard of the canary route, **Then** it is accepted and the token header is removed before the request is forwarded
- **Given** a request with `x-vilna-shadow` and a wrong, expired, revoked or missing-valid token while a canary exists, **When** it reaches the canary route, **Then** it is rejected with 403 (or routed as normal traffic where S37.1 proved pre-route validation) and it never reaches the canary; with no canary running the header is removed on the stable rule by a plain RequestHeaderModifier, never by ext-auth, so an ext-auth outage cannot take down user traffic
- **Given** a client-sent `x-vilna-shadow-verified` or `x-vilna-variant` header without a valid token of its class, **When** it reaches the edge or the gateway, **Then** it is removed; a client-sent `x-vilna-synthetic` with an invalid token is answered 403 by the guard of the synthetic route
- **Given** a valid synthetic token and no shadow header, **When** the request arrives, **Then** it is excluded from the user metrics and reaches the stable revision through the synthetic route (guard, no rate limit), and it never reaches the canary
- **Given** a rotation of one token, **When** it runs, **Then** a maintainer approves it in the protected environment, the new value is written to the SealedSecret and to the store of its holder (for `verify`, the environment secret `deployed-verify` of each caller repository), the old value stays valid for 24 hours and is then removed, the other tokens are untouched, and no Rollout, HTTPRoute or chart spec changes
- **Given** one token revoked, **When** a request carries it, **Then** it is rejected and the other tokens still work
- **Given** a token that is 23 days old, **When** the rule is evaluated, **Then** an expiry alert fires, and a token older than 30 days fails the rotation check (the rule is listed in the register of S36.36)
- **Given** the logs, metrics, traces, manifests, issue bodies, HAR files and trace artifacts of a run, **When** they are searched for any token, **Then** no occurrence exists

**Tasks:**

- **T37.5.1** Create the tokens and seal them (human step)
- **T37.5.2** Add the ext-auth guard with two accepted values per token and the strip rules, for the edge and for the api-gateway-service contract
- **T37.5.3** Support the internal-header mechanism behind a values switch, chosen by the capability record
- **T37.5.4** Write the rotation workflow (per token, writing the caller-repository environment secrets) and its approval environment
- **T37.5.5** Add the expiry alert rule and the revocation test
- **T37.5.6** Write the leak search test including HAR and trace artifacts

**Verification:** k3d test with wrong, previous, current and revoked tokens and a client-sent internal header; leak search; rotation rehearsal in test

**Depends on:** S37.1, S37.2, S4.3, S26.5

**Traces:** FR-95, NFR-37

### S37.6 Shadow canary steps in `vilna-service`

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As a release manager, I want the library chart Rollout to run every canary as `setCanaryScale` of 1 replica with no user weight, `setHeaderRoute` (declared in `trafficRouting.managedRoutes`) matching the presence of `x-vilna-shadow` (or the internal header of S37.5 where S37.1 proved it), with the ext-auth guard of S37.5 on that route, the `github-verify` analysis through the public edge with the shadow header, then `setCanaryScale` with `matchTrafficWeight: true` (so the explicit one-replica scale does not persist into the weight steps), then `setWeight` 5, 25 and 50 each with metric analysis (error ratio, p95) and the in-cluster smoke, then 100 and the route registration, in test and in prod, so that every release is proven in shadow before a user sees it and any failure rolls back by itself. Argo CD must not undo the route that the plugin manages, and a CDN in front of a frontend must not cache or key shadow traffic.

**Acceptance criteria:**

- **Given** a good release, **When** the Rollout runs in test, **Then** the steps run in order (scale, header route, shadow analysis, 5, 25, 50, 100) and the shadow analysis passes before the first user weight
- **Given** a shadow analysis that fails, **When** the step ends, **Then** the Rollout aborts, the stable ReplicaSet keeps serving, `deploy/*` is failure, Slack is notified, a GitHub issue opens and no user weight was ever set
- **Given** the same steps in prod, **When** the shadow analysis runs, **Then** it uses profile `prod` (read-only specs tagged `@prod-safe` and synthetic tenants only) and `promote.yml` still requires `deploy/verify` from test
- **Given** a chart whose values select neither the plugin feature nor the fallback of S37.7, **When** it is rendered, **Then** the schema test fails, so the shadow step is never lost silently
- **Given** a revision, **When** its health route is called, **Then** it reports its image digest, which `deployed-verify.yml` checks
- **Given** a shadow or canary analysis that fails in prod, **When** the Rollout aborts, **Then** it follows FR-47: the stable ReplicaSet keeps serving, `service-rollback.yml` semantics reset `deploy/prod` to the previous `prod/*` tag, the org App (issues write, S0.2; `promote.yml` and `service-rollback.yml` run in bootstrap-infrastructure, where its key lives) sets `deploy/prod=failure` and opens a `hold-prod` issue, and `promote.yml` does not re-promote that commit; in test the abort sets `deploy/test=failure` only
- **Given** the steps after the shadow analysis, **When** the Rollout renders, **Then** a `setCanaryScale` with `matchTrafficWeight: true` stands before `setWeight` 5, and the schema test fails without it
- **Given** the Argo CD Application of a service with self-heal on, **When** the Rollout adds and removes the managed route rules during a canary, **Then** the Application sets `ignoreDifferences` on those HTTPRoute rules and the sync option `RespectIgnoreDifferences=true`, Argo CD does not revert the rules, and the schema test fails without both
- **Given** a frontend behind Cloudflare in prod (P-D1, ADR-43), **When** the shadow step runs, **Then** shadow traffic reaches the canary by a proxied tunnel shadow hostname (like `shadow-api`) or by a Cloudflare cache rule that bypasses the cache (or keys it) on the `x-vilna-shadow` header and the `vilna_ab_bucket` cookie, and every shadow response carries `Cache-Control: no-store`, so no shadow response is cached and no user receives one
- **Given** the proxied tunnel shadow hostname, **When** it is read in the replacement table of S38.12, **Then** it is listed as a proxied record that bypasses the cache and keeps the token guard

**Tasks:**

- **T37.6.1** Add the step list and its values to the Rollout template
- **T37.6.2** Add the abort path, the status and the notifications
- **T37.6.3** Expose the revision digest on the health route
- **T37.6.4** Write the render tests for test and prod values
- **T37.6.5** Run a good and a bad revision in k3d, with Argo CD self-heal on
- **T37.6.6** Declare the managed route and the `matchTrafficWeight` step, and map the prod abort to the FR-47 path
- **T37.6.7** Add `ignoreDifferences` and `RespectIgnoreDifferences=true` to the Application template
- **T37.6.8** Add the proxied tunnel shadow hostname and the Cloudflare cache rule and the `Cache-Control: no-store` rule for shadow responses

**Verification:** helm-unittest; k3d run with a good and a bad revision and self-heal on; the rehearsal of S37.21

**Depends on:** S37.1, S37.4, S37.5, S37.7, S7.2, S7.4, S8.4, S36.6, S36.17

**Traces:** FR-94, FR-93, FR-107

### S37.7 Fallback shadow route when the plugin lacks a feature

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a chart-owned fallback (a static `HTTPRoute` that matches the presence of `x-vilna-shadow` on the canary Service, with the same ext-auth guard as S37.5, and a first step that scales the canary to one replica) chosen by a values switch from the capability record, so that the shadow canary still works if the plugin cannot do `setHeaderRoute` or `setCanaryScale` on the chosen edge.

**Acceptance criteria:**

- **Given** the switch set to the fallback, **When** a canary runs, **Then** shadow requests with a valid token reach only the canary Service, every other request reaches only the stable Service, and a shadow request with an invalid token is rejected with 403
- **Given** the fallback and an aborted canary, **When** the Rollout ends, **Then** the fallback route is removed or points back to the stable Service, so no route is left to a missing canary
- **Given** neither the plugin feature nor the fallback selected, **When** the chart renders, **Then** the schema test fails
- **Given** the switch and Argo CD self-heal on, **When** the chart is synced with the plugin selected and then with the fallback, **Then** `ignoreDifferences` with `RespectIgnoreDifferences=true` is set only on the rules the plugin manages, and the fallback route is reconciled by Argo CD like any other manifest

**Tasks:**

- **T37.7.1** Write the fallback route template with the guard
- **T37.7.2** Add the switch and its schema rule, including the `ignoreDifferences` rule
- **T37.7.3** Test the abort and leftover-route cases
- **T37.7.4** Run the k3d scenario with the plugin feature turned off and self-heal on

**Verification:** helm-unittest; k3d run with the plugin feature off and with self-heal on

**Depends on:** S37.1, S7.2, S7.8

**Traces:** FR-94

### S37.8 Shadow path for the `api` host (tunnel hostname and gateway guard)

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** yes (the Pulumi plan for the shadow hostname record is reviewed and approved by a human)

As an SRE, I want a defined shadow path for services behind `api.<domain>`, where the public host is cached and proxied by Cloudflare and the edge route cannot rely on a header for the gateway's own canary: a proxied tunnel hostname `shadow-api.<domain>` with cache bypass and the token guard for the gateway's own canary, and a guard in api-gateway-service (not the edge) that validates the shadow token with the same two accepted values and routes a shadow request to the canary Service of the upstream service, so that backends and the gateway get the same shadow steps as the edge-routed frontends.

**Acceptance criteria:**

- **Given** the shadow host as a proxied tunnel hostname (Cloudflare Universal SSL, cache bypass, no HTTP-01), **When** a request with a valid token arrives, **Then** the edge routes it to the canary Service of api-gateway-service and nothing else, and its guard validates the token
- **Given** a shadow request to `api.<domain>` with a valid token, **When** api-gateway-service receives it, **Then** the gateway validates the token with the same two values, removes the token header and routes the request to the canary Service of the upstream service named by the route
- **Given** a request with an invalid token on either host while a canary exists, **When** it arrives, **Then** it is rejected with 403 and never reaches a canary, and a request without the shadow header is served by the stable revision like any user request with its `x-vilna-*` headers removed
- **Given** the record or the gateway rule missing, **When** the chart of a service renders its shadow step, **Then** the schema test fails instead of skipping the step
- **Given** a shadow response on `shadow-api.<domain>`, **When** it is returned, **Then** it carries `Cache-Control: no-store`

**Tasks:**

- **T37.8.1** Add the proxied tunnel hostname and its cache-bypass rule through the Pulumi lane (human-run plan)
- **T37.8.2** Add the edge route for the shadow host
- **T37.8.3** Write the gateway contract (token validation, canary routing) handed to the api-gateway-service bundle
- **T37.8.4** Test with a two-revision gateway and a two-revision upstream service

**Verification:** Pulumi preview; k3d run with two revisions of each

**Depends on:** S37.5, S37.7, S3.7, S3.10

**Traces:** FR-94, FR-95

### S37.9 Optional GET-only mirroring for static frontends (capability check)

**Repository:** `bootstrap-infrastructure` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As an SRE, I want a capability check of Gateway API `RequestMirror` and the plugin's `setMirrorRoute` for the idempotent GET traffic of crm and website static assets, so that the canary 5xx ratio under mirrored real traffic can be an extra shadow signal before any user weight, while the rejection of mirroring for services stays in force.

**Acceptance criteria:**

- **Given** the check passes, **When** a canary of crm or website runs, **Then** idempotent GET requests to the static allow-list are mirrored to the canary, the mirrored responses are discarded and the canary 5xx ratio is an extra analysis metric
- **Given** a POST, PUT, PATCH or DELETE request, or a GET outside the allow-list, **When** mirroring is on, **Then** it is never mirrored
- **Given** a chart of a service, **When** it enables mirroring, **Then** the schema rejects it
- **Given** the check fails, **When** the record is written, **Then** mirroring stays off and no gap is recorded, because the header-route shadow tests stay

**Tasks:**

- **T37.9.1** Test `RequestMirror` and `setMirrorRoute` on the crm chart in k3d
- **T37.9.2** Add the path allow-list and the method filter
- **T37.9.3** Add the optional canary 5xx metric to the analysis
- **T37.9.4** Record the result, pass or fail

**Verification:** k3d run; schema test

**Depends on:** S37.1, S37.6, S18.4, S19.5

**Traces:** FR-96

### S37.10 Experiment flags: schema, metadata and `flags-lint` rules

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a team lead, I want multi-variant flags marked `experiment: true` to carry their metadata in git (owner, hypothesis, metrics, guardrail queries, kill condition, control variant, start date and maximum duration; the end date is derived from them) and `flags-lint` to check it, so that every experiment is reviewable, bounded and killable.

**Acceptance criteria:**

- **Given** an experiment flag with all metadata, **When** `flags-lint` runs, **Then** it passes
- **Given** an experiment flag with a missing field, a missing maximum duration, a derived end date in the past, or a default variation that is not its control variant, **When** `flags-lint` runs, **Then** it fails and names the field, except that a change in the kill shape of FR-45 (default control; non-control percentages 0; rules serving a non-control variation set to control except a
  named test-only QA rule; rollout steps removed; nothing else touched) passes even when the end date is past
- **Given** an experiment whose non-control variants together exceed 5 percent and no signed availability record (S36.44), **When** `flags-lint` runs, **Then** it fails, as it does for a ladder step above 5 percent
- **Given** an exposure ladder flag that has no experiment marker, **When** `flags-lint` runs, **Then** the ladder rules of S9.10 apply unchanged

**Tasks:**

- **T37.10.1** Define the metadata schema
- **T37.10.2** Extend `flags-lint` with the experiment rules
- **T37.10.3** Add the experiment pull request template
- **T37.10.4** Write the unit tests per rule

**Verification:** Lint unit tests; k3d test with the relay

**Depends on:** S9.6, S9.10

**Traces:** FR-97, FR-53, FR-75

### S37.11 Evaluation-event exporter to `flags.evaluations.v1`

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an analyst, I want the relay proxy's data exporter in its production configuration, shipping evaluation events to the Kafka topic `flags.evaluations.v1` with a schema, ACLs and retention, so that A/B analysis has its data.

**Acceptance criteria:**

- **Given** an evaluation of an experiment flag, **When** the exporter flushes, **Then** one event with flag key, variant, the hashed targeting key, time, environment and the `forced` field of the evaluation context lands on the topic
- **Given** Kafka unavailable, **When** evaluations occur, **Then** evaluation still works, the exporter retries without blocking, and when its buffer bound is reached it drops the oldest events and counts them
- **Given** an evaluation in an OpenFeature provider, **When** the evaluation context is built, **Then** the SDK hashes the targeting key (salted per experiment) before it leaves the client, so neither the relay nor the event ever holds a raw user identifier, and `forced` is a field of the evaluation context set by the validated variant header, not a transform in the exporter
- **Given** the topic, **When** its ACLs are listed, **Then** only the relay may write and only the analysis job may read

**Tasks:**

- **T37.11.1** Configure the exporter and add the topic to `kafka-provision`
- **T37.11.2** Define the event schema and the ACLs, and the hashing of the targeting key in the SDK evaluation context
- **T37.11.3** Add the buffer bound and the drop counter
- **T37.11.4** Test with a broker outage

**Verification:** k3d run with Kafka; broker outage test

**Depends on:** S28.4, S9.6, S5.3

**Traces:** FR-97

### S37.12 A/B analysis job

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As a team lead, I want a small Rust job (a CronJob in the `flags` namespace) that reads the evaluation events and the exposed-cohort metrics, reports per-variant results and evaluates each experiment's guardrail queries and kill condition from its metadata, so that an experiment ends itself when it harms users and gives a result when it ends.

**Acceptance criteria:**

- **Given** a running experiment with a variant that breaches its guardrail, **When** the job runs, **Then** it calls the kill path of S37.13 with the experiment key and a reason, and records the breach in its result
- **Given** an experiment past its maximum duration, **When** the job runs, **Then** it ends the experiment through the kill path and posts the result to the experiment's issue
- **Given** no data or too few evaluations, **When** the job runs, **Then** the result is inconclusive and the job never kills or declares a winner on no data
- **Given** the job down for a day, **When** it returns, **Then** it catches up from the topic offsets and does not kill twice (the kill is idempotent)

**Tasks:**

- **T37.12.1** Write the guardrail and kill-condition evaluator in Rust
- **T37.12.2** Write the per-variant summary and the result publishing
- **T37.12.3** Add the CronJob and its metrics
- **T37.12.4** Test the four cases and add the licence and language-policy entries

**Verification:** cargo test; k3d run with a seeded breach

**Depends on:** S37.10, S37.11, S37.13, S9.2

**Traces:** FR-97

### S37.13 `flag-kill.yml` and the kill drill

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 5 days · **Human-only:** no

As an SRE, I want a workflow `flag-kill.yml` (`workflow_dispatch` with the experiment key, the environment and a reason), that runs in bootstrap-infrastructure (the repository whose protected environment holds the org App key; a reusable workflow called from a service repository cannot read another repository's environment secrets), started by the App `vilna-dispatch` (for alert-bridge and the A/B job), through the hook workflow of `qa-hooks` (for QA agents; it runs in `hook-relay` as `vilna-hook-relay`) or by maintainers, that opens a `flag-kill` PR with the org App token, putting the experiment into the kill shape (default = control variant; every non-control percentage = 0; every targeting rule that serves a non-control variation set to control, except an explicitly named forced-variant QA rule that exists in test only; every `scheduledRollout` or `progressiveRollout` step of that flag removed) (or disabling a ladder flag), in the repository that owns the flag file, and merges it after `flags-lint` (ruleset B of S8.3 lets the org App skip the review, and the shape check of ruleset A allows only the kill and release PR shapes), with the relay proxy polling at most every 30 seconds and a drill that measures dispatch to control served, so that an experiment is killed within 2 minutes and the kill is auditable in git. A kill puts the experiment into the kill shape (the default alone changes nothing for an active experiment, because its non-control share comes from percentages, targeting rules and rollout steps), and does not disable the flag, because a disabled flag serves the code default and not the control variant. The first job is the `triggering_actor` guard of S37.2.

**Acceptance criteria:**

- **Given** a dispatch with an active experiment key, an environment and a reason, **When** the workflow runs, **Then** it opens a PR that changes only `deploy/flags/<env>.yaml` and only puts that experiment into the kill shape of FR-45 (default control, non-control percentages 0, non-control rules set to control except a named test-only QA rule, rollout steps removed), and the App
  merges it after `flags-lint`
- **Given** an experiment past its maximum duration (end date in the past), **When** the kill PR runs `flags-lint`, **Then** the kill shape passes the end-date rule and any other change to that flag still fails it
- **Given** a cohort matched by a targeting rule that served a non-control variation, **When** the kill PR is merged and the relay refreshes, **Then** that cohort receives the control variant
- **Given** a flag with a scheduled or progressive rollout step, **When** the kill PR is merged, **Then** no step remains that could raise a non-control share later
- **Given** the kill PR merged, **When** the relay refreshes, **Then** every evaluation serves the control variant and the non-control share is 0
- **Given** the drill in test, **When** 10 dispatches run, **Then** the relay serves the control variant within 120 seconds of each dispatch, and the maximum and the median are reported
- **Given** a key that is not an active experiment, a missing reason, or a change that would enable a flag or touch another file, **When** the workflow runs, **Then** it fails and opens nothing
- **Given** `flags-lint` failing on the kill PR, **When** the App cannot merge, **Then** the workflow notifies the maintainers through Slack and an issue, the kill stays listed as pending, and a maintainer merges by hand
- **Given** the same key dispatched twice, **When** the second run starts, **Then** it finds the open or merged kill and exits successfully
- **Given** a caller that is not on the allowlist of the guard (the `vilna-dispatch` bot, which is the identity of alert-bridge and the A/B job, the `vilna-hook-relay` bot of the hook workflows, and the maintainers), **When** it dispatches, **Then** the workflow refuses and does nothing, and no pull request opens

**Tasks:**

- **T37.13.1** Write the workflow and the PR generator (Python helper with 100 percent branch coverage)
- **T37.13.2** Set the relay poll interval to at most 30 seconds (polling only) and extend the auto-merge rule of FR-45 to this PR shape (the kill shape of FR-45, or a flag disabled, in `deploy/flags/<env>.yaml`)
- **T37.13.3** Write the drill job and its report
- **T37.13.4** Add the failure notices
- **T37.13.6** Wire alert-bridge (S9.7) to dispatch the workflow with `vilna-dispatch` and test the dispatch end to end, including that the kill PR is opened
- **T37.13.5** Write the workflow tests, including the guard

**Verification:** Workflow tests; timed drill in test (10 runs); poll-budget check against the GitHub API limits

**Depends on:** S9.7, S9.6, S8.3, S37.2, S37.10

**Traces:** FR-98, NFR-36, FR-45, FR-53

### S37.14 Version-level A/B for the frontends (cookie-keyed canary route)

**Dropped by the owner on 2026-12-27** ([decision](owner-decisions.md#dropped-stories)).

**Repository:** `bootstrap-infrastructure` · **Phase:** P4 · **Size:** 2 days · **Human-only:** no

As a frontend maintainer, I want an optional version-level A/B for crm and website, built as a canary header route that matches the bucketing cookie `vilna_ab_bucket` (assigned by the edge or by the site, one value per visitor for the run) and a guardrail analysis that compares the stable and the canary revision by the `pod-template-hash` labels of their pods (no Experiment step), so that a whole-site version can be tested against the current one and rolled back. Version-level A/B is stable versus canary.

**Acceptance criteria:**

- **Given** the canary of a new version against the stable version, **When** the run starts, **Then** a visitor whose `vilna_ab_bucket` is in the canary buckets is routed to the canary by the header route and every other visitor to the stable revision, and the analysis reads the metrics of both
- **Given** a visitor without the cookie, **When** the first response is sent, **Then** the edge or the site assigns the bucket cookie, and the same visitor keeps the same bucket for the whole run
- **Given** a guardrail breach, **When** the analysis fails, **Then** the canary buckets are removed from the route, all traffic returns to the stable version and the end is recorded in the experiment's issue
- **Given** the maximum duration, **When** it passes, **Then** the run ends by itself
- **Given** a frontend behind Cloudflare, **When** the A/B runs, **Then** the Cloudflare cache rule forwards `vilna_ab_bucket` and includes it in the cache key for HTML, or does not cache HTML, matching the rule of S37.6, so a visitor never receives the other version's cached page
- **Given** the capability record of S37.1 saying that the cookie match is unsupported, **When** this story is reached, **Then** it closes as not applicable and flag-level experiments remain

**Tasks:**

- **T37.14.1** Test the cookie header route with the plugin
- **T37.14.2** Write the bucketing rule (edge or site) and the route template in `vilna-service`
- **T37.14.3** Add the guardrail analysis (stable against canary by `pod-template-hash`) and the automatic end
- **T37.14.5** Forward `vilna_ab_bucket` and put it in the Cloudflare cache key for HTML, or do not cache HTML
- **T37.14.4** Rehearse a breach in test

**Verification:** k3d run; test-cluster rehearsal

**Depends on:** S37.1, S37.6, S37.10, S18.4, S19.5

**Traces:** FR-97

### S37.15 QA-agent access: tokens per holder and least rights

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As a security owner, I want the `qa-agents` environment of `qa-hooks` to hold the QA tokens for test and prod (its own shadow and synthetic tokens of S37.5, never the verify token), its traffic to be on the rate-limit allowlist by synthetic token and not by IP, and a test to prove that the QA-agent App can dispatch only the hook workflows for `qa-finding.yml` and `flag-kill.yml`, so that QA agents can test and report but never promote or roll back. `deployed-verify.yml` is dispatched by the verify plugin through `vilna-dispatch`, not by QA agents.

**Acceptance criteria:**

- **Given** a request with `x-vilna-synthetic: <synthetic token>` and a valid token, **When** it exceeds the per-IP rate limit or hits the IP-reputation block, **Then** it is not limited or blocked, because it is matched by the separate presence-matched synthetic route on the stable path, which carries the guard and no rate limit, and the edge sets the label `synthetic="qa-agent"`; the same request without a valid token is answered 403 by the guard; no exemption is ever made by address, because GitHub-hosted runners share cloud IP ranges
- **Given** the QA-agent identity, **When** it tries to dispatch `promote.yml` or `service-rollback.yml`, to dispatch anything on a service repository, or to push `deploy/prod`, **Then** it has no installation there and the call is denied; and when the dispatch App is made to dispatch `promote.yml` or `service-rollback.yml`, the guard job refuses and the workflow does nothing
- **Given** the QA-agent identity, **When** it dispatches the hook workflows of `qa-hooks`, **Then** only `qa-finding.yml` and `flag-kill.yml` can be reached, they run in `hook-relay` as `vilna-hook-relay` and act only through their allow-listed paths, and a dispatch on a ref other than `main` gets no secret
- **Given** a QA request that triggers a WAF rule, **When** it reaches the edge, **Then** it is blocked and logged like any request, because the allowlist covers only the rate limit
- **Given** the secrets of `qa-agents`, **When** they are listed, **Then** they hold only the QA shadow and synthetic tokens and the synthetic account slots, and nothing from AWS or the cluster
- **Given** the QA tokens, **When** one is revoked, **Then** the verify token still works and the revoked one is refused (S37.5)

**Tasks:**

- **T37.15.1** Fill the environment slots with the QA tokens
- **T37.15.2** Add the rate-limit allowlist by synthetic token to the edge policy of S36.8
- **T37.15.3** Write the least-rights test, including the guard refusal
- **T37.15.4** Add the identity to the runbook index
- **T37.15.5** Check that no exemption rule names an address

**Verification:** k3d rate-limit test; permission test

**Depends on:** S37.2, S37.5, S36.8

**Traces:** FR-99, NFR-37

### S37.16 Synthetic traffic exclusion

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want traffic that carries `x-vilna-synthetic: <synthetic token>` with a valid synthetic token (the edge then sets the label `synthetic="qa-agent"`) to be excluded from analytics, SLO error budgets and paging and counted in its own series, so that QA runs never page people or spend error budget and stay visible. For pages, the test harness or browser context sets the first-party cookie `vilna_synthetic=qa-agent`; under that cookie the site loads no analytics and tags Sentry events as synthetic. The edge never exempts a request on the cookie alone: an exemption needs the validated synthetic token. Synthetic traffic without the shadow header reaches the stable revision through a separate presence-matched route on the stable path that carries the guard and no rate limit.

**Acceptance criteria:**

- **Given** synthetic requests that fail with 5xx, **When** the burn-rate rules evaluate, **Then** no page fires, the error budget does not move and the series `synthetic="qa-agent"` shows the errors
- **Given** the same header with an invalid token, **When** the request reaches the synthetic route, **Then** the guard answers 403 and the request is never counted as synthetic, so bad traffic cannot be hidden by a label; the header is never honoured on any other route
- **Given** the cookie `vilna_synthetic=qa-agent` without a valid synthetic token, **When** the request reaches the edge, **Then** it counts as user traffic and gets no exemption
- **Given** a canary analysis, **When** shadow traffic hits the canary, **Then** the canary metrics still include it, because it is the traffic that tests the canary
- **Given** a frontend page loaded under the synthetic cookie, **When** `deployed-verify.yml` captures the network, **Then** no analytics request is sent and Sentry events carry the synthetic tag, and a page that sends an analytics request fails the check
- **Given** a QA or verification harness, **When** it sends the synthetic or shadow header, **Then** it sends it only to the hosts of the service under test and to the relay (host-scoped injection; the relay is on the org's own flags host and therefore an own host), and a third-party request with the header fails the run

**Tasks:**

- **T37.16.1** Label synthetic traffic at the edge (metric label and log field)
- **T37.16.2** Exclude it from the SLO recording rules and from the Alertmanager routes
- **T37.16.3** Add the own-series panel to the Perses dashboards
- **T37.16.4** Add the analytics and Sentry conformance check for the synthetic cookie to `deployed-verify.yml`
- **T37.16.5** Test the header-without-token and the cookie-without-token cases
- **T37.16.6** Hand the cookie contract to the website and crm bundles (follow-up table)

**Verification:** k3d run with synthetic 5xx; recording-rule unit tests; Playwright network capture

**Depends on:** S37.3, S37.5, S37.15, S9.2, S36.10, S36.18

**Traces:** FR-99

### S37.17 Synthetic tenants and the test that refuses non-synthetic writes

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 4 days · **Human-only:** yes (a human creates the read-only synthetic accounts in prod)

As a security owner, I want every backend to have a synthetic tenant, a gateway policy that refuses any write carrying the QA-agent token to a non-synthetic tenant, and a test that proves the refusal in test and in prod, so that QA agents cannot change real data.

**Acceptance criteria:**

- **Given** a write with a valid QA token to the synthetic tenant, **When** it reaches the service, **Then** it succeeds in test and in prod
- **Given** a write with the QA token to any other tenant, **When** it reaches the gateway, **Then** it is refused with 403 and logged, in test and in prod
- **Given** the prod run of the refusal test, **When** it runs, **Then** it sends only a request that cannot change data even if the guard fails (a delete of a non-existent id on a non-synthetic tenant), and a result other than 403 fails the test
- **Given** a service without a synthetic tenant, **When** profile `prod` of `deployed-verify.yml` runs, **Then** its API e2e specs are skipped and the service is listed as untested, never as passing
- **Given** a read-only synthetic account in prod, **When** it attempts a write, **Then** its role refuses it

**Tasks:**

- **T37.17.1** Define the synthetic tenant contract for services and hand the gateway policy to the api-gateway-service bundle
- **T37.17.2** Create the read-only synthetic accounts in prod (human step)
- **T37.17.3** Write the write-refusal conformance test
- **T37.17.4** Wire the test and the untested-service report into profile `prod`

**Verification:** Conformance test in test and prod; report check

**Depends on:** S37.3, S37.15, S16.14, S14.14

**Traces:** FR-102, FR-99

### S37.18 `experiments.json` registry and the forced-variant header

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an author of QA agents (the team-lead plugin), I want a generated `experiments.json` that lists every active experiment with its variants, owner repository, environment and shadow routing, and a forced-variant header `x-vilna-variant: <experiment>=<variant>` that the gateway in front of the relay validates with a valid token of class shadow (and strips otherwise) and that a relay extension or a targeting rule maps into the evaluation context, so that each variant can be tested directly. The GO Feature Flag relay does not map request headers into the context and does not check tokens, so this mechanism is part of the story (OQ-VARIANT).

**Acceptance criteria:**

- **Given** active experiment flags in the flag files, **When** the registry job runs, **Then** `experiments.json` lists each with key, variants, control, maximum duration and derived end date, owner repository and the header that forces each variant, and omits flags that are not experiments or have ended
- **Given** a request with `x-vilna-variant: <experiment>=<variant>` and a valid token, **When** the service evaluates the flag, **Then** the forced variant is served, the evaluation context carries `forced: true`, and the evaluation event is excluded from the A/B analysis
- **Given** the same header with no or a wrong token, **When** it reaches the edge or the gateway, **Then** it is removed and the normal variant is served
- **Given** a merged flag change, **When** the job runs, **Then** the registry is regenerated within 5 minutes of the merge
- **Given** a malformed flag file, **When** the job runs, **Then** it fails, keeps the last good registry and raises an alert
- **Given** the relay extension is not available, **When** the story is reached, **Then** the fallback is per-variant targeting on a `qa-agents` session key, in test only, and prod has no forced variant until the open question OQ-VARIANT is answered

**Tasks:**

- **T37.18.1** Write the registry generator (Python helper with 100 percent branch coverage) and the schema of `experiments.json`
- **T37.18.2** Add the workflow `experiments-registry.yml` that publishes the file as a rolling release asset
- **T37.18.3** Define the forced-variant evaluation-context contract for the OpenFeature providers
- **T37.18.4** Set `forced` in the evaluation context and pass it through the exporter as metadata
- **T37.18.5** Write the tests
- **T37.18.6** Map the validated header into the evaluation context (relay extension or targeting rule) and record the fallback

**Verification:** Generator unit tests; k3d forced-variant test

**Depends on:** S37.5, S37.10, S37.11

**Traces:** FR-100

### S37.19 Reusable `qa-finding.yml`

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an author of QA agents (the team-lead plugin), I want a reusable workflow `qa-finding.yml` (dispatched through the hook workflow of `qa-hooks`, which runs in `hook-relay` as `vilna-hook-relay`; no org App key is involved) through which the `vilna-hook-relay` identity, with issues write on the allow-listed target repositories, opens a GitHub issue with the labels `qa-agent` and `bug`, a fingerprint for deduplication (one open issue per fingerprint), evidence links, the experiment key, the environment, the image digest and a reproduction, and optionally links the `flag-kill` PR, so that every finding is one trackable issue that the ordinary SDLC flow of the team-lead plugin can fix.

**Acceptance criteria:**

- **Given** a finding with a new fingerprint, **When** it is dispatched, **Then** one issue opens in the owning repository with the labels, the evidence, the key, the environment, the digest and the reproduction
- **Given** a finding with the fingerprint of an open issue, **When** it is dispatched, **Then** no issue opens and the open one gets a comment with the new evidence
- **Given** a finding whose fingerprint matches a closed issue, **When** it is dispatched, **Then** a new issue opens and links the closed one as a regression
- **Given** a dispatch by an identity other than the `vilna-hook-relay` bot (the guard allowlist, with the maintainers), or for a repository that is not on the allow-list of owning repositories, **When** the workflow runs, **Then** it refuses and does nothing
- **Given** a payload missing the environment, the digest or the reproduction, **When** it is dispatched, **Then** the workflow fails and opens nothing
- **Given** a payload with text that looks like a token or a command, **When** the issue body is built, **Then** the text is written as data, never executed, and token patterns are redacted

**Tasks:**

- **T37.19.1** Define the payload schema and the fingerprint rule
- **T37.19.2** Write the workflow and the deduplication lookup
- **T37.19.3** Add the redaction of token patterns
- **T37.19.4** Write the tests with fixture repositories

**Verification:** Workflow tests with fixture repositories; deduplication tests

**Depends on:** S37.2

**Traces:** FR-101

### S37.20 Runner minutes measurement (free, no ledger line)

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 2 days · **Human-only:** no

As a product owner, I want the GitHub-hosted runner minutes of deployed verification, nightly suites and pull request checks measured per repository as information, so that a change in the free plan or in repository visibility is noticed (the minutes are free on the public repositories, owner decision of 2026-12-12).

**Acceptance criteria:**

- **Given** a month of runs, **When** the report runs, **Then** it lists minutes per repository and per workflow and states that the cost is $0 on public repositories
- **Given** a repository that becomes private, **When** the check runs, **Then** an alert issue opens because the free minutes no longer apply
- **Given** a report, **When** it is read, **Then** it carries no cap and blocks no run (OQ-RUNNER is closed)
- **Given** a repository without usage data, **When** the report runs, **Then** it is listed as unmeasured and never as zero

**Tasks:**

- **T37.20.1** Write the usage collector (Python helper with 100 percent branch coverage)
- **T37.20.2** Add the information section to the cost report of S36.39 (no ledger line)
- **T37.20.3** Add the visibility alert
- **T37.20.4** Record the owner decision in the report

**Verification:** Collector unit tests; report on a sample month

**Depends on:** S37.3, S36.39, S30.6

**Traces:** NFR-38, NFR-23

### S37.21 Rehearsal of the shadow canary and the QA hooks

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** yes (the rehearsal on real prod is approved by a human)

As a product owner, I want one rehearsal in test and in prod (prod has no users in P2) that proves a bad build fails the shadow analysis and rolls back by itself, that GitHub being unreachable pauses the Rollout and never promotes, and that a stub client with the `qa-agents` rights can force a variant, dispatch `flag-kill.yml` and open a finding but cannot promote or roll back, so that the hooks work before any user exists.

**Acceptance criteria:**

- **Given** a bad build, **When** the shadow step runs in test and in prod, **Then** the Rollout aborts before any user weight and `deploy/*` is failure
- **Given** GitHub blocked by a network policy, **When** the analysis runs, **Then** the Rollout pauses as Inconclusive and is not promoted
- **Given** the stub client, **When** it forces a variant, dispatches the kill and opens a finding, **Then** the flag serves control within 2 minutes and one issue exists with the right labels, all through the hook workflows of `qa-hooks` and the identity `vilna-qa`
- **Given** the same client, **When** it tries to dispatch `promote.yml` or `service-rollback.yml`, **Then** it has no installation on the service repository and is denied, and the dispatch App is refused by the guard job, which does nothing
- **Given** the evidence, **When** the P2 exit record is prepared, **Then** it links the run URLs and the timings
- **Given** a bad build in the prod rehearsal, **When** the shadow step fails, **Then** `deploy/prod` is reset by the `service-rollback.yml` path, `deploy/prod=failure` is set on the commit, a `hold-prod` issue opens and the next scheduled promotion does not re-promote it (FR-47)
- **Given** a client-sent internal header or a shadow header without a valid token, **When** it reaches the canary host, **Then** it never reaches the canary Service
- **Given** a frontend behind Cloudflare in the prod rehearsal, **When** the shadow step runs, **Then** no shadow response is cached (`Cache-Control: no-store`) and no user receives one
- **Given** two Rollouts verified at the same time in test, **When** both shadow analyses run, **Then** each reads only its own run
- **Given** Argo CD self-heal on, **When** the canary runs, **Then** the managed route rules are not reverted

**Tasks:**

- **T37.21.1** Write the stub client as a script that uses only the documented hooks and holds no agent logic
- **T37.21.2** Run the bad-build and the outage cases in test and in prod
- **T37.21.3** Run the hook cases, the Cloudflare cache case, the concurrent-rollouts case and the self-heal case
- **T37.21.4** Record the evidence for S0.10

**Verification:** Rehearsal record with run URLs and timings

**Depends on:** S37.6, S37.8, S37.12, S37.13, S37.16, S37.18, S37.19, S16.14

**Traces:** FR-94, FR-98, FR-99, FR-101

### S37.22 Adoption follow-up record and the frontend expectation

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 1 day · **Human-only:** no

As a platform maintainer, I want the cross-repo follow-up table of section 10.5 of the strategy turned into one tracking issue per repository, opened one at a time, and the org-level expectation for the frontends (SSG, one routing source, pre-compressed assets, caching, HTTP/3, critical-path budget, raise-only performance targets, real-user Web Vitals) recorded in the tracker, so that every service and frontend bundle adopts the principles.

**Acceptance criteria:**

- **Given** the follow-up table, **When** the issues are opened, **Then** there is one per repository (website, crm, user-service, core-service, api-gateway-service, notification-service, rust-service-template, php-service-template) and they are opened one at a time
- **Given** notification-service, **When** its issue is prepared, **Then** it is handed to the session that owns the repository through the S17.1 handshake and is not written by this story
- **Given** a bundle that has not recorded the principles, **When** the P2 gate of S0.8 runs, **Then** the gate lists the bundle as missing
- **Given** the tracker, **When** it is read, **Then** it states that the logic of the QA agents belongs to the team-lead plugin and is out of scope here, and that the infrastructure provides only the hooks

**Tasks:**

- **T37.22.1** Open the tracking issues one at a time
- **T37.22.2** Hand the notification-service issue to its owning session
- **T37.22.3** Record the frontend expectation in the tracker
- **T37.22.4** Add the missing-bundle line to the gate of S0.8

**Verification:** Issue list; gate output

**Depends on:** S0.8, S17.1

**Traces:** FR-103

## Epic E38: Hosting on Contabo: provider guards, Cloudflare path, R2 backups, rehearsal node and acceptance tests

**Goal:** Deliver what the hosting decision of 2026-12-12 adds to the stories of E1, E2, E3, E5, E29 and E30: the Contabo provider spike and guards, the account set-up, the Cloudflare Tunnel and Access path, the R2 backup layout, the shared-cluster isolation, the HA data-tier failure tests, the rehearsal cluster and its weekly restore drill, the site-loss runbook, the first-week acceptance tests that gate the 12-month term, capacity telemetry and the replacement table of the earlier AWS design (ADR-41 to ADR-46).

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1 (stories in P0, P1, P2, P3)
- **Depends on:** E0, E1, E2, E3, E4, E5, E22, E27, E29, E30
- **GitHub issue:** `not yet opened - a maintainer opens it`
- **FR and NFR coverage:** FR-104 to FR-112, NFR-39 to NFR-42 (and FR-5, FR-15, FR-16, FR-20, FR-79, NFR-23, NFR-41 through the amended stories)
- **Stories:** 12 active (30 planned engineer-days)

### S38.1 Contabo provider spike and guards

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a platform maintainer, I want the Contabo Terraform-bridge provider (exact pin, 0.1.44 at planning time) tried against a scratch server so that each known issue (empty firewall CIDR panic, ignored `product_id` change, 422 on destroy, no cancellation reversal, cloud-init on default images only) is reproduced or ruled out and has a guard or a documented manual step, so that the Pulumi stacks of E1 do not depend on a surprise.

**Acceptance criteria:**

- **Given** the scratch server, **When** each issue is tried, **Then** the result and the guard are recorded in the spike record
- **Given** a provider version bump, **When** the pin guard runs, **Then** the change needs the spike record to be re-read and signed
- **Given** a change of the user data or the image id on a scratch server, **When** the preview and the apply run, **Then** the record states whether the provider replaces or reinstalls the server, and `ignoreChanges` on `userData` and `imageId` is confirmed or replaced by a guard

**Tasks:**

- **T38.1.1** Reproduce the five issues on a scratch server
- **T38.1.2** Write the pre-apply checks
- **T38.1.3** Record the wrapper-script fallback

**Verification:** Spike record; guard unit tests (100 percent branch coverage)

**Depends on:** S30.4

**Traces:** FR-104

### S38.2 Contabo, Cloudflare and R2 account set-up

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** yes (accounts, payment and credentials are created by a human)

As a product owner, I want the Contabo account with payment and API credentials, the Cloudflare account with a scoped token and the R2 enablement set up on a monthly term, so that the stacks of E1 can run and no 12-month term is bought before the acceptance tests.

**Acceptance criteria:**

- **Given** the accounts, **When** the credential review runs, **Then** each token has the scope of FR-5 and a recorded owner
- **Given** an order page offering the 12-month term, **When** the order is placed, **Then** the monthly term is chosen and the record says so

**Verification:** Credential review; order record

**Depends on:** S30.4

**Traces:** FR-104, FR-5, NFR-42

### S38.3 Cloudflare Tunnel, Access and the host-level admin tunnel

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 3 days · **Human-only:** no

As an SRE, I want cloudflared with 2 replicas on different nodes as the only ingress, Cloudflare Access (Zero Trust Free) over a host-level tunnel for `kubectl` and admin hostnames, and the Contabo VNC console documented as break-glass, so that no public port exists and administrators still reach the cluster (decided 2026-12-12, OQ-HOST-1).

**Acceptance criteria:**

- **Given** the tunnel, **When** one cloudflared replica is stopped, **Then** no request fails
- **Given** an admin hostname, **When** a user without an Access policy requests it, **Then** the request is denied
- **Given** the Access service unavailable, **When** the break-glass runbook is followed, **Then** the Contabo VNC console reaches a node

**Tasks:**

- **T38.3.1** Create the tunnel and the hostnames
- **T38.3.2** Write the Access policies
- **T38.3.3** Write and try the break-glass runbook

**Verification:** Failover test; Access policy test; break-glass drill

**Depends on:** S1.8, S3.1

**Traces:** FR-20, FR-107, NFR-13

### S38.4 R2 backup layout, tokens and alerts

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the R2 buckets of FR-108 (`backups-etcd`, `backups-pg`) with tokens per cluster and purpose, each scoped to one bucket, bucket lock on the locked copy, a lifecycle rule that only aborts incomplete multipart uploads (retention belongs to the plugin and to k3s) and alerts for a failed backup and for WAL archive lag, so that backups are separate from the nodes and a stolen
key cannot delete them.

**Acceptance criteria:**

- **Given** the etcd token, **When** it writes to or deletes from the `backups-pg` bucket, **Then** the request is denied, because the token is scoped to `backups-etcd` only
- **Given** a missing daily base backup, **When** the check runs, **Then** the alert fires
- **Given** Contabo snapshots, **When** the backup inventory runs, **Then** they are not counted as backups

**Verification:** Token scope tests; alert tests; lifecycle preview

**Depends on:** S1.5, S2.5

**Traces:** FR-108, FR-15

### S38.5 Shared-cluster isolation: quotas, priority and NetworkPolicy

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a ResourceQuota and LimitRange per environment, the PriorityClasses `vilna-test` and `vilna-prod`, a default-deny NetworkPolicy between test and prod namespaces and an off-peak window for load tests, so that test cannot hurt prod.

**Acceptance criteria:**

- **Given** a test pod that requests more than the quota, **When** it is admitted, **Then** it is rejected without evicting a prod pod
- **Given** a test pod, **When** it connects to a prod pod, **Then** the connection is denied (CI test)
- **Given** memory pressure on a node, **When** the scheduler evicts, **Then** test pods go first
- Amended by S4.4 (#422), 2026-12-20: **Given** the `tenancy` ResourceQuota of each service namespace (S4.4 caps only CPU and memory requests, memory limits, pods, LoadBalancer and NodePort Services), **When** S38.5 sizes it, **Then** it also adds `requests.storage`, `persistentvolumeclaims`, `requests.ephemeral-storage`/`limits.ephemeral-storage` and object-count limits (`count/configmaps`, `count/secrets`, `count/services`, `count/jobs.batch`) per env

**Verification:** Admission and NetworkPolicy tests in CI; k6 run in the off-peak window with prod probes (amended by S38.5 (#753), 2026-12-21: the k6 run is handed over to S9.9 (#476); Argo CD at `vilna-platform` is S38.5b (#809))

**Depends on:** S1.8, S4.10

**Traces:** FR-106, FR-29

### S38.6 HA data-tier failure tests

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the PostgreSQL primary, one Pooler replica, one Kafka broker and one Valkey primary stopped in turn under k6 load on the prod topology (the HA takeover tests), and each single data pod of test stopped in turn (single-instance recovery tests, because test has one instance of each and no standby or replica), so that the HA tier of ADR-45 is proved in prod and the recovery
times are measured in both.

**Acceptance criteria:**

- **Given** the prod topology and the PostgreSQL primary stopped, **When** a standby is promoted, **Then** no acknowledged write is lost and the service recovers within the target of NFR-39
- **Given** the prod topology and one Kafka broker stopped, **When** producers write with `acks=all` and min ISR 2, **Then** no acknowledged write is lost
- **Given** the test environment with single instances, **When** the PostgreSQL pod, the Kafka broker and the Valkey primary are stopped in turn, **Then** each restarts, no acknowledged PostgreSQL or Kafka write is lost (Valkey holds caches and history, so only its recovery time is recorded), the recovery time is recorded, and no takeover or ISR criterion is applied
- **Given** the prod topology and the Valkey primary stopped, **When** the replica takes over, **Then** the consumers reconnect and the one-shard history store is promoted by the script

**Verification:** Failure drill record; k6 report

**Depends on:** S2.2, S27.1

**Traces:** FR-109, NFR-39

### S38.7 Rehearsal cluster: same charts, upgrade-first order

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** no

As an SRE, I want the platform charts installed on the one-node rehearsal cluster on merge and on the main cluster two weeks later through `deploy/prod`, so that every cluster-wide change is tried on the rehearsal cluster first.

**Acceptance criteria:**

- **Given** a platform bump, **When** it merges, **Then** the rehearsal cluster syncs it and the main cluster does not
- **Given** a failed rehearsal sync, **When** the two-week gate is checked, **Then** the main cluster is blocked until the rehearsal passes, and an override needs a recorded reason
- **Given** the rehearsal cluster, **When** user traffic arrives, **Then** none does because the user records are inactive

**Verification:** Argo CD sync records; gate test

**Depends on:** S1.6, S1.8

**Traces:** FR-105, FR-9

### S38.8 Weekly restore drill on the rehearsal cluster

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 2 days · **Human-only:** no

As an SRE, I want the weekly schedule of the restore drill on the rehearsal cluster and its R2 wiring (a read-only token, the latest PostgreSQL backup from R2, the weekly copy of the backups to the rehearsal node disk of OQ-HOST-2) put in place, while S22.3 owns the drill itself (the CronJob and its row-count, checksum and smoke checks of FR-16, reporting to alert-bridge), so that backups are proven every week.

**Acceptance criteria:**

- **Given** a good backup, **When** the drill runs, **Then** the checks pass and the result is recorded
- **Given** a missing or corrupt backup, **When** the drill runs, **Then** an issue labelled `restore-drill` is opened and the agents are paged

**Verification:** Drill result; failed-drill alert test

**Depends on:** S38.4, S38.7, S22.3

**Traces:** FR-105, FR-16

### S38.9 Site-loss runbook and record-switch rehearsal

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** no

As an SRE, I want a runbook and a rehearsal that restore prod in reduced form onto the rehearsal node from R2 and switch the Cloudflare records to the rehearsal tunnel, so that the loss of the EU site has a measured recovery time and recovery point.

**Acceptance criteria:**

- **Given** the latest base backup and WAL on R2, **When** the restore runs on the rehearsal node, **Then** the counts and checksums pass and the elapsed time is recorded as the site-loss RTO (NFR-40)
- **Given** the recovery point, **When** it is read, **Then** the PostgreSQL loss is 5 minutes or less
- **Given** the switch records, **When** they are applied and reverted in test, **Then** no record is lost
- **Given** the rehearsal result, **When** it is recorded, **Then** the runbook of S29.8 is updated with the measured time and any missing step, and re-reviewed (the update belongs to this story, so S29.8 does not wait for it)

**Verification:** Timed rehearsal; record comparison

**Depends on:** S29.8, S38.7, S38.4

**Traces:** FR-112, NFR-40

### S38.10 First-week acceptance tests

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 4 days · **Human-only:** yes (a human runs the tests and signs the term decision)

As a product owner, I want `fio` and `pg_test_fsync` on each node, 3 days of CPU steal sampling, the k6 load tests against test, the node-loss drill and the full restore from R2 onto the rehearsal node, so that the 12-month term is bought only on measured evidence.

**Acceptance criteria:**

- **Given** the five tests, **When** each runs, **Then** the pass or fail and the numbers are recorded against the limits of strategy section 10.6
- **Given** a failed test, **When** the record is reviewed, **Then** the servers stay on the monthly term and a plan change is opened (a bigger plan, another region or another provider)
- **Given** all tests passed, **When** the owner signs, **Then** the term moves to 12 months and the ledger records it

**Tasks:**

- **T38.10.1** Run `fio` and `pg_test_fsync` on each node
- **T38.10.2** Sample CPU steal for 3 days
- **T38.10.3** Run the k6 profiles against test while prod probes run
- **T38.10.4** Run the node-loss drill together with S29.4
- **T38.10.5** Restore from R2 onto the rehearsal node and record the time

**Verification:** Test record; ledger entry

**Depends on:** S38.4, S38.6, S38.7, S1.7

**Traces:** FR-110, FR-79, NFR-39, NFR-40, NFR-42

### S38.11 Capacity telemetry and the grow-rule alert

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As an SRE, I want CPU steal, fsync latency and requests against capacity with one node assumed down on a dashboard, with alerts for steal above 5 to 10 percent and for the grow rule holding a week, so that growth is decided from data.

**Acceptance criteria:**

- **Given** steal above the threshold for 15 minutes, **When** vmalert evaluates, **Then** the alert fires
- **Given** requests above 60 percent of memory or 70 percent of CPU of two nodes for a week, **When** the weekly check runs, **Then** an issue is opened with the numbers
- **Given** a disk above 70 percent, **When** the check runs, **Then** the issue names the node

**Verification:** Alert tests; dashboard review

**Depends on:** S1.7, S4.9

**Traces:** FR-111, NFR-41

### S38.12 Replacement table check and ledger scenarios

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want a script that greps the charts, workflows and stacks for any AWS service or reference (EC2, EBS, Elastic IP, Route53, CloudFront, AWS WAF, ACM, SES, SQS, KMS, IAM) and checks each hit against the replacement table of strategy section 3.2, and the ledger script run for the three price scenarios,
so that nothing of the old design survives by accident and the cap holds.

**Acceptance criteria:**

- **Given** a chart, workflow or stack that names an AWS service, **When** the script runs, **Then** it fails unless the hit is in a superseded story or in history
- **Given** the ledger script, **When** it runs for the displayed price, the crossed-out price and $1.30 per euro, **Then** each total is at or under $125 including VAT

**Verification:** Script tests (100 percent branch coverage); ledger output

**Depends on:** S30.6, S3.1

**Traces:** FR-107, FR-79, NFR-42

## Epic E39: Greenfield build: one pipeline from empty Contabo and Cloudflare accounts to a serving cluster

**Goal:** Deliver what the owner input of 2026-12-12 adds: the AWS accounts are empty, so the Contabo servers and the k3s cluster are built automatically, as code, from empty accounts (ADR-47 to ADR-50).
The epic owns the human-steps runbook, the sweep of AWS references, the state home and its backup, the one pipeline with its approval gate, the GitHub secrets and variables, the sealing-key escrow, the idempotence gate, the destroy-and-recreate and disaster-rebuild drills, the holding page with the time to first serve, and the mail relay.
The stories name the IaC tool and the state home only through ADR-49, so a change of either edits that ADR and its mechanical consequences.

- **Owning repository:** `bootstrap-infrastructure`
- **Contributing repositories:** none
- **Phase:** P1 (stories in P0, P1, P2, P3)
- **Depends on:** E1, E3, E14, E22, E30, E36, E38 (interleaved with E1 and E3; see PA2)
- **GitHub issue:** `not yet opened - a maintainer opens it`
- **FR and NFR coverage:** FR-113 to FR-124, NFR-43 to NFR-46 (and FR-6, FR-23, FR-5, NFR-10, NFR-16 through the amended stories)
- **Stories:** 14 active (33 planned engineer-days)

### S39.1 Superseded-id register and AWS-reference sweep

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want a register of every story, risk, requirement and decision that the greenfield decision supersedes, and a sweep of the platform repositories, workflows, variables and secrets for AWS references, so that nothing of the old estate survives by accident and every id stays stable.

**Acceptance criteria:**

- **Given** the planning bundle, **When** the register script runs, **Then** it lists every id marked "superseded (greenfield, ADR-47)" and fails if an id was deleted or renumbered
- **Given** a platform repository, **When** the sweep runs, **Then** it lists each AWS reference with its file and classifies it as superseded, history or a defect
- **Given** an AWS reference classified as a defect, **When** the guard runs in CI, **Then** the pull request fails and names the file

**Tasks:**

- **T39.1.1** Write the register script (Python helper, 100 percent branch coverage)
- **T39.1.2** Write the sweep and the CI guard
- **T39.1.3** Attach the first report to the P0 exit record

**Verification:** Script tests; first sweep report attached

**Depends on:** none

**Traces:** FR-113, FR-6, FR-70, FR-71, FR-72, FR-121, NFR-45

### S39.2 Human-steps runbook and root credential minting

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** yes (accounts, payment, tokens and consent are human)

As a product owner, I want one runbook with the human steps H1 to H8 of strategy 10.7, each with an owner, a reason and a recorded date, and the root credentials (Cloudflare, Contabo, GitHub and the owner's personal Pulumi Cloud access token) minted into GitHub environment secrets, so that the pipeline has everything it cannot create for itself and nothing else needs a person.

**Acceptance criteria:**

- **Given** the runbook, **When** it is read, **Then** it lists exactly H1 to H8 once each with the person, the reason and the date
- **Given** a run that starts without the state token of H3, **When** the preflight runs, **Then** it stops with a message that names step H3 and creates nothing
- **Given** the environments `infra-main` and `infra-rehearsal`, **When** the secrets are listed, **Then** the main environment has a required reviewer and no secret is printed in a log

**Tasks:**

- **T39.2.1** Write the runbook from the table of strategy 10.7
- **T39.2.2** Mint the root credentials and the owner's state token into the environments
- **T39.2.3** Add the preflight message per missing step

**Verification:** Runbook review; preflight test with each credential removed in turn

**Depends on:** S38.2

**Traces:** FR-120, FR-5, NFR-16

### S39.3 Domain registrar plan and the name-server move

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 1 day · **Human-only:** yes (the owner moves the name servers by hand)

As a product owner, I want an owner and a date for moving the name servers of both `vilnacrm.com` and `vilnacrmtest.com` to Cloudflare by hand in the AWS Route53 Domains console, and a delegation gate in the pipeline, so that nothing resolves wrongly and the long propagation does not surprise the schedule.

**Acceptance criteria:**

- **Given** the first run, **When** the Cloudflare zone is created, **Then** the pipeline prints the two name servers and stops at the delegation gate until the zone is active
- **Given** a zone that is not active, **When** a later stage is requested, **Then** the run stops with the message of FR-123 and creates no Contabo resource
- **Given** a domain with a DS record at Route53 Domains, **When** the move is prepared, **Then** the DS record is removed before the name servers change, and Cloudflare DNSSEC is enabled and the new DS record added once the zone is active
- **Given** the P0 exit review, **When** the record is read, **Then** it names the owner and the date of the move and allows up to 48 hours for propagation

**Verification:** Gate test against a pending zone; P0 exit record

**Depends on:** S39.2

**Traces:** FR-123, FR-23, FR-120, NFR-46

### S39.4 Spike: the state home of ADR-49

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want a spike that proves the state home of ADR-49 from CI:
login with the owner's token, a preview and an apply of a scratch stack, an export, an age-encrypted export with `--show-secrets` and its import into a file backend with a passphrase secrets provider, and the free limits written down and checked, so that the one decision that every stack depends on is measured, not assumed.

**Acceptance criteria:**

- **Given** the token in the environment secrets, **When** CI logs in and applies a scratch stack, **Then** the stack is created and a second run shows zero changes
- **Given** only the R2 export of that stack and a custodian key, **When** the stack is imported into a file backend, **Then** `pulumi preview` shows no difference and every secret decrypts
- **Given** the free limits (secrets, workflow minutes, API calls), **When** the spike ends, **Then** each limit and the planned use are recorded, and a use above 50 percent of a limit is flagged
- **Given** a failed login or a hit limit, **When** the spike reports, **Then** the fallback backend of ADR-49 is named and the plan stops until the owner decides
- **Given** the personal token, **When** the spike ends, **Then** its expiry, its rotation and whether the free tier offers a scoped alternative are recorded

**Verification:** Spike record; scratch-stack runs in CI

**Depends on:** S39.2

**Traces:** FR-116, NFR-45

### S39.5 Spike: mail relay choice and outbound port check

**Repository:** `bootstrap-infrastructure` · **Phase:** P0 · **Milestone:** after M-WEB · **Size:** 2 days · **Human-only:** yes (a maintainer creates the relay account)

As a platform maintainer, I want the choice of the free-tier SMTP relay of ADR-50 verified (daily limit, DKIM and SPF support, API for the records) and an outbound port check from a scratch Contabo server, so that mail does not fail silently on a filtered port.

**Acceptance criteria:**

- **Given** the scratch server of S38.1, **When** a connection to the relay on the chosen port is tried, **Then** the result is recorded and a blocked port moves the choice to another port or relay
- **Given** the daily limit of the free plan, **When** it is compared with the expected volume, **Then** the margin is recorded and the fallback relay is named
- **Given** the relay account, **When** its key is stored, **Then** it is held in the environment secrets and never in the repository

**Verification:** Spike record with the port check output

**Depends on:** S38.1, S39.2

**Traces:** FR-122, NFR-16

### S39.6 State export, escrow bucket and the stage 0 login

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want the pipeline to log in to the state home as its first stage, a scheduled export of every stack (`pulumi stack export --show-secrets`, encrypted with age to the custodian key of H7) to the R2 bucket `pulumi-state-backup` at least daily, and the locked `key-escrow` bucket, so that the state is recoverable if the owner's account or token is lost.

**Acceptance criteria:**

- **Given** the scheduled workflow, **When** it runs, **Then** an export of each stack is written to R2 and the newest object is at most 24 hours old
- **Given** only the newest R2 export and a custodian key, **When** the monthly drill imports it into a file backend with a passphrase secrets provider, **Then** `pulumi preview` shows no difference and every secret decrypts
- **Given** an export that fails, **When** the workflow ends, **Then** an alert issue opens and the next run is not skipped silently
- **Given** the escrow bucket, **When** an object is deleted with the normal key, **Then** the deletion is refused by the lock

**Tasks:**

- **T39.6.1** Add the login stage and the export workflow
- **T39.6.2** Add the staleness alert
- **T39.6.3** Test the lock of the escrow bucket

**Verification:** Workflow run; staleness test with a seeded old export

**Depends on:** S39.4, S1.5, S1.4, S1.11

**Traces:** FR-116, FR-117, NFR-10, NFR-45

### S39.7 Pipeline workflow: stages, approval gate and outputs

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 5 days · **Human-only:** no · **Lane:** Pulumi single writer

As a platform maintainer, I want one workflow that takes empty accounts to the holding page in stages (preflight, Cloudflare, delegation gate, Contabo, cluster, GitHub, escrow, first serve) with a GitHub environment approval before the first paid apply, so that one run builds everything and nothing paid is created without consent.

**Acceptance criteria:**

- **Given** empty rehearsal accounts, the secrets of H1 to H3 and the name servers already moved by hand (H4; otherwise the run stops at the delegation gate of S39.3), **When** the workflow runs, **Then** it reaches the holding page without a console step and prints each stage and its duration
- **Given** the first run, **When** the Contabo stage is reached, **Then** it waits for the environment reviewer, and a rejection creates no server
- **Given** a stage that fails, **When** the workflow is run again, **Then** it continues from the failed stage without repeating a paid create (R67)
- **Given** the pipeline outputs, **When** they are read, **Then** they hold the server addresses, the tunnel id and the cluster endpoint, and no secret
- **Given** a crashed run that left a pending create, **When** the workflow starts again, **Then** it stops and names the orphan; a human imports the orphan server by name and the pipeline never clears it automatically
- **Given** the delegation gate and the approval passed, **When** a stage flag in the stack config turns the Contabo resources on, **Then** a later plain `up` shows zero differences
- Amended by the owner, 2026-12-23 ([decision](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805)): the proof from empty accounts to the holding page (the first criterion, T39.7.4 and the run on the rehearsal accounts) is moved to S39.11. The other criteria stay.

**Tasks:**

- **T39.7.1** Write the stage list and the shared preflight
- **T39.7.2** Add the approval gate and the stage summaries
- **T39.7.3** Add the outputs and the continue-from-stage path
- **T39.7.4** Run it on the rehearsal accounts

**Verification:** Run on the rehearsal accounts; failure injection per stage

**Depends on:** S1.1, S1.4, S39.3, S39.4, S39.6

**Traces:** FR-114, FR-120, FR-123, NFR-43, NFR-46

### S39.8 GitHub secrets and variables as code

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no · **Lane:** Pulumi single writer

As a platform maintainer, I want the repository and environment secrets and variables that later workflows need (cluster endpoints, tunnel ids, bucket names, tokens that can be minted) written by the pipeline, so that no workflow depends on a value that a person typed after the first run.

**Acceptance criteria:**

- **Given** a secret that cannot be minted (a root credential), **When** the stage runs, **Then** it is left alone and listed as a human step
- **Given** a secret value, **When** the logs are scanned, **Then** it appears nowhere
- **Given** the GitHub stacks of the time with AWS (`github-ci-bootstrap` and `governance`) and the old project in `pulumi/`, **When** the story closes, **Then** they are retired and not imported, and `pulumi/` holds only `clusters` and `state-backend`
- Amended by the owner, 2026-12-23 ([decision](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805)): the proof that a workflow of another repository reads a secret that the pipeline wrote is dropped, with the cross-repository run of the verification. The website does not need it. The other criteria stay.
- Amended by the owner, 2026-12-23 ([decision 10c](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-8010038738)): the old stacks are not imported with a zero diff. This gives up the proof of an empty preview. #898 removed the old project, and the test `test_pulumi_holds_only_the_two_live_projects` keeps it away.

**Verification:** Log scan; `tests/pulumi/test_project_structure.py`

**Depends on:** S39.7, S1.4, S3.7

**Traces:** FR-117, FR-121, NFR-16

### S39.9 Sealing-key escrow

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** yes (the custodian generates a key and commits the public half)

As a product owner, I want the sealing key of each cluster backed up as an age-encrypted object in the locked `key-escrow` bucket for the custodian, in addition to the offline copy and the stack secret of S1.9, so that a rebuilt cluster opens existing SealedSecrets even if the state home is lost.

**Acceptance criteria:**

- **Given** the sealing key, **When** the escrow stage runs, **Then** the object in R2 decrypts only with the custodian's private key and its fingerprint equals the offline copy
- **Given** a rebuilt cluster and the escrow copy, **When** an existing SealedSecret is applied, **Then** it unseals
- **Given** a key with the wrong fingerprint, **When** the escrow stage runs, **Then** it fails and writes nothing

**Verification:** Fingerprint comparison; unseal check after the rebuild of S39.11

**Depends on:** S1.9, S39.6, S39.7

**Traces:** FR-117, NFR-12

### S39.10 Idempotence gate and nightly drift check

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 2 days · **Human-only:** no

As a platform maintainer, I want a gate that runs the pipeline preview a second time on an unchanged repository and fails on any change, and a nightly drift check that never skips silently, so that a re-run is always safe.

**Acceptance criteria:**

- **Given** a finished run, **When** the preview runs again with no code change, **Then** it shows zero changes
- **Given** a provider that reorders a list, **When** the gate sees a change, **Then** it fails and names the resource
- **Given** a skipped nightly run, **When** the next run starts, **Then** an issue is opened for the gap

**Verification:** Gate run on the rehearsal stack; seeded-drift test

**Depends on:** S39.7, S39.8

**Traces:** FR-115, NFR-44

### S39.11 Destroy-and-recreate drill on the rehearsal node

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Size:** 3 days · **Human-only:** yes (a human approves the destroy and signs the record)

As an SRE, I want to reinstall the rehearsal server through the reinstall script and the Contabo API (no cancellation, `protect` stays), destroy and recreate every other unprotected resource of the rehearsal stack with the pipeline, and record the duration, so that the claim "everything comes from code" is proven on the cheap node before the main cluster is built.

**Acceptance criteria:**

- **Given** the rehearsal stack, **When** its server is reinstalled through the reinstall script and the Contabo API (no cancellation, `protect` stays), every other unprotected resource is destroyed and the pipeline runs again,
  **Then** the same healthy state returns (the one-node rehearsal cluster restarts as a new single-server cluster from the latest etcd snapshot or git) and a smoke test passes
- **Given** the recorded duration, **When** it is compared with NFR-43, **Then** a run over the planning value is raised to the owner
- **Given** the sealing key missing from the new node, **When** the recreate runs, **Then** it fails early and restores the key from the escrow
- **Given** empty rehearsal accounts, the secrets of H1 to H3 and the name servers already moved by hand (H4; otherwise the run stops at the delegation gate of S39.3), **When** the workflow of S39.7 runs, **Then** it reaches the holding page without a console step and prints each stage and its duration (moved from S39.7 on 2026-12-23, [decision](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805))

**Verification:** Drill record with timings; smoke test output

**Depends on:** S39.7, S39.9, S39.10, S1.6, S1.8

**Traces:** FR-118, NFR-43

### S39.12 Holding page and time-to-first-serve record

**Repository:** `bootstrap-infrastructure` · **Phase:** P1 · **Milestone:** M-WEB · **Size:** 2 days · **Human-only:** no

As a product owner, I want a holding page that serves every public host from
the end of P1, and a record of the time to first serve (the pipeline time, the
date of the website first serve, the date of the first API, the date of crm),
so that the downtime of the empty estate is short, visible and measured.

**Acceptance criteria:**

- **Given** the pipeline reaches the first serve, **When** the apex and `www` are requested, **Then** the holding page answers through the tunnel with a 200 and a stated purpose
- **Given** the record, **When** it is read, **Then** it holds the measured
  pipeline time and the planned dates of the website first serve (P2, the
  first service), the first API and crm (P4)
- **Given** a pipeline time above 2 hours, **When** the record is written, **Then** the gap is flagged against NFR-43

**Verification:** Probe of the holding page; record review

**Depends on:** S39.7, S3.7

**Traces:** FR-124, NFR-43

### S39.13 Disaster rebuild drill with an RTO of 4 hours

**Repository:** `bootstrap-infrastructure` · **Phase:** P2 · **Size:** 3 days · **Human-only:** yes (a human starts the drill and signs the record)

As an SRE, I want a drill that rebuilds the whole cluster from the code and the R2 backups after a simulated loss of the main stack (main is not touched), and measures the time to a restored PostgreSQL, a Kafka restarted empty and the sites serving, so that the loss of the whole estate has a stated recovery time.

**Acceptance criteria:**

- **Given** the code, the R2 backups and the escrow key, **When** the main design is rebuilt on the rehearsal node or a scratch stack after the simulated loss (main is not touched), **Then** the cluster starts as a new single-server cluster (no server survives, so the reinstall script does not join), PostgreSQL is restored to the latest recovery point and the sites serve within 4 hours
- **Given** a rebuild that exceeds 4 hours, **When** the record is reviewed, **Then** the step that cost the time is named and the owner decides on scope or a plan change
- **Given** the drill, **When** it ends, **Then** the runbook of S29.8 is updated with the measured times

**Verification:** Timed drill record

**Depends on:** S39.11, S1.13, S22.1

**Traces:** FR-119, NFR-43

### S39.14 Mail relay provisioning and domain authentication

**Repository:** `bootstrap-infrastructure` · **Phase:** P3 · **Size:** 3 days · **Human-only:** no · **Lane:** Pulumi single writer

As an SRE, I want the SMTP relay of ADR-50 provisioned with the SPF, DKIM and DMARC records created by the pipeline, the relay key sealed for the services, and an alert on the daily limit, so that user-service mail is delivered and authenticated without SES (this replaces S3.12).

**Acceptance criteria:**

- **Given** the pipeline, **When** it runs, **Then** the SPF, DKIM and DMARC records exist on Cloudflare and a test mail passes all three checks
- **Given** the sealed relay key, **When** user-service sends a mail in test, **Then** it is delivered
- **Given** 80 percent of the daily limit, **When** the check runs, **Then** an alert issue opens and the fallback relay of ADR-50 is named

**Verification:** Test mail with header check; seeded-limit alert test

**Depends on:** S39.5, S39.7, S14.5, S30.6, S36.24

**Traces:** FR-122, FR-6

## Sprint and Phase Sequencing Plan

Each phase table lists the stories by wave and by repository lane. A wave is the dependency depth of a story inside its phase, so wave 2 starts when the wave 1 stories it needs are merged. Waves describe order, not duration; the calendar window of a phase is the one of strategy section 8. A dagger marks a story of the Pulumi single-writer queue.
Superseded stories (greenfield, ADR-47) carry no work and are not listed.

Since 2026-12-12 (PA9) the tables list the M-WEB stories under their own
phase, and the M-WEB stories of P1 and P2 do not wait for the P1 exit or for
the stories of their phase outside M-WEB. The website first serve S19.6 is a
P2 story in the Pulumi lane and follows S39.8.

### P0 Decide (2 weeks)

Stories: 45; planned engineer-days: 92; critical path: 11 engineer-days.

| Wave | `bootstrap-infrastructure`                                   | `core-service` | `crm` | `user-service`      |
| ---- | ------------------------------------------------------------ | -------------- | ----- | ------------------- |
| 1    | S0.1, S0.2, S0.3, S24.1, S26.1, S28.1, S30.3, S30.4, S39.1   | -              | -     | S21.1               |
| 2    | S0.5, S25.1, S26.2, S26.5, S28.4, S30.6, S38.1, S38.2        | S21.4          | S28.3 | S21.2, S21.3, S28.2 |
| 3    | S0.6, S25.2, S25.3, S25.5, S26.3, S28.5, S30.5, S31.1, S39.2 | -              | -     | -                   |
| 4    | S25.4, S26.4, S31.2, S31.3, S39.3, S39.4, S39.5              | -              | -     | S21.5               |
| 5    | S0.7, S21.6, S25.6, S31.4                                    | -              | -     | -                   |
| 6    | S31.5                                                        | -              | -     | -                   |

Human-only stories in this phase: S0.2, S30.3, S30.4, S0.5, S26.5, S30.6,
S38.2, S0.6, S28.5, S39.2, S39.3, S39.5, S0.7, S21.6, S25.6, S31.5.

### P1 Clusters and platform (3 weeks)

Stories: 104; planned engineer-days: 226; critical path: 30 engineer-days.

| Wave | `bootstrap-infrastructure`                                                                                            | `rust-service-template` |
| ---- | --------------------------------------------------------------------------------------------------------------------- | ----------------------- |
| 1    | S0.8, S1.1†, S1.9, S4.1, S37.2                                                                                        | S12.0                   |
| 2    | S1.2†, S4.2, S4.7, S4.8, S5.2, S6.1, S7.1                                                                             | -                       |
| 3    | S1.3†, S1.10, S4.3, S4.4, S4.5, S4.6, S6.2, S6.5, S6.7, S7.2, S7.6, S7.9, S7.13, S24.2, S27.1, S36.31                 | -                       |
| 4    | S1.4†, S2.1, S4.9, S4.10, S4.11, S5.1, S5.3, S6.3, S6.4, S6.8, S7.3, S7.4, S7.5, S7.7, S7.8, S7.10, S9.1, S9.6, S27.2 | -                       |
| 5    | S1.5†, S2.2, S2.6, S3.1, S5.5, S7.11, S9.2, S9.3, S23.1, S27.3, S36.26, S37.1                                         | -                       |
| 6    | S1.8†, S2.3, S2.5, S3.2, S8.9, S9.12, S27.4, S27.5, S36.27, S38.6, S38.12                                             | -                       |
| 7    | S1.7†, S2.4, S2.7, S2.8, S3.10, S5.4, S5.6, S22.1, S22.2, S23.2, S29.1, S29.7, S36.9, S38.3, S38.4, S38.5             | -                       |
| 8    | S1.11†, S29.2, S29.3, S38.11                                                                                          | -                       |
| 9    | S29.4, S39.6†                                                                                                         | -                       |
| 10   | S39.7†                                                                                                                | -                       |
| 11   | S3.7†, S39.9                                                                                                          | -                       |
| 12   | S39.8†, S39.12                                                                                                        | -                       |
| 13   | S1.6†, S39.10                                                                                                         | -                       |
| 14   | S38.7, S39.11                                                                                                         | -                       |
| 15   | S38.10                                                                                                                | -                       |
| 16   | S0.9                                                                                                                  | -                       |

Human-only stories in this phase: S1.9, S37.2, S12.0, S1.10, S6.2, S2.6, S2.8,
S5.4, S22.1, S29.2, S29.4, S39.9, S39.11, S38.10, S0.9.

### P2 Pilot to prod (3 weeks)

Stories: 126; planned engineer-days: 335; critical path: 28 engineer-days.
These numbers and the table are the original plan. S36.33 and S36.41 were dropped on 2026-12-27.

| Wave | `bootstrap-infrastructure`                                                                                                                                                                                    | `api-gateway-service`      | `notification-service` | `rust-service-template`            | `website` |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- | ---------------------- | ---------------------------------- | --------- |
| 1    | S2.10, S6.6, S7.12, S8.1, S8.3, S9.4, S9.8, S9.9, S9.10, S10.1, S22.4, S23.3, S23.4, S23.6, S29.5, S36.7, S36.18, S36.30, S36.33, S36.38, S36.39, S36.40, S36.42, S36.43, S37.3, S37.5, S37.7, S37.11, S37.19 | S16.1, S16.2               | S17.1                  | S12.1                              | S19.1     |
| 2    | S8.2, S9.7, S9.11, S10.2, S23.5, S24.5, S36.1, S36.6, S36.8, S36.10, S36.19, S36.28, S36.29, S36.32, S37.4, S37.8†, S37.10, S37.20, S37.22                                                                    | S16.3, S16.5, S16.6, S16.7 | S17.2, S17.3           | S12.2, S12.3, S12.4, S12.9, S12.10 | S19.3     |
| 3    | S8.4, S8.11, S10.3, S10.5, S36.11, S37.13, S37.15, S37.18                                                                                                                                                     | S16.4, S16.8               | S17.4                  | S12.5, S12.7, S12.8, S12.11        | S19.7     |
| 4    | S8.5, S10.4, S36.3, S36.17, S37.12, S37.16                                                                                                                                                                    | S16.9, S16.13              | S17.5                  | S12.6, S24.3                       | S19.5     |
| 5    | S8.6, S8.7, S8.10, S37.6                                                                                                                                                                                      | S16.10                     | S17.6, S17.7           | -                                  | -         |
| 6    | S8.8, S36.2, S36.41                                                                                                                                                                                           | -                          | -                      | -                                  | -         |
| 7    | S36.4, S36.34                                                                                                                                                                                                 | S16.14                     | S17.10                 | -                                  | S19.6†    |
| 8    | S17.9, S36.13†, S37.21                                                                                                                                                                                        | S16.11                     | S17.8                  | -                                  | -         |
| 9    | S1.12†, S36.14, S36.15, S36.35                                                                                                                                                                                | -                          | -                      | -                                  | -         |
| 10   | S1.13†, S29.6                                                                                                                                                                                                 | -                          | -                      | -                                  | -         |
| 11   | S1.14†, S29.8, S39.13                                                                                                                                                                                         | -                          | -                      | -                                  | -         |
| 12   | S36.16†, S36.25, S38.9                                                                                                                                                                                        | -                          | -                      | -                                  | -         |
| 13   | S0.10                                                                                                                                                                                                         | -                          | -                      | -                                  | -         |

Human-only stories in this phase: S23.3, S37.5, S17.1, S37.8, S17.2, S19.6,
S17.9, S37.21, S39.13, S0.10.

### P3 PHP services (7 to 9 weeks)

Stories: 73; planned engineer-days: 208; critical path: 32 engineer-days.

| Wave | `bootstrap-infrastructure`           | `api-gateway-service`          | `core-service`                    | `php-service-template` | `user-service`                                            | `website` |
| ---- | ------------------------------------ | ------------------------------ | --------------------------------- | ---------------------- | --------------------------------------------------------- | --------- |
| 1    | S2.9, S22.3, S36.12†, S36.36, S36.44 | S16.15, S16.16, S16.17, S16.18 | S15.1, S32.1, S34.1               | S13.1, S13.2           | S14.16, S33.1                                             | S19.8a    |
| 2    | S2.11, S36.21†, S38.8                | -                              | S15.2, S34.2, S34.3               | S13.3, S13.4, S13.5    | S14.1, S33.2                                              | -         |
| 3    | S36.22†, S36.37                      | -                              | S15.4, S15.5, S15.6, S32.2, S34.4 | S13.6, S13.7, S24.4    | S14.4, S14.6, S14.7, S33.3                                | -         |
| 4    | S36.23†                              | -                              | S15.9, S32.3                      | -                      | S14.2, S14.8, S14.10, S14.15, S14.18, S33.4, S33.6, S33.7 | -         |
| 5    | S36.24†                              | -                              | S32.4, S32.5                      | -                      | S14.3, S14.14, S33.5, S33.8, S33.9, S33.11                | -         |
| 6    | S37.17                               | -                              | S15.3                             | -                      | S14.5, S14.17, S33.10                                     | -         |
| 7    | S39.14†                              | -                              | -                                 | -                      | S14.9, S14.12                                             | -         |
| 8    | -                                    | -                              | S15.8                             | -                      | S14.13                                                    | -         |
| 9    | S0.11                                | -                              | -                                 | -                      | -                                                         | -         |

Human-only stories in this phase: S2.9, S36.12, S36.44, S2.11, S13.6, S14.10, S36.24, S37.17, S14.13, S0.11.

### P4 Static sites (about 2 weeks plus a 7-day observation window)

Stories: 28; planned engineer-days: 65; critical path: 15 engineer-days.

| Wave | `bootstrap-infrastructure` | `crm`                               | `ui-toolkit` | `website`                                            |
| ---- | -------------------------- | ----------------------------------- | ------------ | ---------------------------------------------------- |
| 1    | S11.1                      | S18.1                               | S20.1, S20.4 | S19.2, S19.4, S19.8b, S19.10, S19.11, S19.12, S19.13 |
| 2    | -                          | S18.2, S18.3, S18.4, S18.11         | S20.3        | S20.2                                                |
| 3    | S36.20, S37.9, S37.14      | S18.7, S18.8, S18.9, S18.10, S18.12 | -            | -                                                    |
| 4    | S36.5                      | S18.6†                              | -            | -                                                    |
| 5    | S0.12                      | -                                   | -            | -                                                    |

Human-only stories in this phase: S20.1, S18.6, S0.12.

### P5 Close-out (about 2 weeks, GitHub side only)

Stories: 6; planned engineer-days: 13; critical path: 9 engineer-days.

| Wave | `bootstrap-infrastructure` | `website` |
| ---- | -------------------------- | --------- |
| 1    | S0.13, S11.2               | S19.9     |
| 2    | S11.4                      | -         |
| 3    | S11.8                      | -         |
| 4    | S11.9                      | -         |

Human-only stories in this phase: S0.13, S11.2, S19.9, S11.4, S11.8, S11.9.

### Roadmap (outside P0 to P5)

Stories: 4; planned engineer-days: 13; critical path: 13 engineer-days.

| Wave | `core-service` |
| ---- | -------------- |
| 1    | S35.1          |
| 2    | S35.2          |
| 3    | S35.3          |
| 4    | S35.4          |

Human-only stories in this phase: S35.1.

### Serial constraints

1. **Single writer for the IaC state and Cloudflare DNS.** Stories marked with the Pulumi lane change the `pulumi/clusters` state or Cloudflare DNS and run strictly one after the other, in the order below, never in parallel, because `pulumi preview` and apply are saved-plan based and the governance runner allows one apply at a time. A human runs every ownership-changing step.
2. **One pull request in CI at a time.** Per the product owner's rule, a pull request is driven to green and merged before the next one is pushed or updated, across all repositories, so GitHub Actions is not flooded. Lanes may prepare branches locally in parallel, but the PR queue is ordered by wave, then by the order of the lane table (bootstrap-infrastructure first), then by story id. MERGE-FIRST pull requests (S0.5) go through the same queue.
3. **notification-service is a separate queue.** Its PRs belong to another session; E17 stories are queued only after the handshake of S17.1.
4. **Platform and service promotions never overlap** (S8.10), and no service promotion runs while bootstrap `deploy/prod` is mid-change.
5. **Phases start on entry criteria, not on dates.** P1 needs the P0 exit
   record: S0.7 for the M-WEB stories, and the P0 items that it lists for
   every other P1 story. P2 needs the P1 exit evidence, except for the M-WEB
   stories of P2 (S8.1 to S8.8, S9.9 and the core stories of E19), which need
   only their M-WEB dependencies. P3 needs the P2 exit; P4 and P5 need the P3
   exit, and the close-out of S11.4 needs the 7-day observation window
   (S0.12).
6. **Protected configuration** (for example the lint rule of S17.2) changes only through a maintainer under the approval label.
7. **Schedule (IR-16, auto-answered with the recommended option, overridable
   by the product owner).** The plan of about 20 to 22 weeks to the end of P5
   (crm serves by about week 17 to 20, and the website serves first, after
   M-WEB) is held by starting the 12 MERGE-FIRST pull requests on day 1,
   preparing S8.1 and S8.2 in late P1 and S18.1 to S18.4 in P3 as parallel
   preparation (S19.1 to S19.5 are M-WEB stories), pulling S7.1 and S27.1
   forward, and filing the protected-configuration request S12.0 in P1; if
   that is not accepted the plan is restated as about 21 weeks.

Pulumi single-writer queue (topological order, ties by phase and epic):

1. S1.1 Pulumi project `pulumi/clusters` skeleton (P1, human-run: plan reviewed and approved by a human)
2. S1.2 Contabo provider guards and the CrossGuard forbidden-type rule (P1, human-run: plan reviewed and approved by a human)
3. S1.3 Contabo firewall, nftables, WireGuard and Cloudflare Access for admin (P1, human-run: plan reviewed and approved by a human)
4. S1.4 Credentials: Cloudflare, R2, Contabo API and the state token (P1, human-run: plan reviewed and approved by a human)
5. S1.5 R2 buckets and protection (P1, human-run: plan reviewed and approved by a human)
6. S1.8 Pinned k3s through cloud-init and the idempotent first-boot script
   (P1, human-run: plan reviewed and approved by a human)
7. S1.7 Main nodes: three Cloud VPS 8 NVMe (P1, human-run: plan reviewed and
   approved by a human)
8. S1.11 Tunnel and probe outputs in place of Route53 health checks (P1,
   human-run: plan reviewed and approved by a human)
9. S39.6 State export, escrow bucket and the stage 0 login (P1, human-run:
   plan reviewed and approved by a human)
10. S39.7 Pipeline workflow: stages, approval gate and outputs (P1, human-run:
    plan reviewed and approved by a human)
11. S3.7 Proxied records at the tunnel (P1, human-run: plan reviewed and
    approved by a human)
12. S39.8 GitHub secrets and variables as code (P1, human-run: plan reviewed
    and approved by a human)
13. S19.6 website first serve on prod (P2, human-run: yes)
14. S1.6 Rehearsal server in a second region (P1, human-run: plan reviewed and
    approved by a human)
15. S36.13 Locked R2 buckets for the log archive and the backup copy (P2,
    human-run: plan reviewed and approved by a human)
16. S1.12 Grow-rule dry run and the no-AWS audit (P2, human-run: plan reviewed
    and approved by a human)
17. S1.13 Rebuild rehearsal from git and R2 (P2, human-run: plan reviewed and
    approved by a human)
18. S1.14 State export restore drill (P2, human-run: plan reviewed and
    approved by a human)
19. S36.16 k3s API server audit logging (P2, human-run: plan reviewed and
    approved by a human)
20. S37.8 Shadow path for the `api` host (tunnel hostname and gateway guard)
    (P2, human-run: yes)
21. S36.12 Cloudflare cache values switch for the frontends (P3, human-run: yes)
22. S36.21 Account baseline as code for the provider accounts and its
    verification (P3, human-run: plan reviewed and approved by a human)
23. S36.22 Control-plane alerts carried over to the remaining services (P3,
    human-run: plan reviewed and approved by a human)
24. S36.23 Out-of-cluster watchdog (P3, human-run: plan reviewed and approved
    by a human)
25. S36.24 Human access baseline: SSO, MFA and no static user keys (P3,
    human-run: yes)
26. S39.14 Mail relay provisioning and domain authentication (P3, human-run:
    plan reviewed and approved by a human)
27. S18.6 crm first serve and 7-day observation window (P4, human-run: yes)

The pair S1.6 and S19.6 is ordered by this queue and not by a dependency: S1.6
is a P1 story and cannot depend on the P2 story S19.6. All other pairs of lane
stories are ordered by dependency (PA9).

## Coverage Matrix

Every requirement of `prd.md` maps to the active stories that trace it (superseded stories are not counted). The `PRD epics` column repeats the owning epics of the PRD traceability table.

### Functional requirements

| ID     | Requirement                               | PRD epics                                        | Stories                                                                                                                      |
| ------ | ----------------------------------------- | ------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| FR-1   | Hosting layer                             | E1                                               | S1.1, S1.2, S1.5                                                                                                             |
| FR-2   | Hosting layer                             | E1, E29                                          | S1.6, S1.7, S29.4, S29.6                                                                                                     |
| FR-3   | Hosting layer                             | E1                                               | S1.3                                                                                                                         |
| FR-4   | Hosting layer                             | E1                                               | S1.2, S1.5, S1.10                                                                                                            |
| FR-5   | Hosting layer                             | E1, E2                                           | S38.2, S39.2, S1.4, S2.6                                                                                                     |
| FR-6   | Hosting layer                             | E1, E30, E39                                     | S30.6, S39.1, S1.12, S39.14                                                                                                  |
| FR-7   | Hosting layer                             | E1, E4                                           | S1.8, S4.2                                                                                                                   |
| FR-8   | k3s clusters                              | E1, E29                                          | S1.8, S29.1, S29.2                                                                                                           |
| FR-9   | k3s clusters                              | E4, E29                                          | S4.5, S38.7, S29.5                                                                                                           |
| FR-10  | k3s clusters                              | E29, E1                                          | S1.7, S29.3, S29.4                                                                                                           |
| FR-11  | k3s clusters                              | E1, E29                                          | S1.12, S29.6                                                                                                                 |
| FR-12  | CloudNativePG, PgBouncer, backup and PITR | E2, E25                                          | S25.1, S25.4, S2.1, S2.2                                                                                                     |
| FR-13  | CloudNativePG, PgBouncer, backup and PITR | E2, E25, E4                                      | S25.2, S2.3, S4.4                                                                                                            |
| FR-14  | CloudNativePG, PgBouncer, backup and PITR | E2, E25, E21                                     | S21.5, S25.3, S2.4                                                                                                           |
| FR-15  | CloudNativePG, PgBouncer, backup and PITR | E2, E31                                          | S31.1, S31.3, S31.4, S31.5, S2.5, S2.7, S2.8, S38.4, S2.11, S22.3                                                            |
| FR-16  | CloudNativePG, PgBouncer, backup and PITR | E22, E2, E9                                      | S2.8, S22.1, S22.2, S9.11, S2.11, S22.3, S38.8                                                                               |
| FR-17  | CloudNativePG, PgBouncer, backup and PITR | E2, E25                                          | S25.5, S2.1, S2.2, S12.10, S2.9, S2.11                                                                                       |
| FR-18  | CloudNativePG, PgBouncer, backup and PITR | E34, E2                                          | S2.10, S32.2, S34.1, S34.2, S34.3, S34.4                                                                                     |
| FR-19  | Edge, DNS and TLS                         | E26, E3                                          | S26.1, S26.2, S26.3, S26.4, S26.5, S3.1                                                                                      |
| FR-20  | Edge, DNS and TLS                         | E3, E4                                           | S3.1, S4.10, S4.11, S38.3                                                                                                    |
| FR-21  | Edge, DNS and TLS                         | E26, E16, E3                                     | S26.1, S26.5, S3.1, S16.5, S16.6, S16.11                                                                                     |
| FR-22  | Edge, DNS and TLS                         | E3, E9, E18, E19                                 | S3.10, S9.6, S18.4, S19.5                                                                                                    |
| FR-23  | Edge, DNS and TLS                         | E3, E1                                           | S39.3, S1.11, S3.7                                                                                                           |
| FR-24  | Edge, DNS and TLS                         | E3, E4, E36                                      | S3.2, S4.3, S4.11, S36.9                                                                                                     |
| FR-25  | Edge, DNS and TLS                         | E26, E17, E18                                    | S26.2, S17.7, S18.4                                                                                                          |
| FR-26  | Add-ons, version pins, tenancy            | E4                                               | S4.1                                                                                                                         |
| FR-27  | Add-ons, version pins, tenancy            | E4, E9                                           | S4.2, S4.3, S9.1, S9.6                                                                                                       |
| FR-28  | Add-ons, version pins, tenancy            | E4, E8                                           | S4.6, S8.10                                                                                                                  |
| FR-29  | Add-ons, version pins, tenancy            | E4, E7, E5                                       | S1.8, S4.4, S5.3, S5.6, S6.5, S7.3, S38.5                                                                                    |
| FR-30  | Kafka and Valkey                          | E5, E27                                          | S5.3, S27.1                                                                                                                  |
| FR-31  | Kafka and Valkey                          | E27, E5, E7                                      | S5.3, S7.6, S27.2, S27.3, S27.4                                                                                              |
| FR-32  | Kafka and Valkey                          | E5, E12, E13                                     | S5.2, S12.2, S12.7, S12.8, S13.2, S13.3                                                                                      |
| FR-33  | Kafka and Valkey                          | E5, E27, E29                                     | S5.4, S27.5, S29.7                                                                                                           |
| FR-34  | Kafka and Valkey                          | E5                                               | S5.1, S5.5                                                                                                                   |
| FR-35  | Supply chain                              | E6                                               | S6.1, S6.2, S6.3, S19.7                                                                                                      |
| FR-36  | Supply chain                              | E6                                               | S6.4                                                                                                                         |
| FR-37  | Supply chain                              | E6, E4                                           | S4.8, S6.5, S6.6, S8.3                                                                                                       |
| FR-38  | Supply chain                              | E4, E1                                           | S1.9, S4.3                                                                                                                   |
| FR-39  | Supply chain                              | E24, E6                                          | S24.1, S6.1, S24.2                                                                                                           |
| FR-40  | Supply chain                              | E6                                               | S6.7                                                                                                                         |
| FR-41  | Charts                                    | E7                                               | S7.1, S7.2, S7.4, S7.5, S7.6, S7.7, S7.8, S7.11                                                                              |
| FR-42  | Charts                                    | E7, E23                                          | S7.9, S7.10, S23.4                                                                                                           |
| FR-43  | Charts                                    | E7, E17                                          | S7.2, S7.5, S7.12, S17.2, S17.4, S17.5, S17.7                                                                                |
| FR-44  | Argo CD discovery, promotion and rollback | E8                                               | S8.1, S8.2                                                                                                                   |
| FR-45  | Argo CD discovery, promotion and rollback | E8, E6, E37                                      | S6.3, S8.3, S8.11, S37.13                                                                                                    |
| FR-46  | Argo CD discovery, promotion and rollback | E8, E9                                           | S8.4, S8.5, S8.6, S8.7, S9.9                                                                                                 |
| FR-47  | Argo CD discovery, promotion and rollback | E8                                               | S8.8, S17.9                                                                                                                  |
| FR-48  | Argo CD discovery, promotion and rollback | E8, E9, E7                                       | S7.4, S8.9, S9.2, S9.9, S37.4                                                                                                |
| FR-49  | Argo CD discovery, promotion and rollback | E16, E7, E8                                      | S7.7, S8.11, S16.7, S16.8                                                                                                    |
| FR-50  | Observability, alerting and feature flags | E9                                               | S9.1, S9.3, S9.12, S12.3, S13.5                                                                                              |
| FR-51  | Observability, alerting and feature flags | E9                                               | S9.4                                                                                                                         |
| FR-52  | Observability, alerting and feature flags | E9, E28                                          | S28.1, S28.2, S28.3, S28.5, S9.6, S12.9, S14.6                                                                               |
| FR-53  | Observability, alerting and feature flags | E9, E28, E37                                     | S28.4, S8.11, S9.7, S9.10, S37.10, S37.13                                                                                    |
| FR-54  | Observability, alerting and feature flags | E9, E14, E15, E19                                | S1.11, S9.8, S14.4, S14.5, S15.4, S15.8, S19.5                                                                               |
| FR-55  | Local development                         | E10                                              | S10.1, S10.2, S10.3, S10.4, S10.5, S16.13                                                                                    |
| FR-56  | Per-service migrations                    | E17                                              | S17.1, S17.3, S17.4, S17.5, S17.6, S17.8                                                                                     |
| FR-57  | Per-service migrations                    | E16                                              | S16.1, S16.2, S16.3, S16.4, S16.5, S16.8, S16.9, S16.10, S16.11, S16.13                                                      |
| FR-58  | Per-service migrations                    | E14                                              | S14.1, S14.2, S14.3, S14.4, S14.5, S14.6, S14.7, S14.8, S14.9, S14.10                                                        |
| FR-59  | Per-service migrations                    | E15                                              | S15.1, S15.2, S15.3, S15.4, S15.5, S15.6                                                                                     |
| FR-60  | Per-service migrations                    | E18                                              | S18.1, S18.2, S18.3                                                                                                          |
| FR-61  | Per-service migrations                    | E19                                              | S19.8a, S19.1, S19.2, S19.3, S19.4, S19.7, S19.8b, S19.9                                                                     |
| FR-62  | Per-service migrations                    | E20                                              | S20.1, S20.2, S20.3, S20.4                                                                                                   |
| FR-63  | Per-service migrations                    | E12, E24                                         | S12.0, S12.1, S12.2, S12.3, S12.4, S12.5, S12.6, S12.7, S12.8, S12.9, S12.10, S24.3                                          |
| FR-64  | Per-service migrations                    | E13, E24                                         | S13.1, S13.2, S13.3, S13.4, S13.5, S13.6, S24.4                                                                              |
| FR-65  | ORM moves and shard-ready design          | E21                                              | S21.1, S21.2, S21.3, S21.4, S21.5, S21.6                                                                                     |
| FR-66  | ORM moves and shard-ready design          | E33, E14                                         | S14.9, S33.1, S33.2, S33.3, S33.4, S33.5, S33.6, S33.7, S33.8, S33.9, S33.10                                                 |
| FR-67  | ORM moves and shard-ready design          | E32, E34, E15                                    | S15.6, S32.1, S32.2, S32.3, S32.4, S34.1, S34.2                                                                              |
| FR-68  | ORM moves and shard-ready design          | E35                                              | S35.1, S35.2, S35.3, S35.4                                                                                                   |
| FR-69  | Data and state migration                  | E30, E11                                         | S30.3, S11.9                                                                                                                 |
| FR-70  | Data and state migration                  | E39                                              | S39.1                                                                                                                        |
| FR-71  | Data and state migration                  | E11, E39                                         | S39.1, S11.2                                                                                                                 |
| FR-72  | Data and state migration                  | E11, E39                                         | S39.1, S11.4                                                                                                                 |
| FR-73  | Data and state migration                  | E30, E32, E33                                    | S30.3, S32.5, S33.11                                                                                                         |
| FR-74  | Cutover, decommission and clean-up        | E18, E19                                         | S18.6, S19.6                                                                                                                 |
| FR-75  | Cutover, decommission and clean-up        | E14, E15, E9, E18, E37                           | S9.10, S37.10, S14.6, S14.12, S14.13, S15.8, S19.8a, S18.3, S19.8b                                                           |
| FR-76  | Cutover, decommission and clean-up        | E11                                              | S11.1, S11.2, S11.8, S11.9                                                                                                   |
| FR-77  | Cutover, decommission and clean-up        | E0, E11                                          | S0.3, S0.5, S0.6, S11.8                                                                                                      |
| FR-78  | Portability and client distribution       | E23, E7, E6                                      | S6.2, S6.8, S7.10, S23.1, S23.2, S23.3, S23.4, S23.5, S23.6                                                                  |
| FR-79  | Cost, phases and programme control        | E30, E0                                          | S0.7, S30.4, S30.6, S0.8, S38.10, S38.12, S0.11, S11.9                                                                       |
| FR-80  | Cost, phases and programme control        | E0, E30, E21, E25, E26, E28, E31                 | S0.1, S0.2, S0.5, S0.7, S21.6, S25.6, S26.5, S28.5, S30.3, S31.5, S0.8, S0.9, S0.10, S0.11, S0.12                            |
| FR-81  | Capability parity                         | E36, E12, E13, E14, E15, E16, E17, E18, E19, E37 | S12.11, S16.14, S17.10, S36.1, S36.2, S36.3, S36.4, S36.6, S37.3, S13.7, S14.14, S15.9, S18.7, S18.9, S19.10, S19.11, S36.5  |
| FR-82  | Capability parity                         | E36                                              | S36.9, S36.7, S36.8, S36.10, S36.11                                                                                          |
| FR-83  | Capability parity                         | E36, E18, E19                                    | S36.12, S18.6, S18.11, S19.6                                                                                                 |
| FR-84  | Capability parity                         | E36, E14, E16                                    | S36.10, S36.13, S36.14, S36.15, S36.16, S36.43, S14.18, S16.15                                                               |
| FR-85  | Capability parity                         | E36, E14, E16                                    | S36.2, S36.11, S36.17, S36.18, S36.19, S36.38, S14.15, S16.16                                                                |
| FR-86  | Capability parity                         | E36                                              | S36.32, S36.20                                                                                                               |
| FR-87  | Capability parity                         | E36                                              | S36.21, S36.22, S36.23, S36.24                                                                                               |
| FR-88  | Capability parity                         | E36                                              | S36.26, S36.27, S36.31, S36.25, S36.28, S36.29, S36.30, S36.32, S36.33, S36.41                                               |
| FR-89  | Capability parity                         | E36, E18                                         | S36.34, S36.35, S36.38, S36.39, S36.40, S36.36, S36.37, S18.12                                                               |
| FR-90  | Capability parity                         | E36, E0, E19                                     | S36.44, S19.13, S0.13                                                                                                        |
| FR-91  | Capability parity                         | E36, E18, E19                                    | S18.6, S18.7, S18.8, S18.9, S18.10, S18.11, S18.12, S19.6, S19.10, S19.11, S19.12, S19.13, S36.5                             |
| FR-92  | Capability parity                         | E36, E12, E13, E14, E15, E16, E17                | S12.11, S16.14, S17.10, S36.42, S36.43, S13.7, S14.14, S14.15, S14.16, S14.17, S14.18, S15.9, S16.15, S16.16, S16.17, S16.18 |
| FR-93  | Owner principles                          | E37, E36                                         | S36.2, S37.3, S37.4, S37.6                                                                                                   |
| FR-94  | Owner principles                          | E37                                              | S37.1, S37.6, S37.7, S37.8, S37.21                                                                                           |
| FR-95  | Owner principles                          | E37                                              | S37.1, S37.5, S37.8                                                                                                          |
| FR-96  | Owner principles                          | E37                                              | S37.1, S37.9                                                                                                                 |
| FR-97  | Owner principles                          | E37                                              | S37.10, S37.11, S37.12, S37.14                                                                                               |
| FR-98  | Owner principles                          | E37                                              | S37.13, S37.21                                                                                                               |
| FR-99  | Owner principles                          | E37                                              | S37.2, S37.15, S37.16, S37.21, S37.17                                                                                        |
| FR-100 | Owner principles                          | E37                                              | S37.18                                                                                                                       |
| FR-101 | Owner principles                          | E37                                              | S37.19, S37.21                                                                                                               |
| FR-102 | Owner principles                          | E37                                              | S37.17                                                                                                                       |
| FR-103 | Owner principles                          | E37                                              | S37.22                                                                                                                       |
| FR-104 | Hosting on Contabo                        | E38, E1                                          | S38.1, S38.2, S1.1, S1.2                                                                                                     |
| FR-105 | Hosting on Contabo                        | E38, E29, E22                                    | S1.6, S38.7, S29.5, S22.3, S38.8                                                                                             |
| FR-106 | Hosting on Contabo                        | E38, E4                                          | S4.9, S38.5                                                                                                                  |
| FR-107 | Hosting on Contabo                        | E38, E3, E37                                     | S3.7, S38.3, S38.12, S37.6, S36.12                                                                                           |
| FR-108 | Hosting on Contabo                        | E38, E2, E31                                     | S31.3, S2.6, S38.4                                                                                                           |
| FR-109 | Hosting on Contabo                        | E38, E2, E5                                      | S2.4, S5.4, S29.7, S38.6                                                                                                     |
| FR-110 | Hosting on Contabo                        | E38, E0, E22                                     | S0.9, S22.1, S38.10                                                                                                          |
| FR-111 | Hosting on Contabo                        | E38, E30, E9                                     | S30.5, S38.11, S9.8                                                                                                          |
| FR-112 | Hosting on Contabo                        | E38, E29, E22                                    | S22.4, S29.8, S38.9                                                                                                          |
| FR-113 | Greenfield build                          | E39                                              | S39.1                                                                                                                        |
| FR-114 | Greenfield build                          | E39                                              | S39.7                                                                                                                        |
| FR-115 | Greenfield build                          | E39                                              | S39.10                                                                                                                       |
| FR-116 | Greenfield build                          | E39                                              | S39.4, S39.6                                                                                                                 |
| FR-117 | Greenfield build                          | E39                                              | S39.6, S39.8, S39.9                                                                                                          |
| FR-118 | Greenfield build                          | E39                                              | S39.11                                                                                                                       |
| FR-119 | Greenfield build                          | E39                                              | S39.13                                                                                                                       |
| FR-120 | Greenfield build                          | E39                                              | S39.2, S39.3, S39.7                                                                                                          |
| FR-121 | Greenfield build                          | E39                                              | S39.1, S39.8                                                                                                                 |
| FR-122 | Greenfield build                          | E39                                              | S39.5, S39.14                                                                                                                |
| FR-123 | Greenfield build                          | E39                                              | S39.3, S39.7                                                                                                                 |
| FR-124 | Greenfield build                          | E39                                              | S39.12                                                                                                                       |

### Non-functional requirements

| ID     | Requirement        | PRD epics          | Stories                                    |
| ------ | ------------------ | ------------------ | ------------------------------------------ |
| NFR-1  | E9, E8             | E9, E8             | S9.2, S8.8, S17.9                          |
| NFR-2  | E29, E1            | E29, E1            | S1.7, S29.4                                |
| NFR-3  | E1, E29            | E1, E29            | S1.13, S29.8                               |
| NFR-4  | E3                 | E3                 | S3.7                                       |
| NFR-5  | E7, E17, E16       | E7, E17, E16       | S7.12, S16.9, S17.5, S17.6                 |
| NFR-6  | E2, E31            | E2, E31            | S31.1, S31.2, S2.5, S2.7                   |
| NFR-7  | E2, E22            | E2, E22            | S2.8, S22.1                                |
| NFR-8  | E5, E27            | E5, E27            | S5.4, S27.5                                |
| NFR-9  | E29                | E29                | S29.1, S29.2, S29.7                        |
| NFR-10 | E1, E11            | E1, E39            | S1.5, S39.6, S1.14                         |
| NFR-11 | E6, E4             | E6, E4             | S4.8, S6.4, S6.6                           |
| NFR-12 | E4, E1             | E4, E1             | S1.8, S1.9, S2.6, S4.3, S39.9, S1.13       |
| NFR-13 | E4, E1             | E4, E1             | S1.3, S1.8, S4.4, S5.3, S6.5, S38.3        |
| NFR-14 | E6, E7             | E6, E7             | S6.5, S6.7, S7.3, S7.11, S13.1             |
| NFR-15 | E2, E5, E25, E27   | E2, E5, E25, E27   | S25.2, S2.3, S5.1, S5.6, S27.2, S27.4      |
| NFR-16 | E1, E3             | E1, E39            | S39.2, S39.5, S1.3, S1.4, S39.8            |
| NFR-17 | E8, E11            | E8, E11            | S0.2, S8.3, S8.7, S17.9, S11.1, S11.4      |
| NFR-18 | E8, E9             | E8, E9             | S8.9, S9.2                                 |
| NFR-19 | E4, E30            | E4, E30            | S30.5, S30.6, S4.9                         |
| NFR-20 | E8, E9             | E8, E9             | S8.8, S9.7, S17.9                          |
| NFR-21 | E16, E17, E14, E15 | E16, E17, E14, E15 | S16.10, S17.6, S14.13, S15.8               |
| NFR-22 | E34, E2            | E34, E2            | S2.10, S34.4, S35.4                        |
| NFR-23 | E30, E1            | E30, E1            | S30.4, S30.6, S1.6, S1.7, S37.20           |
| NFR-24 | E23, E7            | E23, E7            | S7.9, S23.1, S23.5                         |
| NFR-25 | E24                | E24                | S24.1, S24.2, S24.5                        |
| NFR-26 | E9                 | E9                 | S9.2, S9.12, S9.4                          |
| NFR-27 | E8, E9             | E8, E9             | S8.9, S9.2, S8.4, S8.5, S8.6, S9.9         |
| NFR-28 | E4, E7, E12, E13   | E4, E7, E12, E13   | S4.1, S4.9, S7.1, S7.13, S12.4, S13.4      |
| NFR-29 | E1, E4, E8         | E1, E4, E8         | S1.1, S1.10, S4.1, S8.5                    |
| NFR-30 | E22, E29, E23      | E22, E29, E23      | S22.1, S29.2, S29.3, S22.4, S23.5, S29.8   |
| NFR-31 | E4, E23            | E4, E23            | S4.7, S23.3                                |
| NFR-32 | E4, E31            | E4, E31            | S31.4, S4.7, S27.3                         |
| NFR-33 | E36, E0, E11, E30  | E36, E0, E11, E30  | S30.6, S36.44, S0.13, S11.9                |
| NFR-34 | E36                | E36                | S36.13, S36.15, S36.16                     |
| NFR-35 | E36                | E36                | S36.27, S36.13, S36.14                     |
| NFR-36 | E37, E9            | E37, E9            | S9.7, S37.13                               |
| NFR-37 | E37                | E37                | S37.2, S37.5, S37.15                       |
| NFR-38 | E37                | E37                | S37.20                                     |
| NFR-39 | E38, E29           | E38, E29           | S29.3, S29.4, S38.6, S38.10, S36.44        |
| NFR-40 | E38, E22, E31      | E38, E22, E31      | S31.2, S22.1, S38.10, S29.8, S38.9, S36.44 |
| NFR-41 | E38, E30           | E38, E30           | S30.5, S30.5, S38.11, S1.12, S29.6         |
| NFR-42 | E38, E30           | E38, E30           | S30.4, S38.2, S38.10, S38.12               |
| NFR-43 | E39, E22           | E39                | S39.7, S39.11, S39.12, S39.13              |
| NFR-44 | E39, E1            | E39                | S39.10                                     |
| NFR-45 | E39, E1, E11       | E39                | S39.1, S39.4, S39.6                        |
| NFR-46 | E39, E30, E38      | E39                | S39.3, S39.7                               |

### Stories per epic

| Epic | Stories | Superseded | Story ids       | Planned engineer-days |
| ---- | ------- | ---------- | --------------- | --------------------- |
| E0   | 12      | 1          | S0.1 to S0.13   | 21                    |
| E1   | 14      | 0          | S1.1 to S1.14   | 23                    |
| E2   | 11      | 0          | S2.1 to S2.11   | 20                    |
| E3   | 4       | 8          | S3.1 to S3.12   | 8                     |
| E4   | 11      | 0          | S4.1 to S4.11   | 22                    |
| E5   | 6       | 0          | S5.1 to S5.6    | 12                    |
| E6   | 8       | 0          | S6.1 to S6.8    | 22                    |
| E7   | 13      | 0          | S7.1 to S7.13   | 33                    |
| E8   | 11      | 0          | S8.1 to S8.11   | 28                    |
| E9   | 11      | 1          | S9.1 to S9.12   | 26                    |
| E10  | 5       | 0          | S10.1 to S10.5  | 11                    |
| E11  | 5       | 4          | S11.1 to S11.9  | 11                    |
| E12  | 12      | 0          | S12.0 to S12.11 | 21                    |
| E13  | 7       | 0          | S13.1 to S13.7  | 23                    |
| E14  | 17      | 1          | S14.1 to S14.18 | 46                    |
| E15  | 8       | 1          | S15.1 to S15.9  | 23                    |
| E16  | 17      | 1          | S16.1 to S16.18 | 54                    |
| E17  | 10      | 0          | S17.1 to S17.10 | 22                    |
| E18  | 11      | 1          | S18.1 to S18.12 | 29                    |
| E19  | 14      | 0          | S19.1 to S19.13 | 32                    |
| E20  | 4       | 0          | S20.1 to S20.4  | 8                     |
| E21  | 6       | 0          | S21.1 to S21.6  | 15                    |
| E22  | 4       | 0          | S22.1 to S22.4  | 10                    |
| E23  | 6       | 0          | S23.1 to S23.6  | 13                    |
| E24  | 5       | 0          | S24.1 to S24.5  | 8                     |
| E25  | 6       | 0          | S25.1 to S25.6  | 11                    |
| E26  | 5       | 0          | S26.1 to S26.5  | 11                    |
| E27  | 5       | 0          | S27.1 to S27.5  | 13                    |
| E28  | 5       | 0          | S28.1 to S28.5  | 10                    |
| E29  | 8       | 0          | S29.1 to S29.8  | 15                    |
| E30  | 4       | 2          | S30.1 to S30.6  | 8                     |
| E31  | 5       | 0          | S31.1 to S31.5  | 8                     |
| E32  | 5       | 1          | S32.1 to S32.6  | 16                    |
| E33  | 11      | 1          | S33.1 to S33.12 | 40                    |
| E34  | 4       | 0          | S34.1 to S34.4  | 9                     |
| E35  | 4       | 0          | S35.1 to S35.4  | 13                    |
| E36  | 44      | 0          | S36.1 to S36.44 | 122                   |
| E37  | 22      | 0          | S37.1 to S37.22 | 72                    |
| E38  | 12      | 0          | S38.1 to S38.12 | 30                    |
| E39  | 14      | 0          | S39.1 to S39.14 | 33                    |

## Validation

The document is generated and checked by a script that reads `prd.md` and this file's story data. The checks and their results at the date of this draft are:

- Requirements parsed from `prd.md`: 124 FRs and 46 NFRs.
- Requirements with no story: 0.
- Requirement and owning-epic pairs of the PRD without a story of that epic: 0.
- Stories: 408 (386 active and 22 superseded, ADR-47); epics with stories: 40 of 40; planned engineer-days of the active stories: 952; every active story has at least 2 acceptance criteria with a negative or edge case.
- Story dependency graph: acyclic; every dependency resolves; no active story depends on a superseded story; no story depends on a story of a later phase.
- Pulumi-lane stories form a total order by dependency (26 tagged lane stories plus S37.8, as in the earlier plan: 27 queue entries above; the greenfield round removes 8 lane stories, adds S39.6, S39.7, S39.8 and S39.14 and adds ordering dependencies so that the order stays total).
- Parity check: every weaker or missing row of `parity-matrix.md` has a
  merged-by story or a named accepted exception; every parity story has at
  least 2 acceptance criteria with a negative or edge case, tasks, a size and
  a phase; the prod first serve S18.6 and every flag step above 5 percent
  depend on the parity stories (S19.6 lists them as open items that follow it,
  PA9).
- Hosting round (2026-12-12): the generator was re-run after the E1, E3, E29, E30 and E36 amendments and the new epic E38; every PRD requirement and owning-epic pair has a story and the graph is acyclic.
- Greenfield round (2026-12-12): the generator was re-run after the supersession of 22 stories, the amendments of the stories listed in PA8 and the new epic E39;
  the counts, the waves, the critical paths and the coverage matrix above are regenerated, every requirement (FR-1 to FR-124, NFR-1 to NFR-46) has an active story, and every PRD requirement and owning-epic pair has an active story of that epic.
- Website-first round (2026-12-12): the dependency, phase, closure and lane
  checks were re-run over the story data of this file after the amendments of
  PA9. Stories 408 (386 active, 22 superseded) and 952 active engineer-days
  are unchanged; every dependency resolves; the graph is acyclic; no story
  depends on a later phase or on a superseded story; every `Depends on` id of
  the 60 M-WEB stories (124 engineer-days) is an M-WEB story; the 26 tagged
  Pulumi-lane stories are in one order except the pair S1.6 and S19.6, which
  the queue orders; the phase tables and critical paths above are regenerated
  (P0 11, P1 30, P2 28, P3 32, P4 15, P5 9).
- Open points for the readiness review: critical-path lengths against phase
  windows (see the table above; P1 is now 30 engineer-days against a 3-week
  window, and P2 28), and the human-only stories that gate each phase. There
  are no conditional stories any more.
