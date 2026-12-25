"""Unit tests for the read-only Contabo stack helpers (issue 749).

Every HTTP exchange goes through an in-memory opener; no test reaches the
network. All credential values are obvious placeholders.
"""

from __future__ import annotations

import ast
import email.message
import http.client
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402
import contabo_stack as stack  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TOKEN_PATH = urllib.parse.urlsplit(stack.AUTH_URL).path
FAKE_ENV = {
    "CNTB_OAUTH2_CLIENT_ID": "fake-client-id",
    "CNTB_OAUTH2_CLIENT_SECRET": "fake-client-secret",
    "CNTB_OAUTH2_USER": "fake-user@example.invalid",
    "CNTB_OAUTH2_PASS": "fake-password",
}
CREDENTIALS = stack.credentials_from_env(FAKE_ENV)
INSTANCE_TYPE = "contabo:index/instance:Instance"
FIREWALL_TYPE = "contabo:index/firewall:Firewall"
URN = "urn:pulumi:main::contabo-clusters::"
SHA = "0123456789abcdef0123456789abcdef01234567"
BRANCH = "feature/contabo-up"
FOUR = ["userData", "imageId", "rootPassword", "sshKeys"]
IGNORED = [*FOUR, "region"]
API_INSTANCE = {
    "instanceId": 100200300,
    "displayName": "vmi-bench",
    "productId": "V91",
    "region": "EU",
    "status": "running",
    "ipConfig": {"v4": {"ip": "192.0.2.10"}},
    "rootPassword": 4,
    "userData": "#cloud-config",
}


class FakeResponse:
    """Context-managed HTTP response with a status and a body."""

    def __init__(self, status: int, body: bytes) -> None:
        """Store the status and the raw body."""
        self.status = status
        self._body = body

    def __enter__(self) -> FakeResponse:
        """Return the response itself."""
        return self

    def __exit__(self, *_args: object) -> None:
        """Close nothing."""

    def read(self) -> bytes:
        """Return the raw body."""
        return self._body


class FakeOpener:
    """Serve queued responses per URL path and record every request."""

    def __init__(self, routes: dict[str, list[tuple[int, object]]]) -> None:
        """Queue (status, payload) pairs per path."""
        self.routes = routes
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Any:
        """Return the next queued response or raise its HTTP error."""
        assert timeout > 0
        self.requests.append(request)
        path = urllib.parse.urlsplit(request.full_url).path
        status, payload = self.routes[path].pop(0)
        if status >= 300:
            raise urllib.error.HTTPError(
                request.full_url, status, "error", email.message.Message(), io.BytesIO()
            )
        if isinstance(payload, bytes):
            body = payload
        else:
            body = b"" if payload is None else json.dumps(payload).encode()
        return FakeResponse(status, body)


def _token(value: str = "fake-access-token") -> tuple[int, object]:
    """Return a successful token response."""
    return 200, {"access_token": value}


def _page(data: list[object], total: int = 1) -> tuple[int, object]:
    """Return one successful page of an API listing."""
    return 200, {"data": data, "_pagination": {"totalPages": total}}


def _client(routes: dict[str, list[tuple[int, object]]]) -> tuple[Any, FakeOpener]:
    """Return a read client over a fake opener."""
    opener = FakeOpener(routes)
    return stack.ContaboReadClient(CREDENTIALS, opener=opener), opener


# ------------------------------------------------------------------ credentials


def test_credentials_from_env_and_values() -> None:
    """Credentials load from CNTB_OAUTH2_* and never render in repr."""
    assert CREDENTIALS.values() == tuple(FAKE_ENV.values())
    assert "fake-password" not in repr(CREDENTIALS)
    assert stack.credential_values({"CNTB_OAUTH2_USER": "u"}) == ("u",)


def test_credentials_from_env_names_only_missing_variables() -> None:
    """Missing variables are named; no value is printed."""
    with pytest.raises(stack.StackError) as raised:
        stack.credentials_from_env({"CNTB_OAUTH2_USER": "fake"})
    message = str(raised.value)
    assert "CNTB_OAUTH2_CLIENT_ID" in message
    assert "CNTB_OAUTH2_USER" not in message


# ---------------------------------------------------------------------- redaction


def test_redact_drops_sensitive_keys_and_scrubs_values() -> None:
    """Sensitive keys are dropped and strings holding a secret are replaced."""
    document = {
        "user_data": "x",
        "rootPassword": "x",
        "sshKeys": [1],
        "Authorization": "Bearer x",
        "items": ("keep", "has fake-password inside", 3),
        "name": "ok",
    }
    assert stack.redact(document, ["fake-password", ""]) == {
        "items": ["keep", "[redacted]", 3],
        "name": "ok",
    }
    assert stack.redact_text("fake-client-secret!", CREDENTIALS.values()) == (
        "[redacted]"
    )
    assert stack.redact_text("plain", ()) == "plain"


# ---------------------------------------------------------------- read-only API


def test_api_module_has_no_mutating_verb_or_resource_action() -> None:
    """FR-7: the client only GETs; the sole POST is the OAuth token request."""
    tree = ast.parse(Path(stack.__file__).read_text(encoding="utf-8"))
    requests = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "Request"
    ]
    methods = []
    for call in requests:
        method = next(kw.value for kw in call.keywords if kw.arg == "method")
        assert isinstance(method, ast.Constant)
        methods.append(method.value)
    # Contabo reads, the public DNS lookup (S39.3) and the token request.
    assert sorted(methods) == ["GET", "GET", "POST"]
    client = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "ContaboReadClient"
    )
    client_methods = [
        kw.value.value
        for node in ast.walk(client)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "method" and isinstance(kw.value, ast.Constant)
    ]
    assert client_methods == ["GET"]
    token_source = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "OAuthTokenSource"
    )
    assert "POST" in ast.unparse(token_source)
    assert "AUTH_URL" in ast.unparse(token_source)
    strings = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert not strings & {"PUT", "PATCH", "DELETE"}
    functions = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.ClassDef))
    ]
    forbidden = ("cancel", "delete", "reinstall", "order", "create", "destroy")
    assert not [name for name in functions if any(f in name.lower() for f in forbidden)]


def test_client_sends_get_to_the_fixed_host_and_follows_pages() -> None:
    """Every API request is a GET to api.contabo.com; pages are all followed."""
    client, opener = _client(
        {
            TOKEN_PATH: [_token()],
            stack.INSTANCES_PATH: [_page([API_INSTANCE, "junk"], 2), _page([], 2)],
            stack.FIREWALLS_PATH: [_page([{"firewallId": "fw-1", "name": "c"}])],
        }
    )
    assert client.list_instances() == [API_INSTANCE]
    assert client.list_firewalls() == [{"firewallId": "fw-1", "name": "c"}]
    token, *api = opener.requests
    assert (token.get_method(), token.full_url) == ("POST", stack.AUTH_URL)
    assert len(api) == 3
    for request in api:
        url = urllib.parse.urlsplit(request.full_url)
        assert request.get_method() == "GET"
        assert (url.scheme, url.netloc) == ("https", "api.contabo.com")
        assert request.data is None
        assert request.get_header("Authorization") == "Bearer fake-access-token"
    assert "page=2" in api[1].full_url


def test_client_refreshes_an_expired_token_once() -> None:
    """HTTP 401 fetches a new token and repeats the same GET once."""
    client, opener = _client(
        {
            TOKEN_PATH: [_token("first"), _token("second")],
            stack.INSTANCES_PATH: [(401, None), _page([])],
        }
    )
    assert client.list_instances() == []
    methods = [request.get_method() for request in opener.requests]
    assert methods == ["POST", "GET", "POST", "GET"]
    assert opener.requests[-1].get_header("Authorization") == "Bearer second"


@pytest.mark.parametrize(
    "response",
    [(500, None), (200, []), (200, {"data": "x", "_pagination": {"totalPages": 1}})],
)
def test_client_rejects_failed_or_malformed_pages(response: tuple[int, object]) -> None:
    """Non-200 and malformed listings raise API errors."""
    client, _opener = _client(
        {TOKEN_PATH: [_token()], stack.INSTANCES_PATH: [response]}
    )
    with pytest.raises(stack.ContaboApiError):
        client.list_instances()


@pytest.mark.parametrize(
    "response",
    [
        (401, None),
        (200, None),
        (200, {"access_token": ""}),
        (200, ["x"]),
        (200, b"not json"),
    ],
)
def test_token_failures_raise(response: tuple[int, object]) -> None:
    """A failed, empty or malformed token response raises."""
    client, _opener = _client({TOKEN_PATH: [response]})
    with pytest.raises(stack.ContaboApiError):
        client.list_instances()


def test_client_refuses_paths_outside_the_read_list() -> None:
    """Only the two listing paths can be requested."""
    client, opener = _client({})
    with pytest.raises(stack.StackError, match="unsupported API path"):
        client._get("/v1/compute/instances/1/actions/restart", {})
    assert opener.requests == []


def test_default_opener_installs_no_redirect() -> None:
    """ContaboReadClient's own default opener has _NoRedirect installed.

    Inspecting the bound ``OpenerDirector``'s handlers (rather than
    constructing a fresh, disconnected ``_NoRedirect()``) proves the
    installed opener itself, offline, is the one that refuses redirects.
    """
    client = stack.ContaboReadClient(CREDENTIALS)
    assert callable(client._open)
    director = client._open.__self__
    assert any(isinstance(handler, stack._NoRedirect) for handler in director.handlers)


def test_default_opener_refuses_redirects() -> None:
    """The default opener's redirect handler follows nothing."""
    client = stack.ContaboReadClient(CREDENTIALS)
    director = client._open.__self__
    (handler,) = [h for h in director.handlers if isinstance(h, stack._NoRedirect)]
    assert handler.redirect_request("req", "fp", 302, "Found", {}, "url") is None


# ----------------------------------------------------------------------- discover


def test_discover_summarises_without_secret_fields() -> None:
    """discover keeps identity fields only; no credential or secret field."""
    client, _opener = _client(
        {
            TOKEN_PATH: [_token()],
            stack.INSTANCES_PATH: [_page([API_INSTANCE, {"instanceId": 5}])],
            stack.FIREWALLS_PATH: [_page([{"firewallId": "fw-1", "name": "c"}])],
        }
    )
    summary = stack.discover(client)
    assert summary["data"][0] == {
        "instanceId": "100200300",
        "displayName": "vmi-bench",
        "productId": "V91",
        "region": "EU",
        "status": "running",
        "ipv4": "192.0.2.10",
    }
    assert summary["data"][1]["ipv4"] is None
    assert summary["firewalls"] == [{"firewallId": "fw-1", "name": "c", "status": None}]


# -------------------------------------------------------------------------- check


def _stack_text(nodes: list[dict[str, Any]], product: str = "V91") -> str:
    """Return a stack config text."""
    return json.dumps(
        {
            "config": {
                "contabo-clusters:region": "EU",
                "contabo-clusters:productId": product,
                "contabo-clusters:firewallAttach": False,
                "contabo-clusters:nodes": nodes,
            }
        }
    )


def _root(tmp_path: Path, main_product: str = "V91") -> Path:
    """Create a repository root with both committed stack files."""
    main = [
        {"name": "main-1", "importId": "100200300"},
        {"name": "main-2", "displayName": "vmi-two"},
        {"name": "main-3"},
    ]
    for name, nodes, product in (
        ("main", main, main_product),
        ("rehearsal", [{"name": "rehearsal-1"}], "V91"),
    ):
        path = stack.stack_config_path(tmp_path, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_stack_text(nodes, product), encoding="utf-8")
    return tmp_path


