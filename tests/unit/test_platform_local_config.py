"""Files of the local cluster: services, pins, overlays and the AWS check (E10)."""

from __future__ import annotations

import importlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
lc = importlib.import_module("platform_local_config")
pt = importlib.import_module("platform_tree")
DIGEST = "sha256:" + "a" * 64
ENTRY: dict[str, Any] = {
    "repository": "VilnaCRM-Org/website",
    "path": "../website",
    "enabled": True,
}


def services(tmp_path: Path, **entries: Any) -> dict[str, lc.Service]:
    path = tmp_path / "services.yaml"
    path.write_text(yaml.safe_dump({"schemaVersion": 1, "services": entries}), "utf-8")
    return lc.load_services(path)


def test_the_committed_files_are_valid() -> None:
    assert lc.check(ROOT) == []


def test_website_and_crm_are_on_and_the_others_wait_for_their_images() -> None:
    known = lc.load_services(ROOT / lc.SERVICES_FILE)
    assert [item.name for item in lc.select(known, [])] == ["website", "crm"]
    waiting = {"user-service", "api-gateway", "notification-service", "core-service"}
    assert {name for name, item in known.items() if not item.enabled} == waiting
    assert known["crm"].host == "crm.localhost"
    assert all(known[name].released for name in ("website", "crm"))
    assert all(known[name].needs for name in waiting)
    assert known["crm"].clone_hint.endswith("VilnaCRM-Org/crm.git ../crm")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"enabled": "yes"}, "enabled must be"),
        ({"repository": ""}, "repository is missing"),
        ({"repository": "someone/else"}, "malformed"),
        ({"path": ""}, "path is missing"),
        ({"host": "website.vilnacrm.com"}, "malformed"),
        ({"surprise": 1}, "unknown keys"),
        ({"released": {"chart": DIGEST, "image": "latest"}}, "released.image"),
        ({"build": []}, "build must be a mapping"),
        ({"build": {"args": {}}}, "build has unknown keys"),
    ],
)
def test_a_malformed_entry_is_refused(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    with pytest.raises(pt.UsageError, match=message):
        services(tmp_path, website={**ENTRY, **change})


def test_names_hosts_and_the_version_of_the_file(tmp_path: Path) -> None:
    with pytest.raises(pt.UsageError, match="name"):
        services(tmp_path, **{"Web Site": ENTRY})
    same = {**ENTRY, "host": "a.localhost"}
    for entries in ({"a": same, "b": same}, {"a": {**ENTRY, "host": "api.localhost"}}):
        with pytest.raises(pt.UsageError, match="host is used twice"):
            services(tmp_path, **entries)
    (tmp_path / "old.yaml").write_text("schemaVersion: 2\nservices: {}\n", "utf-8")
    with pytest.raises(pt.UsageError, match="schemaVersion"):
        lc.load_services(tmp_path / "old.yaml")


def test_the_target_of_the_build_is_kept(tmp_path: Path) -> None:
    entry = {**ENTRY, "build": {"target": "prod"}}
    found = services(tmp_path, website=entry)["website"].build
    assert (found.target, found.dockerfile) == ("prod", "Dockerfile")


def test_select_by_name(tmp_path: Path) -> None:
    known = services(tmp_path, a=ENTRY, b={**ENTRY, "enabled": False})
    assert [item.name for item in lc.select(known, ["b", "b"])] == ["b"]
    with pytest.raises(pt.UsageError, match="unknown service c; known: a, b"):
        lc.select(known, ["c"])


def test_images_equal_the_pins_of_test() -> None:
    """S10.2: the local cluster has no version of its own."""
    images = lc.images(ROOT)
    pins = (ROOT / pt.PINS_PATH).read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    names = {"ARGOCD_IMAGE", "PYTHON_IMAGE"}  # without a tag: it is a value of its own
    assert images["ARGOCD_IMAGE"] in pins
    assert images["PYTHON_IMAGE"] == "docker.io/library/python"
    for name in images.keys() - names:
        digest = images[name].rpartition("@")[2]
        assert digest.startswith("sha256:"), name
        assert digest in (dockerfile if name == "PYTHON_TAG" else pins), name


def test_manifests_name_the_whole_pinned_image() -> None:
    images = lc.images(ROOT)
    for path, name in (("cluster/base", "ARGOCD"), ("api/api", "PYTHON")):
        text = (ROOT / f"local/{path}.yaml").read_text("utf-8")
        (deployment,) = (
            doc
            for doc in yaml.safe_load_all(lc.fill(text, {**images, "CHECKSUM": "x"}))
            if doc["kind"] == "Deployment"
        )
        (container,) = deployment["spec"]["template"]["spec"]["containers"]
        assert (
            container["image"] == images[f"{name}_IMAGE"] + ":" + images[f"{name}_TAG"]
        )


def test_the_snapshot_needs_no_privileged_namespace() -> None:
    text = (ROOT / "local/cluster/base.yaml").read_text("utf-8")
    assert "hostPath:" not in text and "enforce: privileged" not in text


def test_no_overlay_changes_an_image_or_a_chart() -> None:
    """S10.2: the overlays switch and size add-ons; the pins stay those of test."""

    def names(node: Any) -> set[str]:
        if isinstance(node, dict):
            found = {str(key) for key in node}
            return found.union(*(names(value) for value in node.values()))
        return set()

    files = sorted((ROOT / lc.OVERLAYS_DIR).rglob("*.yaml"))
    assert len(files) >= 10
    for path in files:
        used = names(yaml.safe_load(path.read_text(encoding="utf-8")))
        assert not used & {"image", "tag", "digest", "repository", "version"}, path


def test_images_need_their_pins(tmp_path: Path) -> None:
    (tmp_path / "platform").mkdir()
    pins = yaml.safe_load((ROOT / pt.PINS_PATH).read_text(encoding="utf-8"))
    path = tmp_path / pt.PINS_PATH
    path.write_text(yaml.safe_dump(pins), encoding="utf-8")
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    with pytest.raises(pt.UsageError, match="are missing"):
        lc.images(tmp_path)
    shutil.copy(ROOT / "Dockerfile", tmp_path)
    del pins["build_images"]["registry"]["digest"]
    path.write_text(yaml.safe_dump(pins), encoding="utf-8")
    with pytest.raises(pt.UsageError, match="registry is incomplete"):
        lc.images(tmp_path)


def test_fill() -> None:
    values = {"PORT": ":8080"}
    given = {"a": ["http://x${PORT}/", 1], "b": "plain"}
    filled = {"a": ["http://x:8080/", 1], "b": "plain"}
    assert lc.fill_values(given, values) == filled
    with pytest.raises(pt.UsageError, match="NOPE"):
        lc.fill("${NOPE}", values)


def test_service_values_keep_the_shape_of_test() -> None:
    known = lc.load_services(ROOT / lc.SERVICES_FILE)
    website = lc.service_values(known["website"], DIGEST, ":8080")
    url = website["runtimeConfig"]["graphqlApiUrl"]
    assert url == "http://localhost:8080/graphql"
    library = website["vilna-service"]
    assert library["image"]["digest"] == DIGEST and library["replicas"] == 1
    assert library["httpRoute"]["hostnames"] == ["website.localhost"]
    # The library refuses a continuous load without a load, and test may use both.
    for name, value in library["syntheticLoad"].items():
        assert value is False, name
    assert set(library["syntheticLoad"]) == {"enabled", "continuous"}
    hidden = lc.service_values(known["user-service"], DIGEST, "")
    assert "httpRoute" not in hidden["vilna-service"]


def test_the_published_name_follows_the_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = lc.load_services(ROOT / lc.SERVICES_FILE)
    service = services["website"]
    assert lc.published_name(service) == "website"
    assert lc.published_name(services["api-gateway"]) == "api-gateway-service"
    monkeypatch.setattr(lc.ps, "repository", lambda name: f"{name}-service")
    values = lc.service_values(service, DIGEST, "")
    image = values["vilna-service"]["image"]["repository"]
    assert image == "ghcr.io/vilnacrm-org/website-service"


def test_redis_has_another_source_with_the_same_name() -> None:
    cluster = yaml.safe_load((ROOT / lc.CLUSTER_FILE).read_text("utf-8"))
    mirrors = yaml.safe_load(cluster["registries"]["config"])["mirrors"]
    values = yaml.safe_load((ROOT / "platform/addons/argocd/values.yaml").read_text())
    host, path = values["argo-cd"]["redis"]["image"]["repository"].split("/", 1)
    [(prefix, target)] = mirrors[host]["rewrite"].items()
    assert re.sub(prefix, target, path) == "library/redis"
    # k3d replaces a variable in this file, so a group like $1 would become empty.
    assert "$" not in prefix + target
    assert all(url.startswith("https://") for url in mirrors[host]["endpoint"])


def test_allow_host_changes_only_the_list_of_hosts(tmp_path: Path) -> None:
    lc.allow_host(tmp_path, "a.localhost")
    path = tmp_path / "values.schema.json"

    def schema(hostnames: Any) -> dict[str, Any]:
        node: Any = hostnames
        for key in ("httpRoute", "vilna-service"):
            inner = "hostnames" if key == "httpRoute" else "httpRoute"
            node = {"properties": {inner: node}}
        return {"properties": {"vilna-service": node}}

    path.write_text(json.dumps(schema({"enum": [["vilnacrm.com"]]})), "utf-8")
    lc.allow_host(tmp_path, "a.localhost")
    expected = schema({"enum": [["vilnacrm.com"], ["a.localhost"]]})
    assert json.loads(path.read_text("utf-8")) == expected
    before = json.dumps(schema({"type": "array"}))
    path.write_text(before, "utf-8")
    lc.allow_host(tmp_path, "a.localhost")
    assert path.read_text("utf-8") == before


def test_merge_like_helm() -> None:
    merged = lc.merge({"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"x": None}, "b": [2]})
    assert merged == {"a": {"y": 2}, "b": [2]}


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A snapshot of the platform tree."""
    shutil.copytree(ROOT / "platform", tmp_path / "platform")
    return tmp_path


def local_values(tree: Path, addon: str) -> Any:
    path = tree / pt.ADDONS_DIR / addon / "values-local.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_overlays_change_the_snapshot_only(tree: Path) -> None:
    website = lc.load_services(ROOT / lc.SERVICES_FILE)["website"]
    generated = {"namespaces": {"namespaces": {"extra": {"enabled": True}}}}
    lc.apply_overlays(ROOT, tree, [website], ["sealed-secrets"], generated)
    edge = local_values(tree, "edge")
    listeners = edge["gateway"]["listeners"]
    assert set(listeners) == {"api", "loopback", "website"}
    assert listeners["website"]["namespaces"] == ["website-test"]
    watched = edge["traefik"]["providers"]["kubernetesGateway"]["namespaces"]
    assert watched == ["edge", "local-api", "website-test"]
    assert local_values(tree, "sealed-secrets")["enabled"] is True
    assert local_values(tree, "namespaces")["namespaces"]["extra"]["enabled"] is True
    assert local_values(ROOT, "edge") != edge


def test_the_local_edge_drops_the_header_that_the_gateway_believes(tree: Path) -> None:
    """The chart refuses the listener ``api`` without it, and then no cluster starts."""
    lc.apply_overlays(ROOT, tree, [], [], {})
    local = local_values(tree, "edge")["traefik"]
    path = ROOT / pt.ADDONS_DIR / "edge/values-test.yaml"
    test = yaml.safe_load(path.read_text(encoding="utf-8"))["traefik"]
    assert local["providers"]["file"] == test["providers"]["file"]
    # In test the entry point without a tunnel is the one of the load, here ``web``.
    assert local["ports"]["web"]["http"] == test["ports"]["load"]["http"]


def test_a_service_without_a_host_gets_no_listener() -> None:
    service = lc.load_services(ROOT / lc.SERVICES_FILE)["user-service"]
    assert set(lc.edge_overlay([service])["gateway"]["listeners"]) == set(lc.API_HOSTS)


def test_a_service_without_its_own_controller_gets_one(tree: Path) -> None:
    """The policies admit exactly the binding of that controller."""
    known = lc.load_services(ROOT / lc.SERVICES_FILE)
    chosen = [known["website"], known["crm"], known["core-service"]]
    # The controller of the CRM is an add-on that the local overlay turns on.
    assert [i.name for i in lc.uncontrolled(tree, chosen)] == ["crm", "core-service"]
    lc.apply_overlays(ROOT, tree, chosen, [], {})
    extra = lc.uncontrolled(tree, chosen)
    assert [item.name for item in extra] == ["core-service"]
    before = local_values(tree, "admission-policies").get("environmentBindings", [])
    lc.allow_controllers(tree, extra)
    [*kept, added] = local_values(tree, "admission-policies")["environmentBindings"]
    name = "argo-rollouts-core-service"
    assert kept == before
    assert (added["account"], added["namespaces"]) == (
        f"{name}/argo-rollouts-crm",
        ["core-service-test"],
    )


def test_allow_source_needs_the_tenant(tree: Path) -> None:
    known = lc.load_services(ROOT / lc.SERVICES_FILE)
    lc.allow_source(tree, known["crm"], "git://local")
    path = tree / pt.PROJECTS_DIR / "crm-test.yaml"
    project = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert project["spec"]["sourceRepos"][-1] == "git://local"
    (tree / pt.PROJECTS_DIR / "core-service-test.yaml").unlink()
    with pytest.raises(pt.UsageError, match="platform/tenancy/tenants"):
        lc.allow_source(tree, known["core-service"], "git://local")


@pytest.mark.parametrize(
    "line",
    [
        "endpoint: https://sqs.eu-central-1.amazonaws.com/1/queue",
        "url: https://lambda.us-east-1.api.aws",
        "url: s3://bucket/key",
        "- name: AWS_ACCESS_KEY_ID",
        "role: arn:aws:iam::123456789012:role/x",
        "key: AKIA" + "A" * 16,
    ],
)
def test_a_manifest_that_names_aws_fails_the_check(tmp_path: Path, line: str) -> None:
    """S10.5: the check that runs in CI finds an AWS endpoint in a local manifest."""
    for name in ("local", "platform", "charts", "Dockerfile", "Tiltfile"):
        source = ROOT / name
        if source.is_dir():
            shutil.copytree(source, tmp_path / name)
        else:
            shutil.copy(source, tmp_path / name)
    assert lc.check(tmp_path) == []
    path = tmp_path / "local/cluster/extra.yaml"
    path.write_text(f"ok: 1\n{line}\n", encoding="utf-8")
    assert [item.split(": ")[0] for item in lc.check(tmp_path)] == [
        "local/cluster/extra.yaml:2"
    ]


def test_check_names_a_file_that_is_no_text(tmp_path: Path) -> None:
    for name in ("local", "platform", "charts", "Tiltfile", "Dockerfile"):
        source = ROOT / name
        copy = shutil.copytree if source.is_dir() else shutil.copy
        copy(source, tmp_path / name)
    (tmp_path / "local/.DS_Store").write_bytes(b"\x00\xff")
    assert lc.check(tmp_path) == ["local/.DS_Store: is not a text file"]


def test_check_finds_a_literal_image(tmp_path: Path) -> None:
    for name in ("local", "platform"):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ("Dockerfile", "Tiltfile"):
        shutil.copy(ROOT / name, tmp_path / name)
    base = tmp_path / "local/cluster/base.yaml"
    base.write_text(f"{base.read_text('utf-8')}\n  - image: x:1\n", encoding="utf-8")
    [found] = lc.check(tmp_path)
    assert "image x:1 must come from" in found
    base.write_text("image: ${PYTHON_IMAGE}:3.11\n", encoding="utf-8")
    assert "image ${PYTHON_IMAGE}:3.11 must come from" in lc.check(tmp_path)[0]


def test_a_public_mirror_of_docker_hub_is_no_aws_account() -> None:
    assert lc.aws_findings("x", "image: public.ecr.aws/docker/library/python") == []


def test_the_tiltfile_names_the_repository_and_the_script() -> None:
    text = (ROOT / "Tiltfile").read_text(encoding="utf-8")
    assert "scripts/platform_local.py" in text and "allow_k8s_contexts" in text
    assert "git clone https://github.com/%s.git" in text


def test_the_fixture_uses_the_pinned_python_image() -> None:
    text = (ROOT / "tests/fixtures/local/probe/Dockerfile").read_text("utf-8")
    image = text.split("FROM ")[1].splitlines()[0]
    assert image == f"python:{lc.images(ROOT)['PYTHON_TAG']}"


def test_state_of_the_cluster_is_ignored_by_git() -> None:
    path = ".artifacts/local-cluster/vilna-local/kubeconfig"
    argv = ["git", "check-ignore", "--no-index", "--quiet", path]
    assert subprocess.run(argv, cwd=ROOT, check=False).returncode == 0
