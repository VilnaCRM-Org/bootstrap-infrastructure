# Product Requirements Document: Kubernetes-native VilnaCRM platform (issue 307)

| Field | Value |
| --- | --- |
| Status | Draft for readiness review |
| Date | 2026-12-06 |
| Source | `migration-strategy.md` v1.0 (approved by the product owner on 2026-12-06) |
| BMAD phase | 2. Planning (create-prd) |
| Inputs | `research.md`, `product-brief.md` in this directory |
| Next artifact | `architecture.md` |
| Requirement counts | 80 functional requirements (FR-1 to FR-80), 32 non-functional requirements (NFR-1 to NFR-32) |

## Executive Summary

This document turns the approved migration strategy into numbered, measurable requirements. Each requirement names its owning epic or epics (E0 to E35 of strategy §9.3) and the repositories that change. Requirements are grouped by area. After each group there is a scenario table (positive, negative, edge, failure state) and an automation denominator that separates what automation does from what only a human may do.

Conventions:

- A bare `§n.n` names a section of `migration-strategy.md`.
- "Shall" marks a requirement. Every requirement has a measure that a person or a pipeline can check.
- A statement labelled "Assumption" is added by this bundle and is not in the strategy.
- Hostnames with a placeholder domain are written `api.<domain>`; `<domain>` is `vilnacrm.com` in prod and `vilnacrmtest.com` in test.
- Repositories are abbreviated: bootstrap = bootstrap-infrastructure, rust-tpl = rust-service-template, php-tpl = php-service-template, user = user-service, core = core-service, gateway = api-gateway-service, notif = notification-service, legacy = the five legacy infrastructure repositories.

## Product Scope Summary

The migration delivers (1) an AWS layer for two k3s clusters, (2) an in-cluster platform shared by all services, (3) a repository and delivery contract, (4) per-service migrations including two ORM moves, (5) data, state and traffic cutover, and (6) human-run decommission with portability for client clusters. Out of scope is listed in `product-brief.md`.

## Functional Requirements

### Area A. AWS layer (E1, E29, E30)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-1 | One Pulumi (Python) project `pulumi/clusters` with a `test` stack and a `prod` stack shall create the VPC (one public subnet, one AZ, internet gateway, S3 gateway endpoint), EC2 instances, Elastic IPs, security groups, S3, IAM and DLM in the existing two accounts. No EKS, node group, Karpenter, NAT gateway, AWS load balancer, managed database or ECR resource shall exist. | `pulumi preview` of both stacks lists only permitted resource types; a CrossGuard rule fails the preview when a forbidden type is declared; an account inventory after P1 shows none of them. | E1 | bootstrap |
| FR-2 | Test shall run one t4g.xlarge as a persistent Spot request with interruption behaviour `stop`, 60 GB gp3 root and one Elastic IP. A t4g.large replaces it only if the P0 memory measurement shows the test platform fits. Prod shall run two m7g.large on-demand instances in one AZ (k3s server with 20 GB root; agent with 20 GB root and an 80 GB gp3 data volume), each with an Elastic IP and an EC2 automatic recovery alarm on the system status check. | Stack outputs match the sizes; a stop-and-start of the Spot instance keeps its volume and address; the P1 node-loss drill shows the same instance id, volumes and Elastic IP return in prod. | E1, E29 | bootstrap |
| FR-3 | Network access shall be closed except TCP 80 and 443 from the internet and node-to-node rules in prod (6443 agent to server, 8472/udp, 10250). There shall be no SSH. Administrators shall reach the kube API only through an SSM port-forward to 6443. IMDSv2 shall be required with hop limit 1. | Port scan from outside shows only 80 and 443; security group rules match the table of §3.2; `kubectl` works over SSM only; a pod cannot read the instance profile. | E1 | bootstrap |
| FR-4 | Volumes, Elastic IPs, buckets and hosted zones shall carry `protect` and `retainOnDelete`. A CrossGuard rule shall fail any `delete` or `replace` of those types. AWS changes shall go through the existing `/pulumi test` and `/pulumi prod` plan and up controller, with test applied on merge and prod applied after a human approves in the `prod` environment. | A pull request that replaces a protected resource fails policy; a prod apply does not run without the environment approval. | E1 | bootstrap |
| FR-5 | IAM shall provide: a node instance profile (SSM core, read and write on the `etcd-snapshots` prefix, `secretsmanager:GetSecretValue` on the sealing-key and join-token secrets only), an IAM user `cnpg-backup-<env>` limited to the `backups` prefix of its cluster plus KMS, and in prod a separate read-only user for the restore drill. Access keys shall be created by a maintainer outside Pulumi state and sealed as Secrets. Application services shall have no AWS access. | IAM policy review lists exactly these grants; Pulumi state contains no access key material; a service pod fails an AWS call. | E1, E2 | bootstrap |
| FR-6 | The AWS surface beyond compute shall be limited to the services approved under decision D1 (security baseline, Secrets Manager, EventBridge, SNS only as an email channel, Cost Explorer, Resource Explorer, CloudWatch alarms for EC2 recovery and billing, SES only if a service sends email, ACM only if CloudFront returns). SQS shall be removed entirely, including the bootstrap alert queue, after one test event has reached a GitHub workflow through the interim path (email or EventBridge API destination to `repository_dispatch`). | Resource inventory matches the list; a test EventBridge event triggers a workflow run; no SQS queue remains after P5. | E1, E9, E11, E30 | bootstrap |
| FR-7 | User data shall install the pinned k3s. An idempotent first-boot script on the server node shall, after k3s is Ready, apply Argo CD in core mode, the AppProjects, the root Application, the Argo CD GitHub App repository credential and the sealing key. The agent shall join with a token read from Secrets Manager. After first boot everything shall be applied by Argo CD. | Running the script twice changes nothing; a rebuilt cluster reaches a healthy root Application without any manual `kubectl apply`; the sealing key installed equals the stored key. | E1, E4 | bootstrap |

Scenarios and automation for area A:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Stack apply | Test stack applies on merge; prod applies after approval | Plan with a `replace` of an Elastic IP is rejected by CrossGuard | The first prod apply with the Route53 zone import in the same plan shows zero diff | A failed apply leaves protected resources intact; re-run the saved plan; no human `pulumi up` in CI |
| Spot interruption | Instance stops and restarts, volume and IP survive | Spot capacity stays unavailable | Interruption during a PostgreSQL write | Rebuild from git and restore from S3 (3 days PITR) by re-running the `test` stack (R18) |
| Prod node loss | EC2 recovery returns the same instance | Server node lost, so the API is unavailable and the out-of-service taint cannot be applied | Both nodes fail at once | Wait for EC2 recovery; if the zone is down, rebuild in another AZ from S3 in 1 to 2 hours (R19) |
| Admin access | `kubectl` through SSM port-forward | SSM unavailable | A CI job needs the API | CI never needs the API (pull-based). EC2 console and break-glass runbook (R32) |

Automation denominator, area A: automated are stack apply after approval, drift detection, instance recovery, snapshot lifecycle, first-boot installation (7 of 11 listed operations). Human-only are prod apply approval, IAM key creation outside Pulumi, the break-glass console access and the ownership-changing imports (4 of 11).

### Area B. k3s clusters (E1, E29)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-8 | k3s shall be pinned in the Pulumi stack with secrets encryption on, ServiceLB kept, and the embedded kube-router NetworkPolicy controller on. In prod `--etcd-s3` shall write a snapshot every 6 hours and keep 14 days. The etcd restore (`--cluster-reset-restore-path`) shall be a documented runbook that is tried in P1. | Snapshots appear in the `etcd-snapshots` prefix at the stated interval; a restore into a scratch server is recorded in P1. | E1, E29 | bootstrap |
| FR-9 | k3s upgrades shall run from git through `system-upgrade-controller` Plans: test first, prod two weeks later, server before agent, one minor at a time, with an etcd snapshot taken before each prod upgrade. A new Kubernetes minor shall be adopted within 90 days of its k3s release. | Plan objects in git; prod upgrade record shows the snapshot id; the age of the pinned minor is checked in CI. | E4, E29 | bootstrap |
| FR-10 | A node-loss runbook shall cover EC2 recovery and the `node.kubernetes.io/out-of-service=nodeshutdown:NoExecute` taint (applied only after a human confirms the instance is stopped, removed when the node returns). Data pods (PostgreSQL, Kafka, Valkey) shall be pinned to the agent by label `vilna.io/data=true`. The node-loss drill shall run on real prod in P1 by stopping each node in turn. | The drill record shows measured RTO for each node; RTO lies in 5 to 15 minutes for unclean loss. | E29, E1 | bootstrap |
| FR-11 | A runbook shall add an extra Spot agent by one stack change; the agent joins with the existing token; only stateless pods tolerate its taint. cluster-autoscaler shall be available only as an optional client switch. | A dry run in test adds and removes the agent; no autoscaler is installed by default. | E1, E29 | bootstrap |

Scenarios and automation for area B:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| etcd snapshot | Snapshot every 6 h in S3 | Instance profile loses S3 write | Restore into a fresh server | Alert on missing snapshot; restore from the previous snapshot; control-plane RPO is 6 h |
| k3s upgrade | Test then prod two weeks later | Upgrade breaks the server | Upgrade during a canary | Restore from the pre-upgrade snapshot; pods keep running while the server is down |
| Out-of-service taint | Stateless pods move at once | Taint applied while the instance is still running | Server node lost, API unreachable | Taint needs the API, so wait for EC2 recovery (R16, R17) |

Automation denominator, area B: automated are snapshots, upgrade Plans after the git merge and EC2 recovery (3 of 6). Human-only are the out-of-service taint decision, the etcd restore and the confirmation that an instance is stopped (3 of 6).

