# Architecture: Kubernetes-native VilnaCRM platform (issue 307)

| Field                | Value                                                                                                                                                                                                                                                                                      |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Status               | Draft for readiness review                                                                                                                                                                                                                                                                 |
| Date                 | 2026-12-08                                                                                                                                                                                                                                                                                 |
| Source               | `migration-strategy.md` v1.0 (approved by the product owner on 2026-12-06); derived from §3, §4, §6, §7, §8; revised on 2026-12-07 for capability parity (decisions P-D1 to P-D10, ADR-27 to ADR-36) and on 2026-12-08 for the owner principles (decisions PR-2 to PR-4, ADR-37 to ADR-40) |
| BMAD phase           | 3. Solutioning (create-architecture)                                                                                                                                                                                                                                                       |
| Inputs               | `research.md`, `product-brief.md`, `prd.md`, `parity-matrix.md` in this directory                                                                                                                                                                                                          |
| Requirement coverage | FR-1 to FR-103 and NFR-1 to NFR-38 of `prd.md`                                                                                                                                                                                                                                             |

## Overview and Architectural Drivers

The platform is one set of Helm charts that runs on any conformant Kubernetes. Test and prod are both k3s on plain EC2. AWS supplies only EC2, EBS, Elastic IPs, S3 (including the Object Lock buckets), IAM, Route53 and the account security baseline. CloudFront in front of crm and website is a values switch: on for VilnaCRM prod, off on-prem (ADR-27). Every cloud-specific piece is an optional values switch, so the same charts install on a client's on-prem cluster.

| Driver                                                               | Consequence for the design                                                                                              |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| Hard budget of $300 per month for test and prod (NFR-23)             | k3s instead of EKS; no load balancer, NAT or managed database; fixed capacity; one cluster per environment.             |
| Fully open source and Rust or Go (NFR-31, NFR-32)                    | OSI components only; four documented language exceptions (PostgreSQL with PgBouncer, Valkey, Apache Kafka, pgBackRest). |
| Runs on any on-prem cluster (NFR-24)                                 | Umbrella chart, switches for cloud pieces, kind and k3d CI installs. Pulumi is not shipped.                             |
| Git is the only write path                                           | Pull-based Argo CD, release PRs by an org GitHub App, `deploy/prod` ref for promotion, flags by pull request.           |
| Prod is greenfield for the backend                                   | Prod is built in P1 and rehearsed with no users.                                                                        |
| Zero-downtime releases (NFR-5)                                       | Canary Rollouts, expand and contract migrations, N and N-1 compatibility, drain budgets.                                |
| Humans decide destruction (NFR-17)                                   | Teardown and ownership changes are human-only and ordered.                                                              |
| Single AZ and non-HA prod accepted (NFR-1 to NFR-4, R16 to R19, R37) | RTO measured and drilled; EC2 recovery; backups in S3; rebuild runbooks.                                                |

## System Context

```mermaid
flowchart TB
  subgraph People["People and agents"]
    PO["Product owner"]
    MT["Maintainers and team lead"]
    AG["AI agents"]
    CL["On-prem clients"]
  end
  subgraph GH["GitHub (VilnaCRM-Org)"]
    SR["Service repos: code, deploy/chart, flags, release.yaml"]
    BI["bootstrap-infrastructure: pulumi, platform, charts, local, workflows"]
    GHA["GitHub Actions: build, test, SBOM, provenance, cosign"]
    APP["Org GitHub App: merges release PRs, moves deploy/prod"]
  end
  GHCR["GHCR (public): images and OCI charts by digest"]
  subgraph AWS["AWS: test account and prod account"]
    R53["Route53 zones, records, health checks"]
    EC2["EC2 k3s nodes with Elastic IPs"]
    S3["S3: database backups, etcd snapshots"]
    SM["Secrets Manager: sealing key, join token, CI config"]
    BASE["Security baseline: CloudTrail, GuardDuty, Config, Security Hub, Budgets, KMS, Backup"]
  end
  USERS["End users and browsers"]
  PO --> GH
  MT --> GH
  AG --> GH
  SR --> GHA --> GHCR
  GHA -- "release PR" --> SR
  APP --> SR
  BI -- "pulumi plan and up through the controller" --> AWS
  EC2 -- "Argo CD pulls" --> SR
  EC2 -- "Argo CD pulls" --> BI
  EC2 -- "pulls images and charts" --> GHCR
  USERS --> R53 --> EC2
  EC2 -- "WAL and base backups, etcd snapshots" --> S3
  SM -. "first boot" .-> EC2
  CL -. "installs vilna-platform chart" .-> GHCR
```

External actors and interfaces:

| Actor or system                                  | Interface                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Notes                                                                                                                   |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| End users and browsers                           | `https://api.<domain>`, `app.<domain>`, apex and `www`, `flags.<domain>` (restricted)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | Only ports 80 and 443 are open.                                                                                         |
| Maintainers and agents                           | GitHub pull requests; SSM port-forward to the kube API for inspection                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | CI never needs the kube API.                                                                                            |
| Argo CD (in cluster)                             | Reads GitHub through a read-only GitHub App; pulls from GHCR                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | Pull model, no cross-cluster credentials.                                                                               |
| Org GitHub App                                   | Merges release PRs, writes `deploy/prod`, sets commit statuses, opens the release PRs of `release-pr.yml`, opens `hold-prod` issues from `promote.yml` and `service-rollback.yml`, opens and merges the `flag-kill` PRs of `flag-kill.yml` and writes the `deployed-verify` environment secrets at a token rotation (contents write on `deploy/prod`, PR merge and creation, issues write, statuses write, environment-secrets write; S0.2, S37.2); it is the only bypass actor of ruleset B (the review), and ruleset A has none; its key lives only in a protected environment of bootstrap-infrastructure, never in the cluster or in `qa-hooks` | Narrow scopes; extended in P0.                                                                                          |
| Dispatch App `vilna-dispatch`                    | Dispatches the callers of `deployed-verify.yml` and `flag-kill.yml` for the verify plugin, alert-bridge and the A/B job, and opens alert and restore-drill issues for alert-bridge (actions write, issues write, metadata read, on the repositories that need them); its key is a SealedSecret of the cluster only and is in no service repository                                                                                                                                                                                                                                                                                                  | S37.2; the guards of `release-pr.yml`, `promote.yml`, `service-rollback.yml` and `flag-kill.yml` name who may dispatch. |
| Release trigger App `vilna-release-trigger`      | Dispatches `release-pr.yml` from a dedicated publish job with no checkout and no build steps (actions write on bootstrap-infrastructure only); its key is a secret of the publish environment of each service repository (`main` only); `release-pr.yml` verifies the attestation, so a forged dispatch gains nothing                                                                                                                                                                                                                                                                                                                               | S37.2, S6.3.                                                                                                            |
| Status App `vilna-status`                        | Lets Argo CD Notifications post `deploy/test` and `deploy/prod` (statuses write only); its key is a SealedSecret of the cluster; `promote.yml` checks that each gated status was created by its expected App                                                                                                                                                                                                                                                                                                                                                                                                                                        | S37.2, S8.4, S8.5.                                                                                                      |
| Hook relay App `vilna-hook-relay`                | Acts for the hook workflows of `qa-hooks`: dispatches `flag-kill.yml` and opens the `qa-finding.yml` issues (actions write, issues write, metadata read); its key is a secret of the environment `hook-relay` (`main` only), revocable on its own                                                                                                                                                                                                                                                                                                                                                                                                   | S37.2, S37.15.                                                                                                          |
| QA-agent App `vilna-qa`                          | Installed only on `qa-hooks` (contents read, actions write); dispatches the hook workflows, which run in `hook-relay` as `vilna-hook-relay`; no contents write there and no access to service repositories                                                                                                                                                                                                                                                                                                                                                                                                                                          | S37.2, S37.15.                                                                                                          |
| Let's Encrypt                                    | HTTP-01 through the edge                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | No cloud credentials.                                                                                                   |
| S3 and an optional S3-compatible store (clients) | Backups and etcd snapshots                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Keys in SealedSecrets.                                                                                                  |

## Components and Containers

| Component                                                        | Namespace                       | Responsibility                                                                                   | Language and licence                                 | Requirements   |
| ---------------------------------------------------------------- | ------------------------------- | ------------------------------------------------------------------------------------------------ | ---------------------------------------------------- | -------------- |
| Argo CD core, ApplicationSet, Notifications                      | `argocd`                        | GitOps sync, service discovery, commit statuses                                                  | Go, Apache-2.0                                       | FR-44 to FR-47 |
| Argo Rollouts and Gateway API plugin                             | `argo-rollouts`                 | Canary, analysis, abort                                                                          | Go, Apache-2.0                                       | FR-48          |
| policy-controller and ValidatingAdmissionPolicy                  | `cosign-system`, cluster scope  | Signature verification and pod rules                                                             | Go, Apache-2.0                                       | FR-36, FR-37   |
| cert-manager                                                     | `cert-manager`                  | HTTP-01 certificates, private CA for Kafka                                                       | Go, Apache-2.0                                       | FR-24, FR-31   |
| Sealed Secrets                                                   | `sealed-secrets`                | Secrets in git, fixed key                                                                        | Go, Apache-2.0                                       | FR-38          |
| kubernetes-replicator                                            | `replicator`                    | Copies role Secrets and the Kafka CA ConfigMap                                                   | Go, Apache-2.0                                       | FR-13          |
| Edge (agentgateway or Traefik)                                   | `edge`                          | Routing for every host, passthrough for the API                                                  | Rust or Go                                           | FR-19 to FR-22 |
| Coraza WAF with the OWASP Core Rule Set, rate limit, GeoIP block | `edge`                          | L7 filtering of every HTTP host, per-IP limit, country block, WAF logs                           | Go, Apache-2.0 (rules Apache-2.0)                    | FR-82          |
| Perses                                                           | `observability`                 | Dashboards as code: per service, edge, database, Kafka, cost, platform                           | Go, Apache-2.0                                       | FR-85          |
| CloudFront (values switch `cloudfront.enabled`)                  | AWS, `pulumi/clusters`          | Edge cache, Shield Standard, stale-if-error for crm and website in VilnaCRM prod; absent on-prem | Managed service, no licence issue                    | FR-83          |
| CloudNativePG operator, plugin, cluster `pg`, Pooler             | `databases`                     | PostgreSQL 19 for every service                                                                  | Go (operator), C (PostgreSQL, PgBouncer, pgBackRest) | FR-12 to FR-18 |
| Apache Kafka (StatefulSet)                                       | `kafka`                         | Event bus                                                                                        | Java, Apache-2.0                                     | FR-30 to FR-33 |
| Valkey `valkey` and `valkey-history`                             | `valkey`                        | Cache, counters, history                                                                         | C, BSD-3-Clause                                      | FR-34          |
| VictoriaMetrics stack, VictoriaLogs, Vector                      | `observability`                 | Metrics, logs, alerts                                                                            | Go and Rust                                          | FR-50          |
| alert-bridge                                                     | `observability`                 | Alertmanager to GitHub issue; dispatches `flag-kill.yml`                                         | Rust, ours                                           | FR-51, FR-53   |
| GO Feature Flag relay proxy                                      | `flags`                         | OFREP evaluation, definitions from git                                                           | Go, MIT                                              | FR-52          |
| system-upgrade-controller, metrics-server                        | `system-upgrade`, `kube-system` | k3s upgrades, HPA inputs                                                                         | Go, Apache-2.0                                       | FR-9           |
| k6 Jobs                                                          | `observability`                 | Synthetic load in test; probes in prod                                                           | Go, AGPL-3.0 (internal tool only)                    | FR-46, FR-54   |
| Service workloads                                                | one namespace per service       | Application Rollouts, workers, migration and route Jobs                                          | Rust, PHP, TypeScript                                | FR-56 to FR-64 |

## AWS Layer (E1, E29, E30)

One Pulumi project, `pulumi/clusters`, with a `test` stack and a `prod` stack in the existing accounts (test 891377212104, prod 933245420672, region eu-central-1). Existing projects stay: `pulumi/` (platform), `pulumi/github-ci-bootstrap`, `pulumi/governance` (which shrinks to the bootstrap repository only) and the seed registry (re-baselined once for the new identities).

| Resource group | Test                                                                                                                        | Prod                                                                                               |
| -------------- | --------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| Network        | VPC /24, one public subnet in one AZ, internet gateway, S3 gateway endpoint, no NAT                                         | Same; CIDR chosen in P0                                                                            |
| Compute        | One t4g.xlarge as a persistent Spot request, interruption behaviour `stop`, 60 GB gp3 root (a t4g.large if measured to fit) | Two m7g.large on-demand: `server` (20 GB root) and `agent` (20 GB root plus 80 GB gp3 data volume) |
| Recovery       | EBS and Elastic IP survive; persistent Spot restarts the instance                                                           | EC2 automatic recovery alarm on each instance; DLM daily snapshots of the data volume, 7 days      |
| Addressing     | One Elastic IP                                                                                                              | Two Elastic IPs                                                                                    |
| Security group | 80 and 443 inbound only; no SSH; 6443 closed                                                                                | Same, plus a self-referencing node rule (6443, 8472/udp, 10250)                                    |
| Admin access   | SSM Session Manager and SSM port-forward to 6443                                                                            | Same                                                                                               |
| Metadata       | IMDSv2 required, hop limit 1                                                                                                | Same                                                                                               |
| k3s            | Pinned; secrets encryption; ServiceLB; kube-router NetworkPolicy                                                            | Same plus `--etcd-s3` every 6 h, 14 d kept, and system-upgrade-controller                          |
| S3             | `backups` bucket (3 days lifecycle), versioning, SSE-KMS, `protect`, `retainOnDelete`                                       | Same with 14 days lifecycle plus `etcd-snapshots` prefix                                           |
| IAM            | Node instance profile; `cnpg-backup-test` user                                                                              | Same plus a read-only restore-drill user                                                           |
| Route53        | Test zone (imported), static A records                                                                                      | Prod zone (imported), multivalue A records, two health checks                                      |

