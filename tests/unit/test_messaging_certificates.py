"""How the certificates and passwords of the stores get into their namespaces."""

from __future__ import annotations

import base64
import http.client
import json
import re
import types
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ADDONS = ROOT / "platform/addons"
SCRIPT = ADDONS / "kafka/files/tls-copy.py"
STORES = ("kafka", "valkey")

# Not an import: that would leave a __pycache__ in a chart whose content is pinned.
tls_copy: Any = types.ModuleType("tls_copy")
exec(compile(SCRIPT.read_text("utf-8"), str(SCRIPT), "exec"), tls_copy.__dict__)  # noqa: S102  # nosec B102

SOURCE = "/api/v1/namespaces/cert-manager/secrets/kafka-tls"
TARGET = "/api/v1/namespaces/kafka-test/secrets/kafka-tls"
DATA = {
    key: base64.b64encode(key.encode()).decode() for key in ("ca.crt", *tls_copy.KEYS)
}


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


class Answer:
    def __init__(self, status: int, body: Any) -> None:
        self.status, self.body = status, body

    def read(self) -> bytes:
        return json.dumps(self.body).encode()


class Api:
    """The API server: it keeps the requests and gives the prepared answers."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, str, Any, dict[str, str]]] = []
        self.closed = 0

    def __call__(self) -> Any:
        return self

    def request(self, method: str, path: str, body: Any, headers: Any) -> None:
        self.calls.append((method, path, body and json.loads(body), headers))

    def getresponse(self) -> Any:
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def pod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "token").write_text("pod-token\n", encoding="utf-8")
    (tmp_path / "namespace").write_text("kafka-test", encoding="utf-8")
    monkeypatch.setattr(tls_copy, "ACCOUNT", tmp_path)
    monkeypatch.setenv("SOURCE_NAMESPACE", "cert-manager")
    monkeypatch.setenv("SECRET_NAME", "kafka-tls")
    return tmp_path


def test_the_copy_takes_the_three_files_and_nothing_else(
    pod: Path, capsys: Any
) -> None:
    source = {
        "metadata": {"annotations": {"cert-manager.io/issuer-name": "private-ca"}},
        "data": {**DATA, "more": "eA=="},
    }
    api = Api(Answer(200, source), Answer(201, {}))
    assert tls_copy.main(api) == 0
    read, write = api.calls
    assert read[:3] == ("GET", SOURCE, None)
    assert write[:2] == ("PATCH", f"{TARGET}?fieldManager=tls-copy&force=true")
    assert write[3]["Content-Type"] == "application/apply-patch+yaml"
    assert write[2] == {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "kubernetes.io/tls",
        "metadata": {"name": "kafka-tls", "namespace": "kafka-test"},
        "data": {key: DATA[key] for key in tls_copy.KEYS},
    }
    assert read[3]["Authorization"] == "Bearer pod-token" and api.closed == 2
    out = capsys.readouterr()
    assert "the certificate in kafka-test is up to date" in out.out
    assert not [value for value in DATA.values() if value in out.out + out.err]


@pytest.mark.parametrize(
    ("answers", "want"),
    [
        ([Answer(404, {})], f"GET {SOURCE}: status 404"),
        ([ConnectionRefusedError()], f"GET {SOURCE}: ConnectionRefusedError"),
        ([Answer(200, {})], "the certificate has no ca.crt, tls.crt, tls.key yet"),
        (
            [Answer(200, {"data": {**DATA, "tls.key": ""}})],
            "the certificate has no tls.key yet",
        ),
        ([Answer(200, {"data": DATA}), Answer(403, {})], "status 403"),
    ],
)
def test_a_failed_copy_says_why_and_shows_no_content(
    pod: Path, capsys: Any, answers: list[Any], want: str
) -> None:
    assert tls_copy.main(Api(*answers)) == 1
    err = capsys.readouterr().err
    assert want in err and "pod-token" not in err
    assert not [value for value in DATA.values() if value in err]


def test_the_connection_trusts_only_the_authority_of_the_cluster(
    pod: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = {}
    context = object()

    def trust(cafile: str) -> object:
        seen["cafile"] = cafile
        return context

    def connect(host: str, port: int, **more: Any) -> str:
        seen.update(host=host, port=port, **more)
        return "connection"

    monkeypatch.setattr(tls_copy.ssl, "create_default_context", trust)
    monkeypatch.setattr(http.client, "HTTPSConnection", connect)
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.43.0.1")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")
    assert tls_copy.connection() == "connection"
    assert seen == {
        "cafile": str(pod / "ca.crt"),
        "host": "10.43.0.1",
        "port": 443,
        "timeout": tls_copy.TIMEOUT_SECONDS,
        "context": context,
    }


def test_the_copy_of_the_databases_differs_only_by_the_label_for_the_operator() -> None:
    text = (ADDONS / "databases/files/tls-copy.py").read_text("utf-8")
    code = text.split('"""', 2)[2]
    label = 'LABELS = {"cnpg.io/reload": "true"}\n'
    assert label in code
    same = code.replace(label, "").replace(', "labels": LABELS', "")
    assert same == SCRIPT.read_text("utf-8").split('"""', 2)[2]


