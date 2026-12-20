# PRD: S6.1 `service-publish.yml` (#436)

## Functional requirements

| ID | Requirement | Acceptance (positive / negative / boundary) | Evidence |
| --- | --- | --- | --- |
| SP-FR1 | The workflow is reusable only (`on: workflow_call`) and takes inputs `context` (default `.`), `dockerfile` (default `Dockerfile`), `target` (`ghcr` default, or `local`) and `expect-build-failure` (default `false`). | P: caller with defaults runs. N: `context` or `dockerfile` absolute, containing `..` or a segment that starts with `-`, empty, or with characters outside `[A-Za-z0-9._/-]` fails in the first step before any build. B: `context: .` accepted. | Contract test; self-test run. |
| SP-FR2 | The image name is `<registry>/<lowercased repository name>`, validated with the Docker component grammar (`.`, `_`, `__` or one or more `-` between alphanumerics); there is no service-name input. Registry is `ghcr.io/vilnacrm-org` for the GHCR target and `localhost:5000/vilnacrm-org` for the local target (host string `localhost:5000` everywhere). | P: repo `VilnaCRM-Org/Website` gives `ghcr.io/vilnacrm-org/website`. N: a caller cannot publish under another repository's name. B: repository names that are not valid image names fail closed. | Contract test of the name expression; self-test summary. |
| SP-FR3 | One BuildKit build covers `linux/amd64,linux/arm64` and pushes an untagged index by digest (`push-by-digest=true,name-canonical=true`). | P: index lists both platforms. N: a build failure on either platform fails the step before export, nothing is pushed. | Self-test `ok` and `arm64-fails` jobs. |
| SP-FR4 | Every platform image carries an SBOM attestation produced by the pinned `docker/buildkit-syft-scanner` and a SLSA provenance attestation (`mode=max`). | P: verify step finds both attestation types for both platforms. N: missing attestation fails the verify step. | Self-test verify step; contract test of build flags. |
| SP-FR5 | The GHCR target pushes only when `github.event_name == 'push'`, `github.ref == 'refs/heads/main'` and lowercased `github.repository_owner == 'vilnacrm-org'` and `github.event.repository.fork == false` (caller context; an organisation-owned fork stays local). Otherwise the effective target is local: a pinned `registry` container published on `127.0.0.1:5000` and addressed as `localhost:5000` inside the job. | P: main push to GHCR. N: `pull_request`, `workflow_dispatch`, tag or branch push, or a fork main push never logs in to or pushes to GHCR. B: `target: local` on main stays local. | Contract test of the gate expression; self-test logs. |
| SP-FR6 | After the push, the workflow inspects `<image>@<digest>` and fails unless both platforms, an SBOM and a provenance attestation per platform exist. | P: pass on good image. N: fail on a single-arch image. | Self-test; contract test. |
| SP-FR7 | The pinned syft CLI writes one SPDX JSON SBOM per platform from the pushed digest; they are uploaded as artifact `sbom-<digest hex prefix>` with 30-day retention. | P: two files exist. N: syft failure fails the job. | Self-test artifact. |
| SP-FR8 | Outputs: `image` (name without tag) and `digest` (`sha256:<64 hex>`), validated by regex before being set. | P/N: malformed digest fails. | Contract test. |
| SP-FR9 | `expect-build-failure: true` is a self-test mode: allowed only with the local target; the job succeeds only if the build failed at the fixture step on `linux/arm64` while the same step finished on `linux/amd64` (plain build log), and the local registry has no repository for the image. With the GHCR target it fails in the first step. | P: `arm64-fails` fixture passes. N: build success in this mode fails the job; GHCR + this flag fails before build. | Self-test; contract test. |
| SP-FR10 | `platform/versions.yaml` adds `tools.syft`, `tools.buildx` (version, dates, per-arch sha256) and a `build_images` block (`buildkit`, `buildkit-syft-scanner`, `registry`); both are optional keys validated when present each with `image`, exact `tag`, `digest`, `released`, `adopted`. Existing rules PV001, PV004–PV007, PV009 and PV011 apply to the new entries. | P: real file passes. N: fixtures for floating tag, missing digest, young release, unknown key fail with the expected rule. | Unit tests; `fixtures` policy files. |
| SP-FR11 | New rule PV014: each pinned value copied into the top-level `env:` of `service-publish.yml` must equal `platform/versions.yaml`; a missing or different key fails. | P: real file passes; runs only for the real `platform/versions.yaml` in `check`/`ci`. N: changed digest in workflow fails PV014. B: extra unrelated env keys allowed. | Unit tests; `make test-platform-versions`. |
| SP-FR12 | `scripts/deployment_scopes.py` classifies `.github/workflows/service-*.yml` and `.yaml` as Kubernetes platform inputs (execution validation, no AWS stack). | P: both new workflows classified. N: `.github/workflows/sub/service-x.yml` still unclassified. | `tests/unit/test_deployment_scopes.py`. |

## Non-functional requirements

| ID | Requirement | Evidence |
| --- | --- | --- |
| SP-NFR1 Security | Top-level `permissions: contents: read`; only the publish job has `packages: write`; GHCR login uses `GITHUB_TOKEN` through stdin; no other secrets; no third-party actions beyond `actions/checkout` and `actions/upload-artifact` at the repository's existing SHAs; every image pinned by digest; downloads checked by sha256 before execution; a Dockerfile syntax directive must name a sha256-pinned frontend and a JSON Dockerfile is rejected (confine step). | Contract tests; CodeQL (actions); actionlint. |
| SP-NFR2 Injection safety | No `${{ inputs.* }}`, `${{ github.event.* }}` or `${{ github.head_ref }}` in `run:`; values pass through `env:` and are validated with anchored regexes. | `workflow_dispatch_inventory.py --check`; contract test. |
| SP-NFR3 Atomicity | Nothing is pushed unless every platform solved; verified by the arm64-only failure fixture. | Self-test. |
| SP-NFR4 Reproducibility | All tools and images come from `platform/versions.yaml`; PV014 blocks drift; 14-day rule. | `make test-platform-versions`. |
| SP-NFR5 Performance/cost | Runs on `ubuntu-24.04` GitHub-hosted runners (free for the public repositories); `timeout-minutes: 60`; QEMU for arm64. | Self-test duration in run summary. |
| SP-NFR6 Quality | 100% line and branch coverage for `scripts/`; ruff, ty, xenon, bandit unchanged thresholds. | `make test-unit`, `make test-quality`. |
| SP-NFR7 Operability | Job summary lists image, digest, platforms and attestation types; on failure lists the local registry catalog. | Self-test summary. |

## Risks

- BuildKit needs plain-HTTP access to `localhost:5000`; the builder gets a
  buildkitd config marking it `http = true` and uses `network=host`.
- QEMU arm64 builds are slow for real services; S24.2 moves to native runners.
- Verification "Workflow test repository" against real GHCR happens when the first
  real main push publishes through it: S24.2 (this repository, "Workflow test
  repository run", both manifests under one digest) is the follow-up that records
  it, and the gateway adoption S16.2 repeats it with signatures; this PR proves the same code path against
  the job-local registry. Recorded as an external follow-up, not claimed here.
