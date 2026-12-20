"""Probe phases of the k3d edge harness, one per PRD criterion group.

Each phase takes the harness and the run state and returns criterion results.
The order in ``PHASES`` matters: the edge NetworkPolicy is applied for H5a and
H13, removed for H5b, and the exposure switches run last.
"""

from __future__ import annotations

import contextlib
import functools
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from _k8s_edge_spike_cluster import (
    EDGE_NAMESPACE,
    EDGE_SELECTOR,
    TLS_FIXTURES,
    Harness,
    WaitTimeout,
    apply_manifest,
    delete_manifest,
    edge_deployment,
    edge_host_ports,
    edge_service,
    helm_edge,
    netpol_controller_state,
    node_address,
    pending_edge_pods,
    svclb_pods,
    wait_rollout_phase,
)
from _k8s_edge_spike_pins import pin_int
from _k8s_edge_spike_probes import (
    certificate_probe,
    echo_probe,
    echo_version,
    http_probe,
    parse_echo,
    proxy_probe,
    sample_versions,
    website_version,
)
from _k8s_edge_spike_report import CriterionResult, result_from_cases
from _k8s_edge_spike_runner import RunInterrupted
from _k8s_edge_spike_tls import (
    BACKEND_ORGANIZATION,
    EDGE_HOSTS,
    dns_names,
    fingerprint,
    malformed_values,
    organization,
    pem_fingerprint,
    secret_values,
    self_signed,
)
from _k8s_edge_spike_verdicts import (
    FAIL,
    INCONCLUSIVE,
    PASS,
    CaseResult,
    ExpectedShape,
    ExposureShape,
    HeaderCase,
    Headers,
    Outcome,
    ProxyObservation,
    RotationEvidence,
    WeightSample,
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
    shape_problems,
    switch_result,
    upstream_proxy_result,
)

TUNNEL = "cloudflared"
ATTACKER = "other"
APPS_HOST = "apps.edge-spike.test"
APEX_HOST = EDGE_HOSTS[0]
WWW_HOST = EDGE_HOSTS[1]
TLS_HOST = "tls.edge-spike.test"
SETTLE_SECONDS = 5.0
SETTLE_WARMUP_REQUESTS = 5
SETTLE_POLL_TIMEOUT_SECONDS = 60.0
SETTLE_POLL_INTERVAL_SECONDS = 2.0
WEBSITE_WARMUP_TIMEOUT_SECONDS = 90.0
WEBSITE_WARMUP_INTERVAL_SECONDS = 3.0
HIJACK_SAMPLES = 20
PROXY_OVERLAY = "proxy-protocol"
PROXY_SOURCE = "203.0.113.77"
FORGED_SOURCE = "192.0.2.66"
FORGED = (
    ("X-Real-IP", "198.51.100.1"),
    ("x-REAL-ip", "198.51.100.4"),
    ("X-Forwarded-For", "198.51.100.2"),
    ("x-forwarded-for", "198.51.100.5, 198.51.100.6"),
    ("Forwarded", "for=198.51.100.3"),
    ("FORWARDED", 'for="[2001:db8::bad]"'),
)
ALIAS_SENT = {"X_Real_IP": "198.51.100.7", "X_Forwarded_For": "198.51.100.8"}
ALIAS_CASE = HeaderCase(
    "forged alias headers", "203.0.113.21", tuple(ALIAS_SENT.items())
)
BACKEND_DIRECT_URL = "http://apps-stable.apps.svc.cluster.local/api"
H4_CASE4_SOURCE = "203.0.113.23"
HEADER_CASES = {
    "H3": (
        HeaderCase("IPv4", "203.0.113.10"),
        HeaderCase("IPv6", "2001:db8::10"),
        HeaderCase("absent", None),
        HeaderCase("not an IP", "not-an-ip"),
        HeaderCase("comma list", "203.0.113.11, 203.0.113.12"),
    ),
    "H4": (
        HeaderCase("forged with CF-Connecting-IP", "203.0.113.20", FORGED),
        HeaderCase("forged without CF-Connecting-IP", None, FORGED),
        ALIAS_CASE,
    ),
}
WEBSITE_CHECKS = (
    ("apex", APEX_HOST, "/", False, 200, True),
    ("www", WWW_HOST, "/", False, 200, True),
    ("hashed asset", WWW_HOST, "/assets/app.3f9c2e1a.js", False, 200, False),
    ("missing asset", WWW_HOST, "/assets/missing.00000000.js", False, 404, False),
    ("unknown host", "unknown.edge-spike.test", "/", False, 404, False),
    ("host with port", f"{WWW_HOST}:80", "/", False, 200, True),
    ("HEAD", WWW_HOST, "/", True, 200, False),
)
STEPS = ((1, 25), (3, 50), (5, 100))
BASE_SHAPE = ExpectedShape("ClusterIP", None, svclb=False)
SWITCH_SHAPES = {
    "loadbalancer": ExpectedShape("LoadBalancer", "Cluster", svclb=True),
    "lb-local": ExpectedShape("LoadBalancer", "Local", svclb=True),
    "hostport": ExpectedShape(
        "ClusterIP", None, svclb=False, host_ports=frozenset({80, 443})
    ),
}
LISTENER_ERRORS = {
    "Accepted": "False",
    "ResolvedRefs": "False",
    "Programmed": "False",
    "Conflicted": "True",
}


