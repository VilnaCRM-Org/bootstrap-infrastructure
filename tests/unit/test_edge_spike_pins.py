"""Pins, manifest rendering and TLS fixtures of the k3d edge harness (H-1)."""

from __future__ import annotations

import base64
import datetime
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _k8s_edge_spike_pins as pins_module  # noqa: E402
import _k8s_edge_spike_tls as tls  # noqa: E402
from _k8s_edge_spike_pins import (  # noqa: E402
    HARNESS_ROOT,
    PARAMETERS_REF_ERROR,
    RUNTIME_REDACTED,
    PinError,
    assert_image_pinned,
    assert_no_parameters_ref,
    image_references,
    load_pins,
    manifest_path,
    parse_documents,
    pin,
    pin_int,
    pin_text,
    render_all,
    render_file,
    render_values,
    substitute,
    template_paths,
    values_paths,
)
from edge_spike_fakes import fake_pins, shared_certs  # noqa: E402


def committed_pins() -> dict:
    return load_pins(HARNESS_ROOT / "versions.json")


def copy_harness(tmp_path: Path) -> Path:
    root = tmp_path / "edge-spike"
    shutil.copytree(HARNESS_ROOT, root)
    return root


def test_committed_pins_render_every_manifest_with_pinned_images():
    rendered = render_all(HARNESS_ROOT, committed_pins())
    names = [manifest.name for manifest in rendered]
    assert "10-gateway.yaml" in names and "30-routes.yaml" in names
    for manifest in rendered:
        assert "@{" not in manifest.text
        assert ":latest" not in manifest.text
        assert manifest.documents
    fixtures = next(m for m in rendered if m.name == "90-tls-fixtures.yaml")
    assert RUNTIME_REDACTED in fixtures.text
    assert "PRIVATE KEY" not in "".join(m.text for m in rendered)


def test_committed_values_files_render_with_pinned_images():
    pins = committed_pins()
    for path in values_paths(HARNESS_ROOT):
        name = str(path.relative_to(HARNESS_ROOT / "values"))
        text = render_values(HARNESS_ROOT, pins, name, None)
        assert "@{" not in text
        assert ":latest" not in text


def test_gateway_listener_ports_and_class():
    rendered = render_file(
        HARNESS_ROOT / "manifests" / "10-gateway.yaml", committed_pins(), None
    )
    gateway = rendered.documents[0]
    assert gateway["spec"]["gatewayClassName"] == "traefik"
    assert "infrastructure" not in gateway["spec"]
    listeners = gateway["spec"]["listeners"]
    ports = {listener["name"]: listener["port"] for listener in listeners}
    assert ports == {"http": 8000, "https": 8443, "tls-passthrough": 8444}


def test_routes_remove_forwarded_on_apps_and_website():
    rendered = render_file(
        HARNESS_ROOT / "manifests" / "30-routes.yaml", committed_pins(), None
    )
    by_name = {doc["metadata"]["name"]: doc for doc in rendered.documents}
    for name in ("apps", "website"):
        rule = by_name[name]["spec"]["rules"][0]
        assert rule["filters"] == [
            {
                "type": "RequestHeaderModifier",
                "requestHeaderModifier": {"remove": ["Forwarded"]},
            }
        ]
    assert "filters" not in by_name["website-hijack"]["spec"]["rules"][0]


def test_base_values_shape():
    pins = committed_pins()
    rendered = render_values(HARNESS_ROOT, pins, "traefik-base.yaml", None)
    values = yaml.safe_load(rendered)
    assert values["image"]["tag"] == (
        f"v3.8.3@{pin_text(pins, 'traefik.image_digest')}"
    )
    assert values["providers"]["kubernetesGateway"] == {
        "enabled": True,
        "gatewayClass": "traefik",
    }
    assert values["gatewayClass"] == {"enabled": True, "name": "traefik"}
    assert values["gateway"]["enabled"] is False
    assert values["service"]["spec"]["type"] == "ClusterIP"
    assert values["deployment"]["replicas"] == 2
    assert values["podDisruptionBudget"] == {"enabled": True, "minAvailable": 1}
    assert values["ports"]["web"]["http"]["aliasHeadersStrategy"] == "delete"
    assert values["ports"]["websecure"]["http"]["aliasHeadersStrategy"] == "delete"
    assert values["ports"]["tlspass"]["port"] == 8444
    assert "forwardedHeaders" not in values


