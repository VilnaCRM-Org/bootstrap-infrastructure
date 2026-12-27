"""Tests of the offline signature tool (S6.8, S23.6)."""

from __future__ import annotations

import http.server
import importlib
import json
import re
import subprocess
import threading
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import pytest
from test_platform_tree_support import ROOT

off = importlib.import_module("offline_signatures")

DIGEST = "a" * 64
IMAGE = f"ghcr.io/vilnacrm-org/website@sha256:{DIGEST}"
SERVICE = "VilnaCRM-Org/website"


class Cosign:
    """Stands in for cosign: accepts what the test says and records every call."""

    def __init__(self, *codes: int) -> None:
        self.codes = list(codes)
        self.calls: list[tuple[list[str], Mapping[str, str] | None]] = []

    def __call__(self, argv: Sequence[str], env: Mapping[str, str] | None) -> int:
        self.calls.append((list(argv), env))
        return self.codes.pop(0) if self.codes else 0


@pytest.fixture
def registry() -> Iterator[tuple[str, dict[str, bytes]]]:
    store: dict[str, bytes] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = store.get(self.path.rpartition("/")[2])
            self.send_response(200 if body else 404)
            self.end_headers()
            self.wfile.write(body or b"")

        def do_PUT(self) -> None:
            length = int(self.headers["Content-Length"])
            store[self.path.rpartition("/")[2]] = self.rfile.read(length)
            self.send_response(201)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            """Stay silent."""

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    store[f"sha256:{DIGEST}"] = json.dumps({"manifests": []}).encode()
    store[f"sha256-{DIGEST}"] = b"signatures"
    yield f"127.0.0.1:{server.server_port}", store
    server.shutdown()


def test_mirror_copies_the_list_of_signatures_after_the_image() -> None:
    cosign = Cosign()
    assert off.mirror(IMAGE, "reg.example/web", cosign) == (
        f"reg.example/web@sha256:{DIGEST}"
    )
    assert [call[0][3:] for call in cosign.calls] == [
        [IMAGE, f"reg.example/web:release-{DIGEST[:12]}"],
        [
            f"ghcr.io/vilnacrm-org/website:sha256-{DIGEST}",
            f"reg.example/web:sha256-{DIGEST}",
        ],
    ]


@pytest.mark.parametrize("codes", [(1,), (0, 1)])
def test_mirror_stops_when_one_copy_fails(codes: tuple[int, ...]) -> None:
    with pytest.raises(off.OfflineError, match="could not copy"):
        off.mirror(IMAGE, "reg.example/web", Cosign(*codes))


@pytest.mark.parametrize("image", ["web:1", "web", "web@sha256:abc", f"-x{IMAGE}"])
def test_only_an_image_with_a_digest_is_checked(image: str) -> None:
    with pytest.raises(off.OfflineError, match="is not REPOSITORY"):
        off.verified(image, [], runner=Cosign())


def test_a_check_cannot_reach_sigstore_or_reuse_its_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", "http://proxy.example")
    monkeypatch.setenv("SIGSTORE_ROOT_FILE", "x")
    monkeypatch.setenv("TUF_ROOT", "x")
    cosign = Cosign()
    assert off.verified(IMAGE, ["--key", "k"], "reg.example", cosign)
    argv, env = cosign.calls[0]
    assert argv == ["cosign", "verify", "--key", "k", IMAGE]
    assert env is not None
    assert {env[name] for name in off.PROXIES} == {off.NOWHERE}
    assert env["NO_PROXY"] == "localhost,127.0.0.1,reg.example"
    assert not {"https_proxy", "SIGSTORE_ROOT_FILE", "TUF_ROOT"} & set(env)
    assert not Path(env["HOME"]).exists()


def test_no_check_skips_the_transparency_log(monkeypatch: pytest.MonkeyPatch) -> None:
    signing = Path("s")
    monkeypatch.setattr(Path, "read_text", lambda *_, **__: "a" * 40)
    for flags in (off.key_flags(signing), off.keyless_flags(signing, SERVICE)):
        assert flags[:2] == ["--trusted-root", "s/trusted_root.json"]
        assert not [flag for flag in flags if "insecure" in flag or "private" in flag]


def test_only_the_listed_versions_of_the_workflow_may_sign(tmp_path: Path) -> None:
    file = tmp_path / off.COMMITS
    file.write_text(f"{'a' * 40}\n{'b' * 40}\n")
    flags = off.keyless_flags(tmp_path, SERVICE)
    wanted = flags[-1]
    prefix = "--certificate-github-workflow-"
    pinned = {flag: flags[at + 1] for at, flag in enumerate(flags) if prefix in flag}
    assert pinned == {
        f"{prefix}repository": SERVICE,
        f"{prefix}ref": "refs/heads/main",
        f"{prefix}trigger": "push",
    }
    name = (
        "https://github.com/VilnaCRM-Org/bootstrap-infrastructure"
        "/.github/workflows/service-publish.yml@"
    )
    assert re.search(wanted, name + "b" * 40)
    for commit in ("c" * 40, "a" * 41, "refs/heads/main"):
        assert not re.search(wanted, name + commit)
    for text in ("", "main\n"):
        file.write_text(text)
        with pytest.raises(off.OfflineError, match="full commits"):
            off.keyless_flags(tmp_path, SERVICE)
    for repository in ("", "website", "other/website", f"{SERVICE}/x"):
        with pytest.raises(off.OfflineError, match="is not VilnaCRM-Org/REPOSITORY"):
            off.keyless_flags(tmp_path, repository)


