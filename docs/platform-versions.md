# Platform versions

`platform/versions.yaml` is the single reviewed source of truth for the versions
of platform add-ons (Helm charts and the images they run), for the three tools
used to validate them (`helm`, `kubeconform` and the `helm-unittest` plugin),
and for the tools and images of the reusable image-publish workflow (`syft`,
`buildx` and `build_images`; see [service-publish.md](service-publish.md)).
Every pin is exact, carries a content digest or checksum, and records when it
was released and when it was adopted.

The `Platform Versions` workflow (`.github/workflows/platform-versions.yml`)
validates the pin file on every pull request and on pushes to `main`, renders
each add-on for `test` and `prod`, runs `kubeconform`, and posts the rendered
difference against the base revision as one sticky pull request comment.

## Status: tool pins

The `tools` block holds the upstream-verified helm 3.22.1, kubeconform 0.8.0 and
helm-unittest 1.3.0 pins (checksums from the official release files, adopted
2026-12-17). The `addons` block is empty until the first add-on lands. The
optional `syft` and `buildx` tools and the `build_images` block (adopted
2026-12-17) feed the image-publish workflow. See "Refresh the tool pins" and
"Refresh the publish pins" below.

## File layout

```yaml
schema_version: 1
tools:
  helm:
    version: 3.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
  kubeconform:
    version: 0.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    kubernetes_version: 1.33.0
    schema_location: https://raw.githubusercontent.com/yannh/kubernetes-json-schema/<40 hex commit>/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
  helm-unittest:
    version: 1.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
  # Optional publish tools, validated like the others and never installed by
  # install-tools. Same fields as helm.
  syft:
    version: 1.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
  buildx:
    version: 0.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
# Optional images used by service-publish.yml.
build_images:
  buildkit:                   # also: buildkit-syft-scanner, registry
    image: moby/buildkit      # repository only, no tag or digest
    tag: v0.x.y
    digest: sha256:<64 hex>
    released: 2026-01-01
    adopted: 2026-01-20
addons:
  cert-manager:
    chart:
      name: cert-manager
      source: helm
      repository: https://charts.jetstack.io
      # renovate: datasource=helm registryUrl=https://charts.jetstack.io depName=cert-manager addon=cert-manager
      version: v1.16.1
      digest: sha256:<64 hex>
    released: 2026-09-01
    adopted: 2026-10-01
    images:
      - name: quay.io/jetstack/cert-manager-controller
        # renovate: datasource=docker depName=quay.io/jetstack/cert-manager-controller addon=cert-manager
        tag: v1.16.1
        digest: sha256:<64 hex>
```

Real add-ons never set `fixture: true`. The only fixture add-on lives in
`tests/fixtures/platform/versions.yaml` and must set it.

## Rules

| Rule | Meaning |
| --- | --- |
| PV001 | Schema: unknown key, wrong type, `schema_version` other than 1. |
| PV002 | Add-on key is not lowercase `[a-z0-9-]` of at most 63 characters. |
| PV003 | Chart version is not an exact `x.y.z` (optional `v` prefix); ranges, `latest`, partials and pre-releases are refused. |
| PV004 | Image tag is floating (`latest`, `v1`, `1.x`, `1.2`). |
| PV005 | Digest is not lowercase `sha256:` plus 64 hex characters, or is missing. |
| PV006 | A date is not a real ISO date, `released` is after `adopted`, or `adopted` is in the future (UTC). |
| PV007 | Adopted fewer than 14 days after release. |
| PV008 | A local chart's tree digest does not match its pinned digest. |
| PV009 | A version or tag changed against the base revision without a new digest or checksum, `released` and `adopted` (add-ons, `syft`, `buildx` and `build_images`). |
| PV010 | Fixture marker misuse, or a local path that escapes the repository or does not exist. |
| PV011 | Duplicate add-on, image or YAML key. |
| PV012 | Renovate cannot extract a pin that the file declares (missing or mismatched `# renovate:` annotation). |
| PV013 | Renovate `packageRules` do not match the add-ons exactly (missing, duplicate or stray). |
| PV014 | A pin copied into the top-level `env:` of `.github/workflows/service-publish.yml` (`SYFT_VERSION`, `SYFT_SHA256`, `BUILDX_VERSION`, `BUILDX_SHA256`, `BUILDKIT_IMAGE`, `SYFT_SCANNER_IMAGE`, `REGISTRY_IMAGE`) is missing or differs from `platform/versions.yaml`, or the workflow file or the pin is missing. Only the real `platform/versions.yaml` is checked, by `check` and `ci`. |
| PV020 | A rendered image is not listed in the pins, or lacks a tag and digest. |
| PV021 | `kubeconform -strict` rejected a rendered resource. |
| PV022 | Rendering failed, or the chart source cannot be rendered (fail closed; `oci` is not rendered yet). |
| PV030 | Tool pin is unresolved, floating, lacks a checksum for an architecture, or the schema location is not commit-pinned. |

