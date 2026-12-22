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
tpt = importlib.import_module("platform_tenancy")
ADDON = "platform/addons/admission-policies"
# Reviewed older k6 images: image -> the library chart version that still runs it. When
# a new library brings a new digest, keep the old image behind it in `images.services`
# and name it here. Drop both when no service uses that library any more.
OLDER_K6: dict[str, str] = {}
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
            self.verdicts[key(pa.opaque(namespace))] = pa.ROUTE_POLICY
            for policy, item in pa._tenancy_probes(namespace):
                self.verdicts[key(item)] = policy
        changed = pa.role("networking.k8s.io", "networkpolicies", "update")
        self.verdicts[key(changed)] = pa.RBAC_POLICY
        self.verdicts[key(pa.opaque("holding-page"))] = pa.ROUTE_POLICY
        for policy, item in pa._tenancy_probes("holding-page"):
            self.verdicts[key(item)] = policy
        self.namespaces = ["website", "website-test"]
        self.live: dict[str, list[Any]] = {
            name: [] for name in (*self.namespaces, "holding-page")
        }
        # Live pods; a list has no kind in its items.
        self.pods: dict[str, list[Any]] = {}
        self.inactive_for = 0
        self.full_quota = ""
        self.existing: set[str] = set()
        self.broken = ""
        self.calls: list[str] = []
        self.now = 0.0

    def runner(self, argv: list[str], **kwargs: Any) -> Any:
        joined = " ".join(argv)
        self.calls.append(joined)
        code, out, err = 0, "", ""
        if self.broken and self.broken in joined:
            code, err = 1, "Unable to connect to the server"
        elif "create namespace" in joined:
            self.namespaces.append(argv[-1])
        elif "delete namespace" in joined:
            self.namespaces.remove(argv[-1])
        elif "get namespaces" in joined:
            # The holding page has no tier label.
            names = [
                n for n in self.namespaces if "-l" not in argv or n != "holding-page"
            ]
            items = [{"metadata": {"name": name}} for name in names]
            out = json.dumps({"items": items})
        elif "get validatingadmissionpolicies" in joined:
            names = self.route_namespaces["namespaces"]
            selector = {"matchExpressions": [{"values": names}]}
            constraints = {"namespaceSelector": selector}
            out = json.dumps({"spec": {"matchConstraints": constraints}})
        elif "get secrets" in joined:
            assert "-o" not in argv
            out = self.secrets.get(argv[argv.index("--namespace") + 1], "")
        elif "get pods" in joined:
            space = argv[argv.index("--namespace") + 1]
            out = json.dumps({"items": self.pods.get(space, [])})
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
        if not policy and item["metadata"]["name"] in self.existing:
            return 1, "Error from server (AlreadyExists): it already exists"
        if not policy and item["metadata"].get("namespace") == self.full_quota:
            return 1, "Error from server (Forbidden): exceeded quota: tenancy"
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
    policies = {pa.RBAC_POLICY, pa.IPS_POLICY, pa.ROUTE_POLICY}
    policies |= {pa.HOLDING_RBAC_POLICY, pa.HOLDING_IPS_POLICY}
    policies |= {pa.IMAGE_POLICY, pa.HOLDING_IMAGE_POLICY}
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


def test_the_admitted_foreign_bindings_are_the_reviewed_ones() -> None:
    admitted = set()
    for case in pa.cases():
        item = case.object
        if case.policy or item["kind"] != "RoleBinding":
            continue
        namespace = item["metadata"]["namespace"]
        foreign = [s for s in item["subjects"] if s["namespace"] != namespace]
        if foreign and namespace != pa.OTHER_NAMESPACE:
            role = f"{item['roleRef']['kind']}/{item['roleRef']['name']}"
            account = f"{foreign[0]['namespace']}/{foreign[0]['name']}"
            admitted.add((item["metadata"]["name"], role, account))
    values = load(ROOT, f"{ADDON}/values.yaml")["platformBindings"]
    assert admitted == {(b["name"], b["role"], b["account"]) for b in values}


def test_the_e2e_lends_the_holding_page_a_namespace_only_when_it_has_none(
    capsys: Any,
) -> None:
    cluster = Cluster()
    assert cluster.main("e2e") == 0
    assert cluster.namespaces == ["website", "website-test"]
    assert "checked 0 objects in holding-page" in capsys.readouterr().out
    cluster = Cluster()
    cluster.namespaces.append("holding-page")
    assert cluster.main("e2e") == 0
    assert "holding-page" in cluster.namespaces
    assert not [call for call in cluster.calls if "te namespace" in call]


def test_the_lent_namespace_is_removed_after_a_failure(capsys: Any) -> None:
    cluster = Cluster()
    name = "holding page: RoleBinding for everyone"
    case = next(item for item in pa.cases() if item.name == name)
    cluster.verdicts[key(case.object)] = ""
    assert cluster.main("e2e") == 1
    want = f"error: {name}: expected a refusal by vilna-holding-page-rbac"
    assert want in capsys.readouterr().err
    assert cluster.namespaces == ["website", "website-test"]


