# Host TODO, implement attempt 3/5 (issue 749): host-owned replacements

The sandbox for attempt 3/5 could not write `pulumi/state-backend/**`,
`docs/*`, `Makefile` or `pulumi/clusters/*`. Apply each block below as the
**full replacement** of the named file (or, for the Makefile, as the exact
insertions named), then run the validation at the end. Items from
`host-todo.md` (attempt 2) that are not repeated here still apply unchanged
(pyproject `extend_exclude`/`known_first_party`, the
`tests/pulumi/test_quality_contracts.py` mirror, CODEOWNERS and
`governance_paths.py` globs, `docs/README.md`).

`tests/unit/test_contabo_state_backend_program.py` executes
`pulumi/state-backend/__main__.py` from its real path. It fails against the
current program and passes only after items 1 to 4 are applied (validated in
the sandbox against an identical staged copy: 12 passed; see run-summary.md).

Unverified offline (stated again in the program header): the
`pulumi-cloudflare==6.0.0` pin exists on PyPI, and the Cloudflare/GitHub
provider API names used below. The sandbox had no package-index access
(`uv pip index` does not exist in uv 0.9.21, and the PyPI JSON fetch was not
approved by the host permission policy).

## 1. `pulumi/state-backend/__main__.py` (full replacement)

```python
"""Cloudflare R2 state-backend bootstrap stack (issue 749, S38.1, FR-12..FR-16).

Creates the one EU-jurisdiction R2 bucket the Contabo workflows log in to
(``vilnacrm-pulumi-state``), an account-owned Cloudflare API token scoped to
object read/write on only that bucket, a random CI passphrase, and the GitHub
organization secrets and variable the workflows read. It exports the two S3
credentials derived from the token (``r2AccessKeyId``/``r2SecretAccessKey``)
and the CI passphrase (``pulumiConfigPassphrase``) as SECRET outputs, which
``scripts/contabo_state_backend.py migrate``/``init-stacks`` read in memory.
No Contabo resource and no AWS resource exists here.

The owner runs it locally through ``scripts/contabo_state_backend.py`` (``make
state-backend-init``, ``-preview``, ``-up``, ``-migrate``, ``-init-stacks``);
see ``docs/state-backend.md``. The Cloudflare bootstrap token and a GitHub
token with ``admin:org`` reach this program only as ``CLOUDFLARE_API_TOKEN``/
``GITHUB_TOKEN`` in its process environment; nothing here logs a token.

NOT VERIFIED OFFLINE. The attempt that wrote this file (issue 749, implement
attempt 3/5) ran in a sandbox without package-index access, and
``pulumi-cloudflare``/``pulumi-github``/``pulumi-random`` are not installed
there. These names and behaviours come from training-time knowledge and must
be confirmed at the first operator ``make state-backend-preview``:

1. ``pulumi-cloudflare==6.0.0`` (requirements.txt) exists on PyPI and is a 6.x
   release; bump to the newest 6.x after checking.
2. ``cloudflare.AccountToken(resource_name, account_id=..., name=...,
   policies=[...])`` is the account-owned token resource (Terraform
   ``cloudflare_account_token``); its outputs ``id`` and ``value`` are the
   token id and the secret token value.
3. A policy is ``{"effect": "allow", "permission_groups": [{"id": ...}],
   "resources": {<resource key>: "*"}}``; some provider releases take
   ``resources`` as a JSON-encoded string instead of a map.
4. ``cloudflare.get_account_api_token_permission_groups_list(account_id=...)``
   returns ``.results`` whose items have ``.id`` and ``.name``, and the R2
   object groups are named ``Workers R2 Storage Bucket Item Read``/``Write``.
5. The R2 bucket resource key for an EU-jurisdiction bucket is
   ``com.cloudflare.edge.r2.bucket.<account>_eu_<bucket>``.
6. ``cloudflare.R2Bucket(account_id=..., name=..., jurisdiction="eu")``.
7. ``github.ActionsOrganizationSecret(secret_name=..., visibility="selected",
   selected_repository_ids=[int], plaintext_value=...)`` and
   ``github.ActionsOrganizationVariable(variable_name=..., value=...,
   visibility="selected", selected_repository_ids=[int])``; the provider reads
   the organization from the ``github:owner`` config in Pulumi.state.yaml.
8. R2 S3 credentials derive from an API token as: access key id = token id,
   secret access key = SHA-256 hex of the token value.
"""

from __future__ import annotations

import pulumi_cloudflare as cloudflare
import pulumi_github as github
import pulumi_random as random
from _token_digest import r2_bucket_resource_key, repository_ids, sha256_hex

import pulumi

BUCKET_NAME = "vilnacrm-pulumi-state"
JURISDICTION = "eu"
R2_GROUP_NAMES = (
    "Workers R2 Storage Bucket Item Read",
    "Workers R2 Storage Bucket Item Write",
)

config = pulumi.Config()
account_id = config.require("accountId")
repository_id = config.require("repositoryId")

# A placeholder repositoryId is tolerated only by a preview (dry run); `up`
# raises instead of writing org secrets for a placeholder repository.
try:
    selected_repository_ids = repository_ids(
        repository_id, dry_run=pulumi.runtime.is_dry_run()
    )
except ValueError as error:
    raise pulumi.RunError(str(error)) from error
if not selected_repository_ids:
    pulumi.log.warn(
        f"repositoryId is still {repository_id}; this preview shows the org "
        "secrets and variable with no selected repository, and up refuses "
        "until the real bootstrap-infrastructure repository id is set"
    )

bucket = cloudflare.R2Bucket(
    "pulumi-state",
    account_id=account_id,
    name=BUCKET_NAME,
    jurisdiction=JURISDICTION,
    opts=pulumi.ResourceOptions(protect=True, retain_on_delete=True),
)

# Looked up by name, not hardcoded by id: permission-group ids are
# Cloudflare-release specific. Exactly the two R2 object groups must match.
permission_groups = cloudflare.get_account_api_token_permission_groups_list(
    account_id=account_id
)
r2_group_ids = sorted(
    group.id for group in permission_groups.results if group.name in R2_GROUP_NAMES
)
if len(r2_group_ids) != len(R2_GROUP_NAMES):
    raise pulumi.RunError(
        f"expected exactly the permission groups {list(R2_GROUP_NAMES)}, "
        f"found {len(r2_group_ids)}; confirm the names against the provider"
    )

# Account-owned token (not a user token), object read/write on one bucket.
token = cloudflare.AccountToken(
    "pulumi-state-r2",
    account_id=account_id,
    name=f"{BUCKET_NAME}-r2",
    policies=[
        {
            "effect": "allow",
            "permission_groups": [{"id": group_id} for group_id in r2_group_ids],
            "resources": {
                r2_bucket_resource_key(account_id, BUCKET_NAME, JURISDICTION): "*"
            },
        }
    ],
    opts=pulumi.ResourceOptions(protect=True, depends_on=[bucket]),
)

passphrase = random.RandomPassword(
    "pulumi-config-passphrase",
    length=48,
    special=True,
    opts=pulumi.ResourceOptions(protect=True),
)

# FR-13: R2's S3 credentials derived from the token; never the raw token.
r2_access_key_id = pulumi.Output.secret(token.id)
r2_secret_access_key = pulumi.Output.secret(token.value.apply(sha256_hex))
ci_passphrase = pulumi.Output.secret(passphrase.result)

secret_values = {
    "R2_ACCESS_KEY_ID": r2_access_key_id,
    "R2_SECRET_ACCESS_KEY": r2_secret_access_key,
    "PULUMI_CONFIG_PASSPHRASE": ci_passphrase,
}

secrets = {
    name: github.ActionsOrganizationSecret(
        f"org-secret-{name.lower().replace('_', '-')}",
        secret_name=name,
        visibility="selected",
        selected_repository_ids=selected_repository_ids,
        plaintext_value=value,
        opts=pulumi.ResourceOptions(protect=True),
    )
    for name, value in secret_values.items()
}

account_variable = github.ActionsOrganizationVariable(
    "org-variable-r2-account-id",
    variable_name="R2_ACCOUNT_ID",
    value=account_id,
    visibility="selected",
    selected_repository_ids=selected_repository_ids,
)


def main() -> None:
    """Export the identifiers and the three secret values the helper reads."""
    pulumi.export("bucketName", bucket.name)
    pulumi.export("secretNames", list(secrets))
    pulumi.export("variableName", account_variable.variable_name)
    pulumi.export("r2AccessKeyId", r2_access_key_id)
    pulumi.export("r2SecretAccessKey", r2_secret_access_key)
    pulumi.export("pulumiConfigPassphrase", ci_passphrase)


main()
```

