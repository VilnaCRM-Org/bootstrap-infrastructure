"""Unit tests for the cluster secrets helper (issues 385 and 390).

Every ``gh`` call is a fake and every passphrase prompt is injected; nothing
touches GitHub. Keys are generated in memory by the code under test.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _cluster_secrets_contract as ct  # noqa: E402
import _cluster_secrets_errors as es  # noqa: E402
import _cluster_secrets_github as gs  # noqa: E402
import _cluster_secrets_keys as ks  # noqa: E402
import _cluster_secrets_store as st  # noqa: E402
import cluster_secrets as cs  # noqa: E402

REPO = cs.DEFAULT_REPO
PASSPHRASE = "fake-escrow-passphrase-0001"
# What #794 reads, taken from the reinstall helper itself, plus what the
# bootstrap project (#798) writes into each environment.
import contabo_reinstall as cr  # noqa: E402

BOOTSTRAP_798_ENV = {"CLOUDFLARE_R2_ADMIN_TOKEN", "CLOUDFLARE_CLUSTERS_ADMIN_TOKEN"}
ORG_NAMES = {
    "CONTABO_CLIENT_ID",
    "CONTABO_CLIENT_SECRET",
    "CONTABO_API_USER",
    "CONTABO_API_PASSWORD",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "PULUMI_CONFIG_PASSPHRASE",
    "CLOUDFLARE_R2_READ_TOKEN",
}
TEST_WG = "CONTABO_WG_PRIVATE_KEY_REHEARSAL_1"
PROD_WG = [f"CONTABO_WG_PRIVATE_KEY_MAIN_{i}" for i in (1, 2, 3)]
BOOTSTRAP_794 = {*cr.COMMON_ENV, *cr.INIT_ENV}
ENV_794 = BOOTSTRAP_794 | BOOTSTRAP_798_ENV
RULES = [
    {
        "type": "required_reviewers",
        "reviewers": [
            {"type": "User", "reviewer": {"login": "Kravalg"}},
            {"type": "User", "reviewer": {"login": "dmytrocraft"}},
        ],
    }
]
PROTECTED = {"protection_rules": RULES}


@pytest.fixture(autouse=True)
def small_rsa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use small keys and few KDF rounds for speed; tests check the shipped values."""
    monkeypatch.setattr(ks, "RSA_BITS", 2048)
    monkeypatch.setattr(ks, "KDF_ROUNDS", 1000)


class FakeGh:
    """Fake ``subprocess.run`` for ``gh``; records argv and stdin of each call."""

    def __init__(self) -> None:
        """Start with empty GitHub state."""
        self.env_secrets: dict[str, set[str]] = {
            "contabo-test": set(),
            "contabo-prod": set(),
        }
        self.repo_secrets: set[str] = set()
        self.org_secrets: set[str] = set()
        self.meta: dict[str, dict[str, Any]] = {
            "contabo-test": PROTECTED,
            "contabo-prod": PROTECTED,
        }
        self.calls: list[list[str]] = []
        self.sets: list[tuple[str, str, str]] = []
        self.fail_set_at: int | None = None
        self.fail_api = False
        self.raw_api: str | None = None
        self.before_set: Any = None

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        """Answer one gh call."""
        assert kwargs["shell"] is False and kwargs["check"] is False
        self.calls.append(list(argv))
        if argv[:3] == ["gh", "secret", "set"]:
            return self._set(argv, kwargs["input"])
        assert argv[:2] == ["gh", "api"] and kwargs["input"] is None
        if self.fail_api:
            return _done(4, "", "boom")
        return _done(0, self._api(argv))

    def _set(self, argv: list[str], value: str) -> Any:
        if self.before_set is not None:
            self.before_set()
        if self.fail_set_at is not None and len(self.sets) == self.fail_set_at:
            return _done(1, "", "denied")
        env = argv[argv.index("--env") + 1]
        assert argv[argv.index("--repo") + 1] == REPO
        self.sets.append((env, argv[3], value))
        self.env_secrets[env].add(argv[3])
        return _done(0)

    def _api(self, argv: list[str]) -> str:
        path = argv[2]
        if self.raw_api is not None:
            return self.raw_api
        if path.endswith("/actions/secrets"):
            return "\n".join(sorted(self.repo_secrets))
        if path.endswith("/actions/organization-secrets"):
            return "\n".join(sorted(self.org_secrets))
        env = path.split("/environments/")[1].split("/")[0]
        if path.endswith("/secrets"):
            return "\n".join(sorted(self.env_secrets[env]))
        return json.dumps(self.meta[env])


def _done(code: int, out: str = "", err: str = "") -> Any:
    return subprocess.CompletedProcess([], code, out, err)


@pytest.fixture
def gh() -> FakeGh:
    """A fresh fake GitHub."""
    return FakeGh()


@pytest.fixture
def clusters(tmp_path: Path) -> Path:
    """A clusters dir with the real contract and minimal stack files."""
    directory = tmp_path / "clusters"
    directory.mkdir()
    shutil.copy(ct.CLUSTERS_DIR / ct.CONTRACT_NAME, directory / ct.CONTRACT_NAME)
    for stack, nodes in (
        ("main", ["main-1", "main-2", "main-3"]),
        ("rehearsal", ["rehearsal-1"]),
    ):
        config = {ct.NODES_KEY: [{"name": n, "importId": "1"} for n in nodes]}
        text = yaml.safe_dump({"config": config})
        (directory / f"Pulumi.{stack}.yaml").write_text(text, encoding="utf-8")
    return directory


@pytest.fixture
def escrow(tmp_path: Path) -> Path:
    """An escrow directory outside the repository."""
    directory = tmp_path / "escrow"
    directory.mkdir()
    directory.chmod(0o700)
    return directory


