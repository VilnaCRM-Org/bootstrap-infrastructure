# Run summary: S36.9 (#691)

Times are Asia/Tbilisi (UTC+4). Plugin flow: devops-sdlc roles; plan and
security gate by Opus, implementation by a Sonnet builder, probe hardening by
the coordinator session.

## Identity

- Task `issue-691`, targets `pulumi/clusters` (stacks rehearsal = test, main =
  prod), `pulumi/state-backend` (stack state), `scripts/contabo_preapply_guard.py`,
  `scripts/edge_tls_probe.py`.
- Branch `claude/691-edge-tls`, stacked on #808 (`claude/751-cloudflare-tunnel-62d68e`
  at 49110ad); see D8 in `architecture.md`.

## Stages

| Stage | Status | Evidence |
| --- | --- | --- |
| plan | PASSED | `architecture.md` D1-D8 |
| security gate (plan) | REVISE, folded in | 10 findings; table in `architecture.md` |
| implement | PASSED | program, token groups, guard, probe, docs, tests |
| local unit battery | PASSED | `pytest tests/unit` (uv, serial): 9829 passed, 3 skipped; touched modules 100% line and branch. `make test-unit` could not start: Docker has no free network pool (other sessions' stacks) |
| lint | PASSED | ruff check/format, bandit, xenon B/B/A on touched files; bats `edge-tls` tests |
| probe live sanity | PASSED | 2026-12-21: `github.com` (TLS 1.2 floor) passes every check; `cloudflare.com` (accepts TLS 1.1, no redirect) fails `tls11-refused` and `http-redirect` as expected |
| CodeQL | FAILED then fixed | `py/insecure-protocol` (high) on the probe's own TLS 1.1 context; the TLS 1.1 attempt now runs in `openssl s_client` |
| live baseline probe | INFO | 2026-12-21: `vilnacrmtest.com` and `vilnacrm.com` do not resolve yet (`gaierror`); public records arrive with S3.10 (#416) |

## Decisions (owner asleep; each with its reason)

See `architecture.md` D1-D8 and the security-gate table. Additions:

| Decision | Reason |
| --- | --- |
| Probe TLS 1.1 attempt skips certificate checks and lowers OpenSSL security level | A certificate error or a local OpenSSL refusal must never pass as "server refused TLS 1.1" |
| WAF probe opt-in (`WAF=1`), Log4Shell-shaped query to `probe.invalid` | T36.9.4 asks for one probe; the payload cannot resolve or execute anywhere |
| CODEOWNERS gap for guard/workflow scripts left as follow-up | Pre-existing, outside this story; owner decision |
| AC3 (origin TLS floor, ALPN) and invalid-header dropping moved to S3.2 (#408) in `epics.md`; PM-86 owners now S36.9, S36.12, S3.2 | Gate R1 F1: a deferral needs an owner in the canonical plan, not only in this spec |
| Probe fails closed on a skipped TLS 1.1 check and raises network errors | Gate R1 F3: AC2 must never pass untested |
| `testssl` replaced by the probe, documented with a manual `testssl.sh` command | Gate R1 F6: same three assertions, no container download in CI |

## Residual risks

- Zone Settings Write / Zone WAF Write let apply-job PR-head code change other
  settings of that one zone directly; control is review plus environment approval.
- Nothing ran against Cloudflare: permission group names/scopes, the Free
  Managed Ruleset id, and an already-existing managed-phase entry point are
  confirmed at the first test `up`.
- AC3 (origin TLS floor) and invalid-header dropping are S3.2 (#408) criteria
  now; they wait for the Traefik HTTPS origin listener.
- No HSTS between the first serve and S19.4/S19.12; those stories should name
  it explicitly (planning follow-up).

## Final gate log

| Round | fr-nfr-reviewer | code review (high) | Head |
| --- | --- | --- | --- |
| 1 | FAIL: F1 AC3/invalid-header deferral had no owner in epics (blocking); F2 tests break on owner steps; F3 skipped TLS 1.1 passed; F4 missing zoneName crashed; F5 body tolerance undocumented; F6 testssl substitution undocumented | PASS with residual risks: P2 import could narrow an existing WAF; P3 WAF 403 not proven Cloudflare; P3 zoneIds placeholder test (= F2) | b5a3d26 |
| 2 | FAIL: R2-1 TLS 1.1 classifier treated unknown output as refused (blocking); R2-2 S36.9 tasks still named moved work; R2-3 docs wording; R2-4 S19.12 does not name HSTS (pre-existing, follow-up); R2-5 no live WAF negative control | FAIL: same as R2-1 (unknown option, no ciphers, reset after connect counted as refused) | d28ff29 |
| 3 | PASS (static; runtime ACs blocked on owner steps by design). Non-blocking: WAF negative control could be confused with a network error; `handshake failure` marker weak alone; HSTS follow-up for S19.4/S19.12; story title still names invalid-header handling | PASS (758 targeted tests rerun by the reviewer; live probe on github.com, cloudflare.com, www.google.com discriminates correctly) | 900f9a4 |

Round 3 is the final gate. The next commit fixes one qlty `E501` (a test
function name) and adds the round 3 notes to the docs and this log; no code
behaviour changes. CI must be green on that head before the PR is marked ready.
