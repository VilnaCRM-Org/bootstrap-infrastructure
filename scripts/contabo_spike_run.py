"""Run the Contabo provider spike (issue 749) with an enforced cap and scope.

Every network and subprocess effect sits behind an injected protocol: the
Contabo API client and the Pulumi driver. The runner

* refuses to order when the cumulative ``spike-749-`` count (cancelled
  included) would exceed four servers; every ``pulumi up`` replays the saved
  plan of the preview that passed the cap check;
* cancels and attaches firewalls only for instance ids created by this run,
  with the display-name prefix as a secondary filter, and hard-refuses the
  shared benchmark server at 212.90.121.155;
* names every planned server and firewall ``spike-749-<run token>-...``; the
  per-run token (random hex, prefixed with ``GITHUB_RUN_ID`` when set) is
  stored in the evidence, and adoption and cleanup act only on names that
  carry this run's token;
* persists the planned display names and the pre-run instance ids before any
  ``pulumi up``, so an interrupted run can still be cleaned up by name;
* cancels an ordered server whose product differs from the requested one;
* deletes only the ``spike-749-`` firewalls this run created and reports any
  spike firewall that is left;
* allows only ``pulumi preview`` (plus local ``stack init``) for the
  ``product-preview`` scenario and phase;
* keeps scratch state in a local file backend and always attempts cleanup;
  evidence writes during cleanup are best-effort, and an unsaved evidence
  file still fails the run;
* records probes whose outcome cannot be classified as ``inconclusive``
  errors, so the run exits nonzero;
* writes only a redacted evidence JSON. Credentials come from the
  ``CNTB_OAUTH2_*`` environment variables and are never printed or written.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess  # nosec B404 - the Pulumi CLI is invoked with a fixed argv
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Protocol, cast

import contabo_preapply_guard as guard

DESCRIPTION = "Run the Contabo provider spike with an enforced cap and scope."
SPIKE_PREFIX = "spike-749-"
BENCHMARK_IP = "212.90.121.155"
MAX_SPIKE_INSTANCES = 4
CONFIRM_TOKEN = "ORDER-APPROVED-BY-OWNER"  # nosec B105 - approval phrase
STACK_NAME = "spike-749"
# ``list`` exit code when the instances printed but GET /v1/firewalls failed.
EXIT_FIREWALL_LISTING = 3
AUTH_URL = "https://auth.contabo.com/auth/realms/contabo/protocol/openid-connect/token"
API_BASE = "https://api.contabo.com"
CREDENTIAL_ENV = (
    "CNTB_OAUTH2_CLIENT_ID",
    "CNTB_OAUTH2_CLIENT_SECRET",
    "CNTB_OAUTH2_USER",
    "CNTB_OAUTH2_PASS",
)
REINSTALL_USER_DATA = "#cloud-config\n# spike-749 reinstall probe\n"
INSTANCE_ID = re.compile(r"\d+")
FIREWALL_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
PRODUCT_ID = re.compile(r"[A-Za-z0-9-]{1,32}")
PAGE_SIZE = 100
REDACTED = "[redacted]"
# Per-run ownership token: 8 random hex digits, prefixed with GITHUB_RUN_ID.
RUN_TOKEN = re.compile(r"(?:\d{1,20}-)?[0-9a-f]{8}")
GITHUB_RUN_ID = re.compile(r"\d{1,20}")
MAX_HOLD_SECONDS = 1800
INCONCLUSIVE = "inconclusive"
FINAL_LISTING_FIELDS = (
    "finalActiveSpikeInstances",
    "finalSpikeFirewalls",
    "finalCreatedFirewallIds",
)
UNCANCEL_SOURCE = "documented"
UNCANCEL_NOTE = (
    "documented API behaviour (source: Contabo API reference, no uncancel "
    "operation), not observed"
)
CLOUD_INIT_STATUS = "not-observable-via-api"
EVIDENCE_LIST_FIELDS = (
    "created_instance_ids",
    "errors",
    "cancellations",
    "plannedDisplayNames",
    "preRunInstanceIds",
    "createdFirewallIds",
    "plannedFirewallNames",
    "preRunFirewallIds",
    "firewallDeletions",
)
# A planned name is only safe to clean up by when the pre-run ids are known.
# The account always holds at least the benchmark server, so planned instance
# names with an empty pre-run instance list mean the snapshot is missing. An
# account may legitimately have had no firewall, so that list may be empty.
PLANNED_NAME_GUARDS = (
    ("plannedDisplayNames", "preRunInstanceIds", True),
    ("plannedFirewallNames", "preRunFirewallIds", False),
)
# An id can never be both created by the run and present before it started.
DISJOINT_EVIDENCE_FIELDS = (
    ("created_instance_ids", "preRunInstanceIds"),
    ("createdFirewallIds", "preRunFirewallIds"),
)

PRODUCT_PREVIEW = "product-preview"
SCENARIO_PHASES: dict[str, tuple[str, ...]] = {
    "firewall": ("firewall",),
    "instance": ("instance",),
    "reinstall": ("instance", "reinstall"),
    "destroy": ("instance", "destroy"),
    "cancel-reversal": ("instance", "cancel-reversal"),
    PRODUCT_PREVIEW: (PRODUCT_PREVIEW,),
    "all": ("instance", PRODUCT_PREVIEW, "reinstall", "destroy", "cancel-reversal"),
}
ORDERING_SCENARIOS = frozenset(
    name for name, phases in SCENARIO_PHASES.items() if "instance" in phases
)
PULUMI_COMMANDS = frozenset({"stack init", "stack output", "preview", "up", "destroy"})
# ``stack init`` only writes the local file backend; it never reaches Contabo.
PREVIEW_ONLY_COMMANDS = frozenset({"stack init", "preview"})
CREATE_OPS = frozenset({"create", "create-replacement", "replace"})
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


class SpikeError(RuntimeError):
    """Base class for runner refusals and failures."""


class ScopeViolation(SpikeError):
    """Raised when an action would leave the run's enforced scope."""


class CapExceeded(SpikeError):
    """Raised when an order would exceed the cumulative spike server cap."""


class ContaboApiError(SpikeError):
    """Raised when the Contabo API rejects a request or returns bad data."""


class PulumiCommandError(SpikeError):
    """Raised when a Pulumi command fails or returns malformed output."""


class InconclusiveProbe(SpikeError):
    """Recorded when a probe ends without any of its expected outcomes."""


# --------------------------------------------------------------------- protocols


@dataclass(frozen=True)
class CommandResult:
    """Exit code and captured output of one Pulumi command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


class PulumiDriver(Protocol):
    """Runs one Pulumi CLI command for the scratch program."""

    @property
    def backend_url(self) -> str:
        """Return the backend URL the driver uses for scratch state."""
        ...

    def run(self, args: Sequence[str]) -> CommandResult:
        """Run ``pulumi <args>`` and return its result."""
        ...


class ContaboApi(Protocol):
    """Read and cancel Contabo compute instances."""

    def list_instances(self) -> list[dict[str, Any]]:
        """Return every instance of the account across all pages."""
        ...

    def get_instance(self, instance_id: str) -> dict[str, Any]:
        """Return one instance record."""
        ...

    def cancel_instance(self, instance_id: str) -> int:
        """Cancel one instance and return the HTTP status code."""
        ...

    def list_images(self) -> list[dict[str, Any]]:
        """Return every standard image across all pages."""
        ...

    def list_firewalls(self) -> list[dict[str, Any]]:
        """Return every firewall of the account across all pages."""
        ...

    def delete_firewall(self, firewall_id: str) -> int:
        """Delete one firewall and return the HTTP status code."""
        ...


# ------------------------------------------------------------------ HTTP client


@dataclass(frozen=True)
class Credentials:
    """Contabo OAuth2 password-grant credentials; never rendered in repr."""

    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    user: str = field(repr=False)
    password: str = field(repr=False)

    def values(self) -> tuple[str, ...]:
        """Return the raw values so evidence writing can scrub them."""
        return (self.client_id, self.client_secret, self.user, self.password)


def credentials_from_env(environ: Mapping[str, str]) -> Credentials:
    """Load credentials from ``CNTB_OAUTH2_*``; name only the missing variables."""
    missing = [name for name in CREDENTIAL_ENV if not environ.get(name)]
    if missing:
        raise SpikeError(f"missing environment variables: {', '.join(missing)}")
    return Credentials(*(environ[name] for name in CREDENTIAL_ENV))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a bearer token never follows to another host."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Return None so urllib raises instead of following the redirect."""
        return None


