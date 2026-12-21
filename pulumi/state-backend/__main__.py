"""Cloudflare R2 state-backend bootstrap stack (issue 749, S38.1, FR-12..FR-16).

Creates the one EU-jurisdiction R2 bucket the Contabo workflows log in to
(``vilnacrm-pulumi-state``), an account-owned Cloudflare API token scoped to
object read/write on only that bucket, a random CI passphrase, and the GitHub
organization secrets and variable the workflows read. It exports the two S3
credentials derived from the token (``r2AccessKeyId``/``r2SecretAccessKey``)
and the CI passphrase (``pulumiConfigPassphrase``) as SECRET outputs, which
``scripts/contabo_state_backend.py migrate``/``init-stacks`` read in memory.
No Contabo resource and no AWS resource exists here.

Issue 386 adds: lifecycle rules on the state bucket, four more account-owned
tokens (``contabo-clusters-r2-read``/``-admin`` on the whole account,
``k3s-etcd-main``/``k3s-etcd-rehearsal`` on the ``backups-etcd`` and
``backups-etcd-rehearsal`` buckets, default jurisdiction), and the GitHub
secrets that carry them (one org secret, environment secrets in
``contabo-test``/``contabo-prod``). No new value is exported.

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
9. (Issue 386) The account-wide groups are named ``Workers R2 Storage Read``
   and ``Workers R2 Storage Write`` and each matches exactly once.
10. (Issue 386) The account resource key is
    ``com.cloudflare.api.account.<account>``, and a default-jurisdiction bucket
    key is ``com.cloudflare.edge.r2.bucket.<account>_default_<bucket>``.
11. (Issue 386) ``github.ActionsEnvironmentSecret(repository=..., environment=...,
    secret_name=..., value=...)`` and ``ActionsOrganizationSecret(value=...)``
    accept the new ``value`` argument (``plaintext_value`` is deprecated).
12. (Issue 386) ``cloudflare.R2BucketLifecycle(account_id=..., bucket_name=...,
    jurisdiction="eu", rules=[...])`` has this rule shape; it replaces the
    bucket's whole lifecycle configuration and cannot be imported.
13. (Issue 751) Permission groups ``Cloudflare Tunnel Write`` and ``Access:
    Apps and Policies Write`` are expected to have scope
    ``com.cloudflare.api.account`` and
    ``DNS Write`` scope ``com.cloudflare.api.account.zone`` (the list
    result items expose ``.scopes``, a list of strings, in 6.15.0; the scope
    string values themselves are NOT verified); each
    matches exactly once by name and scope. The zone resource key is
    ``com.cloudflare.api.account.zone.<zone id>``. The new tokens
    ``contabo-clusters-test-admin``/``-prod-admin`` and the environment secrets
    ``CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`` appear only as creates in the preview.
14. (Issue 691) Permission groups ``Zone Settings Write`` and ``Zone WAF Write``
    are expected to have scope ``com.cloudflare.api.account.zone`` and each
    matches exactly once by name and scope (the names and scope strings are NOT
    verified). They sit in the admin tokens' zone policy next to ``DNS Write``:
    created with them, or updated in place if the tokens already exist.
"""

from __future__ import annotations

import json
from typing import Any

import pulumi_cloudflare as cloudflare
import pulumi_github as github
import pulumi_random as random
from _token_digest import (
    DEFAULT_JURISDICTION,
    account_resource_key,
    is_placeholder,
    r2_bucket_resource_key,
    repository_ids,
    sha256_hex,
    zone_resource_key,
)

import pulumi