Absent fields are skipped by the value rules, so one defect yields one finding.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Everything passed. |
| 1 | One or more findings. |
| 2 | Usage or input error (bad YAML, file over 1 MiB, missing path). |
| 3 | Tool or integrity failure (download failed, checksum mismatch, missing binary). |

## Running locally

```bash
make test-platform-versions
PLATFORM_VERSIONS_BASE_ROOT=/path/to/base/checkout make test-platform-versions
```

Without `PLATFORM_VERSIONS_BASE_ROOT` the diff treats every add-on as new. The
helper can also be driven directly:

```bash
uv run python scripts/platform_versions.py check
uv run python scripts/platform_versions.py fixtures
uv run python scripts/platform_versions.py digest --chart tests/fixtures/platform/charts/fixture-echo
```

Outputs land in `.artifacts/platform-versions/` (`diff.md`, `report.json`,
`render/`, `tools/`).

The test and prod renders are Secret-redacted before they are written or
diffed. Local-chart rendering uses isolated `HELM_*_HOME` directories.

## Bumping an add-on

1. Take the Renovate pull request (grouped per add-on), or edit by hand.
2. Update the chart `version` and `digest` and every changed image `tag` and
   `digest` together. A changed version with an unchanged digest is `PV009`.
3. Set `released` to the upstream release date and `adopted` to the UTC date of
   the commit. `adopted` must be at least 14 days after `released`.
4. For a local chart, compute the digest with the `digest` subcommand.
5. Read the rendered diff comment for both `test` and `prod` before approving.

`released` is self-attested. Only Renovate's `minimumReleaseAge: 14 days`
enforces real age; for a manual bump the reviewer must verify the date against
the upstream release page.

## Refresh the tool pins

Do this for each tool bump.

1. Pick the `helm` 3.x, `kubeconform` and `helm-unittest` releases and confirm
   each is at least 14 days old. `helm-unittest` has no major-version rule.
2. For each tool and for `linux-amd64` and `linux-arm64`, take the sha256 of
   the release archive from the official release assets. Do not copy checksums
   from a third party. Quote any checksum that is all digits, since YAML reads
   it as an integer. For `helm-unittest` the archives are
   `helm-unittest-linux-amd64-<version>.tgz` and
   `helm-unittest-linux-arm64-<version>.tgz`; take both checksums from the
   release asset `helm-unittest-checksum.sha`. The plugin's `plugin.yaml`
   `version` must equal the pinned version, or installation fails.
3. Record `released` (upstream date) and `adopted` (today, UTC).
4. Set `kubernetes_version` and a `schema_location` pinned to a 40-character
   commit of the schema repository, not a branch.
5. Run `make test-platform-versions` and attach the output to the pull request.

## Tool installation layout

`install-tools` installs all three tools; the `ci` command installs only `helm`
and `kubeconform`, so the Platform Versions workflow never downloads the plugin.
Every requested archive is downloaded and sha256-verified before anything is
written, so a mismatch on any tool installs nothing.

