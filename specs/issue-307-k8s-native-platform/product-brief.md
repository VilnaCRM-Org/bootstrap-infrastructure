# Product Brief: Kubernetes-native VilnaCRM platform (issue 307)

| Field | Value |
| --- | --- |
| Status | Draft for readiness review |
| Date | 2026-12-06 |
| Source | `migration-strategy.md` v1.0 (approved by the product owner on 2026-12-06) |
| BMAD phase | 1. Analysis (create-brief) |
| Inputs | `research.md` in this directory |
| Next artifact | `prd.md` |

## Executive Summary

VilnaCRM runs two live static sites on Terraform-managed S3 and CloudFront, a large legacy pipeline layer around them, and a set of backend services that are mostly not deployed anywhere. Six infrastructure repositories hold 241 open items, and 166 of them describe a legacy mechanism that is going away. Issue 307 planned a shared EKS cluster and a Strimzi Kafka. That plan does not fit the budget and does not give the product the portability that the product owner now requires.

The approved strategy replaces it with one Kubernetes-native platform: k3s on plain EC2 in the existing test and prod AWS accounts, PostgreSQL 19 on CloudNativePG for every service, Apache Kafka and Valkey in the cluster, and a small, fully open source add-on set delivered by Argo CD from bootstrap-infrastructure. The same charts install on any conformant on-prem cluster, so the platform can be shipped to clients. The total cloud cost is estimated at about $219 per month on demand, against a hard limit of $300. The plan has six phases (P0 to P5) over about 17 to 20 weeks.

This brief states the problem, the vision, who is affected, what success looks like in numbers, what is in and out of scope, the constraints, and which repository owns which epic. Requirements are in `prd.md`, and the design is in `architecture.md`.

## Problem Statement

1. **The target runtime is undefined and the old plan is unaffordable.** Issue 307 assumed a shared EKS cluster with load balancers, NAT and managed services. The budget is $300 per month for test and prod together, and EKS plus NAT plus load balancers alone would use most of it.
2. **Delivery is spread over legacy stacks.** The two live sites are fed by CodePipeline, CodeBuild, Lambda, SNS, Chatbot, Synthetics and 26 alarms, managed in Terraform and Terraspace. Per-service Pulumi stacks exist as metadata only. Nothing deploys the backend services.
3. **The backend is not ready to run on Kubernetes.** user-service and core-service are coupled to SQS, CloudWatch EMF metrics and MongoDB through Doctrine ODM, with no chart. api-gateway-service carries SQS and plain YAML. Only notification-service is chart-shaped and AWS-free.
4. **The current state of AWS is not known.** The inventory reports disagree on whether user-service prod runs on DocumentDB with real data. No plan can import, drain or tear down anything until a human inventory resolves this (assumption A1).
5. **Licences and portability block shipping to clients.** Components with SSPL or BSL licences (MongoDB, Percona, Redpanda) and AWS-only services cannot be part of a product delivered to clients on their own clusters.
6. **Release safety is manual.** There is no promotion path from test to prod that proves prod runs the exact artifact that ran in test, no automatic abort, and no rollback by a single git action.
7. **The issue backlog hides the real work.** 241 open items in six repositories mix valid work with obsolete work, which makes it hard to see what remains.

## Vision

One small platform that a VilnaCRM maintainer or a client can install on any Kubernetes cluster, that runs every service with zero-downtime releases and automatic rollback, that costs less than $300 per month on our AWS accounts, that is fully open source, and that changes only through pull requests and git. Humans decide what ships and tear down legacy resources. Agents and automation do the rest.

## Target Users and Stakeholders

