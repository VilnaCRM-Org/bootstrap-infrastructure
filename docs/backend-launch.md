# Backend launch: from the prepared platform to four services in test

What the platform has ready for `user-service`, `notification-service`, `api-gateway` and `core-service`, what each of
them still needs and from whom, and the order in which they are switched on in the test cluster. Everything here is
**switched off**. Prod comes later and is not described.

- **Owner** is `@Kravalg`. **Claude** prepares pull requests and checks from outside; the owner merges.
- The needs were read on 2026-12-25 from `main` of user-service (`5c71305`, `docs/platform.md`), api-gateway-service
  (`300322e`, `docs/helm-chart.md` and `docs/service-release.md`) and core-service (`ad348e6`, `docs/platform.md`), and from
  [notification-service#68](https://github.com/VilnaCRM-Org/notification-service/pull/68) (`bc6181e`), which is not merged.
- Names and ports of the stores are those of [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) (Kafka, Valkey), [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) (flags) and [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (databases). None of
  them is merged.

| Service | Covered here, switched off | Waits for |
| --- | --- | --- |
| user-service | Tenant, controller, Sealed Secrets, mail catcher, Schemathesis, metrics of its pods, release check | Databases, Kafka, Valkey, flags; its templates and sealed values; first reviewed commit |
| notification-service | Tenant, controller, Sealed Secrets, metrics of its pods, release check | Kafka with the right to write `notifications`, Valkey history; merge of its pull request, its templates and sealed values; first reviewed commit |
| core-service | Tenant with port 9090, controller, Sealed Secrets, metrics of its pods, release check | Databases with two logins, Valkey; public key of user-service, sealed values; first reviewed commit |
| api-gateway | Tenant, controller, host `api`, load, recording rules, rights at the Kubernetes API, Jobs and monitoring in its project, a place for its secrets | [Decision about its secrets](#decision-secrets-of-the-gateway) and code for it; databases, Kafka, Valkey, log store; first reviewed commit |

## What the merge does

| Part | State after the merge |
| --- | --- |
| Four tenants | Argo CD creates eight namespaces, `<service>` and `<service>-test`, on **both** clusters, as for every tenant: quota, limits and network policies. No pod runs there. `deploy.test` and `deploy.prod` are `false` |
| Projects | Eight new Argo CD projects for the services and seven for the add-ons |
| Traefik | May read the two gateway namespaces, their Secrets included, as in every namespace with routes. None may be there |
| Admission policies | Bindings of the new controllers and of the gateway, each only in its own namespaces; the binding of Traefik only in the namespaces with routes; no Secret in `api-gateway` and `api-gateway-test`; in test one more image for every service namespace, Schemathesis by digest; a new policy against [renamed metrics](observability.md#metrics-of-the-pods) |
| Seven add-ons: `argo-rollouts-<service>`, `mail-test`, `api-gateway-access` and `api-gateway-secrets` | Applications without objects |
| Sealed Secrets | The namespaces of three services are listed. The add-on is still off |
| Observability, edge | They render the same objects as before |
| Library chart `vilna-service` | Version 0.12.0 with the egress classes `mail` and `logs` is published and signed by the existing workflow. No service uses it before its own pull request |
| `release-pr.yml` | A manual run may name the four repositories. It refuses each one until its reviewed baseline is set. No new schedule. The check also knows the version lines of `Cargo.toml` and `Cargo.lock`, for every service |

**The gateway has two names.** Its tenant, namespace and Application are `api-gateway`, because the plan, the chart
`vilna-service` and the network rules use this name. Its repository, chart and image are `api-gateway-service`.

## Decision: secrets of the gateway

The gateway needs nine Secrets: eight with passwords for the database, Kafka and Valkey or the key of its access log, and one
with the public keys of the tokens. Its namespace has a route, and Traefik v3.8.3 reads **every** Secret of a namespace with
routes. The owner accepted that only while no Secret is there ([ADR-52](edge.md#access-of-traefik)). Taking this right from
Traefik does not work: without it, it loads no route at all.

**Recommendation: option 1.** Its platform side is ready and off. Options 2 and 3 are not built.

| Option | How | Risk and cost |
| --- | --- | --- |
| **1. A namespace only for the secrets (recommended)** | Sealed Secrets opens them in the namespace `api-gateway-secrets`, without a route. A Role there lets each account of the gateway `get` its own Secrets by name. The gateway reads them at its start and keeps them in memory | ADR-52 stays as it is, and the edge can read none of them. The gateway needs the API server anyway, for `tokenreviews`. Work in api-gateway-service: code that reads a password through the API instead of `secretKeyRef`, in the gateway, the control part and both Jobs. A new password needs a restart. If the API server is down, no new gateway pod starts |
| 2. A small proxy in front | The route and a proxy without secrets are in a namespace of their own. The proxy sends everything to the gateway, whose namespace Traefik no longer sees | ADR-52 stays too, and the gateway does not change. But every API request passes one more part, which needs pods, updates, limits and the address of the client |
| 3. Accept it | The owner extends ADR-52: Traefik may read the Secrets of the gateway | No work. Whoever takes over Traefik, the part next to the internet, has the TLS key of the gateway and its passwords for the database, Valkey and Kafka. The network policies keep Traefik itself away from these, so a second broken-into pod is needed to use them. The keys for signing tokens are not there; the gateway has only the public ones |

Do not add `api-gateway` to `additionalNamespaces` or to `routeSecrets.exemptions`, whatever the decision is.

### Option 1 in detail

The add-on `api-gateway-secrets` has the rights and a place for each sealed value:

| Account | May read |
| --- | --- |
| `iam-gateway` | `iam-gateway`, `iam-gateway-bootstrap`, `iam-valkey` |
| `iam-control` | `iam-control`, `iam-control-access-log`, `iam-control-database`, `iam-control-probe` |
| `iam-bootstrap` | `iam-control`, `iam-control-access-log`, `iam-control-database` |
| `iam-migrate` | `iam-migrate-database` |

The ninth, `iam-jwt-public-keys`, holds public keys only. It becomes a ConfigMap of the chart of the gateway.

What api-gateway-service must change: read the Secrets through the API; accounts of their own for the Jobs `iam-migrate` and
`iam-bootstrap`, which use `default` today; a mounted token for all four accounts; the label
`vilna.io/egress-api-server: "true"` on their pods. The Jobs are PreSync hooks, so at the first sync their accounts and the
ConfigMap with the public keys must be hooks of an earlier wave, or the Jobs become Sync hooks.

Switch it on, after the decision, in this order:

1. One pull request makes the namespace: `api-gateway-secrets` with `enabled: true` in
   `platform/addons/namespaces/values-test.yaml`.
2. One pull request lets Sealed Secrets work there: `api-gateway-secrets` in `additionalNamespaces` of
   `platform/addons/sealed-secrets/values-test.yaml`, in `ADDON_EXTRA_NAMESPACES["sealed-secrets"]` of
   `scripts/platform_tree.py`, in the destinations of `platform/projects/addon-sealed-secrets.yaml` and in
   `platform/rbac/sealed-secrets.yaml`. The namespace must exist before, or the controller does not start.
3. The owner seals each value and puts it into `secrets.<name>.encrypted` of
   `platform/addons/api-gateway-secrets/values-test.yaml`. `sealing-test.crt` is the public certificate of the controller
   ([how to get it](platform-tree.md#switch-on-order)). The command reads the value from the standard input. End with Ctrl-D
   twice and without Enter, or a line break becomes part of the password:

   ```bash
   kubeseal --raw --scope strict --cert sealing-test.crt --namespace api-gateway-secrets --name iam-valkey --from-file=/dev/stdin
   ```

4. The same pull request sets `enabled: true` there.

## Rights at the Kubernetes API

A service may not write these itself, so the add-on `api-gateway-access` has them. It gives no right to any Secret.

| Who | Right | Where |
| --- | --- | --- |
| `iam-gateway` | `get`, `list`, `watch` on EndpointSlices | Its own namespace and those of the three services, each in the same environment. The admission policy `vilna-tenancy-rbac` admits exactly these |
| `iam-control` | `get`, `list` on pods | Its own namespace |
| `iam-control` | `create` on `tokenreviews` | The cluster |
| Pods of the gateway with the label `vilna.io/egress-api-server: "true"` | The network way to the API server, port 6443 | Its own namespace. It is no egress class, so no other service can ask for it |

With it `platformGrants.endpointSlices` of the chart of the gateway stays off: the Role is here.

## Needs of the services

State: **ready** = in this repository, off; **open** = nobody has delivered it; a link = a pull request that is not merged.

### All four

| Need | Who delivers it | State |
| --- | --- | --- |
| Tenant, namespaces, quota, network policies | Platform | ready |
| Own Argo Rollouts controller | Platform | ready, `argo-rollouts-<service>` |
| Chart in `deploy/chart`, signed image and chart | The service | api-gateway-service and core-service have a complete chart. The templates of user-service and notification-service are still `.yaml.txt`, so they render nothing. Nothing is published |
| Publishing switched on: `USER_SERVICE_PUBLISH_ENABLED`, `NOTIFICATION_SERVICE_PUBLISH_ENABLED`, `CORE_SERVICE_PUBLISH_ENABLED`, `API_GATEWAY_PUBLISH_ENABLED`, the environment `publish` with its signing key | Owner | open |
| Values sealed for the cluster, with `kubeseal`. The checks of user-service and core-service stop the publishing while a placeholder is left | Owner, after Sealed Secrets runs | open |
| `kafka: true` in the tenant | Platform, after [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) (Kafka). That pull request brings the admission control and leaves two things for later: to lift TN001, and a second Application `<service>-test-kafka` | open |
| Topics, users, ACLs and sealed Kafka passwords, declared under `kafka` of the library chart | The service, with a library version that has [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open: all four charts use 0.8.0. core-service needs none yet; its planned topics `customer.*` do not have the prefix `core.` that 902 grants |
| ConfigMaps `kafka-ca` and `valkey-ca` in the namespace of the service | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902): the tenancy chart writes them for each tenant with the egress class, from `authorities` in `platform/tenancy/values.yaml`. No replicator is needed | open, after the [decision](#owner-decisions) where the certificates come from |
| A setting for the private CA of Valkey. Without it a service trusts only public roots and cannot connect | user-service, notification-service, core-service; the gateway has it | open |
| `followRedirects: false` in each endpoint of a ServiceMonitor | The services and the library chart, then Platform makes the policy require it | open, before the [metrics](#switch-on-the-metrics) |
| `BASELINES` and `MERGERS` in `scripts/_release_origin.py`. Without them no release pull request opens | Owner names the [first reviewed commit](#owner-decisions) | open |
| Promotion to prod: `promote.yml` and `service-rollback.yml` probe `/version.json` from outside. No backend has it, and three have no public host | Platform, before prod. The scripts already find the tenant `api-gateway` of the repository `api-gateway-service` | open, not needed for test |
| Routes in the gateway: the Job `route-register` (S7.7 of the plan) applies `deploy/routes/<service>.json` | Platform, in the library chart. The gateway admits its account with `serviceAccounts` | ready in the library chart, off ([Route registration](route-registration.md)). The client and the gateway that accepts the token are open. Until then the gateway has no route to a service. core-service only after its issues are closed |
| Time of the arm64 build: emulated, with a limit of 60 minutes, never timed | Each service times it. Platform offers a native runner if it is too slow | open |
| Tests against the deployed service and the status `deploy/verify` | Platform: [Test gates](test-gates.md). The service adds the caller and its suites | ready, off; not needed for the first deploy |
| Somebody who gets the alerts. Today nobody does ([who sees an alert](observability.md#who-sees-an-alert)) | Owner | open |
| The release check accepts the version commits of a Rust repository | Platform | ready: `Cargo.toml` and `Cargo.lock` |

### user-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets may work in its namespaces | Platform | ready |
| `SealedSecret` in the offline chart checker (AD005) | Platform | ready |
| Schemathesis image admitted | Platform | ready, only in test |
| Mail catcher `mailpit.mail-test.svc`, 1025 and 8025, class `mail` | Platform | ready, `mail-test` |
| `kube_pod_owner`, `kube_pod_status_ready`, `kube_deployment_status_replicas_available` and the restarts, with plain `namespace` and `pod` | Platform | ready, [`workloads`](observability.md#metrics-of-the-pods) |
| Its ServiceMonitors and alerts are read, 9090 and 9091 scraped | Platform, at the switch-on | [step 8](#order-in-test) |
| PostgreSQL 19, database and login `users`: `pg-pooler.databases.svc:5432` for the service, `pg-rw.databases.svc:5432` for the migration, Secret `pg-role-users` in its namespace | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (databases) | open. 905 also changes the class `databases`: one namespace `databases` on each cluster, as user-service expects |
| Kafka user `user-service` at `kafka.kafka-test.svc:9093`, the topics `user.events.v1`, `.retry`, `.dlq` and `notifications` | user-service declares them, [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) permits them | open |
| Valkey login with the keys `us:*`, 100 MB, no early eviction | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open. The whole instance has `maxmemory: 100mb` there |
| Flag relay `flags.flags-test.svc:1031` | [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) (flags) | open. Decided in 904: one namespace `flags` on each cluster. Its switch-on sets `shared: true` for the class here and in the library chart; user-service must then use `flags.flags.svc:1031`. 904 must also list `deploy/flags/test.yaml` of user-service in `retriever.sources` |
| R2 bucket `user-service-avatars-test` and its token | Owner | open |
| Mail relay `smtp-relay.brevo.com:587` | Owner, only for prod | open |
| Its own `networkpolicy.yaml.txt` must stay unrendered: the platform refuses a NetworkPolicy of a service | user-service | open, when the templates get their real names |
| Host `api`, so that a client reaches it | Platform, [with the gateway](#the-host-api) | ready, not published |
| OAuth client for the smoke test. It can be added only after the first migration made the tables | Owner, with SQL | open, [step 10](#order-in-test) |
| Archive of the audit log for 400 days | Not planned | open |
| CronJob `user-service-reap`, every 5 minutes. The policy `vilna-tenancy-load-cronjobs` refuses every CronJob but the load, in test and in prod, so **the first sync fails** | Platform, after the [owner](#owner-decisions) agreed to the exception | open, before step 9 |

### notification-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets, AD005, metrics of its pods | Platform | ready, as above |
| Its metrics on 8080 are scraped: `scrapePorts: [8080]` in its tenant. The port also serves the API, so it stays closed to the monitoring until then | Platform, at the switch-on | [step 8](#order-in-test) |
| Read right on `notifications` and on `iam.events.v1`, group `notification-history` | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open, granted there |
| Write right on `notifications`: notification-service writes `notification.unread-count` to it, and core-service writes too | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open: 902 gives the topic to user-service, and a grant there never gives Write. Both services also declare the topic as their own; one must stop |
| Secret `kafka-user-notification-service` | notification-service, sealed in its chart. 902 names the key like the user, `notification-service`; its chart reads the key `password`. One must change | open |
| Secret `valkey-notification-service` for the history, `valkey-history.valkey-test.svc.cluster.local:6379` with TLS | Owner seals it; the login is in [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open |
| Library chart: variables from Secrets, a CA volume, `minReadySeconds`, an analysis argument with `podTemplateHashValue`, metrics on the HTTP port | Platform. In no pull request yet. Until then the service needs templates of its own | open |
| Its smoke test must not be a Job of Argo Rollouts: the policy for load Jobs refuses it | notification-service: run it after the sync, as user-service does | open |
| Address of the CRM for CORS | CRM launch | open |

### api-gateway

| Need | Who delivers it | State |
| --- | --- | --- |
| Where its secrets live | Owner | [open](#decision-secrets-of-the-gateway); the platform side of option 1 is ready |
| Tenant name and repository name told apart, or no release is possible | Platform | ready |
| Way to the services on 8080 and back | Platform | ready, `egress-services`. The pods of the load do not have it |
| Host `api` on the edge | Platform | ready, [not published](#the-host-api) |
| The load of a canary: `api-gateway-test` in `loadNamespaces`, Jobs with the name `iam-gateway-load` | Platform | ready. The checks add the gateway to the load together with its host |
| Recording rules `service:*` for `iam-gateway` | Platform | ready, [step 5 of the metrics](#switch-on-the-metrics) |
| Plain HTTP on 8080 between edge and gateway | Both | ready. Its ADR 0040 waits for the [owner](#owner-decisions) |
| Header with the address of the client. Until then all clients share the limits of one edge pod, so the host must not be published | [Owner](#owner-decisions), with open point 1 of ADR-52 | open |
| Its project may write Job, ServiceMonitor and PrometheusRule, still no Secret, Role or RoleBinding | Platform | ready. Then the chart sets `platformGrants.monitoring`, `migrate.enabled` and `bootstrap.enabled` |
| Its metrics are read: 9092 of the gateway, 8081 of `iam-control` | Platform | ready for 9092. 8081 is also the control API, so the monitoring gets it only with the [metrics](#switch-on-the-metrics) |
| Its rights at the Kubernetes API and the way there | Platform | ready, [`api-gateway-access`](#rights-at-the-kubernetes-api) |
| Valkey user `api-gateway-service`, keys `rl:*`, `valkey-0.valkey-test.svc.cluster.local:6379` with TLS | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open |
| Database `gateway` at `pg-rw.databases.svc:5432` with two logins, `iam_runtime` and `iam_owner`, and more than 34 connections: three `iam-control` pods of a rollout hold 34 | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) has one login, `gateway`, with 30 connections, and leaves the way for its password open | open |
| ConfigMap `iam-database-ca` with the CA of the database. The gateway checks the server name (`verify-full`) | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) publishes no CA. Proposal: a third entry in `authorities` of [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open |
| Log store at `victoria-logs.logs.svc:9428` | The class `logs` is ready, no tenant may use it yet. [The rest](#the-log-store): the store of [Edge and logs](edge-and-logs.md) is switched on, then api-gateway-service | open, before the gateway. Without a store `iam-control` does not become ready |
| Its decision Service on port 9091 for other services | Platform, when the first service needs it | not needed now |
| A weekly CronJob for the drill of its state, and container CPU and memory for a part of the alert `IamGatewaySaturation` | Platform. The policy for CronJobs refuses it, and nothing scrapes these metrics | not needed for the first deploy |
| Kafka users `iam-*` and the topics `iam.policy.state.v1`, `iam.events.v1`. Its chart has four Secrets and a declaration of its own; 902 expects one Secret `kafka-user-api-gateway-service` and `vilna-service.kafka` | api-gateway-service declares them, [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) permits them | open |
| Size | Platform | ready, [`small` holds it](#does-it-fit). Provisional: S16.10 measures it |

### core-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets, AD005, metrics of its pods | Platform | ready |
| Port 9090 for the monitoring, the classes `databases` and `valkey` | Platform | ready. `kafka` and 9464 follow with its worker |
| Its security blockers: the issues 330, 332, 335, 343 and 344 of core-service | core-service | fixed on `main`; the owner closes the issues. **The gateway gets no route to it before** |
| Database `core` with two logins: `core-db-migrate` owns the schema, `core-service` only reads and writes rows, only reads `doctrine_migration_versions` and has a `statement_timeout`, for example 5 s | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) has one login, `core` | open |
| Valkey user with the keys `cs:*` | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open |
| Public key of user-service as a JSON Web Key Set in its values | user-service, then core-service | open |
| `forwardCredentials: true` for it in the gateway, or every request gets 401 | api-gateway-service | open |
| A test account, so that its gate can read data. The gate works without it, but reads no data | Platform, with user-service | open |
| `ROLE_ADMIN` in the token of an administrator | user-service | open |

## Does it fit

**Yes**, in both clusters. The values are requests in Git and estimates of the
plan, no measurement. The base is the table of
[#906](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/906) (add-ons, website, k3s, system); added are the
quotas of the CRM and of the four services, their controllers, the mail catcher, Sealed Secrets, and the add-ons of 902, 904
and 905. Prod is judged with one node down. The limits of the plan are 60 percent of the memory and 70 percent of the CPU.

| | Test: 8 CPU, 24 GB | Prod: 16 of 24 CPU, 48 of 72 GB |
| --- | --- | --- |
| Base of 906 | 0.9 CPU, 4.3 GB | 1.6 CPU, 4.9 GB |
| Quotas of the CRM and the four services | 2.5 CPU, 2.7 GB | 5.0 CPU, 5.4 GB |
| Their five Rollouts controllers | 0.25 CPU, 0.7 GB | 0.5 CPU, 1.3 GB |
| Kafka, Valkey, databases, flags | 0.4 CPU, 2.2 GB | 1.2 CPU, 6.1 GB |
| Mail catcher, Sealed Secrets | 0.02 CPU, 0.1 GB | 0.01 CPU, 0.03 GB |
| **Sum of the requests** | **4.1 CPU (51 %), 10.0 GB (42 %)** | **8.3 CPU (52 %), 17.8 GB (37 %)** |
| If every memory limit is reached | 19.4 GB (81 %) | 36.1 GB (75 %) |

- core-service fits: at its peak 200m, 384 MiB, limits of 768 MiB in test, and 300m, 576 MiB, 1,152 MiB in prod.
- **The gateway fits now, and not with much more.** Its chart asks for 150m and 224 MiB in test, 400m and 512 MiB in prod,
  and for at most 512 and 992 MiB during a rollout. `small` admits 512 and 1,024 MiB. A policy with a million users needs up
  to 1.62 GiB in each gateway pod, which does not fit.
- **Its old manifests in `deploy/kubernetes/` do not fit** and must not be used: six gateway pods and two control pods ask
  for about 9.6 CPU. Test would need 13.1 of 8 CPU, prod 16.8 of 16.
- The CPU ends first, not the memory. The memory has room even when all parts reach their limits.
- user-service fits `small`: at its peak 300m, 352 MiB, limits of 960 MiB in test, and 525m, 768 MiB, 1,920 MiB in prod. In
  test only 64 MiB of limits are left.
- The plan counts all test apps together with 1.95 GB. The quotas allow 6 GiB of limits for the six services in test.
- cert-manager and the replicator are not in the sum, about 0.15 GB. #902 needs both.

## Order in test

The services go one after the other, because each needs something of the one before:

| | Service | Why here | Different from the steps below |
| --- | --- | --- | --- |
| 1 | user-service | It signs the tokens and writes the events that the others read | |
| 2 | core-service | It needs only the databases, Valkey and the public key of user-service | No steps 5 and 10, no mail catcher, no Kafka |
| 3 | notification-service | It reads the topic of user-service | No step 10, no mail catcher. `scrapePorts: [8080]` in step 8 |
| 4 | api-gateway | Its routes lead to the three others | [Its own steps](#the-gateway-in-test) |

**The library chart and the open pull requests.** This preparation came to `main` together with the test gates, the shadow
canary, the logs, the local cluster and the release stories, and its library chart is 0.12.0. [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) carries 0.8.1
and [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) 0.9.0. **A published version never changes, and one that is lower misses what the higher one
has.** So whichever of the two is merged after 0.12.0 takes the next free number above it. 0.12.0 has neither Kafka nor the new
database namespace. Every merge needs new digests in `platform/versions.yaml`.
Only step 4 needs this preparation: the namespace
`user-service-test` must exist before 905 gets the sealed copy of the password.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | Merge the platform preparation | `tenancy-user-service` and every other Application are Synced and Healthy. **The namespaces exist now**, which steps 2 and 4 need | Revert. The empty namespaces stay |
| 2 | Claude, owner merges | Sealed Secrets on in test ([order](platform-tree.md#switch-on-order)). All namespaces of `additionalNamespaces` must exist, or the controller does not start | The Application is Healthy | `createController: false`, never `enabled: false` |
| 3 | Claude, owner merges | Two pull requests: `argo-rollouts-user-service` and `mail-test` with `enabled: true` in `platform/addons/namespaces/values-test.yaml`, then `enabled: true` in `values-test.yaml` of both add-ons | Both are Healthy | `enabled: false` in the add-ons |
| 4 | Owner, Claude | Data, each with its own runbook: [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) with the sealed copy of the password for `user-service-test`; Kafka and Valkey of [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), and with them `kafka-ca` and `valkey-ca` through `authorities`; flags of [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) | `pg-role-users` and `kafka-ca` are in `user-service-test` | The runbook of each |
| 5 | Claude, owner merges | `kafka: true` possible: lift TN001 and create the second Application `user-service-test-kafka` ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), "Turn it on", step 7) | The checks accept `kafka: true` | Revert |
| 6 | Maintainer of the service, owner | In the service: the templates get their real names, the first version of the library chart that has [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), topics, users and ACLs under `kafka`, the R2 bucket and its token, all values sealed, the CA of Valkey, the name of the flag relay, publishing switched on. Then the rulesets and the App, as steps 2 to 4 of the [CRM launch](crm-launch.md#part-1-before-the-first-release) | `platform-readiness.py --env test` of user-service passes, and image and chart are published and signed | Nothing runs yet |
| 7 | Owner | Baseline: the reviewed commit of `main` of the service and the mergers, in `scripts/_release_origin.py` | A manual run of `Release PR` for the service does not say `has no reviewed first commit` | Revert |
| 8 | Claude, owner merges | [Metrics and alerts](#switch-on-the-metrics) (for notification-service also `scrapePorts: [8080]`), and `user-service-test` on the [status page](status-page.md), or nobody sees the result of step 9 | `up` is 1 for the controller, and the page lists the namespace | Revert |
| 9 | Claude, then owner | `deploy.test: true` and `kafka: true` in the tenant. After that merge the first release: `gh workflow run release-pr.yml -R VilnaCRM-Org/bootstrap-infrastructure -f service=user-service` | The pods are ready, and the Job `smoke` reads its mails from the catcher. **The Job `k6-smoke` fails this once**, because its OAuth client cannot exist before the tables do | `deploy.test: false` stops updates and keeps what runs; revert `release.yaml` in the service |
| 10 | Owner | Add the OAuth client of the smoke test in the database (`docs/platform.md` of user-service), then sync again | `k6-smoke` passes | Delete the client |

Unit tests and chart tests state that these parts are off. Each of these pull requests changes them, and the digest in
`platform/versions.yaml`. A change of a tenant also changes its recorded render in
`tests/fixtures/platform/tenancy/render/pass/<tenant>.yaml`, and for the gateway the tests that say where 8081 is open. `deploy.test: true` of the
gateway also stops the tests that use its tenant with `kafka: true` until step 5 has lifted TN001.

### The gateway in test

After its [decision](#decision-secrets-of-the-gateway) and the open rows of its table, and when the three services run:

1. Steps 3, 5, 6 and 7 with `argo-rollouts-api-gateway`, [option 1](#option-1-in-detail) and the [log store](#the-log-store).
2. `enabled: true` in `platform/addons/api-gateway-access/values-test.yaml`. It writes nothing in a namespace of its own, so
   it needs none.
3. The [host](#the-host-api) on the edge without the public name. The canary analysis needs it, because the load enters there.
4. The [metrics](#switch-on-the-metrics), with `scrapePorts: [9092, 8081]` in its tenant.
5. `syntheticLoad: {test: true, prod: false}` and `deploy.test: true` in its tenant, then the first release.
6. The first administrator, with the Job `iam-bootstrap`. Then the public name, after the
   [decisions](#owner-decisions) about the client address and about who may reach it.

### The log store

The chart of the gateway pushes its access log to the store, and `iam-control` reads it back; without the store it does not
become ready. The address is `http://victoria-logs.logs.svc:9428`, from [Edge and logs](edge-and-logs.md), and each
cluster has its own store with this name. The class `logs` of the tenancy and of the library chart leads there.

**The store has no login.** Who reaches 9428 can read each line of the cluster, the audit lines too, and write lines in the
name of another service. A pushed line also bypasses the collector, which keeps only the
listed fields, shortens client addresses and feeds the archive. So the store admits no push from a program. The proposal, one of
the [owner decisions](#owner-decisions):

- The gateway writes its access log to its own output, in the form of [Edge and logs](edge-and-logs.md).
- Only `iam-control` reads the store: in test directly, in prod only through a proxy with a login that shows it the lines
  of the gateway (`vmauth`). The proxy does not exist yet.

What is missing for test:

1. TN009 refuses a policy of a test namespace that leads to `logs`, as it does for every namespace that is not in
   `SHARED_NAMESPACES` of `scripts/platform_tenancy.py`. The exception is part of the decision. It mixes no data, because
   test and prod are two clusters. The change is [below](#the-two-exceptions): `logs` in that list, and `logs` instead of
   `observability` in the tenant `api-gateway`. The same change removes the fixture
   `TN009-test-selects-log-store.yaml`, which states the refusal. **`egress` of a tenant knows no environment**, so prod gets the way out too,
   and there only the policy of the store is in between.
2. The store is on, by [its own runbook](edge-and-logs.md). The runbook needs an exception of its
   own: PT014 must accept the Pod Security level `privileged` for the namespace `logs`.
3. The policy `victoria-logs` of that chart admits one more peer on 9428, **only in the values of test**:

   ```yaml
   - namespaceSelector:
       matchLabels:
         kubernetes.io/metadata.name: api-gateway-test
     podSelector:
       matchLabels:
         vilna.io/egress-logs: "true"
   ```

4. In api-gateway-service: the access log goes to the output instead of `accessLog.pushUrl`, `accessLog.queryUrl` gets the
   new address, and `logs` replaces `observability` in the classes of `iam-control` (`_helpers.tpl`). `iam-gateway` needs
   neither of the two (`values.yaml`). It needs library chart 0.12.0 or higher. **The lines then
   have the form of the collector.** Only a JSON line with `audit_event` on the top level counts as a line of the gateway
   and goes to the archive, and only with the listed fields. So the output must follow that contract, and the query of
   `iam-control` must match it, or it finds nothing.

### Switch on the metrics

`platform/addons/observability/tests/values/backend.yaml` has the lines of all four services, and the chart tests render
them. One pull request for each service.

**Before the first one**, close the redirects of a scrape ([why](observability.md#access)): the policy `vilna-tenancy-metrics`
requires `followRedirects: false` in each endpoint, and the library chart and the four services set it.

1. Copy its lines to `platform/addons/observability/values-test.yaml` and leave the file as it is, because a test compares
   both: `targets`, `watch`, `watchNamespaces`, `workloads`
   and `clients`. **A list in `values-test.yaml` replaces the one of the base values. Keep the entries that are there, or
   the canary analysis of the website and the CRM is cut off.** A unit test compares the file with what runs.
2. Add both namespaces of the service and its controller to `ADDON_EXTRA_NAMESPACES["observability"]` in
   `scripts/platform_tree.py`, to `platform/projects/addon-observability.yaml` and to `platform/rbac/observability.yaml`.
   The admission policy already admits these bindings.
3. With the first entry of `workloads` the Role of kube-state-metrics in `website-test` and `crm-test` gets `deployments`
   too, so its pins change as well.
4. For notification-service set `scrapePorts: [8080]`, for the gateway `scrapePorts: [9092, 8081]` in the tenant.
5. Only the gateway has a route of the edge, so only it is in `services` and not in `workloads`. The entry is
   `{name: iam-gateway, namespace: api-gateway-test}`: its canary analysis asks for the name of its Rollout.

## The host api

`api.vilnacrmtest.com` is prepared and not reachable. The edge has no listener for it, and no stack file lists the host.
`platform/addons/edge/tests/values/api-host.yaml` holds the lines for the edge, and the check of the edge renders and tests
them on every pull request: only `api-gateway-test` may own the host.

When the gateway runs in test:

1. Copy the lines of `api-host.yaml` to `platform/addons/edge/values-test.yaml` and keep the file: the check reads it. This restarts Traefik once.
2. **Owner decides** who may reach the API in test, and approves the apply that adds `api` to `publicHosts.hosts` of the test
   stack ([Hosts without a backend](cloudflare-access.md#hosts-without-a-backend-api-shadow-api-and-flags-s37)).

## The mail catcher

[Mailpit](https://mailpit.axllent.org) in the namespace `mail-test`. It never sends a mail: it has no relay, and its network
policy allows no way out. A service reaches it with the egress class `mail`. In prod the class leads to a namespace that does
not exist, and PT017 refuses the add-on there.

- The mails are in memory: at most 500, for 24 hours, and none after a restart.
- **Every service with the class reads the mails of all services.** Use only made-up people in test.
- Any login is accepted, without TLS. Never give a real password to it.
- It has no page for people. To look at a mail, use a port-forward.

## Owner decisions

| Decision | Recommendation | Needed before |
| --- | --- | --- |
| Where the secrets of the gateway live | [Option 1](#decision-secrets-of-the-gateway): a namespace of their own | The work in api-gateway-service |
| Where the certificates of Kafka, Valkey and the databases come from | A private authority of cert-manager on each cluster; its public certificate goes into `authorities` ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902)) | Step 4 |
| Two logins for `core` and for `gateway` instead of one | Yes, in [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905): a break-in into a service cannot change its tables. Take the names of the services | Step 4 of core-service |
| First reviewed commit and the people who may merge, for each service | The commit of `main` that switches on the publishing, after a review of the whole repository; `@Kravalg` alone | Step 7 |
| Plain HTTP between edge and gateway (ADR 0040 of api-gateway-service) | Accept: as for every service. The network policy admits only the edge | The gateway in test |
| May user-service run its CronJob `user-service-reap`? | Yes, exactly this one: its name, its schedule and `concurrencyPolicy: Forbid`, only in its two namespaces. The other way is a loop in one of its workers. The change is [below](#the-two-exceptions) | Step 9 |
| How the gateway uses the [log store](#the-log-store), which has no login and holds the audit lines of the cluster | It writes to its own output, as [proposal 13](../specs/issue-307-k8s-native-platform/edge-logs-status.md#proposals-for-the-owner) says, and does not push. `iam-control` reads: in test directly, with the exception to TN009; in prod only through a proxy with a login. If you want the push instead, the store must admit it and its lines have no filter and no archive | The gateway in test |
| Header with the client address | `CF-Connecting-IP`, believed only from the pods of the edge, after Traefik drops what does not come from the tunnel (open point 1 of ADR-52) | The public name |
| Who may reach `api` in test | Only the team, through Cloudflare Access | The public name |

## Not proven yet

- Nothing of this has run on a cluster: no second, third or sixth Rollouts controller, no mail through Mailpit, no copied
  metric label from the live operator, no refusal by the policy `vilna-tenancy-metrics`. Its rules were evaluated with the
  CEL library only, with ServiceMonitors in the form that the four services use. The label rules were tried with the library of vmagent v1.157.0.
- The name `api-gateway-service` in the ApplicationSet with a live Argo CD. The fixtures of the cluster test have no gateway.
- The load of a canary of the gateway and its Job on a cluster. The policy `vilna-tenancy-load-jobs` was evaluated with the CEL
  library against the Job that the chart of the gateway renders: it is admitted in the two namespaces of the gateway only.
- The rights of `api-gateway-access` and of option 1 with the running gateway. It cannot read a Secret through the API yet.

## The two exceptions

Both wait for the [owner](#owner-decisions). They are not in the code.

**The CronJob of user-service**, in `platform/addons/admission-policies/templates/load-jobs.yaml`, before `variables:`:

```diff
+  {{- if $cron }}
+  # The reaper of user-service, only as it is reviewed. The image policy judges its pods.
+  matchConditions:
+    - name: not-the-reaper-of-user-service
+      expression: >-
+        !(request.namespace in ['user-service', 'user-service-test'] &&
+        object.metadata.name == 'user-service-reap' &&
+        object.spec.schedule == '*/5 * * * *' &&
+        has(object.spec.concurrencyPolicy) && object.spec.concurrencyPolicy == 'Forbid')
+  {{- end }}
```

Tried with the CEL library: it lets this CronJob pass, and not one in another namespace, with another name, each minute, or
without `Forbid`. Every CronJob but the load is refused today, so the first sync of user-service fails without it.

**The way of the gateway to the log store.** TN009 refuses a policy of a test namespace that leads to a namespace that is not
known as shared:

```diff
--- a/scripts/platform_tenancy.py
-SHARED_NAMESPACES = frozenset({"edge", "observability", "kube-system"})
+SHARED_NAMESPACES = frozenset({"edge", "logs", "observability", "kube-system"})
--- a/platform/tenancy/tenants/api-gateway.yaml
-  egress: [observability, databases, kafka, valkey]
+  egress: [databases, kafka, valkey, logs]
```

Tried on a copy: the tenancy check is clean with it. The same change removes the fixture `TN009-test-selects-log-store.yaml`,
records the render of the tenant again and adds the rows of the cluster test.