@dataclass(frozen=True)
class Certs:
    """Throw-away certificates: edge v1, rotated edge v2, TLS backend."""

    edge_v1: tuple[bytes, bytes]
    edge_v2: tuple[bytes, bytes]
    backend: tuple[bytes, bytes]


def make_certs() -> Certs:
    """Generate the run's certificates in memory."""
    return Certs(
        self_signed(EDGE_HOSTS, "edge-spike-edge-v1"),
        self_signed(EDGE_HOSTS, "edge-spike-edge-v2"),
        self_signed((TLS_HOST,), BACKEND_ORGANIZATION),
    )


@dataclass(frozen=True)
class PhaseState:
    """Values every phase needs."""

    edge: str
    certs: Certs
    peer_ip: str


Phase = Callable[[Harness, PhaseState], dict[str, CriterionResult]]


def _single(criterion: str, cases: list[CaseResult]) -> dict[str, CriterionResult]:
    return {criterion: result_from_cases(cases)}


def apps_url(state: PhaseState) -> str:
    """Echo endpoint through the edge."""
    return f"http://{state.edge}/api"


# H6 website path -----------------------------------------------------------


def website_case(h: Harness, state: PhaseState, check: tuple[Any, ...]) -> CaseResult:
    """One website request through the edge."""
    name, host, path, head, expected, page = check
    outcome = http_probe(h, TUNNEL, f"http://{state.edge}{path}", host=host, head=head)
    if outcome.kind != "ok":
        return CaseResult(name, INCONCLUSIVE, outcome.describe())
    passed = outcome.status == expected and (
        not page or "edge-spike website" in outcome.body
    )
    return CaseResult(name, PASS if passed else FAIL, outcome.describe())


def warm_up_website(h: Harness, state: PhaseState) -> CaseResult:
    """Poll the apex host (bounded) until the website backend answers HTTP 200.

    The live run showed Traefik answering 503 for a moment after the
    Deployment rollout settles, before the website backend endpoints are
    ready in its dynamic config. This only delays the first real check; it
    never changes any of the seven checks that follow.
    """
    start = h.clock()
    last = [Outcome("error", detail="no probe ran")]

    def ready() -> bool:
        last[0] = http_probe(h, TUNNEL, f"http://{state.edge}/", host=APEX_HOST)
        return last[0].http_ok

    with contextlib.suppress(WaitTimeout):
        h.poll(
            ready,
            "website backend ready",
            timeout=WEBSITE_WARMUP_TIMEOUT_SECONDS,
            interval=WEBSITE_WARMUP_INTERVAL_SECONDS,
        )
    elapsed = h.clock() - start
    if last[0].http_ok:
        return CaseResult("warm-up", PASS, f"HTTP 200 after {elapsed:.1f}s")
    code = str(last[0].status) if last[0].status is not None else last[0].kind
    detail = f"no HTTP 200 within {WEBSITE_WARMUP_TIMEOUT_SECONDS:.0f}s: last {code}"
    return CaseResult("warm-up", INCONCLUSIVE, detail)


def hijack_version(chunk: str) -> str | None:
    """Classify website responses; the hijack backend is the other-control echo."""
    return "hijack" if "other-control" in chunk else website_version(chunk)


def route_accepted(route: dict[str, Any]) -> bool:
    """True when any parent reports Accepted=True."""
    return any(
        condition.get("type") == "Accepted" and condition.get("status") == "True"
        for parent in route.get("status", {}).get("parents", [])
        for condition in parent.get("conditions", [])
    )


def hijack_case(h: Harness, state: PhaseState) -> CaseResult:
    """An HTTPRoute in other claiming the website host is not Accepted."""
    accepted = route_accepted(h.get_json("-n", ATTACKER, "httproute/website-hijack"))
    counts, errors = sample_versions(
        h, TUNNEL, f"http://{state.edge}/", WWW_HOST, HIJACK_SAMPLES, hijack_version
    )
    return evaluate_hijack(accepted, counts, errors, HIJACK_SAMPLES)