def _default_opener() -> Callable[..., Any]:
    """Return the redirect-refusing urllib opener."""
    return urllib.request.build_opener(_NoRedirect).open


def _decode(status: int, raw: bytes) -> object:
    """Decode a JSON response body; empty bodies decode to None."""
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as error:
        raise ContaboApiError(f"HTTP {status} returned a non-JSON body") from error


def _instance_path(instance_id: str) -> str:
    """Return the API path of one instance after validating the id."""
    if not INSTANCE_ID.fullmatch(instance_id):
        raise ScopeViolation(f"refusing malformed instance id {instance_id!r}")
    return f"/v1/compute/instances/{instance_id}"


def _firewall_path(firewall_id: str) -> str:
    """Return the API path of one firewall after validating the id."""
    if not FIREWALL_ID.fullmatch(firewall_id):
        raise ScopeViolation(f"refusing malformed firewall id {firewall_id!r}")
    return f"/v1/firewalls/{firewall_id}"


class HttpContaboApi:
    """Contabo API client over urllib with an injectable opener."""

    def __init__(
        self,
        credentials: Credentials,
        opener: Callable[..., Any] | None = None,
        timeout: float = 30.0,
    ) -> None:
        """Store credentials and the opener; no request is made yet."""
        self._credentials = credentials
        self._open = opener or _default_opener()
        self._timeout = timeout
        self._token: str | None = None

    def _send(self, request: urllib.request.Request) -> tuple[int, object]:
        """Send a request; HTTP errors return their status with no body."""
        try:
            with self._open(request, timeout=self._timeout) as response:
                status = int(response.status)
                return status, _decode(status, response.read())
        except urllib.error.HTTPError as error:
            error.close()
            return int(error.code), None

    def _access_token(self) -> str:
        """Fetch and cache an OAuth2 access token with the password grant."""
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
            status, payload = self._send(request)
            token = payload.get("access_token") if isinstance(payload, dict) else None
            if status != 200 or not isinstance(token, str) or not token:
                raise ContaboApiError(f"token request failed with HTTP {status}")
            self._token = token
        return self._token

    def _request(
        self, method: str, path: str, body: object | None
    ) -> tuple[int, object]:
        """Send one API request with a bearer token and a fresh request id."""
        headers = {
            "Authorization": f"Bearer {self._access_token()}",
            "x-request-id": str(uuid.uuid4()),
            "Content-Type": "application/json",
        }
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(  # nosec B310 - fixed https base URL
            f"{API_BASE}{path}", data=data, method=method, headers=headers
        )
        return self._send(request)

    def _call(
        self, method: str, path: str, body: object | None = None
    ) -> tuple[int, object]:
        """Call the API; refresh an expired token once on HTTP 401."""
        status, payload = self._request(method, path, body)
        if status == 401:
            self._token = None
            status, payload = self._request(method, path, body)
        return status, payload

    def _get_pages(self, path: str, query: Mapping[str, str]) -> list[dict[str, Any]]:
        """Follow every page until the API reports no further page."""
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            params = urllib.parse.urlencode({**query, "page": page, "size": PAGE_SIZE})
            status, payload = self._call("GET", f"{path}?{params}")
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
        return self._get_pages("/v1/compute/instances", {})

    def list_images(self) -> list[dict[str, Any]]:
        """Return every standard image across all pages."""
        return self._get_pages("/v1/compute/images", {"standardImage": "true"})

    def get_instance(self, instance_id: str) -> dict[str, Any]:
        """Return one instance record."""
        status, payload = self._call("GET", _instance_path(instance_id))
        data = payload.get("data") if isinstance(payload, dict) else None
        if status != 200 or not isinstance(data, list) or len(data) != 1:
            raise ContaboApiError(f"GET instance {instance_id} failed: HTTP {status}")
        if not isinstance(data[0], dict):
            raise ContaboApiError(f"GET instance {instance_id} is malformed")
        return data[0]

    def cancel_instance(self, instance_id: str) -> int:
        """Cancel one instance and return the HTTP status code."""
        status, _payload = self._call(
            "POST", f"{_instance_path(instance_id)}/cancel", {}
        )
        return status

    def list_firewalls(self) -> list[dict[str, Any]]:
        """Return every firewall of the account across all pages."""
        return self._get_pages("/v1/firewalls", {})

    def delete_firewall(self, firewall_id: str) -> int:
        """Delete one firewall and return the HTTP status code."""
        status, _payload = self._call("DELETE", _firewall_path(firewall_id))
        return status


# ----------------------------------------------------------------- Pulumi driver


def _driver_env(environ: Mapping[str, str], state_dir: Path) -> dict[str, str]:
    """Return the Pulumi environment: local file backend, no cloud identity."""
    env = {
        key: value
        for key, value in environ.items()
        if key != "PULUMI_ACCESS_TOKEN" and not key.startswith("AWS_")
    }
    env.update(
        {
            "PULUMI_BACKEND_URL": state_dir.resolve().as_uri(),
            "PULUMI_CONFIG_PASSPHRASE": secrets.token_urlsafe(32),
            "PULUMI_SKIP_UPDATE_CHECK": "true",
        }
    )
    return env


class SubprocessPulumiDriver:
    """Run the Pulumi CLI against the scratch program and a local file backend."""

    def __init__(
        self,
        program_dir: Path,
        state_dir: Path,
        *,
        environ: Mapping[str, str],
        runner: Callable[..., Any] = subprocess.run,
        pulumi_bin: str | None = None,
    ) -> None:
        """Prepare a local file backend and an isolated scratch passphrase."""
        resolved = pulumi_bin or shutil.which("pulumi")
        if not resolved:
            raise SpikeError("the pulumi CLI is not on PATH")
        state_dir.mkdir(parents=True, exist_ok=True)
        self._env = _driver_env(environ, state_dir)
        self._pulumi = resolved
        self._program_dir = program_dir
        self._runner = runner

    @property
    def backend_url(self) -> str:
        """Return the local file backend URL used for scratch state."""
        return self._env["PULUMI_BACKEND_URL"]

    def run(self, args: Sequence[str]) -> CommandResult:
        """Run ``pulumi -C <program> --non-interactive <args>``."""
        completed = self._runner(  # nosec B603 - fixed pulumi argv, no shell
            [self._pulumi, "-C", str(self._program_dir), "--non-interactive", *args],
            env=self._env,
            capture_output=True,
            text=True,
            check=False,
            timeout=3600,
        )
        return CommandResult(completed.returncode, completed.stdout, completed.stderr)


def _command_name(args: Sequence[str]) -> str:
    """Return the Pulumi command name used by the scope gate."""
    if not args:
        return ""
    return " ".join(args[:2]) if args[0] == "stack" else args[0]


def gate_pulumi_command(scenario: str, phase: str, args: Sequence[str]) -> str:
    """Return the command name or raise when the scope forbids the command."""
    command = _command_name(args)
    if command not in PULUMI_COMMANDS:
        raise ScopeViolation(f"refusing unsupported pulumi command {command!r}")
    if PRODUCT_PREVIEW in (scenario, phase) and command not in PREVIEW_ONLY_COMMANDS:
        raise ScopeViolation(
            f"{PRODUCT_PREVIEW} is preview-only; refusing pulumi {command}"
        )
    if command == "up" and "--plan" not in args:
        raise ScopeViolation("pulumi up must replay a saved, cap-checked plan")
    return command


