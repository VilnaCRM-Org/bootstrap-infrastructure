# Architecture: S6.1 `service-publish.yml` (#436)

## Context

```mermaid
flowchart LR
  C["service repo workflow (push main)"] -->|"uses: …/service-publish.yml@<sha>"| W["service-publish.yml (job publish)"]
  W --> V["validate inputs + derive target"]
  V --> T["install buildx + syft (sha256 checked)"]
  T --> B["buildx builder: moby/buildkit (digest); arm64 RUN via BuildKit built-in QEMU"]
  B --> X["one build: linux/amd64,linux/arm64 + SBOM (syft scanner) + provenance mode=max"]
  X -->|"all platforms solved"| P["push index by digest"]
  P --> R1["ghcr.io/vilnacrm-org/<repo> (push on refs/heads/main of a vilnacrm-org repository only)"]
  P --> R2["localhost:5000 registry (all other events, self-test)"]
  P --> I["inspect: 2 platforms, SBOM + provenance each"]
  I --> S["syft CLI: per-platform SPDX → artifact"]
  S --> O["outputs: image, digest"]
```

## Pin model (`platform/versions.yaml`, schema_version stays 1)

```yaml
tools:
  helm: …              # unchanged
  kubeconform: …       # unchanged
  syft:
    version: 1.57.2
    released: 2026-11-16
    adopted: 2026-12-17
    sha256:
      linux-amd64: ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b
      linux-arm64: 8efe605309c98798e1ee0cffdcf8c05ca26819b4cd44c0b03650f1e963e9bdb6
  buildx:
    version: 0.39.1
    released: 2026-11-19
    adopted: 2026-12-17
    sha256:
      linux-amd64: 903090816da68f8bc1a2ff5346dd163a5adacfce4548d003c75df42cd47a9bf4
      linux-arm64: 05c88e0f9152825e609a1cdb391faf14d5f94d23d071eaecb87bae69d98da8b8
build_images:
  buildkit:              {image: moby/buildkit, tag: v0.35.1, digest: sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c, released: 2026-11-19, adopted: 2026-12-17}
  buildkit-syft-scanner: {image: docker/buildkit-syft-scanner, tag: 1.13.0, digest: sha256:a190379321cf51fba8c284a1834555b55e7bf58d577d574db23370461defc430, released: 2026-11-24, adopted: 2026-12-17}
  registry:              {image: registry, tag: 3.0.0, digest: sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e, released: 2026-01-28, adopted: 2026-12-17}
```

For images, `released` is the `created` date of the pinned digest (registry 3.0.0 digest built 2026-01-28; upstream tag 2025-04-03).
All tags match the existing `_IMAGE_TAG` pattern, so PV004 needs no change.
The `tonistiigi/binfmt` step was dropped after the local smoke showed BuildKit
runs arm64 `RUN` through its built-in emulator (research.md, "Local smoke").

### Validator changes (`scripts/platform_versions.py`)

- Required tool names stay `helm, kubeconform` (`TOOL_NAMES`), so existing
  fixtures and unit-test documents are unchanged. New `PUBLISH_TOOL_NAMES =
  ("syft", "buildx")` are optional keys under `tools`; when present they are
  validated like the others (version format, dates, PV007, sha256 per arch,
  PV009 diff). They are never installed by `install-tools`.
- `build_images` is an optional top-level key, validated when present. Its
  presence in the real file is enforced by PV014 (a missing pin is a PV014
  finding), not by PV001. Keys match PV002 naming. Each entry: `image` (registry/repo
  string, no tag, no digest), `tag` (PV004 floating check), `digest` (PV005),
  `released`/`adopted` (PV006/PV007); unknown keys PV001; duplicates PV011; base
  diff PV009 (tag change needs new digest and dates).