Bootstrap sequence (no kube API access from outside):

```text
Pulumi creates instances  ->  user data installs pinned k3s
   -> first-boot script on the server (idempotent, local kubectl):
        1. Argo CD in core mode
        2. AppProjects
        3. root Application (app-of-apps on platform/)
        4. Argo CD GitHub App repository credential
        5. sealing key (from Secrets Manager)
   -> agent joins with a token read from Secrets Manager
   -> everything afterwards is applied by Argo CD
```

Workload identity: no IRSA or Pod Identity; no pod reads the instance profile. Pods that need AWS get a scoped S3 key in a Secret (`cloud.aws.credentials` switch). The IMDS deny rule applies only when `cloud.aws.enabled`.

Allowed AWS services beyond compute (decision D1, decided as (a) on 2026-12-07 because of the parity requirement; ADR-36): the security baseline kept as code (CloudTrail, GuardDuty with EC2 runtime monitoring, Config, Security Hub, Budgets), Secrets Manager, EventBridge, SNS only as an email channel, Cost Explorer, Resource Explorer, CloudWatch alarms for EC2 recovery and billing, SES only if a service sends email, S3 Object Lock buckets for the log archive and the backup copy, and CloudFront with its ACM certificate in us-east-1 when `cloudfront.enabled` is on. SQS, AWS WAF (also on CloudFront), NLB, ALB, RDS, the MongoDB-compatible AWS service, ECR, EKS and CloudWatch Logs are not used.

AWS changes and drift continue through the existing `/pulumi test` and `/pulumi prod` controller with its destructive-diff gate. CrossGuard (policy pack merged from infrastructure-template) fails any `delete` or `replace` of protected types.

## Cluster Topology

```mermaid
flowchart LR
  subgraph TEST["Test account: one AZ"]
    subgraph TN["EC2 t4g.xlarge Spot: k3s server and workloads"]
      TP["platform pods"]
      TD["data: pg, Kafka, Valkey x2"]
      TA["apps: 1 replica each"]
      TK["k6 synthetic jobs"]
    end
  end
  subgraph PROD["Prod account: one AZ"]
    subgraph PS["EC2 m7g.large: server (etcd + control plane)"]
      PSP["platform pods, edge replica, apps"]
    end
    subgraph PAG["EC2 m7g.large: agent (+ 80 GB data volume)"]
      PAD["data pods pinned by vilna.io/data=true: pg, Kafka, Valkey x2"]
      PAP["edge replica, apps"]
    end
  end
  R53T["Route53 test zone"] --> TN
  R53P["Route53 prod zone, multivalue A + health checks"] --> PS
  R53P --> PAG
  PS <-- "k3s agent link, 8472/udp" --> PAG
```

| Aspect               | Test                                                                                                                                                                                                                                                                                                                                                           | Prod                                                                                      |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Nodes                | One instance runs server and workloads                                                                                                                                                                                                                                                                                                                         | Two instances; both run workloads                                                         |
| Control plane        | One k3s server, local etcd, no S3 snapshots in the strategy for test                                                                                                                                                                                                                                                                                           | One k3s server with embedded etcd and S3 snapshots every 6 h                              |
| Data placement       | Same node                                                                                                                                                                                                                                                                                                                                                      | Agent node (the data volume is attached there)                                            |
| Edge replicas        | 1                                                                                                                                                                                                                                                                                                                                                              | 2, one per node                                                                           |
| Replicas per service | 1 (canary runs as a surge pod)                                                                                                                                                                                                                                                                                                                                 | 2                                                                                         |
| Failure of a node    | Spot stop and start, or rebuild from git and restore from S3 (3 days PITR)                                                                                                                                                                                                                                                                                     | EC2 recovery returns the same instance; out-of-service taint runbook; RTO 5 to 15 minutes |
| Capacity             | Fixed; about 6.4 GB of 16 GB (estimate; includes up to 3 previews at 0.5 GB and Coraza 0.10; Perses 0.20 and a 1 to 2 GB peak of the Chromium-based Jobs bring the peak to about 8.6 GB; the browser suites now run on GitHub-hosted runners (ADR-37), so the peak applies to the minimal smoke only and 8.6 GB stays as the upper bound until P2 measures it) | Fixed; about 8.2 GB of 16 GB; each node under about 6.5 GB of requests                    |
| Extra capacity       | n/a                                                                                                                                                                                                                                                                                                                                                            | Extra Spot agent by runbook; stateless pods only                                          |

Memory budget (prod, estimates to be measured in P0):

| Group                                                                                                                                                                     | Approx. memory                                        |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| Platform (Argo CD 0.45, policy-controller 0.10, cert-manager 0.12, edge 0.20, VictoriaMetrics stack 0.60, VictoriaLogs and Vector 0.40, Coraza 0.15, Perses 0.20, others) | about 2.65 GB                                         |
| Data (Kafka 0.80, PostgreSQL 0.60, PgBouncer 0.05, Valkey 0.30, pgBackRest 0.10)                                                                                          | about 1.85 GB                                         |
| Apps at 2 replicas (gateway 0.50, notification 0.20, user 0.75, core 0.50, crm and website 0.12)                                                                          | about 2.1 GB                                          |
| k3s and node overhead (server 0.70, agent 0.25, OS 0.65)                                                                                                                  | about 1.6 GB                                          |
| Total                                                                                                                                                                     | about 8.2 GB of 16 GB (8.7 GB with a 1 GB Kafka heap) |

## Namespaces and Tenancy (FR-29)

| Namespace                                                                                                                   | Contents                                                                                               |
| --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `argocd`, `argo-rollouts`, `cosign-system`, `cert-manager`, `sealed-secrets`, `replicator`, `system-upgrade`, `kube-system` | Platform controllers                                                                                   |
| `edge`                                                                                                                      | Edge gateway, ACME routes                                                                              |
| `databases`                                                                                                                 | CloudNativePG operator, cluster `pg`, Pooler, sealed role passwords and S3 keys, restore-drill CronJob |
| `kafka`                                                                                                                     | Kafka StatefulSet, `kafka-admin` SealedSecret, provision Jobs (one per service)                        |
| `valkey`                                                                                                                    | `valkey` and `valkey-history`                                                                          |
| `observability`                                                                                                             | VictoriaMetrics, VictoriaLogs, Vector, Alertmanager, alert-bridge, k6 Jobs                             |
| `flags`                                                                                                                     | GO Feature Flag relay proxy and its GitHub token                                                       |
| `user-service`, `core-service`, `api-gateway`, `notification-service`, `crm`, `website`                                     | One namespace per service, label `vilna.io/tier=service`, `policy.sigstore.dev/include=true`           |

Tenancy rules:

- Each service namespace has a default-deny NetworkPolicy, an egress template by destination class (DNS, in-cluster selectors by port, external providers on 443 and 587 by pod label, no instance metadata), admission only from `edge` or `api-gateway` plus `observability`, a ResourceQuota and LimitRange, and Pod Security `restricted`.
- Each service has an Argo CD AppProject that may write only to its namespace and, in `kafka`, to exactly three kinds: the Job `provision-<service>`, its ConfigMap, and the SealedSecret `kafka-user-<service>`. A ValidatingAdmissionPolicy admits only Jobs in `kafka` that use the pinned Kafka tools image and carry the owning-service label.
- Database role passwords live in `databases` and are replicated by annotation only into the owning namespace. The public Kafka CA ConfigMap is replicated to namespaces labelled `vilna.io/tier=service`.
- Service-to-service traffic is ClusterIP plus NetworkPolicy, with no mesh.

Egress classes (the controller supports CIDR, selector and port rules only):

| Class | Destinations                                                                                                                                                                                                          | Granted                             |
| ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| 1     | CoreDNS (53 UDP and TCP)                                                                                                                                                                                              | Default                             |
| 2     | In-cluster namespaces on explicit ports: `observability`, `flags` (1031), `kafka` (9093), `valkey` (6379, 16379 for history), `databases` (5432), `api-gateway` (management API for pods with the route-register Job) | Per need                            |
| 3     | External providers on 443 and 587, excluding RFC1918, link-local and the VPC CIDR                                                                                                                                     | By label `vilna.io/egress=external` |
| 4     | Instance metadata `169.254.169.254`                                                                                                                                                                                   | Denied everywhere                   |

## Data Architecture (E2, E21, E22, E25, E31, E32, E33, E34)

### Cluster `pg`

One CloudNativePG cluster per environment holds every database. It has one instance in test and in prod (non-HA accepted, R37). PostgreSQL 19 runs with `io_method = worker`, data checksums on, gp3 through `local-path`, and `shared_buffers` about 25 % of the pod memory limit. In prod the instance is pinned to the data node.

| Consumer             | Database and login                     | Connection              | Pooler mode         | Persistence layer     |
| -------------------- | -------------------------------------- | ----------------------- | ------------------- | --------------------- |
| core-service         | `core`                                 | CNPG Pooler (PgBouncer) | Transaction         | Doctrine ORM (E32)    |
| user-service         | `users`                                | CNPG Pooler (PgBouncer) | Transaction         | Doctrine ORM (E33)    |
| api-gateway-service  | `gateway`                              | Direct to the instance  | Session (no pooler) | sqlx                  |
| notification-service | none                                   | n/a                     | n/a                 | Kafka and Valkey only |
| New services         | one database and login by pull request | per service             | per service         | per service           |

`CONNECT` is revoked from `PUBLIC`, so no service reads another service's database. Roles are managed in the cluster spec (`platform/addons/databases/`). The role password SealedSecrets are applied in `databases` and replicated to the owning namespace.

### Backups, PITR and drills

| Item           | Design                                                                                                                                                                         |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Engine         | pgBackRest through Dalibo's CNPG-I plugin; fallback the Barman Cloud plugin (spike E31); in-tree `barmanObjectStore` is not used; WAL-G is not planned                         |
| Streams        | Continuous WAL archiving plus a daily base backup to S3, or an S3-compatible store on-prem                                                                                     |
| Retention      | PITR 14 days in prod, 3 days in test; bucket lifecycle 14 and 3 days                                                                                                           |
| Credentials    | IAM user `cnpg-backup-<env>`; key created outside Pulumi state and sealed                                                                                                      |
| Alerts         | WAL archive lag and failed backup                                                                                                                                              |
| Drills         | Manual in P1 (restore into a scratch cluster, row counts, checksums, smoke query per database); monthly CronJob from P3 reporting to alert-bridge with a `restore-drill` issue |
| Scratch memory | About 1 GB in prod for a few minutes                                                                                                                                           |

### PostgreSQL 19 gate and the `pg_upgrade` path

```mermaid
flowchart TD
  A["P0 to P3: local, CI and test on PostgreSQL 19 with CNPG 1.31"] --> B{"At prod data move (P3): 19.1 or later released AND CNPG 1.31 stable?"}
  B -- yes --> C["Prod cluster pg on PostgreSQL 19"]
  B -- no --> D["Prod starts on PostgreSQL 18"]
  D --> E["Later: CNPG in-place pg_upgrade to 19, restore drill before and after"]
  C --> F["pgBackRest 2.59.2 or later and the Dalibo plugin proven on 19 in E31"]
```

Major upgrades of PostgreSQL and Valkey need a separate reviewed plan with a restore drill before and after. No extension ties the PostgreSQL major to another release schedule (Citus is not in the default bundle).

### Shard-ready rules and scale-out path

Rules (apply from the first migration, mainly core-service, FR-18): `tenant_id` in every tenant-owned table and in every primary key, unique constraint and foreign key; one tenant filter (Doctrine filter plus API Platform extension); ULID ids; no cross-tenant joins on request paths; user-service keys by user or organisation id; a Citus CI guard in core-service.

| Step | What                                                                                                              | Effort                                           | Trigger                                             |
| ---- | ----------------------------------------------------------------------------------------------------------------- | ------------------------------------------------ | --------------------------------------------------- |
| 1    | CNPG replicas, `instances: 2` to `3`, automatic failover in about 10 to 30 s, `-ro` service                       | Hours                                            | Measured load or outage cost                        |
| 2    | Read routing: Doctrine `PrimaryReadReplicaConnection`; two sqlx pools in the gateway                              | 1 to 3 days per service                          | After step 1                                        |
| 3    | Bigger instance                                                                                                   | Minutes of downtime                              | CPU or memory bound                                 |
| 4    | A service gets its own CNPG cluster (logical replication or dump and restore); only the connection string changes | Per service                                      | A service outgrows the shared cluster               |
| 5    | Citus write sharding by `tenant_id` (Citus image or StackGres)                                                    | 1 to 2 weeks if rules held, 1 to 2 months if not | core-service only, when single-node writes saturate |

### Data model of the core-service roadmap (E35, outside P0 to P5)

