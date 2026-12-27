"""Unit tests for the state-backend bootstrap program (issue 749, FR-12..FR-14).

``pulumi/state-backend/__main__.py`` imports ``pulumi_cloudflare``,
``pulumi_github`` and ``pulumi_random``, which are not installed outside the
operator's bootstrap environment. The program is therefore executed here from
its real path against small fake modules that record every resource it
declares; no provider, no network and no credential is involved. The fakes
encode the API names the program is written against, which are NOT verified
against the real providers (see the program's module docstring).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import runpy
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
PROGRAM_DIR = _REPO_ROOT / "pulumi" / "state-backend"
sys.path.insert(0, str(PROGRAM_DIR))

digest = importlib.import_module("_token_digest")

ACCOUNT = "fb15399f7f93bedd6ccff4e5b0f27f43"
BUCKET = "vilnacrm-pulumi-state"
READ_GROUP = "Workers R2 Storage Bucket Item Read"
WRITE_GROUP = "Workers R2 Storage Bucket Item Write"
ACCOUNT_READ_GROUP = "Workers R2 Storage Read"
ACCOUNT_WRITE_GROUP = "Workers R2 Storage Write"
TUNNEL_GROUP = "Cloudflare Tunnel Write"
ACCESS_GROUP = "Access: Apps and Policies Write"
DNS_GROUP = "DNS Write"
SETTINGS_GROUP = "Zone Settings Write"
WAF_GROUP = "Zone WAF Write"
CACHE_GROUP = "Cache Settings Write"
ZONE_GROUPS = (DNS_GROUP, SETTINGS_GROUP, WAF_GROUP, CACHE_GROUP)
# Issue 751, edge drift read: the read-only groups of the edge tokens.
EDGE_ACCOUNT_GROUPS = ("Cloudflare Tunnel Read", "Access: Apps and Policies Read")
EDGE_ZONE_GROUPS = (
    "Zone Read",
    "DNS Read",
    "Zone Settings Read",
    "Zone WAF Read",
    "Cache Settings Read",
)
ACCOUNT_SCOPE = "com.cloudflare.api.account"
ZONE_SCOPE = "com.cloudflare.api.account.zone"
STATE_TOKEN = "pulumi-state-r2"
CLUSTERS_TOKENS = {"contabo-clusters-test-admin", "contabo-clusters-prod-admin"}
EDGE_TOKENS = {"contabo-clusters-test-edge-read", "contabo-clusters-prod-edge-read"}
ZONES = {"test": "zone-test-id", "prod": "zone-prod-id"}
# Name, scopes of the groups matched by name and scope (issue 751).
SCOPED = (
    (TUNNEL_GROUP, [ACCOUNT_SCOPE]),
    (ACCESS_GROUP, [ACCOUNT_SCOPE]),
    (DNS_GROUP, [ZONE_SCOPE]),
    (SETTINGS_GROUP, [ZONE_SCOPE]),
    (WAF_GROUP, [ZONE_SCOPE]),
    (CACHE_GROUP, [ZONE_SCOPE]),
    *((name, [ACCOUNT_SCOPE]) for name in EDGE_ACCOUNT_GROUPS),
    *((name, [ZONE_SCOPE]) for name in EDGE_ZONE_GROUPS),
)
EXPECTED_TOKENS = {
    *CLUSTERS_TOKENS,
    *EDGE_TOKENS,
    STATE_TOKEN,
    "contabo-clusters-r2-read",
    "contabo-clusters-r2-admin",
    "k3s-etcd-main",
    "k3s-etcd-rehearsal",
}


# ----------------------------------------------------------------- pure helpers


def test_sha256_hex_matches_hashlib() -> None:
    """The digest is the plain SHA-256 hex digest of the UTF-8 value."""
    assert (
        digest.sha256_hex("token-value") == hashlib.sha256(b"token-value").hexdigest()
    )
    assert digest.sha256_hex("") == hashlib.sha256(b"").hexdigest()
    assert "token-value" not in digest.sha256_hex("token-value")


def test_is_placeholder_detects_the_fixed_prefix() -> None:
    """Only values starting with the committed placeholder prefix match."""
    assert digest.is_placeholder("REPLACE_WITH_X")
    assert not digest.is_placeholder("123456789")
    assert not digest.is_placeholder("")


def test_r2_bucket_resource_key_carries_the_eu_jurisdiction() -> None:
    """Fix 5: the token resource key of an EU bucket is <account>_eu_<bucket>."""
    assert digest.r2_bucket_resource_key(ACCOUNT, BUCKET) == (
        f"com.cloudflare.edge.r2.bucket.{ACCOUNT}_eu_{BUCKET}"
    )
    assert digest.r2_bucket_resource_key("a", "b", "fedramp") == (
        "com.cloudflare.edge.r2.bucket.a_fedramp_b"
    )


def test_zone_resource_key_names_the_zone() -> None:
    """Issue 751: the zone key is the account key scope plus the zone id."""
    assert digest.zone_resource_key("abc") == "com.cloudflare.api.account.zone.abc"


def test_account_resource_key_and_default_jurisdiction_keys() -> None:
    """Issue 386: account key and default-jurisdiction bucket key shapes."""
    assert digest.account_resource_key(ACCOUNT) == (
        f"com.cloudflare.api.account.{ACCOUNT}"
    )
    assert digest.DEFAULT_JURISDICTION == "default"
    assert digest.r2_bucket_resource_key(
        ACCOUNT, "backups-etcd", digest.DEFAULT_JURISDICTION
    ) == (f"com.cloudflare.edge.r2.bucket.{ACCOUNT}_default_backups-etcd")


def test_repository_ids_are_integers_and_placeholders_only_preview() -> None:
    """Fix 6: [int(id)]; a placeholder raises unless it is a dry run."""
    assert digest.repository_ids("123456", dry_run=False) == [123456]
    assert digest.repository_ids("123456", dry_run=True) == [123456]
    assert digest.repository_ids("REPLACE_WITH_ID", dry_run=True) == []
    with pytest.raises(ValueError, match="repositoryId is still REPLACE_WITH_ID"):
        digest.repository_ids("REPLACE_WITH_ID", dry_run=False)
    with pytest.raises(ValueError, match="numeric"):
        digest.repository_ids("bootstrap-infrastructure", dry_run=True)


# -------------------------------------------------------------- fake providers


@dataclass
class FakeOutput:
    """A resolved stand-in for ``pulumi.Output``."""

    value: Any
    secret: bool = False

    def apply(self, function: Any) -> FakeOutput:
        """Apply a function to the resolved value, keeping secretness."""
        return FakeOutput(function(self.value), self.secret)


class FakeRunError(Exception):
    """Stand-in for ``pulumi.RunError``."""


@dataclass
class Recorder:
    """Everything the program declared through the fake modules."""

    config: dict[str, Any]
    dry_run: bool
    resources: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    exports: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    scoped_groups: tuple[tuple[str, list[str]], ...] = SCOPED
    group_names: tuple[str, ...] = (
        READ_GROUP,
        WRITE_GROUP,
        ACCOUNT_READ_GROUP,
        ACCOUNT_WRITE_GROUP,
        "Zone Read",
    )

    def of_kind(self, kind: str) -> list[dict[str, Any]]:
        """Return the keyword arguments of every resource of one kind."""
        return [kwargs for k, _name, kwargs in self.resources if k == kind]


def _resource_class(recorder: Recorder, kind: str, **outputs: Any) -> type:
    """Return a fake resource class that records its constructor call."""

    def __init__(self: Any, resource_name: str, /, **kwargs: Any) -> None:
        recorder.resources.append((kind, resource_name, kwargs))
        for key, value in kwargs.items():
            setattr(self, key, FakeOutput(value))
        for key, value in outputs.items():
            setattr(
                self,
                key,
                FakeOutput(value(resource_name) if callable(value) else value),
            )

    return type(kind, (), {"__init__": __init__})


def _fake_modules(recorder: Recorder) -> dict[str, types.ModuleType]:
    """Build the fake pulumi, cloudflare, github and random modules."""
    pulumi = types.ModuleType("pulumi")

    class Config:
        def require(self, key: str) -> Any:
            return recorder.config[key]

        require_object = require

        def get_bool(self, key: str) -> bool | None:
            return recorder.config.get(key)

    pulumi.Config = Config  # type: ignore[attr-defined]
    pulumi.RunError = FakeRunError  # type: ignore[attr-defined]
    pulumi.runtime = types.SimpleNamespace(is_dry_run=lambda: recorder.dry_run)  # type: ignore[attr-defined]
    pulumi.log = types.SimpleNamespace(warn=recorder.warnings.append)  # type: ignore[attr-defined]
    pulumi.ResourceOptions = lambda **kwargs: kwargs  # type: ignore[attr-defined]
    pulumi.Output = types.SimpleNamespace(  # type: ignore[attr-defined]
        secret=lambda output: FakeOutput(output.value, True)
    )
    pulumi.export = recorder.exports.__setitem__  # type: ignore[attr-defined]

    cloudflare = types.ModuleType("pulumi_cloudflare")
    cloudflare.R2Bucket = _resource_class(recorder, "R2Bucket")  # type: ignore[attr-defined]
    cloudflare.AccountToken = _resource_class(  # type: ignore[attr-defined]
        recorder,
        "AccountToken",
        id=lambda name: f"{name}-id",
        value=lambda name: f"fake-value-{name}",
    )
    cloudflare.R2BucketLifecycle = _resource_class(recorder, "Lifecycle")  # type: ignore[attr-defined]

    def groups(**kwargs: Any) -> Any:
        assert kwargs == {"account_id": ACCOUNT}
        results = [
            types.SimpleNamespace(id=f"id-{index}", name=name, scopes=[])
            for index, name in enumerate(recorder.group_names)
        ]
        results += [
            types.SimpleNamespace(id=f"scoped-{name}", name=name, scopes=scopes)
            for name, scopes in recorder.scoped_groups
        ]
        return types.SimpleNamespace(results=results)

    cloudflare.get_account_api_token_permission_groups_list = groups  # type: ignore[attr-defined]

    github = types.ModuleType("pulumi_github")
    github.ActionsOrganizationSecret = _resource_class(recorder, "OrgSecret")  # type: ignore[attr-defined]
    github.ActionsEnvironmentSecret = _resource_class(recorder, "EnvSecret")  # type: ignore[attr-defined]
    github.ActionsOrganizationVariable = _resource_class(recorder, "OrgVariable")  # type: ignore[attr-defined]
    github.RepositoryEnvironment = _resource_class(recorder, "Environment")  # type: ignore[attr-defined]
    github.RepositoryEnvironmentDeploymentPolicy = _resource_class(  # type: ignore[attr-defined]
        recorder, "BranchPolicy"
    )

    random = types.ModuleType("pulumi_random")
    random.RandomPassword = _resource_class(  # type: ignore[attr-defined]
        recorder, "RandomPassword", result="fake-ci-passphrase"
    )
    return {
        "pulumi": pulumi,
        "pulumi_cloudflare": cloudflare,
        "pulumi_github": github,
        "pulumi_random": random,
    }


def committed_copies() -> bool:
    """Return the switch of the copy jobs in the committed stack file."""
    document = yaml.safe_load((PROGRAM_DIR / "Pulumi.state.yaml").read_text("utf-8"))
    value = document["config"]["contabo-state-backend:copies"]
    assert isinstance(value, bool)
    return value


def _run_program(
    monkeypatch: pytest.MonkeyPatch,
    repository_id: str = "123456",
    *,
    dry_run: bool = False,
    group_names: tuple[str, ...] | None = None,
    scoped_groups: tuple[tuple[str, list[str]], ...] | None = None,
    zone_ids: dict[str, str] | None = None,
    copies: bool = False,
) -> Recorder:
    """Execute the program from its real path against the fake modules."""
    recorder = Recorder(
        config={
            "accountId": ACCOUNT,
            "repositoryId": repository_id,
            "zoneIds": ZONES if zone_ids is None else zone_ids,
            "copies": copies,
        },
        dry_run=dry_run,
    )
    if scoped_groups is not None:
        recorder.scoped_groups = scoped_groups
    if group_names is not None:
        recorder.group_names = group_names
    for name, module in _fake_modules(recorder).items():
        monkeypatch.setitem(sys.modules, name, module)
    runpy.run_path(str(PROGRAM_DIR / "__main__.py"))
    return recorder


# ------------------------------------------------------------- program checks


def _token(recorder: Recorder, name: str) -> dict[str, Any]:
    """Return the kwargs of the one AccountToken resource declared as ``name``."""
    (found,) = [
        kw for k, n, kw in recorder.resources if k == "AccountToken" and n == name
    ]
    return found


def _resources(key: str) -> str:
    """Return the JSON ``resources`` string of one resource key."""
    return json.dumps({key: "*"})


def _env_secrets(recorder: Recorder) -> dict[tuple[str, str], FakeOutput]:
    """Map (environment, secret name) to value for every environment secret."""
    return {
        (kw["environment"], kw["secret_name"]): kw["value"]
        for kw in recorder.of_kind("EnvSecret")
    }


def test_program_creates_an_eu_bucket_and_an_account_owned_scoped_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix 5/6: EU bucket; AccountToken(account_id) on object read/write only."""
    recorder = _run_program(monkeypatch)
    (bucket,) = recorder.of_kind("R2Bucket")
    assert bucket["jurisdiction"] == "eu"
    assert bucket["name"] == BUCKET
    assert bucket["opts"] == {"protect": True, "retain_on_delete": True}
    token = _token(recorder, STATE_TOKEN)
    assert token["account_id"] == ACCOUNT
    (policy,) = token["policies"]
    assert policy["effect"] == "allow"
    assert policy["permission_groups"] == [{"id": "id-0"}, {"id": "id-1"}]
    assert isinstance(policy["resources"], str)
    assert json.loads(policy["resources"]) == {
        f"com.cloudflare.edge.r2.bucket.{ACCOUNT}_eu_{BUCKET}": "*"
    }
    assert token["opts"]["protect"] is True


