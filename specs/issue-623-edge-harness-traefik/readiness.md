# Readiness: S26.1 on Traefik (issue #623, amended)

An independent gate review (`claude-router:gate`, pass 1) returned **REVISE**. All of its findings were addressed in this revision:

| Gate finding | Resolution |
| --- | --- |
| A phase error could drop H4 case 4 or 5 | `phase_netpol` is keyed `("H5a", "H4")` and the re-check `("H4",)`. A run-level completeness check covers the five H4 case names. T3 has tests for a raising phase and for a missing case. |
| The no-echo guard was not restated | PRD (contract, H3, H4, H5b) and T3: `None` gives INCONCLUSIVE, with a negative test per group |
| Alias case 3 could pass vacuously | Direct positive control from `other` to `apps-stable`; FINDING "not demonstrable" when the aliases do not arrive; clause (b) marked [U]; `reject` fallback dropped |
| The curl exit-code method was ambiguous | The shell `$?` is used, not `%{exitcode}` (architecture and T0 item 3) |
| Pins were open | Chart and image pins filled in; fetch method chosen (`helm pull --repo`, no runner change) |

A second gate pass (re-check) also returned **REVISE**. Its findings were addressed as follows:

| Gate finding (re-check) | Resolution |
| --- | --- |
| T1 deleted files and pins that T2, T4 and T5 still use | T1 is additive. Deletions moved to the story that removes the last consumer: T2 (install code and pins, `BASE_MANIFESTS` entries), T4 (`80-gateway-params.yaml`, parameter patching), T5 (`40-policy.yaml`, `variants/`, `switches/`, policy-variant code, last pin). "No agentgateway remains" is checked in T5 and T6. Each story owns the fakes and tests its deletions break and must leave the sandbox suite green. Deletion schedule added to architecture.md. |
| T3 did not own the fakes it needs | `tests/unit/edge_spike_fakes.py` added to T3 with the needed simulations |
| "Aliases arrive" was undefined | Each sent alias must appear with its own marker (case-insensitive, `_` equal to `-`). Partial arrival is FINDING with the names, never PASS. A test for "only `x_real_ip` shown" was added. |
| H9 precedence for mixed probes | A closed-port answer is FAIL even beside an exec error. INCONCLUSIVE applies only with no answer and at least one error. The mixed case is tested (T0 item 5, PRD H9). |
| The docs clause sat in T0 | Marker documentation moved to T6 |
| Non-blocking: H7a untrusted no-echo | INCONCLUSIVE for no HTTP response or non-JSON 200. An HTTP 4xx from the edge counts as "not honoured" (PASS). |
| Non-blocking: completeness timing | The H4 five-name check runs at finalisation in `execute`, also after an interruption, before the report |

A third gate pass also returned **REVISE**, with two ownership blockers. Both are addressed:

| Gate finding (third pass) | Resolution |
| --- | --- |
| T2 deletes `GATEWAY_LABEL`, but `phases.py` (~18 import, ~534 `proxy_pod_ids`) still uses it | `phases.py` added to T2's owned files and to the T2 deletion-schedule row; T2 acceptance: `proxy_pod_ids` uses `EDGE_SELECTOR`, no `GATEWAY_LABEL` remains. T2 owns `test_edge_spike_runner.py` wherever the selector, install or fake changes break it, including ~599-601 and ~658. |
| T5 "no agentgateway under `tests/k3d/edge-spike/`" conflicts with the T6-owned README | T5 clause and its unit test are limited to `versions.json`, `manifests/**`, `values/**`, `scripts/_k8s_edge_spike_*.py` and `tests/unit/*edge_spike*`. The README is left to T6's repo-wide check. |

## Checklist

