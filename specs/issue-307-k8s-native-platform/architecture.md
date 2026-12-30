# Architecture: Kubernetes-native VilnaCRM platform (issue 307)

| Field                | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Status               | Draft for readiness review                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Date                 | 2026-12-12                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Source               | `migration-strategy.md` v1.0 (approved by the product owner on 2026-12-06); derived from §3, §4, §6, §7, §8; revised on 2026-12-07 for capability parity (decisions P-D1 to P-D10, ADR-27 to ADR-36) and on 2026-12-08 for the owner principles (decisions PR-2 to PR-4, ADR-37 to ADR-40); revised on 2026-12-12 for hosting on Contabo within $125 a month including VAT (ADR-41 to ADR-46, risks R53 to R63, epic E38), which supersedes the AWS hosting design of this document where it says so; revised on 2026-12-12 for the greenfield build after the AWS accounts were emptied (ADR-47 to ADR-50, risks R64 to R70, epic E39), which supersedes every AWS migration step; revised on 2026-12-12 for the website first (ADR-51, risks R71 and R72, milestone M-WEB) |
| BMAD phase           | 3. Solutioning (create-architecture)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Inputs               | `research.md`, `product-brief.md`, `prd.md`, `parity-matrix.md` in this directory                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Requirement coverage | FR-1 to FR-112 and NFR-1 to NFR-42 of `prd.md`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |

## Overview and Architectural Drivers

The platform is one set of Helm charts that runs on any conformant Kubernetes. Test and prod are namespaces of one k3s cluster on three Contabo Cloud VPS 8 NVMe nodes, with a fourth rehearsal node in a second region (ADR-41, ADR-42). Cloudflare Free fronts every public host through an outbound tunnel (ADR-43) and Cloudflare R2 holds the backups (ADR-44). No platform resource is on AWS: its accounts are empty since 2026-12-11 and the AWS account stays only for the domain registration. The IaC state is in Pulumi Cloud Free under the owner's account with an export to R2, mail goes through an SMTP relay, and one pipeline builds everything from empty Contabo and Cloudflare accounts (ADR-47 to ADR-50). Cloudflare caching in front of crm and website is the values switch `edge.cdn` (ADR-43; the earlier `cloudfront.enabled` switch is retired). Every cloud-specific piece is an optional values switch, so the same charts install on a client's on-prem cluster.

| Driver                                                                                    | Consequence for the design                                                                                                                               |
| ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Hard budget of $125 per month including VAT for the whole infrastructure (NFR-23, ADR-41) | Three Contabo VPS 8 NVMe nodes for about $78 to $97; no managed database, load balancer or NAT; test and prod share one cluster; Cloudflare Free and R2. |
| Fully open source and Rust or Go (NFR-31, NFR-32)                                         | OSI components only; four documented language exceptions (PostgreSQL with PgBouncer, Valkey, Apache Kafka, Barman).                                  |
| Runs on any on-prem cluster (NFR-24)                                                      | Umbrella chart, switches for cloud pieces, kind and k3d CI installs. Pulumi is not shipped.                                                              |
| Git is the only write path                                                                | Pull-based Argo CD, release PRs by an org GitHub App, `deploy/prod` ref for promotion, flags by pull request.                                            |
| Prod is greenfield for the backend                                                        | Prod is built in P1 and rehearsed with no users.                                                                                                         |
| Zero-downtime releases (NFR-5)                                                            | Canary Rollouts, expand and contract migrations, N and N-1 compatibility, drain budgets.                                                                 |
| Humans decide destruction (NFR-17)                                                        | Teardown and ownership changes are human-only and ordered.                                                                                               |
| Availability 99.5 % with a single EU site accepted (NFR-1 to NFR-4, NFR-39, NFR-40, R54)  | Three-node HA data tier; node loss recovered within 5 minutes with no data loss; site loss is a restore onto the rehearsal node; backups on R2.          |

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
  subgraph CF["Cloudflare Free"]
    CFE["DNS, CDN cache, WAF rules, Tunnel, Access"]
    R2["R2: database backups, etcd snapshots, log archive, IaC state, key escrow"]
  end
  subgraph CO["Contabo"]
    MAIN["Main cluster: three VPS 8 NVMe nodes, test and prod namespaces"]
    REH["Rehearsal node: one-node k3s, second region"]
  end
  MAIL["SMTP relay, free tier"]
  USERS["End users and browsers"]
  PO --> GH
  MT --> GH
  AG --> GH
  SR --> GHA --> GHCR
  GHA -- "release PR" --> SR
  APP --> SR
  BI -- "pulumi plan and up through the controller" --> CO
  BI -- "pulumi" --> CF
  MAIN -- "Argo CD pulls" --> SR
  MAIN -- "Argo CD pulls" --> BI
  MAIN -- "pulls images and charts" --> GHCR
  USERS --> CFE -- "tunnel, outbound from the cluster" --> MAIN
  MAIN -- "WAL and base backups, etcd snapshots" --> R2
  R2 -- "weekly restore drill, site-loss restore" --> REH
  MAIN -- "mail" --> MAIL
  CL -. "installs vilna-platform chart" .-> GHCR
```

External actors and interfaces:

| Actor or system                                             | Interface                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Notes                                                                                                                   |
| ----------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| End users and browsers                                      | `https://api.<domain>`, `app.<domain>`, apex and `www`, `flags.<domain>` (restricted)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | Only ports 80 and 443 are open.                                                                                         |
| Maintainers and agents                                      | GitHub pull requests; Cloudflare Access to the kube API for inspection (break-glass: the Contabo VNC console)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | CI never needs the kube API.                                                                                            |
| Argo CD (in cluster)                                        | Reads GitHub through a read-only GitHub App; pulls from GHCR                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | Pull model, no cross-cluster credentials.                                                                               |
| Org GitHub App                                              | Merges release PRs, writes `deploy/prod`, sets commit statuses, opens the release PRs of `release-pr.yml`, opens `hold-prod` issues from `promote.yml` and `service-rollback.yml`, opens and merges the `flag-kill` PRs of `flag-kill.yml` and writes the `deployed-verify` environment secrets at a token rotation (contents write on `deploy/prod`, PR merge and creation, issues write, statuses write, environment-secrets write; S0.2, S37.2); it is the only bypass actor of ruleset B (the review), and ruleset A has none; its key lives only in a protected environment of bootstrap-infrastructure, never in the cluster or in `qa-hooks` | Narrow scopes; extended in P0.                                                                                          |
| Dispatch App `vilna-dispatch`                               | Dispatches the callers of `deployed-verify.yml` and `flag-kill.yml` for the verify plugin, alert-bridge and the A/B job, and opens alert and restore-drill issues for alert-bridge (actions write, issues write, metadata read, on the repositories that need them); its key is a SealedSecret of the cluster only and is in no service repository                                                                                                                                                                                                                                                                                                  | S37.2; the guards of `release-pr.yml`, `promote.yml`, `service-rollback.yml` and `flag-kill.yml` name who may dispatch. |
| Release trigger App `vilna-release-trigger`                 | Dispatches `release-pr.yml` from a dedicated publish job with no checkout and no build steps (actions write on bootstrap-infrastructure only); its key is a secret of the publish environment of each service repository (`main` only); `release-pr.yml` verifies the attestation, so a forged dispatch gains nothing                                                                                                                                                                                                                                                                                                                               | S37.2, S6.3.                                                                                                            |
| Status App `vilna-status`                                   | Lets Argo CD Notifications post `deploy/test` and `deploy/prod` (statuses write only); its key is a SealedSecret of the cluster; `promote.yml` checks that each gated status was created by its expected App                                                                                                                                                                                                                                                                                                                                                                                                                                        | S37.2, S8.4, S8.5.                                                                                                      |
| Hook relay App `vilna-hook-relay`                           | Acts for the hook workflows of `qa-hooks`: dispatches `flag-kill.yml` and opens the `qa-finding.yml` issues (actions write, issues write, metadata read); its key is a secret of the environment `hook-relay` (`main` only), revocable on its own                                                                                                                                                                                                                                                                                                                                                                                                   | S37.2, S37.15.                                                                                                          |
| QA-agent App `vilna-qa`                                     | Installed only on `qa-hooks` (contents read, actions write); dispatches the hook workflows, which run in `hook-relay` as `vilna-hook-relay`; no contents write there and no access to service repositories                                                                                                                                                                                                                                                                                                                                                                                                                                          | S37.2, S37.15.                                                                                                          |
| Let's Encrypt                                               | DNS-01 through the Cloudflare solver, for origin hostnames only                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | A Cloudflare token scoped to the zone, in a SealedSecret.                                                               |
| Cloudflare R2 and an optional S3-compatible store (clients) | Backups and etcd snapshots                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Keys in SealedSecrets; a separate key per cluster and purpose.                                                          |

## Components and Containers

| Component                                                                   | Namespace                       | Responsibility                                                                                                | Language and licence                                 | Requirements         |
| --------------------------------------------------------------------------- | ------------------------------- | ------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------- | -------------------- |
| Argo CD core, ApplicationSet, Notifications                                 | `argocd`                        | GitOps sync, service discovery, commit statuses                                                               | Go, Apache-2.0                                       | FR-44 to FR-47       |
| Argo Rollouts and Gateway API plugin                                        | `argo-rollouts`                 | Canary, analysis, abort                                                                                       | Go, Apache-2.0                                       | FR-48                |
| policy-controller and ValidatingAdmissionPolicy                             | `cosign-system`, cluster scope  | Signature verification and pod rules                                                                          | Go, Apache-2.0                                       | FR-36, FR-37         |
| cert-manager                                                                | `cert-manager`                  | DNS-01 certificates for origin hostnames, private CA for Kafka                                                | Go, Apache-2.0                                       | FR-24, FR-31         |
| Sealed Secrets                                                              | `sealed-secrets`                | Secrets in git, fixed key                                                                                     | Go, Apache-2.0                                       | FR-38                |
| kubernetes-replicator                                                       | `replicator`                    | Copies role Secrets and the Kafka CA ConfigMap                                                                | Go, Apache-2.0                                       | FR-13                |
| Edge (agentgateway or Traefik)                                              | `edge`                          | Routing for every host behind the tunnel; client address from `CF-Connecting-IP`                              | Rust or Go                                           | FR-19 to FR-22       |
| Coraza WAF with the OWASP Core Rule Set, rate limit, GeoIP block            | `edge`                          | L7 filtering of every HTTP host, per-IP limit, country block, WAF logs                                        | Go, Apache-2.0 (rules Apache-2.0)                    | FR-82                |
| cloudflared (2 replicas)                                                    | `cloudflared`                   | Outbound tunnel from the cluster to Cloudflare; the only ingress path                                         | Go, Apache-2.0                                       | FR-20, FR-107        |
| Perses                                                                      | `observability`                 | Dashboards as code: per service, edge, database, Kafka, cost, platform                                        | Go, Apache-2.0                                       | FR-85                |
| Cloudflare: DNS, cache rules, Tunnel, Access, R2 (values switch `edge.cdn`) | Cloudflare, `pulumi/clusters`   | Edge cache with stale serving for crm and website, TLS to users, tunnel ingress, admin access; absent on-prem | Managed service, no licence issue                    | FR-20, FR-83, FR-107 |
| CloudNativePG operator, plugin, cluster `pg`, Pooler                        | `databases`                     | PostgreSQL 19 for every service                                                                               | Go (operator, plugin), C (PostgreSQL, PgBouncer), Python (Barman) | FR-12 to FR-18       |
| Apache Kafka (StatefulSet)                                                  | `kafka`                         | Event bus                                                                                                     | Java, Apache-2.0                                     | FR-30 to FR-33       |
| Valkey `valkey` and `valkey-history`                                        | `valkey`                        | Cache, counters, history                                                                                      | C, BSD-3-Clause                                      | FR-34                |
| VictoriaMetrics stack | `observability` | Metrics, alerts | Go and Rust | FR-50 |
| VictoriaLogs, Vector | `logs`, with the Pod Security level `privileged`: the collector runs as root and reads the log files of the node (owner, 2026-12-28) | Logs. Prod adds a proxy with a login for the gateway | Go and Rust | FR-50 |
| alert-bridge                                                                | `observability`                 | Alertmanager to GitHub issue; dispatches `flag-kill.yml`                                                      | Rust, ours                                           | FR-51, FR-53         |
| GO Feature Flag relay proxy                                                 | `flags`                         | OFREP evaluation, definitions from git                                                                        | Go, MIT                                              | FR-52                |
| system-upgrade-controller, metrics-server                                   | `system-upgrade`, `kube-system` | k3s upgrades, HPA inputs                                                                                      | Go, Apache-2.0                                       | FR-9                 |
| k6 Jobs                                                                     | `observability`                 | Synthetic load in test; probes in prod                                                                        | Go, AGPL-3.0 (internal tool only)                    | FR-46, FR-54         |
| Service workloads                                                           | one namespace per service       | Application Rollouts, workers, migration and route Jobs                                                       | Rust, PHP, TypeScript                                | FR-56 to FR-64       |

## Hosting Layer (E1, E29, E30, E38)

One IaC project (Pulumi, decided in ADR-49 only), `pulumi/clusters`, with a `main` stack and a `rehearsal` stack, run by the one pipeline of ADR-48 from empty accounts, (they replace the `test` and `prod` stacks of the AWS design, because test and prod now share one cluster; ADR-41, ADR-42). Providers are pinned exactly:
Contabo through the Terraform bridge (`pulumi package add terraform-provider contabo/contabo`, 0.1.44 at planning time), `pulumi_cloudflare` and GitHub (no AWS provider, ADR-49). The projects of the time with AWS (`pulumi/github-ci-bootstrap`, `pulumi/governance` and the project in `pulumi/`) are retired and not imported (S39.8, amended 2026-12-23).

| Resource group | `main` stack (EU region)                                                                                                                                                                                                                                                                                                                                                    | `rehearsal` stack (second region)                                                               |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Compute        | Three Contabo Cloud VPS 8 NVMe (8 vCPU, 24 GB, 150 GB NVMe, 600 Mbit/s, x86-64), all k3s servers with embedded etcd, all schedulable                                                                                                                                                                                                                                        | One Cloud VPS 8 NVMe, a one-node k3s cluster                                                    |
| Network        | Public IPs only; no Contabo private network; Flannel `wireguard-native` between the nodes                                                                                                                                                                                                                                                                                   | One public IP, outbound traffic only                                                            |
| Firewall       | Contabo firewall resource plus nftables; inter-node ports (6443, 2379 to 2380, 10250, the WireGuard UDP port) open only from the three peer IPs; no inbound public port for applications, SSH or the kube API                                                                                                                                                               | Nothing inbound                                                                                 |
| Ingress        | cloudflared, 2 replicas, outbound tunnel; TLS to users ends at Cloudflare                                                                                                                                                                                                                                                                                                   | One cloudflared replica for admin access and probes; the user records are prepared and inactive |
| Admin access   | Cloudflare Access over the tunnel; the Contabo VNC console as break-glass (decided 2026-12-12)                                                                                                                                                                                                                                                                              | The same                                                                                        |
| Storage        | `local-path` on the node NVMe; redundancy is replication in PostgreSQL, Kafka and Valkey                                                                                                                                                                                                                                                                                    | `local-path`                                                                                    |
| k3s            | Pinned; secrets encryption; kube-router NetworkPolicy; `--etcd-s3` every 6 h to R2, 14 d kept; system-upgrade-controller                                                                                                                                                                                                                                                    | A single server; its own R2 bucket `backups-etcd-rehearsal`; the same pins                      |
| Cloudflare     | Zones, records, tunnel, cache rules, Access applications, R2 buckets (`backups-etcd`, `backups-pg`, locked `log-archive`, locked `backups-copy-locked` for the 30-day copy, `pulumi-state-backup` for the stack export, a locked `key-escrow`; the rehearsal stack has `backups-etcd-rehearsal` and `backups-pg-rehearsal`; the old `legacy-backups-locked` bucket is void) | A second tunnel and the switch records prepared                                                 |
| AWS            | Nothing. No resource, no provider, no IAM, no KMS and no SES (ADR-49). The AWS account stays only for the domain registration and is outside the code and the ledger                                                                                                                                                                                                        | The same                                                                                        |

Bootstrap sequence (no kube API access from outside):