def test_overlays_exist_for_every_client_switch():
    names = {
        str(path.relative_to(HARNESS_ROOT / "values"))
        for path in values_paths(HARNESS_ROOT)
    }
    assert names == {
        "traefik-base.yaml",
        "overlays/loadbalancer.yaml",
        "overlays/lb-local.yaml",
        "overlays/hostport.yaml",
        "overlays/proxy-protocol.yaml",
    }
    hostport = yaml.safe_load(
        render_values(HARNESS_ROOT, committed_pins(), "overlays/hostport.yaml", None)
    )
    assert hostport["updateStrategy"]["rollingUpdate"]["maxSurge"] == 0
    lb_local = yaml.safe_load(
        render_values(HARNESS_ROOT, committed_pins(), "overlays/lb-local.yaml", None)
    )
    assert lb_local["service"]["spec"]["externalTrafficPolicy"] == "Local"
    proxy = render_values(
        HARNESS_ROOT,
        committed_pins(),
        "overlays/proxy-protocol.yaml",
        {"tunnel_cidr": "203.0.113.77/32"},
    )
    assert "203.0.113.77/32" in proxy
    redacted = render_values(
        HARNESS_ROOT, committed_pins(), "overlays/proxy-protocol.yaml", None
    )
    assert RUNTIME_REDACTED in redacted


def test_render_values_rejects_missing_file_and_non_mapping(tmp_path):
    (tmp_path / "values").mkdir()
    with pytest.raises(PinError, match="values file not found"):
        render_values(tmp_path, {}, "missing.yaml", None)
    (tmp_path / "values" / "list.yaml").write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(PinError, match="must be a YAML mapping"):
        render_values(tmp_path, {}, "list.yaml", None)
    (tmp_path / "values" / "bad.yaml").write_text("a: [\n", encoding="utf-8")
    with pytest.raises(PinError, match="invalid YAML"):
        render_values(tmp_path, {}, "bad.yaml", None)


def test_render_values_checks_image_fields(tmp_path):
    (tmp_path / "values").mkdir()
    path = tmp_path / "values" / "x.yaml"
    path.write_text("extraContainers:\n  - image: nginx\n", encoding="utf-8")
    with pytest.raises(PinError, match="x.yaml: image nginx has no tag"):
        render_values(tmp_path, {}, "x.yaml", None)
    path.write_text("extraContainers:\n  - image: nginx:1.2\n", encoding="utf-8")
    assert "nginx:1.2" in render_values(tmp_path, {}, "x.yaml", None)


def test_values_paths_requires_files(tmp_path):
    (tmp_path / "values" / "overlays").mkdir(parents=True)
    with pytest.raises(PinError, match="no values files"):
        values_paths(tmp_path)


def test_parameters_ref_is_refused_at_render_time(tmp_path):
    document = {
        "kind": "Gateway",
        "spec": {"infrastructure": {"parametersRef": {"name": "x"}}},
    }
    with pytest.raises(PinError, match=PARAMETERS_REF_ERROR):
        assert_no_parameters_ref(document, "fixture.yaml")
    manifest = (
        "apiVersion: gateway.networking.k8s.io/v1\n"
        "kind: Gateway\n"
        "metadata:\n  name: edge\n"
        "spec:\n"
        "  gatewayClassName: traefik\n"
        "  infrastructure:\n"
        "    parametersRef:\n"
        "      group: x.dev\n      kind: X\n      name: edge-clusterip\n"
        "  listeners: []\n"
    )
    path = tmp_path / "gateway.yaml"
    path.write_text(manifest, encoding="utf-8")
    with pytest.raises(PinError, match=PARAMETERS_REF_ERROR):
        render_file(path, {}, None)
    assert_no_parameters_ref({"kind": "ConfigMap"}, "f")
    assert_no_parameters_ref({"kind": "Gateway", "spec": "not-a-mapping"}, "f")
    assert_no_parameters_ref({"kind": "Gateway", "spec": {}}, "f")
    assert_no_parameters_ref({"kind": "Gateway", "spec": {"infrastructure": {}}}, "f")


