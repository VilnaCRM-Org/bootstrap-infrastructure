# Research: S7.1 `vilna-service` library chart skeleton (#444)

Date: 2026-12-18. Source baseline: `claude/s7-1-vilna-service-chart-036dba` on
`origin/main` 84a326c (S4.1, PR #781, merged).

## Inputs

- Story S7.1 in `specs/issue-307-k8s-native-platform/epics.md` and issue #444
  (identical text). Traces FR-41 and NFR-28.
- Architecture 4.1/4.2 of issue-307: the library chart lives in
  `charts/vilna-service/`, is published later (S7.11) to
  `oci://ghcr.io/vilnacrm-org/charts`, and has a `library-chart.yml` workflow.
  A service chart depends on `vilna-service`, keeps a `values.schema.json` and a
  thin template `{{ include "vilna-service.all" . }}`.
- S4.1 pin file `platform/versions.yaml` (PR #781) with `tools.helm` 3.22.1 and
  `tools.kubeconform` 0.8.0, validated by `scripts/platform_versions.py`
  (unknown keys are rejected, `TOOL_NAMES` is a closed tuple).

## Experiments (pinned helm 3.22.1, helm-unittest 1.3.0, scratch only)

All run in a scratch directory with isolated `HELM_*_HOME` paths.

| # | Question | Observation |
| --- | --- | --- |
| E1 | Does Helm validate a library dependency's `values.schema.json`? | Yes. With the consumer values under the key `vilna-service:`, a missing `image.tag` fails `helm template` with `vilna-service: - at '/image': missing property 'tag'`. No values gives `missing properties 'name', 'image'`. |
| E2 | Are library chart defaults coalesced into the consumer? | Yes. `replicas: 2` from the library `values.yaml` appears in the render under `.Values.vilna-service`. |
| E3 | Does `additionalProperties: false` break on `global`? | Helm injects `global` into subchart values. The schema must declare `global` (type object); then a typo key such as `imagee` fails with `additional properties 'imagee' not allowed`. |
| E4 | Can `helm lint` run on a library chart? | Only with values that satisfy the schema at the top level (`helm lint charts/vilna-service -f <lib-values>`); without values it fails on the required keys. |
| E5 | Does helm-unittest enforce the schema? | Yes. A `failedTemplate` assertion with `errorPattern: "missing property 'tag'"` passes; the positive case renders. |
| E6 | Does a consumer need `Chart.lock` or a packaged `.tgz`? | No. An unpacked copy of the library under the consumer's `charts/vilna-service/` satisfies the `dependencies` entry for `template`, `lint` and `unittest`. |
| E7 | How is the plugin installed without its install hook? | `tar -tzf` member names are bare: `untt-linux-amd64`, `README.md`, `LICENSE`, `plugin.yaml` (no `./` prefix). `plugin.yaml` declares `version: "1.3.0"` and `platformCommand` `linux/amd64: $HELM_PLUGIN_DIR/untt-linux-amd64`, `linux/arm64: $HELM_PLUGIN_DIR/untt-linux-arm64`. With only `plugin.yaml` and `untt-linux-amd64` copied to `$HELM_PLUGINS/unittest/`, `helm plugin list` shows `unittest 1.3.0` and the E5 run `HELM_PLUGINS=<dir> helm unittest consumer` passed 2 of 2 tests. The install hook (`install-binary.sh`, which downloads again) is never run. |

## helm-unittest pin evidence

- Release v1.3.0, published 2026-11-27 (20 days before adoption on 2026-12-17 UTC,
  above the 14-day rule).
- sha256 computed from the official release assets and equal to the upstream
  `helm-unittest-checksum.sha`:
  - linux-amd64 `086174ce86e866266a70d1144764a8eac7dc04b9825141df09df0900773b040a`
  - linux-arm64 `166bb056a03bd3d06bd7621157c01a3d386b17461a0a0f776311fe2670346e52`
- Asset URL template:
  `https://github.com/helm-unittest/helm-unittest/releases/download/v{version}/helm-unittest-{arch}-{version}.tgz`.
- The bundled Helm library inside `untt` is v3, matching the pinned helm 3.x.

## Options considered

1. **Values under the `vilna-service:` key (chosen).** Helm enforces the
   library schema natively on `template`, `lint`, `install` and in
   helm-unittest, with the key path in the error. Library defaults merge in.
   Service charts stay three files long. Cost: templates read
   `index .Values "vilna-service"` through one helper.
2. Top-level values plus a schema copied into each service chart. Rejected:
   one schema per repository drifts, and the library cannot enforce it.
3. Validation only through `fail`/`required` in templates. Rejected: AC2 asks
   for the schema to reject, and `required` reports one key at a time.

## Risks

- Helm 4 changes plugin and schema handling; the pin stays on helm 3.x (S4.1
  rule) and the helper installs only pinned binaries.
- The archive is 30 MB (download cap 128 MiB) and `untt` is 67 MB (member cap 256 MiB).
