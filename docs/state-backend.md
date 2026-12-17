# State-backend runbook (issue 749, S38.1, FR-12..FR-16)

This runbook covers
the Cloudflare R2 state backend that the `contabo-pr-commands.yml` and
`contabo-state-backup.yml` workflows use, and the one bootstrap Pulumi
project (`pulumi/state-backend/`) that creates it. **Never merge a PR that runs the
bootstrap stack's first apply in CI.** The first apply is always a local,
owner-run operation.

## Root of trust

One account-owned Cloudflare API token, created by the owner right before
the first bootstrap apply, with exactly two permissions: R2 Storage Edit and
Account API Tokens Edit (enough to create the bucket, the scoped token for
CI, and nothing else). Give it a short TTL. It never reaches a committed
file, an environment variable file, or a CI log.

Store it in the Linux keyring:

```bash
secret-tool store --label="VilnaCRM Cloudflare bootstrap token" \
  service vilnacrm account cloudflare-bootstrap
```

`scripts/contabo_state_backend.py` reads it back with `secret-tool lookup
service vilnacrm account cloudflare-bootstrap` (a fixed-argv subprocess, no
shell) and passes it only as `CLOUDFLARE_API_TOKEN` in the one `pulumi`
subprocess environment that needs it; it is never printed, logged or written
to a file. The same helper reads a GitHub token with `gh auth token` for the
`pulumi-github` provider, the same way the preview-oriented Make targets
already do (AGENTS.md rule 18).

**Revoke the bootstrap token as soon as the first apply (and the state
migration in the next section) finishes.** It has no further use: every
later preview or apply of the bootstrap stack uses the same token only while
it is being rotated, which should be rare.

## First apply (local, owner-run, never in CI)

1. Seed the token as above.
2. `pulumi login --local` (or any `file://` path) inside
   `pulumi/state-backend/` so the bootstrap stack's own
   first state is NOT the bucket it is about to create (there would be
   nothing to read yet).
3. `make state-backend-preview`, then read the diff. It must show only
   *creates*: the R2 bucket, the scoped API token, the random passphrase,
   three organization secrets and one organization variable. Anything else
   (a *replace* of an existing resource, a delete) is a sign the local state
   is stale or the config changed; stop and investigate before `up`.
4. `make state-backend-up`. It runs `pulumi preview` itself first and
   refuses if that preview would delete, replace or discard anything; there
   is no override.
5. Migrate the bootstrap stack's own state into the bucket it just created,
   so later previews and applies of *this* stack are also R2-backed:

   ```bash
   cd pulumi/state-backend
   pulumi stack export --file /tmp/state-backend.json
   pulumi login "s3://vilnacrm-pulumi-state?endpoint=<account-id>.r2.cloudflarestorage.com&region=auto&s3ForcePathStyle=true"
   pulumi stack import --file /tmp/state-backend.json
   shred -u /tmp/state-backend.json
   ```

   **Verify the R2 query parameters above (`endpoint`, `region`,
   `s3ForcePathStyle`) against the current Pulumi S3-backend documentation
   before this step**; they are not re-verified here beyond the first
   apply.
6. Revoke the bootstrap Cloudflare token (root-of-trust section).
7. Confirm the four CI identifiers now exist: GitHub organization secrets
   `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `PULUMI_CONFIG_PASSPHRASE`,
   and organization variable `R2_ACCOUNT_ID`, each `visibility: selected`
   and scoped only to `bootstrap-infrastructure`. No human needs to see any
   of the three secret values; the Pulumi program marked every one of them
   `pulumi.Output.secret`.

## Ongoing operation

- `contabo-pr-commands.yml` builds the login URL from `vars.R2_ACCOUNT_ID`
  with the one canonical helper (`contabo_stack.py backend-url`), maps
  `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` to
  `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` and sets
  `PULUMI_CONFIG_PASSPHRASE`, only on the login/preview/up steps. It fails
  closed whenever `vars.R2_ACCOUNT_ID` is empty and a comment requests `up`.
- Stack naming: the bucket holds two stacks, `test` and `prod`, matching the
  `/pulumi test|prod ...` comment environments one for one. The committed,
  non-secret config files keep their existing names
  (`Pulumi.rehearsal.yaml` for `test`, `Pulumi.main.yaml` for `prod`) and are
  selected with `--config-file`, because `rehearsal`/`main` is the
  node-and-guard vocabulary (FR-1..FR-11) and `test`/`prod` is the
  environment-and-backend vocabulary (FR-12..FR-16); they are deliberately
  different names for different concepts.
- `contabo-state-backup.yml` runs daily (and on a guarded manual dispatch),
  exports both stacks, encrypts each export with `gpg --symmetric --cipher-
  algo AES256` using the shared `PULUMI_CONFIG_PASSPHRASE` secret passed
  only through a file descriptor, and uploads the encrypted file with a
  90-day retention. It holds no Contabo credential.
- Always preview before you apply, for the bootstrap stack exactly as for
  the Contabo clusters stack. The bootstrap stack's own guard is
  `scripts/contabo_state_backend.py up`, which previews first and refuses on
  any destroy/replace/discard step; there is no override flag.
- Rotating the scoped CI token (`R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY`)
  means a fresh local apply of the bootstrap stack with a newly seeded
  bootstrap token, following steps 1-6 above again; the new token value
  flows straight into the existing organization secrets, no CI downtime.

## What this stack is not

No Contabo credential and no Contabo API call exists anywhere in the
bootstrap stack or its helper. No AWS resource exists; `AWS_ACCESS_KEY_ID`/
`AWS_SECRET_ACCESS_KEY` are only the env-var names the Pulumi S3-compatible
backend driver expects, mapped from Cloudflare R2 credentials.
