"""Cloudflare R2 state-backend bootstrap stack (issue 749, S38.1, FR-12..FR-16).

Creates the one R2 bucket the Contabo PR-commands workflow logs in to
(``vilnacrm-pulumi-state``), a Cloudflare API token scoped to only that
bucket, a random passphrase, and the GitHub organization secrets and
variable the workflow reads. No Contabo resource and no AWS resource exists
here.

The owner runs the first apply locally, from a local backend, then migrates
state into the bucket; see
``docs/state-backend.md``. That first apply is not a merge precondition.

The two manual credentials (an account-owned Cloudflare bootstrap token, and
a GitHub token for the ``pulumi-github`` provider) are supplied only through
the ``CLOUDFLARE_API_TOKEN``/``GITHUB_TOKEN`` environment that
``scripts/contabo_state_backend.py`` sets for the ``pulumi`` subprocess;
nothing here reads either from a committed file, and this program never logs
a token value.

The exact Cloudflare permission-group names and the GitHub provider resource
shape below are NOT verified against live Cloudflare/GitHub Pulumi provider
docs (no network access in this sandbox); the operator must confirm them at
the first apply (see the runbook).
"""

from __future__ import annotations

import pulumi_cloudflare as cloudflare
import pulumi_github as github
import pulumi_random as random
from _token_digest import is_placeholder, sha256_hex

import pulumi

BUCKET_NAME = "vilnacrm-pulumi-state"
R2_READ_GROUP = "Workers R2 Storage Bucket Item Read"
R2_WRITE_GROUP = "Workers R2 Storage Bucket Item Write"

config = pulumi.Config()
account_id = config.require("accountId")
repository_id = config.require("repositoryId")

if is_placeholder(repository_id):
    pulumi.log.warn(
        f"repositoryId is still {repository_id}; the org secrets and "
        "variable below would target a placeholder repository id until it "
        "is set to the real bootstrap-infrastructure repository id"
    )

bucket = cloudflare.R2Bucket(
    "pulumi-state",
    account_id=account_id,
    name=BUCKET_NAME,
    jurisdiction="eu",
    opts=pulumi.ResourceOptions(protect=True, retain_on_delete=True),
)

# Looked up by name, not hardcoded by id, because permission-group ids are
# account- and Cloudflare-release-specific.
permission_groups = cloudflare.get_api_token_permission_groups_list()
r2_group_ids = [
    group.id
    for group in permission_groups.results
    if group.name in (R2_READ_GROUP, R2_WRITE_GROUP)
]

token = cloudflare.ApiToken(
    "pulumi-state-r2",
    name=f"{BUCKET_NAME}-r2",
    policies=[
        {
            "permission_groups": [{"id": group_id} for group_id in r2_group_ids],
            "resources": {
                f"com.cloudflare.edge.r2.bucket.{account_id}_default_"
                f"{BUCKET_NAME}": "*",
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

# FR-13: the secret value, never the token itself, becomes R2_SECRET_ACCESS_KEY.
secret_values = {
    "R2_ACCESS_KEY_ID": token.id,
    "R2_SECRET_ACCESS_KEY": token.value.apply(sha256_hex),
    "PULUMI_CONFIG_PASSPHRASE": passphrase.result,
}

secrets = {
    name: github.ActionsOrganizationSecret(
        f"org-secret-{name.lower().replace('_', '-')}",
        secret_name=name,
        visibility="selected",
        selected_repository_ids=[repository_id],
        plaintext_value=pulumi.Output.secret(value),
        opts=pulumi.ResourceOptions(protect=True),
    )
    for name, value in secret_values.items()
}

account_variable = github.ActionsOrganizationVariable(
    "org-variable-r2-account-id",
    variable_name="R2_ACCOUNT_ID",
    value=account_id,
    visibility="selected",
    selected_repository_ids=[repository_id],
)


def main() -> None:
    """Export the non-secret identifiers the runbook and workflow refer to."""
    pulumi.export("bucketName", bucket.name)
    pulumi.export("tokenId", token.id)
    pulumi.export("secretNames", list(secrets))
    pulumi.export("variableName", account_variable.variable_name)


main()
