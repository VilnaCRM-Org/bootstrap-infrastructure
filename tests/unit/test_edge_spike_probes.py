"""Probes and phases of the k3d edge harness against the scripted fake (H-3)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _k8s_edge_spike_phases as phases  # noqa: E402
import _k8s_edge_spike_probes as probes  # noqa: E402
from _k8s_edge_spike_runner import Completed  # noqa: E402
from _k8s_edge_spike_verdicts import (  # noqa: E402
    FAIL,
    FINDING,
    FINDING_CERT_DROPPED,
    INCONCLUSIVE,
    NOT_TESTED,
    PASS,
    UNSUPPORTED,
)
from edge_spike_fakes import (  # noqa: E402
    EDGE_IP,
    ClusterSim,
    FakeRunner,
    crd_document,
    echo_json,
    has,
    http,
    make_harness,
    ok,
    shared_certs,
)


@pytest.fixture()
def sim():
    return ClusterSim(shared_certs())


@pytest.fixture()
def h(sim, tmp_path):
    return make_harness(FakeRunner(sim), tmp_path)


@pytest.fixture()
def state():
    return phases.PhaseState(EDGE_IP, shared_certs())


def explode(_argv, _input):
    raise RuntimeError("probe pod vanished")


def completed(code=0, out=""):
    return Completed(("kubectl",), code, out, "")


# probe parsing


def test_http_outcome_parsing():
    assert probes.http_outcome(completed(28)).kind == "timeout"
    assert probes.http_outcome(completed(7)).kind == "refused"
    assert probes.http_outcome(completed(35)).kind == "tls_error"
    assert probes.http_outcome(completed(1)).kind == "error"
    assert probes.http_outcome(completed(0, "body")).kind == "error"
    assert probes.http_outcome(completed(0, "body\n@@status@@abc")).kind == "error"
    outcome = probes.http_outcome(completed(0, "body\n@@status@@404"))
    assert (outcome.kind, outcome.status, outcome.body) == ("ok", 404, "body")


def test_http_probe_argv_runs_curl_in_the_probe_pod(h):
    runner = h.runner
    probes.http_probe(
        h, "cloudflared", f"http://{EDGE_IP}/", host="www.edge-spike.test", head=True
    )
    probes.http_probe(h, "other", "http://control.other.svc.cluster.local/api")
    first, second = runner.argvs()[-2:]
    assert first[5:10] == ["-n", "cloudflared", "exec", "probe", "--"]
    assert (
        first[10] == "curl" and "-I" in first and "Host: www.edge-spike.test" in first
    )
    assert "-I" not in second and not any(item.startswith("Host:") for item in second)


def test_parse_echo_variants():
    assert probes.parse_echo("not json") is None
    assert probes.parse_echo("[1]") is None
    echo = probes.parse_echo(
        json.dumps({"name": "v1", "headers": {"X-Real-Ip": ["a"], "X-One": "b"}})
    )
    assert echo is not None and echo.headers == {"x-real-ip": ["a"], "x-one": ["b"]}
    bare = probes.parse_echo(json.dumps({"headers": None}))
    assert bare is not None and (bare.name, bare.headers) == ("", {})
    merged = probes.parse_echo(json.dumps({"headers": {"X-A": ["1"], "x-a": ["2"]}}))
    assert merged is not None and merged.headers == {"x-a": ["1", "2"]}


def test_versions_classifiers():
    assert probes.echo_version(echo_json("v2")) == "v2"
    assert probes.echo_version(echo_json("")) is None
    assert probes.echo_version("error") is None
    assert probes.website_version("<p>version=v3</p>") == "v3"
    assert probes.website_version("nope") is None
    assert phases.hijack_version("Name: other-control") == "hijack"


def test_sample_versions_counts_errors_and_short_output(h, sim):
    sim.overrides.append(
        (has("sh"), ok(echo_json("v1") + "\n@@end@@\nerror\n@@end@@\n"))
    )
    counts, errors = probes.sample_versions(
        h, "cloudflared", "http://x/api", "apps.edge-spike.test", 5, probes.echo_version
    )
    assert counts == {"v1": 1} and errors == 4
    sim.overrides.insert(0, (has("sh"), (137, "", "killed")))
    with pytest.raises(probes.ProbeError, match="exit 137"):
        probes.sample_versions(
            h,
            "cloudflared",
            "http://x/api",
            "apps.edge-spike.test",
            5,
            probes.echo_version,
        )


def test_loop_script_opens_a_new_connection_per_request(h):
    script = probes.loop_script(h, "http://10.43.0.10/api", "apps.edge-spike.test", 200)
    assert "-lt 200" in script and "curl -sS --max-time 5" in script


def test_certificate_and_proxy_probe_failures(h, sim):
    sim.overrides.append((has("sh"), (1, "", "nc failed")))
    sim.overrides.append((has("%{certs}"), (60, "", "bad cert")))
    outcome, certificate = probes.certificate_probe(h, "cloudflared", "a", 443, EDGE_IP)
    assert outcome.kind == "tls_error" and certificate is None
    outcome, head = probes.proxy_probe(
        h, "cloudflared", EDGE_IP, "apps.edge-spike.test", "203.0.113.77"
    )
    assert outcome.kind == "error" and head == ""


def test_proxy_probe_keeps_stdin_open_and_returns_the_raw_head(h, sim):
    outcome, head = probes.proxy_probe(
        h, "cloudflared", EDGE_IP, "apps.edge-spike.test", "203.0.113.77"
    )
    script = h.runner.argvs()[-1][-1]
    assert script.startswith("(printf '") and "; sleep 3) | nc -w 5 " in script
    assert outcome.http_ok and head.startswith("HTTP/1.1 200 OK")
    long_body = "HTTP/1.1 200 OK\r\n\r\n{" + "x" * 500 + "}"
    sim.overrides.append((has("sh"), (1, long_body, "nc: timeout")))
    outcome, head = probes.proxy_probe(
        h, "cloudflared", EDGE_IP, "apps.edge-spike.test", "203.0.113.77"
    )
    assert outcome.kind == "ok" and len(head) == 200  # nc exit code ignored


def test_live_nc_without_open_stdin_got_no_response(h, sim):
    sim.overrides.append(
        (has("sh"), lambda argv, _input: sim.proxy_raw(argv[-1].replace("sleep", "")))
    )
    outcome, head = probes.proxy_probe(
        h, "cloudflared", EDGE_IP, "apps.edge-spike.test", "203.0.113.77"
    )
    assert outcome.kind == "error" and head == ""


def test_proxy_v2_header_layout():
    header = probes.proxy_v2_header("203.0.113.77", "10.43.0.10", 40000, 80)
    assert header[:12] == b"\r\n\r\n\x00\r\nQUIT\n"
    assert header[12:16] == bytes([0x21, 0x11, 0x00, 0x0C])
    assert header[16:20] == bytes([203, 0, 113, 77]) and header[-2:] == (80).to_bytes(
        2, "big"
    )
    assert probes.octal_escape(b"\x00A") == "\\000\\101"


def test_parse_raw_http():
    assert probes.parse_raw_http("garbage").kind == "error"
    assert probes.parse_raw_http("HTTP/1.1 400 Bad Request\r\n\r\n").body == ""
    outcome = probes.parse_raw_http('HTTP/1.1 200 OK\r\n\r\n{"a": 1}')
    assert outcome.http_ok and outcome.body == '{"a": 1}'


# phases on a well-behaved cluster


def test_happy_phases_pass(h, sim, state):
    results = {}
    for _criteria, phase in phases.PHASES:
        for criterion, result in phase(h, state).items():
            results.setdefault(criterion, []).append(result)
    statuses = {
        key: [result.status for result in value] for key, value in results.items()
    }
    assert statuses["H5b"] == [FINDING]
    assert statuses["H7b"] == [UNSUPPORTED]
    for criterion in (
        "H2",
        "H3",
        "H4",
        "H5a",
        "H6",
        "H7a",
        "H7c",
        "H9",
        "H10",
        "H11",
        "H12",
        "H13",
    ):
        assert set(statuses[criterion]) == {PASS}, (criterion, results[criterion])
    assert sim.params == "edge-clusterip" and not sim.proxy
    assert "NetworkPolicy controller enabled" in " ".join(results["H5a"][0].evidence)
    h5a = results["H5a"][0].evidence[0]
    for probe in (
        "pre-policy other to edge HTTP 200",
        "own-namespace control HTTP 200",
        "post-policy other to edge timeout",
        "cloudflared to edge HTTP 200",
    ):
        assert probe in h5a
    assert "pre-policy other to backend HTTP 200" in results["H13"][0].evidence[0]
    h9 = results["H9"][0].evidence
    assert h9[0].startswith("ClusterIP: PASS (closed: refused")
    assert "control: HTTP 404, TLS handshake ok" in h9[0]
    assert h9[1].startswith("ClusterIP state: Service ClusterIP")
    assert h9[2].startswith("control state: Service LoadBalancer")
    assert "None" not in " ".join(results["H10"][0].evidence)


def test_header_phase_records_not_validated_findings(h, state):
    result = phases.phase_headers(h, state)
    assert result["H3"].status == PASS
    assert any("does not validate" in item for item in result["H3"].findings)


# phase failure branches


def test_website_case_inconclusive_and_page_mismatch(h, sim, state):
    sim.overrides.append((has("Host: edge-spike.test"), (28, "", "")))
    sim.overrides.append((has("Host: www.edge-spike.test:80"), http("other page")))
    result = phases.phase_website(h, state)["H6"]
    assert result.status == FAIL
    assert any(line.startswith("apex: INCONCLUSIVE") for line in result.evidence)


def test_hijack_with_failed_samples_is_inconclusive(h, sim, state):
    sim.overrides.append((has("sh"), ok("error\n@@end@@\n" * 20)))
    result = phases.hijack_case(h, state)
    assert result.status == INCONCLUSIVE and "errors=20" in result.detail


def test_hijack_accepted_route_fails(h, sim, state):
    accepted = {
        "status": {
            "parents": [{"conditions": [{"type": "Accepted", "status": "True"}]}]
        }
    }
    sim.overrides.append((has("httproute/website-hijack"), ok(json.dumps(accepted))))
    assert phases.hijack_case(h, state).status == FAIL
    assert phases.route_accepted({}) is False


def test_missing_echo_responses_are_inconclusive(h, sim, state):
    sim.overrides.append((has("Host: apps.edge-spike.test"), http("down", 503)))
    assert phases.phase_headers(h, state)["H4"].status == INCONCLUSIVE
    assert phases.phase_bypass(h, state)["H5b"].status == INCONCLUSIVE


def test_canary_route_weight_lookup(h, sim):
    spec = phases.APPS_ROLLOUT
    assert phases.canary_route_weight(h, spec) == 0
    route = {"spec": {"rules": [{"backendRefs": [{"name": "apps-canary"}]}, {}]}}
    sim.overrides.append((has("httproute/apps"), ok(json.dumps(route))))
    assert phases.canary_route_weight(h, spec) == 1
    sim.overrides.insert(0, (has("httproute/apps"), ok(json.dumps({"spec": {}}))))
    assert phases.canary_route_weight(h, spec) is None
    split = {
        "spec": {
            "rules": [
                {"backendRefs": [{"name": "apps-stable", "weight": 93}]},
                {"backendRefs": [{"name": "apps-canary", "weight": 7}]},
            ]
        }
    }
    sim.overrides.insert(0, (has("httproute/apps"), ok(json.dumps(split))))
    assert phases.canary_route_weight(h, spec) == 7


def test_stuck_weight_after_abort_fails(h, sim, state):
    def stuck(argv, _input):
        sim.rollouts["apps"].phase = "Degraded"
        return ok()

    sim.overrides.append((lambda argv: '{"status": {"abort": true}}' in argv, stuck))
    result = phases.abort_case(h, state, phases.APPS_ROLLOUT, "v3", "v1")
    assert result.status == FAIL and "canary weight 50" in result.detail


def test_paused_step_without_route_weight_fails(h, sim, state):
    route = {"spec": {"rules": [{"backendRefs": [{"name": "apps-stable"}]}]}}
    sim.overrides.append((has("httproute/apps"), ok(json.dumps(route))))
    result = phases.phase_apps_weights(h, state)["H2"]
    assert result.status == FAIL
    assert "weight 25: FAIL (HTTPRoute canary weight not found)" in result.evidence


def test_restart_phase_without_deployment_or_pdb(h, sim, state):
    sim.overrides.append((has("pdb"), ok(json.dumps({"items": []}))))
    assert phases.pdb_min_available(h) is None
    sim.overrides.append((has("deployment"), ok(json.dumps({"items": []}))))
    with pytest.raises(phases.WaitTimeout, match="no Deployment"):
        phases.phase_restart(h, state)


def test_tls_phase_without_certificate_and_without_rotation(h, sim, state):
    sim.overrides.append((has("%{certs}"), (35, "", "")))
    assert phases.served_fingerprint(h, state) == (None, [])
    result = phases.phase_tls(h, state)["H12"]
    assert result.status == FAIL
    assert any("rotation: INCONCLUSIVE" in line for line in result.evidence)


def test_listener_error_reports_only_error_conditions_of_https(h, sim):
    gateway = {
        "status": {
            "listeners": [
                {
                    "name": "http",
                    "conditions": [{"type": "Programmed", "status": "False"}],
                },
                {
                    "name": "https",
                    "conditions": [
                        {"type": "Programmed", "status": "True"},
                        {
                            "type": "Conflicted",
                            "status": "False",
                            "reason": "NoConflicts",
                        },
                    ],
                },
            ]
        }
    }
    sim.overrides.append((has("gateway/edge"), ok(json.dumps(gateway))))
    conditions = phases.https_listener_conditions(h)
    assert phases.listener_error(conditions) is None  # healthy: Conflicted=False
    assert phases.describe_conditions(conditions) == (
        "Programmed=True, Conflicted=False (NoConflicts)"
    )
    conflicted = [{"type": "Conflicted", "status": "True", "reason": "PortConflict"}]
    assert phases.listener_error(conflicted) == "Conflicted=True PortConflict"
    broken = conditions + [
        {"type": "ResolvedRefs", "status": "False"},
        {"type": "Accepted", "status": "False", "reason": "Invalid"},
    ]
    assert phases.listener_error(broken) == (
        "ResolvedRefs=False; Accepted=False Invalid"
    )
    sim.overrides.insert(0, (has("gateway/edge"), ok(json.dumps({}))))
    assert phases.https_listener_conditions(h) == []


def test_healthy_sim_listener_has_conflicted_false_and_no_error(h):
    conditions = phases.https_listener_conditions(h)
    assert {"type": "Conflicted", "status": "False", "reason": "NoConflicts"} in (
        conditions
    )
    assert phases.listener_error(conditions) is None


def test_tls_phase_polls_for_a_late_resolved_refs_condition(h, sim, state):
    sim.condition_lag = 4
    result = phases.phase_tls(h, state)["H12"]
    assert result.status == PASS, result.evidence
    malformed = next(line for line in result.evidence if line.startswith("malformed"))
    assert "ResolvedRefs=False (InvalidCertificateRef)" in malformed
    assert "Conflicted=False" in malformed and "TLS handshake ok" in malformed


def test_tls_phase_without_any_listener_condition_fails_after_a_bounded_wait(
    h, sim, state
):
    sim.condition_lag = 10_000
    result = phases.phase_tls(h, state)["H12"]
    assert result.status == FAIL
    assert any("no Gateway or listener condition" in line for line in result.evidence)


def test_tls_phase_listener_that_drops_the_certificate_is_a_finding(h, sim, state):
    sim.malformed_drops = True
    result = phases.phase_tls(h, state)["H12"]
    assert result.status == FINDING and result.findings == [FINDING_CERT_DROPPED]
    malformed = next(line for line in result.evidence if line.startswith("malformed"))
    assert "after malformed: tls_error: exit 35, fingerprint none" in malformed


def test_passthrough_without_certificate(h, sim, state):
    sim.overrides.append((has("%{certs}"), (35, "", "")))
    result = phases.phase_passthrough(h, state)["H7c"]
    assert result.status == FAIL


def test_schema_keys_walks_properties_and_items():
    schema = {"properties": {"a": {"items": {"properties": {"proxyProtocol": {}}}}}}
    assert phases.schema_keys(schema) == {"a", "proxyProtocol"}
    assert phases.schema_keys(None) == set()


def test_proxy_phase_unsupported_and_unexposed_source(h, sim, state):
    sim.overrides.append(
        (has("crd"), ok(json.dumps(crd_document({"proxyProtocol": {}}))))
    )
    rejected = [(lambda argv: "apply" in argv, (1, "", "denied"))]
    sim.overrides[:0] = rejected
    result = phases.phase_proxy(h, state)
    assert result["H7a"].status == UNSUPPORTED and result["H7b"].status == INCONCLUSIVE
    sim.overrides.remove(rejected[0])
    sim.overrides.append((has("sh"), ok("HTTP/1.1 503 Unavailable\r\n\r\n")))
    result = phases.phase_proxy(h, state)
    assert result["H7a"].status == FAIL
    assert (
        "first bytes 'HTTP/1.1 503 Unavailable\\r\\n\\r\\n'"
        in (result["H7a"].evidence[0])
    )
    assert result["H7a"].evidence[1].startswith(f"strict without header: {NOT_TESTED}")


def test_proxy_phase_deletes_switch_on_error(h, sim, state):
    sim.overrides.append((has("sh"), (0, "", "")))
    sim.overrides.append((has("exec"), explode))
    with pytest.raises(RuntimeError):
        phases.phase_proxy(h, state)
    assert not sim.proxy


def test_exposure_when_switches_are_rejected(h, sim, state):
    sim.overrides.append((has("patch", "gateway"), (1, "", "invalid")))
    result = phases.phase_exposure(h, state)
    assert result["H9"].status == INCONCLUSIVE and result["H10"].status == UNSUPPORTED


def test_set_parameters_waits_for_programmed(h, sim):
    sim.overrides.append((has("wait", "gateway/edge"), (1, "", "timeout")))
    assert phases.set_parameters(h, "edge-hostport") is None


def h10_lines(result):
    return {line.split(":")[0]: line for line in result["H10"].evidence}


def test_switches_are_isolated_through_clusterip_and_wait_for_svclb(h, sim, state):
    sim.svclb_linger = 3  # live: svclb pods outlive the LoadBalancer switch
    result = phases.phase_exposure(h, state)
    lines = h10_lines(result)
    assert result["H10"].status == PASS, result["H10"].evidence
    assert "svclb 0/0 ready" in lines["hostPort"]
    assert "Service ClusterIP" in lines["hostPort"]
    assert "0 pending edge pods, hostPorts 80,443" in lines["hostPort"]
    local = lines["ServiceLB externalTrafficPolicy Local"]
    assert "externalTrafficPolicy Local, svclb 1/1 ready" in local
    assert local.endswith("hostPorts none)")
    patched = [
        json.loads(argv[argv.index("-p") + 1])["spec"]["infrastructure"][
            "parametersRef"
        ]["name"]
        for argv in h.runner.argvs()
        if "patch" in argv and "gateway" in argv
    ]
    assert patched == [
        "edge-clusterip",
        "edge-loadbalancer",
        "edge-clusterip",
        "edge-hostport",
        "edge-clusterip",
        "edge-lb-local",
        "edge-clusterip",
    ]
    rollouts = [argv for argv in h.runner.argvs() if "rollout" in argv]
    assert all("deployment/edge" in argv for argv in rollouts)


def test_switch_with_lingering_svclb_is_inconclusive_not_probed(h, sim, state):
    sim.svclb_linger = 10_000
    result = phases.phase_exposure(h, state)
    lines = h10_lines(result)
    assert result["H10"].status == INCONCLUSIVE
    assert "switch not in effect: 1 svclb pods present" in lines["hostPort"]
    assert "1 pending edge pods" in lines["hostPort"]
    assert result["H9"].status == PASS  # closed state was measured before LB


def test_hostport_switch_without_host_ports_is_inconclusive(h, sim, state):
    pod = {"metadata": {"uid": "u1"}, "status": {"phase": "Running"}}
    sim.overrides.append(
        (
            lambda argv: "pods" in argv and "edge" in argv,
            ok(json.dumps({"items": [pod]})),
        )
    )
    result = phases.phase_exposure(h, state)
    lines = h10_lines(result)
    assert "switch not in effect: hostPorts none" in lines["hostPort"]
    assert result["H10"].status == INCONCLUSIVE


def test_h9_with_a_wrong_service_type_is_inconclusive(h, sim, state):
    sim.overrides.append(
        (has("svc"), ok(json.dumps({"items": [{"spec": {"clusterIP": EDGE_IP}}]})))
    )
    result = phases.phase_exposure(h, state)
    assert result["H9"].status == INCONCLUSIVE
    assert "switch not in effect: Service type " in result["H9"].evidence[0]
    assert "control Service type " in result["H9"].evidence[0]


def test_make_certs_uses_distinct_edge_certificates():
    certs = shared_certs()
    assert certs.edge_v1[0] != certs.edge_v2[0]
    assert phases.request_headers(phases.HEADER_CASES["H3"][2]) == []
