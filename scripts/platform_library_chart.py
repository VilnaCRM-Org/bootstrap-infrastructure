#!/usr/bin/env python3
"""Lint, render, schema-check and unit-test the vilna-service library chart."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO, Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import platform_versions as pv  # noqa: E402

DEFAULT_OUTPUT_DIR = ".artifacts/platform-library-chart"
LIBRARY = "charts/vilna-service"
CONSUMER = "tests/charts/vilna-service-consumer"
RELEASE = "consumer"
CHART_TOOLS = ("helm", "kubeconform", "helm-unittest")
THIN_TEMPLATE = '{{ include "vilna-service.all" . }}'
_EXPECT_HEADER = re.compile(r"# expect-error: (\S.*)")
_MAX_LINE = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
CRD_SOURCES: tuple[tuple[str, str], ...] = (
    (
        "tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml",
        "1562decc7b3720c31cbe382eeb62b6fbfd236f8e81a1f98644a9774d1e7d7933",
    ),
)
CRD_SCHEMA_TEMPLATE = "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
_CRD_GROUP = re.compile(
    r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*"
)
_CRD_KIND = re.compile(r"[A-Z][A-Za-z0-9]{0,62}")
_CRD_VERSION = re.compile(r"v[0-9]+((alpha|beta)[0-9]+)?")
_MAX_GROUP = 253


def _safe(text: str) -> str:
    """Strip control characters and defuse a leading GitHub workflow command."""
    text = _CONTROL.sub("", text)
    return ": :" + text[2:] if text.startswith("::") else text


@dataclass(frozen=True)
class Finding:
    """One finding, printed as ``LC0nn <file>: <message>``."""

    rule: str
    file: str
    message: str

    def render(self) -> str:
        """Return the stderr line for this finding."""
        return f"{self.rule} {self.file}: {self.message}"


@dataclass
class Report:
    """Collected findings and per-check counts."""

    findings: list[Finding] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    error_exit: int = 3

    def add(self, check: str, found: Sequence[Finding]) -> None:
        """Record one check's findings."""
        self.findings.extend(
            Finding(item.rule, _safe(item.file), _safe(item.message)) for item in found
        )
        self.checks.append({"check": check, "findings": len(found)})

    def exit_code(self) -> int:
        """Return the error's exit code, 1 on findings, otherwise 0."""
        if self.error is not None:
            return self.error_exit
        return 1 if self.findings else 0

    def to_json(self) -> str:
        """Serialise the report deterministically."""
        payload = {
            "exit_code": self.exit_code(),
            "error": self.error,
            "checks": self.checks,
            "findings": [asdict(item) for item in self.findings],
        }
        return json.dumps(payload, indent=2, sort_keys=True) + "\n"


@dataclass(frozen=True)
class Context:
    """Resolved paths and injected side effects for one run."""

    root: Path
    out: Path
    deps: pv.Deps
    rendered: list[Path] = field(default_factory=list)

    @property
    def tools(self) -> Path:
        """Directory that receives the pinned tools."""
        return self.out / "tools"

    @property
    def helm(self) -> Path:
        """Pinned helm binary."""
        return self.tools / "bin" / "helm"

    @property
    def work(self) -> Path:
        """Rebuilt staging directory."""
        return self.out / "work"

    @property
    def consumer(self) -> Path:
        """Staged consumer chart with the unpacked library."""
        return self.work / "consumer"

    @property
    def render(self) -> Path:
        """Directory for rendered valid fixtures."""
        return self.out / "render"

    @property
    def crd_schemas(self) -> Path:
        """Directory for kubeconform schemas converted from the vendored CRDs."""
        return self.out / "crd-schemas"

    @property
    def helm_home(self) -> Path:
        """Isolated Helm home."""
        return self.out / "helm-home"

    @property
    def env(self) -> dict[str, str]:
        """Closed environment for every Helm call."""
        home = self.helm_home
        return {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(home / "home"),
            "HELM_CACHE_HOME": str(home / "cache"),
            "HELM_CONFIG_HOME": str(home / "config"),
            "HELM_DATA_HOME": str(home / "data"),
            "HELM_PLUGINS": str(self.tools / "helm-plugins"),
        }


