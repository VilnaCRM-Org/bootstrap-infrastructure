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
FAKE_TOKEN_VALUE = "fake-token-value"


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

    config: dict[str, str]
    dry_run: bool
    resources: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    exports: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    group_names: tuple[str, ...] = (READ_GROUP, WRITE_GROUP, "Zone Read")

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
            setattr(self, key, FakeOutput(value))

    return type(kind, (), {"__init__": __init__})


def _fake_modules(recorder: Recorder) -> dict[str, types.ModuleType]:
    """Build the fake pulumi, cloudflare, github and random modules."""
    pulumi = types.ModuleType("pulumi")

    class Config:
        def require(self, key: str) -> str:
            return recorder.config[key]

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
        recorder, "AccountToken", id="fake-token-id", value=FAKE_TOKEN_VALUE
    )

    def groups(**kwargs: Any) -> Any:
        assert kwargs == {"account_id": ACCOUNT}
        results = [
            types.SimpleNamespace(id=f"id-{index}", name=name)
            for index, name in enumerate(recorder.group_names)
        ]
        return types.SimpleNamespace(results=results)

    cloudflare.get_account_api_token_permission_groups_list = groups  # type: ignore[attr-defined]

    github = types.ModuleType("pulumi_github")
    github.ActionsOrganizationSecret = _resource_class(recorder, "OrgSecret")  # type: ignore[attr-defined]
    github.ActionsOrganizationVariable = _resource_class(recorder, "OrgVariable")  # type: ignore[attr-defined]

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


def _run_program(
    monkeypatch: pytest.MonkeyPatch,
    repository_id: str = "123456",
    *,
    dry_run: bool = False,
    group_names: tuple[str, ...] | None = None,
) -> Recorder:
    """Execute the program from its real path against the fake modules."""
    recorder = Recorder(
        config={"accountId": ACCOUNT, "repositoryId": repository_id},
        dry_run=dry_run,
    )
    if group_names is not None:
        recorder.group_names = group_names
    for name, module in _fake_modules(recorder).items():
        monkeypatch.setitem(sys.modules, name, module)
    runpy.run_path(str(PROGRAM_DIR / "__main__.py"))
    return recorder


# ------------------------------------------------------------- program checks


def test_program_creates_an_eu_bucket_and_an_account_owned_scoped_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix 5/6: EU bucket; AccountToken(account_id) on object read/write only."""
    recorder = _run_program(monkeypatch)
    (bucket,) = recorder.of_kind("R2Bucket")
    assert bucket["jurisdiction"] == "eu"
    assert bucket["name"] == BUCKET
    assert bucket["opts"] == {"protect": True, "retain_on_delete": True}
    (token,) = recorder.of_kind("AccountToken")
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
        "PULUMI_CONFIG_PASSPHRASE",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
    ]
    (variable,) = recorder.of_kind("OrgVariable")
    for declared in [*secrets, variable]:
        assert declared["visibility"] == "selected"
        assert declared["selected_repository_ids"] == [123456]
    for secret in secrets:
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
    assert exports["r2AccessKeyId"].value == "fake-token-id"
    assert exports["r2SecretAccessKey"].value == (
        hashlib.sha256(FAKE_TOKEN_VALUE.encode()).hexdigest()
    )
    assert "tokenId" not in exports
    assert FAKE_TOKEN_VALUE not in repr(
        {k: v for k, v in exports.items() if k != "r2SecretAccessKey"}
    )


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


def test_program_refuses_unexpected_permission_groups(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A renamed R2 permission group fails closed instead of a weaker token."""
    with pytest.raises(FakeRunError, match="expected exactly the permission groups"):
        _run_program(monkeypatch, group_names=(READ_GROUP, "Zone Read"))


def test_stack_config_sets_the_github_owner_and_no_secret() -> None:
    """Fix 6: github:owner is VilnaCRM-Org; the committed config holds no secret."""
    document = yaml.safe_load(
        (PROGRAM_DIR / "Pulumi.state.yaml").read_text(encoding="utf-8")
    )
    config = document["config"]
    assert config["github:owner"] == "VilnaCRM-Org"
    assert config["contabo-state-backend:accountId"] == ACCOUNT
    assert all(isinstance(value, str) for value in config.values())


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
