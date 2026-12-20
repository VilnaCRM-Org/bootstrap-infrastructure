"""Pure verdict rules for the k3d edge harness (PRD criteria H2 to H13).

Nothing here touches a cluster. Each rule turns probe observations into a
``CaseResult``; ``aggregate`` folds cases into one status with the precedence
FAIL > INCONCLUSIVE > PASS. Findings never change a status.
"""

from __future__ import annotations

import ipaddress
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

PASS = "PASS"  # nosec B105 - verdict label, not a credential
FAIL = "FAIL"
INCONCLUSIVE = "INCONCLUSIVE"
FINDING = "FINDING"
UNSUPPORTED = "UNSUPPORTED"
NOT_TESTED = "NOT_TESTED"
NOT_APPLICABLE = "N/A"

CLIENT_HEADERS = ("x-real-ip", "x-forwarded-for", "forwarded", "cf-connecting-ip")
FINDING_NOT_VALIDATED = (
    "edge does not validate CF-Connecting-IP; Cloudflare guarantees a single IP"
)
FINDING_PEER_MISMATCH = "peer address at the backend is not the stand-in pod IP"
FINDING_NETPOL_ONLY = "NetworkPolicy is the only trust boundary"
FINDING_CERT_DROPPED = (
    "listener drops invalid certificate; previous certificate not kept"
)
FINDING_NO_STRICT_PROXY = "no strict PROXY mode: a trusted source may omit the header"
FINDING_UNKNOWN_SNI_CERT = "unknown SNI answered with a non-backend certificate"
H7B_REASON = (
    "not available through the Gateway API path: the HTTP ServersTransport has "
    "no proxyProtocol; TCP PROXY needs IngressRouteTCP and ServersTransportTCP"
)
BLOCKED_KINDS = frozenset({"timeout", "refused"})
ANSWER_KINDS = frozenset({"ok", "tls_error"})
REJECTED_ERROR_DETAILS = frozenset({"exit 52", "exit 56"})

Headers = Mapping[str, Sequence[str]]


@dataclass(frozen=True)
class Outcome:
    """Result of one in-cluster probe.

    ``kind`` is ``ok`` (HTTP response), ``timeout``, ``refused``, ``tls_error``
    or ``error``; ``status`` is the HTTP status for ``ok``.
    """

    kind: str
    status: int | None = None
    body: str = ""
    detail: str = ""

    @property
    def http_ok(self) -> bool:
        """True for an HTTP 200 answer."""
        return self.kind == "ok" and self.status == 200

    def describe(self) -> str:
        """Short evidence text (a TLS probe has no HTTP status)."""
        if self.kind == "ok":
            return "TLS handshake ok" if self.status is None else f"HTTP {self.status}"
        return f"{self.kind}{': ' + self.detail if self.detail else ''}"


def rejected(outcome: Outcome) -> bool:
    """True when a probe outcome is a rejection, not an inconclusive error.

    ``refused``, ``timeout`` and ``tls_error`` are rejections outright; an
    ``error`` only counts when curl's exit code names a connection reset (52)
    or an empty reply (56), the two shapes a trusted-source rejection takes
    over a plain connection.
    """
    if outcome.kind in {"refused", "timeout", "tls_error"}:
        return True
    return outcome.kind == "error" and outcome.detail in REJECTED_ERROR_DETAILS


@dataclass(frozen=True)
class CaseResult:
    """One evaluated case inside a criterion."""

    name: str
    status: str
    detail: str
    findings: tuple[str, ...] = ()


@dataclass(frozen=True)
class HeaderCase:
    """A request sent through the edge: optional CF-Connecting-IP and forgeries."""

    name: str
    cf_connecting_ip: str | None
    forged: tuple[tuple[str, str], ...] = ()


