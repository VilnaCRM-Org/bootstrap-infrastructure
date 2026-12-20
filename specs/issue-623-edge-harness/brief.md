# Brief: S26.1 k3d edge harness (issue #623)

**Goal.** Give the product owner an evidence-based answer, on one ephemeral k3d cluster with no cloud account, to: can agentgateway be the edge for the website on the Contabo k3s cluster (ADR-5 first choice)?

**Why now.** M-WEB cut S26.2 to S26.4, so S26.5 (human-only edge ADR) is taken on this harness alone. The report must therefore cover every edge behaviour S26.5 needs, including the website `HTTPRoute` path.

**In scope.** `tests/k3d/edge-spike/` (pins, manifests, README), a `uv run` helper under `scripts/` with 100% branch coverage, a Make target, a CI job, docs, and a machine and human readable report.

**Out of scope.** `platform/`, `renovate.json`, `scripts/platform_versions.py` (S4.1); `spikes/contabo-provider/` (S38.1); workflows changed by PR #779; SSE, rate limit, arm64, conformance (S26.2); Traefik/Envoy (S26.3/4); any AWS, Cloudflare or Contabo call; the ADR itself (S26.5).

**Success.** Both acceptance criteria of #623 pass with evidence in the report, the report lists a result per S26.5 criterion, `make test-coverage` stays green, the PR is finished (checks, threads, CodeRabbit).

**Constraints.** AGENTS.md (uv run, Make, no new bash helpers, secrets never printed, 100% branch coverage, no static AWS credentials); 2 test workers at most; k3d only when no other session runs k3d or E2E.