### Area C. CloudNativePG, PgBouncer, backup and PITR (E2, E22, E25, E31, E34)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-12 | One CloudNativePG cluster `pg` per environment shall run PostgreSQL 19 with one instance (test and prod), `io_method = worker`, data checksums on, gp3 storage through `local-path` on the node volume, `shared_buffers` about 25 % of the pod memory limit, the image pinned by full tag, and in prod pinned to the data node. | The cluster spec shows these settings; spike E25 passes; `SHOW data_checksums` returns `on`. | E2, E25 | bootstrap |
| FR-13 | Each service shall have one database and one login declared in the cluster spec (`core`, `users`, `gateway`); `CONNECT` shall be revoked from `PUBLIC`. Role passwords shall be SealedSecrets in `databases`, copied by kubernetes-replicator only into the owning service namespace. A new service shall add one entry by pull request. | A test connects as each login and fails to read the other two databases; the password Secret exists in exactly the owning namespace. | E2, E25, E4 | bootstrap |
| FR-14 | The CNPG Pooler (PgBouncer, type `rw`, transaction mode) shall serve user-service and core-service; the gateway shall connect directly to the instance in session mode (advisory locks, `LISTEN` and `NOTIFY`). notification-service shall have no database. | Spike E25 shows both PHP services passing prepared-statement and no-session-state tests through the Pooler, and the gateway holding an advisory lock and receiving `NOTIFY` on a direct connection. | E2, E25, E21 | bootstrap, user, core, gateway |
| FR-15 | Backups shall use the pgBackRest CNPG-I plugin (Barman Cloud plugin as fallback) with continuous WAL archiving and a daily base backup to S3 or an S3-compatible store; PITR retention shall be 14 days in prod and 3 days in test. Spike E31 shall test PITR to a timestamp, WAL archive lag under write load, the plugin upgrade path, and failure behaviour (S3 unreachable, full disk, killed sidecar). | A PITR restore to a chosen timestamp succeeds in P1; an alert fires on WAL archive lag; the spike record names the chosen plugin. | E2, E31 | bootstrap |
| FR-16 | The first restore drills shall be manual in P1: restore the latest `pg` backup into a scratch CNPG cluster, run row-count and checksum checks and a smoke query on every service database, delete the scratch cluster. From P3 a monthly CronJob (`databases/restore-drill`) shall run the same drill and report to alert-bridge, which opens or updates a GitHub issue labelled `restore-drill`. A failed drill shall page the agents like any alert. | Drill records for P1; one `restore-drill` issue per month from P3; failed-drill alert test. | E22, E2, E9 | bootstrap |
| FR-17 | Local, CI and test shall run PostgreSQL 19 from P0 on CloudNativePG 1.31. Prod shall run PostgreSQL 19 only when 19.1 or later is released and CloudNativePG 1.31 is stable. If a gate is not met when prod data moves (P3), prod shall start on PostgreSQL 18 and later move to 19 with in-place `pg_upgrade`. | Gate decision recorded at the start of P3; compose and CI files reference PostgreSQL 19. | E2, E25 | bootstrap, user, core, gateway |
| FR-18 | core-service shall follow the shard-ready rules from the first migration: `tenant_id` in every key, one tenant filter (Doctrine filter and API Platform extension), ULID ids, no cross-tenant joins on request paths. core-service CI shall run its migrations on a `citusdata/citus` container, call `create_distributed_table` and `create_reference_table`, and fail if the schema is not shard-ready. The scale-out path (CNPG replicas, read routing, a bigger instance, a service on its own cluster, Citus write sharding) shall be documented and taken only when measured load needs it. | The Citus guard job is a required check in core-service; a deliberately non-conforming migration makes it fail. | E34, E2 | core, bootstrap |

Scenarios and automation for area C:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Login isolation | Each login reads only its database | A login queries another database | A superuser password is requested by a service | Connection refused; superuser Secrets are never copied |
| Pooler | PHP services run in transaction mode | Code relies on session state or advisory locks | Gateway tries the Pooler | Service connects directly (R24 fallback); gateway always direct |
| Backup | WAL and base backups reach S3 | S3 unreachable or disk full | Plugin upgrade during archiving | Alert on archive lag; fall back to the Barman plugin if the spike fails (R35) |
| Restore drill | Scratch cluster passes checks | Backup restores but checksums differ | Prod scratch cluster uses about 1 GB of spare memory | Issue opened, agents paged; PITR and base backups reviewed |
| Single instance outage | Recovery in 5 to 15 minutes | Lost volume | Replica added (`instances: 2`) | Restore from pgBackRest (RTO measured in P1); R37 accepted |
| PostgreSQL 19 gate | 19.1 and CNPG 1.31 stable | Gate not met | Gate met after prod data moved on 18 | Prod on 18, in-place `pg_upgrade` later (R40) |

Automation denominator, area C: automated are WAL archiving, daily base backups, monthly restore drill (from P3), alerting, isolation and pooler tests in CI (6 of 9). Human-only are the creation and sealing of S3 keys and role passwords, the manual drills in P1, and the PostgreSQL 19 gate decision (3 of 9).

### Area D. Edge, DNS and TLS (E3, E26, E16)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-19 | Spike E26 shall evaluate agentgateway first, then Traefik, then Envoy Gateway against: HTTPRoute weights drivable by the Argo Rollouts Gateway API plugin, TLSRoute passthrough, PROXY protocol v2 upstream, SSE idle timeouts, a local rate limit, arm64 images and Gateway API conformance level. The result shall be recorded as an ADR. | ADR exists with a result per criterion and the chosen edge. | E26, E3 | bootstrap |
| FR-20 | The edge shall be exposed by k3s ServiceLB (type LoadBalancer, `externalTrafficPolicy: Local`) on ports 80 and 443 of each node's Elastic IP, with one edge replica in test and one per node in prod. `edge.mode=hostPort` shall be a values switch only; a ValidatingAdmissionPolicy shall limit `hostPort` to 80 and 443 in the `edge` namespace. | Both Elastic IPs answer on 443; a pod outside `edge` that requests `hostPort` is rejected. | E3, E4 | bootstrap |
| FR-21 | `api.<domain>` shall use TLS passthrough with PROXY protocol v2 to api-gateway-service, which terminates TLS itself with a cert-manager certificate that it mounts and reloads on renewal, and takes the client address from the PROXY header. | The gateway sees the real client address in a test request; a renewed certificate is served without restart. | E26, E16, E3 | bootstrap, gateway |
| FR-22 | `app.<domain>`, the apex and `www` shall be served by the edge with an `HTTPRoute` to static-web-server pods with TLS ended at the edge. `flags.<domain>` shall route only `POST /ofrep/v1/evaluate/*`, with a local rate limit and CORS for the app and site origins. Platform UIs and the kube API shall not be exposed. | Requests to other flag paths return an error; the flag-definition endpoint is not reachable; a scan finds no platform UI. | E3, E9, E18, E19 | bootstrap, crm, website |
| FR-23 | Route53 shall hold static multivalue A records (TTL 60 s) owned by Pulumi for `api`, `app`, apex, `www` and their test twins, with two health checks (10 s interval, 3 failures) on the prod Elastic IPs. The hosted zones and all records shall be imported with a zero-diff preview. | `dig` for every record before and after import returns identical answers; a stopped node drops out of DNS in about 30 s plus TTL. | E3, E1 | bootstrap |
| FR-24 | cert-manager shall issue Let's Encrypt certificates by HTTP-01 through the edge, with staging and prod issuers in test and the prod issuer in prod, and with no cloud credentials. Port 80 shall answer only the ACME challenge and a redirect for `api.<domain>`. DNS-01 and a private CA shall be client switches only. HTTP/3 shall be off. | Certificates issue for each host; the issuer has no secret reference; an expired certificate alert fires 14 days before expiry (Assumption: the 14-day lead time). | E3, E4 | bootstrap |
| FR-25 | Long-lived SSE and WebSocket routes shall have an idle timeout longer than the heartbeat; for `api.<domain>` this is the TCP idle timeout of the passthrough listener. | An SSE client stays connected across two heartbeat intervals through the edge. | E26, E17, E18 | bootstrap, notif, crm |

Scenarios and automation for area D:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Passthrough | Client address seen by the gateway | Gateway cannot read PROXY v2 | Certificate renewal during traffic | E16 feature gap blocks P2 entry; the edge fallback ADR is used (R25) |
| DNS failover | Dead node leaves DNS in about 30 s plus TTL | Client caches the dead address | Both addresses fail | Up to about 2 minutes of partial impact accepted (R20) |
| ACME | HTTP-01 succeeds | Port 80 blocked | Rate limit at Let's Encrypt | Staging issuer used in test; renew early |
| Static host | HTTPRoute serves site | Route points at a missing service | Parallel host `app-k8s.<domain>` during cutover | Remove route; DNS rollback (area O) |

Automation denominator, area D: automated are certificate issue and renewal, health checks, DNS record changes after a reviewed Pulumi plan, edge conformance tests (4 of 6). Human-only are the edge ADR decision and the first zone import (2 of 6).

### Area E. Add-ons, version pins, tenancy (E4, E7)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-26 | Every add-on shall be pinned in one file `platform/versions.yaml` (chart version, chart digest, app image digests). Floating versions shall be rejected. A version shall be at least 14 days old when adopted. Renovate shall open one pull request per bump, and CI shall render and diff test and prod output, run `kubeconform` and run policy fixture tests. | CI fails on a floating version or an age under 14 days; the rendered diff is posted on the PR. | E4 | bootstrap |
| FR-27 | The add-ons of §3.3 shall be installed by Argo CD from `platform/addons/*` with the retention and replica values given there (VictoriaMetrics 7 d prod and 3 d test; VictoriaLogs 3 d and 2 d; edge 2 replicas in prod; all others 1). | Each Application is Healthy; values match the table of §3.3. | E4, E9 | bootstrap |
| FR-28 | The platform repository shall use the same promotion model as services: the test Argo CD tracks `main`, the prod Argo CD tracks `deploy/prod`, soak is 24 h, and every service Rollout in test shall stay healthy during that soak. Platform and service promotions shall never overlap. | A platform bump reaches prod only after the soak record; `promote.yml` blocks a service promotion while bootstrap `deploy/prod` is mid-change. | E4, E8 | bootstrap |
| FR-29 | Every service shall have its own namespace named after the service, a default-deny NetworkPolicy plus an egress template by destination class (DNS; in-cluster namespace selectors per port; external providers on 443 and 587 for pods labelled `vilna.io/egress=external` excluding RFC1918, link-local and the VPC CIDR; no rule for `169.254.169.254`), a ResourceQuota, a LimitRange, Pod Security Admission `restricted`, labels `vilna.io/env`, `vilna.io/team`, `vilna.io/tier=service`, and its own Argo CD AppProject that may write only to its namespace and to three kinds in `kafka`. | A denied connection fails in a CI test; positive egress tests (metrics and log push, flag evaluation, SMTP, route Job, S3 backup) pass; an AppProject write outside its scope is rejected. | E4, E7, E5 | bootstrap |

Scenarios and automation for area E:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Version bump | Merged to main, soaks, then deploy/prod moves | Floating or fresh version | Bump of the edge during a canary | Revert the bump PR; ref reset |
| Default deny | Allowed flows work | Unlisted flow blocked | FQDN egress needed | A CNI with FQDN policy is a recorded decision, not an assumption |
| Soak | Healthy 24 h | A consumer Rollout unhealthy | Weekend merge | Promotion waits; `hold-prod` |

Automation denominator, area E: automated are version-bump pull requests, render and fixture tests, sync, retention and policy enforcement (5 of 6). Human-only is the merge approval of a platform bump (1 of 6).