Notes for the reviewer: `selected_repository_ids` is
`repository_ids(...)`, which returns exactly `[int(repository_id)]` for a
numeric id (see `_token_digest.py`); a placeholder yields `[]` only when
`pulumi.runtime.is_dry_run()` is true and raises otherwise. The previous
plaintext `tokenId` export is removed because the token id is the R2 access
key id, now exported only as the secret `r2AccessKeyId`.
`pulumiConfigPassphrase` is a third secret output (beyond the two the brief
names) because `init-stacks` must key `test`/`prod` with the same passphrase
CI reads from the org secret; using the keyring passphrase there would make
every CI preview unable to decrypt those stacks.

## 2. `pulumi/state-backend/_token_digest.py` (full replacement)

```python
"""Pure helpers for the state-backend bootstrap program (issue 749, FR-13).

Kept free of any ``pulumi`` or provider import so they can be unit-tested
without network access or the ``pulumi-cloudflare``/``pulumi-github`` SDKs,
which are not installed outside the operator's bootstrap environment.
"""

from __future__ import annotations

import hashlib

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
R2_JURISDICTION = "eu"


def sha256_hex(value: str) -> str:
    """Return the SHA-256 hex digest of a Cloudflare API token value.

    FR-13 stores this digest, never the token value itself, as the
    ``R2_SECRET_ACCESS_KEY`` organization secret.
    """
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def is_placeholder(value: str) -> bool:
    """Return True for a committed ``REPLACE_WITH_...`` placeholder value."""
    return value.startswith(PLACEHOLDER_PREFIX)


def r2_bucket_resource_key(
    account_id: str, bucket: str, jurisdiction: str = R2_JURISDICTION
) -> str:
    """Return the Cloudflare token resource key of one R2 bucket.

    The jurisdiction is part of the key, so an EU bucket is
    ``com.cloudflare.edge.r2.bucket.<account>_eu_<bucket>``.
    """
    return f"com.cloudflare.edge.r2.bucket.{account_id}_{jurisdiction}_{bucket}"


def repository_ids(repository_id: str, *, dry_run: bool) -> list[int]:
    """Return ``selected_repository_ids`` for the org secrets and variable.

    A committed placeholder yields an empty list only for a preview
    (``dry_run``); outside a preview it raises, as does a non-numeric id.
    """
    if is_placeholder(repository_id):
        if dry_run:
            return []
        raise ValueError(
            f"repositoryId is still {repository_id}; set the numeric id of "
            "VilnaCRM-Org/bootstrap-infrastructure (gh api "
            "repos/VilnaCRM-Org/bootstrap-infrastructure --jq .id) before up"
        )
    if not repository_id.isdigit():
        raise ValueError("repositoryId must be the numeric GitHub repository id")
    return [int(repository_id)]
```