def _step(name: str, op: str = "same", **extra: Any) -> dict[str, Any]:
    """Return a protected instance step."""
    step = {
        "op": op,
        "urn": f"{URN}{INSTANCE_TYPE}::{name}",
        "newState": {
            "type": INSTANCE_TYPE,
            "protect": True,
            "retainOnDelete": True,
            "ignoreChanges": list(IGNORED),
        },
    }
    step.update(extra)
    return step


GOOD_PREVIEW = {
    "steps": [
        _step(
            "main-1",
            "import",
            newState={
                "type": INSTANCE_TYPE,
                "protect": True,
                "retainOnDelete": True,
                "ignoreChanges": list(IGNORED),
                "id": "100200300",
            },
        ),
        _step("main-2", "create"),
        _step("main-3", "create"),
        {
            "op": "create",
            "urn": f"{URN}{FIREWALL_TYPE}::cluster-fw",
            "newState": {
                "type": FIREWALL_TYPE,
                "protect": True,
                "retainOnDelete": True,
                "inputs": {
                    "rules": [
                        {
                            "inbounds": [
                                {
                                    "protocol": "udp",
                                    "dest_ports": ["51820"],
                                    "src_cidrs": [{"ipv4s": ["8.8.8.8/32"]}],
                                }
                            ]
                        }
                    ]
                },
            },
        },
    ]
}
LIVE = {"data": [{"instanceId": "100200300", "productId": "V91"}]}


def test_project_paths_use_the_single_constant() -> None:
    """The project directory is spelled out once, in PROJECT_DIR."""
    assert stack.project_dir(ROOT) == ROOT / stack.PROJECT_DIR
    assert stack.stack_config_path(ROOT, "main").name == "Pulumi.main.yaml"
    source = Path(stack.__file__).read_text(encoding="utf-8")
    assert source.count(f'"{stack.PROJECT_DIR}"') == 1
    assert set(stack.load_stack_configs(ROOT)) == {"main", "rehearsal"}


def test_run_checks_passes_a_clean_up(tmp_path: Path) -> None:
    """A clean preview with live products passes every guard for up."""
    configs = stack.load_stack_configs(_root(tmp_path))
    results = stack.run_checks(configs, "main", "up", GOOD_PREVIEW, LIVE)
    assert [result.check for result in results] == [
        "nodes",
        "firewall-config",
        "firewall",
        "preview",
        "creates",
        "firewall-steps",
        "edge-tls",
        "zero-trust",
        "r2-account",
        "unset-import",
        "unset-product",
        "product",
        "duplicate-create",
    ]
    assert all(result.ok for result in results), [r.findings for r in results]


def test_run_checks_adds_the_duplicate_check_only_for_up(tmp_path: Path) -> None:
    """A preview with discover output runs product but not duplicate-create."""
    configs = stack.load_stack_configs(_root(tmp_path))
    results = stack.run_checks(configs, "main", "preview", GOOD_PREVIEW, LIVE)
    assert [result.check for result in results][-1] == "product"


def _configs(
    *main_import_ids: str, rehearsal_import_ids: tuple[str, ...] = ()
) -> dict[str, guard.StackConfig]:
    """Return a minimal main/rehearsal config pair accounting for the given ids."""

    def _nodes(import_ids: tuple[str, ...]) -> tuple[guard.StackNode, ...]:
        return tuple(
            guard.StackNode(f"node-{index}", import_id)
            for index, import_id in enumerate(import_ids)
        ) or (guard.StackNode("node-0"),)

    return {
        "main": guard.StackConfig("main", _nodes(main_import_ids), "V91", "EU", ()),
        "rehearsal": guard.StackConfig(
            "rehearsal", _nodes(rehearsal_import_ids), "V91", "EU", ()
        ),
    }


@pytest.mark.parametrize(
    ("live_name", "step_extra"),
    [
        ("main-2", {}),
        (
            "vmi-two",
            {
                "newState": {
                    "type": INSTANCE_TYPE,
                    "inputs": {"displayName": "vmi-two"},
                }
            },
        ),
    ],
)
def test_check_duplicate_servers_refuses_a_create_of_a_live_name(
    live_name: str, step_extra: dict[str, Any]
) -> None:
    """Fix 3: lost or tampered state must not order a duplicate server.

    A create whose logical name or declared displayName equals the
    displayName of a live server from discover is refused.
    """
    preview = {"steps": [_step("main-2", "create", **step_extra)]}
    live = {"data": [{"instanceId": "7", "displayName": live_name}]}
    findings = stack.check_duplicate_servers(preview, live, _configs("7")).findings
    assert len(findings) == 1
    assert f"would order a new server named {live_name}" in findings[0]
    assert "import it instead" in findings[0]


def test_check_duplicate_servers_ignores_other_steps_and_unnamed_servers() -> None:
    """Imports, updates, firewalls, junk and nameless live servers never match."""
    firewall_create = {
        "op": "create",
        "urn": f"{URN}{FIREWALL_TYPE}::main-1",
        "newState": {"type": FIREWALL_TYPE},
    }
    preview = {
        "steps": [
            _step("main-1", "import"),
            _step("main-1", "update", diffReasons=["displayName"]),
            firewall_create,
            _step(
                "main-3",
                "create",
                newState={"type": INSTANCE_TYPE, "inputs": {"displayName": ""}},
            ),
            _step("main-2", "create", newState={"type": INSTANCE_TYPE, "inputs": "x"}),
        ]
    }
    live = {"data": [{"displayName": "main-1"}, {"displayName": None}]}
    assert stack.check_duplicate_servers(preview, live, _configs()).ok


def test_check_duplicate_servers_allows_live_plus_creates_at_the_cap() -> None:
    """Item 7: 2 live + 2 creates total 4, at (not over) guard.MAX_NODES.

    Neither live record carries an instanceId, so the accounting check has
    nothing to flag; only the cap applies.
    """
    preview = {
        "steps": [
            _step("main-2", "create"),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"displayName": "existing-1"},
            {"displayName": "existing-2"},
        ]
    }
    assert stack.check_duplicate_servers(preview, live, _configs()).ok


def test_check_duplicate_servers_cap_ignores_an_up_without_creates() -> None:
    """An import-only or update-only up passes even with more than 4 live servers."""
    preview = {"steps": [_step("main-1", "same")]}
    live = {"data": [{"displayName": f"other-{index}"} for index in range(6)]}
    assert stack.check_duplicate_servers(preview, live, _configs()).ok
    one_create = {"steps": [_step("main-2", "create")]}
    refused = stack.check_duplicate_servers(one_create, live, _configs())
    assert not refused.ok
    assert "over the 4-server cap" in refused.findings[0]


def test_check_duplicate_servers_allows_a_verified_first_time_create() -> None:
    """Every live instance declared as an importId lets a fresh create through."""
    preview = {
        "steps": [
            _step("main-2", "create"),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"instanceId": "1", "displayName": "benchmark"},
            {"instanceId": "2", "displayName": "uk"},
        ]
    }
    assert stack.check_duplicate_servers(preview, live, _configs("1", "2")).ok


def test_check_duplicate_servers_refuses_over_the_durable_node_cap() -> None:
    """Item 7: a renamed live server the name check cannot catch is still
    refused once live-plus-proposed instances would exceed the cap,
    regardless of names.
    """
    preview = {
        "steps": [
            _step("main-2", "create"),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"displayName": "renamed-live-server"},
            {"displayName": "existing-1"},
            {"displayName": "existing-2"},
        ]
    }
    result = stack.check_duplicate_servers(preview, live, _configs())
    assert not result.ok
    assert len(result.findings) == 1
    assert (
        "3 live Contabo instance(s) plus 2 proposed create(s) total 5"
        in (result.findings[0])
    )
    assert "restore state or import" in result.findings[0]


def test_check_duplicate_servers_refuses_an_unaccounted_renamed_live_server() -> None:
    """CodeRabbit finding: a renamed live server the name check cannot catch
    is refused by id-accounting before any create is ordered, even though the
    name check and the node cap both miss it (2 live + 2 creates total 4, at
    the cap, not over it).
    """
    preview = {
        "steps": [
            _step("main-2", "create"),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"instanceId": "100200300", "displayName": "main-1"},
            {"instanceId": "55", "displayName": "renamed-former-main-2"},
        ]
    }
    result = stack.check_duplicate_servers(preview, live, _configs("100200300"))
    assert not result.ok
    assert len(result.findings) == 1
    assert "live Contabo instance id(s) 55" in result.findings[0]
    assert "importId" in result.findings[0]


def test_check_duplicate_servers_allows_unaccounted_live_with_no_creates() -> None:
    """An unaccounted live server with zero proposed creates has nothing to
    refuse: the accounting check only runs once a create is on the table.
    """
    preview = {"steps": [_step("main-1", "same")]}
    live = {"data": [{"instanceId": "999", "displayName": "untracked"}]}
    assert stack.check_duplicate_servers(preview, live, _configs()).ok


def test_check_duplicate_servers_ignores_bad_import_ids_for_accounting() -> None:
    """A placeholder importId, and (defensively) a non-numeric one a config
    could never actually commit through the guard parser, are both ignored
    for the accounted set, so the live ids they would otherwise shadow stay
    unaccounted.
    """
    configs = {
        "main": guard.StackConfig(
            "main",
            (
                guard.StackNode("accounted", "100"),
                guard.StackNode("placeholder", "REPLACE_WITH_INSTANCE_ID"),
                guard.StackNode("non-numeric", "abc"),
            ),
            "V91",
            "EU",
            (),
        ),
        "rehearsal": guard.StackConfig(
            "rehearsal", (guard.StackNode("r"),), "V91", "EU", ()
        ),
    }
    preview = {"steps": [_step("main-4", "create")]}
    live = {
        "data": [
            {"instanceId": "100", "displayName": "accounted-live"},
            {"instanceId": "abc", "displayName": "non-numeric-live"},
        ]
    }
    result = stack.check_duplicate_servers(preview, live, configs)
    assert not result.ok
    assert len(result.findings) == 1
    assert "live Contabo instance id(s) abc" in result.findings[0]


def test_check_duplicate_servers_counts_a_rehearsal_import_as_accounted() -> None:
    """An instance imported only by the rehearsal stack is still accounted."""
    preview = {"steps": [_step("main-2", "create")]}
    live = {"data": [{"instanceId": "42", "displayName": "rehearsal-server"}]}
    configs = _configs(rehearsal_import_ids=("42",))
    assert stack.check_duplicate_servers(preview, live, configs).ok


def test_check_duplicate_servers_accounts_same_and_update_oldstate_ids() -> None:
    """Fix (issue 749, attempt 5): a server Pulumi state already tracks (a
    ``same`` or ``update`` step, read from ``oldState``) is accounted even
    with no declared importId, so a retry after another create failed to
    order is not refused forever.
    """
    preview = {
        "steps": [
            _step("main-1", "same", oldState={"type": INSTANCE_TYPE, "id": "5"}),
            _step("main-2", "update", oldState={"type": INSTANCE_TYPE, "id": "1"}),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"instanceId": "5", "displayName": "main-1"},
            {"instanceId": "1", "displayName": "benchmark"},
            {"instanceId": "2", "displayName": "uk"},
        ]
    }
    assert stack.check_duplicate_servers(preview, live, _configs("2")).ok


def test_check_duplicate_servers_ignores_an_id_present_only_in_newstate() -> None:
    """Fix (issue 749, attempt 5): a ``same`` step's ``newState.id`` must
    never account a live id by itself -- only ``oldState.id`` (the id
    already recorded in Pulumi state) counts, so a server that is not
    actually tracked yet still gets refused.
    """
    preview = {
        "steps": [
            _step("main-1", "same", newState={"type": INSTANCE_TYPE, "id": "5"}),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"instanceId": "5", "displayName": "main-1"},
            {"instanceId": "1", "displayName": "benchmark"},
            {"instanceId": "2", "displayName": "uk"},
        ]
    }
    result = stack.check_duplicate_servers(preview, live, _configs("1", "2"))
    assert not result.ok
    assert "live Contabo instance id(s) 5" in result.findings[0]


