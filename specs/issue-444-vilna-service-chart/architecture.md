# Architecture: S7.1 `vilna-service` skeleton, schema and test harness (#444)

## 1. Layout

```text
charts/vilna-service/                 library chart (type: library)
  Chart.yaml                          name vilna-service, version 0.1.0
  values.yaml                         defaults (serviceAccount.create: true, empty maps)
  values.schema.json                  draft 2020-12 contract, enforced by Helm
  .helmignore                         excludes ci/ and README.md from the package
  README.md                           short pointer to docs/vilna-service-chart.md
  ci/lint-values.yaml                 top-level values for `helm lint` of the library
  templates/_helpers.tpl              name, labels, selectorLabels
  templates/_all.tpl                  vilna-service.all dispatcher
  templates/_serviceaccount.tpl       vilna-service.serviceaccount component
tests/charts/vilna-service-consumer/  thin consumer, shaped like a service chart
  Chart.yaml                          dependency vilna-service 0.1.0, file://../../../charts/vilna-service
  templates/all.yaml                  {{ include "vilna-service.all" . }}
  values/valid/*.yaml                 must render (AC1)
  values/invalid/*.yaml               must fail; line 1 `# expect-error: <text>` (AC2)
  tests/*_test.yaml                   helm-unittest suites
scripts/platform_library_chart.py     helper (ci subcommand)
tests/unit/test_platform_library_chart.py
.github/workflows/platform-library-chart.yml
docs/vilna-service-chart.md
```

Naming deviation from the issue-307 tree: the workflow is
`platform-library-chart.yml` (not `library-chart.yml`) and the helper is
`scripts/platform_library_chart.py`. Both then match the existing
`KUBERNETES_PLATFORM_PATTERNS` in `scripts/deployment_scopes.py`
(`scripts/platform_*.py`, `.github/workflows/platform-*.yml`): they select no
AWS stack and keep execution validation. `charts/` is already covered by
`KUBERNETES_PLATFORM_PREFIXES`; `tests/charts/` falls under the `tests/` rule.
No change to `deployment_scopes.py` is needed.

## 2. Values contract

Consumers write service values under the key `vilna-service:`. Helm then:

- validates that subtree against the library `values.schema.json` on every
  `template`, `lint`, `install` and helm-unittest render (research E1, E5);
- coalesces the library `values.yaml` defaults into it (E2);
- injects `global`, which the schema declares (E3).

Each template binds `{{- $v := index .Values "vilna-service" -}}` once and
passes `(dict "root" . "v" $v)` to helpers. The schema (root object):

| Key | Type | Required | Rule |
| --- | --- | --- | --- |
| `name` | string | yes | `^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$` |
| `image` | object | yes | `additionalProperties: false` |
| `image.repository` | string | yes | `^[a-z0-9]([a-z0-9._-]*[a-z0-9])?(:[0-9]+)?(/[a-z0-9]([a-z0-9._-]*[a-z0-9])?)+$` |
| `image.digest` | string | yes | `^sha256:[0-9a-f]{64}$` |
| `image.tag` | string | no | `^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$` |
| `commonLabels` | object | no | keys are Kubernetes qualified names (optional DNS-1123 subdomain prefix of at most 253 characters with segments of at most 63, then `/` and a name of at most 63); values are label values of at most 63 characters |
| `serviceAccount` | object | no | `additionalProperties: false`; `create` boolean; `annotations` map of strings whose keys follow the `commonLabels` key rule |
| `global` | object | no | Helm-injected |

Only the root, `image` and `serviceAccount` set `additionalProperties: false`,
so a typo there fails with the key name. The maps `commonLabels` and
`serviceAccount.annotations` constrain their keys (`propertyNames`) and values
instead, and `global` is a free-form object. Later stories add keys to this schema; a key used by a
template must exist in the schema (reviewed per story).

## 3. Rendering

`vilna-service.all` renders components in a fixed list. Each component
template returns either an empty string or one YAML document. The dispatcher
joins non-empty results with `---`, so a disabled component leaves no empty
document. In S7.1 the list holds `vilna-service.serviceaccount` only.

Labels (`vilna-service.labels`):

```yaml
app.kubernetes.io/name: <name>
app.kubernetes.io/instance: <.Release.Name>
app.kubernetes.io/managed-by: <.Release.Service>
app.kubernetes.io/part-of: vilnacrm
helm.sh/chart: <.Chart.Name>-<.Chart.Version with + replaced by _>, cut to 63 characters, trailing -._ removed
# plus commonLabels (cannot override the keys above)
```

`.Chart` is the consuming chart, because the library templates run in the
consumer's context. `selectorLabels` is name plus instance.

ServiceAccount: `metadata.name: <name>`, `metadata.namespace:
{{ .Release.Namespace }}` (both quoted), labels, optional annotations,
`automountServiceAccountToken: false`. A null `serviceAccount` means the
defaults. Name and instance label values are quoted.

## 4. Tool pins and installation

`platform/versions.yaml` gains:

```yaml
  helm-unittest:
    version: 1.3.0
    released: 2026-11-27
    adopted: 2026-12-17
    sha256:
      linux-amd64: 086174ce86e866266a70d1144764a8eac7dc04b9825141df09df0900773b040a
      linux-arm64: 166bb056a03bd3d06bd7621157c01a3d386b17461a0a0f776311fe2670346e52
```

`scripts/platform_versions.py` changes, kept minimal:

- `TOOL_NAMES` gains `helm-unittest` (after the merge of #785 it is `("helm",
  "kubeconform", "helm-unittest", "kubectl", "k3d", "kind")`); the existing
  PV001 (required keys, unknown keys) and PV030 (exact version, 14 days,
  per-arch sha256) rules apply unchanged. No major-version rule for
  helm-unittest.
- `_TOOL_URLS` maps each tool to its URL template (with `{os}` and `{arch}`)
  and a tuple of `(archive member, destination relative to dest, mode)`; a
  member of `None` means the download is the binary itself:
  - helm: `{os}-{arch}/helm` to `bin/helm`;
  - kubeconform: `kubeconform` to `bin/kubeconform`;
  - helm-unittest: `plugin.yaml` to `helm-plugins/unittest/plugin.yaml` (mode
    0644) and `untt-{os}-{arch}` to `helm-plugins/unittest/untt-{os}-{arch}`
    (0755);
  - kubectl, k3d and kind (from #785): the download to `bin/<tool>`.
- `install_tools(pins, dest, deps, only=DEFAULT_INSTALL_TOOLS)` installs only
  `only`; `DEFAULT_INSTALL_TOOLS` is `("helm", "kubeconform")`. The S4.1 `ci`
  flow uses that default, so it does not download the plugin, and the
  library-chart helper passes `CHART_TOOLS = ("helm", "kubeconform",
  "helm-unittest")`. The sha256 check precedes any extraction (unchanged).
- Every policy fixture with a `tools:` block carries a valid `helm-unittest`
  entry (dates no later than the tests' `TODAY = 2026-12-17`); without it a
  fail fixture also yields PV001 and no longer tests only its own rule. After
  the merges of #784 and #785 that is 11 files under
  `tests/fixtures/platform/policy/` (see run-summary.md). `tools_block()` and `_archives()` in
  `tests/unit/test_platform_versions_cli.py` and `tools_block` in
  `tests/unit/test_platform_versions.py` gain the entry so `FakeOpener` knows
  the URL.
- All requested archives are downloaded and sha256-verified before any file
  is written, so a mismatch on any tool writes nothing.
- After extraction, the `version` in the plugin's `plugin.yaml` must equal
  the pin, else `ToolError`.
- The `install-tools` CLI installs the tools named by `--only` (default
  `helm,kubeconform`); `helm-unittest` must be named to get the plugin.
  `docs/platform-versions.md` says so, and the CLI test passes
  `--only helm,kubeconform,helm-unittest` and asserts the three URLs. Renovate is unchanged (tool pins are
  refreshed by hand, as documented).

Helm finds the plugin through `HELM_PLUGINS=<out>/tools/helm-plugins`; no
`helm plugin install` and no hook runs.

## 5. Helper `scripts/platform_library_chart.py`

CLI: `ci --repo-root . --output-dir .artifacts/platform-library-chart`. Tools
are always installed fresh and verified; there is no reuse flag. Steps, each producing findings
(`LC0nn <file>: <message>`) instead of stopping early, except tool errors,
which stop the run and print `error: LC0nn <path>: <message>` (exit 3, or 2
for usage errors):

| Code | Step |
| --- | --- |
| LC001 | Install the pinned tools (helm, kubeconform, helm-unittest) into `<out>/tools` (exit 3 on failure). |
| LC002 | Rebuild `<out>/work/consumer` = consumer copy + `charts/vilna-service` unpacked copy (excluding `ci/`). |
| LC003 | `helm lint --strict charts/vilna-service -f charts/vilna-service/ci/lint-values.yaml`. |
| LC004 | `helm lint --strict <work>/consumer -f values/valid/minimal.yaml`. |
| LC005 | Thin check: `templates/` of the consumer holds exactly `all.yaml` whose stripped content equals `{{ include "vilna-service.all" . }}`. |
| LC006 | For each `values/valid/*.yaml`: `helm template` exits 0; render saved to `<out>/render/<name>.yaml`. Any other file in `values/valid/` is a finding. |
| LC007 | kubeconform `-strict -summary` with the pinned `kubernetes_version` and `schema_location` on exactly the renders LC006 wrote in this run; a missing one is a finding. |
| LC008 | For each `values/invalid/*.yaml`: header present, `helm template` exits non-zero, stderr contains the expected text. Any other file in `values/invalid/` is a finding. |
| LC009 | `helm unittest <work>/consumer`. |

Helm runs with isolated `HELM_CACHE_HOME`, `HELM_CONFIG_HOME`, `HELM_DATA_HOME`
under `<out>/helm-home` and `HELM_PLUGINS` under the tools dir, a timeout, and
a closed environment (PATH, HOME, the HELM_* values). Subprocesses use argument
lists, never a shell. Exit codes: 0 pass, 1 findings, 2 usage, 3 tool.

The helper holds an exclusive, non-blocking `flock` on `<out>/.lock` for the
whole run, so a second run on the same output directory exits 3 at once.
Before LC001 it removes `work/`, `render/` and `kubeconform-cache/`, then
recreates `tools/` and `helm-home/`.

The module reuses `platform_versions` for pins loading, tool installation,
HTTPS download and the kubeconform argument rules (import, no copy). All
process and network calls go through an injectable `Deps` so the unit tests
run without network or binaries, with 100 percent line and branch coverage.

## 6. Make and CI

```make
.PHONY: test-library-chart
test-library-chart: ## Lint, render, schema-check and unit-test the vilna-service library chart.
	mkdir -p .artifacts/platform-library-chart
	$(COMPOSE) run --rm $(CHARTS_COMPOSE_SERVICE) uv run python ./scripts/platform_library_chart.py ci \
		--repo-root . --output-dir .artifacts/platform-library-chart
```

`CHARTS_COMPOSE_SERVICE` defaults to `charts`, a profiled Compose service that
mounts only `pyproject.toml`, `uv.lock`, `scripts/`, `platform/`, `charts/` and
`tests/charts/` read-only, plus the output directory. No `.env`, `~/.aws` or
other checkout-local file is visible to the pinned tools.

Not added to `test-battery`, matching `test-platform-versions`: the target
downloads pinned binaries. The unit tests of the helper do run in `test-unit`.

Workflow `.github/workflows/platform-library-chart.yml`: `pull_request` and
`push` to `main`, top-level `permissions: contents: read`, one job
`Lint and test library chart` with `timeout-minutes: 20`, SHA-pinned
`actions/checkout` (same SHA as `platform-versions.yml`) with
`persist-credentials: false`, `make start`, `make test-library-chart`, and an
`always()` upload of `<out>/report.json` with SHA-pinned
`actions/upload-artifact`. It also follows the `platform-versions.yml`
conventions: `concurrency` group
`${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}`
with `cancel-in-progress: true`, `defaults.run.shell: bash`, and no `${{ }}`
expressions inside `run:` blocks. No secrets, no `workflow_dispatch`. A contract test
in `tests/unit/test_platform_workflow_contracts.py` pins these properties.

## 7. Developer use and overlap

The consumer renders only from the staged work copy, because its `file://`
dependency path does not resolve there and no `Chart.lock` is committed.
Run `make test-library-chart`, not `helm unittest tests/charts/...`; the doc
says so. S7.2 extends the existing ServiceAccount component (it lists the
ServiceAccount too) instead of adding a second one.

## 8. Failure and recovery

- Pin or checksum failure: exit 3, nothing installed.
- A future Helm change of error text: LC008 fails with the expected and actual
  text; update the fixture header in the same PR as the pin bump.
- main drift: rebase this branch and re-run the battery.

## 9. Security

No credentials, no cluster, no registry. Only pinned https downloads, verified
before extraction; only named archive members written. CODEOWNERS already
routes `scripts/`, `.github/workflows/`, `Makefile` to @Kravalg.
