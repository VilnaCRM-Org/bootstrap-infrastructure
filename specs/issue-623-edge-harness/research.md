# Research: S26.1 k3d edge harness (issue #623)

Sources checked 2026-12-17 (public web, by a read-only research agent; unverified items are marked).

| Fact | Value | Source |
| --- | --- | --- |
| agentgateway release | v1.8.1 (2026-12-01) | github.com/agentgateway/agentgateway releases |
| Charts (OCI) | `oci://cr.agentgateway.dev/charts/agentgateway-crds` and `.../agentgateway`, version `v1.8.1` | agentgateway.dev/docs/kubernetes/latest/install/helm |
| GatewayClass / controller | `agentgateway` / `agentgateway.dev/agentgateway` | same |
| Gateway API CRDs | standard-install v1.7.0 (server-side apply) | same |
| Weighted backends | standard HTTPRoute `backendRefs[].weight`, no extra CRD | .../traffic-management/traffic-split |
| Header policy | `AgentgatewayPolicy` (agentgateway.dev/v1alpha1), `spec.traffic.transformation.request.{set,add,remove}`, CEL values, `conditional` | .../reference/api-kubespec/policies |
| Trusted-hops / XFF setting | none found (UNVERIFIED, last ~85k chars of API reference unread) | |
| TLSRoute passthrough | supported (Gateway listener `protocol: TLS`, `tls.mode: Passthrough`, TLSRoute v1) | .../about/gateway-api |
| PROXY protocol | downstream only (`spec.frontend.proxyProtocol`); upstream sending not found | policies kubespec |
| Images | `cr.agentgateway.dev/controller:v1.8.1`, `cr.agentgateway.dev/agentgateway:v1.8.1` (inferred; multi-arch UNVERIFIED) | helm reference |
| Argo Rollouts | v1.11.0, `install.yaml` | github.com/argoproj/argo-rollouts |
| Gateway API plugin | argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi v0.18.0, asset `gatewayapi-plugin-linux-amd64`; documented by agentgateway at .../integrations/ci-cd/argo | plugin releases |
| k3d | v5.9.0, default image `rancher/k3s:v1.32.5-k3s1`, asset `k3d-linux-amd64` + `checksums.txt` | k3d-io/k3d |

## Findings that shape the design

1. Weights are standard HTTPRoute fields, so the Argo Rollouts plugin works unchanged; the harness proves the observed split, not just the field.
2. No documented trusted-proxy setting exists, so the harness must prove, not assume, that the edge derives the client address only from `CF-Connecting-IP` through a transformation policy. Behaviour with an absent source header is unverified and is a live test.
3. Upstream PROXY v2 is probably absent. S26.1 treats it as a client-switch check whose result may be `UNSUPPORTED`; it is not blocking (issue text).
4. Real Cloudflare and cloudflared do not exist yet and nothing may touch a cloud account. The tunnel is emulated by a stand-in client pod in a `cloudflared` namespace; the real tunnel is verified later (S3.x / first serve).
5. k3s ships an embedded NetworkPolicy controller, so namespace-source admission is testable on k3d.
6. Host has docker, kubectl, helm, no k3d; CI installs k3d by pinned version and checksum.
