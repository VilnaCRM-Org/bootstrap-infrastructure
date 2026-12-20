"""Probes and phases of the k3d edge harness against the scripted fake (H-3)."""

from __future__ import annotations

import json
import signal
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import _k8s_edge_spike_phases as phases  # noqa: E402
import _k8s_edge_spike_probes as probes  # noqa: E402
from _k8s_edge_spike_runner import Completed, RunInterrupted  # noqa: E402
from _k8s_edge_spike_verdicts import (  # noqa: E402
    FAIL,
    FINDING,
    FINDING_CERT_DROPPED,
    INCONCLUSIVE,
    NOT_APPLICABLE,
    NOT_TESTED,
    PASS,
    UNSUPPORTED,
    CaseResult,
)
from edge_spike_fakes import (  # noqa: E402
    EDGE_IP,
    PEER_IPS,
    ClusterSim,
    FakeRunner,
    crd_document,
    echo_json,
    has,
    http,
    loop_frame,
    make_harness,
    ok,
    pem_output,
    shared_certs,
)

PEER_IP = PEER_IPS["cloudflared"]


@pytest.fixture()
def sim():
    return ClusterSim(shared_certs())


@pytest.fixture()
def h(sim, tmp_path):
    return make_harness(FakeRunner(sim), tmp_path)


@pytest.fixture()
def state():
    return phases.PhaseState(EDGE_IP, shared_certs(), PEER_IP)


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


def status_chunk(body, *, http_code=200, curl_exit=0):
    """One loop-script chunk as it looks after splitting on the separator."""
    return f"{body}\n{probes.STATUS_MARK} {http_code} {curl_exit}\n"


def test_parse_loop_chunk_classifies_only_clean_200_frames():
    assert probes.parse_loop_chunk(status_chunk("body")) == "body"
    assert probes.parse_loop_chunk(status_chunk("body", http_code=503)) is None
    assert probes.parse_loop_chunk(status_chunk("body", curl_exit=7)) is None
    assert probes.parse_loop_chunk("no status line here") is None
    assert probes.parse_loop_chunk("body\n@@status@@ notanumber 0") is None
    assert probes.parse_loop_chunk("body\n@@status@@ 200") is None


def test_sample_versions_counts_non_200_and_curl_failures_as_errors(h, sim):
    frames = (
        loop_frame(echo_json("v1"))
        + loop_frame(echo_json("v2"), http_code=503)
        + loop_frame("not json")
    )
    sim.overrides.append((has("sh"), ok(frames)))
    counts, errors = probes.sample_versions(
        h, "cloudflared", "http://x/api", "apps.edge-spike.test", 5, probes.echo_version
    )
    # the v2 body answered with HTTP 503, so it counts as an error, never as v2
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
    assert "-w '\\n@@status@@ %{http_code}'" in script
    assert "rc=$?" in script and "printf ' %s\\n@@end@@\\n' \"$rc\"" in script
    assert "error" not in script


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
    sim.proxy_trusted_ips = [f"{PEER_IP}/32"]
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
        (
            has("sh"),
            lambda argv, _input: sim.proxy_raw(
                "cloudflared", argv[-1].replace("sleep", "")
            ),
        )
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
    assert statuses["H7b"] == [NOT_APPLICABLE]
    # Traefik has no strict PROXY mode: the plain-request case is a finding
    assert statuses["H7a"] == [FINDING]
    for criterion in (
        "H2",
        "H3",
        "H4",
        "H5a",
        "H6",
        "H7c",
        "H9",
        "H10",
        "H11",
        "H12",
        "H13",
    ):
        assert set(statuses[criterion]) == {PASS}, (criterion, results[criterion])
    assert sim.exposure_type == "ClusterIP" and not sim.proxy_trusted_ips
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
    warmup = next(line for line in result.evidence if line.startswith("warm-up:"))
    assert warmup == ("warm-up: INCONCLUSIVE (no HTTP 200 within 90s: last timeout)")