@pytest.mark.parametrize(
    "op", ["read", "delete", "replace", "read-replacement", "discard"]
)
def test_check_duplicate_servers_ignores_oldstate_ids_on_non_tracking_ops(
    op: str,
) -> None:
    """Fix (issue 749, attempt 5): only ``same``/``update``/``refresh`` are
    state-tracking ops. A ``read``, ``delete``, a replace step or a
    ``discard`` must never account an id, even though each of these can
    carry an ``oldState`` with that id.
    """
    preview = {
        "steps": [
            _step("main-1", op, oldState={"type": INSTANCE_TYPE, "id": "5"}),
            _step("main-3", "create"),
        ]
    }
    live = {
        "data": [
            {"instanceId": "5", "displayName": "main-1"},
            {"instanceId": "1", "displayName": "benchmark"},
            {"instanceId": "2", "displayName": "uk"},
        ]
    }
    result = stack.check_duplicate_servers(preview, live, _configs("1", "2"))
    assert not result.ok
    assert "live Contabo instance id(s) 5" in result.findings[0]


def test_check_duplicate_servers_ignores_unusable_state_tracking_steps() -> None:
    """Branch coverage: a non-Instance step, an import step, and a step
    whose state is not a mapping or carries no id, never count a live
    instance as state-tracked; the unaccounted live id is still refused.
    """
    preview = {
        "steps": [
            {
                "op": "same",
                "urn": f"{URN}{FIREWALL_TYPE}::cluster-fw",
                "oldState": {"type": FIREWALL_TYPE, "id": "999"},
            },
            _step(
                "main-1",
                "import",
                oldState={"type": INSTANCE_TYPE, "id": "100200300"},
            ),
            {
                "op": "update",
                "urn": f"{URN}{INSTANCE_TYPE}::main-5",
                "oldState": "not-a-mapping",
                "newState": {"type": INSTANCE_TYPE},
            },
            _step("main-2", "create"),
        ]
    }
    live = {"data": [{"instanceId": "999", "displayName": "untracked"}]}
    result = stack.check_duplicate_servers(preview, live, _configs())
    assert not result.ok
    assert "live Contabo instance id(s) 999" in result.findings[0]


