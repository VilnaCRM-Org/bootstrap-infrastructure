# k3d Edge Harness (S26.1)

The k3d edge harness answers one question for issue #623: can Traefik be
the edge for the website on the Contabo k3s cluster? It creates one ephemeral
k3d cluster, installs pinned Gateway API CRDs, Traefik (chart 43.3.1,
`image.tag` v3.8.3), Argo Rollouts and the Gateway API traffic-router plugin,
runs criteria H1 to H13 and deletes the cluster. It then writes `report.json`
and `report.md`. It uses no cloud account, no AWS variable and no secret.

The first harness iteration evaluated agentgateway instead; that bundle and
its evidence stay unchanged as the historical record under
`specs/issue-623-edge-harness/`.

The criteria are defined in
[`specs/issue-623-edge-harness-traefik/prd.md`](../specs/issue-623-edge-harness-traefik/prd.md).
Harness internals (pins, phases, safety rules, unverified behaviour) are in
[`tests/k3d/edge-spike/README.md`](../tests/k3d/edge-spike/README.md).

## What it checks

This page describes what each criterion checks, not its outcome. Results are
to be read from the committed report of the accepted run under
`specs/issue-623-edge-harness-traefik/evidence/` (or from the CI artifact of a
given run); this page does not claim any verified outcome.

| ID | Blocking | What is checked | Informs |
| --- | --- | --- | --- |
| H1 | harness | One command creates, installs, runs and always deletes the `edge-spike` cluster; the Traefik chart sha256 and the pod image digest are checked; the `http`, `https` and `tls-passthrough` listeners must each be `Accepted` | all |
| H2 | yes | Argo Rollouts drives HTTPRoute weights 25/50/100 within a 3-sigma tolerance (25 and 50 bands do not overlap); abort at 50 leaves only stable answers | S26.5, S19.6 |
| H3 | yes | The backend reads the real client address directly from `CF-Connecting-IP`, sent unchanged by the tunnel stand-in | S3.1, S16.5 |
| H4 | yes | Forged `X-Real-IP`, `X-Forwarded-For`, `Forwarded` and their alias spellings (`X_Real_IP`, ...) never reach the backend as trusted values | S3.1, S16.5 |
| H5a | yes | A NetworkPolicy lets only the `cloudflared` namespace reach the edge | S3.1 |
| H5b | no | Without the NetworkPolicy, whether a forged `CF-Connecting-IP` is trusted | S16.5 |
| H6 | yes | Website HTTPRoute path (hosts, assets, 404s, HEAD), website weight shift, route hijack refused | S3.10, S19.5, S19.6 |
| H7a/H7b | no | Downstream PROXY v2 accept (Helm overlay `proxy-protocol`), upstream PROXY v2 send | S4.10, S16.5 |
| H7c | no | TLSRoute passthrough by SNI on the dedicated port 8444 | S16.6 |
| H8 | harness | Report content and edge verdict precedence | S26.5 |
| H9 | yes | Gateway Service as ClusterIP gives no answer on the node address | S4.10, S3.1 |
| H10 | no | `hostPort` and ServiceLB `externalTrafficPolicy: Local` switches, applied as Helm overlays | S4.10 |
| H11 | no | Two proxy replicas plus a PDB survive a rolling restart | S3.1, S19.6 |
| H12 | no | TLS Secret rotation without restart; a malformed Secret: the listener reports ResolvedRefs=False and the Gateway condition reports the error; whether the previous certificate keeps serving is recorded (finding when it is dropped) | S16.6, S3.2 |
| H13 | no | Backend NetworkPolicy admits only the `edge` namespace | S16.5 |

The edge verdict looks at the blocking criteria (H2, H3, H4, H5a, H6, H9)
plus H1 (the harness itself), with the precedence `fail` > `inconclusive` >
`pass`: `pass` needs every blocking criterion PASS *and* H1 PASS, so a missing
or non-PASS H1 keeps the verdict from reading `pass` even when every blocking
criterion passed. Every other non-blocking result is recorded but never
changes the verdict. In particular:

