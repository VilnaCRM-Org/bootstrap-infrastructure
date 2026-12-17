# Research: S6.1 `service-publish.yml` (issue #436)

Date: 2026-12-18. Story: `specs/issue-307-k8s-native-platform/epics.md`, S6.1.
Traces: FR-35 (build, SBOM, provenance, push by digest part only), FR-39 (multi-arch).
Depends on S4.1 (`platform/versions.yaml`, PR #781); this branch stacks on it.

## Question

How should one reusable GitHub workflow build linux/amd64 and linux/arm64 images,
produce a syft SBOM and SLSA provenance, and push by digest to
`ghcr.io/vilnacrm-org/<svc>`, so that a failure on either architecture pushes
nothing, with every tool pinned through `platform/versions.yaml`?

## Findings

### Atomic multi-arch push

- One `docker buildx build --platform linux/amd64,linux/arm64 --push` solves every
  platform first and runs the image exporter only after all solves succeed. A
  failed `RUN` on one platform fails the whole build before any blob or manifest
  is uploaded. This gives "nothing is pushed" without a staging registry.
- A native per-arch matrix (amd64 and arm64 runners) that pushes per-arch digests
  and merges them afterwards leaves orphan per-arch digests when the other
  architecture fails. That violates the second acceptance criterion. The matrix
  with per-arch smoke tests is S24.2; it must keep the same no-partial-push rule
  (for example by exporting OCI layouts and pushing only from a final job).
- arm64 on an amd64 runner needs QEMU. BuildKit ships a built-in emulator that it
  uses when no binfmt handler is registered (see "Local smoke"), so no privileged
  `tonistiigi/binfmt` step is needed.
- Output `type=image,name=<repo>,push-by-digest=true,name-canonical=true,push=true`
  pushes an untagged image index and reports its digest in the metadata file
  (`containerimage.digest`).

### SBOM with syft

- BuildKit SBOM attestations (`--attest type=sbom`) run the generator image
  `docker/buildkit-syft-scanner`, which embeds syft. The SPDX SBOM is stored per
  platform as an in-toto attestation manifest inside the same image index, so
  `ghcr.io/vilnacrm-org/<svc>@sha256:<digest>` carries "both architectures and an
  SBOM" at one digest.
- The syft CLI can also scan the pushed digest per platform and write SPDX JSON
  files. These files are a workflow artifact for S6.2, which signs and attests them.

### SLSA provenance

- BuildKit `--attest type=provenance,mode=max` writes SLSA provenance (v1 predicate
  by default since BuildKit 0.11 can be requested with `version=v1`) per platform
  into the same index, including the GitHub Actions builder id that buildx derives
  from `GITHUB_*` variables.
- Signed provenance (keyless cosign, `actions/attest-build-provenance`, key
  signatures) is S6.2 and human-gated for the key. S6.1 produces unsigned
  provenance only.

### Pins (all checked on 2026-12-18; the 14-day rule needs release on or before 2026-12-04)

| Item | Version | Released | Pin evidence |
| --- | --- | --- | --- |
| syft CLI | 1.57.2 | 2026-11-16 | `syft_1.57.2_checksums.txt`: amd64 `ad92bd3e…706b`, arm64 `8efe6053…bdb6` |
| buildx CLI plugin | 0.39.1 | 2026-11-19 | `checksums.txt`: amd64 `90309081…9bf4`, arm64 `05c88e0f…b8da8` |
| BuildKit image `moby/buildkit` | v0.35.1 | 2026-11-19 | index `sha256:baf6138e…0b4c` |
| `docker/buildkit-syft-scanner` | 1.13.0 | 2026-11-24 | index `sha256:a1903793…c430` |
| `registry` (local target) | 3.0.0 | 2026-01-28 (digest build; tag 2025-04-03) | index `sha256:6c5666b8…457e` |

Newer releases exist (syft 1.58.0 on 2026-12-16, BuildKit 0.35.2 on 2026-12-10)
but are younger than 14 days and are refused by PV007.

### Repository constraints

- `platform/versions.yaml` today accepts only `tools.helm` and `tools.kubeconform`
  (`TOOL_NAMES` in `scripts/platform_versions.py`); unknown keys fail PV001. New
  pins need a schema extension with 100% branch coverage and new fixtures.
- A reusable workflow runs in the caller repository. It cannot read files of
  `bootstrap-infrastructure` at its own ref without a second checkout whose ref
  the caller controls. Pins are therefore copied into the workflow file and a
  validator rule proves the copy equals `platform/versions.yaml`.
- Existing workflows pin every action by 40-hex SHA, use `persist-credentials:
  false`, set `timeout-minutes` and declare least-privilege `permissions`.
- PR CI has no live cloud credentials; GHCR pushes from pull requests are not
  wanted. A local `registry` service container gives a push target that CI can
  inspect, proving both acceptance criteria without GHCR.

## Rejected options

- `docker/setup-qemu-action`, `docker/setup-buildx-action`, `docker/build-push-action`:
  they add third-party action code and download buildx without our checksum
  check. Plain `docker` commands with checksum-verified binaries and digest-pinned
  images keep every pin in `versions.yaml`.
- Native arm64 runner matrix in S6.1: partial push risk; belongs to S24.2.
- Attaching the CLI SBOM with cosign/oras: cosign is S6.2; oras adds another tool.

## Local smoke (2026-12-18, docker 29.10.2, buildx 0.39.1, pinned BuildKit v0.35.1)

Run on the maintainer host with a disposable `registry` container on
`127.0.0.1:5055` and a `docker-container` builder (`network=host`,
buildkitd config `http = true` for the local registry). Resources removed after.

- `ok` fixture (busybox, `RUN uname -m`): index `application/vnd.oci.image.index.v1+json`
  with linux/amd64, linux/arm64 and two attestation manifests.
  `imagetools inspect --format '{{json .SBOM}}'` gives SPDX-2.3 per platform;
  `{{json .Provenance}}` gives SLSA v1 (`buildDefinition`, `runDetails`) per platform.
- `arm64-fails` fixture: build exit 1 at the arm64 `RUN`; registry catalog
  unchanged (no repository for the failed image). Acceptance 2 holds.
- arm64 `RUN` executed through BuildKit's built-in emulator
  (`/dev/.buildkit_qemu_emulator`) with no host binfmt handler for aarch64.
  The `tonistiigi/binfmt` privileged step is therefore not needed and is dropped.
- syft 1.57.2 (checksum verified) scanned `registry:localhost:5055/...@<digest>`
  per platform with `SYFT_REGISTRY_INSECURE_USE_HTTP=true`: SPDX-2.3 files, exit 0.
