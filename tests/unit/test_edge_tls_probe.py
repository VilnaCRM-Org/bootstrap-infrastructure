"""Unit tests for the read-only edge TLS probe (issue 691); no network."""

from __future__ import annotations

import http.client
import json
import ssl
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import edge_tls_probe as probe  # noqa: E402

HOST = "example.test"


def _getter(
    status: int = 301,
    location: str | None = f"https://{HOST}/x",
    body: bytes = b"",
    hsts: str | None = None,
) -> Any:
    def get(host: str, path: str, secure: bool) -> Any:
        headers: dict[str, str] = {}
        if secure:
            if hsts is not None:
                headers["strict-transport-security"] = hsts
            return 200, headers, b"ok"
        if location is not None:
            headers["location"] = location
        return status, headers, body

    return get


def _shaker(tls11: Any = None, tls12: Any = "h2") -> Any:
    def shake(host: str, version: str) -> Any:
        result = tls11 if version == "TLSv1_1" else tls12
        if isinstance(result, Exception):
            raise result
        return result

    return shake


@pytest.mark.parametrize("status", [301, 308])
def test_redirect_passes(status: int) -> None:
    assert probe.check_redirect(HOST, _getter(status))["ok"] is True


def test_redirect_accepts_the_stub_with_the_analytics_script() -> None:
    assert probe.check_redirect(HOST, _getter(body=b"x" * 534))["ok"] is True


@pytest.mark.parametrize(
    "getter",
    [
        _getter(200),
        _getter(302),
        _getter(location=None),
        _getter(location=f"http://{HOST}/x"),
        _getter(location=f"https://{HOST}/other"),
        _getter(body=b"x" * (probe.MAX_BODY_BYTES + 1)),
    ],
)
def test_redirect_failures(getter: Any) -> None:
    assert probe.check_redirect(HOST, getter)["ok"] is False


def test_tls11_refused_and_accepted_and_skipped() -> None:
    assert probe.check_tls11_refused(HOST, _shaker(tls11=None))["ok"] is True
    assert probe.check_tls11_refused(HOST, _shaker(tls11="h2"))["ok"] is False
    skipped = probe.check_tls11_refused(HOST, _shaker(tls11=ValueError("x")))
    assert skipped["ok"] is False  # fails closed: AC2 was never tested
    assert skipped["skipped"] == "x"


@pytest.mark.parametrize(
    ("alpn", "ok"), [("h2", True), ("http/1.1", False), ("", False), (None, False)]
)
def test_tls12_alpn(alpn: Any, ok: bool) -> None:
    assert probe.check_tls12_h2(HOST, _shaker(tls12=alpn))["ok"] is ok


def test_tls12_unsupported_locally_fails() -> None:
    result = probe.check_tls12_h2(HOST, _shaker(tls12=ValueError("x")))
    assert result == {"name": "tls12-h2", "ok": False, "alpn": None}


def test_hsts_is_info_only() -> None:
    present = probe.hsts_info(HOST, _getter(hsts="max-age=1"))
    assert present["ok"] is True
    assert present["info"] is True
    assert present["value"] == "max-age=1"
    assert probe.hsts_info(HOST, _getter())["info"] is False


@pytest.mark.parametrize("error", [OSError("x"), http.client.HTTPException("x")])
def test_hsts_unreachable_never_fails(error: Exception) -> None:
    def broken(host: str, path: str, secure: bool) -> Any:
        raise error

    assert probe.hsts_info(HOST, broken) == {
        "name": "hsts",
        "ok": True,
        "info": "unreachable",
    }


def test_run_probe_ok_and_failed() -> None:
    good = probe.run_probe(HOST, _getter(), _shaker())
    assert good["ok"] is True
    assert [c["name"] for c in good["checks"]] == [
        "http-redirect",
        "tls11-refused",
        "tls12-h2",
        "hsts",
    ]
    assert probe.run_probe(HOST, _getter(200), _shaker())["ok"] is False


def test_main_exit_codes_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert probe.main(["--host", HOST], _getter(), _shaker()) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert probe.main(["--host", HOST], _getter(200), _shaker()) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_main_reports_a_network_error(capsys: pytest.CaptureFixture[str]) -> None:
    def broken(host: str, path: str, secure: bool) -> Any:
        raise OSError("down")

    assert probe.main(["--host", HOST], broken, _shaker()) == 1
    assert json.loads(capsys.readouterr().out) == {
        "host": HOST,
        "ok": False,
        "error": "OSError",
    }


