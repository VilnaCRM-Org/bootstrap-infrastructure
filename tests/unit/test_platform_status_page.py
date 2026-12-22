"""Tests of the add-on ``status-page`` (issue 384): report, rights and prod refusal."""

from __future__ import annotations

import http.client
import json
import shutil
import ssl
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

ADDON = ROOT / "platform/addons/status-page"
NOW = datetime(2026, 12, 23, 0, 30, tzinfo=timezone.utc)
READ_ONLY = {"get", "list", "watch"}
ALLOWED = {
    ("argoproj.io", "applications"),
    ("argoproj.io", "rollouts"),
    ("argoproj.io", "analysisruns"),
    ("", "pods"),
    ("", "pods/log"),
    ("", "events"),
    ("", "services"),
    ("gateway.networking.k8s.io", "gateways"),
    ("gateway.networking.k8s.io", "httproutes"),
    ("apps", "deployments"),
    ("batch", "jobs"),
}


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def load_report() -> Any:
    """Load the script without a ``__pycache__``, which changes the chart digest."""
    path = ADDON / "files/report.py"
    module = types.ModuleType("status_page_report")
    exec(compile(path.read_text(encoding="utf-8"), path, "exec"), module.__dict__)
    return module


rp = load_report()


# ------------------------------------------------------------------------- rights


def argocd_role() -> list[dict[str, Any]]:
    """The rules of the Role in ``argocd``, from the values of the add-on argocd."""
    (text,) = load("platform/addons/argocd/values.yaml")["argo-cd"]["extraObjects"]
    lines = [line for line in text.splitlines() if not line.startswith("{{")]
    role, binding = yaml.safe_load_all("\n".join(lines))
    assert binding["roleRef"]["name"] == role["metadata"]["name"]
    return role["rules"]


def all_rules() -> list[dict[str, Any]]:
    pins = load("platform/rbac/status-page.yaml")
    roles = [item for item in pins["test"] if item["kind"] == "Role"]
    return [rule for role in roles for rule in role["rules"]] + argocd_role()


def test_rights_are_read_only_and_only_the_agreed_kinds() -> None:
    granted = set()
    for rule in all_rules():
        assert set(rule) == {"apiGroups", "resources", "verbs"}
        assert set(rule["verbs"]) <= READ_ONLY
        for group in rule["apiGroups"]:
            granted |= {(group, name) for name in rule["resources"]}
    assert granted == ALLOWED


def test_the_page_has_no_cluster_wide_right_and_none_outside_test() -> None:
    pins = load("platform/rbac/status-page.yaml")
    assert pins["prod"] == pins["local"] == []
    assert {item["kind"] for item in pins["test"]} == {"Role", "RoleBinding"}
    assert "status-page" not in pt.ADDON_CLUSTER_KINDS
    where = {item["metadata"]["namespace"] for item in pins["test"]}
    listed = load("platform/addons/status-page/values-test.yaml")["namespaces"]
    assert sorted(where) == listed == list(pt.ADDON_EXTRA_NAMESPACES["status-page"])
    account = {"kind": "ServiceAccount", "name": "status-page"}
    for item in pins["test"]:
        if item["kind"] == "RoleBinding":
            assert item["subjects"] == [{**account, "namespace": "status-page"}]


def test_the_report_asks_only_for_kinds_that_the_roles_allow() -> None:
    asked = {("", "events"), ("", "pods/log"), ("argoproj.io", "applications")}
    for _kind, version, plural, _describe in rp.KINDS:
        asked.add((version.rpartition("/")[0], plural))
    assert asked == ALLOWED


def test_both_images_equal_the_pins() -> None:
    values = load("platform/addons/status-page/values.yaml")
    pins = load("platform/versions.yaml")["addons"]["status-page"]["images"]
    images = [values["reporterImage"], values["image"]]
    got = [(i["repository"], i["tag"], i["digest"]) for i in images]
    assert got == [(i["name"], i["tag"], i["digest"]) for i in pins]


# ------------------------------------------------------------------ PT017, no prod


