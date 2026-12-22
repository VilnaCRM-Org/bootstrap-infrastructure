"""Cases and live review of scripts/platform_admission.py (S6.5)."""

from __future__ import annotations

import importlib
import json
import re
import subprocess  # nosec B404
from typing import Any

import pytest
from test_platform_tree_support import ROOT, load, pt

pa = importlib.import_module("platform_admission")
ADDON = "platform/addons/admission-policies"
TEXT = (ROOT / ADDON / "templates/tenancy-rbac.yaml").read_text(encoding="utf-8")
WARNING = (
    "Warning: Validation failed for ValidatingAdmissionPolicy '{0}' with binding "
    "'{0}': a reason"
)
DENIAL = (
    'Error from server (Forbidden): error when creating "STDIN": {1} is forbidden: '
    "ValidatingAdmissionPolicy '{0}' with binding '{0}' denied request: a reason"
)


def key(item: Any) -> str:
    return json.dumps(item, sort_keys=True)


class Cluster:
    """A fake kubectl with both policies; ``mode`` is what their bindings do."""

    def __init__(self, mode: str = "Deny") -> None:
        self.mode = mode
        self.verdicts = {key(case.object): case.policy for case in pa.cases()}
        self.route_namespaces = load(ROOT, f"{ADDON}/values.yaml")["routeSecrets"]
        self.secrets: dict[str, str] = {}
        for namespace in ("website", "website-test"):
            self.verdicts[key(pa.secret(namespace))] = pa.SECRETS_POLICY
            admin = pa.binding("ClusterRole/admin", where=f"{namespace}/{pa.PROBE}")
            address = pa.service("198.51.100.7", namespace=namespace)
            self.verdicts[key(admin)] = pa.RBAC_POLICY
            self.verdicts[key(address)] = pa.IPS_POLICY
        changed = pa.role("networking.k8s.io", "networkpolicies", "update")
        self.verdicts[key(changed)] = pa.RBAC_POLICY
        self.namespaces = ["website", "website-test"]
        self.live: dict[str, list[Any]] = {"website": [], "website-test": []}
        self.inactive_for = 0
        self.broken = ""
        self.calls: list[str] = []
        self.now = 0.0

    def runner(self, argv: list[str], **kwargs: Any) -> Any:
        joined = " ".join(argv)
        self.calls.append(joined)
        code, out, err = 0, "", ""
        if self.broken and self.broken in joined:
            code, err = 1, "Unable to connect to the server"
        elif "get namespaces" in joined:
            items = [{"metadata": {"name": name}} for name in self.namespaces]
            out = json.dumps({"items": items})
        elif "get validatingadmissionpolicies" in joined:
            names = self.route_namespaces["namespaces"]
            selector = {"matchExpressions": [{"values": names}]}
            constraints = {"namespaceSelector": selector}
            out = json.dumps({"spec": {"matchConstraints": constraints}})
        elif "get secrets" in joined:
            assert "-o" not in argv
            out = self.secrets.get(argv[argv.index("--namespace") + 1], "")
        elif " get " in joined:
            out = json.dumps({"items": self.live[argv[argv.index("--namespace") + 1]]})
        elif "--dry-run=server" in joined:
            code, err = self.judge(json.loads(kwargs["input_text"]))
        return subprocess.CompletedProcess(argv, code, out, err)

    def judge(self, item: Any) -> tuple[int, str]:
        policy = self.verdicts.get(key(item), "")
        if self.inactive_for:
            self.inactive_for -= 1
            policy = ""
        if not policy:
            return 0, ""
        if self.mode == "Audit":
            return 0, WARNING.format(policy)
        return 1, DENIAL.format(policy, item["kind"])

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def main(self, command: str) -> int:
        deps = pa.Deps(self.runner, self.sleep, lambda: self.now)
        argv = [command, "--kubectl", "kc", "--kubeconfig", "cfg", "--timeout", "10"]
        return int(pa.main(argv, deps))


def test_the_e2e_tries_every_case_and_reviews_the_live_objects(capsys: Any) -> None:
    cluster = Cluster()
    cluster.inactive_for = 3
    cluster.live["website"] = [pa.binding("Role/x", where="website/y")]
    assert cluster.main("e2e") == 0
    out = capsys.readouterr().out
    for case in pa.cases():
        verdict = "refused" if case.policy else "admitted"
        assert f"admission: {case.name} {verdict}\n" in out
    assert "update of a Role to a forbidden rule refused" in out
    assert "checked 1 objects in website\n" in out
    assert out.endswith("admission: no object breaks a policy\n")
    assert cluster.now > 0
    assert any("delete role admission-probe" in call for call in cluster.calls)


def test_case_names_and_objects_are_unique_and_cover_both_verdicts() -> None:
    cases = pa.cases()
    assert len({case.name for case in cases}) == len(cases)
    assert len({key(case.object) for case in cases}) == len(cases)
    policies = {pa.RBAC_POLICY, pa.IPS_POLICY, pa.SECRETS_POLICY}
    assert {case.policy for case in cases} == {"", *policies}