| Stakeholder | Interest | What they need from this migration |
| --- | --- | --- |
| Product owner | Approves scope, budget, merges, destructive steps, open decisions (A1, D1, D3, H5) | A cost ledger under $300, a recorded A1 decision, human control of every teardown and ownership change, visible phase gates. |
| Platform maintainers (bootstrap-infrastructure) | Own AWS Pulumi code, add-ons, charts, workflows, runbooks | Small add-on set, one pin file, runbooks for node loss, etcd restore and sealing key, drills, protected configuration kept intact. |
| Service teams (user-service, core-service, api-gateway-service, notification-service, crm, website, ui-toolkit) | Ship features without learning cluster internals | A thin chart on a shared library chart, a documented repository layout, a local k3d and Tilt environment, flags for exposure, a deploy contract in the templates. |
| Template maintainers (rust-service-template, php-service-template) | New services inherit the layout | Reference chart, Tilt fragment, workflows and shared Kafka transport propagated through template-sync. |
| AI agents and team lead | Implement, review, monitor and fix incidents | Plain git writes, evidence-attached alert issues, flags changed by pull request, an org GitHub App with narrow scopes, no access to plaintext secrets. |
| On-prem clients | Run the product on their own clusters | One umbrella chart, a values guide, switches for every cloud-specific piece, signed artifacts verifiable offline, a published licence table. |
| End users of the live sites and future API users | Continuity | Zero-downtime DNS switch for crm and website, no outage during backend cutover. |
| Security and compliance reviewers | Evidence of control | Signed images by digest, admission enforcement, default-deny network, audit trail of every human-only step. |

## Proposed Solution

| Layer | Decision |
| --- | --- |
| AWS | One Pulumi (Python) project `pulumi/clusters` with `test` and `prod` stacks: VPC, EC2 with k3s, Elastic IPs, security groups, S3, IAM, DLM, EC2 recovery, Route53 records and health checks. No EKS, no load balancers, no NAT, no managed databases, no ECR. |
| Clusters | Test: one t4g.xlarge Spot instance. Prod: two m7g.large on-demand instances in one AZ (k3s server with embedded etcd, one agent). Pull-based Argo CD in core mode. |
| Data | CloudNativePG cluster `pg` (PostgreSQL 19), one database and login per service, PgBouncer for the PHP services, pgBackRest backups to S3 with PITR. Kafka (plain StatefulSet) and two Valkey instances. |
| Edge | agentgateway (fallback Traefik) on k3s ServiceLB with Elastic IPs; TLS passthrough with PROXY protocol v2 for the API; static Route53 records; HTTP-01 certificates. |
| Delivery | A library chart per service, an ApplicationSet that discovers deployable repositories, test follows `main`, prod follows `deploy/prod`, canary with automatic abort, rollback by ref reset, exposure by flags. |
| Supply chain | Multi-arch images by digest, SBOM, provenance, cosign keyless and key signatures, policy-controller and admission policies, Sealed Secrets with one fixed key per environment. |
| Observability | VictoriaMetrics, VictoriaLogs, Vector, Alertmanager and alert-bridge to GitHub issues, with short retention and evidence attached. |
| Portability | The same charts on any on-prem cluster, with cloud-specific parts behind values switches and CI installs on kind and k3d. |
| Migration | Prod is built early (P1) and rehearsed with no users. Backends are greenfield if A1 is true. crm and website move by a DNS switch with a 14-day frozen Terraform rollback. Legacy repositories are archived after a human teardown. |

## Goals

| ID | Goal |
| --- | --- |
| G1 | Run every deployable service on Kubernetes in test and prod from one set of charts. |
| G2 | Stay under the $300 monthly budget for test and prod together, including the existing security baseline. |
| G3 | Make releases zero-downtime, with automatic abort and rollback by a git action, and with prod running the exact commit that soaked in test. |
| G4 | Keep the platform fully open source (OSI licences only) and installable on any on-prem Kubernetes. |
| G5 | Replace MongoDB-based persistence with PostgreSQL 19 for every service, keeping the design ready to scale out. |
| G6 | Make data and state recoverable: tested restores, PITR, etcd snapshots, Kafka recovery. |
| G7 | Move the live static sites with no downtime and a tested rollback. |
| G8 | Retire the legacy infrastructure repositories safely: nothing is destroyed before a human verifies and approves it. |
| G9 | Reduce the backlog to the real work: close the 166 legacy items and open the epics E0 to E35. |
| G10 | Rehearse every release mechanism on real prod before any user exists. |