## 3. `pulumi/state-backend/requirements.txt` (full replacement)

```text
pulumi==3.223.0
# NOT verified against the live PyPI index: the sandbox that wrote these pins
# (issue 749, implement attempt 3/5) had no package-index access. 6.0.0 is
# chosen as the first release of the 6.x major (the one with the
# account-owned AccountToken resource); confirm it exists and bump to the
# newest 6.x before the first `make state-backend-preview`. The github and
# random pins are carried over unverified from attempt 2.
pulumi-cloudflare==6.0.0
pulumi-github==6.7.0
pulumi-random==4.18.2
```

## 4. `pulumi/state-backend/Pulumi.state.yaml` (full replacement)

```yaml
# Committed, non-secret config of the bootstrap stack's only stack, `state`.
# accountId is the Cloudflare account id and is not secret (FR-12).
# github:owner makes the pulumi-github provider manage organization secrets
# and variables of VilnaCRM-Org. repositoryId is the numeric GitHub id of
# VilnaCRM-Org/bootstrap-infrastructure (`gh api
# repos/VilnaCRM-Org/bootstrap-infrastructure --jq .id`); while it is the
# placeholder below, a preview warns and `up` raises.
# `make state-backend-init` (`pulumi stack init --secrets-provider
# passphrase`) adds an `encryptionsalt:` line here; the salt is not secret,
# commit it. Never add a `secure:` value: this stack has no committed secret.
config:
  github:owner: VilnaCRM-Org
  contabo-state-backend:accountId: fb15399f7f93bedd6ccff4e5b0f27f43
  contabo-state-backend:repositoryId: REPLACE_WITH_BOOTSTRAP_INFRASTRUCTURE_REPOSITORY_ID
```

`pulumi/state-backend/Pulumi.yaml` needs no change.

## 5. `Makefile` (exact insertions)

5a. In the `.PHONY:` list, replace the line

```make
        state-backend-preview state-backend-up test-quality test-ruff test-ty test-maintainability \
```

with

```make
        state-backend-init state-backend-preview state-backend-up \
        state-backend-migrate state-backend-init-stacks \
        test-quality test-ruff test-ty test-maintainability \
```

5b. Replace the two existing state-backend targets with these five (recipe
lines start with one TAB, as in the existing targets):

```make
state-backend-init: ## Create the bootstrap stack on the local ~/.pulumi-bootstrap backend (owner-run).
	uv run python scripts/contabo_state_backend.py init

state-backend-preview: ## Preview the Cloudflare R2 state-backend bootstrap stack (owner-run).
	uv run python scripts/contabo_state_backend.py preview

state-backend-up: ## Save the guarded preview's plan, refuse destroy/replace, apply that plan (owner-run).
	uv run python scripts/contabo_state_backend.py up

state-backend-migrate: ## Move the bootstrap stack state into the R2 bucket (owner-run, after up).
	uv run python scripts/contabo_state_backend.py migrate

state-backend-init-stacks: ## Create the Contabo test and prod stacks on the R2 backend (owner-run).
	uv run python scripts/contabo_state_backend.py init-stacks