def run_pulumi(
    driver: PulumiDriver, scenario: str, phase: str, args: Sequence[str]
) -> CommandResult:
    """Run a Pulumi command after the scope gate; refusals make no call."""
    gate_pulumi_command(scenario, phase, args)
    return driver.run(list(args))


# ---------------------------------------------------------------------- redaction


def _is_sensitive(key: str) -> bool:
    """Return True for keys that may carry credentials or instance secrets."""
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def _scrub(value: str, hidden: tuple[str, ...]) -> str:
    """Replace a string that contains any known secret value."""
    return REDACTED if any(item in value for item in hidden) else value


def _redact(value: object, hidden: tuple[str, ...]) -> object:
    """Recursively drop sensitive keys and scrub secret-bearing strings."""
    if isinstance(value, Mapping):
        return {
            str(key): _redact(item, hidden)
            for key, item in value.items()
            if not _is_sensitive(str(key))
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, hidden) for item in value]
    if isinstance(value, str):
        return _scrub(value, hidden)
    return value


def redact(value: object, secret_values: Iterable[str] = ()) -> object:
    """Drop sensitive keys and scrub known secret values recursively."""
    return _redact(value, tuple(item for item in secret_values if item))


def write_evidence(
    path: Path, evidence: Mapping[str, Any], secret_values: Iterable[str] = ()
) -> None:
    """Write the redacted evidence JSON durably; nothing else is persisted.

    The document is flushed and fsynced to a sibling file and then renamed, so
    an interrupted run leaves either the previous or the new complete file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    document = redact(evidence, tuple(secret_values))
    staging = path.with_name(f"{path.name}.tmp")
    with staging.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staging, path)


def instance_summary(instance: Mapping[str, Any]) -> dict[str, Any]:
    """Return only the non-secret fields of an API instance record."""
    return {
        "instanceId": str(instance.get("instanceId", "")),
        "displayName": instance.get("displayName"),
        "productId": instance.get("productId"),
        "imageId": instance.get("imageId"),
        "status": instance.get("status"),
        "cancelDate": instance.get("cancelDate") or None,
    }


def firewall_summary(firewall: Mapping[str, Any]) -> dict[str, Any]:
    """Return only the id, name and status of an API firewall record."""
    return {
        "firewallId": str(firewall.get("firewallId", "")),
        "name": firewall.get("name"),
        "status": firewall.get("status"),
    }


def cloud_init_payload_matches(
    instance: Mapping[str, Any], expected: str
) -> bool | None:
    """Compare the API's read-back userData with the request; None if absent.

    Only the comparison is recorded, never the payload itself. The API does
    not report whether cloud-init ran, so a match is not proof of execution.
    """
    value = instance.get("userData")
    return value == expected if isinstance(value, str) else None


def _plugin_entry(item: Mapping[str, Any]) -> dict[str, str]:
    """Return only the name, kind and version of one plugin listing entry."""
    return {key: str(item.get(key, "")) for key in ("name", "kind", "version")}


def plugin_versions(document: object) -> list[dict[str, str]]:
    """Return name, kind and version of each ``pulumi plugin ls --json`` entry."""
    if not isinstance(document, list):
        raise SpikeError("the pulumi plugin listing must be a JSON list")
    return [
        _plugin_entry(cast("dict[str, Any]", item))
        for item in document
        if isinstance(item, dict)
    ]


def preview_operations(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return op, type and changed property names of each preview step."""
    steps = document.get("steps")
    operations: list[dict[str, Any]] = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, Mapping):
            continue
        state = guard.step_state(step)
        operations.append(
            {
                "op": step.get("op"),
                "type": state.get("type"),
                "urn": step.get("urn"),
                "changed": sorted(guard.changed_properties(step)),
            }
        )
    return operations


# ------------------------------------------------------------------ scope helpers


def _ipv4(instance: Mapping[str, Any]) -> str | None:
    """Return the primary IPv4 address of an API instance record."""
    config = instance.get("ipConfig")
    v4 = config.get("v4") if isinstance(config, Mapping) else None
    ip = v4.get("ip") if isinstance(v4, Mapping) else None
    return ip if isinstance(ip, str) else None


def _has_spike_prefix(name: object) -> bool:
    """Return True for a string name that carries the spike prefix."""
    return isinstance(name, str) and name.startswith(SPIKE_PREFIX)


def is_spike_instance(instance: Mapping[str, Any]) -> bool:
    """Return True for an instance whose display name carries the spike prefix."""
    return _has_spike_prefix(instance.get("displayName"))


def new_run_token(environ: Mapping[str, str]) -> str:
    """Return a fresh run token: 8 random hex, after GITHUB_RUN_ID when set."""
    random_part = secrets.token_hex(4)
    run_id = environ.get("GITHUB_RUN_ID", "")
    return f"{run_id}-{random_part}" if GITHUB_RUN_ID.fullmatch(run_id) else random_part


def owner_prefix(run_token: str) -> str:
    """Return the name prefix that marks resources of one run."""
    return f"{SPIKE_PREFIX}{run_token}-"


def owns(name: object, run_token: str) -> bool:
    """Return True for a string name that carries the run's token."""
    return isinstance(name, str) and name.startswith(owner_prefix(run_token))


def assert_owned(kind: str, item_id: str, name: object, run_token: str) -> None:
    """Refuse a resource whose name does not carry this run's token."""
    if not owns(name, run_token):
        raise ScopeViolation(
            f"{kind} {item_id} does not carry this run's token {run_token}"
        )