def _first_line(result: Any) -> str:
    """Return the first non-empty stderr line, falling back to stdout."""
    text = result.stderr or result.stdout or ""
    for line in text.splitlines():
        if line.strip():
            return _safe(line.strip()[:_MAX_LINE])
    return "no output"


def _helm(ctx: Context, *args: str) -> Any:
    argv = [str(ctx.helm), *args]
    return pv.run_bounded(argv, ctx.env, ctx.deps.runner, pv.HELM_TIMEOUT_SECONDS)


def _failure(rule: str, file: str, result: Any, prefix: str) -> list[Finding]:
    if result.returncode == 0:
        return []
    return [Finding(rule, file, f"{prefix}: {_first_line(result)}")]


def _reset_dir(path: Path, out: Path, *, create: bool = True) -> None:
    """Remove and (by default) recreate one output directory safely."""
    if path.is_symlink():
        raise pv.ToolError(f"{path} is a symlink; refusing to reset it")
    if not path.resolve().is_relative_to(out) or path.resolve() == out:
        raise pv.ToolError(f"{path} is outside the output directory {out}")
    try:
        if path.exists():
            shutil.rmtree(path)
        if create:
            path.mkdir(parents=True)
    except OSError as exc:
        raise pv.ToolError(f"cannot reset {path}: {exc}") from exc


def _install(ctx: Context) -> list[Finding]:
    stale_dirs = (ctx.work, ctx.render, ctx.crd_schemas, ctx.out / "kubeconform-cache")
    for stale in stale_dirs:
        _reset_dir(stale, ctx.out, create=False)
    _reset_dir(ctx.tools, ctx.out)
    _reset_dir(ctx.helm_home, ctx.out)
    pv.install_tools(ctx.root / pv.PINS_PATH, ctx.tools, ctx.deps, CHART_TOOLS)
    return []


def _refuse_symlinks(tree: Path) -> None:
    """Raise ToolError naming the first symlink in or at the root of a tree."""
    if tree.is_symlink():
        raise pv.ToolError(f"{tree} is a symlink; staging refuses symlinks")
    for current, dirs, files in os.walk(tree):
        for name in sorted([*dirs, *files]):
            if (Path(current) / name).is_symlink():
                found = Path(current) / name
                raise pv.ToolError(f"{found} is a symlink; staging refuses symlinks")


def _stage(ctx: Context) -> list[Finding]:
    sources = (ctx.root / CONSUMER, ctx.root / LIBRARY)
    for source in sources:
        _refuse_symlinks(source)
    _reset_dir(ctx.work, ctx.out)
    try:
        shutil.copytree(sources[0], ctx.consumer)
        shutil.copytree(
            sources[1],
            ctx.consumer / "charts" / "vilna-service",
            ignore=shutil.ignore_patterns("ci"),
        )
        (ctx.helm_home / "home").mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise pv.ToolError(f"cannot stage the consumer chart: {exc}") from exc
    return []


def _lint_library(ctx: Context) -> list[Finding]:
    values = ctx.root / LIBRARY / "ci" / "lint-values.yaml"
    result = _helm(ctx, "lint", "--strict", str(ctx.root / LIBRARY), "-f", str(values))
    return _failure("LC003", LIBRARY, result, "helm lint failed")


def _lint_consumer(ctx: Context) -> list[Finding]:
    values = ctx.root / CONSUMER / "values" / "valid" / "minimal.yaml"
    result = _helm(ctx, "lint", "--strict", str(ctx.consumer), "-f", str(values))
    return _failure("LC004", CONSUMER, result, "helm lint failed")


def _thin_check(ctx: Context) -> list[Finding]:
    templates = ctx.consumer / "templates"
    label = f"{CONSUMER}/templates"
    names = sorted(p.name for p in templates.iterdir()) if templates.is_dir() else []
    if names != ["all.yaml"]:
        found = ", ".join(names) or "nothing"
        return [Finding("LC005", label, f"must hold only all.yaml, found {found}")]
    if (templates / "all.yaml").read_text(encoding="utf-8").strip() != THIN_TEMPLATE:
        return [Finding("LC005", label, f"all.yaml must be exactly {THIN_TEMPLATE}")]
    return []


