# Design note: the cluster view behind Cloudflare Access

Status: proposal, 2026-12-24. Issue 375. **Nothing of this is built.** The tool is being measured: Radar, or Headlamp plus
kubernetes-mcp-server. Already in git and independent of the tool: the namespace, the account and its read-only rights
([docs/kube-access.md](../../docs/kube-access.md#what-the-view-may-read)).

Claims about Cloudflare and Claude Code come from their documentation of today. None was tried in our account.

## Path

```text
browser or agent -> Cloudflare Access (GitHub team infra-admins) -> <env>-ingress tunnel
  -> pod cloudflared (checks the login again) -> Service in cluster-view -> pod -> API server, as cluster-view
```

It is the path of the status page, not of the `kube-*` hosts. Those use the tunnel on the host, reach the raw API server, and must
work while the cluster is broken. The view is a normal pod, and does not go through Traefik, so it answers while the edge is broken.

| Part | Test | Prod |
| --- | --- | --- |
| Host for people | `<tool>.vilnacrmtest.com` | `<tool>.vilnacrm.com` |
| Host for agents, only if MCP is a program of its own | `mcp.vilnacrmtest.com` | `mcp.vilnacrm.com` |
| Tunnel | `rehearsal-ingress` | `main-ingress` |

First-level names, because the free certificate of Cloudflare covers only one level.

## Cloudflare objects

For each host, as `_access_app` and `_access_record` make them for the status page:

1. **Access application:** `self_hosted`, the reusable policy `<stack>-admins`, only the GitHub login method, 8 hours, hidden in the launcher. No
   bypass, no service token.
2. **Tunnel rule** before the final 404, with a fixed in-cluster address that is a constant in the code, not a setting.
3. **`origin_request.access`** with `required`, the team name and the audience tag of this application. It must be **mandatory** here.
   For the status page it is optional, but an open view would show the whole cluster to anybody if somebody removed the application by hand.
4. **DNS record:** proxied CNAME, `depends_on` the application, so the name never answers before the login exists.

A new setting `zeroTrust.clusterView: {enabled, teamDomain}` in both stack files switches it. Do not widen `statusPage`: its rule "never
in prod" stays.

## Network

- Namespace `cluster-view`: everything is closed already (`default-deny`). The tool adds one policy: ingress only from pods
  `app.kubernetes.io/name: cloudflared` in namespace `cloudflared` on the port of the tool; egress only `platform.apiServerEgress`
  (the API servers of the environment on 6443). No DNS and no internet, so the pod has no direct egress. What it reads can still leave in its answers. If a tool
  needs a name, it gets the address from `KUBERNETES_SERVICE_HOST`.
- `cloudflared`: one more egress rule to that pod and port, with a switch of its own beside `statusPage`.
- The pod mounts the token itself (projected, one hour), only in the container that asks the API server.

## Closing it, the fastest first

1. **The egress rule in `cloudflared`** is the fastest cut in git: one switch in a small add-on. The connector then reaches no pod of the view, and the
   account, the rights and the pod stay for the investigation. About 3 minutes after the merge. A connection that is open already
   may go on, because a NetworkPolicy judges new ones, so restart the connector pods if that matters.
2. Without git, the owner removes the policy from the Access application or revokes the sessions in the Cloudflare dashboard. That stops new
   requests at once. The next Pulumi preview shows the difference.
3. `enabled: false` in `cluster-view` removes the account, the rights and the tool. The closed NetworkPolicy always stays, because Argo CD does not
   empty an Application by itself. The tool must keep this: every object of it hangs on the switch, and `default-deny` never does.

## How an agent logs in without a long-lived secret

| Way | Verdict |
| --- | --- |
| **Managed OAuth of Access** ([documentation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/)), on the application of the agents | **Recommended.** Claude Code gets a 401 with the address of the login, opens the browser once, and keeps a short token that it renews itself. Access asks the policy again at each renewal. The pod still gets the signed assertion, so the check in the connector stays |
| `cloudflared access token -app=<host>` in a `headersHelper` of Claude Code, sent as `cf-access-token` | **Fallback.** Works with the application as it is. The owner runs `cloudflared access login <host>` each 8 hours. The token lies in `~/.cloudflared` until then |
| Service token of Access | **No.** A long-lived secret on a computer, and it names no person |
| MCP server portal of Cloudflare | Not needed for one server |

Settings of managed OAuth: `enabled`, dynamic registration only for `localhost` and loopback addresses, access token 15 minutes, grant 8 hours like
the other sessions. The pinned `pulumi-cloudflare` 6.15.0 has the argument `oauth_configuration`, and marks it as **beta**. If it changes or fails, the fallback of the
table needs no change in Cloudflare. With managed OAuth, clients other than browsers get 401 instead of
the redirect, so a separate application for the agents is cleaner. If the tool serves both on one host, a second application for the
path `/mcp` can carry it; check first that the audience tags of both are in the tunnel rule.

Cloudflare asks an MCP server behind managed OAuth to check `Cf-Access-Jwt-Assertion`. In our path the connector does it.

Configuration of Claude Code, the two clusters apart:

```bash
claude mcp add --transport http --scope user vilna-test https://<host of test>/mcp
claude mcp add --transport http --scope user vilna-prod https://<host of prod>/mcp
```

## What the checks allow today

| Check | Allows it in prod? | Must change |
| --- | --- | --- |
| Pre-apply guard (`scripts/contabo_preapply_guard.py`) | **No, and not in test either.** `zero_trust_expected` lists every allowed Cloudflare object, and an unknown application, record or tunnel rule stops the apply | Read `zeroTrust.clusterView`, add the expected application, record and rule for both stacks, and compare `oauthConfiguration`. Refuse the setting without `teamDomain`. The tests of guard and program change together |
| `pulumi/clusters/_zero_trust.py` | No. Only `status.<zone>` exists, and the stack `main` refuses it | The objects above. Generalise `_hostname` and `_status_rule`; keep `STATUS_REFUSED_STACK` |
| PT017 (`scripts/platform_tree.py`) | **Yes.** It lists only the four switches of the status page. A new switch is not in it | Nothing. Do not reuse `statusPage` in `cloudflared`, or PT017 stops prod |
| PT008, project `addon-cluster-view` | No. It allows only ServiceAccount and NetworkPolicy, besides the pinned ClusterRole | Add Deployment, Service and, if needed, ConfigMap. Never Secret |
| PT009 | No. The add-on has no image | Pin the image in `platform/versions.yaml` (14 days old at least), and take `cluster-view` off `ADDONS_WITHOUT_IMAGE` |
| PT012 | Yes. The file `rbac.yaml` may name `argoproj.io` as the group of a rule | Nothing |
| PT015 | Yes, as long as the rights stay as they are. A chart from outside must not bring its own ClusterRole | Nothing |
| Site probe (`scripts/contabo_site_probe.py`) | Does not know the hosts | Expect the redirect to the login for each host. A view that answers 200 without a login must be an alert |
| Pod Security `restricted`, admission policies | Yes for a normal pod | Nothing |

## Questions for the choice of the tool

1. **Does it work with these rights?** Closed kinds must give an empty page, not a crash.
2. **Can it run without a login of its own?** Headlamp needs `--unsafe-use-service-account-token` for that. Then every person who passes Access can send
   any request to the API server with the rights of the account. [The status page](../../docs/status-page.md) refused exactly this. It is acceptable here only
   because the list is read only and exact, and because the check in the connector is mandatory.
3. **Does it write?** Buttons for changes, a shell or Helm must be off or hidden. RBAC refuses them in any case.
4. **Does it store or send anything?** Telemetry off. No volume. Reads of the cluster go to nobody but the browser and the agent.
5. **What else may the agent do?** Text from the cluster is data, and it can carry an order for the agent. An agent with this view must not hold write tools that
   run without a question, nor an open admin tunnel.
6. **Who read what?** Nobody can say. The API server sees one account for all, and there is no log of the objects that were read. The Access log names only who
   logged in, and when.

## Order

1. The tool in test: image pin, Deployment, Service, policies. The pod is Ready, and no host exists.
2. Cloudflare for test (`/pulumi test up`). Check: without a login the redirect, with a login the view, a Secret is refused. Look
   once at the annotation `k3s.io/node-args` of the node: the token and both S3 keys must be `********`. If one is not, take `nodes` off the rights first.
3. Prod in the same way, with the rights (`values-prod.yaml`) in the same change as the tool.
