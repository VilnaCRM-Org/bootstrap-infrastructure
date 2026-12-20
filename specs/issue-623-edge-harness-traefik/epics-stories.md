# Epics and stories: S26.1 on Traefik (issue #623, amended)

Epic E26-H2: re-point the k3d edge harness to Traefik.

**Rules for all stories.**
- Stories T0 to T6 share `scripts/_k8s_edge_spike_*.py` and the unit tests, so they run **sequentially** with one implementer (Sonnet) at a time. The sandbox has no k3d.
- Each story ends with its listed sandbox validation green. Implementers preserve concurrent edits and never touch `specs/issue-623-edge-harness-traefik/{attempts.json,attempts.lock,initialization-evidence-*.json}`.
- Implementers run the unit suite with at most 4 workers. pytest-xdist is not installed, so the scoped run is single-process.
- The sandbox command for every code story is:
  `uv run pytest tests/unit/test_edge_spike_*.py --cov=scripts --cov-branch --cov-report=term-missing`. It must show 100% for every `_k8s_edge_spike_*` module and `k8s_edge_spike.py`.
- Before handing over, also run `make edge-spike-render` and `make test-coverage` (100%).
- **Green after every story.** Each story leaves the sandbox command, `make edge-spike-render` and `make test-coverage` green on its own.
- **Deletions are not batched.** T1 is additive. A file, pin or symbol is deleted only in the story that removes its last consumer. That story owns every module, fake and test that the deletion breaks.
- **Pushing.** After T0 the harness still runs agentgateway end to end, so T0 may be pushed alone. T1 to T6 leave the live harness half converted, so they are pushed together. A live `Edge Spike (k3d)` result on an intermediate T1 to T5 head is not evidence.
- T7 is the only runtime story. Its evidence is the `Edge Spike (k3d)` CI job.

## T0. CodeRabbit round-1 fixes (harness-neutral, first)

**Files owned:** `scripts/_k8s_edge_spike_{phases,probes,verdicts,report,pins}.py`, `tests/unit/test_edge_spike_{run,probes,runner,verdicts,pins}.py`, `tests/unit/edge_spike_fakes.py`. Phase tests live in `test_edge_spike_run.py`, `test_edge_spike_probes.py` and `test_edge_spike_runner.py` today; keep that placement.

