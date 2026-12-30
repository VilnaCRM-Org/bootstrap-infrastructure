# Edge

`platform/addons/edge` runs Traefik behind the Cloudflare Tunnel: the
`cloudflared` pods send every public host to the Service
`traefik.edge.svc.cluster.local:80`, and HTTPRoutes send it on to the website, the CRM or
the holding page. Stories: S3.1 (#407) and S4.10 (#428). The product choice is
ADR-52 in the
[architecture](../specs/issue-307-k8s-native-platform/architecture.md).

The add-on is on in test and in prod. With `enabled: false` it renders
nothing, the Gateway API CRDs included.

## Contract for routes

The Gateway is `edge` in namespace `edge`, in both environments.

| Listener | Host in test | Host in prod | Namespaces that may attach |
| --- | --- | --- | --- |
| `apex` | `vilnacrmtest.com` | `vilnacrm.com` | `holding-page` and the website namespace |
| `www` | `www.vilnacrmtest.com` | `www.vilnacrm.com` | `holding-page` and the website namespace |
| `app` | `app.vilnacrmtest.com` | `app.vilnacrm.com` | `holding-page` and the namespace of the CRM |
| `api` ([The host api](#the-host-api)) | `api.vilnacrmtest.com` | `api.vilnacrm.com` | `api-gateway-test`; in prod `api-gateway` |

The website namespace is `website-test` in test and `website` in prod, that of the CRM `crm-test` and `crm`. The CRM
serves `app` in both. The holding page may take it back ([CRM launch](crm-launch.md#holding-page-back)).

- Only `HTTPRoute` may attach. Leave `sectionName` out: the route then attaches
  to each listener whose host is in its `hostnames`.
- The backend pods must listen on 8080. Another port needs an entry in
  `gateway.backendPorts`, because the edge egress is limited to it.
- The backend's own NetworkPolicy must admit pods labelled
  `app.kubernetes.io/name: traefik` in namespace `edge`.
- **Release report.** `apex` may also admit `release-report`, for one exact path of each
  reported service. The edge admits it in test and prod ([release report](release-report.md)).
- **Remaining overlap.** The holding page and the website may both claim the apex
  and `www`. For equal matches Gateway API lets the older route win, so the
  holding page keeps a host until it is removed from its `hostnames`
  ([holding page](holding-page.md), "Hand over to the website"). The same holds for the
  holding page and the CRM on `app`. A more specific
  path of either route wins at once. When the hand-over is done for good, remove
  `holding-page` from the two listeners.
- A new route namespace needs its name in the listener's `namespaces` and in
  `traefik.providers.kubernetesGateway.namespaces`, and a binding in that
  namespace (see "Access of Traefik").

## Entry point of the synthetic load

The canary of a quiet site is judged by a load Job
([Synthetic load](vilna-service-chart.md#synthetic-load-s99)). Its requests use an entry
point of their own, so that they are counted apart from visitors and no visitor can fake
them. It is on in both environments. The switches in `values-<env>.yaml` of the edge:

```yaml
traefik:
  ports:
    load: {enabled: true}
  service:
    additionalServices:
      load: {enabled: true}
```

- Traefik then listens on 8001, and the ClusterIP Service `traefik-load` has only that
  port. The Service `traefik`, to which the tunnel sends everything, does not have it. The
  render fails outside the mode `tunnel` and with a hostPort.
- A second Gateway, `edge-load`, has the only listener on this port. Only the
  namespaces of the services in `gateway.loadNamespaces` may attach to it: the website
  and the CRM, and the gateway, which owns the host `api`. The listener has no host, so a wrong route of one service could take
  the load of the other; its canary would then pause. The public Gateway `edge` stays as it is, so a route that
  names `edge` without a `sectionName` never attaches to the load. Traefik serves only the
  Gateways in `traefik.providers.kubernetesGateway.gateways`; both are always listed.
- The NetworkPolicy admits only pods labelled `vilna.io/egress-synthetic-load: "true"` of
  the same namespaces. The connector is refused.
- With the host `api`, this entry point drops `CF-Connecting-IP` ([Client address](#client-address)). A load
  request to the gateway therefore has no client address, and all of them share one limit of the gateway.
  It must allow more than the load. Each load Job sends at most 10 requests in a second by default, and in test up to three
  Jobs overlap with `continuous`, so there it must allow more than 30.
- Each of these namespaces needs its side as well: `syntheticLoad` of the tenant
  ([Platform tenancy](platform-tenancy.md)).

ED010 checks all of this with the load on and off: both values must be equal, and while
they are off there is no port, Service, second Gateway or rule.

## Guard of the shadow canary

`shadow.enabled` adds the Deployment `shadow-guard`, a second Traefik that only checks tokens, and lets the first one
read Middlewares in the namespaces of `shadow.namespaces`. It is off in all environments.
[Shadow canary](shadow-canary.md) describes it. ED011 checks that the guard and the reading of Middlewares are on
together, that only Traefik reaches the guard, that it reaches nothing, and that each token has a date for its alert.

## Web application firewall

Coraza with the OWASP Core Rule Set is prepared in detection mode and off. [Web application firewall of the edge](edge-waf.md) has the
design, the switch-on, what must be seen before it blocks, and the way back.

## Client address

On 2026-12-23 the owner [accepted](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-8010038738)
that a backend reads the client address from `CF-Connecting-IP` (decision 8 of
[Closing M-Web](m-web-closing.md); ADR-52, open point 1). Traefik v3.8.3 has no built-in
way to copy one header into another, so the edge does not overwrite a client-address
header, as S3.1 first asked. The website is static and does not use the address.

**A backend may trust the address only when all of these hold:**

- it reads only `CF-Connecting-IP`, never `X-Real-IP` or `X-Forwarded-For`;
- the edge runs in tunnel mode, where its NetworkPolicy admits only the connector;
- the NetworkPolicy of the backend admits only the Traefik pods;
- the proof in its environment has passed ([Prove the client address](#prove-the-client-address-of-the-gateway)).

A request without the header has no client address. The backend never falls back to another header, and counts the request
against a limit that all such requests share: `Connection: CF-Connecting-IP` makes Traefik drop the header, so a client may be
able to hide its address.

With the listener `api`, the entry point of the load drops the header, because a load
pod could write any address into it. The render fails, and ED012 reports it, when the load keeps the header or the tunnel
loses it. Outside tunnel mode every entry point must drop it.

What a backend gets:

| Header sent by a client | What the backend gets |
| --- | --- |
| `X-Real-IP`, `X-Forwarded-*` | Dropped. Traefik writes its own peer, the connector pod. |
| Aliases such as `X_Real_IP` | Dropped (`aliasHeadersStrategy: delete`). |
| `Forwarded` | Dropped by the entry point middleware `drop-forwarded`, for every route. |
| `CF-Connecting-IP` through the tunnel | Passed on. Cloudflare sets it; that it replaces a client-sent value through the real tunnel is still to be proven. |
| `True-Client-IP` | Passed on as the client sent it. No backend may read it. |
| `CF-Connecting-IP` from a load pod | Dropped where the listener `api` exists. Aliases such as `CF_Connecting_IP` are dropped at every entry point. |

The header check has not run in test or prod yet, so the last condition is open everywhere.

In test the pods of the [gateway check](gateway-check.md#rights) may reach the gateway without the edge, with any address.

The trust rests on the edge NetworkPolicy: in tunnel mode
only pods labelled `app.kubernetes.io/name: cloudflared` in namespace
`cloudflared` can reach Traefik.

## Exposure modes

`edge.mode` names the mode, and the `traefik` values carry it out. The render
fails when they do not match.

| Mode | Traefik values | Use |
| --- | --- | --- |
| `tunnel` (default) | ClusterIP Service, no hostPort, no `websecure` | Our clusters |
| `hostPort` | ClusterIP Service, hostPort 80 and 443, `maxSurge: 0` | Client switch |
| `serviceLB` | LoadBalancer Service with `externalTrafficPolicy: Local` | Client switch |

Complete examples are in `platform/addons/edge/tests/values/`. In the two client
modes the NetworkPolicy admits every source, so `CF-Connecting-IP` must not be
trusted there. Both client switches also need `drop-client-address@file` on `web` and `websecure`, or the render fails.
`hostPort` mode also needs a namespace `edge` without the Pod
Security level `baseline` or `restricted`, which both forbid hostPort.

## HTTPS to the origin

Off everywhere (S3.2). `gateway.tls.enabled` adds one HTTPS listener per host on port 8443, with
the certificate in the Secret `origin-tls` of the namespace `edge`. Turn it on when a host
leaves the tunnel or when the connector must use TLS to Traefik.

- **TLS 1.2 is the lowest version**, and ALPN offers `h2` and `http/1.1`. Both are in the TLS
  options `default` of the file provider, so Traefik needs no CRD of its own. The render fails
  when they are missing.
- **Headers are treated as on port 8000:** a name with other characters than letters, digits
  and `-` is dropped or the request is refused.
- The certificate is made in `cert-manager` and copied, so the token of the zone is never in
  `edge`. **Traefik still may not read Secrets in other namespaces.**

To turn it on, first take steps 1 to 6 of the
[switch-on order](platform-tree.md#switch-on-order). Then, in one pull request:

1. Merge `platform/addons/edge/tests/values/origin-tls.yaml` into the values of the
   environment.
2. In `platform/addons/cloudflared/templates/networkpolicy.yaml`, allow port 8443 next to 8000.
   Otherwise the connector cannot reach the listener.
3. In `platform/addons/observability/templates/_helpers.tpl`, extend the router name
   `edge-ep-web` to `edge-ep-websecure`. Otherwise the alerts and a canary do not count the
   requests over HTTPS.

Nothing uses the listener yet. The tunnel still goes to HTTP on port 80, and today the
preview refuses any other address ([Cloudflare Access](cloudflare-access.md), `edgeService`).
To move the hosts, a separate change under `pulumi/clusters` must:

- allow `https://traefik.edge.svc.cluster.local:443` in `_zero_trust.py` and in
  `scripts/contabo_preapply_guard.py`;
- set `originRequest.originServerName` of each host to its public name. The certificate covers
  only the public names, so without it cloudflared should refuse the origin and answer 502
  (not tested). Never use `noTLSVerify` instead;
- move one host first and check it over HTTPS.

The e2e does the first step with a certificate of the private CA and checks with a client in
place of the connector: TLS 1.2 and 1.3 work, TLS 1.1 fails in the handshake, both ALPN
protocols are chosen, and forged and invalid headers do not reach the backend.

## Access of Traefik

- **Kubernetes API.** The Traefik chart grants read access to every Secret in the
  cluster, so its RBAC is off. Here Traefik lists and watches; it writes only the
  status of the Gateway and the HTTPRoutes.
- **Route namespaces.** The project `addon-edge` writes only in `edge`. The owner
  of a route namespace creates the RoleBinding `edge-traefik` there, to the
  ClusterRole `edge-traefik-<environment>`: the tenancy chart for the website,
  the holding-page chart for its own namespace. A second cluster-wide role for
  Services and EndpointSlices would not replace it, because of the next point.
- **Secrets.** That role includes list and watch on Secrets, although no listener
  uses TLS. Traefik v3.8.3 always starts a Secret watch in every namespace it
  watches, and loads no route from any namespace until all watches have synced
  ([`WatchAll`](https://github.com/traefik/traefik/blob/v3.8.3/pkg/provider/kubernetes/gateway/client.go)).
  Routes and backends must be in watched namespaces, so `edge` alone is not
  enough, and RBAC cannot narrow a list to some Secrets.

  The owner accepted this on 2026-12-22 (ADR-52) on one condition: **no Secret is
  stored in the namespace of the website or of the holding page.** Before a service
  that needs Secrets goes behind this edge, the owner decides again.

  A compromised Traefik could read every Secret, ConfigMap, Service, EndpointSlice
  and Gateway API object in `edge` and the route namespaces, and the names and
  labels of all namespaces. It could also see and change the traffic of the public
  hosts, client addresses included. It cannot read Secrets of other namespaces, and
  it writes nothing but the status of Gateways, HTTPRoutes and GatewayClasses.

  CI enforces the condition for everything that Argo CD deploys (ED009): no project
  that reaches these namespaces may write a kind outside its short list. No list
  contains Secret, SealedSecret or a cert-manager Certificate, and a new kind, such as
  one that creates a Secret, needs a reviewed change of the list. The check does not
  stop somebody with cluster access. The admission policy for that is the follow-up in
  S6.5.
- **Network.** Egress is limited to kube-dns, the API server (TCP 6443 on the
  WireGuard address of each k3s server, `apiServer.cidrs`) and TCP 8080 in the
  route namespaces. A new server needs an entry there.
- **Metrics.** Port 9100 serves Prometheus metrics by route and by backend Service,
  on the separate ClusterIP Service `traefik-metrics`. Only pods labelled
  `app.kubernetes.io/name: vmagent` in namespace `observability` may reach it. The
  hosts, routes and Service names in them are not secret.
- **Dashboard and API** are off, and no route can name an internal Traefik service.

## hostPort policy

The ValidatingAdmissionPolicy `edge-host-ports.vilnacrm.io` covers the whole
cluster. A new pod may use a hostPort only for TCP 80 or 443 and only in
namespace `edge`. Kubernetes copies `containerPort` to `hostPort` for pods on
the node network, so those are refused as well when they declare a port. A pod
on the node network that declares no port is not covered; Pod Security is the
control for that.

k3s runs ServiceLB pods in `kube-system` with hostPort. Only those of the edge
Service pass: the DaemonSet controller must create the pod, and it must belong
to a DaemonSet `svclb-traefik-*` with the labels of Service `edge/traefik`.
Labels alone are refused. Someone who can create a DaemonSet in `kube-system`
could still imitate one, but that right already means control of the cluster.

**Exemptions.** A DaemonSet on the node network, such as a log agent with a port, gets an
entry in `hostPortPolicy.exemptions` in the same pull request that adds it. The
node-exporter of the add-on `observability` runs on the pod network and must not get one.

```yaml
hostPortPolicy:
  exemptions:
    - {namespace: example, daemonSet: example-agent, ports: [9200]}
```

The change needs the CODEOWNERS review of `/platform/`. A pod passes only when the
DaemonSet controller creates it for exactly that DaemonSet, in that namespace and
only with those TCP ports. A workload cannot claim this with a label, a name or an
owner reference of its own. Use it only in a namespace where no tenant can create
DaemonSets. Other workload kinds cannot be exempted.

Running pods are not touched, but a pod that breaks the rule cannot be created
again after a restart. List them before the first enable:

```bash
kubectl get pods --all-namespaces -o json | jq -r '.items[]
  | . as $pod
  | (.spec.containers + (.spec.initContainers // []))[].ports[]?
  | select((.hostPort // 0) != 0)
  | "\($pod.metadata.namespace)/\($pod.metadata.name) \(.hostPort) hostNetwork=\($pod.spec.hostNetwork // false)"'
```

Look for ServiceLB pods of other Services (`svclb-*`), node exporters and other
monitoring agents on the node network, and storage or upgrade agents. None is
expected today, but nobody has checked the live clusters. A pod that must stay
needs a reviewed exemption first.

`hostPortPolicy.enabled: false` removes only this policy.

## Enable

This is the only order; the other pages refer to it, and
[Switching on prod](prod-switch-on.md) adds the steps around it: there the public hosts of step 4 come last. Do test first, and prod only
after every check has passed in test. The k3d end-to-end test enables the add-ons in
the same order, through Argo CD.

Before the start, the owner has accepted ADR-52, and no pod breaks the hostPort
policy. **For prod this check is required:** run the command above, and give each pod it
lists an exemption. Without kube credentials only the owner can accept the risk below in writing
instead. Test skips it, because nobody has kube credentials for that cluster.
The risk there is a pod that breaks the policy: it keeps running, but cannot start again
after a restart. Nothing that the platform tree deploys to test sets a hostPort or uses the
node network; only a workload created by hand could.

| Step | Action | Check |
| --- | --- | --- |
| 1 | Set `enabled: true` for `edge` and `holding-page` in `platform/addons/namespaces/values-<env>.yaml` | Application `namespaces` is Synced and Healthy; both namespaces exist |
| 2 | In a second change, set `enabled: true` in `values-<env>.yaml` of the edge **and** of the holding page | Both Applications are Synced and Healthy; `kubectl -n edge get gateway edge` shows `Programmed=True`; the holding-page HTTPRoute reports `Accepted=True` and `ResolvedRefs=True`, or with `parked: true`, as in test and prod, there is no such route while its Deployment and Service run; prod has two Traefik pods on two nodes |
| 3 | From outside, request ports 80 and 443 of each node address | No answer |
| 4 | Open the public hosts on the tunnel: [Cloudflare access](cloudflare-access.md), "Public hosts (S3.10)" | Each host answers 200 over HTTPS with the holding page. No host does any more: the website and the CRM own them, and in a new environment a host answers `404 page not found` until its service is released |
| 5 | In test only, as soon as there are kube credentials: check the client address, see below | The backend sees the real address and no forged one, and the echo backend is deleted |
| 6 | In test, under load from outside: a canary of the website, which changes the weights, and at another time a [restart of Traefik](#restart-traefik) | The number of 404, 502 and 503 answers and of answers from the old version is recorded and accepted. ADR-52 requires this in test before prod |

Step 2 is one change because each side needs the other. The holding page needs the
CRDs of the edge. Traefik loads no route, and the Gateway is not `Programmed`, until
every route namespace has its RoleBinding `edge-traefik`; the holding-page chart
creates its own, the tenancy chart those of the website and the CRM. Argo CD retries a failed
first sync five times within 155 seconds. If an Application still fails, sync it by
hand as shown in [Cloudflare access](cloudflare-access.md). Without kubectl, any new
commit on `main` also starts a new sync, because Argo CD tries each revision again.

If the pods run but the Gateway never gets `Programmed`, read the Traefik log: a
refused list call points to a missing RoleBinding, a timeout to the API server
egress.

**Without kubectl.** Nobody has kube credentials for the live clusters yet
([Cloudflare Access](cloudflare-access.md), "Follow-ups"). `/pulumi <env> preview` covers
only the servers and Cloudflare, and the first-boot report shows Argo CD only at the time
of the installation, so neither shows steps 1 and 2. The first proof is the answer of a
public host after `serve: true` in step 4:

| Answer | Meaning |
| --- | --- |
| 200 with the holding page | The path from Cloudflare to the page works. This is only a part of the check of step 2 |
| 404 with the text `404 page not found` | Traefik runs, but has no route for the host |
| 404 without a text | The connector has no rule: `serve` is not applied yet |
| 502 | The connector does not reach Traefik, or Traefik does not reach the holding page |
| 503 | Traefik has the route, but no pod of the holding page is ready |

In test the [status page](status-page.md) shows the Applications, the Gateway, the
HTTPRoutes, the pods and the events, so look there first. Where it is off or not enough, a
404 of Traefik, a 502 or a 503 needs kube credentials to find the cause. Set
`serve: false` again until then. One exception: in test a host answers
`404 page not found` until the first release of its service runs, the website for the apex
and `www`, the CRM for `app`. That is expected, so leave `serve` on.

After a 200 the kubectl checks of steps 1 and 2 stay **pending** in test: the state of the
Applications, the Gateway and the HTTPRoute. Read them on the status page once it runs, and
before the public hosts of prod are opened. Step 5 needs the credentials in any case. Step 6 does not.

### Restart Traefik

A higher number in `traefik.deployment.podAnnotations` of `values-test.yaml` changes the pod
template, so Argo CD rolls the Deployment as it does for an upgrade. It needs a pull request with
the new chart digest in `platform/versions.yaml`, and no kubectl.

1. **Merge only when no canary of the website or of the CRM runs. Start none until 20 minutes after the start of
   the new Traefik pod,** which the [status page](status-page.md) shows. Do not count from the
   merge, because the sync can be late. The
   analysis accepts no gap in the metrics of Traefik, and no more than one 5xx in 300 requests
   while the stable version has none. A restart in the middle can abort a good release, or pause
   it, and only a newer release ends a pause without kubectl.
   Do not merge while a release of one of them waits for its promotion either, or accept the delay: one bad
   answer that `promote.yml` sees starts its two hours again.
2. Start the measurement from outside before the merge. Argo CD sees the commit within about 3
   minutes:

   ```bash
   make measure-site HOST=vilnacrmtest.com
   ```

3. Wait until the status page shows the new Traefik pod as ready and the old one is gone, and two
   minutes more. Then press Ctrl-C and read the
   [report](service-release.md#measure-from-outside).
4. The start time of the new pod must lie between the first and the last answer of the report.
   Otherwise the measurement missed the restart: raise the number once more and measure again.

The canary part is the [same measurement](service-release.md#measure-from-outside) during the next
release.

This does not measure a restart in the middle of a canary, a Traefik that crashes (test has one
pod, so every host fails until it is back) or the two pods of prod.

### Check the client address

`tests/fixtures/platform/edge/header-echo.yaml` starts a small backend that answers
with the request headers it received, on `https://www.vilnacrmtest.com/edge-echo`.
Only this check and the end-to-end tests use the file; Argo CD does not deploy it.
The image policy refuses its `alpine` pod in test ([Images](admission-policies.md#images)). So
a reviewed change must first add the image to `images.services` in `values-test.yaml` of that
add-on, and a second one removes it after the check.
**Never run it in prod**: its answer shows a visitor all request headers. `<context>`
is the kubectl context of the test cluster. Run all commands in one go, so that the
last one deletes the backend right after the check.

```bash
F=tests/fixtures/platform/edge/header-echo.yaml
kubectl --context <context> apply -f "$F"
kubectl --context <context> -n website-test wait --for=condition=Ready pod/edge-echo
curl -s https://www.vilnacrmtest.com/edge-echo | tr '|' '\n'
curl -s https://www.vilnacrmtest.com/edge-echo -H 'CF-Connecting-IP: 198.51.100.66' \
  -H 'X-Forwarded-For: 198.51.100.66' -H 'X-Real-IP: 198.51.100.66' \
  -H 'Forwarded: for=198.51.100.66' | tr '|' '\n'
kubectl --context <context> delete -f "$F"
```

- First request: `Cf-Connecting-Ip` is your own public address.
- Second request: `198.51.100.66` appears nowhere, or Cloudflare refuses the request.
- Always run the last command, also when a request fails. Everybody can reach the path
  while the backend runs. Then
  `kubectl --context <context> -n website-test get pod,service,httproute edge-echo`
  must find nothing. The pod stops after 30 minutes, but the Service and the route stay.

In prod the gateway needs the address: its limits and those of user-service count by it. Its proof shows no header to a visitor.

### Prove the client address of the gateway

S16.11. `scripts/api_address_probe.py` only reads. It sends one plain request and one for each of seven forged address
headers to `/api/users` of the host `api`, without a login of the service, and then compares the log of the gateway with the
real address. The gateway refuses these requests with 401. It logs every refusal, but only a sample of what it lets through.

```bash
uv run python scripts/api_address_probe.py ask --host api.vilnacrm.com --record api-address.json
```

In test the host asks for a login. A member of the team logs in first, and does this before prod is opened:

```bash
cloudflared access login --quiet https://api.vilnacrmtest.com
```

```bash
CF_ACCESS_TOKEN="$(cloudflared access token -app=https://api.vilnacrmtest.com)" uv run python scripts/api_address_probe.py ask --host api.vilnacrmtest.com --record api-address.json
```

Each request has an id of its own, which begins with `address-probe`. Run it in a private folder outside the repository: only you
can read the record. Wait a minute, open the [log store](edge-and-logs.md#turn-on-the-log-store) from an admin machine and save the lines of
the gateway. Its namespace is `api-gateway`, in test `api-gateway-test`:

```bash
kubectl -n logs port-forward service/victoria-logs 9428
```

```bash
curl -fsS http://127.0.0.1:9428/select/logsql/query --data-urlencode 'query=_time:1h namespace:="api-gateway" "address-probe"' -o gateway-lines.json
```

If more than an hour has passed, write a longer time. Then:

```bash
uv run python scripts/api_address_probe.py check --record api-address.json --log gateway-lines.json
```

- **Only `check` is a proof.** It passes when each request that reached the gateway has an access record with the real
  address in `client_address`, in full or in the short form of the collector, and no line has the forged one. Cloudflare may refuse a forged
  request with 403; that is good too.
- The short form keeps two numbers of an address of IPv4. So it shows that the gateway sees neither the forged address nor one of
  the cluster, but not which computer of that network asked.
- "No line" or "no access record" says nothing about the address. Search again with a longer time, then run `ask` again
  with a new record file. **If there is still no record after 15 minutes, the proof has failed:** in prod [close the host](#close-the-host-api).
- The gateway must repeat the id of the request in `X-Request-Id` and write it with the client address into one line.
  `ask` stops when it does not repeat it.
- The record holds your own public address. Do not commit it, and delete both files after the check.

#### Without the log

Where nobody can read the log, the limit of user-service shows the same: it counts password resets by client address, 5 in an hour. The routes of
user-service must be there. Use networks with different public addresses, for example the office and a phone: two in test, **three in prod**.

**The host decides who gets the token.** In test, log in as above, set `CF_ACCESS_TOKEN` and take `HOST=api.vilnacrmtest.com`. In prod, run
`unset CF_ACCESS_TOKEN` first and take `HOST=api.vilnacrm.com`. In `bash`, on the first network:

```bash
HOST=api.vilnacrmtest.com
# Only the host of test gets the token.
token=""
[ "$HOST" = api.vilnacrmtest.com ] && token="cf-access-token: ${CF_ACCESS_TOKEN}"
reset() {
  curl -4 -s -o /dev/null -w '%{http_code}\n' "https://${HOST}/api/reset-password" -H 'Content-Type: application/json' "$@" \
    -H @<(printf '%s\n' "$token") -d "{\"email\":\"probe-$(openssl rand -hex 8)@example.com\"}"
}
for i in 1 2 3 4 5 6; do reset; done
for name in CF-Connecting-IP CF_Connecting_IP True-Client-IP X-Forwarded-For X-Real-IP X_Real_IP; do reset -H "$name: 198.51.100.66"; done
reset -H 'Forwarded: for=198.51.100.66'
```

Then at once on the other networks, with the same `HOST`, `token` and `reset() {…}`:

- Test: one `reset` on the second network.
- Prod: the loop of six on the second network, then one `reset` on the third. Prod has two Traefik pods and two `cloudflared` pods. If the gateway
  counted by the address of a pod, two networks could pass by luck, one on each pod. After two used limits, the third could not.

- **It passes** when the first network gets 204 five times and then 429, each of the seven forged headers gets 429, or 403 from Cloudflare, and
  the last network gets 204. In prod the second network must also get 204 five times and then 429.
- A forged header with 204 means that a client can choose its address. 429 at the first request of another network means that clients share one.
  **In both cases the proof has failed:** in prod [close the host](#close-the-host-api).
- Any other answer proves nothing. Fewer than five times 204 means that somebody asked from this address before: wait an hour, or use another network.
- Finish within 10 minutes, because one request comes back every 12. Each request needs its own e-mail, as above: a second limit counts by e-mail.
- No mail goes out, because no account has such a random e-mail. Nobody behind the first address can reset a password until the limit is free again.
- It shows that networks are told apart and that no header changes the address. It does not show which address the gateway writes into its log.

### The host api

The edge has the listener `api`, and only `api-gateway-test`, in prod `api-gateway`, may attach a route.
`platform/addons/edge/tests/values/api-host.yaml` holds the same lines for the check of the edge.
The name resolves only after [Cloudflare](cloudflare-access.md#the-host-api) has it. Both stack files list it.

**Traefik loads no route at all, of any host, until it can read every namespace in its list.** So for each environment:

1. The namespace of the gateway and its RoleBinding `edge-traefik` exist first. The tenant `api-gateway` renders both in every
   cluster. Its Application `tenancy-api-gateway` must be Synced and Healthy there; in test the
   [status page](status-page.md) shows it.
2. **No canary runs, and none starts until 20 minutes after the new pod.** The change restarts Traefik once. Follow
   [Restart Traefik](#restart-traefik), with its measurement from outside.
3. Prod gets the listener only after test has worked.
4. After the restart every host that worked before still answers. If one does not, revert the change: the Gateway loses
   the listener and Traefik the namespace.

Between this and the first route of the gateway, the host answers 404. Nothing outside can ask for it before Cloudflare has the name.

### Close the host api

This is the way back after the name is public. The owner [accepted it](../specs/issue-356-api-gateway-launch/coraza.md#conditions) on 2026-12-30,
in place of taking away the route. The host answers 404, the gateway keeps running, and the record stays. The route itself cannot go: the
chart of the gateway always renders it, and Argo CD puts a deleted one back. So the edge stops admitting it, with one pull request:

1. In `values-prod.yaml` of the edge, for test in `values-test.yaml`, take out what the listener `api` needs. The chart refuses a part of it:
   - `gateway.listeners.api`, and the namespace of the gateway in `gateway.loadNamespaces` and in
     `traefik.providers.kubernetesGateway.namespaces`;
   - `http.middlewares` of `traefik.ports.load`, and the middleware `drop-client-address`.
2. Change the tests that expect the listener: those in `platform/addons/edge/tests` and
   `test_check_renders_both_environments_enabled`. Then write the new digest of the chart into `platform/versions.yaml`.
3. Merge. **Traefik restarts once, for all hosts**, so the website and the CRM are touched for a moment. Follow
   [Restart Traefik](#restart-traefik), but do not wait for a canary when the host must close now: a canary may then abort.
4. From outside, `https://api.vilnacrm.com/version.json` answers 404. In test only a request with a login sees that.

Until the listener is back, release no version of the gateway: its canary has no load.

**It takes as long as a pull request takes.** So before the host opens in prod, this pull request is ready, green and approved, and
stays open until the client address is proven. Only `serve: false` ([Cloudflare](cloudflare-access.md#public-hosts-s310)) is there without a prepared
change, and it takes the website and the CRM offline too.

It renders, and the check of the edge accepts it. It has not been tried on a cluster; test comes first
([condition 3](../specs/issue-356-api-gateway-launch/coraza.md#conditions)).

### Withdraw

To withdraw the edge, first take the hosts off the tunnel, then set
`enabled: false`. Argo CD does not empty an Application by itself, so sync it
once with prune, as described for the connector in
[Cloudflare access](cloudflare-access.md). The Gateway API objects stay on
purpose, and the Application shows OutOfSync because of them.

That sync needs kubectl. Without it only the first part works: `serve: false` takes the
hosts off the tunnel, and every host answers 404 again. The Traefik and holding page
pods and the hostPort policy stay in the cluster, also after `enabled: false`.

## Gateway API CRDs

The add-on owns the CRDs of the cluster.
`vendor/gateway-api-v1.7.0-standard-install.yaml.txt` is the unchanged v1.7.0
release asset. Its URL and sha256 are in `gatewayApi` of `values.yaml`; a unit
test and every enabled render compare the file with that sha256. The name ends in
`.txt` because yamllint rejects the upstream indentation, and a reformatted file
would no longer match the published checksum. The secret scanners still read it. Argo
CD applies it in wave -3, before Traefik, and never prunes or deletes it,
because deleting a CRD deletes every Gateway and HTTPRoute. No other add-on may
ship Gateway API CRDs. When the add-on is on, Argo CD also installs the
`traefik.io` and `hub.traefik.io` CRDs of the Traefik chart; nothing uses them.

To upgrade:

1. Read which Gateway API version the pinned Traefik release supports, and the
   upgrade notes of every Gateway API version in between.
2. Fetch the asset and compare both checksums, which must be equal. A reviewer
   runs the same command and finds no difference with `git diff`:

   ```bash
   V=v1.7.0
   F=platform/addons/edge/vendor/gateway-api-$V-standard-install.yaml.txt
   curl -fsSL --proto '=https' -o "$F" \
     "https://github.com/kubernetes-sigs/gateway-api/releases/download/$V/standard-install.yaml"
   sha256sum "$F"
   gh api "repos/kubernetes-sigs/gateway-api/releases/tags/$V" \
     --jq '.assets[] | select(.name == "standard-install.yaml") | .digest'
   ```

3. Remove the old file, update `gatewayApi` in `values.yaml` and the version in
   the chart tests, and compute the chart digest again.
4. Let the k3d end-to-end test pass. `main` reaches both clusters at the same
   time, so that test is the only rehearsal once prod is on.

The bundle contains the policy `safe-upgrades.gateway.networking.k8s.io`, which
refuses CRDs older than v1.7.0 and experimental ones. A downgrade therefore
needs that policy removed by hand first.

## Upgrade and roll back Traefik

1. Read the release notes and the migration guide of every version in between, for
   Traefik and for its chart. Check that the release supports the installed Gateway
   API version; upgrade the CRDs first when it needs a newer one.
2. Update the pins of `edge` in `platform/versions.yaml`. Both releases must be 14
   days old; delete the entry of `edge` in `age_waivers` if it is still there
   ([platform versions](platform-versions.md#age-waivers)). Take the image digest from
   `ghcr.io/traefik/traefik` and compare it with Docker Hub.
3. Run `uv run python scripts/platform_tree.py vendor --addon edge`. It replaces the
   archive in `charts/` and the versions. Compare the chart templates with the same
   tag of `traefik/traefik-helm-chart`. Set `appVersion` in `Chart.yaml` and the
   printed digest in the pin.
4. Check again what the notes in this page say about this release: the Secret watch,
   the `Forwarded` header and the header aliases.
5. Let the k3d end-to-end test pass, and read the rendered difference of both
   environments in the pull request.
6. `main` reaches both clusters at the same time. To let test go first, set
   `enabled: false` for prod only while prod does not serve users. After that, merge
   when somebody can watch both: `kubectl -n edge rollout status deployment/traefik`,
   the Gateway stays `Programmed`, and every public host answers.

To roll back, revert the pull request. Argo CD then restores the old Deployment. With
two replicas, `maxUnavailable: 0` and the PodDisruptionBudget, the old pods serve until
the new ones are ready, in both directions. The Gateway API CRDs do not go back with
it; an older Traefik works with newer CRDs of the same major version, but check the
release notes. `kubectl rollout undo` does not last, because Argo CD restores the
state of `main`.

## Limits

- **A restarted Traefik can answer 404 or 503 for a moment.** Its readiness check
  `/ping` answers before the routes are loaded. The first check waits 10 seconds,
  which makes this less likely and does not rule it out. Step 6 above measures it.
- **No backend may trust a client-address header yet.** The owner accepted
  `CF-Connecting-IP` instead of the header that S3.1 asked for, with the four conditions
  of [Client address](#client-address). The [proof from outside](#prove-the-client-address-of-the-gateway) is still open.
- **`CF-Connecting-IP` is worth as much as the namespace `cloudflared`.** A pod there with the label of the connector can
  write any address.
- The [HTTPS listeners](#https-to-the-origin) are off. The website does not need them:
  Cloudflare ends the TLS connection, redirects HTTP to HTTPS
  ([Cloudflare edge TLS](cloudflare-edge-tls.md)), and the connector reaches Traefik inside
  the cluster.
- Not proven before the first enable: the API server egress on the WireGuard
  network, and two proxies on two real nodes.