BUCKET_NAME = "vilnacrm-pulumi-state"
JURISDICTION = "eu"
ITEM_READ_GROUP = "Workers R2 Storage Bucket Item Read"
ITEM_WRITE_GROUP = "Workers R2 Storage Bucket Item Write"
ACCOUNT_READ_GROUP = "Workers R2 Storage Read"
ACCOUNT_WRITE_GROUP = "Workers R2 Storage Write"
R2_GROUP_NAMES = (ITEM_READ_GROUP, ITEM_WRITE_GROUP)
ALL_GROUP_NAMES = (
    ITEM_READ_GROUP,
    ITEM_WRITE_GROUP,
    ACCOUNT_READ_GROUP,
    ACCOUNT_WRITE_GROUP,
)
TUNNEL_WRITE_GROUP = "Cloudflare Tunnel Write"
ACCESS_WRITE_GROUP = "Access: Apps and Policies Write"
DNS_WRITE_GROUP = "DNS Write"
ZONE_SETTINGS_WRITE_GROUP = "Zone Settings Write"
ZONE_WAF_WRITE_GROUP = "Zone WAF Write"
ZONE_WRITE_GROUPS = (DNS_WRITE_GROUP, ZONE_SETTINGS_WRITE_GROUP, ZONE_WAF_WRITE_GROUP)
ACCOUNT_SCOPE = "com.cloudflare.api.account"
ZONE_SCOPE = "com.cloudflare.api.account.zone"
# Groups matched by name AND scope (a name can exist under several scopes).
SCOPED_GROUPS = (
    (TUNNEL_WRITE_GROUP, ACCOUNT_SCOPE),
    (ACCESS_WRITE_GROUP, ACCOUNT_SCOPE),
    (DNS_WRITE_GROUP, ZONE_SCOPE),
    (ZONE_SETTINGS_WRITE_GROUP, ZONE_SCOPE),
    (ZONE_WAF_WRITE_GROUP, ZONE_SCOPE),
)
REPOSITORY = "bootstrap-infrastructure"
TEST_ENVIRONMENT = "contabo-test"
PROD_ENVIRONMENT = "contabo-prod"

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
# Cloudflare-release specific. Each required group must match exactly once.
permission_groups = cloudflare.get_account_api_token_permission_groups_list(
    account_id=account_id
)
group_ids: dict[str, str] = {}
for group_name in ALL_GROUP_NAMES:
    matches = [
        group.id for group in permission_groups.results if group.name == group_name
    ]
    if len(matches) != 1:
        raise pulumi.RunError(
            f"expected exactly the permission groups {list(ALL_GROUP_NAMES)}, "
            f"found {len(matches)} named {group_name!r}; confirm the names "
            "against the provider"
        )
    group_ids[group_name] = matches[0]
for group_name, group_scope in SCOPED_GROUPS:
    matches = [
        group.id
        for group in permission_groups.results
        if group.name == group_name and group_scope in group.scopes
    ]
    if len(matches) != 1:
        raise pulumi.RunError(
            f"expected exactly one permission group named {group_name!r} with "
            f"scope {group_scope!r}, found {len(matches)}; confirm the name and "
            "scope against the provider"
        )
    group_ids[group_name] = matches[0]


def scoped_policy(group_names: tuple[str, ...], resource_key: str) -> dict[str, object]:
    """Return one allow policy for the named groups on one resource key."""
    return {
        "effect": "allow",
        "permission_groups": [
            {"id": group_id} for group_id in sorted(group_ids[n] for n in group_names)
        ],
        "resources": json.dumps({resource_key: "*"}),
    }


