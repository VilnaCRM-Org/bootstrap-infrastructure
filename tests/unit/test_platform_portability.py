"""Tests of the installation of the client bundle on a cluster (S23.1, S23.2)."""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT

pp = importlib.import_module("platform_portability")
pb = importlib.import_module("platform_bundle")


def result(code: int = 0, out: str = "", err: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class World:
    """A cluster whose pods reach each other as `network` says."""

    def __init__(self, network: str = "enforced", fail: str = "") -> None:
        self.network = network
        self.fail = fail
        self.policy: list[Any] | None = None
        self.calls: list[list[str]] = []
        self.policy_controller = 0
        self.route = True
        self.flag = '{"key":"website.example","value":false,"reason":"STATIC"}'
        self.refuse_all = False
        self.refusal = "ValidatingAdmissionPolicy 'vilna-tenancy-images' denied request"

    def __call__(self, argv: list[str], **options: Any) -> SimpleNamespace:
        self.calls.append(argv)
        line = " ".join(argv)
        if self.fail and self.fail in line:
            return result(1, err="refused")
        if options.get("input"):
            sent = json.loads(options["input"])
            if sent["kind"] == "Pod":
                image = sent["spec"]["containers"][0]["image"]
                own = image.startswith("ghcr.io/vilnacrm-org/website@")
                refused = self.refusal and (self.refuse_all or not own)
                return result(1, err=self.refusal) if refused else result()
            for item in sent["items"]:
                if item["kind"] == "NetworkPolicy":
                    self.policy = item["spec"]["ingress"]
        if " exec " in line:
            return self._answer(line)
        if "--dry-run=server" in argv:
            return result(1, err="turn on exactly one component per release")
        if "upgrade" in argv and argv[argv.index("--install") + 1] == pp.TWICE[0]:
            self.policy_controller += 1
            return result(int(self.policy_controller == 1), err="no endpoints")
        return result(out="10.0.0.1")

    def _answer(self, line: str) -> SimpleNamespace:
        if "traefik.edge" in line:
            return result(out="reached" if self.route else "404")
        if "flags.flags" in line:
            return result(out=self.flag)
        return result(out="reached\n") if self._open() else result(1)

    def _open(self) -> bool:
        if self.network == "broken" or self.policy is None:
            return self.network != "broken"
        if self.network == "ignored":
            return True
        return bool(self.policy) and self.network != "greedy"


def cluster(world: Any) -> Any:
    return pp.Cluster(Path("kc"), runner=world, sleep=lambda _: None)


def test_a_denied_connection_must_fail(capsys: pytest.CaptureFixture[str]) -> None:
    pp.denial(cluster(World()), "image")
    assert "a denied connection fails" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("network", "words"),
    [
        ("ignored", "Install Calico or Cilium"),
        ("broken", "cannot talk to each other at all"),
        ("greedy", "also blocks what a policy allows"),
    ],
)
def test_a_wrong_network_is_named(network: str, words: str) -> None:
    with pytest.raises(pp.PortabilityError, match=words):
        pp.denial(cluster(World(network)), "image")


@pytest.mark.parametrize(
    ("network", "code"), [("ignored", 0), ("enforced", 1), ("broken", 1)]
)
def test_the_self_check_wants_the_unenforced_network(
    monkeypatch: pytest.MonkeyPatch, network: str, code: int
) -> None:
    monkeypatch.setattr(pp, "ATTEMPTS", 0 if network == "broken" else 1)
    monkeypatch.setattr(pp.time, "sleep", lambda _: None)
    argv = ["--kubeconfig", "kc", "--root", str(ROOT), "denial", "--expect-unenforced"]
    assert pp.main(argv, World(network)) == code


def test_main_runs_the_denial_test_with_the_pinned_image() -> None:
    world = World()
    argv = ["--kubeconfig", "kc", "--root", str(ROOT), "denial"]
    assert pp.main(argv, world) == 0
    assert pp.probe_image(ROOT).startswith("docker.io/library/alpine:")


def test_install_follows_the_order_of_the_guide(tmp_path: Path) -> None:
    (tmp_path / "definitions").mkdir()
    (tmp_path / "definitions/edge.yaml").write_text("x")
    world = World()
    chart = tmp_path / "chart.tgz"
    (tmp_path / "switches.yaml").write_text("switches: {}")
    argv = ["--kubeconfig", "kc", "--root", str(ROOT), "install"]
    argv += ["--chart", str(chart), "--values", "v"]
    assert pp.main(argv, world) == 0
    lines = [" ".join(call) for call in world.calls]
    done = [
        call[call.index("--install") + 1]
        for call in world.calls
        if "--wait" in call and "--install" in call
    ]
    assert done == [*pp.ORDER, pp.TWICE[0]]
    defined = next(i for i, line in enumerate(lines) if "definitions/edge" in line)
    installed = next(
        i for i, line in enumerate(lines) if "edge.enabled=true --w" in line
    )
    assert defined < installed
    key = next(i for i, line in enumerate(lines) if "create secret tls" in line)
    sealed = next(i for i, line in enumerate(lines) if "sealed-secrets.enabled" in line)
    assert key < sealed


def test_install_skips_what_is_not_asked_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pp.install(cluster(World()), tmp_path / "c.tgz", [], ["edge"])
    out = capsys.readouterr().out
    assert "SKIPPED: observability" in out
    assert "ok: edge is installed" in out


