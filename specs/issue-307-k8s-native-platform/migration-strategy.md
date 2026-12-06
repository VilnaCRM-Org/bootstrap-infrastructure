# VilnaCRM: migration strategy from Terraform/Pulumi stacks to a Kubernetes-native platform

| Field | Value |
| --- | --- |
| Status | APPROVED by the product owner on 2026-12-06 |
| Version | 1.0 (from draft revision 7) |
| Date | 2026-12-06 (drafted 2026-12-05) |
| Author | Platform architecture (Claude Code), approved by the product owner |
| Supersedes | The plan in issue #307 (shared EKS cluster, Strimzi Kafka) |
| Scope | AWS layer, in-cluster platform, repository layout, promotion, per-service migration, data and state, cutover, phases, issue clean-up, risks |
| Out of scope | The devops-sdlc plugin rewrite. Its plan is revised after this strategy (next steps, item 4). |
| Binding decisions | Taken as given and not re-opened: Kubernetes-native target; **fully open source** (OSI licences only; no SSPL, BSL or source-available components; open-core only where the needed features are in the open part); **runs on any on-prem Kubernetes cluster**, and every cloud-specific piece is an optional values switch; **hard budget of $300 per month for test and prod** (two AWS accounts, Route53 DNS); **k3s in both environments** on plain EC2 (test: one Spot instance; prod: two on-demand Graviton instances), with **no EKS, no AWS load balancers, no NAT gateway and no managed databases**; databases in the cluster on CloudNativePG: **plain PostgreSQL 19 for every service** (one cluster per environment, one database and one login per service, no MongoDB API of any kind); observability in the cluster (VictoriaMetrics, VictoriaLogs, Vector) with short retention; slim platform (Argo CD core mode, Argo Rollouts, sigstore policy-controller plus ValidatingAdmissionPolicy, cert-manager, Sealed Secrets, an open-source edge gateway, Apache Kafka as a plain StatefulSet without an operator, Valkey, OpenFeature with GO Feature Flag for our own flags and for clients); website and crm served in cluster by static-web-server; the platform is built to be shipped to clients; **language policy** (every platform component is Rust or Go, with the exceptions listed in 3.11); Pulumi (Python) is the only AWS IaC; no environments repo; local/test/prod; GHCR by digest with cosign; git-only writes; canary plus flag rollout steps; legacy infra repos are migrated and then archived; notification-service has no AWS services of its own; rate limiting belongs to api-gateway-service. |

## Next steps after approval

1. P0 starts: the A1 read-only AWS inventory and the P0 spikes (section 8).
2. Issue and PR clean-up in the infrastructure repos, one repo at a time (section 9).
3. The implementation plan for deploying every service on Kubernetes (sections 5 and 8).
4. The revision of the devops-sdlc plugin plan.