Tables `customers(id, tenant_id, email, ..., attributes JSONB)`, `field_definitions(tenant_id, path, type, filterable, sortable)` and `customer_sort_keys(customer_id, path, num, text, ts)`; GIN index on `attributes` with `jsonb_path_ops`; btree indexes on `(path, num)`, `(path, text)`, `(path, ts)`; writes validated against a JSON Schema compiled from `field_definitions` with sort keys written in the same transaction; custom `AttributeFilter` and `AttributeOrderFilter`; optional later ParadeDB `pg_search`.

## Eventing (E5, E27)

| Item           | Design                                                                                                                                                                                                               |
| -------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Kafka          | One KRaft broker in combined mode, RF 1, min ISR 1, 20 GB, official JVM image by digest, heap 512 MB to 1 GB, read-only rootfs, internal listeners only, pinned to the data node in prod                             |
| Security       | SASL SCRAM-SHA-512 over TLS (certificates from the cert-manager CA `kafka-ca`), `StandardAuthorizer` with default deny, one admin superuser                                                                          |
| Provisioning   | `kafka-provision` Job per service, Argo CD hook before workloads, idempotent, never deletes, enforces the service prefix                                                                                             |
| Conventions    | Topic `<producer-context>.<stream>.v<major>`; key = aggregate id; retry and DLQ `<topic>.retry` and `.dlq`; one envelope JSON schema in `contracts/event-envelope/`; UUID v7 event ids; additive changes (N and N-1) |
| Outbox         | Required for topics with stateful or authoritative consumers (`user.events.v1`, `iam.*`); lives in the shared PHP transport (E13) and the Rust template (E12); the gateway already has a fenced outbox               |
| Shared clients | PHP: one Messenger Kafka transport (`ext-rdkafka`) in php-service-template. Rust: krafka                                                                                                                             |
| DR             | Outbox replay plus DLM snapshots; Connect S3 sink off by default (about 0.6 GB if enabled); RPO 24 h without outbox; RTO 5 to 15 minutes for node loss and 4 hours for a lost volume                                 |
| Valkey         | `valkey` standalone (prefixes `us:`, `cs:`, `rl:`, one ACL user per service) and `valkey-history` (1-shard cluster mode, prefix `nh:`), `maxmemory` about 100 MB each                                                |

## Ingress, DNS and TLS (E3, E26)

```mermaid
flowchart LR
  C["Client"] --> D["Route53: multivalue A records, TTL 60 s, prod health checks"]
  D --> E1["Elastic IP node 1 :443"]
  D --> E2["Elastic IP node 2 :443"]
  E1 --> SLB["k3s ServiceLB, externalTrafficPolicy Local"]
  E2 --> SLB
  SLB --> EDGE["Edge: agentgateway or Traefik"]
  EDGE -- "api.domain: TLSRoute passthrough + PROXY protocol v2" --> GW["api-gateway-service (terminates TLS, reloads cert)"]
  EDGE -- "app, apex, www: HTTPRoute, TLS ends at the edge" --> SWS["static-web-server pods"]
  EDGE -- "flags.domain: POST /ofrep/v1/evaluate only" --> FF["GO Feature Flag relay"]
  GW --> SVC["user, core, notification services over ClusterIP"]
```

| Host                              | Path                                                       | TLS                                                                               | Notes                                                                                                                        |
| --------------------------------- | ---------------------------------------------------------- | --------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `api.<domain>`                    | Edge passthrough to the gateway ClusterIP                  | Ends in the gateway; cert-manager certificate in the gateway namespace by HTTP-01 | Keeps ADR 0028; PROXY v2 gives the client address                                                                            |
| `app.<domain>`, `<domain>`, `www` | `HTTPRoute` to static-web-server                           | Edge terminates                                                                   | Parallel host `app-k8s.<domain>` during cutover; in VilnaCRM prod the host sits behind CloudFront and the edge is its origin |
| `flags.<domain>`                  | `HTTPRoute` to the relay, only `POST /ofrep/v1/evaluate/*` | Edge                                                                              | Local rate limit; CORS for app and site origins                                                                              |
| Platform UIs, kube API            | Not exposed                                                | n/a                                                                               | SSM port-forward                                                                                                             |

Edge decision procedure (spike E26): agentgateway first; Traefik if it fails; Envoy Gateway only if both fail. Criteria: HTTPRoute weights drivable by the Rollouts plugin, TLSRoute passthrough, PROXY v2 upstream, SSE idle timeouts, local rate limit, arm64 images, conformance level. The result is recorded as an ADR.

DNS failure behaviour: health checks detect in about 30 s (10 s interval, 3 failures); the 60 s TTL bounds the rest; up to about 2 minutes of partial impact for clients that cached the dead address; browsers retry the other address. CloudFront for the static hosts is a Pulumi values switch (`cloudfront.enabled`, on in VilnaCRM prod, off on-prem); it is a new resource, not an import, and does not front `api.<domain>`.

Edge protection (ADR-27): every HTTP host passes the Coraza WAF with the OWASP Core Rule Set in blocking mode, a per-IP rate limit at least as strict as 10000 requests per 5 minutes and a GeoIP country block list that keeps the RU block. Port 80 answers the ACME challenge and redirects everything else to HTTPS. TLS is 1.2 or higher with HTTP/2. WAF and block logs go to the log store and the archive (ADR-29). The `api` host passes TLS through to the gateway, so the edge cannot inspect it; the gateway rules cover it, and this is recorded as a known limit. Spike E26 checks that the chosen edge can load Coraza; if it cannot, a Coraza proxy in front of the static hosts is the fallback.

## Secrets (E4, E1)

| Kind                            | Location                                                                                                                                                                         | Created by                                             |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Application secrets             | SealedSecret in `deploy/chart/sealed/<env>/`, packaged in the OCI chart                                                                                                          | Maintainer with `kubeseal`; agents never see plaintext |
| Database role passwords         | SealedSecret in `platform/addons/databases/sealed/<env>/`; replicated to the owning namespace                                                                                    | Maintainer                                             |
| Kafka credentials               | `kafka-admin` in `kafka`; per-service password sealed twice by one helper (service namespace and `kafka`); CA from cert-manager                                                  | Maintainer                                             |
| Database superuser              | CloudNativePG-generated Secrets in `databases`, never copied                                                                                                                     | CloudNativePG                                          |
| S3 keys (backup, restore drill) | SealedSecret in `databases`; created outside Pulumi state                                                                                                                        | Maintainer                                             |
| Flag relay GitHub token         | SealedSecret in `flags` (read-only)                                                                                                                                              | Maintainer                                             |
| CI configuration                | AWS Secrets Manager `/bootstrap-infrastructure/ci/`                                                                                                                              | bootstrap                                              |
| Sealing key                     | One fixed key per environment; offline with two custodians and in Secrets Manager `/bootstrap-infrastructure/sealing-key/<env>`; installed at first boot; `--key-renew-period=0` | Maintainer, once per environment                       |

Local development uses plain Secrets labelled `vilna.io/dev-secret: "true"`. A ValidatingAdmissionPolicy rejects Secrets with data created by the Argo CD application controller from a service repository in test and prod; Secrets created by Sealed Secrets, CloudNativePG, cert-manager, kubernetes-replicator and the Argo CD repository credentials are excluded by service-account match. Rotation of the sealing key is a manual runbook (add a new key, re-seal every SealedSecret, remove the old key).

## Observability and Feature Flags (E9, E28)

| Signal or function         | Design                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Metrics                    | VictoriaMetrics single node and vmagent; services expose `/metrics` or push OTLP; standard recording rules `service:http_error_ratio:rate5m`, `service:http_server_request_duration_seconds:p95_5m`, `service:container_restarts:increase15m` evaluated by vmalert; retention 7 d prod and 3 d test; 10 GB prod volume                                                                                                                     |
| Logs                       | JSON on stdout, Vector DaemonSet to VictoriaLogs; hot retention 3 d prod and 2 d test, with the archive of ADR-29 keeping 365 d (access and WAF) and 400 d (audit); k3s and system logs included; the gateway's Loki push is accepted by VictoriaLogs                                                                                                                                                                                      |
| Traces                     | Deferred; W3C trace context propagated and trace id in log lines                                                                                                                                                                                                                                                                                                                                                                           |
| Alerts                     | `PrometheusRule` in service charts converted by the VictoriaMetrics operator; Alertmanager groups; alert-bridge opens a GitHub issue with the query result and a log excerpt                                                                                                                                                                                                                                                               |
| AWS events                 | Email or EventBridge API destination to `repository_dispatch` until the deferred SNS ingest                                                                                                                                                                                                                                                                                                                                                |
| Analysis                   | AnalysisTemplates `error-rate`, `latency-p95`, `restarts` via the Rollouts Prometheus provider against VictoriaMetrics; minimum traffic required; no data is Inconclusive; the metric provider plugin `github-verify` dispatches the GitHub suites (ADR-37) and the in-cluster smoke uses the Job provider                                                                                                                                 |
| Probes                     | Route53 health checks (prod), k6 CronJob probes (prod), synthetic k6 load Jobs (test), website uptime check kept out of cluster                                                                                                                                                                                                                                                                                                            |
| Archive                    | Vector ships edge access, WAF, gateway access-decision, k3s API audit and auth audit logs to S3 buckets with Object Lock (365 d and 400 d); see ADR-29                                                                                                                                                                                                                                                                                     |
| Notifications              | Alertmanager and Argo CD Notifications post to Slack; GitHub issues stay the durable record (ADR-30)                                                                                                                                                                                                                                                                                                                                       |
| Humans                     | `vmui` and the VictoriaLogs UI over the SSM port-forward; Perses dashboards as code (required, ADR-31)                                                                                                                                                                                                                                                                                                                                     |
| Flags                      | GO Feature Flag relay proxy (1 replica); OpenFeature SDKs with the OFREP provider; definitions `deploy/flags/{test,prod}.yaml` per service repository read by the `github` retriever (poll about 60 s); changes only by PR; `flags-lint` required; code default off; air-gapped clients use the `kubernetesConfigMap` or file retriever; an experiment flag carries the `experiment` block checked by `flags-lint` (ADR-39)                |
| Flag ladder and guardrails | One PR per flag commits scheduled rollout or progressive steps QA, 1, 5, 25, 50, 100; vmalert evaluates the exposed cohort; alert-bridge dispatches `flag-kill.yml`, which opens the `flag-kill` PR that the App merges after `flags-lint` (the relay polls at most every 30 seconds), so the flag serves control within 2 minutes (ADR-39); the evaluation-event exporter to `flags.evaluations.v1` and the A/B analysis job are in scope |

## Supply Chain (E6, E24)

```mermaid
flowchart LR
  PR["PR merged to main"] --> B["service-publish.yml (reusable, in bootstrap)"]
  B --> I["Multi-arch image, SBOM (syft), SLSA provenance"]
  I --> P["Push ghcr.io/vilnacrm-org/svc@sha256"]
  P --> S["cosign sign: keyless (OIDC, Fulcio, Rekor) and with a cosign key; attest SBOM and provenance"]
  S --> C["helm package, push OCI chart, sign chart digest"]
  C --> R["Release PR writes deploy/chart/release.yaml"]
  R --> K["ClusterImagePolicy: SAN, issuer, source repo on the deployable list, ref main, trigger push"]
```

| Control                | Design                                                                                                                                                                                                                                                                                   |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Identity               | `ClusterImagePolicy` verifies the SAN of `service-publish.yml@refs/heads/main` (one pinning scheme; Renovate does not rewrite it) and issuer; a CUE policy over the signed provenance checks source repository, ref and trigger; fallback is a check in the release-PR required workflow |
| Negatives tested in P1 | Branch build, unlisted repository, `workflow_dispatch`, unsigned image                                                                                                                                                                                                                   |
| Key signature          | Every release artifact is also cosign-key signed for air-gapped clients with a custom trust root                                                                                                                                                                                         |
| Pod rules              | ValidatingAdmissionPolicies in labelled namespaces: digest pins, no `:latest`, requests, non-root, read-only rootfs; PDB rule at render time                                                                                                                                             |
| Add-ons                | Narrower policy: digest pins in `versions.yaml`, upstream signatures where published, documented exemptions; CloudNativePG pods matched by owner reference                                                                                                                               |
| Scanning               | Trivy blocks critical findings; bases pinned by digest; Renovate or Dependabot for actions, Docker, Helm, cargo, composer, bun, pip                                                                                                                                                      |
| Registry               | Public GHCR; a token-refresher job only if a client keeps it private; ECR nowhere                                                                                                                                                                                                        |
| Policy tests           | Fixture tests in a k3d cluster: apply policies, expect admit or deny; no policy CLI                                                                                                                                                                                                      |

## Repository Layout (§4.1, §4.2)

### bootstrap-infrastructure

```text
bootstrap-infrastructure/
  pulumi/
    __main__.py, infra/            existing platform project
    github-ci-bootstrap/           existing operator IAM
    governance/                    existing; shrinks to the bootstrap repo only
    seed/                          existing seed registry, re-baselined once
    clusters/                      NEW: test and prod stacks; imports/{test,prod}.json
    components/                    shared ComponentResources and tag contract
  policy/                          CrossGuard (merged from infrastructure-template)
  platform/
    versions.yaml                  the one pin file
    root/{test,prod}.yaml          app-of-apps per cluster
    projects/                      AppProjects (platform and one per service)
    applicationsets/               addons.yaml, services.yaml
    addons/<addon>/                Chart.yaml, values.yaml, values-{local,test,prod}.yaml
      databases/                   cluster pg, Pooler, plugin, per-service entries, sealed secrets
    policies/                      ValidatingAdmissionPolicy, ClusterImagePolicy, fixtures
    observability/                 recording rules, AnalysisTemplates, alert routes
  charts/
    vilna-service/                 library chart (helm-unittest), public OCI
    vilna-platform/                umbrella chart for any cluster
  contracts/event-envelope/        Kafka envelope JSON schema
  local/
    k3d/cluster.yaml
    Tiltfile
    services.yaml
  .github/workflows/
    service-publish.yml  service-ci.yml  service-promote.yml  service-rollback.yml
    library-chart.yml  platform-ci.yml  pulumi-*.yml
  docs/{adr,runbooks}/
```

