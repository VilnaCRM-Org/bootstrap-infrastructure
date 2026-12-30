# Release report

`platform/addons/release-report` tells the release automation which image a service runs, when no public page of the
service can say it. user-service is the first one, api-gateway-service the second. The owner decided this way for a service behind the gateway
([Backend launch](backend-launch.md#owner-decisions)): by the digest of its image and a smoke test.

**It is on in test and prod.** Without the report of test, `promote.yml` promotes nothing.

## What it says

`https://vilnacrmtest.com/platform/release/user-service.json`, and the same path on `vilnacrm.com` for prod:

```json
{"schema": 1, "service": "user-service", "environment": "test", "written": 1798341083, "digests": ["sha256:..."], "healthy": true}
```

| Field | Meaning |
| --- | --- |
| `written` | Unix time of the report. It is written every 30 seconds, and a reader refuses one that is older than 3 minutes |
| `digests` | Every image of the service in its pods, also in one that starts or stops. Two of them are a canary. Pods of a Job do not count, because they serve nobody |
| `healthy` | `true` only when all of this is true: the Application is Synced and Healthy, its last operation succeeded or was about another release, its last whole sync was of exactly this chart and image, and only this image runs |

**The smoke test is a part of `healthy` only for user-service in test.** Its chart runs it there as a Job after the sync (`PostSync`), and
Argo CD writes a sync into the history of the Application only when these Jobs succeeded too. api-gateway-service has no such Job, so its
`healthy` says nothing about a smoke test. The [gateway check](gateway-check.md) is such a Job for both services; it is off. Prod has none for any service; there the analysis of the
canary decides ([gates](service-release.md#a-service-without-a-public-page)).

When anything is unclear, the file is removed and the address answers 404. The log of the container `reporter` says why.

**The gateway has two names.** Its repository, image and report are called `api-gateway-service`. Its tenant is `api-gateway`,
so its Application is `api-gateway-<env>` and its namespace `api-gateway[-test]`. `tenants` in the values of the add-on maps
the one to the other, and a unit test compares it with `REPOSITORIES` in `scripts/release_pr.py`.

## Who can read it

Everybody. The digests of our images are public in the registry anyway, and the report holds no message, no name of a pod
and no number of pods. It tells an attacker only when a release arrives, as `/version.json` of the website does.

| Part | Limit |
| --- | --- |
| Rights | `list` on the pods in the namespaces of the services, and `get` on the named Applications. No Secret, no write, no ClusterRole |
| Container `reporter` | Has the token, and no port |
| Container `server` | Serves the files, and has no token |
| Network | In: only Traefik. Out: DNS and the API server |
| Route | One exact path for each service on the host of the website. Everything else of the host stays with the website. The policy `vilna-tenancy-routes` refuses a route of a service below `/platform/`, so none can claim the path |

**While the route is off, the website answers this path,** and a broken website could forge a report. So the workflows
trust a report only when the values on `main` switch on the add-on, name the service and give its route in the edge (`check_route` in
`scripts/_release_report.py`). One gap is left: the values are on, and the cluster does not have the route yet. So start no
promotion before the check from outside in step 4.

**A report that does not answer is no failed service.** For the website, five minutes without an answer end the watch of a
new release as `failed`. Here the watch goes on, and only the end of the hour decides.

**A list of pods shows their whole description.** Values of variables that a chart writes in plain text are in it, a
reference to a Secret is not opened. So a service may not write a credential into its values.

## Switch it on

One environment at a time, test first. While the service does not run there, the address answers 404. Each step is one pull request with new digests in
`platform/versions.yaml`, and the unit tests that say it is off. The next one waits until every Application is Synced and Healthy.
One exception: after step 2 `release-report` itself is not Healthy until step 3.

1. `release-report` with `enabled: true` in `platform/addons/namespaces/values-<env>.yaml`. Done in test and prod.
2. `enabled: true` in `platform/addons/release-report/values-<env>.yaml`, and in
   `platform/addons/argocd/values-<env>.yaml`:

   ```yaml
   argo-cd:
     releaseReport:
       applications: [user-service-test]
   ```

   In prod the name is `user-service-prod`. The edge does not admit the route before step 3.
3. The edge, in `platform/addons/edge/values-<env>.yaml`: add `release-report` to `gateway.listeners.apex.namespaces` and to
   `traefik.providers.kubernetesGateway.namespaces`. **This restarts Traefik once.** Merge it only when no canary of the website
   or the CRM runs, and start none for 20 minutes after ([why](edge.md#restart-traefik)). Not together with step 2: Traefik must
   find its RoleBinding in the namespace. For prod the list in
   `platform/addons/edge/tests/values/api-host.yaml` needs it too, because that list replaces the other one.
4. Look from outside. The website must answer as before, and the report must be there:

   ```bash
   curl -si https://vilnacrmtest.com/platform/release/user-service.json
   ```

   The answer needs `Cache-Control: no-store` and `CF-Cache-Status: DYNAMIC` or `BYPASS`.

Off again: undo step 3, then step 2. While it is off, nothing is promoted, and a deployment of prod gets no verdict but
`failed` after an hour. So stop the promotions first.

## Another service

Add it to `REPORTED` in `scripts/_release_report.py`, to `services` of the add-on, to `ADDON_EXTRA_NAMESPACES`, the project,
`platform/rbac/release-report.yaml` and the binding `release-report-reader` in the admission policies, and to the two
workflows. If its tenant has another name than its repository, add it to `tenants` too. `releaseReport.applications` of the
add-on argocd names the Application. `GAPS` in `scripts/_dark_gate.py` says which gate reads its chart.

A change of the add-on starts the new pod before the old one ends, and a pod gets requests only after its first round. A look in
that moment gets the report of one of them. When a new pod cannot read the cluster, it has no report; one such look starts the
soak of every service in the report again. So merge it while none of them soaks.

## Two pods in prod

Prod has two pods on two nodes, so the loss of a node does not take the report away. Each asks the API server by itself every 30
seconds, so for up to 30 seconds after a change of a service one can still give the old answer:

- **The watch of prod** (`scripts/prod_watch.py`) decides only after ten looks in a row that say the same, at least 30 seconds
  apart. Two different answers are neither healthy nor failed there, so it looks on.
- **The soak in test** has one pod.
- Both pods use the same rule, and a report older than 180 seconds is refused. So the older answer cannot live longer.
