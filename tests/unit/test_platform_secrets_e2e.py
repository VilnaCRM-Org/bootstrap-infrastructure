"""The e2e phase of Sealed Secrets and cert-manager against a scripted cluster."""

from __future__ import annotations

import base64
import importlib
import json
import struct
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from test_platform_tree_support import ROOT, load, pt

se = importlib.import_module("platform_secrets_e2e")
pe = importlib.import_module("platform_edge")
SHA = "a" * 40
ENDPOINTS = {"subsets": [{"addresses": [{"ip": "172.18.0.2"}]}]}


def done(argv: list[str], out: str = "", code: int = 0, err: str = "") -> Any:
    return subprocess.CompletedProcess(argv, code, out, err)


def unseal(pem: str, namespace: str, sealed: str) -> bytes:
    """What the controller does with strict scope."""
    raw = base64.b64decode(sealed)
    (size,) = struct.unpack(">H", raw[:2])
    key: Any = serialization.load_pem_private_key(pem.encode(), None)
    oaep = padding.OAEP(
        padding.MGF1(hashes.SHA256()),
        hashes.SHA256(),
        f"{namespace}/{se.PROBE}".encode(),
    )
    session = key.decrypt(raw[2 : 2 + size], oaep)
    return AESGCM(session).decrypt(bytes(12), raw[2 + size :], None)


