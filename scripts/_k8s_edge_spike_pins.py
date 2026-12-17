"""Load the k3d edge-harness pins and render its manifests.

Rendering is plain placeholder substitution: ``@{dotted.key}`` resolves from
``versions.json`` and ``@{runtime.name}`` from values the helper generates at
run time (throw-away TLS material). A missing or null pin fails closed and
names the key. Every rendered ``image:`` must carry an explicit, non-latest tag,
and the harness-owned images in ``images.*`` must also carry a sha256 digest.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

HARNESS_ROOT = Path(__file__).resolve().parents[1] / "tests" / "k3d" / "edge-spike"
PLACEHOLDER = re.compile(r"@\{([A-Za-z0-9_.]+)\}")
RUNTIME_PREFIX = "runtime."
RUNTIME_REDACTED = "<generated-at-run-time>"
DEFAULT_VARIANT = "default"
POLICY_MANIFEST = "40-policy.yaml"
DIGEST_PIN_KEYS = (
    "images.curl",
    "images.echo",
    "images.website",
    "images.tls_backend",
)
IMAGE_PIN_KEYS = ("cluster.k3s_image", "traefik.image", *DIGEST_PIN_KEYS)
IMAGE_DIGEST = re.compile(r"^[^@\s]+:[^@:/\s]+@sha256:[0-9a-f]{64}$")
STANDALONE_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
PARAMETERS_REF_ERROR = "parametersRef is not supported by Traefik"


class PinError(ValueError):
    """A pin is missing, null or unusable; the message names the key."""


@dataclass(frozen=True)
class RenderedManifest:
    """One rendered manifest file and its parsed documents."""

    name: str
    text: str
    documents: tuple[dict[str, Any], ...]


def load_pins(path: Path) -> dict[str, Any]:
    """Read ``versions.json`` and require a JSON object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise PinError(f"pin file not found: {path}") from error
    except json.JSONDecodeError as error:
        raise PinError(f"pin file is not valid JSON: {path}: {error}") from error
    if not isinstance(data, dict):
        raise PinError(f"pin file must contain a JSON object: {path}")
    return data


def pin(pins: Mapping[str, Any], key: str) -> Any:
    """Return the pin at a dotted key; fail closed on missing or null values."""
    node: Any = pins
    for part in key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            raise PinError(f"missing pin: {key}")
        node = node[part]
    if node is None or node == "":
        raise PinError(f"pin {key} is not set (null); refusing to continue")
    return node


def pin_text(pins: Mapping[str, Any], key: str) -> str:
    """Return a scalar pin as text."""
    value = pin(pins, key)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise PinError(f"pin {key} must be a string or integer")
    return str(value)