### Deployable service repository

```text
<service>/
  Dockerfile                        non-root, read-only rootfs, digest-pinned bases
  deploy/
    chart/
      Chart.yaml                    dependency on vilna-service (pinned, Chart.lock)
      values.yaml  values.schema.json
      values-local.yaml  values-test.yaml  values-prod.yaml
      release.yaml                  written only by the org GitHub App
      templates/                    thin: include "vilna-service.all" plus extras
      sealed/{test,prod}/           SealedSecrets
      tests/                        helm-unittest
    routes/<service>.json           gateway route set
    flags/{test,prod}.yaml          GO Feature Flag definitions
    Tiltfile                        fragment
  .github/workflows/
    ci.yml  publish.yml  promote.yml
```

ui-toolkit and the two templates are never discovered (no topic, no chart path). `.templatesyncignore` covers `deploy/chart/values-*.yaml`, `release.yaml` and `sealed/` (R11).

## Argo CD Discovery and Promotion (E8, §4.3, §4.4)

Discovery: each cluster runs its own Argo CD in core mode. `platform/applicationsets/services.yaml` is a matrix of an SCM Provider generator (read-only GitHub App) and a git files generator reading `deploy/chart/release.yaml` at `main` in test and `deploy/prod` in prod. For each match it creates Application `<service>-<env>` with one source, the OCI chart at the version and digest in `release.yaml`, and annotates it with `vilna.io/source-sha`. The allow-list is `platform/projects`; the repository topic `vilnacrm-deployable` is a convenience only.

Packaging model: the signed OCI chart carries templates, values files, schema and sealed secrets; git carries only `release.yaml`. A required workflow run from bootstrap ensures that only the org GitHub App changes `release.yaml` and that nothing else under `deploy/chart/**` changes between the source commit and the release PR.

```mermaid
sequenceDiagram
  participant Dev as Developer or agent
  participant Main as Service repo main
  participant CI as GitHub Actions
  participant App as Org GitHub App
  participant T as Argo CD test
  participant P as Argo CD prod
  Dev->>Main: PR with code and values, merge by the App after required checks
  CI->>CI: build, SBOM, provenance, cosign sign image and chart
  CI->>Main: release-pr.yml (org App token, dispatched with vilna-release-trigger) writes deploy/chart/release.yaml
  App->>Main: merge release PR after cosign verify, render test and prod, fixtures
  T->>T: sync main, canary and AnalysisRuns
  T-->>Main: commit status deploy/test on the SHA in vilna.io/source-sha
  CI->>CI: promote.yml: newest commit with deploy/test success, soak elapsed, e2e green, no hold, no failure status
  App->>Main: fast-forward deploy/prod, tag prod/YYYYMMDD.n
  P->>P: sync deploy/prod, canary and AnalysisRuns
  P-->>Main: commit status deploy/prod
  alt prod analysis fails
    P->>P: Rollouts aborts to the stable ReplicaSet
    App->>Main: service-rollback.yml resets deploy/prod to the previous prod tag
    App->>Main: set deploy/prod failure on the bad commit, open hold-prod issue
  end
```

| Element                  | Rule                                                                                                                                                                                      |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Test traffic             | Continuous synthetic k6 per service, at least 2 times the minimum-traffic thresholds, within the memory budget                                                                            |
| Soak                     | Wall-clock time that the rendered revision has been stable in test; default 2 h; never below 1 h; manifest-neutral commits inherit soak; promotion picks the newest commit already soaked |
| Platform add-ons         | Same model; test tracks `main`, prod tracks `deploy/prod`; soak 24 h and every service Rollout in test healthy                                                                            |
| Ruleset on `deploy/prod` | Push by the org GitHub App only; no PRs; no deletion; non-fast-forward only by the App and only for rollback to an existing `prod/*` tag                                                  |
| Bad-commit block         | `deploy/prod=failure` excludes that commit and all earlier ones; `hold-prod` issue stops all promotion until a human closes it                                                            |
| Expedited path           | Deferred; a hotfix waits at most the 1 h minimum soak; design recorded for later                                                                                                          |
| Rollback                 | (1) automatic abort and ref reset; (2) manual `service-rollback.yml` under 3 minutes; (3) flag PR; (4) revert PR in test                                                                  |
| Known gap                | `values-prod.yaml` changes are first exercised in prod; mitigated by prod render in CI, fixture tests and the prod canary                                                                 |

Route registration: the library chart's `route-register` Job applies `deploy/routes/<service>.json` as the last canary step (an Analysis with a Job metric after `setWeight: 100`), authenticating with a gateway-trusted projected ServiceAccount token (TokenReview), with SealedSecret credentials as the fallback. `iam-bootstrap` is an always-enabled idempotent Job.

## Shadow Canary, GitHub-First Verification and QA Hooks (E37)

The five principles of 2026-12-08 add one release path and a set of hooks. The logic of the QA agents belongs to the team-lead plugin and is out of scope.

```mermaid
sequenceDiagram
  participant R as Argo Rollouts
  participant G as Edge guard and gateway
  participant A as github-verify plugin
  participant H as GitHub Actions (deployed-verify.yml)
  R->>R: setCanaryScale replicas 1, setHeaderRoute on the presence of x-vilna-shadow
  R->>A: start analysis
  A->>H: workflow_dispatch of the caller (vilna-dispatch token, correlation id)
  H->>G: suites with x-vilna-shadow
  G->>G: ext-auth guard on the route: 403 if invalid, remove the token header if valid
  G->>R: canary pod serves the shadow request only
  H-->>A: conclusion
  A-->>R: Successful, Failed or Inconclusive (pause)
  R->>R: setCanaryScale matchTrafficWeight, setWeight 5, 25, 50 with analysis and smoke, then 100
```

| Piece                | Rule                                                                                                                                                                 | Story                    |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| Capability check     | Records plugin features, the metric provider interface, the cookie match and the token validation; names a fallback for each gap                                     | S37.1                    |
| Analysis plugin      | Running, Successful, Failed, Inconclusive (`inconclusiveLimit: 0`); a CronJob aborts a pause older than 60 minutes; the only write is the dispatch                   | S37.4                    |
| Shadow tokens        | One per holder and class; route guard (presence match plus ext-auth) or pre-route validation when proven; rotation every 30 days; never in logs, HAR files or traces | S37.5                    |
| `api` host           | `shadow-api.<domain>` for the gateway's canary; gateway-side validation for the services behind it                                                                   | S37.8                    |
| Prod abort           | FR-47 path: stable keeps serving, `service-rollback.yml` reset, `deploy/prod=failure`, `hold-prod`                                                                   | S37.6                    |
| Experiments and kill | Experiment block, exporter, A/B job, `flag-kill.yml` within 2 minutes, `experiments.json`, forced variant through the gateway                                        | S37.10 to S37.13, S37.18 |
| QA hooks             | `qa-agents` environment in `qa-hooks`, synthetic exclusion by synthetic token, synthetic tenants and the refusal test, `qa-finding.yml`, `triggering_actor` guards   | S37.2, S37.15 to S37.19  |
| Cost                 | Runner minutes are a ledger line with an owner-set cap                                                                                                               | S37.20                   |

## Data and State Migration (§6, E3, E11, E30)

Rule for every step: back up; import with `protect` and `retainOnDelete` set before the resource leaves its old stack; require a zero-diff `pulumi preview`; remove from the old state (never destroy); verify. Test first, then prod; a human runs each ownership-changing step. Only Route53 zones and records are imported.

| Item                                               | Target                                                                         | Method summary                                                                                                                                                             | Verification                                                                     |
| -------------------------------------------------- | ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| Route53 zones and records                          | `pulumi/clusters`                                                              | `pulumi import` from a manifest generated from `terraform state pull`; zone export and Terraform state copy first                                                          | Zero-diff preview; `dig` before and after                                        |
| Old CloudFront, ACM, WAF, site buckets             | Frozen Terraform stack for 14 days after the switch, then destroyed by a human | Not imported                                                                                                                                                               | Moving the alias back to the old distribution serves the last pre-switch build   |
| New CloudFront distribution (`cloudfront.enabled`) | `pulumi/clusters`, created and not imported                                    | Alias moved from the old distribution in one reviewed change                                                                                                               | Reverse change moves the alias back                                              |
| IAM users, groups, roles (Terraform)               | Rebuilt in bootstrap or retired per principal                                  | Access inventory (CloudTrail last-used) first; `state rm` for kept principals                                                                                              | Every named human can sign in (P5 exit)                                          |
| `ci-cd-iam` stacks, `github_actions_secret`        | Deleted                                                                        | Remove each secret only after consuming workflows are gone                                                                                                                 | No workflow references a removed secret                                          |
| Terraform state buckets and lock table             | Deleted last                                                                   | Copy to the `backups` bucket (KMS, 1 year)                                                                                                                                 | `terraform state list` empty                                                     |
| user-service-infrastructure stack                  | bootstrap (SES and DKIM stay, D1 is (a)); the rest is deleted                  | Export; `pulumi state delete --target-dependents=false` of DKIM and SES in the old stack before `pulumi import` into `pulumi/clusters`; human `pulumi destroy` of the rest | SES identity status unchanged; DKIM resolves                                     |
| DocumentDB, RDS, SQS, ElastiCache (A1-false only)  | Databases in `pg` (`users`, `core`, `gateway`); the rest deleted               | Dump and restore in a write freeze of 15 minutes or less; dual-read script; outbox replay                                                                                  | Counts, checksums, a token issued by the legacy runtime validates in the cluster |
| core-service store (only if found)                 | Database `core`                                                                | One-off export and import through the ORM mapping                                                                                                                          | Dual-read, counts, checksums                                                     |
| Application secrets                                | SealedSecrets                                                                  | A1-true: generated once. A1-false: copied byte-for-byte, never regenerated                                                                                                 | Token validates across pods                                                      |
| bootstrap alert queue                              | Deleted                                                                        | Interim alert path proven first                                                                                                                                            | A test EventBridge event runs a workflow                                         |
| Runner ECR, user-service ECR                       | Deleted                                                                        | Copy last-good images to GHCR by digest first                                                                                                                              | No ECR reference anywhere                                                        |
| Pulumi state of new projects                       | Existing S3 backend with KMS                                                   | Versioning, replication, AWS Backup                                                                                                                                        | Monthly restore drill                                                            |

Order of removal from Terraform state: freeze only the infra pipeline (leave the app deploy pipelines running until the origin switch); import the zone and records with zero diff; in the same change as `terraform state rm`, delete the zone and record blocks and replace references with data sources or literals; require `terraform plan` to show zero creates and zero destroys; keep the stack frozen as the rollback.

## Cutover (§7, E8, E11, E18, E19)

```mermaid
flowchart LR
  A["Parallel run: new path live, old path still serving"] --> B["Shift traffic in steps"]
  B --> C{"Rollback trigger?"}
  C -- yes --> R["Flag to 0, ref reset, or the alias moved back to the old CloudFront distribution"]
  R --> B
  C -- "no, soak 14 d" --> D["Freeze old path: disable pipelines, keep resources"]
  D --> E["Human teardown of old stacks"]
  E --> F["Close issues, archive repo"]
```

| Unit                              | Parallel run                                                                                                          | Shift mechanism                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| crm and website                   | Old CloudFront and S3 (fed by the old app pipeline until the switch) plus the in-cluster origin on `app-k8s.<domain>` | CloudFront origin switch: after the in-cluster canary, the asset check and the parity stories (S36.7 to S36.12, the frontend verification stories, S36.44), one previewed Pulumi change moves the alias to the new distribution whose origin is the cluster edge; the old distribution stays unchanged as rollback; rollback is the same change reversed. Where CloudFront is off, the change replaces the alias with the edge multivalue A records and TTL is lowered to 60 s 24 h earlier |
| Gateway, user, core, notification | Greenfield under A1-true; under A1-false the old runtime serves reads while data moves in a write freeze              | Caller-side flag ladder; Rollouts canary; for A1-false one switch inside the freeze; no step above 5 percent before the signed availability record (ADR-33)                                                                                                                                                                                                                                                                                                                                 |

Automatic rollback triggers: 5xx above max(0.5 %, 2 times baseline) over 5 min; p95 above 1.5 times baseline over 10 min; any restart in 15 min for the new revision; any SLO burn-rate alert; two failed synthetic probes; Kafka lag above threshold for 10 min. No data is Inconclusive and never promotes.

Teardown (human only, each step recorded in the closing issue): 14-day soak; disable old pipelines and triggers but keep resources; destroy frozen static stacks at day 14 (A1-false stores wait 7 more days); `terraform destroy` or `pulumi destroy` with a second reviewer; delete old state backends after a final copy; rotate or delete repository secrets and the App installation; close issues; archive.

## Architecture Decision Records