def test_a_check_finds_the_login_of_a_private_registry() -> None:
    env = off.offline_env("/empty", {"HOME": "/me"})
    assert (env["HOME"], env["DOCKER_CONFIG"]) == ("/empty", "/me/.docker")
    env = off.offline_env("/empty", {"HOME": "/me", "DOCKER_CONFIG": "/x"})
    assert env["DOCKER_CONFIG"] == "/x"


def test_the_trust_root_names_the_public_sigstore_services() -> None:
    root = json.loads((ROOT / off.SIGNING / off.TRUSTED_ROOT).read_text())
    logs = {log["baseUrl"] for log in root["tlogs"]}
    authorities = {item["uri"] for item in root["certificateAuthorities"]}
    assert logs >= {"https://rekor.sigstore.dev"}
    assert authorities >= {"https://fulcio.sigstore.dev"}


def test_drill_passes_when_only_the_real_image_verifies(
    registry: tuple[str, dict[str, bytes]], capsys: pytest.CaptureFixture[str]
) -> None:
    host, store = registry
    cosign = Cosign(0, 0, 0, 0, 1, 1, 1, 1)
    signing = ROOT / off.SIGNING
    key = Path("foreign.pub")
    assert off.drill(IMAGE, host, signing, key, SERVICE, cosign) == []
    assert capsys.readouterr().out.count("ok: ") == 6
    checked = [call[0][-1] for call in cosign.calls[2:]]
    fake = checked[-1]
    assert checked == [
        *[f"{host}/offline-drill/website@sha256:{DIGEST}"] * 4,
        fake,
        fake,
    ]
    other = fake.rpartition(":")[2]
    assert json.loads(store[f"sha256:{other}"])["annotations"] == {"tampered": "true"}
    assert store[f"sha256-{other}"] == b"signatures"
    assert SERVICE in cosign.calls[3][0]
    assert f"{SERVICE}-other" in cosign.calls[4][0]
    assert "foreign.pub" in cosign.calls[5][0]


def test_drill_names_a_changed_image_that_passes(
    registry: tuple[str, dict[str, bytes]], capsys: pytest.CaptureFixture[str]
) -> None:
    cosign = Cosign(0, 0, 0, 0, 1, 1, 1, 0)
    signing = ROOT / off.SIGNING
    failed = off.drill(IMAGE, registry[0], signing, Path("f"), SERVICE, cosign)
    assert failed == ["a changed image with the signatures of the real one"]
    assert "FAIL: a changed image with" in capsys.readouterr().out


def test_drill_writes_only_to_this_machine() -> None:
    with pytest.raises(off.OfflineError, match="needs a registry such as"):
        off.drill(IMAGE, "ghcr.io", Path("s"), Path("f"), SERVICE, Cosign())
    with pytest.raises(off.OfflineError, match="only to a registry on this machine"):
        off.tamper(IMAGE)


def test_run_returns_the_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    assert off.run(["false", "x"], None) == 1

    def slow(*_: object, **__: object) -> None:
        raise subprocess.TimeoutExpired("cosign", 1)

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(off.OfflineError, match="cosign verify could not be run"):
        off.run(["cosign", "verify"], None)


def test_the_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = iter([True, False])
    seen: list[Sequence[str]] = []

    def verified(image: str, flags: Sequence[str], registry: str = "") -> bool:
        seen.append(flags)
        return next(answers)

    monkeypatch.setattr(off, "verified", verified)
    assert off.main(["verify", "--image", IMAGE]) == 0
    assert off.main(["verify", "--image", IMAGE, "--keyless", SERVICE]) == 1
    assert ["--key" in flags for flags in seen] == [True, False]
    monkeypatch.setattr(off, "mirror", lambda image, to: f"{to}!")
    assert off.main(["mirror", "--image", IMAGE, "--to", "reg.example/web"]) == 0
    results: Iterator[list[str]] = iter([[], ["case"]])
    monkeypatch.setattr(off, "drill", lambda *_: next(results))
    command = ["drill", "--image", IMAGE, "--foreign-key", "f", "--repository", SERVICE]
    assert [off.main(command), off.main(command)] == [0, 1]
    assert "reg.example/web!" in capsys.readouterr().out


def test_a_problem_ends_with_a_message(capsys: pytest.CaptureFixture[str]) -> None:
    assert off.main(["mirror", "--image", "web", "--to", "x"]) == 1
    assert "error: 'web' is not REPOSITORY" in capsys.readouterr().err
