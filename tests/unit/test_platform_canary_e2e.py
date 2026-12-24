"""The canary proof of scripts/platform_canary_e2e.py with a fake cluster (S9.9)."""

from __future__ import annotations

import hashlib
import importlib
import json
import shutil
import subprocess  # nosec B404
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, load, pt

ce = importlib.import_module("platform_canary_e2e")
SHA = "c" * 40
ADDONS = ("namespaces", "edge", "holding-page", "observability")
APPS = [*ADDONS, "tenancy-website"]
TENANT = "platform/tenancy/tenants/website.yaml"
SOURCE = {"repoURL": "git://10.0.0.1/platform.git", "targetRevision": "main"}
ENDPOINTS = {"subsets": [{"addresses": [{"ip": "10.0.0.9"}]}]}
VERDICT = 100.0


def done(stdout: str = "", code: int = 0, stderr: str = "") -> Any:
    return subprocess.CompletedProcess(["x"], code, stdout, stderr)


def series() -> list[dict[str, str]]:
    base = {"namespace": "observability", "service": "website"}
    found = [
        {**base, "__name__": rate, "revision": revision, "source": source}
        for rate in (*ce.RATES, "service:http_errors:increase15m")
        for revision in ("stable", "canary")
        for source in ("visitors", "synthetic")
    ]
    restarts = {"__name__": "service:container_restarts:increase15m"}
    other = {**base, "service": "other", "__name__": ce.RATES[0]}
    return [*found, {**base, **restarts, "pod_template_hash": "x"}, other]