def test_website_warmup_waits_out_the_startup_503_window(h, sim, state):
    sim.website_not_ready_reads = 2
    result = phases.phase_website(h, state)["H6"]
    assert result.status == PASS
    warmup = next(line for line in result.evidence if line.startswith("warm-up:"))
    assert warmup == "warm-up: PASS (HTTP 200 after 6.0s)"


def test_website_warmup_times_out_but_the_real_checks_still_run_and_fail(h, sim, state):
    sim.website_not_ready_reads = 10_000
    result = phases.phase_website(h, state)["H6"]
    warmup = next(line for line in result.evidence if line.startswith("warm-up:"))
    assert warmup == "warm-up: INCONCLUSIVE (no HTTP 200 within 90s: last 503)"
    apex = next(line for line in result.evidence if line.startswith("apex:"))
    assert apex == "apex: FAIL (HTTP 503)"
    assert result.status == FAIL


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


def test_alias_control_probe_failure_is_inconclusive(h, sim, state):
    sim.overrides.append((has(phases.BACKEND_DIRECT_URL), http("down", 503)))
    result = phases.phase_headers(h, state)["H4"]
    assert result.status == INCONCLUSIVE
    assert any(
        "forged alias headers: INCONCLUSIVE (no control echo)" in line
        for line in result.evidence
    )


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


def test_weight_100_step_settles_after_a_brief_data_plane_lag(h, sim, state):
    """Live evidence: the route already read weight 100 but a couple of the
    first requests still answered from stable. ``lag_reads`` reproduces that
    by making the next two data-plane reads see the pre-promotion state."""
    sim.rollouts["apps"].lag_reads = 2
    cases = phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")
    step = next(case for case in cases if case.name == "weight 100")
    assert step.status == PASS
    assert step.detail == "v2=200 of 200, accepted 200..200; settled after 4.0s"


def test_weight_100_step_fails_honestly_when_the_lag_never_settles(h, sim, state):
    sim.rollouts["apps"].lag_reads = 10_000
    cases = phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")
    step = next(case for case in cases if case.name == "weight 100")
    assert step.status == FAIL
    assert step.detail == (
        "v2=100 of 200, accepted 200..200; settle timed out after 60.0s"
    )


def test_abort_settles_after_a_brief_data_plane_lag(h, sim, state):
    sim.rollouts["apps"].lag_reads = 2
    result = phases.abort_case(h, state, phases.APPS_ROLLOUT, "v3", "v1")
    assert result.status == PASS
    assert result.detail == "v1=200 of 200; v3=0 after abort; settled after 4.0s"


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
    assert (
        "weight 25: FAIL (HTTPRoute canary weight not found; settled after 5.0s)"
        in result.evidence
    )


def test_canary_cases_wait_failure_keeps_the_fail_case_and_adds_interrupted(
    h, sim, state
):
    route = {"spec": {"rules": [{"backendRefs": [{"name": "apps-stable"}]}]}}
    sim.overrides.append((has("httproute/apps"), ok(json.dumps(route))))
    calls = {"n": 0}

    def fail_second_rollout_read(argv, _input):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("apiserver unreachable")
        return ok(json.dumps({"status": {"phase": "Paused", "currentStepIndex": 1}}))

    sim.overrides.append((has("get", "rollout/apps"), fail_second_rollout_read))
    cases = phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")
    assert cases[0].name == "weight 25" and cases[0].status == FAIL
    assert cases[-1].name == "weight 50" and cases[-1].status == INCONCLUSIVE
    assert "interrupted: apiserver unreachable" in cases[-1].detail
    assert len(cases) == 2


