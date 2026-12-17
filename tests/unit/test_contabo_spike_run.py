"""Unit tests for the Contabo spike runner (issue 749); every effect is faked."""

from __future__ import annotations

import email.message
import io
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402
import contabo_spike_run as spike  # noqa: E402

INSTANCE_TYPE = "contabo:index/instance:Instance"
FIREWALL_TYPE = "contabo:index/firewall:Firewall"
INSTANCE_URN = "urn:pulumi:spike-749::contabo-provider-spike::" + INSTANCE_TYPE + "::vm"
ENV = {
    "CNTB_OAUTH2_CLIENT_ID": "client-id-value",
    "CNTB_OAUTH2_CLIENT_SECRET": "client-secret-value",
    "CNTB_OAUTH2_USER": "user@example.invalid",
    "CNTB_OAUTH2_PASS": "pass-value-xyz",
}
PULUMI_YAML = (
    "name: contabo-provider-spike\nruntime: python\npackages:\n  contabo:\n"
    "    source: terraform-provider\n    parameters:\n"
    "      - contabo/contabo\n      - 0.1.44\n"
)
TOKEN = "0123abcd"
OTHER_TOKEN = "fedc9876"
OWN = spike.owner_prefix(TOKEN)
LATER = spike.owner_prefix(OTHER_TOKEN)


# ------------------------------------------------------------------------- fakes


class FakeApi:
    """In-memory Contabo API; records cancellations."""

    def __init__(self, instances: Sequence[dict[str, Any]] = ()) -> None:
        """Store the initial instances keyed by id."""
        self.instances = {str(item["instanceId"]): dict(item) for item in instances}
        self.cancel_calls: list[str] = []
        self.cancel_status: int | list[int] = 200
        self.firewalls: dict[str, dict[str, Any]] = {}
        self.firewall_deletes: list[str] = []
        self.delete_status = 204
        self.images = [
            {"imageId": "img-win", "name": "Windows", "osType": "Windows"},
            {
                "imageId": "img-ubuntu-22",
                "name": "ubuntu-22.04",
                "osType": "Linux",
                "standardImage": True,
            },
            {
                "imageId": "img-ubuntu-24",
                "name": "ubuntu-24.04",
                "osType": "Linux",
                "standardImage": True,
            },
        ]

    def add(self, instance_id: str, name: str, **extra: Any) -> None:
        """Add an instance as if Contabo had provisioned it."""
        self.instances[instance_id] = {
            "instanceId": int(instance_id),
            "displayName": name,
            "productId": "V91",
            "imageId": "img-ubuntu-24",
            "status": "running",
            "ipConfig": {"v4": {"ip": "192.0.2.10"}},
            "rootPassword": 42,
            **extra,
        }

    def list_instances(self) -> list[dict[str, Any]]:
        """Return every instance."""
        return [dict(item) for item in self.instances.values()]

    def get_instance(self, instance_id: str) -> dict[str, Any]:
        """Return one instance or raise like the HTTP client."""
        if instance_id not in self.instances:
            raise spike.ContaboApiError(f"GET instance {instance_id} failed: HTTP 404")
        return dict(self.instances[instance_id])

    def cancel_instance(self, instance_id: str) -> int:
        """Return the next configured status; only a 2xx sets cancelDate."""
        self.cancel_calls.append(instance_id)
        status = (
            self.cancel_status.pop(0)
            if isinstance(self.cancel_status, list)
            else self.cancel_status
        )
        if 200 <= status < 300:
            self.instances[instance_id]["cancelDate"] = "2027-01-16"
        return status

    def list_images(self) -> list[dict[str, Any]]:
        """Return the standard images."""
        return list(self.images)

    def add_firewall(self, firewall_id: str, name: str) -> None:
        """Add a firewall as if Contabo had created it."""
        self.firewalls[firewall_id] = {
            "firewallId": firewall_id,
            "name": name,
            "status": "active",
        }

    def list_firewalls(self) -> list[dict[str, Any]]:
        """Return every firewall."""
        return [dict(item) for item in self.firewalls.values()]

    def delete_firewall(self, firewall_id: str) -> int:
        """Return the configured status; only a 2xx removes the firewall."""
        self.firewall_deletes.append(firewall_id)
        if 200 <= self.delete_status < 300:
            self.firewalls.pop(firewall_id)
        return self.delete_status


Effect = Callable[[list[str]], spike.CommandResult]


class FakeDriver:
    """Pulumi driver fake: scripted previews, up effects and outputs."""

    backend_url = "file:///tmp/spike-state"

    def __init__(self) -> None:
        """Start with empty scripts; tests append what they need."""
        self.calls: list[list[str]] = []
        self.previews: list[spike.CommandResult] = []
        self.ups: list[Effect] = []
        self.outputs: list[str] = []
        self.destroy = spike.CommandResult(0)
        self.stack_init = spike.CommandResult(0)
        self.display_name = ""

    def run(self, args: Sequence[str]) -> spike.CommandResult:
        """Record the call and return the scripted result."""
        argv = list(args)
        self.calls.append(argv)
        command = spike._command_name(argv)
        if command == "stack init":
            return self.stack_init
        if command == "preview":
            for item in argv:
                if item.startswith("spike:displayName="):
                    self.display_name = item.split("=", 1)[1]
            return self.previews.pop(0)
        if command == "up":
            return self.ups.pop(0)(argv)
        if command == "stack output":
            return spike.CommandResult(0, json.dumps({"instanceIds": self.outputs}))
        return self.destroy

    def commands(self) -> list[str]:
        """Return the command names in call order."""
        return [spike._command_name(call) for call in self.calls]


def _step(op: str, type_: str = INSTANCE_TYPE, **extra: Any) -> dict[str, Any]:
    """Return one preview step."""
    return {"op": op, "urn": INSTANCE_URN, "newState": {"type": type_}, **extra}


def _preview(*steps: dict[str, Any], code: int = 0) -> spike.CommandResult:
    """Return a preview command result with the given steps."""
    return spike.CommandResult(code, json.dumps({"steps": list(steps)}))


def _order(
    api: FakeApi,
    driver: FakeDriver,
    instance_id: str,
    name: str | None = None,
    code: int = 0,
) -> Effect:
    """Return an up effect that provisions one instance.

    Without a name the instance gets the display name of the last preview.
    """

    def effect(_argv: list[str]) -> spike.CommandResult:
        """Provision the instance and publish it as a stack output."""
        api.add(instance_id, name or driver.display_name)
        if code == 0:
            driver.outputs = [instance_id]
        return spike.CommandResult(code, "", "error" if code else "")

    return effect


def _result(code: int = 0, stderr: str = "") -> Effect:
    """Return an up effect without provisioning."""
    return lambda _argv: spike.CommandResult(code, "", stderr)


def _run(
    tmp_path: Path,
    scenario: str,
    api: FakeApi | None = None,
    driver: FakeDriver | None = None,
    **extra: Any,
) -> spike.SpikeRun:
    """Build a SpikeRun with fakes and the fixed test run token."""
    extra.setdefault("run_token", TOKEN)
    return spike.SpikeRun(
        api=api or FakeApi(),
        driver=driver or FakeDriver(),
        scenario=scenario,
        product_id="V91",
        evidence_path=tmp_path / "evidence.json",
        plan_dir=tmp_path / "plans",
        **extra,
    )


