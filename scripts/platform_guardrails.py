"""Gates on the rendered platform manifests (epic E36, S36.27, S36.29, S36.30).

``check`` renders every add-on for test and prod with ``enabled=true`` and fails on:

- GR001 a wildcard, a cluster-wide role, a secret read or an escalation verb without a
  recorded reason;
- GR002 a stateful object without ``Prune=false,Delete=false`` and without a reason;
- GR003 a stateful object of the base revision that the pull request no longer renders,
  unless the pull request is approved;
- GR004 a CRITICAL finding of Trivy without a reason;
- GR005 a recorded reason that is malformed or that nothing needs any more;
- GR006 an add-on that renders no workload in one environment, or a kind of an operator
  that nobody has looked at; a container without CPU and memory requests and limits,
  without a liveness or a readiness probe, or that may run as root, and a pod with a
  mounted token or a folder of the node, without a reason;
- GR007 a workload with one pod in prod, or with more but without a budget or a spread
  over the nodes, and a budget that blocks a drain, without a reason.

The reasons are in ``platform/guardrails/reasons.yaml`` (docs/platform-guardrails.md).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import platform_tree as pt
import platform_workload_risks as pwr
import platform_workloads as pw
import yaml

REASONS_FILE = "platform/guardrails/reasons.yaml"
ENVIRONMENTS = ("test", "prod")
SECTIONS = ("rbac", "stateful", "scan", "workloads")
# What this add-on renders holds no pod. Every other one must have one in both
# environments: an empty render would pass every rule about workloads. `name/env` means
# none in that environment only.
NO_WORKLOADS = frozenset(
    {
        "admission-policies",
        "alert-receiver",
        "api-gateway-access",
        "api-gateway-secrets",
        "backup-copy/test",
        "cluster-dns",
        "monitoring-crds",
        "namespaces",
    }
)
# Whose reasons name the single risks, and whose names may end in `*`.
WITH_RISKS = frozenset({"rbac", "workloads"})
WITH_PATTERNS = frozenset({"stateful", "workloads"})
MIN_REASON = 20
SYNC_OPTIONS = "argocd.argoproj.io/sync-options"
KEEP = frozenset({"Prune=false", "Delete=false"})
READ_VERBS = frozenset({"get", "list", "watch", "*"})
ESCALATION_VERBS = frozenset({"bind", "escalate", "impersonate"})
RULE_FIELDS = ("apiGroups", "resources", "verbs", "nonResourceURLs")
SCAN_TIMEOUT_SECONDS = 300
CRD = "CustomResourceDefinition"
CLUSTER_SCOPED = frozenset({"Namespace", "PersistentVolume", CRD})
# PT015 pins every rule and binding of these exactly.
PINNED = frozenset({*pt.RBAC_PINNED, *pt.ADDON_EXTRA_NAMESPACES})
# API group (without the version) and kind of what holds data, or whose deletion
# deletes objects that do. A StatefulSet counts only with volumeClaimTemplates.
STATEFUL_KINDS = frozenset(
    {
        ("", "Namespace"),
        ("", "PersistentVolume"),
        ("", "PersistentVolumeClaim"),
        ("apiextensions.k8s.io", CRD),
        ("operator.victoriametrics.com", "VLCluster"),
        ("operator.victoriametrics.com", "VLSingle"),
        ("operator.victoriametrics.com", "VMCluster"),
        ("operator.victoriametrics.com", "VMSingle"),
        ("postgresql.cnpg.io", "Cluster"),
        ("postgresql.cnpg.io", "Database"),
    }
)
# The C loader is about ten times faster on the large CRD bundles.
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

# (add-on, environment) to its objects.
Renders = Mapping[tuple[str, str], Sequence[Mapping[Any, Any]]]
Object = Mapping[Any, Any]
# (add-on, object or check) to what needs a reason in each environment.
Needs = dict[tuple[str, str], dict[str, set[str]]]


def objects(text: str) -> list[dict[Any, Any]]:
    """Return the objects of one render, with the items of a List unwrapped."""
    return list(pt._objects(yaml.load_all(text, Loader=_LOADER)))  # nosec B506


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def object_id(doc: Object, namespace: str) -> str:
    """Return ``Kind/name``, or ``Kind/namespace/name`` in another namespace."""
    where = pt._dig(doc, "metadata", "namespace") or namespace
    parts = [str(doc.get("kind"))]
    if where != namespace:
        parts.append(str(where))
    return "/".join([*parts, str(pt._dig(doc, "metadata", "name"))])


# ------------------------------------------------------------------ GR001 RBAC


def _reads_secrets(rule: Mapping[Any, Any]) -> bool:
    groups, resources = _list(rule.get("apiGroups")), _list(rule.get("resources"))
    named = any(item in ("*", "secrets", "secrets/*") for item in resources)
    core = "" in groups or "*" in groups
    return core and named and bool(READ_VERBS & {*_list(rule.get("verbs"))})


def _rule_risks(rule: Mapping[Any, Any]) -> set[str]:
    risks = set()
    if any("*" in str(item) for name in RULE_FIELDS for item in _list(rule.get(name))):
        risks.add("wildcard")
    if ESCALATION_VERBS & {*_list(rule.get("verbs"))}:
        risks.add("escalation")
    if _reads_secrets(rule):
        risks.add("named-secret-read" if rule.get("resourceNames") else "secret-read")
    return risks


def _binding_risks(doc: Object, own_roles: set[str], *, pinned: bool) -> set[str]:
    """Return what a binding hides: a role from elsewhere, and who gets the role.

    PT015 pins the subjects of most add-ons. For the others each subject is a risk, or
    a new binding could give a reviewed role to anybody.
    """
    kind, role = (pt._dig(doc, "roleRef", key) for key in ("kind", "name"))
    risks = set()
    if kind == "ClusterRole" and role not in own_roles:
        risks.add(f"foreign-role:{role}")
    for item in [] if pinned else _list(doc.get("subjects")):
        keys = ("kind", "namespace", "name")
        who = "/".join(str(item[key]) for key in keys if item.get(key))
        risks.add(f"binds:{kind}/{role}:{who}")
    return risks


def rbac_risks(docs: Sequence[Object], namespace: str) -> dict[str, set[str]]:
    """Return what needs a recorded reason, by object."""
    rbac = [
        doc
        for doc in docs
        if str(doc.get("apiVersion")).startswith(f"{pt.RBAC_GROUP}/")
    ]
    own = {
        str(pt._dig(doc, "metadata", "name"))
        for doc in rbac
        if doc.get("kind") == "ClusterRole"
    }
    found: dict[str, set[str]] = {}
    for doc in rbac:
        risks = _binding_risks(doc, own, pinned=namespace in PINNED)
        if doc.get("kind") == "ClusterRole":
            risks.add("cluster-wide")
        for rule in _list(doc.get("rules")):
            risks |= _rule_risks(rule if isinstance(rule, dict) else {})
        if risks:
            found.setdefault(object_id(doc, namespace), set()).update(risks)
    return found


# -------------------------------------------------------------- GR002 and GR003


def is_stateful(doc: Object) -> bool:
    """Whether the object holds data, or its deletion deletes objects that do."""
    group = str(doc.get("apiVersion")).rpartition("/")[0]
    if (group, doc.get("kind")) == ("apps", "StatefulSet"):
        return bool(pt._dig(doc, "spec", "volumeClaimTemplates"))
    return (group, doc.get("kind")) in STATEFUL_KINDS


def is_kept(doc: Object) -> bool:
    """Whether Argo CD neither prunes the object nor deletes it with its Application."""
    value = pt._dig(doc, "metadata", "annotations", SYNC_OPTIONS)
    return KEEP <= {item.strip() for item in str(value or "").split(",")}


def unkept(docs: Sequence[Object], namespace: str) -> set[str]:
    """Return the stateful objects without the two keep options."""
    return {
        object_id(doc, namespace)
        for doc in docs
        if is_stateful(doc) and not is_kept(doc)
    }


def stateful_ids(directory: Path) -> set[tuple[str, str]]:
    """Return (environment, object) for the stateful objects of committed renders.

    ``directory`` holds ``<add-on>/<environment>.yaml``. An object without a namespace
    goes to the one of its add-on, so a move to another add-on is a removal: the new
    object starts empty.
    """
    found = set()
    for path in sorted(directory.glob("*/*.yaml")):
        for doc in objects(path.read_text(encoding="utf-8")):
            if is_stateful(doc):
                own = pt._dig(doc, "metadata", "namespace") or path.parent.name
                where = "" if doc["kind"] in CLUSTER_SCOPED else f"{own}/"
                name = f"{where}{pt._dig(doc, 'metadata', 'name')}"
                found.add((path.stem, f"{doc.get('kind')}/{name}"))
    return found


def removed_findings(render_dir: Path, approved: bool) -> list[pt.Finding]:
    """GR003: a stateful object of the base that the head does not render."""
    base, head = render_dir / "base", render_dir / "head"
    if not head.is_dir():
        raise pt.UsageError(f"{head} is missing: run make test-platform-versions first")
    removed = sorted(stateful_ids(base) - stateful_ids(head))
    if approved:
        for env, name in removed:
            print(f"approved removal: {name} ({env})")
        return []
    hint = (
        "is stateful and no longer rendered; a maintainer reviews the removal and adds "
        "the label approved-config-change, then re-run this job"
    )
    return [
        pt.Finding("GR003", "render", env, f"{name} {hint}") for env, name in removed
    ]


# ------------------------------------------------------------------ GR004 Trivy


def write_scan_input(renders: Renders, out: Path) -> None:
    """Write the renders without the CRDs, which hold no workload and are large."""
    shutil.rmtree(out, ignore_errors=True)
    for (name, env), docs in renders.items():
        kept = [doc for doc in docs if doc.get("kind") != CRD]
        target = out / env / f"{name}.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump_all(kept), encoding="utf-8")


def scan(trivy: str, directory: Path, runner: pt.Runner) -> Needs:
    """Return the CRITICAL check ids of Trivy by add-on, check and environment.

    It uses the checks in the pinned binary, so a run needs no network and a new
    check arrives only with a new version.
    """
    argv = [trivy, "config", "--quiet", "--format", "json", "--severity", "CRITICAL"]
    argv += ["--skip-check-update", "--skip-version-check", "--disable-telemetry"]
    # Empty files of our own: Trivy would else read `.trivyignore` and `trivy.yaml`
    # of the repository, and a pull request could switch a check off there.
    for flag in ("ignorefile", "config"):
        empty = directory.parent / f"trivy-{flag}.yaml"
        empty.write_text("", encoding="utf-8")
        argv += [f"--{flag}", str(empty)]
    argv.append(str(directory))
    result = pt._call(runner, argv, timeout=SCAN_TIMEOUT_SECONDS)
    found: Needs = {}
    scanned = set()
    for item in _list(json.loads(result.stdout).get("Results")):
        path = Path(str(item.get("Target")))
        scanned.add(str(item.get("Target")))
        for failure in _list(item.get("Misconfigurations")):
            key = (path.stem, str(failure.get("ID")))
            found.setdefault(key, {})[path.parent.name] = {""}
    files = [path for path in directory.glob("*/*.yaml") if path.stat().st_size]
    missing = {path.relative_to(directory).as_posix() for path in files} - scanned
    if missing:
        raise pt.ToolError(f"trivy skipped {', '.join(sorted(missing))}")
    return found


# ---------------------------------------------------------------- GR005 reasons


@dataclass(frozen=True)
class Entry:
    """One recorded reason for one add-on."""

    section: str
    addon: str
    what: str
    allow: frozenset[str]
    env: str | None

    def covers(self, section: str, addon: str, what: str) -> bool:
        """Whether the entry is about this object or check."""
        glob = section in WITH_PATTERNS and fnmatchcase(what, self.what)
        return (self.section, self.addon) == (section, addon) and (
            glob or what == self.what
        )


class Reasons:
    """The recorded reasons, and which of them something needed."""

    def __init__(self, data: Any) -> None:
        self.findings: list[pt.Finding] = []
        self._entries: list[Entry] = []
        # The environments in which something needed the entry.
        self._used: dict[int, set[str]] = {}
        valid = isinstance(data, dict) and set(data) == set(SECTIONS)
        if not valid:
            self._bad("", f"needs exactly the sections {', '.join(SECTIONS)}")
            return
        for section in SECTIONS:
            for index, entry in enumerate(_list(data[section])):
                self._add(section, f"{section}[{index}]", entry)

    def _bad(self, path: str, message: str) -> None:
        self.findings.append(pt.Finding("GR005", REASONS_FILE, path, message))

    def _add(self, section: str, path: str, entry: Any) -> None:
        keys = {"addon", "reason", "scan" if section == "scan" else "object"}
        keys |= {"allow"} if section in WITH_RISKS else set()
        if not isinstance(entry, dict) or set(entry) - {"env"} != keys:
            self._bad(path, f"needs exactly the keys {', '.join(sorted(keys))}")
            return
        env = entry.get("env")
        if "env" in entry and env not in ENVIRONMENTS:
            self._bad(path, f"env is one of {', '.join(ENVIRONMENTS)}, or not there")
        if len(str(entry["reason"]).strip()) < MIN_REASON:
            self._bad(path, "the reason is empty or too short to review")
        allow = frozenset(map(str, _list(entry.get("allow"))))
        what = str(entry.get("object", entry.get("scan")))
        for name in _list(entry["addon"]) or [entry["addon"]]:
            self._entries.append(Entry(section, str(name), what, allow, env))

    def missing(
        self, section: str, addon: str, what: str, needs: Mapping[str, set[str]]
    ) -> dict[str, list[str]]:
        """Return each risk without a reason, and in which environments.

        ``needs`` has the risks by environment; ``{""}`` is a plain yes or no.
        """
        left = {(env, risk) for env, need in needs.items() for risk in need}
        for index, entry in enumerate(self._entries):
            if entry.covers(section, addon, what):
                left -= self._explained(index, entry, needs)
        found: dict[str, list[str]] = {}
        for env, risk in sorted(left, reverse=True):
            found.setdefault(risk, []).append(env)
        return dict(sorted(found.items()))

    def _explained(
        self, index: int, entry: Entry, needs: Mapping[str, set[str]]
    ) -> set[tuple[str, str]]:
        """Return what one entry covers, and note where something needed all of it."""
        allow = entry.allow or {""}
        envs = [env for env in needs if entry.env in (None, env)]
        covered = {(env, risk) for env in envs for risk in needs[env] & allow}
        if allow == {risk for _, risk in covered}:
            self._used.setdefault(index, set()).update(env for env, _ in covered)
        return covered

    def stale(self) -> Iterator[pt.Finding]:
        """Yield the reasons that nothing needs, or that allow more than needed."""
        for index, entry in enumerate(self._entries):
            used = self._used.get(index, set())
            if not used:
                message = "nothing needs this reason, or all of it"
            elif used == {"test"} and entry.env is None:
                message = "only test needs this reason: add `env: test`"
            else:
                continue
            message = f"{entry.addon} {entry.what}: {message}"
            yield pt.Finding("GR005", REASONS_FILE, entry.section, message)


def _finding(rule: str, addon: str, path: str, message: str) -> pt.Finding:
    return pt.Finding(rule, f"{pt.ADDONS_DIR}/{addon}", path, message)


def _unexplained(
    needs: Needs, section: str, reasons: Reasons
) -> Iterator[tuple[str, str, str, str]]:
    """Yield the add-on, the object, the risk and where, for each without a reason."""
    for (name, what), by_env in sorted(needs.items()):
        for risk, envs in reasons.missing(section, name, what, by_env).items():
            yield name, what, risk, f"without a recorded reason ({', '.join(envs)})"


def workload_needs(renders: Renders) -> Needs:
    """Return what each workload lacks; prod alone has more than one node."""
    needs: Needs = {}
    for (name, env), docs in renders.items():
        for doc, risks in pwr.workload_risks(docs, name, many=env == "prod"):
            by_env = needs.setdefault((name, object_id(doc, name)), {})
            by_env.setdefault(env, set()).update(risks)
    return needs


def workload_findings(renders: Renders, reasons: Reasons) -> Iterator[pt.Finding]:
    """GR006 and GR007."""
    for (name, env), docs in sorted(renders.items()):
        has = any(pw.read(doc) for doc in docs)
        if has == bool({name, f"{name}/{env}"} & NO_WORKLOADS):
            message = (
                f"renders a workload in {env}: take it out of NO_WORKLOADS"
                if has
                else f"renders no workload in {env}, so nothing here was checked"
            )
            yield _finding("GR006", name, "workloads", message)
    for name, what, risk, text in _unexplained(
        workload_needs(renders), "workloads", reasons
    ):
        rule = "GR007" if risk in pwr.DISRUPTION else "GR006"
        yield _finding(rule, name, "workloads", f"{what}: {risk} {text}")


def rbac_findings(renders: Renders, reasons: Reasons) -> Iterator[pt.Finding]:
    """GR001."""
    needs: Needs = {}
    for (name, env), docs in renders.items():
        for what, risks in rbac_risks(docs, name).items():
            needs.setdefault((name, what), {})[env] = risks
    for name, what, risk, text in _unexplained(needs, "rbac", reasons):
        yield _finding("GR001", name, "rbac", f"{what}: {risk} {text}")


def reason_findings(
    renders: Renders, scanned: Needs, reasons: Reasons
) -> list[pt.Finding]:
    """Every rule but GR003 on the enabled renders."""
    found = [*rbac_findings(renders, reasons), *workload_findings(renders, reasons)]
    loose: Needs = {}
    for (name, env), docs in renders.items():
        for what in unkept(docs, name):
            loose.setdefault((name, what), {})[env] = {""}
    for name, what, _, _ in _unexplained(loose, "stateful", reasons):
        message = f"{what}: stateful without Prune=false,Delete=false"
        found.append(_finding("GR002", name, SYNC_OPTIONS, message))
    for name, check, _, text in _unexplained(scanned, "scan", reasons):
        found.append(_finding("GR004", name, "trivy", f"CRITICAL {check} {text}"))
    return [*found, *reasons.findings, *reasons.stale()]


# -------------------------------------------------------------------------- CLI


def render_all(root: Path, helm: str, runner: pt.Runner) -> Renders:
    """Render every add-on for test and prod with ``enabled=true``."""
    keys = [(name, env) for name in pt._addon_dirs(root) for env in ENVIRONMENTS]

    def render(key: tuple[str, str]) -> str:
        return pt.render_enabled_addon(root, *key, helm, runner)

    with ThreadPoolExecutor(max_workers=4) as pool:
        texts: Iterable[str] = list(pool.map(render, keys))
    return {key: objects(text) for key, text in zip(keys, texts, strict=True)}


def check(args: argparse.Namespace, runner: pt.Runner) -> list[pt.Finding]:
    """Run every gate and return the findings."""
    root, tools = Path(args.root), Path(args.tools)
    for name in ("helm", "trivy"):
        if not (tools / name).is_file():
            raise pt.UsageError(f"{tools / name} is missing")
    renders = render_all(root, str(tools / "helm"), runner)
    scan_dir = Path(args.output_dir) / "scan"
    write_scan_input(renders, scan_dir)
    scanned = scan(str(tools / "trivy"), scan_dir, runner)
    data = yaml.safe_load((root / REASONS_FILE).read_text(encoding="utf-8"))
    found = reason_findings(renders, scanned, Reasons(data))
    return found + removed_findings(Path(args.render_dir), args.approved == "true")


def main(argv: Sequence[str] | None = None, *, runner: pt.Runner = pt._run) -> int:
    """Run the CLI: 0 without findings, 1 with findings, 2 or 3 on an error."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("check",))
    parser.add_argument("--root", default=".")
    parser.add_argument("--tools", default=".artifacts/platform-versions/tools/bin")
    parser.add_argument("--render-dir", default=".artifacts/platform-versions/render")
    parser.add_argument("--output-dir", default=".artifacts/platform-guardrails")
    parser.add_argument("--approved", default="false")
    args = parser.parse_args(argv)
    try:
        findings = check(args, runner)
    except pt.UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except pt.ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    for item in findings:
        print(item.render(), file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