```

## 6. `docs/state-backend.md` (full replacement)

````markdown
# State-backend runbook (issue 749, S38.1, FR-12..FR-16)

This runbook covers the Cloudflare R2 state backend that
`contabo-pr-commands.yml` and `contabo-state-backup.yml` use, and the one
bootstrap Pulumi project (`pulumi/state-backend/`) that creates it. Every
step is owner-run on the owner's workstation. **Never run the bootstrap stack
in CI.** Follow the sections in order; each command is complete as written.

## 1. Prerequisites (once)

1. Tools: `secret-tool` (package `libsecret-tools`), `gh`, the Pulumi CLI
   3.223.0 and the repository's `uv` environment (AGENTS.md rule 6).
2. Cloudflare bootstrap token. In the Cloudflare dashboard create an
   **account-owned** API token with exactly two permissions, *Account API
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
4. GitHub login with the `admin:org` scope. The `pulumi-github` provider
   creates and updates organization Actions secrets and variables, so a
   read-only token is not enough:

   ```bash
   gh auth login --scopes admin:org
   gh auth status
   ```

   `gh auth status` must list `admin:org` among the token scopes.
5. Repository id. Look up the numeric id and set it in
   `pulumi/state-backend/Pulumi.state.yaml` (`contabo-state-backend:repositoryId`)
   through a reviewed PR:

   ```bash
   gh api repos/VilnaCRM-Org/bootstrap-infrastructure --jq .id
   ```

   While the placeholder is committed, `make state-backend-preview` warns and
   `make state-backend-up` refuses.
6. Provider pins. `pulumi/state-backend/requirements.txt` pins
   `pulumi-cloudflare==6.0.0`, `pulumi-github==6.7.0` and
   `pulumi-random==4.18.2`, none verified against PyPI when written. Confirm
   each exists (and bump `pulumi-cloudflare` to the newest 6.x), then install
   them: `pulumi -C pulumi/state-backend install`. Confirm the provider API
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
   and investigate.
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
6. Take the offline disaster-recovery copy (next section) before removing
   anything.
7. Revoke the Cloudflare bootstrap token in the dashboard and remove it from
   the keyring: `secret-tool clear service vilnacrm account cloudflare-bootstrap`.
8. Confirm, metadata only, that the organization secrets `R2_ACCESS_KEY_ID`,
   `R2_SECRET_ACCESS_KEY`, `PULUMI_CONFIG_PASSPHRASE` and the variable
   `R2_ACCOUNT_ID` exist, each with visibility `selected` and only
   `bootstrap-infrastructure` selected: `gh secret list --org VilnaCRM-Org`
   and `gh variable list --org VilnaCRM-Org`. Nobody needs to see a secret
   value.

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
   after `make state-backend-migrate` (and again after every later bootstrap
   apply). Without `--show-secrets` the export holds secrets only as
   ciphertext under the state-backend passphrase:

   ```bash
   PULUMI_BACKEND_URL="file://${HOME}/.pulumi-bootstrap" \
     pulumi -C pulumi/state-backend --non-interactive stack export \
     --stack state --file state-backend-export.json
   ```

   Move `state-backend-export.json` into the offline store, then delete the
   local copy and `~/.pulumi-bootstrap`. The export command reads only the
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
as a reviewed operator change against the R2-backed stack `state`:

1. Seed a fresh Cloudflare bootstrap token (prerequisite 2).
2. `pulumi state unprotect` the token's URN in stack `state`.
3. Preview, then apply, a replacement of only that token
   (`pulumi preview --replace <token URN>`, then `pulumi up --replace <token
   URN>` on the reviewed result). The same apply writes the new derived keys
   into the organization secrets.
4. Re-protect the new token (`pulumi state protect`), take a new offline
   export, revoke the bootstrap token.

`make state-backend-up` refuses any replace by design and targets only the
local backend, so it is not the rotation path. The R2 S3 keys for that
manual session are the current organization-secret values; how the owner
obtains them without printing them is an open follow-up (see the attempt 3
run summary).

## 6. Ongoing operation

- `contabo-pr-commands.yml` builds the login URL from `vars.R2_ACCOUNT_ID`
  with the one helper `contabo_stack.py backend-url` (the `.eu.` endpoint),
  maps `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` to
  `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` and sets
  `PULUMI_CONFIG_PASSPHRASE` only on its credentialed steps, and fails
  closed when `vars.R2_ACCOUNT_ID` is empty for `up`. It uploads only a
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

## 7. What this stack is not

No Contabo credential and no Contabo API call exists anywhere in the
bootstrap stack or its helper. No AWS resource exists; `AWS_ACCESS_KEY_ID`/
`AWS_SECRET_ACCESS_KEY` are only the variable names Pulumi's S3-compatible
backend driver expects, mapped from Cloudflare R2 credentials.
````

## 7. `docs/contabo-provider.md` (full replacement)

The front matter stays unsigned (`reviewed_by`/`reviewed_on`/
`content_sha256` empty); `sign` computes the hash over this new body.

````markdown
---
provider_version: 0.1.44
reviewed_by: ""
reviewed_on: ""
content_sha256: ""
---

# Contabo hosting stack record (issue 749, S38.1)

## Purpose

This record covers the permanent Contabo stack. It replaces the earlier
"order, test and cancel" spike. The stack declares the servers the platform
keeps, on the Contabo Terraform provider (`contabo/contabo`) bridged into
Pulumi as a parameterized package. It states how the provider is pinned, how
each reported provider problem (P1 to P5) is verified or guarded, the
wrapper-script fallback decision, the import procedure, the state backend and
the cost.

| Path | Role |
| --- | --- |
| `pulumi/clusters/` (Pulumi project `contabo-clusters`) | `Pulumi.yaml` with the exact pin, `__main__.py`, committed non-secret `Pulumi.main.yaml` and `Pulumi.rehearsal.yaml` |
| `scripts/contabo_preapply_guard.py` | Pre-apply guards: `pin`, `sign`, `firewall`, `product`, `preview`, `nodes`, `unset` |
| `scripts/contabo_stack.py` | Read-only Contabo API client and the `discover`, `backend-url`, `check`, `redact-preview`, `digest`, `summarize` and `authorize` subcommands |
| `.github/workflows/contabo-pr-commands.yml` | `/pulumi test|prod preview|up` PR-comment workflow |

No script or workflow in this repository orders, cancels, deletes or
reinstalls a Contabo server. The API client sends only `GET` requests to
`https://api.contabo.com`. Its only other request is the OAuth2 password-grant
token request. RFC 6749 requires that request to be a `POST` to the fixed
identity-provider URL, and it reads or changes no Contabo resource. A unit
test fails if the client gains any other verb or any cancel, delete,
reinstall, order or create function.

