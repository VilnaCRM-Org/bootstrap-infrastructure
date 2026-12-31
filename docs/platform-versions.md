# Platform versions

`platform/versions.yaml` is the single reviewed source of truth for the versions
of platform add-ons (Helm charts and the images they run), for the three tools
used to validate them (`helm`, `kubeconform` and the `helm-unittest` plugin),
for the cluster tools used by the local and CI clusters (`kubectl`, `k3d`,
`kind` and their node images),
and for the tools and images of the reusable image-publish workflow (`syft`,
`buildx`, `cosign` and `build_images`; see [service-publish.md](service-publish.md)).
Every pin is exact, carries a content digest or checksum, and records when it
was released and when it was adopted.

The `Validate platform pins` step of the `Platform checks` job
(`.github/workflows/pr-checks.yml`) validates the pin file on every pull request that changes the platform, renders
each add-on for `test` and `prod`, runs `kubeconform`, and posts the rendered
difference against the base revision as one sticky pull request comment.

## Status: tool pins and the first add-on

The `tools` block holds the upstream-verified helm 3.22.1, kubeconform 0.8.0
and helm-unittest 1.3.0 pins (adopted 2026-12-17) and the cluster tools kubectl
1.34.13, k3d 5.9.0 with node image `rancher/k3s:v1.34.13-k3s1`, and kind 0.33.0
with node image `kindest/node:v1.34.11` (adopted 2026-12-17). Checksums come
from the official release files. The node images run Kubernetes 1.34, the
minor of `tools.kubeconform.kubernetes_version`. `tilt` 0.38.0 (adopted 2026-12-23) is only
for the [local cluster](local-cluster.md).

The `addons` block holds `argocd`: the local umbrella chart
`platform/addons/argocd` (upstream `argo-cd` 10.20.2, released 2026-11-30) with
the images `quay.io/argoproj/argocd:v3.6.3` and
`ecr-public.aws.com/docker/library/redis:8.6.4-alpine`. Its `chart.digest` is
the tree digest of the add-on directory (`digest` subcommand). See
`docs/platform-tree.md` for the platform tree and "Refresh the tool pins" below.

The optional `syft`, `buildx`, `cosign` and `trivy` tools and the `build_images` block
(adopted 2026-12-17; `cosign` 2026-12-20) feed the image-publish workflow. The
`netpol-probe` entry (`alpine` 3.22.x) also serves the platform e2e
network-policy probe. See "Refresh the publish pins" below.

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
    fallback_schema_location: https://raw.githubusercontent.com/yannh/kubernetes-json-schema/<40 hex commit>/{{.NormalizedKubernetesVersion}}/{{.ResourceKind}}{{.KindSuffix}}.json  # optional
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
  kubectl:
    version: 1.33.x
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
  k3d:
    version: 5.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
    node_image:
      name: rancher/k3s
      tag: v1.33.x-k3s1
      digest: sha256:<64 hex>
      released: 2026-01-01
      adopted: 2026-01-20
  kind:
    version: 0.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
    node_image:
      name: kindest/node
      tag: v1.33.x
      digest: sha256:<64 hex>
      released: 2026-01-01
      adopted: 2026-01-20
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
  cosign:                     # single binary per architecture, signs and attests the images
    version: 3.x.y
    released: 2026-01-01
    adopted: 2026-01-20
    sha256:
      linux-amd64: <64 hex>
      linux-arm64: <64 hex>
# Optional images used by service-publish.yml.
build_images:
  buildkit:                   # also: buildkit-syft-scanner, registry, netpol-probe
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

`tools.kubeconform.fallback_schema_location` is optional and follows the same
commit-pinning rules as `schema_location` (`PV030`). It is passed to
kubeconform as a second `-schema-location` after the primary one. The
standalone-strict schemas omit `CustomResourceDefinition`, so kinds missing
from standalone-strict (CRDs) validate non-strictly against the
non-standalone schema: types and required fields are checked, unknown fields
are not. Every other kind still validates with `-strict`.

