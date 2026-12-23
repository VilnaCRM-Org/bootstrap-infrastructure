"""Unit tests of the library chart publish helper (S7.11), fully offline."""

from __future__ import annotations

import gzip
import hashlib
import http.server
import importlib
import io
import json
import os
import sys
import tarfile
import threading
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
lcp = importlib.import_module("library_chart_publish")

DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
CHART = "name: vilna-service\ntype: library\nversion: 0.4.0\n"


def result(code: int = 0, out: str = "", err: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class FakeRunner:
    """Answer helm and cosign calls from per-tool handlers and record them."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []
        self.handlers: dict[str, Any] = {}

    def __call__(self, argv: list[str], **kwargs: Any) -> SimpleNamespace:
        self.calls.append(list(argv))
        self.envs.append(kwargs.get("env", {}))
        handler = self.handlers.get(argv[0], lambda args: result())
        return handler(argv)

    def of(self, tool: str, verb: str | None = None) -> list[list[str]]:
        return [
            c for c in self.calls if c[0] == tool and (verb is None or c[1] == verb)
        ]


def write_chart(root: Path, body: str = CHART) -> Path:
    chart = root / "chart"
    (chart / "templates").mkdir(parents=True, exist_ok=True)
    (chart / "Chart.yaml").write_text(body, encoding="utf-8")
    (chart / "templates" / "a.tpl").write_text("a", encoding="utf-8")
    return chart


def helm_package(argv: list[str]) -> SimpleNamespace:
    """Write a helm-like archive of the chart directory into --destination."""
    chart, dest = Path(argv[2]), Path(argv[4])
    meta = yaml.safe_load((chart / "Chart.yaml").read_text())
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(dest / f"{meta['name']}-{meta['version']}.tgz", "w:gz") as tar:
        tar.add(chart, arcname=str(meta["name"]))
    return result()


def config(tmp: Path, **changes: Any) -> Any:
    tmp.mkdir(parents=True, exist_ok=True)
    if not (tmp / "chart").exists():
        write_chart(tmp)
    values = {
        "chart_dir": tmp / "chart",
        "work": tmp / "work",
        "registry": "ghcr.io/vilnacrm-org",
        "scratch": "localhost:5000/scratch",
        "public_key": tmp / "cosign.pub",
        "identity": "https://example.invalid/wf@refs/heads/main",
        "repository": "o/r",
    }
    values.update(changes)
    return lcp.Config(**values)


class Registry:
    """Fake fetch: answers by URL substring in order of registration."""

    def __init__(self) -> None:
        self.rules: list[tuple[str, Any]] = []
        self.requests: list[tuple[str, dict[str, str]]] = []

    def on(self, part: str, *replies: Any) -> None:
        self.rules.append((part, list(replies)))

    def __call__(self, url: str, headers: dict[str, str]) -> Any:
        self.requests.append((url, dict(headers)))
        for part, replies in self.rules:
            if part in url:
                return replies.pop(0) if len(replies) > 1 else replies[0]
        raise AssertionError(f"unexpected request {url}")


def reply(
    status: int, body: Any = b"", **headers: str
) -> tuple[int, dict[str, str], bytes]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return status, {k.lower().replace("_", "-"): v for k, v in headers.items()}, raw


ABSENT = reply(404, {"errors": [{"code": "MANIFEST_UNKNOWN"}]})


def present(digest: str = DIGEST) -> Any:
    return reply(200, {"schemaVersion": 2}, docker_content_digest=digest)


# --- helpers -----------------------------------------------------------------


def test_safe_strips_control_characters_and_tail_keeps_the_end() -> None:
    assert lcp._safe("a\x1b[31mb\n") == "a[31mb"
    assert lcp._tail("x" * 1000 + "END\n") == "x" * 397 + "END"


def test_run_executes_a_process_without_a_shell() -> None:
    done = lcp._run([sys.executable, "-c", "print('hi')"])
    assert (done.returncode, done.stdout.strip()) == (0, "hi")


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        code = 404 if self.path == "/missing" else 200
        self.send_response(code)
        self.send_header("X-Test", "1")
        self.end_headers()
        self.wfile.write(b"body")


def test_fetch_returns_status_headers_and_body_and_refuses_plain_remote_http() -> None:
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, headers, body = lcp._fetch(f"{base}/ok", {})
        assert (status, headers["x-test"], body) == (200, "1", b"body")
        assert lcp._fetch(f"{base}/missing", {})[0] == 404
    finally:
        server.shutdown()
    for url in (
        "http://example.com/x",
        "http://localhost.evil.example/x",
        "http://127.0.0.1.evil.example/x",
        "ftp://localhost/x",
    ):
        with pytest.raises(lcp.PublishError, match="non-TLS"):
            lcp._fetch(url, {})


def test_download_requires_https_and_returns_the_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(lcp.PublishError, match="https"):
        lcp._download("http://example.com/x")

    class Reply(io.BytesIO):
        def __enter__(self) -> Reply:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(lcp.urllib.request, "urlopen", lambda url, timeout: Reply(b"x"))
    assert lcp._download("https://example.com/x") == b"x"


# --- registry client -----------------------------------------------------------


def registry(fetch: Registry, **env: str) -> Any:
    return lcp.Registry("localhost:5000", True, fetch, env)


def ghcr(fetch: Registry, **env: str) -> Any:
    return lcp.Registry("ghcr.io", False, fetch, env)


def test_lookup_reads_the_digest_header_or_hashes_the_body() -> None:
    fetch = Registry()
    fetch.on("/manifests/1", present())
    assert registry(fetch).lookup("p", "1") == DIGEST
    assert fetch.requests[0][0] == "http://localhost:5000/v2/p/manifests/1"
    plain = Registry()
    plain.on("/manifests/1", reply(200, b"{}"))
    assert (
        registry(plain).lookup("p", "1")
        == "sha256:" + hashlib.sha256(b"{}").hexdigest()
    )


@pytest.mark.parametrize("code", ["MANIFEST_UNKNOWN", "NAME_UNKNOWN"])
def test_an_unambiguous_404_is_absent(code: str) -> None:
    fetch = Registry()
    fetch.on("/manifests/", reply(404, {"errors": [{"code": code}]}))
    assert registry(fetch).lookup("p", "1") is None


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (reply(404, {"errors": [{"code": "DENIED"}]}), 404),
        (reply(404, b"not json"), 404),
        (reply(404, [1]), 404),
        (reply(404, {"errors": ["x"]}), 404),
        (reply(403), 403),
        (reply(500), 500),
        (reply(401, www_authenticate="Basic realm=x"), 401),
    ],
)
def test_other_answers_are_ambiguous(answer: Any, status: int) -> None:
    fetch = Registry()
    fetch.on("/manifests/", answer)
    with pytest.raises(lcp.AmbiguousRegistry) as raised:
        registry(fetch).lookup("p", "1")
    assert raised.value.status == status
    assert str(raised.value) == f"the registry answered {status}"


def challenge(realm: str = "https://ghcr.io/token") -> Any:
    header = f'Bearer realm="{realm}",service="svc",scope="repo:p:pull"'
    return reply(401, www_authenticate=header)


def test_a_bearer_challenge_is_answered_with_the_token() -> None:
    fetch = Registry()
    fetch.on("/manifests/", challenge(), present())
    fetch.on("/token", reply(200, {"token": "T"}))
    client = ghcr(fetch, REGISTRY_USER="u", REGISTRY_PASSWORD="p")
    assert client.lookup("p", "1") == DIGEST
    token_url, token_headers = fetch.requests[1]
    assert token_url == "https://ghcr.io/token?service=svc&scope=repo%3Ap%3Apull"
    assert token_headers["Authorization"].startswith("Basic ")
    assert fetch.requests[2][1]["Authorization"] == "Bearer T"


def test_an_anonymous_token_request_sends_no_basic_header() -> None:
    fetch = Registry()
    fetch.on("/manifests/", challenge(), present())
    fetch.on("/token", reply(200, {"access_token": "A"}))
    assert ghcr(fetch).lookup("p", "1") == DIGEST
    assert "Authorization" not in fetch.requests[1][1]
    assert fetch.requests[2][1]["Authorization"] == "Bearer A"


@pytest.mark.parametrize("answer", [reply(500), reply(200, {"nothing": 1})])
def test_a_failed_token_request_leaves_the_challenge_unanswered(answer: Any) -> None:
    fetch = Registry()
    fetch.on("/manifests/", challenge())
    fetch.on("/token", answer)
    with pytest.raises(lcp.AmbiguousRegistry):
        ghcr(fetch).lookup("p", "1")
    assert "Authorization" not in fetch.requests[-1][1]


@pytest.mark.parametrize(
    "realm",
    [
        "https://evil.example/token",
        "https://ghcr.io.evil.example/token",
        "http://ghcr.io/token",
        "https://ghcr.io:8443/token",
        "https://ghcr.io:bad/token",
        "https://user@evil.example/token",
        "",
    ],
)
def test_a_token_realm_off_the_registry_host_gets_no_credentials(realm: str) -> None:
    fetch = Registry()
    fetch.on("/manifests/", challenge(realm))
    client = ghcr(fetch, REGISTRY_USER="u", REGISTRY_PASSWORD="secret")
    with pytest.raises(lcp.PublishError, match="outside the registry host ghcr.io"):
        client.lookup("p", "1")
    assert [url for url, _ in fetch.requests] == ["https://ghcr.io/v2/p/manifests/1"]


def test_the_local_registry_may_use_its_own_http_realm_only() -> None:
    fetch = Registry()
    fetch.on("/manifests/", challenge("http://localhost:5000/token"), present())
    fetch.on("/token", reply(200, {"token": "T"}))
    assert registry(fetch).lookup("p", "1") == DIGEST
    other = Registry()
    other.on("/manifests/", challenge("http://localhost:6000/token"))
    with pytest.raises(lcp.PublishError, match="outside the registry host"):
        registry(other).lookup("p", "1")
    secure = Registry()
    secure.on("/manifests/", challenge("https://localhost:5000/token"))
    with pytest.raises(lcp.PublishError, match="outside the registry host"):
        registry(secure).lookup("p", "1")


# --- deterministic archive -----------------------------------------------------


def tree(root: Path, order: list[str], mode: int, mtime: int) -> Path:
    base = root / "unpacked" / "vilna-service"
    for name in order:
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
        path.chmod(mode)
        os.utime(path, (mtime, mtime))
    return root / "unpacked"


def test_the_archive_ignores_creation_order_modes_and_times(tmp_path: Path) -> None:
    names = ["Chart.yaml", "templates/b.tpl", "templates/a.tpl", "values.yaml"]
    first = tree(tmp_path / "one", names, 0o600, 1)
    second = tree(tmp_path / "two", list(reversed(names)), 0o777, 999_999)
    assert lcp.deterministic_archive(
        first, "vilna-service"
    ) == lcp.deterministic_archive(second, "vilna-service")


def test_the_archive_ignores_the_owner_of_the_source_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tree(tmp_path, ["Chart.yaml", "values.yaml"], 0o644, 5)
    plain = lcp.deterministic_archive(root, "vilna-service")
    original = tarfile.TarFile.gettarinfo

    def owned(self: tarfile.TarFile, *args: Any, **kwargs: Any) -> tarfile.TarInfo:
        info = original(self, *args, **kwargs)
        info.uid, info.gid, info.uname, info.gname = 1234, 4321, "alice", "staff"
        info.pax_headers = {"comment": "x"}
        return info

    monkeypatch.setattr(tarfile.TarFile, "gettarinfo", owned)
    assert lcp.deterministic_archive(root, "vilna-service") == plain


def test_the_archive_has_a_fixed_header_sorted_entries_and_changes_with_content(
    tmp_path: Path,
) -> None:
    root = tree(tmp_path, ["b.txt", "a.txt"], 0o600, 5)
    data = lcp.deterministic_archive(root, "vilna-service")
    assert data[:10] == b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff"  # no name, no time
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data))) as tar:
        members = tar.getmembers()
    assert [m.name for m in members] == [
        "vilna-service",
        "vilna-service/a.txt",
        "vilna-service/b.txt",
    ]
    assert {(m.uid, m.gid, m.mtime) for m in members} == {(0, 0, 0)}
    assert [oct(m.mode) for m in members] == ["0o755", "0o644", "0o644"]
    (root / "vilna-service" / "a.txt").write_text("changed", encoding="utf-8")
    assert lcp.deterministic_archive(root, "vilna-service") != data


# --- publisher: package and push ---------------------------------------------


def publisher(tmp: Path, runner: FakeRunner, fetch: Any = None, **changes: Any) -> Any:
    return lcp.Publisher(
        config(tmp, **changes),
        runner=runner,
        fetch=fetch or Registry(),
        env={
            "REGISTRY_PASSWORD": "tok",
            "COSIGN_PRIVATE_KEY": "k",
            "COSIGN_PASSWORD": "p",
        },
    )


def packager() -> FakeRunner:
    runner = FakeRunner()
    runner.handlers["helm"] = lambda argv: (
        helm_package(argv)
        if argv[1] == "package"
        else result(0, "", f"Digest: {DIGEST}\n")
    )
    return runner


def test_the_package_is_deterministic_and_has_the_fixed_file_time(
    tmp_path: Path,
) -> None:
    pkg = publisher(tmp_path / "a", packager()).package()
    assert pkg.name == "vilna-service" and pkg.version == "0.4.0"
    assert int(pkg.path.stat().st_mtime) == lcp.PACKAGE_EPOCH
    assert pkg.layer == "sha256:" + hashlib.sha256(pkg.path.read_bytes()).hexdigest()


def test_the_same_content_gives_the_same_layer_across_runs(tmp_path: Path) -> None:
    layers = []
    for index in range(2):
        layers.append(publisher(tmp_path / str(index), packager()).package().layer)
    assert layers[0] == layers[1]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("name: other\ntype: library\nversion: 0.4.0\n", "the chart name must be"),
        (
            "name: vilna-service\ntype: application\nversion: 0.4.0\n",
            "type must be library",
        ),
        ("name: vilna-service\ntype: library\nversion: v1\n", "semantic version"),
        ("name: vilna-service\ntype: library\nversion: 4\n", "semantic version"),
    ],
)
def test_the_chart_metadata_is_validated(
    tmp_path: Path, body: str, message: str
) -> None:
    write_chart(tmp_path, body)
    with pytest.raises(lcp.PublishError, match=message):
        publisher(tmp_path, packager()).package()


def test_symbolic_links_in_the_chart_are_refused(tmp_path: Path) -> None:
    write_chart(tmp_path)
    (tmp_path / "chart" / "link").symlink_to("/etc/passwd")
    with pytest.raises(lcp.PublishError, match="symbolic links"):
        publisher(tmp_path, packager()).package()


def test_helm_package_failures_are_reported(tmp_path: Path) -> None:
    write_chart(tmp_path)
    runner = FakeRunner()
    runner.handlers["helm"] = lambda argv: result(1, "", "boom\x1b")
    with pytest.raises(lcp.PublishError, match="helm package failed: boom"):
        publisher(tmp_path, runner).package()
    runner.handlers["helm"] = lambda argv: result()
    with pytest.raises(lcp.PublishError, match="did not write"):
        publisher(tmp_path, runner).package()


def test_push_reads_exactly_one_digest_and_adds_plain_http(tmp_path: Path) -> None:
    runner = packager()
    pub = publisher(tmp_path, runner)
    pkg = pub.package()
    assert pub._push(pkg, "localhost:5000/scratch", True) == DIGEST
    assert pub._push(pkg, "ghcr.io/vilnacrm-org", False) == DIGEST
    first, second = runner.of("helm", "push")
    assert first[-2:] == ["oci://localhost:5000/scratch/charts", "--plain-http"]
    assert second[-1] == "oci://ghcr.io/vilnacrm-org/charts"
    runner.handlers["helm"] = lambda argv: result(0, "", "no digest")
    with pytest.raises(lcp.PublishError, match="exactly one digest"):
        pub._push(pkg, "h", False)
    runner.handlers["helm"] = lambda argv: result(1, "", "denied")
    with pytest.raises(lcp.PublishError, match="helm push failed: denied"):
        pub._push(pkg, "h", False)


def test_the_expected_digest_comes_from_the_scratch_registry(tmp_path: Path) -> None:
    runner = packager()
    pub = publisher(tmp_path, runner)
    assert pub.expected_digest(pub.package()) == DIGEST
    assert "oci://localhost:5000/scratch/charts" in runner.of("helm", "push")[0]


# --- publisher: lookup -----------------------------------------------------------


def test_lookup_uses_the_registry_path_with_prefix_and_without(tmp_path: Path) -> None:
    fetch = Registry()
    fetch.on("/manifests/0.4.0", present())
    pub = publisher(tmp_path, packager(), fetch)
    assert pub.lookup(pub.package()) == DIGEST
    assert fetch.requests[0][0] == (
        "https://ghcr.io/v2/vilnacrm-org/charts/vilna-service/manifests/0.4.0"
    )
    bare = Registry()
    bare.on("/manifests/0.4.0", ABSENT)
    local = publisher(
        tmp_path, packager(), bare, registry="localhost:5000", plain_http=True
    )
    assert local.lookup(local.package()) is None
    assert bare.requests[0][0] == (
        "http://localhost:5000/v2/charts/vilna-service/manifests/0.4.0"
    )


def test_an_ambiguous_answer_is_absent_only_when_the_packages_api_says_404(
    tmp_path: Path,
) -> None:
    fetch = Registry()
    fetch.on("/manifests/", reply(401))
    fetch.on("api.github.com", reply(404))
    pub = publisher(tmp_path, packager(), fetch, packages_org="vilnacrm-org")
    assert pub.lookup(pub.package()) is None
    url, headers = fetch.requests[-1]
    assert url == (
        "https://api.github.com/orgs/vilnacrm-org/packages/container/charts%2Fvilna-service"
    )
    assert headers["Authorization"] == "Bearer tok"


@pytest.mark.parametrize(
    ("registry_answer", "org", "api"),
    [
        (reply(401), "vilnacrm-org", reply(200)),
        (reply(403), "vilnacrm-org", reply(403)),
        (reply(401), "vilnacrm-org", reply(500)),
        (reply(401), "", reply(404)),
        (reply(500), "vilnacrm-org", reply(404)),
    ],
)
def test_other_answers_stop_the_first_publish(
    tmp_path: Path, registry_answer: Any, org: str, api: Any
) -> None:
    fetch = Registry()
    fetch.on("/manifests/", registry_answer)
    fetch.on("api.github.com", api)
    pub = publisher(tmp_path, packager(), fetch, packages_org=org)
    with pytest.raises(lcp.PublishError, match="could not tell whether version 0.4.0"):
        pub.lookup(pub.package())


def test_the_packages_api_call_sends_no_token_when_there_is_none(
    tmp_path: Path,
) -> None:
    fetch = Registry()
    fetch.on("/manifests/", reply(401))
    fetch.on("api.github.com", reply(404))
    pub = lcp.Publisher(
        config(tmp_path, packages_org="o"), runner=packager(), fetch=fetch, env={}
    )
    assert pub.lookup(pub.package()) is None
    assert "Authorization" not in fetch.requests[-1][1]


# --- publisher: signing --------------------------------------------------------


REFERENCE = f"ghcr.io/vilnacrm-org/charts/vilna-service@{DIGEST}"


def cosign(
    present: set[str], error: str | None = None, sign_fails: bool = False
) -> FakeRunner:
    """A fake cosign whose verify succeeds for the signatures in ``present``."""
    runner = FakeRunner()

    def handler(argv: list[str]) -> SimpleNamespace:
        if argv[1] == "sign":
            if sign_fails:
                return result(1, "", "signing broke")
            present.add("keyless" if "--key" not in argv else "key")
            return result()
        kind = "key" if "--key" in argv else "keyless"
        if kind in present:
            return result()
        return result(1, "", error or "Error: no signatures found")

    runner.handlers["cosign"] = handler
    return runner


def signer(tmp: Path, runner: FakeRunner, **changes: Any) -> Any:
    return publisher(tmp, runner, **changes)


@pytest.mark.parametrize(
    ("present", "signs"),
    [({"key", "keyless"}, 0), ({"key"}, 1), ({"keyless"}, 1), (set(), 2)],
)
def test_only_missing_signatures_are_made(
    tmp_path: Path, present: set[str], signs: int
) -> None:
    runner = cosign(set(present))
    pub = signer(tmp_path, runner)
    pkg = SimpleNamespace(name="vilna-service")
    pub.sign_missing(pkg, DIGEST, DIGEST)
    assert len(runner.of("cosign", "sign")) == signs
    assert all(c[-1] == REFERENCE for c in runner.of("cosign"))


def test_the_keyless_signature_is_skipped_when_disabled(tmp_path: Path) -> None:
    runner = cosign(set())
    signer(tmp_path, runner, keyless=False).sign_missing(
        SimpleNamespace(name="vilna-service"), DIGEST, DIGEST
    )
    (signed,) = runner.of("cosign", "sign")
    assert "--key" in signed


SECRETS = {
    "COSIGN_PRIVATE_KEY",
    "COSIGN_PASSWORD",
    "REGISTRY_USER",
    "REGISTRY_PASSWORD",
}


def secret_env(tmp: Path, runner: FakeRunner) -> Any:
    return lcp.Publisher(
        config(tmp),
        runner=runner,
        fetch=Registry(),
        env={
            "PATH": "/bin",
            "HOME": "/h",
            "ACTIONS_ID_TOKEN_REQUEST_URL": "u",
            "COSIGN_PRIVATE_KEY": "k",
            "COSIGN_PASSWORD": "p",
            "REGISTRY_USER": "me",
            "REGISTRY_PASSWORD": "tok",
        },
    )


def test_each_command_gets_only_the_secrets_it_needs(tmp_path: Path) -> None:
    runner = cosign(set())
    runner.handlers["helm"] = packager().handlers["helm"]
    pub = secret_env(tmp_path, runner)
    pkg = pub.package()
    pub.expected_digest(pkg)
    pub._push(pkg, "ghcr.io/vilnacrm-org", False)
    pub.sign_missing(pkg, DIGEST, DIGEST)
    seen: dict[str, set[str]] = {}
    for argv, env in zip(runner.calls, runner.envs, strict=True):
        keyed = argv[0] == "cosign" and argv[1] == "sign" and "--key" in argv
        seen[" ".join(argv[:2]) + (" key" if keyed else "")] = SECRETS & set(env)
        assert {"PATH", "HOME", "ACTIONS_ID_TOKEN_REQUEST_URL"} <= set(env)
    assert seen["helm package"] == seen["helm push"] == set()
    assert seen["cosign verify"] == set()
    assert seen["cosign sign key"] == {"COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD"}
    assert seen["cosign sign"] == set()  # the keyless signature gets no secret


def test_the_registry_token_is_used_in_process_only(tmp_path: Path) -> None:
    fetch = Registry()
    fetch.on("/manifests/", reply(401))
    fetch.on("api.github.com", reply(404))
    runner = packager()
    pub = lcp.Publisher(
        config(tmp_path, packages_org="o"),
        runner=runner,
        fetch=fetch,
        env={"REGISTRY_PASSWORD": "tok", "REGISTRY_USER": "me"},
    )
    pub.lookup(pub.package())
    assert fetch.requests[-1][1]["Authorization"] == "Bearer tok"
    assert all("REGISTRY_PASSWORD" not in env for env in runner.envs)


@pytest.mark.parametrize(
    "text",
    [
        "Error: no signatures found",
        "Error: no matching signatures: none",
        "Error: no matching attestations",
        "ERROR: NO SIGNATURES FOUND",
    ],
)
def test_every_known_wording_of_an_unsigned_digest_counts_as_missing(
    tmp_path: Path, text: str
) -> None:
    runner = cosign(set(), error=text)
    pub = signer(tmp_path, runner)
    assert pub._verify(REFERENCE, False) is False


def test_another_verification_error_stops_without_signing(tmp_path: Path) -> None:
    runner = cosign(set(), error="Error: network down")
    pub = signer(tmp_path, runner)
    with pytest.raises(
        lcp.PublishError, match="verification failed: Error: network down"
    ):
        pub.sign_missing(SimpleNamespace(name="vilna-service"), DIGEST, DIGEST)
    assert runner.of("cosign", "sign") == []


def test_a_signing_failure_and_a_signature_that_does_not_verify_stop(
    tmp_path: Path,
) -> None:
    pkg = SimpleNamespace(name="vilna-service")
    with pytest.raises(lcp.PublishError, match="cosign sign failed: signing broke"):
        signer(tmp_path, cosign(set(), sign_fails=True)).sign_missing(
            pkg, DIGEST, DIGEST
        )
    runner = FakeRunner()
    runner.handlers["cosign"] = lambda argv: (
        result() if argv[1] == "sign" else result(1, "", "no signatures found")
    )
    with pytest.raises(lcp.PublishError, match="does not verify after signing"):
        signer(tmp_path, runner).sign_missing(pkg, DIGEST, DIGEST)


def test_a_digest_that_is_not_the_expected_one_is_never_signed(tmp_path: Path) -> None:
    runner = cosign(set())
    with pytest.raises(lcp.PublishError, match="not the expected one"):
        signer(tmp_path, runner).sign_missing(
            SimpleNamespace(name="vilna-service"), OTHER, DIGEST
        )
    assert runner.calls == []


def test_keyless_verification_pins_issuer_identity_and_repository(
    tmp_path: Path,
) -> None:
    runner = cosign({"keyless"})
    signer(tmp_path, runner)._verify(REFERENCE, True)
    argv = runner.calls[0]
    issuer = urllib.parse.urlsplit(argv[argv.index("--certificate-oidc-issuer") + 1])
    assert (issuer.scheme, issuer.hostname) == (
        "https",
        "token.actions.githubusercontent.com",
    )
    assert (
        argv[argv.index("--certificate-identity") + 1]
        == "https://example.invalid/wf@refs/heads/main"
    )
    assert argv[argv.index("--certificate-github-workflow-repository") + 1] == "o/r"


# --- publisher: the whole flow -----------------------------------------------


def flow(
    tmp: Path, lookups: list[Any], present: set[str] | None = None
) -> tuple[Any, FakeRunner]:
    runner = FakeRunner()
    cos = cosign(present if present is not None else set())
    runner.handlers["cosign"] = cos.handlers["cosign"]
    runner.handlers["helm"] = packager().handlers["helm"]
    fetch = Registry()
    fetch.on("/manifests/", *lookups)
    return publisher(tmp, runner, fetch), runner


def test_a_new_version_is_pushed_after_a_second_check_and_signed(
    tmp_path: Path,
) -> None:
    pub, runner = flow(tmp_path, [ABSENT])
    out = pub.publish()
    assert out == {"version": "0.4.0", "digest": DIGEST, "state": "pushed"}
    assert len(runner.of("helm", "push")) == 2  # scratch, then the registry
    assert len(runner.of("cosign", "sign")) == 2


def test_a_version_that_appears_before_the_push_is_not_overwritten(
    tmp_path: Path,
) -> None:
    pub, runner = flow(tmp_path, [ABSENT, present()])
    with pytest.raises(lcp.PublishError, match="appeared while this run was starting"):
        pub.publish()
    assert len(runner.of("helm", "push")) == 1  # only the scratch push


def test_a_pushed_manifest_that_differs_from_the_rebuild_stops(tmp_path: Path) -> None:
    pub, runner = flow(tmp_path, [ABSENT])
    digests = iter([DIGEST, OTHER])
    runner.handlers["helm"] = lambda argv: (
        helm_package(argv)
        if argv[1] == "package"
        else result(0, "", f"Digest: {next(digests)}\n")
    )
    with pytest.raises(lcp.PublishError, match="not the rebuilt manifest"):
        pub.publish()
    assert runner.of("cosign") == []


def test_an_existing_equal_version_is_resumed_without_a_push(tmp_path: Path) -> None:
    pub, runner = flow(tmp_path, [present()], present={"key", "keyless"})
    out = pub.publish()
    assert out["state"] == "published"
    assert len(runner.of("helm", "push")) == 1  # scratch only
    assert runner.of("cosign", "sign") == []


def test_an_existing_different_version_demands_a_bump_and_signs_nothing(
    tmp_path: Path,
) -> None:
    pub, runner = flow(tmp_path, [present(OTHER)])
    with pytest.raises(lcp.PublishError, match="bump version in .*Chart.yaml"):
        pub.publish()
    assert runner.of("cosign") == []


# --- installers and the CLI -------------------------------------------------------


def pins(tmp: Path, version: str = "3.1.6", sha: str | None = None) -> Path:
    data = b"binary"
    document = {
        "tools": {
            "cosign": {
                "version": version,
                "sha256": {"linux-amd64": sha or hashlib.sha256(data).hexdigest()},
            }
        },
        "build_images": {
            "registry": {"image": "registry", "tag": "3.0.0", "digest": DIGEST}
        },
    }
    path = tmp / "versions.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_install_cosign_verifies_the_pinned_sha256(tmp_path: Path) -> None:
    urls: list[str] = []

    def opener(url: str) -> bytes:
        urls.append(url)
        return b"binary"

    target = lcp.install_cosign(pins(tmp_path), tmp_path / "bin", opener)
    assert target.read_bytes() == b"binary" and target.stat().st_mode & 0o111
    assert urls == [
        "https://github.com/sigstore/cosign/releases/download/v3.1.6/cosign-linux-amd64"
    ]
    with pytest.raises(lcp.PublishError, match="does not match the pinned sha256"):
        lcp.install_cosign(pins(tmp_path, sha="0" * 64), tmp_path / "x", opener)
    with pytest.raises(lcp.PublishError, match="malformed"):
        lcp.install_cosign(pins(tmp_path, version="latest"), tmp_path / "x", opener)


def test_the_registry_image_is_the_pinned_reference(tmp_path: Path) -> None:
    assert lcp.registry_image(pins(tmp_path)) == f"registry:3.0.0@{DIGEST}"
    real = lcp.registry_image(ROOT / "platform" / "versions.yaml")
    assert real.startswith("registry:") and "@sha256:" in real


def test_the_cli_installs_prints_and_publishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(lcp, "_download", lambda url: b"binary")
    assert (
        lcp.main(
            [
                "install-cosign",
                "--pins",
                str(pins(tmp_path)),
                "--dest",
                str(tmp_path / "b"),
            ]
        )
        == 0
    )
    assert lcp.main(["registry-image", "--pins", str(pins(tmp_path))]) == 0
    assert f"registry:3.0.0@{DIGEST}" in capsys.readouterr().out

    seen: list[Any] = []

    class Fake:
        def __init__(self, cfg: Any) -> None:
            seen.append(cfg)

        def publish(self) -> dict[str, str]:
            return {"version": "0.4.0", "digest": DIGEST, "state": "pushed"}

    monkeypatch.setattr(lcp, "Publisher", Fake)
    output = tmp_path / "out"
    argv = [
        "publish",
        "--chart-dir",
        "c",
        "--work",
        "w",
        "--registry",
        "r",
        "--scratch",
        "s",
        "--public-key",
        "k",
        "--plain-http",
        "--no-keyless",
        "--identity",
        "i",
        "--repository",
        "o/r",
        "--packages-org",
        "org",
        "--github-output",
        str(output),
    ]
    assert lcp.main(argv) == 0
    cfg = seen[0]
    assert (cfg.plain_http, cfg.keyless, cfg.packages_org) == (True, False, "org")
    assert (
        output.read_text(encoding="utf-8")
        == f"version=0.4.0\ndigest={DIGEST}\nstate=pushed\n"
    )
    assert lcp.main(argv[:-2]) == 0  # no --github-output
    assert "state=pushed" in capsys.readouterr().out


def test_the_cli_turns_errors_into_one_annotation_and_exit_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Failing:
        def __init__(self, cfg: Any) -> None:
            return None

        def publish(self) -> dict[str, str]:
            raise lcp.PublishError("bump version\x1b")

    monkeypatch.setattr(lcp, "Publisher", Failing)
    argv = [
        "publish",
        "--chart-dir",
        "c",
        "--work",
        "w",
        "--registry",
        "r",
        "--scratch",
        "s",
        "--public-key",
        "k",
    ]
    assert lcp.main(argv) == 1
    assert capsys.readouterr().err == "::error::bump version\n"
    assert lcp.main(["registry-image", "--pins", str(tmp_path / "missing.yaml")]) == 1


# --- the registry lags right after it creates a package -----------------------

LAG = f'Error: failed to perform "Tag" on destination: {DIGEST}: not found'


def to_ghcr(target: str) -> bool:
    """Whether a ``helm push`` goes to GHCR and not to the scratch registry."""
    return target == "oci://ghcr.io/vilnacrm-org/charts"


def lagging_flow(tmp: Path, lags: int, lookups: list[Any]) -> tuple[Any, FakeRunner]:
    """A publish whose registry push fails with the tag error ``lags`` times."""
    pub, runner = flow(tmp, lookups)
    package = runner.handlers["helm"]
    pushes: list[str] = []

    def helm(argv: list[str]) -> SimpleNamespace:
        if argv[1] == "push" and to_ghcr(argv[3]):
            pushes.append(argv[3])
            if len(pushes) <= lags:
                return result(1, "", f"Pushed: x\n{LAG}")
        return package(argv)

    runner.handlers["helm"] = helm
    pub.pause = lambda seconds: runner.calls.append(["sleep", str(seconds)])
    return pub, runner


def test_a_lagging_tag_is_repeated_with_growing_pauses_and_reports_one_digest(
    tmp_path: Path,
) -> None:
    pub, runner = lagging_flow(tmp_path, 3, [ABSENT])
    out = pub.publish()
    assert out == {"version": "0.4.0", "digest": DIGEST, "state": "pushed"}
    assert [c[1] for c in runner.calls if c[0] == "sleep"] == ["5", "15", "45"]
    assert len([c for c in runner.of("helm", "push") if to_ghcr(c[3])]) == 4


def test_a_persistent_tag_error_fails_after_four_attempts(tmp_path: Path) -> None:
    pub, runner = lagging_flow(tmp_path, 9, [ABSENT])
    with pytest.raises(lcp.PublishError, match="failed after 4 attempts"):
        pub.publish()
    assert len([c for c in runner.of("helm", "push") if to_ghcr(c[3])]) == 4
    assert runner.of("cosign") == []


def test_a_tag_that_landed_meanwhile_with_this_manifest_is_accepted(
    tmp_path: Path,
) -> None:
    pub, runner = lagging_flow(tmp_path, 9, [ABSENT, ABSENT, present()])
    assert pub.publish()["state"] == "pushed"
    assert len([c for c in runner.of("helm", "push") if to_ghcr(c[3])]) == 1


def test_a_tag_that_appears_with_other_content_is_never_overwritten(
    tmp_path: Path,
) -> None:
    other = "sha256:" + "9" * 64
    pub, runner = lagging_flow(tmp_path, 9, [ABSENT, ABSENT, present(other)])
    with pytest.raises(lcp.PublishError, match="appeared with a different manifest"):
        pub.publish()
    assert len([c for c in runner.of("helm", "push") if to_ghcr(c[3])]) == 1


def test_other_push_failures_are_not_repeated(tmp_path: Path) -> None:
    pub, runner = lagging_flow(tmp_path, 0, [ABSENT])
    helm = runner.handlers["helm"]
    runner.handlers["helm"] = lambda argv: (
        result(1, "", "Error: denied") if to_ghcr(argv[-1]) else helm(argv)
    )
    with pytest.raises(lcp.PublishError, match="helm push failed: Error: denied"):
        pub.publish()
    assert len(runner.of("helm", "push")) == 2
