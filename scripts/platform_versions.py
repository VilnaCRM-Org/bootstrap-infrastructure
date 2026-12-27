#!/usr/bin/env python3
"""Validate platform/versions.yaml pins and diff rendered add-on output."""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import http.client
import io
import json
import os
import re
import subprocess  # nosec B404
import sys
import tarfile
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

MINIMUM_RELEASE_AGE_DAYS = 14
SCHEMA_VERSION = 1
MAX_YAML_BYTES = 1024 * 1024
MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024
MAX_MEMBER_BYTES = 256 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 60
HELM_TIMEOUT_SECONDS = 120
KUBECONFORM_TIMEOUT_SECONDS = 300
# Seconds before each new attempt when only the download of schemas failed.
SCHEMA_DOWNLOAD_PAUSES = (5, 15, 30)
MAX_DIFF_CHARS = 60_000
MAX_TABLE_ROWS = 100
ENVIRONMENTS = ("test", "prod")
ARCHES = ("linux-amd64", "linux-arm64")
TOOL_NAMES = ("helm", "kubeconform", "helm-unittest", "kubectl", "k3d", "kind")
DEFAULT_INSTALL_TOOLS = ("helm", "kubeconform")
CRD_SCHEMA_TEMPLATE = "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
NODE_IMAGE_TOOLS = ("k3d", "kind")
PUBLISH_TOOL_NAMES = ("syft", "buildx", "cosign", "trivy")
HOST_TOOL_NAMES = ("cloudflared",)
# Only `make stack-tilt` installs it; no other check needs the pin.
LOCAL_TOOL_NAMES = ("tilt",)
INSTALLABLE_TOOLS = (*TOOL_NAMES, "trivy", *HOST_TOOL_NAMES, *LOCAL_TOOL_NAMES)
SOURCES = ("local", "helm", "oci")
FLOATING_TAGS = frozenset(
    {"latest", "stable", "main", "master", "edge", "nightly", "dev"}
)
PINS_PATH = "platform/versions.yaml"
PUBLISH_WORKFLOW_PATH = ".github/workflows/service-publish.yml"
SIGNING_PUBLIC_KEY_PATH = "platform/signing/cosign.pub"
FIXTURE_PINS_PATH = "tests/fixtures/platform/versions.yaml"
FIXTURE_POLICY_DIR = "tests/fixtures/platform/policy"
RENOVATE_CONFIG_PATH = ".github/renovate.json"
DEFAULT_OUTPUT_DIR = ".artifacts/platform-versions"
REDACTED = "<redacted>"
RENOVATE_GROUP_PREFIX = "platform addon "

_CHART_VERSION = re.compile(r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)
# PostgreSQL 18 and 19 run side by side during an upgrade, and a restore of a time
# before it needs the old one (docs/databases.md).
PER_MAJOR_IMAGES = frozenset({"ghcr.io/cloudnative-pg/postgresql"})
# MAJOR.MINOR.PATCH, or the MAJOR.MINOR of PostgreSQL with the time of its build.
_IMAGE_TAG = re.compile(
    r"(v?\d+\.\d+\.\d+|\d+\.\d+-\d{12})(-[0-9A-Za-z][0-9A-Za-z.-]*)?", re.ASCII
)
_TOOL_VERSION = re.compile(r"\d+\.\d+\.\d+", re.ASCII)
_KUBERNETES_VERSION = re.compile(r"1\.(?P<minor>\d+)\.\d+", re.ASCII)
_NODE_IMAGE_TAG = re.compile(
    r"v?1\.(?P<minor>\d+)\.\d+(-[0-9A-Za-z][0-9A-Za-z.-]*)?", re.ASCII
)
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_ADDON_KEY = re.compile(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?")
_IMAGE_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE_HOST = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*"
_IMAGE_REPOSITORY = re.compile(
    rf"(?:{_IMAGE_HOST}:\d+/)?{_IMAGE_COMPONENT}(?:/{_IMAGE_COMPONENT})*", re.ASCII
)
_SCHEMA_LOCATION = re.compile(
    r"https://raw\.githubusercontent\.com/yannh/kubernetes-json-schema/"
    r"[0-9a-f]{40}/(?P<suffix>[A-Za-z0-9._{}/-]+)"
)
_FIXTURE_NAME = re.compile(r"(PV\d{3})-[A-Za-z0-9-]+\.yaml", re.ASCII)
_RENOVATE_UNSUPPORTED = re.compile(r"(?<!\\)\(\?(?!:|<[A-Za-z_][A-Za-z0-9_]*>)")
_RENOVATE_NAMED_GROUP = re.compile(r"\(\?<([A-Za-z_][A-Za-z0-9_]*)>")
_YAML_DOC_SEPARATOR = re.compile(r"(?m)^---[ \t]*$")
_CELL_UNSAFE = re.compile(r"[^A-Za-z0-9._:/+\- ]")
_CONTAINER_KEYS = ("containers", "initContainers", "ephemeralContainers")

# (URL template, files); each file is (archive member template, path under
# dest, mode). Member None means the download is the binary itself. {os} and
# {arch} come from the sha256 key, e.g. linux-amd64.
_ToolFile = tuple[str | None, str, int]
_TOOL_URLS: dict[str, tuple[str, tuple[_ToolFile, ...]]] = {
    "helm": (
        "https://get.helm.sh/helm-v{version}-{os}-{arch}.tar.gz",
        (("{os}-{arch}/helm", "bin/helm", 0o755),),
    ),
    "kubeconform": (
        "https://github.com/yannh/kubeconform/releases/download/"
        "v{version}/kubeconform-{os}-{arch}.tar.gz",
        (("kubeconform", "bin/kubeconform", 0o755),),
    ),
    "helm-unittest": (
        "https://github.com/helm-unittest/helm-unittest/releases/download/"
        "v{version}/helm-unittest-{os}-{arch}-{version}.tgz",
        (
            ("untt-{os}-{arch}", "helm-plugins/unittest/untt-{os}-{arch}", 0o755),
            ("plugin.yaml", "helm-plugins/unittest/plugin.yaml", 0o644),
        ),
    ),
    "kubectl": (
        "https://dl.k8s.io/release/v{version}/bin/{os}/{arch}/kubectl",
        ((None, "bin/kubectl", 0o755),),
    ),
    "k3d": (
        "https://github.com/k3d-io/k3d/releases/download/v{version}/k3d-{os}-{arch}",
        ((None, "bin/k3d", 0o755),),
    ),
    "kind": (
        "https://github.com/kubernetes-sigs/kind/releases/download/"
        "v{version}/kind-{os}-{arch}",
        ((None, "bin/kind", 0o755),),
    ),
    "tilt": (
        "https://github.com/tilt-dev/tilt/releases/download/"
        "v{version}/tilt.{version}.{os}.{machine}.tar.gz",
        (("tilt", "bin/tilt", 0o755),),
    ),
    "trivy": (
        "https://github.com/aquasecurity/trivy/releases/download/"
        "v{version}/trivy_{version}_Linux-{bits}.tar.gz",
        (("trivy", "bin/trivy", 0o755),),
    ),
    "cloudflared": (
        "https://github.com/cloudflare/cloudflared/releases/download/"
        "{version}/cloudflared-{os}-{arch}",
        ((None, "bin/cloudflared", 0o755),),
    ),
}
# Trivy names its archives by its own architecture words.
_TRIVY_BITS = {"amd64": "64bit", "arm64": "ARM64"}
_PLUGIN_MANIFEST = "helm-plugins/unittest/plugin.yaml"
_MACHINE_ARCH = {
    "x86_64": "linux-amd64",
    "amd64": "linux-amd64",
    "aarch64": "linux-arm64",
    "arm64": "linux-arm64",
}
# The name of an architecture in the releases that use {machine}.
_RELEASE_MACHINE = {"amd64": "x86_64"}
_SCHEMA_TOOL = {
    "version": None,
    "released": None,
    "adopted": None,
    "sha256": dict,
}
_SCHEMA_KUBECONFORM = {"kubernetes_version": None, "schema_location": None}
# Kinds missing from the standalone-strict schemas (CRDs) resolve here and
# validate non-strictly.
_SCHEMA_KUBECONFORM_OPTIONAL = {"fallback_schema_location": None}
_SCHEMA_NODE_TOOL = {"node_image": dict}
_SCHEMA_NODE_IMAGE = {
    "name": str,
    "tag": None,
    "digest": None,
    "released": None,
    "adopted": None,
}
_SCHEMA_BUILD_IMAGE = {"image": str, "tag": None, "released": None, "adopted": None}
_WORKFLOW_PINS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("SYFT_VERSION", ("tools", "syft", "version")),
    ("SYFT_SHA256", ("tools", "syft", "sha256", "linux-amd64")),
    ("BUILDX_VERSION", ("tools", "buildx", "version")),
    ("BUILDX_SHA256", ("tools", "buildx", "sha256", "linux-amd64")),
    ("COSIGN_VERSION", ("tools", "cosign", "version")),
    ("COSIGN_SHA256", ("tools", "cosign", "sha256", "linux-amd64")),
    ("TRIVY_VERSION", ("tools", "trivy", "version")),
    ("TRIVY_SHA256", ("tools", "trivy", "sha256", "linux-amd64")),
    ("HELM_VERSION", ("tools", "helm", "version")),
    ("HELM_SHA256", ("tools", "helm", "sha256", "linux-amd64")),
    ("BUILDKIT_IMAGE", ("build_images", "buildkit")),
    ("SYFT_SCANNER_IMAGE", ("build_images", "buildkit-syft-scanner")),
    ("REGISTRY_IMAGE", ("build_images", "registry")),
)
_PUBLIC_KEY_PEM = re.compile(
    r"-----BEGIN PUBLIC KEY-----\n([A-Za-z0-9+/=]{1,76}\n)+-----END PUBLIC KEY-----\n?",
    re.ASCII,
)
_SCHEMA_ADDON = {"chart": dict, "released": None, "adopted": None, "images": list}
_SCHEMA_CHART = {"name": str, "source": str, "version": None}
_SCHEMA_CHART_OPTIONAL = {
    "digest": None,
    "repository": str,
    "path": str,
    "upstream": bool,
}
_SCHEMA_IMAGE = {"name": str, "tag": None}
_SCHEMA_AGE_WAIVER = {
    "addon": str,
    "chart": dict,
    "images": list,
    "released": dt.date,
    "approved_by": str,
    "approved": dt.date,
    "reason": str,
    "expires": dt.date,
}
_SCHEMA_WAIVER_CHART = {"version": str, "archive_sha256": str}
_SCHEMA_WAIVER_IMAGE = {"name": str, "tag": str, "digest": str}
# The releases that the owner approved. Another one needs a change of this line.
WAIVED_RELEASES = {("edge", "43.3.1"), ("cert-manager", "v1.21.4")}
_SOURCE_REQUIRES = {"local": "path", "helm": "repository", "oci": "repository"}

