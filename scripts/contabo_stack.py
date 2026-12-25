"""Read-only helpers for the Contabo hosting stack (issue 749, S38.1).

Subcommands:

* ``discover`` lists the account's instances and firewalls through the Contabo
  API with GET requests only. It prints counts only to the log; a redacted
  summary (id, name, product id, region, status, primary IPv4) for ``check``
  is written only to ``--output``, and no workflow uploads that file.
* ``backend-url`` builds the fixed R2 state-backend login URL from one account
  id (G1), so the preview and apply jobs never format it separately.
* ``delegation`` refuses a stack whose zone is not delegated to Cloudflare, before
  Pulumi starts (S39.3). It asks public DNS, without a credential.
* ``check`` runs every pre-apply guard against the committed stack files, a
  ``pulumi preview --json`` document and the ``discover`` summary. For ``up``
  it also refuses an Instance ``create`` whose name or displayName is already
  a live server, and refuses any Instance ``create`` while a live instance is not
  accounted for, by a committed ``importId`` or by the ``oldState.id`` of a
  ``same``, ``update`` or ``refresh`` Instance step already in Pulumi state, so
  lost, tampered or renamed state can never order a duplicate.
* ``redact-preview`` writes the trusted redacted copy of a preview, the only
  form of it that a workflow hashes and uploads.
* ``digest`` hashes the sorted preview entries ``(op, type, urn, sorted
  changed-property names, import id)``.
* ``summarize`` renders the redacted PR comment of a preview.
* ``authorize`` parses a ``/pulumi (test|prod) (preview|up)`` comment and
  decides whether the commenter and the pull request may run it. The decision
  also carries the validated head branch name (``head_ref``), the only
  untrusted value the intake workflow passes to a ``--ref`` argument.
* ``verify-dispatch`` re-checks a ``workflow_dispatch`` run of
  ``contabo-pulumi.yml`` against a fresh pull-request read: the run's own ref
  still matches the dispatched SHA, the command and stack are valid, and the
  pull request is still open, same-repository and at that exact head SHA.

Nothing here orders, changes or removes a Contabo resource. The API client only
sends ``GET`` requests to the fixed API host and refuses redirects. The single
non-GET request is the OAuth2 password-grant token request, which RFC 6749
requires to be a ``POST`` to the identity provider's fixed token URL; it reads
no Contabo resource and changes none. Credentials come only from the
``CNTB_OAUTH2_*`` environment variables and are never printed or written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from typing import Any, cast

import contabo_preapply_guard as guard

# The Pulumi project directory; the only place this path is spelled out.
PROJECT_DIR = "pulumi/clusters"
# The signed stack record checked by ``contabo_preapply_guard.py pin``.
RECORD_PATH = "docs/contabo-provider.md"

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_REFUSED = 2

DESCRIPTION = "Read-only helpers for the Contabo hosting stack."
AUTH_URL = "https://auth.contabo.com/auth/realms/contabo/protocol/openid-connect/token"
API_BASE = "https://api.contabo.com"
INSTANCES_PATH = "/v1/compute/instances"
FIREWALLS_PATH = "/v1/firewalls"
READ_PATHS = frozenset({INSTANCES_PATH, FIREWALLS_PATH})
# S39.3 (issue 763): the delegation gate asks public DNS, so it needs no token.
DNS_URL = "https://cloudflare-dns.com/dns-query"
DNS_TYPE_NS = 2
DNS_NOERROR = 0
DNS_NXDOMAIN = 3
DNS_HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")
CLOUDFLARE_NAME_SERVERS = ".ns.cloudflare.com"
DNS_ATTEMPTS = 3
DNS_PAUSE = 5.0
CREDENTIAL_ENV = (
    "CNTB_OAUTH2_CLIENT_ID",
    "CNTB_OAUTH2_CLIENT_SECRET",
    "CNTB_OAUTH2_USER",
    "CNTB_OAUTH2_PASS",
)
# Which human step (docs/cluster-secrets.md, "Human steps") provides each input.
HUMAN_STEP_INPUTS = {
    "H1 (Contabo API credentials)": CREDENTIAL_ENV,
    "H2 (Cloudflare account and API token)": ("R2_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"),
    "H3 (state backend token and passphrase)": (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "PULUMI_CONFIG_PASSPHRASE",
    ),
}
PAGE_SIZE = 100
REDACTED = "[redacted]"
SENSITIVE_KEY_PARTS = (
    "secret",
    "password",
    "passphrase",
    "token",
    "credential",
    "userdata",
    "sshkey",
    "authorization",
    "clientid",
    "apikey",
    "privatekey",
)
# The lifetime of the agent login of the cluster view (issue 375). The key says "token",
# but the guard must compare the value. Only a plain duration passes the redaction.
DURATION_KEY = "accessTokenLifetime"
DURATION = re.compile(r"[0-9]{1,4}[smh]")
# ``redact-preview`` runs inside the credentialed step, which also holds the
# R2 keys and the passphrase; scrub any string that contains one of them.
PREVIEW_SCRUB_ENV = (
    *CREDENTIAL_ENV,
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "PULUMI_CONFIG_PASSPHRASE",
    "CLOUDFLARE_API_TOKEN",
)
# Keys of a preview step whose *names* are property paths, not values. They
# are kept (values still redacted) so every guard and the digest see the same
# changed-property names as on the raw preview.
DIFF_NAME_KEYS = frozenset({"detailedDiff"})
# G1: the one place the R2 state-backend login URL is built, so the preview
# and apply jobs of the workflow always compute byte-identical strings from
# the same ``vars.R2_ACCOUNT_ID`` input; neither job may format it inline.
R2_BUCKET = "vilnacrm-pulumi-state"
OPERATIONS = ("preview", "up")
IMPORT_OPS = frozenset({"import", "import-replacement"})
# The only ops where Pulumi state already tracks the resource unchanged
# (``same``/``refresh``) or in place (``update``): a ``read``,
# ``read-replacement``, ``delete``, a replace step or ``discard`` must
# never contribute an id, even though some of those also carry an
# ``oldState``.
STATE_TRACKED_OPS = frozenset({"same", "update", "refresh"})
# ``/pulumi test ...`` runs the rehearsal stack, ``/pulumi prod ...`` the main one.
ENVIRONMENT_STACKS = {"test": "rehearsal", "prod": "main"}
COMMAND = re.compile(r"/pulumi[ \t]+(test|prod)[ \t]+(preview|up)[ \t]*")
COMMAND_PREFIX = re.compile(r"/pulumi(?:\s|$)")
WRITE_PERMISSIONS = frozenset({"admin", "maintain", "write"})
HEAD_SHA = re.compile(r"[0-9a-f]{40}")
# fix-brief-4: the head branch name is untrusted data that reaches a `--ref`
# argument, so it is validated here (fail closed) before it ever leaves
# tested Python for a shell variable.
HEAD_BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,200}")


class StackError(RuntimeError):
    """Raised when a helper refuses its input or the API fails."""


class ContaboApiError(StackError):
    """Raised when the Contabo API answers with an error or malformed data."""


# ------------------------------------------------------------------ credentials


@dataclass(frozen=True)
class Credentials:
    """Contabo OAuth2 password-grant credentials; never rendered in repr."""

    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    user: str = field(repr=False)
    password: str = field(repr=False)

    def values(self) -> tuple[str, ...]:
        """Return the raw values so output can be scrubbed of them."""
        return (self.client_id, self.client_secret, self.user, self.password)


def credentials_from_env(environ: Mapping[str, str]) -> Credentials:
    """Load credentials from ``CNTB_OAUTH2_*``; name only the missing variables."""
    missing = [name for name in CREDENTIAL_ENV if not environ.get(name)]
    if missing:
        raise StackError(f"missing environment variables: {', '.join(missing)}")
    return Credentials(*(environ[name] for name in CREDENTIAL_ENV))


def missing_human_steps(environ: Mapping[str, str]) -> list[str]:
    """Return one line per human step with an empty input; names only, no value.

    Without ``R2_ACCOUNT_ID`` a preview uses a throw-away local backend, so only
    the Contabo credentials are needed; the workflow itself refuses ``up`` then.
    """
    steps = dict(HUMAN_STEP_INPUTS)
    if not environ.get("R2_ACCOUNT_ID"):
        steps = {step: names for step, names in steps.items() if step.startswith("H1")}
    empty = {
        step: [name for name in names if not environ.get(name)]
        for step, names in steps.items()
    }
    return [f"{step}: {', '.join(names)}" for step, names in empty.items() if names]


def credential_values(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return whichever ``CNTB_OAUTH2_*`` values are set, for scrubbing."""
    return tuple(environ[name] for name in CREDENTIAL_ENV if environ.get(name))


