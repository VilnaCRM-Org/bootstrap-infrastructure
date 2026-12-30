# Launch of the API gateway in test and prod

Epic E16 (issue 356 here, issue 29 of api-gateway-service). Read on 2026-12-28 from `main` of both repositories.
The needs and their reasons are in `docs/backend-launch.md` and in `docs/platform-requests.md` of api-gateway-service.
This file only says who does what, in which order.

## Goal

1. **Dark:** `iam-gateway` and `iam-control` run in prod from a promoted release, with their database, Kafka topics,
   Valkey user and log store. No public name leads to them.
2. **Public:** `api.vilnacrm.com` answers through Cloudflare, the edge and the gateway, with the routes of user-service.

Only user-service gets routes. core-service and notification-service follow with their own launch.
Prod is never touched before the same step has worked in test.

## State

- The code of E16 is on `main` of api-gateway-service (pull requests 71, 76, 81 and 83). No image was published yet.
- On in test and prod: Sealed Secrets, cert-manager, PostgreSQL, Kafka, Valkey, the release report, the edge.
- Ready and off: `argo-rollouts-api-gateway`, `api-gateway-access`, `api-gateway-secrets`, the tenant, the listener `api`.
- Missing: the log store as an add-on, two database logins with enough connections, the CA of the databases, one form of
  the Kafka declaration, the baseline, the promotion of a third kind of service, the public host.

## Work packages, all at the same time

Every package has its own files. `platform/versions.yaml`, `docs/backend-launch.md` and this file belong to package 6.
The others name the digests and texts they need in their hand-over.

| # | Package | Stories | Files | Done when |
| --- | --- | --- | --- | --- |
| 1 | **Gateway repository** | S16.1 to S16.9 (540 to 548), S16.14 (553); in api-gateway-service 11, 30, 44 to 52, 56 | api-gateway-service only | Library chart 0.13.0 or newer; the Kafka declaration in the form of the platform; `followRedirects: false`; the name of the CA of the databases; `migrate`, `bootstrap` and monitoring on; the public keys of user-service; reviewed list of paths and hosts for user-service, with `forwardCredentials` where needed; the availability record without a signature; a script that makes every sealed value for one environment in one run and prints only ciphertext; the chart renders for test and prod against the policies of the platform |
| 2 | **Log store** | S36.10, the log part of E9 and E36, S16.4 (543), S16.15 (554) | `charts/platform-logs` to `platform/addons/logs`, its project, `docs/edge-and-logs.md` | On in test with `iam-control` as the only reader; for prod the proxy with a login that answers `select` for the lines of the gateway only; `gateway.enabled` never on in prod |
| 3 | **Database** | S2.4 (399), S25.3 (619), S16.8 (547) | `platform/addons/databases`, `platform/tenancy/values.yaml` (`authorities.databases`), `scripts/platform_tenancy.py` | Database `gateway` with `iam_owner` and `iam_runtime`, at least 40 connections for the second; ConfigMap `databases-ca`; proven in the k3d database drill. No change restarts or replaces the running cluster of prod |
| 4 | **Edge and public host** | S16.5 (544), S16.11 (550), S36.7 | `platform/addons/edge`, `pulumi/clusters`, `docs/edge.md` | Listener `api` in test, then prod; `CF-Connecting-IP` is trusted only from the tunnel and a forged header is proven to be ignored; the public host prepared for both stacks and off; test behind Cloudflare Access; the decision record on Coraza for the host `api` |
| 5 | **Release and promotion** | S8.4 to S8.8 for this service, S16.2 (541), S16.14 (553) | `scripts/_release_*.py`, `scripts/promote.py`, `release-pr.yml`, `promote.yml`, `service-rollback.yml`, `platform/addons/release-report`, `platform/rbac` | The gateway releases, promotes and rolls back by its image digest like user-service; the names `api-gateway` and `api-gateway-service` are told apart everywhere; the baseline stays empty until the owner names it |
| 7 | **Backups** | Locked copy, restore drill | branch `claude/gateway-backups` | The locked copy and a tried restore exist, and CoreDNS has two pods. Needed only for the public name |
| 8 | **Alerts** | Exporters, receiver, checks from outside | branch `claude/gateway-alerts` | Somebody gets an alert of prod. Needed only for the public name |
| 6 | **Platform switch and integration** | S16.3 (542), S16.7 (546), S16.10 (549), S16.16 (555) | tenant, `argo-rollouts-api-gateway`, `api-gateway-access`, `api-gateway-secrets`, `sealed-secrets`, `observability`, `kafka/files/grants.yaml`, `platform/versions.yaml`, docs | Merges packages 2 to 5 into the pull requests below; Kafka grants, metrics on 9092 and 8081, eviction right for the controller, admission of the Jobs `iam-migrate`, `iam-bootstrap` and `route-register` |

