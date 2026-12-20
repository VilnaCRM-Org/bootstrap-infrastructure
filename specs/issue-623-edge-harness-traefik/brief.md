# Brief: S26.1 k3d edge harness on Traefik (issue #623, amended)

**Goal.** Re-point the existing k3d edge harness from agentgateway to Traefik, the edge chosen in OQ-EDGE / S26.5 (2026-12-17). Then give the owner committed evidence for the amended acceptance of #623. Rollout weights 25/50/100 must split traffic through a Traefik Gateway API edge. The backend must see the real client address from `CF-Connecting-IP` sent by the cloudflared stand-in. A client-address header from any other source must not be trusted. PROXY v2 is recorded as a client switch.

**Why now.** S26.5 is decided. The harness on PR #780 still installs agentgateway, so its evidence does not describe the chosen edge. S3.1, S16.5, S16.6 and S4.10 need Traefik-specific results: the header contract, the trust boundary, TLS behaviour and exposure.

**Starting point.** PR #780 (branch `claude/623-edge-harness-efe9e8`) has a working harness: runner hardening, phases, probes, verdict rules, report and CI job. A previous accepted run (agentgateway, verdict `pass`) is under `specs/issue-623-edge-harness/evidence/`. CodeRabbit round 1 left eight harness-neutral findings, which are fixed first (story T0).

**In scope.**
- `tests/k3d/edge-spike/`: pins, Gateway and route manifests, new Helm values files, README.
- The `scripts/_k8s_edge_spike_*.py` modules and their unit tests (100% line and branch coverage).
- `docs/edge-spike.md`.
- The redacted report of the accepted CI run under `specs/issue-623-edge-harness-traefik/evidence/`.

**Out of scope.**
- `platform/`, `renovate.json` and `scripts/platform_versions.py` (S4.1).
- Workflows owned by PR #779.
- The scope mapping in `scripts/deployment_scopes.py` (#779).
- SSE, rate limits, arm64, conformance (S26.2).
- A Traefik plugin that copies `CF-Connecting-IP`.
- Real Cloudflare or cloudflared.
- Any AWS, Cloudflare or Contabo call.
- Rewriting the old agentgateway bundle.

**Success.**
- The edge verdict and the status of each criterion come from a CI run on the PR head with strict tools and a clean tree, committed as evidence.
- `make test-coverage` stays green.
- The eight CodeRabbit findings are fixed with tests.
- PR #780 is finished: checks green, threads resolved, CodeRabbit approval.

**Constraints.**
- AGENTS.md rules: `uv run`, Make targets, no new bash helpers, secrets never printed, 100% branch coverage, no static AWS credentials.
- At most 4 test workers.
- k3d only when no other k3d or E2E run is active.
- Implementers work in a sandbox without k3d. CI is the only runtime evidence.
- The edge is Traefik in namespace `edge`, as one shared Deployment.
