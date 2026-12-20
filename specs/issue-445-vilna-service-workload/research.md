# Research: S7.2 Rollout, Service, HPA, PDB and probes (#445)

Date: 2026-12-20 (Asia/Tbilisi). Source baseline: `claude/epic-montalcini-53c904`
on `origin/main` 99fb010 (S7.1, PR #783, merged).

## Inputs

- Story S7.2 in `specs/issue-307-k8s-native-platform/epics.md` and issue #445
  (identical text). Traces FR-41 and FR-43.
- FR-43 (issue-307 prd.md, area H): 2 replicas in prod and 1 in test; PDB;
  hostname spread; startup, readiness and liveness probes where liveness does not
  depend on downstream services; `preStop` and a grace period longer than drain
  plus endpoint removal; canary `maxUnavailable: 0` with AnalysisRuns.
- Architecture (issue-307): "Replicas per service: 2 in prod (spread by
  hostname), 1 in test (canary runs as a surge pod)"; three nodes run test and
  prod namespaces; R5 asks for slow scale-down and drain budgets; pod admission
  (S6.x) requires digest pins, requests, non-root and a read-only root
  filesystem; ADR-38 shadow canary steps and `trafficRouting` are S37.x.
- S7.1 obligations: `specs/issue-444-vilna-service-chart/epics-stories.md`
  "Deferred to S7.2" (T8 selector subset through the Rollout) and
  `docs/vilna-service-chart.md` "Notes for later stories" (pod-level
  `automountServiceAccountToken` must not override `false`).
- S7.1 harness: `scripts/platform_library_chart.py` LC001 to LC009; LC007 runs
  kubeconform `-strict` with only the pinned yannh core schemas.

## Experiments (pinned helm 3.22.1, helm-unittest 1.3.0, kubeconform 0.8.0)

Tools were installed with `uv run python scripts/platform_versions.py
install-tools --only helm,kubeconform,helm-unittest` (sha256 verified) into the
session scratch directory. A prototype of the library and consumer (scratch
only, not committed) used the design in architecture.md.

| # | Question | Observation |
| --- | --- | --- |
| E1 | What does `helm template` emit for the prototype with `minimal.yaml`? | 4 documents: PodDisruptionBudget, ServiceAccount, Service, Rollout, in that order. Helm sorts the documents of one template by its kind install order and puts unknown kinds (Rollout) last. The dispatcher order is not the output order. |
| E2 | Does LC007 accept a Rollout today? | No. kubeconform `-strict` with the pinned yannh locations reports `Rollout website failed validation: could not find schema for Rollout`, exit 1. |
| E3 | Does a local CRD schema location fix it? | Yes. Adding `-schema-location <dir>/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json` after the pinned locations gives `Valid: 4` for `minimal.yaml` and `Valid: 10` for the overrides and test renders, exit 0. The yannh 404 falls through to the local file. |
| E4 | Must the CRD schema be converted? | Yes. With the raw `openAPIV3Schema` a Rollout with `spec.strayField`, `enableServiceLink` and a container key `bogus` passes (`Valid: 4`). After adding `additionalProperties: false` to every non-root object that has `properties` (the kubeconform `openapi2jsonschema` rule), kubeconform reports all three keys as `additional properties ... not allowed`. |
| E5 | Does the Rollout CRD cover the fields used? | Yes. v1.10.2 `rollout-crd.yaml` has `lifecycle.preStop.sleep.seconds`, `topologySpreadConstraints[].matchLabelKeys`, `nodeTaintsPolicy` and `automountServiceAccountToken` in the pod template. It has no `format: int-or-string` (int-or-string fields use `anyOf`), so no format rewrite is needed. |
| E6 | Do the core schemas accept the other objects? | Yes. PDB `unhealthyPodEvictionPolicy: AlwaysAllow`, `autoscaling/v2` HPA with `behavior` and a Rollout `scaleTargetRef`, the Service and the ConfigMap pass the pinned 1.34.0 strict schemas. |
| E7 | Schema error texts (Helm 3.22.1) | `at '/probes/liveness': additional properties 'host' not allowed`; `... 'exec' not allowed`; `... 'tcpSocket' not allowed`; `at '/probes/liveness/path': 'http://user-service:8080/healthz' does not match pattern '...'` (same for `//user-service/healthz`, `/healthz/../proxy`, `/healthz?deps=all`); `at '/probes/liveness/port': got number, want string`; `at '/probes': missing property 'liveness'`; `at '/canary': additional properties 'maxUnavailable' not allowed`; `at '/canary/steps/0': maxProperties: got 2, want 1`; `at '/config/WORKERS': got number, want string`; `at '/ports': minItems: got 0, want 1`; `at '/ports/0/name': 'HTTP_1' does not match pattern`. |
| E8 | Template `fail` texts | `Error: execution error at (vilna-service-consumer/templates/all.yaml:1:3): vilna-service: <message>`. helm-unittest `failedTemplate.errorMessage` matches the message exactly. |
| E9 | Can a consumer remove a default with `null`? | Yes. `probes.liveness: null` in consumer values deletes the library default and fails with `missing property 'liveness'`. |
| E10 | Does a `oneOf` of `{sleep}` and `{exec}` work for `preStop`? | No. With a library default `preStop.sleep` and a consumer `preStop.exec`, Helm coalesces both keys into one map. The render fails with `'oneOf' failed, none matched ... additional properties 'exec' not allowed`. The consumer would have to write `sleep: null`. |
| E11 | helm-unittest 1.3.0 multi-document behaviour | `hasDocuments` counts all documents and ignores `documentSelector`. `containsDocument` with `any: true` passes when the kind exists and fails when it is absent. `containsDocument` with `any: true, not: true` passes when the kind exists (inverted); it is not used. A test-level `documentSelector` on an absent kind fails with `document not found`; with `skipEmptyTemplates: true` the assertion passes vacuously. `isSubset` works on label maps. |
| E12 | Do the S7.1 suites survive more documents? | No. 8 of 27 cases fail (`hasDocuments` count 1, `isKind` and `equal` on every document). They must be scoped with `documentSelector` and the counts updated; no assertion is dropped. |
| E13 | `helm lint --strict` | Passes on the library with `ci/lint-values.yaml` and on the staged consumer with `minimal.yaml` (only the existing `icon` and `values.yaml` INFO lines). |

