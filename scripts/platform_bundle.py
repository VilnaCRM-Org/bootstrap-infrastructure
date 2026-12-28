#!/usr/bin/env python3
"""Build and check the umbrella chart ``vilna-platform`` and the client bundle.

S7.9, S7.10, S23.3, S23.4 and S23.5 (docs/client-install.md).

``check`` renders every component and every switch and fails on

* PB001 a component that is not an add-on at its pinned version, or an add-on that is
  neither in the chart nor excluded with a reason;
* PB002 a render that fails, or an image that is not a digest of platform/versions.yaml;
* PB003 an image that stays outside the mirror after ``mirror-values.yaml``;
* PB004 an object that the schemas of Kubernetes refuse;
* PB005 a switch with a wrong shape, or one that changes nothing or cannot run;
* PB006 a missing licence or language, or one that needs a recorded exception;
* PB007 a component or switch that the guide does not explain;
* PB008 a cloud credential in the default install;
* PB009 a bundle without a runbook, or with a Pulumi file;
* PB010 a component page that was not written again (``table`` writes it).

``build`` writes the packaged chart and the bundle, a tar archive for a release.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import re
import shutil
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _bundle_images as bi  # noqa: E402
import _component_languages as cl  # noqa: E402
import _release_signatures as rs  # noqa: E402
import platform_versions as pv  # noqa: E402

CHART = "charts/vilna-platform"
ADDONS = "platform/addons"
GUIDE = "docs/client-install.md"
SIGNERS = "platform/signing/workflow-commits.txt"
# Add-ons that a client does not get.
EXCLUDED = {
    "uptime-page": "watches the public addresses of our own services",
    "cluster-view": "a read-only view of our own clusters behind our own login",
    **{
        f"argo-rollouts-{service}": "a copy of argo-rollouts for one of our services"
        for service in (
            "api-gateway",
            "core-service",
            "crm",
            "notification-service",
            "user-service",
        )
    },
    "alert-receiver": "the sealed address of our own Slack channel",
    "api-gateway-access": "rights of our own API gateway",
    "api-gateway-secrets": "sealed values of our own API gateway",
    "argocd": "a client uses Helm or its own Argo CD, and its Redis has no OSI licence",
    "backup-copy": "copies the backups of our own databases into our own bucket",
    "cluster-dns": "a cluster of one server cannot run a second CoreDNS pod",
    "databases": "the databases of our own backend services",
    "holding-page": "only for our own domains",
    "mail-test": "a mail catcher only for our own test cluster",
    "logs": "the log store of our own clusters; its collector reads files of the node",
    "release-report": "shows our own release automation what runs",
    "restore-drill": "restores the backups of our own databases",
    "status-page": "only for our own test cluster",
    "valkey": "the cache of our own backend services",
}
PRIORITIES = "priority-classes.yaml"
# Files of the bundle besides the chart: the name in the bundle and the source.
FILES = {
    "README.md": GUIDE,
    "example-values.yaml": f"{CHART}/example-values.yaml",
    "image-signatures.md": "docs/image-signatures.md",
    "offline-signatures.md": "docs/offline-signatures.md",
    "runbooks/etcd-restore.md": "docs/runbooks/etcd-restore.md",
    "runbooks/sealing-key.md": "docs/runbooks/sealing-key.md",
    "scripts/offline_signatures.py": "scripts/offline_signatures.py",
    "platform/signing/cosign.pub": "platform/signing/cosign.pub",
    "platform/signing/trusted_root.json": "platform/signing/trusted_root.json",
    SIGNERS: SIGNERS,
    "service-namespace.yaml": f"{CHART}/service-namespace.yaml",
    # Kafka and the Jobs of a service name these classes. Ours come with Argo CD.
    PRIORITIES: f"{ADDONS}/argocd/templates/priorityclasses.yaml",
}
RUNBOOKS = ("runbooks/etcd-restore.md", "runbooks/sealing-key.md")
CLOUD_CREDENTIALS = re.compile(
    r"AWS_[A-Z_]*(?:KEY|TOKEN|ROLE)|eks\.amazonaws\.com/role-arn|GOOGLE_APPLICATION"
    r"|AZURE_CLIENT|iam\.gke\.io|R2_[A-Z_]*KEY|cloudflare-dns01-token"
)
HOST_PORT = re.compile(r"^\s*(?:- )?hostPort: [1-9]", re.MULTILINE)
ENFORCE = "pod-security.kubernetes.io/enforce"
TIMEOUT = 120

Runner = Callable[..., Any]


class BundleError(Exception):
    """The chart cannot be staged, rendered or packaged."""


@dataclass(frozen=True)
class Finding:
    """One problem of the bundle."""

    rule: str
    where: str
    message: str

    def __str__(self) -> str:
        """Return the finding as one line."""
        return f"{self.rule} {self.where}: {self.message}"


@dataclass
class Bundle:
    """The staged chart of one checkout and the tools that work on it."""

    root: Path
    work: Path
    helm: str = "helm"
    kubeconform: str = ""
    runner: Runner = subprocess.run
    chart: Path = field(init=False)

    def __post_init__(self) -> None:
        """Read the pins and put the add-ons into a copy of the chart."""
        self.chart = self.work / "vilna-platform"
        self.versions = self.read("platform/versions.yaml")
        self.switches = self.read(f"{CHART}/switches.yaml")["switches"]
        self.licences = self.read(f"{CHART}/licences.yaml")
        self.meta = self.read(f"{CHART}/Chart.yaml")
        self.components = [item["name"] for item in self.meta["dependencies"]]
        shutil.copytree(
            self.root / CHART, self.chart, ignore=shutil.ignore_patterns("charts")
        )
        for name in self.components:
            shutil.copytree(
                self.root / ADDONS / name,
                self.chart / "charts" / name,
                ignore=shutil.ignore_patterns("tests", "values-*.yaml"),
            )

    def read(self, rel: str) -> Any:
        """Return one YAML file of the checkout."""
        return yaml.safe_load((self.root / rel).read_text(encoding="utf-8"))

    def run(self, *argv: str) -> Any:
        """Run one tool without a shell."""
        try:
            return self.runner(
                list(argv), capture_output=True, text=True, check=False, timeout=TIMEOUT
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise BundleError(f"cannot run {argv[0]}: {error}") from error

    def render(self, name: str, *values: Mapping[str, Any], crds: bool = False) -> str:
        """Render one component with the example values and ``values``."""
        files = [self.root / CHART / "example-values.yaml"]
        for number, extra in enumerate(values):
            files.append(self.work / f"values-{number}.yaml")
            files[-1].write_text(yaml.safe_dump(dict(extra)), encoding="utf-8")
        flags = [flag for file in files for flag in ("-f", str(file))]
        flags += ["--include-crds"] if crds else []
        done = self.run(
            *(self.helm, "template", name, str(self.chart), "-n", name),
            *(*flags, "--set", f"{name}.enabled=true"),
            *("--kube-version", self.kubernetes()),
        )
        if done.returncode != 0:
            raise BundleError((done.stderr or "helm failed").strip()[-400:])
        return str(done.stdout)

    def kubernetes(self) -> str:
        """Return the Kubernetes version of the schemas."""
        return str(self.versions["tools"]["kubeconform"]["kubernetes_version"])

    def mirror_values(self, registry: str) -> dict[str, Any]:
        """Return the values that take every image from a mirror."""
        result: dict[str, Any] = {"global": {"imageRegistry": registry}}
        for name in self.components:
            values = self.read(f"{ADDONS}/{name}/values.yaml")
            moved = bi.mirrored(values, registry)
            if moved is not None:
                result[name] = moved
        return result


def _docs(text: str) -> list[Any]:
    return [doc for doc in yaml.safe_load_all(text) if doc]


def _definition_schemas(bundle: Bundle, dest: Path) -> list[str]:
    """Return the flags for the schemas of the custom resources of all components."""
    if not dest.is_dir():
        dest.mkdir()
        file = bundle.work / "definitions.yaml"
        texts = []
        for name in bundle.components:
            # A component that does not render has its own finding, PB002.
            with contextlib.suppress(BundleError):
                texts.append(bundle.render(name, crds=True))
        file.write_text("\n---\n".join(texts), encoding="utf-8")
        try:
            pv._rendered_crd_schemas([file], dest)
        except pv.ToolError as error:
            raise BundleError(str(error)) from error
    return ["-schema-location", f"{dest}/{pv.CRD_SCHEMA_TEMPLATE}"]


def _schema_problems(bundle: Bundle, text: str, label: str) -> list[Finding]:
    if not bundle.kubeconform:
        return []
    file = bundle.work / "render.yaml"
    file.write_text(text, encoding="utf-8")
    cache = bundle.work / "schemas"
    cache.mkdir(exist_ok=True)
    pin = bundle.versions["tools"]["kubeconform"]
    argv = pv._kubeconform_argv(Path(bundle.kubeconform), pin, cache)
    argv += _definition_schemas(bundle, bundle.work / "definition-schemas")
    # Kubernetes publishes no schema for a definition itself.
    skip = ("-skip", "CustomResourceDefinition")
    done = pv.retry_schema_downloads(lambda: bundle.run(*argv, *skip, str(file)))
    if done.returncode == 0:
        return []
    failures = [
        item
        for item in pv._kubeconform_invalid(done.stdout or "")
        if item.get("status") != "statusSkipped"
    ]
    detail = "; ".join(
        f"{item.get('kind')}/{item.get('name')} {item.get('msg')}"
        for item in failures[:3]
    )
    return [Finding("PB004", label, detail or "kubeconform failed")]


def component_findings(bundle: Bundle) -> Iterator[Finding]:
    """PB001: the components are the add-ons at their versions."""
    addons = {
        path.name for path in (bundle.root / ADDONS).iterdir() if path.is_dir()
    } - set(EXCLUDED)
    for name in sorted(addons ^ set(bundle.components)):
        yield Finding("PB001", name, "is in only one of platform/addons and the chart")
    for item in bundle.meta["dependencies"]:
        name = item["name"]
        version = bundle.read(f"{ADDONS}/{name}/Chart.yaml")["version"]
        wanted = {"name": name, "version": version, "condition": f"{name}.enabled"}
        if item != wanted:
            yield Finding("PB001", name, f"the dependency must be {wanted}")


def render_findings(bundle: Bundle, shipped: set[str]) -> Iterator[Finding]:
    """PB002, PB003, PB004 and PB008 for every component; fills ``shipped``."""
    pins = bi.pinned(bundle.versions)
    mirror = bundle.mirror_values(bi.PLACEHOLDER)
    for name in bundle.components:
        try:
            text = bundle.render(name)
            moved = bundle.render(name, mirror)
        except BundleError as error:
            yield Finding("PB002", name, str(error))
            continue
        images = bi.rendered_images(_docs(text))
        shipped |= images
        for image in bi.unpinned(images, pins):
            yield Finding("PB002", name, f"{image} is no digest of versions.yaml")
        outside = bi.unpinned(bi.rendered_images(_docs(moved)), pins, bi.PLACEHOLDER)
        for image in outside:
            yield Finding("PB003", name, f"{image} does not come from the mirror")
        yield from _schema_problems(bundle, text, name)
        for match in sorted(set(CLOUD_CREDENTIALS.findall(text))):
            yield Finding("PB008", name, f"the default install has {match}")


def _switch_shape(name: str, switch: Mapping[str, Any]) -> Iterator[Finding]:
    keys = set(switch)
    if not {"default", "choices"} <= keys <= {"default", "choices", "pending"}:
        yield Finding("PB005", name, "needs default and choices, and at most pending")
    elif switch.get("pending") and switch["choices"]:
        yield Finding("PB005", name, "is pending and must have no choices")


def switch_findings(bundle: Bundle) -> Iterator[Finding]:
    """PB005 and PB004: every choice of every switch renders and changes something."""
    for name, switch in bundle.switches.items():
        shape = list(_switch_shape(name, switch))
        yield from shape
        choices = {} if shape else switch["choices"]
        for choice, setting in choices.items():
            if setting["component"] != "all":
                yield from _choice(bundle, f"{name}={choice}", setting)


def _choice(
    bundle: Bundle, label: str, setting: Mapping[str, Any]
) -> Iterator[Finding]:
    component = setting["component"]
    try:
        text = bundle.render(component, {component: setting["values"]})
        same = text == bundle.render(component)
    except BundleError as error:
        yield Finding("PB005", label, str(error))
        return
    # For a component that is off by default, turning it on is the change.
    if same and bundle.switches[label.partition("=")[0]]["default"] != "off":
        yield Finding("PB005", label, "changes nothing in the render")
    if HOST_PORT.search(text) and not _privileged(bundle, component, setting):
        yield Finding("PB005", label, "its pods need `with` a privileged namespace")
    yield from _schema_problems(bundle, text, label)


def _privileged(bundle: Bundle, component: str, setting: Mapping[str, Any]) -> bool:
    """Tell whether the choice also lifts the level `restricted` of the namespace."""
    text = bundle.render("namespaces", setting.get("with", {}))
    levels = {
        doc["metadata"]["name"]: doc["metadata"].get("labels", {}).get(ENFORCE)
        for doc in _docs(text)
    }
    return levels.get(component) == "privileged"


def guide_findings(bundle: Bundle) -> Iterator[Finding]:
    """PB007: the guide explains every component, switch and choice."""
    text = (bundle.root / GUIDE).read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    for name in bundle.components:
        if not any(row.startswith(f"| `{name}`") for row in rows):
            yield Finding("PB007", name, f"no row in a table of {GUIDE}")
    for name, switch in bundle.switches.items():
        own = [row.lower() for row in rows if row.startswith(f"| `{name}`")]
        yield from _switch_row(name, switch, " ".join(own))


def _switch_row(name: str, switch: Mapping[str, Any], row: str) -> Iterator[Finding]:
    for word in (name, *switch["choices"]):
        if f"`{word.lower()}`" not in row:
            yield Finding("PB007", name, f"{GUIDE} does not explain `{word}`")
    if switch.get("pending") and "not yet" not in row:
        yield Finding("PB007", name, f"{GUIDE} must say that it is not yet there")


def archive_findings(names: Sequence[str]) -> Iterator[Finding]:
    """PB009: both runbooks are there and nothing of Pulumi is."""
    for runbook in RUNBOOKS:
        if not any(name.endswith(f"/{runbook}") for name in names):
            yield Finding("PB009", runbook, "is missing in the bundle")
    for name in names:
        if "pulumi" in name.lower():
            yield Finding("PB009", name, "Pulumi is not for clients")


def build(bundle: Bundle, out: Path, commit: str = "") -> Path:
    """Package the chart and write the bundle; return the path of the bundle.

    A release names its commit, because two bundles of one chart version can differ.
    """
    out.mkdir(parents=True, exist_ok=True)
    version = str(bundle.meta["version"])
    title = "-".join(filter(None, ("vilna-platform-bundle", version, commit[:12])))
    folder = bundle.work / title
    folder.mkdir()
    done = bundle.run(bundle.helm, "package", str(bundle.chart), "-d", str(folder))
    if done.returncode != 0:
        raise BundleError(f"helm package failed: {(done.stderr or '').strip()[-400:]}")
    for target, source in FILES.items():
        (folder / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundle.root / source, folder / target)
    (folder / "definitions").mkdir()
    for name in bundle.components:
        if text := definitions(bundle, name):
            (folder / "definitions" / f"{name}.yaml").write_text(text, encoding="utf-8")
    mirror = yaml.safe_dump(bundle.mirror_values(bi.PLACEHOLDER), sort_keys=False)
    texts = {
        "mirror-values.yaml": mirror,
        "images.txt": "\n".join(images_to_mirror(bundle)) + "\n",
        "licences.md": bi.licence_table(bundle.licences, bundle.versions),
        "sbom.spdx.json": json.dumps(
            bi.sbom(bundle.licences, bundle.versions, version), indent=2
        )
        + "\n",
    }
    for target, text in texts.items():
        (folder / target).write_text(text, encoding="utf-8")
        shutil.copyfile(folder / target, out / target)
    # For --switch of the installation in CI.
    shutil.copyfile(bundle.root / CHART / "switches.yaml", folder / "switches.yaml")
    archive = out / f"{title}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(folder, arcname=title)
    names = (archive.name, "licences.md", "sbom.spdx.json")
    sums = [f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}" for n in names]
    (out / "SHA256SUMS").write_text("\n".join([*sums, ""]), encoding="utf-8")
    return archive


def definitions(bundle: Bundle, name: str) -> str:
    """Return the custom resource definitions of one component, or an empty text.

    Helm cannot create a definition and an object of it in one release, so a client
    applies these first. With the marks of its release, Helm then takes them over.
    """
    found = [
        doc
        for doc in _docs(bundle.render(name))
        if doc["kind"] == "CustomResourceDefinition"
    ]
    for doc in found:
        meta = doc["metadata"]
        labels = meta.get("labels") or {}
        marks = meta.get("annotations") or {}
        meta["labels"] = {**labels, "app.kubernetes.io/managed-by": "Helm"}
        meta["annotations"] = {
            **marks,
            "meta.helm.sh/release-name": name,
            "meta.helm.sh/release-namespace": name,
        }
    return yaml.safe_dump_all(found, sort_keys=False) if found else ""


def images_to_mirror(bundle: Bundle) -> list[str]:
    """Return every image that a client may need, by digest."""
    kept = {
        name for name, entry in bundle.licences["images"].items() if entry["bundle"]
    }
    pins = bi.pinned(bundle.versions)
    return sorted(
        {pin for pin in pins if pin.partition("@")[0] in kept} | {bi.RELOADER}
    )


def unreviewed_signers(root: Path, runner: rs.Runner = rs.run) -> list[str]:
    """Return the commits that may sign but are not on ``main`` since the first signer.

    The workflow at such a commit was never reviewed, and it could sign anything.
    """
    try:
        known = rs.Verifier(root, runner).signer_commits()
    except rs.SignatureError as error:
        raise BundleError(f"{error}; this needs the whole history") from error
    listed = (root / SIGNERS).read_text(encoding="utf-8").split()
    return [commit for commit in listed if commit not in known]


def page_findings(bundle: Bundle) -> list[Finding]:
    """Compare the committed page of all components with a new one (S4.7)."""
    path = bundle.root / cl.PAGE
    try:
        wanted = cl.page(bundle.licences, bundle.versions)
    except KeyError:
        return []  # A component without an entry has its own finding, PB006.
    if path.is_file() and path.read_text(encoding="utf-8") == wanted:
        return []
    message = "is old; run python scripts/platform_bundle.py table"
    return [Finding("PB010", cl.PAGE, message)]


def check(bundle: Bundle) -> list[Finding]:
    """Return every problem of the chart, its switches, licences and bundle."""
    shipped: set[str] = set()
    findings = [*component_findings(bundle), *render_findings(bundle, shipped)]
    findings += switch_findings(bundle)
    findings += [
        Finding("PB006", "licences.yaml", problem)
        for problem in (
            *bi.licence_problems(bundle.licences, bundle.versions, shipped),
            *cl.problems(bundle.licences),
        )
    ]
    findings += page_findings(bundle)
    findings += guide_findings(bundle)
    if not findings:
        with tarfile.open(build(bundle, bundle.work / "out")) as tar:
            findings += archive_findings(tar.getnames())
    return findings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--helm", default="helm")
    commands = parser.add_subparsers(dest="command", required=True)
    test = commands.add_parser("check")
    test.add_argument("--kubeconform", required=True)
    commands.add_parser("table", help=f"write {cl.PAGE}")
    commands.add_parser("signers", help="check the commits that may sign")
    make = commands.add_parser("build")
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--commit", default="", help="part of the name of a release")
    stage = commands.add_parser("stage", help="write the chart with its components")
    stage.add_argument("--out", type=Path, required=True)
    return parser


def _signers(root: Path) -> int:
    bad = unreviewed_signers(root)
    for commit in bad:
        print(f"{SIGNERS}: {commit} is not on main since the first signer")
    print(f"{len(bad)} problems")
    return 1 if bad else 0


def _execute(args: argparse.Namespace, work: Path, runner: Runner) -> int:
    if args.command == "signers":
        return _signers(args.root)
    kubeconform = getattr(args, "kubeconform", "")
    bundle = Bundle(args.root, work, args.helm, kubeconform, runner)
    if args.command == "table":
        text = cl.page(bundle.licences, bundle.versions)
        (args.root / cl.PAGE).write_text(text, encoding="utf-8")
        return 0
    if args.command == "stage":
        shutil.copytree(bundle.chart, args.out)
        return 0
    if args.command == "build":
        print(build(bundle, args.out, args.commit))
        return 0
    findings = check(bundle)
    for finding in findings:
        print(finding)
    print(f"{len(findings)} problems")
    return 1 if findings else 0


def main(argv: Sequence[str] | None = None, runner: Runner = subprocess.run) -> int:
    """Run one command; every problem ends with a message and exit code 1."""
    args = _parser().parse_args(argv)
    try:
        with tempfile.TemporaryDirectory() as work:
            return _execute(args, Path(work), runner)
    except (BundleError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
