"""Write one plain text report about the platform (docs/status-page.md).

Runs in the container ``reporter`` of the add-on ``status-page``, with the standard
library only. It sends a fixed set of GET requests to the Kubernetes API and one to
vmalert, prints a few chosen fields of each answer and replaces one file. It reads no
Secret and no ConfigMap, never prints a whole object, and takes no input from the reader
of the page.
"""

import http.client
import ipaddress
import json
import os
import re
import signal
import ssl
import sys
import time
from collections import namedtuple
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from urllib.parse import urlencode

SECRETS = Path("/var/run/secrets/status-page")
REPORT = Path("/report/index.txt")
# One request may wait 5 seconds and a whole round 20, far less than the 60 seconds
# between two rounds, so a silent API server is on the page before the old report
# expires.
TIMEOUT_SECONDS = 5
ROUND_SECONDS = 20
# Argo CD compares every Application at least each 3 minutes (timeout.reconciliation
# 120s plus 60s jitter). After three missed turns its controller has stopped or hangs.
MAX_AGE = timedelta(minutes=10)
# vmalert runs each rule every 30 seconds (alert.evaluationInterval of the add-on
# `observability`). After ten missed runs the group has stopped, also without an error.
MAX_RULE_AGE = timedelta(minutes=5)
MAX_ANSWER_BYTES = 8 * 1024 * 1024
MAX_REPORT_CHARS = 3 * 1024 * 1024
MAX_LINE_CHARS = 400
MAX_RAW_CHARS = 2000
MAX_ITEMS = 500
MAX_EVENTS = 30
ARGO = "argoproj.io/v1alpha1"
GATEWAY = "gateway.networking.k8s.io/v1"
TBILISI = timezone(timedelta(hours=4))
HIDDEN = "[hidden]"
MISSING = "It ends early: what is missing below is unknown, not healthy."

# What a message may show of a credential or a person. This is a best effort and no
# proof: Cloudflare Access is the control. Every pattern takes linear time: repeats are
# bounded or cannot fail late.
QUOTE = r"\\{0,16}[\"']"
SEPARATOR = rf"(?:{QUOTE})?\s?(?:=>|:=|[:=]|%3[AD])\s?"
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
    # After the pairs, because the name of a pair can stand here: `basic: password: x`.
    (re.compile(r"(?i)(bearer|basic)[\s:=]{1,3}[\w.~+/=-]{8,}"), rf"\1 {HIDDEN}"),
    # A password may hold a slash or an at sign. `oci://host:5000/name@sha256:` is
    # an image.
    (
        re.compile(r"://(?:[^/\s@:]{0,100}:[^\s?\"']{1,200}|[^/\s@]+)@(?!sha256:)"),
        f"://{HIDDEN}@",
    ),
    (re.compile(r"\?[^\s\"']+"), f"?{HIDDEN}"),
    (re.compile(r"[\w.%+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+"), HIDDEN),
)
# Argo CD has a container `secret-init` and a Job `argocd-redis-secret-init`, which are
# not the names of a value. The characters are those of the end of a pod name.
INIT = (
    r"(?-i:(?<=(?<![\w.-])secret)-init: "
    r"|(?<=(?<![\w.-])argocd-redis-secret)-init(?:-[bcdf-hj-np-tv-xz24-9]{5})?: )"
)
PAIR = re.compile(
    rf"(?i)(?:password|passwd|passphrase|pwd|secret(?!{INIT})|token"
    rf"|(?:api|private)[_-]?key|credential)[\w.-]{{0,40}}{SEPARATOR}"
    # Not "secret is": "the secret is missing" is what a diagnosis needs.
    r"|(?:password|passwd|passphrase|pwd)\sis:?\s"
    r"(?!(?:missing|required|not|empty|expired|invalid|incorrect|wrong)(?:[\s.,;]|$))"
)
OPEN_QUOTE = re.compile(r"(\\{0,16})([\"'])")
BARE_VALUE = re.compile(r"[\[{].*|[^\s\"']*")
BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
NO_CAPITAL = re.compile(r"[^A-Z]+")
COLOUR = re.compile(r"\x1b\[[0-9;]*m")
ADDRESS_V6 = re.compile(r"(?<![0-9A-Za-z.])[0-9A-Fa-f:]{0,40}:[0-9A-Fa-f:.]{1,40}")
ADDRESS_V4 = re.compile(r"(?<![0-9A-Za-z.])\d{1,3}(?:\.\d{1,3}){3}")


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
        # The value can end in the name of the next pair, as in
        # `privateKey: password: x` and `pwd=a,password="x"`, or only look like one,
        # as in `password: Password1: denied`. Hide all of them.
        start = found.end()
        while (inner := PAIR.search(text, start)) and inner.start() < place:
            start = inner.end()
            if start >= place:
                place = value_end(text, start)
    return "".join([*parts, text[place:]])


