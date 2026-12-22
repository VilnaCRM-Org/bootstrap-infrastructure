# Holding page

`platform/addons/holding-page` (issue 772, story S39.12) serves one static page
on the apex, `www` and `app` hosts of an environment's zone until the website
(and later crm for `app`) takes the host over. It is a plain local chart, like
`cloudflared`, and is disabled in every environment.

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
| NetworkPolicy | Ingress only from the pods labelled `edgePodLabels` in namespace `gateway.namespace`, port 8080. No egress. |

The image digest was resolved at `ghcr.io` for tag `2.44.3` on 2026-12-22. The
website (PR 577) pins 2.44.4, released 2026-12-15; the platform-versions rule
PV007 requires 14 days between release and adoption, so 2.44.4 can be adopted
from 2026-12-29 (a bump needs a new digest and dates). The configuration was run against that image
read-only as 65532 with all capabilities dropped: `/` answers 200 with the
headers above, `/health` answers 200.

## Values that must match the edge (S3.1)

| Value | Default | Must equal |
| --- | --- | --- |
| `gateway.name` | `edge` | Name of the Gateway that S3.1 creates. |
| `gateway.namespace` | `edge` | Namespace of that Gateway. Also the namespace the NetworkPolicy trusts. |
| `gateway.sectionName` | empty | Listener name of the plain-HTTP listener behind the tunnel, or empty to attach to every listener that admits the route. |
| `edgePodLabels` | `app.kubernetes.io/name: traefik` | Labels of the Traefik pods (the harness uses `app.kubernetes.io/name=traefik`, `app.kubernetes.io/instance=traefik-edge`). |
| container port 8080 | fixed | The Traefik pods connect to the pod port, not the Service port. |

The Gateway's `allowedRoutes` must also admit the `holding-page` namespace
(the k3d harness admits namespaces by label). The names above are the harness
values; S3.1 was not merged when this was written, so confirm them against its
merged chart.

## Namespace

The add-on's directory name is its namespace (`holding-page`), as the add-on
ApplicationSet and project require. Neither creates it: the shared template
has no `CreateNamespace` sync option, and an add-on project may not manage
`Namespace`. `cloudflared` gets its namespace from first boot. The per-add-on
namespace mechanism of S4.3 (branch `feat/421-core-addons`) had no commit when
this was written, so this add-on builds none. It needs `holding-page` to exist
(created by that mechanism, or by one reviewed manual `kubectl create
namespace`) before it is enabled.

## Enable

Test, in one reviewed change that sets `enabled: true` in
`platform/addons/holding-page/values-test.yaml`, only when all hold:

1. The Gateway API CRDs (`Gateway`, `HTTPRoute`) exist on the test cluster.
2. The edge Gateway of S3.1 is merged, synced and `Programmed`, and its name,
   namespace, listener and Traefik pod labels equal the values above.
3. The namespace `holding-page` exists and the Gateway admits it.
4. The Cloudflare records of S3.7 for the test twins point at the tunnel, and
   the tunnel routes the hosts to the edge Service.

Check after sync: the `holding-page` Application is Healthy, the HTTPRoute is
`Accepted` and `ResolvedRefs`, and `https://vilnacrmtest.com/` and
`https://www.vilnacrmtest.com/` answer 200 through the tunnel. Record the
result in [time to first serve](time-to-first-serve.md). Prod is enabled by a
later change after test is proven; it needs the same four conditions on the
prod cluster.

## Hand over to the website

Gateway API breaks a tie between two routes with the same host and path in
favour of the older route, so the holding route keeps a host while it lists it.
The website route (S19.5) therefore cannot take a host by merely existing, and
the order below leaves no gap:

1. Merge the website route for apex and `www` while the holding route still
   lists them. It is accepted but shadowed, so nothing changes for users.
2. Prove the website Rollout is healthy and its route is `Accepted` (probe the
   website Service directly; S19.6 asset check).
3. In one reviewed change (the S19.6 promotion), remove the apex and `www`
   hosts from `hostnames` in the holding values of that environment. The route
   updates in place, the website route is the only match from that sync on,
   and there is no moment without a route. `app` stays on the holding page until
   crm (P4).
4. Rollback is a Git revert of that change, which lists the hosts again.

Test first, then prod. When no host is left, remove the add-on directory and
its pin in a later change.
