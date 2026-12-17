# k3d Edge Harness (S26.1)

The k3d edge harness answers one question for issue #623: can agentgateway be
the edge for the website on the Contabo k3s cluster? It creates one ephemeral
k3d cluster, installs pinned Gateway API CRDs, agentgateway, Argo Rollouts and
the Gateway API traffic-router plugin, runs criteria H1 to H13 and deletes the
cluster. It then writes `report.json` and `report.md`. It uses no cloud
account, no AWS variable and no secret.

The criteria are defined in
[`specs/issue-623-edge-harness/prd.md`](../specs/issue-623-edge-harness/prd.md).
Harness internals (pins, phases, safety rules, unverified behaviour) are in
[`tests/k3d/edge-spike/README.md`](../tests/k3d/edge-spike/README.md).

## What it checks

This page describes what each criterion checks, not its outcome. Results are
to be read from the committed report of the accepted run under
`specs/issue-623-edge-harness/evidence/` (or from the CI artifact of a given
run); this page does not claim any verified outcome.

| ID | Blocking | What is checked | Informs |
| --- | --- | --- | --- |
| H1 | harness | One command creates, installs, runs and always deletes the `edge-spike` cluster | all |
| H2 | yes | Argo Rollouts drives HTTPRoute weights 25/50/100 within a 3-sigma tolerance (25 and 50 bands do not overlap); abort at 50 leaves only stable answers | S26.5, S19.6 |
| H3 | yes | `CF-Connecting-IP` from the tunnel stand-in becomes the backend `X-Real-IP` | S3.1, S16.5 |
| H4 | yes | Forged `X-Real-IP`, `X-Forwarded-For`, `Forwarded` never reach the backend as trusted values | S3.1, S16.5 |
| H5a | yes | A NetworkPolicy lets only the `cloudflared` namespace reach the edge | S3.1 |
| H5b | no | Without the NetworkPolicy, whether a forged `CF-Connecting-IP` is trusted | S16.5 |
| H6 | yes | Website HTTPRoute path (hosts, assets, 404s, HEAD), website weight shift, route hijack refused | S3.10, S19.5, S19.6 |
| H7a/H7b | no | Downstream PROXY v2 accept, upstream PROXY v2 send | S4.10, S16.5 |
| H7c | no | TLSRoute passthrough by SNI | S16.6 |
| H8 | harness | Report content and edge verdict precedence | S26.5 |
| H9 | yes | Gateway Service as ClusterIP gives no answer on the node address | S4.10, S3.1 |
| H10 | no | `hostPort` and ServiceLB `externalTrafficPolicy: Local` switches | S4.10 |
| H11 | no | Two proxy replicas plus a PDB survive a rolling restart | S3.1, S19.6 |
| H12 | no | TLS Secret rotation without restart; a malformed Secret: the listener reports ResolvedRefs=False and the Gateway condition reports the error; whether the previous certificate keeps serving is recorded (finding when it is dropped) | S16.6, S3.2 |
| H13 | no | Backend NetworkPolicy admits only the `edge` namespace | S16.5 |

The edge verdict looks only at the blocking criteria (H2, H3, H4, H5a, H6,
H9) with the precedence `fail` > `inconclusive` > `pass`. Non-blocking
results are recorded but never change the verdict. In particular:

- H7a (downstream PROXY v2) is a client switch. Its strict case (a connection
  without the header is rejected) counts only when the accept probe passed;
  otherwise it is recorded as `NOT_TESTED` ("not meaningful").
- H10 (`hostPort`, ServiceLB `externalTrafficPolicy: Local`) runs each switch
  in isolation: back to ClusterIP until the ServiceLB pods are gone, then the
  switch, then the probes only when the Service type, traffic policy,
  ServiceLB pods and the proxy rollout match the switch. Otherwise the switch
  is `INCONCLUSIVE` with the observed state.
- H12 records a listener that drops an invalid certificate while it reports
  `ResolvedRefs=False` as `FINDING` ("listener drops invalid certificate;
  previous certificate not kept"), not as `FAIL`.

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
make edge-spike-render   # validate pins and render manifests; no cluster
make test-edge-spike     # create the cluster, run H1-H13, delete the cluster
make edge-spike-report   # recompute the verdict of a saved report
```

`make test-edge-spike` runs on the host with `uv run` (it honours
`UV_PROJECT_ENVIRONMENT`), not in Compose, because it needs the host Docker
socket. It passes `--commit-sha` from `EDGE_SPIKE_COMMIT_SHA` or, when that is
unset, from `git rev-parse HEAD`, and the report records whether the worktree
was dirty (`git status --porcelain`). The report goes to `.artifacts/edge-spike` (override with
`EDGE_SPIKE_REPORT_DIR`). Use `uv run python scripts/k8s_edge_spike.py run
--replace` to replace a leftover `edge-spike` cluster; other clusters are never
touched.

Resource rule: the cluster has one server node and fits a 4-core machine. Run
only one k3d cluster at a time, and do not run it next to an E2E run or other
heavy test runs.

`make test-edge-spike` is deliberately not part of `make test`, `make ci-pr`,
`make ci-pr-unprivileged`, `make ci` or `make test-coverage`.

## CI job

`.github/workflows/k8s-edge-spike.yml` runs on pull requests that change
`tests/k3d/edge-spike/**`, `scripts/k8s_edge_spike.py`, `scripts/_k8s_edge_spike_*.py`,
the workflow itself, `Makefile`, `pyproject.toml` or `uv.lock`. It is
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
   pull request head;
5. uploads `.artifacts/edge-spike` as the `edge-spike-report` artifact (always,
   kept for 30 days).

The workflow has `permissions: contents: read`, a 45 minute timeout and
SHA-pinned actions. It uses no secrets, no AWS variables and no OIDC role.

## Reading the report

- `report.json` is the machine-readable result. For each criterion it has the
  id, blocking flag, status (`PASS`, `FAIL`, `INCONCLUSIVE`, `FINDING`,
  `UNSUPPORTED`, `NOT_TESTED`), evidence, findings and the downstream item it
  informs. It also holds the derived `edge_verdict`, component versions, image
  digests, the stated limits and run metadata (commit SHA, `dirty` flag of the
  worktree, run URL in CI).
- `report.md` is the same content for people. Recreate it from a saved
  `report.json` with `make edge-spike-report`.
- The process exit code shows whether the harness worked (`0` when H1 passed),
  not the edge verdict. Read the verdict in the report or the last printed line.

## Limits

- The `cloudflared` namespace holds a stand-in pod, not the real tunnel. It
  cannot prove that Cloudflare overwrites a client-sent `CF-Connecting-IP`;
  that is deferred to S3.1 and S16.11.
- Single node: proxy spread across nodes is not tested.
- linux/amd64 only. SSE, rate limits, arm64 and conformance are S26.2.
- Several manifests are based on API references only. Read results only from
  the committed redacted report under `specs/issue-623-edge-harness/evidence/`;
  until that report exists, no outcome is verified.