def _evidence(tmp_path: Path) -> dict[str, Any]:
    """Load the written evidence file."""
    return json.loads((tmp_path / "evidence.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------ scope enforcement


def test_runner_refuses_up_for_product_preview(tmp_path: Path) -> None:
    """FR-4: the product-preview scenario refuses up with no driver call."""
    driver = FakeDriver()
    run = _run(tmp_path, "product-preview", driver=driver)
    with pytest.raises(spike.ScopeViolation, match="preview-only"):
        run.pulumi("product-preview", ["up", "--yes", "--plan", "p.json"])
    with pytest.raises(spike.ScopeViolation, match="preview-only"):
        run.pulumi("instance", ["up", "--yes", "--plan", "p.json"])
    for args in (["destroy", "--yes"], ["stack", "output", "--json"]):
        with pytest.raises(spike.ScopeViolation):
            run.pulumi("product-preview", args)
    assert driver.calls == []


def test_product_preview_phase_is_preview_only_inside_all(tmp_path: Path) -> None:
    """The product-preview phase refuses up even in an ordering scenario."""
    driver = FakeDriver()
    with pytest.raises(spike.ScopeViolation):
        spike.run_pulumi(driver, "all", "product-preview", ["up", "--plan", "x"])
    assert driver.calls == []


@pytest.mark.parametrize(
    "args", [[], ["refresh"], ["import", "x"], ["stack", "rm"], ["state", "delete"]]
)
def test_gate_refuses_unsupported_commands(args: list[str]) -> None:
    """Only the reviewed Pulumi commands are allowed."""
    with pytest.raises(spike.ScopeViolation, match="unsupported"):
        spike.gate_pulumi_command("instance", "instance", args)


def test_gate_requires_saved_plan_for_up() -> None:
    """Every up must replay a saved plan; preview-only allows stack init."""
    with pytest.raises(spike.ScopeViolation, match="saved"):
        spike.gate_pulumi_command("instance", "instance", ["up", "--yes"])
    assert spike.gate_pulumi_command("instance", "x", ["up", "--plan", "p"]) == "up"
    command = spike.gate_pulumi_command("product-preview", "p", ["stack", "init"])
    assert command == "stack init"


def test_cap_exceeded_refuses_order_before_up(tmp_path: Path) -> None:
    """FR-9: four spike servers (cancelled included) block a fifth order."""
    api = FakeApi()
    for index in range(4):
        api.add(str(10 + index), f"spike-749-{index + 1}", cancelDate="2027-01-01")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    assert "up" not in driver.commands()
    evidence = _evidence(tmp_path)
    assert evidence["errors"][0]["type"] == "CapExceeded"
    assert evidence["preRunSpikeServers"] == 4
    assert api.cancel_calls == []


def test_enforce_cap_boundaries() -> None:
    """The cap allows reaching four and ignores plans with no new server."""
    spike.enforce_cap(3, 1)
    spike.enforce_cap(10, 0)
    with pytest.raises(spike.CapExceeded):
        spike.enforce_cap(3, 2)


def test_benchmark_ip_is_never_cancelled(tmp_path: Path) -> None:
    """FR-9: an instance on 212.90.121.155 is hard-refused even if created."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))

    def order_benchmark(_argv: list[str]) -> spike.CommandResult:
        """Provision an instance that reports the benchmark IP."""
        api.add("77", f"{OWN}1", ipConfig={"v4": {"ip": spike.BENCHMARK_IP}})
        driver.outputs = ["77"]
        return spike.CommandResult(0)

    driver.ups.append(order_benchmark)
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    assert api.cancel_calls == []
    messages = [item["message"] for item in _evidence(tmp_path)["errors"]]
    assert any("benchmark" in message for message in messages)


def test_foreign_id_is_never_cancelled(tmp_path: Path) -> None:
    """FR-9: ids not created by this run are refused, even with the prefix."""
    api = FakeApi()
    api.add("5", "spike-749-1")
    run = _run(tmp_path, "instance", api)
    run.snapshot()
    with pytest.raises(spike.ScopeViolation, match="not created"):
        run.cancel("5")
    with pytest.raises(spike.ScopeViolation, match="existed before"):
        run.adopt(["5"])
    with pytest.raises(spike.ScopeViolation, match="malformed"):
        run.adopt(["../5"])
    run.created.add("6")
    api.add("6", "other-server")
    with pytest.raises(spike.ScopeViolation, match="prefix"):
        run.cancel("6")
    assert api.cancel_calls == []


def test_assert_in_scope_and_attach_ids(tmp_path: Path) -> None:
    """Firewall attachment is limited to created, in-scope ids."""
    with pytest.raises(spike.ScopeViolation, match="foreign"):
        spike.validate_attach_ids(["1", "2"], ["1"])
    api = FakeApi()
    api.add("1", "spike-749-1")
    run = _run(tmp_path, "firewall", api)
    run.created = {"1"}
    assert run.attach_ids() == ["1"]
    api.instances["1"]["ipConfig"] = {"v4": {"ip": spike.BENCHMARK_IP}}
    with pytest.raises(spike.ScopeViolation, match="benchmark"):
        run.attach_ids()


def test_listing_diff_adopts_only_this_runs_display_names(tmp_path: Path) -> None:
    """A failed up adopts new ids with this run's names; others are ignored."""
    api = FakeApi()
    api.add("99", "spike-749-1")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))

    def failed_order(_argv: list[str]) -> spike.CommandResult:
        """Provision ours and a foreign server, then fail like a broken up."""
        api.add("31", f"{OWN}2")
        api.add("98", "spike-749-foreign")
        return spike.CommandResult(1, "", "error")

    driver.ups.append(failed_order)
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    assert run.created == {"31"}
    assert api.cancel_calls == ["31"]
    evidence = _evidence(tmp_path)
    assert evidence["phases"] == [{"phase": "instance", "upExitCode": 1}]
    leftovers = [item["instanceId"] for item in evidence["finalActiveSpikeInstances"]]
    assert sorted(leftovers) == ["98", "99"]
    with pytest.raises(spike.ScopeViolation, match="not created"):
        spike.assert_in_scope("99", api.get_instance("99"), run.created)


def _interrupting_order(
    api: FakeApi, tmp_path: Path, observed: dict[str, Any]
) -> Effect:
    """Return an up effect that provisions servers and then dies mid-apply."""

    def effect(_argv: list[str]) -> spike.CommandResult:
        """Snapshot the on-disk evidence, provision, then raise like a timeout."""
        observed.update(_evidence(tmp_path))
        api.add("61", f"{OWN}2")
        api.add("62", f"{OWN}2", ipConfig={"v4": {"ip": spike.BENCHMARK_IP}})
        raise TimeoutError("pulumi up timed out")

    return effect


def test_interrupted_up_is_cancelled_by_planned_name(tmp_path: Path) -> None:
    """F5: up raises after the server exists; cleanup still cancels it.

    The planned name and the pre-run ids are on disk before up starts; the
    pre-existing server and the benchmark node are never cancelled.
    """
    api = FakeApi()
    api.add("5", "spike-749-1")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    observed: dict[str, Any] = {}
    driver.ups.append(_interrupting_order(api, tmp_path, observed))
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    assert observed["plannedDisplayNames"] == [f"{OWN}2"]
    assert observed["preRunInstanceIds"] == ["5"]
    assert observed["runTag"] == TOKEN
    assert api.cancel_calls == ["61"]
    evidence = _evidence(tmp_path)
    messages = [item["message"] for item in evidence["errors"]]
    assert any("benchmark" in message for message in messages)
    assert evidence["errors"][0] == {
        "message": "unexpected error",
        "type": "TimeoutError",
    }


def test_crashed_run_is_cleaned_up_from_evidence_by_planned_name(
    tmp_path: Path,
) -> None:
    """F5: a run killed during up is cleaned up later from its evidence file."""
    api = FakeApi()
    api.add("5", "spike-749-1")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_interrupting_order(api, tmp_path, {}))
    run = _run(tmp_path, "instance", api, driver)
    run.snapshot()
    with pytest.raises(TimeoutError):
        run.phase_instance()
    assert run.created == set()
    # A pre-existing server now carries the planned name; its pre-run id
    # still keeps it out of scope.
    api.instances["5"]["displayName"] = f"{OWN}2"
    path = tmp_path / "evidence.json"
    assert spike.cleanup_from_evidence(api, path) == 1
    assert api.cancel_calls == ["61"]
    evidence = _evidence(tmp_path)
    # L1/N5: the benchmark node (62) is refused before it is recorded.
    assert evidence["created_instance_ids"] == ["61"]
    remaining = [item["instanceId"] for item in evidence["finalActiveSpikeInstances"]]
    assert sorted(remaining) == ["5", "62"]


@pytest.mark.parametrize(
    ("name", "extra", "fragment"),
    [
        ("spike-749-1", {"ipConfig": {"v4": {"ip": spike.BENCHMARK_IP}}}, "benchmark"),
        ("production-db", {}, "prefix"),
        ("spike-749-1", {}, "token"),
        (f"{LATER}1", {}, "token"),
    ],
)
def test_adopt_checks_scope_before_recording(
    tmp_path: Path, name: str, extra: dict[str, Any], fragment: str
) -> None:
    """L1/N5: an out-of-scope id never reaches created_instance_ids on disk."""
    api = FakeApi()
    run = _run(tmp_path, "instance", api)
    run.snapshot()
    api.add("88", name, **extra)
    with pytest.raises(spike.ScopeViolation, match=fragment):
        run.adopt(["88"])
    assert run.created == set()
    assert _evidence(tmp_path)["created_instance_ids"] == []
    api.add("89", f"{OWN}2")
    run.adopt(["89"])
    assert _evidence(tmp_path)["created_instance_ids"] == ["89"]


def test_ordered_product_mismatch_is_cancelled(tmp_path: Path) -> None:
    """F4: a server that reports another product is cancelled and fails the run."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))

    def order_other_product(_argv: list[str]) -> spike.CommandResult:
        """Provision a server whose API product differs from the request."""
        api.add("71", f"{OWN}1", productId="V99")
        driver.outputs = ["71"]
        return spike.CommandResult(0)

    driver.ups.append(order_other_product)
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    assert api.cancel_calls == ["71"]
    error = _evidence(tmp_path)["errors"][0]
    assert error["type"] == "ScopeViolation"
    assert "V91" in error["message"]


def test_firewall_cleanup_deletes_only_this_runs_firewall(tmp_path: Path) -> None:
    """N5: firewalls created by the run are deleted; others are reported."""
    api = FakeApi()
    api.add_firewall("fw-0", "spike-749-fw")
    api.add_firewall("fw-prod", "production")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create", FIREWALL_TYPE, urn="urn:fw")))

    def create_firewall(_argv: list[str]) -> spike.CommandResult:
        """Create this run's firewall and a later run's, like the provider."""
        api.add_firewall("fw-1", f"{OWN}fw")
        api.add_firewall("fw-later", f"{LATER}fw")
        return spike.CommandResult(0)

    driver.ups.append(create_firewall)
    run = _run(tmp_path, "firewall", api, driver)
    assert run.execute() == 0
    assert f"spike:firewallName={OWN}fw" in driver.calls[1]
    assert api.firewall_deletes == ["fw-1"]
    evidence = _evidence(tmp_path)
    assert evidence["phases"][0]["createdFirewallIds"] == ["fw-1"]
    assert evidence["preRunFirewallIds"] == ["fw-0", "fw-prod"]
    assert evidence["firewallDeletions"] == [{"firewallId": "fw-1", "httpStatus": 204}]
    # Pre-existing and later-run spike firewalls are only reported.
    assert [item["firewallId"] for item in evidence["finalSpikeFirewalls"]] == [
        "fw-0",
        "fw-later",
    ]
    assert evidence["finalCreatedFirewallIds"] == []


def test_later_run_firewall_with_same_name_suffix_is_never_adopted(
    tmp_path: Path,
) -> None:
    """A later run's firewall (other token) is neither adopted nor deleted."""
    api = FakeApi()
    api.add_firewall("fw-later", f"{LATER}fw")
    run = _run(tmp_path, "firewall", api)
    run.firewall_names = {f"{OWN}fw", f"{LATER}fw"}
    run.adopt_firewalls()
    assert run.created_firewalls == set()
    run.created_firewalls = {"fw-later"}
    run.delete_created_firewalls()
    assert api.firewall_deletes == []
    assert "token" in _evidence(tmp_path)["errors"][0]["message"]


def test_rejected_firewall_delete_stays_pending_and_fails(tmp_path: Path) -> None:
    """A non-2xx DELETE is retried by a later pass and fails the run."""
    api = FakeApi()
    api.delete_status = 409
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create", FIREWALL_TYPE, urn="urn:fw")))

    def create_firewall(_argv: list[str]) -> spike.CommandResult:
        """Create this run's firewall like the provider would."""
        api.add_firewall("fw-1", f"{OWN}fw")
        return spike.CommandResult(0)

    driver.ups.append(create_firewall)
    run = _run(tmp_path, "firewall", api, driver)
    assert run.execute() == 1
    evidence = _evidence(tmp_path)
    assert evidence["errors"] == []
    assert evidence["firewallDeletions"] == [{"firewallId": "fw-1", "httpStatus": 409}]
    assert evidence["finalCreatedFirewallIds"] == ["fw-1"]
    assert run.created_firewalls - run.deleted_firewalls == {"fw-1"}
    api.delete_status = 204
    run.delete_created_firewalls()
    assert api.firewall_deletes == ["fw-1", "fw-1"]
    assert run.deleted_firewalls == {"fw-1"}