```text
Pulumi creates the servers and the firewall  ->  cloud-init (Contabo default images only)
   installs the pinned k3s, nftables, WireGuard and a host cloudflared
   -> first-boot script on the first server (idempotent, local kubectl):
        1. Argo CD in core mode
        2. AppProjects
        3. root Application (app-of-apps on platform/)
        4. Argo CD GitHub App repository credential
        5. sealing key (fetched from the per-node bootstrap object through the presigned R2 URL; no secret in user data)
   -> the other two servers join with a join token
   -> everything afterwards is applied by Argo CD
   -> reinstall: reinstall script (fresh bootstrap object and URL, current version)
```

Workload identity: no pod reads a cloud identity. Pods that need R2 get a scoped key in a Secret (`cloud.credentials=secret|none`). The known Contabo provider issues (empty firewall CIDR panic, ignored `product_id` changes, 422 on destroy, no cancellation reversal) are guarded in code and recorded as R58 and R59.

AWS (decided 2026-12-12, OQ-HOST-1, superseded the same day by the greenfield decision): the first form of this decision kept Amazon SES and the state bucket with its KMS key; with the accounts empty, nothing is kept and the table of strategy §3.2 ("Earlier AWS design to replacement") maps every removed service.
Changes and drift continue through the `/pulumi` controller, re-pointed to GitHub environment secrets (ADR-49), with its destructive-diff gate; the `rehearsal` stack applies on merge and the `main` stack after approval. CrossGuard fails any `delete` or `replace` of protected types (servers, zones, buckets).

## Cluster Topology

```mermaid
flowchart LR
  USERS["Users"] --> CF["Cloudflare: DNS, cache, rules"]
  CF -- "tunnel (outbound from the cluster)" --> CFD["cloudflared x2"]
  subgraph MAIN["Main cluster: EU region, three k3s servers, test and prod namespaces"]
    subgraph N1["Node 1: VPS 8 NVMe"]
      A1["platform, edge, apps, pg, Kafka, Valkey"]
    end
    subgraph N2["Node 2: VPS 8 NVMe"]
      A2["platform, edge, apps, pg, Kafka, Valkey"]
    end
    subgraph N3["Node 3: VPS 8 NVMe"]
      A3["platform, edge, apps, pg, Kafka, Valkey"]
    end
    N1 <-- "WireGuard" --> N2
    N2 <-- "WireGuard" --> N3
    N1 <-- "WireGuard" --> N3
  end
  CFD --> MAIN
  MAIN -- "WAL, base backups, etcd snapshots" --> R2["Cloudflare R2"]
  R2 -- "weekly restore drill; site-loss restore" --> REH["Rehearsal node: one-node k3s, second region"]
```

| Aspect               | Main cluster (test and prod namespaces)                                                                                           | Rehearsal cluster                   |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| Nodes                | Three servers; all run workloads                                                                                                  | One server                          |
| Control plane        | Three k3s servers with embedded etcd; `--etcd-s3` snapshots every 6 h to R2, 14 d kept                                            | One server; its own snapshots on R2 |
| Data placement       | PostgreSQL 3 instances, Kafka 3 brokers and Valkey with a replica, one per node by anti-affinity (prod); single instances in test | Single instances after a restore    |
| Edge replicas        | 2 in prod, 1 in test; cloudflared 2                                                                                               | 1 cloudflared                       |
| Replicas per service | 2 in prod (spread by hostname), 1 in test (canary runs as a surge pod)                                                            | 1                                   |
| Failure of a node    | PostgreSQL failover, Kafka min ISR 2, pods rescheduled; recovery within 5 minutes and no data loss (NFR-39)                       | The restore runbook (NFR-40)        |
| Upgrade order        | Two weeks after the rehearsal cluster                                                                                             | First                               |
| Capacity             | 72 GB and 24 vCPU; 48 GB and 16 vCPU with one node down; about 17.5 GB steady and 21 GB peak; disk about 100 of 150 GB per node   | 24 GB, 8 vCPU                       |
| Extra capacity       | Grow rule (NFR-41): Cloud VPS 12 or a fourth node by one stack change                                                             | n/a                                 |

Memory budget (test and prod together, estimates to be measured in P0):

| Group                                                                                                                                          | Approx. memory                                                                              |
| ---------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| Platform (Argo CD, policy-controller, cert-manager, edge, cloudflared, VictoriaMetrics stack, VictoriaLogs and Vector, Coraza, Perses, others) | about 3.0 GB                                                                                |
| Prod data (3 PostgreSQL instances, Pooler, 3 Kafka brokers, Valkey with replicas, Barman)                                                  | about 5.5 GB                                                                                |
| Test data (single instances)                                                                                                                   | about 1.85 GB                                                                               |
| Prod apps at 2 replicas                                                                                                                        | about 2.1 GB                                                                                |
| Test apps and extras (previews, k6 jobs)                                                                                                       | about 1.95 GB                                                                               |
| k3s and node overhead (three servers, OS)                                                                                                      | about 3.1 GB                                                                                |
| Total                                                                                                                                          | about 17.5 GB steady; about 21 GB at peak; 29 % of 72 GB (44 % of 48 GB with one node down) |

## Namespaces and Tenancy (FR-29)

| Namespace                                                                                                                   | Contents                                                                                                                                                        |
| --------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- | --- |
| `argocd`, `argo-rollouts`, `cosign-system`, `cert-manager`, `sealed-secrets`, `replicator`, `system-upgrade`, `kube-system` | Platform controllers                                                                                                                                            |
| `edge`                                                                                                                      | Edge gateway                                                                                                                                                    |
| `cloudflared`                                                                                                               | cloudflared Deployment and its tunnel credential (the only source the edge NetworkPolicy admits)                                                                |     |
| `databases`                                                                                                                 | CloudNativePG operator, cluster `pg`, Pooler, sealed role passwords and S3 keys, restore-drill CronJob                                                          |
| `kafka`                                                                                                                     | Kafka StatefulSet, `kafka-admin` SealedSecret, provision Jobs (one per service)                                                                                 |
| `valkey`                                                                                                                    | `valkey` and `valkey-history`                                                                                                                                   |
| `observability`                                                                                                             | VictoriaMetrics, Alertmanager, node-exporter, Perses, alert-bridge, k6 Jobs                                                               |
| `logs` | VictoriaLogs, Vector, and in prod the proxy for the gateway |
| `flags`                                                                                                                     | GO Feature Flag relay proxy and its GitHub token                                                                                                                |
| `user-service`, `core-service`, `api-gateway`, `notification-service`, `crm`, `website`                                     | One namespace per service in prod and a `-test` twin in test (decided 2026-12-12, OQ-HOST-1), label `vilna.io/tier=service`, `policy.sigstore.dev/include=true` |

Tenancy rules:

- Each service namespace has a default-deny NetworkPolicy, an egress template by destination class (DNS, in-cluster selectors by port, external providers on 443 and 587 by pod label, no instance metadata), admission only from `edge` or `api-gateway` plus `observability`, a ResourceQuota and LimitRange, and Pod Security `restricted`. Test namespaces use the PriorityClass `vilna-test` (below `vilna-prod`) and a default-deny NetworkPolicy separates them from prod (FR-106).
- Each service has an Argo CD AppProject that may write only to its namespace and, in `kafka`, to exactly three kinds: the Job `provision-<service>-<hash>`, its ConfigMap, and the SealedSecret `kafka-user-<service>`. A ValidatingAdmissionPolicy admits only Jobs in `kafka` that use the pinned Kafka tools image and carry the owning-service label.
- Database role passwords live in `databases` and are replicated by annotation only into the owning namespace. The public Kafka CA ConfigMap is replicated to namespaces labelled `vilna.io/tier=service`.
- Service-to-service traffic is ClusterIP plus NetworkPolicy, with no mesh.

Egress classes (the controller supports CIDR, selector and port rules only):

| Class | Destinations                                                                                                                                                                                                          | Granted                             |
| ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| 1     | CoreDNS (53 UDP and TCP)                                                                                                                                                                                              | Default                             |
| 2     | In-cluster namespaces on explicit ports: `observability`, `flags` (1031), `kafka` (9093), `valkey` (6379, 16379 for history), `databases` (5432), `api-gateway` (management API for pods with the route-register Job) | Per need                            |
| 3     | External providers on 443 and 587, excluding RFC1918, link-local and the addresses of the four nodes                                                                                                                  | By label `vilna.io/egress=external` |
| 4     | Link-local range `169.254.0.0/16`, including any provider metadata endpoint                                                                                                                                           | Denied everywhere                   |

## Data Architecture (E2, E21, E22, E25, E31, E32, E33, E34)

### Cluster `pg`

One CloudNativePG cluster per environment holds every database. In prod it has three instances, one per node by anti-affinity, with one synchronous standby (decided 2026-12-12, OQ-HOST-1), and the Pooler runs 2 replicas (ADR-45); test has one instance. PostgreSQL 19 runs with `io_method = worker`, data checksums on, `local-path` on the node NVMe, and `shared_buffers` about 25 % of the pod memory limit. R37 is closed for prod.

| Consumer             | Database and login                     | Connection              | Pooler mode         | Persistence layer     |
| -------------------- | -------------------------------------- | ----------------------- | ------------------- | --------------------- |
| core-service         | `core`                                 | CNPG Pooler (PgBouncer) | Transaction         | Doctrine ORM (E32)    |
| user-service         | `users`                                | CNPG Pooler (PgBouncer) | Transaction         | Doctrine ORM (E33)    |
| api-gateway-service  | `gateway`, logins `iam_owner`, `iam_runtime` | Direct to the instance  | Session (no pooler) | sqlx                  |
| notification-service | none                                   | n/a                     | n/a                 | Kafka and Valkey only |
| New services         | one database and login by pull request | per service             | per service         | per service           |

`CONNECT` is revoked from `PUBLIC`, so no service reads another service's database. Roles are managed in the cluster spec (`platform/addons/databases/`). The role password SealedSecrets are applied in `databases` and replicated to the owning namespace.

### Backups, PITR and drills

| Item           | Design                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Engine         | The Barman Cloud CNPG-I plugin (spike E31, chosen by the owner on 2026-12-27); pgBackRest is not used; in-tree `barmanObjectStore` is not used; WAL-G is not planned                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Streams        | Continuous WAL archiving plus a daily base backup to Cloudflare R2, or an S3-compatible store on-prem                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Retention      | PITR 14 days in prod, 3 days in test; Barman retention keeps the newest base backup that is older than the window together with all WAL after it, so the oldest allowed target always has its base (about 15 days of objects in prod); the plugin sets `retentionPolicy` to `14d` in prod (3 days in test) with a daily base backup, and owns expiry; the bucket lifecycle only aborts incomplete multipart uploads after 7 days and has no expiry rule on the backup buckets, because any age rule can delete a base that a target inside the window still needs, while the plugin retention cannot; P1 drills a test target 2 days 23 hours back, and a prod target 13 days 23 hours back is drilled once prod has 15 days of backups (S22.3) |
| Credentials    | R2 token `cnpg-backup` per cluster (read-only token for the restore drill); created by a maintainer outside Pulumi state and sealed                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Alerts         | WAL archive lag (5 minutes) and failed backup                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Drills         | Manual in P1 (restore into a scratch cluster, row counts, checksums, smoke query per database); weekly CronJob on the rehearsal cluster from P3 restoring the latest R2 backup, reporting to alert-bridge with a `restore-drill` issue                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Scratch memory | About 1 GB on the rehearsal node for the weekly drill; it does not touch the main cluster                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |

### PostgreSQL 19 gate and the `pg_upgrade` path