## Signature status

The committed record is **unsigned**: `reviewed_by`, `reviewed_on` and
`content_sha256` stay empty until @Kravalg, or a reviewer @Kravalg names,
runs `contabo_preapply_guard.py sign` after reading it. Until then the `pin`
guard fails and blocks every `up`, by design. Nobody else signs it, and no
automation signs it.

## Pin and bump procedure

The provider is pinned in the project `Pulumi.yaml` under `packages.contabo`,
with `source: terraform-provider` and `parameters: [contabo/contabo, 0.1.44]`.
Ranges and operators (`>=`, `^`, `~`) are rejected. The `pin` guard passes
only when all of the following hold:

- The pinned version equals `provider_version` in this file's front matter.
- `reviewed_by` and `reviewed_on` are filled in.
- `content_sha256` equals the SHA-256 of `provider_version`, a newline and
  this file's body, which is everything after the front matter. Because the
  hash covers the version, changing only `provider_version` in the front
  matter, even together with the pin, fails until the record is signed again.

The `apply-guard` job of the workflow runs `pin` before every `up`, so an
unsigned or stale record blocks every apply.

To bump the provider:

1. Change the version in `Pulumi.yaml`. The `pin` guard now fails.
2. Re-read this record and the provider changelog for changes to P1 to P5,
   to the `Instance` or `Firewall` schema, and to which properties force a
   reinstall or replacement.
3. Run `/pulumi test preview` and `/pulumi prod preview` on the bump PR and
   compare the operation digests and changed properties with the previous
   pin. A bump must not turn any step into `replace`, `delete` or a change of
   `userData`, `imageId`, `rootPassword` or `sshKeys`. The guard refuses
   those in any case.
4. Update the P1 to P5 table below where the evidence changed.
5. Sign the record (only @Kravalg or a reviewer @Kravalg names):

   ```bash
   uv run python scripts/contabo_preapply_guard.py sign \
     --pulumi-yaml <project dir>/Pulumi.yaml \
     --record <this record> \
     --reviewed-by <github-handle> --reviewed-on <YYYY-MM-DD>
   ```

   `sign` needs a new `reviewed_by`/`reviewed_on` pair. It rewrites
   `provider_version`, `reviewed_by`, `reviewed_on` and `content_sha256`
   through a temporary file, so a failed write leaves the record unchanged.
   Any later edit to the body or to `provider_version` invalidates the
   signature. This record is CODEOWNERS-reviewed.

The generated SDK is not committed. CI reads the exact version from
`Pulumi.yaml` with the guard's `read_pinned_version`, runs
`pulumi package add terraform-provider contabo/contabo <that version>` and
`pulumi install` in the PR-head program directory, and fails if that step
rewrote `Pulumi.yaml`. The `terraform-provider` bridge plugin is the version
that the pinned Pulumi CLI 3.223.0 (checksum-verified) resolves.

## Provider facts P1 to P5

Nothing is verified by destroying, cancelling or reinstalling a server.
`method` is either a preview or other non-destructive check, or documented
behaviour plus the guard that enforces it. `PENDING-until-merge` marks
evidence that needs a live preview. The workflow cannot run before merge (see
"Workflow and availability"), and that evidence is not a merge precondition.

