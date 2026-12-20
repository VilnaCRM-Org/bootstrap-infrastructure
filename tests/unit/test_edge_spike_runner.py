"""Runner boundary and cluster lifecycle of the k3d edge harness (H-3, H1)."""

from __future__ import annotations

import io
import json
import os
import signal
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _k8s_edge_spike_cluster as cluster  # noqa: E402
from _k8s_edge_spike_pins import PinError  # noqa: E402
from _k8s_edge_spike_runner import (  # noqa: E402
    CONTEXT_NAME,
    CommandFailed,
    CommandRefused,
    Completed,
    KubeTarget,
    RunInterrupted,
    SignalGuard,
    SubprocessRunner,
    child_env,
    helm_argv,
    kubectl_argv,
    raise_interrupt,
    validate_argv,
)
from edge_spike_fakes import (  # noqa: E402
    CHARTS,
    K3D_BINARY,
    TRAEFIK_IMAGE_ID,
    ClusterSim,
    FakeRunner,
    fake_pins,
    has,
    make_harness,
    ok,
    scripted,
    shared_certs,
)

TARGET = KubeTarget(Path("/tmp/edge-spike-test/kubeconfig"))
CREATE = [
    "k3d",
    "cluster",
    "create",
    "edge-spike",
    "--api-port",
    "127.0.0.1:random",
    "--kubeconfig-update-default=false",
    "--kubeconfig-switch-context=false",
]
KUBECTL = ["kubectl", "--kubeconfig", str(TARGET.kubeconfig), "--context", CONTEXT_NAME]
HELM = ["helm", "--kubeconfig", str(TARGET.kubeconfig), "--kube-context", CONTEXT_NAME]


# argv allowlist and kubeconfig pinning


def test_pinned_kubectl_helm_and_k3d_argv_are_accepted():
    validate_argv(kubectl_argv(TARGET, "get", "pods"), TARGET)
    validate_argv(helm_argv(TARGET, "version"), TARGET)
    validate_argv(kubectl_argv(TARGET, "apply", "--server-side", "-f", "-"), TARGET)
    # flags after `--` belong to the command inside the probe pod
    exec_argv = ["exec", "probe", "--", "curl", "-s", "--user", "a:b", "--as", "x"]
    validate_argv(kubectl_argv(TARGET, *exec_argv), TARGET)
    for argv in (
        ["k3d", "version"],
        ["k3d", "cluster", "list", "-o", "json"],
        ["k3d", "cluster", "delete", "edge-spike"],
        ["k3d", "kubeconfig", "get", "edge-spike"],
        CREATE,
    ):
        validate_argv(argv, TARGET)
    assert kubectl_argv(TARGET)[1:5] == [
        "--kubeconfig",
        str(TARGET.kubeconfig),
        "--context",
        CONTEXT_NAME,
    ]
    assert helm_argv(TARGET)[3:5] == ["--kube-context", CONTEXT_NAME]