**No longer used.** The owner decided on 2026-12-27 that prod starts on the newest release of 19 without waiting for 19.1: [PostgreSQL 19 in prod](../../docs/databases.md#postgresql-19-in-prod).

```mermaid
flowchart TD
  A["P0 to P3: local, CI and test on PostgreSQL 19 with CNPG 1.31"] --> B{"At prod data move (P3): 19.1 or later released AND CNPG 1.31 stable?"}
  B -- yes --> C["Prod cluster pg on PostgreSQL 19"]
  B -- no --> D["Prod starts on PostgreSQL 18"]
  D --> E["Later: CNPG in-place pg_upgrade to 19, restore drill before and after"]
  C --> F["Barman Cloud plugin proven on 19 in E31"]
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

| Item           | Design                                                                                                                                                                                                                                                                                   |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Kafka          | Prod: three KRaft brokers in combined mode, one per node, RF 3, min ISR 2, 20 GB each; test: one broker, RF 1. Official JVM image by digest, heap 512 MB, read-only rootfs, internal listeners only                                                                                      |
| Security       | SASL SCRAM-SHA-512 over TLS (certificates from the cert-manager CA `kafka-ca`), `StandardAuthorizer` with default deny, one admin superuser                                                                                                                                              |
| Provisioning   | `kafka-provision` Job per service, Argo CD hook before workloads, idempotent, never deletes, enforces the service prefix on the topics and users it creates (a consumer ACL on a foreign topic needs an entry in `platform/kafka-grants.yaml`, read from ConfigMap `kafka/kafka-grants`) |
| Conventions    | Topic `<producer-context>.<stream>.v<major>`; key = aggregate id; retry and DLQ `<topic>.retry` and `.dlq`; one envelope JSON schema in `contracts/event-envelope/`; UUID v7 event ids; additive changes (N and N-1)                                                                     |
| Outbox         | Required for topics with stateful or authoritative consumers (`user.events.v1`, `iam.*`); lives in the shared PHP transport (E13) and the Rust template (E12); the gateway already has a fenced outbox                                                                                   |
| Shared clients | PHP: one Messenger Kafka transport (`ext-rdkafka`) in php-service-template. Rust: krafka                                                                                                                                                                                                 |
| DR             | RF 3 plus outbox replay; no volume snapshots; after a site loss `notifications` restarts empty on the rehearsal node; Connect S3 sink off by default; RPO 0 and RTO the broker rejoin time on node loss                                                                                  |
| Valkey         | `valkey` standalone with Sentinel (prefixes `us:`, `cs:`, `rl:`, one ACL user per service) and `valkey-history` (1-shard cluster mode, prefix `nh:`, scripted promotion), each with a replica in prod (decided 2026-12-12); `maxmemory` about 100 MB each                                |

## Ingress, DNS and TLS (E3, E26, E38)

```mermaid
flowchart LR
  C["Client"] --> CF["Cloudflare Free: DNS, TLS to users, cache rules, managed and custom rules"]
  CF -- "tunnel, outbound from the cluster" --> CFD["cloudflared x2"]
  CFD --> EDGE["Edge: agentgateway or Traefik, with Coraza"]
  EDGE -- "api.domain: HTTPRoute, client address from CF-Connecting-IP" --> GW["api-gateway-service"]
  EDGE -- "app, apex, www: HTTPRoute" --> SWS["static-web-server pods"]
  EDGE -- "flags.domain: POST /ofrep/v1/evaluate only" --> FF["GO Feature Flag relay"]
  GW --> SVC["user, core, notification services over ClusterIP"]
```

| Host                                   | Path                                                           | TLS                                                                                   | Notes                                                                                                                                                                                                             |
| -------------------------------------- | -------------------------------------------------------------- | ------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `api.<domain>`                         | Cloudflare, tunnel, edge `HTTPRoute` to the gateway ClusterIP  | Ends at Cloudflare; the tunnel to the origin is encrypted                             | The gateway reads the client address only from `CF-Connecting-IP`, with the conditions of ADR-52, open point 1 (amended 2026-12-23; the edge overwrites nothing); TLS passthrough and PROXY v2 stay client switches |
| `app.<domain>`, `<domain>`, `www`      | `HTTPRoute` to static-web-server                               | Ends at Cloudflare                                                                    | Cache rules replace CloudFront (`edge.cdn=cloudflare`); there is no parallel host and no cutover (superseded, greenfield: records point at the tunnel from the first serve, a holding page first)                 |
| `flags.<domain>`                       | `HTTPRoute` to the relay, only `POST /ofrep/v1/evaluate/*`     | Ends at Cloudflare                                                                    | Local rate limit; CORS for app and site origins                                                                                                                                                                   |
| Proxied tunnel shadow and QA hostnames | Proxied records that bypass the cache, tunnel to the same edge | Cloudflare, plus a cert-manager DNS-01 certificate where an origin hostname needs one | The shadow token guard of ADR-38 applies unchanged; responses are `no-store`                                                                                                                                      |
| Platform UIs, kube API                 | Not exposed                                                    | n/a                                                                                   | Cloudflare Access over the tunnel                                                                                                                                                                                 |

Edge decision procedure (spike E26): agentgateway first; Traefik if it fails; Envoy Gateway only if both fail. Criteria: HTTPRoute weights drivable by the Rollouts plugin, trusted `CF-Connecting-IP`, SSE timeouts under the Cloudflare 100-second read limit, local rate limit, conformance level (TLSRoute passthrough and PROXY v2 upstream matter only for client installs). The result is recorded as an ADR.

DNS and failure behaviour: Cloudflare DNS answers with its proxy addresses, so a dead node does not change any record; the two cloudflared replicas run on different nodes and the tunnel reconnects on its own. A DNS change is needed only for the site loss (switch to the rehearsal tunnel, FR-112). Better Stack and k6 probes are the external checks. `edge.cdn=cloudflare` (on in VilnaCRM prod, `none` on-prem) holds the cache rules of the static hosts and does not cache `api.<domain>`.

Edge protection (ADR-27, amended): every HTTP host passes the Coraza WAF with the OWASP Core Rule Set in blocking mode, a per-IP rate limit at least as strict as 10000 requests per 5 minutes keyed on `CF-Connecting-IP`, and a GeoIP country block list that keeps the RU block; Cloudflare Free managed and custom rules are an additional layer. Port 80 is not exposed. TLS to users is 1.2 or higher. WAF and block logs go to the log store and the archive (ADR-29). Because Cloudflare terminates TLS for the `api` host too, the edge can now inspect it, so the earlier known limit (no WAF on a passthrough host) is closed. Spike E26 checks that the chosen edge can load Coraza; if it cannot, a Coraza proxy in front of the static hosts is the fallback.

Hot path: Cloudflare is a proxy in front of every host, so the gateway ADR 0028 invariant "no proxy on the hot path" is amended (E16): the gateway reads the client address only from `CF-Connecting-IP`, with the conditions of ADR-52, open point 1 (amended 2026-12-23; the edge overwrites nothing), and the gateway sends SSE heartbeats shorter than 100 seconds.

## Secrets (E4, E1)

| Kind                            | Location                                                                                                                                                                                                                                     | Created by                                             |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Application secrets             | SealedSecret in `deploy/chart/sealed/<env>/`, packaged in the OCI chart                                                                                                                                                                      | Maintainer with `kubeseal`; agents never see plaintext |
| Database role passwords         | SealedSecret in `platform/addons/databases/sealed/<env>/`; replicated to the owning namespace                                                                                                                                                | Maintainer                                             |
| Kafka credentials               | `kafka-admin` in `kafka`; per-service password sealed twice by one helper (service namespace and `kafka`); CA from cert-manager                                                                                                              | Maintainer                                             |
| Database superuser              | CloudNativePG-generated Secrets in `databases`, never copied                                                                                                                                                                                 | CloudNativePG                                          |
| R2 keys (backup, restore drill) | SealedSecret in `databases`; created outside Pulumi state                                                                                                                                                                                    | Maintainer                                             |
| Flag relay GitHub token         | SealedSecret in `flags` (read-only)                                                                                                                                                                                                          | Maintainer                                             |
| CI configuration                | GitHub environment secrets of bootstrap-infrastructure (`infra-main` with a required reviewer, `infra-rehearsal`): the root credentials minted by a human and the scoped tokens minted by the pipeline; the AWS Secrets Manager path is void | bootstrap                                              |
| Sealing key                     | One fixed key per cluster with strict scope, `--key-renew-period=0`; offline (the owner as the only custodian, decided 2026-12-27) and as an encrypted Pulumi secret; installed at first boot (decided 2026-12-12, OQ-HOST-1)                                                  | Maintainer, once per environment                       |

Local development uses plain Secrets labelled `vilna.io/dev-secret: "true"`. A ValidatingAdmissionPolicy rejects Secrets with data created by the Argo CD application controller from a service repository in test and prod; Secrets created by Sealed Secrets, CloudNativePG, cert-manager, kubernetes-replicator and the Argo CD repository credentials are excluded by service-account match. Rotation of the sealing key is a manual runbook (add a new key, re-seal every SealedSecret, remove the old key).

## Observability and Feature Flags (E9, E28)

| Signal or function         | Design                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Metrics                    | VictoriaMetrics single node and vmagent; services expose `/metrics` or push OTLP; standard recording rules `service:http_error_ratio:rate5m`, `service:http_server_request_duration_seconds:p95_5m`, `service:container_restarts:increase15m` evaluated by vmalert; retention 7 d prod and 3 d test; 10 GB prod volume                                                                                                                     |
| Logs                       | JSON on stdout, Vector DaemonSet to VictoriaLogs; hot retention 3 d prod and 2 d test, with the archive of ADR-29 keeping 365 d (access and WAF) and 400 d (audit); k3s and system logs included; nobody pushes to VictoriaLogs but the collector: the gateway writes its access log to stdout and only `iam-control` reads the store (owner, 2026-12-26)                                                                                                                                                                                      |
| Traces                     | Deferred; W3C trace context propagated and trace id in log lines                                                                                                                                                                                                                                                                                                                                                                           |
| Alerts                     | `PrometheusRule` in service charts converted by the VictoriaMetrics operator; Alertmanager groups; alert-bridge opens a GitHub issue with the query result and a log excerpt                                                                                                                                                                                                                                                               |
| Cloudflare events          | Cloudflare notifications by email; no AWS or EventBridge path exists; the SNS ingest stays deferred                                                                                                                                                                                                                                                                                                                                        |
| Analysis                   | AnalysisTemplates `error-rate`, `latency-p95`, `restarts` via the Rollouts Prometheus provider against VictoriaMetrics; minimum traffic required; no data is Inconclusive; the metric provider plugin `github-verify` dispatches the GitHub suites (ADR-37) and the in-cluster smoke uses the Job provider                                                                                                                                 |
| Probes                     | Better Stack uptime checks (free tier) and k6 CronJob probes (prod), synthetic k6 load Jobs (test, off peak), website uptime check kept out of cluster; CPU steal and disk latency alerts from vmalert                                                                                                                                                                                                                                     |
| Archive                    | Vector ships edge access, WAF, gateway access-decision, k3s API audit and auth audit logs to R2 buckets with bucket lock (365 d and 400 d); see ADR-29                                                                                                                                                                                                                                                                                     |
| Notifications              | Alertmanager and Argo CD Notifications post to Slack; GitHub issues stay the durable record (ADR-30)                                                                                                                                                                                                                                                                                                                                       |
| Humans                     | `vmui` and the VictoriaLogs UI over Cloudflare Access; Perses dashboards as code (required, ADR-31)                                                                                                                                                                                                                                                                                                                                        |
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
    __main__.py, infra/            retired and removed (#898)
    github-ci-bootstrap/           retired and removed (S39.8)
    governance/                    retired and removed (#898)
    seed/                          retired and removed (#898)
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
  Tiltfile                         local cluster, includes deploy/Tiltfile of each checkout
  local/
    k3d/cluster.yaml
    services.yaml                  services with their sibling checkouts
    platform/                      slim values, merged into the snapshot that Argo CD reads
    cluster/                       git server; applied by the script
    api/                           stand-in for the gateway until its image is published
  .github/workflows/
    service-publish.yml  service-ci.yml  service-promote.yml  service-rollback.yml
    service-install.yml  local-cluster.yml
    library-chart.yml  platform-ci.yml  contabo-*.yml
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
    Tiltfile                        fragment, included by the root Tiltfile
  .github/workflows/
    ci.yml  publish.yml  promote.yml
```

ui-toolkit and the two templates are never discovered (no topic, no chart path). `.templatesyncignore` covers `deploy/chart/values-*.yaml`, `release.yaml` and `sealed/` (R11).

## Argo CD Discovery and Promotion (E8, §4.3, §4.4)

Discovery: each cluster runs its own Argo CD in core mode. `platform/applicationsets/services.yaml` is a matrix of an SCM Provider generator (read-only GitHub App) and a git files generator reading `deploy/chart/release.yaml` at `main` in test and `deploy/prod` in prod. For each match it creates Application `<service>-<env>` with one source, the OCI chart at the version and digest in `release.yaml`, and annotates it with `vilna.io/source-sha` and `vilna.io/artifact-digest`, both taken from the deployed `release.yaml` and not from the branch head. The allow-list is `platform/projects`; the repository topic `vilnacrm-deployable` is a convenience only.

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
  T-->>Main: commit status deploy/test on the source SHA of the deployed release.yaml (digest in the description)
  CI->>CI: promote.yml: newest release commit whose source SHA and digest have deploy/test success, soak elapsed, e2e green, no hold, no failure status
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

## Data and State in a Greenfield Build (§6, §7, E3, E11, E39)

Superseded (greenfield, ADR-47): the migration, import, freeze, comparison, soak and teardown steps of the earlier design. The AWS accounts are empty since 2026-12-11, so there is nothing to migrate, import, compare, freeze, roll back to or tear down. The owner decided on 2026-12-12 that there is no production data to restore, so every database starts empty.

Rule for every step: create from code in the one pipeline of ADR-48; a second run shows zero changes; state that matters has a second copy and a drilled restore; a human approves the first apply because Contabo creates paid monthly contracts.

| Item                                                | Earlier design                                 | Greenfield disposition                                                                                                                                                                                                         |
| --------------------------------------------------- | ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Route53 zones and records                           | Copy to Cloudflare with a zero-diff comparison | Superseded. Cloudflare zones and records are created by the pipeline; the owner moves the name servers by hand (H4)                                                                                                            |
| CloudFront, ACM, WAF, site buckets                  | Frozen Terraform stack for 14 days             | Superseded. Nothing exists; Cloudflare caching replaces it                                                                                                                                                                     |
| IAM users, groups, roles                            | Access inventory, rebuild, `state rm`          | Superseded. No principal exists                                                                                                                                                                                                |
| `ci-cd-iam` stacks, GitHub secrets                  | Deleted                                        | Superseded. Secrets and variables are written by the pipeline                                                                                                                                                                  |
| Terraform state buckets and lock table              | Copy to a locked bucket, delete last           | Superseded. None exists                                                                                                                                                                                                        |
| user-service-infrastructure stack, SES and DKIM     | Export, `state delete`, import                 | Superseded. Mail relay with DNS records made by the pipeline (ADR-50)                                                                                                                                                          |
| DocumentDB, RDS, SQS, ElastiCache                   | Dump and restore in a write freeze             | Superseded. Databases start empty in `pg`                                                                                                                                                                                      |
| core-service store                                  | Export and import if found                     | Not needed (owner decision of 2026-12-12)                                                                                                                                                                                      |
| Application secrets                                 | A1-false: copied byte-for-byte                 | Generated once and sealed                                                                                                                                                                                                      |
| bootstrap alert queue, runner ECR, user-service ECR | Deleted after interim paths                    | Superseded. None exists; GHCR and alert-bridge only                                                                                                                                                                            |
| IaC state of the projects                           | Existing S3 backend with KMS (gone)            | Replaced. Pulumi Cloud Free under the owner's personal account, with an age-encrypted scheduled stack export (`--show-secrets`) to the R2 bucket `pulumi-state-backup` and a monthly import drill into a file backend (ADR-49) |
| Sealing key                                         | Offline and a KMS-encrypted secret             | Offline, a Pulumi secret and an age-encrypted escrow copy in R2                                                                                                                                                                |

## First Serve and Rollback (§7, E3, E11, E39)

Superseded (greenfield, ADR-47): the parallel run, the traffic shift from CloudFront, the 14-day soak against old stacks and the human teardown of old stacks.

```mermaid
flowchart LR
  A["Empty accounts, human steps done"] --> B["One pipeline run"]
  B --> C["First serve: holding page, APIs, sites"]
  C --> D{"Rollback trigger?"}
  D -- yes --> R["Rollouts abort, ref reset, Git revert, flag to 0"]
  R --> C
  D -- "no, 7-day window" --> E["Phase exit, archive legacy repos"]
```

| Unit                              | First serve                                                                     | Shift mechanism                                                                                                  |
| --------------------------------- | ------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Platform and holding page         | End of P1, through the tunnel                                                   | None; records exist from the first run                                                                           |
| Gateway, user, core, notification | P2 and P3, zero users while promotion is rehearsed                              | Caller-side flag ladder; Rollouts canary; no step above 5 percent before the signed availability record (ADR-33) |
| website, then crm                 | P2 for the website (M-WEB), P4 for crm, replacing the holding page by promotion | No record change; the promotion path, the S36.9 edge protections and the parity stories gate it                  |

Rollback means rolling back within Kubernetes and Git: a Rollouts abort, a ref reset, a Git revert of the infrastructure code, a flag to 0, or a rebuild from code plus R2 backups (RTO 4 hours, S39.13). There is no AWS fallback (R64).

Automatic rollback triggers: 5xx above max(0.5 %, 2 times baseline) over 5 min; p95 above 1.5 times baseline over 10 min; any restart in 15 min for the new revision; any SLO burn-rate alert; two failed synthetic probes; Kafka lag above threshold for 10 min. No data is Inconclusive and never promotes.

Close-out (human only, GitHub side): disable the legacy workflows, remove stale AWS secrets and variables, close issues, archive the five legacy repositories. No stack, store or state backend is destroyed, because none exists.

## Architecture Decision Records

Each record has status Accepted (decided by the product owner on 2026-12-05, approved in v1.0 of the strategy, or decided on 2026-12-12 for ADR-41 to ADR-46; the choices inside those records that were open questions are recorded as decided on 2026-12-12 with the recommended option, under the product owner's standing rule). Where a P0 spike chooses between named options, the decision is the ordered preference and the spike records the result.

### ADR-1 k3s on plain EC2 in both environments, no EKS (superseded)

- Status: Superseded on 2026-12-12 by ADR-41 and ADR-42 (original: Accepted).
- Context: the $300 budget cannot carry an EKS control plane, NAT gateway and load balancers (§1.2, §10.2).
- Decision: k3s in test (one Spot instance) and prod (two on-demand Graviton instances, one server and one agent), pinned and upgraded from git.
- Consequences: Kubernetes operations are ours (R15, R16); fixed capacity; RTO 5 to 15 minutes on unclean node loss; no cluster autoscaling by default.
- Rejected: EKS with a managed node group and Karpenter (cost); t4g for prod (30 % baseline per vCPU, surplus billed); a rehearsal cluster (rehearse on prod before users exist).

### ADR-2 One CloudNativePG cluster with PostgreSQL 19 for every service

- Status: Accepted.
- Context: both PHP services and the gateway need relational storage; MongoDB is SSPL; the budget limits memory (§3.2, §3.13).
- Decision: one cluster `pg` per environment, one instance, one database and login per service, `CONNECT` revoked from `PUBLIC`. Amended on 2026-12-26 (decision of the product owner, `docs/backend-launch.md`): a service may have two logins, one that owns the schema and runs the migration and one for the running service. The gateway has `iam_owner` and `iam_runtime`, so the service cannot change its own audit tables; `gateway` stays the name of the database.
- Consequences: a single instance outage affects every service (R37); isolation depends on roles; replicas and separate clusters are the scale-out path.
- Rejected: TiDB (size, MySQL protocol, cost), MongoDB and Percona (SSPL), FerretDB with the DocumentDB extension (extra layer), Citus from day one (memory, upgrades), YugabyteDB (three nodes), ScyllaDB, Couchbase, ArangoDB, SurrealDB (licences), Valkey as primary store (RAM-bound, no constraints).

### ADR-3 Barman through the CNPG-I plugin (before the spike: pgBackRest)

- Status: Accepted, with spike E31 deciding between the two. Amended on 2026-12-12 by ADR-44: the store is Cloudflare R2. Spike result of 2026-12-24: the pgBackRest plugin refuses PostgreSQL 19.0, Barman passes; the add-on uses Barman, and the owner accepted that on 2026-12-27 ([decision](owner-decisions.md#backups-of-the-databases), `specs/issue-328-databases-spike/spike-record.md`).
- Context: backups are the last line of defence; language policy prefers Go or Rust; the plugin is experimental (R35).
- Decision: the official Barman Cloud plugin with continuous WAL and daily base backups to R2. The first decision was pgBackRest (C, MIT), with Barman if E31 fails; it failed.
- Consequences: Barman is Python, a recorded exception of the language policy.
- Rejected: in-tree `barmanObjectStore` (deprecated), WAL-G (no CNPG-I plugin; writing one is not planned).

### ADR-4 PgBouncer transaction mode for PHP services, direct session mode for the gateway

- Status: Accepted.
- Context: PHP services open many short connections; the gateway uses advisory locks, `LISTEN` and `NOTIFY` and session state (§3.2).
- Decision: CNPG Pooler in transaction mode for `users` and `core`; the gateway connects to the instance directly.
- Consequences: PHP services must avoid session state; connection counts on the instance must be sized (research G-7).
- Rejected: one pooler for all (breaks the gateway); PgDog now (AGPL, later option).

### ADR-5 Edge: agentgateway first, Traefik fallback, Envoy Gateway last

- Status: Accepted as an ordered preference; spike E26 records the result. Amended on 2026-12-12 by ADR-43: the default edge is a ClusterIP edge behind cloudflared; the ServiceLB, TLS passthrough and PROXY v2 decision below is superseded text and stays a client switch.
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
- Consequences: a Sentinel-aware Valkey DSN (a client configuration change) for the PHP services and the gateway, no refactor; a split is a values change if interference appears.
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

- Status: Accepted. Amended on 2026-12-12 by ADR-42: one fixed key per cluster with strict scope.
- Context: a rebuilt cluster must unseal existing secrets; key-backup jobs add moving parts (§3.7).
- Decision: one key per environment, auto-renew off, offline (the owner as the only custodian, decided 2026-12-27), as a Pulumi secret of the stack config and as an age-encrypted escrow copy in a locked R2 bucket (ADR-48, replacing Secrets Manager), installed at first boot.
- Consequences: rotation is a manual procedure; loss or leak is a high-impact risk (R12).
- Rejected: controller-generated rotating keys with a backup CronJob.

### ADR-13 VictoriaMetrics, VictoriaLogs and Vector with short retention

- Status: Accepted. Amended on 2026-12-12: the archive moves to R2 with bucket lock (ADR-29, ADR-44).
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

- Status: Accepted (decision D2); amended on 2026-12-07 by ADR-27, on 2026-12-12
  by ADR-43 and the same day by ADR-47: the cutover is superseded (greenfield).
  Records point at the tunnel from the first serve. Amended on 2026-12-12 by
  ADR-51: the website is the first service on the cluster (milestone M-WEB), and
  the holding page covers only the time until its first serve.
- Context: product must be self-contained for clients; legacy CloudFront and S3 are tied to Terraform (§5.5, §6).
- Decision (superseded text where it names Route53, CloudFront, an import, a switch or a frozen stack): static-web-server images served at the production hostnames from the first serve; promotion after the canary, the asset check and the parity stories. There is no record switch and no frozen Terraform stack.
- Consequences (superseded text for CloudFront and the legacy rollback): rollback is a Rollouts abort, a ref reset or a Git revert; there is no old distribution to move an alias back to (R29 is closed).
- Rejected: importing CloudFront, ACM and WAF into Pulumi; keeping S3 as the origin for prod.

### ADR-16 Single-AZ, non-HA prod and its recorded trade-offs (superseded)

- Status: Superseded on 2026-12-12 by ADR-45 and ADR-42 (original: Accepted). Prod is HA on three nodes; the single site remains an accepted risk (R54).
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

- Status: Accepted; superseded in part on 2026-12-12 by ADR-46: the nodes are x86-64, the images stay multi-arch.
- Context: Graviton is cheaper; replaces "amd64 everywhere" (D-18 of user-service-infrastructure PR 73) (§3.4).
- Decision: all images multi-arch; every base verified on arm64 in P0.
- Consequences: build time grows; a base without arm64 must be replaced.
- Rejected: amd64-only images.

### ADR-19 Static Route53 records, HTTP-01 and ServiceLB (superseded)

- Status: Superseded on 2026-12-12 by ADR-43 (original: Accepted). No Route53 records, no ServiceLB on Elastic IPs; DNS is Cloudflare and the ingress is the tunnel.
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
- Changed: The owner decided on 2026-12-27 that prod starts on the newest release of 19 without waiting for 19.1: [PostgreSQL 19 in prod](../../docs/databases.md#postgresql-19-in-prod).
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

- Status: Accepted (2026-12-07, decision P-D1). Amends ADR-15 and ADR-19. Amended on 2026-12-12 by ADR-43: Coraza stays; CloudFront is replaced by Cloudflare caching (`edge.cdn`). The host `api` may be public before Coraza blocks, until S36.7 (`specs/issue-356-api-gateway-launch/coraza.md`). Coraza runs as a program of our own behind the ForwardAuth of Traefik, not as a plugin; it lets a request pass when it cannot answer; since ADR-43 it inspects the host `api` too, and the rules of the gateway stay as a second layer (`docs/edge-waf.md`, prepared on 2026-12-29).
- Context: AWS WAF on the CloudFront distributions of crm and website filters traffic today (managed rules, a per-IP limit of 10000 per 5 minutes, a country block, logs). The first plan had none of it. The product owner requires same-or-better capability (NFR-33). On-prem installs must stay possible and OSI-only.
- Decision: the edge runs Coraza (Apache-2.0) with the OWASP Core Rule Set in blocking mode, a per-IP rate limit at least as strict as 10000 per 5 minutes, a GeoIP country block list that keeps the RU block (openly licensed database), TLS 1.2 or higher and WAF and block logs. (Superseded text since 2026-12-12: an HTTP to HTTPS redirect on port 80 beside ACME, and the `api` host passing TLS through so that the edge could not inspect it; Cloudflare sets Always Use HTTPS and the edge inspects every host, ADR-43.) CloudFront in front of website and crm is the Pulumi switch `cloudfront.enabled` (superseded text since 2026-12-12: the switch is `edge.cdn=cloudflare`, ADR-43): on for VilnaCRM prod (Shield Standard, edge cache with stale-if-error, brotli, IPv6, HTTP to HTTPS, the always-free tier only) and off on-prem. AWS WAF is not used on CloudFront.
- Consequences: about 0.35 GB more memory in prod (superseded text: the 16 GB single-node budget is replaced by the three-node memory budget of strategy 3.3); WAF false positives need a tuning period (R41); the alias can belong to only one distribution, so the cutover moves it in one reviewed change and keeps the old distribution as rollback (R43).
- Rejected: AWS WAF on CloudFront (paid and cloud-bound); WAF only on the flags host; no CloudFront (loses cache, Shield and origin-outage cover); importing the old distributions.

### ADR-28 Frontend previews in the test cluster (decision D3 is (b))

- Status: Accepted (2026-12-07, decision P-D2). Amended on 2026-12-12: the previews are `pr-<n>` namespaces in the shared main cluster under the test quota and priority class (FR-86, FR-106); the test node of this record no longer exists.
- Context: crm and website have a clickable per-pull-request preview today (an S3 sandbox with a pull request comment). D3 had recommended no previews, which loses it.
- Decision: an Argo CD ApplicationSet pull-request generator creates a `pr-<n>` namespace in the test cluster for crm and website only. At most 3 run at once, the TTL is 72 hours, the namespace is deleted on close, and a comment carries the URL. Backends do not get previews; every service pull request installs its chart in an ephemeral k3d cluster instead.
- Consequences: about 0.5 GB more memory (superseded text: the "test node" of 6.4 GB and the t4g.large saving option no longer exist; previews count against the test quota of the shared cluster); previews pass through the same edge protection.
- Rejected: no previews; S3 sandboxes (AWS-bound); previews for every service.

### ADR-29 Log archive with Object Lock and short hot retention

- Status: Accepted (2026-12-07, decision P-D3). Amends ADR-13. Amended on 2026-12-12 by ADR-44: the archive buckets are R2 buckets with bucket lock.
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

- Status: Accepted (2026-12-07, decision P-D5); amended on 2026-12-24. Amends the Perses wording of §3.8.
- Context: operators lose the dashboards of the old stacks. Perses was optional and off.
- Decision: Perses (Apache-2.0) is a required add-on. There is one dashboard per service, rendered from the library chart, and dashboards for edge, database, Kafka, cost and platform, all kept as code in git.
- Consequences: a small memory cost inside the budget; UI edits are lost on sync.
- Rejected: Grafana (AGPL); no dashboards.
- Amendment (accepted by the owner on 2026-12-24, S36.19): the add-on `observability` renders the dashboard per service from one template for each entry of its `services`, instead of the library chart. One check can then prove that every metric of a dashboard is collected, and a service chart needs no rights in the namespace `observability`. A service that wants panels of its own waits for a later change.

### ADR-32 Three CD test-gate layers

- Status: Accepted (2026-12-07, decision P-D6).
- Context: the owner found that tests do not run in delivery. The old frontend pipelines ran the e2e, visual, Lighthouse, memlab and k6 suites; the new path ran none.
- Decision: layer 1, `service-publish.yml` runs the declared quality target on the exact commit. Layer 2, a pre-promotion Argo Rollouts analysis in test (amended on 2026-12-08, ADR-37: dispatched to GitHub-hosted runners, with a minimal in-cluster smoke) runs the frontend suites or the backend smoke suite, Schemathesis and k6 smoke, and the org cross-service e2e suite runs too; a red result aborts the Rollout and blocks `deploy/prod` through the required statuses. Layer 3, in prod a read-only post-sync smoke Job and one-per-minute content probes abort the canary and roll back. Nightly frontend full suites run against test. The canary uses probe traffic when real traffic is low and never passes on no data.
- Consequences: releases take longer by the suite time; test needs the synthetic load of S9.9. Since ADR-37 the suite time is GitHub time and the cluster holds only the minimal smoke.
- Rejected: tests only on pull requests; a manual test step.

### ADR-33 Availability trade-offs stay the owner's decision

- Status: Accepted (2026-12-07, decision P-D7). Settled on 2026-12-12 by ADR-45 in favour of HA; the single EU site and the shared cluster remain the owner's recorded trade-offs.
- Context: the original record was a single node, a single PostgreSQL instance and Kafka with RF 1 (superseded by ADR-45: three nodes, a CloudNativePG cluster and Kafka RF 3). The trade-offs that remain are one EU site (a site loss is a restore onto the rehearsal node, RTO in hours) and one shared cluster for test and prod.
- Decision: the remaining trade-offs stay as the owner's budget decision. Cloudflare stale-if-error covers static-site origin outages. RTO and RPO per service are recorded, and the owner signs the record before any flag goes above 5 percent. These rows are the only accepted exceptions of the parity matrix.
- Consequences: the owner must sign; `flags-lint` refuses an unsigned step.
- Rejected: silent acceptance; adding nodes in this budget.

### ADR-34 Immutable second copy of backups

- Status: Accepted (2026-12-07, decision P-D8). Amended on 2026-12-12 by ADR-44: the locked copy is an R2 bucket; a second copy outside Cloudflare is the weekly copy of the R2 backups to the rehearsal node disk (OQ-HOST-2, decided 2026-12-12).
- Context: AWS Backup with Vault Lock gave an immutable copy. The plan had backups in a bucket that the same keys could delete.
- Decision: an S3 bucket with Object Lock in compliance mode for 30 days holds a copy of the database backups and the k3s etcd snapshots. A restore drill uses that copy.
- Consequences: a small S3 cost; the copy cannot be deleted for 30 days even by an administrator.
- Rejected: AWS Backup (cloud-bound); versioning only.

### ADR-35 Stateful prune safety

- Status: Accepted (2026-12-07, decision P-D9).
- Context: removing a database manifest from git could prune the volumes. The old Pulumi guardrails protected stateful resources.
- Decision: stateful resources carry `argocd.argoproj.io/sync-options: Prune=false,Delete=false`. An admission policy denies deleting them unless they carry an approval label. A CI check fails a pull request that removes them without the `approved-config-change` label.
- Consequences: removing a stateful resource always needs a human step.
- Rejected: relying on review only.

### ADR-36 Account baseline as code, and decision D1 is (a)

- Status: Superseded in part on 2026-12-12 (greenfield, ADR-47, ADR-49): no AWS account is used, so the AWS baseline (CloudTrail, GuardDuty, Config, Security Hub, Budgets) and decision D1 (a) are void. The baseline of the Contabo, Cloudflare and GitHub accounts stays (FR-87). Original: Accepted (2026-12-07, decision P-D10), amended on 2026-12-12 by ADR-41:
- Context: the AWS account has CloudTrail, GuardDuty, Config, Security Hub and Budgets, and four CloudTrail-based alerts. The plan said only "the existing security baseline".
- Decision (superseded in part, greenfield, ADR-47: no AWS account baseline exists any more; the alerts below move to the cluster and Cloudflare): D1 is decided as (a). A story keeps the baseline as code and verifies it (CloudTrail, GuardDuty with EC2 runtime monitoring, Config, Security Hub, Budgets).
  Superseded (greenfield, ADR-47): the four AWS alerts and their EventBridge and SNS path no longer exist; provider events go by email and the Better Stack webhook (FR-51). An out-of-cluster watchdog and SSO with MFA complete the baseline.
- Consequences (superseded, greenfield, ADR-47: no AWS account is used): about $12 a month more for GuardDuty runtime monitoring (to be verified in P0); the ledger stays under the $125 cap (superseded text: the $300 figure is replaced by the hosting round and the baseline is reduced, see the status).
- Rejected: dropping the baseline; CloudWatch Logs.

### ADR-37 GitHub-first verification and the dispatch analysis

- Status: Accepted (2026-12-08, decision PR-3). Amends ADR-32.
- Context: principle P1 asks to run as much as possible on GitHub CI. The Chromium-based suites cost up to 2 GB of node memory in cluster Jobs, and the repositories already hold their suites as GitHub workflows. The Argo Rollouts Job provider returns only Successful or Failed, and its errors count against `consecutiveErrorLimit` and then fail the analysis, so a GitHub outage would abort releases by mistake instead of pausing them.
- Decision: every suite runs in the reusable workflow `deployed-verify.yml` on GitHub-hosted runners (profile `test` or `prod`). A Rollouts metric provider plugin `github-verify` dispatches a thin `workflow_dispatch` caller in the service repository (pinned by SHA to the reusable workflow, with a correlation id echoed in `run-name`) with the installation token of the dispatch-only App `vilna-dispatch`, finds the run again by the correlation id and returns Running while the run is in progress, Successful, Failed (failure, cancelled, timed_out or a missed deadline) or Inconclusive (GitHub unreachable, dispatch refused, a poll error) with `inconclusiveLimit: 0`, so the Rollout pauses; `consecutiveErrorLimit` is set explicitly and the plugin maps GitHub errors to Inconclusive itself. An alert fires after 15 minutes of pause, and a small CronJob with RBAC limited to Rollouts aborts a Rollout whose Inconclusive pause is older than 60 minutes while the stable revision keeps serving; it never promotes. Only the k6 smoke runs on GitHub; stress and spike run as an in-cluster k6 Job in test only, outside the shadow step. The key of the S0.2 org App never enters the cluster. `actions:write` cannot restrict which workflow is dispatched, so `promote.yml`, `service-rollback.yml` and `flag-kill.yml` start with a `github.triggering_actor` allowlist guard and run in protected environments. A minimal in-cluster smoke (content check and headers) stays on the Job provider and is required in addition. If the capability check (S37.1) shows that the plugin interface is not usable, a Job that publishes a three-valued result to a metric is the fallback. Pull-request and nightly suites run on GitHub. Runner minutes are a separate ledger line (NFR-38).
- Consequences: releases depend on GitHub for the suite result (R47); runner minutes cost money (R48); GitHub-hosted runners share cloud IP ranges, so edge exemptions are by token and never by address; harnesses inject the test headers only into the hosts of the service under test and the relay (the org's own flags host); the environment `deployed-verify` of each caller repository holds the verify token, written by the rotation workflow.
- Rejected: the Job provider alone (it cannot pause); suites only in the cluster (memory and the browser attack surface); self-hosted runners in the cluster; promotion on Inconclusive.

### ADR-38 Shadow canary, shadow token and the capability check

- Status: Accepted (2026-12-08, decision PR-4). Amends ADR-26. Amended on 2026-12-12 by ADR-43: Cloudflare ends TLS, so the edge can match headers on the `api` host too; the gateway token guard stays.
- Context: principle P2 asks that Argo CD and Rollouts run the end-to-end suites against the real test and prod pods in shadow during canaries. A route match compares a literal held in the Rollout spec, so a secret token can never be the matched value. The `api` host passed TLS through and the edge could not match a header there (ADR-27; superseded text since 2026-12-12, Cloudflare ends TLS).
- Decision: every canary runs `setCanaryScale {replicas: 1}`, `setHeaderRoute` (the route declared in `trafficRouting.managedRoutes`) matching the presence of `x-vilna-shadow`, the `github-verify` analysis through the public edge, then `setCanaryScale {matchTrafficWeight: true}` (an explicit scale persists into later steps), `setWeight` 5, 25 and 50 each with metric analysis and the smoke, then 100. Gateway API filters and authentication run after the route is matched, and the forward-auth step of the edge candidates (ADR-5) runs after router selection, so an internal header set there cannot select the route. The default is therefore: an ext-auth guard attached to the managed HTTPRoute answers 403 for an invalid or missing-valid token and removes the token header before forwarding a valid request (on Traefik, ForwardAuth cannot delete a header, so a Headers middleware is chained after it); the guard must be present on the rule the plugin creates and survive an Argo CD sync, and S37.1 records how it attaches (an `ExtensionRef` filter on each rule on Traefik, so the plugin copies the rule's filters; `sectionName` targeting on agentgateway); the stable rule strips a stray `x-vilna-shadow` with a plain RequestHeaderModifier and never with ext-auth, so an ext-auth outage cannot take down user traffic; the guard validates against the Secret with two accepted values (a Coraza rule cannot set headers and would put the token into a manifest, so it is not used). Pre-route validation that sets `x-vilna-shadow-verified: 1`, which a route then matches, is a capability check of S37.1 with this default as the recorded fallback; S37.1 records which mechanism is used. On the edge-routed hosts (crm, website) the edge validates; behind the `api` host the api-gateway-service validates. Tokens are per holder (verification workflow, `qa-agents`) and per class (`shadow` routes to the canary through `x-vilna-shadow`; `synthetic` is validated separately through `x-vilna-synthetic` and grants only the SLO exclusion and the rate-limit allowlist), each accepted, rotated (at least every 30 days, a 24-hour two-value overlap, the protected environment `shadow-token-rotation` in bootstrap-infrastructure) and revoked on its own; rotating a token changes no Rollout spec. The Argo CD Application sets `ignoreDifferences` on the managed HTTPRoute rules and `RespectIgnoreDifferences=true`, so self-heal does not undo the route. Shadow traffic to a frontend behind Cloudflare (P-D1, ADR-43) uses a proxied tunnel shadow hostname or a Cloudflare cache rule that bypasses the cache (or keys it) on the `x-vilna-shadow` header, and every shadow response carries `Cache-Control: no-store`. The `api` host gets the host `shadow-api.<domain>` for the gateway's own canary, and the gateway validates the token and routes shadow requests for the services behind it. The capability check (S37.1) records every plugin feature; the fallback is a static `HTTPRoute` that matches the presence of `x-vilna-shadow` with the same guard (S37.7). A prod shadow or canary failure follows FR-47: abort to the stable ReplicaSet, `service-rollback.yml` semantics reset `deploy/prod`, `deploy/prod=failure` on the commit and a `hold-prod` issue; in test the abort sets `deploy/test=failure` only. Mirroring stays rejected for services; optional GET-only mirroring for static frontends (S37.9) is a capability check.
- Consequences: one extra canary pod and one extra analysis per release; a new host and certificate (S37.8); the token must be kept out of every artifact (leak search over logs, metrics, traces, HAR files and issues).
- Rejected: a Coraza rule as the validator; a forward-auth header as the route selector; the token as the matched literal (a rotation would change the spec and the token would sit in git); mirroring of services (duplicate writes and Kafka events); exemptions by address.

### ADR-39 Experiments, kill within 2 minutes and the forced variant

- Status: Accepted (2026-12-08, decision PR-4). Amends ADR-14.
- Context: principle P3 asks for A/B tests with rollback. The flag product has no experiment analysis, and the relay neither maps request headers into the evaluation context nor checks tokens.
- Decision: an experiment flag carries an `experiment` block (id, hypothesis, owner, primary metric, guardrails, variants, start, maximum duration, minimum sample, kill rule) checked by `flags-lint`. Evaluations are exported as events to `flags.evaluations.v1`; an A/B analysis job (a fixed-horizon test, OQ-ABSTATS) publishes the result and opens an issue; an experiment past its maximum duration is killed through the same path (kill shape, not disabled). `flag-kill.yml` (dispatch inputs: experiment key, environment, reason) opens and merges the kill PR through the App, which puts the experiment into the kill shape (default = control variant; every non-control percentage = 0; every targeting rule that serves a non-control variation set to control, except an explicitly named forced-variant QA rule that exists in test only; every `scheduledRollout` or `progressiveRollout` step of that flag removed) (a disabled flag would serve the code default, and a default alone leaves the percentage, rule and rollout allocation in force); the relay polls at most every 30 seconds and there is no separate refresh, so the flag serves control within 2 minutes; a drill of 10 dispatches proves it (R26 is bounded). The metadata of an experiment includes the control variant and a maximum duration from which the end date is derived. The SDK hashes the targeting key in the evaluation context, and `forced` is a field of the evaluation context. `experiments.json` lists the experiments. The forced-variant header `x-vilna-variant: <experiment>=<variant>` is validated by the gateway in front of the relay (stripped without a valid token) and mapped into the evaluation context by a relay extension or a targeting rule; the fallback is per-variant targeting on a `qa-agents` session key in test only (OQ-VARIANT). **Dropped by the owner on 2026-12-27 (S37.14):** version-level A/B for frontends is a canary header route keyed on a bucketing cookie (`vilna_ab_bucket`, assigned by the edge or the site) with an analysis that compares stable against canary; the analysis compares the stable and the canary revision by the `pod-template-hash` labels of their pods, no Experiment step is used, and a Cloudflare cache rule keys on `vilna_ab_bucket` for HTML or bypasses the cache for HTML; the capability check covers the cookie match.
- Consequences: the exporter adds events to Kafka; forced evaluations are marked and excluded from the analysis.
- Rejected: an external experimentation product; a kill by direct write to `prod.yaml`; a header trusted without a token.

### ADR-40 QA-agent hooks, synthetic traffic and findings

- Status: Accepted (2026-12-08, decision PR-4).
- Context: principle P4 asks that QA agents test test and prod in shadow, disable an experiment, open an issue and fix it. The logic of the agents belongs to the team-lead plugin and is out of scope; the infrastructure provides hooks only.
- Decision: a GitHub environment `qa-agents` in the hooks repository `qa-hooks` holds only the QA tokens and synthetic account slots, and a QA-agent App is installed only on `qa-hooks`, with contents read only (no contents write) and actions write, `main` protected by a ruleset. The hook workflows run in the environment `hook-relay` (deployment branch `main` only, so a dispatch on another ref gets no secrets), which holds the key of a separate App `vilna-hook-relay` (actions write and issues write; revocable on its own, so the cluster's `vilna-dispatch` is untouched); they act as `vilna-hook-relay`, whose bot is on the guard allowlists of `flag-kill.yml` and `qa-finding.yml` and which opens the issues of `qa-finding.yml` on the allow-listed target repositories. `flag-kill.yml` runs in bootstrap-infrastructure, where the org App key lives (a reusable workflow called from another repository cannot read that repository's environment secrets). No org App key is in `qa-hooks` or in the cluster. Every `workflow_dispatch` workflow in the repositories where an App is installed (including `release-pr.yml`) has a `triggering_actor` guard or loses the trigger; workflow-disable and run-deletion events of the org audit log alert; hook inputs pass only through `env:`, are schema-validated and never interpolated into `run:`. Agents may dispatch the hook workflows for `qa-finding.yml` and `flag-kill.yml` (which act through allow-listed paths), read, and force variants; `deployed-verify.yml` is dispatched by the verify plugin through the dispatch-only App. They never hold the right to dispatch `promote.yml` or `service-rollback.yml` or to push `deploy/prod`; the guards of S37.2 make a refused dispatch a workflow that refuses and does nothing. Traffic that carries `x-vilna-synthetic: <synthetic token>` with a valid synthetic token (validated separately from the shadow token on a presence-matched route on the stable path that carries the guard and no rate limit) is excluded from user metrics, experiment analysis and guardrails (the edge sets the label, and the series stay visible under `synthetic="qa-agent"`) and is allow-listed by token in the rate limit and the IP-reputation block, never by address; WAF rules still apply. Synthetic traffic without the shadow header reaches the stable revision. For pages, the first-party cookie `vilna_synthetic=qa-agent` set by the test harness makes the site load no analytics and tag Sentry; the edge never exempts on the cookie alone. Prod is read-only for agents apart from synthetic tenants; each service marks its synthetic tenants and a test refuses a marked write on a non-synthetic tenant. `qa-finding.yml` opens one issue per finding with labels, evidence links and a dedup fingerprint (area, route, check, release); a repeat updates the open issue.
- Consequences: each service repository adopts the hooks in its own bundle (section 10.5 of the strategy); a mislabelled tenant is a risk (R49).
- Rejected: agents with promote or rollback rights; allow-listing runner addresses; counting synthetic errors in the error budget.

### ADR-41 Host on Contabo within $125 a month including VAT

- Status: Accepted (2026-12-12, decision of the product owner). Supersedes ADR-1.
- Context: the budget is now $125 a month including VAT for the whole infrastructure, replacing the $300 AWS budget (§10.2, §10.6). Three Contabo Cloud VPS 8 NVMe nodes and a fourth in a second region cost about $78 to $97 with Cloudflare R2 and no AWS line.
- Decision: k3s on Contabo VPS (x86-64) in place of EC2; Pulumi (Python) stays the only IaC, with the Contabo provider through the Terraform bridge (exact pin, 0.1.44), `pulumi_cloudflare` and GitHub; servers start on a monthly term and move to 12 months only after the first-week acceptance tests (FR-110).
- Consequences: Contabo has no block volumes, no load balancer, no CCM or CSI and no placement API; the provider panics on an empty firewall CIDR, ignores `product_id` changes, returns 422 on destroy and cannot reverse a cancellation (R53, R58, R59); a currency risk (R60); the AWS EC2, EBS, Elastic IP, DLM, Spot and SSM design is gone and R17, R18 are superseded.
- Rejected: staying on AWS (cost); OVH VPS, Netcup, Hetzner, Better Stack Cloud and GCP (compared in `research.md`); EKS or a managed database (cost).

### ADR-42 One shared cluster for test and prod, and a rehearsal node

- Status: Accepted (2026-12-12, decision of the product owner; the namespace naming and the sealing key scope were decided with the recommended option on 2026-12-12). Supersedes ADR-16 in part; amends ADR-12.
- Context: three nodes at this budget cannot carry two clusters; cluster-wide changes still need a rehearsal.
- Decision: one k3s cluster on three servers (embedded etcd, all schedulable) with test and prod as namespaces, isolated by ResourceQuota, LimitRange, a lower PriorityClass for test, a default-deny NetworkPolicy and off-peak load tests; Flannel `wireguard-native` over the public IPs; a fourth node in a second region runs a one-node cluster that takes upgrades first, restores the latest backup weekly and is the warm standby.
- Consequences: a bad test change can hurt prod (R57), so isolation is tested in CI and in the acceptance tests; the same-host placement risk is accepted (R53); the rehearsal node carries no user traffic.
- Rejected: separate test and prod clusters (cost); a rehearsal on prod only (no safe place for upgrades); Contabo private networking (cost).

### ADR-43 Cloudflare Free in front, Tunnel as the only ingress, Cloudflare caching

- Status: Accepted (2026-12-12, decision of the product owner; Cloudflare Access for admin access was decided on 2026-12-12 with the recommended option). Supersedes ADR-19; amends ADR-5, ADR-15, ADR-27, ADR-33 and ADR-38. Amended on 2026-12-23 by ADR-52, open point 1: the edge overwrites no client-address header; the gateway reads `CF-Connecting-IP`.
- Context: no inbound public port may serve an application; CloudFront, Route53, ACM, Elastic IPs and AWS WAF are gone.
- Decision: DNS moves to Cloudflare; cloudflared (Go, Apache-2.0) runs with 2 replicas and connects outbound; TLS to users ends at Cloudflare; Cloudflare cache rules replace CloudFront through the values switch `edge.cdn` (`cloudfront.enabled` is retired); Coraza and the edge stay in the cluster; cert-manager uses DNS-01 with the Cloudflare solver for origin hostnames; NetworkPolicies admit the edge only from the `cloudflared` namespace and the gateway only from the `edge` namespace. The edge overwrites no client-address header. The gateway may read `CF-Connecting-IP`, and only once all conditions of ADR-52, open point 1, hold.
- Consequences: Cloudflare is a proxy on the hot path, so the gateway ADR 0028 invariant "no proxy on the hot path" and TLS passthrough with PROXY v2 are replaced (they stay client switches); SSE heartbeats stay under the 100-second read timeout; one vendor holds DNS, CDN and the tunnel (R62); the shadow hostname `shadow-api.<domain>` is a proxied tunnel hostname that bypasses the cache and keeps the shadow token guard. Client addresses: NetworkPolicies admit ingress to the edge only from the `cloudflared` namespace and to the gateway only from the `edge` namespace (k3s with flannel has one cluster pod CIDR and unstable pod IPs, so no per-pod CIDR is used). The edge overwrites no client-address header, and until all conditions of ADR-52, open point 1, hold, no backend may trust one, `CF-Connecting-IP` included. Every proxied public host is a first-level subdomain of the zone, because Universal SSL on the Free plan covers only those (a deeper host needs Advanced Certificate Manager, about $10 a month, so such hosts are renamed to first-level hosts).
- Rejected: a cloud load balancer; exposing node ports; keeping CloudFront and Route53 on AWS (cost); Cloudflare paid plans (cost).

### ADR-44 Backups on Cloudflare R2

- Status: Accepted (2026-12-12, decision of the product owner). Amends ADR-3 and ADR-34.
- Context: EBS snapshots, DLM, S3 and IAM users are removed; Contabo snapshots are not a backup.
- Decision: the Barman Cloud CNPG-I plugin (since 2026-12-27; before, pgBackRest) and k3s etcd snapshots go to R2 (14 days in prod), with separate tokens per cluster and purpose and bucket lock on the backup and log archive buckets; Kafka recovery is RF 3 plus outbox replay; a weekly restore drill runs on the rehearsal cluster.
- Consequences: the backups and the sites share one vendor (R62), so a weekly copy of the R2 backups goes to the rehearsal node disk (OQ-HOST-2, decided 2026-12-12, no extra cost); the PostgreSQL RPO for a full-site restore is 5 minutes (WAL archive lag alert).
- Rejected: Contabo snapshots as backups; Contabo object storage as the only copy; the EBS and DLM design.

### ADR-45 HA data tier in prod

- Status: Accepted (2026-12-12, decision of the product owner; one synchronous standby with `dataDurability: required` and the Valkey topology were decided with the recommended option on 2026-12-12). Supersedes ADR-16; settles ADR-33 and open decision P-D7.
- Context: three nodes make replication affordable, and the single-instance trade-offs of ADR-16 are no longer needed.
- Decision: CloudNativePG `pg` with 3 instances (one per node, anti-affinity, one synchronous standby); PgBouncer Pooler with 2 replicas; Kafka 4 with three KRaft combined brokers (RF 3, min ISR 2, still a plain StatefulSet); each Valkey store with a replica (Sentinel for the standalone store, a scripted promotion for the one-shard history store); test keeps single instances; storage is `local-path` on NVMe.
- Consequences: R27 and R37 change (memory fits in the 72 GB; a single PostgreSQL instance outage is closed for prod); a synchronous standby adds commit latency that the acceptance tests measure (R56); node loss recovers within 5 minutes with no data loss (NFR-39).
- Rejected: single instances (superseded); asynchronous replication only (data loss on node loss); a Kafka operator.

### ADR-46 x86-64 nodes with multi-arch images

- Status: Accepted (2026-12-12, decision of the product owner). Supersedes ADR-18 in part.
- Context: Contabo VPS are x86-64, so the Graviton reason of ADR-18 no longer holds.
- Decision: the nodes are amd64; every image is still published multi-arch (amd64 and arm64) for developers and clients; arm64 verification of the base images stays as a portability check and no longer gates the clusters.
- Consequences: build time stays as before; nothing breaks if a base image lacks arm64 for the clusters, but the portability check records it.
- Rejected: amd64-only images.

### ADR-47 Greenfield build on empty accounts

- Status: Accepted (2026-12-12, decision of the product owner). Supersedes the migration parts of ADR-12, ADR-15 and ADR-36 and the A1 branches of the earlier plan.
- Context: the owner removed everything from the AWS test and production accounts the day before. No site, API, database, queue, zone or state exists on AWS, and the owner confirmed that there is no production data to restore.
- Decision: the plan builds the platform from empty Contabo and Cloudflare accounts, fully as code, and every service starts empty. There is no AWS fallback: rollback is inside Kubernetes (Rollouts abort, ref reset, Git revert). Ids stay stable: the stories, risks and decisions that assumed a live estate are marked "superseded (greenfield, ADR-47)" and are not deleted or renumbered.
- Consequences: the sites and the APIs are down until the new cluster serves
  them (R64), so the plan states the time to first serve: the pipeline takes at
  most 2 hours from an approved first apply to a holding page (NFR-43), the
  website follows in P2 (ADR-51) and crm in P4. The data migration, the Route53
  zone copy, the frozen stacks and the decommission are void; P5 shrinks to a
  GitHub-side close-out.
- Rejected: restoring a legacy copy (nothing exists), and rebuilding AWS as a stop-gap (the owner removed it on purpose).

### ADR-48 One tool-neutral pipeline from empty accounts to serving

- Status: Accepted (2026-12-12, auto-answered, recommended option).
- Context: the owner asked for the Contabo servers and the k3s cluster to be set up automatically, in an infrastructure-as-code way.
- Decision: one workflow takes the platform from empty accounts to serving in stages (preflight, Cloudflare, Contabo, cluster, GitHub secrets and variables, sealing-key escrow, first serve). It is idempotent (a second run shows zero changes), it stops at a GitHub environment approval before the first paid apply, and its only human steps are the table of strategy 10.7.
  A destroy-and-recreate drill on the rehearsal stack (the server is reinstalled through the Contabo API, no cancellation, `protect` stays; every other resource is destroyed and recreated) and a disaster rebuild with an RTO of 4 hours prove it.
- Consequences: epic E39 owns the pipeline; the other epics keep their component stories and stay phrased without naming the tool, so only ADR-49 changes if the tool changes.
- Rejected: manual console steps for servers or DNS, and several independent workflows with no single entry point.

### ADR-49 IaC tool, state home, CI authentication and no AWS resource

- Status: Accepted (2026-12-12, decision of the product owner). Supersedes ADR-12 in part. Amended on 2026-12-23 ([decision 10c](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-8010038738)): the projects `github-ci-bootstrap` and `governance` are retired, not imported, so the import in (2) and (7) does not happen. #898 removed their code.
- Context: the AWS S3 and KMS state backend is gone. Contabo and Cloudflare do not federate with GitHub OIDC. The owner reconsidered whether Pulumi is needed for the Contabo layer and decided that it stays the only tool; for the state the owner wants the simplest solution, free where possible.
  Pulumi Cloud Free (pricing page checked 2026-12-12) has 1 user, state management, free managed resources, 25 secrets, 500 workflow minutes, 10K API calls and 1 delivery pipeline, and has no organization and no organization or team tokens (those start at Essentials, $40 per month base).
- Decision: (1) Pulumi in Python, with the Contabo provider through the Terraform bridge (pinned), is the only IaC tool. (2) The state lives in Pulumi Cloud Free under the owner's personal account: `pulumi/clusters` with the `main` and `rehearsal` stacks, and the existing `github-ci-bootstrap` and `governance` projects (their GitHub-side resources imported with a zero-diff check, S39.8;
  the empty `pulumi/` project is retired).
  Pulumi Cloud locks and encrypts, so no passphrase and no KMS key exist. (3) CI logs in with the owner's personal access token held as a GitHub environment secret (a human step). (4) Only stacks are used: no Pulumi workflows, no secrets store, so the free limits are not approached, and they are monitored.
  (5) A scheduled `pulumi stack export --show-secrets`, encrypted with age to the custodian key of H7 and uploaded to the R2 bucket `pulumi-state-backup`, is the backup; a monthly drill imports it into a self-managed file or R2 backend with a passphrase secrets provider, never into a Pulumi Cloud scratch stack, so that the loss of the Pulumi account is survivable (bus factor 1, R65).
  (6) CI authenticates to Cloudflare, Contabo and GitHub with scoped tokens in the GitHub environments `infra-main` (required reviewer) and `infra-rehearsal`; GitHub OIDC remains for image signing only. (7) The GitHub-side resources of `pulumi/github-ci-bootstrap` and `pulumi/governance` exist but their S3 state is gone:
  they are imported into the new Pulumi Cloud stacks with a zero-diff check, and the empty `pulumi/` project is retired (recommended answer, auto-answered). (8) Nothing is created on AWS;
  the account stays only for the domain registration, outside the code and the ledger. (8) Mail leaves AWS (ADR-50).
- Consequences: the ledger cost of the state is $0. The risk is bus factor 1 (R65): the token is personal and other maintainers cannot open the console. If the team grows or the free limits change, the documented move is to the R2 DIY backend or to the Essentials edition; either change edits this ADR and the state stories S39.4, S39.6 and S1.14 only.
  A change of the tool itself edits this ADR and its mechanical consequences.
- Rejected: an R2 DIY backend now (R2 has no bucket versioning and is not a documented backend, and the lock is a lock file), an Essentials subscription now ($40 per month for team tokens that nobody needs yet), Terraform or OpenTofu (the owner kept Pulumi), and keeping S3 and KMS on AWS.

### ADR-50 Outbound mail through a free-tier SMTP relay

- Status: Accepted (2026-12-12, auto-answered, recommended option).
- Context: SES was the one AWS remainder of the hosting round, and it is gone with the AWS accounts. Contabo may filter outbound SMTP ports.
- Decision: mail leaves through a free-tier SMTP relay. The provisional choice is Brevo (the free plan sends 300 emails per day, per its help centre), re-verified in P0 with an outbound port check from a Contabo server. The pipeline creates the SPF, DKIM and DMARC records on Cloudflare and writes the relay key into the cluster as a SealedSecret; the relay account is a human step.
- Consequences: no SES and no AWS dependency; a daily cap that is enough for the current load, watched by an alert; the cost stays inside the cap (ledger in strategy 10.2).
- Rejected: SES (AWS), self-hosted SMTP from Contabo (reputation and port blocks), and a paid relay.

### ADR-51 The website is the first service on the cluster

- Status: Accepted (2026-12-12, decision of the product owner, WF-1). Amends
  ADR-15 and ADR-47 and the phase order of §8; it is an exception to the rule
  that the pilots (E16 and E17) go first.
- Context: the earlier order served the holding page at the end of P1, the pilot
  APIs in P2 and the real sites in P4. The website is a static site with no
  database, no queue and no cross-service call, so it is the smallest real
  workload that proves the library chart, the promotion path, the tunnel and the
  edge.
- Decision: the website is served first, on test and on prod, as milestone M-WEB
  (60 stories, 124 engineer-days, 12 human-only steps, in strategy 10.8 and in
  the epics). The core stories of E19 (S19.1, S19.3, S19.5, S19.6 and S19.7)
  move from P4 to P2 and S19.6 becomes the website first serve on prod with no
  old origin. S19.1 no longer depends on crm; crm reuses its seam in S18.1. The
  arm64 matrix (S24.1, S24.2), the flags route (S9.6, E28), the edge spike
  (S26.2 to S26.4) and S1.6 follow after M-WEB. The hardening stories keep their
  ids and follow the website first serve: S36.7, S36.8, S36.10 to S36.12,
  S36.44, S19.4, S19.8a, S19.8b, S19.10 to S19.13 and S20.2. The pilots keep P2 and now run on
  a chart and a promotion path that the website has already proven.
- Consequences: the holding page is replaced by the real site as soon as M-WEB
  is done, and R64 shrinks for the sites. The site is public while the hardening
  is not yet finished (R71); the Cloudflare Free protections of S36.9 are part
  of M-WEB and are the mitigation. The first use of the chart and promotion
  happens on a site with no state, so a defect is cheap (R72 covers the opposite
  risk: a chart that fits a static site but not the APIs, which the pilots then
  test).
- Rejected: keeping the website in P4 behind the pilots (the holding page stays
  for months), and serving both sites first (crm needs the API path for its
  runtime config, which would pull the gateway into the first milestone).

### ADR-52 Traefik is the edge behind the tunnel

- Status: Accepted (2026-12-22, decision of the product owner, S26.5), knowing the
  failed runs below. Condition: the errors just after a start or a weight change
  (open point 4) are measured in test before prod. Replaces the candidate order of
  ADR-5. The client address (open point 1) was decided on 2026-12-23: backends
  read `CF-Connecting-IP`, with the conditions named there.
- Context: the website (ADR-51) is the first user of the edge, so an edge is
  needed before the comparison spikes S26.2 to S26.4 run. On 2026-12-17 the
  product owner chose Traefik for S26.5 (decision record OQ-EDGE in
  `specs/issue-623-edge-harness-traefik/research.md`). The S26.1 results on
  Traefik came three days later, so this ADR puts them next to that choice.
- Evidence: the S26.1 harness ran on a single-node k3d cluster (k3s v1.32.5) with
  a curl pod in place of cloudflared. The table shows the accepted runs. Traefik
  v3.8.3, chart 43.3.1 and Gateway API v1.7.0: CI run 50618658685, verdict
  `pass`, `specs/issue-623-edge-harness-traefik/evidence/`. agentgateway v1.8.1:
  CI run 49956490726, verdict `pass`, `specs/issue-623-edge-harness/evidence/`.
- Earlier Traefik runs failed. Commit `7c03ea8` failed two blocking criteria: H2
  (198 of 200 requests reached the new version at weight 100) and H6 (the website
  first answered 503, and later 194 of 200 requests reached its new version at
  weight 100). The harness then got waits before it samples: 5 seconds after a
  weight change, up to 60 seconds at weight 0 or 100, and up to 90 seconds for
  the first website answer. Commit `e49e490` failed only H1, on an image digest
  that the harness expected wrongly. The accepted run needed 0.7 seconds for the
  first website answer and 1.4 to 4.6 seconds at weight 100. The report of
  the accepted agentgateway run records no such waits.

| Criterion | Blocking | Traefik | agentgateway |
| --- | --- | --- | --- |
| H1 harness installs, runs and cleans up | harness | PASS | PASS |
| H2 Rollouts weights 25, 50, 100 and abort | yes | PASS after waits were added | PASS |
| H3 real client address reaches the backend | yes | PASS, only as `CF-Connecting-IP` | PASS, copied into `X-Real-IP` |
| H4 forged address headers do not reach the backend as trusted | yes | PASS, `Forwarded` removed by a filter on each HTTPRoute of the harness; the edge add-on (#842) removes it with one entry point middleware, not run in the harness | PASS |
| H5a NetworkPolicy admits only `cloudflared` | yes | PASS | PASS |
| H5b forged `CF-Connecting-IP` without that policy | no | FINDING: accepted, so the policy is the only trust boundary | FINDING: the same |
| H6 website hosts, assets, 404s, weights, route hijack refused | yes | PASS after waits were added | PASS |
| H7a PROXY v2 from the client side (client switch) | no | FINDING: accepted, but a trusted source may omit the header | PASS, strict |
| H7b PROXY v2 to the backend (client switch) | no | N/A through the Gateway API path | UNSUPPORTED |
| H7c TLS passthrough by SNI (client switch) | no | FINDING: an unknown SNI gets a non-backend certificate | PASS |
| H8 report written | harness | PASS | PASS |
| H9 ClusterIP edge gives no answer on the node address | yes | PASS | PASS |
| H10 `hostPort` and ServiceLB `Local` switches | no | PASS | PASS |
| H11 two replicas and a PDB survive a rolling restart | no | PASS; spread across nodes not tested | PASS; the same limit |
| H12 certificate reload | no | FINDING: rotation works; with a malformed Secret Traefik serves another certificate, not the previous one | FINDING: rotation works; with a malformed Secret the TLS handshake fails |
| H13 backend admits only namespace `edge` | no | PASS | PASS |

- Decision: Traefik v3.8 with the Gateway API provider is the edge. It
  is a ClusterIP Service behind cloudflared (`edge.mode=tunnel`); `hostPort` and
  ServiceLB stay client switches (S4.10). The gateway features that E16 verifies
  are the trusted client address (S16.5), the PROXY v2 switch (S16.5) and
  certificate reload (S16.6).
- Not decided by the evidence: both candidates pass every blocking criterion, so
  the harness does not favour Traefik. agentgateway did better on H3, H7a and
  H7c. This is not the full comparison: Envoy
  Gateway was not run, and S26.2 to S26.4 have not run.
- Must be tested on Traefik before S0.9: SSE idle timeouts, the local rate limit,
  arm64 images and Gateway API conformance. The epics do not ensure this: S26.2
  tests only agentgateway, and S26.3 (the same matrix for Traefik) closes as not
  needed when agentgateway passes. With this ADR, S26.3 must run whatever the
  result of S26.2.
- Open points:
  1. Client address. S3.1 and ADR-43 said that the edge always overwrites the
     client-address header from `CF-Connecting-IP`. Traefik v3.8.3 has no
     built-in way to copy one header into another: `forwardedHeaders` knows only
     trusted CIDRs, and the headers middleware sets fixed values. It drops
     client-sent `X-Real-IP` and `X-Forwarded-*` and writes its own peer, the
     cloudflared pod. Options: (a) backends read `CF-Connecting-IP` and never
     `X-Real-IP` or `X-Forwarded-For`; (b) a Traefik plugin that copies the
     header, which is third-party code on the hot path; (c) agentgateway, which
     can copy the header. Accepted by the owner on 2026-12-23: (a). This amends S3.1,
     S16.5, ADR-43 and two places of this document: the `api.<domain>` row of the
     host table and the "Hot path" paragraph. The static website does not use the
     client address, so this does not block its release. Until all conditions of
     (a) hold, no backend behind Traefik may trust a
     client-address header, `CF-Connecting-IP` included. Option (a) needs all
     of this: only `CF-Connecting-IP`, only in tunnel mode with the connector-only
     NetworkPolicy, a NetworkPolicy of the backend that admits only the Traefik
     pods, and a passed header check in its environment. With the
     listener of the host `api`, the entry point of the synthetic load drops the header.
  2. The NetworkPolicy of namespace `edge` is the only thing that makes
     `CF-Connecting-IP` trustworthy. Any pod in namespace `cloudflared`, or a
     removed policy, breaks that trust.
  3. Coraza (ADR-27, S36.7) is untested on Traefik. The edge must run it with the
     OWASP Core Rule Set in blocking mode. Traefik has no built-in WAF, so it
     would load Coraza as a plugin, the kind of third-party code that counts
     against option (b) above. The fallback of this document is a Coraza proxy in
     front of the static hosts. S36.7 has to prove one of the two.
  4. A short lag after a pod starts or a weight changes, as in the failed runs: for
     some seconds users can get a 503, or an answer of the old version. Nothing in
     the platform prevents this yet. The readiness check of Traefik does not wait
     for its routes, and the pauses and scale-down delay of the website Rollout
     are not tuned for it. The website first serve in test must measure it under
     load, during a rollout and during a restart of Traefik, before prod.
  5. Not proven: that Cloudflare replaces a client-sent `CF-Connecting-IP`
     through the real tunnel (S3.1 external probe, S16.11), proxies on different
     nodes, and the k3s version of the clusters (v1.34).
- Secret access: Traefik v3.8.3 loads no route until it can list and watch Secrets
  in every namespace whose routes it serves, also without TLS. The product owner
  accepted this on 2026-12-22 on one condition: no Secret is stored in the namespace
  of the website or of the holding page. A compromised Traefik could read every
  Secret, ConfigMap and Service in `edge` and those namespaces, and the traffic of
  the public hosts, but no Secret elsewhere. CI enforces the condition for what Argo
  CD deploys; the admission policy in the cluster comes with S6.5. Before a service
  that needs Secrets goes behind this edge, for example the API gateway (E16), the
  owner decides again.
- Consequences: the platform owns the Gateway API CRDs, and every
  Traefik upgrade has to match a Gateway API version; the harness criteria are
  the regression test of an upgrade.
- Fallback: agentgateway, which passed the same criteria. The tunnel target name
  and the Gateway contract for routes do not depend on the product.

## Risk Register

Mitigations are those of strategy §10.1. R16 to R20, R22 and R37 are superseded or closed by the hosting round of 2026-12-12; R1, R2, R14, R29, R30, R31, R36, R43 and R48 are superseded or closed by the greenfield round of 2026-12-12; R53 to R70 are new. Epics name where the mitigation is delivered; phases name the first check.

| ID  | Risk                                                                                                                                                                                  | Mitigation (summary)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Epic(s)            | First check |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------ | ----------- |
| R1  | Superseded (2026-12-12, greenfield, ADR-47): A1 is wrong; nothing exists on AWS and every service starts empty                                                                        | Closed; the no-data decision is recorded (OQ-DATA-1)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | E30, E39           | P0          |
| R2  | Superseded (2026-12-12, greenfield, ADR-47): the Route53 zone copy; the remaining DNS risk is that the name servers are not moved to Cloudflare                                       | The owner moves them by hand (H4); the pipeline stops with a clear message while the zone is not active                                                                                                                                                                                                                                                                                                                                                                                                                                       | E3, E39            | P0          |
| R3  | Seed or boundary re-baseline locks out deploy roles                                                                                                                                   | Kept apart; break-glass runbook; test first; second reviewer                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E1                 | P1          |
| R4  | ORM move changes behaviour                                                                                                                                                            | Behaviour-pinning tests first; E21 gate; CAS conflict test; PostgreSQL 19 suites                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E21, E32, E33      | P0          |
| R5  | Canary drops stream connections                                                                                                                                                       | `Last-Event-ID` reconnect; slow scale-down; drain budgets                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E17, E7            | P2          |
| R6  | `values-prod.yaml` first exercised in prod                                                                                                                                            | Prod render and diff in CI; fixtures; prod canary; ref rollback; no users until P3                                                                                                                                                                                                                                                                                                                                                                                                                                                            | E7, E8             | P2          |
| R7  | Single-partition `notifications` topic caps throughput                                                                                                                                | Capacity measured in P2 (issue 23); multi-partition is ADR 0029 later                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | E17                | P2          |
| R8  | At-least-once duplicates side effects                                                                                                                                                 | Idempotent consumers as an entry criterion                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | E13, E14, E15      | P3          |
| R9  | Kubernetes operations are new                                                                                                                                                         | Small add-on set; runbooks; alerts to agent intake; prod observed before users                                                                                                                                                                                                                                                                                                                                                                                                                                                                | E29, E9            | P1          |
| R10 | GHCR availability and pulls over the public IP                                                                                                                                        | Public GHCR; small images; node cache; staggered rotation; client mirror                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E6, E23            | P1          |
| R11 | Template-sync overwrites charts or values                                                                                                                                             | `.templatesyncignore`; sync tested in P1                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E12, E13           | P1          |
| R12 | Sealing key lost or leaked                                                                                                                                                            | Two offline copies in two places (the owner as the only custodian, decided 2026-12-27) and an encrypted Pulumi secret; same key at first boot; strict scope; rotation runbook                                                                                                                                                                                                                                                                                                                                                                                                                                 | E1, E4             | P1          |
| R13 | Bad commit loops through promote, fail, rollback                                                                                                                                      | `deploy/prod=failure` block and `hold-prod` issue                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E8                 | P2          |
| R14 | Superseded (2026-12-12, greenfield, ADR-47): human console access lost with the Terraform IAM; no IAM exists; the remaining risk is a lost provider account                           | 2FA and recovery codes held by two people; Contabo VNC console as break-glass; human steps table                                                                                                                                                                                                                                                                                                                                                                                                                                              | E39, E11           | P0          |
| R15 | k3s operations and etcd are ours                                                                                                                                                      | system-upgrade-controller with the rehearsal node first; 6 h snapshots to R2; restore tried in P1; pre-upgrade snapshot                                                                                                                                                                                                                                                                                                                                                                                                                       | E29                | P1          |
| R16 | Superseded (2026-12-12): single k3s server                                                                                                                                            | Three servers with embedded etcd (ADR-42); two lost need the etcd restore                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E29, E1            | P1          |
| R17 | Superseded (2026-12-12): unclean node loss, RTO 5 to 15 minutes                                                                                                                       | Failover, min ISR 2 and rescheduling; target of 5 minutes and no data loss (NFR-39); P1 drill                                                                                                                                                                                                                                                                                                                                                                                                                                                 | E29                | P1          |
| R18 | Closed (2026-12-12): Spot interruption of test                                                                                                                                        | No Spot instances on Contabo                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E1                 | P1          |
| R19 | Superseded (2026-12-12): single AZ and non-HA prod                                                                                                                                    | HA data tier (ADR-45); the single EU site is R54                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E1, E2             | P1          |
| R20 | Closed (2026-12-12): DNS failover delay                                                                                                                                               | No DNS change on node loss: Cloudflare and two cloudflared replicas; site loss is R54                                                                                                                                                                                                                                                                                                                                                                                                                                                         | E3                 | P1          |
| R21 | Self-managed database operations                                                                                                                                                      | WAL alerts; P1 PITR drill; weekly drill on the rehearsal node from P3                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | E2, E22            | P1          |
| R22 | Superseded (2026-12-12): one Kafka broker, RF 1                                                                                                                                       | Three brokers, RF 3, min ISR 2; outbox replay; Kafka failure drill                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | E5, E27            | P1          |
| R23 | Licence drift                                                                                                                                                                         | Reviewed licence table per PR and release; excluded list                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E4, E23            | P1          |
| R24 | Pooling mismatch                                                                                                                                                                      | E25 spike with both PHP services and the gateway; direct-connection fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E25, E2, E21       | P0          |
| R25 | Edge spike fails a requirement                                                                                                                                                        | E26 ordered fallback; trusted `CF-Connecting-IP`, origin TLS from cloudflared and SSE timeouts under 100 s verified in E26 and E16                                                                                                                                                                                                                                                                                                                                                                                                            | E26, E16           | P0          |
| R26 | GO Feature Flag limits                                                                                                                                                                | Guardrails by our automation; E28 spike; code default off; kill by dispatch bounded at 2 minutes and proved by a drill (S37.13)                                                                                                                                                                                                                                                                                                                                                                                                               | E28, E9, E37       | P0          |
| R27 | Memory fits on three 24 GB nodes (revised 2026-12-12)                                                                                                                                 | Memory budget 17.5 GB steady and 21 GB peak against 72 GB (48 GB with a node down); grow rule (NFR-41)                                                                                                                                                                                                                                                                                                                                                                                                                                        | E4, E30            | P0          |
| R28 | Short observability retention                                                                                                                                                         | Evidence attached at fire time; retention is values                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | E9                 | P2          |
| R29 | Superseded (2026-12-12, greenfield, ADR-47): frozen Terraform rollback serves a stale build; no frozen stack exists                                                                   | Closed; rollback is a Rollouts abort, a ref reset or a Git revert                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E3, E18, E19       | n/a         |
| R30 | Superseded (2026-12-12, greenfield, ADR-47): the S3 deploy feed; none exists                                                                                                          | Closed; releases reach the cluster through GHCR and Argo CD only                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E3                 | n/a         |
| R31 | Superseded (2026-12-12, greenfield, ADR-47): A1-false dump problems; no managed store exists                                                                                          | Closed                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E30, E14, E11      | n/a         |
| R32 | Admin access depends on Cloudflare Access                                                                                                                                             | CI never needs the API; the Contabo VNC console and break-glass runbook                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | E1, E29            | P1          |
| R33 | On-prem portability drifts                                                                                                                                                            | Kind and k3d installs in every platform PR; denial test; checklist in release                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | E23, E7            | P1          |
| R34 | Kafka without an operator, JVM component                                                                                                                                              | Idempotent provision Job tested in P1; prefix rules; heap values; kafka-native local only                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E27, E5            | P1          |
| R35 | Backup plugin fails (Barman since 2026-12-27)                                                                                                                                                     | E31 spike: the restore with Barman passed in a lab, R2 and a full disk are not tested (S31.3 is open); WAL lag alert; drills                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E31, E2            | P0          |
| R36 | Superseded (2026-12-12, greenfield, ADR-47): data migration correctness; there is no data to migrate                                                                                  | Closed; the ORM behaviour risk stays in R4                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | E32, E33, E14, E15 | n/a         |
| R37 | Closed for prod (2026-12-12): single PostgreSQL instance outage                                                                                                                       | Three instances with one synchronous standby (ADR-45); test keeps one and restores from R2                                                                                                                                                                                                                                                                                                                                                                                                                                                    | E2                 | P1          |
| R38 | Shard-readiness drift                                                                                                                                                                 | Citus CI guard; single tenant filter                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | E34                | P3          |
| R39 | Schedule: ORM moves add 5 to 7 engineer-weeks                                                                                                                                         | plan of about 20 to 22 weeks to the end of P5 (the real sites serve by about week 17 to 20); E21 checks estimates; early start not counted                                                                                                                                                                                                                                                                                                                                                                                                    | E21, E0            | P0          |
| R40 | PostgreSQL 19 readiness                                                                                                                                                               | 19 from P0 in local, CI, test; gate; 18 and `pg_upgrade` fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E2, E25            | P0          |
| R41 | WAF false positives or no Coraza support in the chosen edge                                                                                                                           | Detection mode first, false-positive test set, spike E26 checks Coraza, proxy fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E36, E26           | P2          |
| R42 | Compliance-mode Object Lock cannot be shortened                                                                                                                                       | Periods reviewed before the buckets are created; human-run apply                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E36                | P2          |
| R43 | Superseded (2026-12-12, greenfield, ADR-47): legacy rollback through a CloudFront alias; no legacy distribution exists                                                                | Closed; rollback stays inside Kubernetes and Git                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | E36, E18, E19      | n/a         |
| R44 | Schedule: parity adds 176 engineer-days                                                                                                                                               | Critical paths unchanged except P2 (18 to 22 days, IR-35); extra lanes and the P3 window absorb part; owner decides                                                                                                                                                                                                                                                                                                                                                                                                                           | E36, E0            | P2          |
| R45 | The plugin or the edge lacks a shadow-canary feature (`setHeaderRoute`, `matchTrafficWeight`, the metric provider Inconclusive, a cookie match, the guard on the plugin-created rule) | Capability check S37.1; chart fallback route with the same guard; ext-auth guard on the managed route; Job-to-metric fallback for the analysis                                                                                                                                                                                                                                                                                                                                                                                                | E37                | P1          |
| R46 | Shadow token leaks or a client spoofs the shadow or internal header                                                                                                                   | Route guard (403 for an invalid token, token removed when valid); strip rules; one token per holder and class; rotation every 30 days with approval; leak search over logs, HAR files and traces. Residual risk (a stolen org App key): the App is the only bypass actor of ruleset B, so a stolen key could merge any PR without review; the key lives only in a protected bootstrap-infrastructure environment and the audit log alerts on App merges outside `release-pr.yml` and `flag-kill.yml`, on workflow disable and on run deletion | E37, E3            | P2          |
| R47 | A GitHub outage or rate limit stalls releases                                                                                                                                         | Inconclusive pauses (never promotes); alert at 15 minutes; a CronJob aborts at 60 minutes; stable keeps serving                                                                                                                                                                                                                                                                                                                                                                                                                               | E37, E8            | P2          |
| R48 | Closed (2026-12-12): runner minutes beyond plan; the repositories are public, so the minutes are free                                                                                 | None needed; the ledger line and OQ-RUNNER are dropped                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E37, E30           | n/a         |
| R49 | A QA agent changes real prod data                                                                                                                                                     | Prod read-only apart from synthetic tenants; refusal test per service; no promote or rollback rights                                                                                                                                                                                                                                                                                                                                                                                                                                          | E37, E14, E16      | P3          |
| R50 | Findings flood the issue tracker                                                                                                                                                      | Dedup fingerprint; one open issue per fingerprint                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | E37                | P2          |
| R51 | Synthetic traffic hides or pollutes real signals                                                                                                                                      | Exclusion only with a valid token; series kept under a label; canary analysis still includes it                                                                                                                                                                                                                                                                                                                                                                                                                                               | E37, E9            | P2          |
| R52 | An experiment outlives its purpose or a kill is slow                                                                                                                                  | Maximum duration; kill by dispatch within 2 minutes proven by a drill (bounds R26); forced evaluations excluded from the analysis                                                                                                                                                                                                                                                                                                                                                                                                             | E37, E9            | P2          |
| R53 | Same-physical-host placement of the three main servers                                                                                                                                | Ask Contabo to spread them; record the answer in P0; the rehearsal node is the fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                       | E38, E1            | P0          |
| R54 | Single EU site: an outage or a lost account takes the main cluster down                                                                                                               | Warm standby on the rehearsal node: restore from R2, switch records at Cloudflare; RTO in hours, measured in P1                                                                                                                                                                                                                                                                                                                                                                                                                               | E38, E29           | P1          |
| R55 | Noisy neighbours steal CPU or disk time                                                                                                                                               | CPU steal alert above 5 to 10 %; 3-day sampling; move or grow                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | E38, E30           | P1          |
| R56 | Unmeasured fsync speed                                                                                                                                                                | `fio` and `pg_test_fsync` in the first week; gate on the 12-month term                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E38                | P1          |
| R57 | Test and prod share one cluster                                                                                                                                                       | Quotas, PriorityClass, default-deny between environments, off-peak load tests, rehearsal-first upgrades                                                                                                                                                                                                                                                                                                                                                                                                                                       | E38, E4            | P1          |
| R58 | Contabo provider maturity (empty CIDR panic, ignored `product_id`, 422 on destroy, cloud-init on default images only, no block volume, load balancer, CCM or CSI)                     | Exact pin; P0 spike reproduces each issue; guards in code; wrapper script as fallback                                                                                                                                                                                                                                                                                                                                                                                                                                                         | E38, E1            | P0          |
| R59 | Term and cancellation rules (bills to the end of the term; no reversal through the API)                                                                                               | Monthly term until the acceptance tests pass; `protect` and CrossGuard; cancellation is a human step                                                                                                                                                                                                                                                                                                                                                                                                                                          | E38                | P1          |
| R60 | Currency: Contabo bills in euros, the cap is in dollars                                                                                                                               | Ledger at $1.19 and the worst case at $1.30 (about $106); re-check in P0                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E38, E30           | P0          |
| R61 | Second-region fee or availability                                                                                                                                                     | Fee in the ledger range; region chosen in P0                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E38                | P0          |
| R62 | Cloudflare dependency: DNS, CDN, Tunnel and R2 are one vendor                                                                                                                         | Two cloudflared replicas on different nodes; records in Pulumi; weekly copy of the R2 backups to the rehearsal node disk (OQ-HOST-2)                                                                                                                                                                                                                                                                                                                                                                                                          | E38, E3            | P1          |
| R63 | Node-to-node traffic crosses public IPs                                                                                                                                               | WireGuard, firewall and nftables allow only the peers; capture test in P1                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | E38, E1            | P1          |
| R64 | Sites and APIs are down until the new cluster serves them; no AWS fallback exists (top risk)                                                                                          | Time to first serve stated (pipeline 2 h to the holding page, NFR-43); holding page at the end of P1; the website first serve (M-WEB) in P2; first API end of P2; crm in P4; the P4 exit is a 7-day no-SLO-breach window                                                                                                                                                                                                                                                                                                                      | E39, E3, E11       | P1          |
| R65 | Bus factor 1 on the state: every stack lives under the owner's personal Pulumi Cloud account (Free edition, one user, no team tokens) and CI uses the owner's personal token          | Age-encrypted scheduled stack export to R2 (to the custodian key) and a monthly import drill into a file backend with a passphrase provider; the token has a 90-day expiry and rotation; only stacks are used so the free limits are not approached; limits monitored; documented move to the R2 DIY backend or Essentials (ADR-49). **Left open since 2026-12-27:** the custodian is the same owner, so the export helps when the account is lost, not when the owner is not available ([decision](owner-decisions.md#one-custodian))                                                                                                                                                                                                      | E39, E1            | P1          |
| R66 | Root credentials sit in GitHub environment secrets, because Contabo and Cloudflare do not federate                                                                                    | Scoped tokens, environment with required reviewer, rotation runbook, no secret in logs                                                                                                                                                                                                                                                                                                                                                                                                                                                        | E39, E11           | P1          |
| R67 | A failed first run leaves paid monthly Contabo contracts                                                                                                                              | Approval before the first apply, monthly term, rehearsal node first, idempotent re-run, destroy-and-recreate drill                                                                                                                                                                                                                                                                                                                                                                                                                            | E39, E38           | P1          |
| R68 | The free SMTP relay has daily limits or blocked ports                                                                                                                                 | Port check in P0, daily alert, fallback relay recorded (ADR-50)                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | E39, E14           | P0          |
| R69 | The domain is not delegated to Cloudflare, so nothing resolves                                                                                                                        | Human step H4 with an owner and a date in the P0 exit; the pipeline checks and stops                                                                                                                                                                                                                                                                                                                                                                                                                                                          | E39, E3            | P0          |
| R70 | The state home or the IaC tool may change                                                                                                                                             | Both decisions live in ADR-49 only; stories are tool-neutral                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | E39                | P0          |
| R71 | The website is public before the hardening of S36.7, S36.8, S36.10 to S36.12 are done (medium; owner acceptance: IR-116)                                                              | S36.9 is in M-WEB and turns on Always HTTPS, the TLS floor and the Cloudflare Free managed ruleset at the first serve                                                                                                                                                                                                                                                                                                                                                                                                                         | E36, E19           | P2          |
| R72 | The website proves the library chart and the promotion path before the pilots, and cluster-wide changes are rehearsed in k3d and CI only until S1.6 is applied (low; IR-119)          | The pilots E16 and E17 stay in P2 and test the stateful and API paths; the chart tests of S7.x cover both kinds; S1.6 follows S39.8                                                                                                                                                                                                                                                                                                                                                                                                           | E7, E16, E17       | P2          |

## Phase Plan (§8)

Six phases, about 20 to 22 weeks to the end of P5 (the website serves from P2 and crm by about week 17 to 20; the greenfield round of 2026-12-12 re-plans P0 to P5:
a holding page serves at the end of P1 (about week 8 to 9 with one session on the Pulumi lane, because S39.6 and S39.7 depend on P1 stories and cannot start in P0;
about week 6 only if the owner lets the P1 lane stories start inside P0), the
website first serve in P2 (ADR-51, M-WEB; the real website replaces the holding
page about 4 weeks before the first API), the first API at the end of P2 (about
week 12 to 14, or week 10 to 11 in the faster case), and crm in P4, about week
17 to 20, later by the same slip unless the P3 window absorbs it (R44)). Dates
are illustrative.
A phase starts only when its entry criteria are met. The library chart v0 is built in parallel with P1.

| Phase                                                                                                      | Scope                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | Entry criteria                                 | Exit criteria                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | Epics                                                             |
| ---------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| P0 Decide (2 weeks)                                                                                        | Greenfield, no inventory: the human steps of strategy 10.7 (accounts, root credentials, the owner's Pulumi token, the name-server move by the owner, the mail relay account); the no-data decision is recorded; issue clean-up; spikes: ORM (E21), PostgreSQL 19 cluster (E25), backup plugin (E31), edge (E26), flags (E28), Contabo provider and Terraform bridge (S38.1), state in Pulumi Cloud Free (S39.4), mail relay and port check (S39.5), cost ledger (E30), memory measurement; re-triage of website, crm, php-service-template and ui-toolkit; MERGE-FIRST PRs merged; org GitHub App permissions extended | Strategy approved                              | The human steps are done or scheduled; spikes recorded with fallbacks; ledger at or under $125 including VAT with no AWS line; the name-server move has an owner and a date; issue counts match §9                                                                                                                                                                                                                                                                                                                                                                                                                  | E0, E21, E25, E26, E28, E30, E31, E39                             |
| P1 Clusters and platform (3 weeks)                                                                         | The one pipeline of ADR-48 from empty accounts: login to Pulumi Cloud, `pulumi/clusters` `main` and `rehearsal` stacks; Cloudflare zones, tunnel, Access and R2; Contabo servers, firewall, WireGuard, cloud-init; pinned k3s with HA join; Argo CD and the app-of-apps; GitHub secrets and variables; sealing-key escrow; idempotence gate; destroy-and-recreate drill on the rehearsal node; holding page; all add-ons through Argo CD (Kafka from our chart, relay proxy); system-upgrade-controller (rehearsal first), etcd snapshots to R2; the first-week acceptance tests (E38); library chart v0               | P0 exit                                        | The pipeline reaches the holding page in 2 hours or less and a second run shows zero changes; the destroy-and-recreate drill is recorded; test healthy 72 h; PostgreSQL PITR drill and Kafka restore drill pass; `kafka-provision` runs twice with no change, SCRAM login works, ACL denies out-of-prefix write; test flag evaluates from a pod and the browser route; node-loss drill, etcd restore and the full restore from R2 onto the rehearsal node pass; signed-versus-unsigned admission test passes; denied connection fails; umbrella chart installs on kind and k3d; Rollouts dry run good, bad, no data | E1, E2, E3, E4, E5, E6, E7, E9, E22, E23, E24, E27, E29, E38, E39 |
| P2 Website first, then pilot to prod (3 weeks)                                                             | The website first serve on prod (M-WEB, ADR-51: S19.1, S19.3, S19.5, S19.6, S19.7); notification-service and api-gateway-service in test then prod with zero users; promotion, abort, rollback and hold rehearsed; the Cloudflare Tunnel path and the trusted client-address header; alert-bridge; capacity measurements; the principles of E37 (GitHub-dispatch analysis, shadow canary steps, shadow token, experiments, `flag-kill.yml`, QA hooks)                                                                                                                                                                  | P1 exit                                        | The website first serve on prod through the promotion path with the S36.9 edge protections (S19.6); both services promoted only through git; failed prod commit stays blocked; revision soak rehearsed; `deploy/test` status on the annotation SHA; e2e suite runs on test; policies enforced in both clusters with every add-on running; positive egress tests pass; Argo CD pins Helm OCI by digest or the PreSync check works; gateway capacity measured with the hostname-spread values                                                                                                                         | E8, E9, E12, E16, E17                                             |
| P3 PHP services (7 to 9 weeks)                                                                             | user-service then core-service; SQS to Kafka; EMF to Prometheus; standalone Valkey; ORM moves on empty databases; shard-ready rules and Citus guard; flags with the first ladder; weekly restore-drill CronJob on the rehearsal cluster; mail relay provisioning; core-service waits for its five security issues                                                                                                                                                                                                                                                                                                      | P2 exit                                        | End-to-end suites green in test; dark promotion to prod behind the flag (QA cohort only); load and soak within budget including memory; each PHP service on PostgreSQL through the ORM with a passing migration test on an empty database; Citus guard green; no SQS, EMF or AWS SDK left, failover tests of FR-109 pass; egress tests pass                                                                                                                                                                                                                                                                         | E13, E14, E15, E22, E32, E33, E34, E39                            |
| P4 crm and hardening (about 2 weeks, then a 7-day observation window)                                      | crm on static-web-server (the website is served since P2, ADR-51); first serve of crm on the new cluster (no record switch, the zone is fresh); the website hardening after its first serve                                                                                                                                                                                                                                                                                                                                                                                                                            | P3 exit                                        | 7-day window with no SLO breach (an observation window, not a rollback guard); rollback stays a Rollouts abort or a Git revert                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E18, E19, E20, E3                                                 |
| P5 Close-out (about 2 weeks, GitHub side only, after the P4 exit record; superseded: the AWS decommission) | Disable the legacy workflows, remove stale AWS secrets and variables, archive the five legacy repositories, issue clean-up, the parity sign-off                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | P4 exit record (S0.12, after the 7-day window) | Legacy repositories archived; no stale AWS secret or variable in GitHub; no active Terraform-state or ECR reference left; total at or under $125 including VAT                                                                                                                                                                                                                                                                                                                                                                                                                                                      | E11, E30, E0                                                      |

Parity work (epic E36 and the service parity stories) is spread over the phases: P1 has the port-80 redirect, the guardrail pack, stateful prune safety and the pin rule; P2 has the CD test gates, edge protection, logs, notifications, dashboards and backup copy; P3 has the Cloudflare cache rules (FR-83), the reduced account baseline and the availability record; P1 also has the hosting epic E38 (rehearsal node, acceptance tests); P4 has the frontend suites and previews. The critical path of each phase is unchanged; the extra 176 engineer-days are carried by more parallel lanes and, if throughput stays as planned, add about 4 to 5 weeks to the plan of about 20 to 22 weeks to the end of P5 (the real sites serve by about week 17 to 20) unless the P3 window and the P4 soak absorb part of it (R44).

Deferred (not in P0 to P5): expedited promotion automation, the 24 h `schema-change` soak label, the digest cross-check fallback in `promote.yml`, the SNS to alert-bridge ingest, the Kafka Connect S3 sink, drill automation before P3. The A/B analysis job and the evaluation-event exporter, deferred on 2026-12-07, are in scope since 2026-12-08 (E37). E35 is a product feature outside the phases.

## Requirement Coverage and Validation

| Check                                                                                       | Result                                                                                                                                                                                                                                                                                                                               |
| ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Every FR and NFR has an owning epic and repository (see the traceability table in `prd.md`) | Yes: 124 FR and 46 NFR                                                                                                                                                                                                                                                                                                               |
| Every epic E0 to E39 is referenced by at least one requirement                              | Yes (coverage table in `prd.md`)                                                                                                                                                                                                                                                                                                     |
| Every risk R1 to R72 has a mitigation and an epic                                           | Yes (table above)                                                                                                                                                                                                                                                                                                                    |
| Every binding decision of the strategy is reflected in an ADR                               | Yes, ADR-1 to ADR-51 (ADR-27 to ADR-36 record the parity decisions P-D1 to P-D10; ADR-37 to ADR-40 record the owner principles PR-2 to PR-4; ADR-41 to ADR-46 and ADR-47 to ADR-50 (the greenfield round) record the hosting decision of 2026-12-12)                                                                                 |
| Strategy contradictions handled                                                             | The PostgreSQL 18 cell of the §3.2 property table (research G-1) is corrected in strategy v1.0 (19, with 18 only if an R40 gate is not met); the other findings are in `research.md` G-2 to G-14                                                                                                                                     |
| Items that need a ruling                                                                    | the signed availability record (P-D7 is settled in favour of HA, ADR-45; the single site stays recorded), OQ-GF-2 to OQ-GF-5 (auto-answered, overridable), the reviewer gate on prod promotion; legacy repository name; alert-bridge and plugin licences; availability and RPO planning values; connection sizing for the HA cluster |

Amendments proposed to the PRD: none. Amendments proposed to the strategy: add connection sizing to spike E25; add the Kyverno comparison to the admission ADR; state the numeric availability target.

## Open Questions

| ID                      | Question                                                                                                                                                                                                                                                                                                       | Owner                   | By                              |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------- | ------------------------------- |
| OQ-A1                   | A1 per service: void (greenfield, ADR-47); the owner decided that no production data exists                                                                                                                                                                                                                    | Product owner (decided) | Closed                          |
| OQ-D1                   | AWS service allow-list: decided as (a) on 2026-12-07 (ADR-36); superseded by the greenfield decision, no AWS service is used                                                                                                                                                                                   | Product owner           | Closed                          |
| OQ-D3                   | Preview environments: decided as (b) on 2026-12-07 (ADR-28)                                                                                                                                                                                                                                                    | Product owner           | Closed                          |
| OQ-P7                   | Availability and recovery record: owner signature (ADR-33; the HA part is settled by ADR-45)                                                                                                                                                                                                                   | Product owner           | Before any flag above 5 percent |
| OQ-REV                  | Services that need a reviewer on prod promotion: closed (owner decision of 2026-12-27), none (S36.41 dropped)                                                                                                                                                                                                  | Product owner           | Closed                          |
| OQ-H5                   | Savings Plan: void with the move to Contabo (decision of 2026-12-12)                                                                                                                                                                                                                                           | Product owner           | 4 to 6 weeks after prod runs    |
| OQ-EDGE                 | Which edge passes spike E26                                                                                                                                                                                                                                                                                    | Maintainers             | P0                              |
| OQ-PLUGIN               | pgBackRest plugin or Barman. Closed on 2026-12-27: Barman                                                                                                                                                                                                                                                                                    | Maintainers             | P0                              |
| OQ-NODE                 | Node plan: Cloud VPS 8 NVMe confirmed by the acceptance tests (FR-110); Cloud VPS 12 only through the grow rule                                                                                                                                                                                                | Maintainers             | P0                              |
| OQ-ARGO                 | Argo CD digest pinning for Helm OCI                                                                                                                                                                                                                                                                            | Maintainers             | P2                              |
| OQ-CONN                 | Connection sizing (`max_connections`, pool sizes)                                                                                                                                                                                                                                                              | Maintainers             | P0 (E25)                        |
| OQ-RUNNER (PRD OQ-8)    | Closed (owner decision of 2026-12-12): runner minutes are free on public repositories, no ledger line                                                                                                                                                                                                          | Product owner (decided) | Closed                          |
| OQ-SHADOWAPI (PRD OQ-9) | Shadow host `shadow-api.<domain>` and gateway-side token validation for the `api` host (recommended: yes; auto-answered)                                                                                                                                                                                       | Maintainers             | P1                              |
| OQ-ABSTATS (PRD OQ-10)  | Statistical method of the A/B job (recommended: fixed horizon with sample size and maximum duration; auto-answered)                                                                                                                                                                                            | Product owner           | P2                              |
| OQ-VARIANT (PRD OQ-11)  | How the validated forced-variant header reaches the flag context: relay extension or targeting rule (recommended: relay extension; test fallback is targeting on a `qa-agents` session key; auto-answered)                                                                                                     | Maintainers             | P2                              |
| OQ-HOST-1               | Closed, decided 2026-12-12 with the recommended option: synchronous standby with `dataDurability: required`, Valkey with Sentinel, Cloudflare Access, the `-test` namespace suffix, strict sealing scope, the 5-minute node-loss target, with the AWS remainder superseded by the greenfield decision (ADR-47) | Product owner (decided) | P0                              |
| OQ-HOST-2               | Closed, decided 2026-12-12 with the recommended option: a weekly copy of the R2 backups to the rehearsal node disk, no extra cost                                                                                                                                                                              | Product owner (decided) | P1                              |
| OQ-HOST-3               | Closed (owner decision of 2026-12-12): VAT 20 percent at the current exchange rate; the ledger is re-checked against $125                                                                                                                                                                                      | Product owner (decided) | Closed                          |
| OQ-HOST-4               | Closed (owner decision of 2026-12-12): remaining AWS payments are outside the plan                                                                                                                                                                                                                             | Product owner (decided) | Closed                          |
| OQ-DATA-1               | Backups of production data: closed (owner decision of 2026-12-12), none exists and every service starts empty                                                                                                                                                                                                  | Product owner (decided) | Closed                          |
| OQ-DOMAIN-1             | Domain and name servers: closed (owner decision of 2026-12-12), the domain is registered with AWS (Route53 Domains) and the owner moves the name servers to Cloudflare by hand (H4)                                                                                                                            | Product owner (decided) | Closed                          |
| OQ-IAC-1                | Is Pulumi needed for the Contabo layer: closed (owner decision of 2026-12-12), Pulumi stays the only IaC tool (ADR-49)                                                                                                                                                                                         | Product owner (decided) | Closed                          |
| OQ-GF-1                 | IaC state home: closed (owner decision of 2026-12-12), Pulumi Cloud Free under the owner's personal account, with a scheduled stack export to R2 (ADR-49)                                                                                                                                                      | Product owner (decided) | Closed                          |
| OQ-GF-2                 | CI authentication without AWS OIDC (recommended: scoped tokens in GitHub environment secrets with a required reviewer; auto-answered)                                                                                                                                                                          | Maintainers             | P0                              |
| OQ-GF-3                 | Outbound mail (recommended: a free-tier SMTP relay, Brevo provisionally; auto-answered)                                                                                                                                                                                                                        | Maintainers             | P0                              |
| OQ-GF-4                 | Does anything keep an AWS resource (recommended: no, the account stays only for the domain registration; auto-answered)                                                                                                                                                                                        | Product owner           | P0                              |
| OQ-GF-5                 | Decided 2026-12-12 by the product owner: the website is pulled forward (ADR-51, M-WEB)                                                                                                                                                                                                                         | Product owner           | P1                              |