### Area F. Kafka and Valkey (E5, E27)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-30 | Kafka shall run as a plain StatefulSet from the umbrella chart: one KRaft combined broker, official `apache/kafka` JVM image pinned by digest, heap 512 MB to 1 GB, read-only root filesystem with emptyDir for logs and `/tmp`, 20 GB on the data volume, RF 1 and min ISR 1, internal listeners only, pinned to the data node in prod. No operator shall be installed. `apache/kafka-native` shall be used only in local k3d. | Pod spec shows the settings; no Strimzi CRD exists; no external listener exists. | E5, E27 | bootstrap |
| FR-31 | The library chart shall render a `kafka-provision` Job (Argo CD hook before workloads) from `kafka.topics`, `kafka.users` and `kafka.acls`: idempotent, creates topics and alters configs, creates SCRAM-SHA-512 users, adds ACLs, never deletes and never reduces partitions, and refuses names without the owning service prefix (checked again in `service-ci.yml`). Auth shall be SASL SCRAM over TLS with certificates from the cert-manager CA `kafka-ca` and `StandardAuthorizer` denying by default. | The Job run twice makes no change; a SCRAM login works; an ACL denies a write outside the service prefix (P1 exit test). | E27, E5, E7 | bootstrap |
| FR-32 | Topic names shall follow `<producer-context>.<stream>.v<major>` (`notifications` grandfathered, one partition). Events shall use one envelope, versioned as a JSON schema in `contracts/event-envelope/`, with UUID v7 event ids, key = aggregate id, retry and DLQ topics `<topic>.retry` and `.dlq`, additive changes only (N and N-1). A transactional outbox shall be required for any topic whose consumers hold state or are authoritative (`user.events.v1`, `iam.*`). | Schema lint in CI; an outbox test in the PHP transport and Rust template. | E5, E12, E13 | bootstrap, php-tpl, rust-tpl |
| FR-33 | Kafka recovery shall use outbox replay plus daily DLM snapshots (7 days) of the data volume. A restore drill (delete the cluster in test, restore from snapshot or re-produce from the outbox, check gateway state) shall pass in P1. The Kafka Connect S3 sink shall be off by default and a values toggle. | Drill record; the toggle is off in default values. | E5, E27, E29 | bootstrap |
| FR-34 | Two Valkey instances per environment shall run: `valkey` (standalone; ACL user and key prefix per service: `us:`, `cs:`, `rl:`) and `valkey-history` (1-shard cluster mode, prefix `nh:`), `maxmemory` about 100 MB each. | Each consumer connects with its own ACL user and cannot touch another prefix; a Valkey outage test shows each consumer tolerates it. | E5 | bootstrap, user, core, gateway, notif |

Scenarios and automation for area F:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Provision Job | Topics and users created | Topic name lacks prefix | Job runs twice, or a topic already exists with other config | Job refuses; CI repeats the check; removal is a runbook step |
| Broker loss | Pod restarts in place | Lost volume | Writes during recovery | Writes stop until recovery (accepted); RPO 24 h without outbox, RTO 5 to 15 minutes for node loss and 4 hours for a lost volume |
| Valkey loss | Services keep working | History lost | Read and delete state lost | History rebuilds from Kafka; mark and delete state is lost (accepted) |

Automation denominator, area F: automated are provisioning, snapshots, outbox replay and drills in test (4 of 6). Human-only are sealing Kafka credentials and the removal of topics, users and ACLs (2 of 6).

### Area G. Supply chain (E6, E24, E4)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-35 | The reusable `service-publish.yml` shall build multi-arch images (linux/amd64 and linux/arm64), generate an SBOM (syft) and SLSA provenance, push `ghcr.io/vilnacrm-org/<svc>@sha256`, sign image and chart with cosign keyless and with a cosign key, attest SBOM and provenance, push the OCI chart `oci://ghcr.io/vilnacrm-org/charts/<svc>`, and open a release pull request that writes `deploy/chart/release.yaml`. | A published digest verifies with both signatures; the release PR changes only `release.yaml`. | E6 | bootstrap, all service repos |
| FR-36 | policy-controller `ClusterImagePolicy` shall verify the certificate SAN of `service-publish.yml@refs/heads/main`, the GitHub OIDC issuer, the source repository (exact match to the deployable-repo list), the source ref `refs/heads/main` and the trigger `push` from the signed provenance. If a check cannot be expressed, it shall move into the release-PR required workflow and be recorded. | P1 test admits a main push of a listed repository and rejects a branch build, an unlisted repository and a `workflow_dispatch` run, and rejects an unsigned image. | E6 | bootstrap |
| FR-37 | ValidatingAdmissionPolicies shall enforce, in namespaces labelled `policy.sigstore.dev/include=true`: `@sha256` image references, no `:latest`, resource requests, non-root, read-only root filesystem, and rejection of a Secret with data created by the Argo CD application controller from a service repository. A narrower policy shall cover platform add-ons (digest pins, upstream signatures where published, documented exemptions). Policies shall warn in P1 and enforce from P2 in both clusters. The PDB rule (replicas at least 2) shall be a render-time check in `service-ci.yml`. | Fixture tests in k3d give admit or deny for each fixture; every add-on runs under enforcement at P2 exit. | E6, E4 | bootstrap |
| FR-38 | Sealed Secrets shall use one bring-your-own fixed key per environment, generated once, stored offline (two custodians) and in Secrets Manager under `/bootstrap-infrastructure/sealing-key/<env>` (KMS), with `--key-renew-period=0`. Test and prod keys shall differ. Rotation shall be a written manual runbook. | A rebuilt cluster unseals an existing SealedSecret; renew period is 0. | E4, E1 | bootstrap |
| FR-39 | Every base image (FrankenPHP with `ext-rdkafka`, the Rust images, Node images, static-web-server) shall be verified on arm64 in P0, and every published image shall be multi-arch. | CI matrix builds and smoke-tests both architectures. | E24, E6 | bootstrap, all service repos |
| FR-40 | Base images shall be pinned by digest. Trivy shall run in CI and block on critical findings. Dependency updates shall cover actions, Docker, Helm, cargo, composer, bun and pip. GHCR images and charts shall be public. ECR shall be used nowhere; ECR repositories shall be removed after the last images are copied to GHCR by digest. | CI gate; no ECR reference in the organisation; admission policy rejects ECR images. | E6, E11 | bootstrap, all service repos |

Scenarios and automation for area G:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Admission | Signed main image admitted | Unsigned image; branch build; unlisted repo | Upstream add-on image cannot be non-root | Rejected pod; documented exemption for add-ons |
| Keyless offline | Key signature verifies with custom trust root | Client has no Rekor access | Fulcio certificate expired but Rekor entry valid | Use the key authority (§3.12) |
| Sealing | Existing secret unsealed after rebuild | Key lost | Key leaked | Offline and Secrets Manager copies; rotation runbook (R12) |

Automation denominator, area G: automated are build, scan, sign, push, admission and fixture tests (6 of 8). Human-only are sealing keys, key custody and rotation (2 of 8).

### Area H. Charts (E7, E23)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-41 | The library chart `vilna-service` shall render from values a Rollout (canary, `maxUnavailable: 0`), Service, ServiceAccount, ConfigMap, HPA, PDB, NetworkPolicy, ServiceMonitor, PrometheusRule, hostname topology spread, probes, `preStop` sleep, a grace period greater than preStop plus drain, a PreSync migration Job, worker Deployments, the `kafka-provision` Job, an optional flags ConfigMap, the `route-register` Job template, the runtime-config init-container pattern, and an `HTTPRoute` for edge-routed web services. It shall have helm-unittest tests and be published to the public OCI registry. | helm-unittest passes; `helm template` of a minimal service passes the admission fixtures. | E7 | bootstrap |
| FR-42 | The umbrella chart `vilna-platform` shall install on any conformant cluster, read pins from `versions.yaml`, accept `global.imageRegistry`, and expose switches for storage class, exposure mode, DNS, TLS issuer, backup S3 endpoint, cloud credentials, autoscaler, NetworkPolicy, signatures, flags retriever, messaging and CDN. | Rendered output for each switch passes `kubeconform`. | E7, E23 | bootstrap |
| FR-43 | Every service shall meet the zero-downtime baseline: 2 replicas in prod and 1 in test; PDB; hostname spread; startup, readiness and liveness probes where liveness does not depend on downstream services; `preStop` and grace longer than drain plus endpoint removal; canary `maxUnavailable: 0` with AnalysisRuns; expand-only migrations as a PreSync Job with contract in a later release; N and N-1 API and event compatibility; new behaviour behind an OpenFeature flag. Chart templates shall be named `*.yaml`; a maintainer shall add one ignore rule for `deploy/chart/templates/**` to the protected lint configuration in each template and in notification-service. | Rendered chart checks; rolling-restart-under-load test; lint rule PR merged under the approval label. | E7, E17 | bootstrap, all service repos |

Scenarios and automation for area H:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Values contract | Valid values render | Missing required value fails schema | `values-prod.yaml` first exercised in prod | CI renders prod and diffs; prod canary aborts |
| Template sync | Chart updates arrive in service repos | Sync overwrites `values-*.yaml`, `release.yaml`, `sealed/` | New service from template | `.templatesyncignore` covers them; sync tested in P1 (R11) |

Automation denominator, area H: automated are render, lint, unit tests and publish (4 of 5). Human-only is the protected lint-rule change (1 of 5).