def test_created_firewall_still_listed_fails_cleanup(tmp_path: Path) -> None:
    """A run firewall still listed after a 2xx DELETE fails the cleanup."""
    api = FakeApi()
    api.add_firewall("fw-1", f"{OWN}fw")
    run = _run(tmp_path, "firewall", api)
    run.firewall_names = {f"{OWN}fw"}
    run.created_firewalls = {"fw-1"}
    run.deleted_firewalls = {"fw-1"}
    run.cleanup()
    assert _evidence(tmp_path)["finalCreatedFirewallIds"] == ["fw-1"]
    assert run.cleanup_incomplete()


def test_firewall_deletion_scope_and_already_gone(tmp_path: Path) -> None:
    """Deleted-by-destroy firewalls are noted; foreign names are refused."""
    api = FakeApi()
    api.add_firewall("fw-2", "production")
    run = _run(tmp_path, "firewall", api)
    run.created_firewalls = {"fw-1", "fw-2"}
    run.delete_created_firewalls()
    run.delete_created_firewalls()
    assert api.firewall_deletes == []
    evidence = _evidence(tmp_path)
    assert evidence["firewallDeletions"] == [
        {"alreadyGone": True, "firewallId": "fw-1"}
    ]
    assert "prefix" in evidence["errors"][0]["message"]
    with pytest.raises(spike.ScopeViolation, match="not created"):
        spike.assert_firewall_in_scope("fw-2", api.firewalls["fw-2"], [])


def test_adopt_firewalls_refuses_malformed_ids(tmp_path: Path) -> None:
    """A planned-name firewall with a path-like id is refused, not adopted."""
    api = FakeApi()
    api.add_firewall("../x", f"{OWN}fw")
    run = _run(tmp_path, "firewall", api)
    run.adopt_firewalls()
    run.firewall_names = {f"{OWN}fw"}
    with pytest.raises(spike.ScopeViolation, match="malformed firewall"):
        run.adopt_firewalls()
    assert run.created_firewalls == set()


def test_cloud_init_payload_and_plugin_versions() -> None:
    """Only the comparison is reported; plugin listings keep three fields."""
    expected = spike.REINSTALL_USER_DATA
    assert spike.cloud_init_payload_matches({"userData": expected}, expected) is True
    assert spike.cloud_init_payload_matches({"userData": "x"}, expected) is False
    assert spike.cloud_init_payload_matches({}, expected) is None
    listing = [
        {"name": "terraform-provider", "kind": "resource", "version": "0.11.0"},
        {"name": "contabo"},
        "junk",
    ]
    assert spike.plugin_versions(listing) == [
        {"kind": "resource", "name": "terraform-provider", "version": "0.11.0"},
        {"kind": "", "name": "contabo", "version": ""},
    ]
    with pytest.raises(spike.SpikeError, match="JSON list"):
        spike.plugin_versions({})


# -------------------------------------------------------------------- scenarios


def test_instance_scenario_orders_one_server_and_cancels_it(tmp_path: Path) -> None:
    """Happy path: preview, cap check, saved-plan up, destroy, API cancel."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create"), {"op": "same"}))
    driver.ups.append(_order(api, driver, "101"))
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 0
    assert driver.commands() == [
        "stack init",
        "preview",
        "up",
        "stack output",
        "destroy",
    ]
    preview_call = driver.calls[1]
    assert "spike:productId=V91" in preview_call
    assert f"spike:displayName={OWN}1" in preview_call
    plan = preview_call[preview_call.index("--save-plan") + 1]
    assert driver.calls[2][:4] == ["up", "--yes", "--plan", plan]
    assert api.cancel_calls == ["101"]
    evidence = _evidence(tmp_path)
    assert evidence["created_instance_ids"] == ["101"]
    assert evidence["cancellations"] == [{"httpStatus": 200, "instanceId": "101"}]
    assert evidence["finalActiveSpikeInstances"] == []
    assert evidence["cleanupDestroyExitCode"] == 0


def test_instance_preview_must_plan_exactly_one_server(tmp_path: Path) -> None:
    """A preview that plans zero or two servers is refused before up."""
    driver = FakeDriver()
    second = dict(_step("create"), urn="urn:two")
    driver.previews.append(_preview(_step("create"), second))
    run = _run(tmp_path, "instance", driver=driver)
    assert run.execute() == 1
    assert "up" not in driver.commands()


def test_firewall_scenario_records_guard_and_panic(tmp_path: Path) -> None:
    """The empty-CIDR firewall is previewed, guarded and applied once."""
    rules = {"rules": {"inbounds": [{"srcCidr": {"ipv4s": []}}]}}
    firewall_step = {
        "op": "create",
        "urn": "urn:fw",
        "newState": {"type": FIREWALL_TYPE, "inputs": rules},
    }
    driver = FakeDriver()
    driver.previews.append(_preview(firewall_step))
    driver.ups.append(_result(1, "panic: runtime error"))
    api = FakeApi()
    run = _run(tmp_path, "firewall", api, driver)
    assert run.execute() == 0
    phase = _evidence(tmp_path)["phases"][0]
    assert phase["guardFindings"] == 1
    assert phase["upPanicSeen"] is True
    assert phase["upExitCode"] == 1
    assert "spike:attachInstanceIds=[]" in driver.calls[1]


def test_firewall_preview_panic_skips_up(tmp_path: Path) -> None:
    """A preview that panics is recorded and no up is attempted."""
    driver = FakeDriver()
    driver.previews.append(spike.CommandResult(1, "not json", "panic: nil map"))
    run = _run(tmp_path, "firewall", driver=driver)
    assert run.execute() == 0
    phase = _evidence(tmp_path)["phases"][0]
    assert phase == {
        "phase": "firewall",
        "previewExitCode": 1,
        "previewPanicSeen": True,
    }
    assert "up" not in driver.commands()


def test_firewall_failed_preview_with_json_skips_up(tmp_path: Path) -> None:
    """A failed preview without a panic marker skips up and is inconclusive."""
    driver = FakeDriver()
    driver.previews.append(_preview(code=1))
    run = _run(tmp_path, "firewall", driver=driver)
    assert run.execute() == 1
    evidence = _evidence(tmp_path)
    assert evidence["phases"][0]["guardFindings"] == 0
    assert evidence["phases"][0]["previewExitCode"] == 1
    assert evidence["errors"] == [
        {
            "class": "inconclusive",
            "message": "firewall preview exited 1 without a panic marker",
            "type": "InconclusiveProbe",
        }
    ]
    assert "up" not in driver.commands()


def test_reinstall_up_failing_before_any_change_is_inconclusive(
    tmp_path: Path,
) -> None:
    """A failed reinstall up that left the server unchanged fails the run."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.extend([_preview(_step("create"))])
    driver.previews.extend([_preview(_step("same")) for _ in range(4)])
    driver.ups.extend(
        [_order(api, driver, "601"), _result(0), _result(1, "boom")]
        + [_result(0), _result(0)]
    )
    run = _run(tmp_path, "reinstall", api, driver)
    assert run.execute() == 1
    evidence = _evidence(tmp_path)
    reinstalls = [item for item in evidence["phases"] if item["phase"] == "reinstall"]
    assert [item["upExitCode"] for item in reinstalls] == [0, 1, 0, 0]
    assert reinstalls[1]["serverChanged"] is False
    assert evidence["errors"] == [
        {
            "class": "inconclusive",
            "message": "reinstall up for userData exited 1 before changing the server",
            "type": "InconclusiveProbe",
        }
    ]
    assert api.cancel_calls == ["601"]