def test_canary_cases_sampling_failure_keeps_the_fail_case_and_adds_interrupted(
    h, sim, state
):
    """The route lookup and the version sampling share the wait/promote boundary.

    A ``ProbeError`` from the 50-step sampling must not crash the drive: the
    already-measured 25 FAIL case is kept and an INCONCLUSIVE case is added
    for the step that was interrupted.
    """
    route = {"spec": {"rules": [{"backendRefs": [{"name": "apps-stable"}]}]}}
    sim.overrides.append((has("httproute/apps"), ok(json.dumps(route))))
    calls = {"n": 0}

    def fail_second_sample(argv, _input):
        calls["n"] += 1
        if calls["n"] == 2:
            return 137, "", "killed"
        return sim.loop(argv[-1])

    sim.overrides.append((has("sh"), fail_second_sample))
    cases = phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")
    assert cases[0].name == "weight 25" and cases[0].status == FAIL
    assert cases[-1].name == "weight 50" and cases[-1].status == INCONCLUSIVE
    assert "interrupted: request loop failed: exit 137" in cases[-1].detail
    assert len(cases) == 2


def test_canary_cases_promote_failure_keeps_the_fail_case_and_adds_interrupted(
    h, sim, state
):
    route = {"spec": {"rules": [{"backendRefs": [{"name": "apps-stable"}]}]}}
    sim.overrides.append((has("httproute/apps"), ok(json.dumps(route))))

    def explode(_argv, _input):
        raise RuntimeError("rollout controller unavailable")

    sim.overrides.append(
        (lambda argv: any("pauseConditions" in item for item in argv), explode)
    )
    cases = phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")
    assert cases[0].name == "weight 25" and cases[0].status == FAIL
    assert cases[-1].name == "weight 50" and cases[-1].status == INCONCLUSIVE
    assert "interrupted: rollout controller unavailable" in cases[-1].detail
    assert len(cases) == 2


def test_canary_cases_final_wait_failure_adds_an_after_promotion_case(h, sim, state):
    def fail_once_healthy(argv, _input):
        current = sim.rollouts["apps"]
        if current.phase == "Healthy":
            raise RuntimeError("apiserver flaked")
        status = {"phase": current.phase, "currentStepIndex": current.step}
        return ok(json.dumps({"status": status}))

    sim.overrides.append((has("get", "rollout/apps"), fail_once_healthy))
    cases = phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")
    assert [case.name for case in cases] == [
        "weight 25",
        "weight 50",
        "weight 100",
        "after promotion",
    ]
    assert cases[-1].status == INCONCLUSIVE
    assert "interrupted: apiserver flaked" in cases[-1].detail


def test_canary_cases_reraises_run_interrupted(h, sim, state):
    def interrupt(_argv, _input):
        raise RunInterrupted(signal.SIGTERM)

    sim.overrides.append(
        (lambda argv: any("pauseConditions" in item for item in argv), interrupt)
    )
    with pytest.raises(RunInterrupted):
        phases.canary_cases(h, state, phases.APPS_ROLLOUT, "v2", "v1")


def test_phase_apps_weights_keeps_canary_cases_when_abort_raises(h, sim, state):
    sim.overrides.append(
        (lambda argv: '{"status": {"abort": true}}' in argv, (1, "", "controller busy"))
    )
    result = phases.phase_apps_weights(h, state)["H2"]
    assert result.status == INCONCLUSIVE
    names = [line.split(":")[0] for line in result.evidence]
    assert names == ["weight 25", "weight 50", "weight 100", "after promotion", "abort"]
    abort_line = result.evidence[-1]
    assert "interrupted: " in abort_line and "controller busy" in abort_line


def test_canary_drive_interrupted_detects_only_the_interrupted_shape():
    assert phases.canary_drive_interrupted([]) is False
    assert phases.canary_drive_interrupted([CaseResult("x", PASS, "d")]) is False
    stalled = CaseResult("x", INCONCLUSIVE, "no requests ran")
    assert phases.canary_drive_interrupted([stalled]) is False
    interrupted = CaseResult("x", INCONCLUSIVE, "interrupted: boom")
    assert phases.canary_drive_interrupted([stalled, interrupted]) is True