| # | Location | Acceptance (Given / When / Then) |
| --- | --- | --- |
| 1 | phases `canary_cases`, `abort_case`, `phase_apps_weights` (~436/471) | Given a measured FAIL at the 25 step, when the wait or promote for the 50 step raises, then H2 keeps the 25 FAIL case and adds an INCONCLUSIVE case `weight 50: interrupted: <error>`. Given the canary cases completed, when `abort_case` raises, then the canary cases are kept and an INCONCLUSIVE `abort: interrupted` case is added. The status is FAIL whenever a measured FAIL exists. `RunInterrupted` (signals) is still re-raised. |
| 2 | phases `phase_exposure` (~844), run `PHASES` | Given H9 computed FAIL, when an H10 switch or the final reset to base raises, then the report shows H9 FAIL and H10 INCONCLUSIVE with the error. H9 and H10 are separate phase entries; H10's boundary includes its reset. |
| 3 | probes `loop_script`, `sample_versions` (~151) | Given a response body `version=v2` with curl exit 0 and HTTP 503, or a curl failure, then it counts as an error and never as `v2`. Each iteration runs `curl -sS --max-time T -H ... -w '\n@@status@@ %{http_code}' URL; rc=$?; printf ' %s\n@@end@@\n' "$rc"`. The curl exit code comes from the shell's `$?`; curl's `%{exitcode}` is not used. The frame is `<body>\n@@status@@ <http code> <curl exit>\n@@end@@`. The body is classified only for exit 0 and HTTP 200. A frame without a parsable status line counts as an error. The literal `error` marker is gone, so `version=v2error` cannot be counted. |
| 4 | verdicts `evaluate_weight_step` (~159-167), `evaluate_abort` (~181-187) | Given route weight 0 at the 25 step and 10 failed requests, then FAIL ("HTTPRoute canary weight 0, expected 25"). Given the correct route weight and failed requests, then INCONCLUSIVE. Given a missing route weight where it is required, then FAIL before the traffic guard. Abort: weight not 0 is FAIL even with errors. |
| 5 | verdicts `evaluate_exposure` (~355) | Precedence after the switch-state and control checks: (a) any closed probe answered (`ok` or `tls_error`) gives FAIL, even when the other closed probe is `error`; (b) otherwise, any closed probe with kind `error` (exec failure) gives INCONCLUSIVE; (c) otherwise, PASS only when both closed probes are `refused` or `timeout`. No closed probes gives INCONCLUSIVE. Tests: both blocked gives PASS; one blocked plus one `error` gives INCONCLUSIVE; one `ok` plus one `error` (mixed case) gives FAIL; one `tls_error` plus one `refused` gives FAIL; empty gives INCONCLUSIVE. |
| 6 | report `write_report`, `rerender` | Given a write, then `report.json.tmp` and `report.md.tmp` are written, `report.incomplete` is created, both files are replaced with `os.replace`, and the marker is removed last. Given a failure between the replacements (fake), then the marker remains. Given the marker exists, `rerender` raises a clear error and the CLI `report` exits 2. (Documenting the marker belongs to T6, which owns the docs.) |
| 7 | pins `IMAGE_LINE` (~23), `render_file` | Given `image: nginx # note`, then PinError (no tag). Given `image: nginx:latest # x`, then PinError. Given `image: "repo/app:1.2@sha256:<64hex>" # pinned`, then accepted. Image fields are read from the parsed YAML documents, recursing into containers and initContainers, list items and nested mappings; only string-valued `image` keys are checked. The line regex is removed. |
| 8 | tests for H4 | Given the H4 forged-with-`CF-Connecting-IP` case, then the recorded probe argv in `FakeRunner.calls` contains, in this order and with this exact case, one `-H` argument per pair: `CF-Connecting-IP: 203.0.113.20`, `X-Real-IP: 198.51.100.1`, `x-REAL-ip: 198.51.100.4`, `X-Forwarded-For: 198.51.100.2`, `x-forwarded-for: 198.51.100.5, 198.51.100.6`, `Forwarded: for=198.51.100.3`, `FORWARDED: for="[2001:db8::bad]"`. Assert against the argv form `echo_probe` really builds (separate `-H` and value items), not a re-joined string. |

**Validation:** the sandbox command above; `make edge-spike-render`; `make test-coverage`. **CI:** unit and coverage jobs green. No live run is needed: the harness behaviour on agentgateway is unchanged apart from stricter counting.

## T1. Traefik pins, manifests and Helm values (additive)

**Files owned:**
- `tests/k3d/edge-spike/versions.json`: add the `traefik` block; keep every `agentgateway` key.
- `tests/k3d/edge-spike/manifests/{10-gateway,30-routes}.yaml`: rewritten in Traefik form.
- New `tests/k3d/edge-spike/values/**`.
- `scripts/_k8s_edge_spike_pins.py`: add `render_values`, the `parametersRef` render guard and the `traefik.image` and `traefik.image_digest` checks.
- `scripts/k8s_edge_spike.py`: `render` also renders `values/`.
- `tests/unit/test_edge_spike_pins.py`, `tests/unit/test_edge_spike_run.py` (render output assertions) and `tests/unit/edge_spike_fakes.py`: `fake_pins` gains `traefik.chart.sha256`.
- Nothing is deleted. `40-policy.yaml`, `variants/`, `80-gateway-params.yaml`, `switches/` and the `agentgateway` pins stay, because `cluster.py`, `phases.py` and `pins.py` still use them.