def _fixtures(ctx: Context, kind: str) -> list[Path]:
    return sorted((ctx.root / CONSUMER / "values" / kind).glob("*.yaml"))


def _stray_fixtures(ctx: Context, kind: str, rule: str) -> list[Finding]:
    """Report files that the fixture glob would skip, such as ``*.yml``."""
    folder = ctx.root / CONSUMER / "values" / kind
    names = sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []
    return [
        Finding(rule, f"{CONSUMER}/values/{kind}/{name}", "fixture must end in .yaml")
        for name in names
        if not name.endswith(".yaml")
    ]


def _render_one(ctx: Context, values: Path) -> list[Finding]:
    label = f"{CONSUMER}/values/valid/{values.name}"
    result = _helm(ctx, "template", RELEASE, str(ctx.consumer), "-f", str(values))
    if result.returncode != 0:
        return _failure("LC006", label, result, "helm template failed")
    target = ctx.render / f"{values.stem}.yaml"
    pv._write_file(target, result.stdout.encode(), 0o644)
    ctx.rendered.append(target)
    return []


def _render_valid(ctx: Context) -> list[Finding]:
    _reset_dir(ctx.render, ctx.out)
    stray = _stray_fixtures(ctx, "valid", "LC006")
    files = _fixtures(ctx, "valid")
    if not files:
        return [
            *stray,
            Finding("LC006", f"{CONSUMER}/values/valid", "no valid fixtures"),
        ]
    return [*stray, *(item for values in files for item in _render_one(ctx, values))]


def _open_object(node: dict[str, Any]) -> bool:
    """Return whether an object schema should gain ``additionalProperties: false``."""
    return (
        "properties" in node
        and "additionalProperties" not in node
        and node.get("x-kubernetes-preserve-unknown-fields") is not True
    )


