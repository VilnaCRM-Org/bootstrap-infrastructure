"""Tests of the add-on ``status-page`` (issue 384): report, rights and prod refusal."""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

ADDON = ROOT / "platform/addons/status-page"
NOW = datetime(2026, 12, 23, 0, 30, tzinfo=timezone.utc)
LIFETIME = timedelta(minutes=2)
ALLOWED = {
    ("argoproj.io", "applications"),
    ("argoproj.io", "rollouts"),
    ("", "pods"),
    ("", "events"),
    ("gateway.networking.k8s.io", "gateways"),
    ("gateway.networking.k8s.io", "httproutes"),
    ("apps", "deployments"),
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


def granted(rules: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """Every (group, resource) of the rules; each rule only lists."""
    found = set()
    for rule in rules:
        assert set(rule) == {"apiGroups", "resources", "verbs"}
        assert rule["verbs"] == ["list"]
        found |= {(g, name) for g in rule["apiGroups"] for name in rule["resources"]}
    return found


def rights() -> dict[str, set[tuple[str, str]]]:
    """The rights per namespace, from the pins and the values of the add-on argocd."""
    texts = load("platform/addons/argocd/values.yaml")["argo-cd"]["extraObjects"]
    switch = "{{- if .Values.statusPageReader.enabled }}"
    (text,) = [text for text in texts if text.startswith(switch)]
    # The only other object is for vmagent (tests/metricsreader_test.yaml there).
    (other,) = [item for item in texts if item != text]
    assert other.startswith("{{- if .Values.metricsReader.enabled }}")
    assert "status-page" not in other
    lines = [line for line in text.splitlines() if not line.startswith("{{")]
    role, binding = yaml.safe_load_all("\n".join(lines))
    assert binding["roleRef"]["name"] == role["metadata"]["name"]
    pins = load("platform/rbac/status-page.yaml")["test"]
    roles = [role, *(item for item in pins if item["kind"] == "Role")]
    return {item["metadata"]["namespace"]: granted(item["rules"]) for item in roles}


def service_namespaces() -> list[str]:
    values = load("platform/addons/status-page/values-test.yaml")
    names: list[str] = values["serviceNamespaces"]
    return names


def test_the_rights_are_only_the_agreed_kinds() -> None:
    assert set().union(*rights().values()) == ALLOWED


def test_the_page_has_no_cluster_wide_right_and_none_outside_test() -> None:
    pins = load("platform/rbac/status-page.yaml")
    assert set(pins) == set(pt.ENVIRONMENTS)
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


def test_the_report_asks_each_namespace_for_exactly_what_its_role_allows() -> None:
    api = FakeApi()
    rp.report(api, rp.Places(list(rights()), service_namespaces()), NOW, LIFETIME)
    asked: dict[str, set[tuple[str, str]]] = {}
    for version, namespace, plural in api.asked:
        group = version.rpartition("/")[0]
        asked.setdefault(namespace, set()).add((group, plural))
    assert asked == rights()


def test_both_images_equal_the_pins() -> None:
    values = load("platform/addons/status-page/values.yaml")
    pins = load("platform/versions.yaml")["addons"]["status-page"]["images"]
    images = [values["reporterImage"], values["image"]]
    got = [(i["repository"], i["tag"], i["digest"]) for i in images]
    assert got == [(i["name"], i["tag"], i["digest"]) for i in pins]


# ------------------------------------------------------------------ PT017, no prod


def test_the_whole_page_is_on_only_in_test() -> None:
    for name, path in pt.TEST_ONLY_SWITCHES:
        base = load(f"platform/addons/{name}/values.yaml")
        assert pt._dig(base, *path) is False, name
        for env in pt.ENVIRONMENTS:
            values = pt._merge(base, load(f"platform/addons/{name}/values-{env}.yaml"))
            assert pt._dig(values, *path) is (env == "test"), (name, env)


# ---------------------------------------------------------------------- redaction

# Built from parts, so that no secret scanner takes a test value for a leak.
JWT = ".".join(("eyJ" + "hbGciOiJub25lIn0", "eyJ" + "zdWIiOiJ4In0", "c2ln"))
GITHUB = "gh" + "p_" + "a1" * 18


@pytest.mark.parametrize(
    ("line", "hidden"),
    [
        (r"{\"password\":\"hunter2 x\",\"a\":1}", "hunter2 x"),
        (r"{\\\"api_key\\\":\\\"hunter2\\\"}", "hunter2"),
        (r'{"password":"hun\"ter2","a":1}', "ter2"),
        (r"{\"password\":\"hun\\\"ter2\"}", "ter2"),
        (r"{\"Cookie\":\"sid=hunter2; b=c\"}", "hunter2"),
        (r"{\"authorization\": \"Custom hunter2\"}", "hunter2"),
        ('"tokens": ["hunter2", "b"]', "hunter2"),
        ('secret="never closed hunter2', "hunter2"),
        (f"key {'Ab1+' * 12} in a line", "Ab1+Ab1+"),
        (f"got {JWT} from it", JWT),
        (rf"line\n{JWT}", JWT),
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
        ("secret-init=hunter2", "hunter2"),
        ("client-secret-init: hunter2", "hunter2"),
        ("SECRET-INIT: hunter2", "hunter2"),
        ("my-argocd-redis-secret-init: hunter2", "hunter2"),
        ("secret-init:hunter2", "hunter2"),
        ('"secret-init": "hunter2"', "hunter2"),
        ("secret-init-value: hunter2", "hunter2"),
        ("client_secret: hunter2", "hunter2"),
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
    ("line", "want"),
    [
        ("private_key=hunter2 x", "private_key=[hidden] x"),
        ("privateKey: hunter2 x", "privateKey: [hidden] x"),
        ("pwd=hunter2 x", "pwd=[hidden] x"),
        ("passphrase: hunter2 x", "passphrase: [hidden] x"),
        ("the password is hunter2 x", "the password is [hidden] x"),
        ("password is: 'a b' x", "password is: [hidden]' x"),
        ("Bearer: abcdefghijkl x", "Bearer [hidden] x"),
        ("state token%3Dhunter2 x", "state token%3D[hidden] x"),
        ("'password' => 'a b' x", "'password' => [hidden]' x"),
        ("password := hunter2 x", "password := [hidden] x"),
        ("db://u:p/hunter2@h/0 x", "db://[hidden]@h/0 x"),
        ("db://u:p@hunter2@h/0 x", "db://[hidden]@h/0 x"),
        ("client:8.8.8.8:443 x", "client:[address]:443 x"),
        ("id_8.8.8.8 x", "id_[address] x"),
        ("peer 2606:4700::1111. x", "peer [address]. x"),
        ("dial 2606:4700::1111: x", "dial [address]: x"),
        ("peer:2606:4700::1111 x", "peer:[address] x"),
        ("dial [2606:4700::1111]:443 x", "dial [[address]]:443 x"),
        # Nine groups: a word before the address, or a port after it.
        ("add:2606:4700:1:2:3:4:5:6 x", "[address]:6 x"),
        ("2606:4700:1:2:3:4:5:6:443 x", "[address]:443 x"),
        # One form directly after another one.
        ("get https://h:8443/a?m=b@c.de&code=77 x", "get https://h:8443/a?[hidden] x"),
        ("privateKey:\n  password: hunter2 x", "privateKey: [hidden] x"),
        ("pwd: token: password: hunter2 x", "pwd: [hidden] x"),
        ("password is token: hunter2 x", "password is [hidden] x"),
        # A value that looks like a name takes the next word with it.
        ("password: Password123: denied x", "password: [hidden] x"),
        ("password=Secret123= x", "password=[hidden]"),
        ("invalid token: token-abc123: not found", "invalid token: [hidden] found"),
        ("pwd: password:hunter2 x", "pwd: [hidden] x"),
        (
            '{"url":"https://h:443/x","by":"b@c.de"}',
            '{"url":"https://h:443/x","by":"[hidden]"}',
        ),
    ],
)
def test_clean_hides_other_ways_to_write_a_value(line: str, want: str) -> None:
    assert rp.clean(line) == want


@pytest.mark.parametrize(
    "line",
    ["basic:\n  password: hunter2", 'basic: pwd="hunter2 x"', "bearer: token: hunter2"],
)
def test_clean_hides_a_pair_after_the_name_of_a_scheme(line: str) -> None:
    assert "hunter2" not in rp.clean(line)


def test_clean_hides_a_public_address_in_the_form_of_ipv6() -> None:
    assert "8.8.8.8" not in rp.clean("from ::ffff:8.8.8.8 x")


@pytest.mark.parametrize(
    "line",
    [
        "10.42.0.7:6443 refused at 02:37:12",
        "remote:10.42.0.7 and dial fd00::1: refused, ::1 too",
        "the secret is missing, the token is expired",
        "password is missing",
        "the password is not set for user x, a password is required.",
        "pulled oci://ghcr.io/org/chart@sha256:5862d971",
        "pulled oci://registry:5000/org/chart@sha256:5862d971",
        "get https://10.43.0.1:443/api/v1/pods failed",
        "2026-12-23T02:37:12+04:00 basic checks passed",
        "mac 0a:58:0a:2a:00:07 on eth0",
        "image sha256:5862d971d1f0ae26b258 pulled, version v3.6.3",
        "forbidden: User cannot list resource httproutes in the namespace edge",
        f"pulled sha256:{'0a' * 32}",
        "GET /apis/apps/v1/namespaces/edge/deployments/traefik failed",
        "secret-init: ready=True restarts=0 terminated Completed exit=0",
        "Pod argocd-redis-secret-init-x7k2p: phase=Succeeded",
        "2026-12-23 Normal Done Job/argocd-redis-secret-init: finished",
    ],
)
def test_clean_keeps_what_a_diagnosis_needs(line: str) -> None:
    assert rp.clean(line) == line


def test_clean_ends_at_the_value_and_keeps_the_rest() -> None:
    line = r'{\"token\":\"a b\",\"error\":\"no route\"} token: "c" done'
    want = r'{\"token\":[hidden]\",\"error\":\"no route\"} token: [hidden]" done'
    assert rp.clean(line) == want


LONG = 200_000


@pytest.mark.parametrize(
    "part",
    ["a", "token", "eyJ", "\\", '\\"', "a@", "a.", "password=", "://", "1:", "1.", "?"]
    + [
        "-----BEGIN ",
        "-----END ",
        "A",
        "bearer ",
        "cookie",
        "://a:",
        "password is ",
        "token: ",
        "pwd:",
        "basic:",
        "a:",
        "1:1.",
        'token:"\\',
        "gha_",
        " = ",
    ],
)
def test_a_very_long_line_takes_linear_time(
    part: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cut is lifted here: a quadratic pattern would need minutes."""
    monkeypatch.setattr(rp, "MAX_RAW_CHARS", LONG)
    line = (part * LONG)[:LONG]
    start = time.process_time()
    rp.clean(line)
    assert time.process_time() - start < 5


def test_clean_returns_one_short_ascii_line() -> None:
    assert rp.clean("a\tb\n\x1b[1;31mc\x00d \u0457") == "a b cd \\u0457"
    assert rp.clean("x." * 5000) == ("x." * 5000)[: rp.MAX_LINE_CHARS] + "..."


KEY = "RSA PRIVATE" + " KEY"
BEGIN, END = f"-----BEGIN {KEY}-----", f"-----END {KEY}-----"
BODY = "MIIEow" + "Ab1+" * 14


@pytest.mark.parametrize("parts", [(BEGIN, BODY, END), (BODY, END), (BEGIN, BODY)])
def test_clean_leaves_out_a_private_key_in_one_message(parts: tuple[str, ...]) -> None:
    for joint in ("\n", "\\n"):
        shown = rp.clean(joint.join(("failed: ", *parts, " after")))
        assert "Ab1+" not in shown and "MIIE" not in shown and "[hidden]" in shown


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
                "reconciledAt": "2026-12-23T00:27:00Z",
                "resources": [
                    {"kind": "Service", "name": "ok", "status": "Synced"},
                    {"kind": "Job", "name": "hook-ok", "hook": True},
                    {
                        "kind": "Job",
                        "name": "hook-bad",
                        "hook": True,
                        "health": {"status": "Degraded", "message": "failed"},
                    },
                    {"kind": "Job", "name": "unknown"},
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
        meta(
            "holding-page",
            status={
                "sync": {"status": "Synced"},
                "health": {"status": "Healthy"},
                "reconciledAt": "2026-12-22T23:19:59Z",
            },
        ),
        meta("new"),
    ],
    "website-test/rollouts": [
        meta(
            "website",
            spec={"replicas": 2, "strategy": {"canary": {"steps": [{}, {}, {}]}}},
            status={
                "phase": "Paused",
                "message": "CanaryPauseStep",
                "currentStepIndex": 1,
                "readyReplicas": 2,
                "stableRS": "aaa",
                "currentPodHash": "bbb",
                "abort": True,
                "canary": {"weights": {"canary": {"weight": 50}}},
                "conditions": [condition("Healthy", "False", "waits")],
            },
        ),
        meta("new"),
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
        ),
        meta("lost", status={"parents": []}),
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

    def __init__(self, *refused: str, cut: bool = False) -> None:
        self.refused, self.cut = refused, cut
        self.asked: list[tuple[str, str, str]] = []

    def items(
        self, version: str, namespace: str, plural: str
    ) -> tuple[list[Any], bool]:
        self.asked.append((version, namespace, plural))
        if plural in self.refused:
            raise rp.ApiError("not allowed")
        return OBJECTS.get(f"{namespace}/{plural}", []), self.cut


def test_report_answers_the_open_checks_of_the_edge() -> None:
    text = rp.report(FakeApi(), rp.Places(["edge"]), NOW, LIFETIME)
    lines = text.splitlines()
    assert lines[1:3] == [
        "State of 2026-12-23 04:30:00 Tbilisi (00:30:00 UTC).",
        "OUT OF DATE after 04:32:00 Tbilisi: then the reporter has stopped.",
    ]
    for line in (
        "Application edge: sync=OutOfSync health=Degraded "
        "compared=2026-12-23T00:27:00Z revision=abc operation=Failed finished=T1",
        "    operation: one or more objects failed",
        "    SyncError: retry",
        "    Gateway/edge/edge OutOfSync Degraded no route",
        "    Job//hook-bad hook Degraded failed",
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
    ):
        assert line in lines, line
    newest = lines.index("  2026-12-02 Warning New Pod/p: second")
    assert lines[newest + 1] == "  2026-12-01 Normal Old Pod/p: first"
    assert "ok" not in text.split("== edge")[0].split()
    assert "never-shown" not in text
    assert "hook-ok" not in text
    # No status and no hook: nobody knows its state.
    assert any(line.startswith("    Job//unknown unknown") for line in lines)


def test_the_report_shows_a_canary_only_where_a_service_runs() -> None:
    places = rp.Places(["edge", "website-test"], ["website-test"])
    lines = rp.report(FakeApi(), places, NOW, LIFETIME).splitlines()
    place = lines.index(
        "Rollout website: phase=Paused step=1/3 canary_weight=50 wanted=2 ready=2 "
        "stable=aaa current=bbb aborted=True"
    )
    assert lines[place + 1] == "    CanaryPauseStep"
    assert lines[place + 2] == "    Healthy=False R waits"
    assert "Rollout new: step=0/0 ready=0" in lines
    assert place > lines.index("== website-test")


def test_a_stopped_controller_does_not_look_healthy() -> None:
    """Without the check these lines would only say Synced and Healthy, or nothing."""
    lines = rp.report(FakeApi(), rp.Places([]), NOW, LIFETIME).splitlines()
    (old,) = [line for line in lines if line.startswith("Application holding-page:")]
    assert old.startswith(
        "Application holding-page: WARNING: OLD STATE, last compared by Argo CD "
        "70 minutes ago. sync=Synced health=Healthy"
    )
    never = "WARNING: never compared by Argo CD, the state is unknown."
    assert f"Application new: {never}" in lines


def test_the_age_limit_is_above_the_refresh_interval_of_argo_cd() -> None:
    assert rp.old_state((NOW - rp.MAX_AGE).isoformat(), NOW) == ""
    assert rp.old_state((NOW - rp.MAX_AGE - timedelta(seconds=1)).isoformat(), NOW)
    params = load("platform/addons/argocd/values.yaml")["argo-cd"]["configs"]
    # Defaults of the chart: 120s and 60s of jitter. An own value needs a new limit.
    assert not [key for key in params.get("cm", {}) if "reconciliation" in key]
    assert rp.MAX_AGE >= 3 * timedelta(seconds=120 + 60)


def test_a_route_without_an_answer_is_a_warning() -> None:
    lines = rp.report(FakeApi(), rp.Places(["edge"]), NOW, LIFETIME).splitlines()
    place = lines.index("HTTPRoute lost:")
    assert lines[place + 1].startswith("    WARNING: no Gateway has answered")
    assert sum("no Gateway has answered" in line for line in lines) == 1


def test_a_cut_list_is_a_warning() -> None:
    lines = rp.report(
        FakeApi(cut=True), rp.Places(["edge"]), NOW, LIFETIME
    ).splitlines()
    for kind in ("Application", "Pod", "Deployment", "Gateway", "HTTPRoute"):
        assert f"{kind}: WARNING: only the first 500 are shown" in lines
    assert "Events: WARNING: only 500 were read, newer ones can be missing" in lines


def test_every_message_of_the_api_is_cleaned(monkeypatch: pytest.MonkeyPatch) -> None:
    """Messages of conditions, events, exits, and syncs can hold values too."""
    leak = r"{\"password\":\"hunter2\"} for jane.doe@example.org"

    def poison(item: Any) -> Any:
        if isinstance(item, list):
            return [poison(part) for part in item]
        if not isinstance(item, dict):
            return item
        poisoned = {key: poison(value) for key, value in item.items()}
        if poisoned.keys() & {"reason", "message", "phase", "exitCode", "type"}:
            poisoned["message"] = leak
        return poisoned

    monkeypatch.setitem(globals(), "OBJECTS", poison(OBJECTS))
    text = rp.report(FakeApi(), rp.Places(["edge"]), NOW, LIFETIME)
    # One count per place: sync, condition, health, events, exits, conditions.
    assert text.count(r"{\"password\":[hidden]") >= 10
    assert "hunter2" not in text and "jane.doe" not in text


def test_report_says_what_it_cannot_read() -> None:
    plurals = [plural for _group, plural in ALLOWED]
    lines = rp.report(
        FakeApi(*plurals), rp.Places(["edge"]), NOW, LIFETIME
    ).splitlines()
    for kind in ("Application", "Deployment", "Pod", "Gateway", "HTTPRoute", "Events"):
        assert f"{kind}: not allowed" in lines


def test_report_says_when_a_kind_has_no_object() -> None:
    lines = rp.report(FakeApi(), rp.Places(["empty"]), NOW, LIFETIME).splitlines()
    assert {f"{kind.name}: none" for kind in (*rp.KINDS, *rp.ROUTING)} <= set(lines)


def test_report_has_a_largest_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rp, "MAX_REPORT_CHARS", 50)
    text = rp.report(FakeApi(), rp.Places(["edge"]), NOW, LIFETIME)
    assert text.endswith("\n[the report is cut here]\n") and len(text) < 90


def test_a_failure_of_the_script_is_on_the_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(OBJECTS, "edge/pods", ["no object"])  # type: ignore[list-item]
    text = rp.report(FakeApi(), rp.Places(["edge"]), NOW, LIFETIME)
    failed = "WARNING: THE REPORT FAILED (AttributeError)."
    assert text.splitlines()[4].startswith(failed)
    assert "Deployment traefik: " in text and "no object" not in text


# ------------------------------------------------------------- a silent API server


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A listening server without TLS: ``(api, start)``; ``start`` gets its handler."""
    (tmp_path / "token").write_text("t", encoding="ascii")
    monkeypatch.setattr(ssl, "create_default_context", lambda cafile: None)
    monkeypatch.setattr(
        http.client,
        "HTTPSConnection",
        lambda host, port, timeout, context: http.client.HTTPConnection(
            host, port, timeout=timeout
        ),
    )
    listener = socket.create_server(("127.0.0.1", 0))
    accepted: list[socket.socket] = []

    def start(handler: Any) -> list[socket.socket]:
        def loop() -> None:
            while True:
                try:
                    accepted.append(listener.accept()[0])
                    handler(accepted[-1])
                except OSError:  # The test is over, or the client has left.
                    if listener.fileno() == -1:
                        return

        threading.Thread(target=loop, daemon=True).start()
        return accepted

    yield rp.Api("127.0.0.1", listener.getsockname()[1], tmp_path), start
    listener.shutdown(socket.SHUT_RDWR)
    listener.close()
    for item in accepted:
        item.close()


def test_a_silent_api_server_ends_the_round_at_the_first_timeout(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, start = server
    accepted = start(lambda connection: None)
    monkeypatch.setattr(rp, "TIMEOUT_SECONDS", 0.3)
    began = time.monotonic()
    text = rp.report(api, rp.Places(["argocd", "edge", "holding-page"]), NOW, LIFETIME)
    assert time.monotonic() - began < 2
    assert len(accepted) == 1
    lines = text.splitlines()
    assert lines[1] == "State of 2026-12-23 04:30:00 Tbilisi (00:30:00 UTC)."
    assert lines[4].startswith("WARNING: THE API SERVER DOES NOT ANSWER (TimeoutError)")


def test_a_slow_api_server_cannot_hold_a_round_longer_than_its_limit(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each byte comes in time for the request; only the limit of the round ends it."""

    def drip(connection: socket.socket) -> None:
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
        for _ in range(100):
            connection.sendall(b" ")
            time.sleep(0.05)

    api, start = server
    start(drip)
    monkeypatch.setattr(rp, "ROUND_SECONDS", 0.5)
    began = time.monotonic()
    text = rp.report(api, rp.Places(["edge"]), NOW, LIFETIME)
    assert time.monotonic() - began < 2
    assert "WARNING: THE API SERVER DOES NOT ANSWER (TimeoutError)" in text


def test_the_limits_are_well_below_the_interval() -> None:
    interval = load("platform/addons/status-page/values.yaml")["intervalSeconds"]
    assert 2 * rp.TIMEOUT_SECONDS <= rp.ROUND_SECONDS <= interval / 3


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
    assert api.items("v1", "edge", "pods") == ([{"a": 1}], False)
    (api.secrets / "token").write_text("second\n", encoding="ascii")
    assert api.items(rp.GATEWAY, "edge", "gateways") == ([{"a": 1}], False)
    more = {"metadata": {"continue": "x"}, "items": None}
    core, group = Connection.seen
    assert core[0] == group[0] == "GET"
    assert urlsplit(core[1]).path == "/api/v1/namespaces/edge/pods"
    assert parse_qs(urlsplit(core[1]).query) == {"limit": [str(rp.MAX_ITEMS)]}
    path = "/apis/gateway.networking.k8s.io/v1/namespaces/edge/gateways"
    assert urlsplit(group[1]).path == path
    tokens = [item[2]["Authorization"] for item in (core, group)]
    assert tokens == ["Bearer first", "Bearer second"]
    assert Connection.closed == 2
    answer(monkeypatch, Answer(200, json.dumps(more).encode()))
    assert api.items("v1", "edge", "pods") == ([], True)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (Answer(403, b"secret text"), "not allowed"),
        (Answer(404, b""), "kind not installed"),
        (Answer(302, b""), "HTTP 302"),
        (Answer(200, b"no json"), "the answer is no JSON"),
        (Answer(200, b"x" * 9), "the answer is too large"),
        (TimeoutError("10.0.0.1"), "TimeoutError"),
        (http.client.BadStatusLine("x"), "BadStatusLine"),
    ],
)
def test_api_errors_are_short_and_close_the_connection(
    api: Any, monkeypatch: pytest.MonkeyPatch, value: Any, message: str
) -> None:
    monkeypatch.setattr(rp, "MAX_ANSWER_BYTES", 8)
    answer(monkeypatch, value)
    kind = rp.NoAnswer if isinstance(value, Exception) else rp.ApiError
    with pytest.raises(kind) as error:
        api.items("v1", "edge", "pods")
    assert str(error.value) == message
    assert Connection.closed == 1


# ------------------------------------------------------------------------- alerts

RULE = {"name": "Quiet", "health": "ok", "lastEvaluation": "2026-12-23T00:29:00Z"}
ALERTS = [
    {
        "state": "firing",
        "name": "ErrorBudgetBurnFast",
        "activeAt": "2026-12-23T00:20:00Z",
        "labels": {"service": "website", "severity": "critical"},
        "annotations": {"summary": "too many; token=hunter2"},
        "expression": "never-shown",
    },
    {"state": "pending", "name": "Bare"},
]


def rules_answer(*rules: dict[str, Any]) -> Answer:
    groups = [{"rules": list(rules)}, {"rules": None}]
    return Answer(200, json.dumps({"data": {"groups": groups}}).encode())


def alerts(monkeypatch: pytest.MonkeyPatch, value: Any) -> list[str]:
    """The part of the report about the alerts; ``value`` answers the request."""

    class Plain(Connection):
        def __init__(self, address: str, timeout: int) -> None:
            assert (address, timeout) == ("vmalert:8080", rp.TIMEOUT_SECONDS)

    monkeypatch.setattr(http.client, "HTTPConnection", Plain)
    monkeypatch.setattr(Connection, "seen", [])
    answer(monkeypatch, value)
    places = rp.Places([], [], "vmalert:8080")
    lines: list[str] = rp.report(FakeApi(), places, NOW, LIFETIME).splitlines()
    # The token of the ServiceAccount must never go to another server.
    assert Connection.seen == [("GET", "/api/v1/rules?type=alert", {})]
    return lines[lines.index("== Alerts") + 1 :]


def test_the_report_lists_the_alerts(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = alerts(monkeypatch, rules_answer(RULE, {**RULE, "alerts": ALERTS}))
    assert lines[0] == (
        "Alert ErrorBudgetBurnFast: state=firing severity=critical service=website "
        "since=2026-12-23T00:20:00Z"
    )
    assert "too many" in lines[1] and "hunter2" not in lines[1]
    assert lines[2] == "Alert Bare: state=pending"
    assert "never-shown" not in "".join(lines)
    assert alerts(monkeypatch, rules_answer(RULE)) == ["Alerts: none"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"health": "err", "lastError": "no answer from the store"}, "no answer from"),
        ({"health": "unknown"}, "not run yet"),
        ({"lastEvaluation": "0001-01-01T00:00:00Z"}, "not run yet"),
        (
            {"lastEvaluation": "2026-12-23T00:20:00.123456789Z"},
            "stopped, last run 2026-12-23T00:20:00",
        ),
        ({"lastEvaluation": "soon"}, "the time of its last run is unknown"),
        ({"lastEvaluation": "2026-12-23T00:29:00"}, "the time of its last run is unk"),
    ],
)
def test_alerts_without_a_working_query_are_a_warning(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, str], reason: str
) -> None:
    """vmalert keeps the old alerts then, and answers 200."""
    blind = {**RULE, "name": "Blind", **change}
    lines = alerts(monkeypatch, rules_answer(RULE, blind))
    want = "Alerts: WARNING: 1 of 2 rules have no result, so their alerts are old or"
    assert lines[0].startswith(want)
    assert lines[1].startswith(f"    Blind: {reason}")
    assert "Alerts: none" not in lines
    old = alerts(monkeypatch, rules_answer({**blind, "alerts": ALERTS}))
    assert "Alert Bare: state=pending" in old


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (Answer(503, b""), "HTTP 503"),
        (Answer(200, b"no json"), "the answer is no JSON"),
        (Answer(200, b"{}"), "the answer has no rule"),
        (TimeoutError("x"), "TimeoutError"),
    ],
)
def test_a_silent_vmalert_is_a_warning_and_no_good_news(
    monkeypatch: pytest.MonkeyPatch, value: Any, reason: str
) -> None:
    (line,) = alerts(monkeypatch, value)
    want = f"Alerts: WARNING: vmalert does not answer ({reason}), so they are unknown"
    assert line == want


def test_the_page_may_reach_exactly_the_vmalert_that_it_asks() -> None:
    page = load("platform/addons/status-page/values-test.yaml")
    metrics = load("platform/addons/observability/values-test.yaml")
    assert page["alerts"]["enabled"] is True
    labels = {"app.kubernetes.io/name": "status-page"}
    want = [{"namespace": "status-page", "podLabels": labels}]
    assert metrics["alert"]["readers"] == want
    for env in ("prod", "local"):
        values = load(f"platform/addons/observability/values-{env}.yaml")
        assert "readers" not in values.get("alert", {})


# --------------------------------------------------------------------------- loop


def test_main_replaces_one_file_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    target = tmp_path / "index.txt"
    target.write_text("the report before a crash", encoding="ascii")
    waits: list[int] = []

    def connect(host: str, port: int) -> FakeApi:
        assert (host, port) == ("10.43.0.1", 443)
        assert not target.exists(), "an old report must not outlive a restart"
        return FakeApi()

    monkeypatch.setattr(rp, "Api", connect)
    monkeypatch.setattr(rp.time, "sleep", waits.append)
    environ = {
        "KUBERNETES_SERVICE_HOST": "10.43.0.1",
        "KUBERNETES_SERVICE_PORT": "443",
        "STATUS_NAMESPACES": "argocd edge",
        "STATUS_SERVICE_NAMESPACES": "",
        "STATUS_ALERTS_ADDRESS": "",
        "STATUS_INTERVAL_SECONDS": "60",
    }
    rp.main(environ, rounds=2, target=target)
    assert waits == [60, 60]
    assert [item.name for item in tmp_path.iterdir()] == ["index.txt"]
    text = target.read_text(encoding="ascii")
    assert "== argocd" in text and "== edge" in text
    assert "== Alerts" not in text
    # The report itself must never reach the log of the container.
    assert capsys.readouterr().err == "report written\n" * 2
