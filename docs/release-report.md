# Release report

`platform/addons/release-report` tells the release automation which image a service runs, when no public page of the
service can say it. user-service is the first one. The owner decided this way for a service behind the gateway
([Backend launch](backend-launch.md#owner-decisions)): by the digest of its image and a smoke test.

**It is off in test and in prod.** Until it is on, `promote.yml` finds no report and promotes nothing.

## What it says

`https://vilnacrmtest.com/platform/release/user-service.json`, and the same path on `vilnacrm.com` for prod:

```json
{"schema": 1, "service": "user-service", "environment": "test", "written": 1798341083, "digests": ["sha256:..."], "healthy": true}
```

| Field | Meaning |
| --- | --- |
| `written` | Unix time of the report. It is written every 30 seconds, and a reader refuses one that is older than 3 minutes |
| `digests` | Every image of the service in its pods, also in one that starts or stops. Two of them are a canary. Pods of a Job do not count, because they serve nobody |
| `healthy` | `true` only when all of this is true: the Application is Synced and Healthy, its last operation succeeded, its last whole sync was of exactly this chart and image, and only this image runs |

**The smoke test is a part of `healthy`.** The chart runs it as a Job after the sync (`PostSync`), and Argo CD writes a sync
into the history of the Application only when these Jobs succeeded too. Prod has no such Job; there the analysis of the
canary decides ([gates](service-release.md#a-service-without-a-public-page)).

When anything is unclear, the file is removed and the address answers 404. The log of the container `reporter` says why.

## Who can read it

Everybody. The digests of our images are public in the registry anyway, and the report holds no message, no name of a pod
and no number of pods. It tells an attacker only when a release arrives, as `/version.json` of the website does.

| Part | Limit |
| --- | --- |
| Rights | `list` on the pods in the namespaces of the services, and `get` on the named Applications. No Secret, no write, no ClusterRole |
| Container `reporter` | Has the token, and no port |
| Container `server` | Serves the files, and has no token |
| Network | In: only Traefik. Out: DNS and the API server |
| Route | One exact path for each service on the host of the website. Everything else of the host stays with the website |

**A list of pods shows their whole description.** Values of variables that a chart writes in plain text are in it, a
reference to a Secret is not opened. So a service may not write a credential into its values.

## Switch it on

One environment at a time, test first. While the service does not run there, the address answers 404. Each step is one pull request with new digests in
`platform/versions.yaml`, and the next one waits until every Application is Synced and Healthy.

1. `release-report` with `enabled: true` in `platform/addons/namespaces/values-<env>.yaml`.
2. `enabled: true` in `platform/addons/release-report/values-<env>.yaml`, and in
   `platform/addons/argocd/values-<env>.yaml`:

   ```yaml
   argo-cd:
     releaseReport:
       applications: [user-service-test]
   ```

   In prod the name is `user-service-prod`. The Application `release-report` is not Healthy yet, because the edge does not
   admit its route.
3. The edge, in `platform/addons/edge/values-<env>.yaml`: add `release-report` to `gateway.listeners.apex.namespaces` and to
   `traefik.providers.kubernetesGateway.namespaces`. **This restarts Traefik once.** Not together with step 2: Traefik must
   find its RoleBinding in the namespace. `platform_edge.py check` renders this state on every pull request.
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
workflows. Its chart must have the keys that `scripts/_dark_gate.py` reads.