### Area I. Argo CD discovery, promotion and rollback (E8, E7)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-44 | `platform/applicationsets/services.yaml` shall use a matrix of an SCM Provider generator (org `VilnaCRM-Org`, read-only Argo CD GitHub App) and a git files generator reading `deploy/chart/release.yaml` at `main` (test) or `deploy/prod` (prod), creating Application `<service>-<env>` with one OCI source at the version and digest of `release.yaml`, copying the generator SHA into the annotation `vilna.io/source-sha`. The explicit allow-list is `platform/projects`; a CI check keeps the SCM filter and AppProject files equal. Sync shall be automated with `selfHeal`, prune limited to owned resources, server-side diff. If the pinned Argo CD cannot pin Helm OCI charts by digest, a PreSync check shall compare digests. | A repository without an AppProject is rejected at sync; every Application carries the annotation; digest check verified in P2. | E8 | bootstrap, all deployable repos |
| FR-45 | The whole deploy configuration (`templates/`, `values*.yaml`, `values.schema.json`, `sealed/<env>`) shall travel inside the signed OCI chart, and git shall carry only `release.yaml`, written only by the org GitHub App via the release pull request. A required workflow `service-ci.yml` run from bootstrap shall verify that the author is the org GitHub App bot account and that only `deploy/chart/release.yaml` changed; a ruleset shall require it and require a PR for `main`. A newer release PR shall supersede older open ones. One narrow second case shall be allowed: a `flag-kill` PR from alert-bridge changing only `deploy/flags/prod.yaml` and only disabling flags. | A human PR that edits `release.yaml` fails; a release PR with other changes under `deploy/chart/**` fails. | E8, E6 | bootstrap, all service repos |
| FR-46 | Prod shall deploy the protected branch `deploy/prod`, which only the org GitHub App fast-forwards, to the newest commit of `main` with `deploy/test=success`, a revision-based soak elapsed (default 2 h of healthy AnalysisRuns with minimum traffic met; never configurable below 1 h), the org-wide e2e suite green, no open `hold-prod` issue, and no `deploy/prod=failure` status on it. The App shall tag it `prod/<YYYYMMDD>.<n>`. Argo CD Notifications shall post `deploy/test` and `deploy/prod` against the SHA in `vilna.io/source-sha`. Test shall run continuous synthetic k6 load at least twice the AnalysisTemplates' minimum-traffic thresholds. | Promotion record per release; a commit that changes no manifests inherits the running revision's soak; a stalled gate is never reported as success. | E8, E9 | bootstrap, all service repos |
| FR-47 | A prod analysis failure shall abort to the stable ReplicaSet; `service-rollback.yml` shall reset `deploy/prod` to the previous `prod/*` tag; the App shall set `deploy/prod=failure` on the bad commit and open a `hold-prod` issue. `promote.yml` shall treat `deploy/prod=failure` as a permanent exclusion of that commit and every earlier commit, and shall not promote while any `hold-prod` issue is open; only a human closes the hold. A maintainer shall be able to dispatch `service-rollback.yml` with a previous tag; it shall take effect within one Argo sync (under 3 minutes). | Rehearsal in P2: abort, reset, block and hold are exercised on real prod with the App moving the ref; the next scheduled run does not re-promote. | E8 | bootstrap, all service repos |
| FR-48 | Analysis shall use three AnalysisTemplates (`error-rate`, `latency-p95`, `restarts`) on the recording rules `service:http_error_ratio:rate5m`, `service:http_server_request_duration_seconds:p95_5m` and `service:container_restarts:increase15m`, each requiring minimum traffic. A step shall return to the previous weight or stable revision on: 5xx ratio above max(0.5 %, 2 times baseline) over 5 min; p95 above 1.5 times baseline over 10 min; any restart in 15 min for the new revision; any SLO burn-rate alert; two failed synthetic probes; Kafka lag above threshold for 10 min. No data or too little traffic shall be Inconclusive: it pauses and never promotes. | P1 Rollouts dry run: good gives Successful, bad gives Failed, no data gives Inconclusive. | E8, E9, E7 | bootstrap, all service repos |
| FR-49 | The gateway route set (`deploy/routes/<service>.json`) shall be applied by the `route-register` Job as the last canary step after `setWeight: 100` (an Analysis with a Job metric), authenticating to the management API with a gateway-trusted ServiceAccount token (TokenReview) or, as fallback, SealedSecret credentials from the bootstrap Job. `iam-bootstrap` shall be an always-enabled, idempotent Job with `bootstrap.adminUserId` per environment. Route files shall be N and N-1 compatible. | A route to a path served only by the new revision appears only after promotion; the Job is a no-op when unchanged. | E16, E7, E8 | gateway, all service repos |

Scenarios and automation for area I:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Promotion | Soaked commit promoted | Open `hold-prod`; failed e2e; fresh revision | Busy `main`: newest already-soaked commit chosen | Promotion waits; a human closes holds |
| Canary | All steps pass | 5xx above threshold | Too little traffic | Abort to stable; Inconclusive pauses |
| Release PR | App bot PR changing only `release.yaml` | Human edits `release.yaml`; PR touches other chart files | Two merges close together | Older release PR superseded |
| Rollback | Tag reset in under 3 minutes | Previous tag missing | Migration already contracted | Forward fix by flag or revert; expand and contract rule prevents a destructive migration in one release |
| Expedited path | n/a (deferred) | n/a | Hotfix | Waits at most the 1 h minimum soak unless a human closes the hold (known gap) |

Automation denominator, area I: automated are release PRs, merge by the App, soak checks, promotion, abort, ref reset on failure, status posting and blocking (8 of 10). Human-only are closing a `hold-prod` issue and dispatching a manual rollback (2 of 10).

### Area J. Observability, alerting and feature flags (E9, E28)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-50 | VictoriaMetrics single node, vmagent, vmalert, Alertmanager, the VictoriaMetrics operator (CRDs for `ServiceMonitor` and `PrometheusRule` only), VictoriaLogs and Vector shall run with retention 7 d metrics and 3 d logs in prod, 3 d and 2 d in test, and 10 GB volumes each in prod. Traces are deferred; services shall propagate W3C trace context and write the trace id to the log line. | Retention values in config; a log line carries a trace id. | E9 | bootstrap, all service repos |
| FR-51 | alert-bridge (Rust) shall receive the Alertmanager webhook and open a GitHub issue with the query result and a VictoriaLogs excerpt attached at fire time. AWS-side events (Budgets, Cost Anomaly Detection, GuardDuty) shall reach people by email or by an EventBridge API destination to `repository_dispatch` until an SNS ingest exists. | A test alert yields one issue with evidence; a test AWS event runs a workflow. | E9 | bootstrap |
| FR-52 | Services shall use OpenFeature SDKs with the GO Feature Flag provider (OFREP) pointed at the in-cluster relay proxy (`flags` namespace, 1 replica, no database, no UI). Flag definitions shall be `deploy/flags/test.yaml` and `deploy/flags/prod.yaml` in each service repository, read by the relay `github` retriever (poll about 60 s) with a read-only token SealedSecret. Flags shall change only by pull request by the team lead and maintainers; a required check `flags-lint` (schema, default variation off, no flag removed while code references it) shall run on every flags PR. The code default of every flag shall be off. The PHP, Rust and JS providers shall be proven in spike E28. | A flag PR takes effect within minutes without deploy; relay outage leaves new behaviour dark; spike record lists a provider per language. | E9, E28 | bootstrap, all service repos |
| FR-53 | The exposure ladder QA, 1, 5, 25, 50, 100 per cent shall be one PR per flag committing scheduled rollout steps or a progressive ramp. Guardrails shall be evaluated by vmalert queries on the exposed cohort; on a breach alert-bridge shall open a `flag-kill` PR disabling the flag in `prod.yaml`, which the App merges when `flags-lint` passes. A/B tests shall use experimentation rollouts and the data exporter (Kafka topic `flags.evaluations.v1` or S3); the analysis job is deferred. | A forced breach in test results in a merged kill PR within a few minutes. | E9, E28 | bootstrap, all service repos |
| FR-54 | External probes shall consist of Route53 health checks (prod), k6 CronJob probes (one request per route per minute in prod), and the website scheduled uptime check kept as an out-of-cluster check. CloudWatch EMF metrics, Synthetics, dashboards and alarms shall be removed (CloudWatch keeps only the EC2 recovery and billing alarms). | A failed probe raises an alert; no EMF code remains in the PHP services. | E9, E14, E15, E19 | bootstrap, user, core, website |

Scenarios and automation for area J:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Alert | Alert opens an issue with evidence | Evidence query fails | Alert storm | Alertmanager groups and de-duplicates; issue still opens |
| Flag change | PR merged, effective in minutes | `flags-lint` fails (flag removed while referenced) | Relay outage | Code default off keeps behaviour dark |
| Guardrail | Breach opens `flag-kill` PR | App cannot merge (check fails) | Kill takes minutes, not seconds (R26) | Maintainer merges manually |
| Logs | Logs reach VictoriaLogs | Vector down | Gateway audit lane using Loki push | VictoriaLogs accepts the Loki push API |

Automation denominator, area J: automated are alerting, evidence, probes, guardrail kill PR and merge, flag evaluation (6 of 8). Human-only are flag authoring and ladder changes by the team lead, and the sealed relay token (2 of 8).

### Area K. Local development (E10)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-55 | `local/` shall start the whole product in k3d with the slim platform and a registry: `local/k3d/cluster.yaml`, a root `Tiltfile` that includes each service fragment, and `local/services.yaml` listing repositories and sibling checkout paths. Hosts shall be `*.localhost`. The same CloudNativePG, Kafka and Valkey charts and the same `versions.yaml` pins shall be used with one instance each, seed data and no backups. Secrets shall be plain Secrets labelled `vilna.io/dev-secret: "true"`. No AWS shall be required. Assumption: a cold start completes within 15 minutes on a developer machine with images already built or cached. | A new developer machine reaches a working `crm.localhost` and `api.localhost` through one documented command; the local pins equal the test pins. | E10 | bootstrap, all service repos |

Scenarios and automation for area K:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Local start | Whole product runs | Missing sibling checkout | amd64 and arm64 hosts | Tilt reports the missing repository; images are multi-arch |
| Local secrets | Dev secrets generated | Dev secret in prod | n/a | Admission rule rejects Secrets with data created by Argo CD from service repos |

Automation denominator, area K: automated are cluster creation, builds and seed data (3 of 3). No human-only step.

### Area L. Per-service migrations (E12 to E20)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-56 | notification-service (pilot, P2) shall move onto `vilna-service`, rename `*.yaml.txt` after the approved lint rule, add `values-local`, `values-test`, `values-prod`, `release.yaml` and a Tilt fragment; declare topic `notifications` (1 partition, RF 1) and a SCRAM user with Read and Describe on `iam.events.v1`, Read on group `notification-history` and Read, Write and Describe on `notifications`; become a Rollout (canary 25, 50, 100 with analysis between steps, slow scale-down, 60 s preStop and grace budget); pass the rolling-restart-under-load test and a capacity measurement on the test node; register its route; and promote to prod after e2e (issue 25). Changes shall be coordinated with the session that owns notification-service pull requests. | Pilot promoted only through git; rolling restart loses no events; capacity measurement recorded. | E17 | notif |
| FR-57 | api-gateway-service (P2) shall remove SQS and the `AWS_REGION` requirement, adopt `service-publish.yml`, convert `deploy/kubernetes/*.yaml` into the thin chart keeping the ADR 0028 invariants as helm-unittest tests with the single-AZ values (2 replicas in prod, 1 in test, hostname spread `ScheduleAnyway`, `READINESS_AZ_FLOOR=1`, no node-pool selector), move Strimzi, Valkey, Loki and Alloy platform YAML out (VictoriaLogs and Vector replace Loki and Alloy), drop the mesh listener, accept PROXY protocol v2, mount and reload the cert-manager certificate, accept the gateway-trusted ServiceAccount token for route registration, run `iam-bootstrap` as an idempotent hook, set `terminationGracePeriodSeconds` to at least 120 s, and measure capacity on the test node and again on prod before exposure. | helm-unittest invariants pass; the gateway serves TLS passthrough on prod with the real client address; capacity measured. | E16 | gateway |
| FR-58 | user-service (P3) shall: become production-ready (non-root, slim runtime, no composer or git in the image, no baked `.env`, `/healthz` liveness, `/api/health` readiness, timeouts, keys from a Secret); make consumers idempotent; use the shared PHP Kafka transport with retry and DLQ topics keyed by user id and publish `user.events.v1`; replace EMF with Prometheus metrics or OTLP; replace the SQS health check with a Kafka metadata check; log JSON at info with PII scrubbing; use mail through `MAILER_DSN`; remove `aws/aws-sdk-php`, `amazon-sqs-messenger` and `amazon-mailer`; use OpenFeature with GO Feature Flag; add chart, values, Tilt fragment, route file and CORS values; and run Behat and integration suites on PostgreSQL 19. | No SQS, EMF or AWS SDK left; image scan passes; suites green on PostgreSQL 19. | E14 | user |
| FR-59 | core-service (P3) shall clear security issues 330, 332, 335, 343 and 344 before any public route or prod promotion; remove Mercure; use plain HTTP :8080; keep secrets out of the image; move to Kafka with UUID v7 event ids, `auto_setup: false` and idempotent consumers; add the missing worker; use Prometheus metrics; use the standalone Valkey with no code change; add chart and values; use OpenFeature flags. | Prod promotion is blocked until the five issues are closed. | E15 | core |
| FR-60 | crm (P4) shall be packaged as an image served by static-web-server with an init container rendering `index.html` and `serve.json` into an emptyDir, remove localhost from the prod CSP baseline, replace the flag source of the HTML-shell runtime block (crm has no GrowthBook) with one flags endpoint setting for the OpenFeature web SDK, remove `REACT_APP_CONTINUOUS_DEPLOYMENT_HEADER_*`, and remove sandbox workflows (decision D3). | Image runs with read-only rootfs; one digest runs in test and prod. | E18 | crm |
| FR-61 | website (P4) shall add a runtime-config seam on the crm pattern, fix `*.localhost` for local, generate the static-web-server configuration (redirects, rewrites, security headers, cache classes) from `config/routes.json` and `config/security-headers.json`, and re-point `verify-edge-allowlist` and `lint-headers` at that configuration. | One digest runs in test and prod; header lint passes on the generated configuration. | E19 | website |
| FR-62 | ui-toolkit shall publish cosign-signed release tarballs with provenance and an automated bump rule for website and crm. It shall not be deployable or discovered. Storybook stays on GitHub Pages. | Release artifact verifies; a bump PR opens for consumers. | E20 | ui-toolkit |
| FR-63 | rust-service-template shall carry the reference layout of §4.2: SQS removal, Kafka through krafka (issue 7), `/metrics`, chart, Tilt fragment, workflows and multi-arch, and propagate it through template-sync. | A generated service passes `service-ci.yml` unmodified. | E12, E24 | rust-tpl |
| FR-64 | php-service-template shall carry the same layout plus the shared Messenger Kafka transport (`ext-rdkafka`), a slim image and probes, consumed by user-service and core-service. | A generated service passes `service-ci.yml`; the transport is consumed by both PHP services. | E13, E24 | php-tpl |