@pytest.mark.parametrize(
    ("destroy", "inconclusive"),
    [
        (spike.CommandResult(0), False),
        (spike.CommandResult(1, "", "HTTP 422"), False),
        (spike.CommandResult(1, "", "connection reset"), True),
    ],
)
def test_destroy_without_422_evidence_is_inconclusive(
    tmp_path: Path, destroy: spike.CommandResult, inconclusive: bool
) -> None:
    """Destroy must succeed or show HTTP 422; anything else fails the run."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "701"))
    driver.destroy = destroy
    run = _run(tmp_path, "destroy", api, driver)
    assert run.execute() == int(inconclusive)
    errors = _evidence(tmp_path)["errors"]
    assert [item.get("class") for item in errors] == (
        ["inconclusive"] if inconclusive else []
    )
    assert api.cancel_calls == ["701"]


@pytest.mark.parametrize("rejected", [422, 503])
def test_rejected_cancel_is_retried_by_the_cleanup_pass(
    tmp_path: Path, rejected: int
) -> None:
    """A non-2xx cancel leaves the server active; cleanup retries it."""
    api = FakeApi()
    api.cancel_status = [rejected, 200]
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "801"))
    run = _run(tmp_path, "destroy", api, driver)

    observed: list[str | None] = []
    original = run.cleanup

    def observe_then_cleanup() -> None:
        """Record the server state left by the destroy phase, then clean up."""
        observed.append(api.instances["801"].get("cancelDate"))
        original()

    run.cleanup = observe_then_cleanup  # type: ignore[method-assign]
    assert run.execute() == 0
    assert observed == [None]
    assert api.cancel_calls == ["801", "801"]
    assert _evidence(tmp_path)["cancellations"] == [
        {"httpStatus": rejected, "instanceId": "801"},
        {"httpStatus": 200, "instanceId": "801"},
    ]


def test_rejected_cancel_counts_when_a_read_shows_cancel_date(
    tmp_path: Path,
) -> None:
    """A non-2xx cancel whose read-back shows cancelDate is not retried."""
    api = FakeApi()
    api.add("9", f"{OWN}1")
    original = api.cancel_instance

    def cancel_then_reject(instance_id: str) -> int:
        """Cancel the server but answer like a timed-out gateway."""
        original(instance_id)
        return 504

    api.cancel_instance = cancel_then_reject  # type: ignore[method-assign]
    run = _run(tmp_path, "instance", api)
    run.created = {"9"}
    run.cancel_created()
    run.cancel_created()
    assert api.cancel_calls == ["9"]
    assert run.cancelled == {"9"}


def test_observation_hold_prints_ids_then_cleans_up(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hold prints instance ids only and cleanup cancels afterwards."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.previews.extend([_preview(_step("same")) for _ in range(4)])
    driver.ups.append(_order(api, driver, "901"))
    driver.ups.extend([_result(0) for _ in range(4)])
    events: list[str] = []

    def fake_sleep(seconds: float) -> None:
        """Record the hold instead of sleeping."""
        events.append(f"sleep {seconds}")
        assert api.cancel_calls == []

    run = _run(tmp_path, "reinstall", api, driver, hold_seconds=900, sleep=fake_sleep)
    assert run.execute() == 0
    assert events == ["sleep 900"]
    assert api.cancel_calls == ["901"]
    out = capsys.readouterr().out
    assert out == "observation hold: instance ids 901; cleanup starts in 900 s\n"
    phases = {item["phase"]: item for item in _evidence(tmp_path)["phases"]}
    assert phases["observation-hold"] == {
        "instanceIds": ["901"],
        "phase": "observation-hold",
        "seconds": 900,
    }


def test_observation_hold_interrupt_still_cleans_up(tmp_path: Path) -> None:
    """A hold cut short by an interrupt still runs cleanup."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.previews.extend([_preview(_step("same")) for _ in range(4)])
    driver.ups.append(_order(api, driver, "902"))
    driver.ups.extend([_result(0) for _ in range(4)])

    def interrupted(_seconds: float) -> None:
        """Stop the hold like a cancelled workflow."""
        raise KeyboardInterrupt

    run = _run(tmp_path, "reinstall", api, driver, hold_seconds=5, sleep=interrupted)
    with pytest.raises(KeyboardInterrupt):
        run.execute()
    assert api.cancel_calls == ["902"]


@pytest.mark.parametrize(
    ("scenario", "seconds", "fragment"),
    [
        ("instance", 60, "only to reinstall runs"),
        ("reinstall", 1801, "0..1800"),
        ("all", -1, "0..1800"),
    ],
)
def test_observation_hold_is_bounded(
    tmp_path: Path, scenario: str, seconds: int, fragment: str
) -> None:
    """The hold is 0..1800 s and applies only to scenarios with reinstall."""
    with pytest.raises(spike.SpikeError, match=fragment):
        _run(tmp_path, scenario, hold_seconds=seconds)
    assert _run(tmp_path, "all", hold_seconds=1800).hold_seconds == 1800


def test_product_preview_scenario_only_previews(tmp_path: Path) -> None:
    """Standalone product-preview runs stack init and preview, nothing else."""
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    run = _run(tmp_path, "product-preview", driver=driver, upgrade_product_id="V92")
    assert run.execute() == 0
    assert driver.commands() == ["stack init", "preview"]
    assert "--save-plan" not in driver.calls[1]
    assert "spike:upgradeProductId=V92" in driver.calls[1]
    phase = _evidence(tmp_path)["phases"][0]
    assert phase["mode"] == "preview-only"
    assert phase["comparisons"] == []


def test_product_preview_needs_upgrade_product(tmp_path: Path) -> None:
    """Without the VPS 12 id the phase refuses before any Pulumi call."""
    driver = FakeDriver()
    run = _run(tmp_path, "product-preview", driver=driver)
    assert run.execute() == 1
    assert driver.calls == []


def _reinstall_in_place(api: FakeApi, instance_id: str) -> Effect:
    """Return an up effect that reinstalls the server under the same id."""

    def effect(_argv: list[str]) -> spike.CommandResult:
        """Move the server to the installing status like a reinstall."""
        api.instances[instance_id]["status"] = "installing"
        return spike.CommandResult(0)

    return effect


def test_all_scenario_covers_every_problem(tmp_path: Path) -> None:
    """One server, product preview, four reinstalls, destroy 422, cancel."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.extend(
        [
            _preview(_step("create")),
            _preview(_step("same")),
            _preview(_step("same")),
            _preview(_step("update", diffReasons=["userData"])),
            _preview(_step("same")),
            _preview(
                _step("replace", replaceReasons=["imageId"]),
                _step("create-replacement"),
            ),
        ]
    )
    driver.ups.extend(
        [
            _order(api, driver, "201"),
            _result(0),
            _reinstall_in_place(api, "201"),
            _result(0),
            _order(api, driver, "202"),
        ]
    )
    driver.destroy = spike.CommandResult(1, "", "HTTP 422 Unprocessable Entity")
    api.cancel_status = 204
    run = _run(tmp_path, "all", api, driver, upgrade_product_id="V92")
    assert run.execute() == 0
    evidence = _evidence(tmp_path)
    phases = {item["phase"]: item for item in evidence["phases"]}
    comparison = phases["product-preview"]["comparisons"][0]
    assert comparison == {
        "apiProductId": "V91",
        "guardFires": True,
        "instanceId": "201",
    }
    reinstalls = [item for item in evidence["phases"] if item["phase"] == "reinstall"]
    assert [(item["field"], item["ignoreChanges"]) for item in reinstalls] == [
        ("userData", True),
        ("userData", False),
        ("imageId", True),
        ("imageId", False),
    ]
    assert [item["planOps"] for item in reinstalls] == [
        ["same"],
        ["update"],
        ["same"],
        ["replace", "create-replacement"],
    ]
    assert [item["instanceIdKept"] for item in reinstalls] == [True, True, True, False]
    assert [item["serverChanged"] for item in reinstalls] == [False, True, False, True]
    assert reinstalls[1]["instances"][0]["status"] == "installing"
    assert reinstalls[3]["preview"][0]["changed"] == ["imageId"]
    assert phases["destroy"]["http422Seen"] is True
    assert sorted(api.cancel_calls) == ["201", "202"]
    assert phases["cancel-reversal"]["uncancelEndpoint"] is None
    assert phases["cancel-reversal"]["uncancelEndpointSource"] == "documented"
    assert "not observed" in phases["cancel-reversal"]["note"]
    assert all(item["cancelDate"] for item in phases["cancel-reversal"]["instances"])
    assert reinstalls[0]["cloudInit"] == "not-observable-via-api"
    assert reinstalls[3]["cloudInitPayloadMatches"] == [
        {"imageId": "img-ubuntu-24", "instanceId": "202", "matches": None}
    ]
    previews = [call for call in driver.calls if "spike:scenario=reinstall" in call]
    user_data = f"spike:userData={spike.REINSTALL_USER_DATA}"
    # userData attempts keep the current image; imageId attempts keep the
    # userData that the unguarded userData attempt applied.
    for call in previews[:2]:
        assert user_data in call
        assert "spike:imageId=img-ubuntu-24" in call
    for call in previews[2:]:
        assert user_data in call
        assert "spike:imageId=img-ubuntu-22" in call
    assert ["spike:ignoreChanges=true" in call for call in previews] == [
        True,
        False,
        True,
        False,
    ]
    assert evidence["finalActiveSpikeInstances"] == []
    assert "observation-hold" not in phases
    assert "user_data" not in json.dumps(evidence).lower()


def test_reinstall_attempts_isolate_each_field(tmp_path: Path) -> None:
    """A failed userData apply keeps the image-only attempt free of userData."""
    api = FakeApi()
    api.add("9", f"{OWN}1", imageId=None)
    driver = FakeDriver()
    driver.previews.extend([_preview(_step("same")) for _ in range(4)])
    driver.outputs = ["9"]

    def fail_after_change(_argv: list[str]) -> spike.CommandResult:
        """Fail up after the server already moved to installing."""
        api.instances["9"]["status"] = "installing"
        return spike.CommandResult(1, "", "error")

    driver.ups.extend([_result(0), fail_after_change, _result(0), _result(0)])
    run = _run(tmp_path, "reinstall", api, driver)
    run.created = {"9"}
    run.instance_config = {"displayName": f"{OWN}1", "productId": "V91"}
    run.phase_reinstall()
    previews = [call for call in driver.calls if spike._command_name(call) == "preview"]
    image_only = previews[2]
    assert not any(item.startswith("spike:userData=") for item in image_only)
    assert "spike:imageId=img-ubuntu-22" in image_only
    assert not any(item.startswith("spike:imageId=") for item in previews[0])
    # The failed up changed the server, so the attempt is conclusive.
    assert _evidence(tmp_path)["errors"] == []


def test_replacing_reinstall_verifies_the_new_product(tmp_path: Path) -> None:
    """N7: a replacement reporting another product is cancelled and fails."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.extend(
        [
            _preview(_step("create")),
            _preview(_step("same")),
            _preview(_step("replace"), _step("create-replacement")),
        ]
    )

    def replace_with_other_product(_argv: list[str]) -> spike.CommandResult:
        """Replace the server with one that reports another product."""
        api.add("302", f"{OWN}1", productId="V99")
        driver.outputs = ["302"]
        return spike.CommandResult(0)

    driver.ups.extend(
        [
            _order(api, driver, "301"),
            _result(0),
            replace_with_other_product,
        ]
    )
    run = _run(tmp_path, "reinstall", api, driver)
    assert run.execute() == 1
    assert api.cancel_calls == ["302", "301"]
    evidence = _evidence(tmp_path)
    reinstalls = [item for item in evidence["phases"] if item["phase"] == "reinstall"]
    assert [item["instanceIdKept"] for item in reinstalls] == [True, False]
    error = evidence["errors"][0]
    assert error["type"] == "ScopeViolation"
    assert "302" in error["message"]
    assert "V91" in error["message"]


def test_execute_fails_when_a_cancel_is_rejected(tmp_path: Path) -> None:
    """L4: a non-2xx cancel makes the run fail even with no recorded error."""
    api = FakeApi()
    api.cancel_status = 422
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "501"))
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    evidence = _evidence(tmp_path)
    assert evidence["errors"] == []
    assert evidence["cancellations"] == [{"httpStatus": 422, "instanceId": "501"}]


