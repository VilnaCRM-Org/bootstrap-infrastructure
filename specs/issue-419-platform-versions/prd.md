# PRD: S4.1 `platform/versions.yaml` and its CI (#419)

Traces: FR-26 (all FR-419-*), NFR-28, NFR-29. Design: architecture.md.

## Functional requirements

| Id | Requirement | Parent |
| --- | --- | --- |
| FR-419-01 | `platform/versions.yaml` is the single pin file. It has `schema_version: 1`, a `tools` map and an `addons` map. The map ships empty, and fixture entries are forbidden in this file. | FR-26, NFR-28 |
| FR-419-02 | Each add-on pins `chart.{name, source, version, digest}`, `images[].{name, tag, digest}`, `released` and `adopted`. `source` is `local`, `helm` or `oci`. `path` is required for `local`, and `repository` for `helm` and `oci`. | FR-26 |
| FR-419-03 | A chart version is exact SemVer `MAJOR.MINOR.PATCH` with an optional `v` prefix. Ranges, wildcards, partial versions, pre-release, build metadata and named tags fail. | FR-26 |
| FR-419-04 | An image tag is exact (see FR-419-03, plus an optional `-suffix` such as `-alpine`). `latest`, `stable`, `main`, `master`, `edge`, `nightly`, `dev` and partial versions fail. | FR-26 |
| FR-419-05 | Every chart and image digest matches `^sha256:[0-9a-f]{64}$`. | FR-26 |
| FR-419-06 | Age rule: `adopted - released >= 14` days, `released <= adopted` and `adopted <= today` (UTC). The 14-day floor is a code constant. | FR-26, NFR-28 |
| FR-419-07 | A `local` chart's digest equals the helper's deterministic tree digest of the chart directory. This is verified offline. | FR-26 |
| FR-419-08 | When a base pin file is given, a changed chart version must come with a changed chart digest, `released` and `adopted`. A changed image tag must come with a changed digest. | FR-26 |
| FR-419-09 | Duplicate YAML keys fail. This covers duplicate add-ons. Duplicate image names inside one add-on also fail. | FR-26 |
| FR-419-10 | Each `tools` entry (helm, kubeconform) pins an exact version, `released` and `adopted` (age rule applies), and a sha256 per `linux-amd64` and `linux-arm64`. kubeconform also pins `kubernetes_version` and a `schema_location` bound to a 40-hex commit. | FR-26 |
| FR-419-11 | Policy fixtures: every file in `policy/pass/` yields no finding. Every file in `policy/fail/` yields its filename's rule id. These run in CI, not only in unit tests. | FR-26 |
| FR-419-12 | The helper installs helm and kubeconform from hard-coded upstream URL templates and verifies sha256 against `tools`. A mismatch aborts with exit 3. | FR-26 |
| FR-419-13 | The helper renders each `local` add-on with `helm template` for `test` and `prod`, using `values.yaml` plus `values-<env>.yaml`. It renders head and, when given, base. A non-local source fails closed until S4.2 extends it. | FR-26 |
| FR-419-14 | Every container image in rendered output is digest-pinned and is one of the add-on's pinned images. | FR-26 |
| FR-419-15 | kubeconform runs `-strict` against head renders with the pinned Kubernetes version and schema location. | FR-26 |
| FR-419-16 | The helper writes `diff.md`: a pin-change table, then per add-on and environment a unified base-to-head diff. Secret data is redacted, fences are safe, and the file is capped at 60 000 characters with a truncation note. | FR-26 |
| FR-419-17 | Same-repo PRs get one sticky bot comment holding the diff, updated in place on each push. Fork PRs get the diff in the job summary and an artifact. | FR-26 |
| FR-419-18 | Renovate opens one PR per add-on, with `minimumReleaseAge: "14 days"`, `internalChecksFilter: "strict"`, only the custom regex manager on `platform/versions.yaml`, and no automerge. | FR-26, NFR-28 |
| FR-419-19 | The helper proves Renovate parity. The `renovate.json` regexes extract exactly the declared non-fixture pins, and each add-on has one `packageRule` with `groupName: "platform addon <key>"`. | FR-26, NFR-28 |
| FR-419-20 | One Make target, `test-platform-versions`, runs the whole battery (`ci` subcommand) inside the dev container. | NFR-29 |

## Non-functional requirements

