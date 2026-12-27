#!/usr/bin/env python3
"""Lint, render, schema-check and unit-test the vilna-service library chart."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import IO, Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import platform_chart_admission as admission  # noqa: E402
import platform_chart_admission_cases as cases  # noqa: E402
import platform_versions as pv  # noqa: E402
import service_render_rules as render_rules  # noqa: E402
from platform_library_chart_crd import (  # noqa: E402
    _crd_schemas,
    _read_crd,
)

DEFAULT_OUTPUT_DIR = ".artifacts/platform-library-chart"
LIBRARY = "charts/vilna-service"
CONSUMER = "tests/charts/vilna-service-consumer"
ALIASED = "tests/charts/vilna-service-aliased-consumer"
# helm template renders into the namespace "default" when none is given.
RENDER_NAMESPACE = "default"
# Fixtures that enable platformObjects render tenancy kinds on purpose.
TENANCY_FIXTURE_PREFIX = "platform-objects"
RELEASE = "consumer"
# The valid fixture whose analysis queries vmalert-tool evaluates.
QUERIES_FIXTURE = "synthetic-load.yaml"
QUERIES_TESTS = "tests/fixtures/platform/analysis/analysis_test.yaml"
CANARY_HASH = "canaryhash"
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
    (
        "tests/charts/vendor/gateway-api-v1.7.0/httproute-crd.yaml",
        "182df77ee164806b699437708e6b508c511c670adaabf117042b2f9a16d6a3e7",
    ),
    (
        "tests/charts/vendor/argo-rollouts-v1.10.2/analysis-template-crd.yaml",
        "bb41aa62329355c5ffb38031822b4515cc2f60c5a94fcae5df6099ddbf8c5a08",
    ),
    (
        "tests/charts/vendor/prometheus-operator-v0.95.2/servicemonitors-crd.yaml",
        "373fabaf6f5b68c5a155fa94486d4e8a2863c4aa6478b066a62d0767cd86ab1f",
    ),
    (
        "tests/charts/vendor/prometheus-operator-v0.95.2/prometheusrules-crd.yaml",
        "76c6ed5e3e4fb1fd500506e21d33c6753e912e4380aef8f29960702d59ec81eb",
    ),
)
# Provenance of the vendored Rollout CRD. Recorded only; nothing fetches this URL.
# The AnalysisTemplate CRD is analysis-template-crd.yaml of the same directory.
CRD_UPSTREAM_TAG = "v1.10.2"
CRD_UPSTREAM_COMMIT = "be8a6221c6c9751cd14497f31a2cb3c33690375a"
CRD_UPSTREAM_URL = (
    "https://raw.githubusercontent.com/argoproj/argo-rollouts/"
    f"{CRD_UPSTREAM_COMMIT}/manifests/crds/rollout-crd.yaml"
)
# Provenance of the ServiceMonitor and PrometheusRule CRDs, files
# monitoring.coreos.com_<plural>.yaml of the directory. Recorded only.
MONITORING_CRD_TAG = "v0.95.2"
MONITORING_CRD_COMMIT = "a77fdf1862a4b99af15373607435d93af40d1646"
MONITORING_CRD_DIRECTORY = (
    "https://raw.githubusercontent.com/prometheus-operator/prometheus-operator/"
    f"{MONITORING_CRD_COMMIT}/example/prometheus-operator-crd/"
)
# Provenance of the vendored HTTPRoute CRD: the HTTPRoute document of the
# standard-channel install bundle, verbatim. Recorded only; nothing fetches it.
GATEWAY_API_TAG = "v1.7.0"
GATEWAY_API_CHANNEL = "standard"
GATEWAY_API_BUNDLE_URL = (
    "https://github.com/kubernetes-sigs/gateway-api/releases/download/"
    f"{GATEWAY_API_TAG}/standard-install.yaml"
)
GATEWAY_API_BUNDLE_SHA256 = (
    "4e2602c4cbe1afbc394d86f4ac6522e1a5263b01133bba1e40a6d1a549e753a1"
)
GATEWAY_API_BUNDLE_DOCUMENT = (
    "config/crd/standard/gateway.networking.k8s.io_httproutes.yaml"
)
CRD_SCHEMA_TEMPLATE = "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"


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
    def aliased(self) -> Path:
        """Staged negative consumer whose dependency is aliased."""
        return self.work / "aliased"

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
    library = ctx.root / LIBRARY
    staged = ((ctx.root / CONSUMER, ctx.consumer), (ctx.root / ALIASED, ctx.aliased))
    for source in (library, *(item[0] for item in staged)):
        _refuse_symlinks(source)
    _reset_dir(ctx.work, ctx.out)
    try:
        for source, target in staged:
            shutil.copytree(source, target)
            shutil.copytree(
                library,
                target / "charts" / "vilna-service",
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


def _schema_json(schema: dict[str, Any], rel: str) -> str:
    """Serialize one schema; YAML dates, ``.nan`` and ``.inf`` are not JSON."""
    try:
        return json.dumps(schema, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise pv.ToolError(f"{rel}: CRD is not JSON serializable: {exc}") from exc


def _write_crd_schemas(ctx: Context) -> None:
    """Convert every pinned CRD into kubeconform schemas under ``crd_schemas``."""
    _reset_dir(ctx.crd_schemas, ctx.out)
    for rel, pin in CRD_SOURCES:
        doc = _read_crd(ctx.root / rel, rel, pin)
        for name, schema in _crd_schemas(doc, rel):
            content = _schema_json(schema, rel)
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
    # First, because kubeconform asks in this order. The pinned catalog has none of
    # these kinds, so each run asked the network for them in vain.
    first = argv.index("-schema-location")
    argv[first:first] = ["-schema-location", crd_location]
    argv += map(str, renders)
    result = pv.retry_schema_downloads(
        lambda: pv.run_bounded(
            argv, env, ctx.deps.runner, pv.KUBECONFORM_TIMEOUT_SECONDS
        )
    )
    if result.returncode == 0:
        return []
    stdout = result.stdout or ""
    detail = "; ".join(pv._kubeconform_failures(stdout)) or _first_line(result)
    file = _kubeconform_file(ctx, stdout)
    return [Finding("LC007", file, f"kubeconform failed: {detail}")]


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sequence(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _service_ports(docs: list[Any]) -> dict[tuple[str, str], set[int]]:
    """Map ``(namespace, name)`` of every v1 Service to its integer ports."""
    found: dict[tuple[str, str], set[int]] = {}
    for doc in map(_mapping, docs):
        if doc.get("apiVersion") == "v1" and doc.get("kind") == "Service":
            meta = _mapping(doc.get("metadata"))
            ports = _sequence(_mapping(doc.get("spec")).get("ports"))
            key = (str(meta.get("namespace", "")), str(meta.get("name", "")))
            numbers = [_mapping(port).get("port") for port in ports]
            found[key] = {item for item in numbers if isinstance(item, int)}
    return found


def _route_backends(doc: dict[str, Any]) -> list[tuple[str, str, Any]]:
    """Return ``(namespace, name, port)`` of each Service backendRef of a route.

    A backendRef without ``kind`` or ``group`` means the core Service, and one
    without ``namespace`` means the route's own namespace.
    """
    namespace = str(_mapping(doc.get("metadata")).get("namespace", ""))
    found = []
    for rule in _sequence(_mapping(doc.get("spec")).get("rules")):
        for ref in map(_mapping, _sequence(_mapping(rule).get("backendRefs"))):
            if ref.get("kind", "Service") == "Service" and ref.get("group", "") == "":
                ref_ns = str(ref.get("namespace", namespace))
                found.append((ref_ns, str(ref.get("name", "")), ref.get("port")))
    return found


def _route_findings(path: Path) -> list[Finding]:
    """Check one render: every HTTPRoute Service backend has its Service port."""
    try:
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        docs = list(yaml.load_all(path.read_bytes(), Loader=loader))
    except yaml.YAMLError as exc:
        return [Finding("LC011", str(path), f"render is not valid YAML: {exc}")]
    services = _service_ports(docs)
    findings = []
    for doc in map(_mapping, docs):
        if doc.get("kind") != "HTTPRoute":
            continue
        route = _mapping(doc.get("metadata")).get("name", "")
        for namespace, name, port in _route_backends(doc):
            known = services.get((namespace, name), set())
            if type(port) is not int or port not in known:
                message = (
                    f"HTTPRoute {route} backendRef {name}:{port} "
                    "has no matching Service port"
                )
                findings.append(Finding("LC011", str(path), message))
    return findings


def _route_backends_check(ctx: Context) -> list[Finding]:
    """LC011: each rendered HTTPRoute backend resolves in the same render.

    Renders that LC007 already reported as missing are skipped.
    """
    renders = [path for path in ctx.rendered if path.is_file()]
    return [item for path in renders for item in _route_findings(path)]


def _invalid_one(ctx: Context, values: Path, chart: Path, base: str) -> list[Finding]:
    label = f"{base}/values/invalid/{values.name}"
    lines = values.read_text(encoding="utf-8").splitlines() or [""]
    header = _EXPECT_HEADER.fullmatch(lines[0].rstrip())
    if header is None:
        return [Finding("LC008", label, "line 1 must be '# expect-error: <text>'")]
    expected = header.group(1)
    result = _helm(ctx, "template", RELEASE, str(chart), "-f", str(values))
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
    found = (
        item
        for values in files
        for item in _invalid_one(ctx, values, ctx.consumer, CONSUMER)
    )
    return [*stray, *found]


def _check_aliased(ctx: Context) -> list[Finding]:
    """The alias guard must reject a renamed dependency that hides bad values."""
    files = sorted((ctx.root / ALIASED / "values" / "invalid").glob("*.yaml"))
    if not files:
        return [Finding("LC010", f"{ALIASED}/values/invalid", "no aliased fixtures")]
    found = (
        item
        for values in files
        for item in _invalid_one(ctx, values, ctx.aliased, ALIASED)
    )
    return [replace(item, rule="LC010") for item in found]


def _admission(ctx: Context) -> list[Finding]:
    """Run the offline admission rules on every render and on the built-in cases."""
    found: list[Finding] = []
    for path in ctx.rendered:
        label = f"{CONSUMER}/values/valid/{path.name}"
        try:
            documents = admission.load_documents(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            found.append(Finding("LC012", label, str(exc)))
            continue
        except (OSError, yaml.YAMLError):
            continue  # LC007 and LC011 report an unreadable or invalid render
        denials = admission.check_documents(
            documents,
            namespace=RENDER_NAMESPACE,
            allow_tenancy_kinds=path.stem.startswith(TENANCY_FIXTURE_PREFIX),
        )
        found.extend(Finding("LC012", label, item.render()) for item in denials)
    for item in cases.check_cases(RENDER_NAMESPACE):
        found.append(Finding("LC012", f"admission case {item.target}", item.message))
    return found


def _budgets(ctx: Context) -> list[Finding]:
    """Every workload with two or more pods has a PodDisruptionBudget (FR-37).

    Renders that LC007 already reported as missing are skipped.
    """
    return [
        Finding("LC013", f"{CONSUMER}/values/valid/{path.name}", problem)
        for path in ctx.rendered
        if path.is_file()
        for problem in render_rules.problems_of_file(path)
    ]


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
    ("LC011", _route_backends_check),
    ("LC012", _admission),
    ("LC013", _budgets),
    ("LC008", _check_invalid),
    ("LC009", _unittest),
    ("LC010", _check_aliased),
)


def _validate_root(root: Path) -> None:
    for relative in (LIBRARY, CONSUMER, ALIASED, pv.PINS_PATH):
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
    "LC010": f"{ALIASED}/values/invalid",
    "LC012": f"{CONSUMER}/values/valid",
    "LC013": f"{CONSUMER}/values/valid",
}


def _run_steps(ctx: Context, report: Report) -> None:
    where = ""
    files = {**CHECK_FILES, "LC007": str(ctx.render), "LC011": str(ctx.render)}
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
    for relative in (LIBRARY, CONSUMER, ALIASED):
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


def analysis_rules(render: str) -> list[dict[str, str]]:
    """Return each Prometheus query of the AnalysisTemplates as a recording rule."""
    return [
        {
            "record": f"analysis:{metric['name']}".replace("-", "_"),
            "expr": provider["query"].replace("{{args.canary-hash}}", CANARY_HASH),
        }
        for doc in map(_mapping, yaml.safe_load_all(render))
        if doc.get("kind") == "AnalysisTemplate"
        for metric in map(_mapping, _sequence(_mapping(doc.get("spec")).get("metrics")))
        if (provider := _mapping(_mapping(metric.get("provider")).get("prometheus")))
    ]


def write_queries(root: Path, out: Path) -> int:
    """Write the queries that ``ci`` rendered, with their tests, for vmalert-tool."""
    render = out / "render" / QUERIES_FIXTURE
    if not render.is_file():
        raise pv.ToolError(f"{render} is missing; run ci first")
    rules = analysis_rules(render.read_text(encoding="utf-8"))
    if not rules:
        raise pv.ToolError(f"{render} has no AnalysisTemplate query")
    groups = {"groups": [{"name": "analysis", "rules": rules}]}
    target = out / "queries"
    pv._write_file(target / "rules.yaml", yaml.safe_dump(groups).encode(), 0o644)
    tests = (root / QUERIES_TESTS).read_bytes()
    pv._write_file(target / "analysis_test.yaml", tests, 0o644)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platform_library_chart")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("ci", "queries"):
        item = sub.add_parser(command)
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
        root, out = Path(args.repo_root), Path(args.output_dir)
        if args.command == "queries":
            return write_queries(root, out)
        return run_ci(root, out, pv.Deps(clock, runner, opener))
    except pv.UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except pv.ToolError as exc:
        print(f"error: {_safe(str(exc))}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
