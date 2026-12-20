# Epics and stories: S7.1 (#444)

One epic (E7 slice S7.1), four implementation stories. Stories A and B are
independent; C needs A and B; D needs C. All are local static work on
`target-1`, `<no-environment>`.

## Story A: helm-unittest pin and plugin installation

Files: `platform/versions.yaml`, `scripts/platform_versions.py`,
`tests/unit/test_platform_versions.py`, `tests/unit/test_platform_versions_cli.py`,
`tests/fixtures/platform/policy/pass/real-cert-manager-style-v-prefix.yaml`,
`tests/fixtures/platform/policy/fail/PV030-schema-location-suffix.yaml`,
`docs/platform-versions.md`.

- Add the `helm-unittest` pin (architecture 4).
- Generalise `_TOOL_URLS` to member/destination tuples, add `only` to
  `install_tools` (the #785 `--only` parameter), keep the S4.1 `ci` flow on helm and kubeconform only.
- Acceptance:
  - A1: `uv run python scripts/platform_versions.py check` passes with the new pin.
  - A2: removing the `helm-unittest` block gives PV001; `version: latest`
    gives PV030; a missing `linux-arm64` checksum gives PV030 (T14).
  - A3: `install_tools(..., only=("helm-unittest",))` writes exactly
    `helm-plugins/unittest/plugin.yaml` (0644) and `untt-<arch>` (0755); a
    checksum mismatch on any requested tool raises `ToolError` and writes
    nothing (all archives verified first); a `plugin.yaml` version other than
    the pin raises `ToolError`.
  - A4: the S4.1 `ci` flow requests only the helm and kubeconform URLs.
  - A5: 100 percent line and branch coverage of `scripts/platform_versions.py`.
  - A6: `test_committed_policy_fixtures_pass` and the `fixtures` stage pass;
    the `install-tools` CLI test passes
    `--only helm,kubeconform,helm-unittest` and asserts the three URLs.

## Story B: library chart and consumer fixtures

Files: `charts/vilna-service/**`, `tests/charts/vilna-service-consumer/**`.

- Chart, schema, helpers, dispatcher, ServiceAccount (architecture 1 to 3).
- Valid fixtures: `minimal.yaml`, `full.yaml` (tag, commonLabels, annotations,
  global), `no-serviceaccount.yaml`.
- Invalid fixtures with headers: `missing-name.yaml`,
  `missing-image.yaml`, `missing-image-digest.yaml`, `unknown-key.yaml`,
  `bad-digest.yaml`, `bad-name.yaml`, `bad-label-value.yaml`,
  `repository-with-tag.yaml`.
- helm-unittest suites: `serviceaccount_test.yaml` (T1, T5, T7, T8, T9, T17, T18) and
  `schema_test.yaml` (`failedTemplate` with `errorPattern` for T2 to T6 and T17).
- Acceptance:
  - B1 (AC1): `helm template` of `minimal.yaml` renders one ServiceAccount.
  - B2 (AC2): each invalid fixture fails with its key name in stderr.
  - B3: `helm unittest` and `helm lint --strict` (library and consumer) pass
    with the pinned helm 3.22.1 and helm-unittest 1.3.0.

## Story C: helper, Make target and workflow

Files: `scripts/platform_library_chart.py`,
`tests/unit/test_platform_library_chart.py`, `Makefile`,
`.github/workflows/platform-library-chart.yml`,
`tests/unit/test_platform_workflow_contracts.py`, `docker-compose.yml`
(`charts` service), `tests/pulumi/test_delivery_contracts.py`.

- Steps LC001 to LC009 (architecture 5), Make target and workflow (6).
- Acceptance:
  - C1: `make test-library-chart` exits 0 on the branch.
  - C2: unit tests cover every LC finding path (T12, T13), tool failure exit 3,
    usage exit 2, stray non-`.yaml` fixtures (T13), the isolated Helm environment,
    the rebuilt work tree and the `kubeconform-cache/` reset (T16), with 100 percent line and branch coverage; no network.
  - C3: the workflow contract test passes; `make test-dispatch-guards`,
    actionlint and yamllint pass.
  - C4: the Make target has `.PHONY` and one `## ` help line.

## Story D: documentation and evidence

Files: `docs/vilna-service-chart.md`, `charts/vilna-service/README.md`,
`specs/issue-444-vilna-service-chart/run-summary.md`.

- Acceptance:
  - D1: the doc covers the values key, the schema, a thin service chart
    example, how to add a component and a test, and `make test-library-chart`.
  - D2: run-summary records each check with exit code and source SHA.

## Ordering and parallelism

A and B can run in parallel (no shared files). C consumes A's `only`
parameter (it passes `CHART_TOOLS`) and B's fixtures. D last. One implementer (Sonnet) runs them in
order on this branch; an independent Opus reviewer checks the result.

## Traceability

| Requirement | Stories | Tests |
| --- | --- | --- |
| AC1, S71-FR1 to FR8 | B | T1, T7 to T11, T18, B1, B3 |
| AC2, S71-FR3, FR4, FR9 | B, C | T2 to T6, T17, T13, B2 |
| S71-FR10, FR12, NFR2, NFR4, NFR5, NFR7 | C | T10 to T13, T15, C1 to C4 |
| S71-FR11, NFR1 | A | T14, A1 to A5 |
| S71-FR13 | D | D1 |
| S71-NFR3 | A, C | A5, C2 |
| S71-NFR6 | all, C | no credentials in any step; `test_docker_compose_charts_service_has_no_credentials` pins the `charts` service mounts |

## Deferred to S7.2

- T8 selectorLabels subset: once the Rollout exists, assert that `vilna-service.selectorLabels` is a subset of the pod template labels and equals `spec.selector.matchLabels` (accepted deferral, FR/NFR review of 11bbd3e).