| Id | Requirement | Parent |
| --- | --- | --- |
| NFR-419-01 | No AWS API, credential, OIDC or role use anywhere in this story. | Brief |
| NFR-419-02 | CI makes no container or chart registry calls. Network egress is limited to `get.helm.sh`, GitHub release downloads and the SHA-pinned schema URL. | FR-26 |
| NFR-419-03 | The helper keeps 100 % line and branch coverage from `tests/unit`, with cases U-60 to U-66. `make test-coverage` stays green. The only `# pragma: no cover` allowed is the `__main__` guard. | NFR-29 |
| NFR-419-04 | Each function has CC ≤ 7. The module passes xenon B/B/A, ruff, ty, bandit and deptry, with no edit to `pyproject.toml`. | NFR-29 |
| NFR-419-05 | Workflow security: SHA-pinned actions, `persist-credentials: false`, least privilege, no `pull_request_target`, no PR-controlled `${{ }}` inside `run`, and no checkout in the write-token job. | Brief |
| NFR-419-06 | Determinism: the same inputs give byte-identical renders, digest and `diff.md`. The clock is injectable. | FR-26 |
| NFR-419-07 | Output text never contains Secret `data` or `stringData` values. | AGENTS.md secret rules |

## Acceptance criteria (issue #419)

- **AC1:** Given a bump PR, when CI runs, then it renders test and prod output, posts the diff, and runs `kubeconform` and the fixtures.
- **AC2:** Given a floating tag or a version younger than 14 days, when CI runs, then it fails.
- **AC3 (verification):** Helper unit tests reach 100 % branch coverage, and CI runs on a fixture PR.

## Test plan per acceptance criterion

Rule ids follow architecture.md section 5. "U" marks a `tests/unit` case. "F" marks
a CI policy fixture file. "C" marks a contract test in `tests/unit/test_platform_workflow_contracts.py`. "E" marks an
end-to-end fixture PR.

### AC2: floating, inexact, young or undigested pins fail

| Case | Input | Expected |
| --- | --- | --- |
| U/F-01 | chart version `latest` | PV003 |
| U/F-02 | chart version `v1` | PV003 |
| U-03 | chart version `1.x` | PV003 |
| U-04 | chart version `1.2` | PV003 |
| U-05 | chart ranges `^1.2.3`, `~1.2.3`, `>=1.0.0`, `1.2.3 - 1.3.0`, `1.2.3 \|\| 1.4.0`, `1.2.*` | PV003 for each |
| U-06 | chart pre-release `1.2.3-rc.1` and build `1.2.3+abc` | PV003 |
| U-07 | chart `v1.16.1` and `0.1.0` | pass |
| U/F-08 | image tag `latest`; also `stable`, `main`, `edge`, `nightly`; also `LATEST` (case-insensitive) | PV004 |
| U-09 | image tags `v1`, `1.x`, `1.2` | PV004 |
| U-10 | image tags `1.2.3-alpine`, `v2.10.0-debian-12-r3` | pass |
| U/F-11 | chart digest missing | PV005 |
| U/F-12 | image digest missing | PV005 |
| U-13 | digest with uppercase hex `sha256:ABC…` (64) | PV005 |
| U-14 | short digest `sha256:` plus 63 hex, and the 7-char short form | PV005 |
| U-15 | digest `sha512:`… or bare hex with no prefix | PV005 |
| U/F-16 | age 13 days (released 2026-11-20, adopted 2026-12-03) | PV007 |
| U/F-17 | age exactly 14 days (adopted 2026-12-04) | pass |
| U-18 | age 15 days (adopted 2026-12-05) | pass |
| U/F-19 | `adopted` 2026-12-18 with the clock at 2026-12-17; the fixture file uses 2999-01-01 | PV006 |
| U-20 | `adopted` equals today, age ≥ 14 | pass |
| U-21 | `released` after `adopted` | PV006 only (PV007 skips an entry whose dates fail PV006) |
| U-22 | date as a datetime with a time, a non-ISO string or a number | PV006 |
| U/F-23 | missing field (each of chart.name, chart.source, chart.version, images[].name, images[].tag, released, adopted) | PV001 only (the value rules skip absent values). A missing digest is PV005, see U/F-11 and U/F-12. |
| U-24 | unknown key, wrong type, `schema_version: 2`, `addons` not a map | PV001 |
| U/F-25 | duplicate add-on key (`cert-manager` twice) | PV011 |
| U-26 | duplicate image name inside one add-on | PV011 |
| U-27 | add-on key `Cert_Manager` and 64-character keys | PV002 |
| U-28 | `fixture: true` in the real file; an unmarked entry in a fixture file | PV010 |
| U-29 | local `path` that escapes the repo (`../x`, absolute), or a missing directory | PV010 |
| U-30 | local digest mismatch after one byte changes in `templates/` | PV008 |
| U-31 | head version bumped but digest, `released` or `adopted` unchanged against the base; image tag bumped with the old digest | PV009 |
| U-32 | base file absent; add-on new in head; add-on removed | no PV009 |
| U-33 | tool version `latest`, missing sha256 for one arch, or `schema_location` on `master` | PV030 |
| U-34 | rendered image `nginx:latest`, an image missing from the pins, or a tag without a digest | PV020 |
| U-35 | empty `addons: {}` with valid tools | pass |
| U-36 | YAML syntax error, or a file over 1 MiB | exit 2 |
| E-37 | negative commit on the fixture PR: fixture image tag set to `latest` | CI red, PV004 shown in the job log and the summary |

