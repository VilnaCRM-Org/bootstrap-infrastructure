# Status page of the test cluster

`platform/addons/status-page` (issue 384) shows the state of the edge and the website in the
**test** cluster as one text page, `https://status.vilnacrmtest.com`. Nobody has kube credentials
for the live clusters yet ([Cloudflare Access](cloudflare-access.md), "Follow-ups"), so
without the page a failed sync, a Gateway that is not `Programmed` or a crashing pod cannot
be seen at all. It is on only in test, and prod refuses it.

## What it shows

It answers the pending checks of the [edge](edge.md) steps 1 and 2:

| Check | Where |
| --- | --- |
| The Applications `namespaces`, `edge` and `holding-page` are Synced and Healthy | `== Applications` |
| The Gateway is `Programmed=True` | `== edge`, line `Gateway edge` |
| The HTTPRoute is `Accepted=True` and `ResolvedRefs=True` | `== website-test` and `== crm-test`, the lines `HTTPRoute`. The holding page has no route while it is parked |
| The step and the weight of a canary, and why it waits | `== website-test`, line `Rollout website` |
| The alerts that fire | `== Alerts`, the last part |
| The cause, when one of them is not true | The lines below it, the Deployments, the pods (state, restarts, last exit) and the newest 30 events |

Under an Application it lists only the resources with a problem. A finished hook of Argo CD
has no sync status, because Argo CD compares no hook with Git, so it is listed only when it
is unhealthy.

It lists all Applications, and the namespaces `argocd`, `crm-test`, `edge`,
`holding-page`, `user-service-test`, `website-test` and `api-gateway-test`. The part
of `argocd` has no Gateways and HTTPRoutes, because the page does not ask for them there, and
only the namespaces in `serviceNamespaces` have Rollouts.
It shows no logs. It cannot replace the hostPort check of the edge.

## When something is broken

The page must not look healthy because a part of it is old. So it says:

| Line | Meaning |
| --- | --- |
| `State of ...` and `OUT OF DATE after ...` | The time of the report. A new one comes each minute. After the second time the reporter has stopped, and nothing on the page is current. |
| `WARNING: THE API SERVER DOES NOT ANSWER` | The round stopped at the first request without an answer (5 seconds, 20 for a whole round). Lines that are missing are unknown. |
| `WARNING: THE REPORT FAILED` | An error of the script; the same applies |
| `WARNING: OLD STATE` at an Application | Argo CD has not compared it for more than 10 minutes, so `Synced` and `Healthy` are from the past |
| `WARNING: no Gateway has answered` | The HTTPRoute has no parent status: no controller has seen it |
| `WARNING: only the first 500 ...` | The list is longer than one request returns |
| `Alerts: WARNING: vmalert does not answer` | Nobody knows which alerts fire. The rest of the page is valid |
| `Alerts: WARNING: ... rules have no result` | vmalert runs, but its queries fail, for example without the metrics store, or a group has `stopped`: its last run is older than 5 minutes. It then keeps its old alerts and starts no new ones |
| `not allowed` | The Role of that namespace is missing |

The limit of 10 minutes comes from Argo CD: it compares every Application each 120 seconds
plus at most 60 seconds of jitter (`timeout.reconciliation`), so three turns are missed.
A Gateway keeps its last conditions when Traefik stops. The Deployment and the pods of
`edge` show that.

## How it works

One pod has two containers with an in-memory volume between them:

1. `reporter` (Python, `files/report.py`, standard library only) sends GET requests to the
   API server, and one without the token to vmalert, and writes one text file. It has the token and listens on no port. It deletes
   the file when it starts, so a report from before a crash is never served.
2. `server` (static-web-server) serves that file. It has no token and cannot write.

The browser never reaches the Kubernetes API and cannot send anything to it: there is no
login, no form, no query and no proxy.

**Why no existing tool.** Headlamp 0.46.0 was checked first. It reads
`customresourcedefinitions` to show Applications, which is cluster-wide and not among the
agreed rights. Without a login for each user it also needs
`--unsafe-use-service-account-token`, which gives every viewer an open API proxy with the
rights of the pod. A static report needs neither.

## Rights

Only `list`, and only by a Role in each namespace. There is no ClusterRole.

| Namespace | Resources |
| --- | --- |
| `argocd` | applications, deployments, pods, events |
| `edge`, `holding-page` | deployments, pods, events, gateways, httproutes |
| `api-gateway-test`, `crm-test`, `user-service-test`, `website-test` | the same, and rollouts |

There is no right on Secrets, ConfigMaps or logs, no exec, no port-forward and no write.

`platform/rbac/status-page.yaml` pins the Roles (PT015). The Role in `argocd` is an extra
object of the add-on `argocd` (`argo-cd.statusPageReader`), because no other add-on may
write to that namespace; its helm unit test pins it. A unit test compares the requests of
the script with these rights. The RoleBindings in the namespaces of the services and in `holding-page` need an entry in the
[admission policies](admission-policies.md), which only test has.

## What protects the page

Messages of conditions, events, exited containers and syncs can hold a token or personal
data. These are the controls, the strongest first:

1. **Access.** The host is behind Cloudflare Access with the same policy as the kube API
   hosts: members of the GitHub team `infra-admins`, through the committed login method,
   with sessions of 8 hours. There is no bypass and no service token.