Scenarios and automation for area L:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Pilot | notification-service promoted in test then prod | Canary fails analysis | Valkey loss | Abort or ref reset; history rebuilds from Kafka; read and delete state lost |
| Gateway | TLS passthrough works | PROXY v2 or certificate reload missing | ADR 0028 invariants with new values | Blocks P2 entry (E16); edge fallback |
| user-service | Exposure ladder QA to 100 per cent | Guardrail breach | A1-false: live store found | Flag to 0; A1-false branch (area N) |
| core-service | Promoted after blockers | Blockers open | Slips to end of P3 | Does not block frontends |
| Static sites | Image serves site | Missing hashed asset | CSP change | Asset check before switch |

Automation denominator, area L: automated are chart rendering, CI, publish, release PRs, promotion and capacity tests (all per-repo pipeline steps; 7 of 9 listed per-service tasks). Human-only are the protected lint-rule change, the coordination with the notification-service session, and the product-owner confirmation before an in-app throttle is removed (3 of 9).

### Area M. ORM moves and shard-ready design (E21, E32, E33, E34, E35)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-65 | Spike E21 shall prove Doctrine ORM on PostgreSQL on a slice of each PHP service for: partial unique index on `normalizedEmail`; replacement of the TTL on `PendingTwoFactor` (CronJob or Valkey key with TTL); compare-and-swap as a guarded `UPDATE ... WHERE <guard>` on user-service (it has no version column, and core-service has no compare-and-swap) where zero affected rows is the conflict; the 5 League OAuth persistence adapters and the 5 custom Doctrine types; the custom `UlidRangeFilter` with cursor pagination on `ulid`; the API Platform ORM paginator behind PgBouncer in transaction mode on core-service (not applicable to user-service, which uses `ArrayPaginator`); and that one login cannot read another database. It shall confirm or correct the estimates (E33 3 to 4 engineer-weeks, E32 2 to 3). | Spike report lists each case as pass or fail and the confirmed estimates. | E21 | bootstrap, user, core |
| FR-66 | user-service shall move from Doctrine ODM (MongoDB) to Doctrine ORM on PostgreSQL: 11 collections and 1 superclass become entities and tables, 5 custom types, 7 repositories, 5 League OAuth adapters ported, partial unique index (non-empty values), TTL replacement, compare-and-swap as a guarded conditional write. Tests that pin the current behaviour of the OAuth adapters and the compare-and-swap shall be written before the move. It shall use no session state or advisory locks (Pooler transaction mode) and key by user or organisation id. | Behaviour-pinning tests pass before and after; suites green on PostgreSQL 19. | E33, E14 | user |
| FR-67 | core-service shall move from Doctrine ODM to Doctrine ORM: Customer, CustomerStatus and CustomerType become tables, `UlidRangeFilter` is rewritten for the ORM, cursor pagination stays on `ulid`, and the shard-ready rules apply from the first migration. | Suites green; Citus guard (FR-18) green. | E32, E34, E15 | core |
| FR-68 | The core-service roadmap for nested and dynamic per-tenant fields (JSONB `attributes`, `field_definitions`, `customer_sort_keys`, GIN and btree indexes, `AttributeFilter` and `AttributeOrderFilter`) shall be tracked as a product feature of about 3 to 4 weeks after E32 and E34. It is not part of phases P0 to P5. | Epic exists; no migration phase depends on it. | E35 | core |

Scenarios and automation for area M:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Compare-and-swap | Conflict detected on zero rows | Lost update | Concurrent writers | Behaviour-pinning test fails the build |
| Custom types | ULID, UUID types round-trip | Type drift | Pooler transaction mode | R4 and R24 mitigations; direct connection fallback |
| Citus guard | Schema accepted | Table without `tenant_id` | Lookup table as reference table | CI fails |

Automation denominator, area M: automated are every test and CI guard (4 of 5). Human-only is the acceptance of the spike result and revised estimates (1 of 5).

### Area N. Data and state migration (E3, E11, E14, E15, E16, E30, E32, E33)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-69 | A human read-only inventory shall run in P0 before any import or teardown: `pulumi stack export` of every Pulumi stack, `terraform state list` for every Terraspace stack, AWS Resource Explorer in both accounts, the gateway sample bucket, any DocumentDB, RDS, SQS or ElastiCache (with data size and collection or table counts), the Route53 zone contents, and 3 months of Cost Explorer per account. The A1 decision shall be recorded per service (user-service, api-gateway-service). | Inventory report and recorded A1 choices exist; no later step ran before them. | E30, E11 | bootstrap, legacy |
| FR-70 | Every ownership-changing step shall follow the rule: back up; import with `protect: true` and `retainOnDelete: true` before the resource leaves its old stack; `pulumi preview` shows zero changes; remove from old state with `terraform state rm` or `pulumi state delete --target-dependents=false` (never destroy); verify. Only Route53 zones and records shall be imported. CloudFront, ACM, WAF and the site buckets shall stay in the frozen Terraform stack. Every step runs in test first, then prod, and a human runs every ownership-changing step. | Zero-diff preview recorded per step; `dig` before and after; Terraform plan shows zero creates and zero destroys. | E3, E11 | bootstrap, legacy |
| FR-71 | Only the Terraspace infra pipeline shall be frozen before the first zone import; the app deploy pipelines (`ci-cd-crm-*`, `ci-cd-website-*`) shall keep working until the DNS switch. In the same change as `terraform state rm`, zone and record blocks shall be removed from the Terraform code and every reference replaced by data sources or literals. | A real frontend release still reaches S3 after the freeze (P1 exit). | E3, E11 | legacy, crm, website |
| FR-72 | IAM principals managed by Terraform shall be decided per principal after an access inventory (CloudTrail last-used data and the team list): rebuilt in bootstrap (IAM Identity Center preferred) or retired. `terraform state rm` shall precede teardown for kept principals. `github_actions_secret` resources shall be removed only after the consuming workflows are gone. | Every named human can still sign in and do their role (P5 exit); no workflow references a removed secret. | E3, E11 | bootstrap, legacy, website, crm |
| FR-73 | If the inventory records A1-false, data shall move by dump and restore inside a write freeze of 15 minutes or less (measured in a test rehearsal on a restored snapshot copy): snapshot; freeze writes at the gateway route; drain SQS to 0 and review DLQs; `mongodump` or `pg_dump` from a one-off task in the legacy VPC to S3; import with a one-off Job into the matching database of `pg` (MongoDB export through the ORM mapping, RDS through `pg_restore`); verify counts, indexes and checksums with the dual-read script; replay the outbox; switch the route and lift the freeze. Secrets shall be copied byte-for-byte from Secrets Manager into SealedSecrets and never regenerated. Old stores shall be snapshotted, kept stopped and torn down only by a human after the soak. If a store holds data under A1-true (core-service or others), the same one-off export, import and verification applies. | Rehearsal report with freeze duration; verification output; a token issued by the legacy runtime validates in the cluster. | E14, E15, E16, E32, E33, E11 | user, core, gateway, bootstrap |

Scenarios and automation for area N:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Zone import | Zero-diff preview | Preview shows replace | Record referenced by ACM validation | Stop; CrossGuard fails; zone export restores (R2) |
| Terraform freeze | Plan shows zero creates and destroys | Plan wants to recreate the zone | Output referenced by deploy stacks | Replace references with data sources; do not proceed (R30) |
| Dump and restore | Counts and checksums match | Freeze exceeds 15 minutes | Stopped RDS restarts after 7 days | Roll back the route; renew the stop or rely on the verified snapshot (R31) |
| IAM disposition | Principal rebuilt | Principal needed but retired | Unknown user | Keep until the access inventory is complete (R14) |

Automation denominator, area N: automated are preview, drift detection, the dual-read script, count and checksum comparison (4 of 10). Human-only are the inventory, the A1 decision, imports, state removals, the freeze and the switch, and every teardown (6 of 10).