def test_phase_apps_weights_skips_abort_when_the_canary_drive_was_interrupted(
    h, sim, state
):
    route = {"spec": {"rules": [{"backendRefs": [{"name": "apps-stable"}]}]}}
    sim.overrides.append((has("httproute/apps"), ok(json.dumps(route))))
    calls = {"n": 0}

    def fail_second_rollout_read(argv, _input):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("apiserver unreachable")
        return ok(json.dumps({"status": {"phase": "Paused", "currentStepIndex": 1}}))

    sim.overrides.append((has("get", "rollout/apps"), fail_second_rollout_read))

    def abort_must_not_run(_argv, _input):
        raise AssertionError(
            "abort_case must not run after an interrupted canary drive"
        )

    sim.overrides.append(
        (lambda argv: '{"status": {"abort": true}}' in argv, abort_must_not_run)
    )
    result = phases.phase_apps_weights(h, state)["H2"]
    names = [line.split(":")[0] for line in result.evidence]
    assert names == ["weight 25", "weight 50", "abort"]
    assert "skipped: canary drive interrupted" in result.evidence[-1]


def test_phase_apps_weights_reraises_run_interrupted_from_abort(h, sim, state):
    def interrupt(_argv, _input):
        raise RunInterrupted(signal.SIGINT)

    sim.overrides.append(
        (lambda argv: '{"status": {"abort": true}}' in argv, interrupt)
    )
    with pytest.raises(RunInterrupted):
        phases.phase_apps_weights(h, state)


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


def test_passthrough_unknown_sni_with_a_non_backend_certificate_is_a_finding(
    h, sim, state
):
    edge_cert = shared_certs().edge_v1[0]
    sim.overrides.append(
        (
            lambda argv: any("nomatch.edge-spike.test:8444" in item for item in argv),
            ok(pem_output(edge_cert)),
        )
    )
    result = phases.phase_passthrough(h, state)["H7c"]
    assert result.status == FINDING
    unmatched = next(line for line in result.evidence if line.startswith("unknown"))
    assert "edge-spike-edge-v1" in unmatched


def test_schema_keys_walks_properties_and_items():
    schema = {"properties": {"a": {"items": {"properties": {"proxyProtocol": {}}}}}}
    assert phases.schema_keys(schema) == {"a", "proxyProtocol"}
    assert phases.schema_keys(None) == set()


def test_proxy_source_seen_branches():
    assert phases.proxy_source_seen(probes.Outcome("error")) is None
    assert phases.proxy_source_seen(probes.Outcome("ok", 200, "not json")) is None
    body = echo_json("v1", {"X-Real-Ip": ["203.0.113.77:1"]})
    seen = phases.proxy_source_seen(probes.Outcome("ok", 200, body))
    assert seen == "203.0.113.77:1"


def test_proxy_phase_unsupported_and_unexposed_source(h, sim, state):
    sim.overrides.append(
        (has("crd"), ok(json.dumps(crd_document({"proxyProtocol": {}}))))
    )
    rejected = [(lambda argv: "upgrade" in argv, (1, "", "denied"))]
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
    assert result["H7a"].evidence[2].startswith("untrusted source: INCONCLUSIVE")


def test_proxy_phase_reverts_the_overlay_on_error(h, sim, state):
    sim.overrides.append((has("sh"), (0, "", "")))
    sim.overrides.append((has("exec"), explode))
    with pytest.raises(RuntimeError):
        phases.phase_proxy(h, state)
    assert not sim.proxy_trusted_ips


def exposure_result(h, state):
    """H9 and H10 as two separate ``PHASES`` entries, merged for assertions."""
    return {**phases.phase_h9(h, state), **phases.phase_h10(h, state)}


def test_exposure_when_switches_are_rejected(h, sim, state):
    sim.overrides.append((has("upgrade"), (1, "", "invalid")))
    result = exposure_result(h, state)
    assert result["H9"].status == INCONCLUSIVE and result["H10"].status == UNSUPPORTED


def test_set_exposure_returns_none_when_helm_refuses(h, sim):
    sim.overrides.append((has("upgrade"), (1, "", "invalid")))
    assert phases.set_exposure(h, "hostport") is None


