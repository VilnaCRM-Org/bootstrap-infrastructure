# PRD: S26.1 k3d edge harness (issue #623)

Traces: FR-19, FR-21 (issue); FR-80 and the S26.5 / S3.1 / S4.10 / S16.5 / S16.6 inputs (report coverage). Revision 2 (readiness gate findings 1 to 17 applied).

## Header contract (single statement, referenced by H3, H4, H5 and H8)

The edge is the only component that may set the client address. For every request it forwards, the edge: (a) removes any client-sent `X-Real-IP`, `X-Forwarded-For`, `Forwarded`; (b) when `CF-Connecting-IP` is present, sets `X-Real-IP` to its value; (c) when absent, leaves `X-Real-IP` unset; (d) does not validate the value: a non-IP or comma-list `CF-Connecting-IP` that is copied is the non-blocking finding "edge does not validate CF-Connecting-IP; Cloudflare guarantees a single IP" and never changes the H3 status; (e) does not forward `CF-Connecting-IP` itself unless the live run shows it cannot be removed (then the report says so). The backend echo reports the final `X-Real-IP`, `X-Forwarded-For`, `Forwarded` and `CF-Connecting-IP` it saw. A criterion passes only if none of them carries a forged value, and no stand-in pod IP sits in the trusted position (`X-Real-IP`). If agentgateway appends the peer address to `X-Forwarded-For`, that is recorded as the finding "XFF carries the peer"; S16.5 must then trust `X-Real-IP` only.

## Criteria

"Blocking" means a FAIL or an error makes the edge verdict `fail` or `inconclusive`. "Informs" names the downstream story item the result feeds.

