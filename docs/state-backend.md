# State-backend runbook (issue 749, S38.1, FR-12..FR-16)

This runbook covers the Cloudflare R2 state backend that
`contabo-pulumi.yml`, `contabo-drift.yml` (read-only nightly preview) and
`contabo-state-backup.yml` use, and the one
bootstrap Pulumi project (`pulumi/state-backend/`) that creates it. Every
step is owner-run on the owner's workstation. **Never run the bootstrap stack
in CI.** Follow the sections in order; each command is complete as written.

## 1. Prerequisites (once)

1. Tools: `secret-tool` (package `libsecret-tools`), `gh`, the Pulumi CLI
   3.223.0 and the repository's `uv` environment (AGENTS.md rule 6).
2. Cloudflare bootstrap token. First make sure R2 is enabled with billing:
   in the Cloudflare dashboard open R2 for the account and enable it, which
   needs a billing (payment) method on the account; the bucket creation in
   the first `make state-backend-up` fails otherwise. Then, in the dashboard,
   create an **account-owned** API token with exactly two permissions, *Account API
   Tokens Edit* and *Workers R2 Storage Edit*, and a short TTL. Store it in
   the keyring; `secret-tool` prompts for the value, so it never appears on a
   command line or in shell history:

   ```bash
   secret-tool store --label="VilnaCRM Cloudflare bootstrap token" \
     service vilnacrm account cloudflare-bootstrap
   ```

3. State-backend passphrase. Generate a long random passphrase in your
   password manager (it encrypts the secrets of the bootstrap stack `state`)
   and store it in the keyring:

   ```bash
   secret-tool store --label="VilnaCRM state-backend passphrase" \
     service vilnacrm account state-backend-passphrase
   ```

   Keep the same passphrase in your offline password store as well (see
   "Disaster recovery"). Losing it makes the bootstrap stack's state
   undecryptable.
4. GitHub login with the `admin:org` and `repo` scopes, from an account that
   is a repository admin. The `pulumi-github` provider creates and updates
   organization Actions secrets and variables, and since issue 386 also
   environment secrets, which need repository admin. A read-only token is not
   enough:

   ```bash
   gh auth login --scopes admin:org,repo
   gh auth status
   ```

   `gh auth status` must list `admin:org` and `repo` among the token scopes.
5. Repository id. Look up the numeric id and set it in
   `pulumi/state-backend/Pulumi.state.yaml` (`contabo-state-backend:repositoryId`)
   through a reviewed PR:

   ```bash
   gh api repos/VilnaCRM-Org/bootstrap-infrastructure --jq .id
   ```

   While the placeholder is committed, `make state-backend-preview` warns and
   `make state-backend-up` refuses.
6. Provider pins. `pulumi/state-backend/requirements.txt` pins
   `pulumi-cloudflare==6.15.0`, `pulumi-github==6.13.1` and
   `pulumi-random==4.19.2`, verified on 2026-12-18 to install together with
   `pulumi==3.223.0`. Install them: `pulumi -C pulumi/state-backend install`. Confirm the provider API
   names listed in the header of `pulumi/state-backend/__main__.py` at the
   first preview.

`scripts/contabo_state_backend.py` (behind every `make state-backend-*`
target) reads the token and the passphrase with `secret-tool lookup` and the
GitHub token with `gh auth token`, each a fixed-argv subprocess without a
shell. It passes them only in the environment of the one `pulumi` child that
needs them and never prints, logs or writes them. It selects the backend per
child with `PULUMI_BACKEND_URL`, so your global `pulumi login` is never
changed. A missing keyring entry or GitHub login stops the command with a
message naming the exact `secret-tool store` or `gh auth login` command.

## 2. First setup

1. `make state-backend-init` creates the local backend directory
   `~/.pulumi-bootstrap` and the stack `state` on it with the passphrase
   secrets provider. Pulumi writes an `encryptionsalt:` line into
   `pulumi/state-backend/Pulumi.state.yaml`; the salt is not secret, commit it
   through a reviewed PR.
2. `make state-backend-preview` and read the diff. It must show only
   *creates*: the R2 bucket (jurisdiction `eu`), the account token, the
   random passphrase, three organization secrets and one organization
   variable. Anything else is a sign of stale state or changed config; stop
   and investigate. For an existing deployment that adds issue 386, the
   preview must show only creates: four tokens, one organization secret, six
   environment secrets and one lifecycle.
