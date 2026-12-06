# Research: Kubernetes-native platform migration (issue 307)

| Field | Value |
| --- | --- |
| Status | Draft for readiness review |
| Date | 2026-12-06 |
| Source | `migration-strategy.md` v1.0 (approved by the product owner on 2026-12-06) |
| BMAD phase | 1. Analysis (technical and domain research) |
| Next artifact | `product-brief.md` |
| Citation form | A bare `§n.n` names a section of `migration-strategy.md`. `svc-php §1.4` and similar names an inventory report listed under "Sources" in the strategy. |

## Summary

The strategy replaces the Terraform and Pulumi per-service stacks, the planned shared EKS cluster and the Strimzi Kafka plan of issue 307 with one Kubernetes-native platform. The platform is two k3s clusters (test and prod) on plain EC2 in the two existing AWS accounts, with every other capability running in the cluster from one set of Helm charts. The decision base is fixed by the product owner and is not re-opened (§Binding decisions): a Kubernetes-native target, OSI licences only, any on-prem Kubernetes as a supported target, a hard budget of $300 per month, k3s in both environments, in-cluster databases on CloudNativePG with plain PostgreSQL 19 for every service, and git-only writes.

This document does three things for the later BMAD phases:

1. It records the current state of every repository that the migration touches (§2, §5).
2. It records each technology choice together with the alternatives that were rejected and the reason (§3).
3. It lists the facts about versions and licences exactly as the strategy states them, the assumptions that the plan rests on, the open questions, and the contradictions and gaps found while reading (end of this document).

All version and licence facts below are quoted from the strategy. They have not been independently verified for this document. The strategy itself asks for verification in the P0 spikes (§8) and in the per-release licence table (§3.11).

## Scope and method

| Item | Statement |
| --- | --- |
| In scope for research | AWS layer, in-cluster platform, repository layout, promotion, per-service migration, data and state, cutover, phases, issue clean-up, risks (§Scope row of the header table). |
| Out of scope | The devops-sdlc plugin rewrite. Its plan is revised after this strategy (§Next steps, item 4). |
| Method | The whole strategy (1191 lines) was read. Facts were grouped by repository and by technology area. Every table row below cites its strategy section. |
| Evidence limit | The strategy rests on seven working inventory reports written on 2026-12-05 that are not committed anywhere (§Sources). Neither side of the main report conflict used AWS credentials (§2). |

## Current state

### Summary of the five-line current state (§1.1)

1. Whether any backend service runs on AWS today is unverified. Most reports infer "not deployed" from code and issues. One report (`svc-php §1.4`, `§4`) says user-service prod is Amazon DocumentDB with real data on a legacy ECS runtime.
2. Live today: the website and the CRM as static S3 plus CloudFront sites (`vilnacrm.com`, `app.vilnacrm.com` and their test twins), managed by Terraform and Terraspace with a large CodePipeline, CodeBuild, Lambda and SNS layer.
3. bootstrap-infrastructure is live in both accounts (test 891377212104, prod 933245420672). It is an IAM, governance and CI control plane with about 24 IAM principals and 55 policies, and has no compute, network or database.
4. Kubernetes readiness varies. notification-service already has a Helm chart and signed GHCR images and uses no AWS. api-gateway-service has plain Kubernetes YAML plus platform YAML for Strimzi, Valkey and Loki, but still carries SQS. The two templates, user-service and core-service are SQS and AWS coupled and have no chart.
5. The issue backlog is mostly legacy: 241 open items across the six infrastructure repositories, of which 166 should close (§9.2).

### Inventory per repository (§2, §5, §1.3)

