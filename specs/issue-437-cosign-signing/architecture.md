# Architecture: S6.2 dual cosign signing, attestation and chart push (#437)

## Context

```mermaid
flowchart LR
  R["resolve inputs + key mode"] --> K["Require the signing key (no checkout yet)"]
  K -->|"missing: fail (or self-test: stop green)"| X["nothing built, nothing pushed"]
  K -->|present| T["checkout, confine (+chart), install buildx, syft, cosign, helm"]
  T --> P["Prepare the signing key: secret = match pinned public key; ephemeral = generate"]
  P --> H["helm package + chart name check (no push yet)"]
  H --> B["S6.1: build, push index by digest, inspect, syft SBOMs"]
  B --> S["sign index + platforms: key, then keyless"]
  S --> A["attest SBOM x2 + provenance x2 on index: key, then keyless"]
  A --> V["verify both ways, count attestations, decoy and wrong-repo negatives"]
  V --> C["helm push chart, sign key then keyless, verify both ways"]
  C --> O["outputs: image, digest, chart, chart-digest, signatures, signing-key"]
```

## Interface changes (`service-publish.yml`)

| Kind | Name | Default | Meaning |
| --- | --- | --- | --- |
| input | `chart` | `""` | Chart directory relative to the repository root. Empty: no chart. |
| input | `signing-key` | `auto` | `auto`, `secret` or `ephemeral` (see "Key modes"). |
| input | `expect-signing-key-failure` | `false` | Self-test mode for AC2. |
| secret | `COSIGN_PRIVATE_KEY` | not required | Encrypted cosign private key (PEM). |
| secret | `COSIGN_PASSWORD` | not required | Password of that key. |
| output | `chart` | | `<registry>/charts/<name>`, empty without a chart. |
| output | `chart-digest` | | `sha256:<64 hex>`, empty without a chart. |
| output | `signatures` | | `key+keyless`, `key`, or empty when nothing was signed. |
| output | `signing-key` | | `present` or `missing`. |

The secrets are `required: false` so the workflow, not the GitHub call validator,
decides and reports what is missing. Until S6.3 callers pass them explicitly
through `workflow_call` secrets:

```yaml
    secrets:
      COSIGN_PRIVATE_KEY: ${{ secrets.COSIGN_PRIVATE_KEY }}
      COSIGN_PASSWORD: ${{ secrets.COSIGN_PASSWORD }}
```

From S6.3 the publish job declares the protected `environment:` and reads that
environment's secrets from the caller repository, so callers then do not pass them
(environment secrets override passed ones).

### Key modes

| Mode | Effective target `ghcr` | Effective target `local` |
| --- | --- | --- |
| `auto` (default) | `secret` | `ephemeral` |
| `secret` | key secrets + public key pin + OIDC required | refused in the resolve step; only `expect-signing-key-failure: true` is allowed and it never loads the secret |
| `ephemeral` | fails in the resolve step | key pair generated in the job |

`auto` keeps the real key out of pull request runs: PR dry runs sign with a
throwaway key, and only a real publish touches the secret.

## Pin model

```yaml
tools:
  cosign:
    version: 3.1.6
    released: 2026-11-25
    adopted: <implementation date, on or after 2026-12-09>
    sha256:
      linux-amd64: 318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6
      linux-arm64: bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334
```

New top-level `env:` keys of `service-publish.yml`:

| env key | Source | Rule |
| --- | --- | --- |
| `COSIGN_VERSION` | `tools.cosign.version` | PV014 |
| `COSIGN_SHA256` | `tools.cosign.sha256.linux-amd64` | PV014 |
| `HELM_VERSION` | `tools.helm.version` | PV014 |
| `HELM_SHA256` | `tools.helm.sha256.linux-amd64` | PV014 |
| `COSIGN_PUBLIC_KEY` | text of `platform/signing/cosign.pub`, or `""` while the file is absent | PV015 |

### Validator changes (`scripts/platform_versions.py`)

- `PUBLISH_TOOL_NAMES = ("syft", "buildx", "cosign")`. `cosign` is optional in
  the schema, validated like the other tools (version, dates, PV007, sha256 per
  arch, PV009 diff), and never installed by `install-tools`. Its absence in the
  real file is a PV014 finding (pin missing).
