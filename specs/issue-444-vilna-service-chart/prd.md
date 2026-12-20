# PRD: S7.1 `vilna-service` skeleton, schema and test harness (#444)

Parent traces: FR-41 (library chart with helm-unittest tests), NFR-28 (one pin
file, thin chart templates). Epic E7, issue #319. Depends on S4.1 (PR #781).

## Functional requirements

| ID | Requirement |
| --- | --- |
| S71-FR1 | `charts/vilna-service/Chart.yaml` declares `apiVersion: v2`, `name: vilna-service`, `type: library`, `version: 0.1.0` and a description. |
| S71-FR2 | Consumers put the service values under the key `vilna-service:`. The library reads them only through that key; library defaults in `values.yaml` merge in by Helm's subchart coalescing. |
| S71-FR3 | `values.schema.json` (JSON Schema draft 2020-12) requires `name` and `image`, requires `image.repository` and `image.digest`, and sets `additionalProperties: false` at the root and in each structured object it defines (`image`, `serviceAccount`). Maps (`commonLabels`, `serviceAccount.annotations`) constrain their keys and values instead, and `global` is declared as a free-form object so that Helm's injected globals pass. |
| S71-FR4 | Value rules: `name` matches the DNS-1123 label pattern `^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$`; `image.repository` is a lower-case registry path with an optional port and no tag or digest; `image.digest` matches `^sha256:[0-9a-f]{64}$`; `image.tag` is optional; `commonLabels` is a map whose keys are Kubernetes qualified names (optional DNS-1123 subdomain prefix of at most 253 characters with segments of at most 63, name of at most 63) and whose values are valid label values of at most 63 characters; `serviceAccount.create` is a boolean (default `true`); `serviceAccount.annotations` is a map of strings whose keys are Kubernetes qualified names. |
| S71-FR5 | `templates/_all.tpl` defines `vilna-service.all`, which renders every enabled component in a fixed order, separated by `---`. In S7.1 the only component is the ServiceAccount. |
| S71-FR6 | `templates/_helpers.tpl` defines `vilna-service.name`, `vilna-service.labels` (`app.kubernetes.io/name`, `app.kubernetes.io/instance`, `app.kubernetes.io/managed-by`, `app.kubernetes.io/part-of: vilnacrm`, `helm.sh/chart`, plus `commonLabels`) and `vilna-service.selectorLabels` (name and instance). `helm.sh/chart` is `<chart name>-<chart version>` with `+` replaced by `_`, cut to 63 characters, with every trailing `-`, `.` or `_` removed. The name and instance label values are quoted strings. |
| S71-FR7 | The ServiceAccount is named `<name>`, carries `namespace: {{ .Release.Namespace }}`, the standard labels, the annotations, and `automountServiceAccountToken: false`. It is not rendered when `serviceAccount.create` is `false`. A null or absent `serviceAccount` means the defaults (`create: true`, no annotations). The name and namespace are rendered as quoted strings, so a name such as `true` stays a string. |
| S71-FR8 | A test consumer chart `tests/charts/vilna-service-consumer/` has the shape of a thin service chart: `Chart.yaml` with the `vilna-service` dependency, `templates/all.yaml` equal to `{{ include "vilna-service.all" . }}`, `values/valid/*.yaml`, `values/invalid/*.yaml` and `tests/*_test.yaml`. |
| S71-FR9 | Every invalid values fixture starts with `# expect-error: <text>`. The helper renders it and passes only if `helm template` exits non-zero and stderr contains `<text>`, which names the missing or wrong key. Any file in `values/valid/` or `values/invalid/` whose name does not end in `.yaml` is an LC006/LC008 finding, so no fixture is skipped silently. |
| S71-FR10 | `scripts/platform_library_chart.py ci` installs the pinned tools, stages the consumer with an unpacked library copy, runs `helm lint --strict` on the library (with `charts/vilna-service/ci/lint-values.yaml`) and on the consumer, renders each valid fixture, runs kubeconform (strict, pinned schemas) on the renders, checks each invalid fixture, checks that the consumer template is the one-line include, and runs `helm unittest`. |
| S71-FR11 | `platform/versions.yaml` gains `tools.helm-unittest` (version 1.3.0, released 2026-11-27, adopted 2026-12-17, sha256 for linux-amd64 and linux-arm64). `scripts/platform_versions.py` validates it with the existing tool rules (PV001, PV030) and installs it as a Helm plugin directory without running plugin hooks. |
| S71-FR12 | `make test-library-chart` runs the helper in the credential-free `charts` Compose service (dev-target image, profiled out of `make start`), which mounts only `pyproject.toml`, `uv.lock`, `scripts/`, `platform/`, `charts/` and `tests/charts/` read-only plus the output directory. The workflow `.github/workflows/platform-library-chart.yml` runs it on `pull_request` and on `push` to `main`. |
| S71-FR13 | `docs/vilna-service-chart.md` explains the values key, the schema contract, how to write a thin service chart, how to add a component and a test, how to run the checks (through `make test-library-chart`, since the consumer renders only from the staged copy), and that S7.2 extends the ServiceAccount component. |

