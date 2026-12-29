# Backend launch: from the prepared platform to four services

What the platform has ready for `user-service`, `notification-service`, `api-gateway` and `core-service`, what each of
them still needs and from whom, and the order in which they are switched on in the test cluster. Everything here is
**switched off**, except for the stores (databases, Kafka and Valkey) in test and prod, user-service in both, and with it its controller of Argo Rollouts, its metrics, its entry on the status page, the mail catcher and the release report. For the gateway its controller, its [rights](#rights-at-the-kubernetes-api), the Roles for its secrets, and its two database logins are on in test and in prod, and so are its two switches `deploy.test` and `deploy.prod`; its pods come with its releases. The log store is on in both, in prod with a proxy. For user-service it also lists [what prod needs](#user-service-to-prod); for notification-service and core-service prod comes later.

- **Owner** is `@Kravalg`. **Claude** prepares pull requests and checks from outside; the owner merges.
- The needs were read on 2026-12-25 from `main` of user-service (`5c71305`, `docs/platform.md`), api-gateway-service
  (`300322e`, `docs/helm-chart.md` and `docs/service-release.md`) and core-service (`ad348e6`, `docs/platform.md`), and from
  [notification-service#68](https://github.com/VilnaCRM-Org/notification-service/pull/68) (`bc6181e`), which is not merged.
  Those of user-service were read again on 2026-12-27 from [user-service#637](https://github.com/VilnaCRM-Org/user-service/pull/637) (`71bbff3`), which is merged as `5107469`.
- Names and ports of the stores are those of [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) (Kafka, Valkey), [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) (flags) and [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (databases). All
  are on `main`, 904 as a part of [#924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924), and off until their own switch-on.

| Service | Covered here | Waits for |
| --- | --- | --- |
| user-service | Tenant, controller, Sealed Secrets, mail catcher, Schemathesis, metrics of its pods, release check | Databases, Kafka, Valkey, flags; merge of its pull request, its sealed values; first reviewed commit |
| notification-service | Tenant, controller, Sealed Secrets, metrics of its pods, release check | Kafka with the right to read `notifications` and the topic of core-service, another place for its unread count, Valkey history; merge of its pull request, its sealed values; first reviewed commit |
| core-service | Tenant with port 9090, controller, Sealed Secrets, metrics of its pods, release check | Databases with two logins, Valkey; public key of user-service, sealed values; first reviewed commit |
| api-gateway | Tenant with `deploy.test` and `deploy.prod` on, controller, host `api`, load, recording rules, rights at the Kubernetes API, Jobs and monitoring in its project, a place for its secrets, two database logins, log store. [What is on](#the-gateway-in-test) | Its first published image and its first administrator |

## What the merge does

| Part | State after the merge |
| --- | --- |
| Four tenants | Argo CD creates eight namespaces, `<service>` and `<service>-test`, on **both** clusters, as for every tenant: quota, limits and network policies. No pod runs there. `deploy.test` and `deploy.prod` are `false`, except both of user-service (since step 9 and the [launch in prod](#user-service-to-prod)), `deploy.test` of api-gateway (since [step 4 there](#the-gateway-in-test)) and its `deploy.prod` (since step 5 of [the gateway in prod](#the-gateway-in-prod)) |
| Projects | Eight new Argo CD projects for the services and seven for the add-ons |
| Traefik | May read the two gateway namespaces, their Secrets included, as in every namespace with routes. None may be there |
| Admission policies | Bindings of the new controllers and of the gateway, each only in its own namespaces; the binding of Traefik only in the namespaces with routes; no Secret in `api-gateway` and `api-gateway-test`; in test one more image for every service namespace, Schemathesis by digest; a new policy against [renamed metrics](observability.md#metrics-of-the-pods) |
| Seven add-ons: `argo-rollouts-<service>`, `mail-test`, `api-gateway-access` and `api-gateway-secrets` | Applications without objects. Those of the gateway are on [in test](#the-gateway-in-test) and [in prod](#the-gateway-in-prod) |
| Sealed Secrets | The namespaces of three services are listed. The add-on is on in test and prod |
| Observability, edge | They render the same objects as before |
| Library chart `vilna-service` | Version 0.12.0 with the egress classes `mail` and `logs` is published and signed, 0.13.0 too. 0.14.0 follows with the merge that adds it, 0.15.0 likewise. No service uses one of them before its own pull request |
| `release-pr.yml` | A manual run may name the four repositories. It refuses each one until its reviewed baseline is set. user-service and api-gateway-service have one; only user-service has a schedule. The check also knows the version lines of `Cargo.toml` and `Cargo.lock`, for every service |

**The gateway has two names.** Its tenant, namespace and Application are `api-gateway`, because the plan, the chart
`vilna-service` and the network rules use this name. Its repository, chart and image are `api-gateway-service`.

## Decision: secrets of the gateway

The gateway needs nine Secrets, and in prod a tenth with its login at the proxy of the log store. Of the nine, eight have passwords for the database, Kafka and Valkey or the key of its access log, and one
has the public keys of the tokens. Its namespace has a route, and Traefik v3.8.3 reads **every** Secret of a namespace with
routes. The owner accepted that only while no Secret is there ([ADR-52](edge.md#access-of-traefik)). Taking this right from
Traefik does not work: without it, it loads no route at all.

**The owner chose option 1 on 2026-12-26.** Its platform side is on and has the sealed values, in test and in prod. Options 2 and 3 are not built.

| Option | How | Risk and cost |
| --- | --- | --- |
| **1. A namespace only for the secrets (chosen)** | Sealed Secrets opens them in the namespace `api-gateway-secrets`, without a route. A Role there lets each account of the gateway `get` its own Secrets by name. The gateway reads them at its start and keeps them in memory | ADR-52 stays as it is, and the edge can read none of them. The gateway needs the API server anyway, for `tokenreviews`. Work in api-gateway-service: code that reads a password through the API instead of `secretKeyRef`, in the gateway, the control part and both Jobs. A new password needs a restart. If the API server is down, no new gateway pod starts |
| 2. A small proxy in front | The route and a proxy without secrets are in a namespace of their own. The proxy sends everything to the gateway, whose namespace Traefik no longer sees | ADR-52 stays too, and the gateway does not change. But every API request passes one more part, which needs pods, updates, limits and the address of the client |
| 3. Accept it | The owner extends ADR-52: Traefik may read the Secrets of the gateway | No work. Whoever takes over Traefik, the part next to the internet, has the TLS key of the gateway and its passwords for the database, Valkey and Kafka. The network policies keep Traefik itself away from these, so a second broken-into pod is needed to use them. The keys for signing tokens are not there; the gateway has only the public ones |

Do not add `api-gateway` to `additionalNamespaces` or to `routeSecrets.exemptions`, whatever the decision is.

### Option 1 in detail

The add-on `api-gateway-secrets` has the rights and a place for each sealed value:

| Account | May read |
| --- | --- |
| `iam-gateway` | `iam-gateway`, `iam-gateway-bootstrap`, `iam-valkey` |
| `iam-control` | `iam-control`, `iam-control-access-log`, `iam-control-database`, `iam-control-probe`, and in prod `iam-control-log-store` |
| `iam-bootstrap` | `iam-control`, `iam-control-access-log`, `iam-control-database` |
| `iam-migrate` | `iam-migrate-database` |

The ninth, `iam-jwt-public-keys`, holds public keys only. It becomes a ConfigMap of the chart of the gateway.

What api-gateway-service must change: read the Secrets through the API; accounts of their own for the Jobs `iam-migrate` and
`iam-bootstrap`, which use `default` today; a mounted token for all four accounts; the label
`vilna.io/egress-api-server: "true"` on their pods. The Jobs are PreSync hooks, so at the first sync their accounts and the
ConfigMap with the public keys must be hooks of an earlier wave, or the Jobs become Sync hooks.

Switch it on in this order:

1. One pull request makes the namespace: `api-gateway-secrets` with `enabled: true` in
   `platform/addons/namespaces/values-test.yaml`, and the Roles: `enabled: true` in
   `platform/addons/api-gateway-secrets/values-test.yaml`. Done in both environments.
2. One pull request, **after the namespace exists**, lets Sealed Secrets work there: `api-gateway-secrets` in `additionalNamespaces` of
   `platform/addons/sealed-secrets/values-test.yaml`, in `ADDON_EXTRA_NAMESPACES["sealed-secrets"]` of
   `scripts/platform_tree.py`, in the destinations of `platform/projects/addon-sealed-secrets.yaml` and in
   `platform/rbac/sealed-secrets.yaml`. Without the namespace the controller does not
   start. A value that was sealed before is opened as soon as the controller has the rights. Done in both environments.
3. The owner seals each value and puts it into `secrets.<name>.encrypted` of
   `platform/addons/api-gateway-secrets/values-test.yaml`. `sealing-test.crt` is the public certificate of the controller
   ([how to get it](platform-tree.md#switch-on-order)). Take the script of api-gateway-service, in an up-to-date checkout of
   its `main`. It makes every password itself, checks the certificate and prints only sealed values:

   ```bash
   scripts/service/seal-values.py --env test --cert sealing-test.crt
   ```

   It prints 15 lines for test, and all of them belong together, because some passwords have two forms. **Never mix two runs.**
   Four go into `deploy/chart/values-test.yaml` of api-gateway-service. Eleven go into this repository: eight into
   `api-gateway-secrets`, two into `databases` and one into `valkey` (the present values of the gateway there are replaced), each in its
   `values-test.yaml`. Merge the eleven together with the switch in test (step 4 of
   [the gateway in test](#the-gateway-in-test)): before it, Sealed Secrets may not open the eight. The same commit needs the new
   digests of these three charts in `platform/versions.yaml`:

   ```bash
   for a in api-gateway-secrets databases valkey; do uv run python scripts/platform_versions.py digest --chart "platform/addons/$a"; done
   ```
4. For prod the owner does step 3 with `--env prod`, the certificate of prod and `values-prod.yaml`. It prints two lines more,
   for the login of the log store: one for `api-gateway-secrets`, one for `logs`. The lines go into the merge of row 3 of
   [the gateway in prod](#the-gateway-in-prod). It makes a new login for Valkey too; row 3a checks it.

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

State: **ready** = in this repository, off; **ready, off** = the same, and it needs a switch or a value; **open** = nobody has delivered it; a link = the pull request that brought it.

### All four

| Need | Who delivers it | State |
| --- | --- | --- |
| Tenant, namespaces, quota, network policies | Platform | ready |
| Own Argo Rollouts controller | Platform | user-service: on in test and prod. api-gateway: on in test and prod. The others: ready, `argo-rollouts-<service>` |
| Chart in `deploy/chart`, signed image and chart | The service | api-gateway-service and core-service have a complete chart. So has user-service in its open pull request. **Templates named `.yaml.txt` do render:** Helm renders every file in `templates/` except `NOTES.txt` and those that begin with `_` (tried with the pinned v3.22.1 and with v4.3.2). So the name keeps nothing off; only a value does. No chart of the four is public in the registry on 2026-12-27 |
| Publishing switched on: `USER_SERVICE_PUBLISH_ENABLED`, `NOTIFICATION_SERVICE_PUBLISH_ENABLED`, `CORE_SERVICE_PUBLISH_ENABLED`, `API_GATEWAY_PUBLISH_ENABLED`, the environment `publish` with its signing key | Owner | open |
| Values sealed for the cluster, with `kubeseal`. The checks of user-service and core-service stop the publishing while a placeholder is left | Owner, after Sealed Secrets runs | open |
| `kafka: true` in the tenant | Platform. The admission control, the rights of Sealed Secrets in `kafka-test` and the second Application are there. What is left is the [switch-on of Kafka](kafka.md#turn-it-on), then one line per tenant. The Application of the gateway is `api-gateway-service-test-kafka`, not named after its tenant: the grants and the policy know it by the name of its chart. Its project keeps the name of the tenant | user-service and api-gateway: done. The others: open |
| Topics, users, ACLs and sealed Kafka passwords, declared under `kafka` of the library chart | The service, with library chart 0.9.0 or higher | user-service: declared and on, with 0.9.1. The others: open, their charts use 0.8.0. core-service needs none yet; its planned topics `customer.*` do not have the prefix `core.` that the grants give it |
| ConfigMaps `kafka-ca` and `valkey-ca` in the namespace of the service | Platform: the tenancy chart writes them for each tenant with the egress class, from `authorities` in `platform/tenancy/values.yaml`. No replicator is needed for them | ready. `authorities` is filled for test and prod. The [certificates](#owner-decisions) come from a private authority on each cluster |
| A setting for the private CA of Valkey. Without it a service trusts only public roots and cannot connect | user-service, notification-service, core-service; the gateway has it | open |
| `followRedirects: false` in each endpoint of a ServiceMonitor | The services and the library chart; the policy requires it | The policy and the library chart (0.13.0) are ready. **A service with a ServiceMonitor of its own must set it, or Argo CD cannot sync it.** Open in user-service, notification-service, core-service and the gateway |
| `BASELINES` and `MERGERS` in `scripts/_release_origin.py`. Without them no release pull request opens | Owner names the [first reviewed commit](#owner-decisions) | user-service and api-gateway-service: set. The others: open |
| Promotion to prod: `promote.yml` and `service-rollback.yml` | Platform | user-service: ready, off, by its [image digest](service-release.md#a-service-without-a-public-page). The other three: open, not needed for test |
| Routes in the gateway: the Job `route-register` (S7.7 of the plan) applies `deploy/routes/<service>.json` | Platform, in the library chart. The gateway admits its account with `serviceAccounts` | ready in the library chart, and admitted in test and prod ([Route registration](route-registration.md)). The gateway has no route to a service until user-service switches its Job on. core-service only after its issues are closed |
| Time of the arm64 build: emulated, with a limit of 60 minutes, never timed | Each service times it. Platform offers a native runner if it is too slow | open |
| Tests against the deployed service and the status `deploy/verify` | Platform: [Test gates](test-gates.md). The service adds the caller and its suites | ready, off; not needed for the first deploy |
| Somebody who gets the alerts of prod ([who sees an alert](observability.md#who-sees-an-alert)) | Owner | open |
| The release check accepts the version commits of a Rust repository | Platform | ready: `Cargo.toml` and `Cargo.lock` |

### user-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets may work in its namespaces | Platform | ready |
| `SealedSecret` in the offline chart checker (AD005) | Platform | ready |
| Schemathesis image admitted | Platform | ready, only in test |
| Mail catcher `mailpit.mail-test.svc`, 1025 and 8025, class `mail` | Platform | on in test, `mail-test` |
| `kube_pod_owner`, `kube_pod_status_ready`, `kube_deployment_status_replicas_available` and the restarts, with plain `namespace` and `pod` | Platform | ready, [`workloads`](observability.md#metrics-of-the-pods) |
| Its ServiceMonitors and alerts are read, 9090 and 9091 scraped | Platform, at the switch-on | [step 8](#order-in-test) |
| PostgreSQL 19, database and login `users`: `pg-pooler.databases.svc:5432` for the service, `pg-rw.databases.svc:5432` for the migration, Secret `pg-role-users` in its namespace | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (databases) | on in test and prod. The class `databases` is one namespace `databases` on each cluster, as user-service expects |
| Kafka user `user-service` at `kafka.kafka-test.svc:9093`, the topics `user.events.v1`, `.retry`, `.dlq` and `notifications` | user-service declares them, [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) permits them | The platform side is on in test and prod |
| Valkey login with the keys `us:*`, 100 MB, no early eviction | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | on in test and prod. The whole instance has `maxmemory: 100mb` |
| Flag relay `flags.flags-test.svc:1031` | [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) (flags) | The relay is ready, off; open is the rest. Decided in 904: one namespace `flags` on each cluster. Its switch-on sets `shared: true` for the class here and in the library chart; user-service must then use `flags.flags.svc:1031`. The add-on `flags` must also list `deploy/flags/test.yaml` of user-service in `retriever.sources` |
| R2 bucket `user-service-avatars-test` and its token | Owner | open |
| Mail relay `smtp-relay.brevo.com:587` | Owner, only for prod | open |
| It may render no NetworkPolicy: the platform refuses one of a service | user-service | done in its pull request with `networkPolicy.enabled: false`. The name `networkpolicy.yaml.txt` does not keep it off |
| Host `api`, so that a client reaches it | Platform, [with the gateway](#the-host-api) | published in test for the team and in prod |
| OAuth client for the smoke test, after the first migration made the tables | user-service: in test a Job of its chart registers it after each sync (`registerClient: true`) | ready, checked in [step 10](#order-in-test) |
| Archive of the audit log for 400 days | Not planned | open |
| CronJob `user-service-reap`, every 5 minutes | Platform | ready: the policy `vilna-tenancy-load-cronjobs` [excepts exactly this one](admission-policies.md#the-cronjob-of-user-service) |

### notification-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets, AD005, metrics of its pods | Platform | ready, as above |
| Its metrics on 8080 are scraped: `scrapePorts: [8080]` in its tenant. The port also serves the API, so it stays closed to the monitoring until then | Platform, at the switch-on | [step 8](#order-in-test) |
| Read right on `notifications` and on `iam.events.v1`, group `notification-history` | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | ready, off |
| No write right on `notifications`: [the owner decided](#owner-decisions) that only user-service writes it. Today notification-service writes `notification.unread-count` to it, and core-service writes too | core-service declares a topic of its own with its worker; notification-service reads both and finds another place for its unread count. Neither declares `notifications` | open, in both services |
| Secret `kafka-user-notification-service` | notification-service, sealed in its chart. 902 names the key like the user, `notification-service`; its chart reads the key `password`. One must change | open |
| Secret `valkey-notification-service` for the history, `valkey-history.valkey-test.svc.cluster.local:6379` with TLS | Owner seals it; the login is in [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | The login is ready, off; open is the sealed value |
| Library chart: variables from Secrets, a CA volume, `minReadySeconds`, an analysis argument with `podTemplateHashValue`, metrics on the HTTP port | Platform. In no pull request yet. Until then the service needs templates of its own | open |
| Its smoke test must not be a Job of Argo Rollouts: the policy for load Jobs refuses it | notification-service: run it after the sync, as user-service does | open |
| Address of the CRM for CORS | CRM launch | open |

### api-gateway

| Need | Who delivers it | State |
| --- | --- | --- |
| Where its secrets live: [option 1](#decision-secrets-of-the-gateway) | api-gateway-service reads them through the API | open; the platform side is ready |
| Tenant name and repository name told apart, or no release is possible | Platform | ready |
| Way to the services on 8080 and back | Platform | ready, `egress-services`. The pods of the load do not have it |
| Host `api` on the edge | Platform | [published in test for the team and in prod](#the-host-api) |
| The load of a canary: `api-gateway-test` in `loadNamespaces`, Jobs with the name `iam-gateway-load` | Platform | ready. The checks add the gateway to the load together with its host |
| Recording rules `service:*` for `iam-gateway` | Platform | ready, [step 5 of the metrics](#switch-on-the-metrics) |
| Plain HTTP on 8080 between edge and gateway | Both | ready. The [owner](#owner-decisions) accepts its ADR 0040 |
| Header with the address of the client | Platform: `CF-Connecting-IP` of the tunnel, and no other header ([Edge](edge.md#client-address)). All clients of the synthetic load share one limit | ready. The [proof from outside](edge.md#prove-the-client-address-of-the-gateway) is open: in test before the public name of prod, and in prod right after its apply, before the merge |
| Its project may write Job, ServiceMonitor and PrometheusRule, still no Secret, Role or RoleBinding | Platform | ready. Then the chart sets `platformGrants.monitoring`, `migrate.enabled` and `bootstrap.enabled` |
| A restart without a release (`spec.restartAt`), because the gateway reads its passwords once at its start | Platform | ready. The controller of the gateway, and no other, may `create` on `pods/eviction` in the namespace of the gateway. An eviction respects its PodDisruptionBudget |
| Its Jobs `iam-migrate` and `iam-bootstrap` are admitted | Platform | ready, nothing to change: they run the image of the gateway, and the policy of the load judges only Jobs of Argo Rollouts or with the label of the load. Tried on a k3d cluster with the policies of test, as Jobs and as pods |
| Its metrics are read: 9092 of the gateway, 8081 of `iam-control` | Platform | ready. 8081 is also the control API, which asks every caller for a token. Besides the services only the namespace `observability` gets there |
| Its rights at the Kubernetes API and the way there | Platform | ready, [`api-gateway-access`](#rights-at-the-kubernetes-api) |
| Valkey user `api-gateway-service`, keys `rl:*`, `valkey-0.valkey-test.svc.cluster.local:6379` with TLS | Platform | ready, [off](valkey.md) |
| Database `gateway` at `pg-rw.databases.svc:5432` with two logins, `iam_runtime` and `iam_owner`, and more than 34 connections: three `iam-control` pods of a rollout hold 34 | [Databases](databases.md#the-two-logins-of-the-gateway): 40 and 10 connections. The passwords come through [`api-gateway-secrets`](#decision-secrets-of-the-gateway) | on, with the sealed passwords |
| ConfigMap with the CA of the database. The gateway checks the server name (`verify-full`) | [`databases-ca`](databases.md#certificate-of-the-server) with the key `ca.crt`. The gateway must use this name instead of `iam-database-ca` | on |
| Log store at `victoria-logs.logs.svc:9428`, in prod its proxy `victoria-logs-gateway.logs.svc:9428` | [Edge and logs](edge-and-logs.md#turn-on-the-log-store). The tenant may go there, class `logs` | on. In test `iam-control` is the only reader besides the monitoring; in prod it goes through the proxy, with a login. Without a store `iam-control` does not become ready |
| Its decision Service on port 9091 for other services | Platform, when the first service needs it | not needed now |
| A weekly CronJob for the drill of its state, and container CPU and memory for a part of the alert `IamGatewaySaturation` | Platform. The policy for CronJobs refuses it, and nothing scrapes these metrics | not needed for the first deploy |
| Kafka users `iam-*` and the topics `iam.policy.state.v1`, `iam.events.v1`. Its chart has four Secrets and a declaration of its own; the platform expects one Secret `kafka-user-api-gateway-service` and `vilna-service.kafka` | api-gateway-service declares them, the [grants](kafka.md#names) permit them | open, in api-gateway-service |
| Size | Platform | ready, [`small` holds it](#does-it-fit). Provisional: S16.10 measures it |

### core-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets, AD005, metrics of its pods | Platform | ready |
| Port 9090 for the monitoring, the classes `databases` and `valkey` | Platform | ready. `kafka` and 9464 follow with its worker |
| Its security blockers: the issues 330, 332, 335, 343 and 344 of core-service | core-service | fixed on `main`; the owner closes the issues. **The gateway gets no route to it before** |
| Database `core` with two logins: `core-db-migrate` owns the schema, `core-service` only reads and writes rows, only reads `doctrine_migration_versions` and has a `statement_timeout`, for example 5 s | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) has one login, `core`, and a place for its sealed copy, the Secret `pg-role-core` | open |
| Valkey user with the keys `cs:*` | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | ready, off. The password must be sealed |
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
- cert-manager is not in the sum, about 0.17 GB. Kafka and Valkey need it.

## Order in test

The services go one after the other, because each needs something of the one before:

| | Service | Why here | Different from the steps below |
| --- | --- | --- | --- |
| 1 | user-service | It signs the tokens and writes the events that the others read | |
| 2 | core-service | It needs only the databases, Valkey and the public key of user-service | No steps 5 and 10, no mail catcher, no Kafka. Its own topic comes with its worker |
| 3 | notification-service | It reads the topic of user-service | No step 10, no mail catcher. `scrapePorts: [8080]` in step 8 |
| 4 | api-gateway | Its routes lead to the three others | [Its own steps](#the-gateway-in-test) |

**The library chart and the open pull requests.** This preparation came to `main` together with the test gates, the shadow
canary, the logs, the local cluster and the release stories, and its library chart is 0.12.0. Before it came
Kafka with 0.9.0 ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902)) and the namespace of the databases with 0.9.1 ([#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905)). **A published version never changes, and one that is lower misses what the
higher one has.** So 0.12.0 holds both. Every merge needs new digests in `platform/versions.yaml`.
Only step 4 needs this preparation: the namespace
of a service must exist before the add-on `databases` gets the sealed copy of its password.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | Merge the platform preparation | `tenancy-user-service` and every other Application are Synced and Healthy. **The namespaces exist now**, which steps 2 and 4 need | Revert. The empty namespaces stay |
| 2 | Claude, owner merges | Sealed Secrets on in test ([order](platform-tree.md#switch-on-order)). All namespaces of `additionalNamespaces` must exist, or the controller does not start | The Application is Healthy | `createController: false`, never `enabled: false` |
| 3 | Claude, owner merges | `argo-rollouts-user-service` and `mail-test` are on in test since the merge that adds this line. Their namespaces came one merge earlier. The first sync of `observability` may fail, when it is faster than its project; then the next commit on `main` starts it again | Both and `observability` are Synced and Healthy | `enabled: false` in the add-ons |
| 4 | Owner, Claude | Data, each with its own runbook: [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) with the sealed copy of the password for `user-service-test`; [Kafka](kafka.md#turn-it-on) and [Valkey](valkey.md#turn-it-on), and with them `kafka-ca` and `valkey-ca` through `authorities`; flags of [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) | `pg-role-users` and `kafka-ca` are in `user-service-test` | The runbook of each |
| 5 | Nobody | Nothing to do: step 9 creates the second Application `user-service-test-kafka` with `kafka: true` | | |
| 6 | Maintainer of the service, owner | In the service: library chart 0.12.0 or newer, `followRedirects: false` in its ServiceMonitors, topics, users and ACLs under `kafka`, the R2 bucket and its token, all values sealed, the CA of Valkey, the name of the flag relay, publishing switched on. Then the rulesets and the App, as steps 2 to 4 of the [CRM launch](crm-launch.md#part-1-before-the-first-release) | `platform-readiness.py --env test` of user-service passes, and image and chart are published and signed | Nothing runs yet |
| 7 | Owner | Baseline: the reviewed commit of `main` of the service and the mergers, in `scripts/_release_origin.py` | A manual run of `Release PR` for the service does not say `has no reviewed first commit` | Revert |
| 8 | Claude, owner merges | [Metrics and alerts](#switch-on-the-metrics) (for notification-service also `scrapePorts: [8080]`), after step 3: the metrics store needs the namespace of the controller. For user-service they are on in test since the same merge. The [status page](status-page.md) must list the namespace of the service, or nobody sees the result of step 9. `user-service-test` is there already | `up` is 1 for the controller, and the page lists the namespace | Revert |
| 9 | Claude, then owner | `deploy.test: true` and `kafka: true` in the tenant. After that merge the first release: `gh workflow run release-pr.yml -R VilnaCRM-Org/bootstrap-infrastructure -f service=user-service` | The pods are ready, and the Job `smoke` reads its mails from the catcher. The Job `k6-smoke` passes too: before it, a Job of the chart registers its OAuth client | `deploy.test: false` stops updates and keeps what runs; revert `release.yaml` in the service |
| 10 | Claude | Look at the Jobs after the sync: the one that registers the OAuth client, `smoke`, `schemathesis` and `k6-smoke`. Nobody adds the client by hand | All four have completed | Fix it in user-service and release again |

Unit tests and chart tests state that these parts are off. Each of these pull requests changes them, and the digest in
`platform/versions.yaml`. A change of a tenant also changes its recorded render in
`tests/fixtures/platform/tenancy/render/pass/<tenant>.yaml`, and for the gateway the tests that say where 8081 is open.

### The gateway in test

Steps 1 and 2 stand alone. The release (step 5) waits for the open rows of the table above and for Kafka, Valkey and PostgreSQL:

1. Done with the merge that adds this line: the namespaces `api-gateway-secrets` and `argo-rollouts-api-gateway`, the
   controller, the [rights](#rights-at-the-kubernetes-api) and the Roles of [option 1](#option-1-in-detail). An Application may
   be faster than its namespace. Argo CD tries again for about three minutes; after that the next commit on `main` or a
   [manual sync](platform-tree.md#if-the-first-sync-fails) starts it.
2. Done with the same merge: the [log store](#the-log-store) and the database with two logins.
3. The sealed values, by [option 1](#option-1-in-detail).
4. When all Applications are Healthy, one merge: Sealed Secrets for `api-gateway-secrets`, the [metrics](#switch-on-the-metrics) with
   `scrapePorts: [9092, 8081]`, the metrics of the log store, `syntheticLoad`, `kafka: true` and `deploy.test: true` in its
   tenant. The dashboards of prod get a new file too, so the pod `perses` of prod restarts; no canary needs it. The edge gets the [host](#the-host-api) without the public name; the canary analysis needs it, because the load
   enters there. The merge also creates two empty namespaces in prod, `api-gateway-secrets` and `argo-rollouts-api-gateway`, and the [status page](status-page.md)
   lists `api-gateway-test`. Tenants and projects are the same on both clusters. So prod gets the network rules of the tenant too, also the one that lets the
   monitoring reach 8081, the two Kafka projects of the gateway, and more destinations in the projects of the monitoring, Sealed Secrets and the
   status page. No pod of the gateway runs there, so none of it has an effect yet. **It restarts the monitoring and Traefik of test**, so no canary of the website, the CRM or user-service may
   run there at the merge and for 20 minutes after it. The Applications `api-gateway-test` and `api-gateway-service-test-kafka` appear
   only with the first release. Way back: `deploy.test: false` stops the updates and keeps what runs.
   **Then look at the status page of test:** `root`, `sealed-secrets`, `observability` and `status-page` must be Synced at the merged commit.
   The merge changes their projects too, and an add-on that comes before its project waits for the next commit on `main`
   ([why](observability.md#after-a-merge-that-also-changes-a-project)). Any merge that is due anyway starts it again.
   Valkey does not restart: the CronJob `gateway-login` gives the running cache the new login of the gateway
   ([how](valkey.md#the-login-of-the-gateway)). Before step 5, its newest Job in `valkey-test` must be complete and younger than the sync,
   at most 20 minutes after the merge. Until then no pod of the gateway becomes ready.
5. The first release.
6. The first administrator, with the Job `iam-bootstrap`. Then the public name, after the
   [decisions](#owner-decisions) about the client address and about who may reach it.

### The gateway in prod

Row 3 may follow as soon as the first release runs in test and its checks pass. In test it changes only one network rule of user-service, so the second release may
run there meanwhile. The promotion (row 4) still needs the second release, healthy in test for 30 minutes. Each merge waits until every Application of the one before is Healthy.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Nobody | The namespaces `api-gateway-secrets` and `argo-rollouts-api-gateway` came with the switch in test | Both exist in prod | |
| 2 | Owner | The values of prod sealed with the certificate of prod, in the pull request of row 3 | The offline checks pass | Revert |
| 3 | Claude, owner merges | The platform parts in prod, one merge. **It restarts the monitoring and Traefik of prod**, so no canary may run there at the merge and for 20 minutes after it. It also restarts Sealed Secrets. PostgreSQL, Kafka and Valkey do not restart. The Pooler does, one pod after the other, so user-service may see refused connections for a few seconds ([the switch](databases.md#the-switch-in-prod)). It also creates the empty namespace `logs` and lets the project of Sealed Secrets use it, so that row 5 does not depend on the order of the syncs | All Applications of prod are Healthy, `root` and every changed add-on are Synced at the merged commit ([why](observability.md#after-a-merge-that-also-changes-a-project)), and user-service answers | Revert single parts, never the whole merge. Keep every namespace of `additionalNamespaces` that holds an opened value, and the [two database logins](databases.md#the-two-logins-of-the-gateway): they go forward only. Leave `gatewayLogin.enabled` on until its Job has set the old login ([order](valkey.md#the-login-of-the-gateway)) |
| 3a | Nobody | Nothing to do and no restart: the CronJob `gateway-login` gives the running cache and its Sentinels the new login of the gateway ([how](valkey.md#the-login-of-the-gateway)). The other services keep their connections. Row 5 waits for it, or no pod of the gateway becomes ready | At most 20 minutes after row 3: the newest Job `gateway-login-…` in `valkey` is complete and younger than the sync, and the pods of `valkey` have the same age as before | Revert the value; the next Job sets the old login |
| 4 | Owner | Promote the release. The branch `deploy/prod` of api-gateway-service appears | `git ls-remote https://github.com/VilnaCRM-Org/api-gateway-service deploy/prod` shows one line | |
| 5 | Claude, owner merges | `deploy.prod: true` in the tenant, with the [log store](edge-and-logs.md#turn-on-the-log-store) of prod, its proxy and its metrics. **Never before step 4:** without the branch the updates of every service stop, the website too ([why](platform-tenancy.md#switching-a-service-on-and-off)). **Never in one merge with row 3:** Sealed Secrets starts only when the namespace `logs` exists. It restarts Sealed Secrets, the operator of the monitoring and probably vmagent of prod, so no canary may run there at the merge and for 20 minutes after it. No store restarts | `root`, `sealed-secrets` and `observability` are Synced at the merged commit; if one is not, the next commit on `main` starts it again ([why](observability.md#after-a-merge-that-also-changes-a-project)). The Application `logs` is Healthy, then `api-gateway-prod` and `api-gateway-service-kafka` too, and the pods run the promoted digest. `iam-control` becomes ready only after the proxy. A request to the proxy without a login gets a 401 | `deploy.prod: false` stops the updates and keeps what runs. Only after the gateway is off: [remove the log store](edge-and-logs.md#remove-the-log-store). Never take `logs` out of `additionalNamespaces` before |
| 6 | Claude, owner merges | The public host, first in test, then in prod, each in a pull request of its own ([the host api](#the-host-api)) | The probe from outside passes | [Close the host](edge.md#close-the-host-api) at the edge: it answers 404, and Traefik restarts once. The record of the host is protected, so it cannot simply leave the stack file ([the way back](cloudflare-access.md#the-host-api)) |

### The log store

The gateway writes its access log to its own output, the collector stores it, and `iam-control` reads it back; without the
store it does not become ready. Each cluster has its own store. In test `iam-control` reads `http://victoria-logs.logs.svc:9428`, in
prod the proxy `http://victoria-logs-gateway.logs.svc:9428`, with a login ([Edge and logs](edge-and-logs.md)). The class `logs` of the
tenancy and of the library chart leads there.

**The store has no login.** Who reaches 9428 can read each line of the cluster, the audit lines too, and write lines in the
name of another service. A pushed line would also bypass the collector, which keeps only the listed fields, shortens client
addresses and feeds the archive. So no program may push. The [owner decided](#owner-decisions):

- The gateway writes its access log to its own output, in the
  [form of the collector](edge-and-logs.md#audit-lines-of-the-gateway-and-of-user-service).
- Only `iam-control` reads the store: in test directly, in prod only through a proxy with a login that shows it the lines
  of the gateway (`vmauth`).

The tenant `api-gateway` has the class `logs`, and `logs` is in `SHARED_NAMESPACES` of `scripts/platform_tenancy.py`, because
one store serves a cluster. It mixes no data: test and prod are two clusters. **`egress` of a tenant knows no environment**, so
prod gets the way out too, and there only the policy of the store is in between. That policy never names `api-gateway`.

The store is on, in test with the rule for `iam-control`, in prod with the proxy. Its collector runs as root and its namespace has the Pod Security level
`privileged`, both for the log directories of the node only (owner, 2026-12-28).

### Switch on the metrics

`platform/addons/observability/tests/values/backend.yaml` has the lines of all four services, and the chart tests render
them. One pull request for each service.

The policy `vilna-tenancy-metrics` requires `followRedirects: false` in each endpoint of a ServiceMonitor
([why](observability.md#access)). The library chart sets it from 0.13.0 on; a service with a ServiceMonitor of its own sets it
itself, **before its first sync**.

**Each switch-on restarts the operator, kube-state-metrics and probably vmagent.** The canary analysis of the website and
the CRM accepts no gap in the metrics, and a gap pauses a good release ([why](edge.md#restart-traefik)). So merge it only when
no canary runs in that cluster, and start none for 20 minutes after the new pods are ready.

1. Copy its lines to `platform/addons/observability/values-test.yaml` and leave the file as it is, because a test compares
   both: `targets`, `watch`, `watchNamespaces`, `workloads`
   and `clients`. **A list in `values-test.yaml` replaces the one of the base values. Keep the entries that are there, or
   the canary analysis of the website and the CRM is cut off.** A unit test compares the file with what runs.
2. Add both namespaces of the service and its controller to `ADDON_EXTRA_NAMESPACES["observability"]` in
   `scripts/platform_tree.py`, to `platform/projects/addon-observability.yaml` and to `platform/rbac/observability.yaml`.
   The admission policy already admits these bindings.
3. Done with user-service in test: with the first entry of `workloads` the Role of kube-state-metrics in `website-test` and `crm-test` gets `deployments`
   too, and with `messaging` also that in `kafka-test` and `valkey-test`, so its pins change as well.
4. For notification-service set `scrapePorts: [8080]`, for the gateway `scrapePorts: [9092, 8081]` in the tenant.
5. Only the gateway has a route of the edge, so only it is in `services` and not in `workloads`. The entry is
   `{name: iam-gateway, namespace: api-gateway-test}`: its canary analysis asks for the name of its Rollout.

## user-service to prod

The shortest safe order for a **dark** service: it runs in prod, no route leads to it and it has no users. Read on 2026-12-27.
The order drops the waiting times that protect users: the week in test before each part, the drills and the exporters. **It drops no test,
review or gate.** The soak of the first promotion stays at 30 minutes, because the code of the promotion requires it.

| # | Who | Step | Go on when |
| --- | --- | --- | --- |
| 1 | Owner | The accounts that no pull request replaces: the bucket `user-service-avatars` with its own token and its public host, and the [settings of the repository](#order-in-test) (steps 6 and 7 there) | They exist |
| 2 | Owner | `make cluster-secrets-verify-escrow` for prod, and the row of prod in the [custody record](cluster-secrets.md#custody-record). **Before the first value is sealed:** without the key every sealed value of prod is lost with the cluster | It passes, and the record names who holds each copy, one of them away from this computer |
| 3 | Nobody | Nothing to do: the namespaces `argo-rollouts-user-service`, `sealed-secrets`, `cert-manager`, `databases`, `kafka`, `valkey` and `release-report` come with the merge that prepares prod | All seven exist |
| 4 | Claude, owner merges | Prod, one merge: Sealed Secrets with these namespaces in `additionalNamespaces`, cert-manager, `argo-rollouts-user-service`, and the [metrics](#switch-on-the-metrics) of the service. Sealed Secrets also waits here for the new policy `vilna-kafka-tenant`: a sync that comes before it is refused as a whole. **The metrics restart the monitoring, so no canary of the website or the CRM may run in this cluster at the merge and for 20 minutes after it** | All are Healthy, and the certificates are Ready. Merge the next pull request at least 15 minutes later: it starts a sync again that came before its project or before that policy ([why](observability.md#after-a-merge-that-also-changes-a-project)) |
| 5 | Owner | Seal the values of prod with the certificate of prod, never with that of test: databases, Kafka, Valkey and everything of the service | No line says `FAILED` |
| 6 | Claude, owner merges | Prod: first a second CoreDNS pod, or the loss of one node can block the failover of the databases. Then the certificate of the CA in `authorities`, the databases with their backup, whose layout `scripts/r2_backup_inventory.py` and `scripts/r2_backup_rules.py` must know, Kafka and Valkey | All are Healthy, the first base backup is completed, and `pg-role-users`, `kafka-ca` and `valkey-ca` are in `user-service` |
| 7 | All | user-service runs in **test** with its first release ([order in test](#order-in-test)), and the [release report](release-report.md#switch-it-on) is on in test. Steps 2 to 6 can go on meanwhile, each part first in test | The smoke test after the sync has passed |
| 8 | Owner | Set `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` to `true` and start **Promote** with `service` `user-service`. Only a release that follows an observed one can be promoted | The run says `test serves` this release |
| 9 | Owner | In the service, one pull request: the sealed values of prod, no placeholder left, `vilna-service.kafka.enabled: true` for prod, and the availability record with real targets and your signature. Before it a ruleset lets only you change that record. Then merge the release that follows, and no other | `platform-readiness.py --env prod` passed before the merge, and the canary in test has ended well |
| 10 | Owner | Start **Promote** again. Test must serve the release for 30 minutes | `git ls-remote https://github.com/VilnaCRM-Org/user-service deploy/prod` shows one line |
| 11 | Owner | Nothing to do since the edge of prod admits the release report. Without that route, delete the variable of step 8: the watch would call the deployment `failed` after an hour | `https://vilnacrm.com` answers as before |
| 12 | Claude, owner merges | `deploy.prod: true` in the tenant, alone and last. With `kafka: true` there it also creates the Application `user-service-kafka` | Both Applications are Healthy, and the pods run the digest of `deploy/prod` |

Step 5 needs only the certificate from the escrow file, so it can run beside steps 3 and 4. Whether a value opens shows in step 6.

**What must not be shortened:**

- **`deploy.prod: true` before the branch `deploy/prod` exists stops the updates of every service,** the website too
  ([why](platform-tenancy.md#switching-a-service-on-and-off)). `Platform checks` fails then, but it is not a required check: look at it before the merge.
- **PostgreSQL in prod starts on 19.0**, the first release of a major version. The owner decided this on 2026-12-27
  ([what this accepts](databases.md#postgresql-19-in-prod)). The small update to 19.1 comes before the first user.
- The edge of test admits the release report only after the add-on `release-report` has created its RoleBinding. Traefik loads no route at all until
  it can read every namespace, so the other order stops the website and the CRM in test.
- The metrics come before the first deployment. The canary analysis reads them, and without them each later canary is aborted.
- The backup of the databases is on from the start. The chart does not render a cluster with standbys without it.
- `Release shape` is a required check on user-service **and** on `website`, because the host of the website carries the report.
- The first deployment has no canary, because nothing runs before it. So look at the pods and their logs by hand.

**What can wait until after the first dark deployment, but not until the first user:**

| # | What | Why it can wait |
| --- | --- | --- |
| a | Done: the route of the release report in prod ([step 3](release-report.md#switch-it-on)) | Without it no second release reaches prod and the automatic rollback does not work |
| b | A second release, whose canary is the first one in prod, then a [rollback](service-release.md#roll-back) | Needs a |
| c | Somebody gets the alerts of prod ([today nobody does](observability.md#who-sees-an-alert)) | Nobody is hurt by an outage. Until then look at the state by hand |
| d | A restore that was tried and the locked copy of the backups. [Databases](databases.md) asks for the copy before the cluster, so this needs a yes of the owner | There is no data of users. Both come before the first row of a user |
| e | A week of Kafka and Valkey in test, exporters for their metrics (both are built, off), and more than 100 MB for Valkey. [Kafka](kafka.md) and [Valkey](valkey.md) ask for the exporters before prod, so this needs a yes of the owner | The same |
| f | The account at `smtp-relay.brevo.com` with SPF, DKIM and DMARC | The service starts without a login when `SMTP_USERNAME` and the sealed `SMTP_PASSWORD` are both left out. The values of prod still name a placeholder for the first: remove it. No mail arrives then. For more than 300 mails a day it needs a paid plan |
| g | The flag relay in prod. The owner keeps it off until a second way to stop a flag exists. Then `deploy/flags/prod.yaml`, a token of the relay and the steps QA, 1, 5, 25, 50 and 100 % (`docs/exposure-ladder.md` in user-service) | Every flag has its default, which is off |
| h | A narrow `GATEWAY_TRUSTED_CIDRS`; today it is the whole pod network | The platform lets only the pods of the gateway connect to its API (`ingress-api-gateway`, [Platform tenancy](platform-tenancy.md)). They get a new address at each restart, so a narrower network needs a fixed one first |
| i | The public host: the gateway in prod with its routes to user-service, the host `api`, the [client address](#owner-decisions) and an anonymous, uncached `GET /version.json` | This is the exposure itself |
| j | The suites after a deploy ([Test gates](test-gates.md)) | They need the public host |
| k | The archive of the audit log for 400 days. Nobody has planned it | There are no events of users |
| l | The signature policy in the cluster. Before it enforces, the commit of `service-publish.yml` that user-service pins must be in its list | `policy-controller` is off. The signatures are still checked before every release |

**The way back while it is dark:** `deploy.prod: false` stops the updates and keeps what runs. The volumes and the namespace stay.

## The host api

The edge has the listener for `api.vilnacrmtest.com` and, in prod, `api.vilnacrm.com`. Only the gateway may own the host. Both stack
files list the host. [Edge](edge.md#the-host-api) says what must exist before a listener, and
[Cloudflare Access](cloudflare-access.md#the-host-api) how the name is opened: in test for the team only, in prod only after the yes
of the owner.

The apply publishes the name, and it runs before the merge. So before the apply of the name in prod:

- the gateway runs there, and in test the name has worked;
- somebody gets the [alerts of prod](observability.md#slack), and package 7 of the [plan](../specs/issue-356-api-gateway-launch/plan.md)
  (locked copy, tried restore, second CoreDNS pod) is there;
- the exporters of [Kafka](kafka.md#alerts) and [Valkey](valkey.md) run in prod, or the owner has written here that the name opens without them;
- in test, an administrator signs in through `api.vilnacrmtest.com` with `POST /api/signin` and `POST /api/signin/2fa`, and
  `GET /api/auth/social/github`, the sign-in that the reviewed list does not open, answers 401 without a login;
- conditions 1 to 3 of the [decision on Coraza](../specs/issue-356-api-gateway-launch/coraza.md#conditions) are met;
- a baseline of the gateway is written down here: p95 and error ratio under the synthetic load, with the date and the digest;
- the pull request that [closes the host](edge.md#close-the-host-api) is ready, green and approved, and the same way worked in test;
- the [promotions of both services are stopped](service-release.md#before-the-api-is-public).

### The name before the routes

**Proposed on 2026-12-29, waits for the owner.** The name may open before user-service works in prod. Until the owner answers, the list above
holds as it is.

While the gateway has no routes, it answers every path of the host with 404 and passes nothing on, so no data can come in.

**Before the apply, look that there are no routes.** One of the two:

1. An administrator asks the management API: `GET /api/route-configurations/api.vilnacrm.com` shows no route. This reads what is stored.
2. While nobody has that access: in the namespace `user-service` of prod, no AnalysisRun has ever had the step `route-register`, and each release that has the
   step failed in an earlier one. **This is evidence from the rollout, not a read of the stored routes.**

Read on 2026-12-29, 19:44 UTC, by the migration session, way 2: four AnalysisRuns, none of `route-register`.

| AnalysisRun | Result | The release |
| --- | --- | --- |
| `6d6fb5c8f5-2-1`, `6d6fb5c8f5-2-4` | Successful | Without that step |
| `56fccf575d-3-1`, `847c8746c-5-1` | Failed at step 1 | Newer |

Look again directly before the apply: a release after that time changes the answer.

**For the owner to accept: these requests have no limit in the gateway.** Its limits per address start only when a route matches. Traefik and the
tunnel are shared with the website and the CRM, so a flood on `api` can slow both.

**A release of user-service registers the routes by itself, as the last step of its rollout, and with them the sign-up without a
login.** Nothing asks again at that moment. The only switch in Git is `routeRegister.enabled` in `deploy/chart/values-prod.yaml` of user-service. **It was
`true` on 2026-12-29.** So while the name is open, no release of user-service may reach prod: its variable
`USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` is `false`, and an issue `hold-prod` is open in its repository. Before that is lifted, a release with
`routeRegister.enabled: false` for prod comes first.

With this order, these points of the list above may follow after the name, **but before the routes**: the alerts of prod, the locked copy and the tried
restore, the exporters, the sign-in of an administrator, condition 2 and the limit of condition 3, and the baseline.

Then turn it on in user-service, and take the host out of `WITHOUT_ROUTES` in `scripts/_gateway_probe.py` when the release has registered
the routes. The site probe reports the host as long as the two do not match, also when routes come too early.

After each apply, run the [checks of the gateway](cloudflare-access.md#api-gateway). With routes they need `GET /api/health` and
`GET /version.json` as anonymous routes and `GET /api/users` as a route with a login.

## The mail catcher

[Mailpit](https://mailpit.axllent.org) in the namespace `mail-test`. It never sends a mail: it has no relay, and its network
policy allows no way out. A service reaches it with the egress class `mail`. In prod the class leads to a namespace that does
not exist, and PT017 refuses the add-on there.

- The mails are in memory: at most 500, for 24 hours, and none after a restart.
- **Every service with the class reads the mails of all services.** Use only made-up people in test.
- Any login is accepted, without TLS. Never give a real password to it.
- It has no page for people. To look at a mail, use a port-forward.

## Owner decisions

The owner answered all of these on 2026-12-26, each as recommended. The two exceptions to checks (the CronJob and the way to
the log store) the owner confirmed in the session of pull request 910. The other answers were given in question dialogs of
another session, which passed them on.

| Decision | Recommendation | Needed before |
| --- | --- | --- |
| Where the secrets of the gateway live | [Option 1](#decision-secrets-of-the-gateway): a namespace of their own | The work in api-gateway-service |
| Where the certificates of Kafka, Valkey and the databases come from | A private authority of cert-manager on each cluster; its public certificate goes into `authorities` ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902)) | Step 4 |
| Two logins for `core` and for `gateway` instead of one | Yes, in [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905): a break-in into a service cannot change its tables. Take the names of the services | Step 4 of core-service |
| First reviewed commit and the people who may merge, for each service | The commit of `main` that switches on the publishing, after a review of the whole repository; `@Kravalg` alone | Step 7 |
| Plain HTTP between edge and gateway (ADR 0040 of api-gateway-service) | Accept: as for every service. The network policy admits only the edge | The gateway in test |
| May user-service run its CronJob `user-service-reap`? | Yes, exactly this one: its name, its schedule and `concurrencyPolicy: Forbid`, only in its two namespaces. The other way is a loop in one of its workers. Done | Step 9 |
| How the gateway uses the [log store](#the-log-store), which has no login and holds the audit lines of the cluster | It writes to its own output, and does not push. `iam-control` reads: in test directly; in prod only through a proxy with a login | The gateway in test |
| Header with the client address | `CF-Connecting-IP`, believed only from the pods of the edge, after Traefik drops what does not come from the tunnel (open point 1 of ADR-52) | The public name |
| Who may reach `api` in test | Only the team, through Cloudflare Access | The public name |
| Who writes the Kafka topic `notifications`? | Only user-service. core-service gets a topic of its own, and notification-service reads both | notification-service in test |
| How a service behind the gateway goes to prod without a public version page | By the digest of its image and a smoke test. Built for user-service: [gates](service-release.md#a-service-without-a-public-page), [release report](release-report.md) | Prod |

## Not proven yet

- Nothing of this has run on a cluster: no second, third or sixth Rollouts controller, no mail through Mailpit, no copied
  metric label from the live operator, no refusal by the policy `vilna-tenancy-metrics`. Its rules were evaluated with the
  CEL library only, with ServiceMonitors in the form that the four services use. The label rules were tried with the library of vmagent v1.157.0.
- The release report with a live Argo CD: that the history of an Application gets an entry only after the smoke test, as the
  code of Argo CD says, and that the edge prefers its exact path to the one of the website.
- The name `api-gateway-service` in the ApplicationSet with a live Argo CD. The fixtures of the cluster test have no gateway.
- The load of a canary of the gateway and its Job on a cluster. The policy `vilna-tenancy-load-jobs` was evaluated with the CEL
  library against the Job that the chart of the gateway renders: it is admitted in the two namespaces of the gateway only.
- The rights of `api-gateway-access` and of option 1 with the running gateway. It cannot read a Secret through the API yet.