- `_WORKFLOW_PINS` gains the four PV014 rows above. `_pin_value` already returns
  string leaves, so no new lookup code is needed.
- New `SIGNING_PUBLIC_KEY_PATH = "platform/signing/cosign.pub"` and rule **PV015**
  "signing public key", run next to PV014 (real `PINS_PATH`, not in fixture mode,
  from `check` and `ci`):
  - file absent and `env.COSIGN_PUBLIC_KEY` empty or missing → pass;
  - file absent and env non-empty → finding "public key file is missing";
  - file present: its text must match
    `^-----BEGIN PUBLIC KEY-----\n([A-Za-z0-9+/=]{1,76}\n)+-----END PUBLIC KEY-----\n?$`
    exactly once, and must not contain `PRIVATE KEY` (own finding, checked first);
  - file present and env stripped text differs from file stripped text → finding.
  The file is read with the existing bounded reader.
- `docs/platform-versions.md`: cosign pin, PV014 rows, PV015, refresh steps.

## Workflow `service-publish.yml`

Permissions: top-level `contents: read`; job `publish` gets `contents: read`,
`packages: write`, `id-token: write`. Steps in order (new or changed in bold):

1. **Resolve and validate inputs** (S6.1 plus): validate `chart` with `valid_path`
   when non-empty; `signing-key` in {auto, secret, ephemeral};
   `expect-signing-key-failure` boolean. Effective key mode per the table.
   `ephemeral` with target `ghcr` fails. `expect-signing-key-failure` needs input
   target `local`, mode `secret` and `expect-build-failure: false`. Outputs add
   `key_mode`, `chart`, `expect_key_failure`.
2. **Require the signing key** (`id: signing-key`). env: `KEY_MODE`, `TARGET`,
   `EXPECT_KEY_FAILURE`, `HAS_PRIVATE_KEY: ${{ secrets.COSIGN_PRIVATE_KEY != '' }}`,
   `HAS_PASSWORD: ${{ secrets.COSIGN_PASSWORD != '' }}`; `COSIGN_PUBLIC_KEY` comes
   from the top-level env; the OIDC check reads `${ACTIONS_ID_TOKEN_REQUEST_URL:-}`.
   It builds a list of missing items: in `secret` mode the two secrets and the
   public key pin; on `ghcr` also the OIDC endpoint. It writes `key`
   (`present`/`missing`) and `keyless` (`yes`/`no`). Missing and normal mode:
   `::error::` naming each item, "refusing to publish without the cosign key",
   exit 1. Missing and self-test mode: exit 0. Present and self-test mode: exit 1.
   Keyless eligibility on the local target: the OIDC endpoint exists and the
   resolve output `keyless_ok` is true (the repository is
   `VilnaCRM-Org/bootstrap-infrastructure`). Otherwise `keyless=no`, a `::warning::`
   and a `keyless_reason` output (`no OIDC token` or `not the canonical
   bootstrap-infrastructure repository`). On `ghcr` the owner is already `vilnacrm-org` and a missing OIDC
   endpoint is a missing item, so keyless is never skipped there.
3. Checkout, 4. Confine. From here on every step's `if:` includes
   `steps.signing-key.outputs.key == 'present'`, except these four:
   "Write the job summary", "List the local registry catalog after a failure",
   "Clean up the signing material" and "Log out of GHCR". **Confine** also resolves the chart directory
   inside the workspace, requires `<chart>/Chart.yaml`, and fails if
   `find "$chart" -type l` prints anything (a symlink could pack a runner file
   into a public chart).
5. **Install buildx, syft, cosign and helm.** cosign: binary from the release URL,
   `sha256sum --check --strict` against `COSIGN_SHA256`, installed to
   `$RUNNER_TEMP/bin/cosign`. helm: `https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz`,
   checked against `HELM_SHA256`, member `linux-amd64/helm`.
