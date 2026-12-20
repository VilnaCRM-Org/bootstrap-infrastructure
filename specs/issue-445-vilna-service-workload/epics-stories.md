# Epics and stories: S7.2 (#445)

One epic (E7 slice S7.2), four implementation stories. All are local static
work on `target-1`, `<no-environment>`. File sets do not overlap.

Local Python commands use the shared environment first:

```bash
export UV_PROJECT_ENVIRONMENT="${HOME}/.venvs/bootstrap-infrastructure"
```

## Story A: values contract and fixtures

Files: `charts/vilna-service/values.yaml`,
`charts/vilna-service/values.schema.json`,
`tests/charts/vilna-service-consumer/values/valid/{test-replicas,overrides,autoscaling}.yaml`,
`tests/charts/vilna-service-consumer/values/invalid/` (the 11 files of
architecture section 7).

- Add the defaults and schema of architecture section 2 exactly (keys, ranges,
  patterns, `$defs.analysisRef`, readiness-only `successThreshold`).
- Write the three valid fixtures and the 11 invalid fixtures with the exact
  headers of architecture section 7. Each invalid fixture starts from
  `minimal.yaml` and changes one thing.
- Acceptance:
  - A1: every object in the schema that has `properties` also has
    `additionalProperties`:
    `jq '[.. | objects | select(has("properties")) | has("additionalProperties")] | all' charts/vilna-service/values.schema.json`
    prints `true`.
  - A2: `uv run pytest -q tests/unit/test_platform_library_chart.py -k header`
    passes (every invalid fixture has a header).
  - A3: with Story B, `make test-library-chart` passes LC006 (6 renders) and
    LC008 (19 invalid fixtures, each failing with its header text).

## Story B: templates and helm-unittest suites

Files: `charts/vilna-service/templates/{_all,_validate,_configmap,_service,_rollout,_hpa,_pdb}.tpl`,
`tests/charts/vilna-service-consumer/tests/*.yaml` (scope the two S7.1 suites;
add the suites of architecture section 7).

- Implement architecture sections 3 and 4, with the exact VS01 to VS09
  messages.
- Scope every S7.1 positive case with `documentSelector: {path: kind, value:
  ServiceAccount}`; update counts to 4 and 3; keep every assertion (T22).
- Write T1 to T18, T24 and T25 as helm-unittest cases. Prove absence with
  exact `hasDocuments` counts plus `containsDocument` `any: true` for each
  expected kind; never use `containsDocument` with `not` (research E11).
- Acceptance:
  - B1 (AC1): the `rollout_test.yaml` and `hpa_pdb_test.yaml` cases for T1
    pass on `minimal.yaml`.
  - B2 (AC2): T2 to T7 pass; each downstream form of architecture section 3
    has one case.
  - B3 (AC3): T8 passes on `overrides.yaml` and T3/T4 reject the downstream
    paths.
  - B4: T16 and T17 (the S7.1 deferrals) pass.
  - B5: `grep -nE '\bnow\b|rand|uuid|lookup' charts/vilna-service/templates/*.tpl`
    prints nothing (T23).
  - B6: with Stories A and C, `make test-library-chart` exits 0 and
    `jq -e '.exit_code == 0 and ([.checks[].findings] | add) == 0' .artifacts/platform-library-chart/report.json`
    succeeds; `grep -c '^kind: ' .artifacts/platform-library-chart/render/minimal.yaml`
    prints 4 and `.../render/autoscaling.yaml` prints 5.

## Story C: Rollout schema for kubeconform, helper and unit tests

Files: `tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml`,
`scripts/platform_library_chart.py`,
`tests/unit/test_platform_library_chart.py`.

- Vendor the upstream file byte for byte from
  `https://raw.githubusercontent.com/argoproj/argo-rollouts/be8a6221c6c9751cd14497f31a2cb3c33690375a/manifests/crds/rollout-crd.yaml`
  into `tests/charts/vendor/` (Qlty's `**/vendor/**` exclude keeps hosted
  yamllint and the other Qlty plugins off it; do not edit `.qlty/qlty.toml`,
  and do not reformat the file).
- Implement architecture section 6 (`CRD_SOURCES`, `CRD_SCHEMA_TEMPLATE`,
  `Context.crd_schemas`, the reset, `_write_crd_schemas`, `_strict`, the extra
  `-schema-location`), including the `CSafeLoader` fallback and the
  `spec.names.kind` pattern.
- Add the autouse synthetic-CRD fixture of architecture section 7; only T19
  and T21 use the real file.
- Replace the hard-coded fixture counts in the existing tests with values
  derived from the committed fixture directories.