## Pull requests, as few as the order allows

| | Pull request | Contains | Must be seen before the next one |
| --- | --- | --- | --- |
| A | api-gateway-service: ready for the platform | Package 1 | Image and chart are published and signed |
| B | bootstrap: gateway in test, part 1 | Namespaces, Kafka grants, controller with the eviction right, access and Roles; log store; database with two logins and the CA. The release code follows in a pull request of its own | All Applications of test are Healthy |
| C | api-gateway-service and bootstrap: sealed values of test and prod | Only ciphertext, made by the owner | The offline checks pass |
| D | bootstrap: `deploy.test: true`, `kafka: true` | The switch, metrics, Sealed Secrets for `api-gateway-secrets` (its controller starts only when that namespace exists), the listener `api` of test, the empty namespaces of prod. Restarts the monitoring and Traefik of test | Release 1 runs in test and its checks pass |
| E | Release 1, then release 2 | Written by the robot | Before F: release 1 runs in test and its checks pass. Before the promotion: release 2 was healthy in test for 30 minutes |
| F | bootstrap: the same platform parts in prod | Needs only release 1: that one proves the logins, the certificates, Kafka, Valkey and the sealed values, and nothing of the gateway runs in prod yet. In test it changes only one network rule of user-service, so release 2 may run beside it. Restarts the monitoring and Traefik: no canary may run | All Applications of prod are Healthy |
| G | bootstrap: `deploy.prod: true`, with the log store of prod and its proxy | One merge, last. It restarts Sealed Secrets and the operator of the monitoring in prod, no store. **Never before `deploy/prod` exists in api-gateway-service** | The pods run the promoted digest: **dark** |
| H1 | bootstrap: before the public host | Package 8 with the Slack receiver off, the checks from outside, and the login of `api` in test. Publishes nothing | The stack `rehearsal` is applied: `zt-app-api` exists |
| 7 | bootstrap: package 7, a pull request of its own | The locked copy, a tried restore and the second CoreDNS pod | All Applications of prod are Healthy, and a restore was tried |
| 8 | bootstrap: the receiver on, test completely before prod | The sealed address of test comes with H1 and its receiver with H2. For prod two small pull requests: `alert-receiver` on, then `receiver: slack` ([steps](../../docs/observability.md#slack)) | A test alert of prod arrived in Slack |
| 8a | bootstrap: the exporters of Kafka and Valkey | Both are built and off, and wait for the sealed passwords ([Kafka](../../docs/kafka.md#switch-the-metrics-on), [Valkey](../../docs/valkey.md#switch-the-metrics-on)) | Both are Healthy in prod, or the owner opens the name without them |
| H2 | bootstrap: `api` in test, behind the login | One host in the stack `rehearsal`. The gateway runs in test | The site probe is good, and conditions 1 to 3 of [Coraza](coraza.md#conditions) are met |
| H3 | bootstrap: `api` in prod | One host in the stack `main`. After G, 7, 8 and H2 (8a, the exporters, may follow since 2026-12-30), after an ordinary account signed up and signed in in test over the reviewed list only (changed on 2026-12-30 from an administrator, see [Backend launch](../../docs/backend-launch.md#the-host-api)), and after a baseline of the gateway (p95 and error ratio, with date and digest) is recorded | The client address is proven at once, and the site probe is good: **public** |

## Only the owner can do

1. Switch on publishing: environment `publish` with its signing key, `API_GATEWAY_PUBLISH_ENABLED`, the rules for
   `release/*` and `deploy/prod` as in user-service.
2. Run the sealing script for test and prod and store the originals.
3. Name the first reviewed commit and the merger.
4. Sign the availability record.
5. Merge, and approve each apply of the stacks `rehearsal` and `main`.
6. Decide who is the first administrator of the gateway.
7. Say yes to the public name.

## Before the public name in prod

- The four points that were accepted for later with the stores: the second CoreDNS pod, the locked copy of the backups with a
  tried restore, the exporters of Kafka and Valkey, and a receiver for the alerts.
- The client address is proven from outside (package 4), and the limits per address work.
- Administrators can sign in only over the paths of the reviewed list.

## Later, not needed for this launch

S16.6 (545, no TLS in the pod behind the edge), S16.12 (RDS is gone), S16.13 (552), S16.17 (556), S16.18 (557), S37.8 (734);
in api-gateway-service 10, 12 to 17, 19 and 20.

## Rules for every session

- Do not mark a pull request ready, and merge nothing. Work on a branch; the integration of package 6 opens the pull requests of
  bootstrap-infrastructure.
- No secret value in Git, in a log or in a message. Sealed values come only from the owner.
- No change that restarts, replaces or prunes a store of prod.
- Every test, review and check stays. A protected file needs a yes of the owner.
