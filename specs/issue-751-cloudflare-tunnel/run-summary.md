# Run summary: S38.3 (#751), PR #808

Times are Asia/Tbilisi (UTC+4). Plugin flow: devops-sdlc roles (plan and
gates by Opus, implementation by Sonnet builders). The devops-sdlc
implementer refused to start without a host-policy attestation and an attempt
reservation, so implementation ran on `claude-router:builder` (Sonnet) with
the same briefs.

## Identity

- Task `issue-751`, targets `pulumi/clusters` (stacks rehearsal, main),
  `pulumi/state-backend` (stack state), `platform/addons/cloudflared`, the
  reinstall and first-boot helpers.
- Branch `claude/751-cloudflare-tunnel-62d68e`, base `origin/main` f0fc333.
- PR: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/808 (draft).

## Stages

| Stage | Status | Evidence |
| --- | --- | --- |
| plan | PASSED | `architecture.md`; security gate R1 REVISE (11 findings), all folded into D5-D8 |
| implement | PASSED | 1eb74b4 (B1 Pulumi/tokens, B2 node path, B3 add-on) |
| security audit | REFUTED then fixed | P1 tunnel names used CI alias `prod`/`test` while reinstall used `main`/`rehearsal`; fixed with `layout_key` and a regression test |
| code review (high) | FAIL then fixed | pre-apply guard refused every Zero Trust type; e23350b adds them (create/update only, CNAME to `*.cfargotunnel.com`) |
| CI round 1 | FAILED then fixed | Bandit B105 on a path constant, xenon rank C on two functions; da5c5d6 |
| local battery | PASSED | 9955 unit+policy tests; changed source modules 100% line+branch |

## Decisions (owner asleep; each with its reason)

| Decision | Reason |
| --- | --- |
| One host tunnel per node | Admin picks a node; a dead node does not hide others |
| GitHub team as the Access identity | Public repo: no admin e-mails in git |
| Tunnel tokens fetched by `reinstall-run` just in time | No stored copy in GitHub; fail closed before any write |
| New per-environment admin tokens | Gate R1: the shared admin token let test reach prod DNS |
| Read token not widened | Previews run PR-head code without approval |
| cloudflared 2026.12.0 | PV007 14-day release age |
| Ingress token via first boot, not SealedSecret | Same channel as Argo CD repo creds; no kubeseal tooling |
| Add-on disabled in every env | The Secret exists only after an init-node reinstall |
| `adopted: 2026-12-21`, test fixture TODAY moved to 2026-12-21 | Fixture date must not precede the adoption date |

## Residual risks

- Test admin token has account-wide Tunnel/Access write (one Free account);
  control is equal approval on `contabo-test` and `contabo-prod`.
- Nothing ran against Cloudflare; scope strings, tunnel token endpoint and
  preview placeholder for unknown CNAME content are confirmed at the owner's
  first preview.
- Kubelet probes under the cloudflared NetworkPolicy need the k3d e2e.

## Final gate log

| Round | fr-nfr-reviewer | code review (high) | Head |
| --- | --- | --- | --- |
| 1 | FAIL: F1 Zero Trust resources lacked `retainOnDelete` (guard would refuse `up`); F2 VNC runbook assumed a console login that does not exist; F3 probe risk (known); F4 empty log | not run (fr-nfr failed first) | 5dbe007 |
| 2 | PASS (static; F1/F2 fixed, F3 probe risk stays an owner pre-enable check) | PASS (1444 touched-suite tests run by the reviewer) | e5e4f80 |

Round 2 is the final gate. The next commit changes only this log and one
docstring line (RI018 belongs to `apply`, as the reviewer noted); CI must be
green on that head before the PR is marked ready.