def test_execute_fails_while_spike_instances_stay_active(tmp_path: Path) -> None:
    """N4: an active spike server left after cleanup makes the run fail."""
    api = FakeApi()
    api.add("99", "spike-749-1")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "502"))
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 1
    evidence = _evidence(tmp_path)
    assert evidence["errors"] == []
    assert api.cancel_calls == ["502"]
    assert [i["instanceId"] for i in evidence["finalActiveSpikeInstances"]] == ["99"]


def _failing_firewall_listing() -> list[dict[str, Any]]:
    """Fail GET /v1/firewalls like an API outage."""
    raise spike.ContaboApiError("GET /v1/firewalls page 1 failed: HTTP 503")


def test_firewall_listing_failure_does_not_fail_instance_cleanup(
    tmp_path: Path,
) -> None:
    """N1: an instance-only run with a clean cleanup still exits 0."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "503"))
    api.list_firewalls = _failing_firewall_listing  # type: ignore[method-assign]
    run = _run(tmp_path, "instance", api, driver)
    assert run.execute() == 0
    evidence = _evidence(tmp_path)
    assert evidence["errors"] == []
    assert evidence["finalActiveSpikeInstances"] == []
    assert "finalSpikeFirewalls" not in evidence
    assert evidence["finalFirewallListingError"] == {
        "message": "GET /v1/firewalls page 1 failed: HTTP 503",
        "type": "ContaboApiError",
    }


def test_firewall_listing_failure_fails_a_firewall_run(tmp_path: Path) -> None:
    """A run that may have created a firewall still fails on a listing error."""
    api = FakeApi()
    run = _run(tmp_path, "instance", api)
    run.firewall_names = {run.firewall_name}
    run.pre_run_firewall_ids = set()
    api.list_firewalls = _failing_firewall_listing  # type: ignore[method-assign]
    run.cleanup()
    evidence = _evidence(tmp_path)
    assert "finalFirewallListingError" not in evidence
    assert [item["type"] for item in evidence["errors"]] == ["ContaboApiError"] * 2


def test_reinstall_cap_is_checked_before_replacement(tmp_path: Path) -> None:
    """A replacement that would exceed the cap is refused before up."""
    api = FakeApi()
    for index in range(3):
        api.add(str(index + 1), f"spike-749-{index + 1}", cancelDate="2027-01-01")
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.previews.append(_preview(_step("replace"), _step("create-replacement")))
    driver.ups.append(_order(api, driver, "301"))
    run = _run(tmp_path, "reinstall", api, driver)
    assert run.execute() == 1
    assert driver.commands().count("up") == 1
    assert _evidence(tmp_path)["errors"][0]["type"] == "CapExceeded"
    assert api.cancel_calls == ["301"]


@pytest.mark.parametrize("phase", ["reinstall", "destroy", "cancel-reversal"])
def test_phases_need_a_created_instance(tmp_path: Path, phase: str) -> None:
    """Phases that act on a server refuse when this run created none."""
    with pytest.raises(spike.ScopeViolation, match="needs an instance"):
        _run(tmp_path, "all").run_phase(phase)


# ------------------------------------------------------------- runner internals


def test_spike_run_rejects_unknown_scenario_and_remote_backend(tmp_path: Path) -> None:
    """Scenarios are fixed and scratch state must use a local file backend."""
    with pytest.raises(spike.SpikeError, match="unknown scenario"):
        _run(tmp_path, "upgrade")
    remote = FakeDriver()
    remote.backend_url = "s3://bucket"
    with pytest.raises(spike.ScopeViolation, match="local file backend"):
        _run(tmp_path, "instance", driver=remote)


def test_apply_needs_the_same_phase_plan(tmp_path: Path) -> None:
    """up replays only a plan saved by the same phase's successful preview."""
    driver = FakeDriver()
    run = _run(tmp_path, "all", driver=driver)
    with pytest.raises(spike.ScopeViolation, match="no saved plan"):
        run.apply("instance", {})
    driver.previews.append(_preview())
    run.preview("reinstall", {})
    with pytest.raises(spike.ScopeViolation, match="no saved plan"):
        run.apply("instance", {})
    assert run.pending_plan is None


def test_preview_and_stack_failures(tmp_path: Path) -> None:
    """Failed previews and stack init raise PulumiCommandError."""
    driver = FakeDriver()
    run = _run(tmp_path, "instance", driver=driver)
    driver.previews.append(spike.CommandResult(0, "[]"))
    with pytest.raises(spike.PulumiCommandError):
        run.preview("instance", {})
    driver.stack_init = spike.CommandResult(1)
    with pytest.raises(spike.PulumiCommandError):
        run.ensure_stack("instance")
    run.stack_ready = True
    run.ensure_stack("instance")
    assert driver.commands() == ["preview", "stack init"]


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [("", []), ('{"other": 1}', []), ('{"instanceIds": [1, "2"]}', ["1", "2"])],
)
def test_output_instance_ids(stdout: str, expected: list[str], tmp_path: Path) -> None:
    """Missing or absent outputs yield no ids; values are stringified."""
    driver = FakeDriver()
    driver.run = lambda args: spike.CommandResult(0, stdout)  # type: ignore[method-assign]
    assert (
        _run(tmp_path, "instance", driver=driver).output_instance_ids("x") == expected
    )


def test_output_instance_ids_raises_on_failed_command(tmp_path: Path) -> None:
    """A nonzero ``pulumi stack output`` raises instead of reading as empty."""
    driver = FakeDriver()
    driver.run = lambda args: spike.CommandResult(255, "", "no stack")  # type: ignore[method-assign]
    run = _run(tmp_path, "instance", driver=driver)
    with pytest.raises(spike.PulumiCommandError, match="exit 255"):
        run.output_instance_ids("x")


@pytest.mark.parametrize("stdout", ["nope", "[1]"])
def test_output_instance_ids_rejects_non_objects(stdout: str, tmp_path: Path) -> None:
    """Non-JSON and non-object outputs raise."""
    driver = FakeDriver()
    driver.run = lambda args: spike.CommandResult(0, stdout)  # type: ignore[method-assign]
    with pytest.raises(spike.PulumiCommandError):
        _run(tmp_path, "instance", driver=driver).output_instance_ids("x")


def test_cancel_records_already_cancelled(tmp_path: Path) -> None:
    """An instance cancelled by the provider is not cancelled again."""
    api = FakeApi()
    api.add("8", f"{OWN}1", cancelDate="2027-01-01")
    run = _run(tmp_path, "instance", api)
    run.created = {"8"}
    run.cancel_created()
    run.cancel_created()
    assert api.cancel_calls == []
    assert _evidence(tmp_path)["cancellations"] == [
        {"alreadyCancelled": True, "instanceId": "8"}
    ]


def test_cleanup_continues_after_unexpected_errors(tmp_path: Path) -> None:
    """Destroy, cancel and listing failures are recorded; cancel still runs."""
    api = FakeApi()
    api.add("9", f"{OWN}1")
    driver = FakeDriver()

    def broken(_args: Sequence[str]) -> spike.CommandResult:
        """Fail every Pulumi call with an unexpected OS error."""
        raise OSError("disk full")

    driver.run = broken  # type: ignore[method-assign]
    run = _run(tmp_path, "instance", api, driver)
    run.stack_ready = True
    run.created = {"9", "404"}

    def broken_listing() -> list[dict[str, Any]]:
        """Fail the final listing like an API outage."""
        raise spike.ContaboApiError("listing failed: HTTP 500")

    api.list_instances = broken_listing  # type: ignore[method-assign]
    run.cleanup()
    assert api.cancel_calls == ["9"]
    errors = _evidence(tmp_path)["errors"]
    assert errors[0] == {"message": "unexpected error", "type": "OSError"}
    assert errors[1]["type"] == "ContaboApiError"
    assert errors[2]["message"] == "listing failed: HTTP 500"


def _failing_writer(
    run_ref: list[spike.SpikeRun], fail: Callable[[spike.SpikeRun], bool]
) -> Callable[..., None]:
    """Return an evidence writer that raises OSError when ``fail`` holds."""
    real = spike.write_evidence

    def writer(path: Path, evidence: Any, secret_values: Any = ()) -> None:
        """Fail like a full disk, otherwise write normally."""
        if fail(run_ref[0]):
            raise OSError("No space left on device")
        real(path, evidence, secret_values)

    return writer