**Pins (prerequisite closed; resolved read-only by the coordinator on 2026-12-18):**
- `traefik.chart`: `name` `traefik`, `repo` `https://traefik.github.io/charts` (a classic Helm repository, not OCI), `version` `43.3.1`, `sha256` `dab046af32b64911ab9be7f5406aefef7547f6a47b226362967c56577a9d4142` (the sha256 of `traefik-43.3.1.tgz`).
- `traefik.gateway_class` `traefik` (needed by the rewritten `10-gateway.yaml`); `traefik.version` `v3.8.3`; `traefik.image` `traefik:v3.8.3`; `traefik.image_digest` `sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7` (index digest).

**Acceptance:**
- Given the pins (agentgateway and traefik both present), when `k8s_edge_spike render` runs, then every committed manifest and every values file renders. Runtime values are redacted.
- Given a missing `traefik.*` pin, then the error names the key.
- Given a Gateway document with `spec.infrastructure.parametersRef` (test fixture), then render fails with "parametersRef is not supported by Traefik". The rewritten `10-gateway.yaml` passes the guard. (`80-gateway-params.yaml` holds AgentgatewayParameters, not a Gateway, so the guard does not touch it.)
- Given `10-gateway.yaml`, then the listener ports are 8000, 8443 and 8444, the GatewayClass is `@{traefik.gateway_class}`, and there is no `infrastructure`.
- Given `30-routes.yaml`, then every `apps` and `website` rule has the `RequestHeaderModifier` removing `Forwarded`.
- Given the base values, then they set `image.tag`, `kubernetesGateway`, `gatewayClass` `traefik`, `gateway.enabled: false`, ClusterIP, 2 replicas, PDB `minAvailable: 1`, `aliasHeadersStrategy: delete` on `web` and `websecure`, and the `tlspass` port 8444. They do not set `forwardedHeaders.trustedIPs`.
- Given the overlays, then they exist for `loadbalancer`, `lb-local`, `hostport` (with `maxSurge 0`) and `proxy-protocol` (with `@{runtime.tunnel_cidr}`).
- Where network exists, `helm template` of the verified chart with base values plus each overlay succeeds. The rendered Deployment and Service labels are recorded in the story notes and become `EDGE_SELECTOR` in T2.

**Validation:** sandbox command (green, no test deleted); `make edge-spike-render`; `make test-coverage`; yamllint through the existing quality target if one covers the directory.

## T2. Install and discovery

**Files owned:**
- `scripts/_k8s_edge_spike_cluster.py`, `scripts/_k8s_edge_spike_run.py` (install, H1 evidence).
- `scripts/_k8s_edge_spike_phases.py`: the `GATEWAY_LABEL` import (~18) and `proxy_pod_ids` (~534) switch to `EDGE_SELECTOR`.
- `tests/k3d/edge-spike/versions.json`: delete the agentgateway install pins `agentgateway.{version,namespace,gateway_class,crds_chart,chart}`. `agentgateway.policy_variant` stays until T5.
- `tests/unit/edge_spike_fakes.py`: `fake_pins` lines ~70-71, helm install simulation, label selector.
- `tests/unit/test_edge_spike_runner.py`, wherever the selector, install or fake changes break it. This includes the `install_agentgateway` and `pull_chart` tests (~529-571), `image_digests` (~599-601: it expects only the whoami image, and must now include the Traefik image) and `edge_deployment` (~658: its name is now the release name, not `edge`).
- `tests/unit/test_edge_spike_pins.py`: required-pin list ~74-75.
- `tests/unit/test_edge_spike_run.py` and `tests/unit/test_edge_spike_probes.py`, wherever the selector or install simulation change breaks them.

**Deletions in this story (last consumer removed here):**
- In `cluster.py`: `install_agentgateway` and the agentgateway branch of `pull_chart` (~335-368); `GATEWAY_LABEL`; the `BASE_MANIFESTS` entries `80-gateway-params.yaml` (~38) and `40-policy.yaml` (~43). Their CRDs are no longer installed. The files themselves stay until T4 and T5.
- The agentgateway install pins listed above.