### Area O. Cutover, decommission and clean-up (E8, E11, E18, E19)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-74 | crm and website shall switch by DNS: the old pipeline keeps feeding S3 until the switch; the in-cluster Rollout is first reachable on `app-k8s.<domain>` (one record, one certificate) where a human and the k6 probes check it; an asset check confirms every hashed asset referenced by the CloudFront `index.html` returns 200 from the in-cluster origin; TTL is lowered to 60 s 24 hours earlier; one previewed Pulumi change replaces the CloudFront alias with the edge multivalue A records and disables the old deploy action in the same change; rollback is the same change in reverse; the frozen Terraform stack remains for 14 days. The switch and its rollback shall be rehearsed on the test zone first. | Test rehearsal record; zero failed requests during the switch in k6 probes; rollback tested. | E18, E19, E3 | crm, website, bootstrap |
| FR-75 | Backend exposure shall use a caller-side flag ladder (QA cohort, then 1, 5, 25, 50, 100 per cent of caller sessions) evaluated by crm, website and the QA tooling through OpenFeature, because the gateway has no flag integration. The fallback is "route disabled" (0 per cent). Runtime changes shall use Rollouts canaries. Traffic mirroring is not assumed. | Ladder rehearsed with the flag `user-service.k8s-exposure` in test; a flag set to 0 disables the route for callers. | E14, E15, E9, E18 | user, core, crm, website |
| FR-76 | Teardown shall be human-only and ordered: 14-day soak at 100 per cent (for static sites from the DNS switch); disable remaining old pipelines and triggers but keep resources; at day 14 frozen static stacks may be destroyed (A1-false data stores wait 7 more days); a human runs `terraform destroy` or `pulumi destroy` of what remains, reviewed by a second person, with deletion protection on stores until the verified snapshot has been restored once; delete old state backends after a final copy; rotate or delete the repository's GitHub secrets and App installation; close issues; archive the repository. Each step shall be recorded in the repository's closing issue. | Closing issue with all steps; cost report shows old line items at 0 and the total under $300; legacy repositories archived. | E11 | bootstrap, legacy |
| FR-77 | Issue and pull request clean-up shall run one repository at a time after the inventory and the A1 decision, using the rules KEEP, REWRITE, MOVE, CLOSE-OBSOLETE, CLOSE-DUPLICATE, MERGE-FIRST and CLOSE-PR, with each closing comment linking the strategy and the epic. MERGE-FIRST pull requests shall merge one at a time. Items about the ECS, DocumentDB, SQS or VPC-peering runtime stay open until A1 is decided. Counts (241 open items, 166 closures) shall be re-confirmed after the A1 decision and after the website, crm, php-service-template and ui-toolkit backlogs are triaged. | Issue counts match §9.2 after re-triage; no closure before A1. | E0, E11 | bootstrap, legacy, all service repos |

Scenarios and automation for area O:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| DNS switch | Traffic moves to the edge | Missing asset in cluster | Client cached CloudFront address for TTL | Roll back the record; CloudFront serves the last pre-switch build (R29) |
| Backend exposure | Ladder completes | Guardrail breach | Caller outside the three callers | Flag to 0; the gateway has no flag integration (research G-12) |
| Teardown | Second reviewer approves plan | Resource still referenced | Stopped DB restarting | Stop and re-plan; deletion protection stays on |
| Clean-up | Counts reconcile | Issue closed before A1 | PR 84 unverified | Re-open and re-triage |

Automation denominator, area O: automated are k6 probes, flag evaluation, guardrails, count reconciliation and cost reporting (5 of 14 listed steps). Human-only are the 8 teardown steps and the 1 DNS switch approval (9 of 14).

### Area P. Portability and client distribution (E23, E7)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-78 | The platform shall install on any conformant on-prem Kubernetes cluster from the `vilna-platform` OCI chart and a values guide. Every cloud-specific piece shall be an optional values switch (storage class, exposure mode, DNS, TLS issuer, S3-compatible backup store with SeaweedFS as the default store for clients, identity, autoscaling, NetworkPolicy, registry mirror, signature authority, SMTP, alert intake, CDN, flags retriever, messaging, secret copying, etcd backup, sealing key). CI shall install the umbrella chart on kind (with an enforcing CNPG) and k3d for every platform PR, prove that a denied connection fails, run the `kafka-provision` Job twice, and evaluate a flag through the relay. A reviewed licence table shall be published with every release together with the SBOM. Pulumi shall not be shipped. | `platform-ci.yml` green on both clusters; licence table in each release; client bundle contains the etcd restore runbook and the sealing key runbook. | E23, E7, E6 | bootstrap |

Scenarios and automation for area P:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Client install | Chart installs on k3d and kind | CNI does not enforce NetworkPolicy | Air-gapped client with key signatures only | CI test fails; client must use Calico or Cilium; custom trust root documented |
| Licence review | Table unchanged | New component with a non-OSI licence | AGPL item | PR blocked; AGPL kept out of the default bundle (R23) |

Automation denominator, area P: automated are the chart install tests and the licence table generation (2 of 3). Human-only is the licence review approval (1 of 3).

### Area Q. Cost, phases and programme control (E0, E30)

| ID | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- |
| FR-79 | A cost ledger shall record per environment the lines of §10.2 plus the existing security baseline, confirmed in P0 from 3 months of Cost Explorer per account and checked with the AWS Pricing Calculator. The P0 exit requires the ledger total under $300 per month. Budget alerts shall go to email. A Savings Plan shall be decided only after 4 to 6 weeks of measured usage (H5). The P5 exit requires the cost report to show old line items (CodePipeline, CodeBuild, Lambda, Chatbot, Synthetics, CloudWatch alarms, WAF, CloudFront, site S3 buckets, SQS, ECR) at 0 and the total under $300. | Ledger file in this directory or the tracker; Cost Explorer export. | E30, E0 | bootstrap |
| FR-80 | The tracker epic E0 shall hold the phase plan. A phase starts only when its entry criteria are met and ends only on its exit criteria (§8). P0 shall record: A1 per service; spike results with chosen fallbacks (ORM estimates, Pooler settings, pgBackRest or Barman, edge, flag providers, test node size); the ledger under $300; verified-restorable backups; org GitHub App permissions extended (contents write on `deploy/prod`, PR merge, PR creation for alert-bridge `flag-kill` PRs); merged MERGE-FIRST PRs. | Phase exit records attached to E0. | E0, E30, E21, E25, E26, E28, E31 | bootstrap |

Scenarios and automation for area Q:

| Case | Positive | Negative | Edge | Failure state and handling |
| --- | --- | --- | --- | --- |
| Ledger | Under $300 | Baseline above $40 | Old line items persist until P5 | Savings Plan or a t4g.large test node; cost can exceed the ledger until P5 (transitional) |
| Phase gates | Exit criteria met | A spike fails | Spike fails the only fallback | Fallback recorded; escalate to the product owner |

Automation denominator, area Q: automated are cost reports and budget alerts (2 of 5). Human-only are the Savings Plan decision, phase approval and the exit sign-off (3 of 5).

## Non-Functional Requirements

Values marked "Assumption" are planning values added by this bundle (see `research.md`, AP-1 to AP-4).

### Availability, SLO, RPO and RTO

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-1 | Availability | Assumption: the prod API (`api.<domain>`) shall meet 99.5 % monthly availability outside declared maintenance, measured by Route53 health checks and k6 probes. The strategy states no numeric SLO, accepts a single AZ, a single k3s server and single database instances (R16, R19, R37), and requires only that SLO burn-rate alerts exist. | Monthly probe report; burn-rate alert rules exist per service. | E9, E8 | bootstrap, all service repos |
| NFR-2 | RTO | Unclean node loss shall be recovered in 5 to 15 minutes by EC2 automatic recovery and the out-of-service taint runbook. | P1 drill, each node stopped in turn on prod. | E29, E1 | bootstrap |
| NFR-3 | RTO | A zone outage shall be recovered by rebuilding in another AZ from git and S3 in about 1 to 2 hours. | A rebuild rehearsal in test records the time. | E1, E29 | bootstrap |
| NFR-4 | Availability | DNS failover for a dead prod node shall take no more than about 2 minutes (30 s detection plus 60 s TTL for clients that cached the address). | P1 node-loss drill with a client probe. | E3 | bootstrap |
| NFR-5 | Availability | Releases shall cause no downtime: error ratio during rollouts shall stay below the rollback trigger max(0.5 %, 2 times baseline), `maxUnavailable` 0, and the rolling-restart-under-load test shall lose no accepted request for notification-service and the gateway. | Load test report in P2 and P3. | E7, E17, E16 | bootstrap, gateway, notif, user, core |
| NFR-6 | RPO | PostgreSQL shall be continuously archived (WAL) with PITR for 14 days in prod and 3 days in test. Assumption: the WAL archive lag alert fires at 5 minutes, so the planning RPO is 5 minutes or less. | E31 spike; alert test. | E2, E31 | bootstrap |
| NFR-7 | RTO | A lost PostgreSQL volume shall be restored from pgBackRest. The strategy sets no number; the P1 drill shall record the measured RTO and it shall be written to the runbook as the target. | P1 drill record. | E2, E22 | bootstrap |
| NFR-8 | RPO and RTO | Kafka topics without an outbox shall have an RPO of 24 hours (daily snapshot) and an RTO of 5 to 15 minutes for node loss and 4 hours for a lost volume; topics with an outbox shall be re-producible from a producer database that has PITR. | P1 Kafka restore drill. | E5, E27 | bootstrap |
| NFR-9 | RPO | The control plane RPO shall be 6 hours (etcd snapshot interval) with 14 days of snapshots in prod. | Snapshot listing; P1 restore. | E29 | bootstrap |
| NFR-10 | RPO | Pulumi state shall be restorable (versioning, replication, AWS Backup) with a monthly restore drill by `pulumi stack import` into a scratch stack. Terraform state files shall be copied to the `backups` bucket (KMS, 1-year retention) before backends are deleted. | Monthly drill record. | E1, E11 | bootstrap |

### Security

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-11 | Supply chain | 100 % of images in service namespaces shall be referenced by digest, signed by the approved identity and admitted by policy-controller; unsigned, branch-built, unlisted-repository and `workflow_dispatch` images shall be rejected; add-ons shall run under enforcement before the first user. | P1 and P2 admission tests. | E6, E4 | bootstrap |
| NFR-12 | Secrets | No plaintext secret shall be committed or reach an agent. Application, database, Kafka and S3 secrets shall be SealedSecrets. The sealing key shall have two offline custodians. Agents shall never see plaintext (repository secret-handling rules). | Repository scan finds no secret; sealing-key custody record. | E4, E1 | bootstrap, all service repos |
| NFR-13 | Network | Every namespace shall be default-deny; the kube API shall not be reachable from the internet; there shall be no SSH; instance metadata shall be denied to pods; only 80 and 443 shall be open. | CI denial test; external port scan. | E4, E1 | bootstrap |
| NFR-14 | Workload hardening | Service pods shall be non-root, read-only root filesystem, Pod Security `restricted`, with resource requests, and with documented exemptions only for upstream add-ons. | Admission fixtures. | E6, E7 | bootstrap, all service repos |
| NFR-15 | Data isolation | No service login shall read another service's database; Kafka shall deny by default with per-service prefix ACLs; Valkey shall use one ACL user per service. | E25 isolation test; P1 ACL test. | E2, E5, E25, E27 | bootstrap |
| NFR-16 | IAM | AWS access shall be least privilege and by OIDC roles; no static AWS credentials in workflows; no pod shall use the instance profile; access keys shall be created outside Pulumi state. | IAM review; workflow scan. | E1, E3 | bootstrap |
| NFR-17 | Governance | Every teardown or ownership-changing step shall be human-only and recorded; protected configuration shall change only through a maintainer under the approval label; only the org GitHub App writes `deploy/prod` and `release.yaml`. | Audit log; ruleset export. | E8, E11 | bootstrap, legacy |