6. **Prepare the signing key.** `umask 077`, `KEY_DIR=$RUNNER_TEMP/cosign`.
   env `COSIGN_PRIVATE_KEY: ${{ steps.resolve.outputs.key_mode == 'secret' && secrets.COSIGN_PRIVATE_KEY || '' }}`
   and the same for `COSIGN_PASSWORD`.
   - `secret`: `cosign public-key --key env://COSIGN_PRIVATE_KEY > "$KEY_DIR/derived.pub"`
     (a wrong password fails here); compare its stripped text with the stripped
     `COSIGN_PUBLIC_KEY`; on mismatch fail with "the cosign key does not match the
     published public key". Write the pin to `$KEY_DIR/cosign.pub`.
   - `ephemeral`: `password="$(openssl rand -hex 32)"`, `echo "::add-mask::$password"`,
     `env "COSIGN_PASSWORD=$password" cosign generate-key-pair --output-key-prefix "$KEY_DIR/cosign"`,
     password saved to `$KEY_DIR/password`.
   - Both: a decoy pair at `$KEY_DIR/decoy` with its own random password.
7. **Package the chart** (chart set). `helm package "$CHART" --destination "$RUNNER_TEMP/chart"`
   (no `--dependency-update`). A preflight `python3 -I -c 'import yaml'` fails the
   step closed with a clear error when the runner has no PyYAML. Read `name` and
   `version` from `Chart.yaml` with `python3 -I` and the PyYAML safe loader
   (duplicate keys rejected; `name` and `version` must be strings);
   `name` must match `^[a-z0-9]([-a-z0-9]*[a-z0-9])?$` and equal the last path
   component of the image. Outputs `chart_tgz`, `chart_name`, `chart_version`.
8. Local registry or GHCR login (S6.1). **GHCR target with a chart** also runs
   `helm registry login ghcr.io --username "$GITHUB_ACTOR" --password-stdin`.
9–15. S6.1 builder, build, arm64 assertion, digest, verify, syft export, SBOM
   upload, unchanged apart from the key guard and one flag: the build step's
   provenance attestation becomes `--attest type=provenance,mode=max,version=v1`,
   so the predicate is always SLSA v1 and matches `--type slsaprovenance1`
   (research.md F7). The S6.1 contract test
   `test_build_step_flags_are_atomic_and_attested` is updated to require
   `version=v1`. The S6.1 verify step keeps its `.SLSA` checks.
