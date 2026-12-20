# k3d edge harness (S26.1, issue #623)

This harness answers whether Traefik can be the edge for the website on
the Contabo k3s cluster. It creates one ephemeral k3d cluster, runs criteria
H1 to H13 from `specs/issue-623-edge-harness-traefik/prd.md`, deletes the
cluster and writes `report.json` and `report.md`. It uses no cloud account,
no AWS variable and no secret. The first harness iteration evaluated
agentgateway instead; that bundle and its evidence stay unchanged under
`specs/issue-623-edge-harness/`.

## Commands

```bash
uv run python scripts/k8s_edge_spike.py render                 # validate pins, render every manifest and values file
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
`report.md`. It refuses while `report.incomplete` exists next to that
`report.json` (see "Report writing" below).

Exit codes: `0` when the harness itself worked (H1 PASS), whatever the edge
verdict; `1` when the harness failed (setup error or unclean teardown); `2`
for a pin or usage error, for a `report.incomplete` marker still present, and
for a kubectl/helm version that differs from the pin when
`EDGE_SPIKE_STRICT_TOOLS=1` (CI); `128+signal` after SIGTERM or SIGINT. The edge
verdict is in the report and in the last line printed.

## Report writing

`write_report` writes `report.json` and `report.md` to temporary files in the
report directory, then creates a `report.incomplete` marker, then replaces
each final file from its temporary one in turn with `os.replace`, and only
then removes the marker. A run interrupted between the two replacements (a
crash, SIGKILL, or a disk failure) leaves the marker behind: it is a warning
that `report.json` and `report.md` may not be a consistent pair from the same
write. `report` (`rerender`) checks for the marker first and refuses with a
clear error instead of recomputing a verdict from a possibly-inconsistent
file; the CLI exits 2. The marker is removed only when both files were
replaced successfully, so a clean report directory never carries it.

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
  after `--` of `kubectl exec` belong to the probe command. `helm pull` takes
  only long, non-override flags (`--repo`, `--version`, `--destination`);
  `helm repo` is not an allowed subcommand, so the user's Helm repository
  configuration is never written.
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
| Traefik | v3.8.3 image, chart `traefik` 43.3.1 from `https://traefik.github.io/charts` | sha256 of the pulled chart archive (`helm pull --repo`, no `helm repo add`); the pod image ID is checked against the pinned index digest |
| Argo Rollouts | v1.11.0 `install.yaml` | sha256 checked before apply |
| Gateway API plugin | v0.18.0 `gatewayapi-plugin-linux-amd64` | sha256 in the `argo-rollouts-config` ConfigMap; the controller verifies it on download |
| images | curl 8.24.0, whoami v1.12.0, nginx-unprivileged 1.31.7-alpine | `tag@sha256:<digest>` (required by the pin check); the digests are the repo digests the first live run resolved; the run records the image IDs |
| Traefik and Argo Rollouts images | from the pinned chart and `install.yaml` | pinned by tag inside the verified chart/manifest only; the run records the resolved image IDs |

The sha256 values come from read-only release metadata: GitHub release asset
digests, the published `kubectl.sha256` and `helm-*.tar.gz.sha256sum` files,
the Traefik chart repository `index.yaml` and the `traefik` image registry
manifest. kubectl v1.32.13 matches the k3s v1.32 server; the harness only uses long-stable verbs, and the report
records the client version. To set `gateway_api.channel` to `experimental`,
use the separately pinned experimental URL and sha256.

## Helm values (`values/`)

`values/traefik-base.yaml` sets `image.tag`, the `kubernetesGateway`
provider, `gatewayClass` and `gateway.enabled: false` (the harness owns its
own Gateway `edge`), ClusterIP, two replicas, a PDB with `minAvailable: 1`,
and `aliasHeadersStrategy: delete` on the `web` and `websecure` entryPoints.
`values/overlays/` holds one overlay per exposure or client switch:
`loadbalancer` (H9 control), `lb-local` and `hostport` (H10, with
`maxSurge: 0` so a one-replica rolling update never leaves a pod Pending next
to the one holding the host ports) and `proxy-protocol` (H7a, with the
stand-in pod IP substituted as a `/32` at run time). Every switch is base
values plus at most one overlay, applied with `helm upgrade --reset-values`,
so no state from a previous switch can linger.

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

1. H1: preflight, cluster, Gateway API CRDs, namespaces, Traefik (base
   values), Argo Rollouts, base manifests. Waits for GatewayClass `traefik`
   Accepted, Gateway `edge` Accepted (every listener condition recorded,
   `Programmed` included) and the Traefik Deployment rollout; checks the pod
   image digest.