- `bin/helm` and `bin/kubeconform` (mode 0755) under the destination directory.
- `helm-plugins/unittest/plugin.yaml` (0644) and
  `helm-plugins/unittest/untt-<arch>` (0755) for `helm-unittest`. Point
  `HELM_PLUGINS` at `<dest>/helm-plugins`. The upstream `plugin.yaml` declares
  install and update hooks (`install-binary.sh`), but they never run: only
  `plugin.yaml` and the `untt-<arch>` binary are extracted, and no
  `helm plugin install` or `helm plugin update` is used. Installation also
  checks that the `platformCommand` entry for `os: linux` and the current
  architecture is exactly `$HELM_PLUGIN_DIR/untt-<arch>`, the extracted binary,
  and that no top-level `command` points elsewhere. Otherwise it exits 3 and
  writes nothing.

To roll back to an installer from before helm-unittest was pinned, remove
`<dest>/helm-plugins/unittest` or stop pointing `HELM_PLUGINS` at
`<dest>/helm-plugins`. The older installer replaces only `bin/helm` and
`bin/kubeconform`, so the plugin stays active until you do. Check with
`HELM_PLUGINS=<dest>/helm-plugins <dest>/bin/helm plugin list`: the list must
not show `unittest`.

## Refresh the publish pins

Do this for `syft`, `buildx` and each `build_images` entry.

1. Pick a release that is at least 14 days old.
2. For `syft` and `buildx`, take the `linux-amd64` and `linux-arm64` sha256 values
   from the official release checksum files. For an image, record the digest of the
   multi-platform index for the exact tag, and the `released` date of that digest.
3. Record `released` and `adopted` (today, UTC).
4. Copy the new values into the top-level `env:` of
   `.github/workflows/service-publish.yml` (`image:tag@digest` for images). `PV014`
   fails until the file and the pin file agree.
5. Run `make test-platform-versions`.

## Network access

The workflow needs egress to `get.helm.sh`, GitHub release downloads
(`github.com`), and the commit-pinned schema URL. Downloads are https-only,
size-capped and verified against the pinned sha256 before installation. A
mismatch exits 3 and installs nothing.

## Pull request behaviour

- Triggers are `pull_request` and `push` to `main`; there is no
  `pull_request_target` and no manual trigger.
- The `validate` job has read-only contents access. It uploads `diff.md` and
  `report.json` as the `platform-versions-diff` artifact and writes the job
  summary, with findings HTML-escaped.
- The `comment` job has only `pull-requests: write`, never checks out code, and
  runs only for same-repository pull requests. The PR number and head SHA come
  from the event context, not from the artifact. It upserts one comment
  identified by a hidden marker, capped at 60 000 characters.
- Fork pull requests are validated and get the artifact and summary, but no
  comment.
- The marker is not authenticated: a human can paste a look-alike comment. The
  upsert only edits comments authored by `github-actions[bot]`.

## Fixture pull request

To check the whole path, open a same-repository pull request that bumps
`fixture-echo` from `0.1.0` to `0.1.1` with a template label change and a new
chart digest (`digest` subcommand), setting `adopted` to the UTC commit date.
Expect a green run, one sticky comment with `test` and `prod` hunks, and an
edit of the same comment on a second push. Setting the fixture image tag to
`latest` must turn the run red with `PV004`.

## Known limits

- Renovate bumps update only `version`. A human must also update
  `chart.digest`, `released` and `adopted` (and image digests) in the same pull
  request; otherwise the stale-bump check `PV009` fails.
- `PV013` requires one per-add-on Renovate grouping rule as soon as the first
  real add-on is added. Those rules are unproven until then, so verify the first
  Renovate pull request by hand.
- `released` is self-attested. Only Renovate's `minimumReleaseAge` checks real
  age.
- The CI job runs `make start`, which builds the development container. Only the
  helper itself makes no registry calls.
- The PR comment is rendered from the merge result of the head commit onto the
  base branch (the checkout is the merge ref), and it says so.

## Pin-policy fixtures

`tests/fixtures/platform/policy/pass/` and `fail/` hold one file per rule case.
The `fixtures` subcommand requires every `pass` file to produce no findings and
every `fail` file to produce exactly the rule named in its file name.