def test_every_environment_keeps_the_page_off() -> None:
    for name, path in pt.TEST_ONLY_SWITCHES:
        base = load(f"platform/addons/{name}/values.yaml")
        for env in pt.ENVIRONMENTS:
            values = pt._merge(base, load(f"platform/addons/{name}/values-{env}.yaml"))
            assert pt._dig(values, *path) is False, (name, env)


@pytest.fixture
def addons(tmp_path: Path) -> Path:
    for name, _path in pt.TEST_ONLY_SWITCHES:
        for file in ("values.yaml", "values-prod.yaml"):
            target = tmp_path / "platform/addons" / name / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / "platform/addons" / name / file, target)
    return tmp_path


def pt017(root: Path) -> list[str]:
    checker = pt.Checker(root)
    pt._check_test_only(checker)
    return [item.render() for item in checker.findings]


@pytest.mark.parametrize("file", ["values.yaml", "values-prod.yaml"])
@pytest.mark.parametrize("value", [True, "true", 1])
@pytest.mark.parametrize(("name", "path"), pt.TEST_ONLY_SWITCHES)
def test_pt017_refuses_every_part_in_prod(
    addons: Path, name: str, path: tuple[str, ...], value: Any, file: str
) -> None:
    assert pt017(addons) == []
    if file == "values.yaml":
        prod = addons / "platform/addons" / name / "values-prod.yaml"
        prod.write_text("{}\n", encoding="utf-8")
    target = addons / "platform/addons" / name / file
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    node = data
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value
    target.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert pt017(addons) == [
        f"PT017 platform/addons/{name}/values-prod.yaml {'.'.join(path)}: must stay "
        "false: the status page is only for the test cluster"
    ]


def test_pt017_is_part_of_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pt, "TEST_ONLY_SWITCHES", (("cloudflared", ("enabled",)),))
    assert "PT017" in {item.rule for item in pt.run_check(ROOT)}


# ---------------------------------------------------------------------- redaction

# Built from parts, so that no secret scanner takes a test value for a leak.
JWT = ".".join(("eyJ" + "hbGciOiJub25lIn0", "eyJ" + "zdWIiOiJ4In0", "c2ln"))
GITHUB = "gh" + "p_" + "a1" * 18


@pytest.mark.parametrize(
    ("line", "hidden"),
    [
        (f"got {JWT} from it", JWT),
        (f"clone with {GITHUB}", GITHUB),
        ("Authorization: Bearer abcdefghijkl", "abcdefghijkl"),
        ("sent bearer abcdefghijkl now", "abcdefghijkl"),
        ("pass\x1b[0mword=hunter2", "hunter2"),
        ('{"set-cookie":"sid=abc; Path=/"}', "sid=abc"),
        ("DB_PASSWORD=hunter2 started", "hunter2"),
        ('{"apiKey": "k-1 2"}', "k-1 2"),
        ("tunnel-token: 'x y'", "x y"),
        ("redis://user:pw@host/0", "user:pw"),
        ("GET /reset?mail=a&code=77 200", "code=77"),
        ("mail to jane.doe+x@example.org failed", "jane.doe"),
        ("client 203.0.113.9 and 8.8.8.8", "8.8.8.8"),
        ("client 2606:4700::1111 said", "2606:4700::1111"),
    ],
)
def test_clean_hides_credentials_and_people(line: str, hidden: str) -> None:
    assert hidden in line
    shown = rp.clean(line)
    assert hidden not in shown
    assert "[hidden]" in shown or "[address]" in shown


@pytest.mark.parametrize(
    "line",
    [
        "10.42.0.7:6443 refused at 02:37:12",
        "image sha256:5862d971d1f0ae26b258 pulled, version v3.6.3",
        "forbidden: User cannot list resource httproutes in the namespace edge",
    ],
)
def test_clean_keeps_what_a_diagnosis_needs(line: str) -> None:
    assert rp.clean(line) == line


def test_clean_returns_one_short_ascii_line() -> None:
    assert rp.clean("a\tb\n\x1b[1;31mc\x00d \u0457") == "a b cd \\u0457"
    assert rp.clean("x" * 5000) == "x" * rp.MAX_LINE_CHARS + "..."