def worst(statuses: Iterable[str]) -> str:
    """Fold statuses: FAIL > INCONCLUSIVE > PASS.

    A uniform set keeps its status (UNSUPPORTED, FINDING); NOT_TESTED and
    NOT_APPLICABLE cases are ignored beside others; PASS with FINDING is a
    FINDING; any other mix is inconclusive.
    """
    seen = set(statuses)
    if FAIL in seen:
        return FAIL
    if len(seen) > 1:
        seen.discard(NOT_TESTED)
        seen.discard(NOT_APPLICABLE)
    if len(seen) == 1:
        return next(iter(seen))
    if seen and seen <= {PASS, FINDING}:
        return FINDING
    return INCONCLUSIVE


def aggregate(cases: Sequence[CaseResult]) -> tuple[str, list[str], list[str]]:
    """Fold cases into (status, evidence lines, unique findings)."""
    evidence = [f"{case.name}: {case.status} ({case.detail})" for case in cases]
    findings: list[str] = []
    for case in cases:
        findings.extend(item for item in case.findings if item not in findings)
    return worst(case.status for case in cases), evidence, findings


def tolerance(requests: int, weight_percent: int, sigma: float) -> tuple[int, int]:
    """Accepted canary count range for a weight step (binomial, k sigma).

    0 and 100 percent are exact. For 200 requests and 3 sigma, 25 percent
    accepts 32..68 responses and 50 percent 79..121, so the bands of the two
    steps do not overlap.
    """
    if requests <= 0:
        raise ValueError("requests must be positive")
    if weight_percent <= 0:
        return 0, 0
    if weight_percent >= 100:
        return requests, requests
    share = weight_percent / 100
    mean = requests * share
    spread = sigma * math.sqrt(requests * share * (1 - share))
    return max(0, math.ceil(mean - spread)), min(requests, math.floor(mean + spread))


@dataclass(frozen=True)
class WeightSample:
    """Responses counted per version while a Rollout step is paused."""

    weight: int
    counts: Mapping[str, int]
    errors: int
    route_weight: int | None


def evaluate_weight_step(
    sample: WeightSample,
    *,
    canary: str,
    stable: str,
    requests: int,
    sigma: float,
    route_required: bool = True,
) -> CaseResult:
    """PASS when the canary share is within tolerance of the step weight.

    At a paused step the HTTPRoute canary weight must be readable and equal
    to the step weight; only the sample after full promotion has no weight.
    A route-weight mismatch (or an unreadable required weight) is checked
    before the incomplete-traffic guard, so it is never masked by failed
    requests.
    """
    name = f"weight {sample.weight}"
    unexpected = sorted(set(sample.counts) - {canary, stable})
    if unexpected:
        return CaseResult(name, FAIL, f"unexpected versions {unexpected}")
    if route_required and sample.route_weight is None:
        return CaseResult(name, FAIL, "HTTPRoute canary weight not found")
    if sample.route_weight is not None and sample.route_weight != sample.weight:
        detail = (
            f"HTTPRoute canary weight {sample.route_weight}, expected {sample.weight}"
        )
        return CaseResult(name, FAIL, detail)
    if sample.errors or sum(sample.counts.values()) != requests:
        return CaseResult(name, INCONCLUSIVE, f"{sample.errors} failed requests")
    low, high = tolerance(requests, sample.weight, sigma)
    observed = sample.counts.get(canary, 0)
    status = PASS if low <= observed <= high else FAIL
    return CaseResult(
        name, status, f"{canary}={observed} of {requests}, accepted {low}..{high}"
    )


def evaluate_abort(
    sample: WeightSample, *, canary: str, stable: str, requests: int
) -> CaseResult:
    """Abort at 50: canary weight 0 and every one of N responses is stable.

    A stuck canary weight is FAIL even with failed requests; the weight check
    runs before the incomplete-traffic guard.
    """
    if sample.route_weight != 0:
        return CaseResult(
            "abort", FAIL, f"canary weight {sample.route_weight} after abort"
        )
    total = sum(sample.counts.values())
    if sample.errors or total != requests:
        detail = f"{sample.errors} failed requests, {total} of {requests} answered"
        return CaseResult("abort", INCONCLUSIVE, detail)
    unexpected = sorted(set(sample.counts) - {stable})
    detail = f"{stable}={sample.counts.get(stable, 0)} of {requests}"
    if unexpected:
        return CaseResult("abort", FAIL, f"{detail}; unexpected versions {unexpected}")
    return CaseResult("abort", PASS, f"{detail}; {canary}=0 after abort")


