# Architecture: S26.1 k3d edge harness on Traefik

This document lists only what changes. The rest of `specs/issue-623-edge-harness/architecture.md` stays in force: data flow, kubeconfig safety, runner abstraction and allowlists, signal-safe cleanup, probe pods, report and verdict, AWS isolation, and coverage placement.

## What is replaced

| Area | agentgateway (current on PR #780) | Traefik (target) |
| --- | --- | --- |
| Pins | `agentgateway.{version,namespace,gateway_class,policy_variant,crds_chart,chart}` | `traefik.{version,image,image_digest,namespace,release,gateway_class,chart.{name,repo,version,sha256}}`. Known values: chart `traefik` 43.3.1 from `https://traefik.github.io/charts`, archive sha256 `dab046af32b64911ab9be7f5406aefef7547f6a47b226362967c56577a9d4142`; image `traefik:v3.8.3`, index digest `sha256:f64656aa6d46c0df3d5fe4640a87de20272bcda164babfb6c4e61b523dfc8ef4`. |
| Install | Two OCI charts into `agentgateway-system`; wait GatewayClass `agentgateway` | One chart `traefik` 43.3.1 into `edge` through `helm upgrade --install` with rendered base values, `image.tag` v3.8.3 and `--reset-values --wait`; wait GatewayClass `traefik` Accepted |
| Gateway API CRDs | v1.7.0 standard | unchanged (the chart ships none) |
| Gateway | `10-gateway.yaml` with `infrastructure.parametersRef`, ports 80/443/8443 | No `infrastructure` block. Listener ports are entryPoint container ports: `http` 8000, `https` 8443 (Terminate, Secret `edge-tls`), `tls-passthrough` 8444 (Passthrough). `allowedRoutes` unchanged. |
| Routes | `30-routes.yaml`, weights only | Same routes. Each `apps` and `website` rule gets `filters: [{type: RequestHeaderModifier, requestHeaderModifier: {remove: [Forwarded]}}]`. TLSRoute stays `v1`. |
| Header policy | `40-policy.yaml` and `variants/` (AgentgatewayPolicy CEL) | Deleted. Replaced by entryPoint values (`aliasHeadersStrategy: delete`, default `forwardedHeaders`) plus the route filter. |
| Exposure, replicas, PDB | `80-gateway-params.yaml` (four AgentgatewayParameters), patched through `parametersRef` | Deleted. Helm values: base plus one overlay per switch, applied with `helm upgrade --reset-values`. |
| PROXY switch | `switches/proxy-protocol.yaml` (AgentgatewayPolicy) | Deleted. Helm overlay `proxy-protocol.yaml` with `@{runtime.tunnel_cidr}`. |
| Edge discovery | Label `gateway.networking.k8s.io/gateway-name=edge` | Chart labels `app.kubernetes.io/name=traefik,app.kubernetes.io/instance=traefik-edge` (constant `EDGE_SELECTOR`, confirmed with `helm template` in T1) |
| H7b probe | AgentgatewayPolicy CRD `spec.backend` | CRD `serverstransports.traefik.io` `spec` property names; result `N/A` |

## Layout after the change

```
tests/k3d/edge-spike/
  versions.json            traefik block replaces agentgateway
  manifests/
    00-namespaces.yaml     unchanged (edge, cloudflared, other, apps, website, argo-rollouts)
    10-gateway.yaml        rewritten (no infrastructure; 8000/8443/8444)
    20-backends.yaml       unchanged
    25-probe-pods.yaml     unchanged
    30-routes.yaml         + RequestHeaderModifier remove Forwarded
    50-networkpolicy.yaml  unchanged (podSelector {} covers Traefik pods)
    60-rollout.yaml        unchanged
    70-rollouts-rbac.yaml  unchanged
    90-tls-fixtures.yaml   unchanged
    95-backend-netpol.yaml unchanged
    (deleted: 40-policy.yaml, 80-gateway-params.yaml, switches/, variants/)
  values/
    traefik-base.yaml      rendered with pins; see below
    overlays/
      loadbalancer.yaml    service.spec.type LoadBalancer (H9 control)
      lb-local.yaml        LoadBalancer + externalTrafficPolicy Local (H10)
      hostport.yaml        replicas 1, hostPort 80/443, rollingUpdate maxSurge 0 maxUnavailable 1 (H10)
      proxy-protocol.yaml  ports.web.proxyProtocol.trustedIPs [@{runtime.tunnel_cidr}] (H7a)
```

### Base values (shape; keys verified against chart values.yaml v43.3.1 in research)

```yaml
image: {tag: "@{traefik.version}"}
providers:
  kubernetesGateway: {enabled: true, gatewayClass: "@{traefik.gateway_class}"}
  kubernetesIngress: {enabled: false}
gatewayClass: {enabled: true, name: "@{traefik.gateway_class}"}
gateway: {enabled: false}
deployment: {replicas: 2}
podDisruptionBudget: {enabled: true, minAvailable: 1}
service: {spec: {type: ClusterIP}}
ports:
  web:       {port: 8000, exposedPort: 80,   http: {aliasHeadersStrategy: delete}}
  websecure: {port: 8443, exposedPort: 443,  http: {aliasHeadersStrategy: delete}}
  tlspass:   {port: 8444, exposedPort: 8444, expose: {default: true}, protocol: TCP}
```

The values never set `forwardedHeaders.trustedIPs` or `insecure`. Whether `tlspass` needs `tls.enabled: false` for a passthrough-only entryPoint is [U] and is settled by `helm template` and the live run. `kubernetesCRD` stays at the chart default, because the CRDs are needed for the H7b schema evidence.

## Header contract mapping

| Contract clause (PRD) | Mechanism | Verified by |
| --- | --- | --- |
| (a) strip forged X-headers, peer in `X-Real-IP` and XFF | entryPoint `forwardedHeaders` defaults | H4 cases 1, 2, 5; H3 peer check |
| (b) [U] alias headers removed | `ports.{web,websecure}.http.aliasHeadersStrategy: delete`; no `reject` fallback | H4 case 3 with its direct positive control; FINDING "not demonstrable" when the control does not show the aliases |
| (c) `Forwarded` removed | HTTPRoute `RequestHeaderModifier.remove` | H3, H4 cases 1 and 5 (after the plugin edits the route) |
| (d) `CF-Connecting-IP` unchanged | Traefik leaves it alone | H3 |
| (e) absent stays absent | Traefik leaves it alone | H3 absent |
| (f) trust boundary | `50-networkpolicy.yaml` | H5a, H4 case 4, H5b (expected FINDING) |

## Exposure switches through Helm

`set_exposure(h, overlay)` replaces `patch_parameters` and `set_parameters`. It renders `values/traefik-base.yaml` and, when set, one overlay into the run workdir; no secrets are involved. It then runs:

```
helm --kubeconfig <tmp> --kube-context k3d-edge-spike upgrade --install traefik <verified chart.tgz>
     --namespace edge --values <base> [--values <overlay>] --reset-values --wait --timeout 5m
```

After that it settles: Traefik rollout, no Pending pods, ServiceLB pods ready or gone. It returns the observed `ExposureShape`, or `None` when Helm refuses. `SWITCH_SHAPES` is keyed by overlay name (`base`, `loadbalancer`, `lb-local`, `hostport`). Only long flags are used (the runner refuses short flags for helm). `pull` uses `--repo <url> --version <chart.version> --destination <dir>`, so no Helm repository config is written.

**Chart fetch.** The chart lives in a classic Helm repository, not an OCI registry. The method is `helm pull traefik --repo https://traefik.github.io/charts --version 43.3.1 --destination <workdir>/charts/traefik`, and then the sha256 of the single `.tgz` is checked against `traefik.chart.sha256` (the existing `pull_chart` check). This needs no runner change:

- `pull` is already in `CLIENT_SUBCOMMANDS["helm"]`.
- `--repo`, `--version` and `--destination` are long flags that are not in `OVERRIDE_FLAGS`.
- The argv still starts with the pinned `--kubeconfig` and `--kube-context` prefix.

`helm repo add` and `helm repo update` are not used: `repo` is not an allowed subcommand, and it would write the user's `repositories.yaml`. `helm pull --repo` writes only Helm's index cache under the allowlisted `HOME` or `XDG_*` cache directory. A direct HTTPS download through `fetch_https` was considered and rejected: the archive URL inside `index.yaml` was not verified, while the repository URL was.

## Deletion schedule

Each deletion lands with the story that removes its last consumer. The sandbox suite therefore stays green after every story.

| Removed | Last consumer | Story |
| --- | --- | --- |
| `install_agentgateway`, agentgateway `pull_chart` use, `GATEWAY_LABEL`, the `BASE_MANIFESTS` entries for `80-gateway-params.yaml` and `40-policy.yaml`, pins `agentgateway.{version,namespace,gateway_class,crds_chart,chart}` | `cluster.py` (~38, ~43, ~335-368), `phases.py` (`GATEWAY_LABEL` import ~18, `proxy_pod_ids` ~534), `edge_spike_fakes.py` ~70-71, runner tests (install ~529-571, `image_digests` ~599-601, `edge_deployment` ~658), pins tests | T2 |
| `80-gateway-params.yaml`, `patch_parameters`, `set_parameters` (`agentgateway.dev` ref ~697) | `phases.py` exposure, fakes `params` simulation, probes, runner and pins tests | T4 |
| `40-policy.yaml`, `variants/`, `switches/proxy-protocol.yaml`, `PROXY_SWITCH` (~93), AgentgatewayPolicy CRD probe (~660), policy-variant code in `pins.py`, pin `agentgateway.policy_variant` | `phases.py`, `pins.py`, fakes, pins and run tests | T5 |

## Phase order (new)

1. H1: preflight, cluster, Gateway API CRDs, namespaces, Traefik (base values), Argo Rollouts, base manifests. Wait for GatewayClass Accepted, Gateway Accepted and `rollout status deployment/traefik`. Record the listener conditions and check the image digest.
2. H6: website path and allowedRoutes.
3. H3 and H4 cases 1 to 3 (stand-in), keyed `("H3", "H4")`. The stand-in pod IP is read once for the peer check. The case 3 positive control (alias headers sent from `other` directly to `apps-stable`, before any backend policy) runs first in this phase.
4. H5a plus H4 case 4 (forged `CF-Connecting-IP` from `other` while the policy is active), keyed `("H5a", "H4")`, so an error here makes H4 INCONCLUSIVE too.
5. H13.
6. H5b (policy removed).
7. H2 apps weights and abort.
8. H6 website weights.
9. H4 case 5 (re-check after the Rollouts), keyed `("H4",)`.
10. H11 rolling restart.
11. H12 rotation and malformed Secret.
12. H7c passthrough on 8444.
13. H7a (overlay `proxy-protocol`, then back to base) and H7b (`N/A`).
14. H9 (own phase, published first).
15. H10 (own phase, own error boundary, ends with a reset to base).

## Per-module impact

| Module | Change | Story |
| --- | --- | --- |
| `scripts/_k8s_edge_spike_pins.py` | Remove the policy-variant logic (`DEFAULT_VARIANT`, `POLICY_MANIFEST`, `policy_variant_path`); simplify `manifest_path`. `template_paths` drops `switches/` and `variants/`. Add `render_values(root, pins, name, runtime) -> str` for `values/` (substitute, parse, require a mapping). Image validation walks parsed YAML for string `image` fields, so a trailing comment cannot hide an untagged or `latest` image (CodeRabbit 7). Pins check `traefik.image` (tag, no `latest`) and `traefik.image_digest` (`sha256:` plus 64 hex). Add a render-time guard that refuses any Gateway with `spec.infrastructure.parametersRef`. Additions land in T1. The policy-variant removal lands in T5, which removes its last consumer. | T0 (images), T1 (add), T5 (remove) |
| `scripts/_k8s_edge_spike_cluster.py` | `GATEWAY_LABEL` becomes `EDGE_SELECTOR`. `BASE_MANIFESTS` drops `80-gateway-params.yaml` and `40-policy.yaml`. `pull_chart` is generalised to `{key}.repo`, `{key}.name`, `{key}.version`. `install_agentgateway` becomes `install_traefik(h)` plus `helm_edge(h, overlay, runtime)`. Namespaces are applied before Traefik. `deploy_base` waits for Gateway Accepted, not Programmed, and records conditions. New helpers: `pod_ip(h, namespace, name)`, `edge_image_ids(h)`, `gateway_conditions(h)`. `helm_edge` and its overlay use land in T4. | T2, T4 |
| `scripts/_k8s_edge_spike_runner.py` | No change expected. Unit tests cover the new helm argv forms (`pull --repo`, `upgrade --values ... --reset-values`). If T7 needs `helm uninstall`, it is added to `CLIENT_SUBCOMMANDS["helm"]` with tests. | T2 (tests), T7 (optional) |
| `scripts/_k8s_edge_spike_run.py` | `install_all` calls `install_traefik`. H1 evidence adds the Gateway and listener conditions and the image digest check (FAIL on mismatch). `PHASES` keys: `phase_headers` `("H3", "H4")`, `phase_netpol` `("H5a", "H4")`, `phase_headers_recheck` `("H4",)`, then separate `("H9",)` and `("H10",)` entries. A completeness check (`finalise_results`) runs in `execute` after `execute_cluster` returns, on every path including interruption, and before `report_document`. It compares the H4 evidence with the five fixed case names (`forged with CF-Connecting-IP`, `forged without CF-Connecting-IP`, `forged alias headers`, `forged CF-Connecting-IP from other`, `forged after canary`). A missing name folds INCONCLUSIVE into H4 with `worst()` and adds the evidence line `missing case: <name>`. | T2, T3, T5 |
| `scripts/_k8s_edge_spike_phases.py` | CodeRabbit 1 (keep measured H2 cases, add an INCONCLUSIVE case for the interrupted step, including when the abort raises) and 2 (H9 and H10 split, H10 boundary covers its reset). `HEADER_CASES` gets the alias case. Header phases pass the stand-in pod IP. `phase_headers` runs the alias positive control first: `echo_probe` from `other` to `http://apps-stable.apps.svc.cluster.local/api` with the alias headers. `phase_netpol` adds H4 case 4 using `http_probe` (outcome, not echo). New `phase_headers_recheck`. `phase_bypass` uses the new rule. The exposure phases use `set_exposure`. The proxy phase uses the Helm overlay with `runtime.tunnel_cidr`, probes from the stand-in and from `other`, and the `serverstransports.traefik.io` schema for H7b. The passthrough port changes to 8444. | T0, T3, T4, T5 |
| `scripts/_k8s_edge_spike_probes.py` | CodeRabbit 3: each loop iteration is `curl -sS --max-time T -H ... -w '\n@@status@@ %{http_code}' URL; rc=$?; printf ' %s\n@@end@@\n' "$rc"`. The curl exit code comes from the shell's `$?`, not from curl's `%{exitcode}` write-out variable. This gives the frame `<body>\n@@status@@ <http code> <curl exit>\n@@end@@`. The body is classified only for curl exit 0 and HTTP 200. `parse_echo` lower-cases header names as today; the `_` to `-` normalisation happens in the verdicts. `proxy_probe` is reused from `other`. | T0, T5 |
| `scripts/_k8s_edge_spike_verdicts.py` | CodeRabbit 4 (route-weight mismatch is checked before the incomplete-traffic guard in `evaluate_weight_step` and `evaluate_abort`) and 5 (H9: refusal or timeout on both closed ports; exec error INCONCLUSIVE; answer FAIL). No-echo guard (today ~255-256) kept for every echo-based rule: `observed is None` gives INCONCLUSIVE in H3, H4 cases 1, 2, 3 and 5, the alias control and H5b. New header rules: `evaluate_header_case(case, observed, peer_ip)` with leak detection over normalised names; `evaluate_alias_case(observed, control, sent)`. Here `sent` is the control's alias name-to-marker map (`X_Real_IP` to `198.51.100.7`, `X_Forwarded_For` to `198.51.100.8`). An alias *arrives* when a control echo header with the same name (case-insensitive, `_` equal to `-`) carries its marker. Outcomes: a leak through the edge gives FAIL; all aliases arrived and no leak gives PASS; some or none arrived gives FINDING "alias headers not demonstrable: <names not shown>"; control `None` gives INCONCLUSIVE. `Forwarded`-absent rule, `CF-Connecting-IP` equality and the peer finding. New `evaluate_forged_source_blocked`. `evaluate_netpol_bypass` reads `cf-connecting-ip`. `evaluate_proxy_protocol` maps strict-plain-accepted to FINDING and adds the untrusted case. New `NOT_APPLICABLE = "N/A"`; `upstream_proxy_result` returns it. `evaluate_passthrough` accepts a non-backend certificate on unknown SNI (finding). `_malformed_case` treats any non-previous served certificate with `ResolvedRefs=False` as dropped (FINDING). `worst()` treats `N/A` like `NOT_TESTED` beside other statuses. Obsolete findings (`XFF carries the peer`, `edge forwards CF-Connecting-IP`) are removed. | T0, T3, T5 |
| `scripts/_k8s_edge_spike_report.py` | CodeRabbit 6: `write_report` writes both files to temporary names in the same directory and sets an incomplete marker, then replaces `report.json` and `report.md`, then removes the marker; `rerender` refuses while the marker exists. `CRITERIA` titles for H3 and H4. `LIMITS` adds "Traefik cannot tie header trust to a namespace; NetworkPolicy is the trust boundary". `N/A` renders. | T0, T6 |
| `scripts/_k8s_edge_spike_tls.py` | none | — |
| `scripts/k8s_edge_spike.py` | `render` also renders `values/` (runtime values redacted); usage and exit codes unchanged | T1 |
| `tests/unit/edge_spike_fakes.py` | Fake JSON for Traefik labels, GatewayClass `traefik`, Gateway listener conditions, the stand-in pod IP, the `serverstransports` CRD and Helm calls | T1 to T5 |
| `tests/unit/test_edge_spike_{pins,runner,probes,verdicts,run}.py` | Updated per story. Exact `-H` argument assertions for the H4 mixed-case duplicate pairs (CodeRabbit 8). | T0 to T6 |
| `tests/pulumi/test_edge_spike_workflow.py`, `.github/workflows/k8s-edge-spike.yml` | No change expected (the path filter `tests/k3d/edge-spike/**` covers `values/`). Re-run the structural tests. | T6 |
| `docs/edge-spike.md`, `tests/k3d/edge-spike/README.md` | Traefik wording, header contract, overlays, unverified list, links to this bundle | T6 |
| `pyproject.toml` | No new module, so no deptry change | — |

## Design decisions

- **Replace, do not branch.** The harness supports one edge. Keeping agentgateway as a selectable variant would double the manifests and the coverage burden for a rejected option. Its evidence remains in git and in the old bundle.
- **Helm values are the only exposure control.** `parametersRef` is refused at render time, so the known `InvalidParameters` failure cannot come back.
- **Helm `--reset-values` on every switch** keeps each state equal to base plus exactly one overlay. This makes the H9 and H10 switches reproducible.
- **PROXY trust is the stand-in pod /32**, not the pod CIDR. This makes the untrusted negative from `other` meaningful. The report states that a /32 is a harness device.
- **Peer mismatch is a finding, not a failure.** `X-Real-IP` and XFF are never trusted under the contract.
- **Sandbox and CI split.** Every story except T7 is provable with unit tests, `make edge-spike-render` and `helm template` (when network is available). T7 is the CI run.
