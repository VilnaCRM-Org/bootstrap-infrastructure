# Backend launch: from the prepared platform to four services in test

What the platform has ready for `user-service`, `notification-service`, `api-gateway` and `core-service`, what each of
them still needs and from whom, and the order in which they are switched on in the test cluster. Everything here is
**switched off**. Prod comes later and is not described.

- **Owner** is `@Kravalg`. **Claude** prepares pull requests and checks from outside; the owner merges.
- The needs were read on 2026-12-23 from `docs/platform.md` of
  [user-service#627](https://github.com/VilnaCRM-Org/user-service/pull/627) (`ffb8111`), from
  [notification-service#68](https://github.com/VilnaCRM-Org/notification-service/pull/68) (`bc6181e`) and from
  [api-gateway-service#71](https://github.com/VilnaCRM-Org/api-gateway-service/pull/71) (`8ecab39`). core-service has no
  pull request for Kubernetes yet; its needs come from `main` and the plan.

## What the merge does

| Part | State after the merge |
| --- | --- |
| Four tenants | Argo CD creates eight namespaces, `<service>` and `<service>-test`, on **both** clusters, as for every tenant: quota, limits and network policies. No pod runs there. `deploy.test` and `deploy.prod` are `false` |
| Projects | Eight new Argo CD projects for the services and five for the add-ons |
| Traefik | May read the two gateway namespaces, their Secrets included, as in every namespace with routes. None may be there |
| Admission policies | Bindings of the new controllers, each only in its own namespaces; the binding of Traefik only in the namespaces with routes; no Secret in `api-gateway` and `api-gateway-test`; in test one more image for every service namespace, Schemathesis by digest; a new policy against [renamed metrics](observability.md#metrics-of-the-pods) |
| Five add-ons: `argo-rollouts-<service>` and `mail-test` | Applications without objects |
| Sealed Secrets | The namespaces of three services are listed. The add-on is still off |
| Observability, edge | They render the same objects as before |
| Library chart `vilna-service` | Version 0.10.0 with the egress class `mail` is published and signed by the existing workflow. No service uses it before its own pull request |
| `release-pr.yml` | A manual run may name the four repositories. It refuses each one until its reviewed baseline is set. No new schedule. The check also knows the version lines of `Cargo.toml` and `Cargo.lock`, for every service |

**The gateway has two names.** Its tenant, namespace and Application are `api-gateway`, because the plan, the chart
`vilna-service` and the network rules use this name. Its repository, chart and image are `api-gateway-service`.

## Decision: secrets of the gateway

The gateway needs twelve Secrets: passwords for the database, Kafka and Valkey, its TLS key and some certificates. Its namespace has a route, and Traefik
v3.8.3 reads **every** Secret of a namespace with routes. The owner accepted that only while no Secret is there
([ADR-52](edge.md#access-of-traefik)). Taking this right from Traefik does not work: without it, it loads no
route at all. Nothing of the options is built.

| Option | How | Risk and cost |
| --- | --- | --- |
| **1. A namespace only for the secrets (recommended)** | Sealed Secrets opens them in a new namespace `api-gateway-secrets[-test]` without a route. A Role there lets only the account of the gateway `get` the Secrets by name. The gateway reads them at its start and keeps them in memory | ADR-52 stays as it is. The gateway needs the API server anyway, for `tokenreviews`. Work: one namespace, one Role, the network way to the API server, a restart after a new password, and code in all parts of the gateway that take a password today from `secretKeyRef`: the gateway, the control part and the Jobs for the migration and the bootstrap. The Secrets that it mounts as files cannot come from another namespace: the CAs and the public JWT keys are no secrets and can be ConfigMaps, and with plain HTTP on 8080 it needs no TLS key. If the API server is down, no new gateway pod starts |
| 2. A small proxy in front | The route and a proxy without secrets are in a namespace of their own. The proxy sends everything to the gateway, whose namespace Traefik no longer sees | ADR-52 stays too, and the gateway does not change. But every API request passes one more part, which needs pods, updates, limits and the address of the client |
| 3. Accept it | The owner extends ADR-52: Traefik may read the Secrets of the gateway | No work. Whoever takes over Traefik, the part next to the internet, has the TLS key of the gateway and its passwords for the database, Valkey and Kafka. The network policies keep Traefik itself away from these, so a second broken-into pod is needed to use them. The keys for signing tokens are not there; the gateway has only the public ones |

Until then do not add `api-gateway` to `additionalNamespaces` or to `routeSecrets.exemptions`.

## Needs of the services

State: **ready** = in this repository, off; **open** = nobody has delivered it; a link = a pull request that is not merged.

### All four

| Need | Who delivers it | State |
| --- | --- | --- |
| Tenant, namespaces, quota, network policies | Platform | ready |
| Own Argo Rollouts controller | Platform | ready, `argo-rollouts-<service>` |
| Chart in `deploy/chart`, signed image and chart | The service | open. notification-service and user-service have a chart whose templates are still `.yaml.txt`, so it renders nothing, and nothing is published. The one of user-service is in `deploy/helm/user-service` and must move. api-gateway-service has a complete one. core-service has none |
| Publishing switched on: templates and workflow callers get their real names. In user-service two rules of its own checks refuse the callers | Maintainer of the service | open |
| Values sealed for the cluster, with `kubeseal`. user-service has 15 placeholders, and its check stops the publishing until all are replaced | Owner, after Sealed Secrets runs | open |
| `kafka: true` in the tenant | Platform, after [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) (Kafka). That pull request brings the admission control and leaves two things for later: to lift TN001, and a second Application `<service>-test-kafka` | open |
| Topics, users, ACLs and sealed Kafka passwords, declared under `kafka` of the library chart | The service, with a library version that has [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open: all three charts use 0.8.0 |
| ConfigMap `kafka-ca` in the namespace of the service | Platform, after the owner decided where the certificates come from ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), "Turn it on", step 1). The replicator is off and copies only to `edge`; it needs the namespaces in `targets` and `kafka-test` in `pushAllowedSourceNamespaces` | open |
| A setting for the private CA of Valkey. Both services trust only public roots, so they cannot connect | user-service, notification-service | open |
| `BASELINES` and `MERGERS` in `scripts/_release_origin.py` | Owner names the first reviewed commit | open |
| Promotion to prod: `promote.yml`, `service-rollback.yml`, probes for a service without `/version.json` | Platform, before prod | open |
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
| PostgreSQL 19, database and login `users`, Pooler, Secret `pg-role-users` in its namespace | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) (databases) | open. 905 also changes the class `databases`: one namespace `databases` on each cluster, as user-service expects |
| Kafka user `user-service`, the topics `user.events.v1`, `.retry`, `.dlq` and `notifications` | user-service declares them, [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) permits them | open |
| Valkey login with the keys `us:*`, 100 MB, no early eviction | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open. The whole instance has `maxmemory: 100mb` there |
| Flag relay `flags.flags-test.svc:1031` | [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) (flags) | open. Decided in 904: one namespace `flags` on each cluster. Its switch-on sets `shared: true` for the class here and in the library chart; user-service must then use `flags.flags.svc:1031` |
| R2 bucket `user-service-avatars-test` and its token | Owner | open |
| Mail relay `smtp-relay.brevo.com:587` | Owner, only for prod | open |
| Routes in the gateway, host `api` | api-gateway-service | open |
| OAuth client for the smoke test. It can be added only after the first migration made the tables | Owner, with SQL | open, [step 10](#order-in-test) |
| Archive of the audit log for 400 days | Not planned | open |

### notification-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets, AD005, metrics of its pods | Platform | ready, as above |
| Its metrics on 8080 are scraped: `scrapePorts: [8080]` in its tenant. The port also serves the API, so it stays closed to the monitoring until then | Platform, at the switch-on | [step 8](#order-in-test) |
| Read right on `notifications` and on `iam.events.v1`, group `notification-history` | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open, granted there |
| Write right on `notifications`: notification-service writes `notification.unread-count` to it, and core-service writes too | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open: 902 gives the topic to user-service, and a grant there never gives Write. Both services also declare the topic as their own; one must stop |
| Secret `kafka-user-notification-service` | notification-service, sealed in its chart | open |
| Secret `valkey-notification-service` for the history | Owner seals it; the login is in [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) | open |
| Library chart: variables from Secrets, a CA volume, `minReadySeconds`, an analysis argument with `podTemplateHashValue`, metrics on the HTTP port | Platform. In no pull request yet. Until then the service needs templates of its own | open |
| Its smoke test must not be a Job of Argo Rollouts: the policy for load Jobs refuses it | notification-service: run it after the sync, as user-service does | open |
| Address of the CRM for CORS | CRM launch | open |

### api-gateway

| Need | Who delivers it | State |
| --- | --- | --- |
| Where its secrets live | Owner | [open](#decision-secrets-of-the-gateway) |
| Tenant name and repository name told apart, or no release is possible | Platform | ready |
| Way to the services on 8080 and back | Platform | ready, `egress-services` |
| Host `api` on the edge | Platform | ready, [not published](#the-host-api) |
| One port between edge and gateway. The edge sends plain HTTP to 8080, its chart listens with TLS on 8443 | Owner of the edge and api-gateway-service. Proposal: plain HTTP on 8080, as for every service; the edge has no trust for a TLS backend | open |
| Header with the address of the client. Its proposal is `CF-Connecting-IP`, only from the edge | Owner, with open point 1 of ADR-52 | open |
| Project may write ServiceMonitor, PrometheusRule, Job, Role and RoleBinding. A namespace with routes has a short list of kinds (ED009) | Platform, after the first row | open, off in its chart |
| Its metrics are read: bindings, `watch`, `targets` and `scrapePorts`, which is empty now. The gateway part has them on 9092, the control part on 8081, which `scrapePorts` refuses | Platform | open |
| Valkey login; the CA of Valkey in its chart; `kafka-ca` as a ConfigMap, because its chart expects a Secret | [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), then api-gateway-service | open |
| `create` on `tokenreviews`; `get`, `list`, `watch` on EndpointSlices in the namespace of each service; `get`, `list` on its own pods | Platform: a service may not write these | open |
| Network way to the API server, for these rights and for option 1 | Platform: no egress class leads there, and the policies refuse it | open |
| Database `gateway` with two logins, `iam_runtime` and `iam_owner` | [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) has one login, `gateway`. Its chart writes `databases-test`, 905 has `databases` | open |
| Kafka users `iam-*` and the topics `iam.policy.state.v1`, `iam.events.v1` | api-gateway-service declares them, [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902) permits them | open |
| Size | Platform | ready, [`small` holds it](#does-it-fit). Provisional: S16.10 measures it |

### core-service

| Need | Who delivers it | State |
| --- | --- | --- |
| Sealed Secrets, AD005, metrics of its pods | Platform | ready |
| Its security blockers: the issues 330, 332, 335, 343 and 344 of core-service | core-service | open. **It gets no route before they are closed** |
| PostgreSQL instead of MongoDB | core-service; the login `core` is in [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) | open |
| Its chart, and with it the final list of ports and classes | core-service | open. The tenant follows the plan until then: only 9464, the exporter of its workers, is open to the monitoring |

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

The first service is user-service. `notification-service` takes the same steps.

**Merge this preparation last**: 906, 905, 902, 904, then this one. It has the most conflicts with them, among others in
`scripts/platform_tree.py`, `platform/rbac/sealed-secrets.yaml` and the rules for kube-state-metrics, and every merge needs
new digests in `platform/versions.yaml`. The library chart must also grow in this order: 905 makes 0.8.1, 902 makes 0.9.0,
this one makes 0.10.0, and **a published version never changes**. If this one is merged first, 0.10.0 has neither Kafka nor
the new database namespace, and 902 and 905 must take 0.11.0 or higher. Only step 4 needs this preparation: the namespace
`user-service-test` must exist before 905 gets the sealed copy of the password.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | Merge the platform preparation | `tenancy-user-service` and every other Application are Synced and Healthy. **The namespaces exist now**, which steps 2 and 4 need | Revert. The empty namespaces stay |
| 2 | Claude, owner merges | Sealed Secrets on in test ([order](platform-tree.md#switch-on-order)). All namespaces of `additionalNamespaces` must exist, or the controller does not start | The Application is Healthy | `createController: false`, never `enabled: false` |
| 3 | Claude, owner merges | Two pull requests: `argo-rollouts-user-service` and `mail-test` with `enabled: true` in `platform/addons/namespaces/values-test.yaml`, then `enabled: true` in `values-test.yaml` of both add-ons | Both are Healthy | `enabled: false` in the add-ons |
| 4 | Owner, Claude | Data, each with its own runbook: [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) with the sealed copy of the password for `user-service-test`; Kafka and Valkey of [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), and with them `kafka-ca` through the replicator; flags of [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) | `pg-role-users` and `kafka-ca` are in `user-service-test` | The runbook of each |
| 5 | Claude, owner merges | `kafka: true` possible: lift TN001 and create the second Application `user-service-test-kafka` ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), "Turn it on", step 7) | The checks accept `kafka: true` | Revert |
| 6 | Maintainer of the service, owner | In the service: the chart moved to `deploy/chart`, library chart 0.10.0, topics, users and ACLs under `kafka`, the R2 bucket and its token, all values sealed, the CA of Valkey, the name of the flag relay, publishing switched on. Then the rulesets and the App, as steps 2 to 4 of the [CRM launch](crm-launch.md#part-1-before-the-first-release) | `platform-readiness.py --env test` of user-service passes, and image and chart are published and signed | Nothing runs yet |
| 7 | Owner | Baseline: the reviewed commit of `main` of the service and the mergers, in `scripts/_release_origin.py` | A manual run of `Release PR` for the service does not say `has no reviewed first commit` | Revert |
| 8 | Claude, owner merges | [Metrics and alerts](#switch-on-the-metrics) (for notification-service also `scrapePorts: [8080]`), and `user-service-test` on the [status page](status-page.md), or nobody sees the result of step 9 | `up` is 1 for the controller, and the page lists the namespace | Revert |
| 9 | Claude, then owner | `deploy.test: true` and `kafka: true` in the tenant. After that merge the first release: `gh workflow run release-pr.yml -R VilnaCRM-Org/bootstrap-infrastructure -f service=user-service` | The pods are ready, and the Job `smoke` reads its mails from the catcher. **The Job `k6-smoke` fails this once**, because its OAuth client cannot exist before the tables do | `deploy.test: false` stops updates and keeps what runs; revert `release.yaml` in the service |
| 10 | Owner | Add the OAuth client of the smoke test in the database (`docs/platform.md` of user-service), then sync again | `k6-smoke` passes | Delete the client |

Unit tests and chart tests state that these parts are off. Each of these pull requests changes them, and the digest in
`platform/versions.yaml`.

The gateway comes after its [decision](#decision-secrets-of-the-gateway) and the open rows of its table. core-service comes
after its security blockers.

### Switch on the metrics

One pull request in `platform/addons/observability/values-test.yaml`:

```yaml
targets:
  - {namespace: argo-rollouts-user-service, ports: [8090]}
  - {namespace: user-service-test, ports: [9090, 9091]}
watch: [user-service-test]
workloads: [user-service-test]
victoria-metrics-operator:
  watchNamespaces: [observability, user-service-test]
metrics:
  clients:
    - namespace: argo-rollouts
      podLabels: {app.kubernetes.io/name: argo-rollouts}
    - namespace: argo-rollouts-user-service
      podLabels: {app.kubernetes.io/name: argo-rollouts}
```

The entries of `targets` are added to those that are there. **`clients` replaces the list of the base values: without
`argo-rollouts` in it the canary analysis of the website is cut off.** Add `argo-rollouts-crm` when the CRM runs.

The same pull request adds both namespaces to `ADDON_EXTRA_NAMESPACES` in `scripts/platform_tree.py`, to
`platform/projects/addon-observability.yaml` and to `platform/rbac/observability.yaml`. The admission policy already admits
these bindings. With `workloads` the Role of kube-state-metrics in `website-test` gets `deployments` too, so its pin in
`platform/rbac/observability.yaml` changes as well. The library rules in `services` are for a service with a route of the edge, so a backend is not in that list.

## The host api

`api.vilnacrmtest.com` is prepared and not reachable. The edge has no listener for it, and no stack file lists the host.
`platform/addons/edge/tests/values/api-host.yaml` holds the lines for the edge, and the check of the edge renders and tests
them on every pull request: only `api-gateway-test` may own the host.

When the gateway runs in test:

1. Move the lines of `api-host.yaml` to `platform/addons/edge/values-test.yaml`. This restarts Traefik once.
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

## Not proven yet

- Nothing of this has run on a cluster: no second, third or sixth Rollouts controller, no mail through Mailpit, no copied
  metric label from the live operator, no refusal by the policy `vilna-tenancy-metrics`. Its rules were evaluated with the
  CEL library only. The label rules were tried with the library of vmagent v1.157.0.
- The name `api-gateway-service` in the ApplicationSet with a live Argo CD. The fixtures of the cluster test have no gateway.
- The synthetic load of a canary of the gateway. The entry point for it admits only the website and the CRM. Before it is
  switched on, `egress-services` must leave out the load pods, as `allow-same-namespace` does.