def test_main_check_up_refuses_a_duplicate_create(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fix 3 end to end: check --operation up exits 1 on a duplicate create."""
    root = _root(tmp_path)
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    live = {"data": [*LIVE["data"], {"instanceId": "9", "displayName": "main-3"}]}
    instances = _write(tmp_path / "instances.json", live)
    argv = [
        "check",
        "--root",
        str(root),
        "--stack",
        "main",
        "--operation",
        "up",
        "--preview",
        str(preview),
        "--instances",
        str(instances),
    ]
    assert stack.main(argv, environ={}) == stack.EXIT_FINDINGS
    assert "would order a new server named main-3" in capsys.readouterr().out


def test_check_live_products_reports_drift_and_missing_imports(
    tmp_path: Path,
) -> None:
    """Negative (FR-6): a live product mismatch and a missing import fail."""
    config = stack.load_stack_configs(_root(tmp_path))["main"]
    live = {
        "data": [
            {"instanceId": "100200300", "productId": "V92"},
            {"displayName": "vmi-two", "productId": "V91"},
            {"displayName": "main-3", "productId": "V94"},
            "junk",
        ]
    }
    findings = stack.check_live_products(config, live, "preview").findings
    assert len(findings) == 2
    assert "for instance main-1" in findings[0]
    assert "for instance main-3" in findings[1]
    missing = stack.check_live_products(config, {"data": []}, "up").findings
    assert missing == (
        "node main-1 imports instance 100200300, which the Contabo API does not list",
    )
    assert stack.check_live_products(config, {"data": []}, "preview").ok


def test_check_live_products_follows_a_renamed_server_by_its_state_id(
    tmp_path: Path,
) -> None:
    """A state-tracked node renamed in the Contabo panel is still product-checked."""
    config = stack.load_stack_configs(_root(tmp_path))["main"]
    live = {
        "data": [
            {"instanceId": "100200300", "productId": "V91"},
            {"instanceId": "555", "displayName": "renamed", "productId": "V94"},
        ]
    }
    assert stack.check_live_products(config, live, "preview").ok
    tracked = {"steps": [_step("main-2", "same", oldState={"id": "555"})]}
    findings = stack.check_live_products(config, live, "preview", tracked).findings
    assert len(findings) == 1
    assert "for instance main-2" in findings[0]
    assert stack._state_tracked_by_name(tracked) == {"main-2": "555"}


def test_check_live_products_up_requires_a_resolvable_managed_node(
    tmp_path: Path,
) -> None:
    """An up refuses a state-managed node whose live server cannot be resolved."""
    config = stack.load_stack_configs(_root(tmp_path))["main"]
    live = {"data": [{"instanceId": "100200300", "productId": "V91"}]}
    gone = {
        "steps": [
            _step("main-2", "same", oldState={"id": "777"}),
            _step("main-3", "create"),
        ]
    }
    findings = stack.check_live_products(config, live, "up", gone).findings
    assert len(findings) == 1
    assert "main-2" in findings[0] and "777" in findings[0]
    assert stack.check_live_products(config, live, "preview", gone).ok
    no_id = {"steps": [_step("main-2", "update"), _step("main-3", "create")]}
    findings = stack.check_live_products(config, live, "up", no_id).findings
    assert len(findings) == 1
    assert "no oldState.id" in findings[0]
    new = {"steps": [_step("main-2", "create"), _step("main-3", "create")]}
    assert stack.check_live_products(config, live, "up", new).ok
    missing = {"steps": [_step("main-2", "create")]}
    findings = stack.check_live_products(config, live, "up", missing).findings
    assert len(findings) == 1
    assert "main-3" in findings[0] and "no create step" in findings[0]


def test_check_live_products_skips_placeholder_products(tmp_path: Path) -> None:
    """unset-product covers the placeholder; product drift then has no baseline."""
    root = _root(tmp_path, main_product="REPLACE_WITH_PRODUCT")
    config = stack.load_stack_configs(root)["main"]
    assert stack.check_live_products(config, "not even a mapping", "up").ok


def test_check_live_products_rejects_non_discover_input(tmp_path: Path) -> None:
    """The instances input must carry a data list."""
    config = stack.load_stack_configs(_root(tmp_path))["main"]
    with pytest.raises(stack.StackError, match="discover output"):
        stack.check_live_products(config, {"data": "x"}, "up")


def test_run_checks_requires_instances_only_for_up(tmp_path: Path) -> None:
    """A preview may skip discover output; up may not."""
    configs = stack.load_stack_configs(_root(tmp_path))
    preview = stack.run_checks(configs, "main", "preview", GOOD_PREVIEW, None)
    assert preview[-1].ok
    up = stack.run_checks(configs, "main", "up", GOOD_PREVIEW, None)
    assert up[-1].findings == ("the up check needs --instances from discover",)


def test_run_checks_omits_product_when_skipped(tmp_path: Path) -> None:
    """H3: the credential-free job can run every guard except product."""
    configs = stack.load_stack_configs(_root(tmp_path))
    results = stack.run_checks(
        configs, "main", "up", GOOD_PREVIEW, None, include_product=False
    )
    assert [result.check for result in results] == [
        "nodes",
        "firewall-config",
        "firewall",
        "preview",
        "creates",
        "firewall-steps",
        "edge-tls",
        "zero-trust",
        "r2-account",
        "unset-import",
        "unset-product",
    ]
    assert all(result.ok for result in results), [r.findings for r in results]


# ------------------------------------------------------------------------- digest


def test_digest_entries_carry_changes_and_import_ids() -> None:
    """Entries are (op, type, urn, sorted changed names, import id), sorted."""
    document = {
        "steps": [
            _step("b", "update", diffReasons=["displayName", "productId"]),
            _step("a", "import", newState={"type": INSTANCE_TYPE, "id": 42}),
        ]
    }
    entries = stack.digest_entries(document)
    assert [
        "import",
        INSTANCE_TYPE,
        f"{URN}{INSTANCE_TYPE}::a",
        [],
        "42",
    ] in entries
    assert [
        "update",
        INSTANCE_TYPE,
        f"{URN}{INSTANCE_TYPE}::b",
        ["displayName", "productId"],
        "",
    ] in entries
    assert entries == sorted(entries, key=json.dumps)


def test_import_id_falls_back_to_import_id_and_refuses_neither() -> None:
    """Fix-brief-6 item 5: newState.id wins, importID is the fallback, and an
    import step with neither refuses rather than hashing an empty string.
    """
    with_id = {
        "steps": [_step("a", "import", newState={"type": INSTANCE_TYPE, "id": 42})]
    }
    with_import_id = {
        "steps": [
            _step("a", "import", newState={"type": INSTANCE_TYPE, "importID": "77"})
        ]
    }
    changed_import_id = {
        "steps": [
            _step("a", "import", newState={"type": INSTANCE_TYPE, "importID": "78"})
        ]
    }
    assert stack.digest_entries(with_import_id)[0][-1] == "77"
    assert stack.preview_digest(with_id) != stack.preview_digest(with_import_id)
    assert stack.preview_digest(with_import_id) != stack.preview_digest(
        changed_import_id
    )
    neither = {"steps": [_step("a", "import", newState={"type": INSTANCE_TYPE})]}
    with pytest.raises(stack.StackError, match="neither newState.id nor"):
        stack.digest_entries(neither)
    no_state = {"steps": [{"op": "import", "urn": "urn:x"}]}
    with pytest.raises(stack.StackError, match="neither newState.id nor"):
        stack.digest_entries(no_state)


def test_digest_is_order_independent_and_sensitive_to_changes() -> None:
    """S4a: same ops with different changed properties give different digests."""
    first = {"steps": [_step("a", "update", diffReasons=["displayName"])]}
    second = {"steps": [_step("a", "update", diffReasons=["productId"])]}
    assert stack.preview_digest(first) != stack.preview_digest(second)
    both = [_step("a"), _step("b", "create")]
    assert stack.preview_digest({"steps": both}) == stack.preview_digest(
        {"steps": list(reversed(both))}
    )
    imported = {"steps": [_step("a", "import", newState={"id": "1"})]}
    other = {"steps": [_step("a", "import", newState={"id": "2"})]}
    assert stack.preview_digest(imported) != stack.preview_digest(other)


# ---------------------------------------------------------------------- summarize


HEADER = {
    "environment": "prod",
    "action": "preview",
    "stack": "main",
    "head_sha": SHA,
    "backend": "local, non-authoritative",
}


def test_summarize_renders_operations_digest_and_results() -> None:
    """The PR comment lists ops, the digest and every guard result."""
    results = [
        {"check": "preview", "ok": True, "findings": []},
        {"check": "creates", "ok": False, "findings": ["too many"]},
        {"check": "odd", "ok": False, "findings": "not-a-list"},
        "junk",
    ]
    text = stack.summarize(GOOD_PREVIEW, results, HEADER)
    assert "### Contabo `/pulumi prod preview` (stack `main`)" in text
    assert f"- Operation digest: `{stack.preview_digest(GOOD_PREVIEW)}`" in text
    assert "- Backend: local, non-authoritative" in text
    assert (
        "| import | contabo:index/instance:Instance | main-1 | - | 100200300 |" in text
    )
    assert "- `preview`: ok" in text
    assert "- `creates`: FAILED\n  - too many" in text
    assert "- `odd`: FAILED" in text


def test_summarize_escapes_untrusted_resource_names() -> None:
    """L2: a resource name from the PR-head program cannot break the table.

    The name comes straight from the untrusted preview JSON (the PR-head
    Pulumi program), so it must never break out of its Markdown table cell,
    inject an HTML tag, or ping a GitHub handle.
    """
    name = "a|b`c@d<e\nf"
    document = {"steps": [_step(name, "create")]}
    text = stack.summarize(document, [], HEADER)
    assert "a&#124;b&#96;c&#64;d&lt;e f" in text
    for forbidden in ("|b`", "@d<e", "\nf |"):
        assert forbidden not in text


def test_escape_markdown_escapes_ampersand_first_then_every_special() -> None:
    """Fix 3: one helper; `&` first so later entities are never double-escaped."""
    assert stack.escape_markdown("&|`@<>[]\r\n\n\rx") == (
        "&amp;&#124;&#96;&#64;&lt;&gt;&#91;&#93;   x"
    )
    assert stack.escape_markdown("&#64;") == "&amp;#64;"
    assert stack.escape_markdown(42) == "42"
    assert stack.escape_markdown("plain-name_1") == "plain-name_1"


def test_summarize_escapes_every_untrusted_value() -> None:
    """Fix 3: op, type token, property names, import id and findings are escaped."""
    hostile = "x|[y](https://e.invalid)@z<b>&`"
    escaped = stack.escape_markdown(hostile)
    # Property names are cut at "." and "[" by the guard, so use one without.
    prop = "p|@q<r>&`"
    step = {
        "op": hostile,
        "urn": f"{URN}{hostile}::res",
        "diffReasons": [prop],
        "newState": {"type": hostile},
    }
    imported = _step("imp", "import", newState={"type": INSTANCE_TYPE, "id": hostile})
    results = [{"check": hostile, "ok": False, "findings": [hostile]}]
    text = stack.summarize({"steps": [step, imported]}, results, HEADER)
    escaped_prop = stack.escape_markdown(prop)
    assert f"| {escaped} | {escaped} | res | {escaped_prop} | - |" in text
    assert f"| import | {INSTANCE_TYPE} | imp | - | {escaped} |" in text
    assert f"- `{escaped}`: FAILED\n  - {escaped}" in text
    for forbidden in ("[y]", "@z", "<b>", "x|", "&`"):
        assert forbidden not in text


def test_summarize_escapes_the_header_values() -> None:
    """Header values pass through the same helper."""
    header = {**HEADER, "backend": "a@b <c>"}
    text = stack.summarize({"steps": []}, [], header)
    assert "- Backend: a&#64;b &lt;c&gt;" in text


def test_summarize_redacts_secret_values_and_handles_missing_results() -> None:
    """A line holding a credential value is replaced; results may be absent."""
    header = {**HEADER, "backend": "fake-password"}
    text = stack.summarize({"steps": []}, None, header, ["fake-password"])
    assert "fake-password" not in text
    assert "[redacted]" in text
    assert "Guard results: not available." in text
    assert "Guard results: none." in stack.summarize({"steps": []}, [], HEADER)


def test_cloudflare_api_token_is_scrubbed_from_preview_and_summary(
    tmp_path: Path,
) -> None:
    """D1b: the Cloudflare token value never survives redact-preview or summarize."""
    assert "CLOUDFLARE_API_TOKEN" in stack.PREVIEW_SCRUB_ENV
    value = "fake-cloudflare-token"
    raw = {
        "steps": [
            {
                "op": "update",
                "urn": (
                    "urn:pulumi:rehearsal::p::cloudflare:index/r2Bucket:R2Bucket::"
                    f"{value}"
                ),
                "newState": {"inputs": {"note": value}},
            }
        ]
    }
    source = _write(tmp_path / "preview.raw.json", raw)
    output = tmp_path / "preview.redacted.json"
    argv = ["redact-preview", "--input", str(source), "--output", str(output)]
    assert stack.main(argv, environ={"CLOUDFLARE_API_TOKEN": value}) == stack.EXIT_OK
    written = output.read_text(encoding="utf-8")
    assert value not in written
    assert "[redacted]" in written
    header = {**HEADER, "backend": f"backend {value}"}
    text = stack.summarize(raw, [], header, [value])
    assert value not in text
    assert stack.REDACTED in text


# ---------------------------------------------------------------------- authorize


def _pull(**overrides: Any) -> dict[str, Any]:
    """Return an open same-repository pull request."""
    pull: dict[str, Any] = {
        "state": "open",
        "merged": False,
        "head": {"sha": SHA, "ref": BRANCH, "repo": {"full_name": "org/repo"}},
    }
    pull.update(overrides)
    return pull


@pytest.mark.parametrize(
    ("body", "environment", "stack_name", "action"),
    [
        ("/pulumi test preview", "test", "rehearsal", "preview"),
        ("\n  /pulumi prod up  \nthanks", "prod", "main", "up"),
        ("/pulumi\ttest\tup", "test", "rehearsal", "up"),
    ],
)
def test_authorize_maps_commands_to_stacks(
    body: str, environment: str, stack_name: str, action: str
) -> None:
    """test maps to rehearsal and prod to main, pinned to the head SHA."""
    decision = stack.authorize(body, "dmytrocraft", "write", _pull(), "org/repo")
    assert decision == stack.Decision(
        skip=False,
        authorized=True,
        reason="authorized",
        environment=environment,
        stack=stack_name,
        action=action,
        head_sha=SHA,
        head_ref=BRANCH,
    )


def test_authorize_skips_non_commands() -> None:
    """Ordinary comments are skipped, not rejected."""
    for body in ("", "looks good", "/pulumix test up"):
        decision = stack.authorize(body, "a", "admin", _pull(), "org/repo")
        assert (decision.skip, decision.authorized) == (True, False)


@pytest.mark.parametrize(
    ("body", "actor", "permission", "pull", "reason"),
    [
        ("/pulumi stage up", "a", "write", _pull(), "unsupported-command"),
        ("/pulumi prod up now", "a", "write", _pull(), "unsupported-command"),
        ("/pulumi", "a", "write", _pull(), "unsupported-command"),
        ("/pulumi prod preview", "a", "read", _pull(), "write-permission-required"),
        ("/pulumi prod preview", "a", "triage", _pull(), "write-permission-required"),
        (
            "/pulumi test up",
            "a",
            "write",
            _pull(state="closed"),
            "pull-request-not-open",
        ),
        ("/pulumi test up", "a", "write", _pull(merged=True), "pull-request-not-open"),
        ("/pulumi test up", "a", "write", _pull(merged=None), "pull-request-not-open"),
        (
            "/pulumi test up",
            "a",
            "write",
            _pull(head={"sha": SHA, "repo": {"full_name": "fork/repo"}}),
            "fork-pull-request",
        ),
        ("/pulumi test up", "a", "write", _pull(head="x"), "fork-pull-request"),
        (
            "/pulumi test up",
            "a",
            "write",
            _pull(head={"sha": SHA, "repo": None}),
            "fork-pull-request",
        ),
        (
            "/pulumi test up",
            "a",
            "write",
            _pull(head={"sha": "main", "repo": {"full_name": "org/repo"}}),
            "head-sha-unresolved",
        ),
        (
            "/pulumi test up",
            "a",
            "write",
            _pull(head={"sha": SHA, "repo": {"full_name": "org/repo"}}),
            "head-ref-invalid",
        ),
        (
            "/pulumi test up",
            "a",
            "write",
            _pull(
                head={"sha": SHA, "ref": "bad ref!", "repo": {"full_name": "org/repo"}}
            ),
            "head-ref-invalid",
        ),
    ],
)
def test_authorize_rejects(
    body: str, actor: str, permission: str, pull: dict[str, Any], reason: str
) -> None:
    """Negative: bad commands, permissions, approver up, closed and fork PRs."""
    decision = stack.authorize(body, actor, permission, pull, "org/repo")
    assert decision == stack.Decision(skip=False, authorized=False, reason=reason)


def test_approver_may_request_previews_and_up() -> None:
    """The environment approver may request both preview and up."""
    for body in ("/pulumi prod preview", "/pulumi prod up"):
        decision = stack.authorize(body, "Kravalg", "admin", _pull(), "org/repo")
        assert decision.authorized


def test_decision_output_lines() -> None:
    """Outputs are key=value lines for GITHUB_OUTPUT."""
    decision = stack.Decision(skip=True, authorized=False, reason="not-a-command")
    assert decision.output_lines() == [
        "skip=true",
        "authorized=false",
        "reason=not-a-command",
        "environment=",
        "stack=",
        "action=",
        "head_sha=",
        "head_ref=",
    ]


# --------------------------------------------------------------------------- CLI


def _write(path: Path, document: object) -> Path:
    """Write a JSON fixture."""
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _factory(routes: dict[str, list[tuple[int, object]]]) -> Any:
    """Return a client factory over a fake opener."""
    opener = FakeOpener(routes)
    return lambda credentials: stack.ContaboReadClient(credentials, opener=opener)


def test_main_discover_prints_counts_and_writes_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """L4: discover prints counts only to the log; ids go only to --output."""
    factory = _factory(
        {
            TOKEN_PATH: [_token()],
            stack.INSTANCES_PATH: [_page([API_INSTANCE])],
            stack.FIREWALLS_PATH: [_page([])],
        }
    )
    output = tmp_path / "out" / "instances.json"
    argv = ["discover", "--output", str(output)]
    assert stack.main(argv, environ=FAKE_ENV, client_factory=factory) == 0
    out = capsys.readouterr().out
    assert out == (
        "discovered 1 instances and 0 firewalls; ids are written only to --output\n"
    )
    assert "100200300" not in out
    assert "vmi-bench" not in out
    written = output.read_text(encoding="utf-8")
    assert "rootPassword" not in written
    assert "fake-" not in written
    assert json.loads(written)["data"][0]["productId"] == "V91"


def test_main_discover_without_output(capsys: pytest.CaptureFixture[str]) -> None:
    """discover can print its count summary without writing a file."""
    factory = _factory(
        {
            TOKEN_PATH: [_token()],
            stack.INSTANCES_PATH: [_page([])],
            stack.FIREWALLS_PATH: [_page([{"firewallId": "f", "name": "n"}])],
        }
    )
    assert stack.main(["discover"], environ=FAKE_ENV, client_factory=factory) == 0
    assert capsys.readouterr().out == (
        "discovered 0 instances and 1 firewalls; ids are written only to --output\n"
    )


# ------------------------------------------------------------------- backend url


def test_r2_backend_url_builds_the_fixed_template() -> None:
    """G1: the login URL is the fixed template over one account id."""
    assert stack.r2_backend_url("fb15399f7f93bedd6ccff4e5b0f27f43") == (
        "s3://vilnacrm-pulumi-state?endpoint="
        "fb15399f7f93bedd6ccff4e5b0f27f43.eu.r2.cloudflarestorage.com"
        "&region=auto&s3ForcePathStyle=true"
    )


def test_r2_backend_url_uses_the_eu_jurisdiction_endpoint() -> None:
    """Fix 5: the bucket is EU-jurisdiction, so the endpoint carries `.eu.r2.`."""
    url = stack.r2_backend_url("abc123")
    assert ".eu.r2." in url
    assert "abc123.r2." not in url


@pytest.mark.parametrize("account_id", ["", "   "])
def test_r2_backend_url_refuses_empty_account_id(account_id: str) -> None:
    """G1/up-fails-closed: an empty R2_ACCOUNT_ID refuses to build a URL."""
    with pytest.raises(stack.StackError, match="R2_ACCOUNT_ID is empty"):
        stack.r2_backend_url(account_id)


ALL_INPUTS = {
    name: f"value-of-{name}"
    for names in stack.HUMAN_STEP_INPUTS.values()
    for name in names
}


@pytest.mark.parametrize("name", sorted(ALL_INPUTS))
def test_main_preflight_names_the_human_step_of_each_missing_input(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """S39.2: every missing credential fails and names its step, never a value."""
    assert stack.main(["preflight"], environ=ALL_INPUTS) == 0
    broken = {**ALL_INPUTS, name: ""}
    if name == "R2_ACCOUNT_ID":
        # Without the R2 backend a preview needs only the Contabo credentials.
        assert stack.main(["preflight"], environ=broken) == 0
        return
    assert stack.main(["preflight"], environ=broken) == stack.EXIT_REFUSED
    (step,) = [s for s, names in stack.HUMAN_STEP_INPUTS.items() if name in names]
    output = capsys.readouterr()
    assert f"{step}: {name}" in output.err
    assert "value-of-" not in output.err + output.out


class _Dns:
    """Answer DNS-over-HTTPS requests from a list; an exception is raised."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.requests: list[Any] = []

    def __call__(self, request: Any, timeout: float) -> Any:
        assert timeout > 0
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        body = io.BytesIO(json.dumps(answer).encode())
        body.status = 200  # type: ignore[attr-defined]
        return body


def _ns(*names: str, zone: str = "vilnacrm.com") -> dict[str, Any]:
    records = [{"name": zone, "type": 2, "data": name} for name in names]
    return {"Status": 0, "Answer": [{"type": 46, "data": "signature"}, *records]}


CLOUDFLARE_HOSTS = ("Brad.ns.cloudflare.com.", "ada.ns.cloudflare.com.")
CLOUDFLARE_NS = _ns(*CLOUDFLARE_HOSTS)
ROOT_ARGS = ["--root", str(Path(__file__).resolve().parents[2])]


@pytest.mark.parametrize(
    ("name", "zone"), [("main", "vilnacrm.com"), ("rehearsal", "vilnacrmtest.com")]
)
def test_main_delegation_accepts_a_cloudflare_zone_without_a_credential(
    name: str, zone: str, capsys: pytest.CaptureFixture[str]
) -> None:
    dns = _Dns(_ns(*CLOUDFLARE_HOSTS, zone=zone))
    argv = ["delegation", *ROOT_ARGS, "--stack", name]
    assert stack.main(argv, environ=ALL_INPUTS, opener=dns) == 0
    out = capsys.readouterr().out
    assert f"zone {zone} is delegated" in out
    assert "ada.ns.cloudflare.com, brad.ns.cloudflare.com" in out
    (request,) = dns.requests
    assert request.get_method() == "GET"
    assert request.full_url == f"{stack.DNS_URL}?name={zone}&type=NS"
    sent = f"{request.full_url} {request.header_items()}"
    assert "Authorization" not in sent
    assert "value-of-" not in sent


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (_ns("ns-1.awsdns-01.org."), "its name servers are ns-1.awsdns-01.org"),
        (
            _ns("ada.ns.cloudflare.com.", "ns-1.awsdns-01.org."),
            "its name servers are ada.ns.cloudflare.com, ns-1.awsdns-01.org",
        ),
        (_ns("ns.cloudflare.com.evil.test."), "its name servers are"),
        ({"Status": 3}, "its name servers are none"),
        ({"Status": 0}, "its name servers are none"),
    ],
)
def test_main_delegation_stops_a_run_whose_zone_is_not_active(
    answer: Any,
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """S39.3 and FR-123: the message names the zone, the reason and the human step."""
    pauses: list[float] = []
    monkeypatch.setattr(stack.time, "sleep", pauses.append)
    dns = _Dns(*[answer] * stack.DNS_ATTEMPTS)
    argv = ["delegation", *ROOT_ARGS, "--stack", "main"]
    assert stack.main(argv, environ={}, opener=dns) == stack.EXIT_REFUSED
    error = capsys.readouterr().err
    assert "zone vilnacrm.com is not active on Cloudflare" in error
    assert reason in error
    assert "H4: move the name servers" in error
    assert pauses == [stack.DNS_PAUSE] * (stack.DNS_ATTEMPTS - 1)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (["no object"], "HTTP 200"),
        ({}, "DNS status None"),
        ({"Status": 2}, "DNS status 2"),
        ({**CLOUDFLARE_NS, "Status": 2}, "DNS status 2"),
        ({"Status": 5}, "DNS status 5"),
        ({"Status": 0, "Answer": 5}, "malformed answer"),
        ({"Status": 0, "Answer": [None]}, "malformed name server record"),
        ({"Status": 0, "Answer": [{"type": 2}]}, "malformed name server record"),
        (_ns(".ns.cloudflare.com"), "malformed name server record"),
        (_ns("evil.test\n.ns.cloudflare.com"), "malformed name server record"),
        (_ns(*CLOUDFLARE_HOSTS, zone="b.test"), "malformed name server record"),
        (RecursionError("too deep"), "RecursionError"),
        (urllib.error.URLError("offline"), "offline"),
        (http.client.IncompleteRead(b""), "IncompleteRead"),
        (
            urllib.error.HTTPError("u", 503, "m", {}, None),  # type: ignore[arg-type]
            "HTTP 503",
        ),
    ],
)
def test_main_delegation_stops_without_an_answer_and_blames_no_registrar(
    answer: Any,
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(stack.time, "sleep", lambda _: None)
    dns = _Dns(*[answer] * stack.DNS_ATTEMPTS)
    argv = ["delegation", *ROOT_ARGS, "--stack", "main"]
    assert stack.main(argv, environ={}, opener=dns) == stack.EXIT_REFUSED
    error = capsys.readouterr().err
    assert "cannot check the zone vilnacrm.com" in error
    assert reason in error
    assert "H4" not in error
    assert dns.answers == []


def test_delegation_recovers_after_one_failed_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stack.time, "sleep", lambda _: None)
    dns = _Dns(TimeoutError("slow"), CLOUDFLARE_NS)
    assert len(stack.check_delegation("vilnacrm.com", dns)) == 2