def run(
    argv: list[str],
    gh: FakeGh,
    clusters: Path,
    answers: list[str] | None = None,
) -> int:
    """Run main with fakes; ``answers`` feeds the passphrase prompts."""
    queue = list(answers if answers is not None else [PASSPHRASE, PASSPHRASE])
    return cs.main(
        argv, runner=gh, prompt=lambda _: queue.pop(0), clusters_dir=clusters
    )


def generate(
    gh: FakeGh, clusters: Path, escrow: Path, env: str = "test", *extra: str
) -> int:
    """Run ``generate`` for one environment."""
    argv = ["generate", "--environment", env, "--escrow-dir", str(escrow), *extra]
    return run(argv, gh, clusters)


def write_stack_fingerprint(clusters: Path, stack: str, value: object) -> None:
    """Commit a sealing fingerprint into a stack file of the fixture."""
    path = clusters / f"Pulumi.{stack}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["config"][ct.FINGERPRINT_KEY] = value
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def make_pair(escrow: Path, env: str = "test") -> tuple[Path, str]:
    """Write one escrow bundle directly; return its path and fingerprint."""
    key, cert = ks.new_sealing()
    digest = ks.fingerprint(cert)
    path = ks.escrow_path(escrow, env, digest)
    ks.write_escrow(path, env, key, cert, PASSPHRASE)
    return path, digest


# ------------------------------------------------------------ AC-1 contract


def test_contract_equals_the_names_794_reads_and_the_organization_names() -> None:
    """AC-1: environment names are exactly what #794 reads; org names are listed."""
    contract = ct.load_contract()
    assert all(n.startswith(cr.WG_ENV_PREFIX) for n in [TEST_WG, *PROD_WG])
    assert ct.bootstrap_names(contract) == ENV_794 | {TEST_WG, *PROD_WG}
    assert ct.env_names(contract, "test") == ENV_794 | {TEST_WG}
    assert ct.env_names(contract, "prod") == ENV_794 | set(PROD_WG)
    org = {r["name"] for r in contract["secrets"] if r["scope"] == "organization"}
    assert org == ORG_NAMES
    for row in contract["secrets"]:
        assert {"consumer", "rotation"} <= set(row)
        assert (row["scope"] == "organization") == (row["environments"] == [])
        if row["scope"] == "organization":
            assert row["source"] == "state-backend"
        if row["source"] == "state-backend" and row["scope"] == "environment":
            assert row["name"].startswith(
                ("K3S_ETCD_S3_", "CLOUDFLARE_R2_ADMIN", "CLOUDFLARE_CLUSTERS_ADMIN")
            )


def test_contract_wireguard_names_follow_the_real_stack_files() -> None:
    """Each stack's node names map to the WireGuard names of its environment."""
    contract = ct.load_contract()
    for env, expected in (("prod", PROD_WG), ("test", [TEST_WG])):
        config = ct.stack_config(ct.CLUSTERS_DIR, contract, env)
        assert [ct.wg_name(n) for n in ct.node_names(config)] == expected
    assert contract["environments"]["test"]["github_environment"] == "contabo-test"
    assert contract["environments"]["prod"]["stack_file"] == "Pulumi.main.yaml"


def test_contract_rejects_an_invalid_row(clusters: Path) -> None:
    """A row with an unknown source is refused with exit code 2."""
    path = clusters / ct.CONTRACT_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data["secrets"][0]["source"] = "pasted"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(es.UsageError, match="invalid scope/source"):
        ct.load_contract(clusters)


def test_stack_fingerprint_treats_placeholders_as_not_committed() -> None:
    """Missing, placeholder and non-string values are all 'not committed'."""
    assert ct.stack_fingerprint({}) is None
    assert ct.FINGERPRINT_KEY == "contabo-clusters:sealingCertSha256"
    assert ct.stack_fingerprint({ct.FINGERPRINT_KEY: "REPLACE_WITH_X"}) is None
    assert ct.stack_fingerprint({ct.FINGERPRINT_KEY: 7}) is None
    assert ct.stack_fingerprint({ct.FINGERPRINT_KEY: "ab"}) == "ab"


# ------------------------------------------------------------- generate


def _env_files(escrow: Path) -> list[Path]:
    return sorted(escrow.iterdir())