### AC1: a bump PR renders, diffs, posts, and runs kubeconform and the fixtures

| Case | Input | Expected |
| --- | --- | --- |
| U-40 | fake runner: `helm template` argv per env carries `values.yaml` then `values-<env>.yaml`, `--namespace <key>`, and isolated `HELM_*_HOME` | exact argv |
| U-41 | helm returns non-zero | PV022 |
| U-42 | add-on `source: oci` reaches render | PV022 (fail closed) |
| U-43 | kubeconform argv carries `-strict`, the pinned version and the schema location; a non-zero exit with JSON output | PV021, with resource names listed |
| U-44 | diff: base equals head gives "no rendered change"; a one-line change gives a hunk in both test and prod; add-on added or removed | correct `diff.md` sections |
| U-45 | diff: content holding a run of 3 backticks uses a 4-backtick fence; output over 60 000 characters is truncated with a note | safe and capped |
| U-46 | rendered Secret with `data` and `stringData` | values replaced by `<redacted>` in render files and the diff |
| U-47 | install-tools: correct tarball goes to `bin/helm` with mode 0755; sha mismatch exits 3; `http://` refused; unknown arch exits 3; archive member missing exits 3 | as stated |
| U-48 | `ci` orchestration with fakes: all stages run, `report.json` is written, exit is 1 when any finding exists | as stated |
| U-49 | Renovate parity: sample real-format pins plus `.github/renovate.json` (JS groups converted) extract matching deps; a dropped annotation or `addon=` mismatch gives PV012; a missing or duplicate packageRule gives PV013 | as stated |
| C-50 | workflow contract: triggers are `pull_request` and `push: main` only; `contents: read` at top level; the comment job has only `pull-requests: write`, no checkout, a same-repo condition, `GH_REPO` set, `gh api --paginate`, and its own body cap; actions are SHA-pinned; no PR-controlled `${{ }}` in `run`. `yaml.safe_load` parses the `on:` key as boolean `True` (YAML 1.1), so the test reads `workflow[True]`. | asserted |
| C-51 | `renovate.json` contract: `enabledManagers == ["custom.regex"]`, `minimumReleaseAge == "14 days"`, `internalChecksFilter == "strict"`, no automerge, file pattern only `platform/versions.yaml` | asserted |
| B-52 | pytest Makefile check in `tests/unit/test_platform_workflow_contracts.py` (reads the `Makefile` text block of the target; no bats, no Docker): `test-platform-versions` is in `.PHONY` and its recipe invokes `uv run python ./scripts/platform_versions.py ci`, and passes `--base-root` only when `PLATFORM_VERSIONS_BASE_ROOT` is set | asserted |
| E-53 | same-repo fixture PR based on the S4.1 branch (or on main, but only after S4.1 has merged) bumps `fixture-echo` from 0.1.0 to 0.1.1 with a template label change, `adopted` set to the UTC commit date | the Platform Versions run is green; one sticky comment with test and prod hunks; kubeconform and fixtures green; a second push edits the same comment. With the S4.1 branch as base, Infrastructure Promotion Scope (`branches: [main]`) does not run. |

### Coverage-only unit cases (NFR-419-03)

| Case | Input | Expected |
| --- | --- | --- |
| U-60 | default `_https_open`, with `urllib.request.urlopen` monkeypatched to a fake response | an https URL is opened with the timeout passed; a non-https URL is refused before any open |
| U-61 | `_https_open` timeout or `URLError` from the fake | exit 3 |
| U-62 | download larger than the size cap (fake stream) | exit 3, no file written |
| U-63 | default `_utc_today`, with the datetime source monkeypatched | returns the UTC date (also checked across a local-midnight boundary) |
| U-64 | arch mapping for `x86_64`/`amd64` and for `aarch64`/`arm64` | `linux-amd64` and `linux-arm64` sha256 selected |
| U-65 | `ci --base-root`: absent, missing directory, base without `platform/versions.yaml`, base with both pin files | no base; exit 2; empty base; full base diff |
| U-66 | `main()` with default arguments (no injection), routed through a fake `argv` | parser and dispatch paths covered |

### AC3: coverage and the fixture PR

`make test-unit` reports 100 % for `scripts/platform_versions.py`, and
`make test-coverage` stays green. Story 4 records the evidence for E-37 and
E-53: run URLs, comment URL, head SHA.