**Acceptance:**
- Given the fake runner, when `install_all` runs, then the calls are, in order: Gateway API CRDs (sha256 checked), namespaces, `helm pull traefik --repo https://traefik.github.io/charts --version 43.3.1 --destination <dir>` (archive sha256 checked; no `helm repo add`, no direct download), `helm upgrade --install traefik <tgz> --namespace edge --values <base> --reset-values --wait --timeout 5m`, wait GatewayClass `traefik` Accepted, then Rollouts, then base manifests.
- `deploy_base` waits for Gateway `edge` Accepted and the `traefik` Deployment rollout, not for Programmed.
- Every kubectl and helm argv passes `validate_argv` with no runner change. `pull` is already allowed, and `--repo`, `--version` and `--destination` are long, non-override flags. There are no short flags for helm. A unit test proves that a `helm repo add` argv is still refused.
- Given a chart archive with the wrong sha256, then H1 FAIL before any Helm install.
- Given a Traefik pod image ID without the pinned digest, then H1 FAIL "image digest differs from pin".
- Given listener conditions, then H1 evidence lists them, Programmed included.
- `edge_service`, `edge_deployment` and `edge_pods` use `EDGE_SELECTOR`. `pod_ip` returns `status.podIP` and raises a clear error when it is missing.
- `proxy_pod_ids` in `phases.py` uses `EDGE_SELECTOR`. No `GATEWAY_LABEL` remains in `scripts/` or `tests/`.

**Validation:** sandbox command; `make test-coverage`.

## T3. Header contract (H3, H4, H5b)

**Files owned:**
- `scripts/_k8s_edge_spike_verdicts.py` (header rules, alias case).
- `scripts/_k8s_edge_spike_phases.py` (header, netpol, bypass and re-check phases, alias control).
- `scripts/_k8s_edge_spike_run.py` (`PHASES` keys, H4 completeness check at finalisation).
- `tests/unit/test_edge_spike_{verdicts,run,probes}.py`.
- `tests/unit/edge_spike_fakes.py`. The simulator needs: the stand-in pod IP (`get pod probe -n cloudflared`); the alias control echo from `other` to `apps-stable` (configurable: all, some or no aliases shown); the case 4 `http_probe` outcome from `other` under the edge policy (blocked, answered, error); echo responses for `phase_headers_recheck` that keep or lose the `Forwarded` filter; and the `cf-connecting-ip`-based H5b echo.

**Acceptance (unit, each case positive and negative):**
- H3 IPv4/IPv6: `cf-connecting-ip == [value]` gives PASS. A missing, altered or two-valued header gives FAIL. `forwarded` present gives FAIL.
- H3 absent: no `cf-connecting-ip` gives PASS. One present gives FAIL.
- H3 malformed and comma list: unchanged pass-through gives PASS with the "does not validate" finding.
- Peer check: `x-real-ip == [peer]` gives no finding. Any other value or a missing header gives the peer finding with the status unchanged.
- H4 leaks: a forged marker in `x-real-ip`, `x-forwarded-for`, `forwarded`, `x_real_ip`, `X_Forwarded_For` (name normalisation) or `cf-connecting-ip` gives FAIL with the leaking header named.
- H4 case 4 (`evaluate_forged_source_blocked`): refused or timeout with passing controls gives PASS. HTTP answered gives FAIL. Failed controls or an exec error give INCONCLUSIVE.
- H4 case 3 (`evaluate_alias_case`):
  - Definition of "aliases arrive": each alias header sent by the control appears in the control echo with its own marker value. The control sends `X_Real_IP: 198.51.100.7` and `X_Forwarded_For: 198.51.100.8`. Names are compared case-insensitively, with `_` treated as `-`.
  - A leak of an alias value through the edge gives FAIL.
  - All aliases arrive in the control and there is no leak: PASS.
  - Only some arrive, or none arrive: FINDING "alias headers not demonstrable: <names not shown>" (never PASS).
  - Control `None` gives INCONCLUSIVE.
  - Unit tests: a control echo showing only `x_real_ip` (with its marker) gives FINDING naming `X_Forwarded_For`. A control echo showing both names but with a wrong value for one gives FINDING. A control echo showing both with their markers, and no leak, gives PASS.
  - There is no `reject` fallback and no HTTP 400 rule.
  - The control probe runs in `phase_headers` from `other` to `apps-stable` before case 3, before any backend policy.
