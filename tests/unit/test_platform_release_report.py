"""Tests of the add-on ``release-report`` (S14.13): what it writes, and when nothing."""

from __future__ import annotations

import http.client
import json
import re
import signal
import ssl
import sys
import time
import types
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

sys.path.insert(0, str(ROOT / "scripts"))

import _release_report as reader  # noqa: E402
from release_pr import REPOSITORIES  # noqa: E402

ADDON = ROOT / "platform/addons/release-report"
TENANTS = {repository: tenant for tenant, repository in REPOSITORIES.items()}
# The gateway follows in prod once test has shown its report.
NAMED = {"test": reader.REPORTED, "prod": ("user-service",)}
OLD, NEW = ("sha256:" + letter * 64 for letter in "ab")
IMAGE = "ghcr.io/vilnacrm-org/user-service"


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def load_report() -> Any:
    """Load the script without a ``__pycache__``, which changes the chart digest."""
    path = ADDON / "files/report.py"
    module = types.ModuleType("release_report")
    exec(compile(path.read_text(encoding="utf-8"), path, "exec"), module.__dict__)
    return module


rp = load_report()


# ------------------------------------------------------------------ what it writes


def source(digest: str, chart: str = "chart-1") -> dict[str, Any]:
    """The source of the Application as the ApplicationSet writes it."""
    parameters = [
        {"name": "vilna-service.image.repository", "value": IMAGE},
        {"name": "vilna-service.image.digest", "value": digest},
    ]
    return {"targetRevision": chart, "helm": {"parameters": parameters}}


def application(digest: str = NEW) -> dict[str, Any]:
    return {
        "spec": {"source": source(digest)},
        "status": {
            "sync": {"status": "Synced"},
            "health": {"status": "Healthy"},
            "operationState": {"phase": "Succeeded"},
            "history": [{"source": source(OLD)}, {"source": source(digest)}],
        },
    }


def pod(image: str, phase: str = "Running", owner: str = "ReplicaSet") -> Any:
    return {
        "metadata": {"ownerReferences": [{"kind": owner}]},
        "spec": {"containers": [{"image": image}]},
        "status": {"phase": phase},
    }


class FakeApi:
    def __init__(self, app: Any, *pods: Any, more: str = "") -> None:
        self.app, self.pods, self.more = app, pods, more
        self.asked: list[str] = []

    def get(self, path: str, **query: Any) -> Any:
        self.asked.append(path)
        if path.endswith("/pods"):
            assert query == {"limit": rp.MAX_PODS}
            return {"metadata": {"continue": self.more}, "items": list(self.pods)}
        assert query == {}
        return self.app


def written(app: Any, *pods: Any, env: str = "test") -> Any:
    return rp.report(FakeApi(app, *pods), "user-service", env, 12.9)


def test_the_report_names_the_digest_and_nothing_else() -> None:
    api = FakeApi(application(), pod(f"{IMAGE}@{NEW}"))
    assert rp.report(api, "user-service", "prod", 12.9) == {
        "schema": reader.SCHEMA,
        "service": "user-service",
        "environment": "prod",
        "written": 12,
        "digests": [NEW],
        "healthy": True,
    }
    root = "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications"
    assert api.asked == [
        f"{root}/user-service-prod",
        "/api/v1/namespaces/user-service/pods",
    ]
    api = FakeApi(application(), pod(f"{IMAGE}@{NEW}"))
    rp.report(api, "user-service", "test", 12.9)
    assert api.asked == [
        f"{root}/user-service-test",
        "/api/v1/namespaces/user-service-test/pods",
    ]


def test_the_gateway_is_read_by_its_tenant_and_named_by_its_repository() -> None:
    image = "ghcr.io/vilnacrm-org/api-gateway-service"
    for env, space in (("prod", "api-gateway"), ("test", "api-gateway-test")):
        # An image with the name of the tenant is not the one of the service.
        other = pod(f"ghcr.io/vilnacrm-org/api-gateway@{OLD}")
        api = FakeApi(application(), pod(f"{image}@{NEW}"), other)
        found = rp.report(api, "api-gateway-service", env, 1, "api-gateway")
        assert (found["service"], found["digests"]) == ("api-gateway-service", [NEW])
        assert found["healthy"] is True
        assert api.asked == [
            f"/apis/argoproj.io/v1alpha1/namespaces/argocd/applications/api-gateway-{env}",
            f"/api/v1/namespaces/{space}/pods",
        ]


