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
15. (Issue 751, edge drift read) Permission groups ``Cloudflare Tunnel Read``
    and ``Access: Apps and Policies Read`` are expected with scope
    ``com.cloudflare.api.account``, and ``Zone Read``, ``DNS Read``, ``Zone
    Settings Read`` and ``Zone WAF Read`` with scope
    ``com.cloudflare.api.account.zone``; each matches exactly once by name and
    scope (``Access: Apps and Policies Read`` also exists at zone scope, which
    is why the scope is part of the match). The names were checked against
    the Cloudflare API token permissions reference on 2026-12-22; the scope
    strings are NOT verified. ``github.RepositoryEnvironment(repository=...,
    environment=..., can_admins_bypass=False,
    deployment_branch_policy={"protected_branches": False,
    "custom_branch_policies": True})`` and
    ``github.RepositoryEnvironmentDeploymentPolicy(repository=...,
    environment=..., branch_pattern="main")`` exist in ``pulumi-github==6.13.1``.
    The two drift environments, their branch policies, the two
    ``contabo-clusters-<env>-edge-read`` tokens and the two
    ``CLOUDFLARE_EDGE_READ_TOKEN`` environment secrets appear only as creates.
16. (Issues 696, 766) With ``copies: true`` the preview adds only creates: the
    environments ``backup-copy`` and ``state-copy`` with their branch policies,
    three tokens for one bucket each and six environment secrets.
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
# Issue 694: the cache response rule needs Cache Settings (dashboard: Cache Rules).
CACHE_SETTINGS_WRITE_GROUP = "Cache Settings Write"
ZONE_WRITE_GROUPS = (
    DNS_WRITE_GROUP,
    ZONE_SETTINGS_WRITE_GROUP,
    ZONE_WAF_WRITE_GROUP,
    CACHE_SETTINGS_WRITE_GROUP,
)
# Issue 751, edge drift read: the read-only twins of the admin token's edge
# groups, one per Cloudflare edge type the nightly drift pass refreshes, plus
# Zone Read. Never Tunnel Write: it can read the connector tokens.
TUNNEL_READ_GROUP = "Cloudflare Tunnel Read"
ACCESS_READ_GROUP = "Access: Apps and Policies Read"
ZONE_READ_GROUP = "Zone Read"
DNS_READ_GROUP = "DNS Read"
ZONE_SETTINGS_READ_GROUP = "Zone Settings Read"
ZONE_WAF_READ_GROUP = "Zone WAF Read"
CACHE_SETTINGS_READ_GROUP = "Cache Settings Read"
EDGE_ACCOUNT_READ_GROUPS = (TUNNEL_READ_GROUP, ACCESS_READ_GROUP)
EDGE_ZONE_READ_GROUPS = (
    ZONE_READ_GROUP,
    DNS_READ_GROUP,
    ZONE_SETTINGS_READ_GROUP,
    ZONE_WAF_READ_GROUP,
    CACHE_SETTINGS_READ_GROUP,
)
ACCOUNT_SCOPE = "com.cloudflare.api.account"
ZONE_SCOPE = "com.cloudflare.api.account.zone"
# Groups matched by name AND scope (a name can exist under several scopes).
SCOPED_GROUPS = (
    (TUNNEL_WRITE_GROUP, ACCOUNT_SCOPE),
    (ACCESS_WRITE_GROUP, ACCOUNT_SCOPE),
    (DNS_WRITE_GROUP, ZONE_SCOPE),
    (ZONE_SETTINGS_WRITE_GROUP, ZONE_SCOPE),
    (ZONE_WAF_WRITE_GROUP, ZONE_SCOPE),
    (CACHE_SETTINGS_WRITE_GROUP, ZONE_SCOPE),
    *((name, ACCOUNT_SCOPE) for name in EDGE_ACCOUNT_READ_GROUPS),
    *((name, ZONE_SCOPE) for name in EDGE_ZONE_READ_GROUPS),
)
REPOSITORY = "bootstrap-infrastructure"
DEFAULT_BRANCH = "main"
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