def is_single_ip(value: str) -> bool:
    """True when the value is exactly one IPv4 or IPv6 address."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


HEADER_VALUE_SPLIT = re.compile(r"[\s,;=\"\[\]]+")


def value_tokens(value: str) -> list[str]:
    """Split a header value the same way for a forged marker and an observed one."""
    return [token for token in HEADER_VALUE_SPLIT.split(value) if token]


def forged_markers(value: str) -> list[str]:
    """The IP addresses inside a forged header value (the value itself if none)."""
    addresses = [token for token in value_tokens(value) if is_single_ip(token)]
    return addresses or [value]


def normalize_header_name(name: str) -> str:
    """Case-insensitive header name with underscores treated as hyphens."""
    return name.lower().replace("_", "-")


def marker_matches(marker: str, seen: str) -> bool:
    """A marker leaked into an observed value.

    An address marker must equal a whole token of the observed value split
    the same way, so ``198.51.100.1`` never matches ``198.51.100.12``. A
    marker that is not an address (the whole forged value, when it carries no
    address) keeps a plain substring test.
    """
    if is_single_ip(marker):
        return marker in value_tokens(seen)
    return marker in seen


def forged_leaks(forged: Sequence[tuple[str, str]], observed: Headers) -> list[str]:
    """Header values at the backend that carry any forged address.

    Header names are compared after normalisation, so an alias spelling such
    as ``X_Real_IP`` is checked against the same canonical name as
    ``X-Real-IP``.
    """
    markers = [marker for _name, value in forged for marker in forged_markers(value)]
    return sorted(
        f"{header}={seen}"
        for header, values in observed.items()
        if normalize_header_name(header) in CLIENT_HEADERS
        for seen in values
        if any(marker_matches(marker, seen) for marker in markers)
    )


def _peer_finding(observed: Headers, peer_ip: str) -> tuple[str, ...]:
    """Record a finding whenever X-Real-IP is not exactly the stand-in peer.

    X-Real-IP and XFF are never trusted under the contract, so a mismatch is
    recorded but never changes the case status.
    """
    real = list(observed.get("x-real-ip", ()))
    return () if real == [peer_ip] else (FINDING_PEER_MISMATCH,)


def _cf_status(case: HeaderCase, observed: Headers) -> tuple[str, str, tuple[str, ...]]:
    """CF-Connecting-IP and Forwarded rules of the header contract.

    ``Forwarded`` must never reach the backend. CF-Connecting-IP must equal
    the value sent, or be absent when none was sent; the edge never creates
    or drops it. A malformed value that passes through unchanged is a
    non-blocking finding, never a failure.
    """
    if observed.get("forwarded"):
        return FAIL, "Forwarded present at the backend", ()
    seen = list(observed.get("cf-connecting-ip", ()))
    source = case.cf_connecting_ip
    if source is None:
        if seen:
            return FAIL, f"CF-Connecting-IP {seen} created without a client value", ()
        return PASS, "no CF-Connecting-IP, no Forwarded", ()
    if seen != [source]:
        return FAIL, f"CF-Connecting-IP {seen}, expected [{source!r}]", ()
    finding = () if is_single_ip(source) else (FINDING_NOT_VALIDATED,)
    return PASS, "CF-Connecting-IP unchanged", finding


def evaluate_header_case(
    case: HeaderCase, observed: Headers | None, peer_ip: str
) -> CaseResult:
    """Apply the PRD header contract to what the echo backend saw.

    Used for H3 and H4 cases 1, 2 and 5: a leak of any forged value fails the
    case outright; otherwise the CF-Connecting-IP/Forwarded rule decides the
    status and the peer check is recorded as a finding that never changes it.
    """
    if observed is None:
        return CaseResult(case.name, INCONCLUSIVE, "no echo response")
    leaks = forged_leaks(case.forged, observed)
    if leaks:
        return CaseResult(case.name, FAIL, f"forged value reached backend: {leaks}")
    status, detail, findings = _cf_status(case, observed)
    return CaseResult(
        case.name, status, detail, findings + _peer_finding(observed, peer_ip)
    )


def _arrived_aliases(
    control: Headers, sent: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    """Alias names from ``sent`` that arrived in the control echo with their marker."""
    arrived: list[str] = []
    missing: list[str] = []
    for name, marker in sent.items():
        normalized = normalize_header_name(name)
        values = [
            value
            for header, header_values in control.items()
            for value in header_values
            if normalize_header_name(header) == normalized
        ]
        (arrived if marker in values else missing).append(name)
    return arrived, missing


def evaluate_alias_case(
    observed: Headers | None, control: Headers | None, sent: Mapping[str, str]
) -> CaseResult:
    """H4 case 3: alias headers stripped at the edge, demonstrable direct.

    The positive control sends the same aliases directly, no edge involved.
    A leak through the edge always fails the case; otherwise it is PASS only
    when every alias arrived in the control, and a FINDING (never PASS) when
    only some or none did.
    """
    name = "forged alias headers"
    if observed is None:
        return CaseResult(name, INCONCLUSIVE, "no echo response")
    leaks = forged_leaks(list(sent.items()), observed)
    if leaks:
        return CaseResult(name, FAIL, f"forged value reached backend: {leaks}")
    if control is None:
        return CaseResult(name, INCONCLUSIVE, "no control echo")
    _arrived, missing = _arrived_aliases(control, sent)
    if missing:
        detail = f"alias headers not demonstrable: {sorted(missing)}"
        return CaseResult(name, FINDING, detail, (detail,))
    return CaseResult(name, PASS, "every alias header arrived in the direct control")


def evaluate_forged_source_blocked(main: Outcome, controls_ok: bool) -> CaseResult:
    """H4 case 4: a forged CF-Connecting-IP from other must be blocked, not answered.

    PASS needs both a block (refused or timeout) and the H5a controls to have
    passed; any HTTP answer is a FAIL regardless of the controls.
    """
    name = "forged CF-Connecting-IP from other"
    if main.kind == "ok":
        return CaseResult(name, FAIL, f"answered: {main.describe()}")
    if not controls_ok:
        detail = f"H5a controls did not pass; {main.describe()}"
        return CaseResult(name, INCONCLUSIVE, detail)
    if main.kind in BLOCKED_KINDS:
        return CaseResult(name, PASS, main.describe())
    return CaseResult(name, INCONCLUSIVE, main.describe())


def evaluate_netpol_bypass(forged_source: str, observed: Headers | None) -> CaseResult:
    """H5b: without the NetworkPolicy, is a forged CF-Connecting-IP trusted?"""
    if observed is None:
        return CaseResult("H5b", INCONCLUSIVE, "no echo response")
    if list(observed.get("cf-connecting-ip", ())) == [forged_source]:
        return CaseResult(
            "H5b",
            FINDING,
            "forged CF-Connecting-IP reached the backend",
            (FINDING_NETPOL_ONLY,),
        )
    return CaseResult("H5b", PASS, "edge did not forward CF-Connecting-IP from other")


def _probes(labelled: Sequence[tuple[str, Outcome]]) -> str:
    return "; ".join(f"{label} {outcome.describe()}" for label, outcome in labelled)


def evaluate_netpol(
    pre_edge: Outcome, post_control: Outcome, post_edge: Outcome, tunnel: Outcome
) -> CaseResult:
    """H5a three-probe rule: a block counts only with both controls passing.

    A refused connection and a timeout both count as blocked. The detail
    always lists all four probe outcomes.
    """
    probes = _probes(
        (
            ("pre-policy other to edge", pre_edge),
            ("own-namespace control", post_control),
            ("post-policy other to edge", post_edge),
            ("cloudflared to edge", tunnel),
        )
    )
    if not pre_edge.http_ok:
        status, reason = INCONCLUSIVE, "pre-policy probe did not get HTTP 200"
    elif not post_control.http_ok:
        status, reason = INCONCLUSIVE, "own-namespace control did not get HTTP 200"
    elif post_edge.kind not in BLOCKED_KINDS:
        status = FAIL if post_edge.kind == "ok" else INCONCLUSIVE
        reason = "other to edge not blocked"
    elif not tunnel.http_ok:
        status, reason = FAIL, "cloudflared to edge did not get HTTP 200"
    else:
        status, reason = PASS, "other to edge blocked"
    return CaseResult("H5a", status, f"{reason}; {probes}")


def evaluate_backend_netpol(
    pre_direct: Outcome, post_direct: Outcome, tunnel: Outcome
) -> CaseResult:
    """H13: direct other-to-backend access is refused, the edge path still works."""
    probes = _probes(
        (
            ("pre-policy other to backend", pre_direct),
            ("post-policy other to backend", post_direct),
            ("cloudflared to edge", tunnel),
        )
    )
    if not pre_direct.http_ok:
        status, reason = INCONCLUSIVE, "pre-policy probe did not get HTTP 200"
    elif post_direct.kind == "ok":
        status, reason = FAIL, "backend is open to namespace other"
    elif post_direct.kind not in BLOCKED_KINDS:
        status, reason = INCONCLUSIVE, "direct probe neither answered nor blocked"
    elif not tunnel.http_ok:
        status, reason = FAIL, "edge path did not get HTTP 200"
    else:
        status, reason = PASS, "direct probe blocked"
    return CaseResult("H13", status, f"{reason}; {probes}")


def _describe_all(probes: Sequence[Outcome]) -> str:
    return ", ".join(probe.describe() for probe in probes) or "none"


def evaluate_exposure(
    name: str,
    closed: Sequence[Outcome],
    control: Sequence[Outcome],
    problems: Sequence[str] = (),
) -> CaseResult:
    """H9: no answer on the node address while the control answers.

    ``problems`` lists Service/ServiceLB states that make the probes
    meaningless (the switch was not in effect). After the switch-state and
    control checks, closed-probe precedence is: any answer (``ok`` or
    ``tls_error``) is FAIL, even beside an exec error on the other probe;
    otherwise any exec error is INCONCLUSIVE; otherwise PASS only when every
    closed probe is ``refused`` or ``timeout``. No closed probe at all is
    also INCONCLUSIVE.
    """
    probes = f"closed: {_describe_all(closed)}; control: {_describe_all(control)}"
    if problems:
        detail = f"switch not in effect: {'; '.join(problems)}; {probes}"
        return CaseResult(name, INCONCLUSIVE, detail)
    if not control or not all(probe.kind in ANSWER_KINDS for probe in control):
        return CaseResult(name, INCONCLUSIVE, f"control did not answer; {probes}")
    if not closed:
        return CaseResult(name, INCONCLUSIVE, f"no closed probe ran; {probes}")
    if any(probe.kind in ANSWER_KINDS for probe in closed):
        return CaseResult(name, FAIL, f"node address answered; {probes}")
    if any(probe.kind == "error" for probe in closed):
        return CaseResult(name, INCONCLUSIVE, f"closed probe exec error; {probes}")
    return CaseResult(name, PASS, probes)


@dataclass(frozen=True)
class ExposureShape:
    """Observed Service, ServiceLB and proxy rollout state of one switch."""

    service_type: str
    traffic_policy: str
    svclb_ready: int
    svclb_total: int
    rollout_ok: bool
    pending: int
    host_ports: tuple[int, ...] = ()

    def describe(self) -> str:
        """Evidence text."""
        rollout = "complete" if self.rollout_ok else "incomplete"
        return (
            f"Service {self.service_type} externalTrafficPolicy "
            f"{self.traffic_policy}, svclb {self.svclb_ready}/{self.svclb_total} "
            f"ready, edge rollout {rollout}, {self.pending} pending edge pods, "
            f"hostPorts {describe_ports(self.host_ports)}"
        )


def describe_ports(ports: Iterable[int]) -> str:
    """Comma-separated sorted ports, or ``none``."""
    return ",".join(str(port) for port in sorted(ports)) or "none"


@dataclass(frozen=True)
class ExpectedShape:
    """What a switch must look like before its probes mean anything."""

    service_type: str
    traffic_policy: str | None
    svclb: bool
    host_ports: frozenset[int] = frozenset()


def _service_problems(shape: ExposureShape, expected: ExpectedShape) -> list[str]:
    problems = []
    if shape.service_type != expected.service_type:
        problems.append(f"Service type {shape.service_type}")
    policy = expected.traffic_policy
    if policy is not None and shape.traffic_policy != policy:
        problems.append(f"externalTrafficPolicy {shape.traffic_policy}")
    return problems


def _svclb_problems(shape: ExposureShape, expected: ExpectedShape) -> list[str]:
    if expected.svclb:
        ready = shape.svclb_total > 0 and shape.svclb_ready == shape.svclb_total
        return [] if ready else [f"svclb {shape.svclb_ready}/{shape.svclb_total} ready"]
    return [f"{shape.svclb_total} svclb pods present"] if shape.svclb_total else []


def shape_problems(shape: ExposureShape, expected: ExpectedShape) -> list[str]:
    """Differences between the observed and the expected switch state."""
    problems = _service_problems(shape, expected) + _svclb_problems(shape, expected)
    if frozenset(shape.host_ports) != expected.host_ports:
        problems.append(f"hostPorts {describe_ports(shape.host_ports)}")
    if not shape.rollout_ok:
        problems.append("edge rollout incomplete")
    if shape.pending:
        problems.append(f"{shape.pending} pending edge pods")
    return problems


def switch_result(
    name: str,
    applied: bool,
    probes: Sequence[Outcome],
    problems: Sequence[str] = (),
) -> CaseResult:
    """H10 client switch: UNSUPPORTED when the configuration was rejected,
    PASS only when every probe answered; a probe that did not answer is
    INCONCLUSIVE, not FAIL."""
    if not applied:
        return CaseResult(name, UNSUPPORTED, "configuration rejected")
    if problems:
        detail = f"switch not in effect: {'; '.join(problems)}"
        return CaseResult(name, INCONCLUSIVE, detail)
    if not probes:
        return CaseResult(name, INCONCLUSIVE, "no probe ran")
    if all(probe.kind in ANSWER_KINDS for probe in probes):
        return CaseResult(name, PASS, _describe_all(probes))
    detail = f"node probe did not answer: {_describe_all(probes)}"
    return CaseResult(name, INCONCLUSIVE, detail)


def evaluate_restart(
    replicas: int | None, min_available: int | None, total: int, failed: int
) -> list[CaseResult]:
    """H11: two replicas, PDB minAvailable 1, no failed request during a restart."""
    shape = PASS if (replicas, min_available) == (2, 1) else FAIL
    cases = [
        CaseResult(
            "replicas/pdb", shape, f"replicas={replicas} minAvailable={min_available}"
        )
    ]
    if total == 0:
        cases.append(CaseResult("rolling restart", INCONCLUSIVE, "no requests ran"))
    else:
        status = PASS if failed == 0 else FAIL
        cases.append(
            CaseResult("rolling restart", status, f"{failed} of {total} failed")
        )
    cases.append(CaseResult("spread", NOT_TESTED, "one node; spread not tested"))
    return cases


@dataclass(frozen=True)
class RotationEvidence:
    """Certificate fingerprints and conditions gathered for H12."""

    before: str | None
    after: str | None
    expected_after: str
    proxy_restarted: bool
    after_malformed: str | None
    listener_error: str | None
    hostname_ok: bool
    malformed_probe: Outcome = Outcome("error")
    listener_conditions: str = ""


def evaluate_rotation(evidence: RotationEvidence) -> list[CaseResult]:
    """H12: rotation without restart, malformed Secret keeps the old certificate."""
    return [
        _rotation_case(evidence),
        _malformed_case(evidence),
        _hostname_case(evidence),
    ]


def _rotation_case(evidence: RotationEvidence) -> CaseResult:
    if evidence.before is None or evidence.after is None:
        return CaseResult("rotation", INCONCLUSIVE, "no certificate observed")
    detail = f"before {evidence.before[:16]} after {evidence.after[:16]}"
    if evidence.after != evidence.expected_after:
        return CaseResult("rotation", FAIL, detail + " (new certificate not served)")
    if evidence.proxy_restarted:
        return CaseResult("rotation", FAIL, detail + " (proxy restarted)")
    return CaseResult("rotation", PASS, detail)


def _malformed_case(evidence: RotationEvidence) -> CaseResult:
    served_label = (evidence.after_malformed or "none")[:16]
    facts = (
        f"after malformed: {evidence.malformed_probe.describe()}, "
        f"fingerprint {served_label}; https listener: "
        f"{evidence.listener_conditions or 'no conditions'}"
    )
    error = evidence.listener_error or ""
    if evidence.after is None:
        return CaseResult("malformed", INCONCLUSIVE, f"no rotated certificate; {facts}")
    if evidence.after_malformed == evidence.after:
        if not error:
            detail = f"no Gateway or listener condition reported; {facts}"
            return CaseResult("malformed", FAIL, detail)
        return CaseResult("malformed", PASS, f"previous certificate kept; {facts}")
    if error:
        detail = f"{FINDING_CERT_DROPPED}: served {served_label}; {facts}"
        return CaseResult("malformed", FINDING, detail, (FINDING_CERT_DROPPED,))
    return CaseResult("malformed", FAIL, f"previous certificate not kept; {facts}")


def _hostname_case(evidence: RotationEvidence) -> CaseResult:
    status = PASS if evidence.hostname_ok else FAIL
    return CaseResult("hostname", status, "certificate SAN covers www.edge-spike.test")


def evaluate_passthrough(
    matched: Outcome,
    matched_org: str,
    expected_org: str,
    unmatched: Outcome,
    unmatched_org: str = "",
) -> list[CaseResult]:
    """H7c: matching SNI reaches the TLS backend; unknown SNI is refused.

    An unknown SNI answered with some other, non-backend certificate is a
    FINDING, not a FAIL: Traefik chose to answer, but not with the backend's
    identity. Only the backend certificate itself on unknown SNI is a FAIL.
    A probe error that is not a rejection (for example a failed kubectl
    exec) cannot prove the SNI was refused, so it is INCONCLUSIVE.
    """
    if matched.kind != "ok":
        first = CaseResult("matching SNI", FAIL, matched.describe())
    elif matched_org != expected_org:
        first = CaseResult(
            "matching SNI", FAIL, f"certificate organisation {matched_org!r}"
        )
    else:
        first = CaseResult("matching SNI", PASS, f"backend certificate {matched_org}")
    if rejected(unmatched):
        second = CaseResult("unknown SNI", PASS, unmatched.describe())
    elif unmatched.kind != "ok":
        detail = f"probe error, not a rejection: {unmatched.describe()}"
        second = CaseResult("unknown SNI", INCONCLUSIVE, detail)
    elif unmatched_org != expected_org:
        detail = (
            f"certificate organisation {unmatched_org!r}; {FINDING_UNKNOWN_SNI_CERT}"
        )
        second = CaseResult("unknown SNI", FINDING, detail, (FINDING_UNKNOWN_SNI_CERT,))
    else:
        second = CaseResult("unknown SNI", FAIL, f"backend certificate {unmatched_org}")
    return [first, second]


@dataclass(frozen=True)
class ProxyObservation:
    """What the PROXY v2 probe got back and what the backend saw."""

    raw: Outcome
    raw_head: str
    source_seen: str | None


def evaluate_proxy_protocol(
    applied: bool,
    seen: ProxyObservation,
    expected_source: str,
    plain: Outcome,
    untrusted: CaseResult | None = None,
) -> list[CaseResult]:
    """H7a: PROXY v2 source reaches the backend; Traefik has no strict mode.

    The strict case only means something once the accept probe passed. Since
    Traefik's PROXY policy for a trusted source is always optional (``USE``),
    a plain request from the stand-in is expected to be answered; that is
    recorded as a finding, not a failure, because there is no strict mode to
    enable. A rejected plain request (refused, timeout, tls_error, or a
    curl exit naming a connection reset/empty reply) is the PASS case; any
    other probe error cannot prove a rejection and is INCONCLUSIVE.
    ``untrusted`` (when given) is appended as its own case.
    """
    if not applied:
        return [CaseResult("proxy v2 accept", UNSUPPORTED, "policy rejected")]
    raw = f"raw {seen.raw.describe()}, first bytes {seen.raw_head!r}"
    if seen.source_seen is None:
        accept = CaseResult("proxy v2 accept", FAIL, f"no PROXY source seen; {raw}")
    else:
        source = seen.source_seen
        status = PASS if source.split(":")[0] == expected_source else FAIL
        accept = CaseResult("proxy v2 accept", status, f"backend saw {source}; {raw}")
    if accept.status != PASS:
        detail = f"not meaningful (accept probe did not pass): {plain.describe()}"
        strict = CaseResult("strict without header", NOT_TESTED, detail)
    elif plain.kind == "ok":
        strict = CaseResult(
            "strict without header",
            FINDING,
            plain.describe(),
            (FINDING_NO_STRICT_PROXY,),
        )
    elif rejected(plain):
        strict = CaseResult("strict without header", PASS, plain.describe())
    else:
        detail = f"probe error, not a rejection: {plain.describe()}"
        strict = CaseResult("strict without header", INCONCLUSIVE, detail)
    cases = [accept, strict]
    if untrusted is not None:
        cases.append(untrusted)
    return cases


def evaluate_untrusted_proxy(
    observation: ProxyObservation, forged_source: str
) -> CaseResult:
    """H7a untrusted: the same PROXY v2 header from another source, not honoured.

    A 4xx answer means Traefik parsed the PROXY bytes as a bad HTTP request
    (the ``IGNORE`` policy for an untrusted source); an echo that does not
    carry the forged source is also a pass. Anything else without a
    parsable echo (no response, a connection failure or timeout, or an
    HTTP 200 with a non-JSON body) cannot prove either way.
    """
    name = "untrusted source"
    detail = f"raw {observation.raw.describe()}, first bytes {observation.raw_head!r}"
    status = observation.raw.status
    if observation.raw.kind == "ok" and status is not None and 400 <= status < 500:
        return CaseResult(name, PASS, f"rejected as a bad request; {detail}")
    if observation.source_seen is None:
        return CaseResult(name, INCONCLUSIVE, f"no echo response; {detail}")
    seen = observation.source_seen
    result = FAIL if seen.split(":")[0] == forged_source else PASS
    return CaseResult(name, result, f"backend saw x-real-ip {seen!r}; {detail}")


def evaluate_hijack(
    accepted: bool, counts: Mapping[str, int], errors: int, samples: int
) -> CaseResult:
    """H6 allowedRoutes: the foreign route is not Accepted and takes no traffic.

    PASS needs every one of the samples answered by a website version.
    """
    hijacked = counts.get("hijack", 0)
    answered = sum(counts.values())
    detail = (
        f"accepted={accepted} hijacked={hijacked} errors={errors} "
        f"website={answered - hijacked} of {samples}"
    )
    if accepted or hijacked:
        return CaseResult("allowedRoutes", FAIL, detail)
    if errors or answered != samples:
        return CaseResult("allowedRoutes", INCONCLUSIVE, detail)
    return CaseResult("allowedRoutes", PASS, detail)


def upstream_proxy_result(schema_keys: Iterable[str]) -> CaseResult:
    """H7b: N/A unless the ServersTransport CRD schema exposes a PROXY field.

    Never FAIL: upstream PROXY v2 is not expected to exist on this path.
    """
    fields = sorted(key for key in schema_keys if "proxy" in key.lower())
    if not fields:
        return CaseResult("upstream PROXY v2", NOT_APPLICABLE, H7B_REASON)
    return CaseResult(
        "upstream PROXY v2",
        INCONCLUSIVE,
        f"field appeared; re-evaluate: fields {fields}",
    )
