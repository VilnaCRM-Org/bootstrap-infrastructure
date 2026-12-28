"""Cases and live review of scripts/platform_admission.py (S6.5)."""

from __future__ import annotations

import importlib
import json
import re
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, load, pt

pe = importlib.import_module("platform_edge")

pa = importlib.import_module("platform_admission")
tpt = importlib.import_module("platform_tenancy")
ce = importlib.import_module("platform_canary_e2e")
pg = importlib.import_module("platform_guardrails")
HELM = shutil.which("helm")
ADDON = "platform/addons/admission-policies"
# Reviewed older k6 images: image -> the library chart version that still runs it. When
# a new library brings a new digest, keep the old image behind it in `images.load`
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
        # The Job controller may send what is refused when somebody else sends it.
        self.of_jobs = {
            key(case.object)
            for case in pa.cases()
            if case.user == pa.JOB_CONTROLLER and not case.policy
        }
        # Only Argo CD is refused with these; the same object of another account passes.
        self.of_argocd = {
            key(case.object) for case in pa.cases() if case.policy == pa.DATA_POLICY
        }
        self.verdicts |= dict.fromkeys(self.of_argocd, pa.DATA_POLICY)
        # A service namespace has the tier label; the holding page and others do not.
        self.tiers = {"website", "website-test"}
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
        for namespace in ("default", "argocd", "service"):
            policy, item = pa._platform_probe(namespace)
            self.verdicts[key(item)] = policy
        probe = {"image": f"example.invalid/{pa.PROBE}{pa.DIGEST}"}
        self.verdicts[key(pa.load_job(container=probe))] = pa.JOB_POLICY
        # Namespaces where Argo Rollouts has no Role.
        self.without_role = {"website"}
        self.relabel = pa.IMAGE_POLICY
        self.debug = pa.IMAGE_POLICY
        self.keeps = True
        self.namespaces = ["website", "website-test"]
        self.ending: set[str] = set()
        self.left_out = ["holding-page", "kube-system"]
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
        elif "label namespace" in joined:
            assert argv[-1] == pa.SERVICE_LABEL
            self.tiers.add(argv[-2])
        elif "delete namespace" in joined:
            self.namespaces.remove(argv[-1])
            self.tiers.discard(argv[-1])
        elif " get " in joined:
            out = self.get(argv, joined)
        elif "--raw" in argv:
            code, err = self.debug_container(argv, json.loads(kwargs["input_text"]))
        elif "--dry-run=server" in joined:
            code, err = self.dry_run(argv, kwargs["input_text"])
        return subprocess.CompletedProcess(argv, code, out, err)

    def get(self, argv: list[str], joined: str) -> str:
        if "get namespaces" in joined:
            names = [n for n in self.namespaces if "-l" not in argv or n in self.tiers]
            stamp = {"deletionTimestamp": "2026-12-24T20:05:00Z"}
            items = [
                {"metadata": {"name": n, **(stamp if n in self.ending else {})}}
                for n in names
            ]
            return json.dumps({"items": items})
        if "get validatingadmissionpolicies" in joined:
            key, names = (
                "kubernetes.io/metadata.name",
                self.route_namespaces["namespaces"],
            )
            expressions = [{"key": key, "operator": "In", "values": names}]
            if pa.PLATFORM_IMAGE_POLICY in argv:
                expressions = [
                    {
                        "key": "vilna.io/tier",
                        "operator": "NotIn",
                        "values": ["service"],
                    },
                    {"key": key, "operator": "NotIn", "values": self.left_out},
                ]
            selector = {"matchExpressions": expressions}
            constraints = {"namespaceSelector": selector}
            return json.dumps({"spec": {"matchConstraints": constraints}})
        space = argv[argv.index("--namespace") + 1]
        if "get secrets" in joined:
            assert "-o" not in argv
            return self.secrets.get(space, "")
        if "get pod " in joined:
            live = {**pa.pod(pa.OWN_IMAGE), "status": {"phase": "Pending"}}
            return json.dumps(live)
        items = self.pods.get(space, []) if "get pods" in joined else self.live[space]
        return json.dumps({"items": items})

    def debug_container(self, argv: list[str], item: Any) -> tuple[int, str]:
        path = "/api/v1/namespaces/website-test/pods/admission-probe"
        assert f"{path}/ephemeralcontainers?dryRun=All" in argv
        (container,) = item["spec"]["ephemeralContainers"]
        assert "resources" not in container  # The API server refuses them there.
        foreign = container["image"] != pa.OWN_IMAGE
        return self.answer(self.debug if foreign else "", "Pod")

    def dry_run(self, argv: list[str], text: str | None) -> tuple[int, str]:
        if pa.KEPT_NAMESPACE in argv:
            annotated = " ".join(self.calls)
            free = not self.keeps or pa.APPROVED in annotated
            return self.answer("" if free else pa.STATEFUL_POLICY, "Namespace")
        if text is None:
            bad = f"{tpt.LOAD_LABEL}=true" in argv
            return self.answer(self.relabel if bad else "", "Pod")
        user = argv[argv.index("--as") + 1] if "--as" in argv else ""
        return self.judge(json.loads(text), user)

    def judge(self, item: Any, user: str) -> tuple[int, str]:
        policy = self.verdicts.get(key(item), "")
        if user == pa.JOB_CONTROLLER and key(item) in self.of_jobs:
            policy = ""
        if user != pa.ARGOCD and key(item) in self.of_argocd:
            policy = ""
        controllers = (pa.JOB_CONTROLLER, pa.CRON_CONTROLLER)
        assert user in ("", pa.ROLLOUTS_USER, pa.ARGOCD, *controllers)
        if (
            user == pa.ROLLOUTS_USER
            and item["metadata"]["namespace"] in self.without_role
        ):
            return 1, (
                f'Error from server (Forbidden): jobs is forbidden: User "{user}" '
                'cannot create resource "jobs" in API group "batch"'
            )
        if self.inactive_for:
            self.inactive_for -= 1
            policy = ""
        if not policy and item["metadata"]["name"] in self.existing:
            return 1, "Error from server (AlreadyExists): it already exists"
        if not policy and item["metadata"].get("namespace") == self.full_quota:
            return 1, "Error from server (Forbidden): exceeded quota: tenancy"
        return self.answer(policy, item["kind"])

    def answer(self, policy: str, kind: str) -> tuple[int, str]:
        if not policy:
            return 0, ""
        if self.mode == "Audit":
            return 0, WARNING.format(policy)
        return 1, DENIAL.format(policy, kind)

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
    assert "another label on a running Pod admitted" in out
    assert "the label of the load on a running Pod refused" in out
    assert "Argo Rollouts may create no Job in website\n" in out
    assert "checked 1 objects in website\n" in out
    assert out.endswith("admission: no object breaks a policy\n")
    assert cluster.now > 0
    assert any("delete role admission-probe" in call for call in cluster.calls)
    assert any("delete pod admission-probe" in call for call in cluster.calls)