def test_the_review_covers_the_holding_page(capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.namespaces.append("holding-page")
    bad = pa.binding("ClusterRole/admin", where=f"holding-page/{pa.PROBE}")
    cluster.live["holding-page"] = [bad]
    assert cluster.main("review") == 1
    err = capsys.readouterr().err
    assert "violation: holding-page/RoleBinding/admission-probe: " in err
    assert pa.HOLDING_RBAC_POLICY in err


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


def test_an_object_that_exists_already_passed_the_policies(capsys: Any) -> None:
    cluster = Cluster()
    cluster.existing = {"edge-traefik"}
    assert cluster.main("e2e") == 0
    assert "RoleBinding of Traefik for test admitted" in capsys.readouterr().out


def test_an_existing_object_does_not_count_as_a_refusal(capsys: Any) -> None:
    case = next(
        c for c in pa.cases() if c.name == "RoleBinding of Traefik with no subject"
    )
    cluster = Cluster()
    cluster.existing = {"edge-traefik"}
    cluster.verdicts[key(case.object)] = ""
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
    want = {"local": "Deny", "test": "Audit", "prod": "Audit"}
    base = load(ROOT, f"{ADDON}/values.yaml")
    for env in pt.ENVIRONMENTS:
        values = pt._merge(base, load(ROOT, f"{ADDON}/values-{env}.yaml"))
        assert (values["mode"], values["images"]["mode"]) == (want[env], want[env])


def test_the_listed_images_are_the_ones_that_run_there() -> None:
    """A new digest of a chart must reach the policy in the same change."""
    images = load(ROOT, f"{ADDON}/values.yaml")["images"]
    k6 = load(ROOT, "charts/vilna-service/values.yaml")["syntheticLoad"]["image"]
    assert images["services"] == [f"{k6['repository']}@{k6['digest']}", *OLDER_K6]
    page = load(ROOT, "platform/addons/holding-page/values.yaml")["image"]
    pin = f"{page['repository']}:{page['tag']}@{page['digest']}"
    assert images["holdingPage"] == [pin]
    assert (pa.LOAD_IMAGE, pa.HOLDING_IMAGE) == (images["services"][0], pin)


def test_only_the_disposable_clusters_admit_the_images_of_the_e2e() -> None:
    """Traefik stands in for the website in the canary phase, alpine is the probe."""
    listed = load(ROOT, f"{ADDON}/values.yaml")["images"]["services"]
    pins = load(ROOT, "platform/versions.yaml")["addons"]["edge"]["images"]
    stand_in = f"docker.io/library/traefik@{pins[0]['digest']}"
    local = load(ROOT, f"{ADDON}/values-local.yaml")["images"]
    assert local["services"] == [*listed, tpt._probe_image(ROOT), stand_in]
    assert "holdingPage" not in local
    # The live clusters may change the mode of the images and nothing else.
    for env in ("test", "prod"):
        assert not {*load(ROOT, f"{ADDON}/values-{env}.yaml").get("images", {})} - {
            "mode"
        }
    assert not [item for item in listed if "traefik" in item or "alpine" in item]


@pytest.mark.parametrize("mode", ["Audit", "Deny"])
def test_the_review_tries_the_images_of_every_live_pod_again(
    mode: str, capsys: Any
) -> None:
    cluster = Cluster(mode)
    good = pa.pod(pa.OWN_IMAGE, namespace="website")
    bad = pa.pod(pa.OWN_IMAGE, namespace="website", init=[pa.FOREIGN_IMAGE])
    bad["metadata"]["name"] = "bad"
    bad["spec"]["ephemeralContainers"] = [{"name": "debug", "image": "alpine"}]
    bad["spec"]["volumes"] = [
        {"name": "tmp", "emptyDir": {}},
        {"name": "data", "image": {"reference": "quay.io/data"}},
    ]
    for item in (good, bad):
        del item["kind"]
    cluster.pods["website"] = [good, bad]
    again = pa.pod(*sorted([pa.OWN_IMAGE, pa.FOREIGN_IMAGE, "alpine", "quay.io/data"]))
    again["metadata"]["namespace"] = "website"
    del again["spec"]["priorityClassName"]
    cluster.verdicts[key(again)] = pa.IMAGE_POLICY
    assert cluster.main("review") == 1
    captured = capsys.readouterr()
    assert captured.err.count("violation: ") == 1
    assert "violation: website/Pod/bad: " in captured.err
    assert "checked 2 pods in website\n" in captured.out


def test_a_full_quota_is_no_objection_of_a_policy(capsys: Any) -> None:
    cluster = Cluster()
    live = pa.pod(pa.OWN_IMAGE, namespace="website")
    cluster.pods["website"] = [live]
    cluster.full_quota = "website"
    assert cluster.main("review") == 0
    out = capsys.readouterr().out
    assert "admission: the quota of website is full; no policy objects\n" in out
    assert "checked 1 pods in website\n" in out


def test_the_probe_pod_passes_pod_security_and_the_quota() -> None:
    spec = pa.pod("a", "b", init=["c"])["spec"]
    assert spec["priorityClassName"] == tpt.TEST_PRIORITY
    assert "priorityClassName" not in pa.pod("a", namespace="website")["spec"]
    for item in (*spec["containers"], *spec["initContainers"]):
        assert item["securityContext"]["capabilities"] == {"drop": ["ALL"]}
        assert item["resources"]["requests"]
    names = [item["name"] for item in (*spec["containers"], *spec["initContainers"])]
    assert len(set(names)) == 3