def test_rewritten_gateway_passes_the_parameters_ref_guard():
    rendered = render_file(
        HARNESS_ROOT / "manifests" / "10-gateway.yaml", committed_pins(), None
    )
    assert rendered.documents


def test_traefik_image_and_digest_pins_are_checked():
    pins = fake_pins()
    pins["traefik"]["image"] = "traefik:latest"
    with pytest.raises(PinError, match="traefik.image"):
        render_all(HARNESS_ROOT, pins)

    pins = fake_pins()
    pins["traefik"]["image_digest"] = "sha256:short"
    with pytest.raises(PinError, match="traefik.image_digest"):
        render_all(HARNESS_ROOT, pins)

    pins = fake_pins()
    pins["traefik"]["image_digest"] = "md5:" + "0" * 64
    with pytest.raises(PinError, match="traefik.image_digest"):
        render_all(HARNESS_ROOT, pins)


def test_committed_pins_carry_a_sha256_for_every_download():
    pins = committed_pins()
    for key in (
        "tools.k3d.sha256",
        "tools.kubectl.sha256",
        "tools.helm.sha256",
        "gateway_api.sha256",
        "gateway_api.experimental_sha256",
        "argo_rollouts.sha256",
        "gatewayapi_plugin.sha256",
        "traefik.chart.sha256",
    ):
        value = pin_text(pins, key)
        assert len(value) == 64 and int(value, 16) >= 0
    assert pins["tools"]["kubectl"]["url"] == (
        f"https://dl.k8s.io/release/{pins['tools']['kubectl']['version']}"
        "/bin/linux/amd64/kubectl"
    )
    assert pins["tools"]["helm"]["url"] == (
        f"https://get.helm.sh/{pins['tools']['helm']['asset']}"
    )
    assert pins["probe"]["weight_sigma"] == 3
    for key in pins_module.DIGEST_PIN_KEYS:
        assert "@sha256:" in pin_text(pins, key)
    assert pins["traefik"]["image_digest"].startswith("sha256:")
    assert len(pins["traefik"]["image_digest"]) == len("sha256:") + 64
    assert pins["traefik"]["chart"]["repo"] == "https://traefik.github.io/charts"
    assert pins["traefik"]["chart"]["name"] == "traefik"
    assert pins["traefik"]["chart"]["version"] == "43.3.1"
    assert pins["traefik"]["gateway_class"] == "traefik"


def test_plugin_configmap_and_rollout_steps_use_the_pins():
    pins = committed_pins()
    rbac = render_file(HARNESS_ROOT / "manifests" / "70-rollouts-rbac.yaml", pins, None)
    config = next(doc for doc in rbac.documents if doc["kind"] == "ConfigMap")
    assert pins["gatewayapi_plugin"]["sha256"] in config["data"]["trafficRouterPlugins"]
    role = next(doc for doc in rbac.documents if doc["kind"] == "ClusterRole")
    assert [rule["resources"] for rule in role["rules"]] == [["httproutes"]]
    rollout = render_file(HARNESS_ROOT / "manifests" / "60-rollout.yaml", pins, None)
    for document in rollout.documents:
        steps = document["spec"]["strategy"]["canary"]["steps"]
        assert steps == [
            {"setWeight": 25},
            {"pause": {}},
            {"setWeight": 50},
            {"pause": {}},
            {"setWeight": 100},
            {"pause": {}},
        ]