def test_the_rollouts_cases_equal_the_reviewed_binding() -> None:
    reviewed = {
        (item["kind"], item["metadata"]["name"]): item
        for item in load(ROOT, "platform/rbac/argo-rollouts.yaml")["test"]
    }
    want = reviewed["RoleBinding", "argo-rollouts-workloads"]
    cases = {case.name: case.object for case in pa.cases()}
    got = cases["RoleBinding of Argo Rollouts"]
    assert {key: got[key] for key in want} == want


def test_the_cases_name_what_the_policy_text_names() -> None:
    kinds = re.search(r"\^\(([a-z|]+)\)", TEXT)
    verbs = re.search(r"v in \[(.*?)\]", TEXT, re.DOTALL)
    assert kinds and kinds[1].split("|") == [name for _group, name in pa.PROTECTED]
    assert verbs and re.findall(r"'([a-z*]+)'", verbs[1]) == list(pa.WRITE_VERBS)


@pytest.mark.parametrize(
    "name", ["Role on every resource", "Service", "RoleBinding to view"]
)
def test_a_wrong_verdict_fails_the_e2e(name: str, capsys: Any) -> None:
    cluster = Cluster()
    case = next(item for item in pa.cases() if item.name == name)
    wrong = "" if case.policy else pa.RBAC_POLICY
    cluster.verdicts[key(case.object)] = wrong
    assert cluster.main("e2e") == 1
    assert f"error: {name}: expected" in capsys.readouterr().err


def test_a_refusal_by_another_policy_or_another_reason_does_not_count(
    capsys: Any,
) -> None:
    case = next(item for item in pa.cases() if item.policy == pa.RBAC_POLICY)
    cluster = Cluster()
    cluster.verdicts[key(case.object)] = pa.IPS_POLICY
    assert cluster.main("e2e") == 1
    assert "expected a refusal by vilna-tenancy-rbac" in capsys.readouterr().err


def test_a_policy_that_never_becomes_active_fails(capsys: Any) -> None:
    cluster = Cluster()
    cluster.inactive_for = 1000
    assert cluster.main("e2e") == 1
    assert "vilna-tenancy-rbac is not active" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["Audit", "Deny"])
def test_the_review_reports_live_objects_that_break_a_policy(
    mode: str, capsys: Any
) -> None:
    cluster = Cluster(mode)
    bad = pa.binding("ClusterRole/admin", where=f"website/{pa.PROBE}")
    cluster.live["website"] = [pa.binding("Role/x", where="website/y"), bad]
    assert cluster.main("review") == 1
    err = capsys.readouterr().err
    assert err.count("violation: ") == 1
    assert "violation: website/RoleBinding/admission-probe: " in err
    assert pa.RBAC_POLICY in err


def test_the_review_reports_secrets_in_route_namespaces_by_name(capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.secrets = {"website": "one   Opaque   1   5m\n\ntwo   Opaque   1   5m\n"}
    assert cluster.main("review") == 1
    captured = capsys.readouterr()
    found = [line for line in captured.err.splitlines() if "violation" in line]
    assert [line.split(": ")[1] for line in found] == [
        "website/one",
        "website/two",
    ]
    # Names only: no output format, because each of them downloads the content, and no
    # other column of the table is passed on.
    listing = [call for call in cluster.calls if "get secrets" in call]
    assert listing == [
        f"kc --kubeconfig cfg --namespace {namespace} get secrets --no-headers"
        for namespace in ("website", "website-test")
    ]
    assert "Opaque" not in captured.err + captured.out
    # holding-page is in the list, but this cluster does not have it.
    assert "0 objects of kind Secret in website-test" in captured.out
    assert "holding-page" not in captured.out


def test_the_route_namespaces_are_the_edge_tenants_and_the_holding_page() -> None:
    wanted = {"holding-page"}
    for path in (ROOT / pt.TENANTS_DIR).glob("*.yaml"):
        tenant = load(ROOT, f"{pt.TENANTS_DIR}/{path.name}")["tenant"]
        if tenant["ingress"]["from"] == "edge":
            wanted |= {tenant["name"], f"{tenant['name']}-test"}
    values = load(ROOT, f"{ADDON}/values.yaml")["routeSecrets"]
    assert set(values["namespaces"]) == wanted
    assert values["exemptions"] == []


def test_the_review_changes_nothing(capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.live["website-test"] = [pa.service(), pa.binding("ClusterRole/view")]
    assert cluster.main("review") == 0
    writes = [call for call in cluster.calls if " get " not in call]
    assert writes and all("--dry-run=server" in call for call in writes)
    assert "checked 2 objects in website-test" in capsys.readouterr().out


def test_the_review_needs_active_policies_and_labelled_namespaces(capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.verdicts = {}
    assert cluster.main("review") == 1
    assert "is not active in namespace website" in capsys.readouterr().err
    cluster = Cluster("Audit")
    cluster.namespaces = []
    assert cluster.main("review") == 1
    assert "no namespace has the label" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["create --dry-run", "get namespaces"])
def test_an_unreachable_cluster_is_a_tool_error(command: str, capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.broken = command
    assert cluster.main("review") == 3
    assert "Unable to connect" in capsys.readouterr().err


def test_no_live_environment_denies_yet() -> None:
    modes = {
        env: load(ROOT, f"{ADDON}/values-{env}.yaml")["mode"] for env in pt.ENVIRONMENTS
    }
    assert modes == {"local": "Deny", "test": "Audit", "prod": "Audit"}