def test_main_delegation_refuses_a_stack_without_a_zone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "pulumi" / "clusters"
    target.mkdir(parents=True)
    for name in ("main", "rehearsal"):
        text = stack.stack_config_path(Path(ROOT_ARGS[1]), name).read_text("utf-8")
        text = re.sub(r"\n +zoneName: .*", "", text)
        (target / f"Pulumi.{name}.yaml").write_text(text, "utf-8")
    argv = ["delegation", "--root", str(tmp_path), "--stack", "main"]
    assert stack.main(argv, environ={}, opener=_Dns()) == stack.EXIT_REFUSED
    assert "stack main names no zone" in capsys.readouterr().err


def test_main_backend_url_prints_and_refuses_empty(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CLI prints the URL and exits EXIT_REFUSED on an empty account id."""
    assert stack.main(["backend-url", "--account-id", "abc123"]) == stack.EXIT_OK
    assert capsys.readouterr().out == (
        "s3://vilnacrm-pulumi-state?endpoint=abc123.eu.r2.cloudflarestorage.com"
        "&region=auto&s3ForcePathStyle=true\n"
    )
    assert stack.main(["backend-url", "--account-id", ""]) == stack.EXIT_REFUSED
    assert "R2_ACCOUNT_ID is empty" in capsys.readouterr().err


def test_main_refusals_are_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    """Errors exit 2 and never echo a credential value."""
    assert stack.main(["discover"], environ={}) == stack.EXIT_REFUSED
    assert "missing environment variables" in capsys.readouterr().err

    def leaking(_credentials: object) -> Any:
        """Fail with a message that contains a credential value."""
        raise stack.StackError("boom fake-client-secret")

    assert stack.main(["discover"], environ=FAKE_ENV, client_factory=leaking) == 2
    err = capsys.readouterr().err
    assert "fake-client-secret" not in err
    assert "[redacted]" in err


def test_main_check_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """check exits 0 when clean and 1 with findings; it can write results."""
    root = _root(tmp_path)
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    instances = _write(tmp_path / "instances.json", LIVE)
    output = tmp_path / "results" / "check.json"
    base = ["check", "--root", str(root), "--stack", "main", "--preview", str(preview)]
    argv = [*base, "--operation", "up", "--instances", str(instances)]
    assert stack.main([*argv, "--output", str(output)], environ={}) == 0
    assert json.loads(output.read_text(encoding="utf-8"))[0]["check"] == "nodes"
    capsys.readouterr()
    assert stack.main([*base, "--operation", "up"], environ={}) == 1
    assert "needs --instances" in capsys.readouterr().out
    bad = _write(tmp_path / "bad.json", {"steps": [_step("main-2", "replace")]})
    argv = ["check", "--root", str(root), "--stack", "main", "--preview", str(bad)]
    assert stack.main([*argv, "--operation", "preview"], environ={}) == 1


def test_main_check_skip_product_omits_the_product_result(tmp_path: Path) -> None:
    """H3: --skip-product drops the product check without --instances."""
    root = _root(tmp_path)
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    argv = [
        "check",
        "--root",
        str(root),
        "--stack",
        "main",
        "--operation",
        "up",
        "--preview",
        str(preview),
        "--skip-product",
    ]
    assert stack.main(argv, environ={}) == 0


def test_main_check_skip_product_and_instances_are_exclusive(tmp_path: Path) -> None:
    """--skip-product and --instances may never be combined."""
    root = _root(tmp_path)
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    instances = _write(tmp_path / "instances.json", LIVE)
    argv = [
        "check",
        "--root",
        str(root),
        "--stack",
        "main",
        "--operation",
        "up",
        "--preview",
        str(preview),
        "--instances",
        str(instances),
        "--skip-product",
    ]
    with pytest.raises(SystemExit) as raised:
        stack.main(argv, environ={})
    assert raised.value.code == 2


def test_main_check_input_errors_exit_2(tmp_path: Path) -> None:
    """A missing preview or stack file is a refusal."""
    argv = ["check", "--root", str(tmp_path), "--stack", "main", "--operation", "up"]
    missing = str(tmp_path / "none.json")
    assert stack.main([*argv, "--preview", missing], environ={}) == 2
    preview = _write(tmp_path / "p.json", GOOD_PREVIEW)
    assert stack.main([*argv, "--preview", str(preview)], environ={}) == 2


def test_main_digest_and_summarize(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """digest prints the hex digest; summarize writes the comment file."""
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    assert stack.main(["digest", "--preview", str(preview)]) == 0
    assert capsys.readouterr().out.strip() == stack.preview_digest(GOOD_PREVIEW)
    results = _write(tmp_path / "check.json", [{"check": "x", "ok": True}])
    output = tmp_path / "summary" / "summary.md"
    argv = ["summarize", "--preview", str(preview), "--output", str(output)]
    for key, value in HEADER.items():
        argv += [f"--{key.replace('_', '-')}", value]
    assert stack.main([*argv, "--results", str(results)], environ=FAKE_ENV) == 0
    assert "- `x`: ok" in output.read_text(encoding="utf-8")
    assert stack.main(argv, environ=FAKE_ENV) == 0
    assert "not available" in output.read_text(encoding="utf-8")


def test_main_authorize_prints_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """authorize reads the comment from the environment, never from argv."""
    pull = _write(tmp_path / "pull.json", _pull())
    argv = ["authorize", "--pull-request", str(pull), "--repository", "org/repo"]
    environ = {
        "COMMENT_BODY": "/pulumi test up",
        "COMMENT_ACTOR": "dmytrocraft",
        "ACTOR_PERMISSION": "write",
    }
    assert stack.main(argv, environ=environ) == 0
    out = capsys.readouterr().out
    assert "authorized=true\n" in out
    assert "stack=rehearsal\n" in out
    assert f"head_sha={SHA}" in out
    assert f"head_ref={BRANCH}" in out
    assert stack.main(argv, environ={}) == 0
    assert "skip=true" in capsys.readouterr().out
    not_object = _write(tmp_path / "list.json", [])
    argv = ["authorize", "--pull-request", str(not_object), "--repository", "o/r"]
    assert stack.main(argv, environ=environ) == 2


# ------------------------------------------------------------- verify-dispatch


@pytest.mark.parametrize(
    ("environment", "stack_name", "action"),
    [("test", "rehearsal", "preview"), ("prod", "main", "up")],
)
def test_verify_dispatch_authorizes_a_matching_run(
    environment: str, stack_name: str, action: str
) -> None:
    """fix-brief-4: a run whose ref and PR head both match the dispatch SHA."""
    decision = stack.verify_dispatch(action, environment, SHA, SHA, _pull(), "org/repo")
    assert decision == stack.Decision(
        skip=False,
        authorized=True,
        reason="authorized",
        environment=environment,
        stack=stack_name,
        action=action,
        head_sha=SHA,
        head_ref=BRANCH,
    )


OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"


@pytest.mark.parametrize(
    (
        "command",
        "environment",
        "event_sha",
        "dispatch_sha",
        "pull",
        "repository",
        "reason",
    ),
    [
        ("up", "test", OTHER_SHA, SHA, _pull(), "org/repo", "sha-mismatch"),
        ("destroy", "test", SHA, SHA, _pull(), "org/repo", "unsupported-command"),
        ("up", "stage", SHA, SHA, _pull(), "org/repo", "unsupported-stack"),
        (
            "up",
            "test",
            SHA,
            SHA,
            _pull(state="closed"),
            "org/repo",
            "pull-request-not-open",
        ),
        (
            "up",
            "test",
            SHA,
            SHA,
            _pull(head={"sha": SHA, "ref": BRANCH, "repo": {"full_name": "fork/repo"}}),
            "org/repo",
            "fork-pull-request",
        ),
        (
            "up",
            "test",
            SHA,
            SHA,
            _pull(
                head={
                    "sha": OTHER_SHA,
                    "ref": BRANCH,
                    "repo": {"full_name": "org/repo"},
                }
            ),
            "org/repo",
            "head-sha-mismatch",
        ),
    ],
)
def test_verify_dispatch_rejects(
    command: str,
    environment: str,
    event_sha: str,
    dispatch_sha: str,
    pull: dict[str, Any],
    repository: str,
    reason: str,
) -> None:
    """Negative: SHA replay, bad command/stack, closed/fork PRs, stale head."""
    decision = stack.verify_dispatch(
        command, environment, event_sha, dispatch_sha, pull, repository
    )
    assert decision == stack.Decision(skip=False, authorized=False, reason=reason)


def test_main_verify_dispatch_prints_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI prints the same GITHUB_OUTPUT shape as authorize."""
    pull = _write(tmp_path / "pull.json", _pull())
    argv = [
        "verify-dispatch",
        "--pull-request",
        str(pull),
        "--repository",
        "org/repo",
        "--operation",
        "up",
        "--environment",
        "test",
        "--event-sha",
        SHA,
        "--dispatch-sha",
        SHA,
    ]
    assert stack.main(argv, environ={}) == 0
    out = capsys.readouterr().out
    assert "authorized=true\n" in out
    assert "stack=rehearsal\n" in out
    assert f"head_sha={SHA}" in out
    assert f"head_ref={BRANCH}" in out
    not_object = _write(tmp_path / "list.json", [])
    bad_argv = [*argv[:2], str(not_object), *argv[3:]]
    assert stack.main(bad_argv, environ={}) == 2


# ----------------------------------------------------------------- redact-preview

RAW_PREVIEW = {
    "config": {"contabo-clusters:region": "EU"},
    "secretsProvider": "passphrase",
    "diagnostics": [{"message": "leaked fake-r2-secret here"}],
    "steps": [
        _step(
            "main-2",
            "update",
            diffReasons=["userData", "displayName"],
            detailedDiff={"userData": {"kind": "update"}, "sshKeys[0]": {}},
            newState={
                "type": INSTANCE_TYPE,
                "protect": True,
                "retainOnDelete": True,
                "ignoreChanges": list(IGNORED),
                "inputs": {
                    "displayName": "vmi-two",
                    "userData": "#cloud-config secret",
                    "sshKeys": [1],
                    "rootPassword": 5,
                    "apiToken": "t",
                    "clientId": None,
                },
                "outputs": {"rootPassword": 5, "status": "running"},
            },
            oldState={"type": INSTANCE_TYPE, "inputs": {"userData": "old"}},
        ),
    ],
}


def test_redact_preview_drops_sensitive_state_but_keeps_guard_inputs() -> None:
    """Fix 2 / D2: no secret value survives, a set sensitive key keeps its name."""
    redacted = cast("Any", stack.redact_preview(RAW_PREVIEW, ["fake-r2-secret", ""]))
    text = json.dumps(redacted)
    assert "secretsProvider" not in text
    assert "#cloud-config" not in text
    assert "fake-r2-secret" not in text
    assert "[redacted]" in text
    step = redacted["steps"][0]
    marker = stack.REDACTED
    assert step["newState"]["inputs"] == {
        "displayName": "vmi-two",
        "userData": marker,
        "sshKeys": marker,
        "rootPassword": marker,
        "apiToken": marker,
    }
    assert step["newState"]["outputs"] == {"rootPassword": marker, "status": "running"}
    assert step["oldState"]["inputs"] == {"userData": marker}
    # Only the diff's property-path names survive; they carry no value.
    assert set(step["detailedDiff"]) == {"userData", "sshKeys[0]"}
    assert stack.preview_digest(redacted) == stack.preview_digest(RAW_PREVIEW)
    assert guard.check_preview(redacted) == guard.check_preview(RAW_PREVIEW)
    assert not guard.check_preview(redacted).ok


@pytest.mark.parametrize(
    ("key", "value", "kept"),
    [
        ("accessTokenLifetime", "15m", True),
        ("accessTokenLifetime", "720h", True),
        ("accessTokenLifetime", "15m\n", False),
        ("accessTokenLifetime", "15m eyJhbGciOi", False),
        ("accessTokenLifetime", "123456789s", False),
        ("accessTokenLifetime", 15, False),
        ("accessTokenLifetime", {"value": "15m"}, False),
        ("access_token_lifetime", "15m", False),
        ("accessToken", "15m", False),
        ("tokenLifetime", "15m", False),
    ],
)
def test_redact_preview_shows_a_plain_token_lifetime_only(
    key: str, value: Any, kept: bool
) -> None:
    """Issue 375: the guard compares this one value, and nothing else gets through."""
    document = {"steps": [{"newState": {"inputs": {"grant": {key: value}}}}]}
    redacted = cast("Any", stack.redact_preview(document))
    grant = redacted["steps"][0]["newState"]["inputs"]["grant"]
    assert grant == {key: value if kept else stack.REDACTED}
    # A known credential is scrubbed here too, and the plain redaction drops the key.
    hidden = cast("Any", stack.redact_preview(document, ["15m", "720h"]))
    assert hidden["steps"][0]["newState"]["inputs"]["grant"] == {key: stack.REDACTED}
    assert stack.redact({key: value}) == {}


def test_redact_preview_scrubs_secret_diff_paths_and_rejects_non_previews() -> None:
    """A diff path holding a credential value is scrubbed; bad input raises."""
    document = {
        "steps": [
            {"op": "update", "detailedDiff": {"k.fake-v": {}}, "secretOutputs": ["x"]}
        ]
    }
    redacted = cast("Any", stack.redact_preview(document, ["fake-v"]))
    assert redacted["steps"][0] == {"op": "update", "detailedDiff": {"[redacted]": {}}}
    with pytest.raises(guard.GuardInputError):
        stack.redact_preview({"no": "steps"})
    keep_list = {"steps": [{"op": "same", "detailedDiff": ["not", "a", "map"]}]}
    assert stack.redact_preview(keep_list) == keep_list


def test_main_redact_preview_writes_only_the_redacted_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI scrubs the step's R2 keys and passphrase; it logs no content."""
    raw = _write(tmp_path / "preview.raw.json", RAW_PREVIEW)
    output = tmp_path / "out" / "preview.redacted.json"
    environ = {
        **FAKE_ENV,
        "AWS_SECRET_ACCESS_KEY": "fake-r2-secret",
        "PULUMI_CONFIG_PASSPHRASE": "",
    }
    argv = ["redact-preview", "--input", str(raw), "--output", str(output)]
    assert stack.main(argv, environ=environ) == stack.EXIT_OK
    out = capsys.readouterr().out
    assert out == f"wrote the redacted preview to {output}\n"
    written = output.read_text(encoding="utf-8")
    assert "fake-r2-secret" not in written
    assert "#cloud-config" not in written
    missing = ["redact-preview", "--input", str(tmp_path / "none.json")]
    assert stack.main([*missing, "--output", str(output)], environ={}) == 2


def test_main_requires_a_command() -> None:
    """Argparse usage errors exit 2."""
    with pytest.raises(SystemExit) as raised:
        stack.main([])
    assert raised.value.code == 2


def test_guard_module_is_shared() -> None:
    """contabo_stack reuses the guard module instead of copying it."""
    assert stack.guard is guard


def test_redact_step_passes_a_non_mapping_entry_through_the_scrubber() -> None:
    """The step scrubber stays total: a non-mapping entry is scrubbed, not trusted."""
    assert stack._redact_step("junk", ("junk",)) == "[redacted]"
    assert stack._redact_step("kept", ("junk",)) == "kept"


# ------------------------------------------------------- wipe block (S1.8, B6)

WIPE_PLAN = {
    "schema": 1,
    "stack": "main",
    "pending": [
        {
            "node": "main-2",
            "instanceId": "203859931",
            "generation": 3,
            "role": "join",
            "joinServer": "10.89.0.1",
        },
        "junk",
    ],
    "findings": [
        {"code": "RI011", "node": "", "message": "the label is absent"},
        {"code": "RI006", "node": "main-2", "message": "x | <b>@team</b>"},
        "junk",
    ],
}


def test_summarize_shows_reinstall_none_without_a_plan() -> None:
    """B6: no plan, an empty plan or a malformed plan render `Reinstall: none`."""
    assert "\nReinstall: none\n" in stack.summarize(GOOD_PREVIEW, [], HEADER)
    for plan in ({"pending": []}, {"pending": "main-1"}, {"pending": ["x"]}, [1]):
        text = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=plan)
        assert "Reinstall: none" in text
        assert "DESTRUCTIVE" not in text