# ---------------------------------------------------- real helpers, faked sockets


class _Response:
    status = 301

    def getheaders(self) -> list[tuple[str, str]]:
        return [("Location", "https://example.test/x")]

    def read(self, amount: int) -> bytes:
        return b"b" * min(amount, 3)


class _Connection:
    closed = False

    def __init__(self, host: str, timeout: int) -> None:
        self.host = host

    def request(self, method: str, path: str) -> None:
        self.path = path

    def getresponse(self) -> _Response:
        return _Response()

    def close(self) -> None:
        _Connection.closed = True


@pytest.mark.parametrize("secure", [True, False])
def test_http_get_uses_the_right_connection(
    monkeypatch: pytest.MonkeyPatch, secure: bool
) -> None:
    monkeypatch.setattr(probe.http.client, "HTTPSConnection", _Connection)
    monkeypatch.setattr(probe.http.client, "HTTPConnection", _Connection)
    _Connection.closed = False
    status, headers, body = probe.http_get(HOST, "/x", secure)
    assert (status, headers, body) == (
        301,
        {"location": "https://example.test/x"},
        b"bbb",
    )
    assert _Connection.closed is True


class _Tls:
    def __init__(self, alpn: str | None) -> None:
        self.alpn = alpn

    def __enter__(self) -> _Tls:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def selected_alpn_protocol(self) -> str | None:
        return self.alpn


class _Context:
    def __init__(self, alpn: str | None, error: Exception | None = None) -> None:
        self.alpn = alpn
        self.error = error

    def wrap_socket(self, raw: Any, server_hostname: str) -> _Tls:
        if self.error:
            raise self.error
        return _Tls(self.alpn)


def _patch_network(
    monkeypatch: pytest.MonkeyPatch, context: _Context, connect_error: bool = False
) -> None:
    def connect(address: Any, timeout: int) -> _Tls:
        if connect_error:
            raise OSError("refused")
        return _Tls(None)

    monkeypatch.setattr(probe, "_context", lambda: context)
    monkeypatch.setattr(probe.socket, "create_connection", connect)


@pytest.mark.parametrize(("alpn", "expected"), [("h2", "h2"), (None, "")])
def test_tls12_handshake_success(
    monkeypatch: pytest.MonkeyPatch, alpn: str | None, expected: str
) -> None:
    _patch_network(monkeypatch, _Context(alpn))
    assert probe.handshake(HOST, "TLSv1_2") == expected


def test_tls12_handshake_tls_failure_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_network(monkeypatch, _Context(None, ssl.SSLError("x")))
    assert probe.handshake(HOST, "TLSv1_2") is None


@pytest.mark.parametrize("reset", [False, True])
def test_tls12_handshake_network_error_is_raised(
    monkeypatch: pytest.MonkeyPatch, reset: bool
) -> None:
    error = ConnectionResetError("reset") if reset else None
    _patch_network(monkeypatch, _Context(None, error), connect_error=not reset)
    with pytest.raises(OSError):
        probe.handshake(HOST, "TLSv1_2")


def test_context_is_verifying_tls12_only_with_alpn() -> None:
    context = probe._context()
    assert context.minimum_version == context.maximum_version == ssl.TLSVersion.TLSv1_2
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_main_reports_a_tls11_network_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert probe.main(["--host", HOST], _getter(), _shaker(tls11=OSError("dns"))) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "OSError"


# ------------------------------------------- TLS 1.1 through openssl s_client

ACCEPTED = "CONNECTION ESTABLISHED\nProtocol version: TLSv1.1\n"
REFUSED = "error:0A00042E:SSL routines:tlsv1 alert protocol version\n"


def test_openssl_argv_is_fixed_and_tls11_only() -> None:
    argv = probe.openssl_tls11_argv(HOST)
    assert argv[:2] == ["openssl", "s_client"]
    assert argv[argv.index("-connect") + 1] == f"{HOST}:443"
    assert argv[argv.index("-servername") + 1] == HOST
    assert "-tls1_1" in argv
    assert not any(item.startswith("-tls1_2") or item == "-tls1_3" for item in argv)


@pytest.mark.parametrize(
    ("code", "output", "expected"),
    [
        (0, ACCEPTED, ""),
        (1, REFUSED, None),
        (1, "error:0A000102:SSL routines::unsupported protocol", None),
        (1, "ssl3_get_record:wrong version number", None),
        (1, "sslv3 alert handshake failure", None),
    ],
)
def test_classify_tls11(code: int, output: str, expected: str | None) -> None:
    assert probe.classify_tls11(code, output) == expected


