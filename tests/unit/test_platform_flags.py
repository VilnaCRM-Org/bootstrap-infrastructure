"""The add-on flags (issue 331): its metric script and its shared contracts."""

from __future__ import annotations

import http.client
import http.server
import os
import re
import signal
import threading
import types
from collections.abc import Iterator
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

ADDON = ROOT / "platform/addons/flags"
PROXY = "platform/addons/flags-public"
ENVIRONMENTS = ("local", "test", "prod")


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def load_script() -> Any:
    """Load the script without a ``__pycache__``, which changes the chart digest."""
    path = ADDON / "files/refresh_metrics.py"
    module = types.ModuleType("flags_refresh_metrics")
    exec(compile(path.read_text(encoding="utf-8"), path, "exec"), module.__dict__)
    return module


script = load_script()


# ------------------------------------------------------------------- the metric


class Info(http.server.BaseHTTPRequestHandler):
    """/info of the relay."""

    body = b""
    status = 200

    def do_GET(self) -> None:
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *_args: object) -> None:
        """Write nothing."""


def serve(handler: type[http.server.BaseHTTPRequestHandler]) -> Any:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture(name="port")
def fixture_port(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    relay, metrics = serve(Info), serve(script.Handler)
    monkeypatch.setattr(script, "RELAY", f"127.0.0.1:{relay.server_port}")
    yield metrics.server_port
    for server in (relay, metrics):
        server.shutdown()
        server.server_close()


def get(port: int, path: str = "/metrics") -> tuple[int, str]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", path)
    answer = connection.getresponse()
    result = answer.status, answer.read().decode()
    connection.close()
    return result


def test_the_date_of_the_last_read_becomes_a_metric(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nine digits, as the relay writes them.
    body = b'{"cacheRefresh":"2026-12-23T20:34:43.861859445Z"}'
    monkeypatch.setattr(Info, "body", body)
    status, text = get(port)
    assert status == 200
    assert text.splitlines()[-1] == "flags_last_refresh_timestamp_seconds 1798058084"
    assert "# TYPE flags_last_refresh_timestamp_seconds gauge" in text


@pytest.mark.parametrize(
    "body", [b"", b"{}", b"[]", b'{"cacheRefresh":null}', b'{"cacheRefresh":"soon"}']
)
def test_without_a_date_there_is_no_metric(
    body: bytes, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Info, "body", body)
    assert get(port)[0] == 503


def test_an_error_status_gives_no_metric(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Info, "body", b'{"cacheRefresh": "2026-12-23T10:00:00Z"}')
    assert get(port)[0] == 200
    monkeypatch.setattr(Info, "status", 500)
    assert get(port)[0] == 503


def test_a_relay_that_is_gone_gives_no_metric(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(script, "RELAY", "127.0.0.1:1")
    assert get(port)[0] == 503


def test_only_the_metric_is_served(port: int) -> None:
    assert get(port, "/info")[0] == 404


def test_the_script_ends_when_the_pod_stops() -> None:
    before = signal.getsignal(signal.SIGTERM)
    # Without the handler of the script the signal must not end the test run.
    signal.signal(signal.SIGTERM, lambda *_args: pytest.fail("no handler"))
    timer = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    try:
        with pytest.raises(SystemExit) as ended:
            script.main(port=0)
    finally:
        timer.cancel()
        signal.signal(signal.SIGTERM, before)
    assert ended.value.code == 0


# --------------------------------------------------------------- shared contracts


def test_the_relay_is_where_the_egress_class_points() -> None:
    chosen = load("platform/tenancy/values.yaml")["classes"]["flags"]
    config = (ADDON / "templates/_helpers.tpl").read_text(encoding="utf-8")
    assert chosen["namespace"] == ADDON.name
    assert chosen["ports"] == [1031]
    assert "  port: 1031\n" in config


def test_the_relay_reaches_no_address_that_a_service_may_not_reach() -> None:
    tenancy = load("platform/tenancy/values.yaml")
    refused = [*tenancy["classes"]["external"]["except"]]
    refused += tenancy["cluster"]["nodeCidrs"]
    values = load("platform/addons/flags/values.yaml")
    assert values["networkPolicy"]["externalExcept"] == refused


def test_it_is_off_everywhere() -> None:
    assert load("platform/addons/flags/values.yaml")["enabled"] is False
    for env in ENVIRONMENTS:
        assert load(f"platform/addons/flags/values-{env}.yaml")["enabled"] is False
        spaces = load(f"platform/addons/namespaces/values-{env}.yaml")["namespaces"]
        assert not spaces.get("flags", {}).get("enabled", False)


def test_the_public_host_stays_closed() -> None:
    """The relay has no route and no right to write one, and no cluster has the proxy."""
    for template in (ADDON / "templates").iterdir():
        assert "HTTPRoute" not in template.read_text(encoding="utf-8"), template.name
    project = load("platform/projects/addon-flags.yaml")["spec"]
    kinds = {item["kind"] for item in project["namespaceResourceWhitelist"]}
    assert not kinds & {"HTTPRoute", "Ingress", "Role", "RoleBinding", "Secret"}
    assert "clusterResourceWhitelist" not in project
    for env in ENVIRONMENTS:
        listeners = load(f"platform/addons/edge/values-{env}.yaml")["gateway"]
        for item in listeners["listeners"].values():
            assert not item["hostname"].startswith("flags.")
            assert not {"flags", "flags-public"} & set(item["namespaces"])
        proxy = {**load(f"{PROXY}/values.yaml"), **load(f"{PROXY}/values-{env}.yaml")}
        assert proxy["enabled"] is False
        relay = load(f"platform/addons/flags/values-{env}.yaml")
        assert "publicProxy" not in relay
        spaces = load(f"platform/addons/namespaces/values-{env}.yaml")["namespaces"]
        assert not spaces.get("flags-public", {}).get("enabled", False)
    base = load("platform/addons/flags/values.yaml")
    assert base["publicProxy"] == {"enabled": False}


def test_the_proxy_passes_the_paths_that_the_tunnel_passes() -> None:
    """One list in two places: pulumi/clusters and the proxy (S3.10)."""
    code = (ROOT / "pulumi/clusters/_zero_trust.py").read_text(encoding="utf-8")
    tunnel = re.search(r'^OFREP_PATH = r"(.+)\$"$', code, re.M)
    config = (ROOT / PROXY / "files/nginx.conf").read_text(encoding="utf-8")
    proxy = re.search(r"location ~ (\S+)\\z \{", config)
    assert tunnel and proxy and tunnel[1] == proxy[1]


def test_the_proxy_refuses_every_field_that_forces_a_variant() -> None:
    """docs/experiments.md: a server sets these fields, never a browser."""
    config = (ROOT / PROXY / "files/nginx.conf").read_text(encoding="utf-8")
    refused = re.search(r"~\*\\+\|\\\"\(([a-z|-]+)\)", config)
    assert refused
    assert set(refused[1].split("|")) == {"qa", "qa-agents", "gofeatureflag"}
    guide = (ROOT / "docs/experiments.md").read_text(encoding="utf-8")
    assert "**The server sets `qa`, `qa-agents` and `gofeatureflag`, never" in guide


def test_the_proxy_has_a_namespace_without_a_secret_and_a_tested_image() -> None:
    project = load("platform/projects/addon-flags-public.yaml")["spec"]
    kinds = {item["kind"] for item in project["namespaceResourceWhitelist"]}
    assert not kinds & {"Secret", "SealedSecret", "Role", "Certificate"}
    assert "clusterResourceWhitelist" not in project
    image = load(f"{PROXY}/values.yaml")["image"]
    pin = load("platform/versions.yaml")["addons"]["flags-public"]["images"]
    assert pin == [
        {"name": image["repository"], "tag": image["tag"], "digest": image["digest"]}
    ]
    tested = f"{image['repository']}:{image['tag']}@{image['digest']}"
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert f"UPTIME_PROXY_IMAGE = {tested}\n" in makefile
    assert "tests/fixtures/platform/flags-public:/test:ro" in makefile


def test_it_has_no_rights_in_the_cluster() -> None:
    assert "flags" not in pt.ADDON_CLUSTER_KINDS
    assert "flags" not in pt.ADDON_EXTRA_NAMESPACES
    assert "flags" not in pt.RBAC_PINNED


def test_every_flag_of_the_disposable_clusters_has_its_two_variations() -> None:
    values = load("platform/addons/flags/values-local.yaml")
    text = values["retriever"]["definitions"]["example"]
    flags = yaml.safe_load(text)
    assert set(flags) == {"example.enabled", "example.dark"}
    for flag in flags.values():
        assert flag["variations"] == {"on": True, "off": False}


def test_the_proof_uses_the_pinned_images() -> None:
    pins = load("platform/versions.yaml")["addons"]["flags"]["images"]
    python = next(pin for pin in pins if pin["name"].endswith("/python"))
    reference = f"{python['name']}:{python['tag']}@{python['digest']}"
    proof = ROOT / "tests/k3d/flags"
    code = (proof / "prove.py").read_text(encoding="utf-8")
    pinned = re.findall(r'"(docker\.io/[^"]+)"\s+"(@sha256:[0-9a-f]{64})"', code)
    assert len(pinned) == code.count("docker.io/") == 3
    assert reference in ["".join(parts) for parts in pinned]
    scene = (proof / "scene.yaml").read_text(encoding="utf-8")
    images = re.findall(r"image: (.+)", scene)
    assert images == [f'"@{{images.{name}}}"' for name in ("python", "kafka", "vector")]