- New rule **PV014** "workflow pin drift". A fixed table maps workflow env keys to
  pins:

  | Workflow | env key | Pin |
  | --- | --- | --- |
  | `service-publish.yml` | `SYFT_VERSION` | `tools.syft.version` |
  | | `SYFT_SHA256` | `tools.syft.sha256.linux-amd64` |
  | | `BUILDX_VERSION` | `tools.buildx.version` |
  | | `BUILDX_SHA256` | `tools.buildx.sha256.linux-amd64` |
  | | `BUILDKIT_IMAGE` | `image:tag@digest` of `build_images.buildkit` |
  | | `SYFT_SCANNER_IMAGE` | same for `buildkit-syft-scanner` |
  | | `REGISTRY_IMAGE` | same for `registry` |

  The check reads the workflow's top-level `env:` mapping with `yaml.safe_load`.
  Missing workflow file, missing pin in `versions.yaml`, missing env key or
  unequal value each give one PV014 finding naming the key. PV014 runs only from
  `_cmd_check` and `_ci_checks` when the checked file is the real `PINS_PATH`
  (`platform/versions.yaml` under `--repo-root`) and `--fixture-mode` is off. The
  exemption depends on the pin path and fixture mode, not on the root: `fixtures`,
  policy files and `real-*` fixtures check other pin paths or run in fixture mode,
  while a CLI test with a temporary `--repo-root` that holds
  `platform/versions.yaml` and the workflow does reach PV014 through `main`. Only `service-publish.yml` is checked;
  the self-test carries no pins (its fixture base image is pinned by digest in
  the fixture Dockerfile). The table lives in code, so adding a
  workflow pin is a reviewed code change.
- `docs/platform-versions.md` gains the new blocks, PV014 and a refresh procedure.

## Workflow `service-publish.yml`

- `on: workflow_call` with inputs from SP-FR1 and outputs `image`, `digest`
  mapped from `jobs.publish.outputs`.
- Top-level `permissions: contents: read`, `defaults.run.shell: bash`, top-level
  `env:` holding the seven pins of PV014 (plain literals, no expressions).
- Job `publish`: `runs-on: ubuntu-24.04`, `timeout-minutes: 60`,
  `permissions: {contents: read, packages: write}`. No concurrency block in the
  called workflow: callers own concurrency. `docs/service-publish.md` tells
  service repositories to use a workflow-level group with
  `cancel-in-progress: false` on `main`, so a publish is never cancelled.