- H7a (downstream PROXY v2) is a client switch. Traefik has no strict PROXY
  mode, so a plain request from the trusted stand-in is expected to be
  answered; that is recorded as a `FINDING` ("no strict PROXY mode: a trusted
  source may omit the header"), not a failure. Its strict case counts only
  when the accept probe passed; otherwise it is `NOT_TESTED` ("not
  meaningful"). A probe from an untrusted source is a separate case.
- H7b (upstream PROXY v2) is `N/A` ("not applicable"): it is not available
  through the Gateway API path. It is never `FAIL`.
- H7c records an unknown SNI answered with some other, non-backend
  certificate as a `FINDING`, not a failure; only the backend's own
  certificate on an unknown SNI is a failure.
- H9 and H10 switch exposure through Helm values: a base values file plus,
  for H10, exactly one overlay from `tests/k3d/edge-spike/values/overlays/`,
  applied with `helm upgrade --reset-values` so every state is reproducible.
  H10 runs each switch in isolation: back to ClusterIP until the ServiceLB
  pods are gone, then the switch, then the probes only when the Service
  type, traffic policy, ServiceLB pods and the proxy rollout match the
  switch. Otherwise the switch is `INCONCLUSIVE` with the observed state, and a node probe that does not answer is also `INCONCLUSIVE`. For H7a (strict without header) and H7c (unknown SNI) a refusal, timeout, TLS error or connection reset is a rejection (PASS); any other probe error is `INCONCLUSIVE`.
- H12 records a listener that drops an invalid certificate (any certificate
  other than the previous one, while the listener reports
  `ResolvedRefs=False`) as `FINDING` ("listener drops invalid certificate;
  previous certificate not kept"), not as `FAIL`. A mismatch with no
  listener condition at all is `FAIL`.

## Header contract

This is the contract that the spike tested. The owner has not adopted it yet: until
then no backend may trust a client-address header, see [Edge](edge.md#client-address).

`CF-Connecting-IP` is the only client-address header the backend may trust.
Traefik does not copy it into `X-Real-IP`, so the contract is that the
backend itself reads `CF-Connecting-IP`, never `X-Real-IP` or
`X-Forwarded-For`. The entryPoints delete client-sent `X-Real-IP` and
`X-Forwarded-*` and replace them with the edge's own view of the TCP peer
(the cloudflared pod); `aliasHeadersStrategy: delete` removes alias
spellings such as `X_Real_IP`; an HTTPRoute `RequestHeaderModifier` filter
removes `Forwarded`, which Traefik does not strip by itself. No header rule
in Traefik can tell the tunnel from another pod (CIDR-only trust), so trust
in `CF-Connecting-IP` rests on the edge NetworkPolicy alone (H5a). The full
statement, with every lettered clause, is in
[`specs/issue-623-edge-harness-traefik/prd.md`](../specs/issue-623-edge-harness-traefik/prd.md#header-contract-single-statement-referenced-by-h3-h4-h5-and-h7a).

## Exposure switches (Helm overlays)

`set_exposure`/`helm_edge` replace the old parameter-patching approach: every
exposure state is the base Helm values plus at most one overlay, applied with
`--reset-values` so nothing from a previous switch lingers. The committed
overlays are `loadbalancer` (H9 control), `lb-local` and `hostport` (H10) and
`proxy-protocol` (H7a, with the stand-in pod IP substituted as a `/32` at run
time). `helm pull --repo` fetches the chart from its classic Helm repository
(no `helm repo add`), and the archive is sha256-checked before use.

## Run it locally

Prerequisites on the host: Docker, `uv`, `git`, `kubectl`, `helm` and `k3d`
at the pinned version. k3d must match `tools.k3d` (version and sha256) or the
run stops. kubectl and helm are pinned in `tools.kubectl` and `tools.helm`; a
local client with another version only adds the report finding "client tool
version differs from pin", because developer machines often carry other
versions. Install k3d from the release asset and check it against the sha256
in `tests/k3d/edge-spike/versions.json` (`tools.k3d`):

```bash
curl -fsSLo k3d-linux-amd64 \
  https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64
echo "<tools.k3d.sha256>  k3d-linux-amd64" | sha256sum --check --strict -
install -m 0755 k3d-linux-amd64 ~/.local/bin/k3d
```

Then run:

```bash
make edge-spike-render   # validate pins and render manifests and values; no cluster
make test-edge-spike     # create the cluster, run H1-H13, delete the cluster
make edge-spike-report   # recompute the verdict of a saved report
```

`make test-edge-spike` runs on the host with `uv run` (it honours
`UV_PROJECT_ENVIRONMENT`), not in Compose, because it needs the host Docker
socket. It passes `--commit-sha` from `EDGE_SPIKE_COMMIT_SHA` or, when that is
unset, from `git rev-parse HEAD`, and the report records whether the worktree
was dirty (`git status --porcelain` limited to the harness paths). The report goes to `.artifacts/edge-spike` (override with
`EDGE_SPIKE_REPORT_DIR`). Use `uv run python scripts/k8s_edge_spike.py run
--replace` to replace a leftover `edge-spike` cluster; other clusters are never
touched.

Resource rule: the cluster has one server node and fits a 4-core machine. Run
only one k3d cluster at a time, and do not run it next to an E2E run or other
heavy test runs.

`make test-edge-spike` is deliberately not part of `make test`, `make ci-pr`,
`make ci-pr-unprivileged`, `make ci` or `make test-coverage`.

## CI job

`.github/workflows/k8s-edge-spike.yml` runs nightly (schedule) and on demand
(`workflow_dispatch`, dispatch-guarded), never on pull requests: it is a
load-style suite that takes about ten runner minutes. A failed scheduled run
opens or updates one `Nightly failed: Edge Spike (k3d)` issue through
`nightly-failure-alert.yml`. A change to the harness is proven by running the
workflow from the branch with `workflow_dispatch` before merge. The workflow is
informational and **not a required check**. The job:

1. checks out without persisted credentials and sets up the pinned `uv`;
2. downloads k3d, kubectl and the helm tarball at the versions from
   `versions.json` (`tools.*`), verifies each sha256 with
   `sha256sum --check` (HTTPS only, also on redirects) and puts them first on
   `PATH`;
3. prints the k3d, kubectl, helm and Docker versions;
4. runs `make test-edge-spike` with `EDGE_SPIKE_STRICT_TOOLS=1`, so a kubectl
   or helm version that differs from the pin stops the run with exit code 2
   before a cluster is created, and with `EDGE_SPIKE_COMMIT_SHA` set to the
   run's commit (`github.sha`);
5. uploads `.artifacts/edge-spike` as the `edge-spike-report` artifact (always,
   kept for 30 days).

The workflow has `permissions: contents: read`, a 45 minute timeout and
SHA-pinned actions. It uses no secrets, no AWS variables and no OIDC role. A
live run against Traefik (T7) now exists: CI run 50618658685 at commit
c78bcbd produced an accepted, passing report. The committed evidence for that
run is under `specs/issue-623-edge-harness-traefik/evidence/`.

## Reading the report

- `report.json` is the machine-readable result. For each criterion it has the
  id, blocking flag, status (`PASS`, `FAIL`, `INCONCLUSIVE`, `FINDING`,
  `UNSUPPORTED`, `NOT_TESTED`, `N/A`), evidence, findings and the downstream
  item it informs. It also holds the derived `edge_verdict`, component
  versions, image digests, the stated limits and run metadata (commit SHA,
  `dirty` flag of the worktree, run URL in CI).
- `report.md` is the same content for people. Recreate it from a saved
  `report.json` with `make edge-spike-report`.
- The process exit code shows whether the harness worked (`0` when H1 passed),
  not the edge verdict: a non-blocking criterion other than H1 can still fail
  and leave the exit code 0. The edge verdict, in turn, can never read `pass`
  when the harness itself failed (exit code non-zero), since H1 PASS is one of
  its requirements. Read the verdict in the report or the last printed line.
- While a report is being written, `report.json` and `report.md` are first
  written to temporary files, then a `report.incomplete` marker is created,
  then each temporary file replaces its final name, and only then is the
  marker removed. If a run is interrupted between those two replacements, the
  marker stays behind as a warning that the pair may not match. `make
  edge-spike-report` (`k8s_edge_spike.py report`) refuses to recompute a
  verdict while the marker exists.

## Limits

- The `cloudflared` namespace holds a stand-in pod, not the real tunnel. It
  cannot prove that Cloudflare overwrites a client-sent `CF-Connecting-IP`;
  that is deferred to S3.1 and S16.11.
- Single node: proxy spread across nodes is not tested.
- linux/amd64 only. SSE, rate limits, arm64 and conformance are S26.2.
- Several manifests and Helm values were based on API and chart references
  only; `specs/issue-623-edge-harness-traefik/research.md` lists every
  item that was unverified ([U]) before the live run, such as the exact
  chart label set, whether a ClusterIP Gateway still reports
  `Programmed=True`, and whether the alias case is demonstrable against the
  `whoami` echo backend. A live run (T7) now exists: read results from the
  accepted, committed report under
  `specs/issue-623-edge-harness-traefik/evidence/` (CI run 50618658685 at
  commit c78bcbd, edge verdict `pass`).