Each record has status Accepted (decided by the product owner on 2026-12-05 or approved in v1.0 of the strategy). Where a P0 spike chooses between named options, the decision is the ordered preference and the spike records the result.

### ADR-1 k3s on plain EC2 in both environments, no EKS

- Status: Accepted.
- Context: the $300 budget cannot carry an EKS control plane, NAT gateway and load balancers (§1.2, §10.2).
- Decision: k3s in test (one Spot instance) and prod (two on-demand Graviton instances, one server and one agent), pinned and upgraded from git.
- Consequences: Kubernetes operations are ours (R15, R16); fixed capacity; RTO 5 to 15 minutes on unclean node loss; no cluster autoscaling by default.
- Rejected: EKS with a managed node group and Karpenter (cost); t4g for prod (30 % baseline per vCPU, surplus billed); a rehearsal cluster (rehearse on prod before users exist).

### ADR-2 One CloudNativePG cluster with PostgreSQL 19 for every service

- Status: Accepted.
- Context: both PHP services and the gateway need relational storage; MongoDB is SSPL; the budget limits memory (§3.2, §3.13).
- Decision: one cluster `pg` per environment, one instance, one database and login per service, `CONNECT` revoked from `PUBLIC`.
- Consequences: a single instance outage affects every service (R37); isolation depends on roles; replicas and separate clusters are the scale-out path.
- Rejected: TiDB (size, MySQL protocol, cost), MongoDB and Percona (SSPL), FerretDB with the DocumentDB extension (extra layer), Citus from day one (memory, upgrades), YugabyteDB (three nodes), ScyllaDB, Couchbase, ArangoDB, SurrealDB (licences), Valkey as primary store (RAM-bound, no constraints).

### ADR-3 pgBackRest through the Dalibo CNPG-I plugin, Barman as fallback

- Status: Accepted, with spike E31 deciding between the two.
- Context: backups are the last line of defence; language policy prefers Go or Rust; the plugin is experimental (R35).
- Decision: pgBackRest (C, MIT) with continuous WAL and daily base backups to S3; fall back to the official Barman Cloud plugin if E31 fails.
- Consequences: a C sidecar exception; if the fallback is used, Python becomes an exception and is recorded.
- Rejected: in-tree `barmanObjectStore` (deprecated), WAL-G (no CNPG-I plugin; writing one is not planned).

### ADR-4 PgBouncer transaction mode for PHP services, direct session mode for the gateway

- Status: Accepted.
- Context: PHP services open many short connections; the gateway uses advisory locks, `LISTEN` and `NOTIFY` and session state (§3.2).
- Decision: CNPG Pooler in transaction mode for `users` and `core`; the gateway connects to the instance directly.
- Consequences: PHP services must avoid session state; connection counts on the instance must be sized (research G-7).
- Rejected: one pooler for all (breaks the gateway); PgDog now (AGPL, later option).

### ADR-5 Edge: agentgateway first, Traefik fallback, Envoy Gateway last

- Status: Accepted as an ordered preference; spike E26 records the result.
- Context: no cloud load balancer; the API must keep end-to-end TLS in the gateway; Rollouts needs weighted routes for static hosts (§3.6).
- Decision: edge on ServiceLB with TLS passthrough and PROXY v2 for `api.<domain>`; HTTPRoute for static hosts.
- Consequences: the gateway must support PROXY v2 and certificate reload (E16); ADR 0028 "no proxy on the hot path" is read as no TLS-terminating proxy (research G-5).
- Rejected: AWS load balancers (cost); terminating TLS in the edge for the API (violates ADR 0028).

### ADR-6 Apache Kafka as a plain StatefulSet, no operator

- Status: Accepted.
- Context: the gateway's fenced outbox and `read_committed` consumers need Kafka; Strimzi costs 0.6 to 0.9 GB (§3.9).
- Decision: one KRaft combined broker from our chart; a `kafka-provision` Job manages topics, users and ACLs.
- Consequences: upgrades and users are ours (R34); one JVM component; RF 1 means data loss on volume loss for topics without an outbox.
- Rejected: Strimzi (memory), Redpanda (BSL), Tansu (watch item), SQS (leaves the target).

### ADR-7 Two small Valkey instances

- Status: Accepted.
- Context: PHP and gateway code use a standalone Valkey; notification history already uses Valkey Cluster (§3.9).
- Decision: `valkey` standalone with prefixes and ACL users per service, and `valkey-history` as a 1-shard cluster.
- Consequences: no code change for the PHP services and the gateway; a split is a values change if interference appears.
- Rejected: one shared cluster-mode instance (hash-tag refactors).

### ADR-8 Argo CD core mode with a service ApplicationSet

- Status: Accepted.
- Context: pull-based delivery, no cross-cluster credentials, memory limits (§3.3, §4.3).
- Decision: Argo CD core per cluster; matrix of SCM provider and git files generators; allow-list from `platform/projects`.
- Consequences: no UI; inspection over SSM; Helm OCI digest pinning depends on the Argo CD version (verified in P2).
- Rejected: a central Argo CD with cluster credentials; push deploys from CI.

### ADR-9 Promotion by the `deploy/prod` release ref

- Status: Accepted.
- Context: prod must run the exact commit that soaked in test, with plain git history and no environments repository (§4.4).
- Decision: test follows `main`; prod follows `deploy/prod`, fast-forwarded only by the org GitHub App.
- Consequences: one write per release; `values-prod.yaml` first exercised in prod; failed commits are blocked by status and hold issue.
- Rejected: Argo CD Image Updater write-back (commits without PR checks); per-environment digest-copy PRs (two writes, value drift); OCI-only promotion (not a git write).

### ADR-10 Package values and sealed secrets inside the signed OCI chart

- Status: Accepted.
- Context: a chart built from commit X cannot be matched to a git revision that does not exist before merge (§4.3).
- Decision: the OCI chart carries templates, values, schema and sealed secrets; git carries only `release.yaml`, written by the App via release PRs and enforced by a required workflow.
- Consequences: test never renders new values against an older chart; CODEOWNERS is not used for `release.yaml`.
- Rejected: reading values from git at the sync revision; CODEOWNERS or push rulesets as the only control.

### ADR-11 sigstore policy-controller with ValidatingAdmissionPolicy

- Status: Accepted.
- Context: signature verification and pod rules are needed without a large policy engine (§3.3, §3.10).
- Decision: policy-controller `ClusterImagePolicy` plus CEL ValidatingAdmissionPolicies; fixture tests in k3d.
- Consequences: no policy CLI; some provenance checks may move to the release-PR workflow; add-ons need documented exemptions.
- Rejected: Kyverno (on the not-used list; the strategy records no further comparison, research G-8).

### ADR-12 Sealed Secrets with a bring-your-own fixed key

- Status: Accepted.
- Context: a rebuilt cluster must unseal existing secrets; key-backup jobs add moving parts (§3.7).
- Decision: one key per environment, auto-renew off, offline with two custodians and in Secrets Manager, installed at first boot.
- Consequences: rotation is a manual procedure; loss or leak is a high-impact risk (R12).
- Rejected: controller-generated rotating keys with a backup CronJob.

### ADR-13 VictoriaMetrics, VictoriaLogs and Vector with short retention

- Status: Accepted.
- Context: memory limits; agents monitor around the clock and evidence is attached to issues (§3.8).
- Decision: single-node VictoriaMetrics and VictoriaLogs with Vector; 7 d and 3 d hot retention in prod; traces deferred. Long retention is not held here: the archive of ADR-29 holds it.
- Consequences: hot history is short and retention is a values change; the 365 d and 400 d windows live in locked S3 storage.
- Rejected: kube-prometheus-stack, Loki, Tempo, OTel Collector, Grafana Alloy, CloudWatch Logs; Grafana as default (AGPL).

### ADR-14 GO Feature Flag with OpenFeature for flags

- Status: Accepted.
- Context: one flag product for us and for clients, no database, OSI licence (§3.8).
- Decision: relay proxy in `flags`; definitions in git; changes only by pull request; guardrails by our automation.
- Consequences: no guardrail metrics or sequential testing in the product (R26); kill takes minutes by pull request and at most 2 minutes by the dispatch of `flag-kill.yml` (ADR-39). Amended on 2026-12-08: the experiment metadata, the exporter and the A/B analysis job are built by us (ADR-39).
- Rejected: GrowthBook (needs the MongoDB API, enterprise directories), flagd (not needed).

### ADR-15 Serve crm and website from the cluster by static-web-server, cut over by DNS

- Status: Accepted (decision D2); amended on 2026-12-07 by ADR-27: in VilnaCRM prod the cutover is a CloudFront origin switch.
- Context: product must be self-contained for clients; legacy CloudFront and S3 are tied to Terraform (§5.5, §6).
- Decision: static-web-server images; import only Route53; switch after canary, asset check and the parity stories; Terraform stack frozen 14 days. The switch is a DNS change where CloudFront is off and a CloudFront origin switch (alias moved to the new distribution) in VilnaCRM prod.
- Consequences: rollback after the switch moves the alias back to the old distribution, which serves the last pre-switch build (R29); the new distribution is a Pulumi resource behind `cloudfront.enabled`.
- Rejected: importing CloudFront, ACM and WAF into Pulumi; keeping S3 as the origin for prod.

### ADR-16 Single-AZ, non-HA prod and its recorded trade-offs

- Status: Accepted.
- Context: budget (§10.2).
- Decision: one AZ, one k3s server, single PostgreSQL instance, one Kafka broker with RF 1; accepted RTOs and RPOs recorded per service and signed by the owner before any flag goes above 5 percent (ADR-33).
- Consequences: R16, R17, R19, R22, R37; drills in P1; scale-out path steps 1 to 5.
- Rejected: three-AZ topology, a second control-plane server, replicated databases at this budget.

### ADR-17 NetworkPolicy instead of a service mesh

- Status: Accepted.
- Context: memory and complexity; k3s embeds an enforcing controller (§3.5).
- Decision: default-deny with destination-class egress; mTLS only where a protocol already uses it.
- Consequences: no FQDN egress rules; adopting an FQDN-capable CNI is a recorded decision if needed; gateway issues 16 and 11 are rewritten.
- Rejected: a mesh listener in the gateway; a CNI with FQDN policy by default.

### ADR-18 arm64 nodes and multi-arch images

- Status: Accepted.
- Context: Graviton is cheaper; replaces "amd64 everywhere" (D-18 of user-service-infrastructure PR 73) (§3.4).
- Decision: all images multi-arch; every base verified on arm64 in P0.
- Consequences: build time grows; a base without arm64 must be replaced.
- Rejected: amd64-only images.

### ADR-19 Static Route53 records, HTTP-01 and ServiceLB

- Status: Accepted.
- Context: no cloud load balancer or cloud credentials in the cluster (§3.6).
- Decision: Pulumi-owned multivalue A records (TTL 60 s, health checks in prod); cert-manager HTTP-01; ServiceLB on node Elastic IPs.
- Consequences: up to about 2 minutes of partial impact on node failure; external-dns and DNS-01 are client switches.
- Rejected: external-dns by default, DNS-01, ALB or NLB.

### ADR-20 Open-source only and the Rust or Go language policy

- Status: Accepted.
- Context: the platform is shipped to clients (§3.11).
- Decision: OSI licences only; every component Rust or Go except our PHP and TypeScript products and four recorded exceptions; a reviewed licence table per release.
- Consequences: each new component needs a recorded exception; AGPL items stay out of the default bundle.
- Rejected: SSPL, BSL and source-available components; MinIO, Redpanda, MongoDB, Percona.

### ADR-21 kubernetes-replicator for secret copying