def test_case_names_and_objects_are_unique_and_cover_both_verdicts() -> None:
    cases = pa.cases()
    assert len({case.name for case in cases}) == len(cases)
    assert len({(key(case.object), case.user) for case in cases}) == len(cases)
    policies = {pa.RBAC_POLICY, pa.IPS_POLICY, pa.ROUTE_POLICY}
    policies |= {pa.HOLDING_RBAC_POLICY, pa.HOLDING_IPS_POLICY}
    policies |= {pa.IMAGE_POLICY, pa.HOLDING_IMAGE_POLICY, pa.JOB_POLICY}
    policies |= {pa.POD_POLICY, pa.HOLDING_POD_POLICY, pa.DATA_POLICY}
    policies |= {pa.PLATFORM_IMAGE_POLICY}
    policies |= {pa.CRON_POLICY, pa.routes.ROUTE_POLICY}
    policies |= {pa.analyses.ANALYSIS_POLICY}
    policies |= {pa.POD_POLICY, pa.HOLDING_POD_POLICY, pa.DATA_POLICY}
    policies |= {pa.PLATFORM_IMAGE_POLICY}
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
    assert not [call for call in cluster.calls if "te namespace holding" in call]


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


def test_the_route_namespaces_are_the_edge_tenants_and_two_add_ons() -> None:
    wanted = {"holding-page", "release-report"}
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