@pytest.mark.parametrize("path", ["files/tls-copy.py", "templates/tls-copy.yaml"])
def test_both_stores_have_the_same_copy(path: str) -> None:
    kafka, valkey = ((ADDONS / name / path).read_text("utf-8") for name in STORES)
    assert kafka == valkey


def test_cert_manager_and_the_stores_agree_on_the_names() -> None:
    entries = load("platform/addons/cert-manager/values-test.yaml")["storeCertificates"]
    *stores, database = entries
    assert [item["commonName"] for item in stores] == list(STORES)
    for item in stores:
        name = item["commonName"]
        store = load(f"platform/addons/{name}/values.yaml")
        test = load(f"platform/addons/{name}/values-test.yaml")
        assert item["name"] == store["secrets"]["tls"]
        assert item["namespace"] == test["namespace"]
        assert test["tlsCopy"] == {"enabled": True}
        assert store["tlsCopy"]["enabled"] is False
        assert all(f".{test['namespace']}.svc" in host for host in item["dnsNames"])
    # The operator checks the server by these names too, so none may be missing.
    values = load("platform/addons/databases/values.yaml")
    assert database["name"] == values["cluster"]["certificate"]["secret"]
    assert database["namespace"] == "databases"
    services = ("pg-rw", "pg-ro", "pg-r", "pg-pooler")
    ends = ("", ".databases", ".databases.svc", ".databases.svc.cluster.local")
    assert database["dnsNames"] == [f"{name}{end}" for name in services for end in ends]


# The order of docs/kafka.md, "Turn it on". Each step alone breaks something, so a pull
# request that takes it too early fails here.


def values_of(root: Path, name: str, env: str) -> dict[str, Any]:
    """The values of one add-on in ``env``, the first level merged."""
    base = yaml.safe_load((root / name / "values.yaml").read_text("utf-8"))
    own = yaml.safe_load((root / name / f"values-{env}.yaml").read_text("utf-8"))
    return {**base, **own}


def store_needs(root: Path, env: str, there: set[str]) -> dict[str, Any]:
    """What Kafka and Valkey need when they are on, and whether it is there."""
    needs: dict[str, Any] = {}
    for name, gap in (("kafka", "admin"), ("valkey", "acl")):
        store = values_of(root, name, env)
        if store["enabled"]:
            needs |= {
                f"{name} needs its namespace": store["namespace"] in there,
                f"{name} needs sealed.{gap}": store["sealed"][gap],
                f"{name} needs its certificate": store["tlsCopy"]["enabled"],
            }
            if store.get("exporter", {}).get("enabled"):
                needs[f"{name} needs sealed.exporter"] = store["sealed"].get("exporter")
            for other in ("sealed-secrets", "cert-manager"):
                on = values_of(root, other, env)["enabled"]
                needs[f"{name} needs {other}"] = on
    certificate = values_of(root, "databases", env)["cluster"].get("certificate", {})
    if certificate.get("enabled"):
        issuer = values_of(root, "cert-manager", env)
        made = {item["namespace"] for item in issuer.get("storeCertificates", [])}
        needs["databases needs its certificate"] = (
            issuer["enabled"] and "databases" in made
        )
    return needs


def safe_cert_manager(root: Path) -> bool:
    """Whether the chart and every image have the fix, not only the umbrella."""
    chart = yaml.safe_load((root / "cert-manager/Chart.yaml").read_text("utf-8"))
    values = (root / "cert-manager/values.yaml").read_text("utf-8")
    versions = [chart["dependencies"][0]["version"]]
    versions += re.findall(r"^ +tag: (v[0-9.]+)", values, re.MULTILINE)
    numbers = [tuple(map(int, item[1:].split("."))) for item in versions]
    return len(numbers) >= 5 and min(numbers) >= (1, 21, 4)


