# Architecture: S26.1 k3d edge harness

## Layout

```
tests/k3d/edge-spike/
  README.md
  versions.json            pins: k3d, k3s image, gateway-api, agentgateway, argo-rollouts, plugin (+sha256), backend images
  manifests/               static YAML, rendered with plain string substitution only
    00-namespaces.yaml     edge, cloudflared, other, apps, website
    10-gateway.yaml        Gateway + GatewayClass use
    20-backends.yaml       echo backends v1 (stable) / v2 (canary), website stand-in, tls backend
    30-routes.yaml         HTTPRoute (apps), HTTPRoute (website host), TLSRoute (switch)
    40-policy.yaml         AgentgatewayPolicy: client-address transformation
    50-networkpolicy.yaml  edge ingress only from cloudflared
    60-rollout.yaml        Rollouts 25/50/100 (apps and website) with gatewayAPI plugin
    70-rollouts-rbac.yaml  ClusterRole for HTTPRoutes, Roles for plugin ConfigMaps (apps, website), plugin ConfigMap (sha256)
    80-gateway-params.yaml Gateway parameters (ClusterIP switch), PDB, replicas
    90-tls-fixtures.yaml   Terminate listener Secret fixtures (valid, rotated, malformed)
    95-backend-netpol.yaml backend NetworkPolicies (edge namespace only)
scripts/k8s_edge_spike.py      CLI: render | run | report   (thin, argparse)
scripts/_k8s_edge_spike_*.py   pure logic + runner (names registered in pyproject deptry list)
tests/unit/test_edge_spike*.py   100% coverage, fake runner, no cluster
.github/workflows/k8s-edge-spike.yml  new workflow, PR path filter, no AWS
Makefile: test-edge-spike, edge-spike-report
docs/edge-spike.md
```

## Data flow

1. `k8s_edge_spike run` loads `versions.json`, creates the k3d cluster `edge-spike` (`k3d cluster create --kubeconfig-update-default=false --kubeconfig-switch-context=false`, one server, no traefik; kubeconfig written to a temp file; fails if the cluster exists unless `--replace`; other clusters are never touched), installs charts with `helm` and manifests with `kubectl`, waiting on conditions.
2. Probes are executed in-cluster by short-lived pods (`kubectl run`/`exec` of a pinned curl image) in the namespace that matches the actor: `cloudflared` (tunnel stand-in), `other` (attacker). The helper reads the echo backend response (JSON with the headers it saw) and decides.
3. Weight probing: while the Rollout is paused at each step, the helper reads the HTTPRoute weights and sends N requests; counts per `version` field are compared against the step with a binomial tolerance (for N=200 and p in {0.25,0.5}: within 3 sigma, that is 32..68 and 79..121 responses, so the bands do not overlap; for 100, exact).
4. Results go to a `Report` dataclass, serialised to JSON and Markdown; derived verdict over blocking criteria with precedence `fail` > `inconclusive` > `pass`; non-blocking results never change it.
5. Cleanup (`k3d cluster delete`) in a `finally`.

## Design decisions

- **Kubeconfig safety**: the Runner refuses any `kubectl` or `helm` argv that does not start with `--kubeconfig <temp path>` and `--context k3d-edge-spike` (helm: `--kube-context`) or that overrides the target later, and sets `KUBECONFIG` to that file only. The k3d API binds to `127.0.0.1` on a random port. SIGTERM and SIGINT are turned into an exception so the `finally` cleanup runs; the cluster is owned before `k3d cluster create`, and both signals are ignored during teardown and report writing.
- **Execution context**: `make test-edge-spike` runs on the host with `uv run` in the seeded `UV_PROJECT_ENVIRONMENT` (it needs the host Docker socket), not in Compose. The workflow pins k3d, kubectl and helm by version and checksum, sets `permissions: contents: read`, `timeout-minutes`, SHA-pinned actions, and is not a required check. The report records tool versions.
- **Repo registrations**: new modules are added to `[tool.deptry] known_first_party` in `pyproject.toml` and to the entrypoint test in `tests/unit/test_script_entrypoints.py`; the workflow is registered where `tests/pulumi/test_delivery_contracts.py` and the dispatch inventory require.
- **Probe design**: probes run in short-lived pods of a pinned curl image in the actor namespace; the echo backend returns JSON of the headers it saw plus a `version` field. NetworkPolicy evidence needs three probes (pre-policy, post-policy control, post-policy edge).
- **Runner abstraction** (`Runner.run(argv, input, timeout) -> Completed`) is the only subprocess boundary, so every branch is unit-testable with a scripted fake. Real runner uses `subprocess.run(..., shell=False, check=False)` with an argv allowlist of binaries (`k3d`, `kubectl`, `helm`, `docker` read-only).
- **Client-address trust**: boundary = NetworkPolicy (edge admits only the `cloudflared` namespace) plus an `AgentgatewayPolicy` transformation that always removes `x-forwarded-for`, `x-real-ip`, `forwarded` and `cf-connecting-ip` after copying and sets `x-real-ip` from `cf-connecting-ip` when present (conditional); the exact contract is the PRD header contract. If the live behaviour differs, the policy variant is changed and the finding is recorded in the report.
- **Tunnel stand-in** is a pod in `cloudflared`; it states in the report that it is not the real tunnel.
- **No new bash helpers**: orchestration is Python; the workflow only installs tools and calls `make`.
- **Isolation of AWS**: no `boto3`, no AWS env; the runner builds the child environment from an allowlist, so `AWS_*` and tokens never reach a child.
- **Secrets**: none exist; the runner never logs environment.
- **Coverage placement**: scripts under `scripts/` are already in the `scripts/*` coverage include; the unit suite covers them to 100%.