2. H6: website path (apex, www, hashed asset, missing asset, unknown host,
   Host with a port, HEAD). The `website-hijack` HTTPRoute in `other` must
   not be Accepted and must take no traffic.
3. H3 and H4 cases 1 to 3: header cases from the `cloudflared` stand-in. The
   alias-header positive control (case 3) is sent directly from `other` to
   the backend Service before any backend policy exists.
4. H5a: three probes, plus H4 case 4 (a forged `CF-Connecting-IP` from
   `other` while the NetworkPolicy is active). Before the policy, `other`
   reaches the edge. After the policy, `other` still reaches its own control
   Service, and `other` to the edge is blocked. The k3s NetworkPolicy
   controller state is recorded.
5. H13: the backend NetworkPolicy admits only the `edge` namespace.
6. H5b: the edge NetworkPolicy is removed and `other` sends a forged
   `CF-Connecting-IP`.
7. H2: apps Rollout 25/50/100 with `pause: {}`, 200 requests per pause,
   full promotion, then an abort at 50.
8. H6: website Rollout weight shift with the same plugin.
9. H4 case 5: case 1 repeated after the Rollouts, proving the route filter
   held.
10. H11: rolling restart of the proxy during a request loop.
11. H12: certificate rotation, then a malformed Secret.
12. H7c: TLSRoute passthrough by SNI on the dedicated port 8444.
13. H7a and H7b: the `proxy-protocol` Helm overlay (trusted and untrusted
    source probes, always reverted to base afterwards) and the
    `serverstransports.traefik.io` CRD schema check for an upstream PROXY
    field.
14. H9: ClusterIP exposure with a LoadBalancer control, in its own phase so a
    later failure cannot erase it.
15. H10: `hostPort` and ServiceLB `externalTrafficPolicy: Local` switches,
    each isolated (reset to base first) and ending with a reset to base.

A phase that errors marks its criteria `INCONCLUSIVE` and the run continues.
A completeness check after every phase has run folds H4 to `INCONCLUSIVE`
(with a `missing case: <name>` evidence line) if any of its five fixed cases
never produced a result, including on an interrupted run. The edge verdict
looks at blocking criteria (H2, H3, H4, H5a, H6, H9) plus H1 (the harness
itself), with the precedence `fail` > `inconclusive` > `pass`; a missing or
non-PASS H1 keeps the verdict from reading `pass` even when every blocking
criterion passed.

## Unverified behaviour (tune in the live run, T7)

The following behaviour comes from the Traefik source, chart and API
references only, read on 2026-12-18 and recorded in
`specs/issue-623-edge-harness-traefik/research.md`. The accepted live run
(see "Confirmed by the live run (T7)" below) has since confirmed several of
these items; what remains here is still read only from source and API
references, not from a live cluster:

- **PROXY v2 (H7a)**: the probe sends a binary v2 header with busybox
  `(printf ...; sleep 3) | nc -w 5` from the curl image (stdin stays open so
  `nc` waits for the answer); the evidence keeps the first 200 bytes. Traefik
  has no strict PROXY mode: the `USE` policy makes the header optional for a
  trusted source, so a plain request from the stand-in is expected to be
  answered and is recorded as a finding, not a failure.
- **Upstream PROXY v2 (H7b)**: not available through the Gateway API path;
  recorded `N/A` unless the `serverstransports.traefik.io` CRD schema gains a
  `proxyProtocol`-like field, in which case it is `INCONCLUSIVE`.
- The k3s NetworkPolicy controller may drop or reject blocked traffic. A
  timeout and a refused connection both count as blocked, and the report
  shows which one happened.
- Changing the Service type through `helm upgrade --reset-values` from
  LoadBalancer back to ClusterIP is expected to succeed and to drop the
  allocated node ports; not independently verified outside this harness.
- A Host header with a port (`www.edge-spike.test:80`) is expected to match
  the route hostname.
- Tuning knobs are in `versions.json` under `probe` (request counts,
  timeouts).

## Confirmed by the live run (T7)

Two earlier runs failed and led to fixes before the harness produced an
accepted, passing report: CI run 50174516812 at commit 7c03ea8, and CI run
50562168611 at commit e49e490. The accepted run is **CI run 50611676866 at
commit 2766bff** (edge verdict `pass`; see
`specs/issue-623-edge-harness-traefik/evidence/`), and it confirmed the
following items that were previously only inferred from source and API
references:

