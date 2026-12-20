# Architecture: S1.5 R2 buckets and protection (issue 386)

## Placement

| Concern | Project | Applied by |
| --- | --- | --- |
| Buckets, lifecycle, locks | `pulumi/clusters` (`main` = prod, `rehearsal` = test) | `/pulumi test|prod up` PR comment, Kravalg approval on `contabo-<env>` |
| CI and etcd tokens, GitHub secrets | `pulumi/state-backend` (stack `state`) | Owner, locally (`make state-backend-up`); never CI |
| Policy gate | `scripts/contabo_preapply_guard.py` | Every `/pulumi` preview and apply |

E1 names `pulumi/clusters` as the home of the R2 buckets. A token that can
create buckets cannot be minted in CI without a root of trust; the existing
owner-run bootstrap stack is that root (FR-12 of issue 749), so the tokens go
there. This adds no new manual seed: the owner reuses the documented
bootstrap-token procedure.

## Modules

- `pulumi/clusters/_r2_layout.py` (new, pure, no Pulumi import):
  `BucketSpec(name, lock: LockSpec | None)`, `LockSpec(kind, max_age_seconds)`,
  `buckets_for_stack(stack) -> tuple[BucketSpec, ...]`, constants
  `JURISDICTION = "default"`, `LOCATION = "weur"`,
  `ABORT_MULTIPART_SECONDS = 7 * 86400`. Unknown stack raises `ValueError`.
- `pulumi/clusters/__main__.py`: reads `cloudflareAccountId` from config,
  declares an explicit `cloudflare.Provider("cloudflare")` (token from the
  `CLOUDFLARE_API_TOKEN` environment, read by the Terraform provider itself;
  `api_token` is never passed), then per spec an `R2Bucket`, an
  `R2BucketLifecycle` and, when locked, an `R2BucketLock`, all with
  `protect=True, retain_on_delete=True`, lifecycle and lock `depends_on` the
  bucket. Exports `r2Buckets` (names). The existing instance and firewall code
  is unchanged.
- `pulumi/clusters/requirements.txt`: add `pulumi-cloudflare==6.15.0` (same
  pin as `state-backend`).
- `pulumi/clusters/Pulumi.{main,rehearsal}.yaml`:
  `contabo-clusters:cloudflareAccountId: fb15399f7f93bedd6ccff4e5b0f27f43`
  (not secret).
- `pulumi/state-backend/_token_digest.py`: add
  `account_resource_key(account_id)` (`com.cloudflare.api.account.<id>`);
  `r2_bucket_resource_key` already takes a jurisdiction.
- `pulumi/state-backend/__main__.py`: add the read and admin tokens, two etcd
  tokens, `github.ActionsEnvironmentSecret` resources (repository
  `bootstrap-infrastructure`, environments `contabo-test`/`contabo-prod`), and
  one org secret. Permission groups are looked up by name; a missing group
  raises `RunError`. All new resources `protect=True`. Secret outputs are not
  exported (the helper does not need them).
- `scripts/contabo_preapply_guard.py`: `CLOUDFLARE_PROTECTED_TYPES` =
  `cloudflare:index/r2Bucket:R2Bucket`, `.../r2BucketLifecycle:R2BucketLifecycle`,
  `.../r2BucketLock:R2BucketLock`, `cloudflare:index/zone:Zone`.
  Allowlist adds the first three (zone stays refused for create until its
  story). New `_cloudflare_step_findings`: destructive op refused; lock update
  refused; create/update without `protect` and `retainOnDelete` refused.
- `.github/workflows/contabo-pulumi.yml`: step-level `CLOUDFLARE_API_TOKEN`
  on three Pulumi steps; the `contabo-<env>` gate moves from `apply-plan` to
  `apply-run` (FR-8).
- `scripts/contabo_stack.py`: `CLOUDFLARE_API_TOKEN` in `PREVIEW_SCRUB_ENV`.

## Bucket table

| Stack | Bucket | Lock | Purpose |
| --- | --- | --- | --- |
| main | `backups-etcd` | none | k3s etcd snapshots (14 d by k3s) |
| main | `backups-pg` | none | pgBackRest repository and WAL |
| main | `log-archive` | Age 400 d | access/WAF (365 d) and audit (400 d) logs |
| main | `backups-copy-locked` | Age 30 d | locked copy of etcd and pg backups |
| main | `pulumi-state-backup` | none | age-encrypted stack export (ADR-49) |
| main | `key-escrow` | Indefinite | age-encrypted key escrow |
| rehearsal | `backups-etcd-rehearsal` | none | rehearsal etcd snapshots |
| rehearsal | `backups-pg-rehearsal` | none | rehearsal pg backups |

