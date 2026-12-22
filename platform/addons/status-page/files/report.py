"""Write one plain text report about the platform (docs/status-page.md).

Runs in the container ``reporter`` of the add-on ``status-page``, with the standard
library only. It sends a fixed set of GET requests to the Kubernetes API, prints a few
chosen fields of each answer and replaces one file. It reads no Secret and no ConfigMap,
never prints a whole object, and takes no input from the reader of the page.
"""

import http.client
import ipaddress
import json
import os
import re
import ssl
import sys
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

SECRETS = Path("/var/run/secrets/status-page")
REPORT = Path("/report/index.txt")
TIMEOUT_SECONDS = 10
MAX_ANSWER_BYTES = 8 * 1024 * 1024
MAX_REPORT_CHARS = 3 * 1024 * 1024
MAX_LINE_CHARS = 400
MAX_RAW_CHARS = 2000
MAX_LOG_BYTES = 32 * 1024
MAX_ITEMS = 500
MAX_EVENTS = 30
ARGO = "argoproj.io/v1alpha1"
GATEWAY = "gateway.networking.k8s.io/v1"
TBILISI = timezone(timedelta(hours=4))
HIDDEN = "[hidden]"

# What a line may show of a credential or a person. This is a best effort and no proof:
# Cloudflare Access is the control, logs are off by default, and services must not log
# such values. Every pattern takes linear time: repeats are bounded or cannot fail late.
QUOTE = r"\\{0,16}[\"']"
SEPARATOR = rf"(?:{QUOTE})?\s?[:=]\s?"
BLOCK = r"[A-Z0-9 ]{0,40}PRIVATE KEY"
SECRET_PATTERNS = (
    # A private key on one line, also when its first or last line is missing.
    (re.compile(rf"-----BEGIN {BLOCK}.*?(?:-----END {BLOCK}[-]*|$)"), HIDDEN),
    (re.compile(rf"^.*-----END {BLOCK}[-]*"), HIDDEN),
    (re.compile(r"eyJ[\w-]{5,}(?:\.[\w-]*){0,4}"), HIDDEN),
    (re.compile(r"(?:gh[a-z]_|github_pat_|xox[a-z]-|glpat-)[\w-]{10,}"), HIDDEN),
    (re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{12,}"), HIDDEN),
    (re.compile(r"(?i)(bearer|basic)\s[\w.~+/=-]{8,}"), rf"\1 {HIDDEN}"),
    (re.compile(rf"(?i)((?:cookies?|authorization){SEPARATOR}).*"), rf"\1{HIDDEN}"),
)
PERSON_PATTERNS = (
    (re.compile(r"://[^/\s@]+@"), f"://{HIDDEN}@"),
    (re.compile(r"\?[^\s\"']+"), f"?{HIDDEN}"),
    (re.compile(r"[\w.%+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+"), HIDDEN),
)
PAIR = re.compile(
    r"(?i)(?:password|passwd|secret|token|api[_-]?key|credential)[\w.-]{0,40}"
    + SEPARATOR
)
OPEN_QUOTE = re.compile(r"(\\{0,16})([\"'])")
BARE_VALUE = re.compile(r"[\[{].*|[^\s\"']*")
BASE64_LINE = re.compile(r"\s*[A-Za-z0-9+/]{40,}={0,2}\s*")
BASE64_REST = re.compile(r"\s*[A-Za-z0-9+/]+={0,2}\s*")
BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
NO_CAPITAL = re.compile(r"[^A-Z]+")
KEY_BEGIN = re.compile(rf"-----BEGIN {BLOCK}")
KEY_END = re.compile(rf"-----END {BLOCK}")
COLOUR = re.compile(r"\x1b\[[0-9;]*m")
ADDRESS = re.compile(
    r"(?<![\w.:])(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9A-Fa-f:]{0,40}:[0-9A-Fa-f:.]{1,40})"
)


def closing_quote(text, start, level, quote):
    """Return where a quoted value ends; a quote with more backslashes is inside it."""
    slashes = 0
    for place in range(start, len(text)):
        if text[place] == quote and slashes <= level:
            return place - slashes
        slashes = slashes + 1 if text[place] == "\\" else 0
    return len(text)


def value_end(text, start):
    """Return where the value that begins at ``start`` ends."""
    opened = OPEN_QUOTE.match(text, start)
    if opened:
        return closing_quote(text, opened.end(), len(opened[1]), opened[2])
    return BARE_VALUE.match(text, start).end()


def hide_pairs(text):
    """Hide the value after each name such as ``password``, also in escaped JSON."""
    parts, place = [], 0
    while found := PAIR.search(text, place):
        parts += [text[place : found.end()], HIDDEN]
        place = value_end(text, found.end())
    return "".join([*parts, text[place:]])


def hide_run(match):
    """Hide a long base64 run; keep a digest or a path, which has no capital."""
    text = match.group()
    return text if NO_CAPITAL.fullmatch(text) else HIDDEN


def hide_address(match):
    """Hide a public address, so no visitor is named; keep cluster addresses."""
    text = match.group()
    try:
        public = ipaddress.ip_address(text).is_global
    except ValueError:
        return text
    return "[address]" if public else text


def clean(value):
    """Return ``value`` as one printable ASCII line without credentials."""
    text = " ".join(str(value)[:MAX_RAW_CHARS].split())
    text = "".join(filter(str.isprintable, COLOUR.sub("", text)))
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    text = hide_pairs(text)
    for pattern, replacement in PERSON_PATTERNS:
        text = pattern.sub(replacement, text)
    text = BASE64_RUN.sub(hide_run, ADDRESS.sub(hide_address, text))
    text = text.encode("ascii", "backslashreplace").decode("ascii")
    return text if len(text) <= MAX_LINE_CHARS else f"{text[:MAX_LINE_CHARS]}..."


def clean_log(text):
    """Return the lines of a log without private keys.

    The log is the end of a longer one, so a key can begin before the first line. An end
    without a begin hides everything before it. Without both, a line that is only a long
    base64 run is hidden, and so are the base64 lines after it.
    """
    lines, inside, body = [], False, False
    for line in COLOUR.sub("", text).splitlines():
        begins, ends = bool(KEY_BEGIN.search(line)), bool(KEY_END.search(line))
        body = bool((BASE64_REST if body else BASE64_LINE).fullmatch(line))
        if not inside:
            if ends and not begins:
                lines.clear()
            lines.append(HIDDEN if any((begins, ends, body)) else clean(line))
        inside = (inside or begins) and not ends
    return lines


def dig(item, *keys):
    """Return a nested value, or None when a level is missing."""
    for key in keys:
        item = item.get(key) if isinstance(item, dict) else None
    return item


def fields(**values):
    """Return ``name=value`` pairs without the empty ones."""
    return " ".join(
        f"{name}={value}" for name, value in values.items() if value not in (None, "")
    )


def conditions(items):
    """Yield one line per condition: type, status, reason and message."""
    for item in items or []:
        shown = f"{item.get('type')}={item.get('status', '')}"
        yield f"    {shown} {item.get('reason', '')} {item.get('message', '')}"


def unhealthy(parts):
    """Yield the resources of an Application that are not Synced and Healthy."""
    for part in parts or []:
        health = dig(part, "health", "status")
        if part.get("status") == "Synced" and health in (None, "Healthy"):
            continue
        name = f"{part.get('kind')}/{part.get('namespace', '')}/{part.get('name')}"
        message = dig(part, "health", "message") or ""
        yield f"    {name} {part.get('status')} {health or ''} {message}"


def application(item):
    """Yield the sync and health state of an Argo CD Application."""
    status = item.get("status") or {}
    operation = status.get("operationState") or {}
    yield fields(
        sync=dig(status, "sync", "status"),
        health=dig(status, "health", "status"),
        revision=dig(status, "sync", "revision"),
        operation=operation.get("phase"),
        finished=operation.get("finishedAt"),
    )
    if operation.get("message"):
        yield f"    operation: {operation['message']}"
    for condition in status.get("conditions") or []:
        yield f"    {condition.get('type')}: {condition.get('message')}"
    yield from unhealthy(status.get("resources"))


def container_state(status):
    """Return the state of one container, and why it stopped the last time."""
    found = []
    for title, key in (("", "state"), ("last:", "lastState")):
        for name, detail in (status.get(key) or {}).items():
            code = detail.get("exitCode")
            exit_code = "" if code is None else f"exit={code}"
            text = (detail.get("reason", ""), exit_code, detail.get("message", ""))
            found.append(" ".join(filter(None, (title, name, *text))))
    return "; ".join(found)


def pod(item):
    """Yield the phase of a pod and the state of its containers."""
    status = item.get("status") or {}
    yield fields(
        phase=status.get("phase"),
        reason=status.get("reason"),
        started=status.get("startTime"),
    )
    if status.get("phase") not in ("Running", "Succeeded"):
        yield from conditions(status.get("conditions"))
    for key in ("initContainerStatuses", "containerStatuses"):
        for part in status.get(key) or []:
            state = fields(ready=part.get("ready"), restarts=part.get("restartCount"))
            yield f"    {part.get('name')}: {state} {container_state(part)}"


def deployment(item):
    """Yield the replica counts and the conditions of a Deployment."""
    status = item.get("status") or {}
    yield fields(
        wanted=dig(item, "spec", "replicas"),
        ready=status.get("readyReplicas", 0),
        updated=status.get("updatedReplicas", 0),
    )
    yield from conditions(status.get("conditions"))


def job(item):
    """Yield the result of a Job."""
    status = item.get("status") or {}
    yield fields(
        active=status.get("active"),
        succeeded=status.get("succeeded"),
        failed=status.get("failed"),
    )
    yield from conditions(status.get("conditions"))


def rollout(item):
    """Yield the phase and the canary step of a Rollout."""
    status = item.get("status") or {}
    yield fields(
        phase=status.get("phase"),
        step=status.get("currentStepIndex"),
        ready=status.get("readyReplicas", 0),
        aborted=status.get("abort"),
        message=status.get("message"),
    )
    yield from conditions(status.get("conditions"))


def analysis_run(item):
    """Yield the phase of an AnalysisRun and of each metric."""
    status = item.get("status") or {}
    yield fields(phase=status.get("phase"), message=status.get("message"))
    for metric in status.get("metricResults") or []:
        text = fields(phase=metric.get("phase"), message=metric.get("message"))
        yield f"    {metric.get('name')}: {text}"


def service(item):
    """Yield the type and the ports of a Service."""
    ports = dig(item, "spec", "ports") or []
    shown = ",".join(f"{part.get('port')}:{part.get('targetPort')}" for part in ports)
    yield fields(type=dig(item, "spec", "type"), ports=shown)


def gateway(item):
    """Yield the conditions of a Gateway and of its listeners."""
    status = item.get("status") or {}
    yield fields(gatewayClass=dig(item, "spec", "gatewayClassName"))
    yield from conditions(status.get("conditions"))
    for listener in status.get("listeners") or []:
        routes = listener.get("attachedRoutes")
        yield f"    listener {listener.get('name')} routes={routes}"
        yield from conditions(listener.get("conditions"))


def http_route(item):
    """Yield the hosts of an HTTPRoute and what each parent says about it."""
    yield fields(hosts=",".join(dig(item, "spec", "hostnames") or []))
    for parent in dig(item, "status", "parents") or []:
        yield f"    parent {dig(parent, 'parentRef', 'name')}"
        yield from conditions(parent.get("conditions"))


Kind = namedtuple("Kind", "name version plural describe")
# RBAC allows exactly these kinds; ``describe`` yields the lines of one object.
KINDS = (
    Kind("Deployment", "apps/v1", "deployments", deployment),
    Kind("Pod", "v1", "pods", pod),
    Kind("Job", "batch/v1", "jobs", job),
    Kind("Rollout", ARGO, "rollouts", rollout),
    Kind("AnalysisRun", ARGO, "analysisruns", analysis_run),
    Kind("Gateway", GATEWAY, "gateways", gateway),
    Kind("HTTPRoute", GATEWAY, "httproutes", http_route),
    Kind("Service", "v1", "services", service),
)
APPLICATION = Kind("Application", ARGO, "applications", application)
ANSWERS = {403: "not allowed", 404: "kind not installed"}


class ApiError(Exception):
    """A request that gave no usable answer; the text goes into the report."""


class Api:
    """Sends GET requests to the API server of the cluster, and nothing else."""

    def __init__(self, host, port, secrets=SECRETS):
        self.host, self.port, self.secrets = host, port, secrets
        self.context = ssl.create_default_context(cafile=str(secrets / "ca.crt"))

    def get(self, path, **query):
        """Return the body of one GET request; never follows a redirect."""
        # Read each time: the kubelet replaces the token before it expires.
        token = (self.secrets / "token").read_text(encoding="ascii").strip()
        connection = http.client.HTTPSConnection(
            self.host, self.port, timeout=TIMEOUT_SECONDS, context=self.context
        )
        try:
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, */*",
            }
            connection.request("GET", f"{path}?{urlencode(query)}", headers=headers)
            answer = connection.getresponse()
            body = answer.read(MAX_ANSWER_BYTES + 1)
        except (OSError, http.client.HTTPException) as error:
            raise ApiError(f"no answer: {type(error).__name__}") from None
        finally:
            connection.close()
        if answer.status != 200:
            raise ApiError(ANSWERS.get(answer.status, f"HTTP {answer.status}"))
        if len(body) > MAX_ANSWER_BYTES:
            raise ApiError("the answer is too large")
        return body.decode("utf-8", "replace")

    def items(self, version, namespace, plural):
        """Return the objects of one kind in one namespace."""
        group = "api" if version == "v1" else "apis"
        path = f"/{group}/{version}/namespaces/{namespace}/{plural}"
        try:
            found = json.loads(self.get(path, limit=MAX_ITEMS))
        except ValueError:
            raise ApiError("the answer is no JSON") from None
        return found.get("items") or []


def object_lines(api, namespace, kind):
    """Yield the lines of every object of one kind."""
    try:
        items = api.items(kind.version, namespace, kind.plural)
    except ApiError as error:
        yield f"{kind.name}: {error}"
        return
    if not items:
        yield f"{kind.name}: none"
    for item in items:
        first, *rest = kind.describe(item)
        yield f"{kind.name} {dig(item, 'metadata', 'name')}: {first}"
        yield from rest


def event_time(item):
    """Return when an event was seen last, as sortable text."""
    seen = item.get("lastTimestamp") or item.get("eventTime")
    return seen or dig(item, "metadata", "creationTimestamp") or ""


def event_lines(api, namespace):
    """Yield the newest events of a namespace, the newest first."""
    try:
        items = api.items("v1", namespace, "events")
    except ApiError as error:
        yield f"Events: {error}"
        return
    yield f"Events: {len(items)}, the newest {MAX_EVENTS}:"
    for item in sorted(items, key=event_time, reverse=True)[:MAX_EVENTS]:
        about = item.get("involvedObject") or {}
        target = f"{about.get('kind')}/{about.get('name')}"
        text = f"{item.get('type')} {item.get('reason')} {target}"
        yield f"  {event_time(item)} {text}: {item.get('message')}"


def container_runs(item):
    """Yield name and run of every container; a restart adds the run before it."""
    for key in ("initContainerStatuses", "containerStatuses"):
        for part in dig(item, "status", key) or []:
            if part.get("restartCount"):
                yield part["name"], True
            yield part["name"], False


def container_log(api, path, name, previous, lines):
    """Return the last lines of one run of a container as report lines."""
    query = {"container": name, "tailLines": lines, "limitBytes": MAX_LOG_BYTES}
    if previous:
        query["previous"] = "true"
    try:
        return [f"    {line}" for line in clean_log(api.get(f"{path}/log", **query))]
    except ApiError as error:
        return [f"    {error}"]


def log_lines(api, namespace, lines):
    """Yield the last log lines of every container, and of the run before a restart."""
    try:
        items = api.items("v1", namespace, "pods")
    except ApiError as error:
        yield f"Logs: {error}"
        return
    for item in items:
        name = dig(item, "metadata", "name")
        path = f"/api/v1/namespaces/{namespace}/pods/{name}"
        for container, previous in container_runs(item):
            which = "the run before" if previous else "now"
            yield f"Log {name} {container}, {which}:"
            yield from container_log(api, path, container, previous, lines)


def log_part(api, namespaces, lines):
    """Yield the logs of all namespaces; 0 lines means that logs are off."""
    if not lines:
        yield from ("", "== Logs are off (docs/status-page.md)")
        return
    for namespace in namespaces:
        yield from ("", f"== Logs of {namespace}")
        yield from log_lines(api, namespace, lines)


def report(api, namespaces, log_tail, now):
    """Return the whole report as text."""
    local = now.astimezone(TBILISI)
    lines = [
        "VilnaCRM platform status, TEST cluster",
        f"Written {local:%Y-%m-%d %H:%M:%S} Tbilisi ({now:%H:%M:%S} UTC).",
        "Internal: it may hold personal data. Do not copy it to a public place.",
        "",
        "== Applications",
    ]
    lines += map(clean_line, object_lines(api, "argocd", APPLICATION))
    for namespace in namespaces:
        lines += ["", f"== {namespace}"]
        for kind in KINDS:
            lines += map(clean_line, object_lines(api, namespace, kind))
        lines += map(clean_line, event_lines(api, namespace))
    lines += log_part(api, namespaces, log_tail)
    text = "\n".join(lines)
    if len(text) > MAX_REPORT_CHARS:
        text = f"{text[:MAX_REPORT_CHARS]}\n[the report is cut here]"
    return f"{text}\n"


def clean_line(line):
    """Clean a line and keep its indentation."""
    return " " * (len(line) - len(line.lstrip(" "))) + clean(line)


def write(text, target=REPORT):
    """Replace the report in one step, so a reader never gets half of it."""
    hidden = target.with_name(f".{target.name}")
    hidden.write_text(text, encoding="ascii", errors="backslashreplace")
    os.replace(hidden, target)


def main(environ, rounds=None):
    """Write a report again and again; ``rounds`` ends the loop in a test."""
    api = Api(
        environ["KUBERNETES_SERVICE_HOST"], int(environ["KUBERNETES_SERVICE_PORT"])
    )
    namespaces = environ["STATUS_NAMESPACES"].split()
    log_tail = int(environ["STATUS_LOG_LINES"])
    pause = int(environ["STATUS_INTERVAL_SECONDS"])
    while rounds is None or rounds > 0:
        write(report(api, namespaces, log_tail, datetime.now(timezone.utc)))
        print("report written", file=sys.stderr, flush=True)
        rounds = None if rounds is None else rounds - 1
        time.sleep(pause)


if __name__ == "__main__":  # pragma: no cover
    main(os.environ)