def test_every_harness_subcommand_and_short_flag_form_is_accepted():
    for args in (
        ("apply", "--server-side", "--force-conflicts", "-f", "-"),
        ("delete", "--ignore-not-found", "--wait=true", "-f", "-"),
        ("-n", "edge", "get", "pods", "-l", "a=b", "-o", "json"),
        ("get", "pods", "-A", "-o", "json"),
        ("-n", "apps", "patch", "rollout", "apps", "--type=json", "-p", "[]"),
        ("-n", "edge", "rollout", "restart", "deployment/edge"),
        ("-n", "edge", "wait", "--for=condition=Programmed", "gateway/edge"),
        ("version", "--client", "-o", "json"),
        ("-n", "other", "exec", "probe", "--", "sh", "-c", "curl -s x"),
        ("-n", "other", "exec", "probe", "--", "curl", "-shttps://x", "-Ax"),
    ):
        validate_argv(kubectl_argv(TARGET, *args), TARGET)
    for args in (
        ("version", "--short"),
        ("pull", "oci://x/y", "--version", "1", "--destination", "/d"),
        (
            "pull",
            "traefik",
            "--repo",
            "https://traefik.github.io/charts",
            "--version",
            "43.3.1",
            "--destination",
            "/d",
        ),
        ("upgrade", "--install", "r", "c.tgz", "--namespace", "n", "--wait"),
        (
            "upgrade",
            "--install",
            "traefik",
            "c.tgz",
            "--namespace",
            "edge",
            "--values",
            "/v.yaml",
            "--reset-values",
            "--wait",
        ),
    ):
        validate_argv(helm_argv(TARGET, *args), TARGET)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        ([], "binary not allowed: <empty>"),
        (["docker", "ps"], "binary not allowed: docker"),
        (["/usr/bin/kubectl", "get"], "binary not allowed"),
        (["bash", "-c", "kubectl get pods"], "binary not allowed"),
        (["kubectl", "get", "pods"], "--kubeconfig"),
        (
            [
                "kubectl",
                "--kubeconfig",
                "/home/u/.kube/config",
                "--context",
                CONTEXT_NAME,
            ],
            "--kubeconfig",
        ),
        (
            ["kubectl", "--kubeconfig", str(TARGET.kubeconfig), "--context", "prod"],
            "--context",
        ),
        (["kubectl", "--kubeconfig", str(TARGET.kubeconfig), "get"], "--context"),
        (
            [
                "kubectl",
                "--kubeconfig",
                str(TARGET.kubeconfig),
                "--context",
                CONTEXT_NAME,
                "--context",
                "prod",
            ],
            "--context",
        ),
        (
            ["helm", "--kubeconfig", str(TARGET.kubeconfig), "--context", CONTEXT_NAME],
            "--kube-context",
        ),
        (["k3d", "cluster", "delete", "other"], "only touch the edge-spike"),
        (["k3d", "cluster", "delete", "--all"], "only touch the edge-spike"),
        (["k3d", "cluster", "delete"], "only touch the edge-spike"),
        (["k3d", "cluster", "create", "edge-spike"], "must not update the default"),
        (CREATE[:5], "must not update the default"),
        (["k3d", "registry", "create"], "subcommand not allowed"),
        (["k3d", "node", "delete", "edge-spike"], "subcommand not allowed"),
        # H.1: the pinned prefix comes first and cannot be overridden later
        (
            [
                "kubectl",
                "--context",
                CONTEXT_NAME,
                "--kubeconfig",
                str(TARGET.kubeconfig),
            ],
            "must start with",
        ),
        ([*KUBECTL, "get", "--context=prod"], "may not override"),
        ([*KUBECTL, "get", "--kubeconfig", "/home/u/.kube/config"], "may not override"),
        ([*KUBECTL, "get", "--server", "https://10.0.0.1"], "may not override"),
        ([*KUBECTL, "get", "-s", "https://10.0.0.1"], "may not override"),
        ([*KUBECTL, "get", "-s=https://10.0.0.1"], "may not override"),
        ([*KUBECTL, "get", "--cluster=prod"], "may not override"),
        ([*KUBECTL, "get", "--user", "admin"], "may not override"),
        ([*KUBECTL, "get", "--token=abc"], "may not override"),
        ([*KUBECTL, "get", "--as", "system:admin"], "may not override"),
        ([*KUBECTL, "get", "--as=system:admin"], "may not override"),
        ([*HELM, "upgrade", "--kube-context=prod"], "may not override"),
        ([*HELM, "upgrade", "--kube-apiserver", "https://x"], "may not override"),
        ([*HELM, "upgrade", "--kube-token=x"], "may not override"),
        ([*KUBECTL, "get", "--as-group", "system:masters"], "may not override"),
        ([*KUBECTL, "get", "--insecure-skip-tls-verify"], "may not override"),
        # H.2: k3d delete/kubeconfig are exact; create refuses wider flags
        (["k3d", "cluster", "delete", "edge-spike", "--all"], "must be exactly"),
        (["k3d", "cluster", "delete", "edge-spike", "other"], "must be exactly"),
        (["k3d", "kubeconfig", "get", "edge-spike", "--all"], "must be exactly"),
        (["k3d", "kubeconfig", "get", "edge-spike", "-o", "x"], "must be exactly"),
        (["k3d", "version", "list"], "must be exactly"),
        ([*CREATE, "--all"], "refuses"),
        ([*CREATE, "--kubeconfig-update-default"], "refuses"),
        ([*CREATE, "--kubeconfig-update-default=true"], "refuses"),
        ([*CREATE[:4], *CREATE[6:]], "must pin --api-port 127.0.0.1:random"),
        ([*CREATE[:5], "0.0.0.0:6550", *CREATE[6:]], "must pin --api-port"),
        ([*CREATE, "--api-port", "0.0.0.0:6550"], "must pin --api-port"),
        # glued short flags cannot smuggle -s/--server past the override check
        ([*KUBECTL, "get", "-shttps://x"], "refuses short flags"),
        ([*KUBECTL, "get", "pods", "-Ashttps://x"], "refuses short flags"),
        ([*KUBECTL, "-n", "edge", "get", "-oyaml"], "refuses short flags"),
        ([*KUBECTL, "get", "-v=9"], "refuses short flags"),
        ([*HELM, "pull", "-n", "x"], "refuses short flags"),
        # only the subcommands the harness calls
        ([*KUBECTL, "cp", "a", "b"], "subcommand not allowed: 'cp'"),
        ([*KUBECTL, "proxy"], "subcommand not allowed: 'proxy'"),
        ([*KUBECTL, "-n", "edge", "port-forward", "svc/x", "1:1"], "'port-forward'"),
        ([*KUBECTL, "config", "view"], "subcommand not allowed: 'config'"),
        ([*KUBECTL, "plugin", "list"], "subcommand not allowed: 'plugin'"),
        ([*KUBECTL, "edge-spike-unknown"], "subcommand not allowed"),
        ([*KUBECTL, "-n", "edge"], "subcommand not allowed: ''"),
        (KUBECTL, "subcommand not allowed: ''"),
        ([*HELM, "list"], "helm subcommand not allowed: 'list'"),
        (
            [*HELM, "repo", "add", "traefik", "https://traefik.github.io/charts"],
            "helm subcommand not allowed: 'repo'",
        ),
        ([*HELM, "repo", "update"], "helm subcommand not allowed: 'repo'"),
        ([*HELM, "plugin", "install", "x"], "subcommand not allowed: 'plugin'"),
        ([*HELM, "registry", "login"], "subcommand not allowed: 'registry'"),
        # `--` is a passthrough only for exec
        ([*KUBECTL, "get", "--", "--server", "https://x"], "may not override"),
        ([*KUBECTL, "get", "pods", "--", "-shttps://x"], "refuses short flags"),
        ([*KUBECTL, "--", "proxy"], "subcommand not allowed: '--'"),
    ],
)
def test_refused_argv(argv, message):
    with pytest.raises(CommandRefused, match=message):
        validate_argv(argv, TARGET)