| # | Item | Status | Where |
| --- | --- | --- | --- |
| 1 | The owner decision OQ-EDGE / S26.5 and the amended #623 acceptance are recorded verbatim in meaning | done | research.md (decision record) |
| 2 | A short note that agentgateway was evaluated and not chosen, with a pointer to its bundle and evidence | done | research.md |
| 3 | Every Traefik fact is marked [V] or [U]. No [U] item is stated as fact in the PRD or the architecture. | done | research.md; PRD risk table; architecture "[U]" notes |
| 4 | H1 to H13 are redefined with blocking flags and concrete pass/fail evidence. The blocking set is unchanged (H2, H3, H4, H5a, H6, H9). | done | prd.md |
| 5 | Header contract rewritten for Traefik: the backend reads `CF-Connecting-IP`; the entryPoint strips X-headers and aliases; the route filter removes `Forwarded`. | done | prd.md, architecture.md |
| 6 | Honest statement of which forged-header cases are verifiable. Forged X-Real-IP, XFF, Forwarded and alias headers from the stand-in are verifiable. A forged `CF-Connecting-IP` from `other` is refused at network level (verifiable). A forged `CF-Connecting-IP` from the tunnel itself is not verifiable (deferred to S3.1 and S16.11). | done | prd.md H3, H4, H5b |
| 7 | H7b is `N/A` with a reason, not a failure. H7a, H7c, H10, H11, H12 and H13 are non-blocking records. | done | prd.md |
| 8 | `infrastructure.parametersRef` is forbidden and guarded at render time. Exposure, replicas and PDB come from Helm values. | done | prd.md H1/H9; architecture.md |
| 9 | Pins are known: chart `traefik` 43.3.1 from `https://traefik.github.io/charts` (classic Helm repository), tgz sha256 `dab046af32b64911ab9be7f5406aefef7547f6a47b226362967c56577a9d4142`; image `traefik:v3.8.3`, index digest `sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7`. Fetch with `helm pull traefik --repo <url> --version 43.3.1`. The runner allowlist already permits it; `helm repo` stays refused. | closed | epics-stories.md T1/T2; architecture.md (chart fetch) |
| 10 | A per-module code impact list covers every `scripts/_k8s_edge_spike_*.py` module and the tests | done | architecture.md |
| 11 | The CodeRabbit round-1 findings (8) are a first story with testable acceptance | done | epics-stories.md T0 |
| 12 | Stories are ordered and sequential where files overlap. Each has owned files (including the fakes and tests its deletions break), Given/When/Then acceptance and sandbox validation, and is green on its own. T1 is additive, and deletions follow their last consumer. Only T7 needs a cluster (CI). | done | epics-stories.md; architecture.md deletion schedule |
| 13 | No cloud, no AWS, no secrets. `helm pull --repo` avoids writing Helm repository config. | done | prd.md N1 |
| 14 | 100% branch coverage and `make test-coverage` are in every code story | done | epics-stories.md |
| 15 | Evidence location is new and separate from the agentgateway evidence | done | prd.md N7 |

## Verdict

**READY for T0 to T6 (sandbox, code only), pending a fourth gate check.** The pin prerequisite is closed. All three REVISE rounds are addressed above. A fourth gate pass over the story split (T1 to T5 deletions), PRD H4 and T3 should confirm this before T1 starts. T0 does not depend on the re-plan and can start now. T7 depends on CI.

## Open risks (summary; details in prd.md)

1. **Route filter persistence.** It is not documented that the Argo Rollouts Gateway API plugin keeps the `Forwarded` filter when it edits weights. The H4 re-check (case 5) is designed to catch this.
2. **Trust boundary.** Header trust rests on the NetworkPolicy alone (H5b is expected to be FINDING). This is a known property of the Traefik choice, and S3.1 and S16.5 must accept it.
3. **Gateway status.** Gateway `Programmed` may stay False with a ClusterIP Service. H1 therefore requires only `Accepted`.
4. **Helm switches.** Switching the Service type through `helm upgrade` (LoadBalancer to ClusterIP) and the hostPort rolling update may stall. Fallbacks are planned (uninstall and reinstall, `maxSurge 0`).
5. **Chart details.** The chart labels and the `tlspass` entryPoint TLS setting must be confirmed with `helm template`. The image ID digest form (index or platform digest) must be confirmed in CI.
6. **Behaviour outcomes.** The unknown-SNI answer, the malformed-certificate fallback and zero-loss restart are live outcomes. The rules record them without guessing.
7. **Alias headers (clause (b), [U]).** If the echo backend does not show underscore headers, H4 becomes FINDING "not demonstrable" and the edge verdict is `inconclusive`, not `pass`. If `delete` does not remove them, H4 fails. There is no fallback.
8. **PROXY trust.** It uses a /32 stand-in pod IP, which is a harness device. S4.10 must choose a stable trusted source.