### Performance and capacity

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-18 | Performance | Rollout analysis shall use the triggers of FR-48 (p95 above 1.5 times baseline over 10 minutes is a failure). | P1 dry run; P2 rehearsal. | E8, E9 | bootstrap |
| NFR-19 | Capacity | Prod platform, data and apps shall fit in about 7.85 GB of the 16 GB (7.6 to 8.1 GB; 8.35 GB with a 1 GB Kafka heap) with each node under about 6.5 GB of requests; test shall fit in about 5.8 GB. Estimates shall be measured in P0 and rechecked in P3. | Memory measurement report. | E4, E30 | bootstrap |
| NFR-20 | Latency of change | A canary abort shall take seconds; a `deploy/prod` reset shall take effect in under 3 minutes; a flag change shall take effect within about 60 seconds of merge (poll interval) plus pipeline time, and a guardrail kill within a few minutes. | Timed rehearsal in P2 and P3. | E8, E9 | bootstrap |
| NFR-21 | Performance | Assumption: each service shall have an absolute p95 latency budget derived from the P2 capacity measurements (issues 20 and 23) and stored in its alert rules; until then only relative triggers apply. | Budgets in `PrometheusRule` after P2. | E16, E17, E14, E15 | gateway, notif, user, core |
| NFR-22 | Scalability | The design shall stay able to scale out without a rewrite: CNPG replicas, read routing, bigger instance, a service on its own cluster, Citus write sharding by `tenant_id` (1 to 2 weeks if the shard-ready rules were followed). | Citus guard green; scale-out path documented. | E34, E2 | core, bootstrap |

### Cost

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-23 | Cost | The ledger total for test, prod and the existing baseline shall stay at or under $300 per month. The planning value is about $219 on demand or $179 with a Savings Plan, plus a baseline of $10 to $40. | Cost Explorer and the ledger at P0, P3 and P5. | E30, E1 | bootstrap |

### Portability and compatibility

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-24 | Portability | The platform shall install on any conformant Kubernetes with every cloud-specific piece behind a switch and no AWS dependency in services (no AWS SDK, mail by SMTP through `MAILER_DSN`). | Kind and k3d CI installs; grep for AWS SDK in services. | E23, E7 | bootstrap, all service repos |
| NFR-25 | Compatibility | Images shall be multi-arch (amd64 and arm64) and nodes shall be Graviton; local k3d shall run on the developer's architecture. | CI multi-arch matrix. | E24 | bootstrap, all service repos |

### Observability

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-26 | Observability | Each service shall expose Prometheus `/metrics` (or OTLP), JSON logs on stdout, and the standard recording rules; retention shall be as in FR-50; every alert shall open a GitHub issue with attached evidence. | Alert test; log sample. | E9 | bootstrap, all service repos |
| NFR-27 | Observability | A missing signal shall never count as success: no data is Inconclusive for analysis and promotion. | Dry run result. | E8, E9 | bootstrap |

### Maintainability and operability

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-28 | Maintainability | One pin file; versions at least 14 days old; one PR per add-on; chart templates thin (`{{ include "vilna-service.all" . }}` plus extras); repository layouts identical across deployable repositories. | CI checks. | E4, E7, E12, E13 | bootstrap, all service repos |
| NFR-29 | Maintainability | Repository rules shall hold: execution through make targets, Python helper scripts instead of new bash helpers, 100 % branch coverage of covered Pulumi, policy and helper modules, quality gates tighten-only, commits and PR titles in the form `type(#issue): subject`, hooks never bypassed. | `make ci` and `make test-coverage` of bootstrap. | E1, E4, E8 | bootstrap |
| NFR-30 | Operability | Runbooks shall exist and be exercised before they are needed: node loss and out-of-service taint, etcd restore, sealing key custody and rotation, client install, PostgreSQL restore, Kafka restore, DNS switch rollback, teardown, break-glass access. Drills: manual in P1, monthly automated restore drill from P3. | Runbook list under `docs/runbooks`; drill records. | E22, E29, E23 | bootstrap |

### Compliance and licences

| ID | Category | Requirement | Measure | Epic(s) | Repos |
| --- | --- | --- | --- | --- | --- |
| NFR-31 | Licences | Only OSI-approved licences shall be used; SSPL, BSL and source-available components shall be excluded; open-core only where the needed features are in the open part; AGPL items (Grafana, k6, Garage, Citus, PgDog, ParadeDB) shall stay out of the default client bundle unless clearly separate; a reviewed licence table shall accompany every PR that changes `versions.yaml`. | Licence table review in CI. | E4, E23 | bootstrap |
| NFR-32 | Language policy | Every platform component shall be Rust or Go except our PHP and TypeScript products and the four exceptions (PostgreSQL with PgBouncer, Valkey, Apache Kafka, pgBackRest). A new component in another language needs a recorded exception. The Barman fallback adds Python only if chosen. | Component table review. | E4, E31 | bootstrap |

## Open Requirements Questions

| ID | Question | Linked requirement |
| --- | --- | --- |
| OQ-1 | Product owner to confirm or replace the availability assumption of NFR-1. | NFR-1 |
| OQ-2 | Confirm the PostgreSQL RPO planning value (5 minutes) after spike E31. | NFR-6 |
| OQ-3 | Confirm that the cold-start target of FR-55 is wanted. | FR-55 |
| OQ-4 | Decide the expedited promotion path timing (deferred in the strategy). | FR-46 |
| OQ-5 | Decide D1, D3 and H5 in P0. | FR-6, FR-60, FR-79 |

## Automation Denominator

The denominator counts the discrete operations that this bundle lists for each area (the lines under each scenario table). It is a planning count made by this bundle, not a figure from the strategy. The principle comes from the strategy: git writes, builds, checks, promotion, abort and rollback triggers are automated; anything that destroys, changes ownership, handles key material, approves spend or decides a gate is human-only.

| Area | Automated | Human-only | Total | Automated share |
| --- | --- | --- | --- | --- |
| A AWS layer | 7 | 4 | 11 | 64 % |
| B k3s clusters | 3 | 3 | 6 | 50 % |
| C PostgreSQL | 6 | 3 | 9 | 67 % |
| D Edge, DNS, TLS | 4 | 2 | 6 | 67 % |
| E Add-ons and tenancy | 5 | 1 | 6 | 83 % |
| F Kafka and Valkey | 4 | 2 | 6 | 67 % |
| G Supply chain | 6 | 2 | 8 | 75 % |
| H Charts | 4 | 1 | 5 | 80 % |
| I Argo CD and promotion | 8 | 2 | 10 | 80 % |
| J Observability and flags | 6 | 2 | 8 | 75 % |
| K Local development | 3 | 0 | 3 | 100 % |
| L Per-service migrations | 6 | 3 | 9 | 67 % |
| M ORM and shard-ready | 4 | 1 | 5 | 80 % |
| N Data and state migration | 4 | 6 | 10 | 40 % |
| O Cutover and decommission | 5 | 9 | 14 | 36 % |
| P Portability | 2 | 1 | 3 | 67 % |
| Q Cost and programme | 2 | 3 | 5 | 40 % |
| **All areas** | **79** | **45** | **124** | **64 %** |

Human-only operations that no automation may take over (strategy §6, §7, §10.3):

- Every teardown, destroy and state deletion of a legacy stack, store or repository, with a second reviewer.
- Every step that changes ownership of a resource (zone import, `terraform state rm`, `pulumi state delete`).
- The A1 inventory and decision, D1, D3 and H5 decisions, and approval of a phase exit.
- Creation and sealing of key material (sealing key, S3 access keys, role passwords, Kafka credentials).
- The prod apply approval, the DNS switch approval, the PostgreSQL 19 gate decision and closing a `hold-prod` issue.
- Changes to protected configuration, which a maintainer makes under the approval label.
- The product-owner confirmation before any in-app throttle is removed, and the coordination with the session that owns notification-service.

## Traceability: requirement to epic

The table is generated from the requirement tables above and lists every requirement once. The columns repeat the epic and repository columns of the owning table, so the two stay equal.

