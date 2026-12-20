"""Verdict rules and report of the k3d edge harness (H-2, H8)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from _k8s_edge_spike_report import (  # noqa: E402
    CRITERIA,
    REPORT_INCOMPLETE,
    CriterionResult,
    ReportIncomplete,
    edge_verdict,
    render_markdown,
    report_document,
    rerender,
    result_from_cases,
    results_from_document,
    write_report,
)
from _k8s_edge_spike_verdicts import (  # noqa: E402
    FAIL,
    FINDING,
    FINDING_CERT_DROPPED,
    FINDING_NETPOL_ONLY,
    FINDING_NO_STRICT_PROXY,
    FINDING_NOT_VALIDATED,
    FINDING_PEER_MISMATCH,
    FINDING_UNKNOWN_SNI_CERT,
    INCONCLUSIVE,
    NOT_APPLICABLE,
    NOT_TESTED,
    PASS,
    UNSUPPORTED,
    CaseResult,
    ExpectedShape,
    ExposureShape,
    HeaderCase,
    Outcome,
    ProxyObservation,
    RotationEvidence,
    WeightSample,
    aggregate,
    evaluate_abort,
    evaluate_alias_case,
    evaluate_backend_netpol,
    evaluate_exposure,
    evaluate_forged_source_blocked,
    evaluate_header_case,
    evaluate_hijack,
    evaluate_netpol,
    evaluate_netpol_bypass,
    evaluate_passthrough,
    evaluate_proxy_protocol,
    evaluate_restart,
    evaluate_rotation,
    evaluate_untrusted_proxy,
    evaluate_weight_step,
    forged_leaks,
    forged_markers,
    is_single_ip,
    rejected,
    shape_problems,
    switch_result,
    tolerance,
    upstream_proxy_result,
    worst,
)

OK = Outcome("ok", 200, "body")
NOT_FOUND = Outcome("ok", 404)
TIMEOUT = Outcome("timeout", detail="exit 28")
REFUSED = Outcome("refused")
ERROR = Outcome("error")
TLS_ERROR = Outcome("tls_error")


# tolerance and weights


def test_tolerance_with_the_pinned_3_sigma_keeps_the_25_and_50_bands_apart():
    assert tolerance(200, 25, 3) == (32, 68)
    assert tolerance(200, 50, 3) == (79, 121)
    assert tolerance(200, 25, 3)[1] < tolerance(200, 50, 3)[0]
    # 4 sigma made the bands overlap (26..74 and 72..128)
    assert tolerance(200, 25, 4)[1] >= tolerance(200, 50, 4)[0]
    assert tolerance(200, 100, 3) == (200, 200)
    assert tolerance(200, 0, 3) == (0, 0)
    assert tolerance(4, 50, 10) == (0, 4)
    with pytest.raises(ValueError):
        tolerance(0, 25, 3)


def step(weight, canary, stable, errors=0, route=None):
    counts = {"v2": canary, "v1": stable}
    sample = WeightSample(weight, counts, errors, weight if route is None else route)
    return evaluate_weight_step(sample, canary="v2", stable="v1", requests=200, sigma=3)


@pytest.mark.parametrize(
    ("canary", "status"),
    [(31, FAIL), (32, PASS), (50, PASS), (68, PASS), (69, FAIL)],
)
def test_weight_step_boundaries_at_25(canary, status):
    assert step(25, canary, 200 - canary).status == status


@pytest.mark.parametrize(
    ("canary", "status"),
    [(78, FAIL), (79, PASS), (100, PASS), (121, PASS), (122, FAIL)],
)
def test_weight_step_boundaries_at_50(canary, status):
    assert step(50, canary, 200 - canary).status == status


def test_weight_100_is_exact_and_50_is_told_apart_from_25():
    assert step(100, 200, 0).status == PASS
    assert step(100, 199, 1).status == FAIL
    assert step(50, 50, 150).status == FAIL
    assert step(50, 68, 132).status == FAIL  # top of the 25 band


def test_paused_step_needs_a_readable_route_weight():
    sample = WeightSample(25, {"v2": 50, "v1": 150}, 0, None)
    missing = evaluate_weight_step(
        sample, canary="v2", stable="v1", requests=200, sigma=3
    )
    assert missing.status == FAIL and "not found" in missing.detail
    after = evaluate_weight_step(
        WeightSample(100, {"v2": 200}, 0, None),
        canary="v2",
        stable="v1",
        requests=200,
        sigma=3,
        route_required=False,
    )
    assert after.status == PASS


def test_weight_step_errors_unknown_versions_and_stuck_route_weight():
    assert step(25, 50, 149, errors=1).status == INCONCLUSIVE
    assert step(25, 50, 100).status == INCONCLUSIVE
    stuck = step(50, 100, 100, route=25)
    assert stuck.status == FAIL and "HTTPRoute canary weight 25" in stuck.detail
    sample = WeightSample(25, {"v9": 200}, 0, 25)
    result = evaluate_weight_step(
        sample, canary="v2", stable="v1", requests=200, sigma=3
    )
    assert result.status == FAIL and "v9" in result.detail


def test_route_weight_mismatch_is_checked_before_the_traffic_guard():
    stuck = WeightSample(25, {"v2": 50, "v1": 140}, 10, 0)
    result = evaluate_weight_step(
        stuck, canary="v2", stable="v1", requests=200, sigma=3
    )
    assert result.status == FAIL
    assert "HTTPRoute canary weight 0, expected 25" in result.detail

    correct_route_with_errors = WeightSample(25, {"v2": 50, "v1": 140}, 10, 25)
    result = evaluate_weight_step(
        correct_route_with_errors, canary="v2", stable="v1", requests=200, sigma=3
    )
    assert result.status == INCONCLUSIVE

    missing_route_with_errors = WeightSample(25, {"v2": 50, "v1": 140}, 10, None)
    result = evaluate_weight_step(
        missing_route_with_errors, canary="v2", stable="v1", requests=200, sigma=3
    )
    assert result.status == FAIL and "not found" in result.detail


def abort(counts, errors=0, route=0):
    sample = WeightSample(50, counts, errors, route)
    return evaluate_abort(sample, canary="v3", stable="v2", requests=200)


def test_abort_negative_case():
    passed = abort({"v2": 200})
    assert passed.status == PASS and passed.detail == "v2=200 of 200; v3=0 after abort"
    assert abort({"v3": 1, "v2": 199}).status == FAIL
    assert abort({"v2": 200}, route=50).status == FAIL
    assert abort({"v2": 200}, route=None).status == FAIL
    assert abort({"v2": 197}, errors=3).status == INCONCLUSIVE


def test_abort_weight_not_zero_fails_even_with_errors():
    stuck_with_errors = abort({"v2": 50}, errors=10, route=50)
    assert stuck_with_errors.status == FAIL
    assert "canary weight 50 after abort" in stuck_with_errors.detail


def test_abort_needs_all_n_answers_and_no_unexpected_version():
    short = abort({"v2": 150})
    assert short.status == INCONCLUSIVE and "150 of 200 answered" in short.detail
    assert abort({}).status == INCONCLUSIVE
    other = abort({"v2": 199, "v1": 1})
    assert other.status == FAIL and "unexpected versions ['v1']" in other.detail


# header contract


def headers(**values):
    return {key.replace("_", "-"): value for key, value in values.items()}


PEER = "10.42.0.7"


def test_cf_connecting_ip_ipv4_and_ipv6_pass_through_unchanged():
    for source in ("203.0.113.10", "2001:db8::10"):
        case = HeaderCase("ip", source)
        observed = headers(cf_connecting_ip=[source], x_real_ip=[PEER])
        result = evaluate_header_case(case, observed, PEER)
        assert result.status == PASS and result.findings == ()


def test_h3_missing_altered_or_two_valued_header_fails():
    case = HeaderCase("ipv4", "203.0.113.10")
    missing = evaluate_header_case(case, headers(x_real_ip=[PEER]), PEER)
    assert missing.status == FAIL
    altered = headers(cf_connecting_ip=["203.0.113.11"], x_real_ip=[PEER])
    assert evaluate_header_case(case, altered, PEER).status == FAIL
    duplicated = headers(
        cf_connecting_ip=["203.0.113.10", "203.0.113.10"], x_real_ip=[PEER]
    )
    assert evaluate_header_case(case, duplicated, PEER).status == FAIL


def test_absent_cf_connecting_ip_stays_absent():
    case = HeaderCase("absent", None)
    gone = evaluate_header_case(case, headers(x_real_ip=[PEER]), PEER)
    assert gone.status == PASS
    created = evaluate_header_case(
        case, headers(cf_connecting_ip=["10.42.0.9"], x_real_ip=[PEER]), PEER
    )
    assert created.status == FAIL
    assert "created without a client value" in created.detail


@pytest.mark.parametrize(
    "source", ["not-an-ip", "203.0.113.11, 203.0.113.12", " 203.0.113.1"]
)
def test_malformed_cf_connecting_ip_unchanged_is_a_finding_not_a_failure(source):
    case = HeaderCase("malformed", source)
    unchanged = evaluate_header_case(
        case, headers(cf_connecting_ip=[source], x_real_ip=[PEER]), PEER
    )
    assert unchanged.status == PASS and unchanged.findings == (FINDING_NOT_VALIDATED,)
    other = evaluate_header_case(
        case, headers(cf_connecting_ip=["203.0.113.1"], x_real_ip=[PEER]), PEER
    )
    assert other.status == FAIL


def test_forwarded_present_at_the_backend_always_fails():
    case = HeaderCase("ip", "203.0.113.10")
    observed = headers(
        cf_connecting_ip=["203.0.113.10"], x_real_ip=[PEER], forwarded=["for=x"]
    )
    assert evaluate_header_case(case, observed, PEER).status == FAIL


def test_peer_mismatch_is_a_finding_that_never_changes_the_status():
    case = HeaderCase("ip", "203.0.113.10")
    mismatched = evaluate_header_case(
        case, headers(cf_connecting_ip=["203.0.113.10"], x_real_ip=["10.0.0.9"]), PEER
    )
    assert mismatched.status == PASS
    assert mismatched.findings == (FINDING_PEER_MISMATCH,)
    missing_real_ip = evaluate_header_case(
        case, headers(cf_connecting_ip=["203.0.113.10"]), PEER
    )
    assert missing_real_ip.findings == (FINDING_PEER_MISMATCH,)


FORGED = (
    ("X-Real-IP", "198.51.100.1"),
    ("x-forwarded-for", "198.51.100.5, 198.51.100.6"),
    ("Forwarded", 'for="[2001:db8::bad]"'),
    ("X-Odd", "not-an-address"),
)


def test_forged_markers_extract_addresses():
    assert forged_markers("198.51.100.5, 198.51.100.6") == [
        "198.51.100.5",
        "198.51.100.6",
    ]
    assert forged_markers('for="[2001:db8::bad]"') == ["2001:db8::bad"]
    assert forged_markers("not-an-address") == ["not-an-address"]


def test_forged_leaks_compares_whole_marker_tokens_not_substrings():
    forged = (("X-Real-IP", "198.51.100.1"),)
    assert forged_leaks(forged, {"x-real-ip": ["198.51.100.12"]}) == []
    assert forged_leaks(forged, {"x-real-ip": ["198.51.100.1, 10.0.0.1"]}) == [
        "x-real-ip=198.51.100.1, 10.0.0.1"
    ]
    assert forged_leaks(forged, {"forwarded": ["for=198.51.100.1"]}) == [
        "forwarded=for=198.51.100.1"
    ]


def test_forged_leaks_non_ip_marker_keeps_a_substring_test():
    forged = (("X-Odd", "not-an-address"),)
    assert forged_leaks(forged, {"x-real-ip": ["prefix-not-an-address-suffix"]}) == [
        "x-real-ip=prefix-not-an-address-suffix"
    ]
    assert forged_leaks(forged, {"x-real-ip": ["clean"]}) == []


@pytest.mark.parametrize(
    "leak",
    [
        {"x-real-ip": ["198.51.100.1"]},
        {"x-forwarded-for": ["10.0.0.1, 198.51.100.6"]},
        {"forwarded": ["for=[2001:db8::bad]"]},
        {"cf-connecting-ip": ["not-an-address"]},
        {"x_real_ip": ["198.51.100.1"]},
    ],
)
def test_any_forged_value_reaching_the_backend_fails(leak):
    for source in ("203.0.113.20", None):
        case = HeaderCase("forged", source, FORGED)
        result = evaluate_header_case(case, leak, PEER)
        assert result.status == FAIL and "forged value reached backend" in result.detail
        assert forged_leaks(case.forged, leak)


def test_forged_headers_stripped_leaves_only_cf_connecting_ip_and_peer():
    case = HeaderCase("forged", "203.0.113.20", FORGED)
    observed = headers(cf_connecting_ip=["203.0.113.20"], x_real_ip=[PEER])
    result = evaluate_header_case(case, observed, PEER)
    assert result.status == PASS and result.findings == ()


def test_missing_echo_is_inconclusive():
    result = evaluate_header_case(HeaderCase("x", None), None, PEER)
    assert result.status == INCONCLUSIVE


def test_is_single_ip():
    assert is_single_ip("2001:db8::1") and is_single_ip("192.0.2.1")
    assert not is_single_ip("192.0.2.1, 192.0.2.2") and not is_single_ip("")


ALIAS_SENT = {"X_Real_IP": "198.51.100.7", "X_Forwarded_For": "198.51.100.8"}


def test_alias_case_leak_through_the_edge_fails():
    observed = headers(x_real_ip=["198.51.100.7"])
    result = evaluate_alias_case(observed, None, ALIAS_SENT)
    assert result.status == FAIL and "forged value reached backend" in result.detail


def test_alias_case_no_echo_is_inconclusive():
    assert evaluate_alias_case(None, {}, ALIAS_SENT).status == INCONCLUSIVE


def test_alias_case_control_none_is_inconclusive():
    assert evaluate_alias_case({}, None, ALIAS_SENT).status == INCONCLUSIVE


def test_alias_case_only_some_arriving_is_a_finding_naming_the_missing_one():
    control = headers(x_real_ip=["198.51.100.7"])
    result = evaluate_alias_case({}, control, ALIAS_SENT)
    assert result.status == FINDING
    assert "X_Forwarded_For" in result.detail
    assert result.findings == (result.detail,)


def test_alias_case_wrong_value_for_one_is_a_finding():
    control = headers(x_real_ip=["198.51.100.7"], x_forwarded_for=["0.0.0.0"])
    result = evaluate_alias_case({}, control, ALIAS_SENT)
    assert result.status == FINDING and "X_Forwarded_For" in result.detail


def test_alias_case_none_arriving_is_a_finding():
    result = evaluate_alias_case({}, {}, ALIAS_SENT)
    assert result.status == FINDING
    assert "X_Real_IP" in result.detail and "X_Forwarded_For" in result.detail


def test_alias_case_names_compared_case_insensitively_with_underscore_as_hyphen():
    control = {"x-real-ip": ["198.51.100.7"], "X-Forwarded-For": ["198.51.100.8"]}
    assert evaluate_alias_case({}, control, ALIAS_SENT).status == PASS


def test_alias_case_all_arrive_and_no_leak_is_pass():
    control = headers(x_real_ip=["198.51.100.7"], x_forwarded_for=["198.51.100.8"])
    result = evaluate_alias_case({}, control, ALIAS_SENT)
    assert result.status == PASS and result.findings == ()


def test_forged_source_blocked_http_answer_is_fail():
    assert evaluate_forged_source_blocked(OK, True).status == FAIL


def test_forged_source_blocked_needs_passing_h5a_controls():
    assert evaluate_forged_source_blocked(TIMEOUT, False).status == INCONCLUSIVE
    assert evaluate_forged_source_blocked(REFUSED, True).status == PASS


def test_forged_source_blocked_exec_error_is_inconclusive():
    assert evaluate_forged_source_blocked(ERROR, True).status == INCONCLUSIVE


def test_netpol_bypass_h5b():
    sent = headers(cf_connecting_ip=["192.0.2.66"])
    finding = evaluate_netpol_bypass("192.0.2.66", sent)
    assert finding.status == FINDING and finding.findings == (FINDING_NETPOL_ONLY,)
    assert evaluate_netpol_bypass("192.0.2.66", {}).status == PASS
    assert evaluate_netpol_bypass("192.0.2.66", None).status == INCONCLUSIVE


# NetworkPolicy three-probe rule ------------------------------------------------------


@pytest.mark.parametrize(
    ("probes", "status"),
    [
        ((OK, OK, TIMEOUT, OK), PASS),
        ((OK, OK, REFUSED, OK), PASS),
        ((TIMEOUT, OK, TIMEOUT, OK), INCONCLUSIVE),
        ((NOT_FOUND, OK, TIMEOUT, OK), INCONCLUSIVE),
        ((OK, TIMEOUT, TIMEOUT, OK), INCONCLUSIVE),
        ((OK, OK, OK, OK), FAIL),
        ((OK, OK, NOT_FOUND, OK), FAIL),
        ((OK, OK, ERROR, OK), INCONCLUSIVE),
        ((OK, OK, TIMEOUT, TIMEOUT), FAIL),
    ],
)
def test_netpol_counts_a_timeout_only_with_both_controls(probes, status):
    assert evaluate_netpol(*probes).status == status


def test_netpol_evidence_lists_every_probe_outcome():
    result = evaluate_netpol(OK, OK, REFUSED, OK)
    assert result.status == PASS
    assert result.detail == (
        "other to edge blocked; pre-policy other to edge HTTP 200; "
        "own-namespace control HTTP 200; post-policy other to edge refused; "
        "cloudflared to edge HTTP 200"
    )
    failed = evaluate_netpol(OK, OK, TIMEOUT, NOT_FOUND)
    assert "post-policy other to edge timeout: exit 28" in failed.detail
    assert "cloudflared to edge HTTP 404" in failed.detail


@pytest.mark.parametrize(
    ("probes", "status"),
    [
        ((OK, TIMEOUT, OK), PASS),
        ((ERROR, TIMEOUT, OK), INCONCLUSIVE),
        ((OK, OK, OK), FAIL),
        ((OK, ERROR, OK), INCONCLUSIVE),
        ((OK, TIMEOUT, TIMEOUT), FAIL),
    ],
)
def test_backend_netpol_h13(probes, status):
    assert evaluate_backend_netpol(*probes).status == status


def test_backend_netpol_evidence_lists_every_probe_outcome():
    result = evaluate_backend_netpol(OK, TIMEOUT, OK)
    assert result.detail == (
        "direct probe blocked; pre-policy other to backend HTTP 200; "
        "post-policy other to backend timeout: exit 28; cloudflared to edge HTTP 200"
    )


# exposure and switches


HANDSHAKE = Outcome("ok", body="certs")


def test_exposure_h9():
    passed = evaluate_exposure("c", [REFUSED, TIMEOUT], [NOT_FOUND, HANDSHAKE])
    assert passed.status == PASS
    assert passed.detail == (
        "closed: refused, timeout: exit 28; control: HTTP 404, TLS handshake ok"
    )
    assert evaluate_exposure("c", [NOT_FOUND, TIMEOUT], [OK, OK]).status == FAIL
    assert evaluate_exposure("c", [], [OK]).status == INCONCLUSIVE
    refused = evaluate_exposure("c", [REFUSED], [REFUSED])
    assert refused.status == INCONCLUSIVE and "control: refused" in refused.detail
    none = evaluate_exposure("c", [REFUSED], [])
    assert none.status == INCONCLUSIVE and "control: none" in none.detail
    stale = evaluate_exposure("c", [REFUSED], [OK], ["1 svclb pods present"])
    assert stale.status == INCONCLUSIVE
    assert stale.detail.startswith("switch not in effect: 1 svclb pods present")


@pytest.mark.parametrize(
    ("closed", "status"),
    [
        ([REFUSED, TIMEOUT], PASS),  # both blocked
        ([REFUSED, ERROR], INCONCLUSIVE),  # one blocked, one exec error
        ([OK, ERROR], FAIL),  # one answered, one exec error: FAIL wins
        ([TLS_ERROR, REFUSED], FAIL),  # a TLS answer also counts as an answer
        ([], INCONCLUSIVE),  # no closed probe ran at all
    ],
)
def test_exposure_closed_probe_precedence(closed, status):
    assert evaluate_exposure("c", closed, [OK]).status == status


def shape(**changes):
    values = {
        "service_type": "LoadBalancer",
        "traffic_policy": "Local",
        "svclb_ready": 1,
        "svclb_total": 1,
        "rollout_ok": True,
        "pending": 0,
    }
    values.update(changes)
    return ExposureShape(**values)


LB_LOCAL = ExpectedShape("LoadBalancer", "Local", svclb=True)
HOSTPORT = ExpectedShape("ClusterIP", None, svclb=False)
HOSTPORT_SWITCH = ExpectedShape(
    "ClusterIP", None, svclb=False, host_ports=frozenset({80, 443})
)


def test_shape_problems_compare_service_svclb_and_rollout():
    assert shape_problems(shape(), LB_LOCAL) == []
    assert shape_problems(shape(traffic_policy="Cluster"), LB_LOCAL) == [
        "externalTrafficPolicy Cluster"
    ]
    assert shape_problems(shape(svclb_ready=0), LB_LOCAL) == ["svclb 0/1 ready"]
    assert shape_problems(shape(svclb_ready=0, svclb_total=0), LB_LOCAL) == [
        "svclb 0/0 ready"
    ]
    clusterip = shape(service_type="ClusterIP", traffic_policy="none")
    assert shape_problems(clusterip, HOSTPORT) == ["1 svclb pods present"]
    assert shape_problems(
        shape(rollout_ok=False, pending=1, svclb_total=0, svclb_ready=0), HOSTPORT
    ) == ["Service type LoadBalancer", "edge rollout incomplete", "1 pending edge pods"]
    assert shape().describe() == (
        "Service LoadBalancer externalTrafficPolicy Local, svclb 1/1 ready, "
        "edge rollout complete, 0 pending edge pods, hostPorts none"
    )
    assert "edge rollout incomplete" in shape(rollout_ok=False).describe()


def test_shape_problems_require_host_ports_only_for_the_hostport_switch():
    clusterip = {"service_type": "ClusterIP", "traffic_policy": "none"}
    clusterip.update(svclb_ready=0, svclb_total=0)
    bound = shape(**clusterip, host_ports=(443, 80))
    assert shape_problems(bound, HOSTPORT_SWITCH) == []
    assert bound.describe().endswith("hostPorts 80,443")
    assert shape_problems(shape(**clusterip), HOSTPORT_SWITCH) == ["hostPorts none"]
    assert shape_problems(shape(**clusterip, host_ports=(80,)), HOSTPORT_SWITCH) == [
        "hostPorts 80"
    ]
    assert shape_problems(bound, HOSTPORT) == ["hostPorts 80,443"]
    assert shape_problems(shape(host_ports=(80, 443)), LB_LOCAL) == ["hostPorts 80,443"]


def test_switch_results_h10():
    assert switch_result("s", False, []).status == UNSUPPORTED
    assert switch_result("s", True, []).status == INCONCLUSIVE
    assert switch_result("s", True, [OK, TLS_ERROR]).status == PASS
    not_all_answered = switch_result("s", True, [OK, REFUSED])
    assert not_all_answered.status == INCONCLUSIVE
    assert not_all_answered.detail == "node probe did not answer: HTTP 200, refused"
    handshake = switch_result("s", True, [OK, HANDSHAKE])
    assert handshake.detail == "HTTP 200, TLS handshake ok"
    assert "None" not in handshake.detail
    stale = switch_result("s", True, [OK, OK], ["1 svclb pods present"])
    assert stale.status == INCONCLUSIVE and "switch not in effect" in stale.detail


def test_restart_h11():
    cases = evaluate_restart(2, 1, 300, 0)
    assert [case.status for case in cases] == [PASS, PASS, NOT_TESTED]
    assert result_from_cases(cases).status == PASS
    assert evaluate_restart(1, 1, 300, 0)[0].status == FAIL
    assert evaluate_restart(2, None, 300, 2)[1].status == FAIL
    assert evaluate_restart(2, 1, 0, 0)[1].status == INCONCLUSIVE


def rotation_cases(**changes):
    values = {
        "before": "a" * 64,
        "after": "b" * 64,
        "expected_after": "b" * 64,
        "proxy_restarted": False,
        "after_malformed": "b" * 64,
        "listener_error": "ResolvedRefs=False InvalidCertificateRef",
        "hostname_ok": True,
        "malformed_probe": HANDSHAKE,
        "listener_conditions": "Accepted=True, ResolvedRefs=False",
    }
    values.update(changes)
    return evaluate_rotation(RotationEvidence(**values))


def rotation(**changes):
    return [case.status for case in rotation_cases(**changes)]


def test_rotation_h12():
    assert rotation() == [PASS, PASS, PASS]
    assert rotation(before=None)[0] == INCONCLUSIVE
    assert rotation(after=None)[:2] == [INCONCLUSIVE, INCONCLUSIVE]
    assert rotation(after="c" * 64)[0] == FAIL
    assert rotation(proxy_restarted=True)[0] == FAIL
    assert rotation(listener_error=None)[1] == FAIL
    assert rotation(hostname_ok=False)[2] == FAIL


def test_malformed_evidence_lists_probe_fingerprint_and_conditions():
    malformed = rotation_cases()[1]
    assert malformed.detail == (
        "previous certificate kept; after malformed: TLS handshake ok, fingerprint "
        f"{'b' * 16}; https listener: Accepted=True, ResolvedRefs=False"
    )


def test_dropped_certificate_with_resolved_refs_false_is_a_finding():
    dropped = rotation_cases(
        after_malformed=None, malformed_probe=Outcome("tls_error", detail="exit 35")
    )[1]
    assert dropped.status == FINDING and dropped.findings == (FINDING_CERT_DROPPED,)
    assert "after malformed: tls_error: exit 35, fingerprint none" in dropped.detail
    assert "served none" in dropped.detail
    # any served certificate other than the previous one counts as dropped too
    other = rotation_cases(after_malformed="c" * 64)[1]
    assert other.status == FINDING and other.findings == (FINDING_CERT_DROPPED,)
    assert "served " + "c" * 16 in other.detail
    # without ResolvedRefs=False the mismatch is a FAIL, not a finding
    silent = rotation_cases(
        after_malformed=None, malformed_probe=TLS_ERROR, listener_error=None
    )[1]
    assert silent.status == FAIL
    assert "previous certificate not kept" in silent.detail
    assert "https listener: Accepted=True" in silent.detail
    bare = rotation_cases(listener_conditions="")[1]
    assert "https listener: no conditions" in bare.detail


def test_passthrough_h7c():
    statuses = lambda cases: [case.status for case in cases]  # noqa: E731
    assert statuses(evaluate_passthrough(OK, "org", "org", TLS_ERROR, "")) == [
        PASS,
        PASS,
    ]
    assert statuses(evaluate_passthrough(TLS_ERROR, "", "org", TLS_ERROR, "")) == [
        FAIL,
        PASS,
    ]
    # the backend certificate itself on unknown SNI is a FAIL
    assert statuses(evaluate_passthrough(OK, "edge", "org", OK, "org")) == [
        FAIL,
        FAIL,
    ]


def test_passthrough_unknown_sni_with_non_backend_certificate_is_a_finding():
    cases = evaluate_passthrough(OK, "org", "org", OK, "other-org")
    assert [case.status for case in cases] == [PASS, FINDING]
    assert cases[1].findings == (FINDING_UNKNOWN_SNI_CERT,)
    assert "other-org" in cases[1].detail


@pytest.mark.parametrize(
    ("unmatched", "status"),
    [
        (Outcome("error", detail="exit 1"), INCONCLUSIVE),
        (Outcome("error", detail="exit 56"), PASS),
        (REFUSED, PASS),
    ],
)
def test_passthrough_unknown_sni_error_kinds(unmatched, status):
    cases = evaluate_passthrough(OK, "org", "org", unmatched)
    assert cases[1].status == status
    if status == INCONCLUSIVE:
        assert (
            cases[1].detail == f"probe error, not a rejection: {unmatched.describe()}"
        )


def proxy(seen, plain, raw=OK, head="HTTP/1.1 200 OK", untrusted=None):
    observation = ProxyObservation(raw, head, seen)
    return evaluate_proxy_protocol(True, observation, "203.0.113.77", plain, untrusted)


def test_proxy_protocol_h7a_and_upstream_h7b():
    statuses = lambda cases: [case.status for case in cases]  # noqa: E731
    policy_rejected = ProxyObservation(ERROR, "", None)
    assert statuses(
        evaluate_proxy_protocol(False, policy_rejected, "203.0.113.77", ERROR)
    ) == [UNSUPPORTED]
    accepted = proxy("203.0.113.77:40000", REFUSED)
    assert statuses(accepted) == [PASS, PASS]
    assert accepted[0].detail == (
        "backend saw 203.0.113.77:40000; raw HTTP 200, first bytes 'HTTP/1.1 200 OK'"
    )
    # Traefik has no strict mode: an answered plain request is a finding
    answered = proxy("203.0.113.77:40000", OK)
    assert statuses(answered) == [PASS, FINDING]
    assert answered[1].findings == (FINDING_NO_STRICT_PROXY,)
    assert upstream_proxy_result(["tunnel", "tls"]).status == NOT_APPLICABLE
    assert upstream_proxy_result(["proxyProtocol"]).status == INCONCLUSIVE


@pytest.mark.parametrize(
    ("plain", "status"),
    [
        (Outcome("error", detail="exit 1"), INCONCLUSIVE),
        (Outcome("error", detail="exit 56"), PASS),
        (REFUSED, PASS),
    ],
)
def test_strict_without_header_error_kinds(plain, status):
    cases = proxy("203.0.113.77:40000", plain)
    assert cases[1].status == status
    if status == INCONCLUSIVE:
        assert cases[1].detail == f"probe error, not a rejection: {plain.describe()}"


def test_proxy_protocol_appends_the_untrusted_case_when_given():
    untrusted = CaseResult("untrusted source", PASS, "rejected as a bad request")
    cases = proxy("203.0.113.77:40000", ERROR, untrusted=untrusted)
    assert [case.name for case in cases] == [
        "proxy v2 accept",
        "strict without header",
        "untrusted source",
    ]
    assert cases[-1] is untrusted


def test_evaluate_untrusted_proxy_branches():
    rejected = ProxyObservation(Outcome("ok", 400), "HTTP/1.1 400 Bad Request", None)
    assert evaluate_untrusted_proxy(rejected, "203.0.113.77").status == PASS
    other_source = ProxyObservation(OK, "HTTP/1.1 200 OK", "10.42.0.1:1")
    assert evaluate_untrusted_proxy(other_source, "203.0.113.77").status == PASS
    same_source = ProxyObservation(OK, "HTTP/1.1 200 OK", "203.0.113.77:40000")
    honoured = evaluate_untrusted_proxy(same_source, "203.0.113.77")
    assert honoured.status == FAIL and "203.0.113.77:40000" in honoured.detail
    no_echo = ProxyObservation(ERROR, "", None)
    assert evaluate_untrusted_proxy(no_echo, "203.0.113.77").status == INCONCLUSIVE


def test_strict_case_is_not_meaningful_without_a_passing_accept_probe():
    wrong = proxy("10.42.0.1:1", OK)
    assert [case.status for case in wrong] == [FAIL, NOT_TESTED]
    assert wrong[1].detail.startswith("not meaningful (accept probe did not pass)")
    empty = proxy(None, Outcome("error", detail="exit 56"), raw=ERROR, head="")
    assert [case.status for case in empty] == [FAIL, NOT_TESTED]
    assert empty[0].detail == "no PROXY source seen; raw error, first bytes ''"
    assert result_from_cases(empty).status == FAIL


def test_hijack_needs_every_sample_answered_by_the_website():
    assert evaluate_hijack(False, {"v1": 20}, 0, 20).status == PASS
    assert evaluate_hijack(True, {"v1": 20}, 0, 20).status == FAIL
    hijacked = evaluate_hijack(False, {"v1": 19, "hijack": 1}, 0, 20)
    assert hijacked.status == FAIL and "hijacked=1" in hijacked.detail
    errors = evaluate_hijack(False, {}, 20, 20)
    assert (
        errors.status == INCONCLUSIVE and "errors=20 website=0 of 20" in errors.detail
    )
    assert evaluate_hijack(False, {"v1": 19}, 0, 20).status == INCONCLUSIVE


def test_outcome_describe():
    assert OK.describe() == "HTTP 200"
    assert HANDSHAKE.describe() == "TLS handshake ok"
    assert TIMEOUT.describe() == "timeout: exit 28"
    assert REFUSED.describe() == "refused"


def test_rejected_helper():
    assert rejected(REFUSED)
    assert rejected(TIMEOUT)
    assert rejected(TLS_ERROR)
    assert rejected(Outcome("error", detail="exit 52"))
    assert rejected(Outcome("error", detail="exit 56"))
    assert not rejected(Outcome("error", detail="exit 1"))
    assert not rejected(ERROR)
    assert not rejected(OK)


# aggregation and verdict precedence


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], INCONCLUSIVE),
        ([PASS], PASS),
        ([PASS, FINDING], FINDING),
        ([FINDING], FINDING),
        ([UNSUPPORTED], UNSUPPORTED),
        ([PASS, NOT_TESTED], PASS),
        ([NOT_TESTED], NOT_TESTED),
        ([PASS, NOT_APPLICABLE], PASS),
        ([NOT_APPLICABLE], NOT_APPLICABLE),
        ([NOT_APPLICABLE, NOT_TESTED], INCONCLUSIVE),
        ([PASS, INCONCLUSIVE], INCONCLUSIVE),
        ([PASS, UNSUPPORTED], INCONCLUSIVE),
        ([INCONCLUSIVE, FAIL, PASS], FAIL),
    ],
)
def test_worst_precedence(statuses, expected):
    assert worst(statuses) == expected


def test_aggregate_deduplicates_findings():
    cases = [
        CaseResult("a", PASS, "d", ("f1",)),
        CaseResult("b", PASS, "d", ("f1", "f2")),
    ]
    status, evidence, findings = aggregate(cases)
    assert status == PASS and findings == ["f1", "f2"] and evidence[0] == "a: PASS (d)"


def all_blocking(status):
    return {c.id: CriterionResult(status) for c in CRITERIA if c.blocking}


def test_edge_verdict_precedence_fail_over_inconclusive_over_pass():
    results = all_blocking(PASS)
    results["H1"] = CriterionResult(PASS)
    assert edge_verdict(results) == "pass"
    results["H3"] = CriterionResult(INCONCLUSIVE)
    assert edge_verdict(results) == "inconclusive"
    results["H2"] = CriterionResult(FAIL)
    assert edge_verdict(results) == "fail"


def test_non_blocking_results_other_than_h1_never_change_the_verdict():
    results = all_blocking(PASS)
    results["H1"] = CriterionResult(PASS)
    for criterion in CRITERIA:
        if not criterion.blocking and criterion.id != "H1":
            results[criterion.id] = CriterionResult(FAIL)
    assert edge_verdict(results) == "pass"


def test_pass_needs_h1_pass_too_not_just_the_blocking_criteria():
    """A failed harness must not read as a passing verdict (H1 is not blocking)."""
    results = all_blocking(PASS)
    assert edge_verdict(results) == "inconclusive"  # H1 missing
    results["H1"] = CriterionResult(FAIL)
    assert edge_verdict(results) == "inconclusive"  # H1 is not blocking: not "fail"
    results["H1"] = CriterionResult(INCONCLUSIVE)
    assert edge_verdict(results) == "inconclusive"
    results["H1"] = CriterionResult(PASS)
    assert edge_verdict(results) == "pass"


def test_missing_blocking_result_is_inconclusive():
    results = all_blocking(PASS)
    results["H1"] = CriterionResult(PASS)
    del results["H9"]
    assert edge_verdict(results) == "inconclusive"


def test_every_criterion_has_blocking_and_informs_columns():
    ids = [criterion.id for criterion in CRITERIA]
    expected = ["H1", "H2", "H3", "H4", "H5a", "H5b", "H6", "H7a", "H7b", "H7c"]
    assert ids == expected + ["H8", "H9", "H10", "H11", "H12", "H13"]
    blocking = {c.id for c in CRITERIA if c.blocking}
    assert blocking == {"H2", "H3", "H4", "H5a", "H6", "H9"}
    assert all(criterion.informs for criterion in CRITERIA)


def test_report_document_markdown_and_rerender(tmp_path):
    results = all_blocking(PASS)
    results["H1"] = CriterionResult(PASS)
    results["H3"] = CriterionResult(PASS, ["a | b"], [FINDING_NOT_VALIDATED])
    document = report_document(results, {"commit_sha": "abc"}, {"k": 1}, {"img": "sha"})
    assert document["edge_verdict"] == "pass"
    row = next(row for row in document["criteria"] if row["id"] == "H8")
    assert row["status"] == INCONCLUSIVE and row["evidence"] == ["not run"]
    markdown = render_markdown(document)
    assert "**Edge verdict: pass**" in markdown and "a \\| b" in markdown
    assert "| H8 | no | INCONCLUSIVE | not run | - |" in markdown
    json_path, md_path = write_report(document, tmp_path / "out")
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    saved["criteria"][1]["status"] = FAIL
    json_path.write_text(json.dumps(saved), encoding="utf-8")
    verdict, rewritten = rerender(tmp_path / "out")
    assert verdict == "fail" and rewritten == md_path
    assert "**Edge verdict: fail**" in md_path.read_text(encoding="utf-8")


def test_write_report_creates_and_clears_the_incomplete_marker(tmp_path, monkeypatch):
    document = report_document(all_blocking(PASS), {}, {}, {})
    directory = tmp_path / "out"
    seen = []
    real_replace = os.replace

    def watching_replace(src, dst):
        seen.append((directory / REPORT_INCOMPLETE).exists())
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", watching_replace)
    write_report(document, directory)
    assert seen == [True, True]
    assert not (directory / REPORT_INCOMPLETE).exists()
    assert not (directory / "report.json.tmp").exists()
    assert not (directory / "report.md.tmp").exists()


def test_write_report_leaves_the_marker_when_the_second_replace_fails(
    tmp_path, monkeypatch
):
    document = report_document(all_blocking(PASS), {}, {}, {})
    directory = tmp_path / "out"
    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(OSError):
        write_report(document, directory)
    assert (directory / REPORT_INCOMPLETE).exists()
    assert (directory / "report.json").is_file()
    assert not (directory / "report.md").exists()


def test_rerender_refuses_while_the_marker_exists(tmp_path):
    directory = tmp_path / "out"
    document = report_document(all_blocking(PASS), {}, {}, {})
    write_report(document, directory)
    (directory / REPORT_INCOMPLETE).touch()
    with pytest.raises(ReportIncomplete, match="report.incomplete"):
        rerender(directory)
    assert results_from_document({}) == {}