def test_the_probe_pods_run_the_image_of_the_repository_of_their_service() -> None:
    """The image policy refuses another image, and then no other policy answers."""
    for path in sorted((ROOT / pt.TENANTS_DIR).glob("*.yaml")):
        tenant = load(ROOT, f"{pt.TENANTS_DIR}/{path.name}")["tenant"]
        name = tenant["name"]
        repository = f"{name}-service" if tenant.get("gateway") else name
        for namespace in (name, f"{name}-test"):
            probes = dict(pa._tenancy_probes(namespace))
            image = probes[pa.POD_POLICY]["spec"]["containers"][0]["image"]
            assert image == f"ghcr.io/vilnacrm-org/{repository}{pa.DIGEST}"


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


def test_every_environment_denies() -> None:
    base = load(ROOT, f"{ADDON}/values.yaml")
    for env in pt.ENVIRONMENTS:
        values = pt._merge(base, load(ROOT, f"{ADDON}/values-{env}.yaml"))
        assert (values["mode"], values["images"]["mode"]) == ("Deny", "Deny")


def test_the_kafka_policy_is_on_in_our_clusters_and_off_for_a_client() -> None:
    base = load(ROOT, f"{ADDON}/values.yaml")
    assert base["kafkaTenant"] == {"enabled": False, "unsealNamespace": ""}
    for env in pt.ENVIRONMENTS:
        values = pt._merge(base, load(ROOT, f"{ADDON}/values-{env}.yaml"))
        home = "kafka-test" if env == "test" else "kafka"
        assert values["kafkaTenant"] == {"enabled": True, "unsealNamespace": home}, env


def test_what_could_block_a_running_service_only_warns_in_test_and_prod() -> None:
    base = load(ROOT, f"{ADDON}/values.yaml")
    for env in pt.ENVIRONMENTS:
        values = pt._merge(base, load(ROOT, f"{ADDON}/values-{env}.yaml"))
        want = "Deny" if env == "local" else "Audit"
        assert values["hygiene"]["mode"] == want
        assert values["platformImages"]["mode"] == want
        assert values["statefulDelete"]["mode"] == want
        # Only kind needs a second namespace whose images nobody checks.
        left_out = ["local-path-storage"] if env == "local" else []
        assert values["platformImages"]["systemNamespaces"] == left_out


def test_the_only_exempt_platform_image_is_the_redis_of_argocd() -> None:
    """When the add-on leaves ECR, this fails until the exemption is gone too."""
    values = load(ROOT, f"{ADDON}/values.yaml")["platformImages"]
    pins = load(ROOT, "platform/versions.yaml")["addons"]
    refs = [
        f"{image['name']}:{image['tag']}@{image['digest']}"
        for addon in pins.values()
        for image in addon["images"]
        if ".aws" in image["name"].partition("/")[0]
    ]
    assert values["exemptions"] == refs == [pa.ARGOCD_REDIS]


def test_the_review_tries_the_settings_of_a_live_pod(capsys: Any) -> None:
    cluster = Cluster("Audit")
    live = pa._writable("website")
    spec = live["spec"]
    spec |= {"nodeName": "n", "priority": 1, "volumes": [{"name": "t"}]}
    spec["containers"][0]["volumeMounts"] = [{"name": "t", "mountPath": "/t"}]
    spec["ephemeralContainers"] = [{"name": "d", "image": pa.OWN_IMAGE}]
    cluster.pods["website"] = [live]
    assert cluster.main("review") == 1
    err = capsys.readouterr().err
    assert "violation: website/Pod/admission-probe: " in err
    assert pa.POD_POLICY in err