- H4 case 5 is produced by `phase_headers_recheck`, which runs after the website weights, and merges into H4.
- No-echo guard: `observed=None` (non-200, non-JSON or curl failure) gives INCONCLUSIVE. One negative unit test per group: H3 (each case shape), H4 cases 1, 2, 3 and 5, the alias control, and H5b.
- Phase keys: `phase_headers` is `("H3", "H4")`, `phase_netpol` is `("H5a", "H4")`, `phase_headers_recheck` is `("H4",)`.
  - A fake raising inside `phase_netpol` gives H5a and H4 INCONCLUSIVE ("phase error").
  - A fake raising inside `phase_headers_recheck` gives H4 INCONCLUSIVE, while other H4 FAIL cases stay FAIL through `worst()`.
- Run-level completeness test: H4 evidence lists the five case names `forged with CF-Connecting-IP`, `forged without CF-Connecting-IP`, `forged alias headers`, `forged CF-Connecting-IP from other` and `forged after canary`. Removing any one (fake phase result) gives H4 INCONCLUSIVE with `missing case: <name>`. With a FAIL case present, H4 stays FAIL.
- The completeness check runs where results are finalised: in `execute`, after `execute_cluster` returns and before `report_document`. It also runs on the interrupted path. Test: a run interrupted (fake signal) after `phase_headers` produced H4 cases 1 to 3 as PASS gives a report with H4 INCONCLUSIVE, not PASS.
- H5b: `cf-connecting-ip == [forged]` gives FINDING "NetworkPolicy is the only trust boundary". Not forwarded gives PASS. No echo gives INCONCLUSIVE.
- `HEADER_CASES` includes the alias case. Phases read the stand-in pod IP once and pass it in.

**Validation:** sandbox command; `make test-coverage`.

## T4. Exposure through Helm overlays (H9, H10, H11)

**Files owned:**
- `scripts/_k8s_edge_spike_phases.py` (exposure and restart).
- `scripts/_k8s_edge_spike_cluster.py` (`helm_edge`).
- `tests/k3d/edge-spike/manifests/80-gateway-params.yaml` (deleted).
- `tests/unit/edge_spike_fakes.py`: the `params` simulation ~240, ~344, ~394-411, ~502 and the `LB_PARAMS` set ~44, replaced by a Helm overlay simulation.
- `tests/unit/test_edge_spike_probes.py`: `set_parameters` and switch-order tests ~218, ~453-485.
- `tests/unit/test_edge_spike_runner.py` (~651).
- `tests/unit/test_edge_spike_pins.py`: AgentgatewayParameters assertions ~109-137.
- `tests/unit/test_edge_spike_run.py`.

**Deletions in this story:** `patch_parameters` and `set_parameters` (including the `agentgateway.dev` ref ~697), the `edge-*` parameter names in `SWITCH_SHAPES`, and the file `80-gateway-params.yaml`.

**Acceptance:**
- `set_exposure(h, overlay)` issues exactly one `helm upgrade --install ... --values base [--values overlay] --reset-values --wait`. It returns `None` when Helm fails, so the switch is UNSUPPORTED (H10) or "not applied" (H9). Otherwise it settles and observes the shape.
- H9 compares against `base` (ClusterIP) and `loadbalancer`.
- H10 runs `hostport` and `lb-local`, each after a reset to base, and ends with a reset to base inside its own boundary (keeps T0 item 2).
- No `kubectl patch gateway` remains.
- H11 restarts `deployment/<name from EDGE_SELECTOR>` and reads the PDB from namespace `edge`.

