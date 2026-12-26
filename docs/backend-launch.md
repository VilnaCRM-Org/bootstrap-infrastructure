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
| Library chart `vilna-service` | Version 0.10.0 with the egress class `mail` is published and signed by the existing workflow. No service uses it before its own pull request |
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
| Routes in the gateway: the Job `route-register` (S7.7 of the plan) applies `deploy/routes/<service>.json` | Platform, in the library chart. The gateway admits its account with `serviceAccounts` | open, in no pull request. Until then the gateway has no route to a service. core-service only after its issues are closed |
| Time of the arm64 build: emulated, with a limit of 60 minutes, never timed | Each service times it. Platform offers a native runner if it is too slow | open |
| Tests against the deployed service and the status `deploy/verify` | The
preparations of pull requests 926 and 927 are in the same 0.10.0: only one pull request may publish a version.
Only step 4 needs this preparation: the namespace
`user-service-test` must exist before 905 gets the sealed copy of the password.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | Merge the platform preparation | `tenancy-user-service` and every other Application are Synced and Healthy. **The namespaces exist now**, which steps 2 and 4 need | Revert. The empty namespaces stay |
| 2 | Claude, owner merges | Sealed Secrets on in test ([order](platform-tree.md#switch-on-order)). All namespaces of `additionalNamespaces` must exist, or the controller does not start | The Application is Healthy | `createController: false`, never `enabled: false` |
| 3 | Claude, owner merges | Two pull requests: `argo-rollouts-user-service` and `mail-test` with `enabled: true` in `platform/addons/namespaces/values-test.yaml`, then `enabled: true` in `values-test.yaml` of both add-ons | Both are Healthy | `enabled: false` in the add-ons |
| 4 | Owner, Claude | Data, each with its own runbook: [#905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905) with the sealed copy of the password for `user-service-test`; Kafka and Valkey of [#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), and with them `kafka-ca` and `valkey-ca` through `authorities`; flags of [#904](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/904) | `pg-role-users` and `kafka-ca` are in `user-service-test` | The runbook of each |
| 5 | Claude, owner merges | `kafka: true` possible: lift TN001 and create the second Application `user-service-test-kafka` ([#902](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/902), "Turn it on", step 7) | The checks accept `kafka: true` | Revert |
| 6 | Maintainer of the service, owner | In the service: the templates get their real names, library chart 0.10.0, topics, users and ACLs under `kafka`, the R2 bucket and its token, all values sealed, the CA of Valkey, the name of the flag relay, publishing switched on. Then the rulesets and the App, as steps 2 to 4 of the [CRM launch](crm-launch.md#part-1-before-the-first-release) | `platform-readiness.py --env test` of user-service passes, and image and chart are published and signed | Nothing runs yet |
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

1. Steps 3, 5, 6 and 7 with `argo-rollouts-api-gateway`, and [option 1](#option-1-in-detail).
2. `enabled: true` in `platform/addons/api-gateway-access/values-test.yaml`. It writes nothing in a namespace of its own, so
   it needs none.
3. The [host](#the-host-api) on the edge without the public name. The canary analysis needs it, because the load enters there.
4. The [metrics](#switch-on-the-metrics), with `scrapePorts: [9092, 8081]` in its tenant.
5. `syntheticLoad: {test: true, prod: false}` and `deploy.test: true` in its tenant, then the first release.
6. The first administrator, with the Job `iam-bootstrap`. Then the public name, after the
   [decisions](#owner-decisions) about the client address and about who may reach it.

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
| May user-service run its CronJob `user-service-reap`? | Yes, exactly this one: its name, its schedule and `concurrencyPolicy: Forbid`, only in its two namespaces. The other way is a loop in one of its workers. The change is in the text of pull request 910 | Step 9 |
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