## Success Metrics

| ID | Metric | Target | Measured by | Goal |
| --- | --- | --- | --- | --- |
| M1 | Cloud cost ledger (test plus prod plus baseline) | At or under $300 per month; planning value about $219 on demand ($179 with Savings Plan) plus a baseline of $10 to $40 | P0 Cost Explorer baseline; P5 cost report | G2 |
| M2 | Delivery timeline | P0 to P5 in 17 to 20 weeks | Phase exit records | G1 |
| M3 | Zero-downtime cutover | Zero failed requests attributable to rollout in the rolling-restart-under-load test; crm and website switched by DNS with no visible outage | Load test in test and prod; k6 probes | G3, G7 |
| M4 | Restore drills | A PostgreSQL PITR drill passes in P1; a monthly automated restore drill from P3 reports to a GitHub issue; Kafka restore drill passes in P1; etcd snapshot restore works in P1; Pulumi state restore drill monthly | Drill records, `restore-drill` issues | G6 |
| M5 | Node-loss RTO | 5 to 15 minutes on unclean node loss, measured in the P1 drill on prod | P1 drill record | G3, G6 |
| M6 | Rollback speed | Canary abort in seconds; ref reset effective within one Argo sync (under 3 minutes); flag kill in minutes | Rehearsal in P2 | G3 |
| M7 | Promotion integrity | 100 % of prod deployments come from a `deploy/prod` commit that passed test soak (default 2 hours, never below 1 hour) | Commit statuses and tags | G3 |
| M8 | Supply chain | 100 % of images in service namespaces are referenced by digest and signed; unsigned, branch-built, unlisted-repo and `workflow_dispatch` builds are rejected | Admission fixture tests and P1 exit test | G4 |
| M9 | Portability | Umbrella chart installs on kind and k3d in CI for every platform PR; a denied network connection fails | `platform-ci.yml` | G4 |
| M10 | Licence compliance | Zero non-OSI components; licence table published per release | Licence table review | G4 |
| M11 | Data move correctness | Dual-read, row-count and checksum checks pass in the rehearsal (when a store holds data); isolation test shows one login cannot read another database | Rehearsal reports, E25 spike | G5 |
| M12 | Backlog | 166 legacy items closed; 5 legacy repositories archived with no human losing access | Issue counts, P5 exit | G8, G9 |
| M13 | Memory | Prod platform and apps fit in about 7.85 GB of 16 GB; each node stays under about 6.5 GB of requests | P0 and P3 measurements | G2 |

## Scope

### In scope

- The AWS layer: the `pulumi/clusters` project, Route53 zone import, IAM and S3 for backups, removal of SQS and ECR.
- Two k3s clusters and the in-cluster platform (Argo CD, Rollouts, policy-controller, cert-manager, Sealed Secrets, edge, observability, flags, CloudNativePG, Kafka, Valkey, kubernetes-replicator, system-upgrade-controller, alert-bridge).
- The library chart `vilna-service`, the umbrella chart `vilna-platform` and the reusable workflows.
- The repository layout for bootstrap-infrastructure and every deployable service repository.
- Argo CD discovery, `deploy/prod` promotion, abort, rollback and hold.
- Per-service migration of notification-service, api-gateway-service, user-service, core-service, crm and website, and the deploy contract in both templates.
- The Doctrine ORM moves of user-service and core-service to PostgreSQL, the shard-ready rules and the Citus CI guard.
- Data and state migration, cutover, human teardown and archive of the five legacy repositories.
- Local k3d and Tilt development, on-prem portability and the client distribution checklist, arm64 images, the cost ledger.
- Issue and pull request clean-up in the six infrastructure repositories, and the new epics.

### Out of scope