**Validation:** sandbox command; `make test-coverage`.

## T5. PROXY, passthrough and TLS (H7a, H7b, H7c, H12)

**Files owned:**
- `scripts/_k8s_edge_spike_{phases,verdicts,probes,report,run,pins}.py` (the relevant functions).
- `tests/k3d/edge-spike/versions.json` (delete `agentgateway.policy_variant`, so the `agentgateway` block is gone).
- Deleted manifests: `tests/k3d/edge-spike/manifests/{40-policy.yaml,variants/,switches/}`.
- `tests/unit/edge_spike_fakes.py`: the proxy-protocol simulation ~317, ~337, the `X-Edge-Source` echo ~476, the AgentgatewayPolicy CRD skeleton ~550, and the passthrough port ~495.
- `tests/unit/test_edge_spike_pins.py`: template names ~55-56, policy-variant tests ~297-310.
- `tests/unit/test_edge_spike_run.py`: CRD check ~347.
- `tests/unit/test_edge_spike_{verdicts,probes}.py`.

**Deletions in this story (last consumers):**
- `PROXY_SWITCH` (~93), `backend_schema_keys` on `agentgatewaypolicies.agentgateway.dev` (~660), and the `x-edge-source` reading in `phases.py`.
- `DEFAULT_VARIANT`, `POLICY_MANIFEST` and `policy_variant_path` in `pins.py`, and the `switches/` and `variants/` globs in `template_paths`.
- The files listed above.

**Acceptance:**
- H7a: the overlay `proxy-protocol` is rendered with `tunnel_cidr = <stand-in pod IP>/32`. A refused Helm upgrade gives UNSUPPORTED.
  - Accept probe from the stand-in: backend `x-real-ip == 203.0.113.77` gives PASS, otherwise FAIL.
  - Untrusted probe from `other`:
    - an HTTP 4xx answer from the edge (the PROXY bytes parsed as a bad request) gives PASS;
    - an echo whose `x-real-ip` is not `203.0.113.77` gives PASS;
    - an echo with `x-real-ip == 203.0.113.77` gives FAIL;
    - no echo gives INCONCLUSIVE (no HTTP response at all, nc failure or timeout, or HTTP 200 with a non-JSON body). One unit test per branch.
  - Strict: plain answered gives FINDING "no strict PROXY mode: a trusted source may omit the header"; rejected gives PASS; NOT_TESTED unless accept passed.
  - The phase always reverts to base in a `finally`.
