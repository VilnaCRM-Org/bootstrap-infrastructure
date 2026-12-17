# Architecture: S4.1 `platform/versions.yaml` and its CI (#419)

## 1. Files (all new except one Makefile hunk)

| Path | Role |
| --- | --- |
| `platform/versions.yaml` | The single pin file: a header comment, `schema_version: 1`, `tools`, and `addons: {}` |
| `scripts/platform_versions.py` | Helper CLI. Imports stdlib, `yaml` and `_script_support` only. |
| `tests/fixtures/platform/versions.yaml` | Fixture pin file with one `fixture: true` add-on, `fixture-echo` |
| `tests/fixtures/platform/charts/fixture-echo/` | `Chart.yaml`, `values.yaml`, `values-test.yaml`, `values-prod.yaml`, `templates/{_helpers.tpl,deployment.yaml,service.yaml,configmap.yaml}` |
| `tests/fixtures/platform/policy/{pass,fail}/*.yaml` | Pin-policy fixtures. A fail file is named `PVnnn-<slug>.yaml`. |
| `tests/unit/test_platform_versions.py` | Rule, schema, digest and date tests |
| `tests/unit/test_platform_versions_cli.py` | CLI, install, render, kubeconform, diff, Renovate parity and `ci` tests, all with fakes |
| `tests/unit/test_platform_workflow_contracts.py` | Structural contracts for the workflow and `renovate.json`, plus the Makefile target check (B-52). Collected by `make test-unit`. It exercises no `scripts/` or `pulumi/` code, so coverage is unaffected. |
| `.github/workflows/platform-versions.yml` | CI. No `workflow_dispatch`, so PR #779's dispatch guard is not involved. |
| `.github/renovate.json` | Renovate config |
| `docs/platform-versions.md` | Maintainer guide: how to bump, compute a digest, open a fixture PR, and read exit codes |
| `Makefile` | One hunk after `test-crossguard`: `.PHONY: test-platform-versions` plus the target. This keeps away from #779's hunks. |

## 2. Pin file schema (example; `addons` ships empty)

```yaml
# platform/versions.yaml: the ONE pin file (FR-26, NFR-28). Edited by Renovate and reviewers.
# Rules: scripts/platform_versions.py (make test-platform-versions). Guide: docs/platform-versions.md
schema_version: 1
tools:
  helm:
    version: 3.Y.Z            # Helm 3: same major as Argo CD's embedded Helm
    released: 2026-MM-DD
    adopted: 2026-12-DD
    sha256: {linux-amd64: <64 hex>, linux-arm64: <64 hex>}
  kubeconform:
    version: 0.7.0
    released: 2025-MM-DD
    adopted: 2026-12-DD
    sha256: {linux-amd64: <64 hex>, linux-arm64: <64 hex>}
    kubernetes_version: 1.NN.0
    schema_location: https://raw.githubusercontent.com/yannh/kubernetes-json-schema/<40 hex>/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json
addons: {}
# Shape of a real add-on (added by S4.2+):
#  cert-manager:
#    chart:
#      name: cert-manager
#      source: helm                       # local | helm | oci
#      repository: https://charts.jetstack.io
#      version: v1.16.1
#      digest: sha256:<64 hex>            # helm: index.yaml digest; oci: manifest digest
#    released: 2026-10-01                 # upstream release date of chart.version
#    adopted: 2026-10-20                  # date this pin was set; adopted - released >= 14
#    images:
#      - name: quay.io/jetstack/cert-manager-controller
#        tag: v1.16.1
#        digest: sha256:<64 hex>
```

The example has no `# renovate:` lines, and none may appear inside comments. A real entry puts
`# renovate: datasource=.. [registryUrl=..] depName=.. addon=<key>` directly above `version:`/`tag:` (see docs).
The fixture entry uses `fixture: true` and `source: local`, with
`path: tests/fixtures/platform/charts/fixture-echo`. It carries no
Renovate annotation. The chart's `values.yaml` holds the same image
`name:tag@digest`. The image is fictitious and nothing pulls it.

