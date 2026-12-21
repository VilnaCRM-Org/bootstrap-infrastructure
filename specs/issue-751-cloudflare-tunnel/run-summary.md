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
| 3 | FAIL: F1 RI018 reused (main's #792 attach code); F2 #792 attach still listed as follow-up, no 7844/443 check under the firewall; F3 two docs claim Access works today | FAIL: same RI018 clash (953 tests pass) | 8e6254c (merge of #804/#817) |
| 4 | FAIL: N1 docs/k3s-node-bootstrap.md admin-access section and host-layer check still claimed Access works after any reinstall; N2 stale `ri018` test name; N3 blank line split this table; N4 architecture scope note | PASS (2227 tests run serially by the reviewer) | d6a9e62 |
| 5 | FAIL: F1 host-layer check row named the rescue system, which cannot load the node ruleset, and Access gives no host shell; A1 advisory VNC wording | PASS at round 4; diff since is docs only | 924d785 |
| 6 (loop 4/5) | PASS (static; advisories A2 VNC wording in design summaries, A3 debug image to pin with the credentials follow-up) | PASS carried from round 4: the diff since d6a9e62 is docs, specs and one test rename | 132b854 |
| C1 (combined #751 + #691 gate, loop 1/5) | FAIL: F1 Access owner step 3 committed state `zoneIds` without clusters `zeroTrust.zoneId`, which fails `test_committed_zone_ids_match_the_clusters_zone`; F2 token scope docs lacked Zone Settings/WAF Write; F3 first preview 'creates' vs 'updates in place' | FAIL: same docs contradiction (2250 tests pass, no code bug) | d9fd4e8 |
| C2 (loop 2/5) | FAIL: same r2-buckets.md rows/R3, 751 D5 note, and this log's 'everywhere' claim | FAIL: docs/r2-buckets.md token rows and R3 still listed DNS Write as the only zone grant; Pulumi.state.yaml comment and 751 architecture note likewise (67 tests pass) | b8e5d7f |
| C3 (loop 3/5) | FAIL: #691 spec owner step 1 'merge #808, then this PR' and D8 retarget note (fixed in c7ee63e) | FAIL at 8f4a6ca on the same line; PASS at c7ee63e (575 tests) | 8f4a6ca / c7ee63e |
| C4 (loop 4/5) | PASS (static; both stories' ACs traced, no contradictions) | PASS carried from C3 at c7ee63e (diff since: this log only) | 4ea2fab |

Round 2 passed on e5e4f80. Merging main (#792/#817/#804) reopened the gate.
Round 3 fixes: the tunnel token check is now RI020; owner step 6 in
docs/cloudflare-access.md proves the host connector under the attached
rehearsal firewall (record QUIC or http2); the rehearsal stack comment and
docs/k3s-node-bootstrap.md now say Access applies only after zeroTrust is
enabled and the node is reinstalled. A generic one-code-one-meaning test was
not added: codes are plain string literals, and the reviewers' grep is the
cheaper check (decision: keep scope small).

Round 4 fixes: the admin-access section and host-layer check in
docs/k3s-node-bootstrap.md and two rows in docs/contabo-provider.md now say
Access applies once `zeroTrust` is enabled, else the rescue system plus VNC;
the test is renamed to `..._are_ri020_...`; the table is joined; the
architecture scope note records the attached rehearsal firewall.

Round 5 fixes: the host-layer row now names `kubectl debug node` over the
Access kube path once admin kube credentials exist, and PENDING until then;
the first-boot recovery line says rescue system plus VNC. Loop count: rounds
3-5 are loops 1-3 of the gate requested after the #804 merge (rounds 1-2 were
the earlier gate), so round 6 is loop 4 of 5.

Round 6 is the final gate for the post-merge head. This commit changes only
this log; CI must be green on it.

Combined head. The owner merged #820 (#691 edge TLS) into this branch as
b319c65, and 8128804 committed the owner's non-secret Access values
(`accessIdentityProviderId`, `accessGithubTeam: infra-admins`; `enabled` stays
false) and merged main (#815). Round C1 fixes (docs only, plus one warning
string and its test): one PR commits the zone ids in both stacks; the admin
token scope lists DNS, Zone Settings and Zone WAF Write in the Access,
edge-TLS and state-backend docs (C2 then found r2-buckets.md, the state stack
comment and the 751 D5 note, fixed in the next commit); the first
state-backend preview shows creates, and only already-existing tokens update
in place. The combined head opened a new gate (C1, C2, ...), as the owner's
coordinator asked for one gate over the combined diff.

C4 is the final combined gate. The next commit changes only this log; CI
must be green on it.

Merge of main #753 (shared-cluster isolation) after the combined gate:
conflicts only in the `test-platform-tenancy` help text, the PT012/PT013 rows
of docs/platform-tree.md and appended tests in tests/unit/test_platform_tree.py;
both sides kept. No #751/#691 behaviour changed, so the gate verdict stands.
Platform suites: 784 passed, platform_tree and platform_tenancy at 100% line
and branch.