def test_child_env_is_an_allowlist_and_pins_kubeconfig():
    env = child_env(
        {
            "AWS_PROFILE": "x",
            "AWS_SECRET_ACCESS_KEY": "y",
            "GITHUB_TOKEN": "t",
            "HELM_REGISTRY_CONFIG": "/h/r",
            "PATH": "/bin",
            "HOME": "/h",
            "TMPDIR": "/t",
            "LANG": "C.UTF-8",
            "LC_ALL": "C",
            "XDG_CACHE_HOME": "/c",
            "DOCKER_HOST": "unix:///d.sock",
            "DOCKER_CONFIG": "/d",
            "KUBECONFIG": "/home/u/.kube/config",
        },
        TARGET,
    )
    assert env == {
        "PATH": "/bin",
        "HOME": "/h",
        "TMPDIR": "/t",
        "LANG": "C.UTF-8",
        "LC_ALL": "C",
        "XDG_CACHE_HOME": "/c",
        "DOCKER_HOST": "unix:///d.sock",
        "DOCKER_CONFIG": "/d",
        "KUBECONFIG": str(TARGET.kubeconfig),
    }


def test_subprocess_runner_executes_without_shell_and_with_clean_env():
    seen = {}

    def executor(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        return subprocess.CompletedProcess(argv, 3, None, None)

    runner = SubprocessRunner(TARGET, {"AWS_REGION": "eu", "HOME": "/h"}, executor)
    result = runner.run(["k3d", "version"], input_text="in", timeout=5)
    assert result == Completed(("k3d", "version"), 3, "", "")
    assert not result.ok
    assert seen["shell"] is False and seen["check"] is False and seen["input"] == "in"
    assert seen["env"] == {"HOME": "/h", "KUBECONFIG": str(TARGET.kubeconfig)}
    assert seen["timeout"] == 5


def test_subprocess_runner_refuses_before_executing_and_maps_timeouts():
    def executor(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 1)

    runner = SubprocessRunner(TARGET, {}, executor)
    with pytest.raises(CommandRefused):
        runner.run(["sh", "-c", "true"])
    result = runner.run(["k3d", "version"], timeout=1)
    assert result.returncode == 124 and "timed out" in result.stderr


def test_subprocess_runner_runs_a_real_allowlisted_binary(tmp_path):
    binary = tmp_path / "k3d"
    binary.write_text(
        '#!/bin/sh\necho "k3d version $KUBECONFIG ${AWS_PROFILE:-none}"\n',
        encoding="utf-8",
    )
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    environ = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}",
        "AWS_PROFILE": "leak",
    }
    result = SubprocessRunner(TARGET, environ).run(["k3d", "version"])
    assert (
        result.ok and result.stdout.strip() == f"k3d version {TARGET.kubeconfig} none"
    )