def test_clean_log_leaves_out_a_private_key() -> None:
    kind = "RSA PRIVATE" + " KEY"
    text = f"one\n-----BEGIN {kind}-----\nabc\n-----END {kind}-----\ntwo"
    assert rp.clean_log(text) == ["one", "[hidden]", "two"]


# ------------------------------------------------------------------------- report


def meta(name: str, **extra: Any) -> dict[str, Any]:
    return {"metadata": {"name": name}, **extra}


def condition(kind: str, status: str, message: str = "") -> dict[str, str]:
    return {"type": kind, "status": status, "reason": "R", "message": message}


OBJECTS: dict[str, list[dict[str, Any]]] = {
    "argocd/applications": [
        meta(
            "edge",
            status={
                "sync": {"status": "OutOfSync", "revision": "abc"},
                "health": {"status": "Degraded"},
                "operationState": {
                    "phase": "Failed",
                    "finishedAt": "T1",
                    "message": "one or more objects failed",
                },
                "conditions": [{"type": "SyncError", "message": "retry"}],
                "resources": [
                    {"kind": "Service", "name": "ok", "status": "Synced"},
                    {
                        "kind": "Gateway",
                        "namespace": "edge",
                        "name": "edge",
                        "status": "OutOfSync",
                        "health": {"status": "Degraded", "message": "no route"},
                    },
                ],
            },
        ),
        meta("holding-page", status={"sync": {"status": "Synced"}}),
    ],
    "edge/pods": [
        meta(
            "traefik-1",
            spec={"containers": [{"env": [{"name": "A", "value": "never-shown"}]}]},
            status={
                "phase": "Pending",
                "conditions": [condition("Ready", "False", "not ready")],
                "initContainerStatuses": [
                    {"name": "init", "ready": True, "restartCount": 0, "state": {}}
                ],
                "containerStatuses": [
                    {
                        "name": "traefik",
                        "ready": False,
                        "restartCount": 2,
                        "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                        "lastState": {"terminated": {"reason": "Error", "exitCode": 1}},
                    }
                ],
            },
        ),
        meta("running", status={"phase": "Running"}),
    ],
    "edge/deployments": [
        meta(
            "traefik",
            spec={"replicas": 1},
            status={"conditions": [condition("Available", "False")]},
        )
    ],
    "edge/jobs": [meta("seed", status={"failed": 1})],
    "edge/rollouts": [meta("website", status={"phase": "Paused", "message": "step"})],
    "edge/analysisruns": [
        meta(
            "run",
            status={
                "phase": "Failed",
                "metricResults": [{"name": "errors", "phase": "Failed"}],
            },
        )
    ],
    "edge/services": [
        meta(
            "traefik",
            spec={"type": "ClusterIP", "ports": [{"port": 80, "targetPort": "web"}]},
        )
    ],
    "edge/gateways": [
        meta(
            "edge",
            spec={"gatewayClassName": "traefik"},
            status={
                "conditions": [condition("Programmed", "True")],
                "listeners": [
                    {
                        "name": "web",
                        "attachedRoutes": 1,
                        "conditions": [condition("Accepted", "True")],
                    }
                ],
            },
        )
    ],
    "edge/httproutes": [
        meta(
            "holding-page",
            spec={"hostnames": ["a.test", "b.test"]},
            status={
                "parents": [
                    {
                        "parentRef": {"name": "edge"},
                        "conditions": [
                            condition("Accepted", "True"),
                            condition("ResolvedRefs", "True"),
                        ],
                    }
                ]
            },
        )
    ],
    "edge/events": [
        {
            "metadata": {"creationTimestamp": "2026-12-01"},
            "type": "Normal",
            "reason": "Old",
            "involvedObject": {"kind": "Pod", "name": "p"},
            "message": "first",
        },
        {
            "lastTimestamp": "2026-12-02",
            "type": "Warning",
            "reason": "New",
            "involvedObject": {"kind": "Pod", "name": "p"},
            "message": "second",
        },
    ],
}