def _strict(node: Any, root: bool = False) -> None:
    """Close every object schema, as kubeconform's openapi2jsonschema does.

    A mapping with ``properties`` and no ``additionalProperties`` gets
    ``additionalProperties: false`` unless it is the root or is marked
    ``x-kubernetes-preserve-unknown-fields: true``. The ``properties`` map
    itself is not a schema: only its values are walked as schemas.
    """
    if isinstance(node, list):
        for item in node:
            _strict(item)
    elif isinstance(node, dict):
        if not root and _open_object(node):
            node["additionalProperties"] = False
        for key, value in node.items():
            fields = key == "properties" and isinstance(value, dict)
            for child in value.values() if fields else [value]:
                _strict(child)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _read_crd(path: Path, rel: str, pin: str) -> Any:
    """Return the parsed CRD after its sha256 matches the pin."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise pv.ToolError(f"{rel}: cannot read the CRD: {exc}") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != pin:
        raise pv.ToolError(f"{rel}: sha256 {digest} does not match recorded {pin}")
    try:
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        return yaml.load(raw, Loader=loader)  # nosec B506 - a SafeLoader
    except yaml.YAMLError as exc:
        raise pv.ToolError(f"{rel}: invalid YAML: {exc}") from exc


def _crd_spec(doc: Any, rel: str) -> dict[str, Any]:
    kind = _mapping(doc).get("kind")
    if (
        _mapping(doc).get("apiVersion") != "apiextensions.k8s.io/v1"
        or kind != "CustomResourceDefinition"
    ):
        raise pv.ToolError(f"{rel}: not an apiextensions.k8s.io/v1 CRD")
    return _mapping(_mapping(doc).get("spec"))


def _crd_names(spec: dict[str, Any], rel: str) -> tuple[str, str]:
    group, kind = spec.get("group"), _mapping(spec.get("names")).get("kind")
    if not (
        isinstance(group, str)
        and len(group) <= _MAX_GROUP
        and _CRD_GROUP.fullmatch(group)
    ):
        raise pv.ToolError(f"{rel}: spec.group is not a DNS-1123 subdomain")
    if not (isinstance(kind, str) and _CRD_KIND.fullmatch(kind)):
        raise pv.ToolError(f"{rel}: spec.names.kind does not match {_CRD_KIND.pattern}")
    return group, kind


def _crd_version(entry: Any, rel: str) -> tuple[str, dict[str, Any]]:
    name = _mapping(entry).get("name")
    schema = _mapping(_mapping(entry).get("schema")).get("openAPIV3Schema")
    if (
        isinstance(name, str)
        and _CRD_VERSION.fullmatch(name)
        and isinstance(schema, dict)
    ):
        return name, schema
    raise pv.ToolError(f"{rel}: a version lacks a valid name or schema")


def _crd_schemas(doc: Any, rel: str) -> list[tuple[str, dict[str, Any]]]:
    """Validate a CRD and return ``(relative path, strict schema)`` per version."""
    spec = _crd_spec(doc, rel)
    group, kind = _crd_names(spec, rel)
    versions = spec.get("versions")
    if not isinstance(versions, list) or not versions:
        raise pv.ToolError(f"{rel}: spec.versions is empty")
    found: list[tuple[str, dict[str, Any]]] = []
    for entry in versions:
        name, schema = _crd_version(entry, rel)
        _strict(schema, root=True)
        found.append((f"{group}/{kind.lower()}_{name}.json", schema))
    return found


def _write_crd_schemas(ctx: Context) -> None:
    """Convert every pinned CRD into kubeconform schemas under ``crd_schemas``."""
    _reset_dir(ctx.crd_schemas, ctx.out)
    for rel, pin in CRD_SOURCES:
        doc = _read_crd(ctx.root / rel, rel, pin)
        for name, schema in _crd_schemas(doc, rel):
            content = json.dumps(schema, indent=2, sort_keys=True) + "\n"
            pv._write_file(ctx.crd_schemas / name, content.encode(), 0o644)


def _kubeconform_file(ctx: Context, stdout: str) -> str:
    """Name the single failing render file, else the render directory."""
    names = {
        str(i["filename"]) for i in pv._kubeconform_invalid(stdout) if "filename" in i
    }
    return names.pop() if len(names) == 1 else str(ctx.render)


def _kubeconform(ctx: Context) -> list[Finding]:
    renders = list(ctx.rendered)
    if not renders:
        return []
    missing = [path.name for path in renders if not path.is_file()]
    if missing:
        names = ", ".join(missing)
        return [
            Finding(
                "LC007", str(ctx.render), f"renders of this run are missing: {names}"
            )
        ]
    _write_crd_schemas(ctx)
    pin = pv._tool_pins(ctx.root / pv.PINS_PATH, ctx.deps)["kubeconform"]
    cache = ctx.out / "kubeconform-cache"
    cache.mkdir(parents=True, exist_ok=True)
    argv = pv._kubeconform_argv(ctx.tools / "bin" / "kubeconform", pin, cache)
    env = pv.closed_env(ctx.helm_home / "home")
    crd_location = f"{ctx.crd_schemas}/{CRD_SCHEMA_TEMPLATE}"
    argv = [*argv, "-schema-location", crd_location, *map(str, renders)]
    result = pv.run_bounded(argv, env, ctx.deps.runner, pv.KUBECONFORM_TIMEOUT_SECONDS)
    if result.returncode == 0:
        return []
    stdout = result.stdout or ""
    detail = "; ".join(pv._kubeconform_failures(stdout)) or _first_line(result)
    file = _kubeconform_file(ctx, stdout)
    return [Finding("LC007", file, f"kubeconform failed: {detail}")]


def _invalid_one(ctx: Context, values: Path) -> list[Finding]:
    label = f"{CONSUMER}/values/invalid/{values.name}"
    lines = values.read_text(encoding="utf-8").splitlines() or [""]
    header = _EXPECT_HEADER.fullmatch(lines[0].rstrip())
    if header is None:
        return [Finding("LC008", label, "line 1 must be '# expect-error: <text>'")]
    expected = header.group(1)
    result = _helm(ctx, "template", RELEASE, str(ctx.consumer), "-f", str(values))
    if result.returncode == 0:
        return [Finding("LC008", label, "fixture rendered but must fail")]
    if expected not in (result.stderr or ""):
        message = f"error lacks '{expected}'; got: {_first_line(result)}"
        return [Finding("LC008", label, message)]
    return []


def _check_invalid(ctx: Context) -> list[Finding]:
    stray = _stray_fixtures(ctx, "invalid", "LC008")
    files = _fixtures(ctx, "invalid")
    if not files:
        label = f"{CONSUMER}/values/invalid"
        return [*stray, Finding("LC008", label, "no invalid fixtures")]
    return [*stray, *(item for values in files for item in _invalid_one(ctx, values))]


def _unittest(ctx: Context) -> list[Finding]:
    result = _helm(ctx, "unittest", str(ctx.consumer))
    return _failure("LC009", CONSUMER, result, "helm unittest failed")


STEPS: tuple[tuple[str, Callable[[Context], list[Finding]]], ...] = (
    ("LC001", _install),
    ("LC002", _stage),
    ("LC003", _lint_library),
    ("LC004", _lint_consumer),
    ("LC005", _thin_check),
    ("LC006", _render_valid),
    ("LC007", _kubeconform),
    ("LC008", _check_invalid),
    ("LC009", _unittest),
)


def _validate_root(root: Path) -> None:
    for relative in (LIBRARY, CONSUMER, pv.PINS_PATH):
        if not (root / relative).exists():
            raise pv.UsageError(f"{root} has no {relative}")


CHECK_FILES = {
    "LC001": pv.PINS_PATH,
    "LC002": CONSUMER,
    "LC003": LIBRARY,
    "LC004": CONSUMER,
    "LC005": f"{CONSUMER}/templates",
    "LC006": f"{CONSUMER}/values/valid",
    "LC008": f"{CONSUMER}/values/invalid",
    "LC009": CONSUMER,
}


def _run_steps(ctx: Context, report: Report) -> None:
    where = ""
    files = {**CHECK_FILES, "LC007": str(ctx.render)}
    try:
        _validate_root(ctx.root)
        for code, step in STEPS:
            where = f"{code} {files[code]}: "
            report.add(code, step(ctx))
    except pv.ToolError as exc:
        report.error = _safe(where + str(exc))
    except pv.UsageError as exc:
        report.error, report.error_exit = _safe(where + str(exc)), 2
    except (OSError, ValueError, RecursionError) as exc:
        report.error = _safe(f"{where}{type(exc).__name__}: {exc}")


def _validate_out(root: Path, out: Path) -> None:
    if root.is_relative_to(out):
        raise pv.UsageError(f"output directory {out} must not contain the repo root")
    for relative in (LIBRARY, CONSUMER):
        if out.is_relative_to(root / relative):
            raise pv.UsageError(f"output directory {out} must not be inside {relative}")


def _lock_out(out: Path) -> IO[str]:
    """Hold the output directory for this run; a second run fails fast."""
    try:
        out.mkdir(parents=True, exist_ok=True)
        handle = (out / ".lock").open("a", encoding="utf-8")
    except OSError as exc:
        raise pv.ToolError(f"cannot create output directory {out}: {exc}") from exc
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise pv.ToolError(f"output directory {out} is in use by another run") from exc
    return handle


def run_ci(root: Path, out: Path, deps: pv.Deps) -> int:
    """Run every check, write report.json and return the exit code."""
    root = root.resolve()
    out = out.resolve()
    _validate_out(root, out)
    with _lock_out(out):
        ctx = Context(root, out, deps)
        report = Report()
        _run_steps(ctx, report)
        pv._write_file(ctx.out / "report.json", report.to_json().encode(), 0o644)
    for item in report.findings:
        print(item.render(), file=sys.stderr)
    if report.error is not None:
        print(f"error: {report.error}", file=sys.stderr)
    return report.exit_code()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_library_chart")
    sub = parser.add_subparsers(dest="command", required=True)
    item = sub.add_parser("ci")
    item.add_argument("--repo-root", required=True)
    item.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    clock: pv.Clock = pv._utc_today,
    runner: pv.Runner = pv._run_tool,
    opener: pv.Opener = pv._https_open,
) -> int:
    """Run the CLI; side effects are injectable for tests."""
    args = _build_parser().parse_args(argv)
    try:
        deps = pv.Deps(clock, runner, opener)
        return run_ci(Path(args.repo_root), Path(args.output_dir), deps)
    except pv.UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except pv.ToolError as exc:
        print(f"error: {_safe(str(exc))}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