2. **Scope.** Only the test cluster, which has no customer data, only the namespaces above
   and only chosen fields: no environment variables, annotations or whole objects.
3. **No copy.** The report is only in the memory of the pod, and `no-store` keeps it out of
   browser and Cloudflare caches. It is never written to the log of the pod or to CI:
   this repository and its Actions logs are public.
4. **Redaction** of every line. Known token formats, `password=`-like pairs (also in
   escaped JSON), authorization and cookie headers, private keys, long base64 text, query
   strings, e-mail addresses and public IP addresses are replaced. Addresses of the cluster
   and names of servers stay, because a diagnosis needs them. This is a best effort: an
   unknown format passes.
5. **Plain text.** The type is `text/plain` with `nosniff` and a `sandbox` policy, so no
   line can run as a script.

The connector checks the login as well (`originRequest.access`). It refuses a request
without a valid Access token for this application, so the page stays closed if somebody
removes the application by hand. `statusPage.teamDomain` in the stack file switches the
check on. The audience tag is an output of the application in Pulumi; nobody copies it.

The NetworkPolicy denies everything but the ingress connector on port 8080, DNS, the
API server and vmalert (`alerts.enabled`). The pod runs with the Pod Security profile `restricted`.

## Cost

One replica: 48 MiB and 20m CPU requested, at most 192 MiB, the report included. That is
less than one percent of the 24 GB of a node. A report sends 27 requests.

## Prod

Prod never has the page. PT017 fails when a switch below is on in the prod values, the
Pulumi program and the pre-apply guard refuse `zeroTrust.statusPage` for the stack `main`,
and the prod values list no namespace, so even a forced render has no rights. The
admission policies of prod do not know its RoleBinding either (`environmentBindings`).

## What stays live without the page

`environmentBindings` in `values-test.yaml` of the add-on `admission-policies` does not
depend on the switches below. The live policies `vilna-tenancy-rbac` and
`vilna-holding-page-rbac` of **test** admit the RoleBinding `status-page-reader` for the
ServiceAccount `status-page/status-page` also while the page is off. The entry gives no
right by itself. Remove it when the page is given up.

## Enable

Only in test, after steps 1 and 2 of the [edge](edge.md): the Roles need the namespaces
`api-gateway-test`, `crm-test`, `edge`, `holding-page`, `user-service-test` and `website-test`.

1. One pull request sets these switches, the first four in the `values-test.yaml` files,
   and updates the digests in `platform/versions.yaml`:

   | Where | Switch |
   | --- | --- |
   | `namespaces` | `namespaces.status-page.enabled: true` |
   | `argocd` | `argo-cd.statusPageReader.enabled: true` |
   | `cloudflared` | `statusPage.enabled: true` |
   | `status-page` | `enabled: true` |
   | `pulumi/clusters/Pulumi.rehearsal.yaml` | `zeroTrust.statusPage.enabled: true` |

2. While it is open, `/pulumi test preview` must show exactly two creates
   (`zt-app-status-page`, `zt-dns-status-page`) and one update
   (`zt-config-rehearsal-ingress`). Then run the approved `/pulumi test up`. The login
   exists before the DNS record, and nothing runs behind it yet.
3. In a private browser window open the page and check that it asks for the GitHub login.
   Only then merge. Check that an account outside the team is refused, then sign in as a
   member. Until the pod runs, the answer after the login is 502.
4. Let the tunnel check the login too: in a second pull request set
   `statusPage.teamDomain` in the stack file to the host of the login address,
   `<team>.cloudflareaccess.com`. The preview must show one update
   (`zt-config-rehearsal-ingress`). After the approved `/pulumi test up` repeat step 3. It
   is a second change because the audience tag exists only after the application does.

| Answer after the login | Meaning |
| --- | --- |
| The report, before its `OUT OF DATE` time | All parts work; read its warnings |
| The report, after its `OUT OF DATE` time | The reporter has stopped, and nothing on the page is current |
| 502 | The connector does not reach the pod, or the pod has no report yet |
| 404 without a text | The tunnel rule is not applied yet |

## Turn it off

In an emergency first set `statusPage.enabled: false` in the add-on `cloudflared`. After the
merge the connector no longer reaches the page, which then answers 502.

1. The state steps come first, because the guard refuses every Cloudflare delete. In the
   owner's session of "Removing a record" in [Cloudflare Access](cloudflare-access.md) run
   `pulumi state unprotect` and `pulumi state delete` for `zt-dns-status-page`, then for
   `zt-app-status-page`. Both stay live, so the page stays behind the login.
2. Open the pull request with `zeroTrust.statusPage.enabled: false`. Its preview must show
   one update (`zt-config-rehearsal-ingress`) and no step for the two others. Run the
   approved `/pulumi test up` while it is open, check that the host answers 404, and merge.
3. Delete the DNS record in the Cloudflare dashboard, and after it the Access application.
4. Set the other switches to `false`. Argo CD never empties an Application by itself, so the
   pod, its Roles and the namespace stay until somebody with kube credentials syncs with
   prune, as [holding page](holding-page.md) shows. Nobody reaches them any more.