| ID | Area | Epic(s) | Repositories |
| --- | --- | --- | --- |
| FR-1 | AWS layer | E1 | bootstrap |
| FR-2 | AWS layer | E1, E29 | bootstrap |
| FR-3 | AWS layer | E1 | bootstrap |
| FR-4 | AWS layer | E1 | bootstrap |
| FR-5 | AWS layer | E1, E2 | bootstrap |
| FR-6 | AWS layer | E1, E9, E11, E30 | bootstrap |
| FR-7 | AWS layer | E1, E4 | bootstrap |
| FR-8 | k3s clusters | E1, E29 | bootstrap |
| FR-9 | k3s clusters | E4, E29 | bootstrap |
| FR-10 | k3s clusters | E29, E1 | bootstrap |
| FR-11 | k3s clusters | E1, E29 | bootstrap |
| FR-12 | CloudNativePG, PgBouncer, backup and PITR | E2, E25 | bootstrap |
| FR-13 | CloudNativePG, PgBouncer, backup and PITR | E2, E25, E4 | bootstrap |
| FR-14 | CloudNativePG, PgBouncer, backup and PITR | E2, E25, E21 | bootstrap, user, core, gateway |
| FR-15 | CloudNativePG, PgBouncer, backup and PITR | E2, E31 | bootstrap |
| FR-16 | CloudNativePG, PgBouncer, backup and PITR | E22, E2, E9 | bootstrap |
| FR-17 | CloudNativePG, PgBouncer, backup and PITR | E2, E25 | bootstrap, user, core, gateway |
| FR-18 | CloudNativePG, PgBouncer, backup and PITR | E34, E2 | core, bootstrap |
| FR-19 | Edge, DNS and TLS | E26, E3 | bootstrap |
| FR-20 | Edge, DNS and TLS | E3, E4 | bootstrap |
| FR-21 | Edge, DNS and TLS | E26, E16, E3 | bootstrap, gateway |
| FR-22 | Edge, DNS and TLS | E3, E9, E18, E19 | bootstrap, crm, website |
| FR-23 | Edge, DNS and TLS | E3, E1 | bootstrap |
| FR-24 | Edge, DNS and TLS | E3, E4 | bootstrap |
| FR-25 | Edge, DNS and TLS | E26, E17, E18 | bootstrap, notif, crm |
| FR-26 | Add-ons, version pins, tenancy | E4 | bootstrap |
| FR-27 | Add-ons, version pins, tenancy | E4, E9 | bootstrap |
| FR-28 | Add-ons, version pins, tenancy | E4, E8 | bootstrap |
| FR-29 | Add-ons, version pins, tenancy | E4, E7, E5 | bootstrap |
| FR-30 | Kafka and Valkey | E5, E27 | bootstrap |
| FR-31 | Kafka and Valkey | E27, E5, E7 | bootstrap |
| FR-32 | Kafka and Valkey | E5, E12, E13 | bootstrap, php-tpl, rust-tpl |
| FR-33 | Kafka and Valkey | E5, E27, E29 | bootstrap |
| FR-34 | Kafka and Valkey | E5 | bootstrap, user, core, gateway, notif |
| FR-35 | Supply chain | E6 | bootstrap, all service repos |
| FR-36 | Supply chain | E6 | bootstrap |
| FR-37 | Supply chain | E6, E4 | bootstrap |
| FR-38 | Supply chain | E4, E1 | bootstrap |
| FR-39 | Supply chain | E24, E6 | bootstrap, all service repos |
| FR-40 | Supply chain | E6, E11 | bootstrap, all service repos |
| FR-41 | Charts | E7 | bootstrap |
| FR-42 | Charts | E7, E23 | bootstrap |
| FR-43 | Charts | E7, E17 | bootstrap, all service repos |
| FR-44 | Argo CD discovery, promotion and rollback | E8 | bootstrap, all deployable repos |
| FR-45 | Argo CD discovery, promotion and rollback | E8, E6 | bootstrap, all service repos |
| FR-46 | Argo CD discovery, promotion and rollback | E8, E9 | bootstrap, all service repos |
| FR-47 | Argo CD discovery, promotion and rollback | E8 | bootstrap, all service repos |
| FR-48 | Argo CD discovery, promotion and rollback | E8, E9, E7 | bootstrap, all service repos |
| FR-49 | Argo CD discovery, promotion and rollback | E16, E7, E8 | gateway, all service repos |
| FR-50 | Observability, alerting and feature flags | E9 | bootstrap, all service repos |
| FR-51 | Observability, alerting and feature flags | E9 | bootstrap |
| FR-52 | Observability, alerting and feature flags | E9, E28 | bootstrap, all service repos |
| FR-53 | Observability, alerting and feature flags | E9, E28 | bootstrap, all service repos |
| FR-54 | Observability, alerting and feature flags | E9, E14, E15, E19 | bootstrap, user, core, website |
| FR-55 | Local development | E10 | bootstrap, all service repos |
| FR-56 | Per-service migrations | E17 | notif |
| FR-57 | Per-service migrations | E16 | gateway |
| FR-58 | Per-service migrations | E14 | user |
| FR-59 | Per-service migrations | E15 | core |
| FR-60 | Per-service migrations | E18 | crm |
| FR-61 | Per-service migrations | E19 | website |
| FR-62 | Per-service migrations | E20 | ui-toolkit |
| FR-63 | Per-service migrations | E12, E24 | rust-tpl |
| FR-64 | Per-service migrations | E13, E24 | php-tpl |
| FR-65 | ORM moves and shard-ready design | E21 | bootstrap, user, core |
| FR-66 | ORM moves and shard-ready design | E33, E14 | user |
| FR-67 | ORM moves and shard-ready design | E32, E34, E15 | core |
| FR-68 | ORM moves and shard-ready design | E35 | core |
| FR-69 | Data and state migration | E30, E11 | bootstrap, legacy |
| FR-70 | Data and state migration | E3, E11 | bootstrap, legacy |
| FR-71 | Data and state migration | E3, E11 | legacy, crm, website |
| FR-72 | Data and state migration | E3, E11 | bootstrap, legacy, website, crm |
| FR-73 | Data and state migration | E14, E15, E16, E32, E33, E11 | user, core, gateway, bootstrap |
| FR-74 | Cutover, decommission and clean-up | E18, E19, E3 | crm, website, bootstrap |
| FR-75 | Cutover, decommission and clean-up | E14, E15, E9, E18 | user, core, crm, website |
| FR-76 | Cutover, decommission and clean-up | E11 | bootstrap, legacy |
| FR-77 | Cutover, decommission and clean-up | E0, E11 | bootstrap, legacy, all service repos |
| FR-78 | Portability and client distribution | E23, E7, E6 | bootstrap |
| FR-79 | Cost, phases and programme control | E30, E0 | bootstrap |
| FR-80 | Cost, phases and programme control | E0, E30, E21, E25, E26, E28, E31 | bootstrap |
| NFR-1 | Availability, SLO, RPO and RTO | E9, E8 | bootstrap, all service repos |
| NFR-2 | Availability, SLO, RPO and RTO | E29, E1 | bootstrap |
| NFR-3 | Availability, SLO, RPO and RTO | E1, E29 | bootstrap |
| NFR-4 | Availability, SLO, RPO and RTO | E3 | bootstrap |
| NFR-5 | Availability, SLO, RPO and RTO | E7, E17, E16 | bootstrap, gateway, notif, user, core |
| NFR-6 | Availability, SLO, RPO and RTO | E2, E31 | bootstrap |
| NFR-7 | Availability, SLO, RPO and RTO | E2, E22 | bootstrap |
| NFR-8 | Availability, SLO, RPO and RTO | E5, E27 | bootstrap |
| NFR-9 | Availability, SLO, RPO and RTO | E29 | bootstrap |
| NFR-10 | Availability, SLO, RPO and RTO | E1, E11 | bootstrap |
| NFR-11 | Security | E6, E4 | bootstrap |
| NFR-12 | Security | E4, E1 | bootstrap, all service repos |
| NFR-13 | Security | E4, E1 | bootstrap |
| NFR-14 | Security | E6, E7 | bootstrap, all service repos |
| NFR-15 | Security | E2, E5, E25, E27 | bootstrap |
| NFR-16 | Security | E1, E3 | bootstrap |
| NFR-17 | Security | E8, E11 | bootstrap, legacy |
| NFR-18 | Performance and capacity | E8, E9 | bootstrap |
| NFR-19 | Performance and capacity | E4, E30 | bootstrap |
| NFR-20 | Performance and capacity | E8, E9 | bootstrap |
| NFR-21 | Performance and capacity | E16, E17, E14, E15 | gateway, notif, user, core |
| NFR-22 | Performance and capacity | E34, E2 | core, bootstrap |
| NFR-23 | Cost | E30, E1 | bootstrap |
| NFR-24 | Portability and compatibility | E23, E7 | bootstrap, all service repos |
| NFR-25 | Portability and compatibility | E24 | bootstrap, all service repos |
| NFR-26 | Observability | E9 | bootstrap, all service repos |
| NFR-27 | Observability | E8, E9 | bootstrap |
| NFR-28 | Maintainability and operability | E4, E7, E12, E13 | bootstrap, all service repos |
| NFR-29 | Maintainability and operability | E1, E4, E8 | bootstrap |
| NFR-30 | Maintainability and operability | E22, E29, E23 | bootstrap |
| NFR-31 | Compliance and licences | E4, E23 | bootstrap |
| NFR-32 | Compliance and licences | E4, E31 | bootstrap |

### Coverage by epic

Every epic of §9.3 has at least one requirement.

| Epic | Functional requirements | Non-functional requirements |
| --- | --- | --- |
| E0 | FR-77, FR-79, FR-80 | none |
| E1 | FR-1, FR-2, FR-3, FR-4, FR-5, FR-6, FR-7, FR-8, FR-10, FR-11, FR-23, FR-38 | NFR-2, NFR-3, NFR-10, NFR-12, NFR-13, NFR-16, NFR-23, NFR-29 |
| E2 | FR-5, FR-12, FR-13, FR-14, FR-15, FR-16, FR-17, FR-18 | NFR-6, NFR-7, NFR-15, NFR-22 |
| E3 | FR-19, FR-20, FR-21, FR-22, FR-23, FR-24, FR-70, FR-71, FR-72, FR-74 | NFR-4, NFR-16 |
| E4 | FR-7, FR-9, FR-13, FR-20, FR-24, FR-26, FR-27, FR-28, FR-29, FR-37, FR-38 | NFR-11, NFR-12, NFR-13, NFR-19, NFR-28, NFR-29, NFR-31, NFR-32 |
| E5 | FR-29, FR-30, FR-31, FR-32, FR-33, FR-34 | NFR-8, NFR-15 |
| E6 | FR-35, FR-36, FR-37, FR-39, FR-40, FR-45, FR-78 | NFR-11, NFR-14 |
| E7 | FR-29, FR-31, FR-41, FR-42, FR-43, FR-48, FR-49, FR-78 | NFR-5, NFR-14, NFR-24, NFR-28 |
| E8 | FR-28, FR-44, FR-45, FR-46, FR-47, FR-48, FR-49 | NFR-1, NFR-17, NFR-18, NFR-20, NFR-27, NFR-29 |
| E9 | FR-6, FR-16, FR-22, FR-27, FR-46, FR-48, FR-50, FR-51, FR-52, FR-53, FR-54, FR-75 | NFR-1, NFR-18, NFR-20, NFR-26, NFR-27 |
| E10 | FR-55 | none |
| E11 | FR-6, FR-40, FR-69, FR-70, FR-71, FR-72, FR-73, FR-76, FR-77 | NFR-10, NFR-17 |
| E12 | FR-32, FR-63 | NFR-28 |
| E13 | FR-32, FR-64 | NFR-28 |
| E14 | FR-54, FR-58, FR-66, FR-73, FR-75 | NFR-21 |
| E15 | FR-54, FR-59, FR-67, FR-73, FR-75 | NFR-21 |
| E16 | FR-21, FR-49, FR-57, FR-73 | NFR-5, NFR-21 |
| E17 | FR-25, FR-43, FR-56 | NFR-5, NFR-21 |
| E18 | FR-22, FR-25, FR-60, FR-74, FR-75 | none |
| E19 | FR-22, FR-54, FR-61, FR-74 | none |
| E20 | FR-62 | none |
| E21 | FR-14, FR-65, FR-80 | none |
| E22 | FR-16 | NFR-7, NFR-30 |
| E23 | FR-42, FR-78 | NFR-24, NFR-30, NFR-31 |
| E24 | FR-39, FR-63, FR-64 | NFR-25 |
| E25 | FR-12, FR-13, FR-14, FR-17, FR-80 | NFR-15 |
| E26 | FR-19, FR-21, FR-25, FR-80 | none |
| E27 | FR-30, FR-31, FR-33 | NFR-8, NFR-15 |
| E28 | FR-52, FR-53, FR-80 | none |
| E29 | FR-2, FR-8, FR-9, FR-10, FR-11, FR-33 | NFR-2, NFR-3, NFR-9, NFR-30 |
| E30 | FR-6, FR-69, FR-79, FR-80 | NFR-19, NFR-23 |
| E31 | FR-15, FR-80 | NFR-6, NFR-32 |
| E32 | FR-67, FR-73 | none |
| E33 | FR-66, FR-73 | none |
| E34 | FR-18, FR-67 | NFR-22 |
| E35 | FR-68 | none |