## 3. CLI: `uv run python scripts/platform_versions.py <cmd>`

| Command | Purpose |
| --- | --- |
| `check --pins F [--base F] [--fixture-mode] [--renovate-config F]` | Schema and rules PV001–PV013, PV030 |
| `fixtures --dir D` | Run `pass/` and `fail/`. Files are checked in fixture mode, except files named `real-*.yaml`, which run in real mode without Renovate parity (for example `pass/real-cert-manager-style-v-prefix.yaml`). A fail file must yield exactly one distinct rule id, equal to its `PVnnn-` prefix. A pass file must yield none. |
| `digest --chart D` | Print the tree digest so maintainers can update pins |
| `install-tools --pins F --dest D` | Download, verify sha256, extract `helm` and `kubeconform` into `D/bin` |
| `render --pins F --out D [--tools D]` | Run `helm template` per add-on and env into `D/<addon>/<env>.yaml` |
| `kubeconform --pins F --render-dir D` | Validate the head renders (PV021) |
| `diff --base-dir D --head-dir D --pins F [--base-pins F] --out F` | Write `diff.md` |
| `ci --repo-root R [--base-root B] --output-dir O` | All of the above in order. This is the Make target's entry point. |

`main(argv=None, *, clock=_utc_today, runner=_script_support.run, opener=_https_open)`.
Tests inject the clock, the runner and the opener. The CLI has no `--today` flag.

**Exit codes:** 0 pass; 1 one or more policy findings (PVnnn); 2 usage or input
error (argparse, unreadable file, YAML syntax, file over 1 MiB); 3 tool or
integrity error (download failed, sha256 mismatch, unsupported arch, binary
missing or crashed). Each finding prints to stderr as `PVnnn <file> <yaml.path>: <message>`. The
`ci` command also writes `O/report.json`.

## 4. `ci` flow (fail-late: collect all findings, then exit)

1. `check` runs on `platform/versions.yaml` in real mode. It uses `--base B/platform/versions.yaml` when that file exists, and `--renovate-config .github/renovate.json`.
2. `check` runs on the fixture pin file in fixture mode, with a base when one exists.
3. `fixtures` runs on `tests/fixtures/platform/policy` (modes and the exact-id rule as in section 3).
4. `install-tools` installs into `O/tools`. helm runs with `HELM_CACHE_HOME`, `HELM_CONFIG_HOME` and `HELM_DATA_HOME` under `O/helm-home`.
5. `render` runs head into `O/render/head`. It also renders base into `O/render/base` from B's pins and charts, using head's tools. A missing base file means an empty base.
6. The rendered-image check (PV020) and `kubeconform` (PV021) run on head.
7. `diff` writes `O/diff.md`. Only `diff.md` and `report.json` are uploaded. Raw renders stay local.

## 5. Rules

| Id | Rule |
| --- | --- |
| PV001 | Schema: required keys and types, no unknown keys, `schema_version == 1`, `addons` is a map. Digest fields are not PV001 keys; PV005 owns their presence. |
| PV002 | Add-on key is a DNS label: `^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$` |
| PV003 | Chart version matches `^v?(0\|[1-9]\d*)\.(0\|[1-9]\d*)\.(0\|[1-9]\d*)$` |
| PV004 | Image tag matches `^v?\d+\.\d+\.\d+(-[0-9A-Za-z][0-9A-Za-z.-]*)?$` and is not in the floating set (case-insensitive) |
| PV005 | Digest is present and matches `^sha256:[0-9a-f]{64}$` (a missing `chart.digest` or `images[].digest` is PV005, never PV001) |
| PV006 | Dates are real `date` values (YAML `YYYY-MM-DD`), `released <= adopted <= today`, where today is the UTC date of the run |
| PV007 | `(adopted - released).days >= MINIMUM_RELEASE_AGE_DAYS` (constant 14, not read from data) |
| PV008 | Local chart digest equals the tree digest |
| PV009 | Stale bump against the base (FR-419-08) |
| PV010 | Fixture marking, plus local `path` contained in the repo (`resolve()` stays under the root). Fixture mode requires `fixture: true` on every entry. Real mode forbids it. Policy fixtures use fixture mode unless named `real-*.yaml`. |
| PV011 | Duplicate keys (a `SafeLoader` subclass raises on repeated mapping keys) or duplicate image names |
| PV012 | Renovate extraction parity |
| PV013 | Per-add-on `packageRule` parity |
| PV020 | Rendered image not pinned by digest, or not in the pins |
| PV021 | kubeconform failure |
| PV022 | Render failure, or an unsupported source |
| PV030 | Tool pin invalid: version, sha256 per arch, `schema_location` with a 40-hex commit, `kubernetes_version` |