- H7b: `NOT_APPLICABLE = "N/A"` with the reason text. A `proxyProtocol` key in the `serverstransports.traefik.io` spec schema gives INCONCLUSIVE "field appeared; re-evaluate". `worst()` ignores `N/A` beside other statuses. The report and the rerender accept `N/A`.
- H7c: the probe port is 8444. Unknown SNI refused or TLS error gives PASS. Another certificate (organisation not the backend's) gives FINDING. A probe error that is not a rejection (for example a failed exec) gives INCONCLUSIVE. The backend certificate on unknown SNI gives FAIL.
- H12 malformed: `ResolvedRefs=False` and served fingerprint none or not the previous one gives FINDING (detail names the served certificate). Previous kept gives PASS. No condition gives FAIL.
- After this story no `agentgateway` key, file or identifier remains in `tests/k3d/edge-spike/versions.json`, `tests/k3d/edge-spike/manifests/**`, `tests/k3d/edge-spike/values/**`, `scripts/_k8s_edge_spike_*.py` or `tests/unit/*edge_spike*`. A unit test checks exactly these paths, case-insensitively. It builds its search needle as two joined parts so the test file itself holds no literal match and needs no self-exclusion; T6's repo-wide grep therefore finds only the explanatory sentence. `tests/k3d/edge-spike/README.md` belongs to T6 and is covered by T6's repo-wide check.

**Validation:** sandbox command; `make test-coverage`.

## T6. Report text, docs and CI contract

**Files owned:** `scripts/_k8s_edge_spike_report.py` (`CRITERIA` titles, `LIMITS`), `docs/edge-spike.md`, `tests/k3d/edge-spike/README.md`, `tests/unit/test_edge_spike_*` (report rendering), `tests/pulumi/test_edge_spike_workflow.py` (only if a contract changes).

**Acceptance:**
- Docs and README say Traefik v3.8.3 (chart 43.3.1), describe the header contract (backend reads `CF-Connecting-IP`), the Helm overlays and the [U] list from `research.md`.
- They document the `report.incomplete` marker: what it means, that `make edge-spike-report` refuses while it exists, and that a run interrupted during report writing leaves it.
- A repo-wide check finds no `agentgateway` outside `specs/` and git history, except one explanatory sentence per doc (`docs/edge-spike.md` and the README), matched case-insensitively. They link `specs/issue-623-edge-harness-traefik/prd.md`, and keep one sentence noting that agentgateway was evaluated in `specs/issue-623-edge-harness/`.
- The report limits include the Traefik trust-boundary sentence.
- The workflow path filter still covers `values/`. The structural workflow tests pass.

**Validation:** sandbox command; `uv run pytest tests/pulumi/test_edge_spike_workflow.py`; `make test-coverage`; markdown lint if a docs target exists.

## T7. Live run in CI, tuning and evidence

**Files owned:** manifests and values under `tests/k3d/edge-spike/` (tuning only); the matching small code changes with tests; `specs/issue-623-edge-harness-traefik/evidence/{report.json,report.md,README.md}`.

**Acceptance:**
- Given a k3d cluster with Traefik (Gateway API), when the Rollout shifts weights 25, 50 and 100, then traffic splits within the bands (H2 PASS).
- Given a request through the cloudflared stand-in with `CF-Connecting-IP`, then the backend sees that address in `CF-Connecting-IP` (H3 PASS). A header from another source is not trusted (H4 and H5a PASS).
- H4 case 3 is reported as observed. If the direct control shows no aliases, H4 is FINDING "not demonstrable" and the edge verdict is `inconclusive`. This is recorded honestly and not tuned away. Contract clause (b) is marked confirmed or not confirmed in the evidence README.
- PROXY v2 is recorded as a client switch (H7a any status, H7b `N/A`).
- The committed report has a status for every criterion H1 to H13 and a derived verdict, from a strict-tools CI run on the PR head with `dirty: false`.
- Every [U] item from `research.md` that the run settles is recorded in the evidence README as confirmed or changed. Every tuning change has a unit test.

**Validation:** CI `Edge Spike (k3d)` artifact. A local `make test-edge-spike` is allowed only when no other k3d or E2E run is active, and is not the evidence.

## Order and trace

Order: T0, T1, T2, T3, T4, T5, T6 (code only, sandbox, each green on its own), then T7 (CI). Deletions by story: T2 removes the agentgateway install code and pins and the two `BASE_MANIFESTS` entries; T4 removes `80-gateway-params.yaml` and the parameters patching; T5 removes `40-policy.yaml`, `variants/`, `switches/`, the policy-variant code and the last pin.

| Requirement | Stories |
| --- | --- |
| H1 | T1, T2, T7 |
| H2 | T0, T7 |
| H3, H4, H5b | T1 (route filter, alias values), T3, T7 |
| H5a, H13 | T3 (H4 case 4), T7 |
| H6 | T1, T7 |
| H7a to H7c, H12 | T1, T5, T7 |
| H8 | T0 (pair), T5 (`N/A`), T6 |
| H9, H10, H11 | T0, T1, T4, T7 |
| N1 | T1, T2 |
| N2 | T0 to T6 |
| N3, N4 | unchanged; checked in T6 |
| N5 | T6 |
| N6 | T1 |
| N7 | T7 |
| N8 | T0 |