@pytest.mark.parametrize(
    ("code", "output"),
    [
        (1, "s_client: Unknown option: -tls1_1"),
        (1, "error: no ciphers available"),
        (1, "write:errno=104"),
        (1, "read:errno=110"),
        (127, "error while loading shared libraries: libssl.so.3"),
        (0, "CONNECTION ESTABLISHED"),
        (0, REFUSED),
    ],
)
def test_classify_tls11_unproven_fails_closed(code: int, output: str) -> None:
    with pytest.raises(ValueError, match="not proven"):
        probe.classify_tls11(code, output)


def test_classify_tls11_local_inability_is_skipped() -> None:
    with pytest.raises(ValueError, match="TLS 1.1"):
        probe.classify_tls11(1, "error: no protocols available")


@pytest.mark.parametrize(
    "output",
    [
        "BIO_lookup_ex: Name or service not known\nconnect:errno=22",
        "connect: Connection refused",
        "Network is unreachable",
    ],
)
def test_classify_tls11_network_error_is_raised(output: str) -> None:
    with pytest.raises(OSError, match="network error"):
        probe.classify_tls11(1, output)


class _Completed:
    def __init__(self, code: int, out: str, err: str = "") -> None:
        self.returncode, self.stdout, self.stderr = code, out, err


def test_tls11_handshake_runs_openssl_without_a_request() -> None:
    seen: dict[str, Any] = {}

    def runner(argv: list[str], **kwargs: Any) -> _Completed:
        seen.update(argv=argv, **kwargs)
        return _Completed(1, "", REFUSED)

    assert probe.tls11_handshake(HOST, runner) is None
    assert seen["argv"] == probe.openssl_tls11_argv(HOST)
    assert seen["input"] == ""
    assert seen["check"] is False
    assert seen["timeout"] == probe.TIMEOUT_SECONDS


@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (FileNotFoundError("openssl"), ValueError),
        (subprocess.TimeoutExpired(["openssl"], 10), OSError),
    ],
)
def test_tls11_handshake_runner_errors(error: Exception, raised: type) -> None:
    def runner(argv: list[str], **kwargs: Any) -> _Completed:
        raise error

    with pytest.raises(raised):
        probe.tls11_handshake(HOST, runner)


def test_handshake_dispatches_tls11_to_openssl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe, "tls11_handshake", lambda host: f"tls11:{host}")
    assert probe.handshake(HOST, "TLSv1_1") == f"tls11:{HOST}"


CLOUDFLARE_HEADERS = {"server": "cloudflare", "cf-ray": "1-TBS"}


def _waf_getter(status: int, headers: dict[str, str] | None = None) -> Any:
    base = _getter()
    found = CLOUDFLARE_HEADERS if headers is None else headers

    def get(host: str, path: str, secure: bool) -> Any:
        if path == probe.WAF_PROBE_PATH:
            assert secure is True
            return status, found, b""
        return base(host, path, secure)

    return get


@pytest.mark.parametrize(("status", "ok"), [(403, True), (200, False), (404, False)])
def test_waf_probe_requires_a_block(status: int, ok: bool) -> None:
    assert probe.check_waf_blocks(HOST, _waf_getter(status)) == {
        "name": "waf-blocks",
        "ok": ok,
        "status": status,
        "byCloudflare": True,
    }


@pytest.mark.parametrize(
    "headers", [{}, {"server": "nginx", "cf-ray": "1"}, {"server": "cloudflare"}]
)
def test_waf_probe_needs_a_cloudflare_block(headers: dict[str, str]) -> None:
    result = probe.check_waf_blocks(HOST, _waf_getter(403, headers))
    assert result["ok"] is False
    assert result["byCloudflare"] is False


def test_waf_probe_is_opt_in(capsys: pytest.CaptureFixture[str]) -> None:
    assert probe.main(["--host", HOST], _waf_getter(200), _shaker()) == 0
    names = [c["name"] for c in json.loads(capsys.readouterr().out)["checks"]]
    assert "waf-blocks" not in names
    assert probe.main(["--host", HOST, "--waf"], _waf_getter(200), _shaker()) == 1
    assert probe.main(["--host", HOST, "--waf"], _waf_getter(403), _shaker()) == 0


def test_waf_probe_target_never_resolves() -> None:
    assert "probe.invalid" in probe.WAF_PROBE_PATH.replace("%2E", ".")