class FakeApi:
    """Answers from ``OBJECTS``; ``refused`` names plurals that give an error."""

    def __init__(self, *refused: str) -> None:
        self.refused = refused
        self.logs: list[tuple[str, dict[str, Any]]] = []

    def items(self, version: str, namespace: str, plural: str) -> list[Any]:
        if plural in self.refused:
            raise rp.ApiError("not allowed")
        return OBJECTS.get(f"{namespace}/{plural}", [])

    def get(self, path: str, **query: Any) -> str:
        self.logs.append((path, query))
        if query["container"] == "init":
            raise rp.ApiError("HTTP 400")
        return "started\npassword=hunter2\n"


def test_report_answers_the_open_checks_of_the_edge() -> None:
    text = rp.report(FakeApi(), ["edge"], 40, NOW)
    lines = text.splitlines()
    assert lines[1] == "Written 2026-12-23 04:30:00 Tbilisi (00:30:00 UTC)."
    for line in (
        "Application edge: sync=OutOfSync health=Degraded revision=abc "
        "operation=Failed finished=T1",
        "    operation: one or more objects failed",
        "    SyncError: retry",
        "    Gateway/edge/edge OutOfSync Degraded no route",
        "Application holding-page: sync=Synced",
        "Gateway edge: gatewayClass=traefik",
        "    Programmed=True R",
        "    listener web routes=1",
        "HTTPRoute holding-page: hosts=a.test,b.test",
        "    parent edge",
        "    ResolvedRefs=True R",
        "Deployment traefik: wanted=1 ready=0 updated=0",
        "Pod traefik-1: phase=Pending",
        "    Ready=False R not ready",
        "    traefik: ready=False restarts=2 waiting CrashLoopBackOff; "
        "last: terminated Error exit=1",
        "Pod running: phase=Running",
        "Job seed: failed=1",
        "Rollout website: phase=Paused ready=0 message=step",
        "    errors: phase=Failed",
        "Service traefik: type=ClusterIP ports=80:web",
    ):
        assert line in lines, line
    newest = lines.index("  2026-12-02 Warning New Pod/p: second")
    assert lines[newest + 1] == "  2026-12-01 Normal Old Pod/p: first"
    assert "ok" not in text.split("== edge")[0].split()
    assert "never-shown" not in text


def test_report_shows_the_log_before_a_restart_without_credentials() -> None:
    api = FakeApi()
    text = rp.report(api, ["edge"], 7, NOW)
    assert "Log traefik-1 traefik, the run before:" in text
    assert "Log traefik-1 init, now:\n    HTTP 400" in text
    assert "    password=[hidden]" in text and "hunter2" not in text
    path = "/api/v1/namespaces/edge/pods/traefik-1/log"
    query = {"tailLines": 7, "limitBytes": rp.MAX_LOG_BYTES, "container": "traefik"}
    assert api.logs[1:] == [(path, {**query, "previous": "true"}), (path, query)]


def test_report_says_what_it_cannot_read() -> None:
    plurals = [kind[2] for kind in rp.KINDS]
    text = rp.report(FakeApi("applications", "events", *plurals), ["edge"], 7, NOW)
    for kind in ("Application", "Pod", "Gateway", "Events", "Logs"):
        assert f"\n{kind}: not allowed\n" in text


def test_report_says_when_a_kind_has_no_object() -> None:
    lines = rp.report(FakeApi(), ["empty"], 7, NOW).splitlines()
    assert {f"{kind[0]}: none" for kind in rp.KINDS} <= set(lines)


def test_report_has_a_largest_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rp, "MAX_REPORT_CHARS", 50)
    text = rp.report(FakeApi(), ["edge"], 7, NOW)
    assert text.endswith("\n[the report is cut here]\n") and len(text) < 90


# ---------------------------------------------------------------------------- API


class Answer:
    def __init__(self, status: int, body: bytes) -> None:
        self.status, self.body = status, body

    def read(self, size: int) -> bytes:
        return self.body[:size]