def pin_int(pins: Mapping[str, Any], key: str) -> int:
    """Return a positive integer pin."""
    value = pin(pins, key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PinError(f"pin {key} must be a positive integer")
    return value


def assert_image_pinned(reference: str, source: str) -> None:
    """Reject image references without a tag or with the ``latest`` tag."""
    if "@sha256:" in reference:
        return
    last = reference.rsplit("/", 1)[-1]
    if ":" not in last:
        raise PinError(f"{source}: image {reference} has no tag")
    if last.rsplit(":", 1)[1] == "latest":
        raise PinError(f"{source}: image {reference} uses the latest tag")


def check_pinned_images(pins: Mapping[str, Any]) -> None:
    """Check every image pin; harness images need ``tag@sha256:<digest>``."""
    for key in IMAGE_PIN_KEYS:
        assert_image_pinned(pin_text(pins, key), key)
    for key in DIGEST_PIN_KEYS:
        if not IMAGE_DIGEST.match(pin_text(pins, key)):
            raise PinError(f"{key}: image must be pinned as <tag>@sha256:<digest>")
    digest = pin_text(pins, "traefik.image_digest")
    if not STANDALONE_DIGEST.match(digest):
        raise PinError("traefik.image_digest: must be sha256:<64 hex characters>")


def substitute(
    text: str, pins: Mapping[str, Any], runtime: Mapping[str, str] | None
) -> str:
    """Replace placeholders; ``runtime=None`` redacts run-time values."""

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if not key.startswith(RUNTIME_PREFIX):
            return pin_text(pins, key)
        if runtime is None:
            return RUNTIME_REDACTED
        name = key[len(RUNTIME_PREFIX) :]
        if name not in runtime:
            raise PinError(f"missing runtime value: {key}")
        return runtime[name]

    return PLACEHOLDER.sub(replace, text)


def parse_documents(text: str, source: str) -> tuple[dict[str, Any], ...]:
    """Parse rendered YAML; every document needs ``apiVersion`` and ``kind``."""
    try:
        loaded = [doc for doc in yaml.safe_load_all(text) if doc is not None]
    except yaml.YAMLError as error:
        raise PinError(f"{source}: invalid YAML: {error}") from error
    for document in loaded:
        if not isinstance(document, dict) or not {"apiVersion", "kind"} <= set(
            document
        ):
            raise PinError(f"{source}: every document needs apiVersion and kind")
    if not loaded:
        raise PinError(f"{source}: no documents")
    return tuple(loaded)


def image_references(node: Any) -> list[str]:
    """Every string-valued ``image`` key below a parsed YAML node, recursively.

    This walks every mapping and list (containers, initContainers, nested
    mappings and list items) rather than scanning the raw text, so a trailing
    YAML comment on the ``image:`` line cannot hide an unpinned reference.
    """
    found: list[str] = []
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key == "image" and isinstance(value, str):
                found.append(value)
            else:
                found.extend(image_references(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(image_references(item))
    return found


def assert_no_parameters_ref(document: Mapping[str, Any], source: str) -> None:
    """Refuse a Gateway that still carries ``spec.infrastructure.parametersRef``."""
    if document.get("kind") != "Gateway":
        return
    spec = document.get("spec")
    if not isinstance(spec, Mapping):
        return
    infrastructure = spec.get("infrastructure")
    if isinstance(infrastructure, Mapping) and "parametersRef" in infrastructure:
        raise PinError(f"{source}: {PARAMETERS_REF_ERROR}")


def render_file(
    path: Path, pins: Mapping[str, Any], runtime: Mapping[str, str] | None
) -> RenderedManifest:
    """Render and validate one manifest file."""
    text = substitute(path.read_text(encoding="utf-8"), pins, runtime)
    documents = parse_documents(text, path.name)
    for document in documents:
        assert_no_parameters_ref(document, path.name)
        for reference in image_references(document):
            assert_image_pinned(reference, path.name)
    return RenderedManifest(path.name, text, documents)


def policy_variant_path(root: Path, pins: Mapping[str, Any]) -> Path:
    """Return the client-address policy file for the selected variant."""
    variant = pin_text(pins, "agentgateway.policy_variant")
    if variant == DEFAULT_VARIANT:
        return root / "manifests" / POLICY_MANIFEST
    path = root / "manifests" / "variants" / f"40-policy-{variant}.yaml"
    if not path.is_file():
        raise PinError(f"agentgateway.policy_variant {variant}: no file {path.name}")
    return path


def manifest_path(root: Path, pins: Mapping[str, Any], name: str) -> Path:
    """Resolve a manifest name, honouring the selected policy variant."""
    if name == POLICY_MANIFEST:
        return policy_variant_path(root, pins)
    path = root / "manifests" / name
    if not path.is_file():
        raise PinError(f"manifest not found: {name}")
    return path


def template_paths(root: Path) -> list[Path]:
    """Every committed template, including switches and policy variants."""
    manifests = root / "manifests"
    paths = sorted(manifests.glob("*.yaml"))
    paths += sorted((manifests / "switches").glob("*.yaml"))
    paths += sorted((manifests / "variants").glob("*.yaml"))
    if not paths:
        raise PinError(f"no manifests under {manifests}")
    return paths


def render_all(
    root: Path, pins: Mapping[str, Any], runtime: Mapping[str, str] | None = None
) -> list[RenderedManifest]:
    """Validate pins and render every committed template."""
    check_pinned_images(pins)
    policy_variant_path(root, pins)
    return [render_file(path, pins, runtime) for path in template_paths(root)]


def values_paths(root: Path) -> list[Path]:
    """Every committed Helm values file, base plus overlays."""
    values_dir = root / "values"
    paths = sorted(values_dir.glob("*.yaml"))
    paths += sorted((values_dir / "overlays").glob("*.yaml"))
    if not paths:
        raise PinError(f"no values files under {values_dir}")
    return paths


def render_values(
    root: Path, pins: Mapping[str, Any], name: str, runtime: Mapping[str, str] | None
) -> str:
    """Render one Helm values file under ``values/`` as plain text.

    ``name`` is relative to ``values/`` (for example ``traefik-base.yaml`` or
    ``overlays/loadbalancer.yaml``). The rendered text must parse as a YAML
    mapping; a values file has no ``apiVersion``/``kind``, so it cannot go
    through ``parse_documents``.
    """
    path = root / "values" / name
    if not path.is_file():
        raise PinError(f"values file not found: {name}")
    text = substitute(path.read_text(encoding="utf-8"), pins, runtime)
    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise PinError(f"{name}: invalid YAML: {error}") from error
    if not isinstance(parsed, Mapping):
        raise PinError(f"{name}: values file must be a YAML mapping")
    for reference in image_references(parsed):
        assert_image_pinned(reference, name)
    return text
