"""Write which image digest each service runs, for the release automation.

Runs in the container ``reporter`` of the add-on ``release-report``, with the standard
library only (docs/release-report.md). It asks the Kubernetes API for one Application by
its name and for the pods of one namespace per service, and replaces one JSON file. The
file is public. So it holds only the names below, digests, one yes or no and a time,
never a message of the cluster. When anything is unclear there is no file.
"""

import http.client
import json
import os
import re
import signal
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

SECRETS = Path("/var/run/secrets/release-report")
# The folder that the server publishes, and the path of a report in it.
PUBLIC = Path("/report")
REPORT = "platform/release/{service}.json"
# Touched after every round, also after one without an answer. The probes read its age,
# so a new pod gets no request before it has tried to write each report.
ALIVE = ".alive"
SCHEMA = 1
TIMEOUT_SECONDS = 5
ROUND_SECONDS = 20
MAX_ANSWER_BYTES = 8 * 1024 * 1024
MAX_PODS = 500
REGISTRY = "ghcr.io/vilnacrm-org"
DIGEST_PARAMETER = "vilna-service.image.digest"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class Unclear(Exception):
    """The state of a service cannot be read; the text is for the log of the pod."""


def dig(item, *keys):
    """Return a nested value, or None when a level is missing."""
    for key in keys:
        item = item.get(key) if isinstance(item, dict) else None
    return item


class Api:
    """Sends GET requests to the API server of the cluster, and nothing else."""

    def __init__(self, host, port, secrets=SECRETS):
        self.host, self.port, self.secrets = host, port, secrets
        self.context = ssl.create_default_context(cafile=str(secrets / "ca.crt"))

    def get(self, path, **query):
        """Return the JSON object of one GET request; never follows a redirect."""
        # Read each time: the kubelet replaces the token before it expires.
        token = (self.secrets / "token").read_text(encoding="ascii").strip()
        connection = http.client.HTTPSConnection(
            self.host, self.port, timeout=TIMEOUT_SECONDS, context=self.context
        )
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        try:
            connection.request("GET", f"{path}?{urlencode(query)}", headers=headers)
            answer = connection.getresponse()
            body = answer.read(MAX_ANSWER_BYTES + 1)
        finally:
            connection.close()
        if answer.status != 200 or len(body) > MAX_ANSWER_BYTES:
            raise Unclear(f"the API server answers {answer.status}")
        return json.loads(body)


def artifacts(source):
    """Return the digests of the chart and the image that a source of Argo CD names."""
    parameters = dig(source, "helm", "parameters") or []
    images = [p.get("value") for p in parameters if p.get("name") == DIGEST_PARAMETER]
    return dig(source, "targetRevision"), images


def operated(state, wanted):
    """Return whether the last operation leaves the wanted release in order.

    A release that failed before it applied anything stays the last operation after the
    way back: Argo CD finds nothing to sync then, and starts no operation.
    """
    if dig(state, "phase") in ("Failed", "Error"):
        source = dig(state, "syncResult", "source")
        return bool(source) and artifacts(source) != wanted
    return dig(state, "phase") == "Succeeded"


def finished(app):
    """Return the image digest of the wanted release when its deployment ended well.

    Argo CD writes an entry of ``history`` only after a whole sync that succeeded, with
    its smoke test (PostSync). A sync of single resources skips that test and leaves no
    entry, so the last entry must be the wanted release.
    """
    status = app.get("status") or {}
    wanted = artifacts(dig(app, "spec", "source"))
    history = status.get("history") or [{}]
    done = (
        dig(status, "sync", "status") == "Synced"
        and dig(status, "health", "status") == "Healthy"
        and operated(status.get("operationState"), wanted)
        and artifacts(history[-1].get("source")) == wanted
    )
    return wanted[1][0] if done and len(wanted[1]) == 1 else None


def of_job(pod):
    """Return whether a Job made the pod: it ends by itself and serves nobody."""
    owners = dig(pod, "metadata", "ownerReferences") or []
    return any(owner.get("kind") == "Job" for owner in owners)


def digests(pods, repository):
    """Return the digests of the image of the service in its pods that have not ended.

    A pod that starts or stops counts too.
    """
    found = set()
    for pod in pods:
        if of_job(pod) or dig(pod, "status", "phase") in ("Succeeded", "Failed"):
            continue
        for container in dig(pod, "spec", "containers") or []:
            name, _, digest = container.get("image", "").partition("@")
            if name.partition(":")[0] != repository:
                continue
            if not DIGEST.fullmatch(digest):
                raise Unclear("a pod names its image without a digest")
            found.add(digest)
    return sorted(found)


def report(api, service, environment, now, tenant=None):
    """Return the report about one service.

    ``service`` is the repository, which names the image. The namespace and the
    Application have the name of the ``tenant``, which differs only for the gateway.
    """
    tenant = tenant or service
    namespace = tenant if environment == "prod" else f"{tenant}-{environment}"
    app = api.get(
        "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications/"
        f"{tenant}-{environment}"
    )
    pods = api.get(f"/api/v1/namespaces/{namespace}/pods", limit=MAX_PODS)
    if dig(pods, "metadata", "continue"):
        raise Unclear("there are too many pods")
    running = digests(pods.get("items") or [], f"{REGISTRY}/{service}")
    return {
        "schema": SCHEMA,
        "service": service,
        "environment": environment,
        "written": int(now),
        "digests": running,
        "healthy": running == [finished(app)],
    }


def write(document, target):
    """Replace the file in one step, so a reader never gets half of it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    hidden = target.with_name(f".{target.name}")
    hidden.write_text(json.dumps(document) + "\n", encoding="ascii")
    os.replace(hidden, target)


def stop(_number, _frame):
    """End a round that takes too long, also in the middle of a slow answer."""
    raise TimeoutError


def update(api, service, environment, target, tenant=None):
    """Write one report, or remove the old one when the state is unclear."""
    signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, ROUND_SECONDS)
    try:
        write(report(api, service, environment, time.time(), tenant), target)
        print(f"{service}: written", file=sys.stderr, flush=True)
    except Exception as error:  # No report is right whatever went wrong.
        target.unlink(missing_ok=True)
        text = f"{service}: no report ({type(error).__name__}: {error})"
        print(text, file=sys.stderr, flush=True)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main(environ, rounds=None, public=PUBLIC):
    """Write the reports again and again; ``rounds`` ends the loop in a test."""
    # `<repository>`, or `<repository>=<tenant>` when the tenant has another name.
    pairs = [item.partition("=") for item in environ["REPORT_SERVICES"].split()]
    tenants = {name: tenant or name for name, _, tenant in pairs}
    targets = {name: public / REPORT.format(service=name) for name in tenants}
    # The volume outlives a crash of this container: never serve the report before it.
    for target in targets.values():
        target.unlink(missing_ok=True)
    api = Api(
        environ["KUBERNETES_SERVICE_HOST"], int(environ["KUBERNETES_SERVICE_PORT"])
    )
    while rounds is None or rounds > 0:
        for service, target in targets.items():
            environment = environ["REPORT_ENVIRONMENT"]
            update(api, service, environment, target, tenants[service])
        (public / ALIVE).touch()
        rounds = None if rounds is None else rounds - 1
        time.sleep(int(environ["REPORT_INTERVAL_SECONDS"]))


if __name__ == "__main__":  # pragma: no cover
    main(os.environ)
