"""Images, licences and the SBOM of the umbrella chart (S7.9, S23.3).

Pure functions for ``platform_bundle.py``. An image in values is either a map with
``repository`` and a ``tag`` or ``digest`` (and maybe ``registry``), or a text such as
``host/name:tag@sha256:...``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping
from typing import Any

PLACEHOLDER = "registry.example/mirror"
# Approved by the Open Source Initiative, and usable by a client without conditions on
# its own code. An AGPL or source-available licence is left out on purpose.
ALLOWED_LICENCES = frozenset({"Apache-2.0", "MIT", "BSD-3-Clause", "ISC", "Python-2.0"})
# Same repository as the operator, so versions.yaml has no entry of its own for it.
RELOADER = (
    "docker.io/victoriametrics/operator:config-reloader-v0.76.0@sha256:"
    "9cd445beaa43c3e6481918562c0aaa4e81c0afc9e10e2895f120b553b3079381"
)
# A definition names no image, and a policy only a pattern for images.
NO_IMAGES = ("CustomResourceDefinition", "ClusterImagePolicy")
IMAGE_TEXT = re.compile(r"[a-z0-9][^\s]*/[^\s]*@sha256:[0-9a-f]{64}")
_NAMED = re.compile(
    r"(?P<name>[^\s@]+?)(?::[^:/@\s]+)?@(?P<digest>sha256:[0-9a-f]{64})"
)


def _is_image(node: Mapping[str, Any]) -> bool:
    repository = node.get("repository")
    pinned = node.get("tag") or node.get("digest")
    return isinstance(repository, str) and bool(repository) and bool(pinned)


def mirrored(node: Any, registry: str) -> Any:
    """Return the values that move every image of ``node``, or None without one.

    Helm merges maps but replaces lists, so a list with an image is returned whole.
    """
    if isinstance(node, str):
        return f"{registry}/{node}" if IMAGE_TEXT.fullmatch(node) else None
    if isinstance(node, list):
        return _mirrored_list(node, registry)
    if isinstance(node, Mapping):
        return _mirrored_map(node, registry)
    return None


def _mirrored_list(node: list[Any], registry: str) -> list[Any] | None:
    moved = [mirrored(item, registry) for item in node]
    if all(item is None for item in moved):
        return None
    return [_overlay(old, new) for old, new in zip(node, moved, strict=True)]


def _mirrored_map(node: Mapping[str, Any], registry: str) -> dict[str, Any] | None:
    found = {key: mirrored(value, registry) for key, value in node.items()}
    result = {key: value for key, value in found.items() if value is not None}
    if _is_image(node):
        field = "registry" if node.get("registry") else "repository"
        result[field] = f"{registry}/{node[field]}"
    return result or None


def _overlay(old: Any, new: Any) -> Any:
    if new is None:
        return old
    if isinstance(old, Mapping) and isinstance(new, Mapping):
        return {**old, **{key: _overlay(old.get(key), new[key]) for key in new}}
    return new


def rendered_images(docs: list[Any]) -> set[str]:
    """Return every image that rendered objects name, in pods and custom resources."""
    return set(_images(docs))


def _images(node: Any) -> Iterator[str]:
    if isinstance(node, list):
        for item in node:
            yield from _images(item)
    elif isinstance(node, Mapping):
        yield from _map_images(node)
    elif isinstance(node, str) and IMAGE_TEXT.fullmatch(node):
        yield node


def _map_images(node: Mapping[str, Any]) -> Iterator[str]:
    if node.get("kind") in NO_IMAGES:
        return
    image = node.get("image")
    if isinstance(image, str) and image:
        yield image
    if _is_image(node):
        tag = node.get("tag") or node["digest"]
        yield f"{node['repository']}{':' if node.get('tag') else '@'}{tag}"
    for key, value in node.items():
        if key != "image" or not isinstance(value, str):
            yield from _images(value)


def pinned(versions: Mapping[str, Any]) -> set[str]:
    """Return ``name@digest`` of every image pin of the add-ons."""
    return {
        f"{image['name']}@{image['digest']}"
        for addon in versions["addons"].values()
        for image in addon["images"]
    }


def unpinned(images: set[str], pins: set[str], registry: str = "") -> list[str]:
    """Return the images that are not a digest of ``pins`` below ``registry``."""
    prefix = f"{registry}/" if registry else ""
    allowed = {f"{prefix}{pin}" for pin in (*pins, _bare(RELOADER))}
    return sorted(image for image in images if _bare(image) not in allowed)


def _bare(image: str) -> str:
    match = _NAMED.fullmatch(image)
    return f"{match['name']}@{match['digest']}" if match else image


def licence_ok(expression: str) -> bool:
    """Tell whether one choice of an SPDX ``OR`` expression is allowed."""
    return bool(ALLOWED_LICENCES & set(expression.split(" OR ")))


def licence_problems(
    licences: Mapping[str, Any], versions: Mapping[str, Any], shipped: set[str]
) -> list[str]:
    """Compare the licence table with the pins and with what the bundle renders."""
    images = licences["images"]
    names = {
        image["name"]
        for addon in versions["addons"].values()
        for image in addon["images"]
    }
    problems = [f"{name} has no licence entry" for name in sorted(names - set(images))]
    problems += [
        f"{name} is not pinned any more" for name in sorted(set(images) - names)
    ]
    for name, entry in {**images, **licences["charts"]}.items():
        problems += _entry_problems(name, entry)
    hidden = {name for name, entry in images.items() if not entry["bundle"]}
    rendered = {_bare(image).partition("@")[0] for image in shipped}
    return problems + [
        f"{name} is marked as not in the bundle, but it is rendered"
        for name in sorted(hidden & rendered)
    ]


def _entry_problems(name: str, entry: Mapping[str, Any]) -> list[str]:
    if entry["bundle"]:
        if licence_ok(entry["licence"]):
            return []
        return [f"{name} is {entry['licence']}, which the bundle must not have"]
    return (
        []
        if entry.get("reason")
        else [f"{name} is not in the bundle and gives no reason"]
    )


def _packages(versions: Mapping[str, Any]) -> set[tuple[str, str, str]]:
    """Return name, tag and digest of every image, the reloader included."""
    name, _, digest = _bare(RELOADER).partition("@")
    tag = RELOADER.partition("@")[0].rpartition(":")[2]
    return {(name, tag, digest)} | {
        (image["name"], str(image["tag"]), image["digest"])
        for addon in versions["addons"].values()
        for image in addon["images"]
    }


def licence_table(licences: Mapping[str, Any], versions: Mapping[str, Any]) -> str:
    """Return the licence table of a release in Markdown."""
    lines = [
        "# Components and licences",
        "",
        "| Component | Version | Licence | In the client bundle |",
        "| --- | --- | --- | --- |",
    ]
    for name, tag, _ in sorted(_packages(versions)):
        entry = licences["images"][name]
        place = "yes" if entry["bundle"] else f"no: {entry['reason']}"
        lines.append(f"| `{name}` | {tag} | {entry['licence']} | {place} |")
    for name, entry in sorted(licences["charts"].items()):
        lines.append(f"| {name} (definitions) | - | {entry['licence']} | yes |")
    note = "The licence is that of the program, not of every package in its image."
    return "\n".join([*lines, "", note, ""])


def sbom(
    licences: Mapping[str, Any], versions: Mapping[str, Any], version: str
) -> dict:
    """Return an SPDX 2.3 document with every image that the bundle can install."""
    packages = [
        {
            "SPDXID": f"SPDXRef-{re.sub('[^A-Za-z0-9.-]', '-', name)}-{digest[7:19]}",
            "name": name,
            "versionInfo": tag,
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": licences["images"][name]["licence"],
            "externalRefs": [
                {
                    "referenceCategory": "PACKAGE-MANAGER",
                    "referenceType": "purl",
                    "referenceLocator": (
                        f"pkg:oci/{name.split('/')[-1]}@{digest.replace(':', '%3A')}"
                        f"?repository_url={name}&tag={tag}"
                    ),
                }
            ],
        }
        for name, tag, digest in sorted(_packages(versions))
        if licences["images"][name]["bundle"]
    ]
    # Every document needs a name of its own, and the same pins give the same one.
    digest = hashlib.sha256(json.dumps(packages).encode()).hexdigest()[:16]
    newest = max(str(addon["adopted"]) for addon in versions["addons"].values())
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"vilna-platform-{version}",
        "documentNamespace": (
            "https://github.com/VilnaCRM-Org/bootstrap-infrastructure/vilna-platform/"
            f"{version}-{digest}"
        ),
        "creationInfo": {
            "created": f"{newest}T00:00:00Z",
            "creators": ["Tool: platform_bundle.py"],
        },
        "packages": packages,
        "relationships": [
            {
                "spdxElementId": "SPDXRef-DOCUMENT",
                "relationshipType": "DESCRIBES",
                "relatedSpdxElement": package["SPDXID"],
            }
            for package in packages
        ],
    }