def hide_run(match):
    """Hide a long base64 run; keep a digest or a path, which has no capital."""
    text = match.group()
    return text if NO_CAPITAL.fullmatch(text) else HIDDEN


def hide_address(match):
    """Hide a public address, so no visitor is named; keep cluster addresses."""
    text = match.group()
    # A word such as `add:` may stand before it, and a full stop or a port after it.
    for start in (0, text.find(":") + 1):
        for end in (len(text), len(text) - 1, text.rfind(":")):
            try:
                public = ipaddress.ip_address(text[start:end]).is_global
            except ValueError:
                continue
            return f"{text[:start]}[address]{text[end:]}" if public else text
    return text


def clean(value):
    """Return ``value`` as one printable ASCII line without credentials."""
    text = " ".join(str(value)[:MAX_RAW_CHARS].split())
    text = "".join(filter(str.isprintable, COLOUR.sub("", text)))
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    text = hide_pairs(text)
    for pattern, replacement in PERSON_PATTERNS:
        text = pattern.sub(replacement, text)
    for pattern in (ADDRESS_V6, ADDRESS_V4):
        text = pattern.sub(hide_address, text)
    text = BASE64_RUN.sub(hide_run, text)
    text = text.encode("ascii", "backslashreplace").decode("ascii")
    return text if len(text) <= MAX_LINE_CHARS else f"{text[:MAX_LINE_CHARS]}..."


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
    """Yield the resources of an Application that are not Synced and Healthy.

    Argo CD compares no hook with Git, so a hook has no sync status.
    """
    for part in parts or []:
        health = dig(part, "health", "status")
        status = part.get("status") or ("hook" if part.get("hook") else "unknown")
        if status in ("Synced", "hook") and health in (None, "Healthy"):
            continue
        name = f"{part.get('kind')}/{part.get('namespace', '')}/{part.get('name')}"
        message = dig(part, "health", "message") or ""
        yield f"    {name} {status} {health or ''} {message}"