| Id | Problem | Method | Status | Guard |
| --- | --- | --- | --- | --- |
| P1 | An empty firewall `src_cidr` is reported to panic the provider | Documented behaviour plus guard enforcement. A panic is never provoked on purpose. | Guard enforced and unit-tested. Live reproduction: not attempted. | `firewall` rejects a missing or empty `src_cidr`, empty or invalid networks and `0.0.0.0/0` or `::/0` (no override exists), in the object and the block-list shape, on the committed stack config and on the preview JSON. `__main__.py` refuses an empty `firewallSourceIpv4`. |
| P2 | A `product_id` change is reported as silently ignored | Preview and non-destructive check. Read-only `discover` reports each instance's `productId`. `check` compares it with the declared `productId`, and a preview with a different `productId` must show no update. | PENDING-until-merge (live preview and `discover`) | `contabo_stack.py check` (`product`) fails on a mismatch for imported nodes (by instance id) and created nodes (by display name). `unset-product` refuses `up` while the product id is a placeholder. A product upgrade is a Contabo-side human step, followed by aligning the config. |
| P3 | Destroy is reported to return HTTP 422 | Documented behaviour plus guard enforcement. Never verified by a destroy. | Guard enforced and unit-tested | Every instance and the firewall have `protect=True` and `retain_on_delete=True`. `preview` refuses `delete`, `replace`, `create-replacement`, `delete-replaced`, `import-replacement`, `discard` and `discard-replaced` on instances and firewalls. There is no override flag. |
| P4 | Changing `userData`, `imageId`, `rootPassword` or `sshKeys` reinstalls (wipes) the server | Documented behaviour plus guard enforcement. Preview check: the import preview of each imported VPS must show an `import` step with no change to these fields. | Guard enforced and unit-tested. Import previews: PENDING-until-merge. | Every instance has `ignore_changes` on exactly these four properties. `preview` requires that exact set and refuses any step, including a plain `update`, whose changed properties include one of them. An instance `update` may change only `displayName`, and an `update` that reports no changed property is refused because it cannot prove that. |
| P5 | A cancellation cannot be reversed (no uncancel call) | Documented API behaviour (Contabo API reference: no uncancel operation). Never observed by cancelling. | Documented. Guard enforced. | No code path cancels. The API client is `GET`-only (unit test). `protect` plus `retain_on_delete` keep the server even if state is removed. For `up`, `check` refuses an instance `create` whose name or displayName equals a live server's displayName from `discover`, so lost or tampered state cannot order a duplicate. |

## Wrapper-script fallback (decision, not code)

Decision: keep the bridged provider. A Python wrapper over the Contabo API
would replace the `contabo.Instance` or `contabo.Firewall` resource only if
one of these happens:

- A preview reproduces a panic or silent data loss that no pre-apply guard
  can prevent.
- A provider bump changes P1 to P5 so that saved-plan applies are no longer
  safe. One example is a property that replaces or reinstalls but is not
  reported in the preview diff.
- The import preview of an imported VPS cannot be made drift-free on the
  protected fields.

Scope if triggered: the wrapper would validate firewall sources before any
call (P1), compare product ids and refuse a mismatch (P2), and never call a
cancel, reinstall or delete endpoint (P3 to P5). Its mutating endpoints, and
their confirmation and audit design, need their own reviewed issue and PR.
This PR contains no wrapper code and no mutating call. The owner (@Kravalg)
decides the switch. @dmytrocraft may propose it with the preview evidence
attached.

## Import procedure

Both existing servers are adopted by import, never ordered again: the
benchmark VPS becomes `main-1` in `main`, and the UK VPS becomes
`rehearsal-1` in `rehearsal`. The same procedure applies to each.

The benchmark VPS 8 NVMe (212.90.121.155) was ordered by the owner on
2026-12-16 and is shared with other work. The UK VPS was ordered by hand by
the owner on a monthly term. No second server is ordered for either.

1. Run read-only discovery with the `CNTB_OAUTH2_*` variables set, without
   printing them:

   ```bash
   uv run python scripts/contabo_stack.py discover --output instances.json
   ```

   It prints only the counts (`discovered N instances and M firewalls; ids
   are written only to --output`); no id, name or address reaches the log.
   Read the ids from `instances.json`, which holds id, name, product id,
   region, status and primary IPv4, and no credential or instance secret.
   Never commit or upload that file.
2. For `main-1`: in `Pulumi.main.yaml`, replace
   `REPLACE_WITH_BENCHMARK_INSTANCE_ID` with the instance id of
   212.90.121.155 and add the same `displayName` that `discover` reports, so
   the import shows no display-name drift. For `rehearsal-1`: in
   `Pulumi.rehearsal.yaml`, replace `REPLACE_WITH_UK_REHEARSAL_INSTANCE_ID`
   with the UK VPS's instance id and add its `displayName` the same way.
   Replace `REPLACE_WITH_CLOUD_VPS_8_NVME_PRODUCT_ID` in each stack file with
   the product id `discover` reports for that stack's imported instance.
3. Open the PR and comment `/pulumi prod preview` and `/pulumi test preview`.
   The `main` preview must show `import` for `main-1` with no change to
   `userData`, `imageId`, `rootPassword` or `sshKeys`, and `create` only for
   `main-2` and `main-3`. The `rehearsal` preview must show `import` for
   `rehearsal-1` and no `create` at all (the `rehearsal` create cap is 0).
   The guard refuses a `create` in place of an import, a `create` whose name
   matches a live server, more creates than allowed, and any delete or
   replace.