def environment_secret(
    environment: str, secret_name: str, value: Any, depends_on: Any = None
) -> Any:
    """Return a protected bootstrap-infrastructure environment secret."""
    options = {"protect": True}
    if depends_on is not None:
        options["depends_on"] = depends_on
    return github.ActionsEnvironmentSecret(
        f"env-secret-{environment}-{secret_name.lower().replace('_', '-')}",
        repository=REPOSITORY,
        environment=environment,
        secret_name=secret_name,
        value=pulumi.Output.secret(value),
        opts=pulumi.ResourceOptions(**options),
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
# Zone Settings write, Zone WAF write and Cache Settings write on only that
# environment's zone).
# R2 Storage Write, Tunnel Write and Access Write have no narrower token scope
# that still lets the stack create buckets, tunnels and Access objects, so the
# test token can reach prod by direct API calls. The pre-apply guard limits
# every reviewed plan to resources named for its own stack, and the
# contabo-test approval should be as strict as contabo-prod (see
# docs/cloudflare-access.md, "Test token reach and its mitigations").
zone_ids = config.require_object("zoneIds")


def zone_policies(
    token_name: str, environment_key: str, group_names: tuple[str, ...]
) -> tuple[dict[str, object], ...]:
    """Return the zone policy of one environment's token, or none (warned).

    A placeholder zone id declares the token without its zone policy.
    """
    zone_id = zone_ids[environment_key]
    if is_placeholder(zone_id):
        pulumi.log.warn(
            f"zoneIds.{environment_key} is still {zone_id}; the {token_name} "
            "token is declared without its zone policy until the zone id is "
            "committed"
        )
        return ()
    return (scoped_policy(group_names, zone_resource_key(zone_id)),)


def clusters_admin_token(environment_key: str) -> Any:
    """Return the clusters admin token of one environment ("test" or "prod")."""
    name = f"contabo-clusters-{environment_key}-admin"
    return account_token(
        name,
        (ACCOUNT_WRITE_GROUP, TUNNEL_WRITE_GROUP, ACCESS_WRITE_GROUP),
        account_key,
        zone_policies(name, environment_key, ZONE_WRITE_GROUPS),
    )


def edge_read_token(environment_key: str) -> Any:
    """Return the read-only edge token of one environment's nightly drift pass.

    Tunnel Read and Access: Apps and Policies Read on the account (no
    narrower scope exists), and Zone, DNS, Zone Settings, Zone WAF and Cache
    Settings Read on only that environment's zone. No write group and no R2 group.
    """
    name = f"contabo-clusters-{environment_key}-edge-read"
    return account_token(
        name,
        EDGE_ACCOUNT_READ_GROUPS,
        account_key,
        zone_policies(name, environment_key, EDGE_ZONE_READ_GROUPS),
    )


def unattended_environment(name: str) -> list[Any]:
    """Return a protected environment and its default-branch policy.

    It has no required reviewer, so a scheduled job runs unattended,
    and its only deployment branch policy is the default branch, so no PR
    branch and no dispatch of another ref can read its secret.
    """
    created = github.RepositoryEnvironment(
        f"env-{name}",
        repository=REPOSITORY,
        environment=name,
        can_admins_bypass=False,
        deployment_branch_policy={
            "protected_branches": False,
            "custom_branch_policies": True,
        },
        opts=pulumi.ResourceOptions(protect=True),
    )
    policy = github.RepositoryEnvironmentDeploymentPolicy(
        f"env-{name}-branch-{DEFAULT_BRANCH}",
        repository=REPOSITORY,
        environment=name,
        branch_pattern=DEFAULT_BRANCH,
        opts=pulumi.ResourceOptions(protect=True, depends_on=[created]),
    )
    return [created, policy]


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
# Issue 751, edge drift read: one read-only edge token per environment, in
# the environment secret CLOUDFLARE_EDGE_READ_TOKEN of contabo-<env>-drift,
# read only by the drift job of contabo-drift.yml on the default branch.
EDGE_READ_ENV_NAME = "CLOUDFLARE_EDGE_READ_TOKEN"
edge_read_secrets = [
    environment_secret(
        f"{environment}-drift",
        EDGE_READ_ENV_NAME,
        edge_read_token(key).value,
        depends_on=unattended_environment(f"{environment}-drift"),
    )
    for environment, key in (
        (TEST_ENVIRONMENT, "test"),
        (PROD_ENVIRONMENT, "prod"),
    )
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

# Issues 696 and 766, off until `copies: true` is committed: the tokens of the two
# copy jobs, each for one bucket, in environments that only the default branch reads.
# Cloudflare has no token that writes and cannot read; the bucket lock keeps the copies.
COPY_TOKENS = (
    ("backup-copy", "SOURCE", "backup-copy-etcd-read", "backups-etcd"),
    ("backup-copy", "COPY", "backup-copy-locked", "backups-copy-locked"),
    ("state-copy", "CUSTODY", "state-copy", "pulumi-state-backup"),
)


def copy_secrets(tokens: tuple[tuple[str, str, str, str], ...]) -> list[Any]:
    """Return the environment secrets of the copy jobs, with their tokens."""
    names = sorted({environment for environment, *_rest in tokens})
    environments = {name: unattended_environment(name) for name in names}
    created = []
    for environment, role, name, bucket_name in tokens:
        groups = (ITEM_READ_GROUP,) if role == "SOURCE" else R2_GROUP_NAMES
        key = r2_bucket_resource_key(account_id, bucket_name, DEFAULT_JURISDICTION)
        token = account_token(name, groups, key)
        for suffix, value in (
            ("ACCESS_KEY_ID", token.id),
            ("SECRET_ACCESS_KEY", token.value.apply(sha256_hex)),
        ):
            created.append(
                environment_secret(
                    environment,
                    f"{role}_{suffix}",
                    value,
                    depends_on=environments[environment],
                )
            )
    return created


copy_job_secrets = copy_secrets(COPY_TOKENS if config.get_bool("copies") else ())


def main() -> None:
    """Export the identifiers and the three secret values the helper reads."""
    pulumi.export("bucketName", bucket.name)
    pulumi.export("secretNames", list(secrets))
    pulumi.export("variableName", account_variable.variable_name)
    pulumi.export("r2AccessKeyId", r2_access_key_id)
    pulumi.export("r2SecretAccessKey", r2_secret_access_key)
    pulumi.export("pulumiConfigPassphrase", ci_passphrase)


main()