def test_summarize_says_unavailable_when_the_durable_plan_is_missing() -> None:
    """L2: a durable backend without a plan file is not "none"."""
    durable = {**HEADER, "backend": "durable (R2)"}
    text = stack.summarize(GOOD_PREVIEW, [], durable)
    assert "Reinstall: unavailable (plan could not be computed)" in text
    assert "Reinstall: none" not in text
    empty = stack.summarize(GOOD_PREVIEW, [], durable, wipe_plan={"pending": []})
    assert "\nReinstall: none\n" in empty


def test_summarize_renders_findings_under_reinstall_none() -> None:
    """A plan with findings but no pending nodes still shows the findings."""
    plan = {
        "pending": [],
        "findings": [{"code": "RI015", "node": "main-1", "message": "stale"}, "junk"],
    }
    text = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=plan)
    assert "\nReinstall: none\n- RI015 main-1: stale\n" in text
    assert "DESTRUCTIVE" not in text


def test_summarize_shows_the_destructive_block_for_pending_nodes() -> None:
    """B6: each pending node is listed under the DESTRUCTIVE headline."""
    text = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=WIPE_PLAN)
    assert "DESTRUCTIVE: reinstall wipes the disk" in text
    assert "| main-2 | 203859931 | 3 | join | 10.89.0.1 |" in text
    assert "Reinstall: none" not in text
    assert "- RI011 -: the label is absent" in text