def test_command_failed_message_is_bounded():
    error = CommandFailed(Completed(("kubectl", "a", "b"), 2, "", "x" * 1000))
    assert "command failed (2): kubectl a b" in str(error) and len(str(error)) < 500


# signals


def test_signal_guard_installs_ignores_and_restores_original_handlers():
    installed = []
    previous = {signal.SIGTERM: "term", signal.SIGINT: "int"}

    def install(signum, handler):
        installed.append((signum, handler))
        return previous.get(signum) if handler is raise_interrupt else None

    with SignalGuard(install) as guard:
        assert installed == [
            (signal.SIGTERM, raise_interrupt),
            (signal.SIGINT, raise_interrupt),
        ]
        guard.ignore()
        assert installed[2:] == [
            (signal.SIGTERM, signal.SIG_IGN),
            (signal.SIGINT, signal.SIG_IGN),
        ]
    # exit restores the handlers from before __enter__, not the raising ones
    assert installed[4:] == [(signal.SIGTERM, "term"), (signal.SIGINT, "int")]
    with pytest.raises(RunInterrupted, match="signal 15"):
        raise_interrupt(signal.SIGTERM, None)


def test_real_sigterm_becomes_an_exception_and_is_ignored_after_ignore():
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(RunInterrupted) as caught:
        with SignalGuard():
            os.kill(os.getpid(), signal.SIGTERM)
    assert caught.value.signum == signal.SIGTERM
    with SignalGuard() as guard:
        guard.ignore()
        os.kill(os.getpid(), signal.SIGTERM)  # ignored: no exception, no exit
        os.kill(os.getpid(), signal.SIGINT)
    assert signal.getsignal(signal.SIGTERM) == before


# harness helpers


def test_harness_checks_exit_codes_and_polls(tmp_path):
    runner = FakeRunner(
        scripted([(has("bad"), (1, "", "boom"))], default=ok('{"a": 1}'))
    )
    h = make_harness(runner, tmp_path)
    assert h.get_json("x") == {"a": 1}
    assert not h.kubectl("bad", check=False).ok
    with pytest.raises(CommandFailed, match="boom"):
        h.kubectl("bad")
    values = iter([False, False, True])
    h.poll(lambda: next(values), "thing", timeout=10, interval=1)
    with pytest.raises(cluster.WaitTimeout, match="timed out waiting for never"):
        h.poll(lambda: False, "never", timeout=3, interval=1)


def test_https_redirect_handler_refuses_non_https_targets():
    handler = cluster.HttpsOnlyRedirect()
    request = urllib.request.Request("https://example.test/a")
    followed = handler.redirect_request(
        request, None, 302, "Found", {}, "https://mirror.example.test/a"
    )
    assert followed is not None and followed.full_url == "https://mirror.example.test/a"
    with pytest.raises(cluster.IntegrityError, match="redirect to non-HTTPS"):
        handler.redirect_request(
            request, None, 302, "Found", {}, "http://mirror.example.test/a"
        )
    opener = cluster.https_opener()
    assert opener.__self__.handlers  # bound OpenerDirector.open
    assert any(
        isinstance(item, cluster.HttpsOnlyRedirect) for item in opener.__self__.handlers
    )


def test_fetch_https_uses_the_https_only_opener_by_default(monkeypatch):
    seen = []

    def fake_opener():
        def open_url(url, timeout):
            seen.append((url, timeout))
            return io.BytesIO(b"ok")

        return open_url

    monkeypatch.setattr(cluster, "https_opener", fake_opener)
    assert cluster.fetch_https("https://example.test/x") == b"ok"
    assert seen == [("https://example.test/x", 60)]


