"""Copy one certificate Secret from ``cert-manager`` into the own namespace.

The same file as in the add-ons kafka and valkey, with one label more: with it the
operator loads a renewed certificate into the running servers. cert-manager writes only
into its own namespace, and the account of this Job may read exactly one Secret there.
The write is a server-side apply: for it the API server checks the name also when it
creates, so the account can write no other Secret here. Nothing of the content is ever
printed.
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
LABELS = {"cnpg.io/reload": "true"}
KEYS = ("ca.crt", "tls.crt", "tls.key")
TIMEOUT_SECONDS = 20

Connect = Callable[[], http.client.HTTPConnection]


class CopyError(Exception):
    """The copy failed; the message names no content."""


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
    """Send one request and return the object of the answer."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/apply-patch+yaml"
    client = connect()
    try:
        text = None if body is None else json.dumps(body)
        client.request(method, path, body=text, headers=headers)
        answer = client.getresponse()
        data = answer.read()
    except OSError as exc:
        raise CopyError(f"{method} {path}: {type(exc).__name__}") from exc
    finally:
        client.close()
    if answer.status not in (200, 201):
        raise CopyError(f"{method} {path}: status {answer.status}")
    return json.loads(data)


def certificate(source: Any) -> dict[str, str]:
    """Return the three files of the certificate, still encoded."""
    data = source.get("data") or {}
    missing = [key for key in KEYS if not data.get(key)]
    if missing:
        raise CopyError(f"the certificate has no {', '.join(missing)} yet")
    return {key: data[key] for key in KEYS}


def copy(connect: Connect, token: str, source: str, target: str, name: str) -> None:
    """Copy the Secret ``name`` from the namespace ``source`` to ``target``."""
    path = "/api/v1/namespaces/{}/secrets/{}"
    found = request(connect, token, "GET", path.format(source, name))
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "kubernetes.io/tls",
        "metadata": {"name": name, "namespace": target, "labels": LABELS},
        "data": certificate(found),
    }
    where = f"{path.format(target, name)}?fieldManager=tls-copy&force=true"
    request(connect, token, "PATCH", where, secret)


def main(connect: Connect = connection) -> int:
    """Copy the Secret that the environment names."""
    token = (ACCOUNT / "token").read_text(encoding="utf-8").strip()
    target = (ACCOUNT / "namespace").read_text(encoding="utf-8").strip()
    source, name = os.environ["SOURCE_NAMESPACE"], os.environ["SECRET_NAME"]
    try:
        copy(connect, token, source, target, name)
    except CopyError as exc:
        print(f"tls-copy: {exc}", file=sys.stderr)
        return 1
    print(f"tls-copy: the certificate in {target} is up to date")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
