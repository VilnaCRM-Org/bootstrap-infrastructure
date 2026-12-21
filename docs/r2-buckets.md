# R2 buckets runbook (issue 386, S1.5)

This runbook covers the Cloudflare R2 buckets that `pulumi/clusters` creates,
their protection, and the scoped tokens that reach them. The tokens and the
GitHub secrets come from the owner-run bootstrap project
`pulumi/state-backend/` (see `docs/state-backend.md`). The buckets come from
`/pulumi test|prod up` (see `docs/contabo-provider.md`).

## Buckets

The default jurisdiction is used, location hint `weur`. Every bucket and lifecycle
has `protect` and `retainOnDelete`. Each bucket also gets a lifecycle
rule that aborts incomplete multipart uploads after 7 days.

| Stack | Bucket | Lock | Purpose |
| --- | --- | --- | --- |
| main (prod) | `backups-etcd` | none | k3s etcd snapshots (14 days, kept by k3s) |
| rehearsal (test) | `backups-etcd-rehearsal` | none | rehearsal etcd snapshots |

Only these two buckets are created in this change. The other buckets and all
locks are deferred; see "Follow-up".

## State bucket lifecycle

The state bucket `vilnacrm-pulumi-state` is owned by the bootstrap project, not
by `pulumi/clusters`. It has two rules: abort multipart uploads after 7 days,
and expire objects under `contabo-bootstrap-objects/` after 1 day. Expiry is
best effort, because R2 runs lifecycle rules asynchronously; the reinstall
story deletes each bootstrap object once it is used. Done reports under
`contabo-bootstrap/` and the ledger under `contabo-reinstall/` are kept.

## Tokens and secrets

Names only. No value is ever written down, printed or committed.