def h10_lines(result):
    return {line.split(":")[0]: line for line in result["H10"].evidence}


def test_switches_are_isolated_through_clusterip_and_wait_for_svclb(h, sim, state):
    sim.svclb_linger = 3  # live: svclb pods outlive the LoadBalancer switch
    result = exposure_result(h, state)
    lines = h10_lines(result)
    assert result["H10"].status == PASS, result["H10"].evidence
    assert "svclb 0/0 ready" in lines["hostPort"]
    assert "Service ClusterIP" in lines["hostPort"]
    assert "0 pending edge pods, hostPorts 80,443" in lines["hostPort"]
    local = lines["ServiceLB externalTrafficPolicy Local"]
    assert "externalTrafficPolicy Local, svclb 1/1 ready" in local
    assert local.endswith("hostPorts none)")
    assert sim.exposure_history == [
        "base",
        "loadbalancer",
        "base",
        "hostport",
        "base",
        "lb-local",
        "base",
    ]
    rollouts = [argv for argv in h.runner.argvs() if "rollout" in argv]
    assert all("deployment/traefik" in argv for argv in rollouts)


def test_switch_with_lingering_svclb_is_inconclusive_not_probed(h, sim, state):
    sim.svclb_linger = 10_000
    result = exposure_result(h, state)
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
    result = phases.phase_h10(h, state)
    lines = h10_lines(result)
    assert "switch not in effect: hostPorts none" in lines["hostPort"]
    assert result["H10"].status == INCONCLUSIVE


def test_h9_with_a_wrong_service_type_is_inconclusive(h, sim, state):
    sim.overrides.append(
        (
            has("svc"),
            ok(
                json.dumps(
                    {
                        "items": [
                            {
                                "metadata": {"name": "traefik"},
                                "spec": {"clusterIP": EDGE_IP},
                            }
                        ]
                    }
                )
            ),
        )
    )
    result = phases.phase_h9(h, state)
    assert result["H9"].status == INCONCLUSIVE
    assert "switch not in effect: Service type " in result["H9"].evidence[0]
    assert "control Service type " in result["H9"].evidence[0]


def test_phase_h10_final_reset_failure_is_not_swallowed(h, sim, state):
    """H10's boundary (caught by run_phase) includes its final reset to base."""
    calls = {"n": 0}

    def fail_fifth_upgrade(argv, _input_text):
        calls["n"] += 1
        # 1-2: hostPort (reset, switch); 3-4: lb-local (reset, switch); 5: final reset.
        if calls["n"] == 5:
            raise RuntimeError("apiserver unreachable")
        return sim.helm(list(argv[5:]))

    sim.overrides.append((has("upgrade"), fail_fifth_upgrade))
    with pytest.raises(RuntimeError, match="apiserver unreachable"):
        phases.phase_h10(h, state)


def test_h4_forged_with_cf_connecting_ip_sends_exact_header_pairs(h, state):
    case = phases.HEADER_CASES["H4"][0]
    assert case.name == "forged with CF-Connecting-IP"
    phases.header_case_result(h, state, case, None)
    argv = h.runner.argvs()[-1]
    pairs = [argv[index + 1] for index, item in enumerate(argv[:-1]) if item == "-H"]
    assert pairs == [
        f"Host: {phases.APPS_HOST}",
        "CF-Connecting-IP: 203.0.113.20",
        "X-Real-IP: 198.51.100.1",
        "x-REAL-ip: 198.51.100.4",
        "X-Forwarded-For: 198.51.100.2",
        "x-forwarded-for: 198.51.100.5, 198.51.100.6",
        "Forwarded: for=198.51.100.3",
        'FORWARDED: for="[2001:db8::bad]"',
    ]


def test_make_certs_uses_distinct_edge_certificates():
    certs = shared_certs()
    assert certs.edge_v1[0] != certs.edge_v2[0]
    assert phases.request_headers(phases.HEADER_CASES["H3"][2]) == []