A custom resource is validated against the CRDs that the renders themselves
contain: `run_kubeconform` turns them into strict schemas in
`kubeconform-cache/crd-schemas` and passes that directory as one more location.

When only downloads of schemas fail, kubeconform runs again after 5, 15 and 30 seconds with the
same cache. Any other problem fails at once, and so does a download that fails four times.

All six cluster and render tools are required in the real pin file; `syft`,
`buildx` and `cosign` are optional in the schema (the workflow pin check PV014
requires `cosign` in the real file). `k3d` and `kind` must carry a
`node_image` with exactly `name`, `tag`, `digest`, `released` and `adopted`;
other tools must not. The node image tag is an exact `v1.MINOR.PATCH` with an
optional suffix such as `-k3s1`, its Kubernetes minor must equal the minor of
`tools.kubeconform.kubernetes_version`, and its dates follow the same `PV006`
and `PV007` rules as every other pin. Tool pins carry no `# renovate:`
annotation; refresh them by hand as described below.

Real add-ons never set `fixture: true`. The only fixture add-on lives in
`tests/fixtures/platform/versions.yaml` and must set it.

## Rules

| Rule | Meaning |
| --- | --- |
| PV001 | Schema: unknown key, wrong type, `schema_version` other than 1, or `chart.upstream` other than `false` or used with a source other than `local`. |
| PV002 | Add-on key is not lowercase `[a-z0-9-]` of at most 63 characters. |
| PV003 | Chart version is not an exact `x.y.z` (optional `v` prefix); ranges, `latest`, partials and pre-releases are refused. |
| PV004 | Image tag is floating (`latest`, `v1`, `1.x`, `1.2`). PostgreSQL has no third number, so its tag must name the build: `19.0-202612070809-minimal-trixie`. |
| PV005 | Digest is not lowercase `sha256:` plus 64 hex characters, or is missing. |
| PV006 | A date is not a real ISO date, `released` is after `adopted`, or `adopted` is in the future (UTC). |
| PV007 | Adopted fewer than 14 days after release. |
| PV008 | A local chart's tree digest does not match its pinned digest. |
| PV009 | A version or tag changed against the base revision without a new digest or checksum, `released` and `adopted` (add-ons, every tool, `k3d` and `kind` node images, and `build_images`). |
| PV010 | Fixture marker misuse, or a local path that escapes the repository or does not exist. |
| PV011 | Duplicate add-on, image or YAML key. PostgreSQL may have one pin per major version, for the time of an upgrade, each with its own digest. |
| PV012 | Renovate cannot extract a pin that the file declares (missing or mismatched `# renovate:` annotation). |
| PV013 | Renovate `packageRules` do not match the add-ons exactly (missing, duplicate or stray). |
| PV014 | A pin copied into the top-level `env:` of `.github/workflows/service-publish.yml` (`SYFT_VERSION`, `SYFT_SHA256`, `BUILDX_VERSION`, `BUILDX_SHA256`, `COSIGN_VERSION`, `COSIGN_SHA256`, `HELM_VERSION`, `HELM_SHA256`, `BUILDKIT_IMAGE`, `SYFT_SCANNER_IMAGE`, `REGISTRY_IMAGE`) is missing or differs from `platform/versions.yaml`, or the workflow file or the pin is missing. Only the real `platform/versions.yaml` is checked, by `check` and `ci`. |
| PV015 | The signing public key is inconsistent: `platform/signing/cosign.pub` is missing while `COSIGN_PUBLIC_KEY` in the workflow `env:` is set, the file is not exactly one PEM public key, contains `PRIVATE KEY`, or differs from the workflow copy (compared without surrounding whitespace). Both absent and empty is valid until the owner publishes the key. Only the real `platform/versions.yaml` is checked, by `check` and `ci`. |
| PV016 | An entry of `age_waivers` does not match the pin it names, is not needed any more, or is for a release that the owner did not approve. The waiver is then void, so PV007 applies again. From its end date on, the same rule number appears as a warning that does not fail. See [Age waivers](#age-waivers). |
| PV020 | A rendered image is not listed in the pins, or lacks a tag and digest. |
| PV021 | `kubeconform -strict` rejected a rendered resource. |
| PV022 | Rendering failed, or the chart source cannot be rendered (fail closed; `oci` is not rendered yet). |
| PV030 | Tool pin is unresolved, floating, lacks a checksum for an architecture, or a schema location is not commit-pinned; a node image tag is floating or inexact, its Kubernetes minor differs from the kubeconform `kubernetes_version` minor, or its digest is malformed. |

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
uv run python scripts/platform_versions.py install-tools --pins platform/versions.yaml --dest .artifacts/tools --only kubectl,k3d,kind
```

`install-tools` installs `helm,kubeconform` by default; `--only` takes a comma
list of `helm`, `kubeconform`, `helm-unittest`, `kubectl`, `k3d`, `kind`, `cloudflared` and
`tilt` (an unknown name exits 2). The `ci` subcommand and `make test-platform-versions` install only
helm and kubeconform. helm, kubeconform and tilt are release archives; kubectl, k3d,
kind and cloudflared are plain binaries. Every download is verified against the pinned
sha256 for the running architecture before it is written to `<dest>/bin` (or,
for `helm-unittest`, `<dest>/helm-plugins/unittest/`).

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

## Age waivers

PV007 had two exceptions, `age_waivers` at the top of `platform/versions.yaml`. Both ended on
2026-12-31, when the releases were 14 days old, and their entries are deleted:

- **Traefik v3.8.3** with chart 43.3.1 in the add-on `edge`, approved by the owner on
  2026-12-22: it is the latest version, it fixes three security advisories, and it had
  already passed the k3d edge harness.
- **cert-manager v1.21.4**, approved on 2026-12-27: it is the first version with the fix
  of CVE-2026-97054, and Kafka and Valkey in test wait for it.

What the check does with an entry:

- Each names the add-on, the chart version, the sha256 of the upstream chart archive,
  every image with its digest, the release date, the approver, the approval date, the
  reason and the end date. The check compares all of them with the pin and with the
  vendored archive. Any other version, digest, date or add-on fails.
- The archive sha256 is used and not `chart.digest`. That one covers our own files
  too, so it changes with every values edit.
- Only these two releases can have one. Another needs a change of `WAIVED_RELEASES` in
  `scripts/platform_versions.py`. `adopted` keeps the true adoption date.
- Renovate's `minimumReleaseAge` and every other rule stay as they are.

**The end of a waiver.** From its end date on the check prints a GitHub warning that names
the entry to delete, and it still passes, so the date alone never turns `main` red. The
release is then 14 days old, so the warning hides no risk. One change deletes the entry and
sets `adopted` of the add-on to the date of that change. The second step is needed because
PV007 compares `adopted` with `released`, and the first adoption stays younger than 14 days
forever. So `adopted` of `edge` and `cert-manager` is 2026-12-31, although Traefik runs since
2026-12-22 and cert-manager since 2026-12-27. The tests of PV016 use both entries from
`tests/fixtures/platform/age_waivers.yaml` with the present pins. The next version of either
add-on makes them useless: remove the rule, `WAIVED_RELEASES` and the tests in that change.

**Why the pinned digest is not the current tag.** The tag `traefik:v3.8.3` was pushed
again on Docker Hub: on 2026-12-20 the official-images build added the `riscv64`
image to it, so the digest of the index changed from `sha256:06107e29…` to
`sha256:1b619d8d…`. The images of all other platforms are the same in both, digest for
digest. Checked on 2026-12-22:

- `ghcr.io/traefik/traefik:v3.8.3`, the registry of the Traefik project, still has the
  pinned index;
- the `amd64` image, `sha256:dcd30d22…`, is in both indexes, and its `traefik` binary is
  equal to the one in the archive of the GitHub release, whose sha256 matches the
  release checksums;
- the pinned index is the one that passed the k3d edge harness.

## Refresh the tool pins

Do this for each tool bump.

1. Pick the `helm` 3.x, `kubeconform`, `helm-unittest`, `kubectl`, `k3d` and
   `kind` releases and confirm each is at least 14 days old. `helm-unittest`
   has no major-version rule.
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
   commit of the schema repository, not a branch, and point
   `fallback_schema_location` at the non-standalone directory of the same
   commit.
5. For `k3d` and `kind`, pin a `node_image` by tag and index digest on the same
   Kubernetes minor as `kubernetes_version` (for kind, an image listed in the
   kind release notes) and record its own `released` and `adopted` dates.
6. Run `make test-platform-versions` and attach the output to the pull request.

## Tool installation layout

`install-tools` installs the tools named by `--only` (default
`helm,kubeconform`); add `helm-unittest` to get the plugin. The `ci` command
installs only `helm` and `kubeconform`, so the `Platform checks` job (PR Checks) never
downloads the plugin. `make test-library-chart` installs `helm`, `kubeconform`
and `helm-unittest`.
Every requested download is sha256-verified before anything is written, so a
mismatch on any tool installs nothing.

- `bin/<tool>` (mode 0755) under the destination directory for `helm`,
  `kubeconform`, `kubectl`, `k3d` and `kind`.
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
`<dest>/helm-plugins`. The older installer replaces only files under `bin/`,
so the plugin stays active until you do. Check with
`HELM_PLUGINS=<dest>/helm-plugins <dest>/bin/helm plugin list`: the list must
not show `unittest`.

## Refresh the publish pins

Do this for `syft`, `buildx`, `cosign`, `trivy` and each `build_images` entry. The
workflow also copies the `helm` version and linux-amd64 checksum.

1. Pick a release that is at least 14 days old.
2. For `syft`, `buildx`, `cosign` and `trivy`, take the `linux-amd64` and `linux-arm64` sha256 values
   from the official release checksum files. For an image, record the digest of the
   multi-platform index for the exact tag, and the `released` date of that digest.
3. Record `released` and `adopted` (today, UTC).
4. Copy the new values into the top-level `env:` of
   `.github/workflows/service-publish.yml` (`image:tag@digest` for images). `PV014`
   fails until the file and the pin file agree.
5. Run `make test-platform-versions`.

## Network access

The workflow needs egress to `get.helm.sh`, GitHub release downloads
(`github.com`), and the commit-pinned schema URL. Installing kubectl also needs
`dl.k8s.io`. Downloads are https-only,
size-capped and verified against the pinned sha256 before installation. A
mismatch exits 3 and installs nothing.

## Pull request behaviour

- The only trigger is `pull_request`; there is no `pull_request_target` and no manual
  trigger.
- The `platform` job has read-only contents access. It uploads `diff.md` and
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
- `PV013` requires one per-add-on Renovate grouping rule for every real add-on
  (now `platform addon argocd`). Verify the first Renovate pull request for each
  new rule by hand.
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

## Local charts without an upstream

`chart.upstream: false` (only with `source: local`) marks a chart that is its own
source. It has no `# renovate:` chart annotation (PV012 does not expect one), but
its images keep their annotation, digest and the 14-day age rule, and PV013 still
needs the per-add-on `packageRule`. `platform/tree` rules PT003, PT004 and PT009
check the chart against the pin. `addons.cloudflared` pins
`docker.io/cloudflare/cloudflared:2026.12.0` (released 2026-12-03, adopted
2026-12-21), the multi-arch index digest read from the registry on 2026-12-21.
Bump the chart `digest` with `platform_versions.py digest --chart <dir>` after
every change to the chart directory, tests included.