def test_program_scopes_org_secrets_to_the_integer_repository_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix 6: selected_repository_ids=[int(repository_id)] on every org value."""
    recorder = _run_program(monkeypatch)
    secrets = recorder.of_kind("OrgSecret")
    assert sorted(s["secret_name"] for s in secrets) == [
        "CLOUDFLARE_R2_READ_TOKEN",
        "PULUMI_CONFIG_PASSPHRASE",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
    ]
    (variable,) = recorder.of_kind("OrgVariable")
    for declared in [*secrets, variable]:
        assert declared["visibility"] == "selected"
        assert declared["selected_repository_ids"] == [123456]
    for secret in secrets:
        if secret["secret_name"] == "CLOUDFLARE_R2_READ_TOKEN":
            assert "plaintext_value" not in secret
            assert secret["value"].secret is True
        else:
            assert secret["plaintext_value"].secret is True
    assert variable["value"] == ACCOUNT
    assert recorder.warnings == []


def test_program_exports_the_derived_s3_credentials_as_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix 7: r2AccessKeyId/r2SecretAccessKey (and the CI passphrase) are secret."""
    exports = _run_program(monkeypatch).exports
    for name in ("r2AccessKeyId", "r2SecretAccessKey", "pulumiConfigPassphrase"):
        assert exports[name].secret is True, name
    assert exports["r2AccessKeyId"].value == f"{STATE_TOKEN}-id"
    assert exports["r2SecretAccessKey"].value == (
        hashlib.sha256(f"fake-value-{STATE_TOKEN}".encode()).hexdigest()
    )
    assert "tokenId" not in exports