def test_generate_stores_values_on_stdin_only_and_prints_public_data(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC-2, AC-3 and the sentinel: no private value leaves stdin or the escrow."""
    seen: dict[str, bool] = {}
    gh.before_set = lambda: seen.setdefault(
        "escrow_first", len(_env_files(escrow)) == 1
    )
    assert generate(gh, clusters, escrow) == 0
    out = capsys.readouterr()
    assert seen == {"escrow_first": True}
    names = [name for _, name, _ in gh.sets]
    assert names == ["K3S_CLUSTER_TOKEN", TEST_WG, cs.SEALING_KEY, cs.SEALING_CERT]
    assert {env for env, _, _ in gh.sets} == {"contabo-test"}
    values = {name: value for _, name, value in gh.sets}
    assert len(values["K3S_CLUSTER_TOKEN"]) == 64
    for value in values.values():
        assert all(value not in part for call in gh.calls for part in call)
        assert value not in out.out and value not in out.err
    private = base64.b64decode(values[TEST_WG], validate=True)
    assert len(private) == 32
    public = serialization.Encoding.Raw, serialization.PublicFormat.Raw
    from cryptography.hazmat.primitives.asymmetric import x25519

    expected = x25519.X25519PrivateKey.from_private_bytes(private).public_key()
    expected_b64 = base64.b64encode(expected.public_bytes(*public)).decode()
    assert f"      wireguardPublicKey: {expected_b64}" in out.out
    assert base64.b64decode(expected_b64, validate=True) and len(expected_b64) == 44
    cert = x509.load_pem_x509_certificate(values[cs.SEALING_CERT].encode())
    digest = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    assert f"{ct.FINGERPRINT_KEY}: {digest}" in out.out
    assert values[cs.SEALING_KEY].startswith("-----BEGIN PRIVATE KEY-----")
    assert "name: rehearsal-1" in out.out and "Set in contabo-test:" in out.out


def test_generate_prod_uses_every_node_of_the_main_stack(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """Prod gets MAIN_1..3 keys and never the rehearsal key."""
    assert generate(gh, clusters, escrow, "prod") == 0
    names = {name for _, name, _ in gh.sets}
    assert set(PROD_WG) <= names and TEST_WG not in names
    assert {env for env, _, _ in gh.sets} == {"contabo-prod"}
    values = [value for _, name, value in gh.sets if name in PROD_WG]
    assert len(set(values)) == 3


def test_escrow_is_one_encrypted_private_bundle_matching_the_secrets(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """AC-6: one PKCS#12 file, mode 0600, holding the stored key and certificate."""
    assert generate(gh, clusters, escrow) == 0
    (bundle,) = escrow.iterdir()
    assert bundle.name.startswith("sealing-test-") and bundle.suffix == ".p12"
    assert stat.S_IMODE(bundle.stat().st_mode) == 0o600
    sealing = {name: value for _, name, value in gh.sets}
    assert b"PRIVATE KEY" not in bundle.read_bytes()
    key, cert, extra = pkcs12.load_key_and_certificates(
        bundle.read_bytes(), PASSPHRASE.encode()
    )
    assert extra == [] and key is not None and cert is not None
    stored = x509.load_pem_x509_certificate(sealing[cs.SEALING_CERT].encode())
    assert cert == stored and bundle.name.endswith(f"{ks.fingerprint(stored)[:16]}.p12")
    assert ks.key_pem(key) == sealing[cs.SEALING_KEY]
    assert ks.open_escrow(bundle, PASSPHRASE) == ks.fingerprint(stored)
    with pytest.raises(es.ClusterSecretsError, match="wrong passphrase"):
        ks.open_escrow(bundle, "another-passphrase-0002")


class _BuilderSpy:
    """Record the calls made on the PKCS#12 encryption builder."""

    def __init__(self, inner: Any, calls: list[tuple[str, Any]]) -> None:
        self.inner, self.calls = inner, calls

    def __getattr__(self, name: str) -> Any:
        method = getattr(self.inner, name)

        def call(*args: Any) -> Any:
            self.calls.append((name, args))
            result = method(*args)
            return _BuilderSpy(result, self.calls) if name != "build" else result

        return call


def test_escrow_bundle_uses_the_strong_pbes2_kdf_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """S1: PBKDF2 rounds >= 600000, PBES2 SHA-256/AES-256, SHA-256 MAC; it loads."""
    monkeypatch.undo()
    assert ks.KDF_ROUNDS >= 600000
    calls: list[tuple[str, Any]] = []
    real = serialization.PrivateFormat.PKCS12.encryption_builder

    def spy(_member: Any) -> Any:
        return _BuilderSpy(real(), calls)

    monkeypatch.setattr(serialization.PrivateFormat, "encryption_builder", spy)
    key, cert = ks.new_sealing()
    path = tmp_path / "bundle.p12"
    ks.write_escrow(path, "test", key, cert, PASSPHRASE)
    assert dict(calls)["kdf_rounds"] == (ks.KDF_ROUNDS,)
    assert dict(calls)["key_cert_algorithm"] == (pkcs12.PBES.PBESv2SHA256AndAES256CBC,)
    assert isinstance(dict(calls)["hmac_hash"][0], hashes.SHA256)
    loaded_key, loaded_cert, _ = pkcs12.load_key_and_certificates(
        path.read_bytes(), PASSPHRASE.encode()
    )
    assert loaded_cert == cert and loaded_key is not None
    assert loaded_key.private_numbers() == key.private_numbers()


def test_generate_refuses_existing_names_without_rotate(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-4: nothing is written or set when a name already exists."""
    gh.env_secrets["contabo-test"] = {"K3S_CLUSTER_TOKEN"}
    assert generate(gh, clusters, escrow) == 2
    assert "K3S_CLUSTER_TOKEN" in capsys.readouterr().err
    assert gh.sets == [] and _env_files(escrow) == []


def test_rotate_replaces_only_the_named_item(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """Rotating the token leaves the other existing items untouched."""
    gh.env_secrets["contabo-test"] = {
        "K3S_CLUSTER_TOKEN",
        TEST_WG,
        cs.SEALING_KEY,
        cs.SEALING_CERT,
    }
    assert generate(gh, clusters, escrow, "test", "--rotate", "K3S_CLUSTER_TOKEN") == 0
    assert [name for _, name, _ in gh.sets] == ["K3S_CLUSTER_TOKEN"]
    assert _env_files(escrow) == []


def test_rotate_sealing_writes_new_escrow_and_sets_the_pair(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """The pseudo-item replaces both sealing names, key then certificate."""
    gh.env_secrets["contabo-test"] = {cs.SEALING_KEY, cs.SEALING_CERT}
    assert generate(gh, clusters, escrow, "test", "--rotate", "sealing") == 0
    names = [name for _, name, _ in gh.sets]
    assert names[-2:] == [cs.SEALING_KEY, cs.SEALING_CERT]
    assert len(_env_files(escrow)) == 1


@pytest.mark.parametrize("half", [cs.SEALING_KEY, cs.SEALING_CERT])
def test_rotate_refuses_one_sealing_name_alone(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    half: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Either sealing name alone is refused with a hint."""
    gh.env_secrets["contabo-test"] = {cs.SEALING_KEY, cs.SEALING_CERT}
    assert generate(gh, clusters, escrow, "test", "--rotate", half) == 2
    assert "--rotate sealing" in capsys.readouterr().err
    assert gh.sets == []


@pytest.mark.parametrize("half", [cs.SEALING_KEY, cs.SEALING_CERT])
@pytest.mark.parametrize("extra", [[], ["--rotate", "K3S_CLUSTER_TOKEN"]])
def test_generate_refuses_a_partly_present_item_that_is_not_rotated(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    half: str,
    extra: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """C2: half a sealing pair is refused with or without other rotate tokens."""
    gh.env_secrets["contabo-test"] = {half}
    assert generate(gh, clusters, escrow, "test", *extra) == 2
    err = capsys.readouterr().err
    assert "sealing is only partly set" in err and "rerun with --rotate sealing" in err
    assert half in err and gh.sets == [] and _env_files(escrow) == []


def test_generate_repairs_a_partly_present_item_when_it_is_rotated(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """C2: rotating the partial item replaces the pair and fills missing items."""
    gh.env_secrets["contabo-test"] = {cs.SEALING_KEY}
    assert generate(gh, clusters, escrow, "test", "--rotate", "sealing") == 0
    assert [n for _, n, _ in gh.sets][-2:] == [cs.SEALING_KEY, cs.SEALING_CERT]


def test_argocd_refuses_a_partly_present_item(
    gh: FakeGh, clusters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """C2: the Argo CD triple follows the same rule."""
    gh.env_secrets["contabo-test"] = {"ARGOCD_GITHUB_APP_ID"}
    assert argocd(gh, clusters, app_key_file(tmp_path)) == 2
    err = capsys.readouterr().err
    assert "argocd is only partly set" in err and "rerun with --rotate argocd" in err
    assert gh.sets == []


def test_rotate_refuses_an_unknown_item(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """A name outside the command's items is a usage error."""
    assert generate(gh, clusters, escrow, "test", "--rotate", "NOPE") == 2


@pytest.mark.parametrize("position", range(4))
def test_set_failure_reports_names_and_stale_escrow(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    capsys: pytest.CaptureFixture[str],
    position: int,
) -> None:
    """A failure at any set keeps escrow-first order and lists names and paths."""
    seen: dict[str, bool] = {}
    gh.before_set = lambda: seen.setdefault(
        "escrow_first", len(_env_files(escrow)) == 1
    )
    gh.fail_set_at = position
    assert generate(gh, clusters, escrow) == 1
    err = capsys.readouterr().err
    order = ["K3S_CLUSTER_TOKEN", TEST_WG, cs.SEALING_KEY, cs.SEALING_CERT]
    assert seen == {"escrow_first": True}
    assert f"set: {', '.join(order[:position]) or 'none'};" in err
    assert f"not set: {', '.join(order[position:])};" in err
    assert "sealing-test-" in err and "KEY" not in err.replace("_KEY_", "")
    if position == 3:
        assert "INCONSISTENT" in err and "contabo-test" in err
        assert "ROTATE=sealing" in err and "STALE" not in err
    else:
        assert "STALE" in err and "INCONSISTENT" not in err
    assert "denied" not in err and "boom" not in err
    labels = [order[0], order[1], "sealing"]
    expected = (
        f"rerun with --rotate {' '.join(labels)}" if position else "nothing was set"
    )
    assert expected in err
    assert "--rotate K3S_SEALING" not in err
    for _, _, value in gh.sets:
        assert value not in err


def test_rerun_advice_names_item_labels_not_pair_members() -> None:
    """C1: set names map to item labels, once each, in storage order."""
    labels = {"A": "a", "P1": "pair", "P2": "pair"}
    advice = st.rerun_advice(["A", "P1", "P2", "OTHER"], [], labels)
    assert advice == "rerun with --rotate a pair OTHER"
    # Pending labels stay in the advice, so a requested rotation is not lost.
    assert st.rerun_advice(["A"], ["P1", "P2"], labels) == "rerun with --rotate a pair"
    nothing = "nothing was set; rerun the same command"
    assert st.rerun_advice([], ["A"], labels) == nothing
    report = st.failure_report(["P1"], ["P2"], [], "e", labels)
    assert report.endswith("rerun with --rotate pair")


def test_failure_report_distinguishes_valid_inconsistent_and_stale_escrow(
    tmp_path: Path,
) -> None:
    """Both, one (either) or no sealing name set; with no escrow there is no line."""
    path = tmp_path / "k"
    both = st.failure_report([cs.SEALING_KEY, cs.SEALING_CERT], ["X"], [path], "e")
    assert f"escrow files valid: {path}" in both
    for half in (cs.SEALING_KEY, cs.SEALING_CERT):
        one = st.failure_report([half], ["X"], [path], "contabo-test")
        assert "match the NEW key" in one and "INCONSISTENT" in one
        assert "stored sealing pair in contabo-test" in one and "STALE" not in one
    assert "STALE" in st.failure_report(["T"], ["X"], [path], "e")
    assert "escrow" not in st.failure_report([], ["X"], [])


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ([PASSPHRASE, "different-passphrase-1"], "differ"),
        (["short", "short"], "at least"),
    ],
)
def test_passphrase_must_match_and_be_long_enough(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    answers: list[str],
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bad passphrase stops before any key exists or any secret is set."""
    argv = ["generate", "--environment", "test", "--escrow-dir", str(escrow)]
    assert run(argv, gh, clusters, answers) == 2
    assert message in capsys.readouterr().err
    assert gh.sets == [] and _env_files(escrow) == []


def test_escrow_dir_must_exist_be_a_directory_and_sit_outside_the_repo(
    tmp_path: Path,
) -> None:
    """Resolution is strict; the repository root and its children are refused."""
    with pytest.raises(es.UsageError, match="does not exist"):
        ks.escrow_dir(str(tmp_path / "missing"))
    plain = tmp_path / "file"
    plain.write_text("x", encoding="utf-8")
    with pytest.raises(es.UsageError, match="not a directory"):
        ks.escrow_dir(str(plain))
    with pytest.raises(es.UsageError, match="outside the repository"):
        ks.escrow_dir(str(ks.REPO_ROOT))
    with pytest.raises(es.UsageError, match="outside the repository"):
        ks.escrow_dir(str(ks.REPO_ROOT / "docs"))
    link = tmp_path / "link"
    link.symlink_to(ks.REPO_ROOT / "docs")
    with pytest.raises(es.UsageError, match="outside the repository"):
        ks.escrow_dir(str(link))
    assert ks.escrow_dir(str(tmp_path)) == tmp_path.resolve()


def test_escrow_dir_refuses_any_git_work_tree(tmp_path: Path) -> None:
    """S5: a .git entry in the directory or any parent is refused, no subprocess."""
    work = tmp_path / "work"
    (work / ".git").mkdir(parents=True)
    nested = work / "a" / "b"
    nested.mkdir(parents=True)
    for path in (work, nested):
        with pytest.raises(es.UsageError, match="git work tree"):
            ks.escrow_dir(str(path))
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: x", encoding="utf-8")
    with pytest.raises(es.UsageError, match="git work tree"):
        ks.escrow_dir(str(tmp_path / "wt"))


def test_escrow_dir_must_be_owned_and_not_group_or_world_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S5: a foreign owner or a g+w / o+w mode is refused."""
    directory = tmp_path / "d"
    directory.mkdir()
    directory.chmod(0o700)
    assert ks.escrow_dir(str(directory)) == directory.resolve()
    for mode in (0o770, 0o702):
        directory.chmod(mode)
        with pytest.raises(es.UsageError, match="writable"):
            ks.escrow_dir(str(directory))
    directory.chmod(0o755)
    assert ks.escrow_dir(str(directory)) == directory.resolve()
    monkeypatch.setattr(os, "getuid", lambda: os.stat(directory).st_uid + 1)
    with pytest.raises(es.UsageError, match="owned by the current user"):
        ks.escrow_dir(str(directory))


def test_escrow_is_never_overwritten(
    gh: FakeGh, clusters: Path, escrow: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing escrow file stops the run before any secret is set."""
    fixed = escrow / "k.p12"
    monkeypatch.setattr(cs, "escrow_path", lambda *_: fixed)
    fixed.write_text("keep", encoding="utf-8")
    assert generate(gh, clusters, escrow) == 1
    assert fixed.read_text(encoding="utf-8") == "keep"
    assert gh.sets == []


def test_escrow_copy_that_does_not_match_is_refused(
    gh: FakeGh, clusters: Path, escrow: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The re-read comparison fails closed before any set."""
    monkeypatch.setattr(ks, "open_escrow", lambda *_: "0" * 64)
    assert generate(gh, clusters, escrow) == 1
    assert gh.sets == []


def test_generate_refuses_stack_nodes_missing_from_the_contract(
    gh: FakeGh, clusters: Path, escrow: Path
) -> None:
    """A node without a contract name (or no node) is a usage error."""
    path = clusters / "Pulumi.rehearsal.yaml"
    path.write_text(
        yaml.safe_dump({"config": {ct.NODES_KEY: [{"name": "x-9"}]}}), encoding="utf-8"
    )
    assert generate(gh, clusters, escrow) == 2
    path.write_text(yaml.safe_dump({"config": {}}), encoding="utf-8")
    assert generate(gh, clusters, escrow) == 2


def test_new_sealing_uses_rsa_4096_and_a_non_ca_ten_year_certificate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shipped constants match the Sealed Secrets default key."""
    monkeypatch.undo()
    assert ks.RSA_BITS == 4096
    key, cert = ks.new_sealing()
    assert isinstance(key, rsa.RSAPrivateKey) and key.key_size == 4096
    basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    assert basic.ca is False
    assert (cert.not_valid_after_utc - cert.not_valid_before_utc).days == 3650
    assert "sealed-secret" in cert.subject.rfc4514_string()


# ---------------------------------------------------------- verify-escrow


def verify(
    gh: FakeGh, clusters: Path, escrow: Path, answers: list[str] | None = None
) -> int:
    """Run verify-escrow for test."""
    argv = ["verify-escrow", "--environment", "test", "--escrow-dir", str(escrow)]
    return run(argv, gh, clusters, answers or [PASSPHRASE])


def test_verify_escrow_matches_the_committed_fingerprint(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The fingerprint is printed and compared with the stack file."""
    make_pair(escrow)
    _, digest = make_pair(escrow)
    write_stack_fingerprint(clusters, "rehearsal", digest)
    assert verify(gh, clusters, escrow) == 0
    out = capsys.readouterr().out
    assert f"fingerprint {digest}" in out and "OK:" in out
    assert gh.calls == []


def test_verify_escrow_fails_when_nothing_is_committed(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A placeholder or absent fingerprint reports 'not yet committed'."""
    make_pair(escrow)
    assert verify(gh, clusters, escrow) == 1
    assert "not yet committed" in capsys.readouterr().err
    write_stack_fingerprint(clusters, "rehearsal", "REPLACE_WITH_SEALING_KEY_SHA256")
    make_pair(escrow)
    assert verify(gh, clusters, escrow) == 1


def test_verify_escrow_fails_on_a_different_committed_fingerprint(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A committed fingerprint that matches no copy fails."""
    make_pair(escrow)
    write_stack_fingerprint(clusters, "rehearsal", "f" * 64)
    assert verify(gh, clusters, escrow) == 1
    assert "no escrow fingerprint matches" in capsys.readouterr().err


def bundle_of(key: Any, cert: Any) -> bytes:
    """A PKCS#12 bundle with an arbitrary key/certificate combination."""
    return pkcs12.serialize_key_and_certificates(
        b"x",
        key,
        cert,
        None,
        serialization.BestAvailableEncryption(PASSPHRASE.encode()),
    )


def test_verify_escrow_detects_a_key_and_certificate_mismatch(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-6: a certificate of another key, or a missing half, is detected."""
    path, _ = make_pair(escrow)
    key, _ = ks.new_sealing()
    _, other = ks.new_sealing()
    real = pkcs12.load_key_and_certificates
    monkeypatch.setattr(
        ks.pkcs12, "load_key_and_certificates", lambda *_: (key, other, [])
    )
    with pytest.raises(es.ClusterSecretsError, match="does not match its cert"):
        ks.open_escrow(path, PASSPHRASE)
    assert verify(gh, clusters, escrow) == 1
    assert f"{path.name}: cannot open" in capsys.readouterr().out
    monkeypatch.setattr(ks.pkcs12, "load_key_and_certificates", real)
    path.write_bytes(bundle_of(key, None))
    with pytest.raises(es.ClusterSecretsError, match="lacks a key or a cert"):
        ks.open_escrow(path, PASSPHRASE)
    assert verify(gh, clusters, escrow) == 1
    assert f"{path.name}: cannot open" in capsys.readouterr().out


def test_verify_escrow_errors(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No bundle, a wrong passphrase and a corrupt file all fail with exit 1."""
    assert verify(gh, clusters, escrow) == 1
    assert "no escrow bundle" in capsys.readouterr().err
    path, digest = make_pair(escrow)
    write_stack_fingerprint(clusters, "rehearsal", digest)
    assert verify(gh, clusters, escrow, ["wrong-passphrase-0000"]) == 1
    captured = capsys.readouterr()
    assert f"{path.name}: cannot open (wrong passphrase or file)" in captured.out
    assert "no escrow fingerprint matches" in captured.err
    path.write_bytes(b"not a bundle")
    assert verify(gh, clusters, escrow) == 1
    assert path.exists()


def test_verify_escrow_continues_past_an_unreadable_bundle(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """C3: a bundle that cannot be opened does not hide a matching copy."""
    bad, _ = make_pair(escrow)
    good, digest = make_pair(escrow)
    bad.write_bytes(b"not a bundle")
    write_stack_fingerprint(clusters, "rehearsal", digest)
    assert verify(gh, clusters, escrow) == 0
    out = capsys.readouterr().out
    assert f"{bad.name}: cannot open (wrong passphrase or file)" in out
    assert f"{good.name}: fingerprint {digest}" in out and "OK:" in out
    assert "not a bundle" not in out


# ------------------------------------------------------------------ check


def fill(gh: FakeGh) -> None:
    """Give both environments their full contract set."""
    contract = ct.load_contract()
    for env, github in (("test", "contabo-test"), ("prod", "contabo-prod")):
        gh.env_secrets[github] = ct.env_names(contract, env)


def check(gh: FakeGh, clusters: Path, env: str = "all") -> int:
    """Run check."""
    return run(["check", "--environment", env], gh, clusters)


def test_check_passes_on_a_full_set(
    gh: FakeGh, clusters: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-5: a full, protected set passes and nothing is set."""
    fill(gh)
    gh.org_secrets = ORG_NAMES
    assert check(gh, clusters) == 0
    assert "OK test, prod" in capsys.readouterr().out
    assert gh.sets == []
    assert all(call[:2] == ["gh", "api"] for call in gh.calls)


def test_check_reports_missing_foreign_and_collisions(
    gh: FakeGh, clusters: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-5: missing name, foreign WireGuard name, repository and org collisions."""
    fill(gh)
    gh.env_secrets["contabo-test"] -= {"K3S_CLUSTER_TOKEN"}
    gh.env_secrets["contabo-test"] |= {PROD_WG[0], "CONTABO_WG_PRIVATE_KEY_EXTRA"}
    gh.repo_secrets = {"K3S_CLUSTER_TOKEN", "UNRELATED"}
    gh.org_secrets = ORG_NAMES | {TEST_WG}
    assert check(gh, clusters, "test") == 1
    out = capsys.readouterr().out
    assert "contabo-test: missing K3S_CLUSTER_TOKEN" in out
    assert f"foreign WireGuard name {PROD_WG[0]}" in out
    assert "foreign WireGuard name CONTABO_WG_PRIVATE_KEY_EXTRA" in out
    assert "repository secret uses bootstrap name K3S_CLUSTER_TOKEN" in out
    assert f"organization secret uses bootstrap name {TEST_WG}" in out
    assert "UNRELATED" not in out and "contabo-prod" not in out


BAD_REVIEWERS = [
    {"type": "Team", "reviewer": {"login": "Kravalg"}},
    {"type": "User", "reviewer": {"login": "mallory"}},
    {"type": "User", "reviewer": None},
    {"type": "User"},
]


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {"protection_rules": [{"type": "wait_timer"}]},
        {"protection_rules": [{"type": "required_reviewers", "reviewers": []}]},
        {"protection_rules": [{"type": "required_reviewers"}]},
    ],
)
def test_check_fails_without_a_required_reviewer(
    gh: FakeGh, clusters: Path, capsys: pytest.CaptureFixture[str], meta: dict[str, Any]
) -> None:
    """An environment with no reviewer fails the check."""
    fill(gh)
    gh.meta["contabo-test"] = meta
    assert check(gh, clusters, "test") == 1
    assert "contabo-test: no required reviewer" in capsys.readouterr().out


@pytest.mark.parametrize("bad", BAD_REVIEWERS)
def test_check_fails_on_a_reviewer_outside_the_allowed_users(
    gh: FakeGh, clusters: Path, capsys: pytest.CaptureFixture[str], bad: dict[str, Any]
) -> None:
    """Every reviewer must be a User named Kravalg or dmytrocraft."""
    fill(gh)
    rule = {"type": "required_reviewers", "reviewers": [*RULES[0]["reviewers"], bad]}
    gh.meta["contabo-test"] = {"protection_rules": [rule]}
    assert check(gh, clusters, "test") == 1
    out = capsys.readouterr().out
    assert "contabo-test: reviewers must be Users drawn only from" in out


def test_check_accepts_current_settings_without_branch_policy_or_bypass_rules(
    gh: FakeGh, clusters: Path
) -> None:
    """Self review, admin bypass and branch policy are not required."""
    fill(gh)
    gh.meta["contabo-test"] = {
        "protection_rules": RULES,
        "can_admins_bypass": True,
        "deployment_branch_policy": None,
    }
    assert check(gh, clusters, "test") == 0
    assert not any("deployment-branch-policies" in c[2] for c in gh.calls)


def test_check_survives_only_names_and_reports_gh_failures(
    gh: FakeGh, clusters: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A gh error is exit 1 with the exit code only; bad JSON shapes are refused."""
    gh.fail_api = True
    assert check(gh, clusters, "test") == 1
    err = capsys.readouterr().err
    assert "exit 4" in err and "boom" not in err
    gh.fail_api = False
    fill(gh)
    gh.raw_api = "not json"
    assert gs.Gh(gh, REPO).secret_names("x") == {"not json"}
    with pytest.raises(es.ClusterSecretsError, match="invalid JSON"):
        gs.Gh(gh, REPO).meta("x")
    gh.raw_api = "[]"
    with pytest.raises(es.ClusterSecretsError, match="unexpected shape"):
        gs.Gh(gh, REPO).meta("x")


def test_check_reads_documented_api_paths(gh: FakeGh, clusters: Path) -> None:
    """Names come from the three documented list endpoints, paginated."""
    fill(gh)
    check(gh, clusters, "prod")
    paths = {call[2] for call in gh.calls}
    assert {
        f"repos/{REPO}/environments/contabo-prod/secrets",
        f"repos/{REPO}/actions/secrets",
        f"repos/{REPO}/actions/organization-secrets",
        f"repos/{REPO}/environments/contabo-prod",
    } <= paths
    listing = [
        c for c in gh.calls if c[2].endswith("/environments/contabo-prod/secrets")
    ][0]
    assert listing[3:] == ["--paginate", "--jq", ".secrets[].name"]


# ----------------------------------------------------------------- argocd


def app_key_file(
    tmp_path: Path,
    key: Any = None,
    password: bytes | None = None,
    name: str = "app.pem",
) -> Path:
    """Write a throwaway PKCS#1 PEM key and return its path."""
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    encryption = (
        serialization.BestAvailableEncryption(password)
        if password
        else serialization.NoEncryption()
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
    )
    path = tmp_path / name
    path.write_bytes(pem)
    return path


def argocd(gh: FakeGh, clusters: Path, key: Path, *extra: str, app: str = "123") -> int:
    """Run argocd for test."""
    argv = [
        "argocd", "--environment", "test", "--app-id", app,
        "--installation-id", "456", "--private-key-file", str(key), *extra,
    ]  # fmt: skip
    return run(argv, gh, clusters)


def test_argocd_stores_three_values_on_stdin(
    gh: FakeGh, clusters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The three Argo CD secrets are set; the key never reaches argv or output."""
    key = app_key_file(tmp_path)
    assert argocd(gh, clusters, key) == 0
    assert [(n, v) for _, n, v in gh.sets][:2] == [
        ("ARGOCD_GITHUB_APP_ID", "123"),
        ("ARGOCD_GITHUB_APP_INSTALLATION_ID", "456"),
    ]
    pem = gh.sets[2][2]
    assert gh.sets[2][1] == "ARGOCD_GITHUB_APP_PRIVATE_KEY"
    assert pem == key.read_text(encoding="ascii")
    out = capsys.readouterr()
    assert pem not in out.out + out.err
    assert all(pem not in part for call in gh.calls for part in call)


def test_argocd_guards_overwrite_and_accepts_rotate(
    gh: FakeGh, clusters: Path, tmp_path: Path
) -> None:
    """Existing names need --rotate argocd; half-names and unknown items are refused."""
    key = app_key_file(tmp_path)
    gh.env_secrets["contabo-test"] = {"ARGOCD_GITHUB_APP_ID"}
    assert argocd(gh, clusters, key) == 2
    assert argocd(gh, clusters, key, "--rotate", "ARGOCD_GITHUB_APP_ID") == 2
    assert gh.sets == []
    assert argocd(gh, clusters, key, "--rotate", "argocd") == 0
    assert len(gh.sets) == 3


def test_argocd_set_failure_names_no_escrow(
    gh: FakeGh, clusters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed set lists names only and mentions no escrow."""
    gh.fail_set_at = 1
    assert argocd(gh, clusters, app_key_file(tmp_path)) == 1
    err = capsys.readouterr().err
    assert "set: ARGOCD_GITHUB_APP_ID;" in err and "escrow" not in err
    assert "rerun with --rotate argocd" in err


@pytest.mark.parametrize("bad", ["12a", "", "١٢٣"])
def test_argocd_ids_must_be_ascii_digits(
    gh: FakeGh, clusters: Path, tmp_path: Path, bad: str
) -> None:
    """Non-digit ids are refused before anything is read or set."""
    assert argocd(gh, clusters, app_key_file(tmp_path), app=bad) == 2
    assert gh.calls == []


def test_argocd_installation_id_must_be_digits(
    gh: FakeGh, clusters: Path, tmp_path: Path
) -> None:
    """The installation id is validated like the app id."""
    key = str(app_key_file(tmp_path))
    argv = ["argocd", "--environment", "test", "--app-id", "1"]
    argv += ["--installation-id", "x", "--private-key-file", key]
    assert run(argv, gh, clusters) == 2


def test_argocd_key_must_be_an_unencrypted_rsa_private_key(
    gh: FakeGh, clusters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Garbage, encrypted, non-RSA and missing key files are refused without echo."""
    garbage = tmp_path / "garbage.pem"
    garbage.write_text("SECRET-LOOKING-GARBAGE", encoding="ascii")
    cases = [
        garbage,
        app_key_file(tmp_path, password=b"pw-for-the-test", name="encrypted.pem"),
        app_key_file(tmp_path, ec.generate_private_key(ec.SECP256R1()), name="ec.pem"),
        tmp_path / "missing.pem",
    ]
    assert len({path.name for path in cases}) == len(cases)
    for path in cases:
        assert argocd(gh, clusters, path) == 2
    err = capsys.readouterr().err
    assert "SECRET-LOOKING-GARBAGE" not in err and gh.calls == []


# ------------------------------------------------------------ fingerprint


def test_fingerprint_command_prints_the_der_sha256(
    tmp_path: Path, gh: FakeGh, clusters: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The subcommand equals sha256 of the DER bytes and rejects non-certificates."""
    _, cert = ks.new_sealing()
    path = tmp_path / "c.pem"
    path.write_text(ks.cert_pem(cert), encoding="ascii")
    assert run(["fingerprint", "--cert-file", str(path)], gh, clusters) == 0
    assert capsys.readouterr().out.strip() == ks.fingerprint(cert)
    path.write_text("nope", encoding="ascii")
    assert run(["fingerprint", "--cert-file", str(path)], gh, clusters) == 2


def test_main_defaults_to_the_fixed_repository(gh: FakeGh, clusters: Path) -> None:
    """The repository comes from the constant, not from a git remote."""
    fill(gh)
    assert check(gh, clusters, "test") == 0
    assert cs.DEFAULT_REPO == "VilnaCRM-Org/bootstrap-infrastructure"
    assert all(REPO in call[2] for call in gh.calls)
    gh.calls.clear()
    other = ["--repo", "Other/repo", "check", "--environment", "test"]
    run(other, gh, clusters)
    assert all("Other/repo" in call[2] for call in gh.calls)


def test_generate_output_snippet_without_public_values() -> None:
    """The snippet prints only what was generated."""
    assert cs._snippet({}, None) == ["Stack config lines to commit through a PR:"]


def test_no_private_value_reaches_output_or_argv_across_all_paths(
    gh: FakeGh,
    clusters: Path,
    escrow: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Sentinel: run generate, argocd and a failing set; scan all captured text."""
    assert generate(gh, clusters, escrow, "prod") == 0
    key = app_key_file(tmp_path)
    assert argocd(gh, clusters, key) == 0
    gh.fail_set_at = len(gh.sets) + 1
    assert generate(gh, clusters, escrow, "test", "--rotate", "K3S_CLUSTER_TOKEN") == 1
    out = capsys.readouterr()
    text = out.out + out.err + PASSPHRASE
    argv_text = "\n".join(" ".join(call) for call in gh.calls)
    # The Argo CD App ID and installation ID are public identifiers; short
    # digit strings may also occur by chance inside random hex output.
    public = {"ARGOCD_GITHUB_APP_ID", "ARGOCD_GITHUB_APP_INSTALLATION_ID"}
    for _, name, value in gh.sets:
        if name not in public:
            assert value not in out.out + out.err and value not in argv_text
        assert name.startswith(("K3S_", "CONTABO_", "ARGOCD_"))
    assert PASSPHRASE not in argv_text and text.count(PASSPHRASE) == 1


def test_rotate_one_wireguard_key_sets_only_that_key_and_prints_its_public_key(
    gh: FakeGh, clusters: Path, escrow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Rotating a node key leaves the token and sealing pair alone."""
    gh.env_secrets["contabo-test"] = {
        "K3S_CLUSTER_TOKEN",
        TEST_WG,
        cs.SEALING_KEY,
        cs.SEALING_CERT,
    }
    assert generate(gh, clusters, escrow, "test", "--rotate", TEST_WG) == 0
    assert [name for _, name, _ in gh.sets] == [TEST_WG]
    out = capsys.readouterr().out
    assert "wireguardPublicKey" in out and ct.FINGERPRINT_KEY not in out


@pytest.mark.parametrize("bad", ["a;b", "a b", "-x", "a\n", "x$(id)", "a-b", "é"])
def test_rotate_values_are_validated_as_identifiers(
    gh: FakeGh, clusters: Path, escrow: Path, bad: str
) -> None:
    """S6: a --rotate value outside ASCII word chars is an argparse error."""
    with pytest.raises(SystemExit) as stop:
        generate(gh, clusters, escrow, "test", "--rotate", bad)
    assert stop.value.code == 2
    assert gh.calls == [] and _env_files(escrow) == []


def test_makefile_passes_each_rotate_item_quoted() -> None:
    """S6: ROTATE is split on spaces and commas into separate quoted --rotate args."""
    text = (ks.REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    item = "$(foreach r,$(subst $(comma), ,$(ROTATE)),--rotate '$(r)')"
    assert text.count(item) == 2 and "comma := ," in text


def test_makefile_check_defaults_the_environment_to_all() -> None:
    """C4: `make cluster-secrets-check` without ENV checks every environment."""
    text = (ks.REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert 'check --environment "$(or $(ENV),all)"' in text


def test_makefile_passes_paths_as_quoted_exported_variables() -> None:
    """ESCROW_DIR and KEY_FILE reach the recipe as quoted shell variables."""
    text = (ks.REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert text.count('--escrow-dir "$${ESCROW_DIR}"') == 2
    assert text.count('--private-key-file "$${KEY_FILE}"') == 1
    assert "export ESCROW_DIR := $(ESCROW_DIR)" in text


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.parametrize("variable", ["ESCROW_DIR", "KEY_FILE"])
def test_makefile_refuses_a_dollar_sign_in_paths(variable: str) -> None:
    """A `$` would be expanded by make before export, so make stops instead."""
    argv = ["make", "-n", "-C", str(ks.REPO_ROOT), "cluster-secrets-verify-escrow"]
    argv += ["ENV=test", f"{variable}=/tmp/escrow$x"]
    done = subprocess.run(argv, capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode != 0
    assert "must not contain a dollar sign" in done.stderr