def tenant_needs(root: Path, env: str, tenant: dict[str, Any]) -> dict[str, Any]:
    """What a service that is on in ``env`` needs, and whether it is there."""
    name = tenant["name"]
    needs: dict[str, Any] = {}
    platform = yaml.safe_load((root.parent / "tenancy/values.yaml").read_text("utf-8"))
    # A class leads to the namespace of a store: `valkey-history` is in `valkey` too.
    classes = (platform["classes"][item] for item in tenant["egress"])
    reached = {item["namespace"] for item in classes if "namespace" in item}
    if tenant["kafka"]:
        needs["kafka"] = values_of(root, "kafka", env)["enabled"]
    if "databases" in reached:
        values = values_of(root, "databases", env)
        on = values["enabled"] and values["cluster"].get("enabled", False)
        needs["the cluster of databases"] = on
        if values["cluster"].get("certificate", {}).get("enabled"):
            authority = platform["authorities"].get("databases", {}).get(env)
            needs[f"authorities.databases.{env}"] = authority
    if "valkey" in reached:
        needs["valkey"] = values_of(root, "valkey", env)["enabled"]
    # Without it the ConfigMap <store>-ca is missing and no pod of the service starts.
    for store in set(STORES) & reached:
        needs[f"authorities.{store}.{env}"] = platform["authorities"][store][env]
    if {"databases", "valkey"} & reached:
        needs["sealed-secrets"] = values_of(root, "sealed-secrets", env)["enabled"]
    controller = f"argo-rollouts-{name}"
    if (root / controller).is_dir():
        needs[controller] = values_of(root, controller, env)["enabled"]
    return {f"tenant {name} needs {what}": there for what, there in needs.items()}


def order_problems(root: Path, env: str) -> list[str]:
    """What is on in ``env`` before the things that it needs."""
    entries = values_of(root, "namespaces", env)["namespaces"]
    there = {name for name, entry in entries.items() if entry["enabled"]}
    known = load("platform/addons/namespaces/values.yaml")["namespaces"]
    needs = store_needs(root, env, there)
    sealed = values_of(root, "sealed-secrets", env)
    if sealed["enabled"]:
        for name in sealed["sealed-secrets"]["additionalNamespaces"]:
            needs[f"sealed-secrets needs {name}"] = name in there or name not in known
    if values_of(root, "cert-manager", env)["enabled"]:
        needs["cert-manager needs its namespace"] = "cert-manager" in there
        needs["cert-manager before 1.21.4 has CVE-2026-97054"] = safe_cert_manager(root)
    for path in (root.parent / "tenancy/tenants").glob("*.yaml"):
        tenant = yaml.safe_load(path.read_text("utf-8"))["tenant"]
        if tenant.get("deploy", {}).get(env):
            needs |= tenant_needs(root, env, tenant)
    return sorted(text for text, there in needs.items() if not there)


@pytest.mark.parametrize("env", ["test", "prod"])
def test_nothing_is_on_before_what_it_needs(env: str) -> None:
    assert order_problems(ADDONS, env) == []