- Steps (all `run:` steps use `set -euo pipefail` and only `env:` values):
  1. **Resolve target.** env `INPUT_TARGET`, `INPUT_EXPECT_FAILURE`, `INPUT_CONTEXT`,
     `INPUT_DOCKERFILE`, `EVENT_NAME: ${{ github.event_name }}`, `REF: ${{ github.ref }}`,
     `REPOSITORY: ${{ github.repository }}`, `OWNER: ${{ github.repository_owner }}`, `FORK: ${{ github.event.repository.fork }}`. Validate paths (regex
     `^[A-Za-z0-9._/-]+$`, no leading `/`, no `..` segment, no segment starting with `-`), target in
     {ghcr, local}, expect-failure boolean, repository name
     `^[a-z0-9]+((\.|_|__|-+)[a-z0-9]+)*$` (Docker component grammar) after lowercasing. Effective target is `ghcr`
     only if input `ghcr`, event `push`, ref `refs/heads/main` and lowercased
     owner `vilnacrm-org` and `FORK == false` (empty fails closed); otherwise `local` (forks, including organisation-owned forks, and branches never touch GHCR). GHCR +
     expect-failure fails. Write `registry`, `image`, `target` to `GITHUB_OUTPUT`.
  2. `actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5`, `persist-credentials: false`.
  3. **Install tools.** Download buildx and syft release assets for linux-amd64
     into `$RUNNER_TEMP`, `sha256sum -c` against the env pins, install buildx to
     `~/.docker/cli-plugins/docker-buildx`, syft to `$RUNNER_TEMP/bin`. Fail on
     runner arch other than X64.
  4. **Local registry** (local target only). `docker run -d --name registry -p 127.0.0.1:5000:5000 "$REGISTRY_IMAGE"`, wait for `http://localhost:5000/v2/`.
     The host string is `localhost:5000` everywhere: image name, buildkitd config
     key, verify call, syft call and catalog checks.
  5. **GHCR login** (ghcr target only). `docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin` from env `GHCR_TOKEN: ${{ github.token }}`.
  6. **Builder.** buildkitd TOML with `[registry."localhost:5000"] http = true`;
     `docker buildx create --name publish --driver docker-container --driver-opt image=$BUILDKIT_IMAGE --driver-opt network=host --buildkitd-config <toml> --use --bootstrap`.
  7. **Build and push.** `docker buildx build --platform linux/amd64,linux/arm64
     --file "$CONTEXT/$DOCKERFILE"`-relative path, `--attest type=sbom,generator=$SYFT_SCANNER_IMAGE`,
     `--attest type=provenance,mode=max`, `--label org.opencontainers.image.source=…`,
     `--label org.opencontainers.image.revision=$GITHUB_SHA`,
     `--output type=image,name=$IMAGE,push-by-digest=true,name-canonical=true,push=true`,
     `--builder publish --progress=plain`, log teed to `$RUNNER_TEMP/build.log`,
     `--metadata-file $RUNNER_TEMP/metadata.json "$CONTEXT"`. With expect-failure
     the step has `continue-on-error`-equivalent handling in shell (capture exit
     status; record it) — no `continue-on-error` key, so the default path fails fast.
  8. **Expect-failure assertion** (expect-failure only): build must have failed;
     the plain log must show an `ERROR` for a step labelled `[linux/arm64 …]` and
     the same fixture `RUN` step labelled `[linux/amd64 …]` reaching `DONE`
     (so a builder, pull or amd64 failure does not pass). The platform label is on
     the step's start line only (`#N [linux/arm64 2/2] RUN …`); `ERROR`/`DONE`
     lines carry only `#N`, so the assertion resolves the step numbers first and
     matches through them;
     `curl http://localhost:5000/v2/_catalog` must not list the image repository
     (a repository appears as soon as any blob is uploaded);
     then the job ends successfully (later steps skipped by `if`).
  9. **Digest.** Read `containerimage.digest` from metadata, check
      `^sha256:[0-9a-f]{64}$`, set output.
  10. **Verify.** `docker buildx imagetools inspect --builder publish "$IMAGE@$DIGEST" --format '{{json .}}'`:
      the platform set from `.manifest.manifests[]`, excluding entries with the
      `vnd.docker.reference.type` annotation (attestation manifests, platform
      `unknown/unknown`), equals {linux/amd64, linux/arm64}. Then `--format
      '{{json .SBOM}}'` must have `.["linux/amd64"].SPDX` and `.["linux/arm64"].SPDX`
      and `--format '{{json .Provenance}}'` must have `.SLSA` for both platforms
      (verified in the local smoke: SPDX-2.3, SLSA v1 `buildDefinition`/`runDetails`).
  11. **SBOM export.** For each platform, `syft scan "registry:$IMAGE@$DIGEST" --platform … -o spdx-json=…`
      (`SYFT_REGISTRY_INSECURE_USE_HTTP=true` for the local target).
  12. `actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02` uploads the SBOMs (retention 30 days).
  13. **Summary** to `GITHUB_STEP_SUMMARY`; on failure (`if: failure()`), list the
      local registry catalog when the target is local.

## Self-test `service-publish-selftest.yml`

- `on: pull_request` and `push: branches: [main]`; `permissions: contents: read`;
  workflow-level concurrency with `cancel-in-progress: true`.
- Job `ok`: `uses: ./.github/workflows/service-publish.yml` with
  `context: tests/fixtures/service-publish/ok`, `target: local`;
  job permissions `contents: read, packages: write` (a called workflow cannot
  exceed the caller grant; packages write is unused in local mode but the called
  job declares it).