def spike_firewalls(firewalls: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Return every firewall whose name carries the spike prefix."""
    return [item for item in firewalls if _has_spike_prefix(item.get("name"))]


def assert_firewall_in_scope(
    firewall_id: str, firewall: Mapping[str, Any], created: Iterable[str]
) -> None:
    """Refuse any firewall that this run did not create or that is not a spike."""
    if firewall_id not in set(created):
        raise ScopeViolation(f"firewall {firewall_id} was not created by this run")
    if not _has_spike_prefix(firewall.get("name")):
        raise ScopeViolation(f"firewall {firewall_id} lacks the {SPIKE_PREFIX} prefix")


def spike_instances(instances: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Return every spike instance, cancelled ones included."""
    return [item for item in instances if is_spike_instance(item)]


def active_spike_instances(
    instances: Iterable[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Return spike instances that are not cancelled yet."""
    return [item for item in spike_instances(instances) if not item.get("cancelDate")]


def enforce_cap(existing: int, new: int) -> None:
    """Refuse an order that would exceed the cumulative spike server cap."""
    if new > 0 and existing + new > MAX_SPIKE_INSTANCES:
        raise CapExceeded(
            f"{existing} spike servers exist (cancelled included) and {new} more "
            f"would exceed the cap of {MAX_SPIKE_INSTANCES}"
        )


def assert_in_scope(
    instance_id: str, instance: Mapping[str, Any], created: Iterable[str]
) -> None:
    """Refuse any instance that this run did not create or that is shared."""
    if instance_id not in set(created):
        raise ScopeViolation(f"instance {instance_id} was not created by this run")
    if _ipv4(instance) == BENCHMARK_IP:
        raise ScopeViolation(f"instance {instance_id} is the shared benchmark node")
    if not is_spike_instance(instance):
        raise ScopeViolation(f"instance {instance_id} lacks the {SPIKE_PREFIX} prefix")


def validate_attach_ids(requested: Iterable[str], created: Iterable[str]) -> list[str]:
    """Allow firewall attachment only to instance ids created by this run."""
    created_set = set(created)
    ids = sorted(set(requested))
    foreign = [item for item in ids if item not in created_set]
    if foreign:
        raise ScopeViolation(
            f"refusing to attach the firewall to foreign ids {', '.join(foreign)}"
        )
    return ids


def count_instance_creates(document: Mapping[str, Any]) -> int:
    """Count distinct instance URNs a preview would order (replacements too)."""
    return len(
        {
            operation["urn"] or f"<step {index}>"
            for index, operation in enumerate(preview_operations(document))
            if operation["op"] in CREATE_OPS
            and guard.is_contabo_type(operation["type"], "Instance")
        }
    )


def pick_alternative_image(images: Iterable[Mapping[str, Any]], current: object) -> str:
    """Pick a different standard Linux Ubuntu image; never a licensed OS."""
    for image in images:
        image_id = image.get("imageId")
        name = str(image.get("name", "")).lower()
        if (
            isinstance(image_id, str)
            and image_id != current
            and image.get("osType") == "Linux"
            and image.get("standardImage") is True
            and "ubuntu" in name
        ):
            return image_id
    raise SpikeError("no alternative standard Ubuntu image is available")


def _config_flags(config: Mapping[str, str]) -> list[str]:
    """Render ``spike:`` config values as Pulumi ``--config`` flags."""
    flags: list[str] = []
    for key, value in sorted(config.items()):
        flags.extend(["--config", f"spike:{key}={value}"])
    return flags


def _mentions(result: CommandResult, needle: str) -> bool:
    """Return True when a command's output mentions the given marker."""
    return needle in f"{result.stdout}\n{result.stderr}".lower()


def _parse_json(result: CommandResult) -> dict[str, Any] | None:
    """Parse a command's stdout as a JSON object; None when it is not one."""
    try:
        document = json.loads(result.stdout)
    except ValueError:
        return None
    return document if isinstance(document, dict) else None


def _error_entry(error: BaseException) -> dict[str, str]:
    """Describe an error; only runner and guard messages are known to be safe."""
    if not isinstance(error, (SpikeError, guard.GuardInputError)):
        return {"type": type(error).__name__, "message": "unexpected error"}
    entry = {"type": type(error).__name__, "message": str(error)}
    if isinstance(error, InconclusiveProbe):
        entry["class"] = INCONCLUSIVE
    return entry


def _is_2xx(status: int) -> bool:
    """Return True for a successful HTTP status."""
    return 200 <= status < 300


def _probe_state(instances: Iterable[Mapping[str, Any]]) -> list[tuple[Any, ...]]:
    """Return id, image and status of each instance to detect a change."""
    return [
        (str(item.get("instanceId")), item.get("imageId"), item.get("status"))
        for item in instances
    ]


def _instance_ops(operations: Iterable[Mapping[str, Any]]) -> list[str]:
    """Return the plan operations of the Contabo instance steps."""
    return [
        str(item["op"])
        for item in operations
        if guard.is_contabo_type(item["type"], "Instance")
    ]


# ------------------------------------------------------------------------- runner


@dataclass
class SpikeRun:
    """State and phases of one spike run; all effects use injected clients."""

    api: ContaboApi
    driver: PulumiDriver
    scenario: str
    product_id: str
    evidence_path: Path
    plan_dir: Path
    upgrade_product_id: str = ""
    secret_values: tuple[str, ...] = ()
    run_token: str = field(default_factory=lambda: secrets.token_hex(4))
    hold_seconds: int = 0
    sleep: Callable[[float], None] = time.sleep
    cleaning: bool = False
    evidence_unsaved: bool = False
    created: set[str] = field(default_factory=set)
    cancelled: set[str] = field(default_factory=set)
    pre_run_ids: set[str] = field(default_factory=set)
    display_names: set[str] = field(default_factory=set)
    pre_run_firewall_ids: set[str] = field(default_factory=set)
    firewall_names: set[str] = field(default_factory=set)
    created_firewalls: set[str] = field(default_factory=set)
    deleted_firewalls: set[str] = field(default_factory=set)
    instance_config: dict[str, str] = field(default_factory=dict)
    stack_ready: bool = False
    pending_plan: tuple[str, Path] | None = None
    plan_count: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the scenario and backend, then seed the evidence document."""
        if self.scenario not in SCENARIO_PHASES:
            raise SpikeError(f"unknown scenario {self.scenario!r}")
        if not self.driver.backend_url.startswith("file://"):
            raise ScopeViolation("scratch state must use a local file backend")
        if not RUN_TOKEN.fullmatch(self.run_token):
            raise SpikeError("the run token must be 8 hex digits, after a run id")
        if not 0 <= self.hold_seconds <= MAX_HOLD_SECONDS:
            raise SpikeError(f"the observation hold must be 0..{MAX_HOLD_SECONDS} s")
        if self.hold_seconds and "reinstall" not in SCENARIO_PHASES[self.scenario]:
            raise SpikeError("the observation hold applies only to reinstall runs")
        self.evidence = {
            "schema": "contabo-spike-evidence/v1",
            "scenario": self.scenario,
            # Not named "...token": the redaction drops keys containing that.
            "runTag": self.run_token,
            "stack": STACK_NAME,
            "phases": [],
            "created_instance_ids": [],
            "cancellations": [],
            "firewallDeletions": [],
            "errors": [],
        }

    # -- evidence ---------------------------------------------------------------

    @property
    def owner_prefix(self) -> str:
        """Return the name prefix of resources this run plans."""
        return owner_prefix(self.run_token)

    @property
    def firewall_name(self) -> str:
        """Return the name of the firewall this run plans."""
        return f"{self.owner_prefix}fw"

    def save(self) -> None:
        """Persist the redacted evidence, including the cleanup keys, durably.

        Before cleanup a failed write raises, so no ``up`` runs without its
        cleanup keys on disk. During cleanup the write is best-effort: the
        evidence stays in memory, the remaining cleanup actions continue, and
        ``evidence_unsaved`` makes the run fail unless a later write succeeds.
        """
        if not self.cleaning:
            self._write()
            return
        try:
            self._write()
        except Exception as error:  # noqa: BLE001 - cleanup must always continue
            self.evidence_unsaved = True
            print(
                f"contabo spike evidence write failed ({type(error).__name__}); "
                "cleanup continues",
                file=sys.stderr,
            )
        else:
            self.evidence_unsaved = False

    def _write(self) -> None:
        """Write the redacted evidence with the current cleanup keys."""
        self.evidence.update(
            {
                "created_instance_ids": sorted(self.created),
                "plannedDisplayNames": sorted(self.display_names),
                "preRunInstanceIds": sorted(self.pre_run_ids),
                "createdFirewallIds": sorted(self.created_firewalls),
                "plannedFirewallNames": sorted(self.firewall_names),
                "preRunFirewallIds": sorted(self.pre_run_firewall_ids),
            }
        )
        write_evidence(self.evidence_path, self.evidence, self.secret_values)

    def record(self, phase: str, **values: Any) -> None:
        """Append one phase observation and persist the evidence."""
        self.evidence["phases"].append({"phase": phase, **values})
        self.save()

    def record_error(self, error: BaseException) -> None:
        """Record a refusal or failure without any credential values."""
        self.evidence["errors"].append(_error_entry(error))
        self.save()

    # -- pulumi -----------------------------------------------------------------

    def pulumi(self, phase: str, args: Sequence[str]) -> CommandResult:
        """Run a gated Pulumi command for the scratch stack."""
        return run_pulumi(
            self.driver, self.scenario, phase, [*args, "--stack", STACK_NAME]
        )

    def ensure_stack(self, phase: str) -> None:
        """Create the scratch stack in the local file backend once."""
        if self.stack_ready:
            return
        args = ["stack", "init", STACK_NAME]
        result = run_pulumi(self.driver, self.scenario, phase, args)
        if result.returncode != 0:
            raise PulumiCommandError("pulumi stack init failed")
        self.stack_ready = True

    def preview_raw(
        self, phase: str, config: Mapping[str, str], *, save_plan: bool = True
    ) -> tuple[CommandResult, dict[str, Any] | None]:
        """Run ``pulumi preview --json``; optionally save the plan for ``up``."""
        args = ["preview", "--json", *_config_flags(config)]
        plan: Path | None = None
        if save_plan:
            self.plan_count += 1
            plan = self.plan_dir / f"{self.plan_count:02d}-{phase}.plan.json"
            args.extend(["--save-plan", str(plan)])
        self.pending_plan = None
        result = self.pulumi(phase, args)
        document = _parse_json(result)
        if plan is not None and result.returncode == 0 and document is not None:
            self.pending_plan = (phase, plan)
        return result, document

    def preview(
        self, phase: str, config: Mapping[str, str], *, save_plan: bool = True
    ) -> dict[str, Any]:
        """Run a preview that must succeed and return its JSON document."""
        result, document = self.preview_raw(phase, config, save_plan=save_plan)
        if result.returncode != 0 or document is None:
            raise PulumiCommandError(
                f"pulumi preview for {phase} failed (exit {result.returncode})"
            )
        return document

    def apply(self, phase: str, document: Mapping[str, Any]) -> CommandResult:
        """Check the cap against the preview, then replay its saved plan."""
        pending, self.pending_plan = self.pending_plan, None
        if pending is None or pending[0] != phase:
            raise ScopeViolation(f"phase {phase} has no saved plan from its preview")
        creates = count_instance_creates(document)
        if creates:
            enforce_cap(self.spike_count(), creates)
        return self.pulumi(phase, ["up", "--yes", "--plan", str(pending[1])])

    def output_instance_ids(self, phase: str) -> list[str]:
        """Read the ``instanceIds`` stack output without secret values."""
        result = self.pulumi(phase, ["stack", "output", "--json"])
        if result.returncode != 0:
            raise PulumiCommandError(
                f"pulumi stack output failed (exit {result.returncode})"
            )
        outputs = _parse_json(CommandResult(0, result.stdout or "{}"))
        if outputs is None:
            raise PulumiCommandError("pulumi stack output returned no JSON object")
        ids = outputs.get("instanceIds")
        return [str(item) for item in ids] if isinstance(ids, list) else []

    def base_config(self, scenario: str) -> dict[str, str]:
        """Return the config shared by every instance phase."""
        return {"scenario": scenario, "productId": self.product_id}

    # -- scope ------------------------------------------------------------------

    def snapshot(self) -> None:
        """Record which instances existed before this run could order any."""
        listing = self.api.list_instances()
        self.pre_run_ids = {str(item.get("instanceId")) for item in listing}
        self.evidence["preRunSpikeServers"] = len(spike_instances(listing))
        if "firewall" in SCENARIO_PHASES[self.scenario]:
            self.pre_run_firewall_ids = {
                str(item.get("firewallId")) for item in self.api.list_firewalls()
            }
        self.save()

    def adopt(self, ids: Iterable[str]) -> None:
        """Add ids this run ordered to the created set after scope checks.

        ``assert_in_scope`` runs before the id is added or saved, so the
        benchmark node or an unprefixed server never reaches
        ``created_instance_ids`` and a later ``cleanup --evidence`` never acts
        on it.
        """
        for instance_id in ids:
            if instance_id in self.created:
                continue
            if instance_id in self.pre_run_ids:
                raise ScopeViolation(
                    f"instance {instance_id} existed before this run started"
                )
            _instance_path(instance_id)
            instance = self.api.get_instance(instance_id)
            assert_in_scope(instance_id, instance, {*self.created, instance_id})
            assert_owned(
                "instance", instance_id, instance.get("displayName"), self.run_token
            )
            self.created.add(instance_id)
            self.save()

    def adopt_outputs(self, phase: str) -> list[str]:
        """Adopt the instance ids reported by the stack outputs."""
        ids = self.output_instance_ids(phase)
        self.adopt(ids)
        return ids

    def adopt_listing_diff(self) -> None:
        """Adopt new instances that carry a display name this run ordered."""
        new_ids = {
            str(item.get("instanceId"))
            for item in self.api.list_instances()
            if item.get("displayName") in self.display_names
        }
        self.adopt(sorted(new_ids - self.pre_run_ids - self.created))

    def adopt_planned_leftovers(self) -> None:
        """Adopt every unrecorded instance named as planned by this run.

        This covers an ``up`` that was interrupted after Contabo provisioned
        the server. Each id is adopted separately so one out-of-scope server
        (for example the benchmark node) does not hide the others; adoption and
        cancellation still pass ``assert_in_scope``.
        """
        if not self.display_names:
            return
        known = self.pre_run_ids | self.created
        for item in self.api.list_instances():
            instance_id = str(item.get("instanceId"))
            if item.get("displayName") in self.display_names and (
                instance_id not in known
            ):
                self._attempt(partial(self.adopt, [instance_id]))

    def _is_run_firewall(self, firewall: Mapping[str, Any]) -> bool:
        """Return True for a firewall named as planned by this run, not pre-run."""
        name = firewall.get("name")
        return (
            name in self.firewall_names
            and owns(name, self.run_token)
            and str(firewall.get("firewallId")) not in self.pre_run_firewall_ids
        )

    def adopt_firewalls(self) -> None:
        """Adopt firewalls named as planned that did not exist before the run."""
        if not self.firewall_names:
            return
        for item in self.api.list_firewalls():
            if self._is_run_firewall(item):
                firewall_id = str(item.get("firewallId"))
                _firewall_path(firewall_id)
                self.created_firewalls.add(firewall_id)
        self.save()

    def delete_firewall(
        self, firewall_id: str, present: Mapping[str, Mapping[str, Any]]
    ) -> None:
        """Delete one created firewall that is still listed, after scope checks.

        A rejected DELETE leaves the firewall pending, so a later pass retries
        it and ``cleanup_incomplete`` reports it.
        """
        entry: dict[str, Any] = {"firewallId": firewall_id}
        firewall = present.get(firewall_id)
        if firewall is None:
            entry["alreadyGone"] = True
            self.deleted_firewalls.add(firewall_id)
        else:
            assert_firewall_in_scope(firewall_id, firewall, self.created_firewalls)
            assert_owned("firewall", firewall_id, firewall.get("name"), self.run_token)
            status = self.api.delete_firewall(firewall_id)
            entry["httpStatus"] = status
            if _is_2xx(status):
                self.deleted_firewalls.add(firewall_id)
        self.evidence["firewallDeletions"].append(entry)
        self.save()

    def delete_created_firewalls(self) -> None:
        """Delete created firewalls that ``pulumi destroy`` left behind."""
        pending = sorted(self.created_firewalls - self.deleted_firewalls)
        if not pending:
            return
        present = {
            str(item.get("firewallId")): item for item in self.api.list_firewalls()
        }
        for firewall_id in pending:
            self._attempt(partial(self.delete_firewall, firewall_id, present))

    def verify_ordered_products(self) -> None:
        """Cancel and fail when an ordered server reports another product."""
        wrong = [
            instance_id
            for instance_id in sorted(self.created - self.cancelled)
            if str(self.api.get_instance(instance_id).get("productId"))
            != self.product_id
        ]
        for instance_id in wrong:
            self.cancel(instance_id)
        if wrong:
            raise ScopeViolation(
                f"ordered instances {', '.join(wrong)} report a product other than "
                f"{self.product_id}; they were cancelled"
            )

    def spike_count(self) -> int:
        """Return the cumulative spike server count, cancelled included."""
        return len(spike_instances(self.api.list_instances()))

    def attach_ids(self) -> list[str]:
        """Return the created ids a firewall may attach to, scope-checked."""
        ids = validate_attach_ids(self.created, self.created)
        for instance_id in ids:
            assert_in_scope(
                instance_id, self.api.get_instance(instance_id), self.created
            )
        return ids

    def cancel(self, instance_id: str) -> None:
        """Cancel one created instance through the API after scope checks.

        Every response is recorded. The id counts as cancelled only after a
        2xx response or when a read shows a ``cancelDate``; otherwise a later
        ``cancel_created`` in the same run retries it.
        """
        if instance_id not in self.created:
            raise ScopeViolation(f"instance {instance_id} was not created by this run")
        instance = self.api.get_instance(instance_id)
        assert_in_scope(instance_id, instance, self.created)
        assert_owned(
            "instance", instance_id, instance.get("displayName"), self.run_token
        )
        entry: dict[str, Any] = {"instanceId": instance_id}
        done = bool(instance.get("cancelDate"))
        if done:
            entry["alreadyCancelled"] = True
        else:
            status = self.api.cancel_instance(instance_id)
            entry["httpStatus"] = status
            done = _is_2xx(status)
        self.evidence["cancellations"].append(entry)
        self.save()
        if done or self.api.get_instance(instance_id).get("cancelDate"):
            self.cancelled.add(instance_id)

    def cancel_created(self) -> None:
        """Try to cancel every created instance; one failure does not stop others."""
        for instance_id in sorted(self.created - self.cancelled):
            try:
                self.cancel(instance_id)
            except Exception as error:  # noqa: BLE001 - record, keep cancelling
                self.record_error(error)

    # -- phases -----------------------------------------------------------------

    def record_inconclusive(self, message: str) -> None:
        """Record a probe without any expected outcome as a run error."""
        self.record_error(InconclusiveProbe(message))

    def phase_firewall(self) -> None:
        """Try the empty source CIDR firewall and record a provider panic.

        Expected outcomes: the preview panics, or it succeeds and ``up`` is
        tried. A failed preview without a panic marker is inconclusive.
        """
        config = {
            "scenario": "firewall",
            "firewallName": self.firewall_name,
            "attachInstanceIds": json.dumps(self.attach_ids()),
        }
        self.ensure_stack("firewall")
        result, document = self.preview_raw("firewall", config)
        values: dict[str, Any] = {
            "previewExitCode": result.returncode,
            "previewPanicSeen": _mentions(result, "panic"),
        }
        if document is not None:
            values["preview"] = preview_operations(document)
            values["guardFindings"] = len(guard.check_firewall(document).findings)
        if self.pending_plan is not None and document is not None:
            self.firewall_names.add(self.firewall_name)
            self.save()
            applied = self.apply("firewall", document)
            values["upExitCode"] = applied.returncode
            values["upPanicSeen"] = _mentions(applied, "panic")
            self.adopt_firewalls()
            values["createdFirewallIds"] = sorted(self.created_firewalls)
        self.record("firewall", **values)
        if result.returncode != 0 and not values["previewPanicSeen"]:
            self.record_inconclusive(
                f"firewall preview exited {result.returncode} without a panic marker"
            )

    def phase_instance(self) -> None:
        """Order one Cloud VPS 8 NVMe after the cumulative cap check."""
        existing = self.spike_count()
        display_name = f"{self.owner_prefix}{existing + 1}"
        config = {**self.base_config("instance"), "displayName": display_name}
        self.ensure_stack("instance")
        document = self.preview("instance", config)
        planned = count_instance_creates(document)
        if planned != 1:
            raise ScopeViolation(
                f"the instance preview must plan exactly one server, got {planned}"
            )
        # Persist the planned name and pre-run ids before up: a crash after
        # Contabo provisions the server must still be cleanable by name.
        self.display_names.add(display_name)
        self.save()
        result = self.apply("instance", document)
        self.adopt_listing_diff()
        if result.returncode != 0:
            self.record("instance", upExitCode=result.returncode)
            raise PulumiCommandError("pulumi up for the instance phase failed")
        ids = self.adopt_outputs("instance")
        self.instance_config = config
        self.record(
            "instance",
            existingSpikeServers=existing,
            preview=preview_operations(document),
            upExitCode=result.returncode,
            instances=[instance_summary(self.api.get_instance(i)) for i in ids],
        )
        self.verify_ordered_products()

    def _require_created(self, phase: str) -> list[str]:
        """Return created ids or refuse a phase that needs an instance."""
        if not self.created:
            raise ScopeViolation(f"phase {phase} needs an instance created by this run")
        return sorted(self.created)

    def _product_comparisons(self) -> list[dict[str, Any]]:
        """Compare the desired upgrade product with the API for created ids."""
        comparisons = []
        for instance_id in sorted(self.created):
            live = self.api.get_instance(instance_id)
            result = guard.check_product(
                self.upgrade_product_id, str(live.get("productId")), instance_id
            )
            comparisons.append(
                {
                    "instanceId": instance_id,
                    "apiProductId": live.get("productId"),
                    "guardFires": not result.ok,
                }
            )
        return comparisons

    def phase_product_preview(self) -> None:
        """Preview a product change and compare it with the API; never apply."""
        if not self.upgrade_product_id:
            raise SpikeError(f"{PRODUCT_PREVIEW} needs --upgrade-product-id")
        config = {
            **(self.instance_config or {"displayName": f"{self.owner_prefix}preview"}),
            "scenario": PRODUCT_PREVIEW,
            "upgradeProductId": self.upgrade_product_id,
        }
        self.ensure_stack(PRODUCT_PREVIEW)
        document = self.preview(PRODUCT_PREVIEW, config, save_plan=False)
        self.record(
            PRODUCT_PREVIEW,
            mode="preview-only",
            preview=preview_operations(document),
            comparisons=self._product_comparisons(),
        )

    def _reinstall_attempt(
        self, config: Mapping[str, str], changed_field: str, ignore: bool
    ) -> bool:
        """Apply one single-field change and record replace versus reinstall.

        Expected outcomes: ``up`` succeeds, or it fails after the server
        changed (new id, other image or status). A failed ``up`` that left
        the server unchanged is inconclusive. Returns True when ``up`` passed.
        """
        attempt = {**config, "ignoreChanges": "true" if ignore else "false"}
        before = sorted(self.output_instance_ids("reinstall"))
        before_live = [self.api.get_instance(i) for i in before]
        document = self.preview("reinstall", attempt)
        result = self.apply("reinstall", document)
        self.adopt_listing_diff()
        after = sorted(self.adopt_outputs("reinstall"))
        live = [self.api.get_instance(i) for i in after]
        changed = _probe_state(before_live) != _probe_state(live)
        operations = preview_operations(document)
        self.record(
            "reinstall",
            field=changed_field,
            ignoreChanges=ignore,
            planOps=_instance_ops(operations),
            preview=operations,
            upExitCode=result.returncode,
            serverChanged=changed,
            instanceIdKept=bool(after) and before == after,
            instances=[instance_summary(item) for item in live],
            cloudInit=CLOUD_INIT_STATUS,
            cloudInitPayloadMatches=[
                {
                    "instanceId": instance_id,
                    "imageId": item.get("imageId"),
                    "matches": cloud_init_payload_matches(item, REINSTALL_USER_DATA),
                }
                for instance_id, item in zip(after, live, strict=True)
            ],
        )
        if result.returncode != 0 and not changed:
            self.record_inconclusive(
                f"reinstall up for {changed_field} exited {result.returncode} "
                "before changing the server"
            )
        if set(after) - set(before):
            # A replacement is a new order: the new server must report the
            # requested product too, or it is cancelled and the run fails.
            self.verify_ordered_products()
        return result.returncode == 0

    def phase_reinstall(self) -> None:
        """Change userData only, then imageId only, each with and without
        ignoreChanges, so every field gets its own plan op and post-state.

        The other field keeps the value last applied, so each attempt changes
        exactly one field.
        """
        ids = self._require_created("reinstall")
        current = self.api.get_instance(ids[0]).get("imageId")
        image = pick_alternative_image(self.api.list_images(), current)
        applied = {"imageId": current} if isinstance(current, str) else {}
        for changed_field, value in (
            ("userData", REINSTALL_USER_DATA),
            ("imageId", image),
        ):
            desired = {**applied, changed_field: value}
            config = {**self.instance_config, "scenario": "reinstall", **desired}
            self._reinstall_attempt(config, changed_field, True)
            if self._reinstall_attempt(config, changed_field, False):
                applied = desired

    def observation_hold(self) -> None:
        """Print the instance ids and wait before anything cancels them.

        The operator uses the hold to observe cloud-init (P5b) on the console.
        Only instance ids are printed; cleanup always runs afterwards.
        """
        if not self.hold_seconds:
            return
        ids = sorted(self.created - self.cancelled)
        print(
            f"observation hold: instance ids {', '.join(ids) or '<none>'}; "
            f"cleanup starts in {self.hold_seconds} s",
            flush=True,
        )
        self.record("observation-hold", seconds=self.hold_seconds, instanceIds=ids)
        self.sleep(self.hold_seconds)

    def phase_destroy(self) -> None:
        """Run ``pulumi destroy`` then cancel created ids through the API.

        Expected outcomes: destroy succeeds, or it fails with HTTP 422
        evidence. Any other failure is inconclusive.
        """
        self._require_created("destroy")
        result = self.pulumi("destroy", ["destroy", "--yes", "--skip-preview"])
        seen_422 = _mentions(result, "422")
        self.record(
            "destroy",
            destroyExitCode=result.returncode,
            http422Seen=seen_422,
        )
        if result.returncode != 0 and not seen_422:
            self.record_inconclusive(
                f"pulumi destroy exited {result.returncode} without HTTP 422 evidence"
            )
        self.cancel_created()

    def phase_cancel_reversal(self) -> None:
        """Cancel, then read cancelDate.

        That no uncancel call exists is documented API behaviour (source:
        Contabo API reference, no uncancel operation), not observed by this run.
        """
        ids = self._require_created("cancel-reversal")
        self.cancel_created()
        self.record(
            "cancel-reversal",
            uncancelEndpoint=None,
            uncancelEndpointSource=UNCANCEL_SOURCE,
            note=UNCANCEL_NOTE,
            instances=[instance_summary(self.api.get_instance(i)) for i in ids],
        )

    # -- orchestration ------------------------------------------------------------

    def run_phase(self, phase: str) -> None:
        """Dispatch one phase by name."""
        handlers: dict[str, Callable[[], None]] = {
            "firewall": self.phase_firewall,
            "instance": self.phase_instance,
            PRODUCT_PREVIEW: self.phase_product_preview,
            "reinstall": self.phase_reinstall,
            "destroy": self.phase_destroy,
            "cancel-reversal": self.phase_cancel_reversal,
        }
        handlers[phase]()

    def _cleanup_destroy(self) -> None:
        """Destroy the scratch stack if this run created it."""
        if not self.stack_ready or self.scenario == PRODUCT_PREVIEW:
            return
        result = self.pulumi("cleanup", ["destroy", "--yes", "--skip-preview"])
        self.evidence["cleanupDestroyExitCode"] = result.returncode
        self.save()

    def _final_listing(self) -> None:
        """Record every spike instance that is still not cancelled."""
        active = active_spike_instances(self.api.list_instances())
        self.evidence["finalActiveSpikeInstances"] = [
            instance_summary(item) for item in active
        ]
        self.save()

    def _final_firewall_listing(self) -> None:
        """Record every ``spike-749-`` firewall still present.

        Pre-existing or foreign spike firewalls are only reported; one created
        by this run that still exists goes to ``finalCreatedFirewallIds``.
        """
        left = spike_firewalls(self.api.list_firewalls())
        self.evidence["finalSpikeFirewalls"] = [firewall_summary(i) for i in left]
        self.evidence["finalCreatedFirewallIds"] = sorted(
            str(item.get("firewallId"))
            for item in left
            if str(item.get("firewallId")) in self.created_firewalls
            or self._is_run_firewall(item)
        )
        self.save()

    def _attempt(self, action: Callable[[], None]) -> None:
        """Run one cleanup action; record a failure and keep cleaning up."""
        try:
            action()
        except Exception as error:  # noqa: BLE001 - cleanup must always continue
            self.record_error(error)

    def _firewalls_in_scope(self) -> bool:
        """Return True when this run may have created a spike firewall."""
        return "firewall" in SCENARIO_PHASES[self.scenario] or bool(
            self.firewall_names or self.created_firewalls
        )

    def _informational_firewall_listing(self) -> None:
        """List spike firewalls; a failure is noted apart from the run errors.

        A run that cannot have created a firewall must not fail only because
        ``GET /v1/firewalls`` failed after its instance cleanup succeeded.
        """
        try:
            self._final_firewall_listing()
        except Exception as error:  # noqa: BLE001 - informational listing only
            self.evidence["finalFirewallListingError"] = _error_entry(error)
            self.save()

    def cleanup(self) -> None:
        """Adopt planned leftovers, destroy, cancel and delete, list leftovers.

        Evidence writes are best-effort from here on; a final write stores
        every error kept in memory when the disk recovers.
        """
        self.cleaning = True
        for key in FINAL_LISTING_FIELDS:
            self.evidence.pop(key, None)
        self._attempt(self.adopt_planned_leftovers)
        self._attempt(self.adopt_firewalls)
        self._attempt(self._cleanup_destroy)
        self.cancel_created()
        self._attempt(self.delete_created_firewalls)
        self._attempt(self._final_listing)
        if self._firewalls_in_scope():
            self._attempt(self._final_firewall_listing)
        else:
            self._informational_firewall_listing()
        self.save()

    def cleanup_incomplete(self) -> bool:
        """Return True when cleanup left work undone or evidence unsaved.

        That is: a created server is not confirmed cancelled, a created
        firewall is not confirmed deleted or still listed, any spike server
        stays active, or the evidence file could not be written.
        """
        return bool(
            self.created - self.cancelled
            or self.created_firewalls - self.deleted_firewalls
            or self.evidence.get("finalActiveSpikeInstances")
            or self.evidence.get("finalCreatedFirewallIds")
            or self.evidence_unsaved
        )

    def execute(self) -> int:
        """Run every phase of the scenario, then always clean up.

        Returns 1 when any error (inconclusive probes included) was recorded
        or ``cleanup_incomplete`` holds. An optional observation hold follows
        the reinstall phase; cleanup still runs after it.
        """
        try:
            self.snapshot()
            for phase in SCENARIO_PHASES[self.scenario]:
                self.run_phase(phase)
                if phase == "reinstall":
                    self.observation_hold()
        except Exception as error:  # noqa: BLE001 - record, then clean up
            self.record_error(error)
        finally:
            self.cleanup()
        return 1 if self.evidence["errors"] or self.cleanup_incomplete() else 0


# ------------------------------------------------------------------------- CLI


def check_order_confirmation(scenario: str, confirm_order: str) -> None:
    """Refuse an ordering scenario without the owner's approval phrase."""
    if scenario in ORDERING_SCENARIOS and confirm_order != CONFIRM_TOKEN:
        raise SpikeError(
            f"scenario {scenario} orders servers; confirm_order must equal "
            f"{CONFIRM_TOKEN}"
        )


def validate_product_ids(scenario: str, product_id: str, upgrade: str) -> None:
    """Require well-formed product ids for the scenarios that use them."""
    if scenario in ORDERING_SCENARIOS and not PRODUCT_ID.fullmatch(product_id):
        raise SpikeError("ordering scenarios need a valid --product-id (VPS 8 NVMe)")
    uses_upgrade = PRODUCT_PREVIEW in SCENARIO_PHASES[scenario]
    if uses_upgrade and not PRODUCT_ID.fullmatch(upgrade):
        raise SpikeError(f"{PRODUCT_PREVIEW} needs a valid --upgrade-product-id")
    if uses_upgrade and upgrade == product_id:
        raise SpikeError("the upgrade product id must differ from --product-id")


def list_spike_instances(api: ContaboApi) -> list[dict[str, Any]]:
    """Return summaries of every spike instance (read-only)."""
    return [instance_summary(item) for item in spike_instances(api.list_instances())]


def list_spike_firewalls(api: ContaboApi) -> list[dict[str, Any]]:
    """Return summaries of every spike firewall (read-only)."""
    return [firewall_summary(item) for item in spike_firewalls(api.list_firewalls())]


def print_listing(api: ContaboApi, secret_values: tuple[str, ...] = ()) -> int:
    """Print spike instances, then spike firewalls, one JSON line each.

    Instance lines are printed and flushed before ``GET /v1/firewalls``. A
    failing firewall listing is reported on stderr and returns
    ``EXIT_FIREWALL_LISTING`` without hiding the instances already printed.
    """
    for item in list_spike_instances(api):
        print(json.dumps(item, sort_keys=True), flush=True)
    try:
        firewalls = list_spike_firewalls(api)
    except (SpikeError, OSError, ValueError) as error:
        message = redact(str(error), secret_values)
        print(f"contabo spike firewall listing failed: {message}", file=sys.stderr)
        return EXIT_FIREWALL_LISTING
    for item in firewalls:
        print(json.dumps(item, sort_keys=True))
    return 0


class _NoPulumi:
    """Driver used by API-only cleanup; any Pulumi call is a bug."""

    backend_url = "file:///dev/null"

    def run(self, args: Sequence[str]) -> CommandResult:
        """Refuse every Pulumi command."""
        raise ScopeViolation(f"API-only cleanup refuses pulumi {_command_name(args)}")


def _load_evidence(evidence_path: Path) -> dict[str, Any]:
    """Load an earlier run's evidence and validate the fields cleanup uses."""
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    if not isinstance(evidence, dict):
        raise SpikeError("the evidence file must hold a JSON object")
    for key in EVIDENCE_LIST_FIELDS:
        if not isinstance(evidence.get(key, []), list):
            raise SpikeError(f"the evidence file has a malformed {key}")
    _validate_run_token(evidence)
    _validate_cleanup_scope(evidence)
    return evidence


def _validate_run_token(evidence: Mapping[str, Any]) -> None:
    """Bind cleanup to the evidence's run token and its planned names."""
    token = evidence.get("runTag")
    if not isinstance(token, str) or not RUN_TOKEN.fullmatch(token):
        raise SpikeError("the evidence file has no valid runTag")
    for key in ("plannedDisplayNames", "plannedFirewallNames"):
        foreign = sorted(
            name for name in _strings(evidence, key) if not owns(name, token)
        )
        if foreign:
            raise SpikeError(
                f"the evidence file lists {key} {', '.join(foreign)} without "
                f"its runTag {token}"
            )


def _validate_cleanup_scope(evidence: Mapping[str, Any]) -> None:
    """Refuse evidence whose pre-run snapshot cannot bound the cleanup scope."""
    for names, ids, required in PLANNED_NAME_GUARDS:
        missing = not evidence.get(ids) if required else ids not in evidence
        if evidence.get(names) and missing:
            raise SpikeError(f"the evidence file records {names} without {ids}")
    for created, pre_run in DISJOINT_EVIDENCE_FIELDS:
        overlap = _strings(evidence, created) & _strings(evidence, pre_run)
        if overlap:
            raise SpikeError(
                f"the evidence file lists {', '.join(sorted(overlap))} in both "
                f"{created} and {pre_run}"
            )


def _strings(evidence: Mapping[str, Any], key: str) -> set[str]:
    """Return a validated evidence list as a set of strings."""
    return {str(item) for item in evidence.get(key, [])}


def cleanup_from_evidence(
    api: ContaboApi, evidence_path: Path, secret_values: tuple[str, ...] = ()
) -> int:
    """Clean up after an earlier run, including one interrupted during ``up``.

    Cancels recorded ids and any instance carrying a recorded planned display
    name that was not in the recorded pre-run ids; deletes recorded and
    planned-name firewalls the same way. Every action passes the scope checks
    and acts only on names carrying the evidence's ``runTag``, so a later
    run's servers and firewalls (another token) are never touched. A spike
    firewall that this run did not create is only reported.
    """
    evidence = _load_evidence(evidence_path)
    run = SpikeRun(
        api=api,
        driver=_NoPulumi(),
        scenario=str(evidence.get("scenario", "instance")),
        product_id="",
        evidence_path=evidence_path,
        plan_dir=evidence_path.parent,
        secret_values=secret_values,
        run_token=str(evidence["runTag"]),
    )
    run.evidence.update(evidence)
    run.created = _strings(evidence, "created_instance_ids")
    run.display_names = _strings(evidence, "plannedDisplayNames")
    run.pre_run_ids = _strings(evidence, "preRunInstanceIds")
    run.created_firewalls = _strings(evidence, "createdFirewallIds")
    run.firewall_names = _strings(evidence, "plannedFirewallNames")
    run.pre_run_firewall_ids = _strings(evidence, "preRunFirewallIds")
    errors_before = len(run.evidence["errors"])
    run.cleanup()
    failed = len(run.evidence["errors"]) > errors_before
    return 1 if failed or run.cleanup_incomplete() else 0


def hold_seconds(text: str) -> int:
    """Parse ``--hold-seconds``: an integer from 0 to ``MAX_HOLD_SECONDS``."""
    try:
        value = int(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if not 0 <= value <= MAX_HOLD_SECONDS:
        raise argparse.ArgumentTypeError(f"must be 0..{MAX_HOLD_SECONDS}")
    return value


def _build_parser() -> argparse.ArgumentParser:
    """Build the runner command-line parser."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list spike instances (read-only)")
    run = commands.add_parser("run", help="run one spike scenario")
    run.add_argument("--scenario", choices=sorted(SCENARIO_PHASES), required=True)
    run.add_argument("--product-id", default="")
    run.add_argument("--upgrade-product-id", default="")
    run.add_argument("--confirm-order", default="")
    run.add_argument("--program-dir", type=Path, required=True)
    run.add_argument("--state-dir", type=Path, required=True)
    run.add_argument("--evidence", type=Path, required=True)
    run.add_argument(
        "--plugin-listing",
        type=Path,
        default=None,
        help="output of `pulumi plugin ls --json`, recorded as name/kind/version",
    )
    run.add_argument(
        "--hold-seconds",
        type=hold_seconds,
        default=0,
        help="reinstall runs only: print instance ids and wait before cleanup",
    )
    cleanup = commands.add_parser("cleanup", help="cancel ids from an evidence file")
    cleanup.add_argument("--evidence", type=Path, required=True)
    return parser


def _run_scenario(
    args: argparse.Namespace,
    api: ContaboApi,
    environ: Mapping[str, str],
    driver_factory: Callable[..., PulumiDriver],
    secret_values: tuple[str, ...],
) -> int:
    """Validate the order approval and execute one scenario."""
    check_order_confirmation(args.scenario, args.confirm_order)
    validate_product_ids(args.scenario, args.product_id, args.upgrade_product_id)
    pinned = guard.read_pinned_version(
        (args.program_dir / "Pulumi.yaml").read_text(encoding="utf-8")
    )
    driver = driver_factory(args.program_dir, args.state_dir, environ=environ)
    run = SpikeRun(
        api=api,
        driver=driver,
        scenario=args.scenario,
        product_id=args.product_id,
        upgrade_product_id=args.upgrade_product_id,
        evidence_path=args.evidence,
        plan_dir=args.state_dir,
        secret_values=secret_values,
        run_token=new_run_token(environ),
        hold_seconds=args.hold_seconds,
    )
    run.evidence["providerVersion"] = pinned
    run.evidence["pulumiPlugins"] = (
        None
        if args.plugin_listing is None
        else plugin_versions(json.loads(args.plugin_listing.read_text("utf-8")))
    )
    return run.execute()


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    api_factory: Callable[[Credentials], ContaboApi] = HttpContaboApi,
    driver_factory: Callable[..., PulumiDriver] = SubprocessPulumiDriver,
) -> int:
    """Run the CLI; clients are injectable so tests never reach the network."""
    args = _build_parser().parse_args(argv)
    env = dict(os.environ if environ is None else environ)
    try:
        credentials = credentials_from_env(env)
        api = api_factory(credentials)
        if args.command == "list":
            return print_listing(api, credentials.values())
        if args.command == "cleanup":
            return cleanup_from_evidence(api, args.evidence, credentials.values())
        return _run_scenario(args, api, env, driver_factory, credentials.values())
    except (SpikeError, OSError, ValueError) as error:
        message = redact(str(error), credentials_values(env))
        print(f"contabo spike refused: {message}", file=sys.stderr)
        return 2


def credentials_values(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return whichever ``CNTB_OAUTH2_*`` values are set, for scrubbing."""
    return tuple(environ[name] for name in CREDENTIAL_ENV if environ.get(name))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
