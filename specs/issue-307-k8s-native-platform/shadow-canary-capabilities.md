# Capability record of the shadow canary (S37.1)

**Decision: the static route of S37.7, not the managed route of S37.6.** The plugin can create the managed route, but the
guard cannot be on that route alone. S37.6 therefore keeps only its steps. They are part of the static variant.

| Part | Version |
| --- | --- |
| Argo Rollouts | v1.10.2, from `platform/addons/argo-rollouts` |
| Gateway API plugin | v0.18.0, same add-on |
| Traefik | v3.8.3, from `platform/addons/edge` |
| Gateway API | v1.7.0, standard channel |
| Kubernetes | k3s v1.34.13 |

Checked on 2026-12-24 in a throwaway cluster in a container, with `tests/k3d/shadow-canary/prove.py` (21 of 21 checks) and
`release.py` (the real chart and image of the website). The pinned digest of the Traefik image could not be pulled there.
The run used the tag `v3.8.3`, whose index has another digest.

## Results

| Capability | Works | Note |
| --- | --- | --- |
| `setCanaryScale` with `replicas: 1` at weight 0 | Yes | Visitors stay on stable |
| `setCanaryScale` with `matchTrafficWeight` | Yes, with care | At weight 0 it **removes** the canary pod. The chart first scales for the first weight |
| `setHeaderRoute` with `managedRoutes`, presence match | Yes | The new rule copies the filters of the visitors' rule |
| The guard on the managed rule only | **No** | The guard would have to be on the visitors' rule too. Every visitor would then need a token |
| `setMirrorRoute` | **No** | The plugin ignores the step without an error |
| `RequestMirror` in an HTTPRoute | Yes | Traefik mirrors. Nothing in the chart uses it |
| Match on the cookie `vilna_ab_bucket` | Yes | As a regular expression on the header `Cookie` |
| Guard: 403 for a wrong token | Yes | The canary never sees the request |
| Guard: header removed for a valid token | Yes | By a second filter, as ADR-38 expects |
| Validation before the route is chosen | **No** | Gateway API runs filters after the match. The ListenerSet and policies that could change this are not in the standard channel |
| `Inconclusive` with `inconclusiveLimit: 0` | Yes | The Rollout pauses with the reason `InconclusiveAnalysisRun` |
| Metric plugin of its own with `Successful`, `Failed` and `Inconclusive` | Yes | With `github-verify` in the real controller |

## Consequences

- **S37.5:** the default of ADR-38, a presence match and a guard. `x-vilna-shadow-verified` has no use, so it is removed
  from every request.
- **S37.7:** built. After an abort the canary Service selects the stable pods again, so the static route never points at
  nothing.
- **S37.6:** no managed route, so no `managedRoutes`, no `ignoreDifferences` for its rules and no
  `RespectIgnoreDifferences=true`. [The chart](../../docs/vilna-service-chart.md) says why that option would be harmful.
- **S37.9:** closes as not applicable, as its story says for a missing `setMirrorRoute`.
- **S37.14:** possible (weights, header and cookie match work), but not built. **Proposal to the owner: drop it.** The flags of draft 904 already serve
  variants per user, and no service needs two versions of its code at the same time. Building it later needs nothing
  that is built now.
- **Not built on purpose:** the fallback Job of T37.4.4, because the plugin works, and the switch to the internal header
  `x-vilna-shadow-verified` of T37.5.3, because validation before the route is not possible.
- **Relay host:** the flag relay of draft 904 has no public host yet. When it gets one, it is a host of the organisation,
  so the header rules of S37.3 hold.

## Rehearsal

`release.py` with the real chart and image of the website, the charts of this repository, their network policies for the
website, and the plugin `github-verify` against a stand-in for GitHub:

| Case | Result |
| --- | --- |
| Good version | One pod is verified while visitors get only the old version. Then 50 percent of them get the new one |
| Wrong token, or a token of the other class | 403, the canary sees nothing |
| Synthetic token | Always the old version |
| Rotation of all tokens during the release | The new token works, the oldest gets 403, no pod restarts. It takes up to 90 seconds |
| Abort by hand at 50 percent | Everybody gets the old version, a request with a token too |
| Smoke text missing | Aborted before the first visitor |
| The run on GitHub fails | `github-verify` is `Failed`, the release is aborted |
| GitHub answers 503 | `Inconclusive`, the release pauses with `InconclusiveAnalysisRun`, visitors stay on the old version |
| Pause younger than 60 minutes, then older (start time moved back by hand) | The reaper does nothing, then aborts |
| Admission policies in `Deny`, with the namespace in `smokeNamespaces` | The smoke Job of the chart is admitted, eleven altered ones are refused |

Two faults of the chart were found this way and fixed: at weight 0 `matchTrafficWeight` removed the verified pod, and
the smoke test ran before the cluster network knew the new pod.

**Not covered:** the search for a token in metrics and logs, Argo CD with self-heal during a canary, Cloudflare, the real
GitHub, `deployed-verify.yml`, a backend behind `api-gateway-service`, and a real sealed Secret in a cluster. The template of the sealed Secret was rendered with
the code of Sealed Secrets v0.41.2.
