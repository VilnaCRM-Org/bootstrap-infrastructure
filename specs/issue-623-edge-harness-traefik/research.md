# Research: S26.1 k3d edge harness, Traefik re-plan (issue #623)

Sources were checked on 2026-12-18 by a read-only research agent. It read the GitHub tags `traefik/traefik@v3.8.3` and `traefik/traefik-helm-chart@v43.3.1`, Gateway API `v1.7.0` and the official Traefik documentation. Each claim is marked **[V]** (verified in source or docs) or **[U]** (unverified or inferred). Every [U] item is carried into the PRD risk list and the live run (story T7). None of them is stated as fact anywhere in this bundle.

## Decision record OQ-EDGE (S26.5)

| Field | Value |
| --- | --- |
| Decision | The edge gateway for the website on the Contabo k3s cluster is **Traefik**, not agentgateway. |
| Owner | Product owner (S26.5 is a human-only decision) |
| Date | 2026-12-17 |
| Amended issue #623 acceptance | Given a k3d cluster with Traefik (Gateway API), when a Rollout shifts weights 25, 50 and 100, then traffic splits accordingly. Given a request through cloudflared with `CF-Connecting-IP`, the backend sees the real client address, and a header from another source is not trusted. PROXY v2 passthrough is a client-switch check. |
| Consequence for this harness | The harness keeps its structure, probes, evidence format, runner hardening, blocking/non-blocking split and verdict precedence. The edge-specific parts are replaced: pins, install, Gateway manifests, header contract, exposure switches and PROXY switch. |

## Note: agentgateway was evaluated and is not chosen

The first harness iteration evaluated agentgateway v1.8.1. The bundle is `specs/issue-623-edge-harness/` (PRD criteria H1 to H13). The evidence is `specs/issue-623-edge-harness/evidence/report.{json,md}`, from CI run 49956490726 at `330f1eb`. Its edge verdict was `pass`. agentgateway could copy `CF-Connecting-IP` into `X-Real-IP` with a CEL transformation, and it supported downstream PROXY v2 in strict mode. Its findings were "NetworkPolicy is the only trust boundary" (H5b) and "listener drops invalid certificate" (H12). Upstream PROXY v2 was unsupported. The owner chose Traefik for S26.5 anyway. The old bundle and its evidence stay unchanged as the historical record. This bundle does not re-argue the choice.

## Traefik facts

### Versions, chart and Gateway API

| Fact | Value | Mark | Source |
| --- | --- | --- | --- |
| Traefik release | v3.8.3 (2026-12-17); v3.7 line at v3.7.23 | [V] | github.com/traefik/traefik/releases |
| Helm chart | v43.3.1 (2026-12-17); `appVersion` v3.8.2, so v3.8.3 needs `image.tag: v3.8.3` | [V] | traefik-helm-chart tag v43.3.1, `Chart.yaml` |
| Chart pin | Classic Helm repository `https://traefik.github.io/charts`, chart `traefik`, version `43.3.1`. The archive `traefik-43.3.1.tgz` has sha256 `dab046af32b64911ab9be7f5406aefef7547f6a47b226362967c56577a9d4142`. | [V] resolved read-only by the coordinator on 2026-12-18 | repo `index.yaml`, downloaded archive |
| Image pin | `traefik:v3.8.3`, index digest `sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7` | [V] resolved read-only by the coordinator on 2026-12-18 | registry manifest |
| Image ID form seen by containerd (index digest or platform digest) | not observed | [U] | settled in the live run |
| Gateway API version | v3.8.2 and v3.8.3 pin `sigs.k8s.io/gateway-api v1.7.0`; docs: "supports Standard version v1.7.0" | [V] | `go.mod`; doc.traefik.io kubernetes-gateway provider |
| Standard channel is enough | TLSRoute is served as `v1` in v1.7.0 `standard-install.yaml` (`v1alpha2` deprecated, not served); Traefik `features.go` puts TLSRoute and TCPRoute in the standard set | [V] | gateway-api v1.7.0; `pkg/provider/kubernetes/gateway/features.go` |
| CRDs | The chart does not ship Gateway API CRDs; `crds/` holds only `traefik.io` and hub CRDs. The existing pinned v1.7.0 `standard-install.yaml` stays. | [V] | chart `EXAMPLES.md`, `crds/` |
| GatewayClass | Rendered by the chart: name `gatewayClass.name` (default `traefik`), `controllerName: traefik.io/gateway-controller` | [V] | `templates/gatewayclass.yaml` |
| Chart Gateway | `gateway.enabled` renders a Gateway `traefik-gateway`. The harness disables it and owns its own Gateway `edge`. | [V] | `templates/gateway.yaml` |
| Values keys | `providers.kubernetesGateway.enabled`, `providers.kubernetesGateway.gatewayClass` (v3.8+), `gatewayClass.{enabled,name}`, `gateway.enabled`, `ports.<ep>.{port,exposedPort,expose.default,hostPort,proxyProtocol,http.aliasHeadersStrategy}`, `service.spec.type`, `deployment.replicas`, `podDisruptionBudget.{enabled,minAvailable}`, `image.tag` | [V] | chart `values.yaml` v43.3.1 |
| Chart label set on Deployment, Service and pods | `app.kubernetes.io/name=traefik`, `app.kubernetes.io/instance=<release>-<namespace>` | [U] | inferred from chart helpers; confirm with `helm template` |
| `image.tag` with a digest suffix | not checked; the chart derives the proxy version from the tag | [U] | |