| Token (name in Cloudflare) | Grant | GitHub secret | Scope |
| --- | --- | --- | --- |
| `vilnacrm-pulumi-state-r2` (existing) | Item Read/Write on `vilnacrm-pulumi-state` (eu) | org `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | unchanged |
| `contabo-clusters-r2-read` | Workers R2 Storage Read, account | org `CLOUDFLARE_R2_READ_TOKEN` | selected: this repository |
| `contabo-clusters-r2-admin` | Workers R2 Storage Write, account | env `CLOUDFLARE_R2_ADMIN_TOKEN` | `contabo-test`, `contabo-prod` |
| `contabo-clusters-test-admin` (issue 751) | Workers R2 Storage Write, Cloudflare Tunnel Write, Access: Apps and Policies Write (account) plus DNS Write on the test zone only | env `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` | `contabo-test` |
| `contabo-clusters-prod-admin` (issue 751) | same, DNS Write on the prod zone only | same name | `contabo-prod` |
| `k3s-etcd-main` | Item Read/Write on `backups-etcd` | env `K3S_ETCD_S3_ACCESS_KEY_ID`, `K3S_ETCD_S3_SECRET_ACCESS_KEY` | `contabo-prod` |
| `k3s-etcd-rehearsal` | Item Read/Write on `backups-etcd-rehearsal` | same names | `contabo-test` |

In `contabo-pulumi.yml` the token reaches Pulumi as `CLOUDFLARE_API_TOKEN`:

- `preview-run` and `apply-plan`: from `CLOUDFLARE_R2_READ_TOKEN`, on the
  Pulumi step only.
- `apply-run`: from `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`, falling back to
  `CLOUDFLARE_R2_ADMIN_TOKEN` until the owner has run `make state-backend-up`
  (the R2 resources keep working, Zero Trust stays disabled meanwhile), on the
  `up --plan` step only, after the environment approval.
- `reinstall-run`: `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` on the reinstall step only,
  with no fallback; the helper fetches the tunnel tokens with it.
- The old shared `CLOUDFLARE_R2_ADMIN_TOKEN` is retired by a follow-up once the
  new secrets exist. The read token stays R2-read only and never gains a Tunnel
  permission (Tunnel Write can read connector tokens, and PR previews run
  PR-head code).
- No other job or step holds either secret. The Pulumi program never passes the
  token to the provider, so it is not in state or in the plan digest. The
  preview redaction also scrubs it.

## Owner order of operations

Do these in order. Do not post any `/pulumi` command before step 3 is done.

1. Review the PR.
2. From the PR head, run the bootstrap project locally. It needs no merge.
   - Create a new short-lived Cloudflare bootstrap token with the same two
     permissions as in `docs/state-backend.md`.
   - Log in to GitHub with `gh auth login --scopes admin:org,repo`. The account
     must be a repository admin, because environment secrets need it.
   - Run `make state-backend-preview`. It must show only creates: four tokens,
     one org secret, six environment secrets and one lifecycle. Stop on
     anything else. The make targets always run against the owner-only local
     backend; the R2 copy of the `state` stack is a stale snapshot.
   - Run `make state-backend-up`, then export the `state` stack and store the
     export encrypted offline (`docs/state-backend.md` section 4).
   - Revoke the bootstrap token and remove it from the keyring.
   - If Cloudflare refuses an etcd token (`k3s-etcd-main` or
     `k3s-etcd-rehearsal`) because its bucket does not exist yet, the other
     resources are still applied. Continue with steps 3 to 6, which create
     the buckets, then run `make state-backend-preview` and
     `make state-backend-up` again with a new bootstrap token. The preview
     must show only the missing token and its two environment secrets.
3. Check the secret names (names only, never values):
   - `gh secret list --org VilnaCRM-Org` lists `CLOUDFLARE_R2_READ_TOKEN`.
   - `gh secret list --env contabo-test --repo VilnaCRM-Org/bootstrap-infrastructure`
     and the same with `contabo-prod` list `CLOUDFLARE_R2_ADMIN_TOKEN`,
     `K3S_ETCD_S3_ACCESS_KEY_ID` and `K3S_ETCD_S3_SECRET_ACCESS_KEY`.
4. On the PR: `/pulumi test preview`, then `/pulumi test up`. Approve
   `contabo-test` on the `apply-run` job.
5. Idempotence: post `/pulumi test preview` again. Every R2 step must be
   `same`. Any difference stops the rollout; fix it in a reviewed commit.
   A drift fix always needs a reviewed program or guard change.
6. `/pulumi prod preview`, `/pulumi prod up`, approve `contabo-prod`, then
   `/pulumi prod preview` again. Every R2 step must be `same`.
7. Merge last (owner). Main then never sees a Cloudflare resource without the
   read token in place.
8. After the rehearsal cluster is up (story S1.8), run `k3s etcd-snapshot ls`
   on the node. It must list S3 snapshots. This proves the etcd token resource
   key. It reads metadata only.

## Approval gate notes

- The `contabo-<env>` environment gate sits on `apply-run`, not on
  `apply-plan`. One approval per `up` stays. The approver sees the saved plan
  and the guard result first.
- `apply-plan` now runs before the approval, with the same code and
  credentials as the preview.
- A pending `apply-run` holds the `contabo-apply` concurrency group. A pending
  test `up` blocks a prod `up` until it is approved, rejected or cancelled.

## Accepted risks

- R1: the admin token can change every R2 bucket of the account, including the
  state bucket. It exists only in the two protected environments. The guard
  refuses destructive bucket steps, buckets are protected, and the state bucket
  is owned by another stack.
- R2: the read token can read every object (etcd snapshots, pg backups) and is
  available to `preview-run`. The token is account-wide (Cloudflare has no
  narrower permission group for bucket configuration) and any same-repo
  workflow can reach it. This is comparable to the Contabo API credentials
  that preview-run already holds. Etcd snapshots contain Kubernetes Secrets and
  later pg backups hold customer data, so before those buckets hold data enable
  k3s `--secrets-encryption` and the pgBackRest repository cipher (tracked as
  S1.8 and follow-up #796).
- R3 (issue 751): Tunnel and Access permissions are account-wide on one Free
  account, so the test token (`contabo-clusters-test-admin`) can still change
  prod tunnels and Access applications; only DNS Write is limited to one zone.
  Keep the `contabo-test` environment approval as strict as `contabo-prod`. The
  zone ids come from the state-backend config `zoneIds` (`test`, `prod`); while
  one is a `REPLACE_WITH_` placeholder that token is created without its DNS
  policy and a warning is shown.
- The provider behaviour (permission group names, `location` casing, lock
  condition fields) is verified only by the first owner preview.

## Follow-up

These buckets and their locks move to a follow-up issue: `backups-pg`,
`backups-pg-rehearsal`, `log-archive` (Age 400 days lock), `backups-copy-locked`
(Age 30 days lock), `pulumi-state-backup` and `key-escrow` (Indefinite lock).
The guard already refuses destructive operations on locks and lifecycles, and
a lock update, so the follow-up can add them safely.
