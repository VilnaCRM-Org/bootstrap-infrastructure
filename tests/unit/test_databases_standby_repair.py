"""The Job that asks the operator to rebuild one broken standby."""

from __future__ import annotations

import copy
import http.client
import json
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "platform/addons/databases"
SCRIPT = ADDON / "files/standby-repair.py"

# Not an import: that would leave a __pycache__ in a chart whose content is pinned.
sr: Any = types.ModuleType("standby_repair")
exec(compile(SCRIPT.read_text("utf-8"), str(SCRIPT), "exec"), sr.__dict__)  # noqa: S102  # nosec B102

VOLUME = "01234567-89ab-cdef-0123-456789abcdef"
CLAIM = "/api/v1/namespaces/databases/persistentvolumeclaims/pg-1"
POD = "/api/v1/namespaces/databases/pods/pg-1"
CLUSTER = "/apis/postgresql.cnpg.io/v1/namespaces/databases/clusters/pg"


def ago(seconds: int) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def broken() -> dict[str, Any]:
    """The state of prod on 2026-12-30."""
    good = [
        {"type": kind, "status": "True"}
        for kind in ("ContinuousArchiving", "LastBackupSucceeded")
    ]
    return {
        CLAIM: {"metadata": {"uid": VOLUME}},
        POD: {
            "metadata": {"uid": "pod-uid", "resourceVersion": "7", "annotations": {}},
            "status": {
                "conditions": [
                    {
                        "type": "Ready",
                        "status": "False",
                        "lastTransitionTime": ago(7200),
                    }
                ]
            },
        },
        CLUSTER: {
            "spec": {"instances": 3},
            "status": {
                "currentPrimary": "pg-2",
                "targetPrimary": "pg-2",
                "instanceNames": ["pg-1", "pg-2", "pg-3"],
                "instancesStatus": {
                    "healthy": ["pg-2", "pg-3"],
                    "replicating": ["pg-1"],
                },
                "conditions": good,
            },
        },
    }


class Api:
    """The API server: objects by path, and every write that arrives."""

    def __init__(self, objects: dict[str, Any], patch_status: int = 200) -> None:
        self.objects, self.patch_status = objects, patch_status
        self.writes: list[tuple[str, str, Any, str]] = []
        self.status, self.body = 0, b""

    def __call__(self) -> Any:
        return self

    def request(self, method: str, path: str, body: Any, headers: Any) -> None:
        assert headers["Authorization"] == "Bearer pod-token"
        found = self.objects.get(path)
        if isinstance(found, Exception):
            raise found
        if method != "GET":
            sent = json.loads(body)
            self.writes.append((method, path, sent, headers["Content-Type"]))
            self.status, self.body = self.patch_status, b"{}"
        else:
            self.status = 200 if found is not None else 404
            self.body = json.dumps(found).encode()

    def getresponse(self) -> Any:
        return self

    def read(self) -> bytes:
        return self.body

    def close(self) -> None:
        """Nothing is open."""


@pytest.fixture(autouse=True)
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "token").write_text("pod-token\n", encoding="utf-8")
    (tmp_path / "namespace").write_text("databases", encoding="utf-8")
    monkeypatch.setattr(sr, "ACCOUNT", tmp_path)
    monkeypatch.setenv("INSTANCE", "pg-1")
    monkeypatch.setenv("VOLUME_UID", VOLUME)
    return tmp_path


def test_it_marks_exactly_the_pod_that_it_has_checked(capsys: Any) -> None:
    api = Api(broken())
    assert sr.main(api) == 0
    assert api.writes == [
        (
            "PATCH",
            POD,
            {
                "metadata": {
                    "uid": "pod-uid",
                    "resourceVersion": "7",
                    "annotations": {"alpha.cnpg.io/unrecoverable": "true"},
                }
            },
            "application/merge-patch+json",
        )
    ]
    assert "the operator rebuilds pg-1" in capsys.readouterr().out