### Model: listeners, entryPoints, exposure

- **One shared Deployment.** Traefik does not create a Deployment or Service per Gateway. One Helm-managed Deployment serves every Gateway. [V]
- **Listener ports are entryPoint container ports.** The docs say "Gateway listener ports must match the configured EntryPoint ports". `entryPointName()` matches `listener.port` against the container port (8000/8443), not the Service `exposedPort` (80/443). A mismatch gives listener `Accepted=False`, reason `PortUnavailable`. [V]
- An HTTP listener skips an entryPoint that has HTTP TLS config, so `websecure` cannot back an HTTP listener. [V]
- An extra listener needs an extra `ports.<name>` entry. The chart fails rendering if a listener port is not a declared `ports.*.port`. [V] The dedicated passthrough port 8444 is a design choice. [U: that it avoids HTTPS/TLS ambiguity on one entryPoint]
- **`Gateway.spec.infrastructure.parametersRef` breaks the Gateway.** `kubernetes.go` says "Traefik supports no infrastructure parameters" and sets `Accepted=False`, reason `InvalidParameters`. It must not be set. [V]
- Exposure, replicas and PDB come from Helm values and are shared by all Gateways. These are `service.spec.type` (default LoadBalancer), `ports.<ep>.hostPort`, `deployment.replicas` and `podDisruptionBudget`. [V]
- With a ClusterIP Service, `providers.kubernetesGateway.statusAddress.service` copies an empty `loadBalancer.status`. Whether the Gateway still reports `Programmed=True` without an address is not tested. [U]
- k3d already starts k3s with `--disable=traefik@server:0`, so the k3s-bundled Traefik never runs next to the harness release. [V in `_k8s_edge_spike_cluster.py`]

### Client address (H3, H4, H5)

The entryPoint `forwardedHeaders` middleware (`pkg/middlewares/forwardedheaders`) behaves as follows [V]:

1. When RemoteAddr is not in `trustedIPs` and `insecure=false` (the defaults), it deletes every managed header. These are `X-Forwarded-{For,Proto,Host,Port,Server,Uri,Method,Prefix,Tls-Client-Cert,Tls-Client-Cert-Info}`, `X-Scheme` and `X-Real-Ip`, including the underscore variants.
2. It then sets `X-Real-Ip = RemoteAddr` when the header is empty. The proxy appends RemoteAddr to `X-Forwarded-For`.
3. It does **not** strip the RFC 7239 `Forwarded` header. It does not touch `CF-Connecting-IP`.
4. `ports.<ep>.http.aliasHeadersStrategy` (`delete` or `reject`) handles alias spellings such as `X_Real_IP`. Traefik logs a warning when it is unset.

Options for copying `CF-Connecting-IP` into `X-Real-IP` [V unless marked]:

| Option | Result |
| --- | --- |
| `forwardedHeaders.trustedIPs` | CIDR only. In k3d all pods share 10.42.0.0/16, so it cannot single out the `cloudflared` namespace [U by reasoning]. Trusting the tunnel would also keep any client-forged `X-Real-IP`/XFF. Keep it empty. |
| HTTPRoute `RequestHeaderModifier`, Headers middleware `customRequestHeaders` | Static values only, no copy or template. Both can **remove** a header. |
| ExtensionRef to a `traefik.io` Middleware | Needs `providers.kubernetesCRD`. An invalid ref makes the rule answer 500. No middleware copies one header into another. |
| `ipAllowList` | Works on RemoteAddr or XFF. Cannot copy and cannot scope to a namespace in k3d. |
| Local Yaegi plugin | Could set `X-Real-IP` from `CF-Connecting-IP`. It is an extra moving part, not proven, and rejected here [U]. |

**Conclusion:** Traefik cannot copy `CF-Connecting-IP` into `X-Real-IP` natively. The contract changes so that the backend reads `CF-Connecting-IP` (see PRD).

### Weights (H2, H6)

