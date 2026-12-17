# k3d edge harness (S26.1, issue #623)

This harness answers whether agentgateway can be the edge for the website on
the Contabo k3s cluster. It creates one ephemeral k3d cluster, runs criteria
H1 to H13 from `specs/issue-623-edge-harness/prd.md`, deletes the cluster and
writes `report.json` and `report.md`. It uses no cloud account, no AWS
variable and no secret.

## Commands

```bash
uv run python scripts/k8s_edge_spike.py render                 # validate pins, render every manifest
uv run python scripts/k8s_edge_spike.py render --output-dir /tmp/edge-render
uv run python scripts/k8s_edge_spike.py run [--replace] [--keep-cluster] \
    [--report-dir .artifacts/edge-spike] [--commit-sha <sha>]
uv run python scripts/k8s_edge_spike.py report --report-dir .artifacts/edge-spike
```

`run` needs Docker and `git`, plus `k3d`, `kubectl` and `helm` on `PATH`. It runs on the
host, not in Compose, because it needs the host Docker socket. Run it only
when no other k3d or E2E run is active on the machine. The cluster has one
server node and fits the 4-core budget.

`report` recomputes the edge verdict from a saved `report.json` and rewrites
`report.md`.

Exit codes: `0` when the harness itself worked (H1 PASS), whatever the edge
verdict; `1` when the harness failed (setup error or unclean teardown); `2`
for a pin or usage error, and for a kubectl/helm version that differs from
the pin when `EDGE_SPIKE_STRICT_TOOLS=1` (CI); `128+signal` after SIGTERM or
SIGINT. The edge
verdict is in the report and in the last line printed.

## Safety

- The cluster name is fixed to `edge-spike`. If a cluster with that name
  already exists, the run fails unless `--replace` is given. Other k3d
  clusters are never touched: the runner refuses any `k3d` argv that names
  another cluster.
- `k3d cluster create` runs with `--kubeconfig-update-default=false
  --kubeconfig-switch-context=false` and `--api-port 127.0.0.1:random`, so the
  API server listens on localhost only, on a free port k3d picks. The
  kubeconfig goes to a private temp file (mode 0600). `k3d cluster delete` and
  `k3d kubeconfig get` must be exactly `... edge-spike`; `create` refuses
  `--all` and any other `--kubeconfig-*` flag.
- Every `kubectl` argv must start with `--kubeconfig <that file> --context
  k3d-edge-spike` (helm: `--kube-context`), and no later argument may override
  the kubeconfig, context, server, cluster, user, token or impersonation
  (`--as`, `--as-group`, ...), also in the `--flag=value` form. Arguments
  after `--` of `kubectl exec` belong to the probe command.
- Only the binaries `k3d`, `kubectl` and `helm` may run, never through a
  shell. The child environment is an allowlist (`PATH`, `HOME`, `TMPDIR`,
  `LANG`, `LC_*`, `XDG_*`, `DOCKER_HOST`, `DOCKER_CONFIG`) plus the pinned
  `KUBECONFIG`; `AWS_*` and tokens never reach a child. The CLI runs
  `git rev-parse HEAD` and `git status --porcelain` (no shell) for the report
  metadata only.
- SIGTERM and SIGINT raise an exception, so the `finally` block deletes the
  cluster. The run owns the cluster before `k3d cluster create` starts, so an
  interrupted or failed create is cleaned up too; when the delete fails and
  k3d lists no `edge-spike` cluster, the teardown counts as clean. Both
  signals are ignored while the teardown and the report writing run. Only a
  cluster that this run created is deleted.
- TLS certificates and keys are throw-away. They are generated in memory at
  run time and applied through kubectl stdin. They are never committed,
  written to the report or logged. The report keeps only fingerprints.

## Pins (`versions.json`)

All pins are in `versions.json`. S4.1 files (`platform/`,
`scripts/platform_versions.py`, `renovate.json`) are untouched. A missing or
`null` pin fails closed and the error names the key.

| Component | Pin | Integrity |
| --- | --- | --- |
| k3d | v5.9.0, `k3d-linux-amd64` | version and sha256 of the binary on `PATH` (GitHub release asset digest) |
| kubectl | v1.32.13, `bin/linux/amd64/kubectl` | sha256 from `dl.k8s.io`; CI installs and verifies it; the run compares the client version (finding locally, exit 2 in CI) |
| helm | v4.3.3, `helm-v4.3.3-linux-amd64.tar.gz` | sha256 of the tarball from `get.helm.sh`; same version check as kubectl |
| k3s image | `rancher/k3s:v1.32.5-k3s1` | passed to k3d as `tag@<cluster.k3s_image_index_digest>`, so Docker pulls it by digest |
| Gateway API | v1.7.0 `standard-install.yaml` (TLSRoute v1 is in the standard channel) | sha256 checked before `kubectl apply` |
| agentgateway | v1.8.1 charts `agentgateway-crds` and `agentgateway` | sha256 of the pulled chart archive, which is the OCI chart layer digest |
| Argo Rollouts | v1.11.0 `install.yaml` | sha256 checked before apply |
| Gateway API plugin | v0.18.0 `gatewayapi-plugin-linux-amd64` | sha256 in the `argo-rollouts-config` ConfigMap; the controller verifies it on download |
| images | curl 8.24.0, whoami v1.12.0, nginx-unprivileged 1.31.7-alpine | `tag@sha256:<digest>` (required by the pin check); the digests are the repo digests the first live run resolved; the run records the image IDs |
| agentgateway and Argo Rollouts images | from the pinned charts and `install.yaml` | pinned by tag inside the verified chart/manifest only; the run records the resolved image IDs |

