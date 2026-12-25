# Design note: the cluster view behind Cloudflare Access

Status: built with Radar, 2026-12-24. Issue 375. **The measurements below come from a local k3d
cluster, not from ours.** Test has the login since 2026-12-24 and the route since 2026-12-25, after the owner
had proven the login. Prod has the login since 2026-12-25, and the route follows with `serve: true`. The rule of the owner: Radar when it stays below 200 MB in normal use, else Headlamp plus kubernetes-mcp-server. It
[stays below](#measured), so Radar stays. If the tool ever changes, these change and nothing else:
`templates/deployment.yaml`, `image`, `resources` and `Chart.yaml` of the add-on, its pin, the path of the agents, and
their tests (`cluster_view_test.yaml`, `test_cluster_view.py`).

Claims about Cloudflare and Claude Code come from their documentation of today. What of them
was tried in our account is in the [runbook](../../docs/cloudflare-access.md#cluster-view). Claims about
Radar come from the source of the pinned version.

## Differences from the first proposal

| Proposal | Built | Why |
| --- | --- | --- |
| Radar 1.24.2, as in the trials | **1.23.1** of 2026-12-04 | 1.24.0 to 1.24.2 are younger than 14 days. 1.23.1 is the newest that is old enough, and it has the fixes of both critical advisories (1.17.0 and 1.21.5) |
| Host `<tool>.<zone>` | `cluster.<zone>` | The name stays when the tool changes |
| `clusterView: {enabled, teamDomain}` | One more key, `serve` | The guard refuses a route to an application that is new in the same apply, because its audience tag is unknown. The gap is useful: the login can be tried while there is nothing behind it |
| A second application for the path of the agents | One application for the host | Access serves the OAuth data below the root of the host, and nothing says how that works for a path. One application also has only one audience tag |
| ConfigMap of the Radar chart | None | Without it Radar in a cluster still refuses to change its settings |

## Path

```text
browser or agent -> Cloudflare Access (GitHub team infra-admins) -> <env>-ingress tunnel
  -> pod cloudflared (checks the login again) -> Service in cluster-view -> pod -> API server, as cluster-view
```

It is the path of the status page, not of the `kube-*` hosts. Those use the tunnel on the host, reach the raw API server, and must
work while the cluster is broken. The view is a normal pod, and does not go through Traefik, so it answers while the edge is broken.

| Part | Test | Prod |
| --- | --- | --- |
| Host for people | `cluster.vilnacrmtest.com` | `cluster.vilnacrm.com` |
| Address for agents | the same host, path `/mcp-readonly` | the same host, path `/mcp-readonly` |
| Tunnel | `rehearsal-ingress` | `main-ingress` |

First-level names, because the free certificate of Cloudflare covers only one level.

## Cloudflare objects

As `_access_app` and `_access_record` make them for the status page:

1. **Access application:** `self_hosted`, the reusable policy `<stack>-admins`, only the GitHub login method, 8 hours, hidden in the launcher. No
   bypass, no service token.
2. **Tunnel rule** before the final 404, with a fixed in-cluster address that is a constant in the code, not a setting.
3. **`origin_request.access`** with `required`, the team name and the audience tag of this application. It must be **mandatory** here.
   For the status page it is optional, but an open view would show the whole cluster to anybody if somebody removed the application by hand.
4. **DNS record:** proxied CNAME, `depends_on` the application, so the name never answers before the login exists.

The setting `zeroTrust.clusterView: {enabled, serve, teamDomain}` in both stack files switches it. `enabled` makes 1 and 4, `serve` makes
2 with 3, and `enabled` without `teamDomain` is refused. `statusPage` is not widened: its rule "never in prod" stays.

## Network

- Namespace `cluster-view`: everything is closed (`default-deny`). The tool has one policy: ingress only from pods
  `app.kubernetes.io/name: cloudflared` in namespace `cloudflared` on port 8080; egress only to
  the API servers of the environment on 6443. No DNS, no internet and no other pod. What the tool reads can leave only in its answers.
- **This egress list is a security boundary.** `POST /api/curl/service` of Radar has no switch: every reader can let the pod send a GET to a Service, and
  without a login of its own Radar does not ask for a right. Only the network stops it. So each new destination in this policy, for
  example the metrics store, is open to all readers, and needs the same review as a new right.
- **Why no DNS:** by the source of 1.23.1 the start needs only the API server, and finds it by the address in `KUBERNETES_SERVICE_HOST`. Names are looked up
  only for things that are closed here in any case: metrics, registries, updates, the GET above. Proven in the trial below: the pod was ready after 2 seconds.
- `cloudflared`: one more egress rule to that pod and port, with the switch `clusterView.enabled`.
- The pod mounts the token itself (projected, one hour), only in the container that asks the API server.

## Closing it, the fastest first

1. **The egress rule in `cloudflared`** (`clusterView.enabled: false`) is the fastest cut in git: one switch in a small add-on, with its digest and one row of a test ([the files](../../docs/kube-access.md#what-the-view-may-read), "Close the view"). The connector then reaches no pod of the view, and the
   account, the rights and the pod stay for the investigation. About 3 minutes after the merge. A connection that is open already
   may go on, because a NetworkPolicy judges new ones, so restart the connector pods if that matters.
2. Without git, the owner does two things in the Cloudflare dashboard, on the Access application `cluster.<zone>`, in this order. **Both are
   needed.** First remove its policy, so nobody gets a new login. Then use "Revoke existing tokens", which ends the
   sessions that exist. Only the first leaves an open session valid for up to 8 hours. Only the second lets the same
   person log in again at once. The nightly drift check shows the missing policy; a preview or an
   `up` of a pull request does not, because it does not refresh.
3. `enabled: false` in `cluster-view` removes the account, the rights and the tool. The same place lists its files. The closed NetworkPolicy always stays, because Argo CD does not
   empty an Application by itself. The tool must keep this: every object of it hangs on the switch, and `default-deny` never does.

## How an agent logs in without a long-lived secret

| Way | Verdict |
| --- | --- |
| **Managed OAuth of Access** ([documentation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/)) | **Built, not tried.** Claude Code gets a 401 with the address of the login, opens the browser once, and keeps a short token that it renews itself. Access asks the policy again at each renewal. The pod still gets the signed assertion, so the check in the connector stays |
| `cloudflared access token -app=<host>` in a `headersHelper` of Claude Code, sent as `cf-access-token` | **Fallback.** Works with the application as it is. The owner runs `cloudflared access login <host>` each 8 hours. The token lies in `~/.cloudflared` until then |
| Service token of Access | **No.** A long-lived secret on a computer, and it names no person |
| MCP server portal of Cloudflare | Not needed for one server |

Settings of managed OAuth: `enabled`, dynamic registration only for `localhost` and loopback addresses, access token 15 minutes, grant 8 hours like
the other sessions. The pinned `pulumi-cloudflare` 6.15.0 has the argument `oauth_configuration`, and marks it as **beta**. It opens nothing by itself:
the policy is the same, a client can send the login only to the computer of the user, and the guard compares every
value. If it fails, take `VIEW_AGENT_LOGIN` out of the program and the guard, and out of the tests of the program, the guard and the site
probe. The probe finds the path of the agents by this setting, so give it another condition. After that, the fallback of the table needs nothing in Cloudflare.
A client that is no browser gets 401 instead of the redirect, so the site probe accepts both for this host.

A token of an agent is good for the whole host, not only for `/mcp-readonly`. The rights are the same on every path, so nothing more
is open to it.

Cloudflare asks an MCP server behind managed OAuth to check `Cf-Access-Jwt-Assertion`. In our path the connector does it.

Configuration of Claude Code, the two clusters apart:

```bash
claude mcp add --transport http --scope user vilna-test https://cluster.vilnacrmtest.com/mcp-readonly
claude mcp add --transport http --scope user vilna-prod https://cluster.vilnacrm.com/mcp-readonly
```

## What the checks allow

| Check | Before this change | Now |
| --- | --- | --- |
| Pre-apply guard (`scripts/contabo_preapply_guard.py`) | **No, and not in test either.** `zero_trust_expected` lists every allowed Cloudflare object, and an unknown application, record or tunnel rule stops the apply | Reads `zeroTrust.clusterView`, expects the application, record and rule in both stacks, and compares `oauthConfiguration`. Refuses the setting without `teamDomain` |
| `pulumi/clusters/_zero_trust.py` | No. Only `status.<zone>` exists, and the stack `main` refuses it | The objects above. `STATUS_REFUSED_STACK` stays |
| PT017 (`scripts/platform_tree.py`) | **Yes.** It lists only the four switches of the status page. A new switch is not in it | The same. `cloudflared` has its own switch, `clusterView` |
| PT008, project `addon-cluster-view` | No. It allows only ServiceAccount and NetworkPolicy, besides the pinned ClusterRole | Deployment and Service too. Never Secret or ConfigMap |
| PT009 | No. The add-on has no image | The image is pinned in `platform/versions.yaml`, and `cluster-view` is off `ADDONS_WITHOUT_IMAGE` |
| PT012 | Yes. The file `rbac.yaml` may name `argoproj.io` as the group of a rule | Nothing |
| PT015 | Yes, as long as the rights stay as they are. A chart from outside must not bring its own ClusterRole | Nothing |
| Site probe (`scripts/contabo_site_probe.py`) | Does not know the hosts | Expects the login for the host, as a redirect to our team or as the 401 of managed OAuth. A view that answers 200 without a login is an alert |
| Pod Security `restricted`, admission policies | Yes for a normal pod | Nothing |

## Radar against the questions for the tool

1. **Does it work with these rights?** By its source, yes: at the start it asks for each kind whether it may list it, and leaves out the others.
   It needs no Secret, no ConfigMap and no log to start. The trial below proves it with exactly these rights.
2. **A login of its own?** None (`--auth-mode` is `none`). Every person who passes Access has the rights of the account, on every path of the tool.
   [The status page](../../docs/status-page.md) refused exactly this. It is acceptable here only because the list is read only and exact, and because
   the check in the connector is mandatory. Radar warns at each start that remote clients need no login. That is expected, and it makes the proven login a **hard
   condition of `serve: true`**. A request with another public host name gets 403 (`--allowed-hosts`).
3. **Does it write?** Shell, Helm writes, own upgrade, port-forwards and the MCP tools that write are off. Other buttons can still show up; RBAC refuses them.
   `/mcp` answers 404, only `/mcp-readonly` exists.
4. **Does it store or send anything?** The history is in memory and dies with the pod. Version check, usage report, poll and cloud hints are
   off. The network policy closes the internet in any case.
5. **What else may the agent do?** Text from the cluster is data, and it can carry an order for the agent. An agent with this view must not hold write tools that
   run without a question, nor an open admin tunnel.
6. **Who read what?** Half of the answer exists. Radar writes a line for each HTTP request (method, path, status) and for most calls of an MCP tool (tool, kind,
   namespace, but not the name of the object) to its output. **The person is missing:** the API server sees one account for all, and Radar sees only the connector. The lines
   end with the pod. The Access log of Cloudflare names who logged in, and when, but not what was read.

   **Condition before `serve: true` in prod:** see these lines in test, and record here that the owner accepts what is missing. Cloudflare
   [keeps the Access log](https://developers.cloudflare.com/cloudflare-one/insights/logs/) for 24 hours on the Free plan and 30 days on Standard (read on
   2026-12-25). So on Free, after one day nobody can say who logged in. **The owner accepted both limits on 2026-12-25.** The lines of Radar
   itself were not seen on a live cluster before that: the view shows no pod log.

Empty or on "Loading", on purpose: logs, Secrets, ConfigMaps, Helm releases and the charts of the metrics store, which the pod cannot reach.

## Measured

2026-12-24, this chart (rendered from commit 57133e79) with Radar 1.23.1 in k3d with k3s v1.34.13, one node, 81 pods, network policies enforced.

| | Idle | Heavy load, browser and MCP together |
| --- | --- | --- |
| Memory of the container (cgroup) | about 50 MB | 99 MB at most |
| Resident memory of the process, with the shared pages of its binary | 123 MB | 168 MB at most |
| CPU | 12m | 226m on average, 431m at most |

Request 96Mi and limit 256Mi stay, without a CPU limit. **A cluster of real size and long sessions are not measured, so real use is checked after the first deploy.**

Proven there:

- It starts without DNS, and its pod reaches only the API server: no DNS, no internet, no other pod.
- `/mcp-readonly` answers with 28 tools that read. `/mcp` answers 404.
- Kubernetes refused scaling, deleting a pod, cordoning a node and pod logs, and the cluster was unchanged. Radar itself refused Secrets
  (`--secret-access=none`), so the missing right on Secrets is proven by the pinned role, not by this trial.

Not proven there: Cloudflare Access, managed OAuth, the connector and `POST /api/curl/service` with a valid request. The pages `issues`, `helm` and
`resources/services` hung once in the automatic browser, probably because of the test script; somebody opens them after the deploy.

## Order

[docs/cloudflare-access.md](../../docs/cloudflare-access.md#cluster-view) has the steps. In short: the login first, prove that it refuses a person
outside the team and that "Allow device authorization" is off, then the route.

Right after `serve: true`, before any agent is connected, a member looks at the annotation `k3s.io/node-args` of a node in the browser. If a secret is not masked
there, `nodes` leaves the rights. Then one harmless write, one Secret and one pod log through the view must be refused by Kubernetes. Only then does anybody use it.

Prod follows in the same way, with [other names](../../docs/cloudflare-access.md#cluster-view-in-prod). Its first change has the rights, the tool, the switch in `cloudflared` and the login (`enabled`). Nobody can reach the tool with it, because the
connector has no route. Before the second one, `serve: true`: the login of prod is proven, Kubernetes refuses a write and a log through the view of test, and the condition of
question 6 is met.

**Owner decision of 2026-12-25:** the route of prod does not wait for the proof with `kubectl auth can-i` over the emergency access of test. So nobody has asked a live
API server yet whether it refuses Secrets to this account, because Radar refuses them before Kubernetes is asked. Until that proof, the pinned role (PT015) and
an Application that is Synced are the evidence, and no agent is connected to either view.
People may use it after the checks through the view. Whether prod gets its own `can-i` run is not decided; it would need the rescue system on a prod node. The memory in real use is still to be compared with the numbers above.