- Job `arm64-fails`: same with `context: tests/fixtures/service-publish/arm64-fails`,
  `expect-build-failure: true`.
- Job `assert`: needs both, checks `needs.ok.outputs.digest` format; runs with
  `contents: read`. The `ok` and `arm64-fails` jobs run in parallel (no
  concurrency group in the called workflow).
- Fixtures: `ok/Dockerfile` `FROM busybox:1.37.0@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028`,
  `RUN uname -m > /arch`, `USER 65534`. `arm64-fails/Dockerfile` same base,
  `RUN if [ "$(uname -m)" = aarch64 ]; then sleep 20; exit 1; fi`, then `USER 65534`
  and `HEALTHCHECK NONE` in both. Only the arm64 path sleeps (20 s) and then fails;
  the native amd64 path runs the same command without sleeping and finishes in
  well under a second, so the "amd64 DONE" line precedes the arm64 ERROR.

## Tests

- `tests/unit/test_platform_versions.py` / `_cli.py`: new schema branches, PV014
  matrix (missing file, missing key, mismatch, pass), fixture-mode skip; policy
  fixtures `policy/fail/PV004-build-image-latest.yaml`, `PV005-build-image-digest.yaml`,
  `PV007-syft-young.yaml`, `PV001-build-image-unknown-key.yaml`, plus a pass file;
  PV009 cases for a `tools.syft` version change with unchanged sha256 and a
  `build_images` tag change with unchanged digest.
- New `tests/unit/test_service_publish_workflow_contracts.py`: triggers, permissions
  (top-level read, write only on `publish`), no docker/* actions, action SHAs,
  no `${{ inputs`/`github.event` in `run:`, GHCR gate expression present only in the
  resolve step together with the owner condition, the expect-failure log assertions,
  the verify jq paths and `--builder publish`, build flags (both platforms, sbom generator env, provenance
  mode=max, push-by-digest), image refs only via env, self-test wiring and fixtures.
- `tests/unit/test_deployment_scopes.py`: rows for both workflows and the
  depth-negative case.

## Security notes

- The `publish` job declares `packages: write` unconditionally (a called workflow
  cannot vary job permissions per event). The target gate controls only the GHCR
  login: the token is handed to `docker login` only on main pushes of a non-fork
  `vilnacrm-org` repository, and every other run pushes to the job-local registry.
- The Dockerfile may select its BuildKit frontend with a syntax directive (`#`, `//`
  or JSON, optionally after a UTF-8 byte-order mark). The confine step strips the
  mark and one leading `#!` shebang line (as BuildKit `DetectSyntax` does), rejects a
  file whose remaining body starts with `{` (a JSON key can be escaped, so it is not
  matched as text), and treats any line that starts with non-word characters (comment
  markers, any Unicode whitespace) followed by `syntax` and `=` as a directive, a
  superset of the BuildKit parser rather than a copy of it. It accepts a directive
  only when it names a sha256-pinned image, so
  the frontend cannot change without a change to the service source; the GITHUB_TOKEN of a caller repository can push
  only packages it has access to; GHCR access control, not the workflow, is the
  barrier against publishing under another name. The workflow adds the owner gate
  and derives the name from the repository, so honest callers cannot mis-name an
  image (input for S6.3/S6.4).
- Provenance `mode=max` records build args; the workflow passes none.
- PR events never log in to GHCR, so fork PRs get no token use.

## Decisions

- D1 one emulated build over a native matrix (atomic push; S24.2 revisits).
- D2 pins copied into the workflow + PV014, instead of a second checkout of
  bootstrap-infrastructure inside the reusable workflow (no trusted ref context).
- D3 no docker/* actions; plain CLI with verified binaries.
- D4 unsigned provenance and SBOM now; signing and attestations in S6.2.