3. `make state-backend-up` previews again with `--json --save-plan`, refuses
   if any step would delete, replace or discard a resource (there is no
   override), and then applies exactly that saved plan with `up --plan`.
4. `make state-backend-migrate` moves the bootstrap stack into the bucket it
   just created. It reads the stack's secret outputs `r2AccessKeyId` and
   `r2SecretAccessKey` in memory, exports the local state to a temporary
   file, creates the stack `state` on the R2 backend
   (`s3://vilnacrm-pulumi-state?endpoint=<account-id>.eu.r2.cloudflarestorage.com&region=auto&s3ForcePathStyle=true`)
   and imports the export there. The R2 keys exist only in that child's
   environment. On success it writes `~/.pulumi-bootstrap/migrated-to-r2`,
   after which `preview`, `up` and `migrate` refuse the stale local state.
   **Verify the R2 query parameters (`endpoint`, `region`,
   `s3ForcePathStyle`) against the current Pulumi S3-backend documentation
   before this step.** The `.eu.` endpoint is required because the bucket is
   EU-jurisdiction.
5. `make state-backend-init-stacks` creates the Contabo stacks `test` and
   `prod` (project `contabo-clusters`) on the R2 backend with the passphrase
   secrets provider, keyed with the CI passphrase (the bootstrap stack's
   secret output `pulumiConfigPassphrase`, the same value as the organization
   secret `PULUMI_CONFIG_PASSPHRASE`). Pulumi may write
   `pulumi/clusters/Pulumi.test.yaml` and `Pulumi.prod.yaml` holding only an
   `encryptionsalt`; do not commit them (see "Passphrases and salts").
6. Take the offline disaster-recovery copy (section 4) before removing
   anything.
7. Revoke the Cloudflare bootstrap token in the dashboard and remove it from
   the keyring: `secret-tool clear service vilnacrm account cloudflare-bootstrap`.
**Resuming an interrupted migration.** If step 4 stops half way, do not repeat
it blindly. First read the state of both copies, metadata only: the local
checkpoint exists under `~/.pulumi-bootstrap`, and the `migrated-to-r2` marker
exists only after the import finished. Then check whether the stack `state`
already exists on R2 (`pulumi stack ls` against the R2 login URL). If the
marker is present, the migration finished; go on to step 5. If the stack
exists on R2 but the marker is absent, compare `pulumi stack export` of both
copies (digest only, never print it): when the digests match, write the marker
and continue; when they differ, the local copy is the newer one (nothing else
may have applied locally since the export), so delete the incomplete R2 stack
with `pulumi stack rm --force` against R2 and run step 4 again. Never run a
local `up` between the export and the marker.

8. Confirm, metadata only, that the organization secrets `R2_ACCESS_KEY_ID`,
   `R2_SECRET_ACCESS_KEY`, `PULUMI_CONFIG_PASSPHRASE` and the variable
   `R2_ACCOUNT_ID` exist, each with visibility `selected` and only
   `bootstrap-infrastructure` selected: `gh secret list --org VilnaCRM-Org`
   and `gh variable list --org VilnaCRM-Org`. Nobody needs to see a secret
   value.

## 2a. Issue 386 additions (R2 buckets and scoped tokens)

The same bootstrap project now also creates, all `protect=True`:

- Four account-owned tokens: `contabo-clusters-r2-read`,
  `contabo-clusters-r2-admin`, `k3s-etcd-main` and `k3s-etcd-rehearsal`.
- The organization secret `CLOUDFLARE_R2_READ_TOKEN` (selected repository:
  this one).
- The environment secrets `CLOUDFLARE_R2_ADMIN_TOKEN`,
  `K3S_ETCD_S3_ACCESS_KEY_ID` and `K3S_ETCD_S3_SECRET_ACCESS_KEY` in
  `contabo-test` and `contabo-prod`. The admin token goes to both; the etcd
  keys of `k3s-etcd-main` go to `contabo-prod` and those of
  `k3s-etcd-rehearsal` to `contabo-test`.
- A lifecycle on the state bucket: abort multipart uploads after 7 days and
  expire objects under `contabo-bootstrap-objects/` after 1 day (best effort).
  Done reports and the reinstall ledger are kept.

