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
| live baseline probe | INFO | 2026-12-21: `vilnacrmtest.com` and `vilnacrm.com` do not resolve yet (`gaierror`); public records arrive with S3.10 (#416) |

## Decisions (owner asleep; each with its reason)

See `architecture.md` D1-D8 and the security-gate table. Additions:

| Decision | Reason |
| --- | --- |
| Probe TLS 1.1 attempt skips certificate checks and lowers OpenSSL security level | A certificate error or a local OpenSSL refusal must never pass as "server refused TLS 1.1" |
| WAF probe opt-in (`WAF=1`), Log4Shell-shaped query to `probe.invalid` | T36.9.4 asks for one probe; the payload cannot resolve or execute anywhere |
| CODEOWNERS gap for guard/workflow scripts left as follow-up | Pre-existing, outside this story; owner decision |

## Residual risks

- Zone Settings Write / Zone WAF Write let apply-job PR-head code change other
  settings of that one zone directly; control is review plus environment approval.
- Nothing ran against Cloudflare: permission group names/scopes, the Free
  Managed Ruleset id, and an already-existing managed-phase entry point are
  confirmed at the first test `up`.
- AC3 (origin TLS floor) and invalid-header dropping wait for the Traefik HTTPS
  origin listener (S3.1 #407 / S3.2).

## Final gate log

| Round | fr-nfr-reviewer | code review (high) | Head |
| --- | --- | --- | --- |