The sha256 values come from read-only release metadata: GitHub release asset
digests, the published `kubectl.sha256` and `helm-*.tar.gz.sha256sum` files
and the anonymous OCI manifest of `cr.agentgateway.dev`. kubectl v1.38 is
outside the documented one-minor skew to the k3s v1.32 server; the harness
only uses long-stable verbs, and the report records the client version. To set
`gateway_api.channel` to `experimental`, use the separately pinned
experimental URL and sha256.

## Echo backend choice

The harness needs a backend that reports the headers it received and a
version. No custom image can be built in CI here, so the echo backend is the
public `traefik/whoami` image. Its `GET /api` returns JSON with every request
header (`headers`) and its `name` (`WHOAMI_NAME`). The helper reads `name` as
the version: `v1` is stable, `v2` is the canary, `v3` is the abort case. The
same image serves the TLS passthrough backend with `--cert`/`--key`, and the
`other-control` service in the attacker namespace. The website stand-in is
`nginx-unprivileged` with a read-only root, content and server config from
ConfigMaps, and an `emptyDir` on `/tmp` for runtime files.

## Phases and criteria

The phases run in this order, because later phases change the cluster:

1. H1: preflight, cluster, installs, base manifests.
2. H6: website path (apex, www, hashed asset, missing asset, unknown host,
   Host with a port, HEAD). The `website-hijack` HTTPRoute in `other` must
   not be Accepted and must take no traffic.
3. H3 and H4: header cases from the `cloudflared` stand-in.
4. H5a: three probes. Before the policy, `other` reaches the edge. After the
   policy, `other` still reaches its own control Service, and `other` to the
   edge is blocked. The k3s NetworkPolicy controller state is recorded.
5. H13: the backend NetworkPolicy admits only the `edge` namespace.
6. H5b: the edge NetworkPolicy is removed and `other` sends a forged
   `CF-Connecting-IP`.
7. H2: apps Rollout 25/50/100 with `pause: {}`, 200 requests per pause,
   full promotion, then an abort at 50.
8. H6: website Rollout weight shift with the same plugin.
9. H11: rolling restart of the proxy during a request loop.
10. H12: certificate rotation, then a malformed Secret.
11. H7c: TLSRoute passthrough by SNI.
12. H7a and H7b: the PROXY v2 switch (`manifests/switches/proxy-protocol.yaml`)
    and the CRD check for an upstream PROXY field.
13. H9 and H10: Gateway parameters switch between ClusterIP, LoadBalancer,
    hostPort (one replica) and ServiceLB `externalTrafficPolicy: Local`. Each
    switch waits for the Gateway, the proxy rollout, no Pending proxy pods and
    the ServiceLB pods (ready, or gone); H10 switches go back to ClusterIP
    first. The Service type, traffic policy and ServiceLB state go into the
    evidence.

A phase that errors marks its criteria `INCONCLUSIVE` and the run continues.
The edge verdict looks only at blocking criteria (H2, H3, H4, H5a, H6, H9),
with the precedence `fail` > `inconclusive` > `pass`.

## Unverified behaviour (tune in the live run, H-5)

The following behaviour comes from the API reference only. The live run is
expected to confirm it or change the manifests, and to record any change as a
finding:

- **Client-address policy** (`manifests/40-policy.yaml`). The field names
  (`spec.traffic.transformation.conditional[].condition/policy.request.set/remove`)
  were checked against the agentgateway v1alpha1 API reference on
  2026-12-17. Set/remove ordering, duplicate-header handling and whether the
  proxy appends the peer to `X-Forwarded-For` are not documented. To try the
  alternative, set `agentgateway.policy_variant` in `versions.json` to
  `two-phase`, which loads `manifests/variants/40-policy-two-phase.yaml`. To
  add a variant, add `manifests/variants/40-policy-<name>.yaml`.
- **Generated Service and Deployment labels**: the label
  `gateway.networking.k8s.io/gateway-name=edge` is assumed, and so is the
  proxy container name `agentgateway` in the hostPort overlay
  (`80-gateway-params.yaml`). ServiceLB pods are found in `kube-system` by
  the k3s label `svccontroller.k3s.cattle.io/svcnamespace=edge`.
- **Plugin state RBAC**: the plugin's ConfigMap permissions are a Role and
  RoleBinding in `apps` and `website` only; HTTPRoute access stays in the
  ClusterRole.
- **PROXY v2**: the probe sends a binary v2 header with busybox
  `(printf ...; sleep 3) | nc -w 5` from the curl image (stdin stays open so
  `nc` waits for the answer); the evidence keeps the first 200 bytes. The backend sees the PROXY source only through the CEL
  expression `source.address`, which is set on the apps route by the switch
  manifest.
- **whoami JSON** field names (`name`, `headers`).
- The k3s NetworkPolicy controller may drop or reject blocked traffic. A
  timeout and a refused connection both count as blocked, and the report
  shows which one happened.
- Tuning knobs are in `versions.json` under `probe` (request counts,
  timeouts).

## Limits

- `cloudflared` is a stand-in pod, not the real tunnel. It cannot prove that
  Cloudflare overwrites a client-sent `CF-Connecting-IP`; that is deferred to
  S3.1 and S16.11.
- There is one node, so proxy spread across nodes is reported as not tested.
- linux/amd64 only. SSE, rate limits, arm64 and conformance are S26.2.