Creating environment secrets needs the GitHub scopes `admin:org` and `repo`
and a repository admin. Run it from the PR head: `make state-backend-preview`,
then `make state-backend-up`, then revoke the bootstrap token. Both
targets always use the owner-only local backend under `~/.pulumi-bootstrap`,
with or without the migration marker; the marker only makes `migrate` refuse.
The R2 copy of the `state` stack is never read by `preview` or `up`. After
every `make state-backend-up`, export the stack and store it encrypted offline
(section 4). The full order,
including the secret-name check and the first `/pulumi` runs, is in
`docs/r2-buckets.md`.

## 2b. Issue 751 additions (clusters admin tokens)

The bootstrap project also creates two account-owned tokens,
`contabo-clusters-test-admin` and `contabo-clusters-prod-admin`: Workers R2
Storage Write, Cloudflare Tunnel Write and Access: Apps and Policies Write on
the account, plus DNS Write, Zone Settings Write, Zone WAF Write (#691) and Cache Settings Write (#694) on only that environment's zone. Each is stored as
the environment secret `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` of `contabo-test` and
`contabo-prod`. Existing tokens and secrets do not change, so the first
preview must show only creates (two tokens, two environment secrets). Tokens
created while `zoneIds` were placeholders are updated in place once the ids are
committed.

Adding a permission group to an existing token (Cache Settings Write and Read,
#694) is an update in place, not a replacement: in the pinned provider
(`pulumi-cloudflare` 6.15.0, bridging `cloudflare_account_token` of
terraform-provider-cloudflare at commit b2277b8) only `account_id` forces a
replacement; `policies` is a plain required list, and `Update` calls the
token update API and writes the stored `value` back to the state. The token
value, and so the environment secrets, stay valid. A preview that shows a
replace or delete of a token is refused by `make state-backend-up`; stop and
ask the owner in that case.

- New config `contabo-state-backend:zoneIds` with `test` and `prod` in
  `pulumi/state-backend/Pulumi.state.yaml`, both `REPLACE_WITH_` placeholders
  until the Cloudflare zones exist (#763). While one is a placeholder, that
  token is declared without its zone policy (DNS, Zone Settings, Zone WAF and
  Cache Settings Write) and the preview warns; commit the
  zone id and run `make state-backend-up` again to add it.
- Permission groups are matched by name and scope
  (`com.cloudflare.api.account` or `com.cloudflare.api.account.zone`), exactly
  once each; a missing or duplicate match fails the run, including the
  #691 and #694 groups (Zone Settings Write, Zone WAF Write, Cache Settings
  Write and Read), so a wrong name blocks the
  #751 token creates too. The exact names and scope strings are confirmed at
  the first preview.
- Residual risk: R2 Storage Write, Tunnel Write and Access Write cannot be
  narrowed below the account, so the test token can reach prod tunnels,
  Access objects and R2 buckets by direct API calls. Reviewed plans are held
  to the stack's own resources by the pre-apply guard, which runs from the PR
  head, so the environment approval of the apply, after reviewing the whole
  diff, is the boundary against a write-access author. Mitigations and the
  owner's environment settings: `docs/cloudflare-access.md`, "Test token reach
  and its mitigations".

## 2c. Issue 751 additions (edge drift read tokens)

The bootstrap project also creates, per environment (`test`, `prod`):

- the GitHub environment `contabo-<env>-drift` of this repository: no
  required reviewer, administrator bypass off, and one deployment branch
  policy, the branch `main` (`custom_branch_policies: true`,
  `protected_branches: false`);
- the account-owned, read-only token `contabo-clusters-<env>-edge-read`:
  Cloudflare Tunnel Read and Access: Apps and Policies Read on the account,
  and Zone Read, DNS Read, Zone Settings Read, Zone WAF Read and Cache Settings
  Read on only that environment's zone (the zone policy is left out, with a warning, while
  `zoneIds.<env>` is a placeholder). It holds no write group and no R2 group,
  and never Tunnel Write, which can read connector tokens;
- the environment secret `CLOUDFLARE_EDGE_READ_TOKEN` of
  `contabo-<env>-drift`, read only by the edge pass of the nightly `drift`
  job of `contabo-drift.yml` (`docs/contabo-provider.md`, "Drift and
  idempotence").

The seven groups are matched by name and scope exactly once each, like the
admin groups; `Access: Apps and Policies Read` also exists at zone scope,
which is why the scope is part of the match. The names come from the
Cloudflare API token permissions reference (checked 2026-12-22); the scope
strings are confirmed at the first preview.

Owner step: run `make state-backend-preview` from the PR head. It must show
only creates: two environments, two deployment branch policies, two tokens
and two environment secrets, and no change to any existing token or secret.
When these resources exist and only a permission group is added (as for
`Cache Settings`, #694), it must instead show an in-place update of exactly the
four tokens (admin and edge read, test and prod) and nothing else.
Then `make state-backend-up`, then the offline export (section 4). The
nightly drift job fails closed (both legs `failed`, and a `test` failure
blocks `/pulumi prod up`) until the environment, its branch policy and the
secret exist, so apply this before the PR merges or right after it. To
confirm without reading a value: Settings, Environments, `contabo-<env>-drift`
lists `main` under "Deployment branches and tags" and the secret
`CLOUDFLARE_EDGE_READ_TOKEN`; the next nightly (or a manual dispatch of
`contabo-drift.yml` from `main`) reaches the analysis for both environments.

## 3. Passphrases and salts

- Two passphrases exist. The **state-backend passphrase** (keyring entry
  `state-backend-passphrase`, owner-only) encrypts the secrets of the
  bootstrap stack `state`. The **CI passphrase** (the bootstrap stack's
  `RandomPassword`, organization secret `PULUMI_CONFIG_PASSPHRASE`) encrypts
  the Contabo stacks `test` and `prod`. They are never interchangeable.
- `pulumi/state-backend/Pulumi.state.yaml` carries the `encryptionsalt` of
  the stack `state` after `make state-backend-init`; commit it.
- The stacks `test` and `prod` hold no secret config, so the committed
  `pulumi/clusters/Pulumi.rehearsal.yaml` and `Pulumi.main.yaml` (selected
  with `--config-file`) need no `encryptionsalt`; secrets in their state use
  the secrets-provider state stored with the deployment. **This is to be
  confirmed at the first operator preview** (`/pulumi test preview`): if
  Pulumi writes or requires a salt in the `--config-file` file, add that one
  line to the committed file through a reviewed PR.
- The helper drops any ambient `PULUMI_CONFIG_PASSPHRASE_FILE` from its child
  environments so it can never override the passphrase it sets.

## 4. Disaster recovery

The bucket must not be the only copy of the state. Keep both of the
following in the owner's offline store (password manager or vault), never in
the repository and never in CI:

1. The state-backend passphrase (prerequisite 3).
2. An offline `pulumi stack export` of the bootstrap stack. Take it right
   after `make state-backend-migrate` and again after every
   `make state-backend-up`: the `state` stack stays on the local backend, which
   is authoritative. Without `--show-secrets` the export holds secrets only as
   ciphertext under the state-backend passphrase:

   ```bash
   PULUMI_BACKEND_URL="file://${HOME}/.pulumi-bootstrap" \
     pulumi -C pulumi/state-backend --non-interactive stack export \
     --stack state --file state-backend-export.json
   ```

   Move `state-backend-export.json` into the offline store, then delete the
   local copy of the export. **Keep `~/.pulumi-bootstrap` as it is**, the
   stack files and `~/.pulumi-bootstrap/migrated-to-r2` both. The stack files
   are the authoritative `state` stack that `make state-backend-preview` and
   `-up` always use. The R2 copy under `.pulumi/stacks/contabo-state-backend`
   in `vilnacrm-pulumi-state` is a stale migration snapshot: CI can write it,
   `preview` and `up` never read it, and it must not be restored from. The
   marker makes `migrate` refuse, which stops a repeated bootstrap from creating a second bootstrap stack
   whose apply would overwrite the organization secret
   `PULUMI_CONFIG_PASSPHRASE`. If the marker is ever lost, do not run `init`;
   restore from the offline export instead. The export command reads only the
   local backend; set `PULUMI_CONFIG_PASSPHRASE` only if Pulumi asks for it.

`contabo-state-backup.yml` keeps daily encrypted exports of `test` and `prod`
for 90 days; it does not cover the bootstrap stack, which is why the offline
copy above is mandatory. To restore the bootstrap stack, create `state` on a
reachable backend with `pulumi stack init state --secrets-provider
passphrase` and `pulumi stack import --file state-backend-export.json` using
the stored passphrase.

## 5. Token rotation (manual, not automatic)

Nothing rotates the scoped R2 token on its own. The token is
`protect=True`, so rotation is **unprotect, then replace**, previewed first,
as a reviewed operator change against the stack `state` on the owner's
local backend (`~/.pulumi-bootstrap`; never the stale R2 copy):

1. Seed a fresh Cloudflare bootstrap token (prerequisite 2).
2. `pulumi state unprotect` the token's URN in stack `state`.
3. Preview, then apply, a replacement of only that token
   (`pulumi preview --replace <token URN>`, then `pulumi up --replace <token
   URN>` on the reviewed result). The same apply writes the new derived keys
   into the organization secrets.
4. Re-protect the new token (`pulumi state protect`), take a new offline
   export, revoke the bootstrap token.

`make state-backend-up` refuses any replace by design, so it is not the
rotation path. The local backend needs no R2 credential, so replacing the
token does not cut off the session.

The GitHub organization secrets are updated by one `pulumi up`, but the
running workflows read them at start. Before step 3, disable the
`contabo-state-backup` schedule and make sure no `contabo-pulumi` run is
queued or waiting for approval; after step 3, check that `R2_ACCESS_KEY_ID`
and `R2_SECRET_ACCESS_KEY` both show the update time of the apply and run the
backup workflow once by hand. If an apply stops half way, repeat step 3
until both secrets match the new token.

The direct `pulumi` commands of steps 2 to 4 do not go through the helper, so
supply its execution context yourself in the session shell: select the
local backend without touching your global login by exporting
`PULUMI_BACKEND_URL=file://$HOME/.pulumi-bootstrap`, export the bootstrap
stack's passphrase (`PULUMI_CONFIG_PASSPHRASE`, read from the keyring, never
typed on the command line), set `CLOUDFLARE_API_TOKEN` to the fresh bootstrap
token, set `GITHUB_TOKEN` from `gh auth token` (scope `admin:org`, needed to
write the organization secrets in step 3, never typed on the command line),
and run every command with `pulumi -C pulumi/state-backend --stack state`.
Open a new shell for the session and close it afterwards, so none of
those values stays in the global Pulumi login or the environment.

If `make state-backend-init-stacks` stops after one stack was created, do not
delete it. Re-run the missing one only, with current credentials and the same
helper: `make state-backend-init-stacks STACK=prod` (or `STACK=test`). A
stack that Pulumi reports as already existing is healthy; leave it alone. The
helper reads the R2 keys and the CI passphrase from the local bootstrap
checkpoint, so it only works while that checkpoint is present and current. If
it was cleaned up or holds retired credentials, create the missing stack by
hand with the current values instead: log in to the R2 backend URL, export the
current S3 key pair and the CI passphrase (the organization secret
`PULUMI_CONFIG_PASSPHRASE`) in a fresh shell, then run `pulumi -C pulumi/clusters
stack init prod --secrets-provider passphrase`. Verify both stacks afterwards
with `pulumi -C pulumi/clusters stack ls`.

## 6. Ongoing operation

- `contabo-pulumi.yml` builds the login URL from `vars.R2_ACCOUNT_ID`
  with the one helper `contabo_stack.py backend-url` (the `.eu.` endpoint),
  maps `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` to
  `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` and sets
  `PULUMI_CONFIG_PASSPHRASE` only on its credentialed steps, and fails
  closed when `vars.R2_ACCOUNT_ID` is empty for `up`. The final `apply-run` job
re-reads the variable once more and refuses to write when it was withdrawn or
no longer derives the backend URL the saved plan was made for. It uploads only a
  trusted redacted copy of each preview and the saved plan encrypted with
  gpg AES256 under the CI passphrase.
- Stack naming: the bucket holds `test` and `prod`, matching the `/pulumi
  test|prod ...` environments one for one. The committed config keeps
  `Pulumi.rehearsal.yaml` (for `test`) and `Pulumi.main.yaml` (for `prod`),
  selected with `--config-file`: `rehearsal`/`main` is the node-and-guard
  vocabulary, `test`/`prod` the environment-and-backend vocabulary.
- `contabo-state-backup.yml` runs daily (and on a guarded manual dispatch),
  exports both stacks, encrypts each with `gpg --symmetric --cipher-algo
  AES256` using the CI passphrase through a file descriptor, and uploads only
  the encrypted file with 90-day retention. It holds no Contabo credential.
  Before the upload it restores the encrypted file into an empty file backend on
  the runner and compares the number of resources. Pulumi decrypts every secret
  during that import, so a wrong passphrase fails the job.
  It also compares every resource with the exported one, without the secret values: an
  encrypted value counts only by its place. A difference fails the job after the upload.
- The daily job runs no preview of the restored copy. The Contabo provider asks for a
  login token as soon as it starts, also for a preview that changes nothing (checked on
  2026-12-23), and this job holds no Contabo credential on purpose. Two other checks cover
  it together: the restored resources equal the exported ones, and the nightly
  `contabo-drift.yml` previews the live state. The drill of S39.6 with the R2 copy and a
  custodian key stays open.
- The job `alert` opens the issue "Contabo state backup failed or is stale" when
  an export fails, or when the previous scheduled run was cancelled or is older
  than 30 hours. The next good run closes it. A disabled schedule starts no run, so
  the job `watch` of `contabo-site-probe.yml` checks the age from outside.
- Before the encryption `scripts/contabo_state_scan.py` looks for unencrypted secrets
  in the export: a private key block, the R2 key or the passphrase, or a plain text under
  a secret-named input or output. It prints only the place. It accepts two
  things under such a name: a number, which is the id of a stored secret, and
  `oauthConfiguration.grant.accessTokenLifetime`, the login time of the cluster view, while
  it holds a plain duration such as `15m`. A finding does not stop the
  backup; it fails the job after the upload, which opens the issue. The way back: make the
  value a Pulumi secret, run `up`, and rotate the credential.

### Restore a stack from the daily export

Tested with a scratch stack on 2026-12-23. The daily job repeats it with the real
files.

1. Download the newest artifact `contabo-state-backup-<stack>-<run>` and decrypt it
   on a trusted machine, into a private directory outside the repository. Use the same
   shell for all steps. gpg asks for the CI passphrase:

   ```bash
   dir="$(mktemp -d)" &&
     gpg --decrypt --output "$dir/<stack>.json" <path of the download>/<stack>.json.gpg
   ```
2. Create the stack on the new backend. Run this from the repository root, with the R2 keys
   and `PULUMI_CONFIG_PASSPHRASE` already in the environment. `<stack>` is `test` or `prod`:

   ```bash
   export PULUMI_BACKEND_URL='<URL of the new backend>'
   pulumi -C pulumi/clusters stack init <stack> --secrets-provider passphrase &&
     pulumi -C pulumi/clusters stack import --stack <stack> --file "$dir/<stack>.json"
   ```

   **If `init` says that the stack already exists, stop and do not import.** The import
   would replace the state that is there with the older export.
   `incorrect passphrase` means that the export belongs to another passphrase. `init` can
   write `pulumi/clusters/Pulumi.<stack>.yaml` with only a salt; do not commit it.
3. Run a preview. It must show no difference before anybody runs an `up`. The configuration
   is in `Pulumi.rehearsal.yaml` for `test` and in `Pulumi.main.yaml` for `prod`, not in the
   file that `init` wrote. If the state is back in the usual bucket, use the comment
   `/pulumi <stack> preview` on an open pull request: only CI holds the provider tokens. For
   another backend, run it by hand. The environment then also needs the `CNTB_OAUTH2_*`
   variables and `CLOUDFLARE_API_TOKEN` with the read token, as in `contabo-pulumi.yml`:

   ```bash
   pulumi -C pulumi/clusters install
   pulumi -C pulumi/clusters preview --stack <stack> --diff \
     --config-file "$PWD/pulumi/clusters/Pulumi.<rehearsal or main>.yaml"
   ```
4. Delete the decrypted file: `shred -u "$dir/<stack>.json"`.

The export depends on one passphrase. The owner keeps it outside GitHub (section 4).
A copy in the bucket `pulumi-state-backup`, encrypted to the custodian keys, needs an
R2 token for that bucket and the keys of H7 first; it is an owner step.

## 7. What this stack is not

No Contabo credential and no Contabo API call exists anywhere in the
bootstrap stack or its helper. No AWS resource exists; `AWS_ACCESS_KEY_ID`/
`AWS_SECRET_ACCESS_KEY` are only the variable names Pulumi's S3-compatible
backend driver expects, mapped from Cloudflare R2 credentials.