4. Only after the owner decides: `/pulumi test up` or `/pulumi prod up` from
   a maintainer other than @Kravalg. @Kravalg then approves the environment
   twice, once for `apply-plan` (re-preview and saved plan) and once for
   `apply-run` (the apply itself); see "Workflow and availability".
5. Until step 2 is done, `unset-import` and `unset-product` refuse `up`. A
   preview still runs. `__main__.py` then skips the placeholder import with a
   warning, so the node appears as a `create`.

## State backend: Cloudflare R2 (owner decision 2026-12-17)

Pulumi state lives in one EU-jurisdiction Cloudflare R2 bucket,
`vilnacrm-pulumi-state`, through Pulumi's S3 backend at the
`<account-id>.eu.r2.cloudflarestorage.com` endpoint, with the stacks `test`
and `prod` in it and a passphrase secrets provider. This supersedes ADR-49
(Pulumi Cloud Free) for the Contabo stacks. The bucket, its scoped token, the
passphrase and the GitHub organization secrets and variable are created by
the bootstrap project `pulumi/state-backend/`, never by hand.
`docs/state-backend.md` is the runbook and owner setup. The workflow builds
the login URL from the organization variable `R2_ACCOUNT_ID`, maps the R2
keys and the passphrase only on its credentialed steps, and refuses `up`
while `R2_ACCOUNT_ID` is empty. The R2 query parameters must be re-verified
against the Pulumi documentation at the first operator apply. A daily
workflow exports both stacks, encrypts them and keeps them as a 90-day
artifact (`.github/workflows/contabo-state-backup.yml`, no Contabo
credentials).

Backend stack names are `test` and `prod`. The committed config and guard
vocabulary stays `rehearsal` (selected into `test`) and `main` (selected into
`prod`) through `--config-file "head/${PROJECT_DIR}/Pulumi.${STACK}.yaml"`
on every `pulumi preview` and `pulumi up`.

## Workflow and availability

- Commands: `/pulumi test preview|up` uses the `rehearsal` stack and the
  `test` environment. `/pulumi prod preview|up` uses the `main` stack and the
  `prod` environment. This mapping is open question OQ-3.
- Intake accepts only comments on open, unmerged pull requests whose head
  repository is this repository, from commenters with `write`, `maintain` or
  `admin` permission. `up` must come from a maintainer other than @Kravalg.
  Intake pins the exact head SHA. A re-run by anyone other than the original
  commenter is skipped.
- Guards and helpers run from the trusted default-branch checkout
  (`github.sha`). The PR-head checkout is used only as the Pulumi program
  directory.
- Credentialed jobs (`preview-run`, `apply-plan`, `apply-run`) run the
  Pulumi program. `preview-run` and `apply-plan` also run `discover` and the
  full `check` (including the live product and duplicate-server checks)
  inside their credentialed step. They upload only the trusted redacted copy
  of the preview (`redact-preview`) and, for `up`, the saved plan encrypted
  with gpg AES256 under the CI passphrase; never the raw preview and never
  the plan in clear. The credential-free analysis jobs (`preview-check`,
  `apply-guard`) verify the SHA-256 of what they download and run every
  guard, `digest` and `summarize` without any credential.
- `up` needs **two environment approvals** from @Kravalg per request: one
  for `apply-plan` and one for `apply-run`. `apply-plan`, before any secret,
  checks the environment (required reviewer @Kravalg only,
  `prevent_self_review` true, admin bypass off) and that the PR is still open
  at the previewed head, then re-previews and saves the plan. `apply-guard`
  requires the previewed digest. `apply-run` re-verifies the encrypted
  plan's SHA-256, decrypts it and runs `pulumi up --plan` on exactly that
  plan. Its GitHub token is mapped on the artifact download step only.
  Apply concurrency never cancels a run in progress.
- Every value in the PR comment (resource names, operations, type tokens,
  property names, import ids and guard findings) is escaped by one helper so
  it renders as inert text.
- `issue_comment` workflows run only from the default branch, so this
  workflow is inert until the owner merges it. Before merge, its acceptance
  is static (YAML lint and the contract tests in
  `tests/unit/test_contabo_workflow_contract.py`). All live evidence above is
  PENDING-until-merge, or comes from a read-only operator preview (no `up`).
- Residual risk: `preview` and `up` still execute the PR-head Pulumi program
  with the Contabo and R2 credentials in that one credentialed step. A
  malicious same-repository PR from a write-access maintainer could misuse
  them. Intake limits commands to such maintainers, the guard refuses every
  destructive or reinstall step, and `up` needs @Kravalg's two environment
  approvals and a matching digest. Stronger isolation is a separate
  follow-up.

## Cost

- Existing servers are kept. The benchmark VPS and the UK VPS are already
  paid for and are imported, not ordered again.
- At most 4 servers in total across both stack files: 3 Cloud VPS 8 NVMe in
  `main` (including the imported benchmark VPS) and the 1 imported UK VPS in
  `rehearsal`. The `nodes` guard enforces this on the committed config. The
  `creates` guard limits `main` to its 2 declared, non-imported nodes and
  `rehearsal` to none.