def test_exports_are_unchanged_and_leak_no_new_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C6: the export set is the original six; no new token value appears."""
    exports = _run_program(monkeypatch).exports
    assert set(exports) == {
        "bucketName",
        "secretNames",
        "variableName",
        "r2AccessKeyId",
        "r2SecretAccessKey",
        "pulumiConfigPassphrase",
    }
    assert exports["secretNames"] == [
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "PULUMI_CONFIG_PASSPHRASE",
    ]
    text = repr(exports)
    for name in EXPECTED_TOKENS - {STATE_TOKEN}:
        assert f"fake-value-{name}" not in text
        assert f"{name}-id" not in text


def test_program_declares_exactly_the_nine_protected_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C1/FR-9: the account token set is exactly the nine expected names."""
    recorder = _run_program(monkeypatch)
    names = [n for k, n, _kw in recorder.resources if k == "AccountToken"]
    assert sorted(names) == sorted(EXPECTED_TOKENS)
    for name in names:
        token = _token(recorder, name)
        if name == STATE_TOKEN:
            assert token["name"] == f"{BUCKET}-r2"
            assert "depends_on" in token["opts"]
        else:
            assert token["name"] == name
            assert token["opts"] == {"protect": True}
        assert token["account_id"] == ACCOUNT
        assert token["opts"]["protect"] is True
        assert len(token["policies"]) == (
            2 if name in CLUSTERS_TOKENS | EDGE_TOKENS else 1
        )