- The devops-sdlc plugin rewrite (revised after this strategy).
- The core-service roadmap for nested and dynamic per-tenant fields (E35) is a product feature, tracked but not part of migration phases P0 to P5.
- Traces (deferred), A/B analysis job and evaluation-event exporter (deferred), automation of the expedited promotion path, the 24 h `schema-change` soak label, the digest cross-check fallback, the SNS ingest into alert-bridge, the Kafka Connect S3 sink, and drill automation before P3 (all deferred in §8).
- Per-PR preview environments (decision D3 recommends none).
- CloudFront in front of the static sites (optional, later, as a new Pulumi resource).
- High availability: prod is single AZ with single database instances by design; a second server for etcd quorum is not bought.
- Shipping Pulumi to clients.
- Backlog triage of website, crm, php-service-template and ui-toolkit (a separate P0 task that needs GitHub access).

## Constraints

| Constraint | Source |
| --- | --- |
| Teardown, destruction of old resources, and every step that changes ownership of a resource are human-only. Agents never run them. | Strategy §6, §7 |
| No merge without the product owner. The product owner's rule: finish pull requests one at a time and do not flood GitHub Actions. | Strategy §9.1; project notes |
| Hard budget of $300 per month for test and prod, two AWS accounts, Route53 DNS. | Binding decisions |
| Fully open source: OSI licences only; no SSPL, BSL or source-available components. Copyleft is allowed when OSI-approved and noted. | Binding decisions, §3.11 |
| Language policy: every platform component is Rust or Go, except our own PHP and TypeScript products and four accepted exceptions (PostgreSQL with PgBouncer, Valkey, Apache Kafka, pgBackRest). | §3.11 |
| Pulumi (Python) is the only AWS IaC. Git-only writes. No environments repository. | Binding decisions |
| PostgreSQL 19 gate R40: prod runs 19 only when 19.1 or later is released and CloudNativePG 1.31 is stable; otherwise 18 and a later `pg_upgrade`. | §3.2, R40 |
| core-service waits for security issues 330, 332, 335, 343 and 344 before any public route or prod promotion. | §5.7 |
| notification-service has no AWS services of its own; a separate agent session owns its pull requests, so changes need coordination. | Binding decisions, §5.2 |
| Rate limiting and CORS belong to api-gateway-service. The product owner must confirm before any existing in-app throttle is removed. | §3.6 |
| Protected configuration is changed only by a maintainer under the approval label, never by an agent. | Repository rules |
| No static AWS credentials in workflows; use OIDC roles. Planning artifacts live in `specs/<slug>/`. | `AGENTS.md` |
| Nothing is imported, drained or torn down before the A1 inventory result is recorded. | §2, §10.3 |
| Zero downtime for live sites and for backend releases. | §5, §7 |

## Affected Repositories and Epic Ownership

Epic numbers are those of §9.3.

| Repository | Role in the migration | Owned epics | Phase |
| --- | --- | --- | --- |
| bootstrap-infrastructure | Platform repository: AWS Pulumi, add-ons, charts, workflows, local k3d, policy | E0 tracker; E1 AWS layer; E2 databases; E3 edge and DNS; E4 add-ons and pins; E5 Kafka and Valkey; E6 supply chain; E7 charts; E8 Argo CD discovery and promotion; E9 observability and guardrails; E10 local k3d and Tilt; E11 decommission; E21 ORM spike; E22 database operations; E23 portability; E24 arm64; E25 PostgreSQL spike; E26 edge spike; E27 Kafka chart; E28 flags spike; E29 k3s operations; E30 inventory and cost baseline; E31 backup spike | P0 to P5 |
| rust-service-template | Reference deploy contract for Rust services | E12 | P1 to P2 |
| php-service-template | Reference deploy contract and shared Kafka Messenger transport | E13 | P1 to P3 |
| user-service | Runs on Kubernetes; PostgreSQL through the ORM move | E14, E33 | P3 |
| core-service | Runs on Kubernetes after security blockers; PostgreSQL through the ORM move; shard-ready rules; roadmap | E15, E32, E34, E35 (E35 outside the phases) | P3 |
| api-gateway-service | Chart, TLS passthrough, PROXY v2, certificate reload, SQS removal, ADR 0028 amendment | E16 | P2 |
| notification-service | Moves onto the library chart and Rollouts; first pilot | E17 | P2 |
| crm | Served by static-web-server; DNS switch | E18 | P4 |
| website | Served by static-web-server; DNS switch | E19 | P4 |
| ui-toolkit | Cosign-signed release tarballs only; not deployable | E20 | P4 or earlier |
| Legacy infrastructure repositories: user-service-infrastructure, crm-infrastructure, website-infrastructure, api-gateway-infrastructure (named `api-gateway-service-infrastructure` in the planning request; see Open Items), infrastructure-template | Archived after human teardown | E11 (in bootstrap-infrastructure) | P5 |

