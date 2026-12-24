#!/usr/bin/env python3
"""Files of the local development cluster: read, fill in and check (E10).

``local/services.yaml`` lists the services, ``local/platform`` holds values on top of
the environment ``local`` of the platform tree. ``local/k3d`` and ``local/cluster`` are
templates that get their images from ``platform/versions.yaml``. Nothing here starts a
process. See docs/local-cluster.md.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platform_tree as pt
import yaml

LOCAL_DIR = "local"
SERVICES_FILE = "local/services.yaml"
OVERLAYS_DIR = "local/platform"
CLUSTER_FILE = "local/k3d/cluster.yaml"
CLUSTER_NAME = "vilna-local"
IMAGE_PREFIX = "ghcr.io/vilnacrm-org"
API_NAMESPACE = "local-api"
API_HOSTS = {"api": "api.localhost", "loopback": "localhost"}
EDGE = "edge"
# Its templates fix this name for the ServiceAccount, also in another namespace.
ROLLOUTS_CHART = "argo-rollouts-crm"
# The controller of Argo Rollouts and the project of a service exist per test namespace.
NAMESPACE_SUFFIX = "-test"
GITHUB = "https://github.com"

_NAME = re.compile(r"[a-z]([-a-z0-9]{0,40}[a-z0-9])?")
_REPOSITORY = re.compile(r"VilnaCRM-Org/[A-Za-z0-9._-]+")
_HOST = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?\.localhost")
_RELATIVE = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
_PLACEHOLDER = re.compile(r"\$\{([A-Z_]+)\}")
# Hosts, ARNs, access keys and variables of AWS; nothing local may need one.
_AWS = re.compile(
    r"\bamazonaws\.com|\bapi\.aws\b|\bawsapps\.com|\bon\.aws\b|\barn:aws\b|\bAWS_[A-Z_]+"
    r"|\baws-(?:sdk|cli)\b|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\beks\.amazonaws\b"
    r"|\bs3://|\bsqs\.|\bsecretsmanager\b",
    re.IGNORECASE,
)
# A mirror of Docker Hub without an account; images of it need no AWS login.
_AWS_PUBLIC = re.compile(r"\bpublic\.ecr\.aws/")
_SERVICE_KEYS = {
    "repository",
    "path",
    "enabled",
    "host",
    "chart",
    "fallbackChart",
    "build",
    "released",
    "needs",
    "values",
}
_BUILD_KEYS = {"args", "dockerfile", "target", "wrapper"}
_ARGUMENT = re.compile(r"[A-Z][A-Z0-9_]*=[A-Za-z0-9._:/@+-]+")


@dataclass(frozen=True)
class Build:
    """How the image of a checkout is built."""

    dockerfile: str = "Dockerfile"
    target: str = ""
    wrapper: str = ""
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class Service:
    """One entry of ``local/services.yaml``."""

    name: str
    repository: str
    path: str
    enabled: bool
    host: str = ""
    chart: str = "deploy/chart"
    fallback_chart: str = ""
    build: Build = Build()
    released: Mapping[str, str] = field(default_factory=dict)
    needs: tuple[str, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)

    @property
    def namespace(self) -> str:
        """The namespace, and the project of Argo CD with the same name."""
        return f"{self.name}{NAMESPACE_SUFFIX}"

    @property
    def clone_hint(self) -> str:
        """What a developer runs to get the checkout."""
        return f"git clone {GITHUB}/{self.repository}.git {self.path}"


def _text(entry: Mapping[Any, Any], key: str, pattern: re.Pattern[str]) -> str:
    """The optional string ``key`` of ``entry``, or an empty one."""
    value = entry.get(key, "")
    if value == "" or (isinstance(value, str) and pattern.fullmatch(value)):
        return value
    raise pt.UsageError(f"{key} {value!r} is malformed")


def _known(entry: Any, keys: set[str], what: str) -> dict[Any, Any]:
    if not isinstance(entry, dict):
        raise pt.UsageError(f"{what} must be a mapping")
    unknown = sorted(str(key) for key in set(entry) - keys)
    if unknown:
        raise pt.UsageError(f"{what} has unknown keys {unknown}")
    return entry


def _released(entry: Any) -> dict[str, str]:
    given = _known(entry, {"chart", "image"}, "released")
    for key in ("chart", "image"):
        if given and not pt._DIGEST.fullmatch(str(given.get(key))):
            raise pt.UsageError(f"released.{key} must be a sha256 digest")
    return {str(key): str(value) for key, value in given.items()}


def _build(raw: Any) -> Build:
    entry = _known(raw, _BUILD_KEYS, "build")
    given = _known(entry.get("args", {}), set(entry.get("args", {})), "build.args")
    args = tuple(f"{key}={value}" for key, value in given.items())
    for item in args:
        if not _ARGUMENT.fullmatch(item):
            raise pt.UsageError(f"build argument {item!r} is malformed")
    return Build(
        dockerfile=_text(entry, "dockerfile", _RELATIVE) or Build.dockerfile,
        target=_text(entry, "target", _RELATIVE),
        wrapper=_text(entry, "wrapper", _RELATIVE),
        args=args,
    )


def _service(name: Any, raw: Any) -> Service:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise pt.UsageError(f"service name {name!r} is malformed")
    entry = _known(raw, _SERVICE_KEYS, "the entry")
    if not isinstance(entry.get("enabled"), bool):
        raise pt.UsageError("enabled must be true or false")
    if not _text(entry, "repository", _REPOSITORY):
        raise pt.UsageError("repository is missing")
    path = entry.get("path")
    if not isinstance(path, str) or not path:
        raise pt.UsageError("path is missing")
    return Service(
        name=name,
        repository=entry["repository"],
        path=path,
        enabled=entry["enabled"],
        host=_text(entry, "host", _HOST),
        chart=_text(entry, "chart", _RELATIVE) or Service.chart,
        fallback_chart=_text(entry, "fallbackChart", _RELATIVE),
        build=_build(entry.get("build", {})),
        released=_released(entry.get("released", {})),
        needs=tuple(str(item) for item in entry.get("needs", [])),
        values=_known(entry.get("values", {}), set(entry.get("values", {})), "values"),
    )


def load_services(path: Path) -> dict[str, Service]:
    """Read and check the services file."""
    document = pt._load_yaml_file(path)
    entries = _known(document, {"schemaVersion", "services"}, str(path)).get("services")
    if document.get("schemaVersion") != 1 or not isinstance(entries, dict):
        raise pt.UsageError(f"{path}: schemaVersion must be 1, with a map of services")
    services = {}
    for name, raw in entries.items():
        try:
            services[name] = _service(name, raw)
        except pt.UsageError as exc:
            raise pt.UsageError(f"{path}: {name}: {exc}") from exc
    _check_hosts(path, [item.host for item in services.values() if item.host])
    return services


def _check_hosts(path: Path, hosts: Sequence[str]) -> None:
    if len({*hosts, *API_HOSTS.values()}) != len(hosts) + len(API_HOSTS):
        raise pt.UsageError(f"{path}: a host is used twice or belongs to the API")


def select(services: Mapping[str, Service], names: Sequence[str]) -> list[Service]:
    """The named services, or the enabled ones without a name."""
    unknown = sorted(set(names) - set(services))
    if unknown:
        known = ", ".join(services)
        raise pt.UsageError(f"unknown service {', '.join(unknown)}; known: {known}")
    if names:
        return [services[name] for name in dict.fromkeys(names)]
    return [item for item in services.values() if item.enabled]


# ----------------------------------------------------------------- templates


def _pinned(entry: Any, what: str) -> str:
    """``name:tag@digest`` of one pin."""
    name = pt._dig(entry, "image") or pt._dig(entry, "name")
    tag, digest = pt._dig(entry, "tag"), pt._dig(entry, "digest")
    if not (name and tag and pt._DIGEST.fullmatch(str(digest))):
        raise pt.UsageError(f"{pt.PINS_PATH}: {what} is incomplete")
    return f"{name}:{tag}@{digest}"


def images(root: Path) -> dict[str, str]:
    """The images of the templates; each has its one pin elsewhere."""
    pins = pt._load_yaml_file(root / pt.PINS_PATH)
    argocd = pt._dig(pins, "addons", pt.SELF_ADDON, "images")
    server = [
        item
        for item in (argocd if isinstance(argocd, list) else [])
        if str(pt._dig(item, "name")).endswith("/argocd")
    ]
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    python = re.search(
        r"^ARG BASE_IMAGE=(python:\S+@sha256:[0-9a-f]{64})$", dockerfile, re.M
    )
    if not server or python is None:
        raise pt.UsageError(
            "the pins of the Argo CD or of the Python image are missing"
        )
    registry = pt._dig(pins, "build_images", "registry")
    argocd_name, _, argocd_tag = _pinned(server[0], "addons.argocd.images").partition(
        ":"
    )
    python_name, _, python_tag = python[1].partition(":")
    return {
        "NODE_IMAGE": pt._node_image(root, "k3d"),
        "REGISTRY_IMAGE": _pinned(registry, "build_images.registry"),
        "ARGOCD_IMAGE": argocd_name,
        "ARGOCD_TAG": argocd_tag,
        "PYTHON_IMAGE": f"docker.io/library/{python_name}",
        "PYTHON_TAG": python_tag,
    }


def fill(text: str, values: Mapping[str, str]) -> str:
    """Replace every ``${NAME}``; an unknown name is an error."""
    unknown = {name for name in _PLACEHOLDER.findall(text) if name not in values}
    if unknown:
        raise pt.UsageError(f"no value for the placeholders {sorted(unknown)}")
    return _PLACEHOLDER.sub(lambda match: values[match[1]], text)


def fill_values(node: Any, values: Mapping[str, str]) -> Any:
    """Fill in every string of chart values."""
    if isinstance(node, dict):
        return {key: fill_values(value, values) for key, value in node.items()}
    if isinstance(node, list):
        return [fill_values(value, values) for value in node]
    if isinstance(node, str) and _PLACEHOLDER.search(node):
        return fill(node, values)
    return node


# -------------------------------------------------------------- chart values


def service_values(service: Service, digest: str, suffix: str) -> dict[str, Any]:
    """The values of one service: one small replica, its image and its local host.

    A new version takes over at once, because the local cluster has no metrics to judge
    it by. The canary itself stays on, so a page reaches the pods as in test.
    """
    library: dict[str, Any] = {
        "image": {"repository": f"{IMAGE_PREFIX}/{service.name}", "digest": digest},
        "replicas": 1,
        "priorityClassName": "vilna-test",
        "canary": {"steps": [{"setWeight": 100}]},
        "analysis": {"enabled": False},
        "syntheticLoad": {"enabled": False, "continuous": False},
        "autoscaling": {"enabled": False},
        "metrics": {"serviceMonitor": {"enabled": False}},
        "prometheusRule": {"enabled": False},
    }
    if service.host:
        library["httpRoute"] = {"hostnames": [service.host]}
    given = fill_values(dict(service.values), {"HTTP_PORT_SUFFIX": suffix})
    return pt._merge({"vilna-service": library}, given)


def allow_host(chart: Path, host: str) -> None:
    """Add the local host to the hosts that the schema of a staged chart lists.

    The chart of the website accepts the hosts of test and prod only. Everything else in
    its schema still holds, and the chart in its repository does not change.
    """
    path = chart / "values.schema.json"
    if not (host and path.is_file()):
        return
    schema = json.loads(path.read_text(encoding="utf-8"))
    keys = ("vilna-service", "properties", "httpRoute", "properties", "hostnames")
    allowed = pt._dig(schema, "properties", *keys, "enum")
    if isinstance(allowed, list):
        allowed.append([host])
        path.write_text(json.dumps(schema, indent=2), encoding="utf-8")


def merge(base: Any, overlay: Any) -> Any:
    """Like Helm: maps merge, the rest replaces, and ``null`` removes the key."""
    if not (isinstance(base, dict) and isinstance(overlay, dict)):
        return overlay
    merged = dict(base)
    for key, value in overlay.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = merge(merged.get(key), value)
    return merged


def edge_overlay(services: Sequence[Service]) -> dict[str, Any]:
    """One listener per host; Traefik watches exactly the namespaces of the routes."""
    listeners = {
        name: {"hostname": host, "namespaces": [API_NAMESPACE]}
        for name, host in API_HOSTS.items()
    }
    for item in services:
        if item.host:
            listeners[item.name] = {
                "hostname": item.host,
                "namespaces": [item.namespace],
            }
    namespaces = {name for entry in listeners.values() for name in entry["namespaces"]}
    watched = [EDGE, *sorted(namespaces)]
    providers = {"kubernetesGateway": {"namespaces": watched}}
    return {"gateway": {"listeners": listeners}, "traefik": {"providers": providers}}


def apply_overlays(
    root: Path,
    tree: Path,
    services: Sequence[Service],
    addons: Sequence[str],
    generated: Mapping[str, Any],
) -> None:
    """Merge the overlays into ``values-local.yaml`` of the snapshot ``tree``.

    ``addons`` are the optional ones that run. ``generated`` holds more values per
    add-on, made by the script.
    """
    folder = root / OVERLAYS_DIR
    files = {path.stem: path for path in sorted(folder.glob("*.yaml"))}
    files |= {name: folder / "optional" / f"{name}.yaml" for name in addons}
    for name, file in files.items():
        target = tree / pt.ADDONS_DIR / name / "values-local.yaml"
        values = merge(pt._load_yaml_file(target), pt._load_yaml_file(file))
        values = merge(values, generated.get(name, {}))
        if name == EDGE:
            values = merge(values, edge_overlay(services))
        text = yaml.safe_dump(values, sort_keys=False)
        target.write_text(text, encoding="utf-8")


def allow_controllers(tree: Path, services: Sequence[Service]) -> None:
    """Let the policies admit the exact binding of each extra controller."""
    target = tree / pt.ADDONS_DIR / "admission-policies" / "values-local.yaml"
    values = pt._load_yaml_file(target)
    bindings = list(values.get("environmentBindings", []))
    for item in services:
        bindings.append(
            {
                "name": "argo-rollouts-workloads",
                "role": "Role/argo-rollouts-workloads",
                "account": f"{controller_namespace(item)}/{ROLLOUTS_CHART}",
                "namespaces": [item.namespace],
            }
        )
    text = yaml.safe_dump({**values, "environmentBindings": bindings})
    target.write_text(text, encoding="utf-8")


def controller_namespace(service: Service) -> str:
    """Where the extra Rollouts controller of a service runs."""
    return f"argo-rollouts-{service.name}"


def uncontrolled(tree: Path, services: Sequence[Service]) -> list[Service]:
    """The services in whose namespace no add-on of the platform runs Rollouts."""
    controlled = set()
    for path in (tree / pt.ADDONS_DIR).glob("argo-rollouts*/values-local.yaml"):
        values = pt._load_yaml_file(path)
        if values["enabled"]:
            controlled.add(values["serviceNamespace"])
    return [item for item in services if item.namespace not in controlled]


def allow_source(tree: Path, service: Service, url: str) -> None:
    """Let the project of a service read the snapshot; nothing else changes in it."""
    path = tree / pt.PROJECTS_DIR / f"{service.namespace}.yaml"
    if not path.is_file():
        raise pt.UsageError(
            f"{service.name} is not in platform/tenancy/tenants, so it has no "
            "namespace and no project yet (docs/platform-tenancy.md)"
        )
    project = pt._load_yaml_file(path)
    project["spec"]["sourceRepos"].append(url)
    path.write_text(yaml.safe_dump(project, sort_keys=False), encoding="utf-8")


# --------------------------------------------------------------------- check


def _local_files(root: Path) -> Iterator[Path]:
    yield root / "Tiltfile"
    for path in sorted((root / LOCAL_DIR).rglob("*")):
        if path.is_file() and path.parent.name != "__pycache__":
            yield path


def aws_findings(name: str, text: str) -> list[str]:
    """Every line of ``text`` that names an AWS endpoint, variable or key."""
    return [
        f"{name}:{number}: names AWS; the local cluster needs no cloud account"
        for number, line in enumerate(text.splitlines(), start=1)
        if _AWS.search(_AWS_PUBLIC.sub("", line))
    ]


def _literal_images(name: str, text: str) -> list[str]:
    """Images in the templates come from the pins, never from a literal."""
    found = re.findall(r"^\s*(?:- )?image:\s*(\S+)\s*$", text, re.M)
    return [
        f"{name}: image {item} must come from platform/versions.yaml"
        for item in found
        if not all(_PLACEHOLDER.fullmatch(part) for part in item.split(":"))
    ]


def _library_version(root: Path) -> list[str]:
    """A chart of this repository uses the library beside it."""
    library = pt._load_yaml_file(root / "charts/vilna-service/Chart.yaml")["version"]
    found = []
    for path in sorted((root / LOCAL_DIR / "charts").glob("*/Chart.yaml")):
        for item in pt._load_yaml_file(path).get("dependencies", []):
            if item["version"] != library:
                name = path.relative_to(root)
                found.append(f"{name}: {item['name']} must be {library}")
    return found


def check(root: Path) -> list[str]:
    """All findings of the committed local files; needs no network and no cluster."""
    found: list[str] = []
    for path in _local_files(root):
        name = str(path.relative_to(root))
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            found.append(f"{name}: is not a text file")
            continue
        found += aws_findings(name, text)
        if path.parent.name in ("cluster", "k3d", "api"):
            found += _literal_images(name, text)
    load_services(root / SERVICES_FILE)
    images(root)
    return found + _library_version(root)