class Connection:
    """Records one request; ``answer`` may be an exception."""

    seen: list[tuple[str, str, dict[str, str]]] = []
    answer: Any = Answer(200, b"{}")
    closed = 0

    def __init__(self, host: str, port: int, timeout: int, context: Any) -> None:
        assert (host, port, timeout) == ("10.43.0.1", 443, rp.TIMEOUT_SECONDS)
        assert context == "tls"

    def request(self, method: str, url: str, headers: dict[str, str]) -> None:
        Connection.seen.append((method, url, headers))
        if isinstance(Connection.answer, Exception):
            raise Connection.answer

    def getresponse(self) -> Any:
        return Connection.answer

    def close(self) -> None:
        Connection.closed += 1


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    (tmp_path / "token").write_text("first\n", encoding="ascii")

    def context(cafile: str) -> str:
        assert cafile == str(tmp_path / "ca.crt")
        return "tls"

    monkeypatch.setattr(ssl, "create_default_context", context)
    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(Connection, "seen", [])
    monkeypatch.setattr(Connection, "closed", 0)
    return rp.Api("10.43.0.1", 443, tmp_path)


def answer(monkeypatch: pytest.MonkeyPatch, value: Any) -> None:
    monkeypatch.setattr(Connection, "answer", value)


def test_api_lists_with_get_and_a_fresh_token(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer(monkeypatch, Answer(200, json.dumps({"items": [{"a": 1}]}).encode()))
    assert api.items("v1", "edge", "pods") == [{"a": 1}]
    (api.secrets / "token").write_text("second\n", encoding="ascii")
    assert api.items(rp.GATEWAY, "edge", "gateways") == [{"a": 1}]
    core, group = Connection.seen
    assert core[0] == group[0] == "GET"
    assert urlsplit(core[1]).path == "/api/v1/namespaces/edge/pods"
    assert parse_qs(urlsplit(core[1]).query) == {"limit": [str(rp.MAX_ITEMS)]}
    path = "/apis/gateway.networking.k8s.io/v1/namespaces/edge/gateways"
    assert urlsplit(group[1]).path == path
    tokens = [item[2]["Authorization"] for item in (core, group)]
    assert tokens == ["Bearer first", "Bearer second"]
    assert Connection.closed == 2


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (Answer(403, b"secret text"), "not allowed"),
        (Answer(404, b""), "kind not installed"),
        (Answer(302, b""), "HTTP 302"),
        (Answer(200, b"no json"), "the answer is no JSON"),
        (Answer(200, b"x" * 9), "the answer is too large"),
        (TimeoutError("10.0.0.1"), "no answer: TimeoutError"),
        (http.client.BadStatusLine("x"), "no answer: BadStatusLine"),
    ],
)
def test_api_errors_are_short_and_close_the_connection(
    api: Any, monkeypatch: pytest.MonkeyPatch, value: Any, message: str
) -> None:
    monkeypatch.setattr(rp, "MAX_ANSWER_BYTES", 8)
    answer(monkeypatch, value)
    with pytest.raises(rp.ApiError) as error:
        api.items("v1", "edge", "pods")
    assert str(error.value) == message
    assert Connection.closed == 1


# --------------------------------------------------------------------------- loop


def test_main_replaces_one_file_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    waits: list[int] = []
    target = tmp_path / "index.txt"
    monkeypatch.setattr(rp, "Api", lambda host, port: FakeApi())
    monkeypatch.setattr(rp.time, "sleep", waits.append)
    monkeypatch.setattr(rp.write, "__defaults__", (target,))
    environ = {
        "KUBERNETES_SERVICE_HOST": "10.43.0.1",
        "KUBERNETES_SERVICE_PORT": "443",
        "STATUS_NAMESPACES": "argocd edge",
        "STATUS_LOG_LINES": "5",
        "STATUS_INTERVAL_SECONDS": "60",
    }
    rp.main(environ, rounds=2)
    assert waits == [60, 60]
    assert [item.name for item in tmp_path.iterdir()] == ["index.txt"]
    text = target.read_text(encoding="ascii")
    assert "== argocd" in text and "== Logs of edge" in text
    # The report itself must never reach the log of the container.
    assert capsys.readouterr().err == "report written\n" * 2