- **Generated Service and Deployment labels**: `EDGE_SELECTOR`
  (`app.kubernetes.io/name=traefik,app.kubernetes.io/instance=traefik-edge`)
  matched the chart's generated Service and Deployment; `edge_service` and
  `edge_deployment` also pick the selector match named by the pinned
  `traefik.release`, so a leftover object from another release sharing the
  chart labels cannot be mistaken for the edge Gateway's own.
- **Alias headers (H4 case 3)**: the direct control showed every alias
  header the `whoami` echo backend was sent (`forged alias headers: PASS
  (every alias header arrived in the direct control)`), so
  `aliasHeadersStrategy: delete` is demonstrated, not just asserted.
  `forwardedHeaders.trustedIPs`/`ipAllowList` were considered for the main
  contract and rejected: both are CIDR-only in a cluster where every pod
  shares one pod CIDR, so neither can single out the `cloudflared` namespace.
- **TLSRoute passthrough (H7c) on unknown SNI**: Traefik answers with its own
  default, non-backend certificate rather than resetting the connection or
  refusing the handshake, recorded as a `FINDING`
  (`unknown SNI answered with a non-backend certificate`), not a failure.
- **Malformed Secret (H12)**: the `websecure` listener reports
  `ResolvedRefs=False` and serves Traefik's own default certificate instead
  of the previous one, recorded as a `FINDING`
  (`listener drops invalid certificate; previous certificate not kept`), not
  an event-driven rotation back onto the previous certificate.
- **Image ID form**: containerd reports the pinned index digest itself as the
  `traefik` image's imageID (`docker.io/library/traefik@sha256:...`, equal to
  `traefik.image_digest`), not a platform-specific digest.
- **Gateway API plugin ConfigMap access**: H2 and H6 both passed with the
  HTTPRoute-only RBAC (`70-rollouts-rbac.yaml`); the plugin never needed
  ConfigMap access.
- **Rolling restart (H11)**: a rolling restart of two Traefik replicas lost 0
  of 300 requests (`rolling restart: PASS (0 of 300 failed)`), with no extra
  lifecycle tuning.

Between them, the two failing runs surfaced three behaviours not covered
above, and the harness now compensates for all of them instead of leaving
them as flaky failures:

- **Stale image digest (H1)**: the second failing run (CI run 50562168611 at
  commit e49e490) read a Traefik pod `imageID` that did not yet carry the
  pinned digest. `check_edge_image_digest` failed H1 with the named finding
  `image digest differs from pin`; the fix re-pinned the current digest and
  enforces it in the chart tag (`tag@digest`), so the pod pulls the pinned image.
- **Data plane lag at the weight 100 step (H2, H6)**: the HTTPRoute object
  already read canary weight 100, but Traefik's data plane answered a couple
  of requests from stable before catching up (`weight 100: FAIL (v2=198 of
  200, accepted 200..200)` for H2's apps Rollout, `website weight 100: FAIL
  (v2=194 of 200)` for H6's website Rollout). Steps 25 and 50, and the
  post-promotion sample, were unaffected. Before taking the real sample at
  weight 0 or 100 (`canary_cases`, `abort_case`), `settle_weight` polls a
  small warm-up batch (discarded, bounded to 60s) until every warm-up
  response matches the expected extreme (all stable at 0, all canary at
  100); any other weight just sleeps the fixed settle window. The case
  detail records how long that took (`settled after 3.0s`) or that it timed
  out (`settle timed out after 60.0s`). The real sample's acceptance band is
  never relaxed: a timed-out settle still runs the real sample, which then
  fails honestly with the real counts.
- **Start-up 503 window (H6)**: the first website checks (apex, www, hashed
  asset) answered HTTP 503 while Traefik's dynamic config had not yet picked
  up the website backend endpoints; later checks in the same run (host with
  port, HEAD, missing asset) answered normally. `phase_website` now runs a
  bounded warm-up poll (90s) for the apex URL before the seven checks,
  recording a `warm-up` case first (`PASS` with `HTTP 200 after Ns`, or
  `INCONCLUSIVE` with `no HTTP 200 within 90s: last <code>` on timeout). The
  seven checks themselves are unchanged: they still run and fail honestly if
  the backend is genuinely not ready.

## Limits

- `cloudflared` is a stand-in pod, not the real tunnel. It cannot prove that
  Cloudflare overwrites a client-sent `CF-Connecting-IP`; that is deferred to
  S3.1 and S16.11.
- There is one node, so proxy spread across nodes is reported as not tested.
- linux/amd64 only. SSE, rate limits, arm64 and conformance are S26.2.