class Cluster:
    """A scripted git, helm and kubectl; time moves only in ``sleep``.

    It follows the served repository: a new release becomes a measured canary, and
    after ``VERDICT`` seconds the metrics of Traefik decide.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.now = 0.0
        self.calls: list[list[str]] = []
        self.applied: list[Any] = []
        self.history: list[str] = []
        self.release = self.stable = self.checksum = ""
        self.started = 0.0
        self.promoted = False
        self.fast = {"v1"}
        self.ungated = False
        self.selector: dict[str, str] = {ce.HASH: "x"}
        self.phase = "Succeeded"
        self.synced: dict[str, Any] = {}
        self.kept = True
        self.first = ce.ALL
        self.route: dict[str, Any] = {}
        self.route_arrives = True
        self.runs = 1
        self.phases: dict[str, str] = {}
        self.series = series()
        self.answer: str | None = None
        self.store: str | None = None
        self.alert = True
        self.open: set[tuple[str, str]] = set()
        self.new_hash = False
        self.no_logs = False

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def __call__(self, argv: Any, *, timeout: float, **stdio: Any) -> Any:
        self.calls.append(list(argv))
        if argv[0] == "helm":
            return done(self.helm(Path(argv[-1])))
        if argv[0] == "git":
            if "commit" in argv:
                self.commit()
            return done(f"{SHA}\n" if "rev-parse" in argv else "")
        return self.kubectl(list(argv[3:]), stdio.get("input_text"))

    @staticmethod
    def helm(values: Path) -> str:
        text = values.read_text("utf-8")
        config = yaml.safe_load(text)["vilna-service"]["config"]["DYNAMIC_YML"]
        header = yaml.safe_load(config)["http"]["middlewares"]["release"]["headers"]
        note = {ce.CHECKSUM: hashlib.sha256(text.encode()).hexdigest()}
        note.update(header["customResponseHeaders"])
        rules = yaml.safe_load(text)["vilna-service"]["httpRoute"]
        pod = {"securityContext": {}, "containers": [{}]}
        template = {"metadata": {"annotations": note}, "spec": pod}
        minutes = yaml.safe_load(text)["vilna-service"]["canary"]["fastRollbackMinutes"]
        strategy = {"canary": {"fast": minutes}}
        rollout = {
            "kind": "Rollout",
            "spec": {"template": template, "strategy": strategy},
        }
        budget = {"kind": "PodDisruptionBudget", "metadata": {}}
        route = {"kind": "HTTPRoute", "spec": rules}
        return "---\n" + yaml.safe_dump_all([rollout, budget, route])

    def commit(self) -> None:
        path = self.root / ce.MANIFESTS / "website.yaml"
        if not path.is_file():
            return
        docs = {d["kind"]: d for d in yaml.safe_load_all(path.read_text()) if d}
        rollout, self.synced = docs["Rollout"], docs["PodDisruptionBudget"]["metadata"]
        if self.route_arrives or not self.route:
            self.route = docs["HTTPRoute"]["spec"]
        notes = rollout["spec"]["template"]["metadata"]["annotations"]
        if notes["X-Release"] == self.release:
            return
        self.release, self.checksum = notes["X-Release"], notes[ce.CHECKSUM]
        self.history.append(self.release)
        self.started, self.promoted = self.now, False
        fast = rollout["spec"]["strategy"]["canary"]["fast"] or self.ungated
        if (fast and self.release in self.fast) or not self.stable:
            self.stable = self.release

    @property
    def measured(self) -> bool:
        values = load(self.root, "platform/addons/observability/values-local.yaml")
        return any(item["namespace"] == "edge" for item in values["targets"])

    def verdict(self) -> str:
        if self.stable == self.release or self.promoted:
            return "Healthy"
        if self.now - self.started < VERDICT:
            return "Progressing"
        if not self.measured:
            return "Paused"
        return "Degraded" if self.release.endswith("bad") else "Healthy"

    def rollout(self) -> dict[str, Any]:
        phase = self.verdict()
        if phase == "Healthy":
            self.stable = self.release
        # The first read after a commit still shows the release before.
        late = self.now == self.started
        status = {
            "phase": phase,
            "observedGeneration": "0" if late else "1",
            "stableRS": self.pod_hash(self.stable),
            "currentPodHash": self.pod_hash(self.release),
            "abort": phase == "Degraded",
        }
        if phase == "Progressing":
            status["canary"] = {"currentStepAnalysisRunStatus": {"status": "Running"}}
        template = {"metadata": {"annotations": {ce.CHECKSUM: self.checksum}}}
        spec = {"template": template}
        return {"metadata": {"generation": 1}, "spec": spec, "status": status}

    def pod_hash(self, release: str) -> str:
        again = self.new_hash and self.history.count("v1") > 2
        return f"{release}-new" if again else release

    def weights(self) -> tuple[int, int]:
        if not self.kept and self.synced:
            return ce.ALL
        if self.history == ["v1"]:
            return self.first
        moving = self.verdict() in ("Progressing", "Paused")
        return ce.HALF if moving else ce.ALL

    def kubectl(self, args: list[str], text: Any) -> Any:
        joined = " ".join(args)
        if args[0] == "apply":
            self.applied.append(json.loads(text)["items"])
        if "create" in args:
            # In Deny mode nobody else may create a pod with the label of the load.
            assert args[:2] == ["--as", ce.pa.JOB_CONTROLLER]
            self.applied.append([json.loads(text)])
        if "--subresource=status" in args:
            self.promoted = True
        if "exec" in args:
            return done(self.execute(args))
        if "logs" in args and self.no_logs:
            return done("", 1, "no pods")
        data = self.get(joined)
        return done("" if data is None else json.dumps(data))

    def get(self, joined: str) -> Any:
        if f"get application/{ce.APP}" in joined:
            state = {"syncResult": {"revision": SHA}, "phase": self.phase}
            sync = {"status": "Synced", "revision": SHA}
            return {"status": {"operationState": state, "sync": sync}}
        if f"get applications.{pt.ARGOPROJ}" in joined:
            status = {"sync": {"status": "Synced", "revision": SHA}}
            status["health"] = {"status": "Healthy"}
            spec = {"source": SOURCE}
            return {
                "items": [
                    {"metadata": {"name": name}, "status": status, "spec": spec}
                    for name in APPS
                ]
            }
        if "endpoints" in joined:
            return ENDPOINTS
        if f"get {ce.rs.ROLLOUTS} website" in joined:
            return self.rollout()
        if f"get {ce.rs.RUNS} -l" in joined:
            return {"items": [self.run_of(self.release)] * self.runs}
        if f"get {ce.rs.ROUTES} " in joined:
            names = ("website", "website-canary")
            pairs = zip(names, self.weights())
            refs = [{"name": name, "weight": weight} for name, weight in pairs]
            rules = [{**rule, "backendRefs": refs} for rule in self.route["rules"]]
            return {"spec": {**self.route, "rules": rules}}
        if "get service website" in joined:
            return {"spec": {"selector": self.selector}}
        return None

    def run_of(self, release: str) -> dict[str, Any]:
        phase = {"Healthy": "Successful", "Degraded": "Failed"}.get(self.verdict())
        phase = self.phases.get(release, phase or "Inconclusive")
        results = [{"name": "error-rate", "phase": phase}]
        return {"status": {"phase": phase, "metricResults": results}}

    def execute(self, args: list[str]) -> str:
        script = args[-1]
        if "wget" in args:
            return self.query(urllib.parse.unquote_plus(script))
        if script.startswith("nc -z"):
            target = script.split("-w 3 ")[1].split(" && ")[0]
            probe = next(
                item for item in ce.PROBES if (item[0], item[2]) == (args[3], target)
            )
            wrong = (args[3], target) in self.open
            return "open\n" if probe[3] is not wrong else "blocked\n"
        if self.answer is not None:
            return self.answer
        code = "502 Bad Gateway" if self.stable.endswith("bad") else "200 OK"
        return f"HTTP/1.1 {code}\r\nX-Release: {self.stable}\r\n\r\nOK"

    def query(self, url: str) -> str:
        if self.store is not None:
            return self.store
        if "/series?" in url:
            return json.dumps({"data": self.series})
        found = self.alert if "ALERTS" in url else self.measured
        return json.dumps({"data": {"result": [{}] if found else []}})

    def run(self) -> int:
        argv = ["e2e", "--helm", "helm", "--kubectl", "kubectl", "--kubeconfig", "kc"]
        argv += ["--repo", str(ROOT), "--root", str(self.root), "--timeout", "20"]
        deps = ce.rs.Deps(self, self.sleep, self.monotonic)
        return int(ce.main(argv, deps))


@pytest.fixture
def cluster(tmp_path: Path) -> Cluster:
    files = [f"{pt.ADDONS_DIR}/{name}/values-local.yaml" for name in ADDONS]
    for rel in (*files, TENANT):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return Cluster(tmp_path)


def test_every_case_passes_in_order(cluster: Cluster, capsys: Any) -> None:
    assert cluster.run() == 0
    out = capsys.readouterr().out
    lines = (
        "v1 is stable",
        "the first sync created the routes with the weights 100 and 0",
        "Argo CD synced another object in the canary and left the traffic alone",
        "v2 was promoted by the metrics",
        "canary: promotion of v2: ",
        "a visitor gets 200 from v2",
        'all with namespace="observability"',
        "v1 was promoted by the metrics",
        "canary: promotion of v1: ",
        "v3-bad was aborted by the metrics",
        "v4-bad waits for a person",
        "the alert for a waiting canary has started",
        "a person promoted v4-bad",
        "a visitor gets 502 from v4-bad",
        "v3-bad did not skip the analysis after v4-bad was promoted",
        "canary: fast rollback: ",
        "v5-bad was left without an abort",
        "the changed route has the weights (50, 50) again",
        "a person promoted v6",
        "the changed route has the weights (100, 0) again",
        "v5-bad did not skip the analysis after v6 was promoted",
        "canary: passed",
    )
    places = [out.index(line) for line in lines]
    assert places == sorted(places)
    order = "v1 v2 v1 v3-bad v4-bad v3-bad v1 v5-bad v1 v6 v5-bad"
    assert cluster.history == order.split()


def test_the_setup_turns_on_the_load_for_test_only(cluster: Cluster) -> None:
    assert cluster.run() == 0
    edge = load(cluster.root, "platform/addons/edge/values-local.yaml")
    assert edge["enabled"] is True and edge["gateway"]
    assert edge["apiServer"] == {"cidrs": ["10.0.0.9/32"]}
    assert edge["traefik"]["ports"]["load"] == {"enabled": True}
    holding = load(cluster.root, "platform/addons/holding-page/values-local.yaml")
    assert holding["hostnames"] == ["app.vilnacrmtest.com"]
    tenant = load(cluster.root, TENANT)["tenant"]
    load_of = {"prod": False, "test": True, "continuousTest": True}
    assert tenant["syntheticLoad"] == load_of
    assert tenant["name"] == "website"


def test_the_application_has_the_rights_of_the_website(cluster: Cluster) -> None:
    assert cluster.run() == 0
    project, app = next(
        items for items in cluster.applied if items[0]["kind"] == "AppProject"
    )
    real = load(ROOT, ce.PROJECT_SOURCE)["spec"]
    for key in ("destinations", "namespaceResourceWhitelist"):
        assert project["spec"][key] == real[key]
    assert project["spec"]["sourceRepos"] == [SOURCE["repoURL"]]
    assert app["spec"]["project"] == project["metadata"]["name"] == ce.APP
    options = app["spec"]["syncPolicy"]["syncOptions"]
    # With RespectIgnoreDifferences Argo CD would write the old rules back.
    assert options == ["ServerSideApply=true", "ApplyOutOfSyncOnly=true"]
    template = ce.ps.expected_appset()["spec"]["template"]["spec"]
    for key in ("ignoreDifferences", "syncPolicy"):
        assert app["spec"][key] == template[key]


def test_the_probe_pods_fit_the_test_namespace(cluster: Cluster) -> None:
    assert cluster.run() == 0
    pods = {
        item["metadata"]["name"]: item
        for items in cluster.applied
        for item in items
        if item["kind"] == "Pod"
    }
    assert set(pods) == {probe[0] for probe in ce.PROBES}
    tenant = [pods[ce.LOAD_POD], pods[ce.WEB_POD]]
    assert {pod["spec"]["priorityClassName"] for pod in tenant} == {"vilna-test"}
    labels = pods[ce.LOAD_POD]["metadata"]["labels"]
    assert labels == {"vilna.io/egress-synthetic-load": "true"}
    # The admission policies let only the image of the load carry that label.
    images = {name: pod["spec"]["containers"][0]["image"] for name, pod in pods.items()}
    assert images.pop(ce.LOAD_POD) == ce.load_image(ROOT)
    assert ce.load_image(ROOT).startswith("docker.io/grafana/k6@sha256:")
    assert set(images.values()) == {ce.tpt._probe_image(ROOT)}


def test_the_values_of_the_website_are_those_of_the_documentation() -> None:
    values = ce.chart_values("repo/x@sha256:1", ce.V3)["vilna-service"]
    assert values["image"] == {"repository": "repo/x", "digest": "sha256:1"}
    assert values["analysis"] == {"enabled": True, "minRequestRate": 0.5}
    dynamic = yaml.safe_load(values["config"]["DYNAMIC_YML"])["http"]
    assert dynamic["routers"]["site"]["service"] == "dead"
    assert dynamic["routers"]["health"]["service"] == "ping@internal"
    good = ce.chart_values("repo/x@sha256:1", ce.V2)["vilna-service"]
    dynamic = yaml.safe_load(good["config"]["DYNAMIC_YML"])["http"]
    assert dynamic["routers"]["site"]["service"] == "ping@internal"


def test_a_moved_release_changes_only_its_route() -> None:
    moved = ce.replace(ce.V6, moved=True)
    before, after = (
        ce.chart_values("repo/x@sha256:1", release)["vilna-service"]
        for release in (ce.V6, moved)
    )
    route = after.pop("httpRoute")
    assert before.pop("httpRoute") != route and before == after
    assert route["hostnames"] == [ce.HOST]
    # The schema of the chart wants a list, as Gateway API does.
    headers = route["rules"][1]["responseHeaders"]
    assert headers == {"set": [{"name": "X-Moved", "value": "yes"}]}


def test_the_stand_in_is_the_pinned_traefik_image() -> None:
    image = ce.web_image(ROOT)
    pins = load(ROOT, "platform/versions.yaml")["addons"]["edge"]["images"]
    assert image == f"docker.io/library/traefik@{pins[0]['digest']}"


FOREIGN = [{**series()[0], "namespace": "website-test"}]
CHANGES: list[tuple[dict[str, Any], str]] = [
    ({"alert": False}, "never reached: the alert for a waiting canary has started"),
    ({"answer": ""}, "a visitor got ('', ''), expected ('200', 'v1')"),
    ({"answer": "HTTP/1.1 200 OK\r\n\r\n"}, "a visitor got ('200', '')"),
    ({"open": {(ce.WEB_POD, ce.PROBES[5][2])}}, "traefik-load.edge.svc.cluster.local"),
    ({"phase": "Running"}, "change the PodDisruptionBudget was not synced"),
    ({"first": ce.HALF}, "the first sync made the weights {(50, 50)}"),
    ({"route_arrives": False}, "the change of the route did not arrive"),
    ({"kept": False}, "a sync changed the traffic"),
    ({"selector": {}}, "a sync changed the traffic"),
    ({"runs": 2}, "2 analysis steps of v2, expected one"),
    ({"phases": {"v2": "Inconclusive"}}, "v2 has the analysis Inconclusive"),
    ({"phases": {"v3-bad": "Error"}}, "wrong end of v3-bad"),
    ({"phases": {"v4-bad": "Failed"}}, "wrong end of v4-bad"),
    ({"series": [*series(), *FOREIGN]}, "recorded series of another namespace"),
    ({"series": series()[1:]}, "series that the analysis reads are missing"),
    ({"new_hash": True}, "the old release came back with new pods"),
    ({"fast": {"v1", "v3-bad"}}, "v3-bad became stable without an analysis"),
    ({"fast": {"v1", "v5-bad"}}, "v5-bad became stable without an analysis"),
    ({"fast": set()}, "never reached: v1 has all requests again"),
    ({"ungated": True}, "v1 became stable without an analysis"),
]


@pytest.mark.parametrize(("change", "message"), CHANGES)
def test_any_other_end_fails(
    cluster: Cluster, capsys: Any, change: dict[str, Any], message: str
) -> None:
    for key, value in change.items():
        setattr(cluster, key, value)
    if message.startswith("series that"):
        cluster.series = [
            item for item in cluster.series if item["__name__"] != ce.RATES[1]
        ]
    assert cluster.run() == 1
    assert message in capsys.readouterr().err


def test_a_store_without_json_is_a_tool_error(cluster: Cluster, capsys: Any) -> None:
    cluster.store, cluster.no_logs = "cannot connect", True
    assert cluster.run() == 3
    captured = capsys.readouterr()
    assert "the metrics store sent no JSON: cannot connect" in captured.err
    assert "canary: no diagnostics: " in captured.out