# ---------------------------------------------------------------------- redaction


def _is_sensitive(key: str) -> bool:
    """Return True for keys that may carry credentials or instance secrets."""
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def _scrub(value: str, hidden: tuple[str, ...]) -> str:
    """Replace a string that contains any known secret value."""
    return REDACTED if any(item in value for item in hidden) else value


def _redact(value: object, hidden: tuple[str, ...], keep: bool = False) -> object:
    """Recursively drop sensitive keys and scrub secret-bearing strings.

    A known credential value is scrubbed wherever it appears, including as a
    mapping key (not only as a value), at every nesting level. With ``keep`` a
    sensitive key stays with the fixed marker as its value (a null value is
    dropped), so a guard still sees that the key was set; the value never
    survives.
    """
    if isinstance(value, Mapping):
        return {
            _scrub(str(key), hidden): _redact_item(key, item, hidden, keep)
            for key, item in value.items()
            if keep and item is not None or not _is_sensitive(str(key))
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, hidden, keep) for item in value]
    if isinstance(value, str):
        return _scrub(value, hidden)
    return value


def _is_duration(key: object, item: object) -> bool:
    """Return True for the one token-named key that holds only a duration."""
    return (
        key == DURATION_KEY
        and isinstance(item, str)
        and DURATION.fullmatch(item) is not None
    )


def _redact_item(
    key: object, item: object, hidden: tuple[str, ...], keep: bool
) -> object:
    """Return the redacted value of one mapping entry."""
    if keep and _is_sensitive(str(key)) and not _is_duration(key, item):
        return REDACTED
    return _redact(item, hidden, keep)


def redact(value: object, secret_values: Iterable[str] = ()) -> object:
    """Drop sensitive keys and scrub known secret values recursively."""
    return _redact(value, tuple(item for item in secret_values if item))


def redact_text(text: str, secret_values: Iterable[str] = ()) -> str:
    """Return the text, or the redaction marker if it holds a secret value."""
    return str(redact(text, secret_values))


def _redact_step(step: object, hidden: tuple[str, ...]) -> object:
    """Redact one preview step, keeping the property-path names of its diff."""
    if not isinstance(step, Mapping):
        return _redact(step, hidden)
    redacted: dict[str, object] = {}
    for key, value in step.items():
        name = str(key)
        if name in DIFF_NAME_KEYS and isinstance(value, Mapping):
            redacted[name] = {
                _scrub(str(path), hidden): _redact(diff, hidden)
                for path, diff in value.items()
            }
        elif not _is_sensitive(name):
            redacted[_scrub(name, hidden)] = _redact(value, hidden, keep=True)
    return redacted


def redact_preview(document: object, secret_values: Iterable[str] = ()) -> object:
    """Return the trusted redacted copy of ``pulumi preview --json`` output.

    Sensitive keys (``userData``, ``sshKeys``, ``rootPassword`` and any key
    matching secret/token/password) keep their name inside every resource
    state but their value becomes ``[redacted]`` (D2: the Zero Trust guard must
    still see that a program set ``tunnelSecret``). The one exception is a plain
    duration in ``accessTokenLifetime``, which the guard compares. Strings
    holding a known credential value are scrubbed. Only the ``detailedDiff``
    property-path names are kept, because the guards and the digest need them and
    they carry no value.
    """
    steps = guard.preview_steps(document)
    mapping = cast("Mapping[str, Any]", document)
    hidden = tuple(item for item in secret_values if item)
    redacted: dict[str, object] = {
        _scrub(str(key), hidden): _redact(value, hidden)
        for key, value in mapping.items()
        if key != "steps" and not _is_sensitive(str(key))
    }
    redacted["steps"] = [_redact_step(step, hidden) for step in steps]
    return redacted


# ---------------------------------------------------------------- read-only API


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a bearer token never follows to another host."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Return None so urllib raises instead of following the redirect."""
        return None


def _default_opener() -> Callable[..., Any]:
    """Return the redirect-refusing urllib opener."""
    return urllib.request.build_opener(_NoRedirect).open


def _decode(status: int, raw: bytes) -> Any:
    """Decode a JSON response body; empty bodies decode to None."""
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as error:
        raise ContaboApiError(f"HTTP {status} returned a non-JSON body") from error


def _send(
    opener: Callable[..., Any], request: urllib.request.Request, timeout: float
) -> tuple[int, Any]:
    """Send a request; HTTP errors (redirects included) return their status."""
    try:
        with opener(request, timeout=timeout) as response:
            status = int(response.status)
            return status, _decode(status, response.read())
    except urllib.error.HTTPError as error:
        error.close()
        return int(error.code), None