## Token and secret table

| Token (name in Cloudflare) | Grant | GitHub secret | Scope |
| --- | --- | --- | --- |
| `vilnacrm-pulumi-state-r2` (existing) | Item Read/Write, `vilnacrm-pulumi-state` (eu) | org `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` | unchanged |
| `contabo-clusters-r2-read` | Workers R2 Storage Read, account | org `CLOUDFLARE_R2_READ_TOKEN` | selected: this repo |
| `contabo-clusters-r2-admin` | Workers R2 Storage Write, account | env `CLOUDFLARE_R2_ADMIN_TOKEN` | `contabo-test`, `contabo-prod` (only `apply-run`, after approval) |
| `k3s-etcd-main` | Item Read/Write, `backups-etcd` (default) | env `K3S_ETCD_S3_ACCESS_KEY_ID`/`_SECRET_ACCESS_KEY` | `contabo-prod` |
| `k3s-etcd-rehearsal` | Item Read/Write, `backups-etcd-rehearsal` (default) | same names | `contabo-test` |

## Order of operations (owner)

1. Review this PR. Owner, locally, from the PR head (the state-backend stack
   is owner-local and needs no merge): new short-lived bootstrap token (same
   two permissions as in `docs/state-backend.md`), a GitHub token with
   `admin:org` and repository admin (environment secrets),
   `make state-backend-preview` (only creates and one lifecycle create),
   `make state-backend-up`, revoke the bootstrap token.
2. Metadata check, names only: `gh secret list --org VilnaCRM-Org` lists
   `CLOUDFLARE_R2_READ_TOKEN`; `gh secret list --env contabo-test` and
   `--env contabo-prod` list `CLOUDFLARE_R2_ADMIN_TOKEN` and the two
   `K3S_ETCD_S3_*` names.
3. On this PR: `/pulumi test preview`, `/pulumi test up`, approve
   `contabo-test` on `apply-run`.
4. `/pulumi test preview` again: every R2 step must be `same` (AC4). Any diff
   stops the rollout; fix it in a reviewed commit.
5. `/pulumi prod preview`, `/pulumi prod up`, approve `contabo-prod`, then
   `/pulumi prod preview` again (all `same`).
6. Merge (owner). Main then never sees a Cloudflare resource without the
   read token in place.
7. After S1.8 brings up the rehearsal cluster: on the node,
   `k3s etcd-snapshot ls` lists S3 snapshots (proves the etcd token resource
   key); metadata only.

## Risks and decisions

- R1: the admin token can change every R2 bucket of the account, including the
  state bucket. Mitigation: it exists only in the two protected environments
  (Kravalg approval), the guard refuses destructive bucket steps, buckets are
  protected, and the state bucket is owned by another stack.
- R2: the read token can read every object (etcd snapshots, pg backups) and is
  available to `preview-run`. The token is account-wide (Cloudflare has no
  narrower permission group for bucket configuration) and any same-repo
  workflow can reach it. This is comparable to the Contabo API credentials
  that preview-run already holds. Etcd snapshots contain Kubernetes Secrets and
  later pg backups hold customer data, so before those buckets hold data enable
  k3s `--secrets-encryption` and the pgBackRest repository cipher (tracked as
  S1.8 and follow-up #796).
- R3: provider behaviour (permission group names, `location` casing, lock
  condition fields) is unverified at runtime; the first owner preview confirms
  it. Tests use fakes.
- R4: PR 793/794 touch `__main__.py`, the guard and the workflow; changes here
  are additive blocks to keep rebases trivial.
- D1: no expiry on `contabo-bootstrap/` (done reports). S1.8 moves bootstrap
  objects to `contabo-bootstrap-objects/`; the state-backend stack expires that
  prefix after 1 day (FR-11). The lifecycle resource replaces the bucket's
  whole lifecycle config, so it also carries the 7-day abort rule.
- D2: locks are whole-bucket; `log-archive` takes the longer 400 d period
  instead of per-prefix rules whose layout Vector has not fixed yet.
- D3: the gate moves to `apply-run` instead of adding a second approval: one
  approval per up stays, and the approver sees the saved plan and guard result
  first. PR 794's `reinstall-run` keeps its own gate.
- D4: the 1-day expiry is best-effort (R2 runs lifecycle asynchronously);
  S1.8 still deletes each bootstrap object once consumed.