def test_the_review_covers_the_images_of_the_platform(capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.namespaces += ["argocd", "kube-system", "local-path-storage"]
    cluster.left_out.append("local-path-storage")
    policy, bad = pa._platform_probe("argocd")
    live = {**bad, "metadata": {"name": "redis", "namespace": "argocd"}}
    cluster.pods["argocd"] = [live]
    assert cluster.main("review") == 1
    captured = capsys.readouterr()
    assert "violation: argocd/Pod/redis: " in captured.err
    assert policy in captured.err
    # What the live policy leaves out is named, so a wrong entry there shows.
    for namespace in ("kube-system", "local-path-storage"):
        assert f"vilna-platform-images leaves out {namespace}" in captured.out
        assert f"pods in {namespace}" not in captured.out


def test_the_review_checks_a_namespace_with_the_name_of_the_tier(capsys: Any) -> None:
    """`service` in the selector is the value of a label, not a namespace."""
    cluster = Cluster("Audit")
    cluster.namespaces.append("service")
    _, bad = pa._platform_probe("service")
    cluster.pods["service"] = [bad]
    assert cluster.main("review") == 1
    assert "violation: service/Pod/" in capsys.readouterr().err


def test_the_review_skips_a_namespace_that_is_being_deleted(capsys: Any) -> None:
    """Such a namespace refuses every new pod, also the probe of the review."""
    cluster = Cluster("Audit")
    cluster.namespaces += ["argocd", "databases-test"]
    cluster.ending = {"databases-test"}
    assert cluster.main("review") == 0
    out = capsys.readouterr().out
    assert "databases-test is being deleted; not checked" in out
    assert "pods in databases-test" not in out
    assert "pods in argocd" in out


def test_the_listed_images_are_the_ones_that_run_there() -> None:
    """A new digest of a chart must reach the policy in the same change."""
    images = load(ROOT, f"{ADDON}/values.yaml")["images"]
    k6 = load(ROOT, "charts/vilna-service/values.yaml")["syntheticLoad"]["image"]
    assert images["load"] == [f"{k6['repository']}@{k6['digest']}", *OLDER_K6]
    assert images["services"] == []
    page = load(ROOT, "platform/addons/holding-page/values.yaml")["image"]
    pin = f"{page['repository']}:{page['tag']}@{page['digest']}"
    assert images["holdingPage"] == [pin]
    assert (pa.LOAD_IMAGE, pa.HOLDING_IMAGE) == (images["load"][0], pin)


def test_only_the_disposable_clusters_admit_the_images_of_the_e2e() -> None:
    """Traefik stands in for the website in the canary phase, alpine is the probe."""
    pins = load(ROOT, "platform/versions.yaml")["addons"]["edge"]["images"]
    stand_in = f"docker.io/library/traefik@{pins[0]['digest']}"
    local = load(ROOT, f"{ADDON}/values-local.yaml")["images"]
    template = pa.routes.route_job()["spec"]["template"]
    (client,) = template["spec"]["containers"]
    # The images of the load stay those of test and prod.
    assert local == {
        "mode": "Deny",
        "services": [tpt._probe_image(ROOT), stand_in],
        "routes": {"images": [client["image"]], "command": client["command"]},
    }
    # Prod may change the mode and the client of the gateway, which
    # test_route_job_policy.py pins, and nothing else. Test also admits the contract
    # test of the backend services, by digest (docs/backend-launch.md).
    images = {
        env: load(ROOT, f"{ADDON}/values-{env}.yaml")["images"]
        for env in ("test", "prod")
    }
    assert not {*images["prod"]} - {"mode", "routes"}
    assert not {*images["test"]} - {"mode", "routes", "services"}
    assert images["test"]["services"] == [
        "docker.io/schemathesis/schemathesis@sha256:"
        "ddf8b3c9e0b3ee7edfa65dad4d0c0e05c53fb5d92f99db379d40da01883474c7"
    ]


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


def test_each_rollouts_controller_is_bound_where_its_rbac_puts_it() -> None:
    bindings = {
        item["account"].split("/")[0]: item["namespaces"]
        for item in load(ROOT, f"{ADDON}/values.yaml")["platformBindings"]
        if item["name"] == "argo-rollouts-workloads"
    }
    assert set(bindings) == set(pt.ROLLOUTS_SERVICES)
    for addon, namespaces in bindings.items():
        pins = load(ROOT, f"platform/rbac/{addon}.yaml")
        found = {
            item["metadata"]["namespace"]
            for env in pt.ENVIRONMENTS
            for item in pins[env]
            if item["kind"] == "RoleBinding"
            and item["metadata"]["name"] == "argo-rollouts-workloads"
        }
        assert set(namespaces) == found, addon


def test_sealed_secrets_is_bound_where_its_rbac_puts_it() -> None:
    values = load(ROOT, f"{ADDON}/values.yaml")
    bindings = {
        item["account"]: item["namespaces"]
        for item in values["platformBindings"]
        if "namespaces" in item
        and item["name"]
        not in ("argo-rollouts-workloads", "edge-traefik", "gateway-endpointslices")
    }
    ends = ("", "-test")
    backends = {f"{name}{end}" for name in pt.SEALED_SERVICES for end in ends}
    measured = {*backends, "api-gateway", "api-gateway-test"}
    assert {name: set(item) for name, item in bindings.items()} == {
        "sealed-secrets/sealed-secrets-controller": backends,
        "observability/victoria-metrics-operator": measured,
        "observability/vmagent": measured,
        "release-report/release-report": {
            f"{name}{end}" for name in ("api-gateway", "user-service") for end in ends
        },
    }
    # Traefik reads the Secrets of the route namespaces, so none is unsealed there, and
    # it may be bound nowhere else.
    routes = values["routeSecrets"]["namespaces"]
    assert not backends & set(routes)
    traefik = [
        item["namespaces"]
        for item in values["platformBindings"]
        if item["name"] == "edge-traefik"
    ]
    assert traefik == [routes, routes]
    for env in pt.ENVIRONMENTS:
        pins = load(ROOT, "platform/rbac/sealed-secrets.yaml")[env]
        found = {item["metadata"]["namespace"] for item in pins} & backends
        end = "" if env == "prod" else "-test"
        want = {f"{name}{end}" for name in pt.SEALED_SERVICES}
        assert found == (set() if env == "local" else want), env
        chart = load(ROOT, f"platform/addons/sealed-secrets/values-{env}.yaml")
        listed = chart.get("sealed-secrets", {}).get("additionalNamespaces", [])
        assert set(listed) & backends == found, env


GATEWAY_ACCESS = "api-gateway-access"
GATEWAY_SECRETS = "api-gateway-secrets"


@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_gateway_finds_the_pods_of_its_own_environment(env: str) -> None:
    end = "" if env == "prod" else "-test"
    values = load(ROOT, f"platform/addons/{GATEWAY_ACCESS}/values-{env}.yaml")
    behind = {
        f"{path.stem}{end}"
        for path in (ROOT / "platform/tenancy/tenants").glob("*.yaml")
        if load(path.parent, path.name)["tenant"]["ingress"]["from"] == "api-gateway"
    }
    assert set(values["upstreams"]) == behind
    assert values["gatewayNamespace"] == f"api-gateway{end}"
    admitted = {
        item["account"]: item["namespaces"]
        for item in load(ROOT, f"{ADDON}/values.yaml")["platformBindings"]
        if item["name"] == "gateway-endpointslices"
    }
    assert set(admitted[f"api-gateway{end}/iam-gateway"]) == behind
    assert len(admitted) == 2


def test_the_gateway_lists_no_secret_and_has_none_beside_the_edge() -> None:
    for env in pt.ENVIRONMENTS:
        access = load(ROOT, f"platform/rbac/{GATEWAY_ACCESS}.yaml")[env]
        assert "secret" not in str(access).lower()
        pins = load(ROOT, f"platform/rbac/{GATEWAY_SECRETS}.yaml")[env]
        assert {item["metadata"]["namespace"] for item in pins} == {GATEWAY_SECRETS}
        rules = [rule for item in pins for rule in item.get("rules", [])]
        assert rules and all(rule["verbs"] == ["get"] for rule in rules)
        assert all(rule["resourceNames"] for rule in rules)
    assert GATEWAY_SECRETS not in pe.ROUTE_NAMESPACES
    values = load(ROOT, f"platform/addons/{GATEWAY_SECRETS}/values.yaml")
    assert not any(item["encrypted"] for item in values["secrets"].values())


def test_the_job_policy_names_the_account_with_the_right_to_create_jobs() -> None:
    text = (ROOT / ADDON / "templates/load-jobs.yaml").read_text(encoding="utf-8")
    addons = list(pt.ROLLOUTS_SERVICES)
    users = [f"system:serviceaccount:{addon}:{addon}" for addon in addons]
    assert set(pa.ROLLOUTS_USERS.values()) == set(users)
    assert pa.ROLLOUTS_USER == users[0]
    listed = text.split("request.userInfo.username in [")[1].split("]")[0]
    assert [item.strip(" '\n") for item in listed.split(",")] == users
    images = (ROOT / ADDON / "templates/images.yaml").read_text(encoding="utf-8")
    assert f"request.userInfo.username == '{pa.JOB_CONTROLLER}'" in images
    pins = [
        (addon, user, env, objects)
        for addon, user in zip(addons, users)
        for env, objects in load(ROOT, f"platform/rbac/{addon}.yaml").items()
    ]
    assert len(pins) == 3 * len(addons)
    for addon, user, env, objects in pins:
        names = {
            item["metadata"]["name"]
            for item in objects
            for rule in item.get("rules", [])
            if "jobs" in rule["resources"]
        }
        accounts = {
            f"system:serviceaccount:{subject['namespace']}:{subject['name']}"
            for item in objects
            if item["kind"] == "RoleBinding" and item["roleRef"]["name"] in names
            for subject in item["subjects"]
        }
        assert accounts == {user}, (addon, env)


def test_the_load_label_is_the_one_of_the_network_policies() -> None:
    helpers = (ROOT / ADDON / "templates/_helpers.tpl").read_text(encoding="utf-8")
    for path in (
        "platform/tenancy/templates/networkpolicies.yaml",
        "platform/addons/edge/templates/networkpolicy.yaml",
        "charts/vilna-service/templates/_load.tpl",
    ):
        text = (ROOT / path).read_text(encoding="utf-8")
        assert f'{tpt.LOAD_LABEL}: "true"' in text
    assert f"metadata.labels['{tpt.LOAD_LABEL}'] == 'true'" in helpers


def test_the_admitted_job_is_the_one_of_the_library_chart() -> None:
    """The suite of the consumer chart pins the render to the same Job."""
    path = "tests/charts/vilna-service-consumer/tests/synthetic_load_test.yaml"
    rendered = [
        check["equal"]["value"]
        for test in load(ROOT, path)["tests"]
        for check in test["asserts"]
        if check.get("equal", {}).get("path") == "spec.metrics[0].provider.job.spec"
    ]
    case = next(c for c in pa.cases() if c.name == "Job of the synthetic load")
    assert rendered == [case.object["spec"]]


def helm_docs(*args: str) -> list[Any]:
    argv = [str(HELM), "template", "x", *args]
    done = subprocess.run(argv, capture_output=True, text=True, check=True)  # nosec B603
    return [doc for doc in yaml.safe_load_all(done.stdout) if doc]


def chart_docs(tmp_path: Path, *args: str) -> list[Any]:
    """The library chart with the values of its synthetic load."""
    values = ROOT / "tests/charts/vilna-service-consumer/values/valid"
    chart = str(ce.cs._stage(ROOT, tmp_path))
    return helm_docs(chart, "-f", str(values / "synthetic-load.yaml"), *args)


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_the_suite_pins_the_real_render(tmp_path: Path) -> None:
    jobs = [
        metric["provider"]["job"]["spec"]
        for doc in chart_docs(tmp_path)
        if doc["kind"] == "AnalysisTemplate"
        for metric in doc["spec"]["metrics"]
        if "job" in metric["provider"]
    ]
    assert jobs == [pa.load_job()["spec"]]


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_the_admitted_cronjob_is_the_one_of_the_library_chart(tmp_path: Path) -> None:
    switch = "vilna-service.syntheticLoad.continuous=true"
    args = ("--namespace", pa.NAMESPACE, "--set", switch)
    docs = chart_docs(tmp_path, *args)
    (cron,) = (doc for doc in docs if doc["kind"] == "CronJob")
    del cron["metadata"]["labels"]
    assert cron == pa.load_cron()


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_both_policies_of_the_load_check_the_same_pod() -> None:
    chart = ROOT / ADDON
    docs = helm_docs(str(chart), "-f", str(chart / "values-test.yaml"))
    specs = {
        doc["metadata"]["name"]: doc["spec"]
        for doc in docs
        if doc["kind"] == "ValidatingAdmissionPolicy"
    }
    jobs, crons = specs[pa.JOB_POLICY], specs[pa.CRON_POLICY]
    text = json.dumps([jobs["variables"], jobs["validations"]])
    text = text.replace("object.spec.", "object.spec.jobTemplate.spec.")
    text = text.replace(str(pa.MAX_LOAD_SECONDS), str(pa.HOURLY_SECONDS))
    # The CronJob policy has two more, about the namespace and the CronJob itself.
    assert [crons["variables"], crons["validations"][2:]] == json.loads(text)
    # It judges every CronJob but one, not only those of one account or with the label.
    (excepted,) = crons["matchConditions"]
    assert excepted["name"] == "not-the-reaper-of-user-service"
    text = excepted["expression"]
    reaper = pa.reaper()
    for value in (*reaper["metadata"].values(), "user-service"):
        assert f"'{value}'" in text
    for key in ("schedule", "concurrencyPolicy"):
        assert f"object.spec.{key} == '{reaper['spec'][key]}'" in text
    assert "request.userInfo" not in text


def test_the_policy_names_the_arguments_and_variables_of_the_job() -> None:
    text = (ROOT / ADDON / "templates/load-jobs.yaml").read_text(encoding="utf-8")
    container = pa.load_job()["spec"]["template"]["spec"]["containers"][0]
    assert f"c.args == {container['args']!r}" in text
    names = {item["name"] for item in container["env"]}
    assert set(re.findall(r"'((?:LOAD|K6)_[A-Z0-9_]+)'", text)) == names


def test_the_smoke_policy_names_what_the_library_chart_renders() -> None:
    policy = (ROOT / ADDON / "templates/smoke-jobs.yaml").read_text(encoding="utf-8")
    chart = (ROOT / "charts/vilna-service/templates/_shadow.tpl").read_text()
    job = chart.split('define "vilna-service.shadowtemplate"')[1]
    args = re.search(r"args: (\[.*\])", job)
    assert args and f"c.args == {yaml.safe_load(args[1])!r}" in policy
    pattern = r"\b((?:SMOKE|K6)_[A-Z0-9_]+)\b"
    assert set(re.findall(pattern, policy)) == set(
        re.findall(r"- name: ((?:SMOKE|K6)_[A-Z0-9_]+)", job)
    )
    seconds = re.search(r"activeDeadlineSeconds: (\d+)", job)
    assert seconds and f"activeDeadlineSeconds <= {seconds[1]}" in policy
    assert "priorityClassName == 'vilna-test'" in policy
    # The Rollout of the gateway has not the name of its namespace, nor has its smoke.
    helpers = (ROOT / ADDON / "templates/_helpers.tpl").read_text(encoding="utf-8")
    named = helpers.split('define "admission-policies.isSmoke"')[1]
    workload = 'include "admission-policies.workload" .'
    assert f"{{{{ {workload} }}}} + '-smoke'" in named
    assert f"{{{{- {workload} | nindent 8 }}}} + '-smoke'" in policy


def test_the_longest_load_is_that_of_the_library_chart() -> None:
    text = (ROOT / ADDON / "templates/load-jobs.yaml").read_text(encoding="utf-8")
    schema = json.loads(
        (ROOT / "charts/vilna-service/values.schema.json").read_text(encoding="utf-8")
    )
    found = re.findall(
        r'"maxDurationMinutes": \{[^}]*"maximum": (\d+)', json.dumps(schema)
    )
    assert [int(minutes) * 60 + 60 for minutes in found] == [pa.MAX_LOAD_SECONDS]
    limits = f"{pa.HOURLY_SECONDS} {pa.MAX_LOAD_SECONDS} $cron"
    assert f"activeDeadlineSeconds <= {{{{ ternary {limits} }}}}\n" in text


def test_no_service_of_the_chart_selects_the_load_pods() -> None:
    """It selects the name of the service, and an instance that no load pod may have."""
    helpers = (ROOT / "charts/vilna-service/templates/_helpers.tpl").read_text()
    selector = helpers.split('define "vilna-service.selectorLabels"')[1].split("end -")[
        0
    ]
    names = re.findall(r"^([a-z./]+):", selector, re.MULTILINE)
    assert names == ["app.kubernetes.io/name", "app.kubernetes.io/instance"]
    policy = (ROOT / ADDON / "templates/load-jobs.yaml").read_text(encoding="utf-8")
    assert "'app.kubernetes.io/name'] == variables.script" in policy
    assert "app.kubernetes.io/instance" not in policy
    labels = pa.load_job()["spec"]["template"]["metadata"]["labels"]
    assert labels["app.kubernetes.io/name"] == "website-load"
    assert all(f"'{name}'" in policy for name in labels if "egress" not in name)


def test_the_review_reports_a_live_cronjob_that_is_not_the_load(capsys: Any) -> None:
    cluster = Cluster("Audit")
    bad = pa.load_cron(schedule="* * * * *")
    cluster.live["website-test"] = [pa.load_cron(), bad]
    assert cluster.main("review") == 1
    err = capsys.readouterr().err
    assert err.count("violation: ") == 1
    assert "violation: website-test/CronJob/website-load: " in err
    assert pa.CRON_POLICY in err
    listed = [call for call in cluster.calls if "get roles" in call]
    assert all("roles,rolebindings,services,cronjobs" in call for call in listed)


def test_the_job_policy_is_asked_as_the_controller_of_the_namespace() -> None:
    accounts = {
        "website": pa.ROLLOUTS_USER,
        "website-test": pa.ROLLOUTS_USER,
        "crm": "system:serviceaccount:argo-rollouts-crm:argo-rollouts-crm",
        "crm-test": "system:serviceaccount:argo-rollouts-crm:argo-rollouts-crm",
        "user-service-test": (
            "system:serviceaccount:argo-rollouts-user-service:argo-rollouts-user-service"
        ),
        "holding-page": pa.ROLLOUTS_USER,
    }
    for namespace, account in accounts.items():
        asked = []

        def runner(argv: list[str], **_kwargs: Any) -> Any:
            asked.append(argv[argv.index("--as") + 1])  # noqa: B023
            return subprocess.CompletedProcess(argv, 0, "", "")

        kube = pa.pt.Kube(
            runner=runner,
            sleep=lambda _: None,
            monotonic=lambda: 0.0,
            kubectl="kc",
            kubeconfig="cfg",
            timeout=10,
        )
        # Nothing refused the Job, so the policy is not active there.
        with pytest.raises(pa.pt.E2EError, match=f"in namespace {namespace}$"):
            pa._require_job_policy(kube, namespace)
        assert asked == [account]


def test_the_review_fails_where_the_job_policy_does_not_react(capsys: Any) -> None:
    cluster = Cluster("Audit")
    cluster.without_role = set()
    assert cluster.main("review") == 1
    want = "error: vilna-tenancy-load-jobs is not active in namespace website"
    assert want in capsys.readouterr().err


def test_a_review_without_the_right_to_impersonate_is_a_tool_error(
    capsys: Any,
) -> None:
    cluster = Cluster("Audit")
    cluster.broken = "--as system"
    assert cluster.main("review") == 3
    assert "Unable to connect" in capsys.readouterr().err


def test_a_running_pod_that_gets_the_label_fails_the_e2e(capsys: Any) -> None:
    cluster = Cluster()
    cluster.relabel = ""
    assert cluster.main("e2e") == 1
    want = "error: the label of the load on a running Pod: expected a refusal"
    assert want in capsys.readouterr().err
    assert any("delete pod admission-probe" in call for call in cluster.calls)


def test_a_foreign_debug_container_that_gets_in_fails_the_e2e(capsys: Any) -> None:
    cluster = Cluster()
    cluster.debug = ""
    assert cluster.main("e2e") == 1
    want = "error: a debug container with a foreign image: expected a refusal"
    assert want in capsys.readouterr().err
    assert "delete pod admission-probe" in cluster.calls[-2]


def test_a_deletion_that_nobody_approved_fails_the_e2e(capsys: Any) -> None:
    cluster = Cluster()
    cluster.keeps = False
    assert cluster.main("e2e") == 1
    assert "the deletion of a kept Namespace: expected" in capsys.readouterr().err
    assert pa.KEPT_NAMESPACE not in cluster.namespaces


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_the_policy_judges_the_kinds_of_the_guardrails() -> None:
    (policy, _binding) = [
        doc
        for doc in helm_docs(
            str(ROOT / ADDON), "-f", f"{ROOT / ADDON}/values-prod.yaml"
        )
        if doc["metadata"]["name"] == pa.STATEFUL_POLICY
    ]
    rules = policy["spec"]["matchConstraints"]["resourceRules"]
    judged = {(r["apiGroups"][0], name) for r in rules for name in r["resources"]}
    kinds = pg.STATEFUL_KINDS | {("apps", "StatefulSet")}
    assert judged == {(group, f"{kind.lower()}s") for group, kind in kinds}


def test_the_debug_containers_are_only_tried_as_a_dry_run(capsys: Any) -> None:
    cluster = Cluster()
    assert cluster.main("e2e") == 0
    out = capsys.readouterr().out
    assert "a debug container with the image of the service admitted" in out
    assert "a debug container with a foreign image refused" in out
    raw = [call for call in cluster.calls if "--raw" in call]
    assert len(raw) == 2 and all("dryRun=All" in call for call in raw)