def test_the_namespace_of_the_service_comes_from_the_bundle(tmp_path: Path) -> None:
    world = World()
    pp.install(cluster(world), tmp_path / "c.tgz", [], [])
    assert world.calls[-1][-2:] == ["-f", str(tmp_path / "service-namespace.yaml")]
    text = (ROOT / pb.CHART / "service-namespace.yaml").read_text()
    space, binding = yaml.safe_load_all(text)
    assert space["metadata"]["name"] == pp.SERVICE
    assert space["metadata"]["labels"]["vilna.io/tier"] == "service"
    assert binding["metadata"]["namespace"] == pp.SERVICE
    values = yaml.safe_load((ROOT / pb.CHART / "example-values.yaml").read_text())
    assert binding["roleRef"]["name"] == f"edge-traefik-{values['edge']['environment']}"


def test_a_request_must_reach_a_service(tmp_path: Path) -> None:
    world = World()
    pp.route(cluster(world), "image")
    assert [call[-3] for call in world.calls if "delete" in call][0] == "probe"
    world.route = False
    with pytest.raises(pp.PortabilityError, match="no request reaches"):
        pp.route(cluster(world), "image")


def test_a_service_must_get_a_flag(capsys: pytest.CaptureFixture[str]) -> None:
    world = World()
    pp.evaluates(cluster(world), "image")
    assert "gets the value of a flag" in capsys.readouterr().out
    ask = next(call[-1] for call in world.calls if "flags.flags" in call[-1])
    assert f"Content-Length: {len(pp.FLAG_BODY)}" in ask
    world.flag = '{"errorCode":"FLAG_NOT_FOUND","key":"website.example"}'
    with pytest.raises(pp.PortabilityError, match="gets no flag"):
        pp.evaluates(cluster(world), "image")


def test_the_flag_and_the_label_are_those_of_the_charts() -> None:
    values = yaml.safe_load((ROOT / pb.CHART / "example-values.yaml").read_text())
    definitions = values["flags"]["retriever"]["definitions"][pp.SERVICE]
    assert yaml.safe_load(definitions)[pp.FLAG]["defaultRule"] == {"variation": "off"}
    policy = ROOT / pb.ADDONS / "flags/templates/networkpolicy.yaml"
    assert 'vilna.io/egress-flags: "true"' in policy.read_text()


def test_a_foreign_image_must_be_refused() -> None:
    world = World()
    pp.refuses_foreign(cluster(world), "image")
    for other in ("", "some other reason"):
        world.refusal = other
        with pytest.raises(pp.PortabilityError, match="not refused as such"):
            pp.refuses_foreign(cluster(world), "image")
    world = World()
    world.refuse_all = True
    with pytest.raises(pp.PortabilityError, match="create failed"):
        pp.refuses_foreign(cluster(world), "image")


def test_switches_give_the_values_of_all_their_components() -> None:
    values = pp.switch_values(
        ROOT / pb.CHART / "switches.yaml",
        ["exposure=hostPort", "admission-policies=Deny", "platform-images=Deny"],
    )
    assert set(values) == {"edge", "namespaces", "admission-policies"}
    policies = values["admission-policies"]
    assert (policies["images"], policies["platformImages"]) == ({"mode": "Deny"},) * 2


def test_deny_is_proven_with_a_foreign_image(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "switches.yaml").write_text(
        (ROOT / pb.CHART / "switches.yaml").read_text()
    )
    argv = ["--kubeconfig", "kc", "--root", str(ROOT), "install"]
    argv += ["--chart", str(tmp_path / "c.tgz"), "--values", "v"]
    assert pp.main([*argv, "--switch", "admission-policies=Deny"], World()) == 0
    out = capsys.readouterr().out
    assert "a request reaches a service" in out
    assert "a foreign image is refused" in out
    assert pp.main(argv, World()) == 0
    assert "a foreign image" not in capsys.readouterr().out


def test_the_chart_must_refuse_two_components() -> None:
    with pytest.raises(pp.PortabilityError, match="does not refuse two"):
        pp.refuses_two(cluster(lambda *_, **__: result()), Path("c"), [])


@pytest.mark.parametrize("words", ["openssl", "upgrade --install namespaces"])
def test_a_failed_step_ends_the_run(
    words: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "switches.yaml").write_text("switches: {}")
    argv = ["--kubeconfig", "kc", "--root", str(ROOT), "install"]
    argv += ["--chart", str(tmp_path / "c"), "--values", "v"]
    assert pp.main(argv, World(fail=words)) == 1
    assert "error:" in capsys.readouterr().err


def test_a_missing_tool_is_an_error() -> None:
    def missing(*_: Any, **__: Any) -> None:
        raise subprocess.TimeoutExpired("kubectl", 1)

    with pytest.raises(pp.PortabilityError, match="cannot run kubectl get"):
        cluster(missing).call("kubectl", "get")


def test_the_kubeconfig_must_be_named(capsys: pytest.CaptureFixture[str]) -> None:
    assert pp.main(["denial"], World()) == 1
    assert "--kubeconfig" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["kind", "k3d"])
def test_the_node_image_is_the_pin(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert pp.main(["--root", str(ROOT), "node-image", "--cluster", name]) == 0
    versions = yaml.safe_load((ROOT / "platform/versions.yaml").read_text())
    pin = versions["tools"][name]["node_image"]
    assert capsys.readouterr().out.strip().endswith(f"{pin['tag']}@{pin['digest']}")


def test_every_component_is_installed_but_the_tunnel() -> None:
    chart = yaml.safe_load((ROOT / pb.CHART / "Chart.yaml").read_text())
    names = {item["name"] for item in chart["dependencies"]}
    assert names - set(pp.ORDER) == {"cloudflared"}
    assert set(pp.ORDER) <= names


def test_the_order_is_that_of_the_guide() -> None:
    guide = (ROOT / pb.GUIDE).read_text()
    table = guide[guide.index("## Components") : guide.index("## Install")]
    positions = [table.index(f"| `{name}` |") for name in pp.ORDER]
    assert positions == sorted(positions)