**One id per defect.** PV003, PV004, PV006 and PV007 skip absent values, so a
missing field raises only PV001. PV007 also skips entries whose dates fail
PV006. PV008 and PV009 skip absent digests, so those raise only PV005. This is
why `PV001-missing-version.yaml` yields only PV001.

**Tree digest.** Walk the chart directory and sort the relative POSIX paths,
skipping `.helmignore`-style junk (`.DS_Store`, `*.tgz`). Build a manifest of
lines `"<relpath>\0<sha256(file)>\n"`. The digest is `"sha256:" + sha256(manifest)`.
It is deterministic and works offline.

**Digest scope.** For `helm` and `oci` sources CI checks the digest format only.
It never contacts a registry (NFR-419-02). Enforcing the digest at install time
belongs to S4.2: OCI pull by digest, or index digest verification.

## 6. Workflow `.github/workflows/platform-versions.yml`

```text
on: pull_request (all branches) | push: branches [main]     permissions: contents: read
concurrency: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}, cancel-in-progress
validate (ubuntu-latest, 20 min, contents: read)
  checkout head (persist-credentials: false)
  checkout base.sha -> .artifacts/platform-base   [if pull_request]
  make start
  make test-platform-versions PLATFORM_VERSIONS_BASE_ROOT=.artifacts/platform-base   (base arg only on PRs)
  [always] cat diff.md + report summary >> $GITHUB_STEP_SUMMARY; output diff_ready=true if diff.md non-empty
  [always] upload-artifact platform-versions-diff (diff.md, report.json; retention 7 days)
comment (needs validate, 5 min, permissions: pull-requests: write only; no checkout)
  if: always() && pull_request && head.repo.full_name == github.repository && needs.validate.outputs.diff_ready == 'true'
  env: GH_TOKEN, GH_REPO=${{ github.repository }} (no checkout, so gh needs the repo set explicitly)
  download-artifact -> validate PR_NUMBER ^[1-9][0-9]*$ and HEAD_SHA ^[0-9a-f]{40}$ (env vars)
  jq --rawfile builds body.json: marker <!-- platform-versions-diff -->, sha, run URL, CI result, diff;
     the job truncates the diff itself to 60 000 chars plus a note (it does not trust the artifact's size)
  find own comment: gh api --paginate repos/$GH_REPO/issues/$PR_NUMBER/comments,
     user.login == github-actions[bot] AND body startswith marker -> PATCH, else POST (gh api --input)
```

No `pull_request_target`, `workflow_run`, `id-token`, AWS variables, secrets or
`workflow_dispatch` appear. If 403 shows that `issues: write` is also needed for
comments, add it only to the comment job and record it in the PR.

## 7. Renovate `.github/renovate.json`

- **Top-level settings:** `$schema`, `enabledManagers: ["custom.regex"]`,
  `dependencyDashboard: true`, `minimumReleaseAge: "14 days"`,
  `internalChecksFilter: "strict"`, `automerge: false`, `prConcurrentLimit: 5`,
  `labels: ["dependencies","platform"]`, `semanticCommits: "disabled"`,
  `commitMessagePrefix: "deps(platform):"`, and a weekly schedule.