## Rollout CRD source evidence

| Item | Value |
| --- | --- |
| Releases (GitHub API) | v1.11.0 published 2026-12-09 (11 days old, fails the 14-day rule); v1.10.2 published 2026-11-04 (46 days old on 2026-12-20). |
| Chosen | v1.10.2, tag commit `be8a6221c6c9751cd14497f31a2cb3c33690375a` |
| File | `manifests/crds/rollout-crd.yaml`, 572633 bytes, 8700 lines, `controller-gen` v0.19.0, CRD `rollouts.argoproj.io`, version `v1alpha1` |
| sha256 | `1562decc7b3720c31cbe382eeb62b6fbfd236f8e81a1f98644a9774d1e7d7933` (same bytes from the tag URL and the commit URL) |
| Commit URL | `https://raw.githubusercontent.com/argoproj/argo-rollouts/be8a6221c6c9751cd14497f31a2cb3c33690375a/manifests/crds/rollout-crd.yaml` |
| datreeio/CRDs-catalog | `argoproj.io/rollout_v1alpha1.json` last updated by commit `15e9b72701ce617b0ac15da611a7fb2e54b980dd` on 2026-04-19 ("Update argo-rollouts to v1.9.0"); it lags the chosen version. |
| Release asset `rollout_cr_schema.json` | 3.9 MB `definitions` bundle for editors, not a kubeconform schema, and not listed in `argo-rollouts-checksums.txt` (which covers only the kubectl plugin). |

`platform/versions.yaml` pins no Argo Rollouts version yet. The controller
add-on is another story.

## Options considered

### kubeconform and the Rollout kind

1. **Vendor the upstream CRD byte for byte, verify its sha256, convert it at
   run time (chosen).** Provenance is checkable against the tag. The CRD
   version is explicit. No network for CRDs. The PV rules and
   `platform_versions._kubeconform_argv` stay unchanged. Cost: about 40 lines
   of Python and a 572 KB test asset. The asset lives at
   `tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml`: hosted Qlty
   runs yamllint (default `indent-sequences`) with no exclude for a
   `tests/charts/crds/` path, while its global `exclude_patterns` already
   hold `**/vendor/**`. The file must stay byte-exact, and `.qlty/qlty.toml`
   is protected, so the path moves instead of the config (readiness gate
   round 1, finding 1). `make test-yaml` does not cover `tests/`.
2. Vendor a datreeio/CRDs-catalog JSON at a pinned commit. Rejected: it is
   v1.9.0, and its derivation from upstream cannot be checked with one hash.
3. Fetch a pinned remote schema URL from `platform/versions.yaml`. Rejected:
   a new pin type means new PV rules and a network dependency for the check.
4. `-skip Rollout`, or `-ignore-missing-schemas`. Rejected: the main object
   would not be validated.
5. Use the raw `openAPIV3Schema` without conversion. Rejected by E4: typos pass.

### `preStop` shape

1. **Flat `lifecycle.preStop.seconds` plus optional `exec.command`
   (chosen).** Coalescing keeps working (E10). `seconds` is the sleep length,
   or the time budget of the exec command, so one grace rule covers both.
2. `oneOf {sleep} | {exec}`. Rejected by E10.

### Replicas with an HPA

1. **HPA opt-in; when on, `spec.replicas` is omitted and `minReplicas =
   replicas` (chosen).** The HPA owns the count. Argo CD would otherwise
   re-apply `spec.replicas` on every sync and fight the HPA.
2. Keep `spec.replicas` with the HPA. Rejected: Argo CD self-heal resets the
   scaled count, which flaps the Rollout.

## Risks

- The Argo Rollouts add-on story must pin the same version, or refresh the
  vendored CRD and its hash in the same pull request.
- helm-unittest 1.3.0 `containsDocument` `not` semantics (E11) may change in a
  later plugin version; tests use counts plus positive presence instead.
- The structural probe rule cannot see what the service's handler does. A
  liveness handler that calls the database is still possible; service review
  owns that.