def test_cleanup_evidence_writes_are_best_effort(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Cleanup continues when the evidence cannot be written; the run fails."""
    api = FakeApi()
    api.add("21", f"{OWN}1")
    api.add("22", f"{OWN}2")
    run = _run(tmp_path, "instance", api)
    run.created = {"21", "22", "404"}
    runs = [run]
    monkeypatch.setattr(
        spike, "write_evidence", _failing_writer(runs, lambda item: item.cleaning)
    )
    run.cleanup()
    assert api.cancel_calls == ["21", "22"]
    assert run.evidence_unsaved
    assert run.cleanup_incomplete()
    assert [item["type"] for item in run.evidence["errors"]] == ["ContaboApiError"]
    assert "evidence write failed (OSError)" in capsys.readouterr().err
    assert not (tmp_path / "evidence.json").exists()


def test_cleanup_final_write_recovers_unsaved_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later successful write stores the errors kept in memory."""
    api = FakeApi()
    api.add("21", f"{OWN}1")
    run = _run(tmp_path, "instance", api)
    run.created = {"21"}
    failures = [True]

    def fail_once(_run: spike.SpikeRun) -> bool:
        """Fail the first write only."""
        return bool(failures) and failures.pop()

    monkeypatch.setattr(spike, "write_evidence", _failing_writer([run], fail_once))
    run.cleanup()
    assert not run.evidence_unsaved
    assert not run.cleanup_incomplete()
    assert _evidence(tmp_path)["cancellations"] == [
        {"httpStatus": 200, "instanceId": "21"}
    ]


def test_execute_exits_nonzero_when_cleanup_cannot_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """execute returns 1 when only the cleanup evidence writes failed."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "23"))
    run = _run(tmp_path, "instance", api, driver)
    monkeypatch.setattr(
        spike, "write_evidence", _failing_writer([run], lambda item: item.cleaning)
    )
    assert run.execute() == 1
    assert api.cancel_calls == ["23"]
    assert run.evidence["errors"] == []


def test_pre_apply_evidence_write_stays_mandatory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the planned names on disk no up runs; cleanup still runs."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    run = _run(tmp_path, "instance", api, driver)

    def planned_and_not_cleaning(item: spike.SpikeRun) -> bool:
        """Fail every pre-cleanup write that carries planned names."""
        return bool(item.display_names) and not item.cleaning

    monkeypatch.setattr(
        spike, "write_evidence", _failing_writer([run], planned_and_not_cleaning)
    )
    with pytest.raises(OSError, match="No space"):
        run.execute()
    assert "up" not in driver.commands()
    assert run.cleaning


def test_execute_records_unexpected_errors_without_message(tmp_path: Path) -> None:
    """Non-runner exceptions are recorded by type only, then cleaned up."""
    api = FakeApi()

    def broken_listing() -> list[dict[str, Any]]:
        """Raise an unexpected error whose text carries a secret."""
        raise KeyError("CNTB_OAUTH2_PASS=pass-value-xyz")

    api.list_instances = broken_listing  # type: ignore[method-assign]
    run = _run(tmp_path, "firewall", api)
    assert run.execute() == 1
    text = (tmp_path / "evidence.json").read_text(encoding="utf-8")
    assert "pass-value-xyz" not in text
    assert _evidence(tmp_path)["errors"][0] == {
        "message": "unexpected error",
        "type": "KeyError",
    }


def test_error_entry_keeps_guard_messages() -> None:
    """Guard input errors are safe to record with their message."""
    entry = spike._error_entry(guard.GuardInputError("bad steps"))
    assert entry == {"message": "bad steps", "type": "GuardInputError"}


def test_preview_operations_and_create_counting() -> None:
    """Junk steps are skipped and replacements count once per URN."""
    assert spike.preview_operations({"steps": "x"}) == []
    document = {
        "steps": [
            "junk",
            _step("replace"),
            _step("create-replacement"),
            {"op": "create", "newState": {"type": INSTANCE_TYPE}},
            {"op": "create", "newState": {"type": INSTANCE_TYPE}},
            _step("create", FIREWALL_TYPE, urn="urn:fw"),
            _step("update", urn="urn:upd"),
        ]
    }
    assert spike.count_instance_creates(document) == 3


def test_pick_alternative_image() -> None:
    """Only a different standard Linux Ubuntu image is picked."""
    images = FakeApi().images
    assert spike.pick_alternative_image(images, "img-ubuntu-24") == "img-ubuntu-22"
    with pytest.raises(spike.SpikeError, match="no alternative"):
        spike.pick_alternative_image(images[:1] + [{"imageId": 5}], "x")


def test_instance_helpers() -> None:
    """Spike filters, summaries and IP extraction handle malformed records."""
    records = [
        {"instanceId": 1, "displayName": "spike-749-1"},
        {"instanceId": 2, "displayName": "spike-749-2", "cancelDate": "2027-01-01"},
        {"instanceId": 3, "displayName": None},
        {"instanceId": 4, "displayName": "prod"},
    ]
    assert len(spike.spike_instances(records)) == 2
    assert [i["instanceId"] for i in spike.active_spike_instances(records)] == [1]
    assert spike._ipv4({"ipConfig": "x"}) is None
    assert spike._ipv4({"ipConfig": {"v4": {"ip": 5}}}) is None
    summary = spike.instance_summary({"instanceId": 1, "cancelDate": ""})
    assert summary["cancelDate"] is None
    assert spike.list_spike_instances(FakeApi()) == []


# -------------------------------------------------------------------- redaction


def test_evidence_writer_drops_credentials_and_secrets(tmp_path: Path) -> None:
    """FR-11: credential, user_data, root_password, ssh key and secret fields."""
    evidence = {
        "instances": [
            {
                "instanceId": "1",
                "productId": "V91",
                "status": "running",
                "user_data": "#cloud-config",
                "userData": "#cloud-config",
                "root_password": "pw",
                "rootPassword": 5,
                "ssh_keys": [1],
                "sshKeys": [2],
                "client_secret": "s",
                "CNTB_OAUTH2_CLIENT_ID": "x",
                "credentials": {"a": 1},
                "accessToken": "t",
                "Authorization": "Bearer t",
                "note": "contains client-secret-value inside",
            }
        ],
        "tuple": ("a", "b"),
        "httpStatus": 422,
    }
    path = tmp_path / "out" / "evidence.json"
    spike.write_evidence(path, evidence, ["client-secret-value", ""])
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["instances"] == [
        {
            "instanceId": "1",
            "note": "[redacted]",
            "productId": "V91",
            "status": "running",
        }
    ]
    assert written["tuple"] == ["a", "b"]
    assert written["httpStatus"] == 422


# ------------------------------------------------------------------ HTTP client


class FakeResponse:
    """Context-manager response with a status and a body."""

    def __init__(self, status: int, body: object) -> None:
        """Store the status and encode the body."""
        self.status = status
        if isinstance(body, bytes):
            self._raw = body
        else:
            self._raw = b"" if body is None else json.dumps(body).encode()

    def __enter__(self) -> FakeResponse:
        """Return self."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Nothing to close."""

    def read(self) -> bytes:
        """Return the raw body."""
        return self._raw


class FakeOpener:
    """Route requests to scripted responses; record what was sent."""

    def __init__(self, routes: dict[str, list[tuple[int, object]]]) -> None:
        """Map ``METHOD path-prefix`` to response queues."""
        self.routes = routes
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Any:
        """Return or raise the next scripted response for the request."""
        assert timeout == 30.0
        self.requests.append(request)
        url = request.full_url
        key = next(k for k in self.routes if url.startswith(k.split(" ", 1)[1]))
        assert request.get_method() == key.split(" ", 1)[0]
        status, body = self.routes[key].pop(0)
        if status >= 400:
            raise urllib.error.HTTPError(
                url, status, "err", email.message.Message(), io.BytesIO(b"")
            )
        return FakeResponse(status, body)


TOKEN_OK = (200, {"access_token": "tok-1"})


def _api(routes: dict[str, list[tuple[int, object]]]) -> tuple[Any, FakeOpener]:
    """Return an HTTP client wired to a fake opener."""
    opener = FakeOpener({f"POST {spike.AUTH_URL}": [TOKEN_OK, TOKEN_OK], **routes})
    credentials = spike.credentials_from_env(ENV)
    return spike.HttpContaboApi(credentials, opener=opener), opener


def _page(data: list[Any], total: int) -> tuple[int, object]:
    """Return one paginated response."""
    return 200, {"data": data, "_pagination": {"totalPages": total}}


def test_http_client_follows_every_page_and_sends_auth(tmp_path: Path) -> None:
    """Listing follows totalPages; requests carry bearer and request id."""
    base = f"{spike.API_BASE}/v1/compute/instances"
    api, opener = _api(
        {
            f"GET {base}": [
                _page([{"instanceId": 1}, "junk"], 2),
                _page([{"instanceId": 2}], 2),
            ]
        }
    )
    assert [item["instanceId"] for item in api.list_instances()] == [1, 2]
    token_request = opener.requests[0]
    form = token_request.data
    assert isinstance(form, bytes)
    assert b"grant_type=password" in form
    listing = opener.requests[2]
    assert listing.get_header("Authorization") == "Bearer tok-1"
    assert listing.get_header("X-request-id")
    assert "page=2" in listing.full_url
    assert len(opener.requests) == 3


def test_http_client_images_instance_and_cancel() -> None:
    """Images, single instance and cancel use the documented endpoints."""
    base = f"{spike.API_BASE}/v1/compute"
    api, opener = _api(
        {
            f"GET {base}/images": [_page([{"imageId": "i"}], 0)],
            f"POST {base}/instances/7/cancel": [(204, None)],
            f"GET {base}/instances/7": [(200, {"data": [{"instanceId": 7}]})],
        }
    )
    assert api.list_images() == [{"imageId": "i"}]
    assert "standardImage=true" in opener.requests[1].full_url
    assert api.get_instance("7") == {"instanceId": 7}
    assert api.cancel_instance("7") == 204
    assert opener.requests[-1].data == b"{}"


def test_http_client_refreshes_token_once_on_401() -> None:
    """An expired token is refreshed once; HTTP errors return their status."""
    base = f"{spike.API_BASE}/v1/compute/instances"
    api, opener = _api({f"POST {base}/7/cancel": [(401, None), (422, None)]})
    assert api.cancel_instance("7") == 422
    auth_calls = [r for r in opener.requests if r.full_url == spike.AUTH_URL]
    assert len(auth_calls) == 2


@pytest.mark.parametrize(
    "token_response",
    [(500, None), (200, []), (200, {"access_token": ""}), (200, {"other": 1})],
)
def test_http_client_token_failures(token_response: tuple[int, object]) -> None:
    """A failed token request raises without echoing credentials."""
    opener = FakeOpener({f"POST {spike.AUTH_URL}": [token_response]})
    api = spike.HttpContaboApi(spike.credentials_from_env(ENV), opener=opener)
    with pytest.raises(spike.ContaboApiError, match="token request failed") as raised:
        api.list_instances()
    assert "client-secret-value" not in str(raised.value)


@pytest.mark.parametrize(
    "response",
    [
        (500, None),
        (200, []),
        (200, {"data": "x", "_pagination": {"totalPages": 1}}),
        (200, {"data": [], "_pagination": "x"}),
        (200, {"data": [], "_pagination": {}}),
        (200, b"not json"),
    ],
)
def test_http_client_listing_failures(response: tuple[int, object]) -> None:
    """Failed or malformed pages raise ContaboApiError."""
    base = f"{spike.API_BASE}/v1/compute/instances"
    api, _opener = _api({f"GET {base}": [response]})
    with pytest.raises(spike.ContaboApiError):
        api.list_instances()


@pytest.mark.parametrize(
    "response",
    [
        (404, None),
        (200, []),
        (200, {"data": "x"}),
        (200, {"data": []}),
        (200, {"data": ["x"]}),
    ],
)
def test_http_client_get_instance_failures(response: tuple[int, object]) -> None:
    """Missing or malformed instance records raise ContaboApiError."""
    base = f"{spike.API_BASE}/v1/compute/instances/7"
    api, _opener = _api({f"GET {base}": [response]})
    with pytest.raises(spike.ContaboApiError):
        api.get_instance("7")


def test_http_client_refuses_malformed_ids_without_requests() -> None:
    """Path injection through instance ids is refused before any request."""
    api, opener = _api({})
    with pytest.raises(spike.ScopeViolation):
        api.cancel_instance("7/../../users")
    with pytest.raises(spike.ScopeViolation):
        api.delete_firewall("fw/../../users")
    assert opener.requests == []


def test_http_client_lists_and_deletes_firewalls() -> None:
    """Firewalls are listed across pages and deleted with DELETE."""
    base = f"{spike.API_BASE}/v1/firewalls"
    api, opener = _api(
        {
            f"DELETE {base}/fw-1": [(204, None)],
            f"GET {base}": [_page([{"firewallId": "fw-1"}], 1)],
        }
    )
    assert api.list_firewalls() == [{"firewallId": "fw-1"}]
    assert api.delete_firewall("fw-1") == 204
    assert opener.requests[-1].get_method() == "DELETE"


def test_credentials_and_default_opener() -> None:
    """Missing variables are named, values are hidden from repr."""
    with pytest.raises(spike.SpikeError, match="CNTB_OAUTH2_PASS"):
        spike.credentials_from_env({**ENV, "CNTB_OAUTH2_PASS": ""})
    credentials = spike.credentials_from_env(ENV)
    assert "client-secret-value" not in repr(credentials)
    assert credentials.values()[1] == "client-secret-value"
    assert spike.credentials_values({"CNTB_OAUTH2_USER": "u"}) == ("u",)
    assert spike._NoRedirect().redirect_request() is None
    assert callable(spike._default_opener())
    assert spike.HttpContaboApi(credentials)._open is not None


# ----------------------------------------------------------------- Pulumi driver


def test_subprocess_driver_uses_local_backend_and_fixed_argv(tmp_path: Path) -> None:
    """The driver runs pulumi -C <program> with a file backend and no cloud env."""
    captured: dict[str, Any] = {}

    class Completed:
        """Stand-in for subprocess.CompletedProcess."""

        returncode = 0
        stdout = "{}"
        stderr = ""

    def runner(argv: list[str], **kwargs: Any) -> Completed:
        """Capture the argv and keyword arguments instead of running."""
        captured["argv"] = argv
        captured.update(kwargs)
        return Completed()

    environ = {
        "PATH": "/bin",
        "PULUMI_ACCESS_TOKEN": "pul-x",
        "AWS_SECRET_ACCESS_KEY": "aws-x",
        **ENV,
    }
    driver = spike.SubprocessPulumiDriver(
        tmp_path / "prog",
        tmp_path / "state",
        environ=environ,
        runner=runner,
        pulumi_bin="/opt/pulumi",
    )
    assert driver.backend_url.startswith("file://")
    assert (tmp_path / "state").is_dir()
    result = driver.run(["preview", "--json"])
    assert result == spike.CommandResult(0, "{}", "")
    assert captured["argv"] == [
        "/opt/pulumi",
        "-C",
        str(tmp_path / "prog"),
        "--non-interactive",
        "preview",
        "--json",
    ]
    env = captured["env"]
    assert "PULUMI_ACCESS_TOKEN" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert env["CNTB_OAUTH2_USER"] == ENV["CNTB_OAUTH2_USER"]
    assert env["PULUMI_CONFIG_PASSPHRASE"]
    assert captured["check"] is False


def test_subprocess_driver_needs_pulumi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a pulumi binary the driver refuses to start."""
    monkeypatch.setattr(spike.shutil, "which", lambda _name: None)
    with pytest.raises(spike.SpikeError, match="not on PATH"):
        spike.SubprocessPulumiDriver(tmp_path, tmp_path / "s", environ={})


# --------------------------------------------------------------------------- CLI


def test_order_confirmation_and_product_validation() -> None:
    """Ordering needs the approval phrase and valid, distinct product ids."""
    with pytest.raises(spike.SpikeError, match="confirm_order"):
        spike.check_order_confirmation("instance", "yes")
    spike.check_order_confirmation("instance", spike.CONFIRM_TOKEN)
    spike.check_order_confirmation("firewall", "")
    spike.check_order_confirmation("product-preview", "")
    spike.validate_product_ids("firewall", "", "")
    spike.validate_product_ids("all", "V91", "V92")
    with pytest.raises(spike.SpikeError, match="--product-id"):
        spike.validate_product_ids("instance", "V91; rm", "")
    with pytest.raises(spike.SpikeError, match="--upgrade-product-id"):
        spike.validate_product_ids("product-preview", "", "")
    with pytest.raises(spike.SpikeError, match="must differ"):
        spike.validate_product_ids("all", "V91", "V91")


def _program(tmp_path: Path) -> Path:
    """Write a minimal pinned Pulumi.yaml and return its directory."""
    program = tmp_path / "program"
    program.mkdir()
    (program / "Pulumi.yaml").write_text(PULUMI_YAML, encoding="utf-8")
    return program


def test_main_run_executes_scenario_with_injected_clients(tmp_path: Path) -> None:
    """main wires credentials, the pinned version and the driver factory."""
    api = FakeApi()
    driver = FakeDriver()
    driver.previews.append(_preview(_step("create")))
    driver.ups.append(_order(api, driver, "401"))
    factory_args: dict[str, Any] = {}

    def driver_factory(program: Path, state: Path, *, environ: Any) -> FakeDriver:
        """Record the factory arguments and return the fake driver."""
        factory_args.update(program=program, state=state, environ=environ)
        return driver

    program = _program(tmp_path)
    plugins = tmp_path / "plugins.json"
    plugins.write_text(
        json.dumps(
            [{"name": "terraform-provider", "kind": "resource", "version": "1"}]
        ),
        encoding="utf-8",
    )
    argv = [
        "run",
        "--scenario",
        "instance",
        "--product-id",
        "V91",
        "--confirm-order",
        spike.CONFIRM_TOKEN,
        "--program-dir",
        str(program),
        "--state-dir",
        str(tmp_path / "state"),
        "--evidence",
        str(tmp_path / "evidence.json"),
        "--plugin-listing",
        str(plugins),
    ]
    code = spike.main(
        argv,
        environ={**ENV, "GITHUB_RUN_ID": "4242"},
        api_factory=lambda _c: api,
        driver_factory=driver_factory,
    )
    assert code == 0
    assert factory_args["program"] == program
    evidence = _evidence(tmp_path)
    token = evidence["runTag"]
    assert spike.RUN_TOKEN.fullmatch(token)
    assert token.startswith("4242-")
    assert evidence["plannedDisplayNames"] == [f"spike-749-{token}-1"]
    assert evidence["providerVersion"] == "0.1.44"
    assert evidence["pulumiPlugins"] == [
        {"kind": "resource", "name": "terraform-provider", "version": "1"}
    ]
    text = json.dumps(evidence)
    assert not any(value in text for value in ENV.values())


def test_new_run_token_shape() -> None:
    """Tokens are 8 random hex, after a numeric GITHUB_RUN_ID when set."""
    plain = spike.new_run_token({})
    assert re.fullmatch(r"[0-9a-f]{8}", plain)
    assert plain != spike.new_run_token({})
    assert re.fullmatch(r"77-[0-9a-f]{8}", spike.new_run_token({"GITHUB_RUN_ID": "77"}))
    assert re.fullmatch(r"[0-9a-f]{8}", spike.new_run_token({"GITHUB_RUN_ID": "x;y"}))


def test_run_tag_survives_redaction(tmp_path: Path) -> None:
    """The ownership tag is written; cleanup cannot be bound without it."""
    _run(tmp_path, "instance").save()
    assert _evidence(tmp_path)["runTag"] == TOKEN


def test_spike_run_rejects_malformed_run_tokens(tmp_path: Path) -> None:
    """A token that could widen the name prefix is refused."""
    for token in ("", "abc", "0123ABCD", "1-0123abcd-x", "fw"):
        with pytest.raises(spike.SpikeError, match="run token"):
            _run(tmp_path, "instance", run_token=token)


@pytest.mark.parametrize("value", ["-1", "1801", "ten"])
def test_main_rejects_out_of_range_hold(
    tmp_path: Path, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """--hold-seconds outside 0..1800 is an argparse usage error."""
    argv = [
        "run",
        "--scenario",
        "reinstall",
        "--program-dir",
        str(tmp_path),
        "--state-dir",
        str(tmp_path / "state"),
        "--evidence",
        str(tmp_path / "evidence.json"),
        "--hold-seconds",
        value,
    ]
    with pytest.raises(SystemExit) as raised:
        spike.main(argv, environ=ENV, api_factory=lambda _c: FakeApi())
    assert raised.value.code == 2
    assert "--hold-seconds" in capsys.readouterr().err


def test_main_passes_hold_seconds_to_the_run(tmp_path: Path) -> None:
    """A valid hold reaches the run; a non-reinstall scenario refuses it."""
    argv = [
        "run",
        "--scenario",
        "firewall",
        "--program-dir",
        str(_program(tmp_path)),
        "--state-dir",
        str(tmp_path / "state"),
        "--evidence",
        str(tmp_path / "evidence.json"),
        "--hold-seconds",
        "300",
    ]
    code = spike.main(
        argv,
        environ=ENV,
        api_factory=lambda _c: FakeApi(),
        driver_factory=lambda *_a, **_k: FakeDriver(),
    )
    assert code == 2
    assert not (tmp_path / "evidence.json").exists()


def test_main_refuses_order_without_confirmation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An ordering scenario without the phrase exits 2 before any client call."""
    argv = [
        "run",
        "--scenario",
        "instance",
        "--product-id",
        "V91",
        "--program-dir",
        str(tmp_path),
        "--state-dir",
        str(tmp_path / "state"),
        "--evidence",
        str(tmp_path / "evidence.json"),
    ]
    code = spike.main(argv, environ=ENV, api_factory=lambda _c: FakeApi())
    assert code == 2
    assert "confirm_order" in capsys.readouterr().err
    assert not (tmp_path / "evidence.json").exists()


def test_main_list_prints_summaries_only(capsys: pytest.CaptureFixture[str]) -> None:
    """list prints ids, products and statuses of spike instances only."""
    api = FakeApi()
    api.add("1", "spike-749-1")
    api.add("2", "prod")
    api.add_firewall("fw-1", "spike-749-fw")
    api.add_firewall("fw-2", "prod-fw")
    assert spike.main(["list"], environ=ENV, api_factory=lambda _c: api) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    record = json.loads(lines[0])
    assert record["instanceId"] == "1"
    assert "rootPassword" not in record
    assert json.loads(lines[1]) == {
        "firewallId": "fw-1",
        "name": "spike-749-fw",
        "status": "active",
    }


def test_main_list_prints_instances_before_a_failing_firewall_listing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """N1: instance lines print first; a firewall GET failure is separate."""
    api = FakeApi()
    api.add("1", "spike-749-1")
    printed_before_firewalls: list[str] = []

    def failing_firewalls() -> list[dict[str, Any]]:
        """Capture what was printed so far, then fail with secret text."""
        printed_before_firewalls.append(capsys.readouterr().out)
        raise spike.ContaboApiError("firewalls failed near client-secret-value")

    api.list_firewalls = failing_firewalls  # type: ignore[method-assign]
    code = spike.main(["list"], environ=ENV, api_factory=lambda _c: api)
    assert code == spike.EXIT_FIREWALL_LISTING
    assert code not in (0, 2)
    lines = printed_before_firewalls[0].strip().splitlines()
    assert [json.loads(line)["instanceId"] for line in lines] == ["1"]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "firewall listing failed" in captured.err
    assert "client-secret-value" not in captured.err
    assert "[redacted]" in captured.err


def test_main_errors_never_print_credentials(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Missing credentials and errors with secret text exit 2 redacted."""
    assert spike.main(["list"], environ={}) == 2
    assert "CNTB_OAUTH2_CLIENT_ID" in capsys.readouterr().err

    def leaky(_credentials: spike.Credentials) -> FakeApi:
        """Fail with an error message that embeds a credential value."""
        raise spike.ContaboApiError("bad client-secret-value")

    assert spike.main(["list"], environ=ENV, api_factory=leaky) == 2
    err = capsys.readouterr().err
    assert "client-secret-value" not in err
    assert "[redacted]" in err


def test_main_uses_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an injected environ, os.environ supplies credentials."""
    for key in spike.CREDENTIAL_ENV:
        monkeypatch.delenv(key, raising=False)
    assert spike.main(["list"]) == 2


def test_cleanup_from_evidence_cancels_only_recorded_ids(tmp_path: Path) -> None:
    """The cleanup command cancels recorded ids and reports leftovers."""
    api = FakeApi()
    api.add("11", f"{OWN}1")
    api.add("12", "spike-749-2")
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps(
            {
                "scenario": "instance",
                "runTag": TOKEN,
                "created_instance_ids": [11],
                "errors": [],
            }
        ),
        encoding="utf-8",
    )
    argv = ["cleanup", "--evidence", str(path)]
    assert spike.main(argv, environ=ENV, api_factory=lambda _c: api) == 1
    assert api.cancel_calls == ["11"]
    evidence = _evidence(tmp_path)
    assert [i["instanceId"] for i in evidence["finalActiveSpikeInstances"]] == ["12"]
    api.instances.pop("12")
    assert spike.main(argv, environ=ENV, api_factory=lambda _c: api) == 0


def test_cleanup_from_evidence_reports_failures(tmp_path: Path) -> None:
    """A cancel failure during cleanup makes the command fail."""
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps({"runTag": TOKEN, "created_instance_ids": ["13"]}),
        encoding="utf-8",
    )
    assert spike.cleanup_from_evidence(FakeApi(), path) == 1