def test_no_role_or_rolebinding_grants_configmap_access():
    """The Gateway API plugin v0.18.0 only needs httproutes RBAC (ClusterRole),
    not the namespaced ConfigMap write access T6 removed."""
    rendered = render_all(HARNESS_ROOT, committed_pins())
    for manifest in rendered:
        for document in manifest.documents:
            if document.get("kind") not in ("Role", "RoleBinding"):
                continue
            assert document["metadata"]["name"] != "edge-spike-rollouts-plugin-state", (
                manifest.name,
                document["metadata"],
            )
            if document["kind"] == "Role":
                resources = {
                    resource
                    for rule in document["rules"]
                    for resource in rule.get("resources", [])
                }
                assert "configmaps" not in resources, (manifest.name, document)


def _pod_specs(documents):
    """Yield every pod template spec embedded in a rendered manifest's documents."""
    for document in documents:
        kind = document.get("kind")
        if kind == "Pod":
            yield document["spec"]
        elif kind in ("Deployment", "Rollout"):
            yield document["spec"]["template"]["spec"]


def test_every_container_limit_sets_cpu_and_memory():
    rendered = render_all(HARNESS_ROOT, committed_pins())
    checked = []
    for manifest in rendered:
        for pod_spec in _pod_specs(manifest.documents):
            for container in pod_spec.get("containers", []):
                limits = container.get("resources", {}).get("limits")
                if limits is None:
                    continue
                assert "cpu" in limits, (manifest.name, container["name"])
                assert "memory" in limits, (manifest.name, container["name"])
                checked.append((manifest.name, container["name"]))
    assert ("20-backends.yaml", "whoami") in checked
    assert ("60-rollout.yaml", "whoami") in checked
    assert ("60-rollout.yaml", "nginx") in checked
    assert ("25-probe-pods.yaml", "curl") in checked
    assert len(checked) >= 6


def test_pod_security_context_runasgroup_above_10000_when_runasuser_set():
    rendered = render_all(HARNESS_ROOT, committed_pins())
    checked = 0
    for manifest in rendered:
        for pod_spec in _pod_specs(manifest.documents):
            security = pod_spec.get("securityContext")
            if not security or "runAsUser" not in security:
                continue
            run_as_group = security.get("runAsGroup")
            assert run_as_group is not None, manifest.name
            assert run_as_group > 10000, (manifest.name, run_as_group)
            checked += 1
    assert checked >= 4


def test_probe_pods_run_as_uid_and_gid_above_10000():
    probes = render_file(
        HARNESS_ROOT / "manifests" / "25-probe-pods.yaml", committed_pins(), None
    )
    pods = [doc for doc in probes.documents if doc["kind"] == "Pod"]
    assert len(pods) == 2
    for pod in pods:
        security = pod["spec"]["securityContext"]
        assert security["runAsUser"] > 10000
        assert security["runAsGroup"] > 10000


def test_load_pins_rejects_missing_invalid_and_non_object(tmp_path):
    with pytest.raises(PinError, match="not found"):
        load_pins(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(PinError, match="not valid JSON"):
        load_pins(bad)
    bad.write_text("[]", encoding="utf-8")
    with pytest.raises(PinError, match="JSON object"):
        load_pins(bad)


def test_pin_lookup_names_the_missing_or_null_key():
    pins = {"a": {"b": None, "c": "", "d": "x", "n": 3, "t": True, "l": [1]}}
    with pytest.raises(PinError, match="missing pin: a.z"):
        pin(pins, "a.z")
    with pytest.raises(PinError, match="missing pin: a.d.e"):
        pin(pins, "a.d.e")
    with pytest.raises(PinError, match="pin a.b is not set"):
        pin(pins, "a.b")
    with pytest.raises(PinError, match="pin a.c is not set"):
        pin(pins, "a.c")
    assert pin_text(pins, "a.n") == "3"
    with pytest.raises(PinError, match="string or integer"):
        pin_text(pins, "a.t")
    with pytest.raises(PinError, match="string or integer"):
        pin_text(pins, "a.l")
    assert pin_int(pins, "a.n") == 3
    for key in ("a.t", "a.d"):
        with pytest.raises(PinError, match="positive integer"):
            pin_int(pins, key)
    with pytest.raises(PinError, match="positive integer"):
        pin_int({"z": 0}, "z")


def test_null_sha_pin_fails_closed_with_the_key_named():
    pins = fake_pins()
    pins["gatewayapi_plugin"]["sha256"] = None
    with pytest.raises(PinError, match="gatewayapi_plugin.sha256 is not set"):
        render_all(HARNESS_ROOT, pins)


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("nginx", "has no tag"),
        ("registry:5000/nginx", "has no tag"),
        ("a/b:latest", "latest"),
    ],
)
def test_images_without_tag_or_latest_are_rejected(reference, message):
    with pytest.raises(PinError, match=message):
        assert_image_pinned(reference, "src")


