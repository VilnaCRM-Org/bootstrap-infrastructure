"""The passwords of the metrics of Kafka and Valkey are sealed and never shown.

The certificate and its key are made by the test and thrown away with it.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
ss = importlib.import_module("seal_store_passwords")

BLOB = "Ag" + "A" * 400
VALKEY = "# Both stores.\nsealed:\n  # The logins.\n  acl:\n    platform: x\nb: 1\n"
KAFKA = 'sealed:\n  # With the exporter.\n  exporter: ""\nb: 1\n'


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for addon, text in (("kafka", KAFKA), ("valkey", VALKEY)):
        folder = tmp_path / "platform/addons" / addon
        folder.mkdir(parents=True)
        for env in ("test", "prod"):
            (folder / f"values-{env}.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def certificate(path: Path) -> tuple[str, str]:
    """A certificate that lives only in this test, and its SHA-256."""
    cert, key = path / "cert.pem", path / "key.pem"
    argv = ["openssl", "req", "-x509", "-newkey", "rsa:4096", "-nodes", "-days", "1"]
    argv += ["-subj", "/CN=throw-away", "-keyout", str(key), "-out", str(cert)]
    subprocess.run(argv, check=True, capture_output=True)  # nosec B603
    der = ss.run(["openssl", "x509", "-in", str(cert), "-outform", "DER"])
    return str(cert), hashlib.sha256(der).hexdigest()


class Fake:
    """Stands for openssl and kubeseal, and keeps what each call was given."""

    def __init__(self, blob: str = BLOB, fail: str = "") -> None:
        self.blob, self.fail = blob, fail
        self.calls: list[tuple[list[str], bytes]] = []

    def __call__(self, argv: Any, given: bytes) -> bytes:
        self.calls.append((list(argv), given))
        if self.fail and self.fail in argv:
            raise subprocess.CalledProcessError(1, argv)
        return b"der" if argv[0] == "openssl" else f"{self.blob}\n".encode()


def wanted(_stack: str) -> str:
    return hashlib.sha256(b"der").hexdigest()


@pytest.fixture
def cert(tmp_path: Path) -> str:
    path = tmp_path / "cert.pem"
    path.write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
    return str(path)


def values(root: Path, addon: str, env: str) -> Any:
    path = root / f"platform/addons/{addon}/values-{env}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_one_command_seals_all_four_and_no_password_leaves_the_pipe(
    root: Path, cert: str, capsys: Any
) -> None:
    fake = Fake()
    argv = ["--test-cert", cert, "--prod-cert", cert, "--root", str(root)]
    assert ss.main(argv, wanted, fake) == 0
    for env in ("test", "prod"):
        assert values(root, "kafka", env) == {"sealed": {"exporter": BLOB}, "b": 1}
        assert values(root, "valkey", env) == {
            "sealed": {"exporter": BLOB, "acl": {"platform": "x"}},
            "b": 1,
        }
    kept = (root / "platform/addons/kafka/values-test.yaml").read_text("utf-8")
    assert "# With the exporter." in kept
    sealing = [(argv, given) for argv, given in fake.calls if "--raw" in argv]
    names = [
        (a[a.index("--namespace") + 1], a[a.index("--name") + 1]) for a, _ in sealing
    ]
    assert sorted(names) == [
        ("kafka", "kafka-exporter"),
        ("kafka-test", "kafka-exporter"),
        ("valkey", "valkey-exporter"),
        ("valkey-test", "valkey-exporter"),
    ]
    passwords = [given.decode() for _, given in sealing]
    assert len(set(passwords)) == 4
    assert all(len(p) == 48 and p.isalnum() for p in passwords)
    output = "".join(capsys.readouterr())
    arguments = " ".join(word for argv, _ in fake.calls for word in argv)
    files = "".join(p.read_text("utf-8") for p in root.rglob("values-*.yaml"))
    assert not [p for p in passwords if p in output + arguments + files]


def test_a_value_that_is_there_stays_unless_replaced(
    root: Path, cert: str, capsys: Any
) -> None:
    argv = ["--test-cert", cert, "--root", str(root)]
    assert ss.main(argv, wanted, Fake()) == 0
    assert ss.main(argv, wanted, Fake()) == 1
    assert "already set" in capsys.readouterr().err
    other = "Ag" + "B" * 400
    assert ss.main([*argv, "--replace"], wanted, Fake(other)) == 0
    assert values(root, "kafka", "test")["sealed"]["exporter"] == other
    assert values(root, "kafka", "prod")["sealed"]["exporter"] == ""


@pytest.mark.parametrize("fake", [Fake(blob="no"), Fake(fail="valkey-test")])
def test_all_or_nothing(root: Path, cert: str, fake: Fake) -> None:
    before = [p.read_text("utf-8") for p in sorted(root.rglob("values-*.yaml"))]
    argv = ["--test-cert", cert, "--root", str(root)]
    assert ss.main(argv, wanted, fake) == 1
    assert before == [p.read_text("utf-8") for p in sorted(root.rglob("values-*.yaml"))]


def texts(root: Path) -> dict[str, str]:
    """Every file below the values, so that a left temporary file shows too."""
    files = sorted(p for p in (root / "platform").rglob("*") if p.is_file())
    return {str(p): p.read_text("utf-8") for p in files}


def full(*_args: Any) -> None:
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize(
    ("name", "after", "changed", "message"),
    [
        ("fsync", 1, 0, "no values file was changed"),
        ("replace", 0, 0, "no values file was changed"),
        ("replace", 1, 1, "Run again with --replace"),
    ],
)
def test_a_full_disk_leaves_no_cut_file(
    root: Path,
    cert: str,
    capsys: Any,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    after: int,
    changed: int,
    message: str,
) -> None:
    before = texts(root)
    real, calls = getattr(ss.os, name), []

    def failing(*args: Any) -> None:
        calls.append(args)
        if len(calls) > after:
            full()
        real(*args)

    monkeypatch.setattr(ss.os, name, failing)
    argv = ["--test-cert", cert, "--root", str(root)]
    assert ss.main(argv, wanted, Fake()) == 1
    assert message in capsys.readouterr().err
    now = texts(root)
    assert set(now) == set(before)
    assert sum(now[path] != before[path] for path in now) == changed
    assert all(yaml.safe_load(text) for text in now.values())


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("a: 1\n", "a: 1\nsealed:\n  exporter: X\n"),
        ("sealed:\n", "sealed:\n  exporter: X\n"),
    ],
)
def test_a_values_file_without_the_key_gets_it(text: str, want: str) -> None:
    assert ss.updated(text, "X") == want


def test_a_form_that_cannot_be_edited_is_refused() -> None:
    with pytest.raises(ss.Refused):
        ss.updated("sealed: {acl: 1}\n", "X")


@pytest.mark.parametrize(
    ("content", "fail", "message"),
    [
        (None, "", "cannot be read"),
        ("-----BEGIN A\n-----BEGIN B\n", "", "one certificate"),
        ("-----BEGIN A\n", "x509", "no certificate"),
    ],
)
def test_a_bad_certificate_is_refused(
    tmp_path: Path, content: str | None, fail: str, message: str
) -> None:
    path = tmp_path / "c.pem"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(ss.Refused, match=message):
        ss.check_certificate(str(path), "0" * 64, Fake(fail=fail))


def test_the_certificate_of_another_cluster_seals_nothing(
    root: Path, cert: str, capsys: Any
) -> None:
    fake = Fake()
    argv = ["--test-cert", cert, "--root", str(root)]
    assert ss.main(argv, lambda _stack: "0" * 64, fake) == 2
    assert "not the certificate" in capsys.readouterr().err
    assert not [argv for argv, _ in fake.calls if argv[0] == "kubeseal"]


def test_no_certificate_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as stop:
        ss.main([], wanted, Fake())
    assert stop.value.code == 2


class Answer:
    def __init__(self, status: int, text: str) -> None:
        self.status, self.text = status, text

    def read(self) -> bytes:
        return self.text.encode()


def connection(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    class Connection:
        def __init__(self, host: str, timeout: int) -> None:
            assert host == ss.HOST

        def request(self, _method: str, path: str) -> None:
            assert path.endswith("/main/pulumi/clusters/Pulumi.main.yaml")
            if isinstance(answer, Exception):
                raise answer

        def getresponse(self) -> Any:
            return answer

        def close(self) -> None:
            """Nothing to close: the answer is made up."""

    monkeypatch.setattr(ss.http.client, "HTTPSConnection", Connection)


def test_the_fingerprint_comes_from_main(monkeypatch: pytest.MonkeyPatch) -> None:
    connection(monkeypatch, Answer(200, f"  x:sealingCertSha256: {'a' * 64}\n"))
    assert ss.named_sum("main") == "a" * 64


@pytest.mark.parametrize(
    "answer", [Answer(404, ""), Answer(200, "no line"), http.client.HTTPException("x")]
)
def test_no_fingerprint_is_refused(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    connection(monkeypatch, answer)
    with pytest.raises(ss.Refused):
        ss.named_sum("main")


def test_a_command_gets_its_input_and_a_failure_is_not_hidden() -> None:
    """Without kubeseal, which the runners of the checks do not have."""
    echo = "import sys; sys.stdout.write(sys.stdin.read().upper())"
    assert ss.run([sys.executable, "-c", echo], b"given") == b"GIVEN"
    with pytest.raises(subprocess.CalledProcessError):
        ss.run([sys.executable, "-c", "raise SystemExit(3)"])


@pytest.mark.skipif(
    not (shutil.which("kubeseal") and shutil.which("openssl")),
    reason="kubeseal or openssl is not installed",
)
def test_the_real_tools_seal_for_a_throw_away_certificate(
    root: Path, tmp_path: Path
) -> None:
    cert, total = certificate(tmp_path)
    argv = ["--test-cert", cert, "--root", str(root)]
    assert ss.main(argv, lambda _stack: total) == 0
    for addon in ("kafka", "valkey"):
        assert ss.SEALED.fullmatch(values(root, addon, "test")["sealed"]["exporter"])


def test_it_runs_as_a_script(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.setattr(sys, "argv", ["seal_store_passwords.py", "--help"])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(ss.__file__), run_name="__main__")
    assert stop.value.code == 0
    assert "--test-cert" in capsys.readouterr().out