def test_summarize_wipe_block_escapes_untrusted_values() -> None:
    """The plan derives from PR code; Markdown, HTML and mentions stay inert."""
    text = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=WIPE_PLAN)
    assert "<b>" not in text and "@team" not in text
    assert "x &#124; &lt;b&gt;&#64;team&lt;/b&gt;" in text


def test_summarize_wipe_block_without_findings_or_node_fields() -> None:
    """A pending row with missing fields renders dashes; no findings are fine."""
    plan = {"pending": [{"node": "rehearsal-1"}]}
    text = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=plan)
    assert "| rehearsal-1 | - | - | - | - |" in text
    plan = {"pending": [{"node": "a"}], "findings": "x"}
    assert "DESTRUCTIVE" in stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=plan)


def test_main_summarize_reads_the_reinstall_plan(tmp_path: Path) -> None:
    """The CLI takes the plan file through --reinstall-plan."""
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    plan = _write(tmp_path / "reinstall-plan.json", WIPE_PLAN)
    output = tmp_path / "summary.md"
    argv = ["summarize", "--preview", str(preview), "--output", str(output)]
    for key, value in HEADER.items():
        argv += [f"--{key.replace('_', '-')}", value]
    assert stack.main([*argv, "--reinstall-plan", str(plan)], environ=FAKE_ENV) == 0
    assert "DESTRUCTIVE: reinstall wipes the disk" in output.read_text("utf-8")


OK_REPORT = {
    "generation": 1,
    "result": "ok",
    "failedCheck": None,
    "k3sVersion": "v1.34.13+k3s1",
    "sealingFingerprint": "9129" + "a" * 56 + "3084",
    "applications": {
        "root": {"sync": "Synced", "health": "Healthy"},
        "argocd": {"sync": "Synced", "health": "Healthy"},
    },
    "nonce": "secretish-unknown-key",
}


def _reports_text(reports: object) -> str:
    return stack.summarize(GOOD_PREVIEW, [], HEADER, done_reports=reports)


def test_summarize_renders_an_ok_done_report_sorted_and_whitelisted() -> None:
    """An ok report renders one line; unknown keys are never echoed."""
    text = _reports_text({"rehearsal-2": None, "rehearsal-1": OK_REPORT})
    assert stack.REPORTS_TITLE in text
    assert "verification" in stack.REPORTS_TITLE
    assert (
        "- rehearsal-1 generation 1: result ok, k3s v1.34.13+k3s1, "
        "sealing 9129…3084, applications root Synced/Healthy, "
        "argocd Synced/Healthy"
    ) in text
    assert "- rehearsal-2: no report yet" in text
    assert text.index("rehearsal-1") < text.index("rehearsal-2")
    assert "secretish" not in text


def test_report_applications_match_the_reinstall_plan() -> None:
    """The preview renders the same applications the reinstall plan checks."""
    import contabo_reinstall as reinstall

    assert stack.REPORT_APPLICATIONS == reinstall.REPORT_APPLICATIONS


def test_summarize_renders_failed_check_of_a_failed_report() -> None:
    """A failed report names its failed check."""
    report = {**OK_REPORT, "result": "failed", "failedCheck": "argocd"}
    text = _reports_text({"n": report})
    assert "result failed, failed check argocd," in text


def test_summarize_report_tolerates_odd_fields() -> None:
    """Missing or malformed fields render placeholders and never crash."""
    text = _reports_text(
        {
            "a": {"result": "ok", "sealingFingerprint": "abcd"},
            "b": {"applications": {"root": 1, "argocd": ["x"]}},
            "c": {"applications": ["root"], "sealingFingerprint": None},
            "d": {"applications": {"root": {"sync": "Synced"}}},
        }
    )
    assert "sealing invalid" in text
    assert "applications root invalid/invalid, argocd invalid/invalid" in text
    assert "applications root missing, argocd missing" in text
    assert "argocd invalid/invalid" in _reports_text(
        {"e": {"applications": {"argocd": [1]}}}
    )
    assert stack._public_application([1], ()) == {
        "sync": "invalid",
        "health": "invalid",
    }
    assert stack._public_application(None, ()) is None
    assert "sealing none" in text
    assert "root Synced/invalid, argocd missing" in text
    assert "generation invalid" in text


def test_summarize_report_applications_are_limited_and_bounded() -> None:
    """A huge applications map and many nodes never grow the comment."""
    apps = {f"app{i}": {"sync": "Synced", "health": "Healthy"} for i in range(1000)}
    apps.update(OK_REPORT["applications"])
    reports = {f"n{i:02d}": {**OK_REPORT, "applications": apps} for i in range(12)}
    text = _reports_text(reports)
    assert "app5" not in text
    assert text.count("root Synced/Healthy") == 10
    assert "- … 2 more" in text
    assert "n10" not in text
    assert len(text) < len(_reports_text(None)) + 4000


def test_summarize_report_failed_check_variants() -> None:
    """An empty failed check is hidden; a non-string one is invalid."""
    assert "failed check" not in _reports_text({"n": {**OK_REPORT, "failedCheck": ""}})
    assert "failed check invalid," in _reports_text(
        {"n": {**OK_REPORT, "failedCheck": {"a": 1}}}
    )


@pytest.mark.parametrize(
    "bad",
    [
        "https://x.example",
        "org/repo#1",
        "@user",
        "::add-mask::x",
        "a\u202eb",
        "x" * 500,
    ],
)
def test_summarize_report_rejects_values_outside_the_allowlists(bad: str) -> None:
    """Node-sourced strings that break their allowlist render `invalid`."""
    report = {
        "generation": True,
        "result": bad,
        "failedCheck": bad,
        "k3sVersion": bad,
        "sealingFingerprint": bad,
        "applications": {"root": {"sync": bad, "health": bad}},
    }
    text = _reports_text({bad: report})
    line = next(line for line in text.splitlines() if "generation" in line)
    assert bad[:6] not in line
    assert line.startswith("- invalid generation invalid: result invalid, failed")
    assert "k3s invalid, sealing invalid" in line
    assert "root invalid/invalid" in line


def test_summarize_report_generation_and_version_bounds() -> None:
    """Generation is an int from 1 to 1000; versions must be k3s releases."""
    for generation in (0, 1001, "1", 1.5):
        line = _reports_text({"n": {**OK_REPORT, "generation": generation}})
        assert "- n generation invalid:" in line
    assert "- n generation 1000:" in _reports_text(
        {"n": {**OK_REPORT, "generation": 1000}}
    )
    assert "k3s invalid" in _reports_text({"n": {**OK_REPORT, "k3sVersion": "v1"}})


def test_summarize_report_node_name_cap_is_exact() -> None:
    """A 40-character node name renders; 41 characters are invalid."""
    text = _reports_text({"n" * 40: OK_REPORT, "m" * 41: OK_REPORT})
    assert f"- {'n' * 40} generation 1" in text
    assert "m" * 41 not in text
    assert "- invalid generation 1" in text


def test_summarize_report_redacts_whole_values_before_validation() -> None:
    """A secret value is scrubbed before the allowlist and never echoed."""
    secret = "toplevelsecretvalue"
    report = {**OK_REPORT, "failedCheck": secret}
    text = stack.summarize(
        GOOD_PREVIEW, [], HEADER, (secret,), done_reports={"n": report}
    )
    assert secret not in text
    assert "failed check invalid," in text


def test_summarize_reports_unreadable_when_not_a_mapping() -> None:
    """A non-mapping report document renders `unreadable`."""
    for value in (["x"], None, "text"):
        assert "First-boot reports: unreadable" in _reports_text(value)
    assert "- n: unreadable" in _reports_text({"n": ["x"]})
    assert "- n: no report yet" in _reports_text({"n": None})


def test_summarize_reports_none_when_the_map_is_empty() -> None:
    """An empty reports map renders `First-boot reports: none`."""
    assert "First-boot reports: none" in _reports_text({})


def test_summarize_renders_nothing_without_the_reports() -> None:
    """Without the file there is no reports block."""
    assert "First-boot reports" not in stack.summarize(GOOD_PREVIEW, [], HEADER)


def test_summarize_redacts_escapable_secrets_before_escaping() -> None:
    """A credential holding | or & is redacted before escaping on every path."""
    secret = "p|w&x[s]"
    escaped = stack.escape_markdown(secret)
    plan = {
        "pending": [{**WIPE_PLAN["pending"][0], "joinServer": f"10.0.0.1 {secret}"}],
        "findings": [{"code": "RI001", "node": "main-1", "message": f"bad {secret}"}],
    }
    results = [{"check": "nodes", "ok": False, "findings": [f"x {secret} y"]}]
    header = {**HEADER, "backend": f"durable (R2) {secret}"}
    text = stack.summarize(GOOD_PREVIEW, results, header, (secret,), wipe_plan=plan)
    assert secret not in text
    assert escaped not in text
    assert "w&amp;x" not in text and "p&#124;w" not in text
    assert stack.REDACTED in text
    # With no plan pending, plan findings still go through the same path.
    none = stack.summarize(
        GOOD_PREVIEW,
        [],
        HEADER,
        (secret,),
        wipe_plan={"pending": [], "findings": plan["findings"]},
    )
    assert secret not in none and escaped not in none


def test_main_summarize_scrubs_every_run_credential(tmp_path: Path) -> None:
    """The summary CLI scrubs the same run credentials as the projection."""
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    good = _write(tmp_path / "done.json", {"n": OK_REPORT})
    output = tmp_path / "summary.md"
    argv = ["summarize", "--preview", str(preview), "--output", str(output)]
    for key, value in HEADER.items():
        argv += [f"--{key.replace('_', '-')}", value]
    for name in stack.PREVIEW_SCRUB_ENV:
        environ = {**FAKE_ENV, name: "Synced"}
        assert stack.main([*argv, "--done-reports", str(good)], environ=environ) == 0
        text = output.read_text("utf-8")
        assert "root invalid/Healthy, argocd invalid/Healthy" in text
        assert "Synced" not in text


def test_main_summarize_reads_done_reports_and_survives_bad_json(
    tmp_path: Path,
) -> None:
    """The CLI takes --done-reports; invalid JSON renders `unreadable`."""
    preview = _write(tmp_path / "preview.json", GOOD_PREVIEW)
    good = _write(tmp_path / "done.json", {"n": OK_REPORT})
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    output = tmp_path / "summary.md"
    argv = ["summarize", "--preview", str(preview), "--output", str(output)]
    for key, value in HEADER.items():
        argv += [f"--{key.replace('_', '-')}", value]
    assert stack.main([*argv, "--done-reports", str(good)], environ=FAKE_ENV) == 0
    assert "- n generation 1: result ok" in output.read_text("utf-8")
    assert stack.main([*argv, "--done-reports", str(bad)], environ=FAKE_ENV) == 0
    assert "First-boot reports: unreadable" in output.read_text("utf-8")
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
    assert stack.main([*argv, "--done-reports", str(deep)], environ=FAKE_ENV) == 0
    assert "First-boot reports: unreadable" in output.read_text("utf-8")
    binary = tmp_path / "bin.json"
    binary.write_bytes(b"\xff\xfe")
    assert stack.main([*argv, "--done-reports", str(binary)], environ=FAKE_ENV) == 0
    assert "First-boot reports: unreadable" in output.read_text("utf-8")


def test_summarize_report_over_limit_values_are_invalid_not_truncated() -> None:
    """A long value with a valid prefix is never shown as valid."""
    long_version = "v1.2.3+k3s" + "1" * 70 + "@everyone"
    text = _reports_text({"n": {**OK_REPORT, "k3sVersion": long_version}})
    assert "k3s invalid" in text
    assert "@everyone" not in text
    secret = "a" * 100
    text = stack.summarize(
        GOOD_PREVIEW,
        [],
        HEADER,
        (secret,),
        done_reports={"n": {**OK_REPORT, "failedCheck": secret}},
    )
    assert "failed check invalid," in text
    assert "a" * 20 not in text


