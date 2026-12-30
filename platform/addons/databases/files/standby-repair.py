"""Ask the operator to rebuild one broken standby (docs/databases.md).

It only sets the annotation ``alpha.cnpg.io/unrecoverable`` on one Pod. CloudNativePG
then deletes the Pod with its volume and clones a new standby from the primary, and
refuses to do so for a primary. The new instance has the old name, so the UID of the
broken volume tells them apart: with another volume there is nothing to do, however
often this runs.
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
MARK = "alpha.cnpg.io/unrecoverable"
CLUSTER = "pg"
# A standby that has just started may still come back by itself.
MINIMUM_SECONDS = 1800
TIMEOUT_SECONDS = 20

Connect = Callable[[], http.client.HTTPConnection]
Call = Callable[..., Any]


class RepairError(Exception):
    """It is not safe to rebuild now."""


class NothingToDoError(Exception):
    """The broken volume is gone, or the standby works."""


def connection() -> http.client.HTTPConnection:
    """Open the API server with the certificate authority of the cluster."""
    context = ssl.create_default_context(cafile=str(ACCOUNT / "ca.crt"))
    host = os.environ["KUBERNETES_SERVICE_HOST"]
    port = int(os.environ["KUBERNETES_SERVICE_PORT"])
    return http.client.HTTPSConnection(
        host, port, timeout=TIMEOUT_SECONDS, context=context
    )


def request(
    connect: Connect, token: str, method: str, path: str, body: Any = None
) -> Any:
    """Send one request; return the object of the answer, or None when it has none."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/merge-patch+json"
    client = connect()
    try:
        text = None if body is None else json.dumps(body)
        client.request(method, path, body=text, headers=headers)
        answer = client.getresponse()
        data = answer.read()
    except OSError as exc:
        raise RepairError(f"{method} {path}: {type(exc).__name__}") from exc
    finally:
        client.close()
    if method == "GET" and answer.status == 404:
        return None
    if answer.status != 200:
        raise RepairError(f"{method} {path}: status {answer.status}")
    return json.loads(data)


def condition(item: Any, kind: str) -> dict[str, str]:
    """Return one condition of an object, empty when it has none."""
    found = item.get("status", {}).get("conditions") or []
    return next((entry for entry in found if entry["type"] == kind), {})


def check_cluster(cluster: Any, instance: str) -> None:
    """Stop unless every other instance is healthy and a backup is there."""
    status = (cluster or {}).get("status", {})
    primary = status.get("currentPrimary")
    if not primary or primary != status.get("targetPrimary"):
        raise RepairError("the primary is changing or not known")
    if instance == primary:
        raise RepairError(f"{instance} is the primary")
    names = set(status.get("instanceNames") or [])
    healthy = set((status.get("instancesStatus") or {}).get("healthy") or [])
    others = names - {instance}
    if instance not in names or len(names) != cluster["spec"]["instances"]:
        raise RepairError("the instances are not the expected ones")
    # With one standby fewer, the primary would be the only copy.
    if len(others) < 2 or not others <= healthy:
        raise RepairError(f"not healthy: {', '.join(sorted(others - healthy))}")
    for kind in ("ContinuousArchiving", "LastBackupSucceeded"):
        if condition(cluster, kind).get("status") != "True":
            raise RepairError(f"the condition {kind} is not True")


def check_pod(pod: Any, instance: str, now: datetime) -> None:
    """Stop unless the Pod has not been ready for a while."""
    if pod is None:
        raise RepairError(f"there is no Pod {instance}")
    if MARK in (pod["metadata"].get("annotations") or {}):
        raise NothingToDoError(f"{instance} is marked already")
    ready = condition(pod, "Ready")
    if ready.get("status") == "True":
        raise NothingToDoError(f"{instance} is ready")
    since = ready.get("lastTransitionTime")
    if not since:
        raise RepairError(f"it is not known since when {instance} is not ready")
    seconds = (now - datetime.fromisoformat(since)).total_seconds()
    if seconds < MINIMUM_SECONDS:
        raise RepairError(f"{instance} is not ready for {seconds:.0f} seconds only")


def repair(call: Call, namespace: str, instance: str, volume: str) -> None:
    """Mark the Pod of the broken standby after all checks."""
    core = f"/api/v1/namespaces/{namespace}"
    claim = call("GET", f"{core}/persistentvolumeclaims/{instance}")
    if claim is None or claim["metadata"]["uid"] != volume:
        raise NothingToDoError(f"the broken volume of {instance} is gone")
    path = f"{core}/pods/{instance}"
    pod = call("GET", path)
    check_pod(pod, instance, datetime.now(UTC))
    group = f"/apis/postgresql.cnpg.io/v1/namespaces/{namespace}"
    check_cluster(call("GET", f"{group}/clusters/{CLUSTER}"), instance)
    # The API server refuses the patch when the Pod is another one or has changed since.
    meta = {key: pod["metadata"][key] for key in ("uid", "resourceVersion")}
    call("PATCH", path, {"metadata": {**meta, "annotations": {MARK: "true"}}})


def main(connect: Connect = connection) -> int:
    """Rebuild the standby that the environment names."""
    token = (ACCOUNT / "token").read_text(encoding="utf-8").strip()
    namespace = (ACCOUNT / "namespace").read_text(encoding="utf-8").strip()
    instance, volume = os.environ["INSTANCE"], os.environ["VOLUME_UID"]

    def call(method: str, path: str, body: Any = None) -> Any:
        return request(connect, token, method, path, body)

    try:
        repair(call, namespace, instance, volume)
    except NothingToDoError as exc:
        print(f"standby-repair: nothing to do, {exc}")
        return 0
    except RepairError as exc:
        print(f"standby-repair: {exc}", file=sys.stderr)
        return 1
    print(f"standby-repair: the operator rebuilds {instance}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
