# Holding page

`platform/addons/holding-page` (issue 772, story S39.12) serves one static page
on the apex, `www` and `app` hosts of an environment's zone until the website
(or crm for `app`) takes the host over. It is a plain local chart, like
`cloudflared`. It is on and parked in test and in prod: its pods run, and no host leads to it.

The page says, in English and Ukrainian, that VilnaCRM is being prepared and
will be available here soon. It has no script, tracker, external asset,
contact data, date or other claim. The server sends `noindex`, `Cache-Control:
no-store` (so neither a browser nor Cloudflare keeps the page past the
switch), `nosniff`, a restrictive CSP, `X-Frame-Options: DENY` and
`Referrer-Policy: no-referrer`. It sends no HSTS: HTTPS policy belongs to the
Cloudflare settings of S36.9, and a `preload` header on a placeholder is hard
to undo.

## What it renders

| Object | Notes |
| --- | --- |
| ConfigMap `holding-page` | `index.html` and `static-web-server.toml` (from `files/`). The pod restarts on a content change (checksum annotation). |
| Deployment | `ghcr.io/static-web-server/static-web-server:2.44.3@sha256:ccf2d666...f5717`. Non-root 65532, read-only root, all capabilities dropped, `RuntimeDefault` seccomp, no service account token, 10m / 16Mi requests, 64Mi limit. Test: 1 replica. Prod: 2 replicas with required anti-affinity on `kubernetes.io/hostname`. |
| PodDisruptionBudget | Prod only, `minAvailable: 1`. |
| Service | ClusterIP, port 80 to the container port 8080. |
| HTTPRoute | Explicit `hostnames`, `PathPrefix /`, attached to the edge Gateway. |
| RoleBinding `edge-traefik` | Lets Traefik read this namespace through the ClusterRole `edgeRole`, which the edge add-on creates ([edge](edge.md), "Access of Traefik"). |
| NetworkPolicy | Ingress only from the pods labelled `edgePodLabels` in namespace `gateway.namespace`, port 8080. No egress. |

The image digest was resolved at `ghcr.io` for tag `2.44.3` on 2026-12-22. The
website (PR 577) pins 2.44.4, released 2026-12-15; the platform-versions rule
PV007 requires 14 days between release and adoption, so 2.44.4 can be adopted
from 2026-12-29 (a bump needs a new digest and dates).

Manual check on 2026-12-22 (not part of CI, no log kept beyond this): the
chart's `files/static-web-server.toml` and `files/index.html` were mounted
into the pinned image run with `--read-only --user 65532:65532 --cap-drop ALL
--security-opt no-new-privileges:true` on a local Docker host. `GET /` gave
`200` with `cache-control: no-store`, `x-robots-tag: noindex, nofollow` and the
CSP; `GET /health` gave `200`. The image was run the same way for 2.44.4. That
check used regular files and missed a fault: with the symlinks of a real
ConfigMap mount, `GET /` gave `403` while `/health` stayed `200`. The page is
therefore mounted as one file with `subPath`, and the readiness probe requests
`/`. Repeated the same day with that layout, and with the server configuration
behind ConfigMap symlinks: `/` gave `200`. This does not replace the cluster
check under "Enable".

## Values that must match the edge (S3.1)

| Value | Default | Must equal |
| --- | --- | --- |
| `gateway.name` | `edge` | Name of the Gateway that S3.1 creates. |
| `gateway.namespace` | `edge` | Namespace of that Gateway. Also the namespace the NetworkPolicy trusts. |
| `gateway.sectionName` | empty | Listener name of the plain-HTTP listener behind the tunnel, or empty to attach to every listener that admits the route. |
| `edgePodLabels` | `app.kubernetes.io/name: traefik` | Labels of the Traefik pods (the harness uses `app.kubernetes.io/name=traefik`, `app.kubernetes.io/instance=traefik-edge`). |
| container port 8080 | fixed | The Traefik pods connect to the pod port, not the Service port. |

The Gateway's `allowedRoutes` must also admit the `holding-page` namespace
(the k3d harness admits namespaces by label). The [edge add-on](edge.md) uses
exactly these names and admits `holding-page` on all three hosts.

## Namespace