def test_pinned_and_digest_images_are_accepted():
    assert_image_pinned("registry:5000/a/b:1.2", "src")
    assert_image_pinned("a/b@sha256:" + "0" * 64, "src")


@pytest.mark.parametrize(
    "reference",
    [
        "curlimages/curl:8.24.0",
        "curlimages/curl@sha256:" + "0" * 64,
        "curlimages/curl:8.24.0@sha256:" + "0" * 63,
    ],
)
def test_harness_images_need_tag_and_digest(reference):
    pins = fake_pins()
    pins["images"]["curl"] = reference
    with pytest.raises(PinError, match="images.curl: image must be pinned as"):
        render_all(HARNESS_ROOT, pins)


def test_latest_image_pin_in_versions_is_rejected():
    pins = fake_pins()
    pins["images"]["curl"] = "curlimages/curl:latest"
    with pytest.raises(PinError, match="images.curl"):
        render_all(HARNESS_ROOT, pins)


def test_untagged_image_inside_a_manifest_is_rejected(tmp_path):
    path = tmp_path / "x.yaml"
    path.write_text("apiVersion: v1\nkind: Pod\nimage: nginx\n", encoding="utf-8")
    with pytest.raises(PinError, match="x.yaml: image nginx has no tag"):
        render_file(path, {}, None)


def test_image_references_recurse_through_lists_and_mappings():
    document = {
        "spec": {
            "containers": [{"image": "a:1"}, {"image": 1}],
            "initContainers": [{"image": "b:2"}],
            "other": {"image": "c:3"},
        },
        "image": "d:4",
    }
    assert sorted(image_references(document)) == ["a:1", "b:2", "c:3", "d:4"]
    assert image_references("not a mapping") == []


def test_image_key_with_a_trailing_comment_is_still_checked(tmp_path):
    digest = "0" * 64
    manifest = (
        "apiVersion: v1\n"
        "kind: Pod\n"
        "spec:\n"
        "  initContainers:\n"
        "    - name: init\n"
        "      image: nginx # note\n"
    )
    path = tmp_path / "x.yaml"
    path.write_text(manifest, encoding="utf-8")
    with pytest.raises(PinError, match="x.yaml: image nginx has no tag"):
        render_file(path, {}, None)

    path.write_text(
        manifest.replace("nginx # note", "nginx:latest # x"), encoding="utf-8"
    )
    with pytest.raises(PinError, match="uses the latest tag"):
        render_file(path, {}, None)

    pinned = manifest.replace(
        "image: nginx # note", f'image: "repo/app:1.2@sha256:{digest}" # pinned'
    )
    path.write_text(pinned, encoding="utf-8")
    rendered = render_file(path, {}, None)
    init = rendered.documents[0]["spec"]["initContainers"][0]
    assert init["image"] == f"repo/app:1.2@sha256:{digest}"


def test_substitute_runtime_values_and_missing_runtime_key():
    text = "a: @{x}\nb: @{runtime.secret}\n"
    assert substitute(text, {"x": "1"}, None) == f"a: 1\nb: {RUNTIME_REDACTED}\n"
    assert substitute(text, {"x": "1"}, {"secret": "s"}) == "a: 1\nb: s\n"
    with pytest.raises(PinError, match="missing runtime value: runtime.secret"):
        substitute(text, {"x": "1"}, {})