def test_the_release_automation_understands_the_report(tmp_path: Path) -> None:
    """Both sides together: the file of the reporter is what the reader accepts."""
    target = tmp_path / rp.REPORT.format(service="user-service")
    assert f"/{rp.REPORT}" == reader.REPORT_PATH
    rp.write(written(application(), pod(f"{IMAGE}@{NEW}")), target)

    class Answer:
        status = 200
        headers = {"Cache-Control": "no-store", "CF-Cache-Status": "DYNAMIC"}

        def __enter__(self) -> Answer:
            return self

        def __exit__(self, *_error: object) -> None:
            return None

        def read(self, _size: int) -> bytes:
            return target.read_bytes()

    release = reader.ReleaseRecord("user-service", "1" * 40, NEW, "1.0.0", OLD)
    found = reader.running(
        lambda _request, timeout: Answer(), "user-service", "test", [release], lambda: 9
    )
    assert found == {"1" * 40}


def test_every_version_counts_until_its_last_pod_is_gone() -> None:
    pods = [pod(f"{IMAGE}@{NEW}"), pod(f"{IMAGE}:1.2@{OLD}", "Pending")]
    found = written(application(), *pods)
    assert found["digests"] == [OLD, NEW] and found["healthy"] is False


def test_pods_that_serve_nobody_do_not_count() -> None:
    other = f"docker.io/x/y@{OLD}"
    pods = [
        pod(f"{IMAGE}@{NEW}"),
        # The migration, the tests after the sync and a pod that has ended.
        pod(f"{IMAGE}@{OLD}", owner="Job"),
        pod(f"{IMAGE}@{OLD}", "Succeeded"),
        pod(f"{IMAGE}@{OLD}", "Failed"),
        pod(other),
        pod(f"{IMAGE}-other@{OLD}"),
        {},
    ]
    found = written(application(), *pods)
    assert found["digests"] == [NEW] and found["healthy"] is True


def test_no_pod_is_not_healthy() -> None:
    found = written(application())
    assert found["digests"] == [] and found["healthy"] is False
    # Nor when nothing is wanted either.
    assert written({})["healthy"] is False


def change(path: list[Any], value: Any) -> Any:
    app = application()
    item = app
    for key in path[:-1]:
        item = item[key]
    item[path[-1]] = value
    return app


@pytest.mark.parametrize(
    "app",
    [
        change(["status", "sync", "status"], "OutOfSync"),
        change(["status", "health", "status"], "Progressing"),
        # The smoke test after the sync runs, or it has failed.
        change(["status", "operationState", "phase"], "Running"),
        change(["status", "operationState", "phase"], "Failed"),
        # Only a whole sync leaves an entry, so here the smoke test never ran.
        change(["status", "history"], [{"source": source(OLD)}]),
        change(["status", "history"], [{"source": source(NEW, "chart-0")}]),
        change(["status", "history"], []),
        change(["status", "history"], None),
        change(["status"], None),
        # Another release is wanted than the one that runs.
        application(OLD),
        change(["spec", "source", "helm", "parameters"], []),
    ],
)
def test_an_unfinished_deployment_is_not_healthy(app: Any) -> None:
    found = written(app, pod(f"{IMAGE}@{NEW}"))
    assert found["digests"] == [NEW] and found["healthy"] is False


@pytest.mark.parametrize("phase", ["Failed", "Error"])
def test_a_failure_of_another_release_does_not_count(phase: str) -> None:
    def after(result: Any) -> Any:
        state = {"phase": phase, "syncResult": result}
        app = change(["status", "operationState"], state)
        return written(app, pod(f"{IMAGE}@{NEW}"))["healthy"]

    # OLD failed before it applied anything, and the way back left nothing to sync.
    assert after({"source": source(OLD)}) is True
    assert after({"source": source(NEW)}) is False
    assert after({}) is False
    assert after(None) is False