def test_the_order_is_checked(tmp_path: Path) -> None:
    tmp_path = tmp_path / "addons"
    names = ("namespaces", "sealed-secrets", "cert-manager", "databases", *STORES)
    for name in names:
        (tmp_path / name).mkdir(parents=True)
        for file in ("values.yaml", "values-test.yaml"):
            text = (ADDONS / name / file).read_text("utf-8")
            (tmp_path / name / file).write_text(text, "utf-8")

    def edit(name: str, **changes: Any) -> None:
        path = tmp_path / name / "values-test.yaml"
        path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **changes}))

    # Everything off, whatever the committed values say.
    off: dict[str, Any] = {"enabled": False}
    edit("namespaces", namespaces={})
    for name in names[1:]:
        edit(name, **off)
    edit("kafka", sealed={"admin": ""})
    edit("databases", cluster={"enabled": False})
    chart = tmp_path / "cert-manager/Chart.yaml"
    old = "version: 1.21.4\ndependencies: [{version: v1.21.3}]\n"
    chart.write_text(old, "utf-8")
    safe = "enabled: true\n" + "".join(
        f"image{number}:\n  tag: v1.21.4\n" for number in range(4)
    )
    one_old = safe.replace("v1.21.4", "v1.21.3", 1)
    (tmp_path / "cert-manager/values.yaml").write_text(one_old, "utf-8")
    edit("kafka", enabled=True)
    assert order_problems(tmp_path, "test") == [
        "kafka needs cert-manager",
        "kafka needs its namespace",
        "kafka needs sealed-secrets",
        "kafka needs sealed.admin",
    ]
    edit("sealed-secrets", enabled=True)
    edit("cert-manager", enabled=True)
    found = order_problems(tmp_path, "test")
    assert "sealed-secrets needs valkey-test" in found
    assert "cert-manager needs its namespace" in found
    on = {"enabled": True}
    stores = (f"{name}-test" for name in STORES)
    spaces = (
        *("api-gateway-secrets", "cert-manager", "databases", "observability"),
        *stores,
    )
    edit("namespaces", namespaces=dict.fromkeys(spaces, on))
    edit("kafka", sealed={"admin": "AgBmaXh0dXJl"})
    want = ["cert-manager before 1.21.4 has CVE-2026-97054"]
    assert order_problems(tmp_path, "test") == want
    chart.write_text(old.replace("v1.21.3", "v1.21.4"), "utf-8")
    assert order_problems(tmp_path, "test") == want
    images = tmp_path / "cert-manager/values.yaml"
    images.write_text(safe, "utf-8")
    assert order_problems(tmp_path, "test") == []
    sealed = {"admin": "AgBmaXh0dXJl"}
    for gap in (sealed, {**sealed, "exporter": ""}):
        edit("kafka", exporter=on, sealed=gap)
        assert order_problems(tmp_path, "test") == ["kafka needs sealed.exporter"]
    edit("kafka", sealed={**sealed, "exporter": "AgBleHBvcnRlcg"})
    assert order_problems(tmp_path, "test") == []
    tenants = tmp_path.parent / "tenancy/tenants"
    tenants.mkdir(parents=True)
    tenant: dict[str, Any] = {"name": "x", "kafka": True, "egress": []}
    tenant["deploy"] = {"test": True, "prod": False}
    (tenants / "x.yaml").write_text(yaml.safe_dump({"tenant": tenant}), "utf-8")
    classes = load("platform/tenancy/values.yaml")["classes"]
    none, known = (
        {
            "classes": classes,
            "authorities": {name: {"test": pem, "prod": ""} for name in STORES},
        }
        for pem in ("", "PEM")
    )
    authorities = tmp_path.parent / "tenancy/values.yaml"
    authorities.write_text(yaml.safe_dump(known), "utf-8")
    assert order_problems(tmp_path, "test") == []
    edit("kafka", enabled=False)
    assert order_problems(tmp_path, "test") == ["tenant x needs kafka"]
    tenant |= {"kafka": False, "egress": ["databases", "valkey-history"]}
    (tenants / "x.yaml").write_text(yaml.safe_dump({"tenant": tenant}), "utf-8")
    controller = tmp_path / "argo-rollouts-x"
    controller.mkdir()
    for file in ("values.yaml", "values-test.yaml"):
        (controller / file).write_text("enabled: false\n", "utf-8")
    edit("sealed-secrets", enabled=False)
    edit("databases", enabled=True, cluster={"enabled": False})
    assert order_problems(tmp_path, "test") == [
        "tenant x needs argo-rollouts-x",
        "tenant x needs sealed-secrets",
        "tenant x needs the cluster of databases",
        "tenant x needs valkey",
    ]
    known_on = {"enabled": True, "certificate": {"enabled": True}}
    edit("databases", cluster=known_on)
    edit("cert-manager", storeCertificates=[])
    found = order_problems(tmp_path, "test")
    assert "databases needs its certificate" in found
    assert "tenant x needs authorities.databases.test" in found
    edit("cert-manager", storeCertificates=[{"namespace": "databases"}])
    assert "databases needs its certificate" not in order_problems(tmp_path, "test")
    edit("databases", cluster={"enabled": True})
    authorities.write_text(yaml.safe_dump(none), "utf-8")
    assert "tenant x needs authorities.valkey.test" in order_problems(tmp_path, "test")
    authorities.write_text(yaml.safe_dump(known), "utf-8")
    edit("argo-rollouts-x", **on)
    assert order_problems(tmp_path, "test") == [
        "tenant x needs sealed-secrets",
        "tenant x needs valkey",
    ]