## Non-functional requirements

| ID | Requirement |
| --- | --- |
| S71-NFR1 | Pins: helm and helm-unittest come only from `platform/versions.yaml`; each archive is sha256-verified before extraction; only named archive members are written; no plugin install hook runs. |
| S71-NFR2 | Thinness (NFR-28): the consumer template is exactly the one include line, checked by the helper. |
| S71-NFR3 | Quality: the new and changed Python code keeps 100 percent line and branch coverage and passes ruff, ty, the complexity and security checks that `make test` runs. |
| S71-NFR4 | CI safety: the workflow has `permissions: contents: read`, SHA-pinned actions, a timeout, no secrets, no `pull_request_target` and no manual trigger. |
| S71-NFR5 | Isolation: Helm runs with `HELM_CACHE_HOME`, `HELM_CONFIG_HOME`, `HELM_DATA_HOME` and `HELM_PLUGINS` inside the output directory; the output directory's `work/`, `render/` and `kubeconform-cache/` are removed and `tools/` and `helm-home/` rebuilt on every run, and a symlink at any of those paths is refused. |
| S71-NFR6 | No live infrastructure, no registry push, no cloud credentials. |
| S71-NFR7 | Diagnostics: every failed check prints one line with the check, the file and the tool's first error line; exit codes follow S4.1 (0 pass, 1 findings, 2 usage, 3 tool). |

## Test cases

| Case | Requirement | Type | Given / When / Then |
| --- | --- | --- | --- |
| T1 | AC1, FR3, FR5, FR7 | positive | `values/valid/minimal.yaml` (name, image.repository, image.digest) renders one ServiceAccount; helm-unittest asserts kind, name, labels and `automountServiceAccountToken: false`. |
| T2 | AC2, FR3 | negative | `values/invalid/missing-name.yaml` fails with `missing property 'name'`. |
| T3 | AC2, FR3 | negative | `values/invalid/missing-image-digest.yaml` fails with `missing property 'digest'`. |
| T4 | FR3 | negative | `values/invalid/unknown-key.yaml` fails with `additional properties 'replica' not allowed`. |
| T5 | FR4 | boundary | name of 63 characters passes (unittest); 64 characters and `Web` fail with the `name` path. |
| T6 | FR4 | negative | digest `sha256:ABC` and a repository with `:tag` fail with the key path. |
| T7 | FR7 | positive | `serviceAccount.create: false` renders no document. |
| T8 | FR6 | positive | `commonLabels` appear on the ServiceAccount. The selector-labels subset clause (`selectorLabels` is a subset of `labels`) moves to S7.2, where the Rollout selector consumes it. |
| T9 | FR2, E3 | positive | a consumer that sets `global: {foo: bar}` still renders. |
| T10 | FR10 | lint | `helm lint --strict` passes on the library and on the consumer. |
| T11 | FR10 | conformance | kubeconform strict passes on every valid render. |
| T12 | NFR2 | negative (unit) | a consumer template with any extra content fails the thin check. |
| T13 | FR9 | negative (unit) | a fixture without the `expect-error` header, a fixture that renders, and a fixture whose error lacks the text each produce a finding; a fixture file not ending in `.yaml` is a finding. |
| T14 | FR11, NFR1 | unit | the validator accepts the new pin; a missing `helm-unittest` tool, a floating version or a missing arch checksum is PV001/PV030; a sha256 mismatch exits 3; the plugin dir holds exactly `plugin.yaml` and the binary. |
| T15 | NFR4 | unit | workflow contract test: triggers, permissions, pinned actions, timeout, concurrency, `defaults.run.shell: bash`, no expressions in `run:`, make target. |
| T16 | NFR5 | unit | every Helm call gets exactly the isolated `HELM_CACHE_HOME`, `HELM_CONFIG_HOME`, `HELM_DATA_HOME`, `HELM_PLUGINS`, `PATH`, `HOME` environment; a stale file in `work/`, `render/` or `kubeconform-cache/` is gone after a run, and a symlink at any reset path is refused with the victim untouched. |
| T17 | FR4 | negative/boundary | a label value with a space or over 63 characters, a malformed label key, a malformed annotation key and a 254-character key prefix and a prefix segment of 64 characters fail; a 253-character dotted prefix passes. |
| T18 | FR6, FR7 | boundary/edge | a null `serviceAccount` renders the default ServiceAccount; a name `true` renders as a string; a chart label over 63 characters is cut to 63 and every trailing `-`, `.` or `_` is removed. |

## Risks and mitigations

- main may move before merge: rebase and re-run.
- A future Helm upgrade may change schema error text: the expected text lives in
  fixtures and fails loudly.