class OAuthTokenSource:
    """Fetch a bearer token with the OAuth2 password grant (RFC 6749 4.3).

    The token endpoint is the fixed ``AUTH_URL``. RFC 6749 section 3.2
    requires ``POST`` there; it is the only non-GET request of this module.
    """

    def __init__(
        self, credentials: Credentials, opener: Callable[..., Any], timeout: float
    ) -> None:
        """Store the credentials; no request is made yet."""
        self._credentials = credentials
        self._open = opener
        self._timeout = timeout
        self._token: str | None = None

    def reset(self) -> None:
        """Forget the cached token so the next call fetches a new one."""
        self._token = None

    def token(self) -> str:
        """Return the cached token or fetch one from the fixed token URL."""
        if self._token is None:
            form = urllib.parse.urlencode(
                {
                    "client_id": self._credentials.client_id,
                    "client_secret": self._credentials.client_secret,
                    "username": self._credentials.user,
                    "password": self._credentials.password,
                    "grant_type": "password",
                }
            ).encode("ascii")
            request = urllib.request.Request(  # nosec B310 - fixed https URL
                AUTH_URL,
                data=form,
                method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            status, payload = _send(self._open, request, self._timeout)
            token = payload.get("access_token") if isinstance(payload, dict) else None
            if status != 200 or not isinstance(token, str) or not token:
                raise ContaboApiError(f"token request failed with HTTP {status}")
            self._token = token
        return self._token


class ContaboReadClient:
    """GET-only Contabo API client for the fixed API host."""

    def __init__(
        self,
        credentials: Credentials,
        opener: Callable[..., Any] | None = None,
        timeout: float = 30.0,
    ) -> None:
        """Prepare the token source and the opener; no request is made yet."""
        self._open = opener or _default_opener()
        self._timeout = timeout
        self._tokens = OAuthTokenSource(credentials, self._open, timeout)

    def _get_once(self, path: str, query: str) -> tuple[int, Any]:
        """Send one GET to an allowed path with a bearer token."""
        request = urllib.request.Request(  # nosec B310 - fixed https base URL
            f"{API_BASE}{path}?{query}",
            method="GET",
            headers={
                "Authorization": f"Bearer {self._tokens.token()}",
                "x-request-id": str(uuid.uuid4()),
            },
        )
        return _send(self._open, request, self._timeout)

    def _get(self, path: str, query: Mapping[str, object]) -> tuple[int, Any]:
        """GET a read-only path; refresh an expired token once on HTTP 401."""
        if path not in READ_PATHS:
            raise StackError(f"refusing to read unsupported API path {path!r}")
        encoded = urllib.parse.urlencode(query)
        status, payload = self._get_once(path, encoded)
        if status == 401:
            self._tokens.reset()
            status, payload = self._get_once(path, encoded)
        return status, payload

    def _get_pages(self, path: str) -> list[dict[str, Any]]:
        """Follow every page until the API reports no further page."""
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            status, payload = self._get(path, {"page": page, "size": PAGE_SIZE})
            if status != 200 or not isinstance(payload, dict):
                raise ContaboApiError(f"GET {path} page {page} failed: HTTP {status}")
            data = payload.get("data")
            pagination = payload.get("_pagination")
            total = (
                pagination.get("totalPages") if isinstance(pagination, dict) else None
            )
            if not isinstance(data, list) or not isinstance(total, int):
                raise ContaboApiError(f"GET {path} page {page} is malformed")
            items.extend(item for item in data if isinstance(item, dict))
            if page >= total:
                return items
            page += 1

    def list_instances(self) -> list[dict[str, Any]]:
        """Return every instance of the account across all pages."""
        return self._get_pages(INSTANCES_PATH)

    def list_firewalls(self) -> list[dict[str, Any]]:
        """Return every firewall of the account across all pages."""
        return self._get_pages(FIREWALLS_PATH)


# ---------------------------------------------------------------- delegation gate


def name_servers(zone: str, opener: Callable[..., Any]) -> list[str]:
    """Return the name servers that public DNS gives for a zone, sorted."""
    query = urllib.parse.urlencode({"name": zone, "type": "NS"})
    request = urllib.request.Request(  # nosec B310 - fixed https URL
        f"{DNS_URL}?{query}",
        method="GET",
        headers={
            "Accept": "application/dns-json",
            "User-Agent": "contabo-stack-preflight",
        },
    )
    status, payload = _send(opener, request, 30.0)
    if status != 200 or not isinstance(payload, dict):
        raise StackError(f"unexpected answer, HTTP {status}")
    code = payload.get("Status")
    if code not in (DNS_NOERROR, DNS_NXDOMAIN):
        raise StackError(f"DNS status {code!r}")
    answer = payload.get("Answer", [])
    if not isinstance(answer, list):
        raise StackError("malformed answer")
    return sorted(
        _name_server(zone, record)
        for record in answer
        if not isinstance(record, dict) or record.get("type") == DNS_TYPE_NS
    )


def _name_server(zone: str, record: Any) -> str:
    """Return the host of one NS record of the zone; refuse a malformed record."""
    fields = record if isinstance(record, dict) else {}
    owner, host = (
        str(fields.get(key)).lower().removesuffix(".") for key in ("name", "data")
    )
    if owner != zone or not DNS_HOST.fullmatch(host):
        raise StackError("malformed name server record")
    return host


def check_delegation(zone: str, opener: Callable[..., Any]) -> list[str]:
    """Return the name servers of a delegated zone; refuse any other zone.

    Cloudflare activates a zone only after the registrar names its servers, so a
    zone without them is never active. The status that Cloudflare itself keeps
    needs a zone token, which these jobs do not hold on purpose.
    """
    problem = ""
    for attempt in range(DNS_ATTEMPTS):
        if attempt:
            time.sleep(DNS_PAUSE)
        try:
            found = name_servers(zone, opener)
        except (StackError, OSError, HTTPException, RecursionError) as error:
            problem = (
                f"cannot check the zone {zone}: public DNS gave no usable answer "
                f"({type(error).__name__}: {error}). Nothing was changed. Run the "
                "command again later; do not change the name servers for this"
            )
            continue
        if found and all(name.endswith(CLOUDFLARE_NAME_SERVERS) for name in found):
            return found
        problem = (
            f"zone {zone} is not active on Cloudflare: its name servers are "
            f"{', '.join(found) or 'none'}. Nothing was changed. H4: move the name "
            "servers at the registrar to the two that Cloudflare shows for the zone, "
            "wait up to 48 hours, then run the command again"
        )
    raise StackError(problem)


# ----------------------------------------------------------------------- discover


def _ipv4(instance: Mapping[str, Any]) -> str | None:
    """Return the primary IPv4 address of an API instance record."""
    config = instance.get("ipConfig")
    v4 = config.get("v4") if isinstance(config, Mapping) else None
    ip = v4.get("ip") if isinstance(v4, Mapping) else None
    return ip if isinstance(ip, str) else None


def instance_summary(instance: Mapping[str, Any]) -> dict[str, Any]:
    """Return only the non-secret identity fields of an API instance record."""
    return {
        "instanceId": str(instance.get("instanceId", "")),
        "displayName": instance.get("displayName"),
        "productId": instance.get("productId"),
        "region": instance.get("region"),
        "status": instance.get("status"),
        "ipv4": _ipv4(instance),
    }


def firewall_summary(firewall: Mapping[str, Any]) -> dict[str, Any]:
    """Return only the id, name and status of an API firewall record."""
    return {
        "firewallId": str(firewall.get("firewallId", "")),
        "name": firewall.get("name"),
        "status": firewall.get("status"),
    }


def discover(client: ContaboReadClient) -> dict[str, list[dict[str, Any]]]:
    """Return the redacted instance and firewall summaries of the account."""
    return {
        "data": [instance_summary(item) for item in client.list_instances()],
        "firewalls": [firewall_summary(item) for item in client.list_firewalls()],
    }


# -------------------------------------------------------------------------- check


def project_dir(root: Path) -> Path:
    """Return the Pulumi project directory under a repository root."""
    return root / PROJECT_DIR


def stack_config_path(root: Path, stack: str) -> Path:
    """Return the committed ``Pulumi.<stack>.yaml`` path of a stack."""
    return project_dir(root) / f"Pulumi.{stack}.yaml"


def load_stack_configs(root: Path) -> dict[str, guard.StackConfig]:
    """Load every committed stack file named by the node limits."""
    return {
        stack: guard.load_stack_config(stack_config_path(root, stack))
        for stack in guard.STACK_NODE_LIMITS
    }


def _live_instances(document: Any) -> list[Mapping[str, Any]]:
    """Return the instance records of a ``discover`` summary."""
    data = document.get("data") if isinstance(document, Mapping) else None
    if not isinstance(data, list):
        raise StackError("the instances input must be discover output with data")
    return [item for item in data if isinstance(item, Mapping)]


def _node_instances(
    node: guard.StackNode,
    instances: Sequence[Mapping[str, Any]],
    tracked: Mapping[str, str],
) -> list[Mapping[str, Any]]:
    """Return the live instances a node manages.

    Resolved by durable id first: the committed import id, else the id Pulumi
    state already tracks for the node (so a server renamed in the Contabo panel
    is still checked), else the display name (a node not yet created).
    """
    durable = node.import_id if node.imports else tracked.get(node.name)
    if durable is not None:
        return [i for i in instances if str(i.get("instanceId")) == durable]
    name = node.display_name or node.name
    return [i for i in instances if i.get("displayName") == name]


def _node_up_findings(
    node: guard.StackNode,
    tracked: Mapping[str, str],
    unresolved: set[str],
    creating: set[str] | None,
    matches: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Refuse an ``up`` for a node whose live server cannot be resolved.

    An imported node must be listed by the Contabo API. A node Pulumi already
    manages must resolve to a live server by its state id; otherwise the
    product check would silently skip it.
    """
    name = node.name
    if node.imports:
        if matches:
            return []
        return [
            f"node {name} imports instance {node.import_id}, which the "
            "Contabo API does not list"
        ]
    if name in unresolved:
        return [
            f"node {name} is already in Pulumi state but the preview carries no "
            "oldState.id for it; reconcile the state before applying"
        ]
    if name in tracked and not matches:
        return [
            f"node {name} is tracked in Pulumi state as instance {tracked[name]}, "
            "which the Contabo API does not list; reconcile before applying"
        ]
    if creating is not None and not matches and name not in creating:
        return [
            f"node {name} has no live server, no state id and no create step in "
            "the preview; it would be skipped silently"
        ]
    return []


def check_live_products(
    config: guard.StackConfig,
    document: object,
    operation: str,
    preview: object | None = None,
) -> guard.GuardResult:
    """Compare the declared product id with every existing node's product."""
    if guard.is_placeholder(config.product_id):
        return guard.GuardResult("product", ())
    instances = _live_instances(document)
    tracked = _state_tracked_by_name(preview) if preview is not None else {}
    unresolved = _state_unresolved_names(preview) if preview is not None else set()
    creating = _new_server_names(preview) if preview is not None else None
    findings: list[str] = []
    for node in config.nodes:
        matches = _node_instances(node, instances, tracked)
        if operation == "up":
            findings.extend(
                _node_up_findings(node, tracked, unresolved, creating, matches)
            )
        for match in matches:
            live = match.get("productId")
            result = guard.check_product(config.product_id, str(live), node.name)
            findings.extend(result.findings)
    return guard.GuardResult("product", tuple(findings))


def _new_instance_names(step: Mapping[str, Any]) -> set[str]:
    """Return the logical name and the declared displayName of an Instance step."""
    names = {guard.resource_name(guard.step_urn(step))}
    inputs = guard.step_state(step).get("inputs")
    display = inputs.get("displayName") if isinstance(inputs, Mapping) else None
    if isinstance(display, str) and display:
        names.add(display)
    return names


def _accounted_import_ids(configs: Mapping[str, guard.StackConfig]) -> frozenset[str]:
    """Return every numeric importId declared across the committed stack files.

    A placeholder importId is never accounted (the node has nothing live to
    account for yet); a non-numeric importId cannot be committed through the
    guard parser either, but is still ignored here defensively.
    """
    return frozenset(
        node.import_id
        for config in configs.values()
        for node in config.nodes
        if node.imports
        and isinstance(node.import_id, str)
        and guard.IMPORT_ID.fullmatch(node.import_id)
    )


def _name_duplicate_findings(
    creates: Sequence[Mapping[str, Any]], live: set[str]
) -> list[str]:
    """Flag any proposed create whose logical name or displayName is already live."""
    findings: list[str] = []
    for step in creates:
        for name in sorted(_new_instance_names(step) & live):
            findings.append(
                f"{guard.step_urn(step)} would order a new server named {name}, "
                "but a live server with that name already exists; import it "
                "instead (state may be lost or tampered)"
            )
    return findings


def _state_tracked_ids(preview: object) -> frozenset[str]:
    """Return Instance ids Pulumi state already tracks per the preview."""
    return frozenset(_state_tracked_by_name(preview).values())


def _state_tracked_by_name(preview: object) -> dict[str, str]:
    """Return ``{logical resource name: instance id}`` Pulumi state tracks.

    Only a protected Instance step whose op is in ``STATE_TRACKED_OPS`` is
    a server Pulumi itself already manages; its ``oldState.id`` (the id
    already recorded in state, never a proposed ``newState.id``) counts as
    accounted even without a declared importId. Every other op --
    ``create``, an import op, ``read``, ``read-replacement``, ``delete``, a
    replace step, or ``discard`` -- contributes nothing, so a server
    missing from state (lost or tampered) stays unaccounted and the
    protection still applies to it.
    """
    ids: dict[str, str] = {}
    for step in guard.preview_steps(preview):
        if guard.protected_kind(step) != "Instance":
            continue
        if step.get("op") not in STATE_TRACKED_OPS:
            continue
        state = step.get("oldState")
        if isinstance(state, Mapping) and state.get("id"):
            ids[guard.resource_name(guard.step_urn(step))] = str(state["id"])
    return ids


def _new_server_names(preview: object) -> set[str]:
    """Return logical names of Instance steps the preview creates."""
    return {
        guard.resource_name(guard.step_urn(step))
        for step in guard.preview_steps(preview)
        if guard.protected_kind(step) == "Instance" and step.get("op") == "create"
    }


def _state_unresolved_names(preview: object) -> set[str]:
    """Return logical names of state-tracked Instance steps without an old id."""
    names: set[str] = set()
    for step in guard.preview_steps(preview):
        if guard.protected_kind(step) != "Instance":
            continue
        if step.get("op") not in STATE_TRACKED_OPS:
            continue
        state = step.get("oldState")
        if not (isinstance(state, Mapping) and state.get("id")):
            names.add(guard.resource_name(guard.step_urn(step)))
    return names


def _unaccounted_live_findings(
    creates: Sequence[Mapping[str, Any]],
    live_instances: Sequence[Mapping[str, Any]],
    configs: Mapping[str, guard.StackConfig],
    preview: object,
) -> list[str]:
    """Refuse every Instance create unless each live instance id is accounted for.

    An id is accounted for either by a declared importId in a committed
    stack file, or by already being tracked in Pulumi state (``_state_
    tracked_ids``).
    """
    if not creates:
        return []
    accounted = _accounted_import_ids(configs) | _state_tracked_ids(preview)
    unaccounted = sorted(
        {
            str(item["instanceId"])
            for item in live_instances
            if item.get("instanceId") is not None
            and str(item["instanceId"]) not in accounted
        }
    )
    if not unaccounted:
        return []
    return [
        "live Contabo instance id(s) "
        f"{', '.join(unaccounted)} are not declared as importId in the "
        "committed stack config; restore state or add that server's "
        "id as importId (import it) before ordering anything"
    ]


def _cap_finding(
    live_instances: Sequence[Mapping[str, Any]], creates: Sequence[Mapping[str, Any]]
) -> list[str]:
    """Refuse any set of creates that would push the fleet over ``guard.MAX_NODES``.

    An ``up`` that proposes no create can never add a server, so the live
    inventory alone (for example other servers on a shared account) does not
    refuse it.
    """
    total = len(live_instances) + len(creates)
    if not creates or total <= guard.MAX_NODES:
        return []
    return [
        f"{len(live_instances)} live Contabo instance(s) plus {len(creates)} "
        f"proposed create(s) total {total}, over the {guard.MAX_NODES}-server "
        "cap; restore state or import the existing server(s) instead of "
        "creating new ones"
    ]


def check_duplicate_servers(
    preview: object,
    document: object,
    configs: Mapping[str, guard.StackConfig],
) -> guard.GuardResult:
    """Refuse a named duplicate create, an unaccounted live server, or a cap breach.

    Lost or tampered state turns an existing server back into a ``create``;
    comparing every new Instance's logical name and displayName with the
    live ``displayName`` values of the ``discover`` output stops a *named*
    duplicate. A live server that was renamed, or that ``discover`` cannot
    otherwise identify by name, would not match that check. So whenever the
    preview proposes any Instance ``create``, every live instance id must be
    accounted for, either by a numeric ``importId`` declared in a committed
    stack file (``configs``, both ``pulumi/clusters/Pulumi.main.yaml`` and
    ``Pulumi.rehearsal.yaml``) or by already being tracked in Pulumi state
    per the preview (the ``oldState.id`` of an Instance step whose op is
    ``same``, ``update`` or ``refresh``);
    an unaccounted live instance refuses every Instance create, naming the
    unaccounted id(s), so the operator restores state or commits that
    server's id as ``importId`` before ordering anything. The
    durable cap below also refuses any set of creates that would push
    live-plus-proposed instances over ``guard.MAX_NODES``, regardless of
    names or accounting.
    """
    live_instances = _live_instances(document)
    live = {
        str(item["displayName"]) for item in live_instances if item.get("displayName")
    }
    creates = [
        step
        for step in guard.preview_steps(preview)
        if step.get("op") == "create" and guard.protected_kind(step) == "Instance"
    ]
    findings: list[str] = [
        *_name_duplicate_findings(creates, live),
        *_unaccounted_live_findings(creates, live_instances, configs, preview),
        *_cap_finding(live_instances, creates),
    ]
    return guard.GuardResult("duplicate-create", tuple(findings))


def _missing_instances_result(operation: str) -> guard.GuardResult:
    """Require the ``discover`` summary for ``up``; previews may skip it."""
    if operation != "up":
        return guard.GuardResult("product", ())
    return guard.GuardResult(
        "product", ("the up check needs --instances from discover",)
    )


def run_checks(
    configs: Mapping[str, guard.StackConfig],
    stack: str,
    operation: str,
    preview: object,
    instances: object | None,
    *,
    include_product: bool = True,
) -> list[guard.GuardResult]:
    """Run every guard for one stack and operation.

    ``include_product`` is False only for the credential-free workflow job
    (H3): that job never receives ``discover`` output (L4), so it cannot run
    the live product check, which the credentialed job already ran locally
    with its own ``instances.json`` before uploading anything.
    """
    config = configs[stack]
    results = [
        guard.check_nodes(list(configs.values())),
        guard.check_stack_firewall(config),
        guard.check_firewall(preview),
        guard.check_preview(preview),
        guard.check_creates(preview, config),
        guard.check_firewall_steps(preview, config),
        guard.check_edge_tls(preview, config),
        guard.check_zero_trust(preview, config),
        guard.check_r2_account(preview, config),
        guard.check_unset_import(config, operation),
        guard.check_unset_product(config, operation),
    ]
    if include_product:
        if instances is None:
            results.append(_missing_instances_result(operation))
        else:
            results.append(check_live_products(config, instances, operation, preview))
            if operation == "up":
                results.append(check_duplicate_servers(preview, instances, configs))
    return results


def r2_backend_url(account_id: str) -> str:
    """Return the fixed Pulumi S3-backend login URL for one R2 account id.

    Raises when ``account_id`` is empty so ``up`` fails closed instead of
    logging in to a malformed or ambient backend.
    """
    if not account_id.strip():
        raise StackError("R2_ACCOUNT_ID is empty; refusing to build a backend URL")
    # The bucket is created with ``jurisdiction: eu``; EU-jurisdiction buckets
    # are reachable only through the ``.eu.`` S3 endpoint.
    return (
        f"s3://{R2_BUCKET}?endpoint={account_id}.eu.r2.cloudflarestorage.com"
        "&region=auto&s3ForcePathStyle=true"
    )


# ------------------------------------------------------------------------- digest


def _import_id(step: Mapping[str, Any]) -> str:
    """Return the import id of an import step; empty for every other step.

    Reads ``newState.id`` and falls back to ``newState.importID`` when that
    is empty; refuses (rather than silently hashing an empty string) an
    import step whose state has neither.
    """
    if step.get("op") not in IMPORT_OPS:
        return ""
    state = step.get("newState")
    mapping = state if isinstance(state, Mapping) else {}
    value = mapping.get("id") or mapping.get("importID")
    if not value:
        raise StackError(
            f"import step {guard.step_urn(step)} has neither newState.id nor "
            "newState.importID; refusing to hash an empty import id"
        )
    return str(value)


def digest_entries(document: object) -> list[list[Any]]:
    """Return the sorted ``(op, type, urn, changed, import id)`` entries."""
    entries: list[list[Any]] = []
    for step in guard.preview_steps(document):
        entries.append(
            [
                str(step.get("op")),
                str(guard.step_state(step).get("type")),
                guard.step_urn(step),
                sorted(guard.changed_properties(step)),
                _import_id(step),
            ]
        )
    return sorted(entries, key=lambda entry: json.dumps(entry))


def preview_digest(document: object) -> str:
    """Return the SHA-256 of the canonical JSON of the sorted entries."""
    canonical = json.dumps(digest_entries(document), separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------- summarize

# Every value in the PR comment derives from the PR-head Pulumi program or the
# preview it produced, which is untrusted until merged (L2). This is the one
# escaping table for all of them: `&` goes first so the entities added by the
# later rules are never escaped twice; the rest neutralise Markdown tables,
# code spans, links, HTML and GitHub mentions so a value renders as inert text.
_MARKDOWN_ESCAPES = (
    ("&", "&amp;"),
    ("|", "&#124;"),
    ("`", "&#96;"),
    ("@", "&#64;"),
    ("<", "&lt;"),
    (">", "&gt;"),
    ("[", "&#91;"),
    ("]", "&#93;"),
    ("\r\n", " "),
    ("\n", " "),
    ("\r", " "),
)


def escape_markdown(value: object) -> str:
    """Escape one untrusted value for the PR comment; the only escaping helper."""
    text = str(value)
    for needle, replacement in _MARKDOWN_ESCAPES:
        text = text.replace(needle, replacement)
    return text


def _safe(value: object, hidden: tuple[str, ...]) -> str:
    """Redact a value against the run credentials, then escape it.

    Redaction must come first: escaping changes characters such as ``|`` or
    ``&``, and a credential containing one would no longer match afterwards.
    """
    text = redact_text(str(value), hidden)
    return text if text == REDACTED else escape_markdown(text)


def _result_lines(results: Any, hidden: tuple[str, ...] = ()) -> list[str]:
    """Render guard results from ``check --output`` JSON, every value escaped."""
    if not isinstance(results, list):
        return ["Guard results: not available."]
    lines: list[str] = []
    for result in results:
        if not isinstance(result, Mapping):
            continue
        state = "ok" if result.get("ok") is True else "FAILED"
        lines.append(f"- `{_safe(result.get('check'), hidden)}`: {state}")
        findings = result.get("findings")
        for finding in findings if isinstance(findings, list) else []:
            lines.append(f"  - {_safe(finding, hidden)}")
    return lines or ["Guard results: none."]


DESTRUCTIVE_HEADLINE = "DESTRUCTIVE: reinstall wipes the disk"
NO_WIPE_LINE = "Reinstall: none"
UNAVAILABLE_WIPE_LINE = "Reinstall: unavailable (plan could not be computed)"
DURABLE_BACKEND = "durable"


def _wipe_lines(plan: object, hidden: tuple[str, ...] = ()) -> list[str]:
    """Render the pending-wipe block of ``reinstall-plan.json``, every value escaped.

    A missing, unreadable or empty plan renders ``Reinstall: none`` (``summarize``
    renders the unavailable line instead when the durable backend has no plan);
    findings of a plan without pending nodes follow that line; a plan that names
    pending nodes renders the DESTRUCTIVE block and its findings.
    """
    pending = plan.get("pending") if isinstance(plan, Mapping) else None
    rows = [item for item in pending or [] if isinstance(item, Mapping)]
    if not rows:
        return [NO_WIPE_LINE, *_wipe_findings(plan, hidden)]
    lines = [
        f"**{DESTRUCTIVE_HEADLINE}** on these nodes; the label "
        "`allow-destructive-infra-change` and a second approval are required:",
        "",
        "| node | instance | generation | role | join server |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines.extend(_wipe_row(row, hidden) for row in rows)
    return lines + _wipe_findings(plan, hidden)


def _wipe_row(row: Mapping[str, Any], hidden: tuple[str, ...]) -> str:
    """Render one pending node as a redacted, escaped table row."""
    keys = ("node", "instanceId", "generation", "role", "joinServer")
    cells = (_safe(row.get(key) or "-", hidden) for key in keys)
    return "| " + " | ".join(cells) + " |"


def _wipe_findings(plan: object, hidden: tuple[str, ...]) -> list[str]:
    """Render the plan findings as redacted, escaped bullet lines."""
    findings = plan.get("findings") if isinstance(plan, Mapping) else None
    lines = []
    for item in findings if isinstance(findings, list) else []:
        if isinstance(item, Mapping):
            text = (
                f"{item.get('code')} {item.get('node') or '-'}: {item.get('message')}"
            )
            lines.append(f"- {_safe(text, hidden)}")
    return lines


NO_REPORTS: Any = object()
REPORT_VALUE_LIMIT = 80
REPORT_NODE_LIMIT = 10
REPORT_INVALID = "invalid"
# Same names as contabo_reinstall.REPORT_APPLICATIONS (a test pins them equal;
# contabo_reinstall imports this module, so it cannot be imported here).
REPORT_APPLICATIONS = ("root", "argocd")
REPORTS_TITLE = (
    "First-boot reports (as reported by the node; the plan decides verification):"
)
_REPORT_VERSION = re.compile(r"v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\+k3s[0-9]{1,3}")
_REPORT_CHECK = re.compile(r"[a-z0-9-]{1,40}")
_REPORT_NODE = re.compile(r"[a-z0-9-]{1,40}")
_REPORT_STATE = re.compile(r"[A-Za-z]{1,20}")
_REPORT_SEAL = re.compile(r"[0-9a-f]{64}")


def _report_field(
    value: object, pattern: re.Pattern[str], hidden: tuple[str, ...]
) -> str:
    """Return a node-sourced string only if it matches its allowlist."""
    if not isinstance(value, str):
        return REPORT_INVALID
    # An over-long value is invalid outright; never slice it before checking.
    if len(value) > REPORT_VALUE_LIMIT:
        return REPORT_INVALID
    text = redact_text(value, hidden)
    if not pattern.fullmatch(text):
        return REPORT_INVALID
    return escape_markdown(text)


def _report_result(value: object) -> str:
    """Allow only the two results the node script writes."""
    if isinstance(value, str) and value in ("ok", "failed"):
        return value
    return REPORT_INVALID


def _report_generation(value: object) -> str:
    """Allow an integer generation from 1 to 1000; never a bool."""
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 1000:
        return str(value)
    return REPORT_INVALID


def _report_seal(value: object, hidden: tuple[str, ...]) -> str:
    """Shorten a 64-hex sealing fingerprint to its first and last four."""
    if value is None:
        return "none"
    text = _report_field(value, _REPORT_SEAL, hidden)
    if text == REPORT_INVALID:
        return text
    return f"{text[:4]}…{text[-4:]}"


def _report_applications(value: object, hidden: tuple[str, ...]) -> str:
    """Render ``name sync/health`` for the reviewed applications only."""
    states = value if isinstance(value, Mapping) else {}
    parts = []
    for name in REPORT_APPLICATIONS:
        state = states.get(name)
        if state is None:
            parts.append(f"{name} missing")
            continue
        sync = health = None
        if isinstance(state, Mapping):
            sync, health = state.get("sync"), state.get("health")
        parts.append(
            f"{name} {_report_field(sync, _REPORT_STATE, hidden)}"
            f"/{_report_field(health, _REPORT_STATE, hidden)}"
        )
    return ", ".join(parts)


def _no_applications(value: object) -> bool:
    """Return True when a report names none of the reviewed applications."""
    if value is None:
        return True
    return isinstance(value, Mapping) and all(
        value.get(name) is None for name in REPORT_APPLICATIONS
    )


def _report_line(
    node: object, report: object, hidden: tuple[str, ...], join: bool = False
) -> str:
    """Render one node's done report from allowlisted fields only.

    ``join`` comes from the plan's ledger roles. A join node never reports
    applications, so their absence reads ``n/a (join)``, not ``missing``.
    """
    name = _report_field(node, _REPORT_NODE, hidden)
    if report is None:
        return f"- {name}: no report yet"
    if not isinstance(report, Mapping):
        return f"- {name}: unreadable"
    fields = [
        f"result {_report_result(report.get('result'))}",
        f"k3s {_report_field(report.get('k3sVersion'), _REPORT_VERSION, hidden)}",
        f"sealing {_report_seal(report.get('sealingFingerprint'), hidden)}",
        f"applications {_report_applications(report.get('applications'), hidden)}",
    ]
    if join and _no_applications(report.get("applications")):
        fields[-1] = "applications n/a (join)"
    failed = report.get("failedCheck")
    if failed not in (None, ""):
        fields.insert(1, f"failed check {_report_field(failed, _REPORT_CHECK, hidden)}")
    generation = _report_generation(report.get("generation"))
    return f"- {name} generation {generation}: " + ", ".join(fields)


def _join_nodes(plan: object) -> frozenset[str]:
    """Return the plan's join-role node names; empty without a valid list."""
    names = plan.get("joinNodes") if isinstance(plan, Mapping) else None
    if not isinstance(names, list):
        return frozenset()
    return frozenset(
        name for name in names if isinstance(name, str) and _REPORT_NODE.fullmatch(name)
    )


def _report_lines(
    reports: object,
    hidden: tuple[str, ...] = (),
    join_nodes: frozenset[str] = frozenset(),
) -> list[str]:
    """Render the first-boot reports block; nothing when the file is absent."""
    if reports is NO_REPORTS:
        return []
    if not isinstance(reports, Mapping):
        return ["First-boot reports: unreadable"]
    if not reports:
        return ["First-boot reports: none"]
    nodes = sorted(reports, key=str)
    lines = [REPORTS_TITLE]
    lines.extend(
        _report_line(node, reports[node], hidden, node in join_nodes)
        for node in nodes[:REPORT_NODE_LIMIT]
    )
    if len(nodes) > REPORT_NODE_LIMIT:
        lines.append(f"- … {len(nodes) - REPORT_NODE_LIMIT} more")
    return lines


def _verified_lines(plan: object, hidden: tuple[str, ...]) -> list[str]:
    """Render the plan's verified nodes; nothing when the plan has no such list."""
    verified = plan.get("verified") if isinstance(plan, Mapping) else None
    if not isinstance(verified, list):
        return []
    names = [_report_field(name, _REPORT_NODE, hidden) for name in verified]
    if not names:
        return ["Verified nodes: none"]
    shown = ", ".join(names[:REPORT_NODE_LIMIT])
    more = len(names) - REPORT_NODE_LIMIT
    suffix = f", … {more} more" if more > 0 else ""
    return [f"Verified nodes: {shown}{suffix}"]


def _holds_secret(value: str, hidden: tuple[str, ...]) -> bool:
    """Return True when the value equals or contains a hidden secret value."""
    return any(item in value for item in hidden)


def _public_text(
    value: object, pattern: re.Pattern[str], hidden: tuple[str, ...]
) -> str | None:
    """Return a node-written string only if it matches its allowlist, else invalid.

    A value that equals or contains a hidden secret is invalid too, the same
    rule the summary applies, so the artifact never carries a secret.
    """
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > REPORT_VALUE_LIMIT:
        return REPORT_INVALID
    if _holds_secret(value, hidden) or not pattern.fullmatch(value):
        return REPORT_INVALID
    return value


def _public_application(
    value: object, hidden: tuple[str, ...]
) -> dict[str, str | None] | None:
    """Project one application state to its sync and health words."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        return {"sync": REPORT_INVALID, "health": REPORT_INVALID}
    return {
        "sync": _public_text(value.get("sync"), _REPORT_STATE, hidden),
        "health": _public_text(value.get("health"), _REPORT_STATE, hidden),
    }


def _public_generation(value: object) -> object:
    """Return an integer generation from 1 to 1000, else ``invalid``."""
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 1000:
        return value
    return REPORT_INVALID


def _public_report(report: object, hidden: tuple[str, ...]) -> object:
    """Project one done report to the allowlisted fields; never copy anything else."""
    if report is None or not isinstance(report, Mapping):
        return None if report is None else "unreadable"
    applications = report.get("applications")
    # A non-mapping applications value is malformed: show each application as
    # invalid rather than absent, so it never reads as "no applications".
    malformed = {name: "malformed" for name in REPORT_APPLICATIONS}
    states = (
        applications
        if isinstance(applications, Mapping)
        else {}
        if applications is None
        else malformed
    )
    result = report.get("result")
    failed = report.get("failedCheck")
    return {
        "generation": _public_generation(report.get("generation")),
        "result": result if result in ("ok", "failed") else REPORT_INVALID,
        # An empty failed check means none; any other non-string is invalid.
        "failedCheck": None
        if failed == ""
        else _public_text(failed, _REPORT_CHECK, hidden),
        "k3sVersion": _public_text(report.get("k3sVersion"), _REPORT_VERSION, hidden),
        "sealingFingerprint": _public_text(
            report.get("sealingFingerprint"), _REPORT_SEAL, hidden
        ),
        "applications": {
            name: _public_application(states.get(name), hidden)
            for name in REPORT_APPLICATIONS
        },
    }


def project_reports(reports: object, secret_values: Iterable[str] = ()) -> object:
    """Return the public projection of the node-written done reports.

    Only allowlisted keys survive and every value is validated, so the 7-day
    artifact never holds a raw node-written byte beyond those fields. A value
    that equals or contains one of ``secret_values`` becomes ``invalid``, as on
    the summary path. A node name that does is dropped, so that node does not
    appear in a comment built from the projection.
    """
    if not isinstance(reports, Mapping):
        return None
    hidden = tuple(item for item in secret_values if item)
    return {
        name: _public_report(report, hidden)
        for name, report in sorted(reports.items(), key=lambda item: str(item[0]))
        if isinstance(name, str)
        and _REPORT_NODE.fullmatch(name)
        and not _holds_secret(name, hidden)
    }


def _digest_rows(preview: object, hidden: tuple[str, ...]) -> list[str]:
    """Render the operation table rows, every cell redacted then escaped."""
    rows = []
    for op, type_token, urn, changed, import_id in digest_entries(preview):
        cells = (
            op,
            type_token,
            guard.resource_name(urn),
            ", ".join(changed) or "-",
            import_id or "-",
        )
        rows.append("| " + " | ".join(_safe(c, hidden) for c in cells) + " |")
    return rows


def _wipe_block(
    plan: object, header: Mapping[str, str], hidden: tuple[str, ...]
) -> list[str]:
    """Render the reinstall block, or the unavailable line on a durable backend."""
    if plan is None and header.get("backend", "").startswith(DURABLE_BACKEND):
        # The durable backend always yields a plan; none means fetch or plan failed.
        return [UNAVAILABLE_WIPE_LINE]
    return _wipe_lines(plan, hidden)


def summarize(
    preview: object,
    results: object,
    header: Mapping[str, str],
    secret_values: Iterable[str] = (),
    wipe_plan: object = None,
    done_reports: object = NO_REPORTS,
) -> str:
    """Return the redacted Markdown PR comment for one preview.

    Every value is redacted before it is escaped (``_safe``); the final
    line-level redaction is a second layer, not the only one.
    """
    hidden = tuple(item for item in secret_values if item)
    head = {key: _safe(value, hidden) for key, value in header.items()}
    lines = [
        f"### Contabo `/pulumi {head['environment']} {head['action']}` "
        f"(stack `{head['stack']}`)",
        "",
        f"- Head SHA: `{head['head_sha']}`",
        f"- Operation digest: `{preview_digest(preview)}`",
        f"- Backend: {head['backend']}",
        "",
        "| op | type | resource | changed properties | import id |",
        "| --- | --- | --- | --- | --- |",
        *_digest_rows(preview, hidden),
        "",
        *_wipe_block(wipe_plan, header, hidden),
    ]
    lines.extend(_verified_lines(wipe_plan, hidden))
    report_lines = _report_lines(done_reports, hidden, _join_nodes(wipe_plan))
    if report_lines:
        lines.extend(["", *report_lines])
    lines.extend(["", "Guards:", *_result_lines(results, hidden)])
    return "\n".join(redact_text(line, hidden) for line in lines) + "\n"


# ---------------------------------------------------------------------- authorize


@dataclass(frozen=True)
class Decision:
    """Outcome of ``authorize``; every value is a fixed word or a hex SHA."""

    skip: bool
    authorized: bool
    reason: str
    environment: str = ""
    stack: str = ""
    action: str = ""
    head_sha: str = ""
    head_ref: str = ""

    def output_lines(self) -> list[str]:
        """Return ``key=value`` lines for ``GITHUB_OUTPUT``."""
        return [
            f"skip={str(self.skip).lower()}",
            f"authorized={str(self.authorized).lower()}",
            f"reason={self.reason}",
            f"environment={self.environment}",
            f"stack={self.stack}",
            f"action={self.action}",
            f"head_sha={self.head_sha}",
            f"head_ref={self.head_ref}",
        ]


def _first_line(body: str) -> str:
    """Return the first non-empty line of a comment, stripped."""
    for line in body.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _refuse(reason: str) -> Decision:
    """Return an unauthorized, non-skipped decision."""
    return Decision(skip=False, authorized=False, reason=reason)


def _pull_request_reason(pull: Mapping[str, Any], repository: str) -> str | None:
    """Return why the pull request may not run commands, or None."""
    raw_head = pull.get("head")
    head: Mapping[str, Any] = raw_head if isinstance(raw_head, Mapping) else {}
    repo = head.get("repo")
    head_repo = repo.get("full_name") if isinstance(repo, Mapping) else None
    if pull.get("state") != "open" or pull.get("merged") is not False:
        return "pull-request-not-open"
    if head_repo != repository:
        return "fork-pull-request"
    sha = head.get("sha")
    if not isinstance(sha, str) or not HEAD_SHA.fullmatch(sha):
        return "head-sha-unresolved"
    ref = head.get("ref")
    if not isinstance(ref, str) or not HEAD_BRANCH.fullmatch(ref):
        return "head-ref-invalid"
    return None


def authorize(
    body: str, actor: str, permission: str, pull: Mapping[str, Any], repository: str
) -> Decision:
    """Decide whether a comment may run a Contabo Pulumi command."""
    first = _first_line(body)
    if not COMMAND_PREFIX.match(first):
        return Decision(skip=True, authorized=False, reason="not-a-command")
    match = COMMAND.fullmatch(first)
    if match is None:
        return _refuse("unsupported-command")
    environment, action = match.groups()
    if permission not in WRITE_PERMISSIONS:
        return _refuse("write-permission-required")
    reason = _pull_request_reason(pull, repository)
    if reason is not None:
        return _refuse(reason)
    return Decision(
        skip=False,
        authorized=True,
        reason="authorized",
        environment=environment,
        stack=ENVIRONMENT_STACKS[environment],
        action=action,
        head_sha=str(pull["head"]["sha"]),
        head_ref=str(pull["head"]["ref"]),
    )


def verify_dispatch(
    command: str,
    environment: str,
    event_sha: str,
    dispatch_sha: str,
    pull: Mapping[str, Any],
    repository: str,
) -> Decision:
    """Decide whether a dispatched Contabo Pulumi run may proceed (fix-brief-4).

    ``contabo-pulumi.yml`` runs only through ``workflow_dispatch``; this is
    the one place that re-checks, with a fresh API read, everything the
    intake workflow already checked at dispatch time: the run's own ref
    matches the dispatched SHA (a push between dispatch and this job's
    checkout fails closed), the command and stack are one of the declared
    choices, and the pull request is still open, same-repository, and at
    that exact head SHA.
    """
    if event_sha != dispatch_sha:
        return _refuse("sha-mismatch")
    if command not in OPERATIONS:
        return _refuse("unsupported-command")
    if environment not in ENVIRONMENT_STACKS:
        return _refuse("unsupported-stack")
    reason = _pull_request_reason(pull, repository)
    if reason is not None:
        return _refuse(reason)
    head_sha = str(pull["head"]["sha"])
    if head_sha != dispatch_sha:
        return _refuse("head-sha-mismatch")
    return Decision(
        skip=False,
        authorized=True,
        reason="authorized",
        environment=environment,
        stack=ENVIRONMENT_STACKS[environment],
        action=command,
        head_sha=head_sha,
        head_ref=str(pull["head"]["ref"]),
    )


# --------------------------------------------------------------------------- CLI


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser; every subcommand is read-only."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    found = commands.add_parser("discover", help="list instances and firewalls")
    found.add_argument("--output", type=Path)
    commands.add_parser("preflight", help="name the human step of a missing input")
    delegation = commands.add_parser(
        "delegation", help="refuse a zone that is not delegated to Cloudflare"
    )
    delegation.add_argument("--root", type=Path, default=Path())
    delegation.add_argument(
        "--stack", choices=sorted(ENVIRONMENT_STACKS.values()), required=True
    )
    backend = commands.add_parser(
        "backend-url", help="build the R2 state-backend login URL (G1)"
    )
    backend.add_argument("--account-id", required=True)
    check = commands.add_parser("check", help="run every guard for one stack")
    check.add_argument("--root", type=Path, default=Path())
    check.add_argument(
        "--stack", choices=sorted(ENVIRONMENT_STACKS.values()), required=True
    )
    check.add_argument("--operation", choices=OPERATIONS, required=True)
    check.add_argument("--preview", type=Path, required=True)
    instances_group = check.add_mutually_exclusive_group()
    instances_group.add_argument("--instances", type=Path)
    instances_group.add_argument(
        "--skip-product",
        action="store_true",
        help="omit the live product check (H3); the credentialed job already "
        "ran it with its own --instances before uploading anything",
    )
    check.add_argument("--output", type=Path)
    redacted = commands.add_parser(
        "redact-preview", help="write the trusted redacted copy of a preview"
    )
    redacted.add_argument("--input", type=Path, required=True)
    redacted.add_argument("--output", type=Path, required=True)
    digest = commands.add_parser("digest", help="hash the preview operations")
    digest.add_argument("--preview", type=Path, required=True)
    summary = commands.add_parser("summarize", help="render the PR comment")
    summary.add_argument("--preview", type=Path, required=True)
    summary.add_argument("--results", type=Path)
    summary.add_argument("--reinstall-plan", type=Path)
    summary.add_argument("--done-reports", type=Path)
    summary.add_argument("--output", type=Path, required=True)
    for key in ("environment", "action", "stack", "head-sha", "backend"):
        summary.add_argument(f"--{key}", required=True)
    project = commands.add_parser(
        "project-reports", help="write the allowlisted projection of the done reports"
    )
    project.add_argument("--input", type=Path, required=True)
    project.add_argument("--output", type=Path, required=True)
    allowed = commands.add_parser("authorize", help="parse and authorize a comment")
    allowed.add_argument("--pull-request", type=Path, required=True)
    allowed.add_argument("--repository", required=True)
    verify = commands.add_parser(
        "verify-dispatch",
        help="verify a workflow_dispatch run's SHA, PR state and command/stack",
    )
    verify.add_argument("--pull-request", type=Path, required=True)
    verify.add_argument("--repository", required=True)
    verify.add_argument("--operation", choices=OPERATIONS, required=True)
    verify.add_argument(
        "--environment", choices=sorted(ENVIRONMENT_STACKS), required=True
    )
    verify.add_argument("--event-sha", required=True)
    verify.add_argument("--dispatch-sha", required=True)
    return parser


@dataclass(frozen=True)
class Context:
    """Process inputs shared by the subcommands."""

    environ: Mapping[str, str]
    client_factory: Callable[[Credentials], ContaboReadClient]
    opener: Callable[..., Any]

    @property
    def hidden(self) -> tuple[str, ...]:
        """Return the credential values to scrub from every output."""
        return credential_values(self.environ)


def _write_json(path: Path, document: object) -> None:
    """Write a JSON document with a trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _run_preflight(_args: argparse.Namespace, context: Context) -> int:
    """Refuse a run whose human steps are not done; print input names only."""
    missing = missing_human_steps(context.environ)
    if missing:
        raise StackError(
            "human step not done (docs/cluster-secrets.md), empty inputs: "
            + "; ".join(missing)
        )
    print("every input of the human steps H1 to H3 that this run needs is set")
    return EXIT_OK


def _run_delegation(args: argparse.Namespace, context: Context) -> int:
    """Stop before Pulumi while the zone of the stack is not on Cloudflare (S39.3)."""
    zone = load_stack_configs(args.root)[args.stack].zone_name
    if not zone:
        raise StackError(f"stack {args.stack} names no zone (zeroTrust.zoneName)")
    found = check_delegation(zone, context.opener)
    print(f"zone {zone} is delegated to Cloudflare: {', '.join(found)}")
    return EXIT_OK


def _run_discover(args: argparse.Namespace, context: Context) -> int:
    """List the account's instances and firewalls (GET only)."""
    credentials = credentials_from_env(context.environ)
    summary = discover(context.client_factory(credentials))
    if args.output is not None:
        _write_json(args.output, redact(summary, context.hidden))
    print(
        f"discovered {len(summary['data'])} instances and "
        f"{len(summary['firewalls'])} firewalls; ids are written only to --output"
    )
    return EXIT_OK


def _run_check(args: argparse.Namespace, context: Context) -> int:
    """Run every guard and print (and optionally write) the results."""
    preview = guard.read_json(args.preview)
    instances = None if args.instances is None else guard.read_json(args.instances)
    configs = load_stack_configs(args.root)
    results = run_checks(
        configs,
        args.stack,
        args.operation,
        preview,
        instances,
        include_product=not args.skip_product,
    )
    document = redact([result.as_dict() for result in results], context.hidden)
    if args.output is not None:
        _write_json(args.output, document)
    print(json.dumps(document, indent=2))
    return EXIT_OK if all(result.ok for result in results) else EXIT_FINDINGS


def _run_secret_values(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return every run credential value that is set, for scrubbing."""
    return tuple(environ[name] for name in PREVIEW_SCRUB_ENV if environ.get(name))


def _run_redact_preview(args: argparse.Namespace, context: Context) -> int:
    """Write the redacted preview; nothing of the preview reaches the log."""
    hidden = _run_secret_values(context.environ)
    _write_json(args.output, redact_preview(guard.read_json(args.input), hidden))
    print(f"wrote the redacted preview to {args.output}")
    return EXIT_OK


def _run_backend_url(args: argparse.Namespace, _context: Context) -> int:
    """Print the R2 state-backend login URL for one account id."""
    print(r2_backend_url(args.account_id))
    return EXIT_OK


def _run_digest(args: argparse.Namespace, _context: Context) -> int:
    """Print the operation digest of a preview."""
    print(preview_digest(guard.read_json(args.preview)))
    return EXIT_OK


def _read_done_reports(path: Path | None) -> object:
    """Read the done reports; an unreadable file is reported, never fatal."""
    if path is None:
        return NO_REPORTS
    try:
        return guard.read_json(path)
    except (guard.GuardInputError, RecursionError, ValueError):
        return None


def _run_summarize(args: argparse.Namespace, context: Context) -> int:
    """Write the redacted PR comment of a preview."""
    results = None if args.results is None else guard.read_json(args.results)
    header = {
        "environment": args.environment,
        "action": args.action,
        "stack": args.stack,
        "head_sha": args.head_sha,
        "backend": args.backend,
    }
    wipe_plan = (
        None if args.reinstall_plan is None else guard.read_json(args.reinstall_plan)
    )
    text = summarize(
        guard.read_json(args.preview),
        results,
        header,
        _run_secret_values(context.environ),
        wipe_plan,
        _read_done_reports(args.done_reports),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    return EXIT_OK


def _run_project_reports(args: argparse.Namespace, context: Context) -> int:
    """Write the allowlisted, redacted projection of the node-written done reports."""
    # Scrub the same run credentials as the preview: Contabo, R2, the Pulumi
    # passphrase and the Cloudflare token.
    projection = project_reports(
        _read_done_reports(args.input), _run_secret_values(context.environ)
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(projection, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return EXIT_OK


def _run_authorize(args: argparse.Namespace, context: Context) -> int:
    """Print the ``GITHUB_OUTPUT`` lines of an authorization decision."""
    pull = guard.read_json(args.pull_request)
    if not isinstance(pull, Mapping):
        raise StackError("the pull request input must be a JSON object")
    decision = authorize(
        context.environ.get("COMMENT_BODY", ""),
        context.environ.get("COMMENT_ACTOR", ""),
        context.environ.get("ACTOR_PERMISSION", ""),
        pull,
        args.repository,
    )
    print("\n".join(decision.output_lines()))
    return EXIT_OK


def _run_verify_dispatch(args: argparse.Namespace, _context: Context) -> int:
    """Print the ``GITHUB_OUTPUT`` lines of a dispatch verification decision."""
    pull = guard.read_json(args.pull_request)
    if not isinstance(pull, Mapping):
        raise StackError("the pull request input must be a JSON object")
    decision = verify_dispatch(
        args.operation,
        args.environment,
        args.event_sha,
        args.dispatch_sha,
        pull,
        args.repository,
    )
    print("\n".join(decision.output_lines()))
    return EXIT_OK


COMMANDS: dict[str, Callable[[argparse.Namespace, Context], int]] = {
    "preflight": _run_preflight,
    "delegation": _run_delegation,
    "discover": _run_discover,
    "backend-url": _run_backend_url,
    "check": _run_check,
    "redact-preview": _run_redact_preview,
    "digest": _run_digest,
    "summarize": _run_summarize,
    "project-reports": _run_project_reports,
    "authorize": _run_authorize,
    "verify-dispatch": _run_verify_dispatch,
}


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    client_factory: Callable[[Credentials], ContaboReadClient] = ContaboReadClient,
    opener: Callable[..., Any] | None = None,
) -> int:
    """Run one subcommand; the client is injectable so tests stay offline."""
    args = _build_parser().parse_args(argv)
    context = Context(
        dict(os.environ if environ is None else environ),
        client_factory,
        opener or _default_opener(),
    )
    try:
        return COMMANDS[args.command](args, context)
    except (StackError, OSError, ValueError) as error:
        message = redact_text(str(error), context.hidden)
        print(f"contabo stack refused: {message}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