| ID | Blocking | Requirement | Positive / negative / boundary | Informs |
| --- | --- | --- | --- | --- |
| H1 | n/a (harness) | One command creates the cluster `edge-spike`, installs pinned Gateway API CRDs (standard channel; experimental only if the live run needs it for TLSRoute), agentgateway, Argo Rollouts (with RBAC for `gateway.networking.k8s.io` HTTPRoutes) and the plugin ConfigMap with its sha256, runs the matrix and deletes the cluster in a `finally` (also on SIGTERM and SIGINT). | existing cluster of that name: fail unless `--replace`; other k3d clusters are never touched; kubeconfig and context are pinned (architecture) | all |
| H2 | yes | **Weights.** A Rollout with `setWeight` 25, 50, 100, each followed by `pause: {}`, drives the HTTPRoute. At each pause the helper sends N requests (one new connection each) and counts per version. After full promotion every response is the new stable version. | pass when the HTTPRoute canary weight at the pause equals the step (a missing weight fails) and the canary share is within tolerance (N=200, 3 sigma: 25 percent accepts 32 to 68 responses, 50 percent accepts 79 to 121; the two bands must not overlap; 100 percent is exact); **negative**: abort at 50 leaves canary weight 0 and all N responses answered by the stable version (no error, no other version); stuck weight fails | S26.5 weights; S19.6 rollback |
| H3 | yes | **Trusted client address.** From the `cloudflared` stand-in pod, `CF-Connecting-IP: <ip>` makes the backend report that value as `X-Real-IP`. | IPv4 and IPv6 (PASS when `X-Real-IP` equals the value), `CF-Connecting-IP` absent (PASS when `X-Real-IP` is unset, S16.5); value that is not an IP and comma list (status unchanged, the finding "edge does not validate" is recorded when the value is copied; each has a unit test of the verdict rule). The stand-in cannot prove that Cloudflare overwrites a client-sent `CF-Connecting-IP`; that is deferred to S3.1 and S16.11 and stated in the report. | S3.1, S16.5 |
| H4 | yes | Forged `X-Real-IP`, `X-Forwarded-For`, `Forwarded` (mixed case, duplicate headers) never reach the backend as a trusted value, with and without `CF-Connecting-IP`. | forged value is a valid IP and is still removed | S3.1, S16.5 |
| H5a | yes | A pod in namespace `other` cannot reach the edge. Evidence is three probe results: (1) before the NetworkPolicy, `other` gets 200 from the edge; (2) after it, `other` still reaches a control Service in its own namespace; (3) after it, `other` to the edge is blocked; a refused connection and a timeout both count as blocked. A block counts only with (1) and (2). `cloudflared` still gets 200. The k3s netpol controller state is recorded. | | S3.1 NetworkPolicy |
| H5b | no (recorded) | With the NetworkPolicy removed, a forged `CF-Connecting-IP` from `other` is copied (expected). Result `PASS` when the edge ignores it (a source condition works), `FINDING` when it is trusted: "NetworkPolicy is the only trust boundary". | | S16.5 |
| H6 | yes | **Website HTTPRoute path.** A static-site stand-in (nginx, read-only root, config in emptyDir) is served by a host-matched HTTPRoute for the apex and `www` hosts: 200 and the page; hashed asset 200; missing asset 404; unknown host 404; Host with a port; HEAD. The website Service takes a weight shift with the same plugin (second Rollout). The Gateway `allowedRoutes` admits only selected namespaces: an HTTPRoute in `other` that claims the website host is not Accepted and takes no traffic. | | S3.10, S19.5, S19.6 |
| H7a | no (client switch) | Downstream PROXY v2 accept (`frontend.proxyProtocol`): a PROXY v2 header with source X makes the backend see X; with PROXY required, a connection without the header is rejected. | PASS / FAIL / UNSUPPORTED | S4.10, S16.5 |
| H7b | no | Upstream PROXY v2 send. UNSUPPORTED is a valid recorded result. | | S16.5 |
| H7c | no | TLSRoute passthrough: matching SNI reaches the TLS backend and shows its certificate; an SNI that matches no route is refused. | | S16.6 |
| H9 | yes | **Exposure.** The Gateway's generated Service can be set to ClusterIP through the Gateway parameters. With that, a request to the k3d node address on 80 and 443 gets no answer (probe origin: a pod in `other` using the node IP, so no host port mapping is needed; the control case maps the same probe to a LoadBalancer or `hostPort` switch); control: the same probe succeeds when the Service is a LoadBalancer or the switch is set. | | S4.10, S3.1 |
| H10 | no | `hostPort` mode and ServiceLB with `externalTrafficPolicy: Local` as client switches: PASS / FAIL / UNSUPPORTED. | | S4.10 |
| H11 | no (recorded) | The proxy accepts replicas 2 and a PDB `minAvailable: 1`; a rolling restart during a request loop gives zero failed requests. Spread across nodes is reported "not tested" (one node). | | S3.1, S19.6 |
| H12 | no (recorded) | HTTPS Terminate listener with a Secret certificate: after the Secret is rotated, new connections get the new certificate (fingerprints before and after recorded) without a proxy restart; a malformed Secret: the listener reports ResolvedRefs=False and the Gateway condition reports the error; whether the previous certificate keeps serving is recorded (finding when it is dropped); the certificate matches the hostname. | | S16.6, S3.2 |
| H13 | no | Direct request from `other` to a backend Service is refused by a backend NetworkPolicy that admits only the `edge` namespace (S16.5 analogue), or the report states that it is open. | | S16.5 |
| H8 | n/a | The report (`report.json`, `report.md`) lists each criterion: id, blocking flag, status, evidence, informs; component versions and image digests; run metadata (commit SHA, run URL when in CI). Edge verdict precedence: `fail` > `inconclusive` > `pass` over the blocking criteria; non-blocking results never change it. | tested in unit tests incl. precedence | S26.5 |

## Non-functional requirements

| ID | Requirement |
| --- | --- |
| N1 | No cloud account, no AWS call, no secret. Child environments drop `AWS_*`. Charts and images are public and pinned; k3d, kubectl, helm and the plugin binary are verified by version and checksum. |
| N2 | The helper has 100% line and branch coverage in the unit suite; all cluster interaction goes through one injectable runner. |
| N3 | The live run is a separate Make target and a separate CI job. It is not part of `make test-coverage`, `make test` or `ci-pr`, and it is not a required check. |
| N4 | One k3d cluster, one server node. Documented 4-core budget. |
| N5 | Docs page for the harness: local run, CI run, reading the report, limits (cloudflared is emulated). |
| N6 | Pins live in `tests/k3d/edge-spike/versions.json`; S4.1 files are untouched. |
| N7 | The redacted `report.md` and `report.json` of the accepted run are committed under `specs/issue-623-edge-harness/evidence/` so S26.5 does not depend on an expiring CI artifact. |

## Risks

- agentgateway absent-header and XFF behaviour is undocumented (live findings, may fail H3 or H4).
- Upstream PROXY v2 is probably unsupported (H7b, non-blocking).
- Plugin download from GitHub at run time (checksum pinned).
- Cloudflared is emulated; the report says so.