def test_summarize_report_value_exactly_at_the_limit_is_validated() -> None:
    """An 80-character value is still checked; 81 is invalid."""
    at_limit = "a" * stack.REPORT_VALUE_LIMIT
    pattern = re.compile(r"a+")
    assert stack._report_field(at_limit, pattern, ()) == at_limit
    assert stack._report_field(at_limit + "a", pattern, ()) == "invalid"


def test_summarize_report_rejects_non_ascii_digits() -> None:
    """Arabic-Indic digits are not accepted in a version."""
    digit = chr(0x0661)
    version = f"v{digit}.{digit}.{digit}+k3s{digit}"
    assert "k3s invalid" in _reports_text({"n": {**OK_REPORT, "k3sVersion": version}})


def test_summarize_report_version_secret_suffix_is_never_shown() -> None:
    """A hidden value glued to a version is invalid and not echoed."""
    secret = "9" * 100
    report = {**OK_REPORT, "k3sVersion": "v1.1.1+k3s" + secret}
    text = stack.summarize(
        GOOD_PREVIEW, [], HEADER, (secret,), done_reports={"n": report}
    )
    assert "9" * 20 not in text
    assert "k3s invalid" in text
    assert "k3s invalid" in _reports_text(
        {"n": {**OK_REPORT, "k3sVersion": "v1.1.1+k3s1234"}}
    )


def test_check_names_in_one_run_are_unique(tmp_path: Path) -> None:
    """Two guards never share a result name in one summary."""
    configs = stack.load_stack_configs(_root(tmp_path))
    names = [
        result.check
        for result in stack.run_checks(configs, "main", "up", GOOD_PREVIEW, LIVE)
    ]
    assert len(names) == len(set(names))
    assert {"firewall", "firewall-config"} <= set(names)


def _report_line_of(text: str, node: str) -> str:
    """Return the one first-boot report line of a node."""
    (line,) = [row for row in text.splitlines() if row.startswith(f"- {node} ")]
    return line


def test_summarize_shows_join_node_applications_as_not_applicable() -> None:
    """A ledger join node without applications reads n/a; an init node stays missing."""
    reports = stack.project_reports(
        {
            "main-1": {**OK_REPORT, "applications": {}},
            "main-2": {**OK_REPORT, "applications": {}},
            "main-3": {**OK_REPORT, "applications": "nope"},
        }
    )
    plan = {
        "verified": ["main-1", "main-2"],
        "joinNodes": ["main-2", "main-3", "bad name!", 3],
    }
    text = stack.summarize(
        GOOD_PREVIEW, [], HEADER, wipe_plan=plan, done_reports=reports
    )
    assert _report_line_of(text, "main-2").endswith(
        ": result ok, k3s v1.34.13+k3s1, sealing 9129…3084, applications n/a (join)"
    )
    assert _report_line_of(text, "main-1").endswith(
        "applications root missing, argocd missing"
    )
    # A malformed applications value is invalid, never n/a, even on a join node.
    assert _report_line_of(text, "main-3").endswith(
        "applications root invalid/invalid, argocd invalid/invalid"
    )
    # A join node that does report applications shows them as reported.
    synced = stack.project_reports({"main-2": OK_REPORT})
    shown = stack.summarize(
        GOOD_PREVIEW, [], HEADER, wipe_plan=plan, done_reports=synced
    )
    assert _report_line_of(shown, "main-2").endswith(
        "root Synced/Healthy, argocd Synced/Healthy"
    )
    # No role list, or a malformed one, never marks a node as join.
    for other in (None, {"joinNodes": "main-2"}, {"pending": []}):
        assert "n/a (join)" not in stack.summarize(
            GOOD_PREVIEW, [], HEADER, wipe_plan=other, done_reports=reports
        )
    # A raw report with applications null still reads n/a on a join node.
    raw = {"main-2": {**OK_REPORT, "applications": None}}
    out = stack.summarize(
        GOOD_PREVIEW, [], HEADER, wipe_plan={"joinNodes": ["main-2"]}, done_reports=raw
    )
    assert _report_line_of(out, "main-2").endswith("applications n/a (join)")


def test_summarize_renders_verified_nodes_from_the_plan() -> None:
    """The verified line is escaped, allowlisted, bounded and absent without a list."""
    plan = {"pending": [], "findings": [], "verified": ["rehearsal-1", "bad name!"]}
    text = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=plan)
    assert "Verified nodes: rehearsal-1, invalid" in text
    none = stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan={"verified": []})
    assert "Verified nodes: none" in none
    many = {"verified": [f"n-{i}" for i in range(12)]}
    assert ", … 2 more" in stack.summarize(GOOD_PREVIEW, [], HEADER, wipe_plan=many)
    for other in (None, {"pending": []}, {"verified": "x"}):
        assert "Verified nodes" not in stack.summarize(
            GOOD_PREVIEW, [], HEADER, wipe_plan=other
        )


ALLOWED_REPORT_KEYS = {
    "generation",
    "result",
    "failedCheck",
    "k3sVersion",
    "sealingFingerprint",
    "applications",
}


def test_project_reports_keeps_only_allowlisted_validated_keys() -> None:
    """The public projection drops unknown keys and invalidates bad values."""
    raw = {
        "main-1": {
            **OK_REPORT,
            "token": "secret",
            "kubeletVersions": {"a": "b"},
            "applications": {
                "root": {"sync": "Synced", "health": "Healthy", "message": "x"},
                "argocd": {"sync": "bad value!", "health": 3},
                "extra": {"sync": "Synced"},
            },
        },
        "main-2": None,
        "main-3": "not a mapping",
        "main-4": {"generation": True, "result": "x", "failedCheck": "ok-check"},
        "main-5": {"generation": 5000, "applications": "nope"},
        "BAD NAME": {"result": "ok"},
        7: {"result": "ok"},
    }
    out = stack.project_reports(raw)
    assert isinstance(out, dict)
    assert list(out) == ["main-1", "main-2", "main-3", "main-4", "main-5"]
    assert set(out["main-1"]) == ALLOWED_REPORT_KEYS
    assert out["main-1"]["applications"] == {
        "root": {"sync": "Synced", "health": "Healthy"},
        "argocd": {"sync": "invalid", "health": "invalid"},
    }
    assert out["main-2"] is None and out["main-3"] == "unreadable"
    assert out["main-4"]["generation"] == "invalid"
    assert out["main-4"]["result"] == "invalid"
    assert out["main-4"]["failedCheck"] == "ok-check"
    assert out["main-4"]["k3sVersion"] is None
    assert out["main-5"]["generation"] == "invalid"
    invalid = {"sync": "invalid", "health": "invalid"}
    assert out["main-5"]["applications"] == {"root": invalid, "argocd": invalid}
    absent = stack.project_reports({"n": {**OK_REPORT, "applications": None}})
    assert absent["n"]["applications"] == {"root": None, "argocd": None}
    long_value = {"n": {**OK_REPORT, "k3sVersion": "v1.34.13+k3s1" + "1" * 90}}
    assert stack.project_reports(long_value)["n"]["k3sVersion"] == "invalid"
    assert stack.project_reports(["x"]) is None
    assert "secret" not in json.dumps(out)


def test_project_reports_invalidates_values_holding_a_hidden_secret() -> None:
    """A field equal to or containing a secret is invalid, as in the summary."""
    raw = {
        "main-1": {
            **OK_REPORT,
            "result": "failed",
            "failedCheck": "probe-leak7-x",
            "applications": {
                "root": {"sync": "Synced", "health": "Healthy"},
                "argocd": {"sync": "Synced", "health": "OutOfSync"},
            },
        },
        "leak7-node": OK_REPORT,
        "main-2": OK_REPORT,
    }
    secrets = ("", "Synced", "k3s1", "aaaa", "leak7")
    out = stack.project_reports(raw, secrets)
    assert isinstance(out, dict)
    assert list(out) == ["main-1", "main-2"]
    first = out["main-1"]
    assert first["result"] == "failed" and first["generation"] == 1
    assert first["failedCheck"] == "invalid"
    assert first["k3sVersion"] == "invalid"
    assert first["sealingFingerprint"] == "invalid"
    assert first["applications"] == {
        "root": {"sync": "invalid", "health": "Healthy"},
        "argocd": {"sync": "invalid", "health": "OutOfSync"},
    }
    text = json.dumps(out)
    assert all(secret not in text for secret in secrets if secret)
    # An empty secret value never invalidates anything.
    odd = stack.project_reports({"a": {"failedCheck": 0}, "b": {"failedCheck": ""}})
    assert odd["a"]["failedCheck"] == "invalid"
    assert odd["b"]["failedCheck"] is None
    assert stack.project_reports({"n": OK_REPORT}, ("",))["n"]["k3sVersion"] == (
        "v1.34.13+k3s1"
    )


def test_main_project_reports_redacts_the_credential_values(tmp_path: Path) -> None:
    """The CLI passes the run's credential values into the projection."""
    source = _write(tmp_path / "in.json", {"n": OK_REPORT})
    target = tmp_path / "done-reports.json"
    environ = {**FAKE_ENV, "CNTB_OAUTH2_PASS": "Healthy"}
    argv = ["project-reports", "--input", str(source), "--output", str(target)]
    assert stack.main(argv, environ=environ) == 0
    written = json.loads(target.read_text("utf-8"))
    assert written["n"]["applications"]["root"] == {
        "sync": "Synced",
        "health": "invalid",
    }
    assert "Healthy" not in target.read_text("utf-8")
    # Every run credential is scrubbed, not only the Contabo values.
    for name in stack.PREVIEW_SCRUB_ENV:
        argv = ["project-reports", "--input", str(source), "--output", str(target)]
        assert stack.main(argv, environ={**FAKE_ENV, name: "Synced"}) == 0
        assert json.loads(target.read_text("utf-8"))["n"]["applications"]["root"] == {
            "sync": "invalid",
            "health": "Healthy",
        }


def test_main_project_reports_writes_the_projection(tmp_path: Path) -> None:
    """The CLI writes the projection; unreadable input becomes null."""
    source = _write(tmp_path / "in.json", {"n": {**OK_REPORT, "token": "t"}})
    target = tmp_path / "out" / "done-reports.json"
    argv = ["project-reports", "--input", str(source), "--output", str(target)]
    assert stack.main(argv, environ=FAKE_ENV) == 0
    written = json.loads(target.read_text("utf-8"))
    assert set(written["n"]) == ALLOWED_REPORT_KEYS
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    argv = ["project-reports", "--input", str(bad), "--output", str(target)]
    assert stack.main(argv, environ=FAKE_ENV) == 0
    assert target.read_text("utf-8") == "null\n"
    assert "unreadable" in _reports_text(json.loads(target.read_text("utf-8")))


def test_run_checks_reports_zero_trust_findings_in_preview_comments(
    tmp_path: Path,
) -> None:
    """F2: a Zero Trust step the committed config does not declare is a finding."""
    configs = stack.load_stack_configs(_root(tmp_path))
    step = {
        "op": "create",
        "urn": f"urn:pulumi:prod::contabo-clusters::{guard.ZT_ACCESS_POLICY_TYPE}::x",
        "newState": {
            "type": guard.ZT_ACCESS_POLICY_TYPE,
            "protect": True,
            "retainOnDelete": True,
            "inputs": {},
        },
    }
    preview = {"steps": [*GOOD_PREVIEW["steps"], step]}
    results = stack.run_checks(configs, "main", "preview", preview, LIVE)
    zero_trust = next(item for item in results if item.check == "zero-trust")
    assert not zero_trust.ok
