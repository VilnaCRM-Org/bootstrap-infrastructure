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


def looks_sealed(value: str) -> bool:
    """Base64 with room for the RSA part, 512 bytes, that every sealed value starts with."""
    return re.fullmatch(r"[A-Za-z0-9+/]{684,}=*", value) is not None


@pytest.mark.parametrize("env", ENVIRONMENTS)
def test_no_raw_token_is_committed_also_while_the_relay_is_off(env: str) -> None:
    values = load(f"platform/addons/flags/values-{env}.yaml")
    value = values.get("retriever", {}).get("encryptedToken") or ""
    # No value in the message: it could be the token.
    assert value == "" or looks_sealed(value), "not a sealed value"


def test_a_token_of_github_does_not_look_sealed() -> None:
    assert not looks_sealed("github_pat_" + "a" * 700)
    assert not looks_sealed("0" * 40)
    assert looks_sealed("Ag" + "A" * 750 + "==")


def switch_inputs(env: str) -> dict[str, Any]:
    register = load("docs/registers/secret-rotation.json")["rotations"]
    return {
        "relay": load(f"platform/addons/flags/values-{env}.yaml"),
        "spaces": load(f"platform/addons/namespaces/values-{env}.yaml")["namespaces"],
        "sealed": load(f"platform/addons/sealed-secrets/values-{env}.yaml"),
        "metrics": load(f"platform/addons/observability/values-{env}.yaml"),
        "token": next(i for i in register if i["name"] == "flags/flags-github"),
    }


def not_ready(given: dict[str, Any]) -> list[str]:
    """What is missing for a relay that is on (docs/feature-flags.md, "Switch on")."""
    if not given["relay"]["enabled"]:
        return []
    sealed, metrics = given["sealed"], given["metrics"]
    targets = {item["namespace"]: item["ports"] for item in metrics["targets"]}
    operator = metrics.get("victoria-metrics-operator", {})
    checks = {
        "sealed token": given["relay"]["retriever"].get("encryptedToken"),
        "rotation dates": given["token"]["class"] != "planned",
        "namespace": given["spaces"].get("flags", {}).get("enabled"),
        "Sealed Secrets": sealed["enabled"],
        "unsealing": "flags" in sealed["sealed-secrets"]["additionalNamespaces"],
        "rules": "flags" in metrics.get("watch", []),
        "operator": "flags" in operator.get("watchNamespaces", []),
        "targets": targets.get("flags") == [1032, 9102],
    }
    return [name for name, done in checks.items() if not done]


@pytest.mark.parametrize("env", ENVIRONMENTS)
def test_our_relay_goes_on_only_with_everything_it_needs(env: str) -> None:
    assert not_ready(switch_inputs(env)) == []


def test_every_missing_part_of_the_switch_is_named() -> None:
    ready: dict[str, Any] = {
        "relay": {"enabled": True, "retriever": {"encryptedToken": "c2VhbGVk"}},
        "spaces": {"flags": {"enabled": True}},
        "sealed": {
            "enabled": True,
            "sealed-secrets": {"additionalNamespaces": ["flags"]},
        },
        "metrics": {
            "watch": ["flags"],
            "victoria-metrics-operator": {"watchNamespaces": ["flags"]},
            "targets": [{"namespace": "flags", "ports": [1032, 9102]}],
        },
        "token": {"class": "personal-token"},
    }
    assert not_ready(ready) == []
    bare: dict[str, Any] = {
        "relay": {"enabled": True, "retriever": {}},
        "spaces": {},
        "sealed": {"enabled": False, "sealed-secrets": {"additionalNamespaces": []}},
        "metrics": {"targets": []},
        "token": {"class": "planned"},
    }
    assert len(not_ready(bare)) == 8


def test_only_test_has_the_namespace() -> None:
    """It comes before the rights in it (docs/feature-flags.md, "Switch on")."""
    on = [
        env
        for env in ENVIRONMENTS
        if load(f"platform/addons/namespaces/values-{env}.yaml")["namespaces"]
        .get("flags", {})
        .get("enabled")
    ]
    assert on == ["test"]


def test_user_service_reaches_the_relay_of_test() -> None:
    """The class has no namespace with -test, because each cluster has one relay."""
    chosen = load("platform/tenancy/values.yaml")["classes"]["flags"]
    assert chosen["shared"] is True
    tenant = load("platform/tenancy/tenants/user-service.yaml")["tenant"]
    assert "flags" in tenant["egress"]
    values = load("platform/addons/flags/values-test.yaml")
    assert values["environment"] == "test"
    assert values["retriever"]["sources"] == [
        {
            "repository": "VilnaCRM-Org/user-service",
            "branch": "main",
            "path": "deploy/flags/test.yaml",
        }
    ]


def test_the_public_host_stays_closed() -> None:
    """No route in the chart, no right to write one, and no listener of the edge."""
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
            assert "flags" not in item["namespaces"]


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