- Status: Accepted.
- Context: CloudNativePG managed roles read passwords from the cluster namespace (§3.5).
- Decision: copy the role Secret into the owning namespace only; copy the public Kafka CA ConfigMap.
- Consequences: one more controller (0.03 GB).
- Rejected: Reflector (C#); per-namespace credentials created by chart Jobs (second source and owner rights).

### ADR-22 PostgreSQL 19 with a prod gate and an 18 fallback

- Status: Accepted (version 1.0 of the strategy).
- Context: PostgreSQL 19 was released on 19 November 2026; prod data moves in P3 (§3.2, R40).
- Decision: 19 in local, CI and test from P0; prod 19 only when 19.1 and CNPG 1.31 stable; otherwise prod 18 then `pg_upgrade`.
- Consequences: a possible in-place major upgrade with restore drills.
- Rejected: PostgreSQL 18 as the plan of record.

### ADR-23 Shard-ready rules now, Citus later

- Status: Accepted.
- Context: core-service may outgrow one server; Citus now costs memory and complexity (§3.13).
- Decision: apply the rules from the first migration; CI guard with a Citus container; Citus only at step 5.
- Consequences: discipline cost on every migration; 1 to 2 weeks for sharding if rules hold.
- Rejected: Citus from day one.

### ADR-24 Doctrine ORM on PostgreSQL for both PHP services

- Status: Accepted.
- Context: removing the MongoDB API requires moving persistence (§5.4, §5.7).
- Decision: E33 (3 to 4 engineer-weeks) and E32 (2 to 3), spike E21 first, behaviour-pinning tests first.
- Consequences: 5 to 7 engineer-weeks on the P3 critical path (R39); data moves by one-off export and import if a store holds data.
- Rejected: keeping ODM with FerretDB or the DocumentDB extension.

### ADR-25 Dual signing: cosign keyless and cosign key

- Status: Accepted.
- Context: air-gapped clients cannot reach Rekor or the sigstore TUF root (§3.10, §3.12).
- Decision: sign every release artifact both ways; policy fixtures cover both authorities.
- Consequences: two verification paths.
- Rejected: keyless only.

### ADR-26 Caller-side exposure flags for backend services

- Status: Accepted.
- Context: the gateway has no flag integration (§5.4).
- Decision: crm, website and QA tooling evaluate the flag and decide whether to call the route; fallback is route disabled.
- Consequences: the ladder does not govern other callers (research G-12).
- Rejected: a gateway flag feature now; traffic mirroring of services (not supported by any report). Amended on 2026-12-08 (ADR-38): the rejection stays for services, because a mirrored write would be applied twice; optional GET-only mirroring for static frontends is a capability check, never an assumption.

### ADR-27 In-cluster edge protection with Coraza, and CloudFront as a values switch

- Status: Accepted (2026-12-07, decision P-D1). Amends ADR-15 and ADR-19.
- Context: AWS WAF on the CloudFront distributions of crm and website filters traffic today (managed rules, a per-IP limit of 10000 per 5 minutes, a country block, logs). The first plan had none of it. The product owner requires same-or-better capability (NFR-33). On-prem installs must stay possible and OSI-only.
- Decision: the edge runs Coraza (Apache-2.0) with the OWASP Core Rule Set in blocking mode, a per-IP rate limit at least as strict as 10000 per 5 minutes, a GeoIP country block list that keeps the RU block (openly licensed database), an HTTP to HTTPS redirect on port 80 beside ACME, TLS 1.2 or higher and WAF and block logs. The `api` host passes TLS through and the edge cannot inspect it; the gateway rules cover it. CloudFront in front of website and crm is the Pulumi switch `cloudfront.enabled`: on for VilnaCRM prod (Shield Standard, edge cache with stale-if-error, brotli, IPv6, HTTP to HTTPS, the always-free tier only) and off on-prem. AWS WAF is not used on CloudFront.
- Consequences: about 0.35 GB more memory in prod (the 16 GB budget holds); WAF false positives need a tuning period (R41); the alias can belong to only one distribution, so the cutover moves it in one reviewed change and keeps the old distribution as rollback (R43).
- Rejected: AWS WAF on CloudFront (paid and cloud-bound); WAF only on the flags host; no CloudFront (loses cache, Shield and origin-outage cover); importing the old distributions.

### ADR-28 Frontend previews in the test cluster (decision D3 is (b))

- Status: Accepted (2026-12-07, decision P-D2).
- Context: crm and website have a clickable per-pull-request preview today (an S3 sandbox with a pull request comment). D3 had recommended no previews, which loses it.
- Decision: an Argo CD ApplicationSet pull-request generator creates a `pr-<n>` namespace in the test cluster for crm and website only. At most 3 run at once, the TTL is 72 hours, the namespace is deleted on close, and a comment carries the URL. Backends do not get previews; every service pull request installs its chart in an ephemeral k3d cluster instead.
- Consequences: about 0.5 GB more memory on the test node (about 6.4 GB in total) and the t4g.large saving option is lost; previews pass through the same edge protection.
- Rejected: no previews; S3 sandboxes (AWS-bound); previews for every service.

### ADR-29 Log archive with Object Lock and short hot retention

- Status: Accepted (2026-12-07, decision P-D3). Amends ADR-13.
- Context: today access logs are kept 365 days and audit logs 400 days. Hot retention of 3 days would lose the forensic window.
- Decision: VictoriaLogs keeps short hot retention. Vector ships edge access logs, WAF logs, the gateway access-decision log, the k3s API audit log and auth audit events to S3 buckets with Object Lock in compliance mode: 365 days for access and WAF logs and 400 days for audit logs.
- Consequences: a small S3 cost (about $5 a month with the backup bucket); compliance-mode locks cannot be shortened, so the periods are reviewed before the buckets are created (R42).
- Rejected: longer retention in VictoriaLogs (memory and disk); CloudWatch Logs.

### ADR-30 Slack notifications beside GitHub issues

- Status: Accepted (2026-12-07, decision P-D4).
- Context: the old pipelines posted deploy and test events to Slack. The plan had GitHub issues only.
- Decision: Alertmanager and Argo CD Notifications post deploy started, succeeded, failed and rolled back, test-gate failure and runtime alerts to Slack. GitHub issues stay the durable record.
- Consequences: one sealed webhook secret; a Slack outage never blocks an issue.
- Rejected: SNS and a chat bot; Slack as the only record.

### ADR-31 Perses is required

- Status: Accepted (2026-12-07, decision P-D5). Amends the Perses wording of §3.8.
- Context: operators lose the dashboards of the old stacks. Perses was optional and off.
- Decision: Perses (Apache-2.0) is a required add-on. There is one dashboard per service, rendered from the library chart, and dashboards for edge, database, Kafka, cost and platform, all kept as code in git.
- Consequences: a small memory cost inside the budget; UI edits are lost on sync.
- Rejected: Grafana (AGPL); no dashboards.

### ADR-32 Three CD test-gate layers

- Status: Accepted (2026-12-07, decision P-D6).
- Context: the owner found that tests do not run in delivery. The old frontend pipelines ran the e2e, visual, Lighthouse, memlab and k6 suites; the new path ran none.
- Decision: layer 1, `service-publish.yml` runs the declared quality target on the exact commit. Layer 2, a pre-promotion Argo Rollouts analysis in test (amended on 2026-12-08, ADR-37: dispatched to GitHub-hosted runners, with a minimal in-cluster smoke) runs the frontend suites or the backend smoke suite, Schemathesis and k6 smoke, and the org cross-service e2e suite runs too; a red result aborts the Rollout and blocks `deploy/prod` through the required statuses. Layer 3, in prod a read-only post-sync smoke Job and one-per-minute content probes abort the canary and roll back. Nightly frontend full suites run against test. The canary uses probe traffic when real traffic is low and never passes on no data.
- Consequences: releases take longer by the suite time; test needs the synthetic load of S9.9. Since ADR-37 the suite time is GitHub time and the cluster holds only the minimal smoke.
- Rejected: tests only on pull requests; a manual test step.

### ADR-33 Availability trade-offs stay the owner's decision

- Status: Accepted (2026-12-07, decision P-D7). Open item for the owner.
- Context: the single node, the single PostgreSQL instance and Kafka with RF 1 are weaker than the managed multi-AZ services of today. The plan keeps them for budget.
- Decision: they stay as the owner's budget decision. CloudFront stale-if-error covers static-site origin outages. RTO and RPO per service are recorded, and the owner signs the record before any flag goes above 5 percent. These rows are the only accepted exceptions of the parity matrix.
- Consequences: the owner must sign; `flags-lint` refuses an unsigned step.
- Rejected: silent acceptance; adding nodes in this budget.

### ADR-34 Immutable second copy of backups

- Status: Accepted (2026-12-07, decision P-D8).
- Context: AWS Backup with Vault Lock gave an immutable copy. The plan had backups in a bucket that the same keys could delete.
- Decision: an S3 bucket with Object Lock in compliance mode for 30 days holds a copy of the pgBackRest repository and the k3s etcd snapshots. A restore drill uses that copy.
- Consequences: a small S3 cost; the copy cannot be deleted for 30 days even by an administrator.
- Rejected: AWS Backup (cloud-bound); versioning only.

### ADR-35 Stateful prune safety

- Status: Accepted (2026-12-07, decision P-D9).
- Context: removing a database manifest from git could prune the volumes. The old Pulumi guardrails protected stateful resources.
- Decision: stateful resources carry `argocd.argoproj.io/sync-options: Prune=false,Delete=false`. An admission policy denies deleting them unless they carry an approval label. A CI check fails a pull request that removes them without the `approved-config-change` label.
- Consequences: removing a stateful resource always needs a human step.
- Rejected: relying on review only.

### ADR-36 Account baseline as code, and decision D1 is (a)

- Status: Accepted (2026-12-07, decision P-D10).
- Context: the AWS account has CloudTrail, GuardDuty, Config, Security Hub and Budgets, and four CloudTrail-based alerts. The plan said only "the existing security baseline".
- Decision: D1 is decided as (a). A story keeps the baseline as code and verifies it (CloudTrail, GuardDuty with EC2 runtime monitoring, Config, Security Hub, Budgets). The four alerts (KMS key risk, IAM and OIDC risk, S3 control-plane risk, AWS Backup failure) move to EventBridge, SNS email and a GitHub issue. An out-of-cluster watchdog and SSO with MFA complete the baseline.
- Consequences: about $12 a month more for GuardDuty runtime monitoring (to be verified in P0); the ledger stays under $300.
- Rejected: dropping the baseline; CloudWatch Logs.

### ADR-37 GitHub-first verification and the dispatch analysis

- Status: Accepted (2026-12-08, decision PR-3). Amends ADR-32.
- Context: principle P1 asks to run as much as possible on GitHub CI. The Chromium-based suites cost up to 2 GB of node memory in cluster Jobs, and the repositories already hold their suites as GitHub workflows. The Argo Rollouts Job provider returns only Successful or Failed, and its errors count against `consecutiveErrorLimit` and then fail the analysis, so a GitHub outage would abort releases by mistake instead of pausing them.
- Decision: every suite runs in the reusable workflow `deployed-verify.yml` on GitHub-hosted runners (profile `test` or `prod`). A Rollouts metric provider plugin `github-verify` dispatches a thin `workflow_dispatch` caller in the service repository (pinned by SHA to the reusable workflow, with a correlation id echoed in `run-name`) with the installation token of the dispatch-only App `vilna-dispatch`, finds the run again by the correlation id and returns Running while the run is in progress, Successful, Failed (failure, cancelled, timed_out or a missed deadline) or Inconclusive (GitHub unreachable, dispatch refused, a poll error) with `inconclusiveLimit: 0`, so the Rollout pauses; `consecutiveErrorLimit` is set explicitly and the plugin maps GitHub errors to Inconclusive itself. An alert fires after 15 minutes of pause, and a small CronJob with RBAC limited to Rollouts aborts a Rollout whose Inconclusive pause is older than 60 minutes while the stable revision keeps serving; it never promotes. Only the k6 smoke runs on GitHub; stress and spike run as an in-cluster k6 Job in test only, outside the shadow step. The key of the S0.2 org App never enters the cluster. `actions:write` cannot restrict which workflow is dispatched, so `promote.yml`, `service-rollback.yml` and `flag-kill.yml` start with a `github.triggering_actor` allowlist guard and run in protected environments. A minimal in-cluster smoke (content check and headers) stays on the Job provider and is required in addition. If the capability check (S37.1) shows that the plugin interface is not usable, a Job that publishes a three-valued result to a metric is the fallback. Pull-request and nightly suites run on GitHub. Runner minutes are a separate ledger line (NFR-38).
- Consequences: releases depend on GitHub for the suite result (R47); runner minutes cost money (R48); GitHub-hosted runners share cloud IP ranges, so edge exemptions are by token and never by address; harnesses inject the test headers only into the hosts of the service under test and the relay (the org's own flags host); the environment `deployed-verify` of each caller repository holds the verify token, written by the rotation workflow.
- Rejected: the Job provider alone (it cannot pause); suites only in the cluster (memory and the browser attack surface); self-hosted runners in the cluster; promotion on Inconclusive.

### ADR-38 Shadow canary, shadow token and the capability check

- Status: Accepted (2026-12-08, decision PR-4). Amends ADR-26.
- Context: principle P2 asks that Argo CD and Rollouts run the end-to-end suites against the real test and prod pods in shadow during canaries. A route match compares a literal held in the Rollout spec, so a secret token can never be the matched value. The `api` host passes TLS through and the edge cannot match a header there (ADR-27).
- Decision: every canary runs `setCanaryScale {replicas: 1}`, `setHeaderRoute` (the route declared in `trafficRouting.managedRoutes`) matching the presence of `x-vilna-shadow`, the `github-verify` analysis through the public edge, then `setCanaryScale {matchTrafficWeight: true}` (an explicit scale persists into later steps), `setWeight` 5, 25 and 50 each with metric analysis and the smoke, then 100. Gateway API filters and authentication run after the route is matched, and the forward-auth step of the edge candidates (ADR-5) runs after router selection, so an internal header set there cannot select the route. The default is therefore: an ext-auth guard attached to the managed HTTPRoute answers 403 for an invalid or missing-valid token and removes the token header before forwarding a valid request (on Traefik, ForwardAuth cannot delete a header, so a Headers middleware is chained after it); the guard must be present on the rule the plugin creates and survive an Argo CD sync, and S37.1 records how it attaches (an `ExtensionRef` filter on each rule on Traefik, so the plugin copies the rule's filters; `sectionName` targeting on agentgateway); the stable rule strips a stray `x-vilna-shadow` with a plain RequestHeaderModifier and never with ext-auth, so an ext-auth outage cannot take down user traffic; the guard validates against the Secret with two accepted values (a Coraza rule cannot set headers and would put the token into a manifest, so it is not used). Pre-route validation that sets `x-vilna-shadow-verified: 1`, which a route then matches, is a capability check of S37.1 with this default as the recorded fallback; S37.1 records which mechanism is used. On the edge-routed hosts (crm, website) the edge validates; behind the `api` host the api-gateway-service validates. Tokens are per holder (verification workflow, `qa-agents`) and per class (`shadow` routes to the canary through `x-vilna-shadow`; `synthetic` is validated separately through `x-vilna-synthetic` and grants only the SLO exclusion and the rate-limit allowlist), each accepted, rotated (at least every 30 days, a 24-hour two-value overlap, the protected environment `shadow-token-rotation` in bootstrap-infrastructure) and revoked on its own; rotating a token changes no Rollout spec. The Argo CD Application sets `ignoreDifferences` on the managed HTTPRoute rules and `RespectIgnoreDifferences=true`, so self-heal does not undo the route. Shadow traffic to a frontend behind CloudFront (P-D1) uses an origin-direct shadow hostname or a CloudFront behaviour that forwards and keys on the header with caching disabled, and every shadow response carries `Cache-Control: no-store`. The `api` host gets the host `shadow-api.<domain>` for the gateway's own canary, and the gateway validates the token and routes shadow requests for the services behind it. The capability check (S37.1) records every plugin feature; the fallback is a static `HTTPRoute` that matches the presence of `x-vilna-shadow` with the same guard (S37.7). A prod shadow or canary failure follows FR-47: abort to the stable ReplicaSet, `service-rollback.yml` semantics reset `deploy/prod`, `deploy/prod=failure` on the commit and a `hold-prod` issue; in test the abort sets `deploy/test=failure` only. Mirroring stays rejected for services; optional GET-only mirroring for static frontends (S37.9) is a capability check.
- Consequences: one extra canary pod and one extra analysis per release; a new host and certificate (S37.8); the token must be kept out of every artifact (leak search over logs, metrics, traces, HAR files and issues).
- Rejected: a Coraza rule as the validator; a forward-auth header as the route selector; the token as the matched literal (a rotation would change the spec and the token would sit in git); mirroring of services (duplicate writes and Kafka events); exemptions by address.

### ADR-39 Experiments, kill within 2 minutes and the forced variant

- Status: Accepted (2026-12-08, decision PR-4). Amends ADR-14.
- Context: principle P3 asks for A/B tests with rollback. The flag product has no experiment analysis, and the relay neither maps request headers into the evaluation context nor checks tokens.
- Decision: an experiment flag carries an `experiment` block (id, hypothesis, owner, primary metric, guardrails, variants, start, maximum duration, minimum sample, kill rule) checked by `flags-lint`. Evaluations are exported as events to `flags.evaluations.v1`; an A/B analysis job (a fixed-horizon test, OQ-ABSTATS) publishes the result and opens an issue; an experiment past its maximum duration is disabled. `flag-kill.yml` (dispatch inputs: experiment key, environment, reason) opens and merges the kill PR through the App, which sets the experiment's default to its control variant (a disabled flag would serve the code default); the relay polls at most every 30 seconds and there is no separate refresh, so the flag serves control within 2 minutes; a drill of 10 dispatches proves it (R26 is bounded). The metadata of an experiment includes the control variant and a maximum duration from which the end date is derived. The SDK hashes the targeting key in the evaluation context, and `forced` is a field of the evaluation context. `experiments.json` lists the experiments. The forced-variant header `x-vilna-variant: <experiment>=<variant>` is validated by the gateway in front of the relay (stripped without a valid token) and mapped into the evaluation context by a relay extension or a targeting rule; the fallback is per-variant targeting on a `qa-agents` session key in test only (OQ-VARIANT). Version-level A/B for frontends is a canary header route keyed on a bucketing cookie (`vilna_ab_bucket`, assigned by the edge or the site) with an analysis that compares stable against canary; the analysis compares the stable and the canary revision by the `pod-template-hash` labels of their pods, no Experiment step is used, and CloudFront forwards `vilna_ab_bucket` and includes it in the cache key for HTML, or does not cache HTML; the capability check covers the cookie match.
- Consequences: the exporter adds events to Kafka; forced evaluations are marked and excluded from the analysis.
- Rejected: an external experimentation product; a kill by direct write to `prod.yaml`; a header trusted without a token.

### ADR-40 QA-agent hooks, synthetic traffic and findings

- Status: Accepted (2026-12-08, decision PR-4).
- Context: principle P4 asks that QA agents test test and prod in shadow, disable an experiment, open an issue and fix it. The logic of the agents belongs to the team-lead plugin and is out of scope; the infrastructure provides hooks only.
- Decision: a GitHub environment `qa-agents` in the hooks repository `qa-hooks` holds only the QA tokens and synthetic account slots, and a QA-agent App is installed only on `qa-hooks`, with contents read only (no contents write) and actions write, `main` protected by a ruleset. The hook workflows run in the environment `hook-relay` (deployment branch `main` only, so a dispatch on another ref gets no secrets), which holds the key of a separate App `vilna-hook-relay` (actions write and issues write; revocable on its own, so the cluster's `vilna-dispatch` is untouched); they act as `vilna-hook-relay`, whose bot is on the guard allowlists of `flag-kill.yml` and `qa-finding.yml` and which opens the issues of `qa-finding.yml` on the allow-listed target repositories. `flag-kill.yml` runs in bootstrap-infrastructure, where the org App key lives (a reusable workflow called from another repository cannot read that repository's environment secrets). No org App key is in `qa-hooks` or in the cluster. Every `workflow_dispatch` workflow in the repositories where an App is installed (including `release-pr.yml`) has a `triggering_actor` guard or loses the trigger; workflow-disable and run-deletion events of the org audit log alert; hook inputs pass only through `env:`, are schema-validated and never interpolated into `run:`. Agents may dispatch the hook workflows for `qa-finding.yml` and `flag-kill.yml` (which act through allow-listed paths), read, and force variants; `deployed-verify.yml` is dispatched by the verify plugin through the dispatch-only App. They never hold the right to dispatch `promote.yml` or `service-rollback.yml` or to push `deploy/prod`; the guards of S37.2 make a refused dispatch a workflow that refuses and does nothing. Traffic that carries `x-vilna-synthetic: <synthetic token>` with a valid synthetic token (validated separately from the shadow token on a presence-matched route on the stable path that carries the guard and no rate limit) is excluded from user metrics, experiment analysis and guardrails (the edge sets the label, and the series stay visible under `synthetic="qa-agent"`) and is allow-listed by token in the rate limit and the IP-reputation block, never by address; WAF rules still apply. Synthetic traffic without the shadow header reaches the stable revision. For pages, the first-party cookie `vilna_synthetic=qa-agent` set by the test harness makes the site load no analytics and tag Sentry; the edge never exempts on the cookie alone. Prod is read-only for agents apart from synthetic tenants; each service marks its synthetic tenants and a test refuses a marked write on a non-synthetic tenant. `qa-finding.yml` opens one issue per finding with labels, evidence links and a dedup fingerprint (area, route, check, release); a repeat updates the open issue.
- Consequences: each service repository adopts the hooks in its own bundle (section 10.5 of the strategy); a mislabelled tenant is a risk (R49).
- Rejected: agents with promote or rollback rights; allow-listing runner addresses; counting synthetic errors in the error budget.

## Risk Register

Mitigations are those of strategy §10.1. Epics name where the mitigation is delivered; phases name the first check.

| ID  | Risk                                                                                                                                                                                  | Mitigation (summary)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Epic(s)            | First check |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------ | ----------- |
| R1  | A1 is wrong                                                                                                                                                                           | P0 inventory hard gate; A1-false branch; old store stopped and snapshotted until human teardown                                                                                                                                                                                                                                                                                                                                                                                                                                               | E30, E11, E14, E16 | P0 exit     |
| R2  | Route53 import causes replace                                                                                                                                                         | Import only zones and records; zero-diff gate; zone export; test first                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E3                 | P1          |
| R3  | Seed or boundary re-baseline locks out deploy roles                                                                                                                                   | Kept apart; break-glass runbook; test first; second reviewer                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E1                 | P1          |
| R4  | ORM move changes behaviour                                                                                                                                                            | Behaviour-pinning tests first; E21 gate; CAS conflict test; PostgreSQL 19 suites                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E21, E32, E33      | P0          |
| R5  | Canary drops stream connections                                                                                                                                                       | `Last-Event-ID` reconnect; slow scale-down; drain budgets                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E17, E7            | P2          |
| R6  | `values-prod.yaml` first exercised in prod                                                                                                                                            | Prod render and diff in CI; fixtures; prod canary; ref rollback; no users until P3                                                                                                                                                                                                                                                                                                                                                                                                                                                            | E7, E8             | P2          |
| R7  | Single-partition `notifications` topic caps throughput                                                                                                                                | Capacity measured in P2 (issue 23); multi-partition is ADR 0029 later                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | E17                | P2          |
| R8  | At-least-once duplicates side effects                                                                                                                                                 | Idempotent consumers as an entry criterion                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | E13, E14, E15      | P3          |
| R9  | Kubernetes operations are new                                                                                                                                                         | Small add-on set; runbooks; alerts to agent intake; prod observed before users                                                                                                                                                                                                                                                                                                                                                                                                                                                                | E29, E9            | P1          |
| R10 | GHCR availability and pulls over the public IP                                                                                                                                        | Public GHCR; small images; node cache; staggered rotation; client mirror                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E6, E23            | P1          |
| R11 | Template-sync overwrites charts or values                                                                                                                                             | `.templatesyncignore`; sync tested in P1                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E12, E13           | P1          |
| R12 | Sealing key lost or leaked                                                                                                                                                            | Offline two custodians and Secrets Manager; same key at first boot; rotation runbook                                                                                                                                                                                                                                                                                                                                                                                                                                                          | E1, E4             | P1          |
| R13 | Bad commit loops through promote, fail, rollback                                                                                                                                      | `deploy/prod=failure` block and `hold-prod` issue                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E8                 | P2          |
| R14 | Human console access lost with Terraform IAM                                                                                                                                          | Access inventory; rebuild or retire; `state rm` first; P5 exit                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | E3, E11            | P0          |
| R15 | k3s operations and etcd are ours                                                                                                                                                      | system-upgrade-controller; 6 h snapshots; restore tried in P1; pre-upgrade snapshot                                                                                                                                                                                                                                                                                                                                                                                                                                                           | E29                | P1          |
| R16 | Single k3s server                                                                                                                                                                     | Pods keep running; EC2 recovery; no second server at this budget                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E29, E1            | P1          |
| R17 | Unclean node loss, RTO 5 to 15 minutes                                                                                                                                                | EC2 recovery; out-of-service taint runbook; P1 drill                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | E29                | P1          |
| R18 | Spot interruption of test                                                                                                                                                             | Persistent request with `stop`; rebuild and restore from S3                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | E1                 | P1          |
| R19 | Single AZ and non-HA prod                                                                                                                                                             | Accepted; rebuild from S3 in another AZ in 1 to 2 hours                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | E1, E2             | P1          |
| R20 | DNS failover delay                                                                                                                                                                    | Health checks, 60 s TTL, multivalue, Elastic IPs, drill                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | E3                 | P1          |
| R21 | Self-managed database operations                                                                                                                                                      | WAL alerts; P1 PITR drill; monthly drill from P3                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E2, E22            | P1          |
| R22 | One Kafka broker, RF 1                                                                                                                                                                | Outbox replay; DLM snapshots; Kafka restore drill                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E5, E27            | P1          |
| R23 | Licence drift                                                                                                                                                                         | Reviewed licence table per PR and release; excluded list                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E4, E23            | P1          |
| R24 | Pooling mismatch                                                                                                                                                                      | E25 spike with both PHP services and the gateway; direct-connection fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E25, E2, E21       | P0          |
| R25 | Edge spike fails a requirement                                                                                                                                                        | E26 ordered fallback; gateway PROXY v2 and certificate reload verified in E16 (they exist already)                                                                                                                                                                                                                                                                                                                                                                                                                                            | E26, E16           | P0          |
| R26 | GO Feature Flag limits                                                                                                                                                                | Guardrails by our automation; E28 spike; code default off; kill by dispatch bounded at 2 minutes and proved by a drill (S37.13)                                                                                                                                                                                                                                                                                                                                                                                                               | E28, E9, E37       | P0          |
| R27 | Memory tight on two 8 GB nodes                                                                                                                                                        | Memory budget; pinned data pods; requests under 6.5 GB per node; extra Spot agent                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E4, E30            | P0          |
| R28 | Short observability retention                                                                                                                                                         | Evidence attached at fire time; retention is values                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | E9                 | P2          |
| R29 | Frozen Terraform rollback serves a stale build                                                                                                                                        | Accepted for static sites; normal rollback by abort or ref reset                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E3, E18, E19       | P4          |
| R30 | S3 deploy feed breaks during the freeze                                                                                                                                               | Freeze only the infra pipeline; data sources; P1 exit checks a real release                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | E3                 | P1          |
| R31 | A1-false dump problems                                                                                                                                                                | Dump size and legacy-VPC task inventoried; freeze measured; human teardown; snapshot kept                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E30, E14, E11      | P0          |
| R32 | Admin access depends on SSM                                                                                                                                                           | CI never needs the API; EC2 console and break-glass runbook                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | E1, E29            | P1          |
| R33 | On-prem portability drifts                                                                                                                                                            | Kind and k3d installs in every platform PR; denial test; checklist in release                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | E23, E7            | P1          |
| R34 | Kafka without an operator, JVM component                                                                                                                                              | Idempotent provision Job tested in P1; prefix rules; heap values; kafka-native local only                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E27, E5            | P1          |
| R35 | pgBackRest plugin is experimental                                                                                                                                                     | E31 spike; Barman fallback; WAL lag alert; drills                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E31, E2            | P0          |
| R36 | Data migration correctness                                                                                                                                                            | Dual-read, counts, checksums, rehearsal, write freeze, old store snapshotted                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E32, E33, E14, E15 | P3          |
| R37 | Single PostgreSQL instance outage                                                                                                                                                     | Accepted; node recovery or pgBackRest restore; replica is scale-out step 1                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | E2                 | P1          |
| R38 | Shard-readiness drift                                                                                                                                                                 | Citus CI guard; single tenant filter                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | E34                | P3          |
| R39 | Schedule: ORM moves add 5 to 7 engineer-weeks                                                                                                                                         | 17 to 20 weeks plan; E21 checks estimates; early start not counted                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | E21, E0            | P0          |
| R40 | PostgreSQL 19 readiness                                                                                                                                                               | 19 from P0 in local, CI, test; gate; 18 and `pg_upgrade` fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E2, E25            | P0          |
| R41 | WAF false positives or no Coraza support in the chosen edge                                                                                                                           | Detection mode first, false-positive test set, spike E26 checks Coraza, proxy fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E36, E26           | P2          |
| R42 | Compliance-mode Object Lock cannot be shortened                                                                                                                                       | Periods reviewed before the buckets are created; human-run apply                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E36                | P2          |
| R43 | A CloudFront alias belongs to one distribution only                                                                                                                                   | Alias move in one reviewed change, old distribution kept, reverse rehearsed on the test zone                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E36, E18, E19      | P3          |
| R44 | Schedule: parity adds 176 engineer-days                                                                                                                                               | Critical paths unchanged except P2 (18 to 22 days, IR-35); extra lanes and the P3 window absorb part; owner decides                                                                                                                                                                                                                                                                                                                                                                                                                           | E36, E0            | P2          |
| R45 | The plugin or the edge lacks a shadow-canary feature (`setHeaderRoute`, `matchTrafficWeight`, the metric provider Inconclusive, a cookie match, the guard on the plugin-created rule) | Capability check S37.1; chart fallback route with the same guard; ext-auth guard on the managed route; Job-to-metric fallback for the analysis                                                                                                                                                                                                                                                                                                                                                                                                | E37                | P1          |
| R46 | Shadow token leaks or a client spoofs the shadow or internal header                                                                                                                   | Route guard (403 for an invalid token, token removed when valid); strip rules; one token per holder and class; rotation every 30 days with approval; leak search over logs, HAR files and traces. Residual risk (a stolen org App key): the App is the only bypass actor of ruleset B, so a stolen key could merge any PR without review; the key lives only in a protected bootstrap-infrastructure environment and the audit log alerts on App merges outside `release-pr.yml` and `flag-kill.yml`, on workflow disable and on run deletion | E37, E3            | P2          |
| R47 | A GitHub outage or rate limit stalls releases                                                                                                                                         | Inconclusive pauses (never promotes); alert at 15 minutes; a CronJob aborts at 60 minutes; stable keeps serving                                                                                                                                                                                                                                                                                                                                                                                                                               | E37, E8            | P2          |
| R48 | GitHub-hosted runner minutes grow beyond plan                                                                                                                                         | Ledger line, cap decided by the owner (OQ-RUNNER), alert at 80 percent                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E37, E30           | P2          |
| R49 | A QA agent changes real prod data                                                                                                                                                     | Prod read-only apart from synthetic tenants; refusal test per service; no promote or rollback rights                                                                                                                                                                                                                                                                                                                                                                                                                                          | E37, E14, E16      | P3          |
| R50 | Findings flood the issue tracker                                                                                                                                                      | Dedup fingerprint; one open issue per fingerprint                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E37                | P2          |
| R51 | Synthetic traffic hides or pollutes real signals                                                                                                                                      | Exclusion only with a valid token; series kept under a label; canary analysis still includes it                                                                                                                                                                                                                                                                                                                                                                                                                                               | E37, E9            | P2          |
| R52 | An experiment outlives its purpose or a kill is slow                                                                                                                                  | Maximum duration; kill by dispatch within 2 minutes proven by a drill (bounds R26); forced evaluations excluded from the analysis                                                                                                                                                                                                                                                                                                                                                                                                             | E37, E9            | P2          |

## Phase Plan (§8)

Six phases, about 17 to 20 weeks. Dates are illustrative. A phase starts only when its entry criteria are met. The library chart v0 is built in parallel with P1.

| Phase                                                | Scope                                                                                                                                                                                                                                                                                                                                                                                                 | Entry criteria                       | Exit criteria                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Epics                                                   |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| P0 Decide (2 weeks)                                  | Inventory then A1 decision then issue clean-up; spikes: ORM (E21), PostgreSQL 19 cluster (E25), backup plugin (E31), edge (E26), flags (E28), cost baseline and Pricing Calculator (E30), arm64 and memory measurement; re-triage of website, crm, php-service-template and ui-toolkit; access inventory of Terraform IAM; MERGE-FIRST PRs merged; backups taken; org GitHub App permissions extended | Strategy approved                    | A1 recorded per service; spikes recorded with fallbacks; ledger under $300 including baseline; backups verified restorable; issue counts match §9 after the A1 decision                                                                                                                                                                                                                                                                                                                           | E0, E21, E25, E26, E28, E30, E31                        |
| P1 Clusters and platform (3 weeks)                   | `pulumi/clusters` test and prod stacks; Route53 zone import with zero diff; all add-ons through Argo CD (Kafka from our chart, relay proxy); system-upgrade-controller, etcd snapshots, sealing key; library chart v0; seed re-baseline; freeze only the Terraspace infra pipeline                                                                                                                    | P0 exit                              | Test healthy 72 h; PostgreSQL PITR drill and Kafka restore drill pass; `kafka-provision` runs twice with no change, SCRAM login works, ACL denies out-of-prefix write; test flag evaluates from a pod and the browser route; node-loss drill and etcd restore pass on prod; signed-versus-unsigned admission test passes; denied connection fails; umbrella chart installs on kind and k3d; Rollouts dry run good, bad, no data; zone imports show zero diff; a frontend release still reaches S3 | E1, E2, E3, E4, E5, E6, E7, E9, E22, E23, E24, E27, E29 |
| P2 Pilot to prod (3 weeks)                           | notification-service and api-gateway-service in test then prod with zero users; promotion, abort, rollback and hold rehearsed; TLS passthrough and PROXY v2; alert-bridge; capacity measurements; the principles of E37 (GitHub-dispatch analysis, shadow canary steps, shadow token, experiments, `flag-kill.yml`, QA hooks)                                                                         | P1 exit                              | Both services promoted only through git; failed prod commit stays blocked; revision soak rehearsed; `deploy/test` status on the annotation SHA; e2e suite runs on test; policies enforced in both clusters with every add-on running; positive egress tests pass; Argo CD pins Helm OCI by digest or the PreSync check works; gateway capacity measured with single-AZ values                                                                                                                     | E8, E9, E12, E16, E17                                   |
| P3 PHP services (7 to 9 weeks)                       | user-service then core-service; SQS to Kafka; EMF to Prometheus; standalone Valkey; ORM moves with data-migration rehearsal; shard-ready rules and Citus guard; flags with the first ladder; monthly restore-drill CronJob; core-service waits for its five security issues; A1-false rehearsal if chosen                                                                                             | P2 exit                              | End-to-end suites green in test; dark promotion to prod behind the flag (QA cohort only); load and soak within budget including memory; each PHP service on PostgreSQL through the ORM with a passing rehearsal; Citus guard green; no SQS, EMF or AWS SDK left; egress tests pass; A1-false temporary roles removed                                                                                                                                                                              | E13, E14, E15, E22, E32, E33, E34                       |
| P4 Static sites (2 weeks plus the 14-day soak)       | crm and website on static-web-server on a parallel host; CloudFront origin switch in prod (DNS switch where CloudFront is off); Terraform stack frozen as rollback                                                                                                                                                                                                                                    | P3 exit                              | 14-day soak with no SLO breach; the switch and rollback rehearsed on the test zone first                                                                                                                                                                                                                                                                                                                                                                                                          | E18, E19, E20, E3                                       |
| P5 Decommission (2 to 3 weeks, overlapping the soak) | Human teardown of frozen stacks at day 14, retired IAM principals and secrets, legacy leftovers, A1-false stores after the soak, alert queue, ECR, governance stacks, Terraform backends; archive five repositories; issue clean-up                                                                                                                                                                   | P3 exit (the P4 soak runs alongside) | Legacy repositories archived; no human lost access; no `terraform` or ECR anywhere in the organisation; old cost lines at 0 and the total under $300                                                                                                                                                                                                                                                                                                                                              | E11, E30, E0                                            |

Parity work (epic E36 and the service parity stories) is spread over the phases: P1 has the port-80 redirect, the guardrail pack, stateful prune safety and the pin rule; P2 has the CD test gates, edge protection, logs, notifications, dashboards and backup copy; P3 has the CloudFront switch, the account baseline and the availability record; P4 has the frontend suites and previews. The critical path of each phase is unchanged; the extra 176 engineer-days are carried by more parallel lanes and, if throughput stays as planned, add about 4 to 5 weeks to the 17 to 20 weeks unless the P3 window and the P4 soak absorb part of it (R44).

Deferred (not in P0 to P5): expedited promotion automation, the 24 h `schema-change` soak label, the digest cross-check fallback in `promote.yml`, the SNS to alert-bridge ingest, the Kafka Connect S3 sink, drill automation before P3. The A/B analysis job and the evaluation-event exporter, deferred on 2026-12-07, are in scope since 2026-12-08 (E37). E35 is a product feature outside the phases.

## Requirement Coverage and Validation

| Check                                                                                       | Result                                                                                                                                                                                                                        |
| ------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Every FR and NFR has an owning epic and repository (see the traceability table in `prd.md`) | Yes: 103 FR and 38 NFR                                                                                                                                                                                                        |
| Every epic E0 to E37 is referenced by at least one requirement                              | Yes (coverage table in `prd.md`)                                                                                                                                                                                              |
| Every risk R1 to R52 has a mitigation and an epic                                           | Yes (table above)                                                                                                                                                                                                             |
| Every binding decision of the strategy is reflected in an ADR                               | Yes, ADR-1 to ADR-40 (ADR-27 to ADR-36 record the parity decisions P-D1 to P-D10; ADR-37 to ADR-40 record the owner principles PR-2 to PR-4)                                                                                  |
| Strategy contradictions handled                                                             | The PostgreSQL 18 cell of the §3.2 property table (research G-1) is corrected in strategy v1.0 (19, with 18 only if an R40 gate is not met); the other findings are in `research.md` G-2 to G-14                              |
| Items that need a ruling                                                                    | A1, H5, the signed availability record (P-D7), the reviewer gate on prod promotion; legacy repository name; alert-bridge and plugin licences; availability and RPO planning values; connection sizing for the single instance |

Amendments proposed to the PRD: none. Amendments proposed to the strategy: add connection sizing to spike E25; add the Kyverno comparison to the admission ADR; state the numeric availability target.

## Open Questions

| ID                      | Question                                                                                                                                                                                                   | Owner                          | By                              |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------ | ------------------------------- |
| OQ-A1                   | A1 per service                                                                                                                                                                                             | Human inventory, product owner | P0 exit                         |
| OQ-D1                   | AWS service allow-list: decided as (a) on 2026-12-07 (ADR-36)                                                                                                                                              | Product owner                  | Closed                          |
| OQ-D3                   | Preview environments: decided as (b) on 2026-12-07 (ADR-28)                                                                                                                                                | Product owner                  | Closed                          |
| OQ-P7                   | Availability and recovery record: owner signature (ADR-33)                                                                                                                                                 | Product owner                  | Before any flag above 5 percent |
| OQ-REV                  | Services that need a reviewer on prod promotion (S36.41)                                                                                                                                                   | Product owner                  | P2                              |
| OQ-H5                   | Savings Plan                                                                                                                                                                                               | Product owner                  | 4 to 6 weeks after prod runs    |
| OQ-EDGE                 | Which edge passes spike E26                                                                                                                                                                                | Maintainers                    | P0                              |
| OQ-PLUGIN               | pgBackRest plugin or Barman                                                                                                                                                                                | Maintainers                    | P0                              |
| OQ-NODE                 | Test node size                                                                                                                                                                                             | Maintainers                    | P0                              |
| OQ-ARGO                 | Argo CD digest pinning for Helm OCI                                                                                                                                                                        | Maintainers                    | P2                              |
| OQ-CONN                 | Connection sizing (`max_connections`, pool sizes)                                                                                                                                                          | Maintainers                    | P0 (E25)                        |
| OQ-RUNNER (PRD OQ-8)    | Monthly cap for GitHub-hosted runner minutes (recommended: a separate ledger line, alert at 80 percent, no blocking; auto-answered)                                                                        | Product owner                  | P2                              |
| OQ-SHADOWAPI (PRD OQ-9) | Shadow host `shadow-api.<domain>` and gateway-side token validation for the `api` host (recommended: yes; auto-answered)                                                                                   | Maintainers                    | P1                              |
| OQ-ABSTATS (PRD OQ-10)  | Statistical method of the A/B job (recommended: fixed horizon with sample size and maximum duration; auto-answered)                                                                                        | Product owner                  | P2                              |
| OQ-VARIANT (PRD OQ-11)  | How the validated forced-variant header reaches the flag context: relay extension or targeting rule (recommended: relay extension; test fallback is targeting on a `qa-agents` session key; auto-answered) | Maintainers                    | P2                              |