- Acceptance:
  - C1: `sha256sum tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml`
    prints `1562decc7b3720c31cbe382eeb62b6fbfd236f8e81a1f98644a9774d1e7d7933`.
  - C2: `uv run pytest -q tests/unit/test_platform_library_chart.py` passes
    with T19 (unit part), T20 and T21.
  - C3: `make test-unit` passes with 100 percent line and branch coverage;
    `make test-quality` passes.
  - C4: `git diff --stat origin/main -- scripts/platform_versions.py platform/versions.yaml Makefile docker-compose.yml .github/workflows`
    prints nothing.
  - C5: with Stories A and B, LC007 reports no finding (`make
    test-library-chart`).
  - C6: after the commit that adds the CRD, `make test-secrets` (gitleaks over
    git history) exits 0.
  - C7: the vendored file is outside every local YAML lint and structural
    scan: `make test-yaml` and `make test-repo-hygiene` exit 0, and
    `grep -n 'tests' Makefile | grep YAML_LINT_PATHS` prints nothing.
  - C8: `grep -n '"\*\*/vendor/\*\*"' .qlty/qlty.toml` prints the existing
    exclude line, and `git diff --quiet origin/main -- .qlty/qlty.toml` exits 0.

## Story D: documentation and evidence

Files: `docs/vilna-service-chart.md`, `charts/vilna-service/README.md`,
`specs/issue-445-vilna-service-workload/run-summary.md`.

- Acceptance:
  - D1: the doc covers S72-FR14: the new keys and defaults, the zero-downtime
    budget, VS01 to VS09, the downstream-probe table, the test profile
    (`replicas: 1`), the HPA and `spec.replicas` rule, coalescing notes (lists
    replace, `null` removes), the CRD schema step with its refresh steps and
    the version-alignment duty, the `crd-schemas/` output, and notes for S7.3
    (EndpointSlice readers will need the token), S7.4 (`metrics.path`,
    AnalysisTemplates, second CRD) and S37.x (`trafficRouting`,
    `setCanaryScale`). The S7.1 sentences that defer work to S7.2 are
    replaced.
  - D2: run-summary records each check below with exit code and source SHA.

## Evidence (after A to D, on the branch head)

Run at most two test runs at a time on this 4-core machine.

```bash
make test-library-chart
jq -e '.exit_code == 0 and ([.checks[].findings] | add) == 0' .artifacts/platform-library-chart/report.json
make test-unit
make test-quality
make test-repo-hygiene
make test-dispatch-guards
make test-secrets   # after the commit that adds the vendored CRD (Story C6)
```

CI: the `Platform Library Chart` workflow (`Lint and test library chart`) and
the existing required checks are green on the pull request head.

## Ordering and parallelism

- A then B by one implementer (Sonnet): B's suites need A's schema and
  fixtures to run; both follow the fixed contract in architecture sections 2
  to 4.
- C by a second implementer (Sonnet) in parallel with A and B: its files are
  disjoint, and its tests derive fixture counts from the directories.
- Integration: `make test-library-chart` after A, B and C. Without C, LC007
  fails on the Rollout (research E2); without A and B, LC009 has nothing new.
- D last. An independent Opus reviewer checks the result against this plan.

## Traceability

| Requirement | Stories | Tests |
| --- | --- | --- |
| AC1, S72-FR3, FR4, FR6, FR10 | A, B | T1, T9, T18, T25, B1, B6 |
| AC2, S72-FR5 | A, B | T2 to T7, B2 |
| AC3, S72-FR5, FR6, FR7 | A, B | T3, T4, T8, T11, B3 |
| S72-FR1, FR2, NFR2 | A, B | T1, T13, T24, T26, T27, A1 (FR2 includes security F2 and F3, the null-default rule and the controller-label key rule) |
| S72-FR8 | A, B | T15 |
| S72-FR9 | A, B | T13 |
| S72-FR11 | A, B | T14 |
| S72-FR12, NFR5, NFR8 | C | T19 to T21, C1, C2, C5 to C8 |
| S72-FR13 | B | T16, T17, B4 |
| S72-FR14 | D | D1 |
| S72-FR15 | A, B, C | T22, A3, B6 |
| S72-NFR1 | B | LC005 in B6 |
| S72-NFR3 | B | T23, B5 |
| S72-NFR4 | C | C2, C3 |
| S72-NFR6 | all | C4; no credentials in any step |
| S72-NFR7 | B | T18 |
| FR-41, FR-43 (parent) | A to D | all of the above |

## S7.1 deferrals closed here

- T8 selector subset through the Rollout: T16.
- Pod-level `automountServiceAccountToken` must not override `false`: T17.

## Deferred to later stories

- `metrics.path`, ServiceMonitor, AnalysisTemplates and a default analysis
  reference: S7.4 (adds the AnalysisTemplate CRD to `CRD_SOURCES`).
- FR-41 "minimal render passes the admission fixtures": no admission policies
  exist yet. S7.11 (OCI publish and admission fixtures) owns adding the
  minimal render to the admission fixtures; the admission-policy story is its
  prerequisite. NFR7 is field-level until then.
- A switch for the service-account token for EndpointSlice readers: S7.3.
- `trafficRouting`, shadow canary steps, `setCanaryScale`,
  `scaleDownDelaySeconds`: S37.x.
- Argo Rollouts controller pin, matched to the vendored CRD version: the
  add-on story.