- `loadWRRService` builds a WRR over `backendRefs[].weight`. `wrr.go Add` ignores weight <= 0, so a 0-weight backend gets nothing. [V]
- Each Traefik replica runs its own EDF WRR. Configuration reload is event-driven (`throttleDuration` 0s by default). [V] How long a weight change takes to reach both replicas is not measured. [U]
- Plugin `rollouts-plugin-trafficrouter-gatewayapi` v0.18.0 is controller-agnostic. Its `provider-status.md` lists Traefik as tested (Traefik 3.7.0, API 1.5.1, plugin 0.13.0). [V] Traefik 3.8 with plugin 0.18 is not listed. [U] The plugin patches only weights. Whether it keeps a rule's `filters` (the `Forwarded` removal) is not documented. [U]

### PROXY protocol and TLS (H7, H12)

- **H7a downstream:** `ports.<ep>.proxyProtocol.trustedIPs` (or `insecure`) is supported [V]. A trusted source gets go-proxyproto policy `USE`: the header is optional, and v1 and v2 are auto-detected. An untrusted source gets `IGNORE`, so its PROXY bytes are parsed as garbage HTTP. [V `server_entrypoint_tcp.go`] A trusted PROXY source replaces RemoteAddr, which flows into `X-Real-Ip`. [V] **There is no strict mode** that rejects a trusted connection without a header. [V by the USE policy]
- **H7b upstream:** not available through Gateway API. HTTP `ServersTransport` has no `proxyProtocol` field. `ServersTransportTCP.proxyProtocol` exists, but only `IngressRouteTCP` can attach it, not the Gateway provider. [V] Real cloudflared has no documented PROXY-to-origin option. [U]
- **H7c TLSRoute passthrough** is supported. It needs a listener with `protocol: TLS` and `tls.mode: Passthrough`, plus TLSRoute `v1`. `HTTPS`+`Passthrough` is rejected with `UnsupportedProtocol`. [V code; the docs show only Terminate] How Traefik answers an SNI that matches no TCP router (reset, or its default certificate) is not verified. [U]
- **H12 malformed Secret:** `getTLSCert` parses the certificate. Bad PEM gives listener `ResolvedRefs=False`, reason `InvalidCertificateRef`, plus `Programmed=False`, reason `Invalid`, and the listener is not served. When another listener is valid, the Gateway stays `Accepted=True`/`Programmed=True` with reason `ListenersNotValid`. [V] Whether the websecure entryPoint then answers with the Traefik default certificate is not verified. [U] Rotation of a valid Secret without a restart is expected from the event-driven provider, but its timing is not measured. [U]

### Other unverified items carried as live-run risks

- **[U]** k3s's embedded kube-router NetworkPolicy controller allows kubelet probes to Traefik (`ping` on the `traefik` entryPoint, port 8080) while the edge NetworkPolicy admits only `cloudflared`. The agentgateway run worked with the same policy.
- **[U]** Changing the Service type through `helm upgrade` from LoadBalancer back to ClusterIP succeeds. The API server must drop the allocated `nodePort`s. Helm 4 defaults to server-side apply.
- **[U]** A Host header with a port (`www.edge-spike.test:80`) matches the route hostname.
- **[U]** With `ports.<ep>.hostPort` on one node, the chart's default rolling-update strategy (surge 1) leaves a Pending pod unless `updateStrategy.rollingUpdate` is set to `maxSurge: 0, maxUnavailable: 1`.
- **[U]** Pod-to-ClusterIP traffic in k3d keeps the client pod IP, with no SNAT. Then `X-Real-IP` at the backend equals the stand-in pod IP.
- **[U]** Go keeps underscore header names, and `aliasHeadersStrategy: delete` removes `X_Real_IP` and `X_Forwarded_For` before the backend sees them. The echo backend (whoami, Go) must also show underscore headers that are sent to it directly. If it does not, the alias case cannot be demonstrated (see PRD H4 case 3 and its positive control).
- **[U]** A rolling restart of two Traefik replicas loses no requests without extra lifecycle tuning (`transport.lifeCycle.requestAcceptGraceTimeout`).

## Sources

GitHub releases of traefik/traefik and traefik/traefik-helm-chart. Traefik v3.8.3 files: `pkg/provider/kubernetes/gateway/{kubernetes,httproute,tlsroute,features,annotations}.go`, `pkg/middlewares/forwardedheaders/forwarded_header.go`, `pkg/server/server_entrypoint_tcp.go`, `pkg/server/service/loadbalancer/wrr/wrr.go` and `pkg/config/dynamic/{middlewares,http_config,tcp_config}.go`. Chart v43.3.1: `values.yaml`, `templates/gateway{,class}.yaml`, `EXAMPLES.md`. Also gateway-api v1.7.0 `standard-install.yaml` and rollouts-plugin-trafficrouter-gatewayapi v0.18.0 `docs/provider-status.md`. Docs: https://doc.traefik.io/traefik/reference/routing-configuration/kubernetes/gateway-api/ and https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/cloudflared-parameters/origin-parameters/