def old_state(compared, now):
    """Return a warning when Argo CD has not compared the Application lately."""
    if not compared:
        return "WARNING: never compared by Argo CD, the state is unknown. "
    age = now - datetime.fromisoformat(compared)
    if age <= MAX_AGE:
        return ""
    minutes = int(age.total_seconds() // 60)
    return f"WARNING: OLD STATE, last compared by Argo CD {minutes} minutes ago. "


def application(now, item):
    """Yield the sync and health state of an Argo CD Application."""
    status = item.get("status") or {}
    operation = status.get("operationState") or {}
    yield old_state(status.get("reconciledAt"), now) + fields(
        sync=dig(status, "sync", "status"),
        health=dig(status, "health", "status"),
        compared=status.get("reconciledAt"),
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


def rollout(item):
    """Yield the phase, the step and the traffic of a Rollout, and its conditions."""
    status = item.get("status") or {}
    steps = dig(item, "spec", "strategy", "canary", "steps") or []
    yield fields(
        phase=status.get("phase"),
        step=f"{status.get('currentStepIndex', 0)}/{len(steps)}",
        canary_weight=dig(status, "canary", "weights", "canary", "weight"),
        wanted=dig(item, "spec", "replicas"),
        ready=status.get("readyReplicas", 0),
        stable=status.get("stableRS"),
        current=status.get("currentPodHash"),
        aborted=status.get("abort"),
    )
    if status.get("message"):
        yield f"    {status['message']}"
    yield from conditions(status.get("conditions"))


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
    parents = dig(item, "status", "parents")
    if not parents:
        yield "    WARNING: no Gateway has answered, so nothing serves this route"
    for parent in parents or []:
        yield f"    parent {dig(parent, 'parentRef', 'name')}"
        yield from conditions(parent.get("conditions"))


Kind = namedtuple("Kind", "name version plural describe")
# RBAC allows exactly these kinds; ``describe`` yields the lines of one object. The Role
# in ``argocd`` has the Applications instead of the kinds of the Gateway API.
KINDS = (
    Kind("Deployment", "apps/v1", "deployments", deployment),
    Kind("Pod", "v1", "pods", pod),
)
ROUTING = (
    Kind("Gateway", GATEWAY, "gateways", gateway),
    Kind("HTTPRoute", GATEWAY, "httproutes", http_route),
)
# Only the namespaces of the services have Rollouts.
ROLLOUTS = (Kind("Rollout", ARGO, "rollouts", rollout),)
ANSWERS = {403: "not allowed", 404: "kind not installed"}


class ApiError(Exception):
    """An answer that is of no use for one kind; the text goes into the report."""


class NoAnswer(Exception):
    """The API server does not answer; the round ends."""


def ask(connection, path, headers):
    """Return the body of one GET request; never follows a redirect."""
    try:
        connection.request("GET", path, headers=headers)
        answer = connection.getresponse()
        body = answer.read(MAX_ANSWER_BYTES + 1)
    except (OSError, http.client.HTTPException) as error:
        raise NoAnswer(type(error).__name__) from None
    finally:
        connection.close()
    if answer.status != 200:
        raise ApiError(ANSWERS.get(answer.status, f"HTTP {answer.status}"))
    if len(body) > MAX_ANSWER_BYTES:
        raise ApiError("the answer is too large")
    return body.decode("utf-8", "replace")


def parse(text):
    """Return the JSON object of an answer."""
    try:
        return json.loads(text)
    except ValueError:
        raise ApiError("the answer is no JSON") from None


class Api:
    """Sends GET requests to the API server of the cluster, and nothing else."""

    def __init__(self, host, port, secrets=SECRETS):
        self.host, self.port, self.secrets = host, port, secrets
        self.context = ssl.create_default_context(cafile=str(secrets / "ca.crt"))

    def get(self, path, **query):
        """Return the body of one GET request."""
        # Read each time: the kubelet replaces the token before it expires.
        token = (self.secrets / "token").read_text(encoding="ascii").strip()
        connection = http.client.HTTPSConnection(
            self.host, self.port, timeout=TIMEOUT_SECONDS, context=self.context
        )
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, */*",
        }
        return ask(connection, f"{path}?{urlencode(query)}", headers)

    def items(self, version, namespace, plural):
        """Return the objects of one kind, and whether the list was cut."""
        group = "api" if version == "v1" else "apis"
        path = f"/{group}/{version}/namespaces/{namespace}/{plural}"
        found = parse(self.get(path, limit=MAX_ITEMS))
        return found.get("items") or [], bool(dig(found, "metadata", "continue"))


def object_lines(api, namespace, kind):
    """Yield the lines of every object of one kind."""
    try:
        items, cut = api.items(kind.version, namespace, kind.plural)
    except ApiError as error:
        yield f"{kind.name}: {error}"
        return
    if not items:
        yield f"{kind.name}: none"
    if cut:
        yield f"{kind.name}: WARNING: only the first {MAX_ITEMS} are shown"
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
        items, cut = api.items("v1", namespace, "events")
    except ApiError as error:
        yield f"Events: {error}"
        return
    if cut:
        yield f"Events: WARNING: only {MAX_ITEMS} were read, newer ones can be missing"
    yield f"Events: {len(items)}, the newest {MAX_EVENTS}:"
    for item in sorted(items, key=event_time, reverse=True)[:MAX_EVENTS]:
        about = item.get("involvedObject") or {}
        target = f"{about.get('kind')}/{about.get('name')}"
        text = f"{item.get('type')} {item.get('reason')} {target}"
        yield f"  {event_time(item)} {text}: {item.get('message')}"


def alert_rules(address):
    """Return the alerting rules of vmalert, each with its alerts. It gets no token."""
    connection = http.client.HTTPConnection(address, timeout=TIMEOUT_SECONDS)
    found = parse(ask(connection, "/api/v1/rules?type=alert", {}))
    groups = dig(found, "data", "groups") or []
    rules = [rule for group in groups for rule in group.get("rules") or []]
    if not rules:
        raise ApiError("the answer has no rule")
    return rules


def blind_reason(rule, now):
    """Return why a rule has no result, or nothing when its last run is new and good.

    The year 1 stands for no run yet. A group that stopped keeps its last result, so
    only the time of the run shows it.
    """
    run = str(rule.get("lastEvaluation"))
    if rule.get("health") != "ok":
        return rule.get("lastError") or "not run yet"
    if run.startswith("0001-"):
        return "not run yet"
    try:
        stopped = now - datetime.fromisoformat(run) > MAX_RULE_AGE
    except (TypeError, ValueError):
        return "the time of its last run is unknown"
    return f"stopped, last run {run}" if stopped else ""


def alert_lines(address, now):
    """Yield the pending and firing alerts, and the rules that vmalert cannot judge.

    A silent vmalert is a warning of its own: the rest of the report stays valid. With a
    failing query, for example without the metrics store, it keeps the alerts of before.
    """
    try:
        rules = alert_rules(address)
    except (ApiError, NoAnswer) as error:
        yield f"Alerts: WARNING: vmalert does not answer ({error}), so they are unknown"
        return
    reasons = [(rule.get("name"), blind_reason(rule, now)) for rule in rules]
    blind = [(name, reason) for name, reason in reasons if reason]
    if blind:
        yield (
            f"Alerts: WARNING: {len(blind)} of {len(rules)} rules have no result, so "
            "their alerts are old or missing"
        )
        yield f"    {blind[0][0]}: {blind[0][1]}"
    alerts = [item for rule in rules for item in rule.get("alerts") or []]
    if not alerts and not blind:
        yield "Alerts: none"
    for item in alerts:
        labels = item.get("labels") or {}
        shown = fields(
            state=item.get("state"),
            severity=labels.get("severity"),
            service=labels.get("service"),
            job=labels.get("job"),
            since=item.get("activeAt"),
        )
        yield f"Alert {item.get('name')}: {shown}"
        yield f"    {dig(item, 'annotations', 'summary') or ''}"


def kinds_of(namespace, services):
    """Return the kinds that the Role of the page in this namespace allows."""
    if namespace == "argocd":
        return KINDS
    own = ROLLOUTS if namespace in services else ()
    return (*own, *KINDS, *ROUTING)


def report_lines(api, places, now):
    """Yield the lines of the report, one request after the other."""
    yield "== Applications"
    applications = Kind("Application", ARGO, "applications", partial(application, now))
    yield from object_lines(api, "argocd", applications)
    for namespace in places.namespaces:
        yield from ("", f"== {namespace}")
        for kind in kinds_of(namespace, places.services):
            yield from object_lines(api, namespace, kind)
        yield from event_lines(api, namespace)
    # Last, so that a slow vmalert takes no time from the requests above.
    if places.alerts:
        yield from ("", "== Alerts")
        yield from alert_lines(places.alerts, now)


# What to read: the namespaces, those of them with Rollouts, and the address of vmalert.
Places = namedtuple("Places", "namespaces services alerts", defaults=((), ""))


@contextmanager
def time_limit(seconds):
    """Raise TimeoutError after ``seconds``, also in the middle of a slow answer."""

    def stop(_number, _frame):
        raise TimeoutError

    signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def report(api, places, now, lifetime):
    """Return the report as text; a failure ends it early and is named at the top."""
    local, end = (at.astimezone(TBILISI) for at in (now, now + lifetime))
    head = [
        "VilnaCRM platform status, TEST cluster",
        f"State of {local:%Y-%m-%d %H:%M:%S} Tbilisi ({now:%H:%M:%S} UTC).",
        f"OUT OF DATE after {end:%H:%M:%S} Tbilisi: then the reporter has stopped.",
        "Internal: it may hold personal data. Do not copy it to a public place.",
    ]
    lines = [""]
    try:
        with time_limit(ROUND_SECONDS):
            for line in report_lines(api, places, now):
                lines.append(clean_line(line))
    except NoAnswer as error:
        head.append(f"WARNING: THE API SERVER DOES NOT ANSWER ({error}). {MISSING}")
    except Exception as error:  # A broken report must not leave the old one in place.
        head.append(f"WARNING: THE REPORT FAILED ({type(error).__name__}). {MISSING}")
    text = "\n".join(head + lines)
    if len(text) > MAX_REPORT_CHARS:
        text = f"{text[:MAX_REPORT_CHARS]}\n[the report is cut here]"
    return f"{text}\n"


def clean_line(line):
    """Clean a line and keep its indentation."""
    return " " * (len(line) - len(line.lstrip(" "))) + clean(line)


def write(text, target):
    """Replace the report in one step, so a reader never gets half of it."""
    hidden = target.with_name(f".{target.name}")
    hidden.write_text(text, encoding="ascii", errors="backslashreplace")
    os.replace(hidden, target)


def main(environ, rounds=None, target=REPORT):
    """Write a report again and again; ``rounds`` ends the loop in a test."""
    # The volume outlives a crash of this container: never serve the report before it.
    target.unlink(missing_ok=True)
    api = Api(
        environ["KUBERNETES_SERVICE_HOST"], int(environ["KUBERNETES_SERVICE_PORT"])
    )
    places = Places(
        environ["STATUS_NAMESPACES"].split(),
        environ["STATUS_SERVICE_NAMESPACES"].split(),
        environ["STATUS_ALERTS_ADDRESS"],
    )
    pause = int(environ["STATUS_INTERVAL_SECONDS"])
    lifetime = timedelta(seconds=2 * pause)
    while rounds is None or rounds > 0:
        write(report(api, places, datetime.now(timezone.utc), lifetime), target)
        print("report written", file=sys.stderr, flush=True)
        rounds = None if rounds is None else rounds - 1
        time.sleep(pause)


if __name__ == "__main__":  # pragma: no cover
    main(os.environ)