Review page: [Review page (claude.ai, may need access)](https://claude.ai/artifact/Gj4PpAgCi4jSrZy3T2ixrV).

How to read this document: each section opens with its decision. Tables carry the detail. Citations such as `svc-php §1.4` name an inventory report and its section (see "Sources" at the end).

---

## 1. Summary

### 1.1 Current state, in five lines

1. **Whether any backend service runs on AWS today is unverified.** Most reports infer "not deployed" from code and issues: user-service's ECS, DocumentDB, Redis and SQS design appears to exist only as code and unmerged PRs. svc-php §1.4 and §4 say the opposite (user-service prod "today is Amazon DocumentDB" with "the real data" and a "legacy ECS runtime"). The conflict is recorded in section 2 and resolved by the P0 inventory. The test stack holds at most 2 ECR repos, one SES identity and 3 DKIM records. core-service, api-gateway-service and notification-service have never been deployed. (Sources: user-service-infra §1.3, svc-php §2.2, svc-rust §3, small-infra §1.1.)
2. **What is live:** the website and the CRM as static S3 + CloudFront sites (`vilnacrm.com`, `app.vilnacrm.com` and their test twins). They are managed by Terraform/Terraspace with a large CodePipeline/CodeBuild/Lambda/SNS layer around them. (Source: small-infra §1.2–1.4.)
3. **bootstrap-infrastructure is live in both accounts** (test 891377212104, prod 933245420672). It is an IAM, governance and CI control plane: about 24 IAM principals, 55 policies, state buckets, KMS keys, backup, a security baseline and an SQS-based alert pipeline. It has no compute, network or database. (Source: bootstrap §1.)
4. **Kubernetes readiness varies by service.** notification-service already has a Helm chart and signed GHCR images and uses no AWS. api-gateway-service has plain Kubernetes YAML plus platform YAML for Strimzi, Valkey and Loki, but still carries SQS. The two templates, user-service and core-service are SQS/AWS-coupled and have no chart. (Sources: svc-rust §1, svc-php §0.)
5. **The issue backlog is mostly legacy.** There are 241 open items across the 6 infrastructure repos, and 166 of them should close (the closure rules are in section 9). The rest become a short set of epics in bootstrap-infrastructure and the service repos.

### 1.2 Target, in five lines

1. **There is one k3s cluster per environment**, in the existing two AWS accounts, on plain EC2 and built by one Pulumi project (`pulumi/clusters`, a `test` and a `prod` stack) in **bootstrap-infrastructure**. **Test** is one t4g.xlarge Spot instance (a t4g.large may be enough, decided by measurement in P0, 10.2). **Prod** is two m7g.large on-demand instances (Graviton3, no CPU credits) in one AZ: one k3s server with embedded etcd and S3 snapshots, plus one agent, both running workloads, each with an Elastic IP and EC2 automatic recovery. There is no EKS, no Karpenter, no AWS load balancer and no NAT gateway. The budget is $300 per month, and the estimate is about $219 on demand or $179 with a Savings Plan, plus the existing security baseline (estimated $10 to $40, confirmed in P0) (10.2).
2. **Everything else runs in the cluster**, from the same Helm charts in both environments, and every component has an OSI licence (3.11): Argo CD (core mode), Argo Rollouts, sigstore policy-controller with ValidatingAdmissionPolicy, cert-manager (HTTP-01), Sealed Secrets with a bring-your-own key, kubernetes-replicator, an edge gateway on k3s ServiceLB (agentgateway, with Traefik as fallback, decided in P0), Apache Kafka 4 as a plain StatefulSet with one KRaft broker (no operator), one standalone Valkey plus one 1-shard Valkey Cluster for notification history, one CloudNativePG cluster (PostgreSQL 19, one database and login per service, a PgBouncer Pooler for the PHP services), VictoriaMetrics, VictoriaLogs, Vector, and the GO Feature Flag relay proxy for flags. Each add-on is pinned in one versions file and delivered by Argo CD from bootstrap-infrastructure. The platform installs on **any on-prem Kubernetes cluster**, and every cloud-specific piece is an optional values switch (3.12). **Language policy (3.11):** every platform component is Rust or Go, except our own user-service, core-service, website and crm (PHP and TypeScript) and four accepted exceptions: PostgreSQL (C, with its PgBouncer pooler), Valkey (C), Apache Kafka (Java, the only JVM component) and pgBackRest (C, the backup sidecar in the PostgreSQL pod; Barman Cloud, whose tools are Python, is only the fallback).
3. Each service repo owns its Dockerfile, a thin Helm chart on the shared `vilna-service` library chart, `values-local/test/prod` (2 replicas per service in prod), a `release.yaml` with the image and chart digest, and a Tilt fragment. Argo CD discovers these repos through an ApplicationSet. crm and website are container images served by static-web-server.
4. **Test follows each repo's `main`. Prod follows a protected `deploy/prod` ref.** The org GitHub App fast-forwards that ref to a commit only after the commit has passed canary analysis and a soak period in test. Rollback means resetting the ref. **Prod is built early (P1)**, and promotion, abort, rollback and hold are rehearsed on real prod before any user exists, because the backend is greenfield. There is no rehearsal cluster.
5. Local development runs the whole product in k3d + Tilt. Infrastructure and runtime changes reach users through Rollouts canaries. Features reach users through flags: services use the OpenFeature SDK with the GO Feature Flag provider, flag definitions live in git and change only by pull request, and the ladder QA, 1, 5, 25, 50, 100 is a set of scheduled rollout steps committed by the team lead. Guardrails are evaluated by our own automation, and A/B analysis is deferred until the first real experiment. **Prod is not highly available by design** (one AZ, single database instances, RTO 5 to 15 minutes on an unclean node loss); the accepted trade-offs are in 10.2. The plan is six phases and about 17 to 20 weeks (8), which includes the two ORM moves (5.4, 5.7).

### 1.3 End state of every repository

| Repository | End state | Reason |
| --- | --- | --- |
| bootstrap-infrastructure | **KEEP, extended.** It becomes the platform repo. | It holds the AWS Pulumi code, the in-cluster add-ons, the library and umbrella charts, the local k3d + Tilt setup and the reusable CI workflows. |
| infrastructure-template | **ARCHIVE.** | It provisions nothing. Its policy pack and guardrail scripts move to bootstrap. Its service-scaffold idea moves to the service templates. |
| user-service-infrastructure | **ARCHIVE**, after its stack state is exported, any live resources are inventoried and (A1-false) dumped and restored into the cluster or deleted (5.8), and a human has torn the stack down. | Its ECS design is replaced by the user-service chart. |
| api-gateway-infrastructure | **ARCHIVE**, after a human confirms that the sample bucket is absent or deleted. | It is a stub with nothing live. |
| crm-infrastructure | **ARCHIVE**, after its Route53 zone is imported into Pulumi and the site is served in cluster. The Terraform stack stays frozen as the rollback for 14 days after the DNS switch, and then a human destroys it (CloudFront, ACM, WAF, S3 buckets and the CodePipeline layer). | It holds only legacy runtime plus the zone, which moves to bootstrap. |
| website-infrastructure | **ARCHIVE**, under the same conditions as crm-infrastructure. | Same as crm-infrastructure. |
| user-service, core-service, api-gateway-service, notification-service, website, crm | **KEEP.** Each gains `deploy/chart`, the values files, `release.yaml`, a Tilt fragment and the publish/promote workflows. | These are the deployable units. |
| ui-toolkit | **KEEP, not deployable.** It gets cosign-signed release tarballs only. | It is a library. Storybook stays on GitHub Pages. |
| rust-service-template, php-service-template | **KEEP.** They carry the reference chart, Tilt fragment and workflows, and propagate them through template-sync. | New services inherit the layout. |

---

## 2. Current-state inventory

| Unit | Runs today | IaC today | AWS resources (live or likely live) | Data or state of record | Source |
| --- | --- | --- | --- | --- | --- |
| website | S3 + CloudFront (prod `vilnacrm.com`, test `vilnacrmtest.com`) | Terraform/Terraspace in website-infrastructure | S3 (+ replication, logs), CloudFront + staging distribution + continuous-deployment policy, CloudFront Functions, OAC, WAFv2 (canonical shared ACL), ACM, Route53 apex zone and records, CodePipeline ×3, CodeBuild, Lambda ×3, SNS ×8, Chatbot, Synthetics, 26 alarms, IAM (54 policies, 16 roles, 2 users) | None. The site is rebuildable. Log buckets are kept for 365 days. | small-infra §1.3, svc-frontends §1 |
| crm | S3 + CloudFront (`app.vilnacrm.com`, `app.vilnacrmtest.com`). The GHCR image is built and signed but not served. | Terraform/Terraspace in crm-infrastructure | Same module set as website, plus per-PR sandbox pipelines | None | small-infra §1.2, svc-frontends §2 |
| user-service | **Unverified, probably not deployed.** user-service-infra says the ECS/ALB/DocumentDB/ElastiCache/SQS design was never applied (workload PR #19 state unverified); svc-php says prod is DocumentDB with real data. See A1. | Pulumi in user-service-infrastructure. Its stack is metadata-only, plus possibly 2 ECR repos, an SES identity and 3 DKIM CNAMEs in test. | Possibly 2 ECR repos, SES identity `user.vilnacrmtest.com`, 3 DKIM CNAMEs (test only) | None live. If it had been applied, it would hold DocumentDB, the OAuth/JWT/2FA keys, Redis and SQS. | user-service-infra §1.3, svc-php §1 |
| core-service | **Never deployed.** It has no infra repo and no publish workflow. | none | none | none | svc-php §2.2 |
| api-gateway-service | **Probably never deployed** (unverified). Plain Kubernetes YAML has been exercised on kind only. | Kubernetes YAML in its repo; api-gateway-infrastructure is a stub | Possibly one sample S3 bucket `my-bucket` | Production PostgreSQL location is unknown (unverified). Probably none exists yet. | svc-rust §3, small-infra §1.1 |
| notification-service | **Never deployed.** It has a Helm chart and signed GHCR image and chart. | Helm chart in its repo | none (by design) | none (Kafka plus a 1-day Valkey history) | svc-rust §4 |
| ui-toolkit | GitHub Releases + GitHub Pages | none | none | none | svc-frontends §3 |
| bootstrap-infrastructure | Pulumi platform, operator and governance stacks, live in both accounts | Pulumi (Python), S3 state + KMS | State buckets + replicas, KMS keys, Secrets Manager (CI config), IAM (OIDC, CI roles, boundaries, seed registry), AWS Backup (vault lock), CloudTrail, EventBridge → SNS → **SQS** alert queue, GuardDuty, Security Hub, Config, Budgets, a runner ECR repo | Pulumi state of every stack, audit logs, KMS keys | bootstrap §1 |
| infrastructure-template | Nothing deployed. The CI and template-sync workflows are active. | Pulumi scaffold (metadata only) | none | Possibly an empty dev stack | template §1 |
| user-service-infrastructure | Metadata stack (test and prod), scheduled drift, PR-comment controller | Pulumi | See the user-service row. Its backend bucket, KMS key and roles are owned by bootstrap governance. | Stack state in `pulumi-user-service-infrastructure-{env}-state` | user-service-infra §1 |
| api-gateway-infrastructure | Nothing | Pulumi sample | Maybe `my-bucket` | none | small-infra §1.1 |
| crm-infrastructure / website-infrastructure | Live pipelines and hosting | Terraform/Terraspace, S3 state + DynamoDB lock per account | See the website and crm rows | Terraform state, log buckets | small-infra §1.2–1.3 |

**Conflict between the reports.** user-service-infra §1.3 and svc-rust §3 conclude "not deployed" (and note the state of workload PR #19 is unverified, and the gateway's prod PostgreSQL location is unknown). svc-php §1.4 and §4 state that user-service prod today is Amazon DocumentDB with real data and a legacy ECS runtime, and plan an SQS drain, a DocumentDB state move and a weighted cutover. Neither side used AWS credentials. This strategy does not pick a side.

**Assumption A1 (verified in phase 0, a P0 exit decision):** "no live backend" is an assumption. A human runs the read-only inventory listed in phase 0 before any import or teardown is planned in detail. P0 ends with an explicit, recorded choice per service (user-service, api-gateway-service) of the **A1-true** path (the greenfield plan of section 5) or the **A1-false** path (5.8 and the dump-and-restore rows of section 6).

---

## 3. Target architecture

### 3.1 Overview

The platform is one set of Helm charts that runs on any conformant Kubernetes. **Test and prod are both k3s on plain EC2.** AWS is used for EC2, EBS, Elastic IPs, S3 backups, IAM and Route53 only. There are no AWS load balancers, no managed databases, no NAT gateway and no EKS. Every cloud-specific piece is an optional values switch (3.12).

```mermaid
flowchart TB
  subgraph GH["GitHub (VilnaCRM-Org)"]
    SR["Service repos: code, deploy/chart, values-*, release.yaml, Tilt fragment"]
    BI["bootstrap-infrastructure: pulumi/, platform/, charts/, local/"]
    GHA["GitHub Actions: build multi-arch, test, SBOM, provenance, cosign keyless + key"]
    APP["Org GitHub App: merges release PRs, moves deploy/prod"]
  end
  GHCR["GHCR (public): images + OCI charts by digest"]
  subgraph AWS["AWS account per env (one Pulumi project, test and prod stacks)"]
    R53["Route53 zone: static A records + health checks (prod)"]
    T["test: one EC2 t4g.xlarge Spot + Elastic IP, k3s"]
    P["prod: 2 EC2 m7g.large on-demand + Elastic IPs, k3s server (etcd) + agent, both run workloads"]
    S3["S3: database backups, etcd snapshots"]
    SM["Secrets Manager: sealing key (bring-your-own)"]
  end
  subgraph K8S["In-cluster platform (Argo CD core mode from bootstrap-infrastructure)"]
    ACD["Argo CD core + ApplicationSet"] --> WL["Service Rollouts"]
    ARO["Argo Rollouts + AnalysisTemplates"] --> WL
    POL["sigstore policy-controller + ValidatingAdmissionPolicy"] --> WL
    EDGE["Edge: agentgateway or Traefik, ServiceLB on the node EIPs"] -- "TLS passthrough + PROXY v2" --> GW["api-gateway-service"]
    EDGE --> WEB["crm, website: static-web-server"]
    GW --> WL
    KAF["Apache Kafka 4 (KRaft, 1 broker, StatefulSet)"]
    VAL["Valkey: standalone + 1-shard cluster"]
    PG["CloudNativePG: one cluster (PostgreSQL 19) + Pooler (PgBouncer)"]
    OBS["VictoriaMetrics, VictoriaLogs, vmalert, Alertmanager, Vector"]
    FF["OpenFeature + GO Feature Flag relay proxy"]
    CM["cert-manager (HTTP-01)"]
    SS["Sealed Secrets (bring-your-own key)"]
  end
  SR --> GHA --> GHCR
  GHA -- "release PR" --> SR
  APP --> SR
  BI --> ACD
  SR --> ACD
  GHCR --> WL
  R53 --> EDGE
  WL --> KAF & VAL & PG
  WL --> OBS
  WL --> FF
  FF -. "flags files (git retriever)" .-> SR
  PG -- "WAL + base backups" --> S3
  SM -. "sealing key at first boot" .-> SS
```

### 3.2 AWS layer (one Pulumi project, Python, bootstrap-infrastructure)

The AWS surface is plain EC2, EBS, Elastic IPs, security groups, S3, IAM and Route53. There is **one new Pulumi project, `pulumi/clusters`, with a `test` stack and a `prod` stack** in the existing two accounts. EKS, the managed node group, Karpenter, VPC CNI, EKS Pod Identity, EKS access entries, EKS control-plane logs, the `network-eks` project and ECR are not used.

| Resource group | `test` stack | `prod` stack |
| --- | --- | --- |
| Network | VPC /24, one public subnet in one AZ, internet gateway, S3 gateway endpoint, **no NAT gateway** | The same, with a CIDR chosen in P0 |
| Compute | One **t4g.xlarge** (4 vCPU, 16 GB) as a **persistent Spot request, interruption behaviour `stop`**. Interruption rate 15 to 20 % per month. Root 60 GB gp3. A t4g.large (8 GB) replaces it if the P0 memory measurement allows (10.2). | **Two m7g.large on-demand** (2 vCPU, 8 GB each, Graviton3, no CPU credits). `server`: k3s server with embedded etcd, root 20 GB gp3. `agent`: k3s agent, root 20 GB gp3 and an **80 GB gp3 data volume** (the local-path storage root). Both run workloads. |
| Recovery | The EBS volume and the Elastic IP survive an interruption. Persistent Spot restarts the instance when capacity returns. | **EC2 automatic recovery** (a CloudWatch alarm on the system status check) on both instances: same instance id, EBS volumes, private address and Elastic IP. **DLM** daily snapshots of the data volume (7 days). |
| Addressing | One Elastic IP | Two Elastic IPs, associated by Pulumi |
| Security group | Inbound 80 and 443 from the internet. **6443 is closed to the internet.** No SSH. | The same, plus a self-referencing rule for node traffic only (6443 agent to server, 8472/udp, 10250). No inbound from the internet except 80 and 443. |
| Admin access | AWS SSM Session Manager and an **SSM port-forward to 6443** for `kubectl`. CI never needs the kube API, because GitOps is pull-based. | The same |
| Instance metadata | IMDSv2 required, **hop limit 1**, so pods cannot read the instance profile | The same |
| k3s | Pinned version. Secrets encryption on. ServiceLB kept. The embedded kube-router NetworkPolicy controller on. Traefik kept or disabled according to the P0 edge spike (3.6). | The same, plus **`--etcd-s3`** snapshots (every 6 hours, 14 days kept) written with the instance profile, and `system-upgrade-controller` for k3s upgrades |
| S3 | `backups` bucket: CloudNativePG WAL and base backups (prefix per cluster, lifecycle 3 days). Versioning, SSE-KMS, `protect` and `retainOnDelete`. | The same, with lifecycle 14 days, plus an `etcd-snapshots` prefix |
| IAM | Node instance profile (below). One IAM user for CloudNativePG backups. | The same, plus a read-only user for the restore drill |
| Route53 | The test zone (imported). Static A record for the edge hosts. | The prod zone (imported), **static multivalue A records** for the edge hosts and **two health checks** for the Elastic IPs |

Protection: `protect` on the volumes, the Elastic IPs, the buckets and the zones. A CrossGuard rule fails any `delete` or `replace` on those types.

**Bootstrap without kube API access from outside.** Pulumi creates the instances and does not talk to the cluster. User data installs the pinned k3s. A first-boot script on the server node, after k3s is Ready, applies with the local `kubectl`: Argo CD in **core mode**, the AppProjects, the root `Application` (app-of-apps on `platform/`), the Argo CD GitHub App repo credential and the **sealing key** (3.7). The script is idempotent. The agent joins with a token read from Secrets Manager. Everything after that is Argo CD.

**Prod node roles.** The server carries etcd and the control plane plus its share of workloads. The data pods (PostgreSQL, Kafka, Valkey) are pinned to the agent by the label `vilna.io/data=true`, because the data volume is attached there. The node behaviour on failure is in 3.4.

**Workload identity and AWS credentials.** IRSA and Pod Identity are not used. **No pod reads the instance profile** (hop limit 1, plus a NetworkPolicy rule that denies `169.254.169.254`). Only pods that need AWS get a scoped S3 access key in a Secret, selected by the chart value `cloud.aws.credentials=secret|none` (3.12). This is the same path as on-prem. IRSA on k3s is a later option behind a switch.

| Consumer | AWS access | How |
| --- | --- | --- |
| Node instance profile | SSM core; read and write on the `etcd-snapshots` prefix (node-level snapshots); `secretsmanager:GetSecretValue` on the sealing-key and join-token secrets (first boot) | Instance profile, IMDSv2 hop limit 1 |
| `databases/pg` (CloudNativePG pgBackRest plugin backup) | Read and write on the `backups` prefix of that cluster, plus KMS | IAM user `cnpg-backup-<env>`. A maintainer creates its access key outside Pulumi state and seals it as a Secret. |
| `databases/restore-drill` | Read only on the `backups` bucket, plus KMS decrypt | A separate IAM user, the same path |
| `kafka/kafka-connect` (**off by default**, 3.9) | `s3:PutObject` on `backups/kafka/` | The same path, if turned on |
| cert-manager | none (HTTP-01 through the edge) | n/a |
| external-dns, cluster-autoscaler | not installed (client switches, 3.12) | n/a |
| Application services | **none.** Databases use password auth from SealedSecrets and CloudNativePG-generated Secrets. | n/a |

What stays in the existing projects: `pulumi/` (platform: logging, backup, cost, security baseline), `pulumi/github-ci-bootstrap` (operator IAM) and `pulumi/governance`, which shrinks once the per-service stacks are gone. Proposed AWS changes and drift continue to go through the existing `/pulumi test|prod plan|up` controller with its destructive-diff gate. Test applies on merge. Prod applies after a human approves in the `prod` environment.

**AWS services beyond the literal allow-list** (decision D1): the existing account security baseline (CloudTrail, GuardDuty, Config, Security Hub, KMS keys, Budgets, AWS Backup, Secrets Manager for CI configuration), Secrets Manager for the sealing key and join token, **EventBridge**, **SNS only as an email channel** for Budgets, Cost Anomaly Detection and GuardDuty, **Cost Explorer**, **Resource Explorer** (inventory), a few **CloudWatch alarms** (EC2 recovery, billing), **SES** for outbound mail if a service sends email (conditional, D1) and **ACM** only if CloudFront is added later. **SQS leaves entirely**, including the bootstrap alert queue. WAF, NLB, ALB, managed databases (RDS and the MongoDB-compatible AWS service), ECR, EKS and CloudWatch Logs are not used.

**Baseline ledger line.** The security baseline above is live but is **not yet costed** in this document. P0 pulls 3 months of Cost Explorer data per account and records the baseline in the ledger (10.2). The cost-reduced settings stay (Config recording scoped down, which makes the Config-on-EKS issue #240 moot).

**Alert intake.** The SNS to alert-bridge ingest is **deferred**. Until alert-bridge exists, Budgets, Cost Anomaly Detection and GuardDuty findings reach people by email, or by an EventBridge API destination that posts to a GitHub `repository_dispatch` webhook (its token lives in the EventBridge connection secret). That replaces the SQS triage workflow. **alert-bridge** (Rust) keeps two jobs: Alertmanager webhook to GitHub issue, and the guardrail pull request that disables a flag (3.8).

**Databases, chosen.** **Every service that needs a database uses plain PostgreSQL 19.** There is no document-database layer and no MongoDB API of any kind in the target; MongoDB itself is SSPL and is excluded (3.11). All databases run in the cluster, in test and in prod, on **CloudNativePG** (PostgreSQL, Apache-2.0). **Backups:** **pgBackRest** (C, MIT; parallel, zstd, block-incremental, asynchronous WAL archiving) through Dalibo's **CNPG-I plugin** (`cnpg-plugin-pgbackrest`; experimental and S3-only today, which is enough because on-prem uses any S3-compatible store). WAL and base backups go to S3, or to any S3-compatible store on-prem. A P0 spike (E31) decides whether the plugin is good enough. **Fallback: the official Barman Cloud plugin** (its barman-cloud tools are Python, which would then be the only Python component; the in-tree `barmanObjectStore` is deprecated and is not used). **WAL-G** (Go, Apache-2.0) is a mature third option, but no CNPG-I plugin exists for it, so we would have to write and maintain one in Go; that is not planned.

**One CloudNativePG cluster, `pg`, per environment holds every database.** It has one instance in prod and one in test (non-HA is accepted, R37). PostgreSQL 19 (released 19 November 2026, supported until about November 2031) runs with asynchronous I/O (`io_method = worker`), data checksums on, gp3 storage and `shared_buffers` of about 25 % of the pod memory limit. Each service has **one database and one login**, declared in the cluster spec (3.5). `CONNECT` is revoked from `PUBLIC`, so **no service can read another service's database**. The rejected alternatives, the shard-ready rules, the scale-out path and the core-service roadmap are in 3.13.

**PostgreSQL 19 gates.** Local, CI and test run PostgreSQL 19 from P0 on CloudNativePG 1.31, with the image pinned by full tag (for example `ghcr.io/cloudnative-pg/postgresql:19.x-system-trixie`; there is no bare `:19` tag). Prod runs PostgreSQL 19 only when both hold: **19.1 or later is released** and **CloudNativePG 1.31 is a stable release** (the 1.30 line supports 15 to 18 only). pgBackRest 2.59.2 or later supports 19; the Dalibo CNPG-I plugin is proven on 19 in the E31 spike. If a gate is not met when prod data moves (P3), prod starts on PostgreSQL 18 and moves to 19 later with CloudNativePG's in-place `pg_upgrade` (R40). Features we use from 19: `REPACK CONCURRENTLY` to reclaim bloat without blocking, parallel index autovacuum, logical replication of sequences (for moving a service to its own cluster, 3.13), and `WAIT` on standbys for read-your-writes once replicas exist.

| Consumer | Database and login in `pg` | Connection | Notes |
| --- | --- | --- | --- |
| core-service | `core` | CNPG **Pooler** (PgBouncer), **transaction mode** | Doctrine ORM (E32, 5.7). The shard-ready rules apply from day one (3.13). |
| user-service | `users` | CNPG Pooler, transaction mode | Doctrine ORM (E33, 5.4). Keyed by user or organisation id (3.13). |
| api-gateway-service | `gateway` | **Direct to the instance, session mode** | sqlx. It uses advisory-lock leadership, `LISTEN`/`NOTIFY` (`DATABASE_LISTEN_URL`) and session state, which transaction pooling would break, so there is no pooler between its pods and the instance. |
| notification-service | none | n/a | Kafka and Valkey only, unchanged. |
| Templates (Rust and PHP) | Their databases stay as they are (PostgreSQL). New services get a database and a login in `pg`. | per service | |

| Property | Test | Prod |
| --- | --- | --- |
| Instances | 1 | 1 (no replica), pinned to the data node. Non-HA accepted (R37). |
| PostgreSQL | 19 (18 only if a gate above is not met, R40), `io_method = worker`, data checksums on, `shared_buffers` about 25 % of the pod memory limit | The same |
| Pooler | One PgBouncer pod (CNPG `Pooler`, type `rw`, transaction mode) for the two PHP services | The same |
| Backups | Continuous WAL archiving and a daily base backup to S3 | The same |
| PITR retention | 3 days | 14 days |
| Node loss | Spot stop and start, or rebuild from git and restore from S3 (3.4) | Same instance recovered by EC2 automatic recovery, RTO 5 to 15 minutes (3.4) |
| Storage | gp3, through `local-path` on the instance volume | gp3, through `local-path` on the 80 GB data volume |

**P0 spikes (E21 and E25, blocking).** E21 proves the Doctrine ORM move on a slice of each PHP service and confirms or corrects the estimates (E33 3 to 4 engineer-weeks, E32 2 to 3). E25 proves the cluster: the PostgreSQL 19 settings above, the Pooler in transaction mode with both PHP services (prepared statements, no session state), the gateway's direct session-mode connection with advisory locks and `LISTEN`/`NOTIFY`, login isolation, and one backup stream with E31. E21 must test these cases:

| Case | Where it comes from |
| --- | --- |
| Partial unique index on `normalizedEmail` (a partial unique index in PostgreSQL) | user-service `config/doctrine/User.mongodb.xml` |
| TTL on `PendingTwoFactor`, replaced by a scheduled cleanup (CronJob) or a Valkey key with a TTL | `PendingTwoFactor.mongodb.xml` |
| `updateOne` compare-and-swap, replaced by a guarded conditional `UPDATE ... WHERE <guard>` whose affected-row count is the result (zero rows is the conflict; user-service has no version column) | user-service repositories (core-service has no compare-and-swap) |
| The 5 League OAuth persistence adapters and the 5 custom Doctrine types | user-service |
| Custom `UlidRangeFilter` and cursor pagination on `ulid` | core-service |
| The API Platform ORM paginator behind PgBouncer in transaction mode | core-service (user-service sets `doctrine: false` and uses `ArrayPaginator`, so the case is not applicable there) |
| One login cannot read another database | 3.5 |

The **local and CI compose files run PostgreSQL 19**, so developers meet the real engine before test does. Percona and MongoDB Community are not an option anywhere in this document, because SSPL violates the fully-open-source rule.

### 3.3 In-cluster platform and version-pin policy

The platform is deliberately small. Everything runs in the cluster, and every add-on has an OSI licence (3.11).

| Add-on | Namespace | Purpose | Test | Prod |
| --- | --- | --- | --- | --- |
| Argo CD in **core mode** (+ ApplicationSet, Notifications) | `argocd` | GitOps, service discovery, commit statuses back to GitHub. No UI, no Dex, no API server; `argocd admin` or `kubectl` over the SSM port-forward for inspection. | 1 replica per component | 1 replica per component |
| Argo Rollouts (+ Gateway API plugin) | `argo-rollouts` | Canary and automatic abort. Replica-ratio canary for services behind the gateway; the Gateway API plugin only for edge-routed services (crm, website). Analysis queries VictoriaMetrics. | yes | yes |
| sigstore **policy-controller** + Kubernetes **ValidatingAdmissionPolicy** (CEL) | `cosign-system`, cluster-scoped policies | Signature verification (`ClusterImagePolicy`) and pod, Secret and topic-name rules (3.10). | Warn while the add-ons are proven (P1), enforce from P2 | Enforce from the first promotion (P2) |
| VictoriaMetrics single-node, vmagent, vmalert, Alertmanager (+ VictoriaMetrics operator) | `observability` | Metrics, recording rules and alerts. The operator turns the library chart's `ServiceMonitor` and `PrometheusRule` objects into vmagent and vmalert config (only the CRDs are installed, not the Prometheus operator). | 3 d retention | 7 d retention |
| VictoriaLogs single-node, Vector (DaemonSet) | `observability` | Logs. Vector is the node log collector. | 2 d retention | 3 d retention |
| alert-bridge | `observability` | Alertmanager webhook to GitHub issues with attached evidence, and the guardrail action that opens a pull request disabling a flag (3.8, 4.4). Platform-owned, Rust. Delivered in P2. | yes | yes |
| OpenFeature SDK in the services; **GO Feature Flag relay proxy** (Go, MIT) | `flags` | Flag evaluation for services (OFREP, in-cluster) and, through a restricted route, for the browsers of crm and website. Definitions come from git (3.8). Stateless, no database, no UI. The same product serves clients (3.12). Installed in P1. | 1 replica | 1 replica |
| CloudNativePG operator + pgBackRest plugin (Barman Cloud plugin as fallback), cluster `pg` (PostgreSQL 19), Pooler (PgBouncer) | `databases` | PostgreSQL for every service that needs a database (3.2, 3.13). Backups, PITR and the restore drill. | 1 instance | 1 instance |
| Apache Kafka 4 (plain StatefulSet from our chart, KRaft) | `kafka` | Event bus, replacing SQS. No operator. Topics, ACLs and SCRAM users come from the `kafka-provision` Job of each service chart (3.9). | 1 combined-mode broker | 1 combined-mode broker, RF 1 |
| Valkey: `valkey` (standalone) and `valkey-history` (1-shard cluster mode) | `valkey` | Standalone: user-service cache, lockout counters and OAuth state, core cache, gateway rate-limit counters. Cluster mode: notification-service history. | both | both |
| Edge: **agentgateway** (Rust) or **Traefik** (bundled with k3s) | `edge` | The edge for every host (3.6). | 1 replica | 2 replicas, one per node |
| cert-manager | `cert-manager` | Let's Encrypt by **HTTP-01** through the edge. No cloud credentials. | staging + prod issuers | prod issuer |
| Sealed Secrets | `sealed-secrets` | Encrypted secrets in git. One bring-your-own key, auto-renew off (3.7). | yes | yes |
| kubernetes-replicator (mittwald, Go) | `replicator` | Copies the CloudNativePG role Secrets into the owning service namespace, and the public Kafka CA ConfigMap into the service namespaces, by annotation (3.5) | yes | yes |
| system-upgrade-controller | `system-upgrade` | k3s upgrades by `Plan` objects (server first, then agent) | yes | yes |
| metrics-server | `kube-system` | HPA inputs (bundled with k3s) | yes | yes |
| k6 Jobs | `observability` | Continuous synthetic traffic per service in test, so analysis and soak have data (4.4). In prod, a k6 CronJob probe (one request per route per minute). | yes | probes only |
| Perses | `observability` | **Optional, off by default** (Apache-2.0). Dashboards for people who want them. Grafana (AGPL-3.0, OSI but copyleft) is only an alternative. | off | off |

**Not used in the target:** EKS, the managed node group, Karpenter, cluster-autoscaler (an optional client switch), the VPC CNI, EKS Pod Identity, the EBS CSI driver (k3s uses local-path), external-dns and DNS-01 (client switches), Envoy Gateway (only if both edge candidates fail), the SNS bridge route, kube-prometheus-stack, Loki, Tempo, the OTel Collector, Grafana Alloy, Kyverno, the AWS Load Balancer Controller, KEDA, MinIO, Redpanda, Strimzi, Reflector, GrowthBook and flagd. Worker Deployments run a fixed replica count with a CPU-based HPA inside the fixed nodes. Lag-based scaling returns only if the load tests show a need. **Candidates evaluated later, not adopted:** GreptimeDB (Rust, Apache-2.0) for unified metrics, logs and traces. **Watch item only:** Tansu, a Rust Kafka-compatible broker.

**Restore drills.** The first drills are **manual** (P1): restore the latest `pg` backup into a scratch CloudNativePG cluster, run row-count and checksum checks and a smoke query on every service database, and delete the scratch cluster. In P3 the drill becomes a monthly CronJob (`databases/restore-drill`) that reports to alert-bridge, which opens or updates a GitHub issue labelled `restore-drill`. A failed drill pages the agents like any alert. In prod the scratch cluster uses the spare memory of the nodes for a few minutes (about 1 GB).

**Version-pin policy:**

1. Every add-on is pinned in **one file**, `platform/versions.yaml`: chart version, chart digest and app image digests. Umbrella `Chart.yaml` files read from it. Floating versions are not allowed. A version must be at least 14 days old when adopted.
2. Renovate opens one PR per add-on bump. CI renders and diffs the test and prod output, runs `kubeconform`, and runs the policy fixture tests (3.10).
3. A bump reaches the **test cluster on merge**. It reaches **prod only when `deploy/prod` of bootstrap-infrastructure moves**, after every consumer Rollout in test has stayed healthy through the soak (same promotion model as the services, section 4.4).
4. **k3s** is pinned in the Pulumi stack and upgraded by `system-upgrade-controller` Plans from git: test first, prod two weeks later, server before agent, one minor at a time. A new Kubernetes minor is adopted within 90 days of its k3s release. Before any prod k3s upgrade an etcd snapshot is taken and its restore path is known (3.4).
5. Kafka moves one minor at a time: the image digest in `versions.yaml` changes, the single broker restarts (a short write outage, accepted), and KRaft's `metadata.version` is raised only in a later release so that a rollback stays possible. Valkey and PostgreSQL need a separate reviewed plan for any major upgrade, with a restore drill before and after (no extension ties a PostgreSQL major to another release schedule, 3.13).
6. Local k3d uses the **same pins**, read from the same `versions.yaml`.

### 3.4 Compute

**Architecture is arm64.** Test (t4g) and prod (m7g) are both Graviton. Every image is published **multi-arch (linux/amd64 and linux/arm64)** by `service-publish.yml`, and arm64 is verified in P0 for each base image (FrankenPHP with `ext-rdkafka`, the Rust images, the Node images and static-web-server). This replaces the "amd64 everywhere" decision of user-service-infra PR #73 (D-18). Local k3d runs whichever architecture the developer machine has.

| Environment | Compute | Notes |
| --- | --- | --- |
| test | **One EC2 t4g.xlarge** (4 vCPU, 16 GB), Spot, single AZ, k3s. Persistent Spot request with interruption behaviour `stop`. | The k3s server and the workloads share the node. Elastic IP, 60 GB gp3. A t4g.large (2 vCPU, 8 GB, about half the price) is used instead if the P0 memory measurement shows that the test platform fits (about 5.8 GB, 10.2). Interruption rate 15 to 20 % per month. If Spot capacity stays gone, the fallback is a rebuild from git and a restore from S3 (3 days of PITR) by running the `test` stack again. |
| prod | **Two EC2 m7g.large on-demand** (2 vCPU, 8 GB each, Graviton3, **no CPU credits**), one AZ, plain EC2 with Elastic IPs. `server`: k3s server with embedded etcd. `agent`: k3s agent with the data volume. **Both run workloads.** | An optional 1-year EC2 Instance Savings Plan is decided only after 4 to 6 weeks of measured usage (10.3, H5). The t4g option is rejected for prod: t4g.large has a 30 % baseline per vCPU, and unlimited mode bills the surplus. |

**No node autoscaling at this scale.** Capacity is fixed. The HPA scales pods inside the two nodes. If measured load needs more, an **extra Spot agent** is added by a documented Pulumi runbook (one stack change, the agent joins with the existing token, only stateless pods tolerate its taint). **cluster-autoscaler** exists only as an optional client switch (3.12).

**Unclean node loss: RTO 5 to 15 minutes, not 1 to 3.** When a node dies without draining, its pods stay `Terminating`, and StatefulSets and the single-instance CloudNativePG cluster are not recreated elsewhere until the node is removed or the pods are force-deleted. With `local-path` storage the data is pinned to the node anyway, and the surviving node cannot hold everything (about 7.6 to 8.1 GB of workloads on an 8 GB node). The plan therefore relies on **EC2 automatic recovery**, which brings back the same instance with its EBS volumes and Elastic IP, and the pods restart in place. A runbook covers the `node.kubernetes.io/out-of-service` taint: after a human confirms that the instance is stopped, apply `node.kubernetes.io/out-of-service=nodeshutdown:NoExecute` so the stateless pods move at once, and remove the taint when the node returns. The taint needs a working API, so a loss of the server node waits for EC2 recovery. **The node-loss drill runs in P1** on real prod (stop each node in turn, record the real RTO).

**k3s control plane.** There is **one k3s server** with embedded etcd. While it is down, running pods keep running, but nothing is rescheduled and no deploy happens. `--etcd-s3` writes a snapshot every 6 hours to S3, and the restore (`k3s server --cluster-reset --cluster-reset-restore-path`) is a documented runbook, tried in P1. A second server for etcd quorum is not bought at this budget.

**Gateway invariants change.** The gateway ADR 0028 invariants (topology `minDomains: 3`, `READINESS_AZ_FLOOR`, node pool `vilnacrm.io/node-pool=iam-gateway`, 6 to 9 pods at 1 CPU and 2 GiB) assume three AZs and dedicated nodes. Neither exists. The gateway values become: 2 replicas in prod (1 in test), spread by hostname with `ScheduleAnyway`, `READINESS_AZ_FLOOR=1`, no node-pool selector, and requests set from the P2 capacity measurement. This amendment of ADR 0028 is owned by the gateway maintainers and tracked in E16. The invariants stay as helm-unittest tests, with the new values. The ADR's "no proxy on the hot path" invariant is **kept** (3.6).

**Prod is rehearsed on prod.** There is no rehearsal cluster. Prod is built in P1, and the promotion, abort, rollback and hold mechanisms are rehearsed on it in P2 with the pilot services, **before any user exists** (backend prod is greenfield). Rehearsal state is real prod state, so the rehearsal uses real prod databases, hostnames and secrets, with no user data.

### 3.5 Environments, namespaces and tenancy

| Environment | Where | Domain | Deploy source | Data |
| --- | --- | --- | --- | --- |
| local | k3d on the developer machine, whole product via Tilt | `*.localhost` (for example `crm.localhost`, `api.localhost`) | Working tree, built by Tilt, pushed to the k3d registry | The same CloudNativePG, Kafka and Valkey charts with one instance each (Kafka may use `apache/kafka-native` locally, 3.9), seed data, no backups. No AWS. The compose and CI setups run PostgreSQL 19; core-service CI also runs its migrations against a Citus container (3.13), on PostgreSQL 18 until Citus supports 19. |
| test | **k3s on one EC2 Spot instance**, account 891377212104 | `vilnacrmtest.com` (`app.`, `api.`, apex) | `main` of each repo | CloudNativePG (PostgreSQL 19), synthetic data, 3-day PITR |
| prod | **k3s on two EC2 on-demand instances** (server + agent), one AZ, account 933245420672 | `vilnacrm.com` | `deploy/prod` of each repo | Production, CloudNativePG (PostgreSQL 19), 14-day PITR |

Test uses the same Helm charts, the same Argo CD ApplicationSet and the same release flow as prod. Both run k3s, so test is a faithful rehearsal of prod's Kubernetes behaviour, and the CI installs of the umbrella chart on kind and k3d are the **portability proof** for other clusters (3.12).

- **One namespace per service, named after the service** (`user-service`, `core-service`, `api-gateway`, `notification-service`, `crm`, `website`), plus the platform namespaces listed in 3.3 (including `databases` and `edge`).
- Every namespace gets a default-deny NetworkPolicy plus an egress template from the library chart. NetworkPolicy is **enforced** on both clusters by the NetworkPolicy controller that k3s embeds (kube-router; flannel alone does not enforce). A CI test proves that a denied connection fails (3.12). The egress template is defined **by destination class** because the controller supports only IP-block (CIDR), namespace/pod-selector and port rules, not FQDNs, and provider IPs are not stable:
  1. DNS to CoreDNS (53 UDP/TCP).
  2. In-cluster namespace selectors, each on its own ports: `observability` (metrics and log push endpoints, only for pods that push), `flags` (flag evaluation by OFREP, 1031), `kafka` (9093), `valkey` (6379, and the cluster bus 16379 for `valkey-history`), `databases` (5432 only: the PHP services to the Pooler, the gateway to the instance, each with its own login and database), `api-gateway` (management API, only for pods with the route-register Job).
  3. For pods that call external providers (OAuth providers, SMTP 587, S3 for the backup pods, GitHub for the flag relay proxy): `0.0.0.0/0` **minus** RFC1918, link-local and the VPC CIDR, on 443 and 587 only, enabled by a pod label (`vilna.io/egress=external`). It is not granted by default.
  4. **Instance metadata is denied everywhere**: no rule allows `169.254.169.254/32`. IMDSv2 hop limit 1 (3.2) is the second layer, and only host-network system pods (ServiceLB) can still reach it.
  GHCR needs no rule, because the kubelet pulls images. Platform namespaces carry their own policies in `platform/addons/*`. If a later need for FQDN egress appears, adopting a CNI with FQDN policy is a recorded decision, not an assumption here. Positive egress tests (metrics and log push, flag evaluation, SMTP, route Job, backup to S3) are exit criteria of P2 and P3.
  Other namespace objects: admission only from the `edge` namespace (or from the `api-gateway` namespace for services behind the gateway) plus `observability`, a ResourceQuota and LimitRange, Pod Security Admission `restricted`, and labels `vilna.io/env`, `vilna.io/team` and `vilna.io/tier=service`. The edge needs no `hostPort` (ServiceLB runs in `kube-system`). If the `edge.mode=hostPort` switch is used, a ValidatingAdmissionPolicy limits `hostPort` to 80 and 443 in the `edge` namespace only, and rejects it everywhere else.
- Each service has its own **Argo CD AppProject**. It may write only to its own namespace, and to `kafka` for exactly three kinds: the `kafka-provision` Job (name `provision-<service>`), its ConfigMap (the declared topics, users and ACLs) and the SealedSecret of its Kafka user (name `kafka-user-<service>`). A ValidatingAdmissionPolicy admits only Jobs in `kafka` that use the pinned Kafka tools image and carry the owning-service label. The script of the Job comes from the signed library chart and refuses any topic or user name that lacks the service prefix, and a render-time check in `service-ci.yml` repeats the rule (3.9).
- **Secret copying: kubernetes-replicator (mittwald, Go, Apache-2.0).** The per-service database role password is a SealedSecret in bootstrap, in `databases`, that CloudNativePG reads for its managed role (managed roles read their password Secret from the cluster's own namespace, so it must exist there). The replicator copies it into the owning service's namespace only (annotation `replicator.v1.mittwald.de/replicate-to` on the Secret, set by the bootstrap template). The replicator is chosen over the alternative of creating per-service credentials in each namespace with a chart Job, which would need a second source of the same secret and database-owner rights in every service namespace. The only other copied object is the public Kafka CA certificate (a ConfigMap, copied to every namespace labelled `vilna.io/tier=service`). Kafka user passwords are not copied: the service chart ships the same password as two SealedSecrets, one in its own namespace for the pod and one in `kafka` for the provision Job, made by one helper so that a maintainer seals once (3.7, 3.9).
- **Database provisioning.** Roles live in the CloudNativePG `Cluster` spec, so the per-service database and role are declared in bootstrap (`platform/addons/databases/`, one entry per service). A new service adds one entry by PR. Each login gets `CONNECT` on its own database only (`CONNECT` is revoked from `PUBLIC`), and the P0 spike (E25) proves that one login cannot read another database.

### 3.6 Ingress, DNS and TLS

**There are no AWS load balancers anywhere.** DNS stays in Route53. The edge runs on the nodes themselves and is exposed by **k3s ServiceLB on the nodes' Elastic IPs**. `hostPort` is only a values switch.

**Edge choice (P0 spike).** First **agentgateway** (Rust, Apache-2.0, Gateway API conformant, v1.0 in March 2026). Fallback **Traefik** (MIT, bundled with k3s). **Envoy Gateway** only if both fail. The spike checks: HTTPRoute weights that the Argo Rollouts Gateway API plugin can drive; **TLSRoute passthrough**; **PROXY protocol v2** towards the upstream; SSE idle timeouts; a local rate limit; arm64 images; Gateway API conformance level. The result is recorded in an ADR.

| Host | Path to the workload | TLS |
| --- | --- | --- |
| `api.<domain>` | Route53 → node Elastic IP :443 → ServiceLB → edge **TLSRoute passthrough with PROXY protocol v2** → **api-gateway-service** ClusterIP | **Ends in the gateway**, which has its own TLS stack. cert-manager issues the certificate in the gateway namespace by HTTP-01, and the gateway mounts it and reloads it. |
| `app.<domain>` (crm), `<domain>` + `www` (website) | Route53 → edge → `HTTPRoute` → static-web-server pods | The **edge terminates TLS** for static sites only. cert-manager certificate on the edge listener. |
| `flags.<domain>` (only for browsers that evaluate flags: crm and website) | The edge → `HTTPRoute` allowing only `POST /ofrep/v1/evaluate/*` (per-context evaluation; flag definitions are never served), with a local rate limit and CORS for the app and site origins → GO Feature Flag relay proxy. | cert-manager at the edge |
| Platform UIs (`vmui`, VictoriaLogs UI, Argo CD via `argocd admin`) and the **kube API (6443)** | **Not exposed.** Reached over an SSM port-forward (3.2). The relay proxy has no UI. | n/a |
| Service-to-service | ClusterIP + NetworkPolicy, no mesh. mTLS only where a protocol already uses it (Kafka TLS, Valkey TLS). | cert-manager CA (`kafka-ca`) |

- **Exposure.** k3s **ServiceLB** publishes the edge Service (type LoadBalancer, `externalTrafficPolicy: Local`) on ports 80 and 443 of each node. Each node's Elastic IP is the public address, so an Elastic IP reaches the edge pod on its own node (prod has one edge replica per node). The node security group admits only TCP 80 and 443 from the internet. `edge.mode=hostPort` is a switch for clusters without ServiceLB.
- **PROXY protocol v2 to the gateway.** The client address reaches api-gateway-service through the PROXY header, so no proxy terminates TLS on the hot path. This **keeps ADR 0028 ("no proxy on the hot path")**. The gateway must accept PROXY protocol v2 and reload certificates; both are tracked in E16.
- **DNS.** **Pulumi owns static Route53 multivalue A records** for the edge hosts (`api`, `app`, apex, `www` and their test twins), pointing at the Elastic IPs. In prod each record has a **Route53 health check** (Pulumi), so a failed node drops out of DNS. The TTL is **60 s**. Detection takes about 30 s (10 s checks, 3 failures) and the TTL bounds the rest, so expect up to about 2 minutes of partial impact for clients that cached the dead address; browsers also retry the other address of a multivalue answer on a connect failure. external-dns is **not installed**; it is a client switch (3.12).
- **TLS.** cert-manager issues Let's Encrypt certificates by **HTTP-01 through the edge**, so it needs **no cloud credentials**. The edge listens on port 80 with a Gateway API route for the ACME challenge, and redirects everything else to HTTPS (for `api.<domain>`, port 80 answers only the challenge and a redirect). DNS-01 and a private CA are client switches. HTTP/3 is off.
- Long-lived SSE and WebSocket routes (notification-service, crm bell) need an idle timeout longer than the heartbeat. For `api.<domain>` that is the TCP idle timeout of the passthrough listener. Browsers call `api.<domain>` directly.
- **CloudFront is optional and later.** If it is added, it is a **new Pulumi resource** (not an import of the Terraform one), only for the static hosts, with a secret origin header that the edge checks. The platform works the same without it. It does not front `api.<domain>`.
- **CORS and rate limiting are owned by api-gateway-service.** user-service keeps only the limits that need account context: per-email sign-in, lockout and per-user 2FA. Per the product owner's instruction, the product owner must confirm before any existing in-app throttle is removed.

### 3.7 Secrets

| Kind | Where it lives | Who creates it |
| --- | --- | --- |
| Application secrets (`APP_SECRET`, OAuth client secrets, JWT and OAuth key pairs, 2FA key, `MAILER_DSN`) | `SealedSecret` in the service repo (`deploy/chart/sealed/<env>/`), sealed with that cluster's public key | A maintainer seals them with `kubeseal`. Agents never see plaintext. |
| Database credentials (per-service role) | `SealedSecret` in bootstrap (`platform/addons/databases/sealed/<env>/`), applied in `databases`, read by the CloudNativePG managed role and copied by kubernetes-replicator into the service namespace | A maintainer seals them. |
| Kafka credentials | Admin SCRAM credential: SealedSecret `kafka-admin` in `kafka` (the broker registers it when its storage is formatted). Per-service SCRAM password: two SealedSecrets from one helper, one in the service namespace (read by the pod) and one in `kafka` (read by the provision Job). Server certificate and CA: cert-manager private CA `kafka-ca`; the public CA certificate is copied as a ConfigMap by kubernetes-replicator. | A maintainer seals them once per service and environment. |
| Database superuser passwords | CloudNativePG-generated Secrets in `databases`, never copied. Not in Pulumi state. | CloudNativePG |
| S3 access keys (CloudNativePG backup, restore drill) | SealedSecret in `databases` | A maintainer creates the key outside Pulumi state and seals it |
| Flag relay GitHub token (GO Feature Flag `github` retriever) | SealedSecret in `flags`. A read-only token: public repositories need none, but the unauthenticated rate limit is too low for polling (verified in the spike). | A maintainer |
| AWS-side CI configuration | AWS Secrets Manager `/bootstrap-infrastructure/ci/` (kept, shrunk) | bootstrap |
| **Sealed Secrets key (bring-your-own, one fixed key per environment)** | Generated **once** by a maintainer and stored **offline** (two custodians) and in Secrets Manager (`/bootstrap-infrastructure/sealing-key/<env>`, KMS). The first-boot script (3.2) installs it as the controller's key Secret. **Auto-renew is off** (`--key-renew-period=0`), so there is exactly one key. | A maintainer, once per environment |

There is **no key-backup CronJob, no write-only key bucket and no forced-renewal drill**: with one fixed key, the offline copy and the Secrets Manager copy are the backup, and a rebuilt cluster gets the same key at first boot. Rotating the key is a deliberate manual procedure (add a new key, re-seal every SealedSecret, remove the old key) written as a runbook. Test and prod use different keys. A client generates its own key the same way (3.12).

Rules: `.env` files are excluded from images. `composer dump-env` is not run with real values. The JWT and OAuth key pairs are generated once and mounted, never generated per pod (svc-php §1.6). Local uses plain `Secret` objects labelled `vilna.io/dev-secret: "true"`, generated at stack-up.

### 3.8 Observability

Observability runs in the cluster with efficient open-source tools and **short retention**. AI agents monitor the platform and fix incidents around the clock, and the evidence for an incident is attached to its GitHub issue, so long retention is not needed.

| Signal | Tool | Retention prod | Retention test |
| --- | --- | --- | --- |
| Metrics | VictoriaMetrics single-node (PromQL-compatible), scraped by vmagent | 7 days | 3 days |
| Logs | VictoriaLogs single-node (Apache-2.0), fed by Vector | 3 days | 2 days |
| Traces | **Deferred.** No Tempo for now. | n/a | n/a |

- **Metrics:** each service exposes Prometheus `/metrics`, or pushes OTLP metrics straight to VictoriaMetrics, which accepts OTLP. The standard metric names and three recording rules are `service:http_error_ratio:rate5m`, `service:http_server_request_duration_seconds:p95_5m` and `service:container_restarts:increase15m`, evaluated by vmalert. They feed the Rollouts AnalysisTemplates (`error-rate`, `latency-p95`, `restarts`) through the Argo Rollouts Prometheus provider pointed at VictoriaMetrics. Each template requires minimum traffic. No data counts as Inconclusive, never as success.
- **Logs:** JSON on stdout, collected by **Vector** (Rust, MPL-2.0) as a DaemonSet and sent to VictoriaLogs. The gateway's audit lane can keep pushing with its Loki client, because VictoriaLogs accepts the Loki push API. The gateway's Grafana Alloy manifests and Loki are dropped. k3s and system logs go to VictoriaLogs too; there is no CloudWatch Logs.
- **Alerts:** rules live in the service charts (`PrometheusRule`, converted by the VictoriaMetrics operator). vmalert evaluates them, **Alertmanager** groups and de-duplicates, and `alert-bridge` receives the webhook and opens a GitHub issue for the agents' intake. At fire time it **attaches the evidence** (the query result and a log excerpt of the affected service from VictoriaLogs) to the issue. Slack is an optional second receiver. This replaces the bootstrap SQS triage workflow, issue #190. AWS-side events (Budgets, Cost Anomaly Detection, GuardDuty) take the interim path of 3.2 until a later SNS ingest exists.
- **Feature flags: GO Feature Flag.** One flag product for us and for clients: the **GO Feature Flag relay proxy** (Go, MIT, no paid tier) in the `flags` namespace, 1 replica, about 50 MB, no database and no UI. Services use the **OpenFeature SDK** with the GO Feature Flag provider (OFREP, the OpenFeature remote evaluation protocol) pointed at the in-cluster relay. Browsers (crm, website) reach it through the restricted `flags.<domain>` route (3.6). **Definitions live in git**: each service repo has `deploy/flags/test.yaml` and `deploy/flags/prod.yaml`, and the relay proxy of each cluster reads them with the `github` retriever (poll about every 60 s; the retriever list is generated from the deployable-repo allow-list; the read-only token is a SealedSecret in `flags`). Flags change **only by pull request**, by the team lead and the maintainers. Agents never write to the relay. The code default of every flag is off, so a relay outage keeps new behaviour dark. For air-gapped clients the same files are packaged into a ConfigMap and read with the `kubernetesConfigMap` retriever (3.12). The ladder, the kill path and A/B tests are in 4.4. The PHP, Rust and JS providers are checked in the P0 spike (E28).
- **Flag guardrails.** GO Feature Flag has no guardrail metrics, safe rollouts, sequential testing, CUPED or bandits. Guardrails are evaluated by **our automation**: vmalert queries on the exposed cohort, and on a breach alert-bridge opens a pull request that disables the flag in `deploy/flags/prod.yaml` (4.4). Because the change travels through git, a kill takes a few minutes, not seconds (R26).
- **Humans:** VictoriaMetrics `vmui` and the VictoriaLogs UI, over the SSM port-forward. **Perses** (Apache-2.0) is the optional dashboard tool. Grafana (AGPL-3.0, OSI but copyleft) is mentioned only as an alternative.
- **Traces:** services keep W3C trace-context propagation and write the trace id into the log line, so traces can be added later. GreptimeDB is the candidate to evaluate.
- **External probes:** Route53 health checks on the edge IPs (prod) and the k6 probes (3.3). The website's scheduled uptime check (#336) stays as an out-of-cluster check.
- **AWS replacements:** CloudWatch EMF metrics in user-service and core-service become Prometheus metrics. CloudWatch Synthetics canaries, dashboards and alarms are deleted. CloudWatch keeps only the EC2 recovery and billing alarms.
- **Volumes:** VictoriaMetrics 10 GB and VictoriaLogs 10 GB in prod (smaller in test), on the data volume.

### 3.9 Kafka and Valkey

- **One Kafka cluster per environment**, owned by bootstrap (`platform/addons/kafka`). **Apache Kafka 4** (Apache-2.0) is kept because the gateway's fenced transactional outbox and its `read_committed` consumers tie it to Kafka, and because no non-Java broker of equal maturity has an OSI licence: Redpanda is BSL and is rejected, and **Tansu** (Rust, Kafka-compatible) is a watch item only. Kafka is the one JVM component and an accepted exception to the language policy (3.11). **There is no Kafka operator (no Strimzi).** Kafka runs as a **plain StatefulSet** in our umbrella chart: one KRaft node in combined broker and controller mode, the official `apache/kafka` image (JVM) pinned by digest, heap 512 MB to 1 GB, a read-only root filesystem with emptyDir for logs and `/tmp`, and data on the node volume. The local k3d profile may use `apache/kafka-native` (GraalVM native image, lower memory; Apache does not support it for production). Test and prod always use the JVM image. The gateway's `deploy/platform/strimzi` and notification-service's example CRs are retired.
- **Provisioning: the `kafka-provision` Job.** The library chart renders, from the service's values (`kafka.topics`, `kafka.users`, `kafka.acls`), a Job in `kafka` that runs with the admin credential and the Kafka command-line tools (`kafka-topics.sh`, `kafka-configs.sh`, `kafka-acls.sh`). It is an Argo CD hook ordered before the workloads, so it **runs on every sync and is idempotent**: topics are created if missing and their configs altered, SCRAM-SHA-512 users are created or updated, and ACLs are added (adding an existing ACL is a no-op). The Job never deletes a topic, user or ACL and never reduces partitions; removal is a runbook step. Names must start with the owning service's prefix (3.5): the Job script refuses others and CI repeats the check.
- **Sizing.** Test and prod each run **one KRaft broker** in combined (controller and broker) mode, **RF 1, min ISR 1**, 20 GB on the data volume, heap 512 MB (raised to 1 GB only if GC pressure shows). In prod the broker is pinned to the data node. A broker or node loss stops writes until the instance recovers (3.4). That is accepted (10.2).
- **Topic convention:** `<producer-context>.<stream>.v<major>` (existing names: `user.events.v1`, `iam.policy.state.v1`, `iam.events.v1`). `notifications` is grandfathered. Exactly one partition, by design (notification-service ADR 0015).
- **Event conventions:** key = aggregate id. Retry and dead-letter topics are named `<topic>.retry`/`.dlq`. Events use one company envelope, versioned as a JSON schema in `bootstrap-infrastructure/contracts/event-envelope/` with UUID v7 event ids. Changes are additive only (N/N-1).
- **Auth and security:** SASL SCRAM-SHA-512 over TLS (server certificate from the cert-manager private CA `kafka-ca`), `StandardAuthorizer` with no access when no ACL matches, and one admin superuser. Users and ACLs come from the provision Job. The Kafka listeners are internal to the cluster; there is no external listener in any branch.
- **Outbox rule.** A transactional outbox is **required for any topic whose consumers hold state or are authoritative** (`user.events.v1`, consumed by the gateway's iam-control, notification history, replay). It lives in the shared PHP transport (E13) and the Rust template; the gateway already has a fenced outbox. A topic with no stateful consumer may use direct dispatch (at-most-once, documented per topic). This resolves the open question in svc-php §5.
- **Kafka DR.** With one broker and RF 1, DR is **outbox replay plus EBS snapshots**: DLM snapshots the data volume daily (7 days). Topics with an outbox (`user.events.v1`, `iam.*`) can be re-produced from the producer's database, which has PITR. `notifications` has no producer-side copy, so its RPO is the 24 h snapshot interval, and the notification history rebuilds from Kafka. RPO is 24 h for topics without an outbox. RTO is 5 to 15 minutes for a node loss (3.4) and 4 hours for a lost volume. The **Kafka Connect S3 sink** (Aiven connector, Apache-2.0, licence re-checked when enabled) is **off by default** because it adds a Connect cluster of about 0.6 GB; it is a values toggle for a client that needs a 15-minute RPO. A restore drill (delete the cluster in test, restore from the volume snapshot or re-produce from the outbox, check the gateway state) is a P1 exit test. Test Kafka is not backed up: its data is synthetic.
- **Shared clients:** PHP gets one shared Messenger Kafka transport in php-service-template (`ext-rdkafka`). Rust uses krafka through rust-service-template #7.
- **Two Valkey instances per environment, both small** (Valkey is written in C: an accepted exception to the language policy, 3.11). (1) **`valkey`: one standalone Valkey** for user-service, core-service and the gateway, with one ACL user and key prefix per service: `us:` user-service, `cs:` core, `rl:` gateway. This needs **no code change**: there are no hash-tag or cluster-DSN refactors. (2) **`valkey-history`: one 1-shard cluster-mode Valkey** for notification-service history (prefix `nh:`), because that service already uses Valkey Cluster. `maxmemory` is about 100 MB each in test and prod. Every consumer already tolerates a Valkey outage (svc-rust §1.5). If load tests show interference, splitting a service onto its own instance is a values change, not a redesign.

### 3.10 Supply chain

```mermaid
flowchart LR
  PR["PR merged to main"] --> B["Reusable workflow service-publish.yml (bootstrap-infrastructure)"]
  B --> I["Build multi-arch image, SBOM (syft), SLSA provenance"]
  I --> P["Push ghcr.io/vilnacrm-org/<svc>@sha256"]
  P --> S["cosign sign keyless (GitHub OIDC, Fulcio, Rekor) and with a cosign key + attest SBOM and provenance"]
  S --> C["helm package + push oci://ghcr.io/vilnacrm-org/charts/<svc>, cosign sign chart digest"]
  C --> R["Open release PR: deploy/chart/release.yaml"]
  R --> K["policy-controller ClusterImagePolicy: SAN = service-publish.yml pinned one way, issuer = GitHub OIDC, provenance attestation: source repo on the deployable list, ref = refs/heads/main, trigger = push"]
```

- **Identity check.** With keyless signing through a reusable workflow the certificate SAN is the `job_workflow_ref` of the *reusable* workflow, so the SAN alone would accept a signature from any org repo or any branch that calls it. The `ClusterImagePolicy` therefore verifies the SAN and the issuer in `identities`, and checks the **source repository** (an exact match against the deployable-repo list in `platform/projects`), the **source ref** (`refs/heads/main`) and the **trigger** (`push`) in a CUE policy over the signed SLSA provenance attestation, which carries those values. If policy-controller cannot express one of these checks, the check moves into the release-PR required workflow (4.3) and the gap is recorded; this is tested in P1. One pinning scheme is chosen for callers of the reusable workflow: callers reference `service-publish.yml@refs/heads/main` (a rolling ref in a repo with branch protection), so the SAN is stable; Renovate is configured not to rewrite that reference. If the org later pins by SHA, the SAN regex and the policy change in one PR. P1 tests one positive case (main push of a listed repo) and the negatives: a branch build, a repo not on the list, a `workflow_dispatch` run.
- **Key signature as well.** Every release artifact is also signed with a **cosign key** (public key published with the release). Keyless verification needs Rekor and the sigstore TUF root, which an air-gapped client cannot reach; such a client verifies the key signature with a custom trust root (3.12).
- Base images are pinned by digest. Trivy scans run in CI and block on critical issues. Dependabot or Renovate covers actions, Docker, Helm, cargo, composer, bun and pip.
- ECR is not used anywhere. The bootstrap runner ECR repo and the user-service ECR repos are deleted after their last images are copied to GHCR.
- **GHCR images and OCI charts are public** (the product is open source), so the cluster pulls without credentials. If a client keeps them private, a token-refresher job maintains the pull secret.
- **Scope of the pod rules.** policy-controller runs in the namespaces labelled `policy.sigstore.dev/include=true`, which is set on every service namespace (`vilna.io/tier=service`). The pod rules are ValidatingAdmissionPolicies (CEL) bound to the same label: `@sha256` image references, no `:latest`, resource requests, non-root execution and a read-only root filesystem. **The PDB rule for replicas ≥ 2 cannot be expressed on a Pod, so it is a render-time check in `service-ci.yml`.** **Platform add-ons** (Argo CD, Kafka, CloudNativePG, VictoriaMetrics and other upstream charts) get their own, narrower policy: image references pinned by digest in `platform/versions.yaml`, signature verification against the upstream signer where the upstream publishes cosign signatures, and a documented exemption for the non-root and read-only-rootfs rules where an upstream image cannot comply. Pods generated by the CloudNativePG operator are matched by owner reference. Every add-on is proven to install and run under enforcement before the first user (P2 exit).
- **Policy tests.** CEL policies and `ClusterImagePolicy` objects have fixture tests: CI creates a k3d cluster, applies the policies and expects admit or deny for each fixture manifest. There is no policy CLI.
- A ValidatingAdmissionPolicy rejects a `Secret` with data in test and prod **only when it is created by the Argo CD application controller from a service repo** (matched on `request.userInfo.username` and the service namespace label). Secrets created by Sealed Secrets, CloudNativePG, cert-manager, kubernetes-replicator and the Argo CD repo credentials are excluded by service-account match.

### 3.11 Portability, licences and client distribution

**Product direction.** The platform will be shipped to clients to deploy on their own clusters. The rule is: **fully open source**. Only OSI-approved licences are used. No SSPL, BSL or other source-available component is used. Open-core is accepted only where the features we need are in the open part. Copyleft (AGPL, GPL) is allowed when it is OSI-approved and is noted in the table; a component whose only licence is copyleft is kept out of the default client bundle unless it is clearly separate (a sidecar, a test tool). Where a viable Rust component exists we prefer it.

**Language policy.** Every platform component is **Rust or Go**, except (a) our own services, user-service and core-service (PHP), website and crm (TypeScript), and (b) four accepted exceptions: **PostgreSQL** (C; its connection pooler **PgBouncer**, also C, is run by the CloudNativePG Pooler and counted with it), **Valkey** (C), **Apache Kafka** (Java, the only JVM component; no non-Java broker of equal maturity has an OSI licence, because Redpanda is BSL and Tansu is a watch item) and **pgBackRest** (C, MIT), the backup sidecar in the PostgreSQL pod, driven through Dalibo's CNPG-I plugin (the plugin itself is Go). **Fallback only:** if the pgBackRest plugin fails its P0 spike, the official Barman Cloud plugin is used and its barman-cloud tools (Python) become the one Python component; that exception is recorded only if the fallback is chosen. WAL-G (Go) would fit the policy best, but no CNPG-I plugin exists for it, so we would have to write and maintain one; that is not planned. The Language column below marks every component, and each row not marked as an exception is Rust or Go. A new component in another language needs a recorded exception in this section. Citus (C, AGPL-3.0) is used only in a core-service CI container and in the optional scale-out step 5 (3.13); it is not in the default bundle.

**One chart, cloud-specific parts behind switches.** Everything that is specific to AWS sits behind a values switch (3.12). The rest is an **umbrella OCI chart** (`vilna-platform`, published to public GHCR, pins read from `versions.yaml`) that installs on any conformant cluster. The Pulumi AWS code is **not** part of the distributed artifact.

**Component and licence table.** The RAM column is the prod estimate in GB. Its sum is 5.17 GB (all estimates, measured in P0). The memory budget of 10.2 adds our own services (1.95), node OS and containerd (0.65) and miscellaneous platform pods (0.08), for 7.85 GB.

| Component | Language | Licence | RAM (prod, GB) | Ships to clients |
| --- | --- | --- | --- | --- |
| k3s (with containerd, embedded etcd, CoreDNS, kube-router, flannel) | Go | Apache-2.0 | 0.95 (server 0.70, agent 0.25) | Yes |
| Argo CD core + ApplicationSet + Notifications | Go | Apache-2.0 | 0.45 | Yes |
| Argo Rollouts + Gateway API plugin | Go | Apache-2.0 | 0.07 | Yes |
| Edge: agentgateway or Traefik | Rust (agentgateway), Go (Traefik) | Apache-2.0 (agentgateway), MIT (Traefik) | 0.20 (2 replicas) | Yes |
| cert-manager | Go | Apache-2.0 | 0.12 | Yes |
| Sealed Secrets | Go | Apache-2.0 | 0.04 | Yes |
| sigstore policy-controller + ValidatingAdmissionPolicy | Go (the admission policy engine is built into Kubernetes, Go) | Apache-2.0 | 0.10 | Yes |
| kubernetes-replicator (mittwald) | Go | Apache-2.0 | 0.03 | Yes |
| CloudNativePG operator + CNPG-I pgBackRest plugin (Dalibo) | Go | Apache-2.0 (operator); the plugin licence is verified in the P0 spike | 0.09 | Yes, after a licence review |
| pgBackRest (backup sidecar in the PostgreSQL pod) | **C (exception)** | MIT | 0.10 | Yes |
| PostgreSQL 19 (CloudNativePG cluster `pg`) | **C (exception)** | PostgreSQL licence | 0.60 (`shared_buffers` about 25 % of the pod limit) | Yes |
| PgBouncer (CNPG `Pooler`, transaction mode, for the two PHP services) | **C (counted with the PostgreSQL exception)** | ISC | 0.05 | Yes |
| Apache Kafka 4 (1 broker, official JVM image, no operator) | **Java (exception, the only JVM component)** | Apache-2.0 | 0.80 (heap 512 MB; about 1.3 with a 1 GB heap) | Yes |
| Valkey ×2 (standalone, 1-shard cluster) | **C (exception)** | BSD-3-Clause | 0.30 | Yes |
| VictoriaMetrics single, vmagent, vmalert, VM operator, Alertmanager | Go | Apache-2.0 (VM enterprise-only features are not needed) | 0.60 | Yes |
| VictoriaLogs + Vector | Go (VictoriaLogs), Rust (Vector) | Apache-2.0 (VictoriaLogs), MPL-2.0 (Vector) | 0.40 | Yes |
| GO Feature Flag relay proxy (the OpenFeature SDKs are libraries in the language of each service) | Go | MIT, no paid tier | 0.05 | Yes |
| static-web-server | Rust | Apache-2.0 or MIT | 0.12 (4 pods) | Yes |
| alert-bridge | Rust | Ours (licence chosen before the first client release) | 0.03 | Yes |
| metrics-server | Go | Apache-2.0 (bundled with k3s) | 0.04 | Yes |
| system-upgrade-controller | Go | Apache-2.0 | 0.03 | Yes |

**Optional switches and alternatives** (not in the default prod footprint):

| Component | Language | Licence | Role |
| --- | --- | --- | --- |
| CloudFront | n/a (AWS service) | Not open source (AWS service) | Optional CDN, a later Pulumi resource on our AWS only |
| Route53 health checks | n/a (AWS service) | Not open source (AWS service) | Pulumi resource on our AWS only; a client uses its own DNS failover |
| external-dns | Go | Apache-2.0 | Client switch for DNS (3.12) |
| DNS-01 solver | n/a | n/a | Client switch for TLS |
| EBS CSI driver | Go | Apache-2.0 | **Not needed on k3s.** local-path on the EBS root or data volume is used. A client on a CSI platform uses its own driver. |
| cluster-autoscaler | Go | Apache-2.0 | Optional client switch |
| SeaweedFS | Go | Apache-2.0 | **Default S3-compatible store for clients** |
| Garage | Rust | AGPL-3.0 | Optional S3 store, licence noted |
| RustFS | Rust | Apache-2.0 (beta) | Optional S3 store |
| Perses | Go (backend; the web UI bundle is TypeScript) | Apache-2.0 | Optional dashboards, off by default |
| Grafana | Go (backend; the web UI is TypeScript) | AGPL-3.0 (OSI, copyleft) | Alternative only, off |
| k6 | Go | AGPL-3.0 | Internal test tool in test Jobs, not in the client bundle |
| apache/kafka-native | Java sources compiled to a native image (GraalVM) | Apache-2.0 | Local k3d only; Apache does not support it for production |
| Barman Cloud plugin (fallback) | Go (plugin), Python (barman-cloud tools) | Apache-2.0 (plugin), GPL-3.0 (tools, in a separate sidecar, not linked) | Fallback only if the pgBackRest plugin fails the P0 spike |
| Citus | C | AGPL-3.0 | **CI guard only:** a `citusdata/citus` container in core-service CI checks shard-readiness. Optional scale-out step 5 (3.13). Not in the default bundle; prod stays plain PostgreSQL. |
| PgDog | Rust | AGPL-3.0 | A later option for pooling and sharding, to evaluate; not the plan (3.13) |
| ParadeDB `pg_search` | Rust (Tantivy) | AGPL-3.0 | Optional later, for full-text and facets in the core-service roadmap (3.13) |

**Excluded components** (and why):

| Component | Reason |
| --- | --- |
| MongoDB Community, Percona Server for MongoDB | SSPL since 16 October 2018, not OSI |
| ScyllaDB, Couchbase, ArangoDB, SurrealDB | Not OSI (3.13) |
| Redpanda | BSL |
| MinIO | The community edition moved to source-only and maintenance in late 2025 |
| Tansu | Watch item only |
| Envoy Gateway | Apache-2.0 and acceptable, but used only if agentgateway and Traefik both fail the P0 edge spike |
| Strimzi | A Java operator that costs 0.6 to 0.9 GB; Kafka runs as a plain StatefulSet from our chart |
| Reflector | C#; replaced by kubernetes-replicator (Go) |
| GrowthBook | Replaced by GO Feature Flag. It needs the MongoDB API, and its image includes inert enterprise-licensed directories. |
| flagd | Not needed: GO Feature Flag serves clients as well as us |
| WAL-G | Go, Apache-2.0 and mature, but no CNPG-I plugin exists; writing and maintaining one is not planned (3.2) |

A reviewed licence table is part of every platform PR that changes `versions.yaml`, and it is published with each release (3.12).

### 3.12 On-prem checklist

The platform runs on **any on-prem Kubernetes cluster**. Every cloud-specific piece is an optional values switch. This is the checklist a client (and our own CI) works through.

| Area | Default (our AWS) | Client choices and switches | Rule or proof |
| --- | --- | --- | --- |
| Storage | `storage.class=local-path` on the node volume | local-path, Longhorn, OpenEBS or the client CSI. Stateful add-ons take the class from the value. | The chart installs on k3d (local-path) and kind. |
| Exposure | `edge.mode=serviceLB` on the node Elastic IPs | ServiceLB, MetalLB, kube-vip, Cilium L2 announcements or a client `LoadBalancer`. `hostPort` as a switch. | Install tests render all modes. |
| DNS | Static records in Route53 (Pulumi) | Static records, or `external-dns` with RFC2136, PowerDNS, Cloudflare or Route53 | Not installed by default. |
| TLS | HTTP-01 through the edge | HTTP-01, DNS-01 (needs the provider credentials), or a **private CA** for air-gapped clusters | cert-manager issuer is a value. |
| Backups | S3, an IAM-user key in a Secret | **Any S3-compatible store** plus a key Secret. **SeaweedFS** is the default store; Garage (AGPL) and RustFS (beta) are noted options. | `backup.s3.{endpoint,bucket,credentials}`. The restore drill runs against it. |
| Databases | One CloudNativePG cluster `pg` (PostgreSQL 19), one database and login per service, a Pooler for the PHP services | The same chart. A client may point a service at its own PostgreSQL through the connection-string value (the same switch as scale-out step 4, 3.13). Instances and storage class are values. | CI installs the chart on kind and k3d and checks that one login cannot read another database. |
| Identity | `cloud.aws.credentials=secret` | `secret` or `none`. IRSA and Pod Identity are later switches. **No IMDS rule off AWS**: the IMDS deny rule is applied only when `cloud.aws.enabled`. | No pod needs the instance profile. |
| Autoscaling | None. HPA inside fixed nodes. | `autoscaler.enabled` installs cluster-autoscaler | Off by default. |
| NetworkPolicy | Enforced by the k3s embedded kube-router controller | **The client CNI must enforce NetworkPolicy.** Flannel alone does not; k3s adds its controller, other distributions need Calico or Cilium. | **A CI test proves that a denied connection fails** (kind with an enforcing CNI, and k3d). |
| Registry mirroring | Public GHCR | A client mirror (**Harbor**, **zot**) by digest. Images are **multi-arch** (amd64, arm64). Charts are OCI. | The umbrella chart takes `global.imageRegistry`. |
| Signatures | cosign keyless, verified by policy-controller | Keyless needs Rekor and the sigstore TUF root. We **also sign with a cosign key**. An air-gapped client uses a key authority and a **custom trust root**. | Policy fixtures cover both authorities. |
| Mail | SES over SMTP where we run mail | **Any SMTP** through `MAILER_DSN`. SES only on our AWS. | No AWS SDK in the services. |
| Alert intake | Alertmanager → alert-bridge → GitHub issue. AWS events by email or an EventBridge API destination. | Alertmanager receivers (Slack, email, webhook) | alert-bridge is optional. |
| CDN | None | `edge.cdn` for any CDN, or none | Off by default. |
| Feature flags | OpenFeature SDK with the GO Feature Flag relay proxy, flags files in git read by the `github` retriever | The same product (MIT, no paid tier). `flags.retriever=github\|configmap\|file`: an air-gapped client packages the flags files into a ConfigMap (`kubernetesConfigMap` retriever) or a file. Any OFREP-capable provider can replace it. | `flags.provider`. CI evaluates a flag through the relay in k3d. |
| Messaging | Apache Kafka as a plain StatefulSet (JVM image), SASL SCRAM over TLS, `kafka-provision` Job | The same chart, or an external Kafka through a value switch (the provision Job then needs admin credentials). `apache/kafka-native` is for local use only. | CI installs the chart on kind and k3d and runs the provision Job twice. |
| Secret copying | kubernetes-replicator copies the CloudNativePG role Secrets and the public Kafka CA ConfigMap | The same (Apache-2.0, Go) | Covered by the kind and k3d install test. |
| Install | `vilna-platform` umbrella OCI chart plus a **values guide**. **Pulumi is not shipped.** | Helm or Argo CD on the client cluster | **CI installs the umbrella chart on kind and on k3d** for every platform PR. |
| etcd backup | k3s `--etcd-s3` to our S3 | A client documents its own etcd snapshot target (3.4 runbook is shipped) | Documentation in the client bundle. |
| Sealing key | Bring-your-own, generated once, stored offline and in Secrets Manager | The client generates its own key, stores it offline and in its own secret store, and sets auto-renew off | Runbook in the client bundle (3.7). |
| Licences | Licence table (3.11) | Published **per release** with the SBOM | Reviewed in every PR that changes `versions.yaml`. |

### 3.13 Databases: rejected alternatives, shard-ready rules, scale-out path and roadmap

Decided by the product owner on 2026-12-05. The engine, the topology, the pooling and the backups are in 3.2. This subsection records why, and how the design stays able to grow without a rewrite.

**Rejected alternatives** (ADR-style record):

| Alternative | Verdict | Reasons |
| --- | --- | --- |
| TiDB | Rejected | The minimum production size is 2 TiDB + 3 PD + 3 TiKV (TiKV 8 cores and 32 GB each). A 1+1+1 setup needs about 4 to 6 GB (estimate), is below the vendor-supported size, gives no HA and no scale benefit until there are 3 TiKV, and would push prod to about $280 to $340 per month. It speaks the MySQL protocol, so the gateway's sqlx PostgreSQL code (185 production query sites, advisory locks, `LISTEN`/`NOTIFY`, 5 triggers, 4 functions, the SQL sha256 audit chain, `FOR UPDATE` on `iam_policy_epoch`) would need rewriting. It has no `SKIP LOCKED`, and JSON indexes only on declared paths. |
| MongoDB Community, Percona Server for MongoDB | Rejected | SSPL since 16 October 2018, not OSI (3.11). |
| FerretDB + DocumentDB extension on PostgreSQL | Rejected | Adds a translation layer and a second API for no gain once both PHP services use the ORM. |
| Citus from day one | Rejected for now | +1 to 2 GB of memory, CNPG does not manage it, it ties PostgreSQL major upgrades to Citus releases and restricts some features. Nothing is gained until there are several servers. It stays as step 5 of the scale-out path and as a CI guard. |
| YugabyteDB | Rejected | Needs 3 or more nodes. |
| ScyllaDB, Couchbase, ArangoDB, SurrealDB | Rejected | Not OSI licences. |
| Valkey as the primary store | Rejected | RAM-bound, no query language or constraints, a loss window of about 1 s. Valkey keeps its current jobs: cache, sessions, rate limits, locks, OAuth state and the notification history with a 1-day TTL. |

**Shard-ready rules** (apply from day one, mainly core-service):

1. `tenant_id` is on every tenant-owned table and is part of every primary key, unique constraint and foreign key, for example `(tenant_id, id)` and `(tenant_id, normalized_email)`.
2. Every query filters by `tenant_id`, enforced in one place: a Doctrine filter and an API Platform extension.
3. Ids are ULIDs, never single-server sequences.
4. No cross-tenant joins on request paths. Reports go elsewhere.
5. user-service keys by user or organisation id instead of the customer tenant.
6. **CI guard (E34).** core-service CI runs its migrations against a Citus container (the `citusdata/citus` image), calls `create_distributed_table` on every tenant table and `create_reference_table` on the lookup tables (types, statuses), and **fails if the schema is not shard-ready**. Prod stays plain PostgreSQL.

**Scale-out path** (each step is taken only when measured load needs it):

| Step | What | Effort |
| --- | --- | --- |
| 1 | **CNPG replicas**: `instances: 2` to `3`, streaming replication, automatic failover in about 10 to 30 s, the `-ro` service | Hours |
| 2 | **Read routing**: Doctrine `PrimaryReadReplicaConnection` in the PHP services, two sqlx pools (primary and `-ro`) in the gateway | 1 to 3 days per service |
| 3 | **A bigger instance** | Minutes of downtime |
| 4 | **A service that outgrows the shared cluster gets its own CNPG cluster** (logical replication or dump and restore); only the connection string changes | Per service, planned |
| 5 | **Write sharding with Citus** (AGPL-3.0, C) by `tenant_id`, through a Citus image or StackGres, because CNPG does not manage Citus; `create_distributed_table_concurrently` moves tables online and `citus_rebalance_start` fills new workers | 1 to 2 weeks if the shard-ready rules were followed, 1 to 2 months if not |

PgDog (Rust, AGPL) is a later option to evaluate, not the plan. Only core-service is expected to need step 5; the gateway's IAM data is small.

**core-service roadmap: nested and dynamic per-tenant fields (E35).** This is a product feature, not migration work, and takes about 3 to 4 weeks on top of the ORM move. Design:

- Tables: `customers(id, tenant_id, email, ..., attributes JSONB)`, `field_definitions(tenant_id, path, type, filterable, sortable)` and `customer_sort_keys(customer_id, path, num, text, ts)`. Rule 1 puts `tenant_id` into the keys of the sort-key table as well.
- Indexes: a GIN index on `attributes` with `jsonb_path_ops` (any key, any depth), and btree indexes on `(path, num)`, `(path, text)` and `(path, ts)` of the sort keys.
- Writes are validated against a JSON Schema compiled from `field_definitions`, and the sort keys are written in the same transaction.
- Equality filters use `attributes @> '{...}'`.
- API Platform gets a custom `AttributeFilter` and `AttributeOrderFilter` (REST and GraphQL). Doctrine JSONB operators come from `scienta/doctrine-json-functions`.
- Optional later: ParadeDB `pg_search` (Tantivy, Rust, AGPL) for full-text search and facets.

---

## 4. Repository structure, discovery and promotion

### 4.1 bootstrap-infrastructure layout

```text
bootstrap-infrastructure/
├── pulumi/
│   ├── __main__.py, infra/            # existing platform project (logging, backup, cost, security baseline)
│   ├── github-ci-bootstrap/           # existing operator IAM (OIDC, CI roles, boundaries)
│   ├── governance/                    # existing; shrinks to the bootstrap repo only
│   ├── seed/                          # existing seed registry, re-baselined once for the new identities
│   ├── clusters/                      # NEW: ONE project, stacks `test` and `prod`: VPC, EC2/k3s, EIPs, security groups, S3, IAM, DLM, Route53 zone import + records + health checks, k3s user data and first-boot script
│   │   └── imports/{test,prod}.json   # pulumi import manifests for the Route53 zones and records, kept for audit
│   └── components/                    # shared ComponentResources + tag contract
├── policy/                            # CrossGuard (merged from infrastructure-template + compute/DNS/storage rules)
├── platform/                          # everything Argo CD syncs into the clusters
│   ├── versions.yaml                  # the ONE pin file
│   ├── root/{test,prod}.yaml          # app-of-apps per cluster
│   ├── projects/                      # AppProjects (platform + one per service)
│   ├── applicationsets/
│   │   ├── addons.yaml                # one Application per platform/addons/* dir
│   │   └── services.yaml              # SCM-provider discovery of service repos
│   ├── addons/<addon>/                # Chart.yaml (umbrella pin), values.yaml, values-{local,test,prod}.yaml; cloud-specific parts behind switches (3.12)
│   │   └── databases/                 # CloudNativePG cluster `pg` (PostgreSQL 19), Pooler (PgBouncer), pgBackRest plugin (Barman Cloud plugin as fallback), per-service database and login entries (`core`, `users`, `gateway`), sealed login passwords and S3 keys
│   ├── policies/                      # ValidatingAdmissionPolicy (CEL), ClusterImagePolicy, fixture tests
│   └── observability/                 # recording rules, AnalysisTemplates, alert routes, guardrail rules
├── charts/
│   ├── vilna-service/                 # library chart (+ helm-unittest), published to oci://ghcr.io/vilnacrm-org/charts (public)
│   └── vilna-platform/                # umbrella chart for any cluster (3.12), published to the same registry
├── contracts/event-envelope/          # Kafka envelope JSON schema (versioned)
├── local/
│   ├── k3d/cluster.yaml               # k3d cluster + registry
│   ├── Tiltfile                       # whole product: slim platform + include() of service fragments
│   └── services.yaml                  # repo list + sibling checkout paths
├── .github/workflows/
│   ├── service-publish.yml            # REUSABLE: multi-arch build, SBOM, provenance, sign (keyless and key), chart push, release PR
│   ├── service-ci.yml                 # REUSABLE: chart lint, render, kubeconform, policy fixtures, contract lint
│   ├── service-promote.yml            # REUSABLE: soak check + fast-forward deploy/prod (org GitHub App)
│   ├── service-rollback.yml           # REUSABLE: reset deploy/prod to a previous prod tag
│   ├── library-chart.yml, platform-ci.yml   # platform-ci installs the umbrella chart on kind and k3d
│   └── pulumi-*.yml                   # existing AWS preview/up/drift controller
└── docs/{adr,runbooks}/               # runbooks: node loss and out-of-service taint, etcd restore, sealing key, client install
```

### 4.2 Service repository layout (identical for every deployable repo)

```text
<service>/
├── Dockerfile                         # prod target: non-root, read-only rootfs, digest-pinned bases
├── deploy/
│   ├── chart/
│   │   ├── Chart.yaml                 # dependency: vilna-service (OCI, pinned version + digest in Chart.lock)
│   │   ├── values.yaml                # service defaults
│   │   ├── values.schema.json         # typed config contract (fails render on missing or invalid values)
│   │   ├── values-local.yaml          # 1 replica, dev-secret, local hosts
│   │   ├── values-test.yaml           # 1 replica, test hosts, test DB names
│   │   ├── values-prod.yaml           # 2 replicas, HPA bounds inside the fixed nodes, prod hosts
│   │   ├── release.yaml               # image.digest + chart version/digest + source-sha. The ONLY file Argo CD reads from git. WRITTEN ONLY BY THE ORG GITHUB APP (4.3).
│   │   ├── templates/                 # thin: {{ include "vilna-service.all" . }} + service extras
│   │   ├── sealed/{test,prod}/        # SealedSecrets
│   │   └── tests/                     # helm-unittest
│   ├── routes/<service>.json          # gateway route set, applied by the post-promotion route Job (5.3)
│   ├── flags/{test,prod}.yaml         # GO Feature Flag definitions per environment, read from git by the relay proxy (3.8); changed only by PR
│   └── Tiltfile                       # fragment: docker_build + helm(values-local) + port forwards
└── .github/workflows/
    ├── ci.yml                         # calls service-ci.yml on every PR
    ├── publish.yml                    # on push to main (paths-ignore: deploy/chart/release.yaml): calls service-publish.yml
    └── promote.yml                    # schedule + status event: calls service-promote.yml
```

**Library chart `vilna-service`** renders from values: Rollout (canary, `maxUnavailable: 0`), Service, ServiceAccount, ConfigMap, HPA, PDB, NetworkPolicy, ServiceMonitor, PrometheusRule (converted by the VictoriaMetrics operator), topology spread by hostname, probes (`/ping` startup and liveness, `/api/health` readiness by default), `preStop` (sleep action), `terminationGracePeriodSeconds` greater than preStop plus drain, PreSync migration Job, worker Deployments (one consumer per pod, fixed replicas with a CPU HPA), the `kafka-provision` Job (topics, SCRAM users and ACLs from values, 3.9), an optional flags ConfigMap (client switch, 3.12), the init-container + emptyDir runtime-config pattern (crm), and HTTPRoute for edge-routed web services (the TLSRoute passthrough for the gateway is configured on the edge).

Chart templates are named `*.yaml`. The protected yamllint/Prettier configuration that forced `*.yaml.txt` in notification-service needs one ignore rule for `deploy/chart/templates/**`. That change goes to a maintainer under the approval label in each template and in notification-service (svc-rust §1.7).

### 4.3 How Argo CD discovers applications

- Each cluster runs its **own Argo CD** in a pull model, so no cross-cluster credentials exist, and CI never needs the kube API.
- `platform/applicationsets/services.yaml` uses a **matrix generator**: an SCM Provider generator (GitHub, org `VilnaCRM-Org`, authenticated by the read-only Argo CD GitHub App) times a **git files generator** that reads `deploy/chart/release.yaml` of each repo at the revision for the cluster (`main` in test, `deploy/prod` in prod). The SCM generator alone yields only the repo, branch and SHA; the git files generator supplies the chart version and digest. **The ApplicationSet template copies the git SHA from the generator (`{{.sha}}`) into an Application annotation, `vilna.io/source-sha`**, so that every Application states which commit of `main` (test) or `deploy/prod` (prod) it is deploying. Argo CD Notifications reads this annotation to post commit statuses against that exact SHA (4.4).
- **Explicit allow-list.** The repo topic `vilnacrm-deployable` and `pathsExist: deploy/chart/Chart.yaml` are only conveniences, because a topic is a repository setting outside git. Authorization is the list in `platform/projects`: the SCM generator's `repositoryMatch` filter is rendered from the AppProject file names, a CI check keeps the two equal, and every generated Application names the AppProject `<service>`, so a repo without an AppProject is rejected at sync.
- For each match it creates Application `<service>-<env>` with **one source**: the chart `oci://ghcr.io/vilnacrm-org/charts/<service>` at the version and digest in `release.yaml`. The chart carries its own `values.yaml`, `values-<env>.yaml`, `values.schema.json` and `sealed/<env>` (see the packaging model below), selected by a `valueFiles` entry inside the chart.
- **OCI digest pinning.** Argo CD Helm OCI sources pin by version, and pinning by digest depends on the Argo CD version. The pinned Argo CD version must support a digest `targetRevision` for Helm OCI charts (verified in P2). If it does not, a PreSync check verifies that the pulled chart's digest equals `release.yaml` and the sync fails otherwise.
- **Sync policy:** automated with `selfHeal`. Prune applies only to resources the Application owns. Server-side diff is used.
- ui-toolkit and the templates are never discovered: they have no topic and no chart path.

**One model for the chart/values gap: package the values into the OCI chart.** A chart built from commit X on `main` cannot be matched to a git revision that does not exist before the merge, so no gate may wait for a post-merge artifact before the merge. Instead the whole deploy configuration travels inside the signed artifact, and git carries only `release.yaml`:

1. The OCI chart contains `templates/`, `values.yaml`, `values-local/test/prod.yaml`, `values.schema.json` and `sealed/<env>`. Argo CD never renders `values-test.yaml` from git, so test cannot render new values against an older chart. The chart version, its values and its schema always match, because they are one signed digest.
2. `release.yaml` records `source-sha: X` next to the image and chart digests. It is written by the release PR that `publish.yml` opens after the push to `main`.
3. The release-PR CI check fails if anything under `deploy/chart/**` other than `release.yaml` changed between X and the release PR's base. A later merge produces its own newer release PR, which **supersedes** (auto-closes) older open release PRs. Because there is no pre-merge gate, a code or chart PR merges at any time; test picks the change up when its release PR merges.
4. A change to a required value or a sealed secret is safe, because the image digest and the chart (with its values) are published together in the same release PR.
5. **`release.yaml` ownership is enforced by checks, not by CODEOWNERS** (a GitHub App cannot be a CODEOWNER or a team member, and commit author metadata is user-controlled and spoofable). The control is a **required workflow** (`service-ci.yml`, run from bootstrap-infrastructure, so a PR cannot edit it) that verifies two things: the PR author is the org GitHub App's bot account, and the only file the PR changes is `deploy/chart/release.yaml`. A branch ruleset requires that workflow, requires a PR for `main`, and lists the App on the bypass list for merging only. Any other PR that touches `release.yaml` fails the check. File-path push rulesets are used as an extra layer only if they are available on the org plan for these repositories, and nothing relies on them. One narrow second case is allowed: a `flag-kill` PR from alert-bridge (App identity) that changes only `deploy/flags/prod.yaml` and only disables flags (4.4).

### 4.4 Promotion without an environments repo: the `deploy/prod` release ref

**Decision.** Test deploys the head of `main`, whose `release.yaml` names a signed digest. Prod deploys the protected branch `deploy/prod`. Only the org GitHub App may write `deploy/prod`. It fast-forwards the branch to a commit of `main` that has already passed canary analysis and soak in test, and tags it `prod/<YYYYMMDD>.<n>`.

```mermaid
sequenceDiagram
  participant Dev as Developer or agent
  participant Main as service repo main
  participant CI as GitHub Actions
  participant App as Org GitHub App
  participant T as Argo CD (test)
  participant P as Argo CD (prod)
  Dev->>Main: PR (code + values), required checks, merge by App
  CI->>CI: build, SBOM, provenance, cosign sign image + chart
  CI->>Main: release PR: deploy/chart/release.yaml = new digests
  App->>Main: merge after checks (cosign verify, render test+prod, policy fixture tests)
  T->>T: sync main, Rollout canary + AnalysisRuns
  T-->>Main: commit status deploy/test = success|failure on the SHA in the vilna.io/source-sha annotation (Argo CD Notifications)
  CI->>CI: promote.yml: newest commit with deploy/test=success, revision soak elapsed, e2e green, no hold, not excluded by deploy/prod=failure
  App->>Main: fast-forward deploy/prod to that commit, tag prod/YYYYMMDD.n
  P->>P: sync deploy/prod, Rollout canary + AnalysisRuns
  P-->>Main: commit status deploy/prod
  alt prod analysis fails
    P->>P: Rollouts aborts to the stable ReplicaSet (seconds)
    App->>Main: service-rollback.yml resets deploy/prod to the previous prod tag (git = reality)
    App->>Main: sets deploy/prod=failure on the bad commit and opens a hold-prod issue (promotion blocked)
  end
```

| Element | Rule |
| --- | --- |
| Test traffic | Test has only synthetic data, so **bootstrap runs a continuous synthetic load in test**: one k6 scenario per service (login, CRUD, event publish, SSE subscribe, page fetch) as in-cluster Jobs, sized at least 2× the AnalysisTemplates' minimum-traffic thresholds, within the memory budget of 10.2 (a few small Jobs, not a load test). Without it the gate would stay Inconclusive and stall every promotion. |
| Soak definition | Soak is the wall-clock time that the candidate's **rendered revision (image digest plus chart version/digest plus rendered values)** has been the stable revision in test, not the age of the commit. A commit that changes no manifests (docs, tests, release PRs that change nothing rendered) inherits the soak of the running revision and does not reset it. A merge that changes the rendered revision restarts the clock, but promotion picks the newest commit *already soaked*, so a busy `main` does not starve prod. |
| Soak in test | Default 2 h of healthy AnalysisRuns with the minimum-traffic condition met (fed by the synthetic load). The **24 h `schema-change` soak label is deferred** (8): until it exists, a maintainer opens a `hold-prod` issue by hand for an expand/contract migration or a Kafka contract change and closes it after 24 h. A per-repo value in `promote.yml`; it can be raised and never lowered below 1 h. |
| Status wiring | Argo CD Notifications posts `deploy/test` (and `deploy/prod`) as a commit status **against the SHA in the Application's `vilna.io/source-sha` annotation** (4.3), once the Application is Healthy and its Rollout analysis has finished. The **digest cross-check fallback is deferred** (8): the `vilna.io/source-sha` annotation is the only link between a status and a commit. |
| Extra gates | The org-wide e2e suite (notification-service #25) is green on test for that commit. No open issue labelled `hold-prod` exists in the repo, and the commit has no `deploy/prod=failure` status (below). bootstrap's `deploy/prod` is not mid-change, so platform and service promotions never overlap. |
| Ruleset on `deploy/prod` | Push by the org GitHub App only. No PRs, no deletion. A non-fast-forward push is allowed only to the App and is used only by `service-rollback.yml`, which resets to an existing `prod/*` tag. |
| Platform add-ons | The same model applies to bootstrap-infrastructure's `platform/`. The test Argo CD tracks `main`, the prod Argo CD tracks `deploy/prod`. Soak is 24 h and requires every service Rollout in test to stay healthy. |
| Feature exposure | Separate from deploys. New behaviour ships dark behind a flag created disabled in every environment (services use the OpenFeature SDK with the GO Feature Flag provider). Definitions live in git: `deploy/flags/test.yaml` and `deploy/flags/prod.yaml` in each service repo, read by the relay proxy of each cluster with the `github` retriever from `main` (poll about 60 s), so a merged flag PR takes effect within minutes and needs no deploy. Only the team lead and the maintainers change them, by pull request. A required check (`flags-lint`: schema, default variation off, no flag removed while the code references it) runs on every flags PR. The ladder QA → 1 → 5 → 25 → 50 → 100 is one PR per flag that commits GO Feature Flag **scheduled rollout** steps (the QA cohort rule first, then percentage steps with dates) or a **progressive rollout** ramp; the team lead extends, pauses or reverts it by a later PR. **Guardrails are evaluated by our automation** (vmalert queries on the exposed cohort); on a breach alert-bridge opens a PR labelled `flag-kill` that disables the flag in `prod.yaml`, and the App merges it as soon as `flags-lint` passes (a few minutes end to end). A/B tests use GO Feature Flag **experimentation rollouts** (start and end dates) and its **data exporter** (evaluation events to the Kafka topic `flags.evaluations.v1`, or to S3 for a client). The analysis is a small Rust job in the team-lead engine, deferred until the first real experiment. |
| Bad-commit block | A prod abort or rollback **automatically records a block**: the App sets commit status `deploy/prod=failure` on the failed commit and opens a `hold-prod` issue. `promote.yml` treats `deploy/prod=failure` as a permanent exclusion of that commit **and of every earlier commit**, so the fail, reset, re-promote loop cannot occur. **One rule for the hold:** while a `hold-prod` issue is open no promotion happens, and the hold is closed only by a human. A newer soaked commit does not close it. There is no exception until the expedited path exists (deferred, below). |
| Expedited path | **Deferred** (8). Until it is automated there is no way around the soak, the e2e gate or an open hold except a human closing the hold, so a hotfix waits at most the 1 h minimum soak. The design to automate later: an owner dispatches `service-promote.yml` with `expedite=true` and an incident issue number; the App skips the soak and e2e, still runs the full prod canary, never bypasses `deploy/prod=failure` on the target commit, and records the actor, reason and commit in the audit log. |
| Rollback | (1) A canary failure is aborted automatically by Rollouts, git is reset by the App, and the bad commit is blocked (above). (2) A post-promotion regression is fixed by a maintainer dispatching `service-rollback.yml` with the previous tag; it takes effect within one Argo sync, under 3 min. (3) A feature regression is fixed by a flag PR that disables the flag, with no deploy (a few minutes; alert-bridge opens it on a guardrail breach). (4) In test, a revert PR on `main`. |

**Why this mechanism:**

- Prod runs **the exact commit** (code, chart, values and digest) that ran in test. It is the closest equivalent to "the same artifact promoted" that git alone can give.
- There is no second write per release. The prod digest is not copied anywhere.
- The history is plain git: tags plus a reflog of a protected branch.
- **Rejected: Argo CD Image Updater write-back.** It commits without PR checks.
- **Rejected: per-env digest-copy PRs.** They need two writes per release and let test and prod values drift apart on `main`.
- **Rejected: OCI-only promotion.** It is not a git write.
- **Known gap:** `values-prod.yaml` changes are first exercised in prod. They are mitigated by rendering prod in CI, by the policy fixture tests, and by the prod canary.

---

## 5. Per-service migration plan

Every service has the same zero-downtime baseline:

- 2 replicas in prod (1 in test, where the canary runs as a surge pod), PDB, hostname topology spread;
- startup, readiness and liveness probes, with liveness never depending on downstream services;
- `preStop` and grace time longer than the drain plus the edge's endpoint-removal delay;
- a canary with `maxUnavailable: 0` and AnalysisRuns;
- expand/contract migrations as a PreSync Job (expand only; contract in a later release once N-1 is gone);
- N/N-1 API and event compatibility;
- new behaviour behind an OpenFeature flag (provider: GO Feature Flag, definitions in git).

### 5.1 Summary per service

| Service | Target shape | AWS to replace | Data move | Cutover | Order |
| --- | --- | --- | --- | --- | --- |
| notification-service | Rollout 2 (slow scale-down), ClusterIP behind the gateway, own topic `notifications` (1 partition) and Kafka user (provision Job), history in `valkey-history` | none | none: the topic is created fresh and the history rebuilds from Kafka | Greenfield. Test, then prod by ref. | **1st (pilot, P2)** |
| api-gateway-service | `iam-gateway` Rollout (2 in prod, 1 in test, values per 3.4) reached by TLS passthrough and PROXY protocol v2 from the edge; `iam-control` Rollout; PreSync `service migrate`; `iam-bootstrap` as a git-declared idempotent Argo CD hook Job (5.3) | SQS client and probe inherited from the template; `AWS_REGION` required | `gateway` database and login in `pg`, created new, direct session-mode connection, unless the inventory finds an RDS instance (then dump and restore, 5.8). Kafka state topics are rebuilt by the outbox relay. | Greenfield. `api.<domain>` records created. | **2nd (pilot, P2)** |
| user-service | `api` Rollout (FrankenPHP), worker Deployments per stream (mail, batch, domain events) with fixed replicas, PreSync Doctrine migrations Job (expand only) | SQS → Kafka (#536), EMF → Prometheus metrics, SQS health → Kafka metadata check, SES → `MAILER_DSN` (D1), ECR publish → GHCR | Database `users` in `pg` through Doctrine ORM (E33, 3 to 4 engineer-weeks), created new; if a live store is found, a one-off export and import in the cut-over window (5.4, 5.8). JWT/OAuth/2FA keys generated once and sealed. | Greenfield behind the gateway. Exposure through the flag ladder, starting with the QA cohort. | **3rd (P3)** |
| core-service | `api` Rollout (plain HTTP :8080, no Mercure), new worker Deployment (domain-events, cache-refresh), PreSync Doctrine migrations Job (expand only) | SQS → Kafka (#396), EMF → Prometheus metrics, SQS `createQueue` probe | Database `core` in `pg` through Doctrine ORM (E32, 2 to 3 engineer-weeks), created new; a one-off export and import if the inventory finds a live store (5.7) | Greenfield, **gated on security blockers** #330, #332, #335, #343, #344 | **4th (P3)** |
| crm | Rollout 2 of a static-web-server image (init container renders runtime config into an emptyDir), HTTPRoute via the edge, flags through OpenFeature | CodePipeline layer, S3 site bucket, CloudFront | none | **Live site.** DNS switch after the in-cluster canary passes (5.5). | **5th (P4)** |
| website | Rollout 2 of a static-web-server image generated from `config/routes.json` and the security headers, HTTPRoute via the edge | CodePipeline layer, S3 site bucket, CloudFront Functions | none | **Live site.** Same as crm. | **6th (P4)** |
| ui-toolkit | none | none | none | n/a | n/a |

Order rationale:

- **notification-service** goes first. It is the only service that is already chart-shaped, signed and AWS-free, with no data. So it proves the library chart, the admission policies, Argo CD, Rollouts, promotion, Kafka and Valkey without migration risk.
- **The gateway** goes second because every API needs it, and it proves TLS passthrough and PROXY protocol on prod before any user exists.
- **user-service** goes third because the gateway consumes `user.events.v1` from it and the CRM needs auth.
- **core-service** follows, but only after its security blockers are cleared, so it can slip to the end of P3 without blocking the frontends.
- **The frontends** follow once their APIs exist in Kubernetes.

### 5.2 notification-service

1. Move the chart onto `vilna-service`. Rename `*.yaml.txt` after the maintainer-approved lint rule. Add `values-local/test/prod`, `release.yaml` and the Tilt fragment.
2. Declare the topic `notifications` (1 partition, RF 1 and ISR 1 in both environments (one broker), retention ≥ the longest acceptable catch-up) and a Kafka user (SCRAM, created by the `kafka-provision` Job, 3.9) with **Read and Describe** on `iam.events.v1` (it lists the partitions and offsets of that topic), **Read** on group `notification-history`, and **Read, Write and Describe** on `notifications` (plus IdempotentWrite if used), because ADR 0030 has the service write `notification.unread-count` records to that topic.
3. Convert the Deployment to a Rollout. Canary steps 25 → 50 → 100 by replica ratio, with analysis between steps. Scale-down is slow, and the preStop and grace budget stays at 60 s.
4. Run the rolling-restart-under-load test and the capacity measurement on the test k3s node (#23 rewrite).
5. Register its route file with the gateway through the post-promotion route Job (5.3) (#17). The CRM subscribes through `api.<domain>`.
6. Promote to prod by ref after e2e (#25).

**Rollback:** Rollouts abort or a ref reset. A Valkey loss costs history, which rebuilds from Kafka, **and also read and delete (mark/delete) state, which exists only in Valkey; deleted items would reappear and read marks reset.** **Coordination:** per the product owner's instruction, a separate agent session owns notification-service PRs. Its issues and PRs are changed only in coordination with that session or with the user's explicit go-ahead.

### 5.3 api-gateway-service

1. Remove SQS, the SQS probe and the requirement for `AWS_REGION`. Do it in the template first and deliver it by template-sync, or directly.
2. Adopt `service-publish.yml`, so images and charts are signed and pinned by digest, replacing the `0.1.0` tag.
3. Convert `deploy/kubernetes/*.yaml` into the thin chart. Keep the ADR 0028 invariants as helm-unittest tests, with the single-AZ values of 3.4.
4. Move `deploy/platform/{strimzi,valkey,loki,alloy}` out: Kafka and Valkey to bootstrap (the gateway uses the standalone `valkey`, so its multi-key Lua scripts need **no change**); Loki and Alloy are dropped (VictoriaLogs and Vector replace them). The repo keeps only its own topics and users.
5. Drop the mesh listener (#16 and #11 are rewritten to use NetworkPolicy).
6. **Take traffic by TLS passthrough.** The gateway terminates TLS itself behind the edge's TLSRoute: it mounts the cert-manager Certificate and reloads it on renewal, and it accepts PROXY protocol v2 and takes the client address from it. Both are gateway features, tracked in E16.
7. Run the capacity measurements (#20) on the test node with the single-AZ values of 3.4, and check them again in prod before exposure.
8. Onboard upstreams with route files from each service repo.

**Route registration and bootstrap (one git-driven mechanism, no manual write).**
- **Credentials.** Service principals are declared in the gateway's values and seeded by the same git-driven bootstrap Job; no credential is minted by hand. Preferred: the route Job authenticates to the management API with a **gateway-trusted ServiceAccount token** (a projected token with a gateway audience, validated by TokenReview; the allowed ServiceAccounts are listed in the gateway values). This needs a gateway feature, tracked in E16. If the gateway cannot take it, the fallback is per-service credentials created by the bootstrap Job from the declared principals and delivered as SealedSecrets by a maintainer.
- **`iam-bootstrap`.** The admin user id per environment is a gateway value (`bootstrap.adminUserId`). The Job is **always enabled and idempotent**: it does nothing once the admin and the principals exist, so no follow-up PR to switch it off is needed.
- **Route Job timing.** Each service chart ships the route-register Job (library chart template `route-register`), which applies `deploy/routes/<service>.json` through the management API (`--repair-routes` semantics, no-op when unchanged). It is **not** an Argo CD PostSync hook, because PostSync runs at sync time while the canary is still in progress. It is the **last step of the Rollout's canary** (after `setWeight: 100`) as an Analysis with a Job metric, so routes are registered only once the new revision is fully promoted. Route files must also stay N/N-1 compatible: a route that points at a path served only by the new revision is added in the release that ships the path, and a route is removed only in a later release.
- If the gateway later gains discovery from chart labels or a CRD (#16), the Job is replaced without changing the repo contract.

**Zero downtime:** `service drain` as preStop and 90 s grace. `terminationGracePeriodSeconds` is at least 120 s, so endpoint removal and the open passthrough connections drain first. Canary is by replica ratio (the gateway is not edge-routed by HTTPRoute weights). Stream re-authorization on rollout is accepted.

**Data:** the `gateway` database and login in `pg` are new (A1-true). The gateway connects **directly to the instance in session mode**, not through the Pooler, because it uses advisory-lock leadership, `LISTEN`/`NOTIFY` and session state. The Kafka state topic rebuilds from PostgreSQL through the fenced outbox. Migrations are additive only, because control-plane N and N-1 share the topic format. Its IAM data is small, so it is not expected to outgrow the shared cluster (3.13).

### 5.4 user-service

1. Make the image production-ready (#532): non-root, slim runtime stage, no composer or git, no baked `.env`, `/healthz` liveness, `/api/health` readiness, timeouts (#533), keys from a Secret.
2. Make consumers idempotent (#531). Then move to Kafka through the shared PHP transport (#536), with retry and DLQ topics, keyed by user id, and publishing `user.events.v1` for the gateway.
3. Replace EMF with Prometheus metrics (or OTLP metrics straight to VictoriaMetrics). Replace the SQS health check with a Kafka metadata check. Switch logs to JSON at info level with PII scrubbing (#471). Cache, lockout counters and OAuth state use the standalone `valkey` with **no code change**.
4. Mail via `MAILER_DSN`, per D1; SES over SMTP is recommended, so the app has no AWS SDK. Then remove `aws/aws-sdk-php`, `amazon-sqs-messenger` and `amazon-mailer`.
5. Flags through the **OpenFeature SDK** with the GO Feature Flag provider (OFREP to the in-cluster relay; the PHP provider is checked in the P0 spike, 3.8), and `deploy/flags/{test,prod}.yaml`.
6. Add the chart, values, Tilt fragment, route file and CORS values (`frontendBaseUrl`, from user-service-infra #82). Run the Behat and integration suites against PostgreSQL 19 in compose and in CI (3.2).
7. **Move persistence from Doctrine ODM (MongoDB) to Doctrine ORM on PostgreSQL (E33), 3 to 4 engineer-weeks** (code audit estimate). The 11 collections and 1 superclass become entities and tables, with 5 custom Doctrine types and 7 repositories, and the 5 League OAuth persistence adapters are ported. The partial unique index on `normalizedEmail` becomes a partial unique index in PostgreSQL that covers non-empty values only (it is not a soft-delete rule). The TTL on `PendingTwoFactor` becomes a scheduled cleanup (a CronJob) or a Valkey key with a TTL. The `updateOne` compare-and-swap becomes a guarded conditional write, `UPDATE ... WHERE <guard>` (user-service has no version column), and zero updated rows is the conflict. Tests that pin today's behaviour of the OAuth adapters and the compare-and-swap are written before the move (R4). The service runs behind the Pooler in transaction mode, so it uses no session state or advisory locks. Keys follow the user or organisation id, not a customer tenant (3.13).

**Data (A1-true):** there is no live store, so the `users` database is created fresh by the migrations. Never recreate a store that exists; the A1-false branch (5.8) applies if the inventory finds one. **Data migration, only if a MongoDB-compatible store holds data:** a one-off export from that store and an import into PostgreSQL during the cut-over window, with writes frozen at the gateway route. It is verified by a dual-read script (every record read from both stores and compared) plus row counts and checksums, and the old store stays snapshotted until the soak ends (R36). Valkey starts empty: cache, lockout counters and OAuth state are short-lived.

**Cutover (A1-true):** there is no legacy runtime. The greenfield route is exposed at the gateway route behind the flag `user-service.k8s-exposure`. Exposure semantics: the flag controls the **gateway route's upstream and caller visibility** (QA cohort callers first, then 1 / 5 / 25 / 50 / 100 % of callers), so "1 %" is 1 % of caller sessions, and there is no fallback runtime because none exists; the fallback is "route disabled" (0 %). The gateway has no flag integration today: the flag is evaluated by the **frontends** (crm, website) and by the QA tooling through OpenFeature, which decide whether to call the user API route, so the exposure ladder is a caller-side flag, not a gateway feature. Guardrails are evaluated by our automation (3.8). A/B analysis is deferred.

### 5.5 crm

1. Package the SPA as a container image served by **static-web-server** (Rust, Apache-2.0 or MIT) with an init container that renders `index.html` and `serve.json` into an emptyDir, so the root filesystem stays read-only. The product is then self-contained for clients.
2. Remove localhost from the prod CSP baseline.
3. Move flags to the OpenFeature web SDK with the GO Feature Flag web provider, calling `flags.<domain>` (3.6). The `APP_CONFIG_GROWTHBOOK_*` settings are replaced by one flags endpoint setting (named in E18).
4. Remove `REACT_APP_CONTINUOUS_DEPLOYMENT_HEADER_*` from the SPA.
5. Remove the sandbox workflows (per D3).

**Cutover (zero downtime): a DNS switch.** Only the Route53 zone is imported (section 6). CloudFront, ACM, WAF and the S3 buckets are **not** imported and stay in the frozen Terraform stack. There is no S3 publish Job, no republish Job and no CloudFront continuous-deployment ladder.
1. **Until the switch the old pipeline keeps feeding S3** (`ci-cd-crm-*-pipeline`, 6), so the CloudFront site stays current and is the rollback.
2. Deploy the in-cluster Rollout in prod. Its canary and analysis run as for any service. It is first reachable on a parallel host name (`app-k8s.<domain>`, one record and one certificate), where a human and the k6 probes check it.
3. **Asset check:** fetch `index.html` from the CloudFront origin and from the in-cluster origin, and confirm every referenced hashed asset returns 200 from the in-cluster origin.
4. **Switch:** one previewed Pulumi change replaces the record's CloudFront alias with the multivalue A records of the edge (TTL lowered to 60 s 24 hours earlier). The old pipeline's deploy action is disabled in the same change.
5. **Rollback** is the same change in reverse: Pulumi points the record back at the CloudFront alias. CloudFront and S3 hold the last build published before the switch, so a rollback inside the soak serves that build; releases made after the switch are not copied there. For static sites this is accepted. A Rollouts abort or a `deploy/prod` ref reset is the normal rollback after the switch.
6. The **Terraform stack stays frozen as the rollback for 14 days**, then a human destroys it (section 7). CloudFront can come back later as a new Pulumi resource (3.6).

### 5.6 website

1. Add a runtime-config seam on the crm pattern, so one digest runs in test and prod (svc-frontends §1.8).
2. Fix `*.localhost` for local.
3. Generate the static-web-server configuration (redirects, rewrites, security headers, cache classes) from one source (`config/routes.json`, `config/security-headers.json`). Static-web-server then serves the website from the image, and the CloudFront Functions are retired with the Terraform stack.
4. Re-point `verify-edge-allowlist` and `lint-headers` at that config.

Cutover is the same DNS switch as crm (5.5), including the parallel host name, the asset check and the 14-day frozen Terraform rollback.

### 5.7 core-service

1. Clear the security blockers before any public route (#330, #332, #335, #343, #344): authentication and authorization at the gateway and in the app. **core-service waits for these before it is promoted to prod.**
2. Remove Mercure (#355).
3. Use plain HTTP :8080.
4. Keep secrets out of the image (the secrets half of the work of #327, which is itself titled signed, multi-arch, reproducible image).
5. Move to Kafka (#396) with UUID v7 event ids, `auto_setup: false` and idempotent consumers. Add the missing worker.
6. Prometheus metrics instead of EMF. Cache on the standalone `valkey` with no code change.
7. Chart and values. Flags through OpenFeature.
8. **Move persistence from Doctrine ODM to Doctrine ORM on PostgreSQL (E32), 2 to 3 engineer-weeks** (code audit estimate). The 3 flat collections (Customer, CustomerStatus, CustomerType) become tables, the custom `UlidRangeFilter` is rewritten for the ORM, and cursor pagination stays on the `ulid`. The **shard-ready rules (3.13) apply from the first migration**: `tenant_id` in every key, one tenant filter, ULID ids, and the Citus CI guard (E34).

**Data:** a new database `core` in `pg`. If the inventory finds production data elsewhere, do a one-off export from that store and an import into PostgreSQL in the cut-over window (a quiet time, writes frozen), verify with a dual-read script, row counts and checksums before exposure, and keep the old store snapshotted until a human tears it down (R36). **Exposure:** a flag on the CRM caller side, QA → 100.

### 5.8 A1-false branch (gateway and user-service), one paragraph

If the P0 inventory finds a live DocumentDB, RDS, SQS or ElastiCache for user-service or the gateway, the data moves by **dump and restore inside a short write freeze**, not by import and not by a parallel run (two live copies would diverge). Secrets are copied byte-for-byte from Secrets Manager into SealedSecrets and never regenerated, so issued tokens and 2FA enrolments survive. In order: take a snapshot; freeze writes at the gateway route; drain SQS with the legacy consumers to 0 and review the DLQs; run `mongodump` (the MongoDB-compatible store) or `pg_dump` (RDS) from a one-off task inside the legacy VPC to an S3 prefix; import with a one-off Job into the matching database of `pg` (`users`, `core` or `gateway`; the MongoDB export goes through the ORM mapping, RDS through `pg_restore`); verify counts, indexes and checksums, and run the dual-read script; replay the outbox so `user.events.v1` carries current state; switch the route and lift the freeze. The target freeze is 15 minutes or less, measured in a test rehearsal on a restored snapshot copy. The old stores are snapshotted, stopped (a stopped RDS or DocumentDB restarts after 7 days, so the stop is renewed or the verified snapshot is relied on) and kept until a human tears them down after the soak (section 7). The temporary restore role, Job and dump prefix are removed after the switch. The detailed steps are written only if the inventory chooses this branch (a P0 exit decision), and they are then added to P3. No VPC peering is needed, so the peering part of user-service-infrastructure #83 can be closed.

---

## 6. Data and state migration

**Rule for every step:**

1. Back up.
2. **AWS resources that stay (the Route53 zones and records, the SES identity and DKIM records):** import with `protect: true` and `retainOnDelete: true` set **before** the resource leaves its old stack.
3. Run `pulumi preview` and require **zero** changes (CrossGuard fails any `delete` or `replace` on stateful types).
4. Remove the resource from the old state with `terraform state rm` or `pulumi state delete --target-dependents=false`. Never destroy.
5. Verify.
6. **Managed databases that go away (DocumentDB, RDS):** they are not imported into Pulumi. The sequence is: inventory, dump, restore into the cluster, verify counts and checksums, and keep the old managed database stopped and snapshotted until a human tears it down after the soak (5.8). A MongoDB-compatible source is imported through the ORM mapping, not restored as a dump.

Every step runs in test first, then prod. A human runs every step that changes ownership. **Only the Route53 zones and records are imported.** CloudFront, ACM, WAF and the site S3 buckets are not imported.

| Item | Today | Target owner | Method | Backup before | Verification |
| --- | --- | --- | --- | --- | --- |
| Route53 hosted zones `vilnacrm.com`, `vilnacrmtest.com` + all records | Terraform (website/crm infra) | `pulumi/clusters`. The edge host records become static multivalue A records (with health checks in prod) at the DNS switch (5.5). | `pulumi import` (zone and record IDs), JSON import file generated from `terraform state pull` | Route53 zone export (`list-resource-record-sets` to S3), Terraform state copy | Zero-diff preview. `dig` against each NS for every record before and after. Name servers unchanged. |
| CloudFront (prod + staging distributions, continuous-deployment policy, Functions, OAC), ACM certificates, WAFv2 ACL(s) | Terraform | **Not imported.** They stay in the **frozen Terraform stack as the rollback for 14 days after the DNS switch**, then a human destroys them. CloudFront may return later as a new Pulumi resource. | None. The record's previous CloudFront alias value is kept in the Pulumi change history. | `get-distribution-config` and WAF rule JSON archived | After the switch, a revert of the record serves the CloudFront site (rehearsed in test). |
| Site S3 buckets + replication + logging buckets | Terraform | Stay in the frozen stack as the rollback origin, destroyed by a human at day 14. Log buckets are kept until retention ends. | Not imported. Humans delete. | S3 versioning on; AWS Backup on-demand copy | Object count and ETag sample before deletion |
| IAM users, groups and roles (crm/website `iam-groups`: `aws_iam_user` admin_user, users, groups; `crm-iam`/`website-iam`: backend, frontend, qa, devops and admin roles) | Terraform | **Decided in P0 per principal after an access inventory** (who uses each, from CloudTrail last-used data and the team list): rebuild the kept ones in bootstrap (IAM Identity Center permission sets preferred, else Pulumi roles), retire the rest | `terraform state rm` for each kept principal **after** it exists in bootstrap; retired principals are destroyed by the human teardown | IAM credential report, role and policy JSON export | Every named human can still sign in and perform their role (P5 exit); `aws iam get-account-authorization-details` diff |
| `ci-cd-iam` stacks (pipeline roles) | Terraform | Deleted with the pipelines | Destroyed in teardown after the pipelines are gone | State copy | No workflow assumes these roles |
| `github_actions_secret` resources (Terraform GitHub provider writing secrets into app repos) | Terraform | Deleted | Remove each secret **only after the consuming workflows are gone** (workflow-by-workflow grep of the app repos); `terraform state rm` before destroy so the destroy does not delete secrets still in use | List of secret names per repo | No workflow in the app repos references a removed secret |
| Terraform state buckets + DynamoDB lock | Terraform backend | Deleted last | n/a | Copy of state files to the bootstrap `backups` bucket (KMS, 1-year retention) | `terraform state list` is empty for all stacks |
| user-service-infrastructure stack (test/prod) | Pulumi, governance backend | bootstrap (`pulumi/clusters` for SES/DKIM, if SES stays) or deleted | `pulumi stack export` → keep the file. **Order:** (1) freeze the stack's controller and scheduled drift, (2) `pulumi state delete --target-dependents=false` the 3 DKIM CNAMEs (and the SES identity if kept) in the user-service stack, (3) only then `pulumi import` them into `pulumi/clusters`, so two stacks never manage the same record, (4) a human `pulumi destroy` of the rest (ECR). A prod SES identity and the SES production-access request are added under E3/E14 (D1). | Stack export (both envs) to `backups` | SES identity verified status unchanged. DKIM DNS resolves. |
| **DocumentDB** (user-service, **A1-false only**, unverified, section 2) | Unverified | Database `users` in `pg` (Doctrine ORM) | Inventory, `mongodump` inside the legacy VPC to S3, an import Job through the ORM mapping into PostgreSQL in a write freeze (5.8, E33). Not imported into Pulumi. | Manual cluster snapshot (copied to a second region) | Document counts equal row counts, the dual-read script finds no difference, the checksum sample matches; the app passes on PostgreSQL in the test rehearsal. The old cluster stays stopped and snapshotted until a human tears it down after the soak. |
| **RDS PostgreSQL** (gateway, **A1-false only**, unverified) | Unverified | Database `gateway` in `pg` | Inventory, `pg_dump` to S3, `pg_restore` in a write freeze (5.8). Not imported. | RDS snapshot | Row counts and key-table checksums match. The old instance stays stopped and snapshotted until a human tears it down after the soak. |
| **core-service MongoDB-compatible store** (only if the P0 inventory finds one; the service has never been deployed) | Unverified | Database `core` in `pg` (Doctrine ORM) | Inventory, one-off export, import Job through the ORM mapping in the cut-over window (5.7, E32). | Snapshot of the old store | Row counts equal document counts, the dual-read script finds no difference, the checksum sample matches. The old store stays snapshotted until a human tears it down. |
| SQS (user-service, A1-false only) | Unverified | Deleted | Drained to 0 with the legacy consumers before the freeze ends, DLQs reviewed (5.8). Queues kept until the human teardown, then deleted. | n/a (transient) | Queue depth 0, DLQ reviewed |
| ElastiCache (user-service, A1-false only) | Unverified | Not migrated (Valkey) | Deleted in the human teardown | Snapshot | n/a |
| api-gateway-infrastructure `my-bucket` | Possibly exists | Deleted | Human checks `pulumi stack ls` and the S3 listing; empty then delete | Object listing archived | Bucket absent |
| bootstrap per-service governance resources (state bucket, KMS, roles for user-service-infrastructure) | bootstrap governance | Deleted after the stack export | Catalog entry removed through a PR. KMS key scheduled for deletion (30-day window) **only after** the state buckets are gone and the export files are re-encrypted with the platform key | Bucket versioned copy + AWS Backup | Platform preview no-diff, apart from the intended removals |
| bootstrap SQS alert queue | bootstrap | Deleted | Run the interim path (Budgets, Cost Anomaly and GuardDuty email, or an EventBridge API destination to `repository_dispatch`, 3.2) in parallel until one test event is routed, then remove the queue and the triage workflow. The SNS ingest into alert-bridge is deferred. | n/a (transient) | A test EventBridge event reaches a GitHub workflow run |
| Runner ECR, user-service ECR repos | bootstrap / user-service-infra | Deleted | Copy the last-good images to GHCR by digest first | Image manifests archived | No workflow references ECR (grep + admission policy rejects ECR) |
| Secrets Manager GitHub token + rotation workflows (frontend infra) | Terraform | Deleted | Replaced by the org GitHub App | n/a (regenerable) | Rotation workflows disabled before deletion |
| Application secrets | none live (A1-true); live in Secrets Manager (A1-false) | SealedSecrets | **A1-true:** generated once per env by a maintainer. **A1-false:** copied byte-for-byte from Secrets Manager into SealedSecrets, never regenerated (tokens and 2FA enrolments must survive). | The offline sealing-key copy; Secrets Manager export | Pods start; token issued on one pod validates on another; (A1-false) a token issued by ECS validates in the cluster |
| Sealed Secrets key | n/a | One bring-your-own key per env, generated once | Stored offline (two custodians) and in Secrets Manager; installed by the first-boot script; auto-renew off (3.7) | The offline copy | A rebuilt cluster unseals an existing SealedSecret |
| k3s etcd (prod) | n/a | k3s `--etcd-s3` | Snapshot every 6 hours to the `etcd-snapshots` prefix | The snapshots themselves | Etcd restore runbook tried in P1 (3.4) |
| Pulumi state of new projects | n/a | Existing platform S3 backend + KMS | n/a | Versioning + cross-region replication + AWS Backup (existing) | Monthly restore drill (`pulumi stack import` into a scratch stack) |
| In-cluster databases (cluster `pg`) | n/a | CloudNativePG + pgBackRest plugin (Barman Cloud plugin if the E31 spike fails) | New. Continuous WAL archiving and a daily base backup to S3, PITR 14 days in prod and 3 days in test. | The archive itself | Manual restore drill in P1, then the **monthly automated restore drill** from P3 (3.3): restore into a scratch cluster, counts and checksums, a smoke query per service database |
| Kafka, Valkey | n/a | In-cluster (`local-path` on the data volume) | New | Kafka: topic configs in git; daily DLM snapshots of the data volume and outbox replay for the stateful topics (3.9). Valkey: disposable except read/delete state of notification history (TTL). | Kafka restore drill (snapshot, and outbox re-produce) in P1 and Valkey loss drill in test (history rebuilds; read/delete state is lost, accepted) |

**Order of removal from Terraform state (freeze first).** The `ci-cd-infrastructure(-crm)` stack holds two different things: the pipeline that deploys the **infrastructure**, and the app deploy pipelines (`ci-cd-crm-*-pipeline`, `ci-cd-website-*`) that write the site buckets and invalidate CloudFront. The app deploy pipelines are the live S3 feed and take the bucket and distribution identifiers from the `crm`/`website` stacks. For each Terraspace stack (`crm`, `website`) that owns a Route53 zone:
1. **Freeze only the infra pipeline.** Disable the infra CodePipeline, its trigger role, and the `ci-cd-infra.yml` workflow (which starts it on every non-main push), and freeze the user-service-infrastructure controller and its scheduled drift run. **Leave the app deploy pipelines and their roles working** until the DNS switch of 5.5.
2. Back up, then import the Route53 zone and its records into Pulumi with a zero-diff preview.
3. In **the same change** as `terraform state rm` of those addresses, delete the zone and record blocks from the Terraform code (or add `removed` blocks with `destroy = false`), and **replace every reference to a removed resource or output** (zone id, record names, ACM validation records) with `data` sources or literal variables, so that stack still plans and its deploy targets are unchanged. Otherwise a later run would try to create the zone or records again.
4. Only then require `terraform plan` to show **zero creates and zero destroys**. The remaining stack (CloudFront, ACM, WAF, S3, pipelines) is then **frozen as the rollback**: it is not changed again, the app deploy pipelines are disabled at the DNS switch, and a human destroys the whole stack 14 days after the switch (section 7).

---

## 7. Cutover strategy

```mermaid
flowchart LR
  A["Parallel run: new path live, old path still serving"] --> B["Shift traffic in steps"]
  B --> C{"Rollback trigger?"}
  C -- yes --> R["Flag to 0 / ref reset / DNS back to the CloudFront alias"]
  R --> B
  C -- no, soak 14 d --> D["Freeze old path (disable pipelines, keep resources)"]
  D --> E["Human teardown of old stacks"]
  E --> F["Close issues, archive repo"]
```

| Unit | Parallel run | Shift mechanism | Mirroring |
| --- | --- | --- | --- |
| crm, website | The old CloudFront and S3 site (fed by the old pipeline until the switch) and the in-cluster origin, reachable on a parallel host name (5.5). | **A DNS switch** after the in-cluster canary has passed, with the asset check. Rollback is the same change in reverse. | Not needed (static) |
| api-gateway, user, core, notification | Greenfield (A1-true): no old runtime, and prod has no users while promotion is rehearsed (P2). If A1-false, the old runtime keeps serving reads while the data moves in a write freeze (5.8). | Caller-side flag exposure ladder (QA, 1, 5, 25, 50, 100; semantics in 5.4), Rollouts canary for runtime changes. For A1-false, one switch inside the freeze. | Not planned. Traffic mirroring (`mirror: true`) is not supported by any report; if wanted it is filed as a gateway feature, not assumed here |
| DNS | Old endpoint plus the edge records | Pulumi record change, TTL 60 s set 24 h in advance. The edge records are multivalue with health checks. | n/a |

**Automatic rollback triggers** (any one of these returns the step to the previous weight or stable revision):

- the 5xx ratio is above max(0.5 %, 2× baseline) over 5 min;
- p95 latency is above 1.5× baseline over 10 min;
- container restarts are above 0 in 15 min for the new revision;
- any SLO burn-rate alert is firing;
- a synthetic probe fails twice;
- the Kafka consumer lag of the new revision is above the threshold for 10 min.

Exception: no data or too little traffic makes the step **Inconclusive**. An inconclusive step pauses and never promotes.

**Teardown and archive.** These are human-only and happen in order, each step recorded in the repo's closing issue:

1. 14-day soak at 100 %. For crm and website this starts at the DNS switch.
2. Disable the remaining old pipelines and triggers, but keep the resources. The infra pipeline was frozen in P1. For crm and website the app deploy pipelines were disabled at the DNS switch (5.5), and the frozen Terraform stack (CloudFront, S3) is the rollback.
3. At day 14 the frozen static stacks may be destroyed. For an A1-false data store wait 7 more days after the soak.
4. A human runs `terraform destroy` or `pulumi destroy` of what remains in the old state. Only non-imported resources remain at this point (the Route53 zones are already in Pulumi), which the plan output proves. In an A1-false branch the old DocumentDB, RDS, SQS and ElastiCache are torn down only here, by a human, after the soak, and only after the restored data has been verified and a final snapshot exists and has been restored once; they carry deletion protection until then (5.8). The plan is reviewed by a second person.
5. Delete the old state backends after a final copy.
6. Rotate or delete the repo's GitHub secrets and App installation.
7. Close the remaining issues using the rules in section 9.
8. Archive the repo.

---

## 8. Ordered phases

**Plan: six phases, about 17 to 20 weeks** (the two ORM moves are in P3). Prod is built early and the release mechanics are rehearsed on real prod before any user exists. There is no rehearsal cluster.

```mermaid
gantt
  dateFormat  YYYY-MM-DD
  axisFormat  %b
  section Decide and build
  P0 Decide                          :p0, 2026-12-08, 14d
  P1 Clusters + platform             :p1, after p0, 21d
  P2 Pilot to prod                   :p2, after p1, 21d
  section Services
  P3 PHP services                    :p3, after p2, 56d
  P4 Static sites                    :p4, after p3, 14d
  section Close
  P5 Decommission (overlaps the soak) :p5, after p3, 21d
```

The dates are illustrative. Phases start only when the entry criteria are met. The library chart v0 is built in parallel with P1.

| Phase | Scope | Entry criteria | Exit criteria |
| --- | --- | --- | --- |
| **P0 Decide** (2 weeks) | Strategy approved. D1 and D3 answered. **Steps in this order:** (1) the **read-only inventory** by a human: `pulumi stack export` for every Pulumi stack, `terraform state list` for every Terraspace stack, AWS Resource Explorer in both accounts, the api-gateway sample bucket, any DocumentDB, RDS, SQS or ElastiCache (with data size and collection or table counts), and the Route53 zone contents; (2) the **A1 decision** recorded per service (A1-true or A1-false); (3) only then the **issue clean-up** (section 9). **Spikes:** (a) **Doctrine ORM on PostgreSQL** (E21) with the cases of 3.2 (partial unique index, TTL replacement, compare-and-swap `UPDATE`, cursor pagination on `ulid`, the custom range filter, the ORM paginator behind PgBouncer in transaction mode) on a slice of each PHP service, which confirms or corrects the E32 and E33 estimates, plus the local and CI compose on PostgreSQL 19; (b) **CloudNativePG cluster `pg` on PostgreSQL 19** (E25): `io_method = worker`, data checksums, `shared_buffers` at 25 % of the limit, the Pooler in transaction mode, the gateway's direct session-mode connection (advisory locks, `LISTEN`/`NOTIFY`), login isolation, one backup stream; (c) **backup**: the pgBackRest CNPG-I plugin (Dalibo, experimental) on the PostgreSQL 19 image: a PITR restore to a timestamp, WAL archive lag under write load, the plugin upgrade path, and failure behaviour (S3 unreachable, full disk, killed sidecar); fallback the Barman Cloud plugin (E31); (d) **edge**: agentgateway first, then Traefik, then Envoy Gateway (HTTPRoute weights for Rollouts, TLSRoute passthrough, PROXY v2, SSE timeouts, local rate limit); (e) **GO Feature Flag**: OpenFeature providers for PHP and Rust (native or OFREP) and the JS web provider, the relay proxy in k3d, the `github` retriever with two flag files, scheduled and progressive rollout steps, and the data exporter to Kafka; (f) **Cost Explorer**: 3 months per account for the baseline, and the Pricing Calculator check of 10.2; (g) **arm64** builds of every base image, and the **memory measurement** of the platform on one scratch node (the PostgreSQL and PgBouncer estimates of 10.2 included), which decides the test node size (t4g.xlarge or t4g.large Spot, 10.2). Also: re-triage of website, crm, php-service-template and ui-toolkit (needs GitHub access); the access inventory of the Terraform-managed IAM users, groups and roles; MERGE-FIRST PRs merged (#126 conditional); backups taken; org GitHub App permissions extended (contents write on `deploy/prod`, PR merge, PR creation for alert-bridge's `flag-kill` PRs). | This document approved | **A1 recorded** per service. **Spikes recorded**, with each fallback chosen (the ORM estimates confirmed or corrected, the Pooler settings, pgBackRest or the Barman fallback, the edge, native or OFREP flag providers, the test node size). **The ledger, including the baseline, is under $300 per month.** All backups verified restorable. Issue counts match section 9 for the six infra repos, after the A1 decision. |
| **P1 Clusters + platform** (3 weeks) | **One Pulumi project, `test` and `prod` stacks**: VPC, EC2/k3s, Elastic IPs, security groups, S3, IAM, DLM, Route53 zone import (test, then prod, zero diff) and static records. The **umbrella chart goes to both clusters through Argo CD**; prod tracks `deploy/prod`. All add-ons of 3.3, with Kafka from our chart (plain StatefulSet) and the GO Feature Flag relay proxy. System-upgrade-controller, etcd snapshots, the BYO sealing key. Library chart v0 in parallel. Seed-registry re-baseline for the new identities (break-glass runbook kept). Only the Terraspace **infra** pipeline is frozen before the first zone import (6). | P0 exit | **Test is healthy for 72 hours.** A PostgreSQL **PITR drill** passes (WAL and base backup in S3, PITR to a timestamp, a smoke query on each service database), and a Kafka restore drill (snapshot or outbox re-produce). The **`kafka-provision` Job** runs twice with no change, a SCRAM login works, and an ACL denies a write outside the service prefix. A test flag evaluates through the relay proxy from a pod and from the browser route. The **node-loss drill** passes on prod (stop each node, record RTO, apply the out-of-service taint) and an **etcd snapshot restore** works. **Signed against unsigned admission**: policy-controller admits a signed image from a listed repo's `main` push and rejects an unsigned one, a branch build, an unlisted repo and a `workflow_dispatch` build. A denied pod-to-pod connection fails. The **umbrella chart installs on kind and k3d in CI**. A Rollouts dry run gives good → Successful, bad → Failed, no data → Inconclusive. Zone imports show zero diff in both accounts, and a frontend release still reaches S3 after the freeze (checked by a real release). |
| **P2 Pilot to prod** (3 weeks) | notification-service and api-gateway-service in test, then **in real prod with zero users**: the `deploy/prod` promotion, **abort, rollback and hold** are exercised for real with the App moving the ref. TLS passthrough and PROXY protocol v2 on `api.<domain>`. alert-bridge (Alertmanager to GitHub issue). Capacity measurements (#20, #23). | P1 exit | Both services are promoted only through git. A failed prod commit **stays blocked** (`deploy/prod=failure`, hold issue) and is not re-promoted by the next scheduled run; revision-based soak rehearsed. The `deploy/test` status is posted against the SHA in the `vilna.io/source-sha` annotation. The e2e suite (#25) runs on test. **Policies are enforced** in both clusters, and every platform add-on (including Kafka, CloudNativePG pods and Argo CD) runs under enforcement. Positive egress tests pass under enforced NetworkPolicy (metrics and log push, route Job, backup to S3). The chosen Argo CD version pins a Helm OCI chart by digest (or the PreSync digest check works). The gateway capacity is measured with the single-AZ values of 3.4. |
| **P3 PHP services** (7 to 9 weeks) | user-service, then core-service, in test and prod. **SQS → Kafka, EMF → Prometheus metrics, the standalone Valkey, the Doctrine ORM move to PostgreSQL (E33 for user-service, 3 to 4 engineer-weeks; E32 for core-service, 2 to 3) with its data-migration rehearsal and the shard-ready rules with the Citus CI guard (3.13), flags through OpenFeature with GO Feature Flag** (relay proxy since P1; the first ladder runs here); A/B analysis is deferred. The monthly restore-drill CronJob. **core-service waits for its security issues #330, #332, #335, #343, #344.** **A1-false only:** the dump, import, verify and switch is rehearsed in test with a restored snapshot copy and the freeze duration recorded (5.8). **Schedule:** the ORM moves add 5 to 7 engineer-weeks; with the two services worked in parallel and the rest of P3 around them, P3 takes 7 to 9 weeks. Starting the ORM code earlier (it needs only compose, no cluster) would shorten this, but the plan does not count on spare capacity (R39). | P2 exit | **End-to-end suites green in test.** **Dark promotion to prod** behind the flag (QA cohort only). Load and soak tests within budget, including the memory budget of 10.2 on both clusters. Each PHP service runs on PostgreSQL through the ORM, its data-migration rehearsal (dual-read, counts, checksums) passes, and the core-service Citus CI guard is green. No SQS, EMF or AWS SDK left in the services. Positive egress tests of each service pass under enforced NetworkPolicy. Temporary restore roles and Jobs (A1-false) are removed and their absence is checked. |
| **P4 Static sites** (2 weeks) | crm and website images on static-web-server, served in cluster on a parallel host name, **the DNS switch** (5.5), the Terraform stack **frozen as the rollback**. | P3 exit | **A 14-day soak with no SLO breach.** The switch and its rollback were rehearsed on the test zone first. |
| **P5 Decommission** (2 to 3 weeks, overlapping the soak) | Human teardown of the frozen Terraform stacks at day 14, the retired IAM principals and GitHub secrets, user-service-infrastructure leftovers, the old DocumentDB, RDS, SQS and ElastiCache (A1-false, after the soak), the bootstrap SQS alert queue and triage workflow, ECR repos, per-service governance stacks and the Terraform backends. Archive the 5 legacy repos. Issue clean-up. | P3 exit (the soak of P4 runs alongside) | Legacy repos archived. **No human loses access:** every named user has a working replacement or an agreed retirement for each Terraform-managed IAM principal. `terraform` and ECR appear nowhere in the org. The cost report shows the old line items at 0 and **the total under $300 per month**. |

**Deferred (not in P0 to P5):** automation of the expedited promotion path; the 24 h `schema-change` soak label; the digest cross-check fallback in `promote.yml`; the SNS to alert-bridge ingest; the Kafka Connect S3 sink; drill automation (manual in P1, automated in P3); the A/B analysis job and the evaluation-event exporter (4.4, 3.8).

---

## 9. Repository and issue clean-up

### 9.1 Rules

| Action | Rule |
| --- | --- |
| **KEEP** | Still valid under the target as written: governance hardening of the AWS Pulumi path, service quality and security issues, product features. |
| **REWRITE** | The intent is valid but the mechanism is legacy (ECS, ALB, NLB, SQS, CloudWatch, Terraform, per-repo stacks, mesh, managed databases). Edit the title and body to the new scope, link the new epic, keep the useful acceptance criteria. |
| **MOVE** | Valid but in the wrong repo, usually a legacy repo that will be archived. Transfer the issue (or recreate it with a backlink), then close the original. |
| **CLOSE-OBSOLETE** | Concerns something that disappears: CodePipeline, CodeBuild, sandboxes, the ECS PoC controller, generated audit items for an archived repo. Close with a comment that names the strategy section. |
| **CLOSE-DUPLICATE** | The same theme is covered by a surviving issue. Close it and link the survivor. |
| **MERGE-FIRST** | An open PR that is valid on the surviving path (dependency bumps and security fixes in bootstrap, a prod OIDC fix). Merge one at a time before new work, per the product owner's rule of finishing PRs one at a time. |
| **CLOSE-PR** | A PR that hardens or builds the legacy path. Close it unmerged with a "salvaged into #…" note where requirements are reused. |

Execution notes:

- Changes are made one repo at a time.
- Each closing comment links this strategy and the epic.
- MERGE-FIRST PRs go one at a time so that GitHub Actions is not flooded.
- notification-service items are changed only in coordination with the session that owns them.
- **Order:** inventory, then the A1 decision, then the clean-up (P0). Items that describe the ECS, DocumentDB, SQS or VPC-peering runtime of user-service-infrastructure (including the VPC-peering part of #83) stay open until A1 is decided; the VPC-peering part is then closed in both branches (no peering is needed), and if A1 is false the rest is re-triaged against section 5.8.
- website-infrastructure #126 is **conditional**: it is merged only if prod website deploys must work before the in-cluster serving path exists, otherwise it is closed as superseded. Because the S3 feed must keep working until the handover (5.5), the S3-feed decision is recorded in P0.

### 9.2 Consolidated counts

| Repo | Open items | KEEP | REWRITE | MOVE | CLOSE-OBSOLETE | CLOSE-DUPLICATE | MERGE-FIRST | CLOSE-PR | Source |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bootstrap-infrastructure | 67 | 25 | 9 | 0 | 5 | 15 | 11 | 2 | bootstrap §3 |
| user-service-infrastructure | 39 | 0 | 4 | 2 | 6 | 1 | 1 | 25 (unverified: #84 is in the report's CLOSE-PR list but absent from its triage table; re-check) | user-service-infra §3 |
| infrastructure-template | 95 | 0 | 15 | 1 | 25 | 49 | 0 | 5 | template §3 |
| api-gateway-infrastructure | 12 | 0 | 1 | 0 | 1 | 0 | 0 | 10 | small-infra §3.1 |
| crm-infrastructure | 10 | 0 | 1 | 0 | 6 | 1 | 0 | 2 | small-infra §3.2 |
| website-infrastructure | 18 | 0 | 2 | 2 | 10 | 0 | 1 (#126, conditional) | 3 | small-infra §3.3 |
| **Infra repos total** | **241** | **25** | **32** | **5** | **53** | **66** | **13** | **47** | |
| user-service (deploy-related subset) | 25 | 21 | 4 | 0 | 0 | 0 | 0 | 0 | svc-php §1.12 |
| core-service (deploy and security subset) | 72 | 54 | 15 | 0 | 3 | 0 | 0 | 0 | svc-php §2.10 |
| api-gateway-service | 11 | 7 | 4 | 0 | 0 | 0 | 0 | 0 | svc-rust §3 |
| notification-service | 5 | 3 | 2 | 0 | 0 | 0 | 0 | 0 | svc-rust §4 |
| rust-service-template | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | svc-rust §2 |
| website, crm | unverified | (see svc-frontends §5) | | | | | | | GitHub API was blocked; re-triage needed |
| php-service-template, ui-toolkit | not read | | | | | | | | GitHub API was blocked; re-triage needed |

Net effect: in the six infrastructure repos, **166 items close** (53 + 66 + 47). Twelve PRs merge unconditionally, #126 merges only if the S3-feed decision needs it (else it closes, making 167 closures), 32 issues are rewritten, and 5 move. The 25 CLOSE-PR count for user-service-infrastructure is unverified until #84 is re-checked. Before execution, the website, crm, php-service-template and ui-toolkit backlogs must be triaged with GitHub access (a separate P0 task). Their in-repo references suggest few deploy items: website #377, #383, #333, #339/#464/#467/#470; crm #285, #139.

**The counts above are provisional.** Issues about DocumentDB or RDS Pulumi stacks, EKS, NLB or ALB, App Runner, the WAF, CloudFront and the CloudFront continuous-deployment ladder become CLOSE-OBSOLETE or REWRITE candidates, but the inventory reports do not list those issues individually, so the shift cannot be counted precisely here. Sections 9.1 and 9.2 are re-triaged in the P0 clean-up step.

### 9.3 New epics to open (titles and scope)

E1 covers the k3s layer only (no EKS, no Karpenter, no rehearsal cluster). E3 covers the Route53 zones and records only (no CloudFront or ACM import). The Valkey cluster-mode refactors (cluster-mode DSNs, hash-tag key design) are not part of E5 or E13 to E16. The P0 spike epics are E21, E25, E26, E28 and E31; E27 is the Kafka chart epic; E29 and E30 cover k3s operations and the inventory; E32 to E35 cover the ORM moves, the shard-ready rules and the core-service roadmap.

| # | Title | Repo | One-line scope | Absorbs / links |
| --- | --- | --- | --- | --- |
| E0 | Kubernetes-native platform migration (tracking) | bootstrap-infrastructure | The tracker for this strategy, its phases and decisions | rewrite of #77; replaces infrastructure-template #132 |
| E1 | AWS layer: one Pulumi project, k3s test and prod on plain EC2 | bootstrap-infrastructure | `pulumi/clusters` (VPC, EC2/k3s, Elastic IPs, security groups, S3, IAM, DLM, EC2 recovery), first-boot script, SSM access | splits #307; #219 rewrite; template #79, #83 |
| E2 | In-cluster databases: one CloudNativePG cluster (PostgreSQL 19), a database and login per service, Pooler (PgBouncer), pgBackRest plugin (Barman fallback), S3 backups, PITR | bootstrap-infrastructure | `platform/addons/databases`, backup S3 users, restore drills | template #56 rewrite |
| E3 | Edge and DNS: Route53 zone import with zero diff, static records, health checks, HTTP-01 certificates | bootstrap-infrastructure | Zones and records only (test, then prod), `terraform state rm` for them, the frozen Terraform stack, SES identity and production access if email stays, IAM users/groups/roles disposition | website-infra #122 rewrite, #121 (obsolete: no S3-deploy OIDC role is needed), #82; crm-infra #61 |
| E4 | In-cluster platform add-ons and version-pin policy | bootstrap-infrastructure | `platform/addons`, `versions.yaml`, Renovate | #307 split; template #116, #55 |
| E5 | Kafka (plain StatefulSet, KRaft), topic and envelope conventions, Valkey (standalone and 1-shard history) | bootstrap-infrastructure | Shared broker and Valkey, kubernetes-replicator secret copy, `contracts/event-envelope` | #307 split; gateway platform YAML move |
| E6 | Supply chain: reusable multi-arch publish workflow, cosign (keyless and key), SBOM, provenance, policy-controller, admission policies, public GHCR | bootstrap-infrastructure | `service-publish.yml`, `ClusterImagePolicy`, ValidatingAdmissionPolicies | #86 rewrite; template #48, #53 |
| E7 | Library chart `vilna-service` and umbrella chart `vilna-platform` | bootstrap-infrastructure | Chart, helm-unittest, OCI publish, zero-downtime defaults, portability switches, licence table | template #87 rewrite |
| E8 | Argo CD (core mode) discovery and `deploy/prod` promotion and rollback | bootstrap-infrastructure | ApplicationSet SCM provider, promote and rollback workflows, rulesets, GitHub App scopes | #218, #247 rewrites; template #43 |
| E9 | Observability, alerting and flag guardrails: VictoriaMetrics, VictoriaLogs, Vector, vmalert, Alertmanager, alert-bridge (Alertmanager to GitHub issue), guardrail automation | bootstrap-infrastructure | Recording rules, evidence attached to issues, the interim AWS alert path, delete the SQS queue | #190, #131 rewrites; template #52 |
| E10 | Local whole-product k3d + Tilt | bootstrap-infrastructure | `local/`, slim profile, fragments contract | template #81, #128 |
| E11 | Legacy decommission and archive (5 repos) | bootstrap-infrastructure | The teardown checklist from section 7, per repo | all legacy-repo closing issues |
| E12 | Deploy contract in the Rust template: SQS removal, Kafka (#7), `/metrics`, chart, Tilt, workflows, multi-arch | rust-service-template | Reference layout of section 4.2 | template #112 MOVE |
| E13 | Deploy contract in the PHP template: shared Kafka Messenger transport, slim image, probes, chart, multi-arch | php-service-template | Same layout, plus the shared transport consumed by user and core | user #536, core #396 dependency |
| E14 | Run user-service on Kubernetes (PostgreSQL through E33; OpenFeature with GO Feature Flag; A1-false export and import in 5.8) | user-service | Section 5.4. No Valkey code change. | user-service-infra #18, #42, #82, #83 rewrites; #532, #533, #531, #536 |
| E15 | Run core-service on Kubernetes (PostgreSQL through E32; after the security blockers) | core-service | Section 5.7. No Valkey code change. | #396, #327, #355, #309 |
| E16 | Run api-gateway-service on Kubernetes (chart, Rollout, SQS removal, platform YAML out, TLS passthrough with certificate reload and PROXY protocol v2, ADR 0028 amendment for single AZ) | api-gateway-service | Section 5.3. No Valkey code change. | #20, #16, #11 rewrites; api-gateway-infra #30 |
| E17 | Move notification-service onto the library chart and Rollouts | notification-service | Section 5.2 (with the owning session) | #26, #23 rewrites |
| E18 | Serve crm from Kubernetes with static-web-server | crm | Section 5.5 | crm #145, #113, #139 |
| E19 | Serve website from Kubernetes with static-web-server | website | Section 5.6 | website #377, #383, #333; website-infra #38 MOVE |
| E20 | Sign ui-toolkit releases and automate consumer bumps | ui-toolkit | cosign and provenance on the tarball; a bump rule for website and crm | — |
| E21 | **P0 spike: Doctrine ORM on PostgreSQL** | bootstrap-infrastructure (with user-service and core-service) | The cases of 3.2 (partial unique index, TTL replacement, guarded compare-and-swap `UPDATE` on user-service only, cursor pagination on `ulid`, custom range filter, ORM paginator behind PgBouncer in transaction mode on core-service) on a slice of each service, and compose/CI on PostgreSQL 19; confirms the E32 and E33 estimates | blocks E32, E33 |
| E22 | Database operations: manual drills in P1, monthly automated restore drill from P3, backup alerts | bootstrap-infrastructure | Restore-drill CronJob, alerts, runbooks | part of E2 |
| E23 | Portability and client distribution | bootstrap-infrastructure | The on-prem checklist (3.12), kind and k3d CI installs, per-release licence table, bring-your-own sealing key and etcd backup docs | E7 |
| E24 | arm64: multi-arch images and base-image verification | bootstrap-infrastructure | `service-publish.yml` multi-arch build, per-image arm64 checks | E6, E12, E13 |
| E25 | **P0 spike: CloudNativePG cluster `pg` on PostgreSQL 19** | bootstrap-infrastructure | `io_method = worker`, data checksums, `shared_buffers`; one login per database with isolation; the Pooler in transaction mode for the PHP services; the gateway's direct session-mode connection; backup plugin (E31) | part of E2 |
| E26 | **P0 spike: edge gateway** | bootstrap-infrastructure | agentgateway, then Traefik, then Envoy Gateway: HTTPRoute weights, TLSRoute passthrough, PROXY v2, SSE timeouts, local rate limit | E3, E16 |
| E27 | Kafka chart (plain StatefulSet) and `kafka-provision` Job | bootstrap-infrastructure | KRaft single node on the official `apache/kafka` image, cert-manager CA, SCRAM admin bootstrap, the provision Job in the library chart, idempotence and ACL tests | part of E5 |
| E28 | **P0 spike: GO Feature Flag** (and flags in the services) | bootstrap-infrastructure | PHP and Rust OpenFeature providers (native or OFREP), the JS web provider, the relay proxy, the `github` retriever with two flag files, scheduled and progressive rollout steps, the data exporter to Kafka | E14, E15, E18, E19 |
| E29 | k3s operations | bootstrap-infrastructure | etcd snapshots and restore, system-upgrade-controller, EC2 recovery, node-loss runbook with the out-of-service taint, node-loss drill | E1 |
| E30 | P0 inventory and cost baseline | bootstrap-infrastructure | The A1 inventory and 3 months of Cost Explorer per account for the baseline ledger line | E0 |
| E31 | **P0 spike: pgBackRest CNPG-I plugin** | bootstrap-infrastructure | PITR restore, WAL archive lag under load, plugin upgrade path, failure behaviour; **fallback: the Barman Cloud plugin** | part of E2 |
| E32 | **Move core-service from Doctrine ODM to Doctrine ORM on PostgreSQL** | core-service | 2 to 3 engineer-weeks: Customer, CustomerStatus, CustomerType, `UlidRangeFilter`, cursor pagination on `ulid`; one-off export and import if a store holds data | Section 5.7; E15; needs E21, E25 |
| E33 | **Move user-service from Doctrine ODM to Doctrine ORM on PostgreSQL** | user-service | 3 to 4 engineer-weeks: 11 collections and 1 superclass, 5 custom types, 7 repositories, 5 League OAuth persistence adapters, partial unique index on `normalizedEmail`, TTL replacement, guarded `UPDATE ... WHERE <guard>` compare-and-swap; one-off export and import if a store holds data | Section 5.4; E14; needs E21, E25 |
| E34 | **Shard-ready rules and Citus CI guard** | core-service | `tenant_id` rules, one tenant filter (Doctrine filter and API Platform extension), ULID ids; a CI job that runs the migrations on a `citusdata/citus` container, calls `create_distributed_table` and `create_reference_table`, and fails if the schema is not shard-ready | 3.13; delivered with E32 |
| E35 | **core-service roadmap: nested and dynamic per-tenant fields** | core-service | Product feature, not migration work: about 3 to 4 weeks on top of E32. JSONB `attributes`, `field_definitions`, `customer_sort_keys`, GIN and btree indexes, `AttributeFilter` and `AttributeOrderFilter`. Not in the phases of section 8. | 3.13; needs E32, E34 |

---

## 10. Risks, cost notes and open decisions

### 10.1 Risks

| # | Risk | Likelihood / impact | Mitigation |
| --- | --- | --- | --- |
| R1 | Assumption A1 is wrong: a live backend, database or queue exists (the reports conflict) | Medium / High | The P0 inventory is a hard gate and records the A1-true or A1-false choice. The A1-false branch (5.8) and the dump and restore path in section 6 are ready. The old managed database is kept stopped and snapshotted until a human tears it down. |
| R2 | A Route53 import produces a replace and breaks DNS | Medium / High | Only the zones and records are imported. Import manifests are generated from Terraform state. A zero-diff gate. Test account first. Route53 zone export kept. Destructive-diff gate on the PR. |
| R3 | Seed-registry or IAM boundary re-baseline locks out the deploy roles | Medium / High | Kept apart from the strategy PRs. Break-glass runbook kept. Done in test first, with a second reviewer. |
| R4 | **The Doctrine ORM move changes behaviour**: user-service League OAuth persistence adapters, the compare-and-swap, the 5 custom types, the partial unique index and the TTL replacement drift; core-service filter and cursor pagination differ | Medium / High | Tests that pin today's behaviour are written before the move. The P0 spike (E21) is a blocking gate for the risky cases and confirms the estimates (E33 3 to 4 engineer-weeks, E32 2 to 3). The compare-and-swap is a guarded `UPDATE ... WHERE <guard>` with a conflict test. The suites run on PostgreSQL 19 in compose and CI from the start. |
| R5 | Canary of stream-heavy services drops connections | High / Low | Clients reconnect with `Last-Event-ID`. Slow scale-down. Drain budgets in the chart. Replica-ratio canary is accepted. |
| R6 | `values-prod.yaml` changes are first exercised in prod | Medium / Medium | CI renders and diffs prod. Policy fixture tests. Prod canary with automatic abort. Ref rollback. Prod has no users until P3, and promotion is rehearsed on it in P2. |
| R7 | Single-partition `notifications` topic caps event throughput | Low / Medium | Capacity measured in P2 (#23). Multi-partition design is ADR 0029 (later). |
| R8 | Kafka at-least-once delivery duplicates side effects (mail, batch insert) | Medium / Medium | Idempotent consumers are an entry criterion (#531, #396). |
| R9 | Team capacity: Kubernetes operations are new | Medium / High | A small add-on set, runbooks per add-on, alerts to the agents' intake. Prod is observed in P1 and P2 before any user. |
| R10 | GHCR availability, and image pulls over the node's public IP | Medium / Low | Public GHCR, small images, image cache on nodes, node rotation staggered. Accepted: no ECR pull-through, by decision. A client can mirror (3.12). |
| R11 | Template-sync overwrites service charts or values | Medium / Medium | `.templatesyncignore` covers `deploy/chart/values-*.yaml`, `release.yaml`, `sealed/`. Sync tested in P1. |
| R12 | **The sealing key is lost or leaked** (one fixed key, auto-renew off) | Low / High | Stored offline with two custodians and in Secrets Manager (KMS). A rebuilt cluster gets the same key at first boot. Rotation is a written manual procedure. |
| R13 | A bad commit loops through promote, fail, rollback | Medium / High | `deploy/prod=failure` block and `hold-prod` issue (4.4). |
| R14 | Human console access is deleted with the Terraform IAM stacks | Medium / High | Access inventory, rebuild or retire decision, `state rm` before teardown, P5 exit criterion (section 6). |
| R15 | **k3s control-plane operations and etcd**: upgrades, snapshots and restore are ours, not a managed service | Medium / High | system-upgrade-controller with test first and prod two weeks later, an etcd snapshot every 6 hours to S3, a restore runbook tried in P1, a snapshot before each prod upgrade. |
| R16 | **A single k3s server**: while it is down nothing is rescheduled and no deploy happens | Medium / Medium | Running pods keep running. EC2 automatic recovery restores the same instance. A second server for quorum is not bought at this budget (recorded). |
| R17 | **Unclean node loss: RTO 5 to 15 minutes**. Pods stay `Terminating`, StatefulSets and single-instance CloudNativePG are not recreated until the out-of-service taint or a force delete, and the surviving node cannot hold everything. | Medium / High | EC2 automatic recovery (same instance, EBS, Elastic IP), the out-of-service taint runbook, the P1 node-loss drill. Accepted for the budget (10.2). |
| R18 | **Spot interruption of the test node** (the whole test environment stops), 15 to 20 % of months | High / Low | A persistent Spot request with interruption behaviour `stop` keeps the EBS volume and Elastic IP. If capacity stays unavailable, rebuild from git and restore from S3 (3-day PITR). Test data is synthetic. |
| R19 | **Single AZ and a non-HA prod**: a zone outage takes everything down; single DB instances | Medium / High | Accepted for the budget: zone outage about 1 to 2 hours (rebuild). Backups are in S3, so the cluster can be rebuilt in another AZ by the same Pulumi project. |
| R20 | **DNS failover delay**: a dead node keeps receiving traffic until its record drops (about 30 s detection plus the 60 s TTL, so up to about 2 minutes) | Medium / Medium | Route53 health checks, a 60 s TTL, multivalue answers (browsers retry the other address), Elastic IPs so the addresses are stable. Tested in the P1 node-loss drill. |
| R21 | **Self-managed database operations**: backups fail silently, a restore has never been tried | Medium / High | WAL archiving alerts, the P1 manual PITR drill, the monthly automated drill from P3 with a GitHub issue per run. |
| R22 | **One Kafka broker, RF 1**: a lost volume loses data not covered by an outbox | Medium / Medium | Outbox replay for stateful topics, DLM daily snapshots (RPO 24 h otherwise), the Kafka restore drill in P1. A client that needs more raises brokers and RF by values. |
| R23 | **Licence drift**: an SSPL, BSL or source-available component, or an enterprise-only feature, enters the bundle | Low / High | The licence table (3.11) is a reviewed artifact of every platform PR that changes `versions.yaml` and is published per release. Percona, MongoDB, Redpanda and MinIO are excluded. AGPL items (Grafana, k6, Garage) stay out of the default bundle. |
| R24 | **Pooling mismatch**: the PHP services behind PgBouncer in transaction mode meet session state, prepared-statement or advisory-lock needs, or the gateway cannot get the session behaviour it needs | Medium / Medium | The P0 spike (E25) runs both PHP services through the Pooler and the gateway directly in session mode (advisory locks, `LISTEN`/`NOTIFY`). The PHP services must not rely on session state. Fallback: a service that cannot use transaction mode connects to the instance directly (more connections, still one cluster). |
| R25 | **The edge spike fails a requirement** (HTTPRoute weights, TLSRoute passthrough, PROXY v2, SSE timeouts, local rate limit); the gateway needs PROXY v2 and certificate reload, which it already has | Medium / Medium | The P0 spike (E26): agentgateway, then Traefik, then Envoy Gateway. The gateway already accepts PROXY v2 and reloads certificates; E16 verifies both (S16.5, S16.6) and the check is a P2 entry item. |
| R26 | **GO Feature Flag limits**: no guardrail metrics, safe rollouts, sequential testing, CUPED or bandits; flag changes travel through git, so a guardrail kill takes minutes, not seconds; the PHP and Rust OpenFeature providers may be missing or immature | Medium / Low | Guardrails by our automation (vmalert, and alert-bridge opening a flag PR that the App merges after `flags-lint`). A/B analysis is a small Rust job in the team-lead engine, deferred. The P0 spike (E28) tests the providers; the OFREP provider or a thin client is the fallback. The code default of every flag is off, so a relay outage keeps new behaviour dark. |
| R27 | **Memory is tight on two 8 GB nodes** | Medium / Medium | The memory budget of 10.2 (about 7.6 to 8.1 GB of 16 GB, 8.35 GB with a 1 GB Kafka heap, estimates to be measured in P0), data pods pinned to one node with requests that keep each node under about 6.5 GB, vmalert on node memory, an extra Spot agent by runbook. m7g has no CPU credits. |
| R28 | Observability retention is too short to investigate a late-found issue | Low / Medium | `alert-bridge` attaches evidence to the issue at fire time. Retention is a values change and the volumes have room. |
| R29 | The frozen Terraform rollback serves a stale build after the DNS switch | Medium / Low | Accepted for static sites: CloudFront and S3 hold the last pre-switch build (5.5). The normal rollback is a Rollouts abort or a ref reset. The stack is destroyed after 14 days. |
| R30 | The S3 deploy feed breaks during the Terraform freeze | Medium / High | Only the infra pipeline is frozen. Deploy-pipeline references are replaced by data sources or variables. The P1 exit check releases a frontend to S3 (6). |
| R31 | A1-false: the dump cannot be taken from the legacy network, is too large for the freeze, or the old managed store is deleted before the restore is verified | Medium / High | Size and a dump task inside the legacy VPC are inventoried in P0. The freeze is measured in the test rehearsal. Human-only teardown, deletion protection, a verified snapshot and a second reviewer (section 7). Stopped instances restart after 7 days, so the stop is renewed or the snapshot is relied on. |
| R32 | **Admin access depends on SSM**: the kube API is closed to the internet | Low / Medium | CI never needs the API (pull-based GitOps). SSM port-forward for admins. EC2 console and a break-glass runbook if SSM is unavailable. |
| R33 | On-prem portability drifts (a client cluster behaves differently) | Medium / Medium | Every platform PR installs the umbrella chart on kind and k3d, the NetworkPolicy denial test runs there, and the on-prem checklist (3.12) is part of the release. |
| R34 | **Kafka without an operator, and the one JVM component**: upgrades, users and ACLs are ours, a Job bug can lock a service out, and the JVM broker needs a heap of 512 MB to 1 GB (about +0.5 GB at 1 GB) | Medium / Medium | The `kafka-provision` Job is idempotent, never deletes, and is tested in P1 (run twice, SCRAM login, ACL denial). Prefix rules are checked in the Job and in CI. The heap is a values change and the budget (10.2) has room. `apache/kafka-native` is used only locally. Tansu is a watch item. |
| R35 | **The pgBackRest CNPG-I plugin is experimental** (S3-only, young; an upgrade or failure path may be rough) and backups are the last line of defence | Medium / High | The P0 spike (E31) tests PITR restore, WAL archive lag under load, the plugin upgrade path and failure behaviour. Fallback: the official Barman Cloud plugin (Python tools). WAL-G is not an option without writing a plugin. WAL archive lag is alerted, and the P1 PITR drill and the monthly drill (R21) run against whichever plugin is chosen. |
| R36 | **Data migration correctness**: the one-off export and import into PostgreSQL loses, truncates or alters records (only if a MongoDB-compatible store holds data) | Medium / High | Dual-read verification scripts (every record read from both stores and compared), row counts and checksums during the cut-over window, a rehearsal on a restored snapshot copy in test, writes frozen during the window, and the old store kept snapshotted until the soak ends. |
| R37 | **Single PostgreSQL instance outage**: one instance per environment, non-HA accepted | Medium / High | Accepted for the budget. RTO is the node recovery of 3.4 (5 to 15 minutes) or, for a lost volume, a pgBackRest restore from S3 (the P1 PITR drill measures it). A CNPG replica (`instances: 2`) is step 1 of the scale-out path (3.13), a matter of hours, when the cost of an outage justifies it. |
| R38 | **Shard-readiness drift**: a query, key or migration breaks the shard-ready rules and the Citus step (3.13) turns from 1 to 2 weeks into 1 to 2 months | Medium / Medium | The Citus CI guard (E34): core-service CI runs its migrations on a Citus container, calls `create_distributed_table` on every tenant table and `create_reference_table` on lookup tables, and fails if the schema is not shard-ready. The tenant filter lives in one place. Prod stays plain PostgreSQL. |
| R39 | **Schedule**: the two ORM moves add 5 to 7 engineer-weeks and sit on the P3 critical path | Medium / Medium | The plan counts 17 to 20 weeks (8). The P0 spike (E21) checks the estimates early. The ORM code needs no cluster, so it can start earlier if a PHP engineer is free; that is not counted. |
| R40 | **PostgreSQL 19 readiness**: 19.1 or a stable CloudNativePG 1.31 is not available when prod data moves, or the pgBackRest plugin fails on 19 | Low / Medium | Local, CI and test run 19 from P0, so problems show early. Gates in 3.2; the fallback is PostgreSQL 18 in prod and an in-place `pg_upgrade` to 19 later. |

### 10.2 Cost notes (eu-central-1, estimates, 730 h; verify with the AWS Pricing Calculator in P0)

**Hard budget: $300 per month in total for test and prod.** Two AWS accounts stay (test, prod).

| Item | Test / month | Prod / month | Notes |
| --- | --- | --- | --- |
| Control plane | $0 (k3s) | $0 (k3s) | No EKS. |
| Compute | t4g.xlarge Spot ≈ $60 (range $45 to $65); t4g.large Spot (8 GB) ≈ $30 if the P0 measurement says it fits | 2 × m7g.large on-demand ≈ $119 (≈ $79 with a 1-year EC2 Instance Savings Plan, decided only after 4 to 6 weeks of measured usage) | Spot interruption rate 15 to 20 % per month. m7g has no CPU credits. |
| gp3 EBS | 60 GB ≈ $6 | 2 × 20 GB root + 80 GB data ≈ $11 | Prod data volume: PostgreSQL, Kafka, VictoriaMetrics 10 GB, VictoriaLogs 10 GB, Valkey. |
| EBS snapshots | ≈ $0.5 | ≈ $2 | DLM daily; 7 days in prod. |
| Elastic IPs | 1 ≈ $3.7 | 2 ≈ $7.3 | No NAT gateway, no load balancer. |
| Route53 | zone ≈ $0.5 | zone + 2 health checks ≈ $1.5 | |
| S3 | ≈ $1 | ≈ $3 | WAL, base backups, etcd snapshots. |
| KMS | ≈ $1 | ≈ $2 | |
| **Total** | **≈ $73** | **≈ $146 on demand / ≈ $106 with the Savings Plan** | |
| **Both environments** | **≈ $219 on demand / ≈ $179 with the Savings Plan** | | |
| **Baseline (existing security baseline)** | | | GuardDuty, Config, Security Hub, CloudTrail, KMS keys and Secrets Manager are live and **not yet costed**: estimated **$10 to $40**, confirmed in P0 from 3 months of Cost Explorer per account. |
| **Ledger total** | **≈ $229 to $259 on demand, ≈ $189 to $219 with the Savings Plan** | | **Headroom about $41 to $71 on demand, $81 to $111 with the Savings Plan**, under $300. |

**The database choice adds no cost.** PostgreSQL 19 and PgBouncer run on the same nodes, and the Citus CI guard runs in GitHub Actions. The figures above are the on-demand and Savings Plan totals.

**Possible saving on test: about $30 per month.** The test platform needs about 5.8 GB (below), so one **t4g.large Spot (2 vCPU, 8 GB, about $30 per month instead of about $60)** may be enough. The P0 memory measurement decides, with CPU credit use checked because t4g bills surplus credits in unlimited mode, and the 72-hour P1 health exit confirms it. **The ledger stays at t4g.xlarge until it is measured.** If it fits, test falls to about $43, both environments to about $189 on demand or $149 with the Savings Plan, and the ledger total to about $199 to $229 or $159 to $189.

Prod is built in P1, so its cost (about $146 per month) starts about 3 weeks into the plan and runs for months before users arrive. That is the price of rehearsing on real prod and is inside the ledger. The old stacks stay until the human teardown, so the old line items (CodePipeline, CodeBuild, Lambda, Chatbot, Synthetics, CloudWatch alarms, WAF, CloudFront, the site S3 buckets, SQS, ECR) fall to 0 only in P5, and the monthly total can exceed the figures above until then; the P5 exit criterion checks the total. There is no one-off rehearsal instance any more.

**Memory budget (it must fit before the money does).**

*Prod, 2 × 8 GB = 16 GB:*

| Group | Contents | Approx. memory |
| --- | --- | --- |
| Platform | Argo CD core 0.45, Argo Rollouts 0.07, policy-controller 0.10, cert-manager 0.12, Sealed Secrets 0.04, edge 2 replicas 0.20, CloudNativePG operator 0.09, VictoriaMetrics stack 0.60 (single-node 0.38, vmagent 0.09, vmalert 0.045, Alertmanager 0.045, operator 0.04), VictoriaLogs and Vector 0.40, kubernetes-replicator 0.03, GO Feature Flag relay proxy 0.05, metrics-server 0.04, system-upgrade-controller 0.03, alert-bridge 0.03, misc 0.08 | **≈ 2.3 GB** |
| Data | Kafka 1 broker 0.80 (heap 512 MB), PostgreSQL 19 (all databases) 0.60, PgBouncer 0.05, Valkey ×2 0.30, pgBackRest sidecar 0.10 | **≈ 1.85 GB** |
| Apps (2 replicas each) | api-gateway 0.50 (decision and control workloads together), notification 0.20, user-service 0.75, core-service 0.50, crm and website 0.12 | **≈ 2.1 GB** |
| k3s and node overhead | k3s server 0.70 and agent 0.25, OS, containerd and kernel on 2 nodes 0.65 | **≈ 1.6 GB** |
| **Total** | | **≈ 7.85 GB (7.6 to 8.1 GB; 8.35 GB with a 1 GB Kafka heap) of 16 GB** |

That leaves about 8.1 GB for page cache (PostgreSQL benefits), canary surge pods and the restore drill. All figures are estimates, measured in P0. CPU is the tighter limit than memory, but m7g has no credit throttling. With the data pods pinned to the agent, requests are set so that neither node goes over about 6.5 GB (R27).

*Test, one 16 GB t4g.xlarge:* platform ≈ 1.8 GB (one edge replica), data ≈ 1.85 GB (Kafka 0.80, PostgreSQL 0.70, PgBouncer 0.05, Valkey ×2 0.25, sidecar 0.05), apps ≈ 1.0 GB (one replica each), k3s server and OS ≈ 0.9 GB, synthetic k6 Jobs ≈ 0.25 GB. Total **≈ 5.8 GB of 16 GB**, so the node also holds canary surge pods and the restore drill. On a t4g.large (8 GB) the same platform would leave about 2.2 GB for surge pods, page cache and a restore drill of about 1 GB, which is tight; the P0 measurement decides (the possible saving is about $30 per month).

**Accepted trade-offs.**
- **Prod is not highly available:** one AZ, one k3s server, a single PostgreSQL instance (R37), one Kafka broker with RF 1.
- An **unclean node loss** means **RTO 5 to 15 minutes** (EC2 automatic recovery, out-of-service taint runbook), not 1 to 3 (R17).
- A **zone outage** means about 1 to 2 hours of downtime (rebuild in another AZ from S3, R19).
- **Self-operated databases and k3s** need drills: manual in P1, an automated monthly restore drill from P3 (R15, R21).
- Test is a single Spot instance and can be interrupted, 15 to 20 % of months (R18).

### 10.3 Open decisions for the product owner

**A1 blocks the plan** (it is the P0 exit decision). D1 and D3 are answered in P0, and H5 about 4 to 6 weeks after prod runs. D2 is decided. Everything else in this document is decided, with a stated rationale.

| ID | Question | Options | Recommendation |
| --- | --- | --- | --- |
| **A1** | Does any backend (user-service, api-gateway-service) run on AWS today? | The human read-only inventory of P0 decides per service: **A1-true** (greenfield, section 5) or **A1-false** (dump and restore, 5.8). | Run the inventory first. Nothing is imported, drained or torn down before the result is recorded. |
| **D1** | Which AWS services count as "implicit parts" of the allowed set? (No EKS, no CloudWatch Logs, no SNS ingest, and ACM only if CloudFront is added later.) | (a) Approve as implicit: the **account security baseline** (CloudTrail, GuardDuty, Config, Security Hub, KMS, Budgets, AWS Backup), **Secrets Manager** (CI config, the sealing key, the join token), **SES** for outbound mail over SMTP (`MAILER_DSN`, no SDK) **only if a service sends email**, **EventBridge** (API destination to GitHub `repository_dispatch`) and **SNS as an email channel** for Budgets, Cost Anomaly and GuardDuty, **Cost Explorer**, **Resource Explorer**, **CloudWatch alarms** for EC2 recovery and billing, and **ACM** only if CloudFront is added later. (b) Approve only the baseline. Replace SES with a third-party SMTP relay, use email only for AWS alerts, and drop Cost Explorer and Resource Explorer (the P0 baseline then needs a one-off export). | **(a).** Every item is already live or needed by an allowed service. SES over SMTP keeps the app provider-neutral, and the DKIM records already exist; it stays only while some service sends email. |
| **D2** | How are website and crm served in prod? | **Decided: Kubernetes serves them in every environment** from container images with static-web-server, so the product is self-contained for clients. The cutover is a DNS switch. CloudFront may be added later as a new Pulumi resource. | n/a (decided) |
| **D3** | Per-PR preview environments (today the frontends have S3 sandboxes) | (a) None: local k3d + Tilt is the preview, and test is the integration environment. (b) Ephemeral `pr-<n>` namespaces in the **test** cluster through an ApplicationSet PR generator, for frontends only, auto-deleted on close. | **(a)**, kept. The single test node has no room for preview namespaces. Revisit after P5 if reviewers miss the sandboxes. |
| **H5** | Buy a 1-year EC2 Instance Savings Plan for the two prod m7g.large instances? | (a) Stay on demand and decide **after 4 to 6 weeks of measured usage** (after right-sizing). (b) Buy at once. | **(a).** The ledger fits under $300 without it, and a plan saves about $40 per month only if the instance type survives right-sizing. |

**Decided.** The cost, availability, edge, Kafka, Valkey, database, flag and licence questions are resolved by the decisions below, which come from the product-owner decisions of 2026-12-05 (Sources).

The decisions, listed in one place:

- Hard budget $300 per month for test and prod. Two AWS accounts. Route53 DNS. Pulumi (Python) only.
- **Fully open source** (OSI licences only; no SSPL, BSL or source-available) and **runs on any on-prem Kubernetes**, with every cloud-specific piece an optional values switch.
- **k3s everywhere on plain EC2.** Test is one t4g.xlarge Spot instance (possibly a t4g.large, 10.2). Prod is two m7g.large on-demand instances (one k3s server with embedded etcd and S3 snapshots, one agent, both run workloads), Elastic IPs and EC2 automatic recovery. No EKS, Karpenter or node autoscaling.
- Prod RTO is 5 to 15 minutes on an unclean node loss. Prod is built in P1 and rehearsed with no users.
- No AWS load balancers and no NAT gateway. The edge is agentgateway (Traefik as fallback) on k3s ServiceLB. `api.<domain>` uses TLS passthrough with PROXY protocol v2 to the Rust gateway. DNS is static Route53 records owned by Pulumi, with health checks. cert-manager uses HTTP-01.
- **Databases:** plain PostgreSQL 19 for every service. No document-database layer and no MongoDB API; MongoDB Community and Percona (SSPL) stay excluded. One CloudNativePG cluster per environment, one instance in prod and one in test (non-HA accepted), data checksums on, gp3 storage. One database and one login per service: `core`, `users`, `gateway`; no service can read another's database. A CNPG Pooler (PgBouncer, transaction mode) for the two PHP services; the gateway connects directly in session mode. notification-service has no database. Backups: pgBackRest through the CNPG-I plugin (the Barman Cloud plugin if the P0 spike fails). No RDS and no managed database.
- **ORM moves:** user-service (E33, 3 to 4 engineer-weeks) and core-service (E32, 2 to 3) move from Doctrine ODM to Doctrine ORM on PostgreSQL, with a one-off export and import in the cut-over window if a store holds data. The plan is about 17 to 20 weeks (8).
- **Shard-ready rules and scale-out path (3.13):** `tenant_id` in every key, one tenant filter, ULID ids, no cross-tenant joins on request paths, and a Citus CI guard for core-service. Scale-out is taken only when needed: CNPG replicas, read routing, a bigger instance, a service on its own cluster, and write sharding with Citus last. Rejected alternatives (TiDB, MongoDB and Percona, a document layer on PostgreSQL, Citus from day one, YugabyteDB, ScyllaDB and others, Valkey as primary store) are recorded in 3.13. The core-service roadmap for per-tenant JSONB fields (E35) is a product feature, not migration work.
- Kafka is kept: Apache Kafka 4 as a plain StatefulSet (no Strimzi, no operator), one KRaft combined broker, RF 1, official JVM image with a 512 MB to 1 GB heap, and a chart Job for topics, ACLs and SCRAM users. `apache/kafka-native` only in local k3d. Tansu stays a watch item. Valkey stays (C): one standalone instance plus one 1-shard Valkey Cluster for notification history. kubernetes-replicator replaces Reflector.
- There is no service mesh. NetworkPolicy is used instead, enforced by the k3s embedded controller, and gateway issues #16 and #11 are rewritten.
- Sealed Secrets with a bring-your-own fixed key, auto-renew off.
- Argo CD core mode and Argo Rollouts (replica-ratio canary behind the gateway, Gateway API plugin for edge-routed sites).
- Promotion uses the `deploy/prod` ref with a 2 h revision-based soak, fed by continuous synthetic load. Expedited-path automation is deferred.
- Observability is VictoriaMetrics, VictoriaLogs and Vector with short retention. Traces are deferred. Perses is the optional dashboard tool.
- Services use the OpenFeature SDK with the GO Feature Flag provider (relay proxy in the cluster, OFREP). GO Feature Flag replaces GrowthBook and flagd, for us and for clients. Flag definitions live in git and change only by pull request; the ladder is scheduled rollout steps committed by the team lead. Guardrails come from our automation (a flag-kill PR), and A/B analysis is a small Rust job in the team-lead engine, deferred.
- **Language policy:** every platform component is Rust or Go, except user-service, core-service, website and crm (ours) and four accepted exceptions: PostgreSQL (C, with its PgBouncer pooler), Valkey (C), Apache Kafka (Java, the only JVM component) and pgBackRest (C). Backups use pgBackRest through Dalibo's CNPG-I plugin, decided by a P0 spike; the Barman Cloud plugin (Python tools) is the fallback, and WAL-G is not planned (no plugin). Section 3.11 marks the language of every component.
- Test node: one t4g.xlarge Spot until the P0 memory measurement. A t4g.large Spot (8 GB) may replace it and save about $30 per month (10.2).
- Static sites: only the Route53 zones are imported, the cutover is a DNS switch, and the Terraform stack stays frozen as the rollback for 14 days.
- Node architecture is arm64 with multi-arch images.
- The platform is built to be shipped to clients (3.11, 3.12).

---

## Sources

The inventory reports are working documents written on 2026-12-05 for this strategy. They are not committed to any repository. Citations such as `svc-php §1.4` refer to them.

| Short name | Content |
| --- | --- |
| bootstrap | Working inventory report on bootstrap-infrastructure (2026-12-05, not committed) |
| user-service-infra | Working inventory report on user-service-infrastructure (2026-12-05, not committed) |
| template | Working inventory report on infrastructure-template (2026-12-05, not committed) |
| small-infra | Working inventory report on api-gateway-infrastructure, crm-infrastructure and website-infrastructure (2026-12-05, not committed) |
| svc-frontends | Working inventory report on the frontends: website, crm and ui-toolkit (2026-12-05, not committed) |
| svc-php | Working inventory report on the PHP services (2026-12-05, not committed) |
| svc-rust | Working inventory report on the Rust services (2026-12-05, not committed) |
| Context only | `claude-plugins/specs/autonomous/2026-11-29-devops-sdlc-k8s-rewrite/architecture.md`. Its environments-repo and Terraform parts are superseded by this strategy. Its platform contract (labels, recording rules, AnalysisTemplates, ladder, health paths) is reused. Its `vilna-<env>` single namespace is replaced by per-service namespaces (3.5). |
| Product-owner decisions: budget and platform | The $300/month budget, the fully-open-source and on-prem-portable requirements, and the decisions on k3s everywhere, one CNPG cluster, 1 Kafka broker, two Valkey instances, the edge spike, the bring-your-own sealing key, static Route53 records, OpenFeature, the static-site DNS switch and the leaner phases. Given on 2026-12-05. Not a file. |
| Product-owner decisions: tooling and language policy | GO Feature Flag replaces GrowthBook and flagd; Kafka stays without Strimzi (plain StatefulSet, chart Job); kubernetes-replicator replaces Reflector; Valkey stays; the language policy; pgBackRest through the Dalibo CNPG-I plugin with the Barman Cloud plugin as fallback; the lower memory budget and the possible t4g.large test node. Given on 2026-12-05. Not a file. |
| Product-owner decisions: databases | The database decision of 2026-12-05: plain PostgreSQL for every service (no FerretDB, no DocumentDB extension, no MongoDB API, no Citus from the start); one CloudNativePG cluster per environment on PostgreSQL 19 with a database and login per service (`core`, `users`, `gateway`); a CNPG Pooler (PgBouncer, transaction mode) for the PHP services and a direct session-mode connection for the gateway; backups through pgBackRest; Doctrine ODM to ORM moves for user-service and core-service with the code-audit estimates (2 to 3 and 3 to 4 engineer-weeks); the shard-ready rules and Citus CI guard; the five-step scale-out path; the core-service dynamic-fields roadmap; the rejected alternatives (TiDB, MongoDB and Percona, FerretDB with the extension, Citus from day one, YugabyteDB and others, Valkey as primary store); the memory estimates. Given on 2026-12-05. Not a file. |
| Project notes | notification-service runs on Kubernetes with no AWS; its history is in Valkey Cluster with a 1-day TTL; rate limiting goes to the gateway, keeping in-app only the account-context limits, and the user confirms before any in-app throttle is removed; another session owns notification-service PRs. |

---

## History

| Draft | Date | Change |
| --- | --- | --- |
| 1 to 3 | 2026-12-05 | Inventory reports, first target design, issue triage counts (section 9). |
| 4 | 2026-12-05 | The $300 budget profile: k3s test on one Spot instance, in-cluster databases, slim platform. |
| 5 | 2026-12-05 | k3s in both environments, fully open source, on-prem portable (3.12), prod built early, leaner plan. |
| 6 | 2026-12-05 | GO Feature Flag, Kafka without Strimzi, kubernetes-replicator, language policy, pgBackRest backups. |
| 7 | 2026-12-05 | Plain PostgreSQL 18 for every service, Doctrine ORM moves, shard-ready rules (3.13), 17 to 20 weeks. |
| 1.0 | 2026-12-06 | Approved by the product owner; draft 7 becomes version 1.0, with PostgreSQL 19 instead of 18 (gates in 3.2, risk R40). |