class Cluster:
    """A fake kubectl and git; the attributes break one behaviour each."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.now = 0.0
        self.calls: list[list[str]] = []
        self.nodes = [{"usage": {}}]
        self.access: dict[str, bool] = {}
        self.logs: dict[str, str] = {}
        self.stops = True
        self.own_key = False
        self.renews = False
        self.scope = True
        self.other_value = ""
        self.unseals = True
        self.key: dict[str, Any] = {}
        self.sealed: dict[str, str] = {}
        self.secrets: dict[str, str] = {}
        self.starts = 0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def runner(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append(argv)
        if argv[0] == "git":
            return done(argv, f"{SHA}\n")
        args = argv[3:]
        space = args[args.index("--namespace") + 1] if "--namespace" in args else ""
        text = " ".join(args)
        if "create" in args:
            return done(argv, self.review(json.loads(kwargs["input_text"])))
        if "apply" in args:
            self.apply(json.loads(kwargs["input_text"]))
        elif "delete pods" in text:
            self.restart()
        elif "delete secret" in text:
            del self.secrets[space]
        elif "logs" in args:
            name = next(item for item in args if item.startswith("deployment/"))
            return done(argv, self.logs.get(name.partition("/")[2], "started\n"))
        elif "get" in args:
            return done(argv, self.get(space, text))
        return done(argv)

    def get(self, space: str, text: str) -> str:
        answers: dict[str, Callable[[], str]] = {
            "--raw": lambda: json.dumps({"items": self.nodes}),
            "get endpoints": lambda: json.dumps(ENDPOINTS),
            "get pods -o json": lambda: json.dumps({"items": [self.pod()]}),
            "get secrets": self.key_names,
            "get secret ": lambda: self.secret(space),
            "get sealedsecret ": lambda: self.condition(space),
            "get application": lambda: json.dumps(self.application()),
        }
        found = (answer for part, answer in answers.items() if part in text)
        return next(found, lambda: "")()

    def condition(self, space: str) -> str:
        state = {"type": "Synced", "status": str(space in self.secrets)}
        return json.dumps({"status": {"conditions": [state]}})

    def application(self) -> Any:
        status = {
            "sync": {"status": "Synced", "revision": SHA},
            "health": {"status": "Healthy"},
        }
        names = ("namespaces", "sealed-secrets")
        items = [{"metadata": {"name": name}, "status": status} for name in names]
        return {"items": items}

    def review(self, item: Any) -> str:
        spec = item["spec"]
        attributes = spec["resourceAttributes"]
        account = spec["user"].partition("serviceaccount:")[2]
        want = next(
            case[0]
            for case in se.ACCESS
            if case[1:]
            == (
                account,
                attributes["verb"],
                attributes["resource"],
                attributes["namespace"],
            )
        )
        name = account.partition(":")[2]
        return json.dumps({"status": {"allowed": self.access.get(name, want)}})

    def apply(self, listed: Any) -> None:
        for item in listed["items"]:
            meta = item["metadata"]
            if item["kind"] == "Secret":
                assert meta["namespace"] == "kube-system"
                self.key = item
            else:
                self.sealed[meta["namespace"]] = item["spec"]["encryptedData"]["value"]
                self.unseal(meta["namespace"])

    def restart(self) -> None:
        self.starts += 1
        for namespace in self.sealed:
            self.unseal(namespace)

    def unseal(self, namespace: str) -> None:
        pem = self.key["stringData"]["tls.key"]
        where = namespace if self.scope else se.HOME
        try:
            value = unseal(pem, where, self.sealed[namespace]).decode()
        except ValueError:
            return
        if self.unseals:
            self.secrets[namespace] = self.other_value or value

    def pod(self) -> Any:
        state = {"restartCount": int(self.stops), "state": {"running": {}}}
        return {"status": {"containerStatuses": [state]}}

    def key_names(self) -> str:
        if not self.key:
            return "sealed-secrets-keyabc/1/1\n" if self.own_key else ""
        names = f"{self.key['metadata']['name']}/uid/7\n"
        if self.renews and self.starts > 1:
            names += "sealed-secrets-keyabc/2/9\n"
        return names

    def secret(self, namespace: str) -> str:
        if namespace not in self.secrets:
            return ""
        data = base64.b64encode(self.secrets[namespace].encode()).decode()
        return json.dumps({"data": {"value": data}})

    def run(self, cluster: str = "k3d") -> int:
        argv = ["e2e", "--cluster", cluster, "--kubectl", "kc", "--kubeconfig", "cfg"]
        argv += ["--repo", str(ROOT), "--root", str(self.root), "--timeout", "10"]
        deps = pe.Deps(self.runner, self.sleep, lambda: self.now)
        return int(se.main(argv, deps))


@pytest.fixture
def cluster(tmp_path: Path) -> Cluster:
    for addon in ("namespaces", "sealed-secrets"):
        path = f"platform/addons/{addon}/values-local.yaml"
        target = tmp_path / path
        target.parent.mkdir(parents=True)
        target.write_text(yaml.safe_dump(load(ROOT, path)), encoding="utf-8")
    return Cluster(tmp_path)


def test_the_phase_proves_the_key_and_the_scope(cluster: Cluster, capsys: Any) -> None:
    assert cluster.run() == 0
    out = capsys.readouterr().out
    for line in (
        "metrics-server of k3s measures the node",
        "without a sealing key the controller stops and makes none",
        "a SealedSecret unseals in cert-manager",
        "its copy does not unseal in observability",
        "a new controller unseals the SealedSecret that exists already",
        "the sealing key is the same single object as before",
        "passed on k3d",
    ):
        assert f"secrets: {line}\n" in out
    assert cluster.starts == 2
    values = yaml.safe_load(
        (cluster.root / "platform/addons/sealed-secrets/values-local.yaml").read_text()
    )
    assert values["enabled"] is True
    assert values["apiServer"] == {"cidrs": ["172.18.0.2/32"]}
    # Neither the key nor the value reaches the output or a command line.
    shown = out + json.dumps(cluster.calls)
    assert "PRIVATE KEY" not in shown
    assert not any(value in shown for value in cluster.secrets.values())


def test_kind_ships_no_metrics_server(cluster: Cluster, capsys: Any) -> None:
    assert cluster.run("kind") == 0
    assert "metrics-server skipped" in capsys.readouterr().out
    assert not [call for call in cluster.calls if "--raw" in call]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"nodes": []}, "timed out: metrics-server measures a node"),
        (
            {"logs": {"cert-manager": "x\nsecrets is Forbidden: no\n"}},
            "cert-manager was refused something: secrets is Forbidden: no",
        ),
        ({"stops": False}, "timed out: the controller stops without a key"),
        ({"own_key": True}, "the controller made a sealing key of its own"),
        (
            {"access": {"sealed-secrets-controller": True}},
            "access sealed-secrets-controller create secrets in kube-system: True, exp",
        ),
        (
            {"access": {"cert-manager-cainjector": True}},
            "access cert-manager-cainjector list secrets in all namespaces: True",
        ),
        ({"unseals": False}, "timed out: the SealedSecret unseals in cert-manager"),
        ({"other_value": "x"}, "the Secret holds another value than the sealed one"),
        ({"scope": False}, "timed out: the copy fails in observability"),
        ({"renews": True}, "the sealing key changed: ['sealing-key-bootstrap/uid/7']"),
    ],
)
def test_each_wrong_behaviour_fails_the_phase(
    cluster: Cluster, capsys: Any, change: dict[str, Any], message: str
) -> None:
    for name, value in change.items():
        setattr(cluster, name, value)
    assert cluster.run() == 1
    assert f"secrets e2e failed: {message}" in capsys.readouterr().err


def test_a_copy_that_reports_a_failure_but_unseals_fails(
    cluster: Cluster, capsys: Any, monkeypatch: Any
) -> None:
    cluster.scope = False
    monkeypatch.setattr(se, "_refused", lambda *_: True)
    assert cluster.run() == 1
    want = "a SealedSecret of cert-manager unsealed in observability"
    assert want in capsys.readouterr().err


def test_a_broken_kubectl_is_a_tool_error(cluster: Cluster, capsys: Any) -> None:
    real = cluster.runner

    def runner(argv: list[str], **kwargs: Any) -> Any:
        if "logs" in argv or "wide" in argv:
            return done(argv, "", 1, "Unable to connect")
        return real(argv, **kwargs)

    cluster.runner = runner  # type: ignore[method-assign]
    assert cluster.run("kind") == 3
    found = capsys.readouterr()
    assert "Unable to connect" in found.err
    assert "secrets: no diagnostics: " in found.out


def test_the_sealing_certificate_must_be_rsa() -> None:
    class Certificate:
        def public_key(self) -> Any:
            return ec.generate_private_key(ec.SECP256R1()).public_key()

    with pytest.raises(pt.UsageError, match="needs an RSA key"):
        se.seal(Certificate(), "a", "b", b"c")


def test_the_probe_names_match_the_first_boot_and_the_chart() -> None:
    boot = (ROOT / "scripts/k3s_first_boot.py").read_text(encoding="utf-8")
    assert f'"name": "{se.KEY_NAME}"' in boot and f'"{se.KEY_LABEL}": "active"' in boot
    values = load(ROOT, "platform/addons/sealed-secrets/values.yaml")["sealed-secrets"]
    assert values["fullnameOverride"] == se.CONTROLLER
    assert {se.HOME, se.OTHER} <= set(values["additionalNamespaces"])
