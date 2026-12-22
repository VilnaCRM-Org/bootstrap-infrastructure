# Status page of the test cluster

`platform/addons/status-page` (issue 384) shows the state of the platform in the **test**
cluster as one text page, `https://status.vilnacrmtest.com`. Nobody has kube credentials
for the live clusters yet ([Cloudflare Access](cloudflare-access.md), "Follow-ups"), so
without the page a failed sync, a Gateway that is not `Programmed` or a crashing pod cannot
be seen at all. It is off in every environment, and prod refuses it.

## What it shows

A new report every minute, with its time at the top:

| Part | Content |
| --- | --- |
| Applications | Sync and health state, the message of the last sync, conditions, and each resource that is not Synced and Healthy |
| Each namespace | Deployments, pods (state, restarts, reason of the last exit), Jobs, Rollouts, AnalysisRuns, Gateways, HTTPRoutes, Services and the newest 30 events |
| Logs, off by default | The last 40 lines of every container, and of the run before a restart; see [Logs](#logs) |

The namespaces are `argocd`, `argo-rollouts`, `cloudflared`, `edge`, `holding-page` and
`website-test`. The page prints chosen fields only. It never prints environment
variables, annotations or whole objects.

It answers the pending checks of the [edge](edge.md) steps 1 and 2:

| Check | Where |
| --- | --- |
| The Applications `namespaces`, `edge` and `holding-page` are Synced and Healthy | `== Applications` |
| The Gateway is `Programmed=True` | `== edge`, line `Gateway edge` |
| The HTTPRoute is `Accepted=True` and `ResolvedRefs=True` | `== holding-page`, line `HTTPRoute holding-page` |
| The cause, when one of them is not true | The conditions below that line, the exit reasons of the pods and the events; the log of Traefik only when these are not enough |

It does not list pods outside these namespaces, so it cannot replace the hostPort check
of the edge.

## How it works

One pod has two containers with an in-memory volume between them:

1. `reporter` (Python, `files/report.py`, standard library only) sends GET requests to the
   API server and writes one text file. It has the token and listens on no port.
2. `server` (static-web-server) serves that file. It has no token and cannot write.

The browser never reaches the Kubernetes API and cannot send anything to it: there is no
login, no form, no query and no proxy.

**Why no existing tool.** Headlamp 0.46.0 was checked first. It reads
`customresourcedefinitions` to show Applications and Rollouts, which is cluster-wide and
not among the agreed rights. Without a login for each user it also needs
`--unsafe-use-service-account-token`, which gives every viewer an open API proxy with the
rights of the pod. A static report needs neither.

## Rights

Read-only, and only by a Role in each namespace. There is no ClusterRole.

| Resources | Verb |
| --- | --- |
| pods, events, services, deployments, jobs, rollouts, analysisruns, gateways, httproutes | `list` |
| applications (only in `argocd`) | `list` |
| pods/log, only while the [logs](#logs) are on | `get` |

There is no right on Secrets, no exec, no port-forward and no write. ConfigMaps are not
needed and not readable: they would show the settings of Argo CD and of every chart, and a
value that somebody put there by mistake.

`platform/rbac/status-page.yaml` pins the Roles (PT015), with and without the logs. The
Role in `argocd` is an extra object of the add-on `argocd` (`argo-cd.statusPageReader`),
because no other add-on may write to that namespace; its helm unit test pins it. A unit
test compares all of them with the table above.

## Logs

A log can hold a token or personal data, and hiding them is only a best effort. So the logs
have their own switches, which are off also while the page is on. Without them no Role has
`pods/log` and the script requests no log.

Turn them on only for one search, when conditions, exit reasons and events do not show the
cause:

1. In one pull request set `logs.enabled: true` in `values-test.yaml` of the add-on
   `status-page`. For the logs of Argo CD itself also set
   `argo-cd.statusPageReader.logs: true` in the add-on `argocd`. Update the digests. The
   issue or the pull request says what is searched.
2. Read the page after the sync. Do not copy a log into an issue or a pull request: they
   are public.
3. **Turn them off again** right after the search, with a revert of that pull request. The
   next sync removes `pods/log` from the Roles, and the new pod starts without the old
   report. Nobody has to delete anything by hand.

If a log showed a token, treat the token as known to everybody who can open the page:
replace it, and correct the service that logged it.

## What protects the page

Messages of conditions, events, exited containers and syncs can hold a token or personal
data too. These are the controls, the strongest first:

1. **Access.** The host is behind Cloudflare Access with the same policy as the kube API
   hosts: members of the GitHub team `infra-admins`, through the committed login method,
   with sessions of 8 hours. There is no bypass and no service token.
2. **Scope.** Only the test cluster, which has no customer data, and only the namespaces
   above. Logs only for a search.
3. **No copy.** The report is only in the memory of the pod, and `no-store` keeps it out of
   browser and Cloudflare caches. It is never written to the log of the pod or to CI:
   this repository and its Actions logs are public.
4. **Redaction** of every line, message or log. Known token formats, `password=`-like
   pairs (also in escaped JSON), authorization and cookie headers, private keys (also
   when the log begins inside one), long base64 text, query strings, e-mail addresses and
   public IP addresses are replaced. This is a best effort. An unknown format passes, so
   services must not log secrets.
5. **Plain text.** The type is `text/plain` with `nosniff` and a `sandbox` policy, so a log
   line cannot run as a script.

The origin does not check the Access token itself. If somebody removed the Access
application by hand, the page would be open. The application is protected in Pulumi, the
DNS record depends on it, and the nightly drift check covers it.

The NetworkPolicy denies everything but the ingress connector on port 8080, DNS and the
API server. The pod runs with the Pod Security profile `restricted`.

## Cost

One replica: 48 MiB and 20m CPU requested, at most 192 MiB, the report included. That is
less than one percent of the 24 GB of a node. A report sends about 60 requests, and one
more for each container while the logs are on.

## Prod

Prod never has the page. PT017 fails when a switch below is on in the prod values, the
Pulumi program and the pre-apply guard refuse `zeroTrust.statusPage` for the stack `main`,
and the prod values list no namespace, so even a forced render has no rights. The
admission policies of prod do not know its RoleBinding either (`environmentBindings`).

## Enable

Only in test, after steps 1 and 2 of the [edge](edge.md): the Roles need the namespaces
`edge` and `holding-page`.

1. In one pull request set these switches in the `values-test.yaml` files:

   | Add-on | Switch |
   | --- | --- |
   | `namespaces` | `namespaces.status-page.enabled: true` |
   | `argocd` | `argo-cd.statusPageReader.enabled: true` |
   | `cloudflared` | `statusPage.enabled: true` |
   | `status-page` | `enabled: true` |

   Update the digests in `platform/versions.yaml` and merge. Nothing is public yet.
2. In a second pull request set `zeroTrust.statusPage.enabled: true` in
   `pulumi/clusters/Pulumi.rehearsal.yaml`. `/pulumi test preview` must show exactly two
   creates (`zt-app-status-page`, `zt-dns-status-page`) and one update
   (`zt-config-rehearsal-ingress`). Then run the approved `/pulumi test up`.
3. In a private browser window open the page and check that it asks for the GitHub login.
   Check that an account outside the team is refused. Only then sign in as a member.

| Answer after the login | Meaning |
| --- | --- |
| The report with a new time | All parts work |
| The report with an old time | The reporter has stopped |
| `not allowed` in a part | The Role of that namespace is missing |
| 502 | The connector does not reach the pod, or the pod has no first report yet |
| 404 without a text | The tunnel rule is not applied yet |

## Turn it off

1. Close the way in: set `statusPage.enabled: false` in the add-on `cloudflared`. After the
   merge the connector no longer reaches the page, which then answers 502. This is the
   fastest way that needs only Git.
2. Remove the host: set `zeroTrust.statusPage.enabled: false`, then preview. The
   guard refuses the delete of the record and of the application, so follow "Removing a
   record" in [Cloudflare Access](cloudflare-access.md) for `zt-dns-status-page`, and after
   it the same for `zt-app-status-page`. Delete the record before the application.
3. Set the other switches to `false`. Argo CD never empties an Application by itself, so the
   pod, its Roles and the namespace stay until somebody with kube credentials syncs with
   prune, as [holding page](holding-page.md) shows. Nobody reaches them after step 1.