- **Custom managers:** both use `managerFilePatterns: ["/^platform/versions\\.yaml$/"]`.
  - **Chart manager:** matches an anchored annotation line, `(?:^|\n)[ \t]*# renovate: datasource=(helm|docker) [registryUrl=..] depName=.. addon=(?<depType>..)`. Only spaces or tabs may precede the `#`, so a `# renovate:` inside a commented line (`#  # renovate:`) never matches. It then takes `\n[ \t]*version:` as `currentValue`.
  - **Image manager:** matches the same anchored docker annotation, then `tag:` as `currentValue`, then `digest:` as `currentDigest`. Use `[ \t]*`, not `\s*`, between lines. PV012 runs these exact regexes, so commented text cannot be extracted.
- **Base `packageRule`:** matches `custom.regex` on that file. It sets
  `separateMajorMinor`, `separateMultipleMajor` and `separateMinorPatch` to
  false, and `ignoreUnstable` and `pinDigests` to true.
- **Per-add-on rules:** each real add-on gets one rule,
  `{matchFileNames: [platform/versions.yaml], matchDepTypes: [<key>], groupName: "platform addon <key>"}`.
  S4.2 and later stories append these. PV013 keeps them in parity.
- **Not covered:** chart digests, `released` and `adopted` are not
  Renovate-managed. PV009 fails a bump until a maintainer sets them, so a stale
  pin cannot merge.

## 8. Make target

```make
.PHONY: test-platform-versions
test-platform-versions: ## Check platform pins, run pin-policy fixtures, render the fixture diff and run kubeconform.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py ci \
		--repo-root . --output-dir .artifacts/platform-versions \
		$(if $(strip $(PLATFORM_VERSIONS_BASE_ROOT)),--base-root "$(PLATFORM_VERSIONS_BASE_ROOT)")
```

It needs network (tool and schema downloads), so it stays out of `test-battery` (F1).

## 9. Decisions (ADR-419-n)

1. **One helper module.** A static import of new private modules would need a `known_first_party` edit in `pyproject.toml`.
2. **Real file ships `addons: {}`; the fixture lives in `tests/fixtures/`.** The real file feeds S4.2 consumers and k3d, and PV010 bans fixture entries in it. CI still runs the whole path on the fixture pin file.
3. **Two dates.** `released` is the upstream release date. `adopted` is the date the pin was set. The rule is "at least 14 days old when adopted" (FR-26 wording): `adopted - released >= 14`, and `adopted <= today`. Both dates are self-attested data, and CI cannot verify `released` offline. The rule therefore checks consistency and catches stale or young declarations; it does not prove age. Real release age is enforced only by Renovate's `minimumReleaseAge`, which reads registry timestamps on Renovate PRs. On manual bumps, reviewers check `released` against the upstream release page (docs/platform-versions.md, risk R12). Q1 (owner confirmation of the semantics) stays open.
4. **Offline digest verification only.** Local charts use the tree digest. Remote charts get a format check. CI makes no registry calls.
5. **Tool pins live in `versions.yaml`.** Download URL templates are hard-coded in the helper, never read from data. Verification is sha256. Renovate does not bump tools (sha256 is not derivable), so tools are bumped by hand (F3).
6. **kubeconform schemas come from a commit-pinned URL.** Missing schemas fail. CRD catalogs for real add-ons are an S4.2 concern.
7. **The diff comment is posted by a no-checkout job holding only `pull-requests: write`, on same-repo PRs.** Forks get the summary and an artifact. A user-made comment cannot be adopted because the job matches on author and marker. The fence safety in `diff.md` comes from PR code, so it is acceptable only because comments are limited to same-repo PRs (risk R7).
8. **Renovate scope.** Only the custom regex manager runs. One group per add-on, with a parity check. The 14-day floor is duplicated as the code constant and the Renovate setting. The contract test asserts both.
9. **The base render uses head tools on base data.** No base code runs.
10. **Secret values are redacted before anything leaves the job.** Only `diff.md` and `report.json` are uploaded.