def test_cleanup_from_evidence_deletes_planned_firewalls(tmp_path: Path) -> None:
    """N5: planned-name firewalls not in the pre-run ids are deleted later.

    A pre-existing spike firewall is only reported and does not fail cleanup.
    """
    api = FakeApi()
    api.add_firewall("fw-0", f"{OWN}fw")
    api.add_firewall("fw-1", f"{OWN}fw")
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps(
            {
                "scenario": "firewall",
                "runTag": TOKEN,
                "plannedFirewallNames": [f"{OWN}fw"],
                "preRunFirewallIds": ["fw-0"],
            }
        ),
        encoding="utf-8",
    )
    assert spike.cleanup_from_evidence(api, path) == 0
    assert api.firewall_deletes == ["fw-1"]
    evidence = _evidence(tmp_path)
    assert [item["firewallId"] for item in evidence["finalSpikeFirewalls"]] == ["fw-0"]
    assert evidence["finalCreatedFirewallIds"] == []


def test_cleanup_from_evidence_ignores_a_later_runs_resources(
    tmp_path: Path,
) -> None:
    """A later run's server and firewall with the same suffix stay untouched.

    Both are absent from this evidence's pre-run lists and reuse its index,
    but they carry another run token.
    """
    api = FakeApi()
    api.add("5", "spike-749-1")
    api.add("70", f"{LATER}2")
    api.add_firewall("fw-later", f"{LATER}fw")
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps(
            {
                "scenario": "firewall",
                "runTag": TOKEN,
                "plannedDisplayNames": [f"{OWN}2"],
                "preRunInstanceIds": ["5"],
                "plannedFirewallNames": [f"{OWN}fw"],
                "preRunFirewallIds": [],
            }
        ),
        encoding="utf-8",
    )
    assert spike.cleanup_from_evidence(api, path) == 1
    assert api.cancel_calls == []
    assert api.firewall_deletes == []
    evidence = _evidence(tmp_path)
    assert evidence["created_instance_ids"] == []
    assert evidence["createdFirewallIds"] == []
    assert evidence["errors"] == []
    assert evidence["finalCreatedFirewallIds"] == []
    # The later run's server is still reported as an active spike server.
    active = [item["instanceId"] for item in evidence["finalActiveSpikeInstances"]]
    assert active == ["5", "70"]