def test_parse_documents_rejects_invalid_yaml_missing_kind_and_empty():
    with pytest.raises(PinError, match="invalid YAML"):
        parse_documents("a: [", "f")
    with pytest.raises(PinError, match="apiVersion and kind"):
        parse_documents("apiVersion: v1\n", "f")
    with pytest.raises(PinError, match="apiVersion and kind"):
        parse_documents("- 1\n", "f")
    with pytest.raises(PinError, match="no documents"):
        parse_documents("---\n", "f")


def test_manifest_path_requires_an_existing_file():
    assert manifest_path(HARNESS_ROOT, fake_pins(), "10-gateway.yaml").is_file()
    with pytest.raises(PinError, match="manifest not found"):
        manifest_path(HARNESS_ROOT, fake_pins(), "99-missing.yaml")


def test_template_paths_requires_manifests(tmp_path):
    (tmp_path / "manifests").mkdir()
    with pytest.raises(PinError, match="no manifests"):
        template_paths(tmp_path)
    assert template_paths(HARNESS_ROOT)


def test_render_all_in_a_copied_tree(tmp_path):
    root = copy_harness(tmp_path)
    data = json.loads((root / "versions.json").read_text(encoding="utf-8"))
    rendered = render_all(root, data)
    assert len(rendered) == len(template_paths(root))
    assert pins_module.HARNESS_ROOT.name == "edge-spike"


def test_tls_fixtures_are_generated_in_memory_and_parse_back():
    certs = shared_certs()
    edge_pem, edge_key = certs.edge_v1
    assert b"PRIVATE KEY" in edge_key
    values = tls.secret_values(certs.edge_v1, certs.backend)
    assert base64.b64decode(values["edge_tls_crt"]) == edge_pem
    certificate = tls.first_certificate("noise\n" + edge_pem.decode())
    assert certificate is not None
    assert tls.fingerprint(certificate) == tls.pem_fingerprint(edge_pem)
    assert set(tls.dns_names(certificate)) == set(tls.EDGE_HOSTS)
    backend = tls.first_certificate(certs.backend[0].decode())
    assert backend is not None and tls.organization(backend) == tls.BACKEND_ORGANIZATION
    rendered = render_file(
        HARNESS_ROOT / "manifests" / "90-tls-fixtures.yaml", fake_pins(), values
    )
    assert rendered.documents[0]["data"]["tls.crt"] == values["edge_tls_crt"]


def test_malformed_values_and_unparsable_certificates():
    certs = shared_certs()
    values = tls.malformed_values(certs.backend)
    assert base64.b64decode(values["edge_tls_crt"]) == tls.MALFORMED_PEM
    assert tls.first_certificate("no certificate here") is None
    assert tls.first_certificate(tls.MALFORMED_PEM.decode()) is None


def test_certificate_without_san_or_organisation():
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "bare")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(hours=1))
        .sign(key, hashes.SHA384())
    )
    assert tls.dns_names(certificate) == ()
    assert tls.organization(certificate) == ""


def test_no_previous_edge_software_identifier_remains_in_the_traefik_harness():
    """T5 removed the last consumer of the previous-generation edge software.

    The needle is built from two joined parts so this file's own source text
    never contains a literal match, and the scan needs no self-exclusion even
    though it covers every ``tests/unit/*edge_spike*`` file, including this one.
    """
    needle = "agent" + "gateway"
    repo_root = Path(__file__).resolve().parents[2]
    paths = [
        repo_root / "tests" / "k3d" / "edge-spike" / "versions.json",
        *sorted((repo_root / "tests" / "k3d" / "edge-spike" / "manifests").rglob("*")),
        *sorted((repo_root / "tests" / "k3d" / "edge-spike" / "values").rglob("*")),
        *sorted((repo_root / "scripts").glob("_k8s_edge_spike_*.py")),
        *sorted((repo_root / "tests" / "unit").glob("*edge_spike*")),
    ]
    for path in paths:
        if not path.is_file():
            continue
        assert needle not in path.read_text(encoding="utf-8").lower(), path