- Price of the EU Cloud VPS 8 NVMe: 12.70 EUR net a month per server plus 20
  percent VAT (15.24 EUR). The 3 `main` servers cost 45.72 EUR a month
  including VAT; the 2 `main` servers still to order cost 30.48 EUR a month
  of that.
- The `rehearsal` node is a UK VPS and is not priced at the EU rate above.
  The owner's note puts the UK region at 3.25 EUR, and it is unverified
  whether that is the region fee or the base price. Confirm the UK price
  against the Contabo order page or the API `discover` output before the
  cost ledger (S30.4) records it; until then the steady-state total is 45.72
  EUR a month plus the unconfirmed UK price.
- Nothing is ordered by CI on its own. A server can be ordered only by an
  approved `/pulumi prod up` whose reviewed preview shows a `create` for a
  declared, non-imported `main` node that no live server already has. The PR
  that adds this stack orders nothing.

## Open questions

- OQ-1: resolved, Cloudflare R2 (above).
- OQ-2: region of the `rehearsal` node. The committed value `UK` is a
  proposal until the owner confirms it.
- OQ-3: the stack-to-environment mapping (`test` to `rehearsal`, `prod` to
  `main`).
- OQ-4: whether the benchmark VPS is the first `main` node (committed as
  `main-1`).
- Firewall source: both stack files allow inbound TCP 22 and 6443 only from
  212.90.121.155/32. The firewall is not attached to any instance.
  Attaching it, and the final source list, is a separate reviewed change,
  because attaching restricts inbound traffic on the shared benchmark server.
````

## 8. `docs/github-actions-secrets.md` (replace one section)

Replace the whole section from the heading `## Contabo stack secrets and
environments` up to (not including) `## Runtime Contract` with:

````markdown
## Contabo stack secrets and environments

The `Contabo PR Commands` workflow (issue 749, `/pulumi test|prod preview|up`)
reads four secrets: `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`,
`CONTABO_API_USER` and `CONTABO_API_PASSWORD`. They map to the provider's
`CNTB_OAUTH2_*` environment variables only on the one credentialed step of
each credentialed job (`preview-run`, `apply-plan`, `apply-run`).

The four Contabo credentials are organization secrets with visibility
limited to `VilnaCRM-Org/bootstrap-infrastructure`. Any workflow in this
repository can read them from any branch without an approval, and fork pull
requests do not receive them. The owner accepted this risk on 2026-12-17,
because only maintainers with write access can push. No environment secrets
and no migration are planned.

The state backend is Cloudflare R2: organization secrets `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY` and `PULUMI_CONFIG_PASSPHRASE` (same visibility and
risk acceptance) and the organization variable `R2_ACCOUNT_ID` (not secret).
The bootstrap project `pulumi/state-backend/` writes them; nobody pastes a
value. They map to `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and
`PULUMI_CONFIG_PASSPHRASE` only on the same credentialed steps of
`contabo-pr-commands.yml` and on the export step of
`contabo-state-backup.yml`. `PULUMI_ACCESS_TOKEN` and
`vars.PULUMI_BACKEND_URL` are not read. See `docs/state-backend.md`.

Those credentialed steps are not credential-free: in `preview-run` and
`apply-plan` the same step that runs `pulumi preview` also runs `discover`
and the full `check` (including the live product and duplicate-server
checks) with every Contabo and R2 credential present, and `apply-run` runs
`pulumi up`. Credential-free analysis happens only in the analyze jobs,
`preview-check` and `apply-guard`: they hold no secret, download only the
redacted preview (and, for `up`, the gpg-encrypted plan, which they cannot
decrypt), verify its SHA-256, and run `check --skip-product`, `digest` and
`summarize` from the trusted checkout.

`issue_comment` workflows always run from the default branch, so a deployment
branch policy gates nothing. The approval for `up` is the required reviewer of
the `test` and `prod` GitHub environments; each `up` asks for two approvals
(`apply-plan` and `apply-run`). Required settings for both environments:
required reviewer `@Kravalg` only, prevent self-review on, admin bypass off.
The `apply-plan` job reads `GET /repos/{repo}/environments/{env}` before any
secret-bearing step and fails closed unless those settings hold. The
environments do not protect the secrets. The workflow touches no AWS account
and writes no secret into evidence or state. The workflow does nothing until
the owner merges it.
````

## 9. Validation after applying 1 to 8

```bash
uv run pytest tests/unit/test_contabo_*.py --cov=scripts --cov-branch
uv run ruff check pulumi/state-backend
uv run ruff format --check pulumi/state-backend
uv run bandit -c pyproject.toml pulumi/state-backend/__main__.py pulumi/state-backend/_token_digest.py
make test-actionlint
make test-yaml
```

Expected: every contabo test passes (the 10 program tests that fail before
items 1 to 4 pass after them), 100 percent branch coverage of
`scripts/contabo_*.py`, ruff and bandit clean (the sandbox ran ruff and
bandit on the identical staged copy: clean). actionlint was not available
in the sandbox and must be run by `make test-actionlint`.