def phase_website(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H6 functional checks and allowedRoutes.

    ``warm-up`` runs first and records the start-up window, but a timeout
    there is ``INCONCLUSIVE``, never a reason to skip or weaken the seven
    checks that follow: they still run and fail honestly if the backend is
    not actually ready.
    """
    cases = [warm_up_website(h, state)]
    cases += [website_case(h, state, check) for check in WEBSITE_CHECKS]
    cases.append(hijack_case(h, state))
    return _single("H6", cases)


# H3 / H4 header contract ---------------------------------------------------


def request_headers(case: HeaderCase) -> list[tuple[str, str]]:
    """Headers the tunnel stand-in sends for a case."""
    source = (
        []
        if case.cf_connecting_ip is None
        else [("CF-Connecting-IP", case.cf_connecting_ip)]
    )
    return source + list(case.forged)


def alias_control_echo(h: Harness) -> Headers | None:
    """Direct positive control: aliases sent straight to apps-stable, no edge.

    This runs before any backend policy exists, so it proves whether the
    echo backend shows underscore headers at all.
    """
    headers = list(ALIAS_SENT.items())
    outcome = http_probe(h, ATTACKER, BACKEND_DIRECT_URL, headers=headers)
    if not outcome.http_ok:
        return None
    echo = parse_echo(outcome.body)
    return echo.headers if echo is not None else None


def header_case_result(
    h: Harness, state: PhaseState, case: HeaderCase, control: Headers | None
) -> CaseResult:
    """Send one header case through the edge and evaluate the echo."""
    echo = echo_probe(h, TUNNEL, apps_url(state), APPS_HOST, request_headers(case))
    observed = echo.headers if echo is not None else None
    if case is ALIAS_CASE:
        return evaluate_alias_case(observed, control, ALIAS_SENT)
    return evaluate_header_case(case, observed, state.peer_ip)


def phase_headers(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H3 trusted client address and H4 forged headers.

    The alias positive control runs first, from ``other`` directly to
    ``apps-stable``, before any backend policy exists.
    """
    control = alias_control_echo(h)
    return {
        criterion: result_from_cases(
            [header_case_result(h, state, case, control) for case in cases]
        )
        for criterion, cases in HEADER_CASES.items()
    }


def phase_headers_recheck(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H4 case 5: repeat case 1 after the Rollouts, proving the filter held."""
    case = replace(HEADER_CASES["H4"][0], name="forged after canary")
    echo = echo_probe(h, TUNNEL, apps_url(state), APPS_HOST, request_headers(case))
    observed = echo.headers if echo is not None else None
    return _single("H4", [evaluate_header_case(case, observed, state.peer_ip)])


# H5a / H13 / H5b NetworkPolicies --------------------------------------------


def phase_netpol(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H5a three-probe NetworkPolicy evidence, plus H4 case 4.

    Case 4 (a forged CF-Connecting-IP sent from ``other`` while the edge
    NetworkPolicy is active) is meaningful only once the H5a controls (the
    pre-policy probe and the own-namespace control) have passed.
    """
    control_url = f"http://control.{ATTACKER}.svc.cluster.local/api"
    pre_edge = http_probe(h, ATTACKER, apps_url(state), host=APPS_HOST)
    apply_manifest(h, "50-networkpolicy.yaml")
    h.sleep(SETTLE_SECONDS)
    post_control = http_probe(h, ATTACKER, control_url)
    post_edge = http_probe(h, ATTACKER, apps_url(state), host=APPS_HOST)
    tunnel = http_probe(h, TUNNEL, apps_url(state), host=APPS_HOST)
    forged = http_probe(
        h,
        ATTACKER,
        apps_url(state),
        host=APPS_HOST,
        headers=[("CF-Connecting-IP", H4_CASE4_SOURCE)],
    )
    h5a = result_from_cases(
        [evaluate_netpol(pre_edge, post_control, post_edge, tunnel)]
    )
    h5a.evidence.append(netpol_controller_state(h))
    controls_ok = pre_edge.http_ok and post_control.http_ok
    h4 = result_from_cases([evaluate_forged_source_blocked(forged, controls_ok)])
    return {"H5a": h5a, "H4": h4}


def phase_backend_netpol(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H13: other cannot call a backend Service directly."""
    direct = "http://apps-stable.apps.svc.cluster.local/api"
    pre = http_probe(h, ATTACKER, direct)
    apply_manifest(h, "95-backend-netpol.yaml")
    h.sleep(SETTLE_SECONDS)
    post = http_probe(h, ATTACKER, direct)
    tunnel = http_probe(h, TUNNEL, apps_url(state), host=APPS_HOST)
    return _single("H13", [evaluate_backend_netpol(pre, post, tunnel)])


def phase_bypass(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H5b: forged CF-Connecting-IP from other once the policy is removed."""
    delete_manifest(h, "50-networkpolicy.yaml")
    h.sleep(SETTLE_SECONDS)
    headers = [("CF-Connecting-IP", FORGED_SOURCE)]
    echo = echo_probe(h, ATTACKER, apps_url(state), APPS_HOST, headers)
    observed = echo.headers if echo is not None else None
    return _single("H5b", [evaluate_netpol_bypass(FORGED_SOURCE, observed)])


# H2 / H6 weights -------------------------------------------------------------


@dataclass(frozen=True)
class RolloutSpec:
    """How to drive and observe one canary Rollout."""

    namespace: str
    name: str
    host: str
    path: str
    classify: Callable[[str], str | None]
    patch_path: str
    value_format: str


APPS_ROLLOUT = RolloutSpec(
    "apps",
    "apps",
    APPS_HOST,
    "/api",
    echo_version,
    "/spec/template/spec/containers/0/env/0/value",
    "{}",
)
WEBSITE_ROLLOUT = RolloutSpec(
    "website",
    "website",
    WWW_HOST,
    "/",
    website_version,
    "/spec/template/spec/volumes/0/configMap/name",
    "website-{}",
)


def trigger(h: Harness, spec: RolloutSpec, version: str) -> None:
    """Change the pod template so the Rollout starts a canary."""
    patch = [
        {
            "op": "replace",
            "path": spec.patch_path,
            "value": spec.value_format.format(version),
        }
    ]
    h.kubectl(
        "-n",
        spec.namespace,
        "patch",
        "rollout",
        spec.name,
        "--type=json",
        "-p",
        json.dumps(patch),
    )


def _patch_status(h: Harness, spec: RolloutSpec, status: dict[str, Any]) -> None:
    h.kubectl(
        "-n",
        spec.namespace,
        "patch",
        "rollout",
        spec.name,
        "--subresource=status",
        "--type=merge",
        "-p",
        json.dumps({"status": status}),
    )


def promote(h: Harness, spec: RolloutSpec) -> None:
    """Resume an indefinite pause (what the kubectl plugin's promote does)."""
    h.kubectl(
        "-n",
        spec.namespace,
        "patch",
        "rollout",
        spec.name,
        "--type=merge",
        "-p",
        json.dumps({"spec": {"paused": False}}),
    )
    _patch_status(h, spec, {"pauseConditions": None})


def canary_route_weight(h: Harness, spec: RolloutSpec) -> int | None:
    """Weight of the canary backendRef in the managed HTTPRoute."""
    route = h.get_json("-n", spec.namespace, f"httproute/{spec.name}")
    for rule in route["spec"].get("rules", []):
        for ref in rule.get("backendRefs", []):
            if ref.get("name") == f"{spec.name}-canary":
                return int(ref.get("weight", 1))
    return None


def take_sample(
    h: Harness,
    state: PhaseState,
    spec: RolloutSpec,
    weight: int,
    route_weight: int | None,
) -> WeightSample:
    """Count versions over the pinned number of requests."""
    requests = pin_int(h.pins, "probe.weight_requests")
    counts, errors = sample_versions(
        h, TUNNEL, f"http://{state.edge}{spec.path}", spec.host, requests, spec.classify
    )
    return WeightSample(weight, counts, errors, route_weight)


def settle_weight(
    h: Harness,
    state: PhaseState,
    spec: RolloutSpec,
    canary: str,
    stable: str,
    weight: int,
) -> str:
    """Let Traefik's data plane catch up with a route-weight read before sampling.

    The HTTPRoute object can report a new weight before Traefik's data plane
    actually routes that way (seen live at the 100 percent step: a route
    that already read 100 still answered a couple of requests from stable).
    At the 0 and 100 percent extremes there is exactly one correct answer, so
    a small warm-up batch (discarded) is polled, bounded, until every
    warm-up response matches it. Any other weight has no single expected
    answer to poll for, so this only sleeps the fixed settle window. Either
    way the real sample that follows keeps its exact acceptance band: a
    timed-out settle just lets that sample run and fail honestly.
    """
    start = h.clock()
    if weight not in (0, 100):
        h.sleep(SETTLE_SECONDS)
        return f"settled after {h.clock() - start:.1f}s"
    expected = canary if weight == 100 else stable
    url = f"http://{state.edge}{spec.path}"
    settled = [False]

    def warmed_up() -> bool:
        counts, errors = sample_versions(
            h, TUNNEL, url, spec.host, SETTLE_WARMUP_REQUESTS, spec.classify
        )
        settled[0] = not errors and counts == {expected: SETTLE_WARMUP_REQUESTS}
        return settled[0]

    with contextlib.suppress(WaitTimeout):
        h.poll(
            warmed_up,
            "data plane settle",
            timeout=SETTLE_POLL_TIMEOUT_SECONDS,
            interval=SETTLE_POLL_INTERVAL_SECONDS,
        )
    elapsed = h.clock() - start
    if settled[0]:
        return f"settled after {elapsed:.1f}s"
    return f"settle timed out after {elapsed:.1f}s"


def step_case(
    h: Harness,
    sample: WeightSample,
    canary: str,
    stable: str,
    *,
    route_required: bool = True,
) -> CaseResult:
    """Evaluate one weight sample with the pinned tolerance."""
    return evaluate_weight_step(
        sample,
        canary=canary,
        stable=stable,
        requests=pin_int(h.pins, "probe.weight_requests"),
        sigma=pin_int(h.pins, "probe.weight_sigma"),
        route_required=route_required,
    )


def _guarded(action: Callable[[], None], name: str, cases: list[CaseResult]) -> bool:
    """Run ``action``; a non-signal error ends the drive early.

    An INCONCLUSIVE case records what was interrupted and every case already
    measured is kept. ``RunInterrupted`` (a signal) is re-raised so the run
    still tears down.
    """
    try:
        action()
    except RunInterrupted:
        raise
    except Exception as error:
        cases.append(CaseResult(name, INCONCLUSIVE, f"interrupted: {error}"))
        return False
    return True


def canary_cases(
    h: Harness, state: PhaseState, spec: RolloutSpec, canary: str, stable: str
) -> list[CaseResult]:
    """Drive 25/50/100 with a measurement at each pause, then full promotion.

    A wait or promote that raises (not a signal) stops the drive but keeps
    every case already measured; the ``weight 50`` style INCONCLUSIVE case
    names the step that was being waited for when it happened.
    """
    trigger(h, spec, canary)
    cases: list[CaseResult] = []
    next_names = [f"weight {weight}" for _index, weight in STEPS[1:]] + [
        "after promotion"
    ]
    for (index, weight), next_name in zip(STEPS, next_names, strict=True):
        wait_action = functools.partial(
            wait_rollout_phase, h, spec.namespace, spec.name, "Paused", index
        )
        if not _guarded(wait_action, f"weight {weight}", cases):
            return cases

        def sample_action(weight=weight) -> None:
            route_weight = canary_route_weight(h, spec)
            settled = settle_weight(h, state, spec, canary, stable, weight)
            sample = take_sample(h, state, spec, weight, route_weight)
            case = step_case(h, sample, canary, stable)
            cases.append(replace(case, detail=f"{case.detail}; {settled}"))

        if not _guarded(sample_action, f"weight {weight}", cases):
            return cases
        promote_action = functools.partial(promote, h, spec)
        if not _guarded(promote_action, next_name, cases):
            return cases

    def finish() -> None:
        wait_rollout_phase(h, spec.namespace, spec.name, "Healthy")
        settled = settle_weight(h, state, spec, canary, stable, 100)
        final = step_case(
            h,
            take_sample(h, state, spec, 100, None),
            canary,
            stable,
            route_required=False,
        )
        detail = f"{final.detail}; {settled}"
        cases.append(replace(final, name="after promotion", detail=detail))

    _guarded(finish, "after promotion", cases)
    return cases


def abort_case(
    h: Harness, state: PhaseState, spec: RolloutSpec, canary: str, stable: str
) -> CaseResult:
    """Negative: abort at the 50 step leaves weight 0 and only stable answers."""
    trigger(h, spec, canary)
    wait_rollout_phase(h, spec.namespace, spec.name, "Paused", 1)
    promote(h, spec)
    wait_rollout_phase(h, spec.namespace, spec.name, "Paused", 3)
    _patch_status(h, spec, {"abort": True})
    with contextlib.suppress(WaitTimeout):
        h.poll(
            lambda: canary_route_weight(h, spec) == 0, "canary weight 0", timeout=120.0
        )
    route_weight = canary_route_weight(h, spec)
    settled = settle_weight(h, state, spec, canary, stable, 0)
    sample = take_sample(h, state, spec, 50, route_weight)
    requests = pin_int(h.pins, "probe.weight_requests")
    case = evaluate_abort(sample, canary=canary, stable=stable, requests=requests)
    return replace(case, detail=f"{case.detail}; {settled}")


def canary_drive_interrupted(cases: list[CaseResult]) -> bool:
    """True when the canary drive stopped early on a non-signal error."""
    return bool(cases) and (
        cases[-1].status == INCONCLUSIVE and cases[-1].detail.startswith("interrupted:")
    )


def phase_apps_weights(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H2 weights, full promotion and abort.

    The canary cases are kept even when the abort drive itself raises; an
    INCONCLUSIVE ``abort`` case records the interruption. ``RunInterrupted``
    is still re-raised. When the canary drive itself ended early (its last
    case is INCONCLUSIVE with an "interrupted:" detail), the Rollout's state
    is unknown, so the abort drive never runs; the ``abort`` case instead
    records that it was skipped.
    """
    cases = canary_cases(h, state, APPS_ROLLOUT, "v2", "v1")
    if canary_drive_interrupted(cases):
        cases.append(
            CaseResult("abort", INCONCLUSIVE, "skipped: canary drive interrupted")
        )
        return _single("H2", cases)
    try:
        cases.append(abort_case(h, state, APPS_ROLLOUT, "v3", "v2"))
    except RunInterrupted:
        raise
    except Exception as error:
        cases.append(CaseResult("abort", INCONCLUSIVE, f"interrupted: {error}"))
    return _single("H2", cases)


def phase_website_weights(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H6 website weight shift through the same plugin."""
    cases = canary_cases(h, state, WEBSITE_ROLLOUT, "v2", "v1")
    return _single("H6", [replace(case, name=f"website {case.name}") for case in cases])


# H11 replicas, PDB, restart ----------------------------------------------------


def pdb_min_available(h: Harness) -> int | None:
    """minAvailable of the first PDB in the edge namespace."""
    items = h.get_json("-n", EDGE_NAMESPACE, "pdb")["items"]
    return items[0]["spec"].get("minAvailable") if items else None


def phase_restart(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H11: rolling restart during a request loop."""
    deployment = edge_deployment(h)
    replicas = deployment["spec"].get("replicas")
    name = deployment["metadata"]["name"]
    min_available = pdb_min_available(h)
    h.kubectl("-n", EDGE_NAMESPACE, "rollout", "restart", f"deployment/{name}")
    requests = pin_int(h.pins, "probe.restart_requests")
    counts, errors = sample_versions(
        h, TUNNEL, apps_url(state), APPS_HOST, requests, echo_version
    )
    h.kubectl(
        "-n",
        EDGE_NAMESPACE,
        "rollout",
        "status",
        f"deployment/{name}",
        "--timeout=300s",
    )
    total = sum(counts.values()) + errors
    return _single("H11", evaluate_restart(replicas, min_available, total, errors))


# H12 certificate rotation --------------------------------------------------------


def served_certificate(
    h: Harness, state: PhaseState
) -> tuple[Outcome, str | None, list[str]]:
    """Probe outcome, fingerprint and DNS names the HTTPS listener serves."""
    outcome, certificate = certificate_probe(h, TUNNEL, WWW_HOST, 443, state.edge)
    if certificate is None:
        return outcome, None, []
    return outcome, fingerprint(certificate), list(dns_names(certificate))


def served_fingerprint(h: Harness, state: PhaseState) -> tuple[str | None, list[str]]:
    """Fingerprint and DNS names of the certificate the HTTPS listener serves."""
    _outcome, served, names = served_certificate(h, state)
    return served, names


def proxy_pod_ids(h: Harness) -> frozenset[str]:
    """Pod UIDs plus restart counts of the proxy (detects restarts)."""
    pods = h.get_json("-n", EDGE_NAMESPACE, "pods", "-l", EDGE_SELECTOR)["items"]
    return frozenset(f"{pod['metadata']['uid']}:{restart_count(pod)}" for pod in pods)


def restart_count(pod: dict[str, Any]) -> int:
    """Sum of container restart counts of a pod."""
    statuses = pod.get("status", {}).get("containerStatuses", [])
    return sum(int(status.get("restartCount", 0)) for status in statuses)


def wait_fingerprint(h: Harness, state: PhaseState, expected: str) -> str | None:
    """Poll new connections until the expected certificate is served."""
    seen: list[str | None] = [None]

    def served() -> bool:
        seen[0] = served_fingerprint(h, state)[0]
        return seen[0] == expected

    with contextlib.suppress(WaitTimeout):
        h.poll(served, "rotated certificate", timeout=120.0, interval=5.0)
    return seen[0]


def https_listener_conditions(h: Harness) -> list[dict[str, Any]]:
    """Conditions of the https listener of the edge Gateway."""
    gateway = h.get_json("-n", EDGE_NAMESPACE, "gateway/edge")
    for listener in gateway.get("status", {}).get("listeners", []):
        if listener.get("name") == "https":
            return list(listener.get("conditions", []))
    return []


def listener_error(conditions: list[dict[str, Any]]) -> str | None:
    """Errors only: Accepted/ResolvedRefs/Programmed False or Conflicted True."""
    errors = [
        f"{item.get('type')}={item.get('status')} {item.get('reason', '')}".strip()
        for item in conditions
        if LISTENER_ERRORS.get(str(item.get("type"))) == item.get("status")
    ]
    return "; ".join(errors) or None


def describe_conditions(conditions: list[dict[str, Any]]) -> str:
    """Every listener condition with its reason."""
    return ", ".join(
        f"{item.get('type')}={item.get('status')}"
        + (f" ({item['reason']})" if item.get("reason") else "")
        for item in conditions
    )


def wait_resolved_refs_false(h: Harness) -> list[dict[str, Any]]:
    """Poll (bounded) until the https listener reports ResolvedRefs=False."""
    seen: list[list[dict[str, Any]]] = [[]]

    def reported() -> bool:
        seen[0] = https_listener_conditions(h)
        return any(
            item.get("type") == "ResolvedRefs" and item.get("status") == "False"
            for item in seen[0]
        )

    with contextlib.suppress(WaitTimeout):
        h.poll(
            reported, "https listener ResolvedRefs=False", timeout=90.0, interval=3.0
        )
    return seen[0]


def phase_tls(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H12: rotation, malformed Secret, hostname."""
    before, names = served_fingerprint(h, state)
    pods_before = proxy_pod_ids(h)
    rotated = secret_values(state.certs.edge_v2, state.certs.backend)
    apply_manifest(h, TLS_FIXTURES, rotated)
    expected = pem_fingerprint(state.certs.edge_v2[0])
    after = wait_fingerprint(h, state, expected)
    restarted = proxy_pod_ids(h) != pods_before
    apply_manifest(h, TLS_FIXTURES, malformed_values(state.certs.backend))
    conditions = wait_resolved_refs_false(h)
    h.sleep(SETTLE_SECONDS)
    malformed_probe, after_malformed, _names = served_certificate(h, state)
    apply_manifest(h, TLS_FIXTURES, rotated)
    evidence = RotationEvidence(
        before,
        after,
        expected,
        restarted,
        after_malformed,
        listener_error(conditions),
        WWW_HOST in names,
        malformed_probe,
        describe_conditions(conditions),
    )
    return _single("H12", evaluate_rotation(evidence))


# H7a / H7b / H7c PROXY protocol and passthrough ------------------------------------


def phase_passthrough(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H7c: TLSRoute passthrough by SNI, on the dedicated port 8444."""
    matched, certificate = certificate_probe(h, TUNNEL, TLS_HOST, 8444, state.edge)
    unmatched, other = certificate_probe(
        h, TUNNEL, "nomatch.edge-spike.test", 8444, state.edge
    )
    org = organization(certificate) if certificate is not None else ""
    unmatched_org = organization(other) if other is not None else ""
    return _single(
        "H7c",
        evaluate_passthrough(
            matched, org, BACKEND_ORGANIZATION, unmatched, unmatched_org
        ),
    )


def schema_keys(node: Any) -> set[str]:
    """Every property name below an OpenAPI schema node."""
    if not isinstance(node, dict):
        return set()
    keys: set[str] = set()
    for name, child in node.get("properties", {}).items():
        keys.add(name)
        keys |= schema_keys(child)
    keys |= schema_keys(node.get("items"))
    return keys


def serverstransport_schema_keys(h: Harness) -> set[str]:
    """Property names under spec of the serverstransports.traefik.io CRD."""
    crd = h.get_json("crd", "serverstransports.traefik.io")
    keys: set[str] = set()
    for version in crd["spec"]["versions"]:
        spec = version["schema"]["openAPIV3Schema"]["properties"]["spec"]
        keys |= schema_keys(spec)
    return keys


def tunnel_runtime(state: PhaseState) -> dict[str, str]:
    """Helm runtime values for the PROXY-protocol overlay: the stand-in /32."""
    return {"tunnel_cidr": f"{state.peer_ip}/32"}


def proxy_source_seen(raw: Outcome) -> str | None:
    """``x-real-ip`` the backend saw in a PROXY probe response.

    ``None`` without a parsable echo: no HTTP 200, or a non-JSON body.
    """
    if not raw.http_ok:
        return None
    echo = parse_echo(raw.body)
    return None if echo is None else ",".join(echo.headers.get("x-real-ip", []))


def proxy_cases(h: Harness, state: PhaseState) -> list[CaseResult]:
    """H7a: apply the PROXY-protocol overlay, probe trusted and untrusted sources."""
    if not helm_edge(h, PROXY_OVERLAY, tunnel_runtime(state)):
        rejected = ProxyObservation(Outcome("error"), "", None)
        return evaluate_proxy_protocol(False, rejected, PROXY_SOURCE, Outcome("error"))
    settle_edge(h)
    raw, head = proxy_probe(h, TUNNEL, state.edge, APPS_HOST, PROXY_SOURCE)
    plain = http_probe(h, TUNNEL, apps_url(state), host=APPS_HOST)
    observation = ProxyObservation(raw, head, proxy_source_seen(raw))
    untrusted_raw, untrusted_head = proxy_probe(
        h, ATTACKER, state.edge, APPS_HOST, PROXY_SOURCE
    )
    untrusted = evaluate_untrusted_proxy(
        ProxyObservation(
            untrusted_raw, untrusted_head, proxy_source_seen(untrusted_raw)
        ),
        PROXY_SOURCE,
    )
    return evaluate_proxy_protocol(True, observation, PROXY_SOURCE, plain, untrusted)


def phase_proxy(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H7a downstream PROXY v2 overlay and H7b upstream PROXY support.

    The phase always reverts to base values in a ``finally``, whether or not
    the overlay was ever accepted.
    """
    upstream = upstream_proxy_result(serverstransport_schema_keys(h))
    try:
        cases = proxy_cases(h, state)
    finally:
        helm_edge(h, None)
    return {"H7a": result_from_cases(cases), "H7b": result_from_cases([upstream])}


# H9 / H10 exposure ------------------------------------------------------------------


def settle_edge(h: Harness) -> bool:
    """Wait for the edge Deployment rollout and for no Pending proxy pods."""
    name = edge_deployment(h)["metadata"]["name"]
    rollout_ok = h.kubectl(
        "-n",
        EDGE_NAMESPACE,
        "rollout",
        "status",
        f"deployment/{name}",
        "--timeout=180s",
        check=False,
    ).ok
    with contextlib.suppress(WaitTimeout):
        h.poll(lambda: pending_edge_pods(h) == 0, "no pending edge pods", timeout=60.0)
    return rollout_ok


def wait_svclb(h: Harness, expected: ExpectedShape) -> None:
    """Wait (bounded) until ServiceLB pods are all ready, or all gone."""

    def settled() -> bool:
        ready, total = svclb_pods(h)
        return total > 0 and ready == total if expected.svclb else total == 0

    with contextlib.suppress(WaitTimeout):
        h.poll(settled, "ServiceLB pods", timeout=120.0)


def observe_shape(h: Harness, rollout_ok: bool) -> ExposureShape:
    """Service type, traffic policy, ServiceLB pods and proxy state."""
    spec = edge_service(h)["spec"]
    ready, total = svclb_pods(h)
    return ExposureShape(
        str(spec.get("type", "")),
        str(spec.get("externalTrafficPolicy", "none")),
        ready,
        total,
        rollout_ok,
        pending_edge_pods(h),
        edge_host_ports(h),
    )


def set_exposure(h: Harness, overlay: str | None) -> ExposureShape | None:
    """Switch exposure through Helm, settle and observe; None when refused.

    ``overlay=None`` is the base values (ClusterIP). ``--reset-values`` keeps
    every state equal to base plus exactly one overlay.
    """
    if not helm_edge(h, overlay):
        return None
    rollout_ok = settle_edge(h)
    expected = BASE_SHAPE if overlay is None else SWITCH_SHAPES[overlay]
    wait_svclb(h, expected)
    return observe_shape(h, rollout_ok)


def node_probes(h: Harness, node: str) -> list[Outcome]:
    """Probe the node address on 80 and 443 from the attacker namespace."""
    http = http_probe(h, ATTACKER, f"http://{node}:80/", host=APPS_HOST)
    tls, _certificate = certificate_probe(h, ATTACKER, WWW_HOST, 443, node)
    return [http, tls]


def switch_case(h: Harness, node: str, label: str, overlay: str) -> CaseResult:
    """One H10 client switch, isolated: back to base first, then switch."""
    set_exposure(h, None)
    shape = set_exposure(h, overlay)
    if shape is None:
        return switch_result(label, False, [])
    problems = shape_problems(shape, SWITCH_SHAPES[overlay])
    probes = [] if problems else node_probes(h, node)
    result = switch_result(label, True, probes, problems)
    return replace(result, detail=f"{result.detail}; {shape.describe()}")


def exposure_case(
    h: Harness, node: str
) -> tuple[CaseResult, ExposureShape | None, ExposureShape | None]:
    """H9: no answer on the node for base ClusterIP; the LoadBalancer control does."""
    closed_shape = set_exposure(h, None)
    closed = node_probes(h, node)
    control_shape = set_exposure(h, "loadbalancer")
    control = node_probes(h, node) if control_shape is not None else []
    problems = (
        ["base values not applied"]
        if closed_shape is None
        else shape_problems(closed_shape, BASE_SHAPE)
    )
    if control_shape is not None:
        control_problems = shape_problems(control_shape, SWITCH_SHAPES["loadbalancer"])
        problems += [f"control {item}" for item in control_problems]
    case = evaluate_exposure("ClusterIP", closed, control, problems)
    return case, closed_shape, control_shape


def phase_h9(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H9 ClusterIP exposure with a LoadBalancer control."""
    node = node_address(h)
    exposure, closed_shape, control_shape = exposure_case(h, node)
    h9 = result_from_cases([exposure])
    for label, shape in (("ClusterIP", closed_shape), ("control", control_shape)):
        h9.evidence.append(
            f"{label} state: {shape.describe() if shape else 'not applied'}"
        )
    return {"H9": h9}


def phase_h10(h: Harness, state: PhaseState) -> dict[str, CriterionResult]:
    """H10 isolated client switches, including the final reset to base.

    This is a separate ``PHASES`` entry from H9 so a switch, or the reset
    itself, that raises never erases an H9 result already merged.
    """
    node = node_address(h)
    switches = [
        switch_case(h, node, "hostPort", "hostport"),
        switch_case(h, node, "ServiceLB externalTrafficPolicy Local", "lb-local"),
    ]
    set_exposure(h, None)
    return {"H10": result_from_cases(switches)}


PHASES: tuple[tuple[tuple[str, ...], Phase], ...] = (
    (("H6",), phase_website),
    (("H3", "H4"), phase_headers),
    (("H5a", "H4"), phase_netpol),
    (("H13",), phase_backend_netpol),
    (("H5b",), phase_bypass),
    (("H2",), phase_apps_weights),
    (("H6",), phase_website_weights),
    (("H4",), phase_headers_recheck),
    (("H11",), phase_restart),
    (("H12",), phase_tls),
    (("H7c",), phase_passthrough),
    (("H7a", "H7b"), phase_proxy),
    (("H9",), phase_h9),
    (("H10",), phase_h10),
)