def test_account_tokens_are_scoped_by_group_and_resource(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2/C3: account groups on the account key; item groups on default buckets."""
    recorder = _run_program(monkeypatch)
    account_key = f"com.cloudflare.api.account.{ACCOUNT}"
    expected = {
        "contabo-clusters-r2-read": ([{"id": "id-2"}], account_key),
        "contabo-clusters-r2-admin": ([{"id": "id-3"}], account_key),
        "k3s-etcd-main": (
            [{"id": "id-0"}, {"id": "id-1"}],
            f"com.cloudflare.edge.r2.bucket.{ACCOUNT}_default_backups-etcd",
        ),
        "k3s-etcd-rehearsal": (
            [{"id": "id-0"}, {"id": "id-1"}],
            f"com.cloudflare.edge.r2.bucket.{ACCOUNT}_default_backups-etcd-rehearsal",
        ),
    }
    for name, (groups, key) in expected.items():
        (policy,) = _token(recorder, name)["policies"]
        assert policy == {
            "effect": "allow",
            "permission_groups": groups,
            "resources": _resources(key),
        }


def test_bucket_tokens_each_cover_exactly_one_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-6/AC1: a bucket token names one bucket, so it cannot reach another.

    Cloudflare denies every bucket that is not a key in the policy
    ``resources``, so the deny of ``backups-pg*`` for the etcd tokens follows
    from the single resource. The main token holds only the main bucket and
    the rehearsal token only the rehearsal bucket.
    """
    recorder = _run_program(monkeypatch)
    bucket_prefix = "com.cloudflare.edge.r2.bucket."
    bucket_keys: dict[str, list[str]] = {}
    for kind, name, kwargs in recorder.resources:
        if kind != "AccountToken":
            continue
        for policy in kwargs["policies"]:
            keys = list(json.loads(policy["resources"]))
            if any(key.startswith(bucket_prefix) for key in keys):
                bucket_keys[name] = keys
    assert set(bucket_keys) >= {"k3s-etcd-main", "k3s-etcd-rehearsal"}
    for name, keys in bucket_keys.items():
        assert len(keys) == 1, name
    prefix = f"{bucket_prefix}{ACCOUNT}_default_"
    assert bucket_keys["k3s-etcd-main"] == [f"{prefix}backups-etcd"]
    assert bucket_keys["k3s-etcd-rehearsal"] == [f"{prefix}backups-etcd-rehearsal"]
    for name in ("k3s-etcd-main", "k3s-etcd-rehearsal"):
        assert "backups-pg" not in json.dumps(_token(recorder, name)["policies"])


def test_root_credentials_are_left_alone_and_listed_as_human_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S39.8: no root credential of Contabo or the org App is written; each is recorded.

    It compares names. The exact lists in the tests above and below catch any other
    secret that the program would write.
    """
    root = Path(__file__).resolve().parents[2]
    workflows = "".join(
        path.read_text(encoding="utf-8")
        for path in sorted((root / ".github" / "workflows").glob("*.yml"))
    )
    human = set(re.findall(r"secrets\.((?:CONTABO|VILNACRM)_[A-Z0-9_]+)", workflows))
    assert {"CONTABO_CLIENT_SECRET", "VILNACRM_APP_PRIVATE_KEY"} <= human
    recorder = _run_program(monkeypatch)
    written = {
        kw["secret_name"]
        for kind in ("OrgSecret", "EnvSecret")
        for kw in recorder.of_kind(kind)
    }
    assert written
    assert not written & human
    record = (root / "docs" / "m-web-record.md").read_text(encoding="utf-8")
    steps = "".join(line for line in record.splitlines() if line.startswith("| H"))
    for name in human:
        assert f"`{name}`" in steps or (
            name.startswith("CONTABO_") and "`CONTABO_*`" in steps
        )


def test_environment_secrets_table_and_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C4: exact environment-secret table, secret values and resource names."""
    recorder = _run_program(monkeypatch)
    secrets = _env_secrets(recorder)
    digest_of = lambda name: hashlib.sha256(f"fake-value-{name}".encode()).hexdigest()  # noqa: E731
    assert {k: v.value for k, v in secrets.items()} == {
        (
            "contabo-test",
            "CLOUDFLARE_R2_ADMIN_TOKEN",
        ): "fake-value-contabo-clusters-r2-admin",
        (
            "contabo-prod",
            "CLOUDFLARE_R2_ADMIN_TOKEN",
        ): "fake-value-contabo-clusters-r2-admin",
        (
            "contabo-test",
            "CLOUDFLARE_CLUSTERS_ADMIN_TOKEN",
        ): "fake-value-contabo-clusters-test-admin",
        (
            "contabo-prod",
            "CLOUDFLARE_CLUSTERS_ADMIN_TOKEN",
        ): "fake-value-contabo-clusters-prod-admin",
        ("contabo-prod", "K3S_ETCD_S3_ACCESS_KEY_ID"): "k3s-etcd-main-id",
        ("contabo-prod", "K3S_ETCD_S3_SECRET_ACCESS_KEY"): digest_of("k3s-etcd-main"),
        ("contabo-test", "K3S_ETCD_S3_ACCESS_KEY_ID"): "k3s-etcd-rehearsal-id",
        ("contabo-test", "K3S_ETCD_S3_SECRET_ACCESS_KEY"): digest_of(
            "k3s-etcd-rehearsal"
        ),
        (
            "contabo-test-drift",
            "CLOUDFLARE_EDGE_READ_TOKEN",
        ): "fake-value-contabo-clusters-test-edge-read",
        (
            "contabo-prod-drift",
            "CLOUDFLARE_EDGE_READ_TOKEN",
        ): "fake-value-contabo-clusters-prod-edge-read",
    }
    assert all(v.secret for v in secrets.values())
    names = [n for k, n, _kw in recorder.resources if k == "EnvSecret"]
    assert len(names) == len(set(names)) == 10
    assert "env-secret-contabo-prod-k3s-etcd-s3-access-key-id" in names
    assert "env-secret-contabo-test-drift-cloudflare-edge-read-token" in names
    for kw in recorder.of_kind("EnvSecret"):
        assert kw["repository"] == "bootstrap-infrastructure"
        if kw["environment"].endswith("-drift"):
            assert kw["opts"]["protect"] is True
            # The environment and its branch policy exist before the secret.
            assert len(kw["opts"]["depends_on"]) == 2
        else:
            assert kw["opts"] == {"protect": True}
        assert "plaintext_value" not in kw
    (org,) = [
        kw
        for kw in recorder.of_kind("OrgSecret")
        if kw["secret_name"] == "CLOUDFLARE_R2_READ_TOKEN"
    ]
    assert org["visibility"] == "selected"
    assert org["selected_repository_ids"] == [123456]
    assert org["value"].value == "fake-value-contabo-clusters-r2-read"


def test_clusters_admin_tokens_scope_account_and_only_their_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: R2/Tunnel/Access on the account, DNS Write on one zone only."""
    recorder = _run_program(monkeypatch)
    account_key = f"com.cloudflare.api.account.{ACCOUNT}"
    for key, zone in ZONES.items():
        token = _token(recorder, f"contabo-clusters-{key}-admin")
        account_policy, zone_policy = token["policies"]
        assert account_policy == {
            "effect": "allow",
            "permission_groups": sorted(
                [
                    {"id": "id-3"},
                    {"id": f"scoped-{TUNNEL_GROUP}"},
                    {"id": f"scoped-{ACCESS_GROUP}"},
                ],
                key=lambda group: group["id"],
            ),
            "resources": _resources(account_key),
        }
        assert zone_policy == {
            "effect": "allow",
            "permission_groups": [
                {"id": f"scoped-{name}"} for name in sorted(ZONE_GROUPS)
            ],
            "resources": _resources(f"com.cloudflare.api.account.zone.{zone}"),
        }
    assert recorder.warnings == []


def test_zone_policy_holds_only_the_three_zone_groups_on_its_own_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 691: no other group and no other resource key in a zone policy."""
    recorder = _run_program(monkeypatch)
    allowed = {f"scoped-{name}" for name in ZONE_GROUPS}
    for key, zone in ZONES.items():
        token = _token(recorder, f"contabo-clusters-{key}-admin")
        zone_policy = token["policies"][1]
        assert {g["id"] for g in zone_policy["permission_groups"]} == allowed
        assert json.loads(zone_policy["resources"]) == {
            f"com.cloudflare.api.account.zone.{zone}": "*"
        }


def test_read_token_carries_no_zone_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue 691: the read token used by previews is not widened."""
    recorder = _run_program(monkeypatch)
    token = _token(recorder, "contabo-clusters-r2-read")
    ids = {g["id"] for p in token["policies"] for g in p["permission_groups"]}
    assert not ids & {f"scoped-{name}" for name in ZONE_GROUPS}


def test_edge_read_tokens_hold_only_read_groups_on_their_account_and_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: Tunnel and Access Read on the account; zone reads on one zone."""
    recorder = _run_program(monkeypatch)
    account_key = f"com.cloudflare.api.account.{ACCOUNT}"
    for key, zone in ZONES.items():
        token = _token(recorder, f"contabo-clusters-{key}-edge-read")
        assert token["name"] == f"contabo-clusters-{key}-edge-read"
        assert token["opts"] == {"protect": True}
        account_policy, zone_policy = token["policies"]
        assert account_policy == {
            "effect": "allow",
            "permission_groups": [
                {"id": f"scoped-{name}"} for name in sorted(EDGE_ACCOUNT_GROUPS)
            ],
            "resources": _resources(account_key),
        }
        assert zone_policy == {
            "effect": "allow",
            "permission_groups": [
                {"id": f"scoped-{name}"} for name in sorted(EDGE_ZONE_GROUPS)
            ],
            "resources": _resources(f"com.cloudflare.api.account.zone.{zone}"),
        }


def test_edge_read_tokens_hold_no_write_and_no_r2_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: never Tunnel Write (it reads connector tokens), never R2."""
    recorder = _run_program(monkeypatch)
    write_ids = {f"scoped-{name}" for name in (TUNNEL_GROUP, ACCESS_GROUP)}
    write_ids |= {f"scoped-{name}" for name in ZONE_GROUPS}
    r2_ids = {"id-0", "id-1", "id-2", "id-3"}
    allowed = {f"scoped-{n}" for n in (*EDGE_ACCOUNT_GROUPS, *EDGE_ZONE_GROUPS)}
    for name in EDGE_TOKENS:
        ids = {
            group["id"]
            for policy in _token(recorder, name)["policies"]
            for group in policy["permission_groups"]
        }
        assert ids == allowed
        assert not ids & (write_ids | r2_ids)
        assert all(group.endswith(" Read") for group in EDGE_ACCOUNT_GROUPS)
    for name in EXPECTED_TOKENS - EDGE_TOKENS:
        ids = {
            group["id"]
            for policy in _token(recorder, name)["policies"]
            for group in policy["permission_groups"]
        }
        assert not ids & allowed, name


def test_drift_environments_admit_only_the_default_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: no reviewer, no admin bypass, one `main` branch policy each."""
    recorder = _run_program(monkeypatch)
    environments = recorder.of_kind("Environment")
    assert sorted(kw["environment"] for kw in environments) == [
        "contabo-prod-drift",
        "contabo-test-drift",
    ]
    for kw in environments:
        assert kw["repository"] == "bootstrap-infrastructure"
        assert kw["can_admins_bypass"] is False
        assert kw["deployment_branch_policy"] == {
            "protected_branches": False,
            "custom_branch_policies": True,
        }
        assert "reviewers" not in kw
        assert "wait_timer" not in kw
        assert kw["opts"] == {"protect": True}
    policies = recorder.of_kind("BranchPolicy")
    assert sorted(kw["environment"] for kw in policies) == [
        "contabo-prod-drift",
        "contabo-test-drift",
    ]
    for kw in policies:
        assert kw["repository"] == "bootstrap-infrastructure"
        assert kw["branch_pattern"] == "main"
        assert "tag_pattern" not in kw
        assert kw["opts"]["protect"] is True
        assert len(kw["opts"]["depends_on"]) == 1
    names = [n for k, n, _kw in recorder.resources if k == "BranchPolicy"]
    assert sorted(names) == [
        "env-contabo-prod-drift-branch-main",
        "env-contabo-test-drift-branch-main",
    ]


def test_edge_read_secret_lives_only_in_the_drift_environments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: the edge token is never an org secret or a contabo-<env> secret."""
    recorder = _run_program(monkeypatch)
    holders = sorted(
        kw["environment"]
        for kw in recorder.of_kind("EnvSecret")
        if kw["secret_name"] == "CLOUDFLARE_EDGE_READ_TOKEN"
    )
    assert holders == ["contabo-prod-drift", "contabo-test-drift"]
    assert "CLOUDFLARE_EDGE_READ_TOKEN" not in {
        kw["secret_name"] for kw in recorder.of_kind("OrgSecret")
    }
    drift_secrets = [
        kw
        for kw in recorder.of_kind("EnvSecret")
        if kw["environment"].endswith("-drift")
    ]
    assert {kw["secret_name"] for kw in drift_secrets} == {"CLOUDFLARE_EDGE_READ_TOKEN"}


def test_clusters_admin_token_omits_dns_policy_for_a_placeholder_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: a placeholder zone id drops only that token's DNS policy."""
    recorder = _run_program(
        monkeypatch,
        zone_ids={"test": "REPLACE_WITH_TEST_ZONE_ID", "prod": ZONES["prod"]},
    )
    assert len(_token(recorder, "contabo-clusters-test-admin")["policies"]) == 1
    assert len(_token(recorder, "contabo-clusters-prod-admin")["policies"]) == 2
    assert len(_token(recorder, "contabo-clusters-test-edge-read")["policies"]) == 1
    assert len(_token(recorder, "contabo-clusters-prod-edge-read")["policies"]) == 2
    admin, edge = recorder.warnings
    for warning, token in (
        (admin, "contabo-clusters-test-admin"),
        (edge, "contabo-clusters-test-edge-read"),
    ):
        assert "zoneIds.test" in warning
        assert token in warning
        assert "without its zone policy" in warning


@pytest.mark.parametrize(
    "bad",
    [
        (TUNNEL_GROUP, [ZONE_SCOPE]),
        (ACCESS_GROUP, []),
        (DNS_GROUP, [ACCOUNT_SCOPE]),
        ("Access: Apps and Policies Read", [ZONE_SCOPE]),
        ("DNS Read", [ACCOUNT_SCOPE]),
        (CACHE_GROUP, [ACCOUNT_SCOPE]),
        ("Cache Settings Read", []),
    ],
)
def test_scoped_group_with_the_wrong_scope_is_refused(
    monkeypatch: pytest.MonkeyPatch, bad: tuple[str, list[str]]
) -> None:
    """Issue 751: a group present only under another scope fails closed."""
    groups = tuple(g for g in SCOPED if g[0] != bad[0]) + (bad,)
    with pytest.raises(FakeRunError, match="with scope"):
        _run_program(monkeypatch, scoped_groups=groups)


@pytest.mark.parametrize("name", [CACHE_GROUP, "Cache Settings Read"])
def test_missing_cache_group_fails_in_the_program_not_at_up(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Issue 694: a name Cloudflare does not list stops the preview."""
    groups = tuple(g for g in SCOPED if g[0] != name)
    with pytest.raises(FakeRunError, match="with scope"):
        _run_program(monkeypatch, scoped_groups=groups)


def test_scoped_group_matching_twice_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: two groups with the same name and scope are ambiguous."""
    with pytest.raises(FakeRunError, match="found 2"):
        _run_program(monkeypatch, scoped_groups=(*SCOPED, (DNS_GROUP, [ZONE_SCOPE])))


def test_scoped_group_with_the_same_name_in_another_scope_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue 751: a same-named group of another scope does not make a duplicate."""
    recorder = _run_program(
        monkeypatch, scoped_groups=(*SCOPED, (DNS_GROUP, [ACCOUNT_SCOPE]))
    )
    assert len(recorder.of_kind("AccountToken")) == 9


def test_state_bucket_lifecycle_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """C7: exact lifecycle rules on the EU state bucket, protected and retained."""
    recorder = _run_program(monkeypatch)
    (lifecycle,) = recorder.of_kind("Lifecycle")
    assert lifecycle["account_id"] == ACCOUNT
    assert lifecycle["bucket_name"] == BUCKET
    assert lifecycle["jurisdiction"] == "eu"
    assert lifecycle["rules"] == [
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
    ]
    opts = lifecycle["opts"]
    assert opts["protect"] is True
    assert opts["retain_on_delete"] is True
    assert len(opts["depends_on"]) == 1


def test_program_raises_on_a_placeholder_repository_id_outside_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix 6: up (not a dry run) refuses a placeholder repositoryId."""
    with pytest.raises(FakeRunError, match="repositoryId is still REPLACE_WITH_"):
        _run_program(monkeypatch, "REPLACE_WITH_BOOTSTRAP_ID")


def test_program_previews_a_placeholder_repository_id_with_a_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix 6: a dry run tolerates the placeholder and selects no repository."""
    recorder = _run_program(monkeypatch, "REPLACE_WITH_BOOTSTRAP_ID", dry_run=True)
    assert len(recorder.warnings) == 1
    assert "up refuses" in recorder.warnings[0]
    for declared in [*recorder.of_kind("OrgSecret"), *recorder.of_kind("OrgVariable")]:
        assert declared["selected_repository_ids"] == []


_ALL_GROUPS = (READ_GROUP, WRITE_GROUP, ACCOUNT_READ_GROUP, ACCOUNT_WRITE_GROUP)


@pytest.mark.parametrize("missing", _ALL_GROUPS)
def test_program_refuses_a_missing_permission_group(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    """C5: a renamed/missing group fails closed instead of a weaker token."""
    present = tuple(name for name in _ALL_GROUPS if name != missing)
    with pytest.raises(FakeRunError, match="^expected exactly the permission groups"):
        _run_program(monkeypatch, group_names=(*present, "Zone Read"))


def test_program_refuses_a_duplicated_permission_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C5: a group matching twice is ambiguous and fails closed."""
    with pytest.raises(FakeRunError, match="^expected exactly the permission groups"):
        _run_program(monkeypatch, group_names=(*_ALL_GROUPS, ACCOUNT_READ_GROUP))


def test_stack_config_sets_the_github_owner_and_no_secret() -> None:
    """Fix 6: github:owner is VilnaCRM-Org; the committed config holds no secret."""
    document = yaml.safe_load(
        (PROGRAM_DIR / "Pulumi.state.yaml").read_text(encoding="utf-8")
    )
    config = document["config"]
    assert config["github:owner"] == "VilnaCRM-Org"
    assert config["contabo-state-backend:accountId"] == ACCOUNT
    assert set(config["contabo-state-backend:zoneIds"]) == {"test", "prod"}
    zone_ids = config.pop("contabo-state-backend:zoneIds")
    assert config.pop("contabo-state-backend:copies") is committed_copies()
    assert all(isinstance(value, str) for value in config.values())
    # Placeholder until owner step 2 commits the real (non-secret) zone ids.
    assert all(
        str(value).startswith("REPLACE_WITH_") or re.fullmatch(r"[0-9a-f]{32}", value)
        for value in zone_ids.values()
    )


def _zone_id(path: Path, key: str, nested: str) -> str:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    return str(config[key][nested])


@pytest.mark.parametrize(
    ("environment", "stack_file"), [("test", "rehearsal"), ("prod", "main")]
)
def test_committed_zone_ids_match_the_clusters_zone(
    environment: str, stack_file: str
) -> None:
    """Issue 691: the token's zone id and the clusters zone id are one value."""
    backend = _zone_id(
        PROGRAM_DIR / "Pulumi.state.yaml",
        "contabo-state-backend:zoneIds",
        environment,
    )
    clusters = _zone_id(
        _REPO_ROOT / "pulumi" / "clusters" / f"Pulumi.{stack_file}.yaml",
        "contabo-clusters:zeroTrust",
        "zoneId",
    )
    both_placeholders = all(v.startswith("REPLACE_WITH_") for v in (backend, clusters))
    assert backend == clusters or both_placeholders


def test_requirements_pin_an_exact_pulumi_cloudflare_6x_release() -> None:
    """Fix 6: an exact 6.x pin, verified on PyPI together with pulumi 3.223.0."""
    text = (PROGRAM_DIR / "requirements.txt").read_text(encoding="utf-8")
    pins = dict(
        line.split("==", 1)
        for line in text.splitlines()
        if line and not line.startswith("#")
    )
    major, _minor, _patch = pins["pulumi-cloudflare"].split(".")
    assert major == "6"
    assert pins["pulumi"] == "3.223.0"


def test_the_copy_jobs_get_one_token_for_each_bucket_behind_the_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issues 696 and 766: the switch only adds, and it only adds."""
    names = {(kind, name) for kind, name, _kw in _run_program(monkeypatch).resources}
    recorder = _run_program(monkeypatch, copies=True)
    added = [r for r in recorder.resources if (r[0], r[1]) not in names]
    assert len(added) == len(recorder.resources) - len(names) == 13
    assert all(kw["opts"]["protect"] is True for _kind, _name, kw in added)
    for name, bucket, groups in (
        ("backup-copy-etcd-read", "backups-etcd", ["id-0"]),
        ("backup-copy-locked", "backups-copy-locked", ["id-0", "id-1"]),
        ("state-copy", "pulumi-state-backup", ["id-0", "id-1"]),
    ):
        (policy,) = _token(recorder, name)["policies"]
        assert policy["permission_groups"] == [{"id": group} for group in groups]
        assert policy["resources"] == _resources(
            f"com.cloudflare.edge.r2.bucket.{ACCOUNT}_default_{bucket}"
        )
    secrets = {
        key: value.value
        for key, value in _env_secrets(recorder).items()
        if key[0] in ("backup-copy", "state-copy") and value.secret
    }
    assert secrets == {
        (environment, f"{role}_{suffix}"): value
        for environment, role, name in (
            ("backup-copy", "SOURCE", "backup-copy-etcd-read"),
            ("backup-copy", "COPY", "backup-copy-locked"),
            ("state-copy", "CUSTODY", "state-copy"),
        )
        for suffix, value in (
            ("ACCESS_KEY_ID", f"{name}-id"),
            (
                "SECRET_ACCESS_KEY",
                hashlib.sha256(f"fake-value-{name}".encode()).hexdigest(),
            ),
        )
    }
    branches = {
        kw["environment"]: kw["branch_pattern"]
        for kw in recorder.of_kind("BranchPolicy")
    }
    assert branches["backup-copy"] == branches["state-copy"] == "main"