def test_two_wanted_digests_are_unclear() -> None:
    app = application()
    for item in (app["spec"]["source"], app["status"]["history"][-1]["source"]):
        parameters = item["helm"]["parameters"]
        parameters.append({"name": rp.DIGEST_PARAMETER, "value": OLD})
    assert written(app, pod(f"{IMAGE}@{NEW}"))["healthy"] is False


def test_an_image_without_a_digest_or_too_many_pods_give_no_report() -> None:
    with pytest.raises(rp.Unclear, match="without a digest"):
        written(application(), pod(f"{IMAGE}:latest"))
    api = FakeApi(application(), pod(f"{IMAGE}@{NEW}"), more="x")
    with pytest.raises(rp.Unclear, match="too many pods"):
        rp.report(api, "user-service", "test", 1)


# --------------------------------------------------------------------- the rounds


def test_an_old_report_never_outlives_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    target = tmp_path / "platform/release/user-service.json"
    api = FakeApi(application(), pod(f"{IMAGE}@{NEW}"))
    rp.update(api, "user-service", "test", target)
    assert json.loads(target.read_text())["healthy"] is True
    assert [item.name for item in target.parent.iterdir()] == [target.name]
    assert signal.getitimer(signal.ITIMER_REAL) == (0, 0)
    api.pods = (pod(f"{IMAGE}:latest"),)
    rp.update(api, "user-service", "test", target)
    assert not target.exists()
    err = capsys.readouterr().err
    assert "user-service: written" in err
    assert "no report (Unclear: a pod names its image without a digest)" in err

    # A server that answers slowly for ever ends with the round.
    monkeypatch.setattr(rp, "ROUND_SECONDS", 0.05)
    monkeypatch.setattr(api, "get", lambda *_args, **_query: time.sleep(5))
    began = time.monotonic()
    rp.update(api, "user-service", "test", target)
    assert time.monotonic() - began < 2 and "TimeoutError" in capsys.readouterr().err


def test_a_start_removes_the_report_of_the_container_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = tmp_path / "platform/release/user-service.json"
    old.parent.mkdir(parents=True)
    old.write_text("old")
    seen: list[Any] = []

    def update(api: Any, service: str, env: str, target: Path, tenant: str) -> None:
        assert not old.exists()
        seen.append((api, service, env, target, tenant))

    monkeypatch.setattr(rp, "Api", lambda host, port: (host, port))
    monkeypatch.setattr(rp, "update", update)
    slept: list[int] = []

    def sleep(seconds: int) -> None:
        slept.append(seconds)
        if len(slept) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(rp.time, "sleep", sleep)
    environ = {
        "REPORT_SERVICES": "user-service api-gateway-service=api-gateway",
        "REPORT_ENVIRONMENT": "test",
        "REPORT_INTERVAL_SECONDS": "30",
        "KUBERNETES_SERVICE_HOST": "10.43.0.1",
        "KUBERNETES_SERVICE_PORT": "443",
    }
    rp.main(environ, rounds=1, public=tmp_path)
    api, gateway = ("10.43.0.1", 443), old.with_name("api-gateway-service.json")
    assert seen == [
        (api, "user-service", "test", old, "user-service"),
        (api, "api-gateway-service", "test", gateway, "api-gateway"),
    ]
    # Without a number of rounds it never ends by itself.
    with pytest.raises(KeyboardInterrupt):
        rp.main(environ, public=tmp_path)
    assert slept == [30] * 3


# ------------------------------------------------------------------------ the API