## Phases (summary of §8)

| Phase | Duration | Purpose |
| --- | --- | --- |
| P0 Decide | 2 weeks | A1 inventory and decision, spikes (ORM, PostgreSQL 19 cluster, backup plugin, edge, flags, cost, arm64 and memory), issue clean-up |
| P1 Clusters and platform | 3 weeks | Both clusters, all add-ons, drills (PITR, Kafka restore, node loss, etcd restore), admission test, Route53 zone imports |
| P2 Pilot to prod | 3 weeks | notification-service and api-gateway-service in test then prod with zero users; promotion, abort, rollback and hold rehearsed; policies enforced |
| P3 PHP services | 7 to 9 weeks | user-service then core-service, ORM moves, Kafka, flags, restore-drill CronJob |
| P4 Static sites | 2 weeks plus a 14-day soak | crm and website in cluster, DNS switch, frozen Terraform rollback |
| P5 Decommission | 2 to 3 weeks, overlapping the soak | Human teardown, repository archive, issue clean-up, cost check |

## Risks (top items; the full register of 40 is in `architecture.md`)

| Risk | Rating | Handling |
| --- | --- | --- |
| R1 Assumption A1 is wrong | Medium likelihood, high impact | P0 inventory is a hard gate; A1-false branch ready. |
| R4 ORM move changes behaviour; R39 it lengthens P3 | Medium, high | Behaviour-pinning tests first; spike E21 early. |
| R17 and R37 Unclean node loss and single database instance | Medium, high | EC2 recovery, taint runbook, P1 drill; accepted for the budget. |
| R35 pgBackRest plugin is experimental | Medium, high | Spike E31; Barman fallback; drills. |
| R40 PostgreSQL 19 readiness | Low, medium | Gate; prod starts on 18 if needed. |
| R14 Human access lost with Terraform IAM stacks | Medium, high | Access inventory, rebuild or retire decision, P5 exit check. |
| R23 Licence drift | Low, high | Reviewed licence table in every platform PR. |

## Assumptions

| ID | Assumption |
| --- | --- |
| A1 | No live backend exists until the P0 inventory says otherwise. This is the plan's blocking assumption. |
| Assumption BP-1 | The first PostgreSQL 19 availability gate (19.1 and CloudNativePG 1.31 stable) is evaluated at the start of P3, when prod data would first move. |
| Assumption BP-2 | The planning values for availability, RPO and latency in the PRD are placeholders until the product owner or P2 measurements replace them (see `research.md` AP-1, AP-2, AP-4). |
| Assumption BP-3 | ui-toolkit signed tarballs (E20) can be delivered in P4 or earlier because the strategy assigns no phase to E20. |

## Open Items for Readiness Review

1. A1 inventory and the per-service A1 decision (P0 exit).
2. D1 (allowed AWS services), D3 (preview environments), H5 (Savings Plan after 4 to 6 weeks of usage).
3. The legacy repository name `api-gateway-infrastructure` versus `api-gateway-service-infrastructure`.
4. The S3-feed decision for website-infrastructure pull request 126.
5. The stale "PostgreSQL 18" cells in strategy §3.2 (this bundle follows PostgreSQL 19).
6. Licence of alert-bridge and of the Dalibo plugin.