def _evidence_text(**fields: Any) -> str:
    """Return an evidence document with this run's token plus the fields."""
    return json.dumps({"runTag": TOKEN, **fields})


@pytest.mark.parametrize(
    "content",
    [
        "[]",
        _evidence_text(created_instance_ids="13"),
        _evidence_text(errors={}),
        _evidence_text(plannedDisplayNames=f"{OWN}1"),
        _evidence_text(plannedDisplayNames=[f"{OWN}1"]),
        _evidence_text(plannedFirewallNames=[f"{OWN}fw"]),
        _evidence_text(plannedDisplayNames=[f"{OWN}1"], preRunInstanceIds=[]),
        _evidence_text(created_instance_ids=["5"], preRunInstanceIds=[5, 6]),
        _evidence_text(createdFirewallIds=["fw-1"], preRunFirewallIds=["fw-1"]),
        _evidence_text(scenario="nope"),
        json.dumps({"created_instance_ids": ["5"]}),
        json.dumps({"runTag": "../x"}),
        json.dumps({"runTag": 5}),
        _evidence_text(plannedDisplayNames=["spike-749-1"], preRunInstanceIds=["5"]),
        _evidence_text(plannedFirewallNames=[f"{LATER}fw"], preRunFirewallIds=[]),
        "not json",
    ],
)
def test_cleanup_from_evidence_rejects_malformed_files(
    tmp_path: Path, content: str
) -> None:
    """Malformed or token-less evidence files are refused with exit code 2."""
    path = tmp_path / "evidence.json"
    path.write_text(content, encoding="utf-8")
    argv = ["cleanup", "--evidence", str(path)]
    assert spike.main(argv, environ=ENV, api_factory=lambda _c: FakeApi()) == 2


@pytest.mark.parametrize(
    ("evidence", "fragment"),
    [
        (
            {
                "scenario": "instance",
                "runTag": TOKEN,
                "created_instance_ids": ["5", "61"],
                "preRunInstanceIds": ["5"],
            },
            "lists 5 in both created_instance_ids and preRunInstanceIds",
        ),
        (
            {
                "scenario": "instance",
                "runTag": TOKEN,
                "plannedDisplayNames": [f"{OWN}2"],
                "preRunInstanceIds": [],
            },
            "records plannedDisplayNames without preRunInstanceIds",
        ),
        (
            {
                "scenario": "instance",
                "runTag": OTHER_TOKEN,
                "plannedDisplayNames": [f"{OWN}2"],
                "preRunInstanceIds": ["1"],
            },
            f"without its runTag {OTHER_TOKEN}",
        ),
    ],
)
def test_cleanup_from_evidence_refuses_unbounded_scope(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    evidence: dict[str, Any],
    fragment: str,
) -> None:
    """L2: overlapping or missing pre-run ids are refused before any API call."""
    api = FakeApi()
    api.add("5", f"{OWN}2")
    api.add("61", f"{OWN}2")
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    argv = ["cleanup", "--evidence", str(path)]
    assert spike.main(argv, environ=ENV, api_factory=lambda _c: api) == 2
    assert fragment in capsys.readouterr().err
    assert api.cancel_calls == []
    assert json.loads(path.read_text(encoding="utf-8")) == evidence


def test_cleanup_from_evidence_allows_an_empty_pre_run_firewall_list(
    tmp_path: Path,
) -> None:
    """An account may have had no firewall, so that pre-run list may be empty."""
    api = FakeApi()
    api.add_firewall("fw-1", f"{OWN}fw")
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps(
            {
                "scenario": "firewall",
                "runTag": TOKEN,
                "plannedFirewallNames": [f"{OWN}fw"],
                "preRunFirewallIds": [],
            }
        ),
        encoding="utf-8",
    )
    assert spike.cleanup_from_evidence(api, path) == 0
    assert api.firewall_deletes == ["fw-1"]


def test_api_only_cleanup_driver_refuses_pulumi() -> None:
    """The cleanup driver never runs Pulumi."""
    with pytest.raises(spike.ScopeViolation, match="refuses pulumi destroy"):
        spike._NoPulumi().run(["destroy"])
