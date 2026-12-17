# Epics and stories: S26.1 (issue #623)

Epic E26-H1: k3d edge harness. All stories run in the repository root; stories 1 to 3 share `scripts/` and `pyproject.toml`, so they are sequential (one Sonnet implementer).

| Story | Scope | Acceptance (Given/When/Then) | Evidence |
| --- | --- | --- | --- |
| H-1 Pins and manifests | `versions.json`, `manifests/*.yaml` (incl. Argo Rollouts RBAC for HTTPRoutes, plugin ConfigMap with sha256, backend NetworkPolicies, Gateway parameters for ClusterIP, TLS Secret fixtures), README | Given the pins, when `k8s_edge_spike render` runs, then valid YAML for every manifest is produced and every image/chart is pinned (no `latest`); given a missing pin, then the command fails with the key named | unit tests, yamllint |
| H-2 Pure logic | weight tolerance, header verdicts, switch results, report and verdict | Given counts for 25/50/100, when evaluated, then pass/fail per tolerance incl. boundary; given forged headers, then the right verdict; given errors, then `inconclusive`; exact tolerance boundary counts (13/37 percent edges at the 25 percent step) and the precedence `fail` > `inconclusive` > `pass` are unit-tested; blocking/informs columns exist per criterion | unit tests, 100% branch |
| H-3 Runner and orchestration | `Runner` with kubeconfig/context pinning, argv allowlist, `--replace`, signal-safe cleanup, cluster lifecycle, install, probes for H1 to H13, `run` and `report` commands | Given a fake runner, when `run` succeeds or any step fails, then the cluster delete is always called (also on SIGTERM) and the report is written; given a binary outside the allowlist or kubectl/helm argv without the pinned kubeconfig and context, then refused; given an existing cluster without `--replace`, then fail; `k3d cluster create` argv contains both kubeconfig flags | unit tests |
| H-4 Make, CI, docs | `test-edge-spike` (host `uv run`), workflow (pinned tools and actions, `permissions: contents: read`, `timeout-minutes`, not required), `docs/edge-spike.md`, docs index, deptry list, entrypoint and workflow-contract test registrations | Given the PR, when CI runs, then the job installs pinned k3d (checksum) and runs `make test-edge-spike`; no AWS variables used | structural tests, actionlint |
| H-5 Live run | execute on k3d, tune manifests to observed agentgateway behaviour, attach the report | Given a k3d cluster with agentgateway, when the Rollout shifts weights 25, 50, 100, then traffic splits accordingly; given a request through the cloudflared stand-in with `CF-Connecting-IP`, then the backend sees that address and a forged header is not trusted; the committed report has a status for every criterion H1 to H13 and a derived verdict | redacted `report.md` and `report.json` (run URL and commit SHA) committed under `specs/issue-623-edge-harness/evidence/` |

Order: H-1, H-2, H-3, H-4 (code, no cluster), then H-5 (live). Negative and boundary cases appear in H-2/H-3 tests and in PRD H4/H5/H6.

## Requirement trace

H1-H8 and N1-N6 map to H-1..H-5 as: H1 H-3; H2 H-1,H-2,H-5; H3 H-1,H-2,H-5; H4 H-2,H-5; H5a/H5b H-1,H-3,H-5; H6 H-1,H-5; H7a to H7c H-1,H-2,H-5; H9 to H13 H-1,H-3,H-5; H8 H-2,H-3; N1 H-1,H-4; N2 H-2,H-3; N3 H-4; N4 H-3,H-4; N5 H-4; N6 H-1; N7 H-5.