The add-on's directory name is its namespace (`holding-page`). The add-on
`namespaces` creates it with the Pod Security profile `restricted` (see
[Namespaces of the add-ons](platform-tree.md#namespaces-of-the-add-ons)). Its entry
is on in test and in prod. For another environment set `namespaces.holding-page.enabled: true` in
`platform/addons/namespaces/values-<env>.yaml` before the page.

## Enable

Enable it together with the edge, in the order of [edge](edge.md), "Enable". The two
need each other: the page needs the Gateway API CRDs of the edge, and Traefik loads
no route until the RoleBinding of the page exists. So the Gateway cannot be
`Programmed` before the page is enabled.

The holding page comes before the public hosts: enable it while the tunnel
still answers 404, then open the hosts as described in "Public hosts (S3.10)"
of [cloudflare-access.md](cloudflare-access.md), whose step 2 needs this route.

Check after sync, before opening the hosts: the `holding-page` Application is
Healthy and the HTTPRoute is `Accepted` and `ResolvedRefs`. After the hosts are
open, each host that the page lists answers 200 with this page through the tunnel.
In test and in prod it lists none any more: the apex and `www` belong to the website and `app` to the CRM
([When no host is left for the page](#when-no-host-is-left-for-the-page)). Record
the result in [time to first serve](time-to-first-serve.md). In prod the hosts open only
after the website runs ([Website launch](website-launch.md)).

## Hand over to the website

Gateway API breaks a tie between two routes with the same host and path in
favour of the older route, so the holding route keeps a host while it lists it.
The website route (S19.5) therefore cannot take a host by merely existing. The
order below leaves no gap, under these conditions:

- The website route matches only `PathPrefix /` for the host. A more specific
  match (a longer prefix, an exact path, a header or method match) wins at once,
  while the holding route still lists the host, and would serve part of the
  site early.
- The holding HTTPRoute stays older than the website route and is never
  deleted and recreated while the hand-over is open. A recreated holding route
  is the newer one and would lose the tie, so a rollback (step 4) would not
  bring the holding page back.
- Traefik's tie-break for two equal routes (oldest wins, as the Gateway API
  specification says) is not proven by this change. Prove it on a cluster before
  relying on step 1.

**Test skipped these steps.** Nobody could reach its hosts yet, so the apex and `www` left the
holding page before the first release of the website. Until that release runs, both answer
`404 page not found`. To go back, list the two hosts in `hostnames` of `values-test.yaml` again.
Do not revert the change: that would also undo `Deny` and `deploy.test`. Test does not show how
Traefik breaks the tie.

**Prod does steps 1 and 3 in one change,** because no public host leads to the cluster yet. The
proof of step 2 is the first serve on `www` ([Website launch](website-launch.md), step 18).

Steps:

1. Merge the website route for apex and `www` while the holding route still
   lists them. It is accepted but shadowed, so nothing changes for users.
2. Prove the website Rollout is healthy, and its route is `Accepted=True` and
   `ResolvedRefs=True` for the parent Gateway `edge` (probe the website Service
   directly too; S19.6 asset check). An accepted route can still have a broken
   backend reference.
3. In one reviewed change (the S19.6 promotion), remove the apex and `www`
   hosts from `hostnames` in the holding values of that environment. The route
   updates in place, the website route is the only match from that sync on,
   and there is no moment without a route. `app` stayed on the holding page until
   crm took it over on 2026-12-25 ([CRM launch](crm-launch.md)).
4. Rollback is a new commit that lists the two hosts again (under the conditions
   above). Do not revert a change that also holds `deploy.<env>: true`: without it no
   release and no rollback reaches the environment.

Test and prod are separate clusters with their own Argo CD, tunnel and zone, so
each is handed over by its own change to its own `values-<env>.yaml`.

Where to prove it: the k3d e2e of `make test-platform-cluster CLUSTER=k3d`
(`scripts/platform_tree.py e2e`) is the right place, because it already
installs the platform on a disposable cluster. It would additionally need
Traefik and the Gateway API CRDs, which the k3d edge harness
(`tests/k3d/edge-spike`) has. A cheap case there: two HTTPRoutes for one host
(holding created first), check the holding page answers, remove the host from
the holding route, check the other backend answers, restore it, check the
holding page answers again. This is not built here; it needs the S3.1 edge.

### When no host is left for the page

After the website has the apex and `www`, the page has only `app`. After the hand-over of `app` to
the CRM ([CRM launch](crm-launch.md)) it has none. Then set `hostnames: []` and `parked: true` in
`values-<env>.yaml`. The pods stay, and Argo CD removes the route, because the Application keeps its
other objects. Test and prod are in this state.

To give a host back, one new commit sets `parked: false`, lists the host, **and** takes the namespace of
the service out of the listener of that host in the edge values. The new route of the page is younger than
the route of the service, so without the second change it would lose the tie.

Both changes also need the check of `app` on the [uptime page](uptime-page.md#what-it-shows), in the same
pull request. A unit test compares it with `hostnames`.

## Remove the add-on

Emptying the host list fails the render, `enabled: false` renders nothing but
Argo CD's automated prune does not empty an Application's whole live set
(`allowEmpty` is unset), and deleting the add-on directory leaves the
resources in place (`preserveResourcesOnDeletion: true`). So the route stays
live unless the steps below are followed, in order, per environment:

1. Set `enabled: false` in `platform/addons/holding-page/values-<env>.yaml`
   (reviewed change) and let it reach `main`.
2. Start a manual sync with prune. Argo CD runs in core mode, with no UI or API
   server, so patch the Application with an explicit context:

   ```bash
   kubectl --context <cluster-context> -n argocd patch application holding-page \
     --type merge \
     -p '{"operation":{"sync":{"prune":true,"syncOptions":["ServerSideApply=true"]}}}'
   ```

   The "Withdraw" section of [cloudflare-access.md](cloudflare-access.md) uses
   the same manual sync with prune for `cloudflared`, and shows how to read the
   result of the sync.
3. Verify: `kubectl --context <cluster-context> -n holding-page get all,httproute,networkpolicy,configmap,pdb`
   shows no object of the add-on (`kube-root-ca.crt` is created by Kubernetes
   and stays), and the hosts no longer answer with the
   holding page.
4. Only after steps 1 to 3 are verified in both test and prod, delete the
   shared directory `platform/addons/holding-page/` and its project and pin in a
   later change.