16. **Sign and attest the image** (not in `expect-build-failure` mode). A shell
   function `load_key` exports `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD`: in
   `secret` mode from the step env, in `ephemeral` mode from `$KEY_DIR`. The key
   reference is always `env://COSIGN_PRIVATE_KEY`.
   - Extract per-platform provenance:
     `docker buildx imagetools inspect --builder publish "$IMAGE@$DIGEST" --format '{{json .Provenance}}' | jq '.["linux/amd64"].SLSA'`
     (and arm64) into `$RUNNER_TEMP/provenance/<platform>.json`. Each must be a
     JSON object with a non-empty string `.buildDefinition.buildType`; otherwise
     the step fails before any attest call ("provenance predicate for <platform>
     is empty or not SLSA v1").
   - Per-platform coverage check before attesting: the two provenance
     `.buildDefinition` objects must differ after `jq -S -c`, because two equal
     statements could not prove that both platforms are covered. There is no SPDX
     difference check: a multi-arch image can list the same packages on both
     platforms (research.md F8, CI run 50642405331). SBOM per-platform coverage
     comes from the two `syft scan --platform` exports plus the
     attested-equals-exported check in the verify step.
   - Key: `cosign sign --yes --recursive --key env://COSIGN_PRIVATE_KEY "$IMAGE@$DIGEST"`;
     then for each platform `cosign attest --yes --key … --type spdxjson --predicate <sbom>`
     and `--type slsaprovenance1 --predicate <provenance>` on `"$IMAGE@$DIGEST"`.
   - Keyless (when `keyless=yes`): the same four attest calls and the sign call
     without `--key`.
   - Output `signatures` = `key+keyless` or `key`.
17. **Verify the image signatures and attestations.** Platform digests come from
    `.manifest.manifests[]` without the `vnd.docker.reference.type` annotation.
    - Key: `cosign verify --key "$KEY_DIR/cosign.pub"` on the index and both
      platform digests; once more on the index with `--offline=true`.
    - Keyless: `cosign verify --certificate-oidc-issuer https://token.actions.githubusercontent.com
      --certificate-identity-regexp '^https://github\.com/VilnaCRM-Org/bootstrap-infrastructure/\.github/workflows/service-publish\.yml@'
      --certificate-github-workflow-repository "$GITHUB_REPOSITORY"
      --certificate-github-workflow-ref "$GITHUB_REF"
      --certificate-github-workflow-trigger "$GITHUB_EVENT_NAME"
      --certificate-github-workflow-sha "$GITHUB_SHA"` on the same three refs.
    - Attestations: for each type and each method, `cosign verify-attestation
      --type <type>` on the index; decode each envelope
      (`.payload | @base64d | fromjson`); require exactly 2 statements, each with
      `.predicateType` `https://spdx.dev/Document` or `https://slsa.dev/provenance/v1`
      and a `.subject[].digest.sha256` equal to the index digest hex.
    - Content: normalise each decoded `.predicate` with `jq -S -c`. The set of
      the two predicates of a type must equal the set of the two per-platform
      input files from step 16 (normalised the same way), so linux/amd64 and
      linux/arm64 are each covered. Each provenance statement must have a
      non-empty `.predicate.buildDefinition.buildType` equal to the `buildType`
      that `imagetools inspect` reports for its platform. Any empty, missing,
      extra or mismatched predicate fails the step.
    - Negatives: `cosign verify --key "$KEY_DIR/decoy.pub"` on the index must exit
      non-zero and its output must match `no matching (signatures|attestations)`
      (research.md F4). Keyless verify with
      `--certificate-github-workflow-repository VilnaCRM-Org/not-a-repository`
      must exit non-zero and its output must contain
      `expected GithubWorkflowRepository to be "<wrong repo>"`, built from the same
      variable as the flag (the bundle-path text, research.md F9 update). A success, or a
      failure with a different error (for example a network error), fails the
      step.
18. **Push the chart** (chart set). `helm push "$CHART_TGZ" "oci://$REGISTRY/charts"`,
    plus `--plain-http` on the local target only. Capture stdout and stderr
    together (`2>&1 | tee "$RUNNER_TEMP/helm-push.log"`, `pipefail` on), then
    parse `^Digest: (sha256:[0-9a-f]{64})$` from that log (F10); no match fails.
    Outputs `chart` and `chart_digest`.
19. **Sign and verify the chart.** `load_key`; sign
    `"$REGISTRY/charts/$CHART_NAME@$CHART_DIGEST"` with the key, then keyless;
    verify both ways with the step 17 flags; decoy negative.
20. Summary (S6.1 plus key mode, `signing-key`, signatures, attestation counts,
    chart reference and digest, keyless skip reason, or "signing key missing:
    nothing built or pushed" in self-test mode).
21. Failure catalog (S6.1).
22. **Clean up the signing material** (`if: always()`): `rm -rf "$RUNNER_TEMP/cosign"`;
    `helm registry logout ghcr.io` when the target is `ghcr` and a chart was set.
23. GHCR logout (S6.1).

Job outputs map `chart`, `chart-digest` and `signatures` from steps 18 and 16, and
`signing-key` from step 2.

## Self-test `service-publish-selftest.yml`

- Every calling job grants `contents: read`, `packages: write`, `id-token: write`
  (a called job cannot exceed the caller's grant).
- `ok`: S6.1 inputs plus `chart: tests/fixtures/service-publish/chart`; key mode
  `auto` gives an ephemeral key on the local target.
- `arm64-fails`: unchanged inputs; signing steps are skipped in that mode.
- `key-missing` (new): `context: tests/fixtures/service-publish/ok`, `target: local`,
  `signing-key: secret`, `expect-signing-key-failure: true`, no `secrets:` block.
- `assert`: needs all three. Checks: `ok` digest and chart digest match
  `^sha256:[0-9a-f]{64}$`; `ok.chart == localhost:5000/vilnacrm-org/charts/bootstrap-infrastructure`;
  `ok.signatures == key+keyless`, except `key` is accepted when
  `github.repository != 'VilnaCRM-Org/bootstrap-infrastructure'` (a fork of this
  repository), when the PR head repository differs from `github.repository`
  (fork PR), or when the actor is `dependabot[bot]` (no OIDC there). On a push to
  `main` of `VilnaCRM-Org/bootstrap-infrastructure` only `key+keyless` passes; `key-missing.signing-key == missing`, its `digest`,
  `signatures` and `chart` outputs are empty.
- Fixture `tests/fixtures/service-publish/chart/Chart.yaml`: `apiVersion: v2`,
  `name: bootstrap-infrastructure`, `version: 0.1.0`, `type: application`,
  `description`. No templates, so no Kubernetes object is rendered or scanned.

## Tests

- `tests/unit/test_platform_versions.py` and `_cli.py`: cosign schema branches;
  PV014 rows for cosign and helm (missing, mismatch, pass); PV015 matrix (absent +
  empty, absent + set, present + equal, present + differs, private key marker, two
  PEM blocks, malformed body, env key missing); PV015 skipped in fixture mode and
  for non-real pin paths. Policy fixture `fail/PV007-cosign-young.yaml`; PV009 case
  for a cosign version change with unchanged sha256.
- `tests/unit/test_service_publish_workflow_contracts.py`, new and updated cases:
  - interface: inputs, secrets (`required: false`), outputs, permissions;
  - the key requirement step is step 2, has no `if:` and no `continue-on-error`,
    and reads secrets only as `!= ''` booleans;
  - every later step carries the `key == 'present'` guard, except summary,
    failure catalog, cleanup and Log out of GHCR (four exceptions);
  - run the resolve and requirement scripts in `tmp_path` (S6.1 pattern) for:
    ghcr + auto + no secrets → exit 1 and no `key=present`; ghcr + ephemeral →
    exit 1; ghcr + secrets + empty pin → exit 1; ghcr + secrets + pin, no OIDC →
    exit 1; local + auto → present with keyless `no` and a warning when OIDC is
    absent; local + secret + missing + self-test → exit 0 and `key=missing`;
    local + secret + present + self-test → exit 1; self-test with target ghcr,
    with mode auto, or with `expect-build-failure` → exit 1;
  - run the prepare script with a stub `cosign` on `PATH`: equal key passes,
    different key fails, failing `cosign public-key` fails;
  - `secrets.` appears only in env of steps 2, 6, 16 and 19, and steps 6, 16 and
    19 gate it on `key_mode == 'secret'`;
  - in steps 16 and 19 every keyed cosign call comes before any keyless call;
  - no `--tlog-upload=false`, `--insecure-ignore-tlog`, `|| true` after cosign or
    helm, or `continue-on-error`;
  - verify step flags: issuer, anchored identity regexp, four extension flags,
    `--offline=true`, count of 2, both negatives with their error-text match;
  - provenance: the build step carries `version=v1`
    (`test_build_step_flags_are_atomic_and_attested` updated); run the
    predicate-extraction and verify-content jq filters on sample JSON in
    `tmp_path`: a predicate with a non-empty `buildDefinition.buildType` passes;
    an empty object, a missing or empty `buildType`, a `buildType` that differs
    from the inspect value, two equal per-platform provenance predicates, and a decoded set
    that differs from the input files each fail;
  - keyless eligibility: local target in a repository other than the canonical one
    gives `keyless=no` with its reason; `ghcr` never gives `keyless=no`;
  - chart: confine symlink check, name equality, `--plain-http` only on local,
    `helm push … 2>&1` captured before the digest regex, push after step 17;
  - key guard exceptions are exactly the four named steps;
  - install step: cosign and helm URLs and sha256 checks;
  - self-test wiring (four jobs, permissions, `key-missing` inputs, no `secrets:`),
    fixture chart name equals the repository name.

## Security notes

- The private key exists only in the environment of steps 6, 16 and 19 in
  `secret` mode. The build step and BuildKit never see it.
- The OIDC token is requested by cosign in steps 16 and 19 only. BuildKit runs in
  its own container without the runner's request token.
- `auto` mode never hands the real key to pull request runs, even when the caller
  passes the secrets.
- A key that does not match the committed public key fails before the push, so a
  rotated or wrong secret cannot sign silently.
- Key signatures go to Rekor, so every use of the key is public. Monitoring the
  log for the key fingerprint is S6.8.
- After the push, a later failure can leave an untagged, unsigned or key-only
  digest in GHCR. It is never keyless-only (key first), never has a tag, and S6.3
  dispatches only after the job succeeds; admission (S6.4) rejects it.
- The chart tree must be symlink-free and the chart name must equal the image
  name, so a caller cannot publish a chart under another service's name.
- Rekor exposure (documented as a limitation): keyless certificates in the public
  log name the calling repository, ref and workflow, so a private service
  repository leaks its name; very large SBOM attestations may hit Rekor size
  limits. All current service repositories are expected to be public; a private
  one needs an owner decision before it adopts the workflow.

## Decisions

- D1 cosign v3.1.6 with v3 defaults (bundle format, signing config); key
  signatures logged in Rekor.
- D2 one job; signing after the S6.1 checks, chart push after image verification.
- D3 every attestation has the index digest as subject; one statement per
  platform per type per method.
- D4 public key committed at `platform/signing/cosign.pub` and copied into the
  workflow, checked by PV015. Rejected: an organisation variable (changeable
  without review), and deriving the public key from the secret (proves nothing).
- D5 key secrets are environment secrets of the protected main-only environment
  that S6.3 adds (job-level `environment:` in this workflow), stored per publishing
  repository, not organisation secrets. Org secrets are readable by any workflow in a
  selected repository and bypass the protected job. Trade-off: the shared key is
  copied into each repository's environment and a rotation must update each copy.
- D6 `auto` key mode; `ephemeral` never on the GHCR target.
- D7 AC2 runtime proof through `expect-signing-key-failure`, which can only stop
  the job, never publish.
- D8 keyless skipped only on the local target, when there is no OIDC token (fork
  PRs, Dependabot) or the owner is not `vilnacrm-org` (forks of this repository).
- D9 BuildKit provenance pinned to SLSA v1 (`version=v1`) and checked by content
  (`buildType`, per-platform predicates), not only by predicate type.

## Handoffs

- S6.3 and S6.4: the keyless SAN is the bootstrap reusable workflow at the
  caller's pinned ref (`…/service-publish.yml@<sha>`), not the service workflow.
  Service identity lives in the certificate extensions (repository, ref
  `refs/heads/main`, trigger `push`). The S6.4 policy text "SAN of
  `service-publish.yml@refs/heads/main`" needs this correction.
- S6.4: configure policy-controller for Sigstore bundles and the key authority
  from `platform/signing/cosign.pub`.
- S6.8 and S23.6: custom trust root, `--offline` without network, key rotation
  and the authority list.
- S7.11: chart tag immutability and chart-only publication of the library and
  umbrella charts.
- S20.1: `ui-toolkit` needs the environment secrets too.

## Owner key set-up (O1, human-only, no key material in any file)

Ordering (review round 1): Do not create the signing secrets (O1) until S6.3 adds the job-level protected `environment:` limited to `main` to this workflow, then store them as environment secrets of that environment in each publishing repository, never as organisation secrets: an organisation secret that is visible to a selected repository can be read by any workflow with write access in that repository, including pull request workflows. When the reusable workflow's job declares `environment:`, the caller repository's environment secrets are used (`on.workflow_call` cannot pass environment secrets). Trade-off: the shared key is copied into each repository and a rotation must update each. Until then the GHCR path stays fail-closed (no public key is committed and no secret exists).

1. On a trusted workstation, download cosign v3.1.6 and check its sha256 against
   `tools.cosign` in `platform/versions.yaml`.
2. In a new empty directory, run
   `cosign generate-key-pair --output-key-prefix vilnacrm-publish` and type a
   strong password at the prompt (never on the command line).
3. Store the key and password as environment secrets of the protected main-only
   environment in each publishing service repository and in `ui-toolkit`:
   `gh secret set COSIGN_PRIVATE_KEY --env <environment> --repo VilnaCRM-Org/<repo> < vilnacrm-publish.key`
   and `gh secret set COSIGN_PASSWORD --env <environment> --repo VilnaCRM-Org/<repo>`
   (enter the password at the prompt). Do not use organisation secrets.
4. Put an escrow copy of the encrypted key and the password in the locked key
   escrow (FR-108 `key-escrow`), or an offline store until that bucket exists.
5. Open a PR that adds `vilnacrm-publish.pub` as `platform/signing/cosign.pub`
   and pastes the same text into `COSIGN_PUBLIC_KEY` of `service-publish.yml`.
   Run `make test-platform-versions` (PV015) and merge after review.
6. Delete the local key files (`shred -u vilnacrm-publish.key`) and close the shell.
7. After a service moves its SHA pin and pushes to `main`, record in #437 the
   output of `cosign verify --key platform/signing/cosign.pub ghcr.io/vilnacrm-org/<svc>@<digest>`
   and of the keyless verify command from `docs/service-publish.md`.