def test_verify_digest_and_fetch_https():
    pins = {"a": {"sha256": "0" * 64}}
    with pytest.raises(cluster.IntegrityError, match="a.sha256: expected sha256"):
        cluster.verify_digest(b"x", pins, "a.sha256")
    with pytest.raises(PinError, match="pin a.sha256 is not set"):
        cluster.verify_digest(b"x", {"a": {"sha256": None}}, "a.sha256")
    with pytest.raises(cluster.IntegrityError, match="non-HTTPS"):
        cluster.fetch_https("http://example.test/x")
    opened = []

    def opener(url, timeout):
        opened.append((url, timeout))
        return io.BytesIO(b"data")

    assert cluster.fetch_https("https://example.test/x", opener) == b"data"
    assert opened == [("https://example.test/x", 60)]


def test_check_k3d_version_and_checksum(tmp_path):
    binary = tmp_path / "k3d-bin"
    binary.write_bytes(K3D_BINARY)
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    tools = cluster.check_k3d(h, lambda name: str(binary))
    assert tools["k3d"] == "v5.9.0"
    with pytest.raises(cluster.IntegrityError, match="not found on PATH"):
        cluster.check_k3d(h, lambda name: None)
    binary.write_bytes(b"tampered")
    with pytest.raises(cluster.IntegrityError, match="tools.k3d.sha256"):
        cluster.check_k3d(h, lambda name: str(binary))
    sim.overrides.append((has("version"), ok("k3d version v5.8.0\n")))
    with pytest.raises(cluster.IntegrityError, match="tools.k3d.version"):
        cluster.check_k3d(h, lambda name: str(binary))


# cluster lifecycle


