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

RUNTIME BEHAVIOUR NOT VERIFIED. The API names below were checked to exist in
the pinned provider releases on 2026-12-18 (installed together with
``pulumi==3.223.0``), but nothing here has run against Cloudflare or GitHub.
Confirm the behaviours at the first operator ``make state-backend-preview``:

1. ``pulumi-cloudflare==6.15.0`` (requirements.txt) is the newest 6.x that
   installs with ``pulumi==3.223.0``; the names below were checked to exist in
   it on 2026-12-18 but their runtime behaviour is not.
2. ``cloudflare.AccountToken(resource_name, account_id=..., name=...,
   policies=[...])`` is the account-owned token resource (Terraform
   ``cloudflare_account_token``); its outputs ``id`` and ``value`` are the
   token id and the secret token value.
3. A policy is ``{"effect": "allow", "permission_groups": [{"id": ...}],
   "resources": json.dumps({<resource key>: "*"})}``: the pinned
   ``pulumi-cloudflare==6.15.0`` types ``resources`` as a string holding a JSON
   object, so a plain map is rejected by the provider bridge.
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

import json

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
            "resources": json.dumps(
                {r2_bucket_resource_key(account_id, BUCKET_NAME, JURISDICTION): "*"}
            ),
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