# Account-owned token (not a user token), object read/write on one bucket.
token = cloudflare.AccountToken(
    "pulumi-state-r2",
    account_id=account_id,
    name=f"{BUCKET_NAME}-r2",
    policies=[
        scoped_policy(
            R2_GROUP_NAMES,
            r2_bucket_resource_key(account_id, BUCKET_NAME, JURISDICTION),
        )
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


# Issue 386: lifecycle rules on the state bucket (replaces the whole lifecycle
# configuration of the bucket).
bucket_lifecycle = cloudflare.R2BucketLifecycle(
    "pulumi-state-lifecycle",
    account_id=account_id,
    bucket_name=BUCKET_NAME,
    jurisdiction=JURISDICTION,
    rules=[
        {
            "id": "abort-multipart",
            "enabled": True,
            "conditions": {"prefix": ""},
            "abort_multipart_uploads_transition": {
                "condition": {"type": "Age", "max_age": 604800}
            },
        },
        {
            "id": "expire-bootstrap-objects",
            "enabled": True,
            "conditions": {"prefix": "contabo-bootstrap-objects/"},
            "delete_objects_transition": {
                "condition": {"type": "Age", "max_age": 86400}
            },
        },
    ],
    opts=pulumi.ResourceOptions(
        protect=True, retain_on_delete=True, depends_on=[bucket]
    ),
)


def account_token(
    name: str,
    group_names: tuple[str, ...],
    resource_key: str,
    extra_policies: tuple[dict[str, object], ...] = (),
) -> Any:
    """Return a protected account-owned token: one scoped policy plus extras."""
    return cloudflare.AccountToken(
        name,
        account_id=account_id,
        name=name,
        policies=[scoped_policy(group_names, resource_key), *extra_policies],
        opts=pulumi.ResourceOptions(protect=True),
    )


def environment_secret(environment: str, secret_name: str, value: Any) -> Any:
    """Return a protected bootstrap-infrastructure environment secret."""
    return github.ActionsEnvironmentSecret(
        f"env-secret-{environment}-{secret_name.lower().replace('_', '-')}",
        repository=REPOSITORY,
        environment=environment,
        secret_name=secret_name,
        value=pulumi.Output.secret(value),
        opts=pulumi.ResourceOptions(protect=True),
    )


account_key = account_resource_key(account_id)
r2_read_token = account_token(
    "contabo-clusters-r2-read", (ACCOUNT_READ_GROUP,), account_key
)
r2_admin_token = account_token(
    "contabo-clusters-r2-admin", (ACCOUNT_WRITE_GROUP,), account_key
)
etcd_main_token = account_token(
    "k3s-etcd-main",
    R2_GROUP_NAMES,
    r2_bucket_resource_key(account_id, "backups-etcd", DEFAULT_JURISDICTION),
)
etcd_rehearsal_token = account_token(
    "k3s-etcd-rehearsal",
    R2_GROUP_NAMES,
    r2_bucket_resource_key(account_id, "backups-etcd-rehearsal", DEFAULT_JURISDICTION),
)

# A name, not a value: kept in a variable so bandit B106 does not read the
# literal secret name as a hardcoded password.
READ_ORG_NAME = "CLOUDFLARE_R2_READ_TOKEN"
r2_read_secret = github.ActionsOrganizationSecret(
    "org-secret-cloudflare-r2-read-token",
    secret_name=READ_ORG_NAME,
    visibility="selected",
    selected_repository_ids=selected_repository_ids,
    value=pulumi.Output.secret(r2_read_token.value),
    opts=pulumi.ResourceOptions(protect=True),
)

# Issue 751: one account-owned token per environment for the clusters stack
# (R2 write, Tunnel write, Access apps and policies write, and DNS write,
# Zone Settings write and Zone WAF write on only that environment's zone).
# R2 Storage Write, Tunnel Write and Access Write have no narrower token scope
# that still lets the stack create buckets, tunnels and Access objects, so the
# test token can reach prod by direct API calls. The pre-apply guard limits
# every reviewed plan to resources named for its own stack, and the
# contabo-test approval should be as strict as contabo-prod (see
# docs/cloudflare-access.md, "Test token reach and its mitigations").
zone_ids = config.require_object("zoneIds")


def clusters_admin_token(environment_key: str) -> Any:
    """Return the clusters admin token of one environment ("test" or "prod")."""
    zone_id = zone_ids[environment_key]
    zone_policies: tuple[dict[str, object], ...] = ()
    if is_placeholder(zone_id):
        pulumi.log.warn(
            f"zoneIds.{environment_key} is still {zone_id}; the "
            f"contabo-clusters-{environment_key}-admin token is declared "
            "without its zone policy until the zone id is committed"
        )
    else:
        zone_policies = (scoped_policy(ZONE_WRITE_GROUPS, zone_resource_key(zone_id)),)
    return account_token(
        f"contabo-clusters-{environment_key}-admin",
        (ACCOUNT_WRITE_GROUP, TUNNEL_WRITE_GROUP, ACCESS_WRITE_GROUP),
        account_key,
        zone_policies,
    )


clusters_admin_secrets = [
    environment_secret(
        environment, "CLOUDFLARE_CLUSTERS_ADMIN_TOKEN", clusters_admin_token(key).value
    )
    for environment, key in (
        (TEST_ENVIRONMENT, "test"),
        (PROD_ENVIRONMENT, "prod"),
    )
]
admin_secrets = [
    environment_secret(environment, "CLOUDFLARE_R2_ADMIN_TOKEN", r2_admin_token.value)
    for environment in (TEST_ENVIRONMENT, PROD_ENVIRONMENT)
]
etcd_secrets = [
    environment_secret(environment, secret_name, value)
    for environment, token in (
        (PROD_ENVIRONMENT, etcd_main_token),
        (TEST_ENVIRONMENT, etcd_rehearsal_token),
    )
    for secret_name, value in (
        ("K3S_ETCD_S3_ACCESS_KEY_ID", token.id),
        ("K3S_ETCD_S3_SECRET_ACCESS_KEY", token.value.apply(sha256_hex)),
    )
]


def main() -> None:
    """Export the identifiers and the three secret values the helper reads."""
    pulumi.export("bucketName", bucket.name)
    pulumi.export("secretNames", list(secrets))
    pulumi.export("variableName", account_variable.variable_name)
    pulumi.export("r2AccessKeyId", r2_access_key_id)
    pulumi.export("r2SecretAccessKey", r2_secret_access_key)
    pulumi.export("pulumiConfigPassphrase", ci_passphrase)


main()