| Repository | Runs today | IaC today | AWS resources | Data or state of record | Kubernetes readiness | End state (§1.3) |
| --- | --- | --- | --- | --- | --- | --- |
| bootstrap-infrastructure | Pulumi platform, operator and governance stacks, live in both accounts | Pulumi (Python), S3 state with KMS | State buckets and replicas, KMS keys, Secrets Manager (CI config), IAM (OIDC, CI roles, boundaries, seed registry), AWS Backup (vault lock), CloudTrail, EventBridge to SNS to SQS alert queue, GuardDuty, Security Hub, Config, Budgets, a runner ECR repo | Pulumi state of every stack, audit logs, KMS keys | Not a deployable service | KEEP, extended into the platform repository |
| infrastructure-template | Nothing deployed; CI and template-sync workflows active | Pulumi scaffold (metadata only) | None | Possibly an empty dev stack | n/a | ARCHIVE; policy pack and guardrail scripts move to bootstrap |
| user-service-infrastructure | Metadata stack (test and prod), scheduled drift, PR-comment controller | Pulumi | Possibly 2 ECR repos, SES identity `user.vilnacrmtest.com`, 3 DKIM CNAMEs (test only) | Stack state in a bootstrap-owned bucket | n/a | ARCHIVE after state export, inventory, any dump and restore, and a human teardown |
| api-gateway-infrastructure (the strategy's name; see the gaps list) | Nothing | Pulumi sample | Maybe a sample bucket `my-bucket` | None | n/a | ARCHIVE after a human confirms the bucket is absent or deleted |
| crm-infrastructure | Live pipelines and hosting | Terraform and Terraspace, S3 state and DynamoDB lock per account | S3, CloudFront, WAFv2, ACM, Route53 zone, CodePipeline, CodeBuild, Lambda, SNS, Chatbot, Synthetics, alarms, IAM | Terraform state, log buckets | n/a | ARCHIVE after the Route53 zone import and the DNS switch, with a 14-day frozen rollback |
| website-infrastructure | Live pipelines and hosting | Terraform and Terraspace | Same module set as crm (apex zone, 54 IAM policies, 16 roles, 2 users) | Terraform state, log buckets | n/a | ARCHIVE, same conditions as crm |
| website | S3 and CloudFront, `vilnacrm.com` and `vilnacrmtest.com` | Terraform in website-infrastructure | See website-infrastructure | None (rebuildable); log buckets kept 365 days | Needs a runtime-config seam and static-web-server packaging (§5.6) | KEEP; gains chart, values, release file, Tilt fragment, workflows |
| crm | S3 and CloudFront, `app.vilnacrm.com` and `app.vilnacrmtest.com`; a GHCR image is built and signed but not served | Terraform in crm-infrastructure | See crm-infrastructure, plus per-PR sandbox pipelines | None | Init-container runtime-config pattern exists; needs static-web-server image and flag move (§5.5) | KEEP |
| user-service | Unverified, probably not deployed (conflict, see A1) | Pulumi, metadata only | Possibly ECR, SES, DKIM (test) | None live; if applied: DocumentDB, keys, Redis, SQS | SQS and AWS coupled, no chart, Doctrine ODM on MongoDB (§5.4) | KEEP; Doctrine ORM on PostgreSQL (E33) |
| core-service | Never deployed; no infra repo, no publish workflow | None | None | None | SQS coupled, Mercure, secrets in image, Doctrine ODM (§5.7) | KEEP; Doctrine ORM on PostgreSQL (E32) |
| api-gateway-service | Probably never deployed (unverified); plain Kubernetes YAML exercised on kind only | Kubernetes YAML in repo | Possibly the sample bucket | Production PostgreSQL location unknown | Kubernetes YAML, Strimzi, Valkey and Loki platform YAML, SQS client inherited from the template (§5.3) | KEEP; thin chart, TLS passthrough, PROXY protocol v2 |
| notification-service | Never deployed; Helm chart and signed GHCR image and chart exist | Helm chart in repo | None, by design | Kafka and a 1-day Valkey history | Already chart-shaped and AWS-free (§5.2); chart templates named `*.yaml.txt` because of a protected lint rule | KEEP; moves onto the library chart |
| ui-toolkit | GitHub Releases and GitHub Pages | None | None | None | Library, not deployable | KEEP, not deployable; signed tarballs only (E20) |
| rust-service-template, php-service-template | Template repositories with template-sync | n/a | n/a | Their databases stay PostgreSQL (Rust) | Carry the reference chart, Tilt fragment and workflows after E12 and E13 | KEEP |

### Conflict between the inventory reports (§2, A1)

| Side | Claim | Evidence quality |
| --- | --- | --- |
| user-service-infra §1.3, svc-rust §3 | Not deployed. The ECS, ALB, DocumentDB, ElastiCache and SQS design was never applied. Workload PR 19 state is unverified. The gateway production PostgreSQL location is unknown. | Inferred from code and issues, no AWS credentials. |
| svc-php §1.4, §4 | user-service prod today is DocumentDB with real data and a legacy ECS runtime. The report plans an SQS drain, a DocumentDB state move and a weighted cutover. | No AWS credentials either. |

Resolution in the strategy: no side is picked. Assumption A1 ("no live backend") is verified by a human read-only inventory in P0, and P0 ends with a recorded A1-true or A1-false choice per service (user-service, api-gateway-service). A1-true is the greenfield plan (§5). A1-false adds the dump-and-restore branch (§5.8, §6).

## Technology decisions and rejected alternatives

Each row cites the strategy section that holds the reasoning. "Spike" means a P0 spike decides or confirms the choice (§8).

### Platform substrate and AWS layer

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| Kubernetes distribution | k3s on plain EC2 in both environments. Test: one t4g.xlarge Spot instance (a t4g.large if the P0 memory measurement allows). Prod: two m7g.large on-demand instances in one AZ (k3s server with embedded etcd, one agent, both run workloads). | EKS (the plan of issue 307), managed node group, Karpenter, VPC CNI, EKS Pod Identity, a rehearsal cluster, t4g for prod | The hard budget of $300 per month. EKS control plane, NAT gateway and load balancers do not fit. t4g.large has a 30 % baseline per vCPU and unlimited mode bills the surplus, so it is rejected for prod. m7g has no CPU credits. | §1.2, §3.2, §3.4, §10.2 |
| IaC | One new Pulumi project `pulumi/clusters` (stacks `test` and `prod`), Python, in bootstrap-infrastructure. Existing `/pulumi test and prod plan and up` controller keeps gating AWS changes. | Terraform and Terraspace for new work, per-service Pulumi stacks, an environments repository | Pulumi (Python) is the only AWS IaC (binding decision). Per-service stacks disappear with the legacy repositories. | §3.2, §4.1 |
| Node autoscaling | None. HPA inside fixed nodes. An extra Spot agent by documented runbook. cluster-autoscaler only as a client switch. | Karpenter, cluster-autoscaler by default | Capacity is fixed at this scale and budget. | §3.4, §3.12 |
| Workload identity | No IRSA or Pod Identity. IMDSv2 hop limit 1 and a NetworkPolicy deny for `169.254.169.254`. Scoped S3 access keys in Secrets for the pods that need AWS. | IRSA on k3s (later option behind a switch) | Same path as on-prem. No pod needs the instance profile. | §3.2, §3.12 |
| Load balancers and egress | None: k3s ServiceLB on the node Elastic IPs; no NAT gateway; public subnet only | ALB, NLB, NAT gateway, WAF, CloudFront by default | Budget. CloudFront is optional and later, as a new Pulumi resource for static hosts only. | §3.2, §3.6 |

### Data tier

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| Relational engine | CloudNativePG (Apache-2.0) running plain PostgreSQL 19 for every service: one cluster `pg` per environment, one database and one login per service (`core`, `users`, `gateway`). | TiDB, MongoDB Community and Percona Server for MongoDB, FerretDB with the DocumentDB extension, Citus from day one, YugabyteDB, ScyllaDB, Couchbase, ArangoDB, SurrealDB, Valkey as primary store | TiDB: minimum production size is 2 TiDB, 3 PD and 3 TiKV, a 1+1+1 setup needs about 4 to 6 GB, gives no HA, would push prod to about $280 to $340 per month, speaks MySQL so the gateway sqlx code would need rewriting. MongoDB and Percona: SSPL, not OSI. FerretDB: a translation layer and second API for no gain once both PHP services use the ORM. Citus: plus 1 to 2 GB, not managed by CNPG, ties major upgrades. YugabyteDB: needs 3 or more nodes. Others: not OSI. Valkey as primary: RAM-bound, no constraints, loss window of about 1 s. | §3.2, §3.13 |
| Pooling | CNPG Pooler (PgBouncer, transaction mode) for the two PHP services. The gateway connects directly in session mode. | A pooler for the gateway; PgDog now | The gateway uses advisory-lock leadership, `LISTEN` and `NOTIFY` and session state. PgDog (Rust, AGPL) is a later option only. | §3.2, §3.11 |
| Backups | pgBackRest (C, MIT) through Dalibo's CNPG-I plugin, S3 or any S3-compatible store. Spike E31 decides. Fallback: the official Barman Cloud plugin (barman-cloud tools are Python). | In-tree `barmanObjectStore` (deprecated); WAL-G (Go, mature, but no CNPG-I plugin exists and writing one is not planned) | Language policy and maturity trade-off. The Dalibo plugin is experimental and S3-only today. | §3.2, §3.11, R35 |
| PostgreSQL version | 19 in local, CI and test from P0 on CloudNativePG 1.31. Prod on 19 only when 19.1 or later is released and CNPG 1.31 is stable; else prod starts on 18 and moves with in-place `pg_upgrade`. | PostgreSQL 18 as the plan of record (draft 7) | Product owner moved to 19 in version 1.0; gates recorded as R40. | §3.2, §History |
| ORM | Doctrine ORM on PostgreSQL for user-service (E33) and core-service (E32) | Keeping Doctrine ODM on MongoDB | Removes the MongoDB API from the target. Cost: 5 to 7 engineer-weeks on the P3 critical path (R39). | §5.4, §5.7, §9.3 |

### Edge, DNS and TLS

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| Edge gateway | First agentgateway (Rust, Apache-2.0, Gateway API conformant, v1.0 in March 2026). Fallback Traefik (MIT, bundled with k3s). Envoy Gateway only if both fail. P0 spike E26 and an ADR decide. | Envoy Gateway by default; AWS load balancers | Must drive HTTPRoute weights for Argo Rollouts, support TLSRoute passthrough and PROXY protocol v2, SSE idle timeouts, a local rate limit and arm64 images. | §3.6, §3.11 |
| TLS path for the API | TLS passthrough with PROXY protocol v2 to api-gateway-service, which terminates TLS itself | A TLS-terminating proxy in front of the gateway | Keeps gateway ADR 0028 ("no proxy on the hot path"). Needs gateway features tracked in E16: PROXY v2 and certificate reload. | §3.6 |
| DNS | Static Route53 multivalue A records owned by Pulumi, TTL 60 s, two health checks in prod | external-dns, DNS failover through a load balancer | external-dns is a client switch only. Detection about 30 s plus TTL gives up to about 2 minutes of partial impact. | §3.6, R20 |
| Certificates | cert-manager with Let's Encrypt over HTTP-01 through the edge | DNS-01 (client switch), private CA (client switch for air-gapped) | No cloud credentials needed. | §3.6, §3.12 |
| Static sites | static-web-server (Rust) images served in cluster for crm and website, cutover by DNS switch | Keeping S3 plus CloudFront; importing CloudFront, ACM, WAF and buckets into Pulumi | Self-contained product for clients (decision D2). Only Route53 zones and records are imported. The Terraform stack stays frozen 14 days as the rollback. | §5.5, §6, §10.3 |

### Eventing and caches

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| Kafka | Apache Kafka 4 (Apache-2.0) as a plain StatefulSet, one KRaft combined broker, RF 1, official `apache/kafka` JVM image pinned by digest, topics, ACLs and SCRAM users from a `kafka-provision` Job in the library chart | Strimzi (a Java operator costing 0.6 to 0.9 GB), Redpanda (BSL), Tansu (watch item), SQS | The gateway's fenced transactional outbox and `read_committed` consumers tie it to Kafka. No non-Java broker of equal maturity has an OSI licence. Kafka is the one JVM component and an accepted language-policy exception. | §3.9, §3.11 |
| Kafka local profile | `apache/kafka-native` allowed in local k3d only | Native image in test or prod | Apache does not support it for production. | §3.9 |
| Valkey | Two small instances per environment: standalone `valkey` (key prefixes per service) and `valkey-history` (1-shard cluster mode, notification history) | A shared cluster-mode Valkey with hash-tag refactors; Valkey as primary store | No code change in the PHP services and the gateway. notification-service already uses Valkey Cluster. | §3.9, §3.13 |
| Secret copying | kubernetes-replicator (mittwald, Go, Apache-2.0) | Reflector (C#); per-namespace credentials created by a chart Job | Language policy; a Job would need a second source of the same secret and database-owner rights in every namespace. | §3.5, §3.11 |

### Delivery, supply chain and secrets

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| GitOps | Argo CD in core mode (no UI, no Dex, no API server) per cluster, pull model, ApplicationSet with SCM provider matrix and git files generators, Argo Rollouts with the Gateway API plugin for edge-routed sites | Push deploys, one central Argo CD, Argo CD Image Updater write-back | Pull model needs no cross-cluster credentials and CI never needs the kube API. Image Updater commits without PR checks. | §3.3, §4.3, §4.4 |
| Promotion | Test follows `main`; prod follows protected `deploy/prod`, fast-forwarded by the org GitHub App after canary and soak in test | An environments repository; per-environment digest-copy PRs; OCI-only promotion | Prod runs the exact commit that ran in test; one write per release; plain git history. Known gap: `values-prod.yaml` changes are first exercised in prod. | §4.4 |
| Image verification | sigstore policy-controller (`ClusterImagePolicy`) plus Kubernetes ValidatingAdmissionPolicy (CEL); fixture tests in k3d | Kyverno | Kyverno is on the not-used list (§3.3). The strategy gives no separate argument beyond the slim-platform rule and the Rust or Go language policy; recorded as a gap below. | §3.3, §3.10 |
| Signing | cosign keyless (GitHub OIDC, Fulcio, Rekor) and a cosign key signature on every release artifact; SBOM (syft) and SLSA provenance attestations | Keyless only | An air-gapped client cannot reach Rekor or the sigstore TUF root and needs a key authority and a custom trust root. | §3.10, §3.12 |
| Registry | Public GHCR for images and OCI charts, by digest | ECR everywhere; ECR pull-through | The product is open source; no pull credentials. Accepted risk R10. | §3.10, R10 |
| Secrets | Sealed Secrets with one bring-your-own fixed key per environment, auto-renew off, stored offline (two custodians) and in Secrets Manager | Controller-generated rotating keys with key-backup CronJob; external secret stores | One fixed key makes backup trivial and a rebuilt cluster unseals existing secrets. Risk R12. | §3.7 |

### Observability and flags

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| Metrics and logs | VictoriaMetrics single node plus vmagent, vmalert, Alertmanager and the VictoriaMetrics operator (CRDs only for `ServiceMonitor` and `PrometheusRule`); VictoriaLogs plus Vector. Retention prod 7 d metrics and 3 d logs, test 3 d and 2 d. | kube-prometheus-stack, Loki, Tempo, OTel Collector, Grafana Alloy, CloudWatch Logs | Memory and slim platform. AI agents monitor continuously and evidence is attached to the GitHub issue, so long retention is not needed. VictoriaLogs accepts the Loki push API, so the gateway's audit lane keeps working. | §3.3, §3.8 |
| Dashboards | Optional Perses (Apache-2.0), off by default | Grafana (AGPL-3.0, OSI copyleft) as default | Copyleft stays out of the default client bundle. | §3.8, §3.11 |
| Traces | Deferred. W3C trace-context propagation and trace id in logs so traces can be added later. GreptimeDB (Rust, Apache-2.0) is a candidate to evaluate. | Tempo | Memory budget. | §3.8 |
| Feature flags | OpenFeature SDKs with the GO Feature Flag relay proxy (Go, MIT). Definitions in git per service and environment, changed by pull request only. Guardrails by our own automation (vmalert plus alert-bridge flag-kill PR). | GrowthBook (needs the MongoDB API; image includes enterprise-licensed directories), flagd (not needed) | One flag product for us and clients; no database, no UI, about 50 MB. GO Feature Flag has no guardrail metrics, safe rollouts, sequential testing, CUPED or bandits (R26). | §3.8, §3.11 |
| Alert intake | Alertmanager to alert-bridge (Rust, ours) to a GitHub issue with evidence. AWS-side events by email or EventBridge API destination to `repository_dispatch` until a later SNS ingest. | The bootstrap SQS triage workflow (issue 190) | SQS leaves the target entirely. | §3.2, §3.8 |

### Tenancy and network policy

| Area | Chosen | Rejected or deferred | Reason stated in the strategy | Source |
| --- | --- | --- | --- | --- |
| Service-to-service | ClusterIP plus NetworkPolicy enforced by the k3s embedded kube-router controller; no mesh; mTLS only where a protocol already uses it | A service mesh; a CNI with FQDN policy (recorded decision if ever needed) | Budget and memory. Egress is defined by destination class because the controller supports only CIDR, selector and port rules. | §3.5, §3.6 |
| Namespaces | One per service named after the service, plus platform namespaces; one Argo CD AppProject per service | A single `vilna-<env>` namespace (the earlier plugin plan) | Tenant isolation and least-privilege AppProjects. | §3.5, §Sources |

## Version and licence facts as stated in the strategy

The table lists facts as the strategy states them. The strategy requires a reviewed licence table in every platform PR that changes `versions.yaml` and publishes it with each release (§3.11, §3.12).

| Fact | Value stated | Source |
| --- | --- | --- |
| Rust toolchain of Rust services | 1.99.1 (from the repository instructions of the Rust repositories, not from the strategy) | repository instructions |
| PostgreSQL 19 release | Released 19 November 2026, supported until about November 2031 | §3.2 |
| PostgreSQL 19 features used | `io_method = worker` (asynchronous I/O), data checksums on, `REPACK CONCURRENTLY`, parallel index autovacuum, logical replication of sequences, `WAIT` on standbys | §3.2 |
| CloudNativePG | 1.31 required for PostgreSQL 19; the 1.30 line supports 15 to 18 only; image tag pinned in full (for example `19.x-system-trixie`, no bare `:19`) | §3.2 |
| Prod PostgreSQL gate | PostgreSQL 19.1 or later released and CNPG 1.31 stable | §3.2, R40 |
| pgBackRest | 2.59.2 or later supports PostgreSQL 19; MIT | §3.2, §3.11 |
| Dalibo CNPG-I plugin (`cnpg-plugin-pgbackrest`) | Experimental, S3-only; licence verified in the P0 spike | §3.2, §3.11 |
| Barman Cloud plugin | Apache-2.0 plugin (Go); barman-cloud tools GPL-3.0 (Python), in a separate sidecar, not linked | §3.11 |
| Apache Kafka | 4.x, Apache-2.0, JVM image, heap 512 MB (up to 1 GB), `apache/kafka-native` local only | §3.9, §3.11 |
| Valkey | BSD-3-Clause, C | §3.11 |
| agentgateway | Rust, Apache-2.0, Gateway API conformant, v1.0 in March 2026 | §3.6 |
| Traefik | Go, MIT, bundled with k3s | §3.6, §3.11 |
| Argo CD, Argo Rollouts, cert-manager, Sealed Secrets, policy-controller, k3s, kubernetes-replicator, system-upgrade-controller, metrics-server | Go, Apache-2.0 | §3.11 |
| Argo CD OCI digest pinning | Depends on the Argo CD version; verified in P2, else a PreSync digest check | §4.3 |
| VictoriaMetrics, VictoriaLogs | Go, Apache-2.0 (enterprise-only features not needed) | §3.11 |
| Vector | Rust, MPL-2.0 | §3.11 |
| GO Feature Flag relay proxy | Go, MIT, no paid tier | §3.8, §3.11 |
| static-web-server | Rust, Apache-2.0 or MIT | §3.11 |
| alert-bridge | Rust, ours; licence chosen before the first client release | §3.11 |
| AGPL-3.0 items kept out of the default bundle | Grafana, k6, Garage, Citus, PgDog, ParadeDB `pg_search` | §3.11 |
| Excluded for licence reasons | MongoDB Community and Percona (SSPL since 16 October 2018), Redpanda (BSL), MinIO (community edition moved to source-only and maintenance in late 2025), ScyllaDB, Couchbase, ArangoDB, SurrealDB | §3.11, §3.13 |
| Add-on adoption rule | A version must be at least 14 days old when adopted; one pin file `platform/versions.yaml`; Renovate opens one PR per bump | §3.3 |
| k3s adoption rule | A new Kubernetes minor is adopted within 90 days of its k3s release; test first, prod two weeks later | §3.3 |

## Cost and sizing facts (§10.2)

| Item | Stated value |
| --- | --- |
| Budget | Hard $300 per month for test and prod together, two AWS accounts |
| Test per month | About $73 (t4g.xlarge Spot about $60, range $45 to $65); about $43 if a t4g.large Spot fits |
| Prod per month | About $146 on demand; about $106 with a 1-year EC2 Instance Savings Plan (decided only after 4 to 6 weeks of measured usage) |
| Both environments | About $219 on demand, about $179 with the Savings Plan |
| Existing security baseline | Live and not yet costed; estimate $10 to $40, confirmed in P0 from 3 months of Cost Explorer per account |
| Ledger total | About $229 to $259 on demand, $189 to $219 with the Savings Plan; headroom about $41 to $71 on demand |
| Prod memory estimate | About 7.85 GB of 16 GB (7.6 to 8.1 GB; 8.35 GB with a 1 GB Kafka heap); each node kept under about 6.5 GB of requests |
| Test memory estimate | About 5.8 GB of 16 GB on a t4g.xlarge |
| Transitional cost | Old line items fall to 0 only in P5, so the monthly total can exceed the ledger until then |

## Zero-downtime and operational patterns that the strategy fixes

| Pattern | Statement | Source |
| --- | --- | --- |
| Baseline per service | 2 replicas in prod, 1 in test; PDB; hostname topology spread; startup, readiness and liveness probes with liveness independent of downstream services; `preStop` and grace longer than drain; canary with `maxUnavailable: 0`; expand and contract migrations as PreSync Job; N and N-1 API and event compatibility; new behaviour behind an OpenFeature flag | §5 |
| Canary type | Replica-ratio canary for services behind the gateway; Gateway API weights only for edge-routed sites | §3.3 |
| Automatic rollback triggers | 5xx ratio above max(0.5 %, 2 times baseline) over 5 minutes; p95 above 1.5 times baseline over 10 minutes; any restart in 15 minutes for the new revision; any SLO burn-rate alert; two failed synthetic probes; Kafka lag above threshold for 10 minutes; no data is Inconclusive and never promotes | §7 |
| Unclean node loss | RTO 5 to 15 minutes, using EC2 automatic recovery and the out-of-service taint runbook | §3.4 |
| Rollback speeds | Canary abort in seconds; ref reset effective within one Argo sync (under 3 minutes); flag PR within minutes | §4.4 |
| Teardown | Human-only, ordered, second reviewer, 14-day soak, state backends deleted after a final copy | §7 |

## Assumptions

Assumptions carried by the strategy are labelled A in the strategy. Assumptions added by this planning bundle are labelled "Assumption" in the text and numbered here for traceability.

| ID | Assumption | Origin | Effect if wrong |
| --- | --- | --- | --- |
| A1 | No live backend exists for user-service or api-gateway-service ("no live backend"). | Strategy §2, §10.3 | A1-false path (§5.8, §6) is added to P3. Blocks the plan until the P0 inventory is recorded. |
| A-PG | PostgreSQL 19.1 or later and CloudNativePG 1.31 stable exist when prod data moves (P3). | Strategy §3.2, R40 | Prod starts on 18 and moves with `pg_upgrade`. |
| A-PLUGIN | The Dalibo pgBackRest CNPG-I plugin passes spike E31 on PostgreSQL 19. | Strategy §3.2, R35 | Barman Cloud plugin becomes the backup path and Python the one added exception. |
| A-EDGE | agentgateway passes spike E26, otherwise Traefik, otherwise Envoy Gateway. | Strategy §3.6, R25 | Edge ADR records the fallback. |
| A-MEM | The memory estimates (prod about 7.85 GB, test about 5.8 GB) are close enough for the node sizes. | Strategy §10.2, R27 | The test node stays t4g.xlarge; prod gets an extra Spot agent by runbook. |
| A-ORM | The ORM move estimates (E33 3 to 4 engineer-weeks, E32 2 to 3) hold. | Strategy §3.2, R39 | P3 lengthens beyond 7 to 9 weeks. |
| A-FLAG | PHP, Rust and JS OpenFeature providers exist natively or through OFREP. | Strategy §3.8, R26 | A thin client is written. |
| A-ARM | Every base image has an arm64 build. | Strategy §3.4 | Image or base is replaced before P1. |
| A-SPOT | Spot interruption rate for the test node stays near 15 to 20 % of months. | Strategy §3.4, R18 | Test stability degrades; rebuild path used more often. |
| Assumption AP-1 | The numeric availability target in NFR-1 of the PRD (99.5 % monthly for `api.<domain>` outside declared maintenance) is a planning assumption: the strategy fixes RTO, RPO windows and rollback triggers but states no numeric availability SLO. | This bundle | Replace with the product owner's number at readiness review. |
| Assumption AP-2 | The PostgreSQL RPO target in NFR-6 (WAL archive lag alert at 5 minutes) is a planning assumption: the strategy fixes continuous WAL archiving and an alert on archive lag, not a number. | This bundle | Replace with the number measured in the E31 spike. |
| Assumption AP-3 | The local environment cold-start target in FR-55 (15 minutes with warm image cache excluded) is a planning assumption. | This bundle | Adjust after the first local run. |
| Assumption AP-4 | Per-service absolute latency budgets are set from the P2 capacity measurements (issues 20 and 23) because the strategy gives only relative triggers (1.5 times baseline). | This bundle | Budgets become part of `values-prod.yaml` alert rules after P2. |

## Open questions

| ID | Question | Decided by | When |
| --- | --- | --- | --- |
| A1 | Does any backend run on AWS today (user-service, api-gateway-service)? | Human read-only inventory, recorded per service | P0 exit |
| D1 | Which AWS services count as implicit parts of the allowed set? Recommendation (a): approve the security baseline, Secrets Manager, SES over SMTP only if a service sends email, EventBridge, SNS as an email channel, Cost Explorer, Resource Explorer, CloudWatch alarms for EC2 recovery and billing, ACM only if CloudFront returns. | Product owner | P0 |
| D2 | How are website and crm served? Decided: Kubernetes serves them in every environment. | Decided | n/a |
| D3 | Per-PR preview environments. Recommendation (a): none; local k3d with Tilt is the preview. | Product owner | P0; revisit after P5 |
| H5 | Buy a 1-year EC2 Instance Savings Plan for the prod m7g.large instances? Recommendation (a): decide after 4 to 6 weeks of measured usage. | Product owner | About 4 to 6 weeks after prod runs |
| Q-S3FEED | Is website-infrastructure PR 126 needed so that prod website deploys keep working before the in-cluster serving path exists? The S3-feed decision is recorded in P0. | Product owner with maintainers | P0 |
| Q-RETRIAGE | Backlogs of website, crm, php-service-template and ui-toolkit were not triaged because the GitHub API was blocked. | Maintainers with GitHub access | P0 |
| Q-IAM | Which Terraform-managed IAM users, groups and roles are rebuilt in bootstrap (IAM Identity Center preferred) and which are retired? | Access inventory in P0, then a human decision per principal | P0 |
| Q-LICENCE | Licence of alert-bridge and of the Dalibo plugin. | Product owner; E31 spike | Before the first client release; P0 |
| Q-CIDR | Prod VPC CIDR. | P0 | P0 |
| Q-ARGO | Does the pinned Argo CD version pin Helm OCI charts by digest? | P2 verification | P2 exit |

## Conflicts and gaps found in the strategy

These are findings of this research pass. None changes a binding decision. Each needs a ruling at readiness review or a note when the architecture is implemented.

| ID | Finding | Where | Suggested handling |
| --- | --- | --- | --- |
| G-1 | The database property table says PostgreSQL "18" for both test and prod, while the rest of the strategy (and version 1.0 history) moved to PostgreSQL 19. | §3.2 table "Property, Test, Prod", row PostgreSQL | Treat as a stale cell. This bundle uses 19 with the R40 gate. Correct the strategy in a later revision. |
| G-2 | The memory budget for applications is 1.95 GB in §3.11 and about 2.1 GB (2.07 summed, includes crm and website) in §10.2. The two totals both read 7.85 GB. | §3.11, §10.2 | Immaterial. Measure in P0 and use one table. |
| G-3 | Phase lengths add to 17 to 19 weeks for P0 to P4 (2 plus 3 plus 3 plus 7 to 9 plus 2) while the stated plan is 17 to 20. P4 is "2 weeks" but its exit criterion is a 14-day soak that starts at the DNS switch, and P5 teardown of frozen stacks happens at day 14 after the switch. | §8 | Treat the soak as running alongside P4 and P5. State in the phase plan that P4 exit is measured 14 days after the switch. |
| G-4 | The strategy names the repository `api-gateway-infrastructure`; the planning request names it `api-gateway-service-infrastructure`. | §1.3, §2 versus the request | This bundle follows the strategy name and flags the mismatch. Confirm the real repository name before issue clean-up. |
| G-5 | ADR 0028 keeps "no proxy on the hot path", yet the edge sits in front of the gateway as an L4 passthrough proxy with PROXY protocol v2. The strategy treats passthrough as not a hot-path proxy. | §3.4, §3.6 | Record as an interpretation in the edge ADR; confirm with gateway maintainers when amending ADR 0028 (E16). |
| G-6 | No numeric availability SLO, latency budget, PostgreSQL RPO or lost-volume PostgreSQL RTO is stated, although the plan relies on SLO burn-rate alerts and "load and soak tests within budget". | §3.8, §7, §8 P3 | Planning assumptions AP-1, AP-2, AP-4 in this bundle. |
| G-7 | No connection sizing is given: PostgreSQL `max_connections`, PgBouncer pool sizes and the gateway's direct pool, although the gateway connects directly to the single instance. | §3.2 | Add to spike E25 scope. |
| G-8 | The only argument against Kyverno is that it is on the not-used list; no comparison is recorded. | §3.3, §3.10 | Record the comparison in the admission ADR from the P1 spike results. |
| G-9 | The user-service-infrastructure CLOSE-PR count of 25 is unverified because PR 84 appears in the report's CLOSE-PR list but not in its triage table. The count of 166 closures depends on it. | §9.2 | Re-check in P0 clean-up. |
| G-10 | Epic ownership is by repository in the planning request (E32 to E35 in service repositories) while §9.3 lists E21 under bootstrap with user-service and core-service as contributors. | §9.3 | This bundle assigns E21 to bootstrap-infrastructure with contributions from both PHP services, as in §9.3. |
| G-11 | The Barman Cloud fallback would make Python an extra platform component, which conflicts with the language policy unless the exception is recorded. | §3.11 | Recorded only if the fallback is chosen (stated in the strategy). Keep as an explicit decision item in the E31 result. |
| G-12 | The gateway has no flag integration today, so the exposure ladder for backend services is a caller-side flag evaluated by crm, website and QA tooling. If other callers appear, the ladder does not govern them. | §5.4 | Note in the PRD (FR-75) and re-check when new API consumers appear. |
| G-13 | Two alert paths exist for AWS events (email, or EventBridge API destination to `repository_dispatch`) and the SNS ingest into alert-bridge is deferred, so there is a period with no machine intake for GuardDuty findings unless the API destination is built. | §3.2, §6, §8 Deferred | Make the API destination part of E9 exit so the SQS queue can be removed. |
| G-14 | Strategy §9.2 counts are provisional (issues about DocumentDB, RDS stacks, EKS, App Runner, WAF and CloudFront are not listed individually). | §9.2 | Re-triage in P0. |

## Notes for the main session

- This research file is the first of four planning artifacts. No code, commit or GitHub call was made.
- The only changes to repository content are the four new files in `specs/issue-307-k8s-native-platform/`. `migration-strategy.md` is untouched.