Runner = Callable[..., Any]
Opener = Callable[[str, int], bytes]
Clock = Callable[[], dt.date]


class UsageError(Exception):
    """Usage or input error (exit code 2)."""


class ToolError(Exception):
    """Tool download, integrity or execution error (exit code 3)."""


class PinSyntaxError(Exception):
    """A pin file uses YAML that the loader refuses."""


class DuplicateKeyError(PinSyntaxError):
    """A YAML mapping repeated a key."""

    def __init__(self, key: str, line: int) -> None:
        super().__init__(f"duplicate key {key} at line {line}")


@dataclass(frozen=True)
class Finding:
    """One policy finding, printed as ``PVnnn <file> <yaml.path>: <message>``."""

    rule: str
    file: str
    path: str
    message: str

    def render(self) -> str:
        """Return the stderr line for this finding."""
        return f"{self.rule} {self.file} {self.path}: {self.message}"


@dataclass(frozen=True)
class Context:
    """Per-file validation settings."""

    file: str
    today: dt.date
    root: Path
    fixture_mode: bool


@dataclass(frozen=True)
class Deps:
    """Injectable side effects."""

    clock: Clock
    runner: Runner
    opener: Opener


@dataclass
class Report:
    """Collected ``ci`` findings and stage counts."""

    findings: list[Finding] = field(default_factory=list)
    stages: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    notices: list[str] = field(default_factory=list)

    def add(self, stage: str, found: Sequence[Finding]) -> None:
        """Record one stage's findings."""
        self.findings.extend(found)
        self.stages.append({"stage": stage, "findings": len(found)})

    def exit_code(self) -> int:
        """Return 3 on a tool error, 1 on findings, otherwise 0."""
        if self.error is not None:
            return 3
        return 1 if self.findings else 0

    def to_json(self) -> str:
        """Serialise the report deterministically."""
        payload = {
            "exit_code": self.exit_code(),
            "error": self.error,
            "stages": self.stages,
            "notices": self.notices,
            "findings": [asdict(item) for item in self.findings],
        }
        return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _utc_today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def _run_tool(
    command: list[str],
    *,
    timeout: float,
    env: dict[str, str] | None = None,
    check: bool = False,
    capture_output: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a pinned tool binary in text mode with a hard timeout."""
    return subprocess.run(  # nosec B603
        command,
        env=env,
        check=check,
        capture_output=capture_output,
        text=True,
        timeout=timeout,
    )


def _machine() -> str:
    return os.uname().machine


def _https_open(url: str, timeout: int) -> bytes:
    """Download an https URL with a timeout and a size cap."""
    if not url.startswith("https://"):
        raise ToolError(f"refusing non-https URL: {url}")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # nosec B310
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise ToolError(f"download failed for {url}: {exc}") from exc
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ToolError(f"download exceeds {MAX_DOWNLOAD_BYTES} bytes: {url}")
    return data


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys, anchors, aliases and complex keys."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        event = self.peek_event()
        if event.anchor is not None:
            line = event.start_mark.line + 1
            message = f"YAML anchors and aliases are not allowed (line {line})"
            raise PinSyntaxError(message)
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        seen: set[str] = set()
        for key_node, _ in node.value:
            if not isinstance(key_node, yaml.ScalarNode):
                line = key_node.start_mark.line + 1
                raise PinSyntaxError(f"non-scalar mapping key at line {line}")
            marker = repr(self.construct_object(key_node, deep=True))
            if marker in seen:
                raise DuplicateKeyError(marker, key_node.start_mark.line + 1)
            seen.add(marker)
        return super().construct_mapping(node, deep=deep)


def _read_bounded(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_YAML_BYTES + 1)
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc}") from exc
    if len(raw) > MAX_YAML_BYTES:
        raise UsageError(f"{path} is larger than {MAX_YAML_BYTES} bytes")
    return raw


def _load_document(path: Path) -> Any:
    raw = _read_bounded(path)
    try:
        return yaml.load(raw, Loader=_StrictLoader)  # nosec B506
    except yaml.YAMLError as exc:
        raise UsageError(f"{path}: invalid YAML: {exc}") from exc


def load_pins(path: Path, label: str) -> tuple[Any, list[Finding]]:
    """Load a pin file; a duplicate key is PV011, other refused YAML is PV001."""
    try:
        return _load_document(path), []
    except DuplicateKeyError as exc:
        return None, [Finding("PV011", label, "", str(exc))]
    except PinSyntaxError as exc:
        return None, [Finding("PV001", label, "", str(exc))]


def _as_map(value: Any) -> dict[Any, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _finding(ctx: Context, rule: str, path: str, message: str) -> Finding:
    return Finding(rule, ctx.file, path, message)


def _check_keys(
    ctx: Context,
    path: str,
    node: Any,
    required: Mapping[str, Any],
    optional: Mapping[str, Any],
) -> list[Finding]:
    """PV001: required keys, no unknown keys, simple types."""
    if not isinstance(node, dict):
        return [_finding(ctx, "PV001", path, "must be a mapping")]
    allowed = {**required, **optional}
    findings = [
        _finding(ctx, "PV001", path, f"unknown key {key!r}")
        for key in node
        if key not in allowed
    ]
    for key, expected in allowed.items():
        if key in node and expected is not None:
            if not isinstance(node[key], expected):
                message = f"must be of type {expected.__name__}"
                findings.append(_finding(ctx, "PV001", _join(path, key), message))
    findings.extend(
        _finding(ctx, "PV001", _join(path, key), "required key is missing")
        for key in required
        if key not in node
    )
    return findings


def _check_root(ctx: Context, data: Any) -> list[Finding]:
    required: dict[str, Any] = {"schema_version": None, "addons": dict}
    optional: dict[str, Any] = {"tools": dict, "build_images": dict}
    if not ctx.fixture_mode:
        optional["age_waivers"] = list
    findings = _check_keys(ctx, "", data, required, optional)
    root = _as_map(data)
    version = root.get("schema_version")
    if "schema_version" in root and (
        type(version) is not int or version != SCHEMA_VERSION
    ):
        message = f"schema_version must be {SCHEMA_VERSION}"
        findings.append(_finding(ctx, "PV001", "schema_version", message))
    if not ctx.fixture_mode and isinstance(data, dict) and "tools" not in data:
        findings.append(_finding(ctx, "PV001", "tools", "required key is missing"))
    return findings


def _check_dates(ctx: Context, path: str, entry: Mapping[Any, Any]) -> list[Finding]:
    """PV006 (real dates, ordering, not future) and PV007 (14-day age)."""
    names = ("released", "adopted")
    values = {name: entry[name] for name in names if name in entry}
    invalid = [
        _finding(ctx, "PV006", _join(path, name), "must be a YYYY-MM-DD date")
        for name, value in values.items()
        if type(value) is not dt.date
    ]
    if invalid or len(values) < len(names):
        return invalid
    released, adopted = values["released"], values["adopted"]
    if released > adopted:
        message = "released is after adopted"
        return [_finding(ctx, "PV006", _join(path, "released"), message)]
    if adopted > ctx.today:
        message = f"adopted is in the future (today is {ctx.today.isoformat()} UTC)"
        return [_finding(ctx, "PV006", _join(path, "adopted"), message)]
    age = (adopted - released).days
    if age < MINIMUM_RELEASE_AGE_DAYS:
        message = f"age is {age} days; at least {MINIMUM_RELEASE_AGE_DAYS} required"
        return [_finding(ctx, "PV007", _join(path, "adopted"), message)]
    return []


def _archive_sha256(root: Path, chart: Mapping[Any, Any]) -> str:
    """The sha256 of the vendored upstream chart archive, or ``missing``."""
    chart_dir, _problem = _local_chart_dir(root, chart)
    name = f"{chart.get('name')}-{chart.get('version')}.tgz"
    archive = chart_dir / "charts" / name if chart_dir else None
    if archive is None or not archive.is_file():
        return "missing"
    return hashlib.sha256(archive.read_bytes()).hexdigest()


def _waiver_pin_problems(
    root: Path, waiver: Mapping[Any, Any], addon: Mapping[Any, Any]
) -> list[str]:
    """Every value of the waiver that differs from the add-on's pin."""
    chart = _as_map(addon.get("chart"))
    wanted = {
        "chart.version": (waiver["chart"]["version"], chart.get("version")),
        "chart.archive_sha256": (
            waiver["chart"]["archive_sha256"],
            _archive_sha256(root, chart),
        ),
        "released": (waiver["released"], addon.get("released")),
    }
    problems = [
        f"{key} {want} differs from the pin, which has {got}"
        for key, (want, got) in wanted.items()
        if want != got
    ]
    if not waiver["images"] or addon.get("images") != waiver["images"]:
        problems.append("the pin must have exactly the images of the waiver")
    if (waiver["addon"], waiver["chart"]["version"]) not in WAIVED_RELEASES:
        problems.append("the owner approved no waiver for this release")
    return problems


def _waiver_date_problems(
    waiver: Mapping[Any, Any], adopted: Any, today: dt.date
) -> list[str]:
    """The waiver covers one adoption inside the 14 days, and is still needed."""
    end = waiver["released"] + dt.timedelta(days=MINIMUM_RELEASE_AGE_DAYS)
    problems = []
    if waiver["expires"] != end:
        problems.append(f"expires must be {end}, when the release is 14 days old")
    if not waiver["released"] <= waiver["approved"] <= today:
        problems.append("approved must lie between the release and today")
    if type(adopted) is not dt.date or not waiver["approved"] <= adopted < end:
        problems.append(
            f"it covers only an adoption from {waiver['approved']} to {end}"
        )
    return problems


def _waiver_shape_findings(ctx: Context, path: str, waiver: Any) -> list[Finding]:
    """PV001: every key and type of one waiver."""
    findings = _check_keys(ctx, path, waiver, _SCHEMA_AGE_WAIVER, {})
    waiver = _as_map(waiver)
    if isinstance(waiver.get("chart"), dict):
        child = _join(path, "chart")
        findings += _check_keys(ctx, child, waiver["chart"], _SCHEMA_WAIVER_CHART, {})
    images = waiver.get("images")
    for index, image in enumerate(images if isinstance(images, list) else []):
        child = f"{path}.images[{index}]"
        findings += _check_keys(ctx, child, image, _SCHEMA_WAIVER_IMAGE, {})
    findings += [
        _finding(ctx, "PV001", _join(path, key), "must be a date without a time")
        for key in ("released", "approved", "expires")
        if isinstance(waiver.get(key), dt.datetime)
    ]
    return findings


def _check_age_waiver(
    ctx: Context, data: Mapping[Any, Any], path: str, waiver: Any
) -> tuple[str | None, list[Finding]]:
    """PV016: the add-on whose PV007 is waived, or why the waiver is void."""
    findings = _waiver_shape_findings(ctx, path, waiver)
    if findings:
        return None, findings
    addon = _as_map(_as_map(data.get("addons")).get(waiver["addon"]))
    problems = _waiver_pin_problems(ctx.root, waiver, addon)
    problems += _waiver_date_problems(waiver, addon.get("adopted"), ctx.today)
    if not problems:
        return waiver["addon"], []
    message = f"{'; '.join(problems)}. Delete this waiver, which no longer applies"
    return None, [_finding(ctx, "PV016", path, message)]


def _check_age_waivers(
    ctx: Context, data: Mapping[Any, Any]
) -> tuple[set[str], list[Finding]]:
    """The paths whose PV007 is waived, and the findings of all waivers."""
    waivers = data.get("age_waivers")
    if ctx.fixture_mode or not isinstance(waivers, list):
        return set(), []
    paths, findings = set(), []
    for index, waiver in enumerate(waivers):
        addon, found = _check_age_waiver(ctx, data, f"age_waivers[{index}]", waiver)
        findings += found
        if addon is not None:
            paths.add(f"addons.{addon}.adopted")
    return paths, findings


def age_waiver_notice(waiver: Any, today: dt.date) -> str:
    """The reminder to remove one age waiver from its end date on, or ``""``.

    It is a warning and not a finding. The date alone must not turn ``main`` red,
    and from that date on the waived release has reached the required age.
    """
    waiver = _as_map(waiver)
    expires = waiver.get("expires")
    if type(expires) is not dt.date or today < expires:
        return ""
    addon = waiver.get("addon")
    return (
        f"PV016 the age waiver of {addon} ended on {expires}. In one change, delete "
        f"its age_waivers entry from {PINS_PATH} and set addons.{addon}.adopted to "
        "the date of that change. This is a warning; the check still passes."
    )


def _notices(pins: Path, today: dt.date) -> list[str]:
    """Print the reminders as GitHub annotations and return them."""
    data, _findings = load_pins(pins, str(pins))
    waivers = _as_map(data).get("age_waivers")
    found = [
        age_waiver_notice(waiver, today)
        for waiver in (waivers if isinstance(waivers, list) else [])
    ]
    notices = [notice for notice in found if notice]
    for notice in notices:
        print(f"::warning file={PINS_PATH}::{notice}")
    return notices


def _tool_version_ok(name: str, version: Any) -> bool:
    if not isinstance(version, str) or not _TOOL_VERSION.fullmatch(version):
        return False
    return name != "helm" or version.startswith("3.")


def _schema_location_ok(location: Any) -> bool:
    match = _SCHEMA_LOCATION.fullmatch(location) if isinstance(location, str) else None
    return match is not None and ".." not in match["suffix"].split("/")


def _kubeconform_findings(
    ctx: Context, path: str, tool: Mapping[Any, Any]
) -> list[Finding]:
    findings = []
    version = tool.get("kubernetes_version")
    if "kubernetes_version" in tool and not (
        isinstance(version, str) and _KUBERNETES_VERSION.fullmatch(version)
    ):
        message = "kubernetes_version must look like 1.NN.0"
        findings.append(
            _finding(ctx, "PV030", _join(path, "kubernetes_version"), message)
        )
    for key in ("schema_location", "fallback_schema_location"):
        if key in tool and not _schema_location_ok(tool[key]):
            message = (
                f"{key} must be bound to a 40-hex kubernetes-json-schema commit "
                "with a suffix of [A-Za-z0-9._{}/-] and no '..' segment"
            )
            findings.append(_finding(ctx, "PV030", _join(path, key), message))
    return findings


def _sha256_findings(ctx: Context, path: str, tool: Mapping[Any, Any]) -> list[Finding]:
    findings = []
    shas = _as_map(tool.get("sha256"))
    for arch in ARCHES if "sha256" in tool else ():
        value = shas.get(arch)
        if not (isinstance(value, str) and _SHA256_HEX.fullmatch(value)):
            message = "sha256 must be 64 lowercase hex characters"
            findings.append(_finding(ctx, "PV030", f"{path}.sha256.{arch}", message))
    findings.extend(
        _finding(ctx, "PV030", f"{path}.sha256.{arch}", "unsupported architecture key")
        for arch in shas
        if arch not in ARCHES
    )
    return findings


def _kubernetes_minor(tools: Mapping[Any, Any]) -> str | None:
    version = _as_map(tools.get("kubeconform")).get("kubernetes_version")
    match = _KUBERNETES_VERSION.fullmatch(version) if isinstance(version, str) else None
    return match["minor"] if match else None


def _node_tag_message(tag: Any, match: re.Match[str] | None, minor: str | None) -> str:
    """Return the PV030 message for a node image tag, or ``""`` when it is fine."""
    if match is None:
        if isinstance(tag, str) and tag.lower() in FLOATING_TAGS:
            return f"floating node image tag {tag!r}"
        return f"node image tag {tag!r} is not an exact v1.MINOR.PATCH[-suffix]"
    if minor is not None and match["minor"] != minor:
        return (
            f"node image Kubernetes minor 1.{match['minor']} differs from "
            f"tools.kubeconform.kubernetes_version minor 1.{minor}"
        )
    return ""


def _node_image_findings(
    ctx: Context, path: str, image: Mapping[Any, Any], minor: str | None
) -> list[Finding]:
    """PV030: exact non-floating node tag, sha256 digest, kubeconform minor."""
    findings = []
    tag = image.get("tag")
    match = _NODE_IMAGE_TAG.fullmatch(tag) if isinstance(tag, str) else None
    message = _node_tag_message(tag, match, minor) if "tag" in image else ""
    if message:
        findings.append(_finding(ctx, "PV030", _join(path, "tag"), message))
    digest = image.get("digest")
    if "digest" in image and not (
        isinstance(digest, str) and _DIGEST.fullmatch(digest)
    ):
        message = "digest is malformed; expected sha256:<64 lowercase hex>"
        findings.append(_finding(ctx, "PV030", _join(path, "digest"), message))
    return findings


def _tool_findings(ctx: Context, name: str, tool: Mapping[Any, Any]) -> list[Finding]:
    path = f"tools.{name}"
    findings = []
    if "version" in tool and not _tool_version_ok(name, tool["version"]):
        suffix = " on major 3" if name == "helm" else ""
        message = f"version must be an exact MAJOR.MINOR.PATCH{suffix}"
        findings.append(_finding(ctx, "PV030", _join(path, "version"), message))
    findings.extend(_sha256_findings(ctx, path, tool))
    if name == "kubeconform":
        findings.extend(_kubeconform_findings(ctx, path, tool))
    return findings


def _check_node_image(
    ctx: Context, name: str, tools: Mapping[Any, Any], base_image: Any = None
) -> list[Finding]:
    image = _as_map(tools.get(name)).get("node_image")
    if not isinstance(image, dict):
        return []
    path = f"tools.{name}.node_image"
    findings = _check_keys(ctx, path, image, _SCHEMA_NODE_IMAGE, {})
    findings.extend(_node_image_findings(ctx, path, image, _kubernetes_minor(tools)))
    findings.extend(_check_dates(ctx, path, image))
    findings.extend(_build_image_bump_findings(ctx, path, image, _as_map(base_image)))
    return findings


def _tool_bump_findings(
    ctx: Context, path: str, head: Mapping[Any, Any], base: Mapping[Any, Any]
) -> list[Finding]:
    """PV009: a changed tool version needs new checksums and dates."""
    if head.get("version") == base.get("version"):
        return []
    head_sha, base_sha = _as_map(head.get("sha256")), _as_map(base.get("sha256"))
    fields = [
        (f"sha256.{arch}", head_sha.get(arch), base_sha.get(arch)) for arch in ARCHES
    ]
    fields.extend(
        (name, head.get(name), base.get(name)) for name in ("released", "adopted")
    )
    return [
        _finding(ctx, "PV009", path, f"tool version changed but {name} did not")
        for name, new, old in fields
        if new is not None and new == old
    ]


def _check_tool(
    ctx: Context, name: str, present: Mapping[Any, Any], base_tool: Any
) -> list[Finding]:
    tool = _as_map(present.get(name))
    path = f"tools.{name}"
    schema = {
        **_SCHEMA_TOOL,
        **(_SCHEMA_KUBECONFORM if name == "kubeconform" else {}),
        **(_SCHEMA_NODE_TOOL if name in NODE_IMAGE_TOOLS else {}),
    }
    optional = _SCHEMA_KUBECONFORM_OPTIONAL if name == "kubeconform" else {}
    findings: list[Finding] = []
    if isinstance(present.get(name), dict):
        findings.extend(_check_keys(ctx, path, tool, schema, optional))
    findings.extend(_tool_findings(ctx, name, tool))
    findings.extend(_check_dates(ctx, path, tool))
    base = _as_map(base_tool)
    findings.extend(_tool_bump_findings(ctx, path, tool, base))
    if name in NODE_IMAGE_TOOLS:
        findings.extend(_check_node_image(ctx, name, present, base.get("node_image")))
    return findings


def _check_tools(ctx: Context, tools: Any, base: Any = None) -> list[Finding]:
    required = {name: dict for name in TOOL_NAMES}
    optional_names = (*PUBLISH_TOOL_NAMES, *HOST_TOOL_NAMES, *LOCAL_TOOL_NAMES)
    optional = {name: dict for name in optional_names}
    findings = _check_keys(ctx, "tools", tools, required, optional)
    present = _as_map(tools)
    base_tools = _as_map(base)
    for name in (*TOOL_NAMES, *(n for n in optional_names if n in present)):
        findings.extend(_check_tool(ctx, name, present, base_tools.get(name)))
    return findings


def _build_image_findings(
    ctx: Context, path: str, entry: Mapping[Any, Any]
) -> list[Finding]:
    findings = []
    image = entry.get("image")
    if isinstance(image, str) and not _IMAGE_REPOSITORY.fullmatch(image):
        message = "image must be a repository name without tag or digest"
        findings.append(_finding(ctx, "PV001", _join(path, "image"), message))
    if "tag" in entry:
        findings.extend(_image_tag_findings(ctx, _join(path, "tag"), entry["tag"]))
    findings.extend(_digest_findings(ctx, path, entry))
    findings.extend(_check_dates(ctx, path, entry))
    return findings


def _build_image_bump_findings(
    ctx: Context, path: str, head: Mapping[Any, Any], base: Mapping[Any, Any]
) -> list[Finding]:
    if head.get("tag") == base.get("tag"):
        return []
    fields = ("digest", "released", "adopted")
    return [
        _finding(ctx, "PV009", path, f"image tag changed but {name} did not")
        for name in fields
        if head.get(name) is not None and head.get(name) == base.get(name)
    ]


def _check_build_images(ctx: Context, images: Any, base: Any) -> list[Finding]:
    if not isinstance(images, dict):
        return [_finding(ctx, "PV001", "build_images", "must be a mapping")]
    base_images = _as_map(base)
    findings: list[Finding] = []
    repositories: list[str] = []
    for key, entry in images.items():
        path = f"build_images.{key}"
        findings.extend(
            _check_keys(ctx, path, entry, _SCHEMA_BUILD_IMAGE, {"digest": None})
        )
        if not (isinstance(key, str) and _ADDON_KEY.fullmatch(key)):
            message = "build image key must be a DNS label (lowercase, digits, '-')"
            findings.append(_finding(ctx, "PV002", path, message))
        if not isinstance(entry, dict):
            continue
        findings.extend(_build_image_findings(ctx, path, entry))
        if isinstance(entry.get("image"), str):
            repositories.append(entry["image"])
        findings.extend(
            _build_image_bump_findings(ctx, path, entry, _as_map(base_images.get(key)))
        )
    findings.extend(
        _finding(ctx, "PV011", "build_images", f"duplicate build image {repository!r}")
        for repository in sorted(
            {name for name in repositories if repositories.count(name) > 1}
        )
    )
    return findings


def _check_chart_schema(
    ctx: Context, path: str, chart: Mapping[Any, Any]
) -> list[Finding]:
    findings = _check_keys(ctx, path, chart, _SCHEMA_CHART, _SCHEMA_CHART_OPTIONAL)
    source = chart.get("source")
    if not isinstance(source, str):
        return findings
    if source not in SOURCES:
        message = f"source must be one of {', '.join(SOURCES)}"
        findings.append(_finding(ctx, "PV001", _join(path, "source"), message))
        return findings
    needed = _SOURCE_REQUIRES[source]
    if needed not in chart:
        message = f"required for source {source}"
        findings.append(_finding(ctx, "PV001", _join(path, needed), message))
    if "upstream" in chart and not (chart["upstream"] is False and source == "local"):
        message = "upstream is only allowed as false with source local"
        findings.append(_finding(ctx, "PV001", _join(path, "upstream"), message))
    return findings


def _check_addon_schema(ctx: Context, path: str, addon: Any) -> list[Finding]:
    findings = _check_keys(ctx, path, addon, _SCHEMA_ADDON, {"fixture": bool})
    chart = _as_map(addon).get("chart")
    if isinstance(chart, dict):
        findings.extend(_check_chart_schema(ctx, _join(path, "chart"), chart))
    for index, image in enumerate(_as_list(_as_map(addon).get("images"))):
        image_path = f"{path}.images[{index}]"
        findings.extend(
            _check_keys(ctx, image_path, image, _SCHEMA_IMAGE, {"digest": None})
        )
    return findings


def _digest_findings(
    ctx: Context, path: str, owner: Mapping[Any, Any]
) -> list[Finding]:
    """PV005: a digest is present and is lowercase sha256."""
    value = owner.get("digest")
    if isinstance(value, str) and _DIGEST.fullmatch(value):
        return []
    state = "missing" if "digest" not in owner else "malformed"
    message = f"digest is {state}; expected sha256:<64 lowercase hex>"
    return [_finding(ctx, "PV005", _join(path, "digest"), message)]


def _tree_digest(chart_dir: Path) -> str:
    """Deterministic sha256 over a chart directory tree."""
    entries = []
    for item in chart_dir.rglob("*"):
        if item.is_symlink():
            raise UsageError(f"{item}: symlinks are not allowed in a pinned chart")
        # Tools leave these behind, so CI would get another digest. They may not be left
        # out of the digest either, because Helm renders any file below templates/.
        if item.name in ("__pycache__", ".DS_Store"):
            raise UsageError(f"{item}: delete it, it must not be in a pinned chart")
        if item.is_file():
            entries.append((item.relative_to(chart_dir).as_posix(), item))
    manifest = "".join(
        f"{rel}\0{hashlib.sha256(item.read_bytes()).hexdigest()}\n"
        for rel, item in sorted(entries)
    )
    return "sha256:" + hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def _local_chart_dir(root: Path, chart: Mapping[Any, Any]) -> tuple[Path | None, str]:
    raw = chart.get("path")
    if not isinstance(raw, str) or not raw:
        return None, "path must be a non-empty string"
    if Path(raw).is_absolute():
        return None, "path must be relative to the repository root"
    resolved_root = root.resolve()
    resolved = (resolved_root / raw).resolve()
    if not resolved.is_relative_to(resolved_root):
        return None, "path escapes the repository root"
    if not resolved.is_dir():
        return None, "path is not a directory"
    return resolved, ""


def _local_findings(ctx: Context, path: str, chart: Mapping[Any, Any]) -> list[Finding]:
    """PV010 path containment and PV008 tree digest for local charts."""
    if chart.get("source") != "local" or "path" not in chart:
        return []
    chart_dir, problem = _local_chart_dir(ctx.root, chart)
    path_key = _join(_join(path, "chart"), "path")
    if chart_dir is None:
        return [_finding(ctx, "PV010", path_key, problem)]
    digest = chart.get("digest")
    if not (isinstance(digest, str) and _DIGEST.fullmatch(digest)):
        return []
    expected = _tree_digest(chart_dir)
    if digest != expected:
        message = f"digest does not match the chart tree; expected {expected}"
        return [_finding(ctx, "PV008", _join(_join(path, "chart"), "digest"), message)]
    return []


def _fixture_findings(
    ctx: Context, path: str, addon: Mapping[Any, Any]
) -> list[Finding]:
    if ctx.fixture_mode and addon.get("fixture") is not True:
        message = "entries in a fixture pin file must set fixture: true"
        return [_finding(ctx, "PV010", path, message)]
    if not ctx.fixture_mode and "fixture" in addon:
        message = "fixture entries are forbidden in the real pin file"
        return [_finding(ctx, "PV010", _join(path, "fixture"), message)]
    return []


def _chart_findings(ctx: Context, path: str, chart: Mapping[Any, Any]) -> list[Finding]:
    chart_path = _join(path, "chart")
    findings = []
    version = chart.get("version")
    if "version" in chart and not (
        isinstance(version, str) and _CHART_VERSION.fullmatch(version)
    ):
        message = f"chart version {version!r} is not an exact MAJOR.MINOR.PATCH"
        findings.append(_finding(ctx, "PV003", _join(chart_path, "version"), message))
    findings.extend(_digest_findings(ctx, chart_path, chart))
    findings.extend(_local_findings(ctx, path, chart))
    return findings


def _image_tag_findings(ctx: Context, path: str, tag: Any) -> list[Finding]:
    if isinstance(tag, str) and tag.lower() in FLOATING_TAGS:
        return [_finding(ctx, "PV004", path, f"floating image tag {tag!r}")]
    if isinstance(tag, str) and _IMAGE_TAG.fullmatch(tag):
        return []
    message = f"image tag {tag!r} is not an exact MAJOR.MINOR.PATCH[-suffix]"
    return [_finding(ctx, "PV004", path, message)]


def _image_key(image: Mapping[Any, Any]) -> str:
    """Name of a pin; an image of PER_MAJOR_IMAGES has one pin per major version."""
    name = str(image.get("name"))
    if name not in PER_MAJOR_IMAGES:
        return name
    return f"{name} {str(image.get('tag')).split('.', 1)[0]}"


def _image_findings(ctx: Context, path: str, addon: Mapping[Any, Any]) -> list[Finding]:
    findings = []
    names: list[str] = []
    for index, image in enumerate(_as_list(addon.get("images"))):
        if not isinstance(image, dict):
            continue
        image_path = f"{path}.images[{index}]"
        if "tag" in image:
            findings.extend(
                _image_tag_findings(ctx, _join(image_path, "tag"), image["tag"])
            )
        findings.extend(_digest_findings(ctx, image_path, image))
        if isinstance(image.get("name"), str):
            names.append(_image_key(image))
            if image["name"] in PER_MAJOR_IMAGES:
                names.append(f"{image['name']}@{image.get('digest')}")
    findings.extend(
        _finding(ctx, "PV011", _join(path, "images"), f"duplicate image name {name!r}")
        for name in sorted({name for name in names if names.count(name) > 1})
    )
    return findings


def _named_images(addon: Mapping[Any, Any]) -> list[Mapping[Any, Any]]:
    return [
        image
        for image in _as_list(addon.get("images"))
        if isinstance(image, dict) and isinstance(image.get("name"), str)
    ]


def _chart_bump_findings(
    ctx: Context, path: str, head: Mapping[Any, Any], base: Mapping[Any, Any]
) -> list[Finding]:
    head_chart, base_chart = _as_map(head.get("chart")), _as_map(base.get("chart"))
    if head_chart.get("version") == base_chart.get("version"):
        return []
    fields = (
        ("chart.digest", head_chart.get("digest"), base_chart.get("digest")),
        ("released", head.get("released"), base.get("released")),
        ("adopted", head.get("adopted"), base.get("adopted")),
    )
    return [
        _finding(ctx, "PV009", path, f"chart version changed but {name} did not")
        for name, new, old in fields
        if new is not None and new == old
    ]


def _image_bump_findings(
    ctx: Context, path: str, head: Mapping[Any, Any], base: Mapping[Any, Any]
) -> list[Finding]:
    findings = []
    for image in _named_images(head):
        name = image["name"]
        old = [item for item in _named_images(base) if item["name"] == name]
        if image.get("tag") in [item.get("tag") for item in old]:
            continue
        digest = image.get("digest")
        if digest is not None and digest in [item.get("digest") for item in old]:
            message = f"image {name!r} tag changed but digest did not"
            findings.append(_finding(ctx, "PV009", path, message))
    return findings


def _check_addon(
    ctx: Context, key: Any, addon: Any, base: Mapping[Any, Any] | None
) -> list[Finding]:
    path = f"addons.{key}"
    findings = _check_addon_schema(ctx, path, addon)
    if not (isinstance(key, str) and _ADDON_KEY.fullmatch(key)):
        message = "add-on key must be a DNS label (lowercase, digits, '-', max 63)"
        findings.append(_finding(ctx, "PV002", path, message))
    if not isinstance(addon, dict):
        return findings
    entry = addon
    if isinstance(entry.get("chart"), dict):
        findings.extend(_chart_findings(ctx, path, entry["chart"]))
    findings.extend(_image_findings(ctx, path, entry))
    findings.extend(_check_dates(ctx, path, entry))
    findings.extend(_fixture_findings(ctx, path, entry))
    if base is not None:
        findings.extend(_chart_bump_findings(ctx, path, entry, base))
        findings.extend(_image_bump_findings(ctx, path, entry, base))
    return findings


def check_document(ctx: Context, data: Any, base: Any) -> list[Finding]:
    """Run PV001-PV011 and PV030 on a loaded pin document."""
    findings = _check_root(ctx, data)
    if not isinstance(data, dict):
        return findings
    if "tools" in data:
        findings.extend(_check_tools(ctx, data["tools"], _as_map(base).get("tools")))
    if "build_images" in data:
        findings.extend(
            _check_build_images(
                ctx, data["build_images"], _as_map(base).get("build_images")
            )
        )
    waived, waiver_findings = _check_age_waivers(ctx, data)
    findings.extend(waiver_findings)
    base_addons = _as_map(_as_map(base).get("addons")) if base is not None else {}
    for key, addon in _as_map(data.get("addons")).items():
        base_addon = (
            base_addons.get(key) if isinstance(base_addons.get(key), dict) else None
        )
        findings.extend(
            item
            for item in _check_addon(ctx, key, addon, base_addon)
            if item.rule != "PV007" or item.path not in waived
        )
    return findings


def _load_base(path: str | None) -> Any:
    if path is None or not Path(path).is_file():
        return None
    try:
        return _load_document(Path(path))
    except PinSyntaxError as exc:
        raise UsageError(f"{path}: {exc}") from exc


def _restrict_codes(findings: Sequence[Finding]) -> set[str]:
    return {item.rule for item in findings}


def run_check(
    pins: Path,
    *,
    root: Path,
    deps: Deps,
    base: str | None = None,
    fixture_mode: bool = False,
    renovate_config: str | None = None,
    label: str | None = None,
) -> list[Finding]:
    """Check one pin file and return its findings."""
    file_label = label or str(pins)
    data, findings = load_pins(pins, file_label)
    if findings:
        return findings
    ctx = Context(file_label, deps.clock(), root, fixture_mode)
    findings = check_document(ctx, data, _load_base(base))
    if renovate_config and not fixture_mode:
        findings.extend(renovate_findings(ctx, pins, data, Path(renovate_config)))
    return findings


def _fixture_case_findings(path: Path, *, root: Path, deps: Deps) -> list[Finding]:
    real = path.name.startswith("real-")
    return run_check(path, root=root, deps=deps, fixture_mode=not real)


def _fixture_expectation(
    path: Path, found: Sequence[Finding], expect_pass: bool
) -> list[Finding]:
    label = str(path)
    rules = _restrict_codes(found)
    if expect_pass:
        if not found:
            return []
        message = f"pass fixture produced {', '.join(sorted(rules))}"
        return [Finding("FIXTURE", label, "", message)]
    match = _FIXTURE_NAME.fullmatch(path.name)
    if match and rules == {match.group(1)}:
        return []
    expected = match.group(1) if match else "a PVnnn- prefix"
    message = (
        f"fail fixture must yield exactly {expected}; got {sorted(rules) or 'nothing'}"
    )
    return [Finding("FIXTURE", label, "", message)]


def run_fixtures(directory: Path, *, root: Path, deps: Deps) -> list[Finding]:
    """Check every policy fixture in pass/ and fail/."""
    findings: list[Finding] = []
    for name, expect_pass in (("pass", True), ("fail", False)):
        files = sorted((directory / name).glob("*.yaml"))
        if not files:
            message = f"no fixtures found in {directory / name}"
            findings.append(Finding("FIXTURE", str(directory / name), "", message))
        for path in files:
            found = _fixture_case_findings(path, root=root, deps=deps)
            findings.extend(_fixture_expectation(path, found, expect_pass))
    return findings


def _js_regex_to_python(pattern: str) -> re.Pattern[str]:
    if _RENOVATE_UNSUPPORTED.search(pattern):
        raise ValueError("only '(?:' and '(?<name>' groups are supported")
    converted = _RENOVATE_NAMED_GROUP.sub(r"(?P<\1>", pattern)
    try:
        return re.compile(converted)
    except re.error as exc:
        raise ValueError(f"regex does not compile: {exc}") from exc


def _extract_renovate_deps(
    config: Mapping[str, Any], text: str
) -> tuple[set[tuple[str, str, str, str]], list[str]]:
    extracted: set[tuple[str, str, str, str]] = set()
    problems: list[str] = []
    for manager in _as_list(config.get("customManagers")):
        for pattern in _as_list(_as_map(manager).get("matchStrings")):
            try:
                compiled = _js_regex_to_python(str(pattern))
            except ValueError as exc:
                problems.append(f"{exc}: {pattern}")
                continue
            for match in compiled.finditer(text):
                group = match.groupdict()
                extracted.add(
                    (
                        group.get("depName") or "",
                        group.get("currentValue") or "",
                        group.get("currentDigest") or "",
                        group.get("depType") or "",
                    )
                )
    return extracted, problems


def _expected_renovate_deps(
    addons: Mapping[Any, Any],
) -> set[tuple[str, str, str, str]]:
    expected = set()
    for key, addon in addons.items():
        entry = _as_map(addon)
        chart = _as_map(entry.get("chart"))
        if chart.get("upstream") is not False:
            name, version = str(chart.get("name")), str(chart.get("version"))
            expected.add((name, version, "", str(key)))
        for image in _as_list(entry.get("images")):
            item = _as_map(image)
            expected.add(
                (
                    str(item.get("name")),
                    str(item.get("tag")),
                    str(item.get("digest")),
                    str(key),
                )
            )
    return expected


def _package_rule_findings(
    ctx: Context, config: Mapping[str, Any], keys: Sequence[str]
) -> list[Finding]:
    """PV013: exactly one per-add-on packageRule for every real add-on."""
    seen: dict[str, int] = {}
    findings = []
    for rule in _as_list(config.get("packageRules")):
        group = _as_map(rule).get("groupName")
        if not (isinstance(group, str) and group.startswith(RENOVATE_GROUP_PREFIX)):
            continue
        key = group[len(RENOVATE_GROUP_PREFIX) :]
        seen[key] = seen.get(key, 0) + 1
        if _as_map(rule).get("matchDepTypes") != [key] or _as_map(rule).get(
            "matchFileNames"
        ) != [PINS_PATH]:
            message = f"rule for {key!r} must match depType {key!r} in {PINS_PATH}"
            findings.append(_finding(ctx, "PV013", "packageRules", message))
    for key in sorted(set(keys) | set(seen)):
        count = seen.get(key, 0)
        if count != 1 or key not in keys:
            message = f"expected one packageRule for {key!r}, found {count}"
            findings.append(_finding(ctx, "PV013", "packageRules", message))
    return findings


def renovate_findings(
    ctx: Context, pins: Path, data: Any, config_path: Path
) -> list[Finding]:
    """PV012 extraction parity and PV013 packageRule parity."""
    try:
        config = json.loads(_read_bounded(config_path))
    except ValueError as exc:
        raise UsageError(f"{config_path}: invalid JSON: {exc}") from exc
    text = _read_bounded(pins).decode("utf-8", errors="replace")
    addons = _as_map(_as_map(data).get("addons"))
    extracted, problems = _extract_renovate_deps(_as_map(config), text)
    expected = _expected_renovate_deps(addons)
    findings = [_finding(ctx, "PV012", str(config_path), item) for item in problems]
    for label, items in (
        ("missing from Renovate extraction", expected - extracted),
        ("unexpected Renovate extraction", extracted - expected),
    ):
        findings.extend(
            _finding(ctx, "PV012", f"addons.{item[3]}", f"{label}: {item[:3]}")
            for item in sorted(items)
        )
    keys = [str(key) for key in addons]
    findings.extend(_package_rule_findings(ctx, _as_map(config), keys))
    return findings


def _pin_value(data: Any, source: tuple[str, ...]) -> str | None:
    """Return the expected workflow text for a pin, or None when it is absent."""
    node: Any = data
    for part in source:
        node = _as_map(node).get(part)
    if source[0] != "build_images":
        return node if isinstance(node, str) else None
    entry = _as_map(node)
    parts = [entry.get(name) for name in ("image", "tag", "digest")]
    if not all(isinstance(part, str) for part in parts):
        return None
    return f"{parts[0]}:{parts[1]}@{parts[2]}"


def _workflow_env(path: Path) -> tuple[dict[Any, Any], str]:
    if not path.is_file():
        return {}, "workflow file is missing"
    try:
        document = yaml.safe_load(_read_bounded(path))
    except yaml.YAMLError as exc:
        return {}, f"workflow is not valid YAML: {exc}"
    return _as_map(_as_map(document).get("env")), ""


def _drift_message(
    env: Mapping[Any, Any], key: str, source: tuple[str, ...], expected: str | None
) -> str | None:
    if expected is None:
        return f"pin {'.'.join(source)} is missing from {PINS_PATH}"
    if key not in env:
        return f"env key {key} is missing; expected {expected}"
    if env[key] != expected:
        return f"env key {key} differs from {PINS_PATH}; expected {expected}"
    return None


def pin_drift_findings(pins: Path, root: Path) -> list[Finding]:
    """PV014: workflow env pins must equal the real pin file."""
    data, loaded = load_pins(pins, str(pins))
    if loaded:
        return []
    env, problem = _workflow_env(root / PUBLISH_WORKFLOW_PATH)
    if problem:
        return [Finding("PV014", PUBLISH_WORKFLOW_PATH, "", problem)]
    messages = (
        (key, _drift_message(env, key, source, _pin_value(data, source)))
        for key, source in _WORKFLOW_PINS
    )
    return [
        Finding("PV014", PUBLISH_WORKFLOW_PATH, f"env.{key}", message)
        for key, message in messages
        if message is not None
    ]


def _public_key_problem(text: str, declared: str) -> str | None:
    if "PRIVATE KEY" in text:
        return "the public key file contains private key material"
    if not _PUBLIC_KEY_PEM.fullmatch(text):
        return "the public key file is not exactly one PEM public key"
    if declared.strip() != text.strip():
        return "env key COSIGN_PUBLIC_KEY differs from the public key file"
    return None


def signing_key_findings(root: Path) -> list[Finding]:
    """PV015: the signing public key file and the workflow copy must agree."""
    env, problem = _workflow_env(root / PUBLISH_WORKFLOW_PATH)
    if problem:
        return []
    declared = env.get("COSIGN_PUBLIC_KEY")
    declared = declared if isinstance(declared, str) else ""
    key_file = root / SIGNING_PUBLIC_KEY_PATH
    if not key_file.is_file():
        if not declared.strip():
            return []
        message = (
            f"env key COSIGN_PUBLIC_KEY is set but {SIGNING_PUBLIC_KEY_PATH} is missing"
        )
        return [
            Finding("PV015", PUBLISH_WORKFLOW_PATH, "env.COSIGN_PUBLIC_KEY", message)
        ]
    text = _read_bounded(key_file).decode("utf-8", errors="replace")
    message = _public_key_problem(text, declared)
    if message is None:
        return []
    return [Finding("PV015", SIGNING_PUBLIC_KEY_PATH, "", message)]


def _real_pin_findings(pins: Path, root: Path) -> list[Finding]:
    return pin_drift_findings(pins, root) + signing_key_findings(root)


def _is_real_pins(pins: Path, root: Path) -> bool:
    return pins.resolve() == (root / PINS_PATH).resolve()


def _tool_pins(pins: Path, deps: Deps) -> dict[str, Any]:
    data, findings = load_pins(pins, str(pins))
    ctx = Context(str(pins), deps.clock(), pins.parent, False)
    if not findings:
        findings = _check_tools(ctx, _as_map(data).get("tools"))
    if findings:
        detail = "; ".join(item.render() for item in findings[:3])
        raise ToolError(f"tool pins in {pins} are invalid: {detail}")
    return _as_map(data["tools"])


def _write_file(path: Path, content: bytes, mode: int) -> None:
    """Write via an exclusive, non-following staging file, then rename."""
    staging = path.with_name(path.name + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staging.unlink(missing_ok=True)
        with os.fdopen(os.open(staging, flags, 0o600), "wb") as handle:
            handle.write(content)
        staging.chmod(mode)
        staging.replace(path)
    except OSError as exc:
        raise ToolError(f"cannot write {path}: {exc}") from exc


def _extract_member(archive: bytes, member_name: str) -> bytes:
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            member = tar.getmember(member_name)
            handle = tar.extractfile(member) if member.isreg() else None
            if handle is None or member.size > MAX_MEMBER_BYTES:
                raise ToolError(f"archive member {member_name} is not a usable file")
            return handle.read()
    except (KeyError, tarfile.TarError, EOFError, OSError) as exc:
        raise ToolError(f"cannot read archive member {member_name}: {exc}") from exc


def _arch_key(machine: str) -> str:
    arch = _MACHINE_ARCH.get(machine)
    if arch is None:
        raise ToolError(f"unsupported architecture: {machine}")
    return arch


def _download_verified(
    name: str, pin: Mapping[Any, Any], arch: str, deps: Deps
) -> bytes:
    """Download one tool archive and verify its pinned sha256."""
    os_name, cpu = arch.split("-", 1)
    names = {
        "os": os_name,
        "arch": cpu,
        "machine": _RELEASE_MACHINE.get(cpu, cpu),
        "bits": _TRIVY_BITS[cpu],
    }
    url = _TOOL_URLS[name][0].format(version=pin["version"], **names)
    archive = deps.opener(url, DOWNLOAD_TIMEOUT_SECONDS)
    actual = hashlib.sha256(archive).hexdigest()
    if actual != pin["sha256"][arch]:
        raise ToolError(f"{name}: sha256 mismatch for {url}: got {actual}")
    return archive


def _helm_platform_match(entry: Mapping[Any, Any], machine: str) -> bool:
    """Mirror Helm's case-insensitive os/arch match, including an empty arch."""
    os_name = str(entry.get("os") or "").casefold()
    arch = str(entry.get("arch") or "").casefold()
    return os_name == "linux" and arch in ("", machine)


def _check_plugin_command(manifest: Mapping[Any, Any], arch: str) -> None:
    """Require the linux command for this arch to be the extracted binary."""
    expected = f"$HELM_PLUGIN_DIR/untt-{arch}"
    machine = arch.split("-", 1)[1]
    commands = [
        _as_map(entry).get("command")
        for entry in _as_list(manifest.get("platformCommand"))
        if _helm_platform_match(_as_map(entry), machine)
    ]
    top = manifest.get("command")
    wrong = any(command != expected for command in commands)
    if not commands or wrong or top not in (None, expected):
        raise ToolError(
            f"helm-unittest plugin.yaml must run {expected} for {arch}; "
            f"found platformCommand {commands!r} and command {top!r}"
        )


def _check_plugin_manifest(content: bytes, version: str, arch: str) -> None:
    """Require the helm-unittest plugin.yaml version and command to be as pinned."""
    try:
        manifest = _as_map(yaml.safe_load(content))
    except yaml.YAMLError as exc:
        raise ToolError(f"helm-unittest plugin.yaml is not valid YAML: {exc}") from exc
    found = manifest.get("version")
    if found != version:
        raise ToolError(
            f"helm-unittest plugin.yaml version {found!r} does not match pin {version}"
        )
    _check_plugin_command(manifest, arch)


def _tool_files(
    name: str, archive: bytes, pin: Mapping[Any, Any], arch: str
) -> list[tuple[str, bytes, int]]:
    """Extract a tool archive in memory into (relative path, bytes, mode)."""
    os_name, cpu = arch.split("-", 1)
    files = [
        (
            relpath.format(os=os_name, arch=cpu),
            archive
            if member is None
            else _extract_member(archive, member.format(os=os_name, arch=cpu)),
            mode,
        )
        for member, relpath, mode in _TOOL_URLS[name][1]
    ]
    for relpath, content, _mode in files:
        if relpath == _PLUGIN_MANIFEST:
            _check_plugin_manifest(content, pin["version"], arch)
    return files


def install_tools(
    pins: Path,
    dest: Path,
    deps: Deps,
    only: Sequence[str] = DEFAULT_INSTALL_TOOLS,
) -> None:
    """Verify every selected tool download, then write the tools under dest."""
    tools = _tool_pins(pins, deps)
    arch = _arch_key(_machine())
    missing = sorted(set(only) - set(tools))
    if missing:
        raise ToolError(f"{pins}: no pin for the tool(s) {missing!r}")
    pending = []
    for name in only:
        pin = _as_map(tools.get(name))
        archive = _download_verified(name, pin, arch, deps)
        pending.extend(_tool_files(name, archive, pin, arch))
    for relpath, content, mode in pending:
        _write_file(dest / relpath, content, mode)


def parse_only(value: str) -> tuple[str, ...]:
    """Parse an ``--only`` comma list into known names, in the order of the pins."""
    names = {item.strip() for item in value.split(",")}
    unknown = sorted(name for name in names if name not in INSTALLABLE_TOOLS)
    if unknown:
        known = ", ".join(INSTALLABLE_TOOLS)
        raise UsageError(f"--only: unknown tool(s) {unknown!r}; known: {known}")
    return tuple(name for name in INSTALLABLE_TOOLS if name in names)


def _list_items(document: Mapping[Any, Any]) -> list[Any] | None:
    kind = document.get("kind")
    items = document.get("items")
    if isinstance(kind, str) and kind.endswith("List") and isinstance(items, list):
        return items
    return None


def _contains_secret(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("kind") == "Secret":
        return True
    return any(_contains_secret(item) for item in _list_items(node) or [])


def _redact_secret(document: Mapping[Any, Any]) -> dict[Any, Any]:
    redacted = dict(document)
    items = _list_items(document)
    if document.get("kind") == "Secret":
        for key in ("data", "stringData"):
            if isinstance(redacted.get(key), dict):
                redacted[key] = {name: REDACTED for name in redacted[key]}
    elif items is not None:
        redacted["items"] = [
            _redact_secret(item) if isinstance(item, dict) else item for item in items
        ]
    return redacted


def _redact_segment(segment: str) -> str:
    if "Secret" not in segment:
        return segment
    document = yaml.safe_load(segment)
    if not _contains_secret(document):
        return segment
    source = re.search(r"(?m)^# Source: .*$", segment)
    header = f"{source.group(0)}\n" if source else ""
    body = yaml.safe_dump(_redact_secret(document), sort_keys=True)
    return f"\n{header}{body}"


def redact_secrets(rendered: str) -> str:
    """Replace Secret data and stringData values with a placeholder."""
    segments = _YAML_DOC_SEPARATOR.split(rendered)
    return "---".join(_redact_segment(item) for item in segments)


def _container_images(containers: Sequence[Any]) -> list[str]:
    return [
        item["image"]
        for item in containers
        if isinstance(item, dict) and isinstance(item.get("image"), str)
    ]


def _collect_images(node: Any) -> list[str]:
    if isinstance(node, list):
        return [image for item in node for image in _collect_images(item)]
    if not isinstance(node, dict):
        return []
    found: list[str] = []
    for key, value in node.items():
        if key in _CONTAINER_KEYS and isinstance(value, list):
            found.extend(_container_images(value))
        if key == "imageName" and isinstance(value, str):  # Cluster of CloudNativePG
            found.append(value)
        found.extend(_collect_images(value))
    return found


def _pinned_image_refs(addon: Mapping[Any, Any]) -> set[str]:
    return {
        f"{item.get('name')}:{item.get('tag')}@{item.get('digest')}"
        for item in map(_as_map, _as_list(addon.get("images")))
    }


def _rendered_image_findings(
    label: str, rendered: str, addon: Mapping[Any, Any]
) -> list[Finding]:
    """PV020: every rendered image is digest-pinned and listed in the pins."""
    allowed = _pinned_image_refs(addon)
    findings = []
    for document in yaml.safe_load_all(rendered):
        for image in _collect_images(document):
            if "@sha256:" not in image:
                message = f"image {image!r} is not pinned by digest"
            elif image not in allowed:
                message = f"image {image!r} is not one of the pinned images"
            else:
                continue
            findings.append(Finding("PV020", label, "", message))
    return findings


def _helm_env(helm_home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "HELM_CACHE_HOME": str(helm_home / "cache"),
        "HELM_CONFIG_HOME": str(helm_home / "config"),
        "HELM_DATA_HOME": str(helm_home / "data"),
    }


def _helm_argv(helm: Path, key: str, chart_dir: Path, env_name: str) -> list[str]:
    return [
        str(helm),
        "template",
        key,
        str(chart_dir),
        # As Argo CD does. A SealedSecret needs the schema from the folder `crds`.
        "--include-crds",
        "--namespace",
        key,
        "-f",
        str(chart_dir / "values.yaml"),
        "-f",
        str(chart_dir / f"values-{env_name}.yaml"),
    ]


def run_bounded(
    argv: list[str], env: dict[str, str], runner: Runner, timeout: int
) -> Any:
    """Run one argv without a shell; map timeouts and OS errors to ToolError."""
    name = Path(argv[0]).name
    try:
        return runner(argv, env=env, check=False, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{name} timed out after {timeout}s") from exc
    except OSError as exc:
        raise ToolError(f"cannot run {name}: {exc}") from exc


_PASSTHROUGH_ENV = (
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "NO_PROXY",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)


def closed_env(home: Path) -> dict[str, str]:
    """Return PATH, HOME and any proxy/CA settings for a downloading tool."""
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home)}
    env.update({k: os.environ[k] for k in _PASSTHROUGH_ENV if k in os.environ})
    return env


def _render_env(
    *,
    key: str,
    chart_dir: Path,
    env_name: str,
    settings: Mapping[str, Any],
) -> list[Finding]:
    label = f"{key}/{env_name}"
    argv = _helm_argv(settings["tools"] / "bin" / "helm", key, chart_dir, env_name)
    env = _helm_env(settings["helm_home"])
    result = run_bounded(argv, env, settings["runner"], HELM_TIMEOUT_SECONDS)
    if result.returncode != 0:
        tail = (result.stderr or "").strip()[-300:]
        return [Finding("PV022", label, "", f"helm template failed: {tail}")]
    try:
        text = redact_secrets(result.stdout)
        findings = (
            _rendered_image_findings(label, text, settings["addon"])
            if settings["check_images"]
            else []
        )
    except yaml.YAMLError as exc:
        return [Finding("PV022", label, "", f"rendered output is not YAML: {exc}")]
    target = settings["out"] / key / f"{env_name}.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return findings


def _render_addon(key: Any, addon: Any, settings: dict[str, Any]) -> list[Finding]:
    chart = _as_map(_as_map(addon).get("chart"))
    if not (isinstance(key, str) and _ADDON_KEY.fullmatch(key)):
        return [Finding("PV022", str(key), "", "invalid add-on key; cannot render")]
    if chart.get("source") != "local":
        message = f"source {chart.get('source')!r} is not supported yet (local only)"
        return [Finding("PV022", key, "", message)]
    chart_dir, problem = _local_chart_dir(settings["root"], chart)
    if chart_dir is None:
        return [Finding("PV022", key, "", problem)]
    findings: list[Finding] = []
    for env_name in ENVIRONMENTS:
        findings.extend(
            _render_env(
                key=key,
                chart_dir=chart_dir,
                env_name=env_name,
                settings={**settings, "addon": _as_map(addon)},
            )
        )
    return findings


def render_addons(
    addons: Mapping[Any, Any],
    *,
    root: Path,
    out: Path,
    tools: Path,
    helm_home: Path,
    runner: Runner,
    check_images: bool,
) -> list[Finding]:
    """Run helm template for every add-on and environment."""
    settings: dict[str, Any] = {
        "root": root,
        "out": out,
        "tools": tools,
        "helm_home": helm_home,
        "runner": runner,
        "check_images": check_images,
    }
    findings: list[Finding] = []
    for key in sorted(addons, key=str):
        findings.extend(_render_addon(key, addons[key], settings))
    return findings


def load_addons(paths: Sequence[Path]) -> tuple[dict[Any, Any], list[Finding]]:
    """Merge add-on maps from several pin files, flagging duplicate keys."""
    merged: dict[Any, Any] = {}
    findings: list[Finding] = []
    for path in paths:
        data, found = load_pins(path, str(path))
        findings.extend(found)
        for key, addon in _as_map(_as_map(data).get("addons")).items():
            if key in merged:
                message = f"add-on {key!r} is defined in more than one pin file"
                findings.append(Finding("PV011", str(path), f"addons.{key}", message))
            merged[key] = addon
    return merged, findings


def _rendered_crd_schemas(files: Sequence[Path], dest: Path) -> list[str]:
    """Turn the CRDs of the renders into schemas; return the extra location.

    A custom resource is validated against the CRD that the same render installs,
    for example the edge Gateway against the vendored Gateway API bundle.
    """
    # Imported here because platform_library_chart_crd imports this module. Its
    # ToolError is another class when this file runs as a script.
    import platform_library_chart_crd as crd

    found = False
    for path in files:
        for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
            if _as_map(doc).get("kind") != "CustomResourceDefinition":
                continue
            found = True
            try:
                schemas = crd._crd_schemas(doc, str(path))
            except crd.pv.ToolError as exc:
                raise ToolError(str(exc)) from exc
            for name, schema in schemas:
                _write_text(dest / name, json.dumps(schema, default=str))
    return ["-schema-location", f"{dest}/{CRD_SCHEMA_TEMPLATE}"] if found else []


def _kubeconform_argv(binary: Path, pin: Mapping[Any, Any], cache: Path) -> list[str]:
    fallback = pin.get("fallback_schema_location")
    extra = ["-schema-location", str(fallback)] if fallback is not None else []
    return [
        str(binary),
        "-strict",
        "-summary",
        "-output",
        "json",
        "-kubernetes-version",
        str(pin["kubernetes_version"]),
        "-schema-location",
        str(pin["schema_location"]),
        *extra,
        "-cache",
        str(cache),
    ]


def _kubeconform_invalid(stdout: str) -> list[dict[str, Any]]:
    try:
        resources = json.loads(stdout).get("resources", [])
    except (ValueError, AttributeError):
        return []
    return [
        item
        for item in resources
        if isinstance(item, dict) and item.get("status") != "statusValid"
    ]


def _kubeconform_failures(stdout: str) -> list[str]:
    return [
        f"{item.get('kind')}/{item.get('name')}: "
        f"{item.get('msg') or item.get('status')}"
        for item in _kubeconform_invalid(stdout)
    ]


def _only_downloads_failed(stdout: str) -> bool:
    """Whether each problem is a schema that could not be downloaded."""
    problems = [
        str(item.get("msg"))
        for item in _kubeconform_invalid(stdout)
        if item.get("status") != "statusSkipped"
    ]
    return bool(problems) and all(
        text.startswith("failed downloading schema") for text in problems
    )


def retry_schema_downloads(run: Callable[[], Any]) -> Any:
    """Run kubeconform again while only downloads fail, and return the last result.

    Its cache keeps the schemas that arrived, so each attempt asks only for the rest.
    Any other problem ends it at once, and the last failure is still a failure.
    """
    result = run()
    for pause in SCHEMA_DOWNLOAD_PAUSES:
        if result.returncode == 0 or not _only_downloads_failed(result.stdout or ""):
            break
        print(f"schema download failed, next attempt in {pause} s", file=sys.stderr)
        time.sleep(pause)
        result = run()
    return result


def run_kubeconform(
    pins: Path, render_dir: Path, tools: Path, deps: Deps
) -> list[Finding]:
    """Validate rendered files with kubeconform -strict (PV021)."""
    files = sorted(render_dir.glob("*/*.yaml"))
    if not files:
        return []
    pin = _as_map(_tool_pins(pins, deps).get("kubeconform"))
    cache = render_dir.parent / "kubeconform-cache"
    cache.mkdir(parents=True, exist_ok=True)
    argv = _kubeconform_argv(tools / "bin" / "kubeconform", pin, cache)
    argv += _rendered_crd_schemas(files, cache / "crd-schemas")
    argv += map(str, files)
    result = retry_schema_downloads(
        lambda: run_bounded(
            argv, closed_env(cache), deps.runner, KUBECONFORM_TIMEOUT_SECONDS
        )
    )
    if result.returncode == 0:
        return []
    failures = _kubeconform_failures(result.stdout or "")
    detail = "; ".join(failures) or (result.stderr or "").strip()[-300:]
    return [Finding("PV021", str(render_dir), "", f"kubeconform failed: {detail}")]


def _flatten_addon(addon: Any) -> dict[str, str]:
    entry = _as_map(addon)
    chart = _as_map(entry.get("chart"))
    flat: dict[str, Any] = {
        "chart.version": chart.get("version"),
        "chart.digest": chart.get("digest"),
        "released": entry.get("released"),
        "adopted": entry.get("adopted"),
    }
    for image in map(_as_map, _as_list(entry.get("images"))):
        flat[f"image {_image_key(image)} tag"] = image.get("tag")
        flat[f"image {_image_key(image)} digest"] = image.get("digest")
    return {name: str(value) for name, value in flat.items() if value is not None}


def pin_rows(
    base: Mapping[Any, Any], head: Mapping[Any, Any]
) -> list[tuple[str, str, str, str]]:
    """Rows of (add-on, field, base value, head value) for changed pins."""
    rows = []
    for key in sorted(set(base) | set(head), key=str):
        before = _flatten_addon(base.get(key))
        after = _flatten_addon(head.get(key))
        rows.extend(
            (str(key), name, before.get(name, "-"), after.get(name, "-"))
            for name in sorted(set(before) | set(after))
            if before.get(name) != after.get(name)
        )
    return rows


def _cell(value: object, limit: int = 80) -> str:
    text = _CELL_UNSAFE.sub("?", str(value))
    return text[:limit] + ("..." if len(text) > limit else "")


def _pin_table(rows: Sequence[tuple[str, str, str, str]]) -> str:
    if not rows:
        return "No pin changes.\n"
    lines = ["| Add-on | Field | Base | Head |", "| --- | --- | --- | --- |"]
    lines.extend(
        "| " + " | ".join(_cell(part) for part in row) + " |"
        for row in rows[:MAX_TABLE_ROWS]
    )
    if len(rows) > MAX_TABLE_ROWS:
        lines.append(f"\n{len(rows) - MAX_TABLE_ROWS} more pin changes not shown.")
    return "\n".join(lines) + "\n"


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _read_render(directory: Path, key: str, env_name: str) -> str:
    target = directory / key / f"{env_name}.yaml"
    return target.read_text(encoding="utf-8") if target.is_file() else ""


def _unified_diff(base: str, head: str, label: str) -> list[str]:
    return list(
        difflib.unified_diff(
            base.splitlines(),
            head.splitlines(),
            fromfile=f"base/{label}",
            tofile=f"head/{label}",
            lineterm="",
        )
    )


def _details_block(title: str, lines: Sequence[str], limit: int) -> str | None:
    added = sum(1 for line in lines[2:] if line.startswith("+"))
    removed = sum(1 for line in lines[2:] if line.startswith("-"))
    summary = f"{_cell(title)}: +{added} -{removed} lines"
    overhead = len(summary) + 200
    if limit <= overhead:
        return None
    body = "\n".join(lines)
    note = ""
    if len(body) > limit - overhead:
        body = body[: limit - overhead - 40].rsplit("\n", 1)[0]
        note = "\n... diff truncated ..."
    fence = _fence(body)
    return (
        f"<details><summary>{summary}</summary>\n\n"
        f"{fence}diff\n{body}{note}\n{fence}\n\n</details>\n"
    )


def _diffable_keys(base: Mapping[Any, Any], head: Mapping[Any, Any]) -> list[str]:
    """Add-on keys safe to use as render path components."""
    return sorted(
        key
        for key in set(base) | set(head)
        if isinstance(key, str) and _ADDON_KEY.fullmatch(key)
    )


def build_diff(
    base_pins: Mapping[Any, Any],
    head_pins: Mapping[Any, Any],
    base_dir: Path,
    head_dir: Path,
) -> str:
    """Build diff.md: the pin-change table, then per add-on and env hunks."""
    parts = [
        "# Platform versions diff\n",
        "## Pin changes\n",
        _pin_table(pin_rows(base_pins, head_pins)),
        "## Rendered changes\n",
    ]
    budget = MAX_DIFF_CHARS - 200 - sum(len(part) for part in parts)
    blocks: list[str] = []
    omitted = 0
    for key in _diffable_keys(base_pins, head_pins):
        for env_name in ENVIRONMENTS:
            lines = _unified_diff(
                _read_render(base_dir, key, env_name),
                _read_render(head_dir, key, env_name),
                f"{key}/{env_name}",
            )
            if not lines:
                continue
            block = _details_block(f"{key} / {env_name}", lines, budget)
            if block is None:
                omitted += 1
                continue
            blocks.append(block)
            budget -= len(block)
    if not blocks and not omitted:
        blocks.append("No rendered change.\n")
    if omitted:
        blocks.append(f"\n{omitted} more diff section(s) omitted: size cap.\n")
    return "\n".join([*parts, *blocks])


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _emit(findings: Sequence[Finding]) -> int:
    for item in findings:
        print(item.render(), file=sys.stderr)
    return 1 if findings else 0


def _cmd_check(args: argparse.Namespace, deps: Deps) -> int:
    pins, root = Path(args.pins), Path(args.repo_root)
    findings = run_check(
        pins,
        root=root,
        deps=deps,
        base=args.base,
        fixture_mode=args.fixture_mode,
        renovate_config=args.renovate_config,
    )
    if not args.fixture_mode and _is_real_pins(pins, root):
        findings.extend(_real_pin_findings(pins, root))
        _notices(pins, deps.clock())
    return _emit(findings)


def _cmd_fixtures(args: argparse.Namespace, deps: Deps) -> int:
    findings = run_fixtures(Path(args.dir), root=Path(args.repo_root), deps=deps)
    return _emit(findings)


def _cmd_digest(args: argparse.Namespace, deps: Deps) -> int:
    chart_dir = Path(args.chart)
    if not chart_dir.is_dir():
        raise UsageError(f"{chart_dir} is not a directory")
    print(_tree_digest(chart_dir))
    return 0


def _cmd_install_tools(args: argparse.Namespace, deps: Deps) -> int:
    only = parse_only(args.only)
    install_tools(Path(args.pins), Path(args.dest), deps, only)
    return 0


def _head_pins(args: argparse.Namespace) -> list[Path]:
    return [Path(item) for item in args.pins]


def _cmd_render(args: argparse.Namespace, deps: Deps) -> int:
    addons, findings = load_addons(_head_pins(args))
    out = Path(args.out)
    findings.extend(
        render_addons(
            addons,
            root=Path(args.repo_root),
            out=out,
            tools=Path(args.tools),
            helm_home=Path(args.helm_home or out / ".helm-home"),
            runner=deps.runner,
            check_images=True,
        )
    )
    return _emit(findings)


def _cmd_kubeconform(args: argparse.Namespace, deps: Deps) -> int:
    findings = run_kubeconform(
        Path(args.pins), Path(args.render_dir), Path(args.tools), deps
    )
    return _emit(findings)


def _cmd_diff(args: argparse.Namespace, deps: Deps) -> int:
    base_pins, _ = load_addons([Path(item) for item in args.base_pins])
    head_pins, _ = load_addons(_head_pins(args))
    text = build_diff(base_pins, head_pins, Path(args.base_dir), Path(args.head_dir))
    _write_text(Path(args.out), text)
    return 0


def _existing(paths: Sequence[Path]) -> list[Path]:
    return [path for path in paths if path.is_file()]


def _ci_base(base_root: str | None) -> Path | None:
    if not base_root:
        return None
    base = Path(base_root)
    if not base.is_dir():
        raise UsageError(f"--base-root {base} is not a directory")
    return base


def _ci_checks(root: Path, base: Path | None, deps: Deps, report: Report) -> None:
    real, fixture = root / PINS_PATH, root / FIXTURE_PINS_PATH
    base_real = str(base / PINS_PATH) if base else None
    base_fixture = str(base / FIXTURE_PINS_PATH) if base else None
    report.add(
        "check",
        run_check(
            real,
            root=root,
            deps=deps,
            base=base_real,
            renovate_config=str(root / RENOVATE_CONFIG_PATH),
            label=PINS_PATH,
        )
        + _real_pin_findings(real, root),
    )
    report.add(
        "check-fixture",
        run_check(
            fixture,
            root=root,
            deps=deps,
            base=base_fixture,
            fixture_mode=True,
            label=FIXTURE_PINS_PATH,
        ),
    )
    report.add(
        "fixtures",
        run_fixtures(root / FIXTURE_POLICY_DIR, root=root, deps=deps),
    )


def _tool_pins_usable(report: Report) -> bool:
    blocking = {"PV001", "PV006", "PV007", "PV030"}
    return not any(
        item.rule in blocking and item.file == PINS_PATH for item in report.findings
    )


def _ci_render(
    root: Path, base: Path | None, out: Path, deps: Deps, report: Report
) -> None:
    tools = out / "tools"
    real, fixture = root / PINS_PATH, root / FIXTURE_PINS_PATH
    install_tools(real, tools, deps, DEFAULT_INSTALL_TOOLS)
    helm_home = out / "helm-home"
    head_addons, found = load_addons([real, fixture])
    report.add(
        "render-head",
        found
        + render_addons(
            head_addons,
            root=root,
            out=out / "render" / "head",
            tools=tools,
            helm_home=helm_home,
            runner=deps.runner,
            check_images=True,
        ),
    )
    base_paths = _existing([base / PINS_PATH, base / FIXTURE_PINS_PATH]) if base else []
    base_addons, found = load_addons(base_paths)
    report.add(
        "render-base",
        found
        + render_addons(
            base_addons,
            root=base or root,
            out=out / "render" / "base",
            tools=tools,
            helm_home=helm_home,
            runner=deps.runner,
            check_images=False,
        ),
    )
    report.add(
        "kubeconform",
        run_kubeconform(real, out / "render" / "head", tools, deps),
    )
    text = build_diff(
        base_addons, head_addons, out / "render" / "base", out / "render" / "head"
    )
    _write_text(out / "diff.md", text)
    report.add("diff", [])


def _cmd_ci(args: argparse.Namespace, deps: Deps) -> int:
    root, out = Path(args.repo_root), Path(args.output_dir)
    base = _ci_base(args.base_root)
    report = Report()
    _ci_checks(root, base, deps, report)
    report.notices = _notices(root / PINS_PATH, deps.clock())
    try:
        if _tool_pins_usable(report):
            _ci_render(root, base, out, deps, report)
    except ToolError as exc:
        report.error = str(exc)
    _write_text(out / "report.json", report.to_json())
    _emit(report.findings)
    if report.error is not None:
        print(f"error: {report.error}", file=sys.stderr)
    return report.exit_code()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_versions")
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, *flags: tuple[str, dict[str, Any]]) -> None:
        item = sub.add_parser(name)
        for flag, options in flags:
            item.add_argument(flag, **options)

    root = ("--repo-root", {"default": "."})
    tools = ("--tools", {"default": f"{DEFAULT_OUTPUT_DIR}/tools"})
    pins = ("--pins", {"action": "append", "required": True})
    command(
        "check",
        ("--pins", {"default": PINS_PATH}),
        ("--base", {"default": None}),
        ("--fixture-mode", {"action": "store_true"}),
        ("--renovate-config", {"default": None}),
        root,
    )
    command("fixtures", ("--dir", {"default": FIXTURE_POLICY_DIR}), root)
    command("digest", ("--chart", {"required": True}))
    command(
        "install-tools",
        ("--pins", {"required": True}),
        ("--dest", {"required": True}),
        ("--only", {"default": ",".join(DEFAULT_INSTALL_TOOLS)}),
    )
    command(
        "render",
        pins,
        ("--out", {"required": True}),
        ("--helm-home", {"default": None}),
        tools,
        root,
    )
    command(
        "kubeconform",
        ("--pins", {"required": True}),
        ("--render-dir", {"required": True}),
        tools,
    )
    command(
        "diff",
        pins,
        ("--base-pins", {"action": "append", "default": []}),
        ("--base-dir", {"required": True}),
        ("--head-dir", {"required": True}),
        ("--out", {"required": True}),
    )
    command(
        "ci",
        ("--repo-root", {"required": True}),
        ("--base-root", {"default": None}),
        ("--output-dir", {"default": DEFAULT_OUTPUT_DIR}),
    )
    return parser


_COMMANDS: dict[str, Callable[[argparse.Namespace, Deps], int]] = {
    "check": _cmd_check,
    "fixtures": _cmd_fixtures,
    "digest": _cmd_digest,
    "install-tools": _cmd_install_tools,
    "render": _cmd_render,
    "kubeconform": _cmd_kubeconform,
    "diff": _cmd_diff,
    "ci": _cmd_ci,
}


def main(
    argv: Sequence[str] | None = None,
    *,
    clock: Clock = _utc_today,
    runner: Runner = _run_tool,
    opener: Opener = _https_open,
) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.command](args, Deps(clock, runner, opener))
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