def test_client_version_mismatch_is_a_finding_per_tool(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    versions = {"kubectl": "v1.37.3", "helm": "v4.3.3+gabc"}
    assert cluster.client_mismatches(h, versions) == [
        "client tool version differs from pin: kubectl v1.37.3 (pin v1.32.13)"
    ]
    versions = {"kubectl": "v1.32.13", "helm": "v4.3.2+g8346aaa"}
    assert cluster.client_mismatches(h, versions) == [
        "client tool version differs from pin: helm v4.3.2+g8346aaa (pin v4.3.3)"
    ]


def test_k3s_image_is_pinned_by_digest():
    pins = fake_pins()
    assert cluster.k3s_image(pins) == (
        "rancher/k3s:v1.32.5-k3s1@" + pins["cluster"]["k3s_image_index_digest"]
    )
    pins["cluster"]["k3s_image_index_digest"] = "b75eac80"
    with pytest.raises(cluster.IntegrityError, match="must start with sha256:"):
        cluster.k3s_image(pins)


def test_create_cluster_pins_kubeconfig_flags_and_writes_private_kubeconfig(tmp_path):
    runner = FakeRunner(ClusterSim(shared_certs()))
    h = make_harness(runner, tmp_path)
    cluster.prepare_cluster(h, replace=False)
    cluster.create_cluster(h)
    create = next(argv for argv in runner.argvs() if argv[1:3] == ["cluster", "create"])
    validate_argv(create, h.target)
    assert "--kubeconfig-update-default=false" in create
    assert "--kubeconfig-switch-context=false" in create
    assert create[create.index("--api-port") + 1] == "127.0.0.1:random"
    assert create[create.index("--image") + 1] == (
        "rancher/k3s:v1.32.5-k3s1@sha256:"
        "b75eac801bbc91b4584769c840f346683c7740d72f83e630088370f8e1eb2c8a"
    )
    assert not any(argv[1:3] == ["cluster", "delete"] for argv in runner.argvs())
    mode = stat.S_IMODE(h.target.kubeconfig.stat().st_mode)
    assert mode == 0o600 and "kind: Config" in h.target.kubeconfig.read_text()


def test_existing_cluster_fails_without_replace_and_is_untouched(tmp_path):
    runner = FakeRunner(ClusterSim(shared_certs(), existing=True))
    h = make_harness(runner, tmp_path)
    with pytest.raises(cluster.ClusterExists, match="--replace"):
        cluster.prepare_cluster(h, replace=False)
    assert runner.argvs() == [["k3d", "cluster", "list", "-o", "json"]]


def test_existing_cluster_is_replaced_with_replace(tmp_path):
    runner = FakeRunner(ClusterSim(shared_certs(), existing=True))
    h = make_harness(runner, tmp_path)
    cluster.prepare_cluster(h, replace=True)
    cluster.create_cluster(h)
    subcommands = [argv[1:3] for argv in runner.argvs() if argv[0] == "k3d"]
    assert subcommands[:3] == [
        ["cluster", "list"],
        ["cluster", "delete"],
        ["cluster", "create"],
    ]


def test_cluster_list_empty_output_and_delete_result(tmp_path):
    sim = ClusterSim(shared_certs())
    sim.overrides.append((has("list"), ok("")))
    h = make_harness(FakeRunner(sim), tmp_path)
    assert cluster.cluster_exists(h) is False
    assert cluster.delete_cluster(h) is True
    sim.delete_ok = False
    assert cluster.delete_cluster(h) is False


def test_cluster_absent_needs_a_positive_listing(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    assert cluster.cluster_absent(h) is True
    sim.existing = True
    assert cluster.cluster_absent(h) is False
    sim.overrides.append((has("list"), (1, "", "docker down")))
    assert cluster.cluster_absent(h) is False
    sim.overrides.insert(0, (has("list"), ok("not json")))
    assert cluster.cluster_absent(h) is False


# installs


def test_install_stack_verifies_every_digest(tmp_path):
    sim = ClusterSim(shared_certs())
    runner = FakeRunner(sim)
    h = make_harness(runner, tmp_path)
    cluster.install_gateway_api(h)
    cluster.install_traefik(h)
    cluster.install_rollouts(h)
    versions = cluster.client_versions(h)
    assert versions == {"kubectl": "v1.32.13", "helm": "v4.3.3+g0123456"}
    assert cluster.client_mismatches(h, versions) == []
    installs = [argv for argv in runner.argvs() if "upgrade" in argv]
    assert [argv[argv.index("--install") + 1] for argv in installs] == ["traefik"]
    assert all(argv[argv.index("--install") + 2].endswith(".tgz") for argv in installs)
    assert all("--reset-values" in argv for argv in installs)
    assert all("--values" in argv for argv in installs)
    applied = [text for argv, text in runner.calls if "apply" in argv]
    assert any("trafficRouterPlugins" in (text or "") for text in applied)


def test_install_traefik_calls_in_order(tmp_path):
    sim = ClusterSim(shared_certs())
    runner = FakeRunner(sim)
    h = make_harness(runner, tmp_path)
    cluster.install_traefik(h)
    pull = next(argv for argv in runner.argvs() if "pull" in argv)
    assert pull[pull.index("pull") + 1] == "traefik"
    assert pull[pull.index("--repo") + 1] == "https://traefik.github.io/charts"
    assert pull[pull.index("--version") + 1] == "43.3.1"
    upgrade = next(argv for argv in runner.argvs() if "upgrade" in argv)
    assert upgrade[upgrade.index("--namespace") + 1] == "edge"
    assert upgrade[-4:] == ["--reset-values", "--wait", "--timeout", "5m"]
    wait = next(argv for argv in runner.argvs() if "gatewayclass/traefik" in argv)
    assert "--for=condition=Accepted" in wait


def test_gateway_api_experimental_channel_and_unknown_channel(tmp_path):
    pins = fake_pins()
    pins["gateway_api"]["channel"] = "experimental"
    h = make_harness(FakeRunner(ClusterSim(shared_certs())), tmp_path, pins)
    cluster.install_gateway_api(h)
    pins["gateway_api"]["channel"] = "nightly"
    with pytest.raises(cluster.IntegrityError, match="unknown channel nightly"):
        cluster.install_gateway_api(h)


def test_tampered_downloads_and_charts_are_rejected(tmp_path):
    pins = fake_pins()
    pins["argo_rollouts"]["sha256"] = "f" * 64
    h = make_harness(FakeRunner(ClusterSim(shared_certs())), tmp_path, pins)
    with pytest.raises(cluster.IntegrityError, match="argo_rollouts.sha256"):
        cluster.install_rollouts(h)
    pins["traefik"]["chart"]["sha256"] = "f" * 64
    with pytest.raises(cluster.IntegrityError, match="traefik.chart.sha256"):
        cluster.install_traefik(h)
    assert CHARTS["traefik_chart"]


def test_wrong_chart_sha256_fails_before_any_helm_install(tmp_path):
    pins = fake_pins()
    pins["traefik"]["chart"]["sha256"] = "f" * 64
    sim = ClusterSim(shared_certs())
    runner = FakeRunner(sim)
    h = make_harness(runner, tmp_path, pins)
    with pytest.raises(cluster.IntegrityError, match="traefik.chart.sha256"):
        cluster.install_traefik(h)
    assert not any("upgrade" in argv for argv in runner.argvs())


def test_pull_chart_requires_exactly_one_archive(tmp_path):
    sim = ClusterSim(shared_certs())
    sim.overrides.append((has("pull"), ok()))
    h = make_harness(FakeRunner(sim), tmp_path)
    with pytest.raises(cluster.IntegrityError, match="found 0"):
        cluster.pull_chart(h, "traefik.chart")


def test_deploy_base_applies_fixtures_with_runtime_values(tmp_path):
    sim = ClusterSim(shared_certs())
    runner = FakeRunner(sim)
    h = make_harness(runner, tmp_path)
    cluster.deploy_base(
        h,
        {
            "edge_tls_crt": "Y3J0",
            "edge_tls_key": "a2V5",
            "backend_tls_crt": "Yg==",
            "backend_tls_key": "Yg==",
        },
    )
    applied = [text or "" for argv, text in runner.calls if "apply" in argv]
    assert len(applied) == len(cluster.BASE_MANIFESTS)
    assert any('tls.key: "a2V5"' in text for text in applied)
    assert not any(text in " ".join(argv) for argv, text in runner.calls if text)


def test_discovery_helpers_and_failures(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    assert cluster.edge_address(h) == "10.43.0.10"
    assert cluster.node_address(h) == "172.18.0.2"
    assert "enabled" in cluster.netpol_controller_state(h)
    assert cluster.image_digests(h) == {
        "docker.io/traefik/whoami:v1.12.0": "sha256:abc",
        TRAEFIK_IMAGE_ID: TRAEFIK_IMAGE_ID,
    }
    node = {
        "metadata": {
            "annotations": {"k3s.io/node-args": '["server","--disable-network-policy"]'}
        },
        "status": {"addresses": [{"type": "Hostname", "address": "n"}]},
    }
    sim.overrides.append((has("nodes"), ok(json.dumps({"items": [node]}))))
    sim.overrides.append((has("svc"), ok(json.dumps({"items": []}))))
    assert "disabled" in cluster.netpol_controller_state(h)
    with pytest.raises(cluster.WaitTimeout, match="InternalIP"):
        cluster.node_address(h)
    with pytest.raises(cluster.WaitTimeout, match="no Service"):
        cluster.edge_address(h)


def test_image_digests_are_keyed_by_the_pod_spec_image_not_a_bare_id(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    pods = {
        "items": [
            {
                "spec": {
                    "containers": [
                        {"name": "a", "image": "docker.io/x/a:v1"},
                        {"name": "b", "image": "docker.io/x/b:v2"},
                    ]
                },
                "status": {
                    "containerStatuses": [
                        {"name": "a", "image": "sha256:1111", "imageID": "sha256:aa"},
                        {"name": "b", "image": "docker.io/x/b:v2"},
                        {"name": "gone", "image": "sha256:2222", "imageID": "x"},
                    ]
                },
            }
        ]
    }
    sim.overrides.append((has("pods", "-A"), ok(json.dumps(pods))))
    digests = cluster.image_digests(h)
    assert digests == {"docker.io/x/a:v1": "sha256:aa", "docker.io/x/b:v2": ""}
    assert not any(key.startswith("sha256:") for key in digests)


def test_exposure_helpers_read_svclb_and_pending_pods(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    assert cluster.svclb_pods(h) == (0, 0)
    assert cluster.pending_edge_pods(h) == 0
    assert cluster.edge_host_ports(h) == ()
    sim.host_ports = True
    assert cluster.edge_host_ports(h) == (80, 443)
    sim.exposure_type = "LoadBalancer"
    assert cluster.svclb_pods(h) == (1, 1)
    pods = {"items": [{"status": {}}, {"status": {"conditions": [{"type": "Ready"}]}}]}
    sim.overrides.append((has("kube-system"), ok(json.dumps(pods))))
    assert cluster.svclb_pods(h) == (0, 2)
    assert cluster.edge_deployment(h)["metadata"]["name"] == "traefik"
    sim.overrides.append((has("deployment"), ok(json.dumps({"items": []}))))
    with pytest.raises(cluster.WaitTimeout, match="no Deployment"):
        cluster.edge_deployment(h)


def test_edge_service_and_deployment_pick_the_pinned_release(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    other_svc = {
        "metadata": {"name": "traefik-other"},
        "spec": {"clusterIP": "9.9.9.9"},
    }
    pinned_svc = {"metadata": {"name": "traefik"}, "spec": {"clusterIP": "10.43.0.10"}}
    sim.overrides.insert(
        0,
        (
            has("svc", "-l", cluster.EDGE_SELECTOR),
            ok(json.dumps({"items": [other_svc, pinned_svc]})),
        ),
    )
    assert cluster.edge_service(h)["spec"]["clusterIP"] == "10.43.0.10"
    other_deploy = {"metadata": {"name": "traefik-other"}, "spec": {"replicas": 9}}
    pinned_deploy = {"metadata": {"name": "traefik"}, "spec": {"replicas": 2}}
    sim.overrides.insert(
        0,
        (
            has("deployment", "-l", cluster.EDGE_SELECTOR),
            ok(json.dumps({"items": [other_deploy, pinned_deploy]})),
        ),
    )
    assert cluster.edge_deployment(h)["spec"]["replicas"] == 2


def test_edge_service_raises_when_no_selector_match_is_the_pinned_release(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    other_svc = {"metadata": {"name": "traefik-other"}, "spec": {}}
    sim.overrides.insert(
        0,
        (
            has("svc", "-l", cluster.EDGE_SELECTOR),
            ok(json.dumps({"items": [other_svc]})),
        ),
    )
    with pytest.raises(cluster.WaitTimeout, match="no Service"):
        cluster.edge_service(h)


def test_pod_ip_reads_status_pod_ip_and_fails_closed(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    sim.overrides.append(
        (has("pod/probe"), ok(json.dumps({"status": {"podIP": "203.0.113.20"}})))
    )
    assert cluster.pod_ip(h, "cloudflared", "probe") == "203.0.113.20"
    sim.overrides.insert(0, (has("pod/probe"), ok(json.dumps({"status": {}}))))
    with pytest.raises(cluster.WaitTimeout, match="no podIP"):
        cluster.pod_ip(h, "cloudflared", "probe")


def test_edge_image_ids_collect_every_container_status(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    assert cluster.edge_image_ids(h) == [TRAEFIK_IMAGE_ID]
    pods = {
        "items": [
            {"status": {"containerStatuses": [{"imageID": "sha256:a"}, {}]}},
            {"status": {}},
        ]
    }
    selector_match = has("pods", "-l", cluster.EDGE_SELECTOR)
    sim.overrides.insert(0, (selector_match, ok(json.dumps(pods))))
    assert cluster.edge_image_ids(h) == ["sha256:a"]


def test_gateway_conditions_lists_gateway_and_listener_conditions(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    conditions = cluster.gateway_conditions(h)
    assert {
        "type": "Accepted",
        "status": "True",
        "reason": "Accepted",
        "listener": "https",
    } in conditions
    assert any(
        c.get("type") == "Programmed" and c.get("listener") == "https"
        for c in conditions
    )
    sim.overrides.append((has("gateway/edge"), ok(json.dumps({"status": {}}))))
    assert cluster.gateway_conditions(h) == []


def test_no_gateway_label_or_old_install_function_remains():
    gateway_needle = "GATEWAY" + "_LABEL"
    install_needle = "install_agentg" + "ateway"
    sources = Path(__file__).resolve().parents[2] / "scripts"
    tests_dir = Path(__file__).resolve().parent
    for directory in (sources, tests_dir):
        for path in directory.glob("*.py"):
            if path == Path(__file__):
                continue
            text = path.read_text(encoding="utf-8")
            assert gateway_needle not in text, path
            assert install_needle not in text, path


def test_wait_rollout_phase_checks_step(tmp_path):
    sim = ClusterSim(shared_certs())
    h = make_harness(FakeRunner(sim), tmp_path)
    cluster.wait_rollout_phase(h, "apps", "apps", "Healthy")
    sim.rollouts["apps"].trigger("v2")
    cluster.wait_rollout_phase(h, "apps", "apps", "Paused", 1)
    with pytest.raises(cluster.WaitTimeout):
        cluster.wait_rollout_phase(h, "apps", "apps", "Paused", 3)


def test_delete_manifest_ignores_missing_objects(tmp_path):
    runner = FakeRunner(ClusterSim(shared_certs()))
    h = make_harness(runner, tmp_path)
    cluster.delete_manifest(h, "50-networkpolicy.yaml")
    argv, text = runner.calls[-1]
    assert "--ignore-not-found" in argv and "edge-ingress-from-cloudflared" in (
        text or ""
    )