class Connection:
    """Records one request; ``status`` and ``body`` are the answer."""

    seen: list[tuple[str, str, dict[str, str]]] = []
    status, body, closed = 200, b"{}", 0

    def __init__(self, host: str, port: int, timeout: int, context: Any) -> None:
        assert (host, port, timeout) == ("10.43.0.1", 443, rp.TIMEOUT_SECONDS)
        assert context == "tls"

    def request(self, method: str, url: str, headers: dict[str, str]) -> None:
        Connection.seen.append((method, url, headers))

    def getresponse(self) -> Any:
        return self

    def read(self, size: int) -> bytes:
        return Connection.body[:size]

    def close(self) -> None:
        Connection.closed += 1


def test_the_api_is_only_read_with_a_fresh_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def context(cafile: str) -> str:
        assert cafile == str(tmp_path / "ca.crt")
        return "tls"

    monkeypatch.setattr(ssl, "create_default_context", context)
    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(rp, "MAX_ANSWER_BYTES", 12)
    api = rp.Api("10.43.0.1", 443, tmp_path)
    for token in ("first", "second"):
        (tmp_path / "token").write_text(f"{token}\n", encoding="ascii")
        assert api.get("/a", limit=5) == {}
    assert [item[0] for item in Connection.seen] == ["GET", "GET"]
    assert parse_qs(urlsplit(Connection.seen[0][1]).query) == {"limit": ["5"]}
    tokens = [item[2]["Authorization"] for item in Connection.seen]
    assert tokens == ["Bearer first", "Bearer second"]
    for status, body in ((302, b"{}"), (403, b"secret"), (200, b"{" + b" " * 20)):
        monkeypatch.setattr(Connection, "status", status)
        monkeypatch.setattr(Connection, "body", body)
        with pytest.raises(rp.Unclear, match=f"^the API server answers {status}$"):
            api.get("/a")
    assert Connection.closed == 5


# -------------------------------------------------------------------- the add-on


def test_it_is_on_in_both_and_agrees_with_the_reader() -> None:
    base = load("platform/addons/release-report/values.yaml")
    assert base["enabled"] is False
    for env, host in reader.HOSTS.items():
        values = load(f"platform/addons/release-report/values-{env}.yaml")
        assert values["enabled"] is True and values["host"] == host
        assert values["environment"] == env
        assert tuple(values["services"]) == NAMED[env]
        # The Role in `argocd` names exactly the Applications that the reporter reads.
        argocd = load(f"platform/addons/argocd/values-{env}.yaml")["argo-cd"]
        assert argocd["releaseReport"]["applications"] == [
            f"{TENANTS.get(name, name)}-{env}" for name in NAMED[env]
        ]
    assert base["tenants"] == TENANTS
    # Two rounds may fail before a reader calls the report out of date.
    assert 3 * base["intervalSeconds"] <= reader.MAX_AGE
    assert 2 * rp.TIMEOUT_SECONDS <= rp.ROUND_SECONDS < base["intervalSeconds"]


def test_its_rights_reach_only_the_pods_of_the_services() -> None:
    pins = load("platform/rbac/release-report.yaml")
    for env in ("test", "prod"):
        roles = [item for item in pins[env] if item["kind"] == "Role"]
        end = "" if env == "prod" else "-test"
        assert sorted(item["metadata"]["namespace"] for item in roles) == sorted(
            f"{TENANTS.get(name, name)}{end}" for name in NAMED[env]
        )
        assert [item["rules"] for item in roles] == [
            [{"apiGroups": [""], "resources": ["pods"], "verbs": ["list"]}]
        ] * len(NAMED[env])
    assert "release-report" not in pt.ADDON_CLUSTER_KINDS


def test_the_pins_are_the_images_of_the_chart() -> None:
    values = load("platform/addons/release-report/values.yaml")
    pins = load("platform/versions.yaml")["addons"]["release-report"]["images"]
    got = [
        (values[key]["repository"], values[key]["tag"], values[key]["digest"])
        for key in ("image", "reporterImage")
    ]
    assert sorted(got) == [(i["name"], i["tag"], i["digest"]) for i in pins]
    version = re.search(r"appVersion: (\S+)", (ADDON / "Chart.yaml").read_text())
    assert version is not None and version[1] == got[0][1]