def change(path: str, *keys: str, value: Any) -> dict[str, Any]:
    objects = copy.deepcopy(broken())
    if not keys:
        objects[path] = value
        return objects
    target = objects[path]
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value
    return objects


def ready(status: str, **more: str) -> list[dict[str, str]]:
    return [{"type": "Ready", "status": status, **more}]


@pytest.mark.parametrize(
    ("objects", "why"),
    [
        (
            change(CLAIM, "metadata", "uid", value="new"),
            "broken volume of pg-1 is gone",
        ),
        (change(CLAIM, value=None), "broken volume of pg-1 is gone"),
        (change(POD, "status", "conditions", value=ready("True")), "pg-1 is ready"),
        (
            change(POD, "metadata", "annotations", value={sr.MARK: "true"}),
            "pg-1 is marked already",
        ),
    ],
)
def test_it_never_touches_a_rebuilt_or_working_standby(
    objects: dict[str, Any], why: str, capsys: Any
) -> None:
    api = Api(objects)
    assert sr.main(api) == 0
    assert not api.writes
    out = capsys.readouterr().out
    assert "nothing to do" in out and why in out


@pytest.mark.parametrize(
    ("objects", "why"),
    [
        (change(POD, value=None), "there is no Pod pg-1"),
        (change(POD, "status", "conditions", value=None), "not known since when"),
        (
            change(
                POD,
                "status",
                "conditions",
                value=ready("False", lastTransitionTime=ago(60)),
            ),
            "seconds only",
        ),
        (change(CLUSTER, value=None), "the primary is changing or not known"),
        (
            change(CLUSTER, "status", "targetPrimary", value="pg-3"),
            "primary is changing",
        ),
        (
            change(
                CLUSTER,
                "status",
                value={"currentPrimary": "pg-1", "targetPrimary": "pg-1"},
            ),
            "pg-1 is the primary",
        ),
        (
            change(CLUSTER, "status", "instanceNames", value=["pg-1", "pg-2"]),
            "not the expected ones",
        ),
        (
            change(CLUSTER, "status", "instanceNames", value=["pg-2", "pg-3", "pg-4"]),
            "not the expected ones",
        ),
        (
            change(CLUSTER, "status", "instancesStatus", value={"healthy": ["pg-2"]}),
            "not healthy: pg-3",
        ),
        (change(CLUSTER, "status", "instancesStatus", value=None), "pg-2, pg-3"),
        (change(CLUSTER, "status", "conditions", value=[]), "ContinuousArchiving"),
        (change(CLUSTER, value=ConnectionRefusedError()), "ConnectionRefusedError"),
    ],
)
def test_it_stops_when_a_rebuild_is_not_safe(
    objects: dict[str, Any], why: str, capsys: Any
) -> None:
    api = Api(objects)
    assert sr.main(api) == 1
    assert not api.writes
    err = capsys.readouterr().err
    assert why in err and "pod-token" not in err


def test_a_pod_that_changed_after_the_checks_is_an_error(capsys: Any) -> None:
    assert sr.main(Api(broken(), patch_status=409)) == 1
    assert f"PATCH {POD}: status 409" in capsys.readouterr().err


def test_the_connection_trusts_only_the_authority_of_the_cluster(
    account: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        sr.ssl, "create_default_context", lambda cafile: seen.update(cafile=cafile)
    )
    monkeypatch.setattr(
        http.client, "HTTPSConnection", lambda host, port, **more: (host, port)
    )
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "kubernetes.example")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")
    assert sr.connection() == ("kubernetes.example", 443)
    assert seen == {"cafile": str(account / "ca.crt")}


def test_only_prod_may_repair() -> None:
    for name in ("values", "values-local", "values-test"):
        text = (ADDON / f"{name}.yaml").read_text(encoding="utf-8")
        found = yaml.safe_load(text).get("standbyRepair") or {}
        assert not found.get("instance"), name
