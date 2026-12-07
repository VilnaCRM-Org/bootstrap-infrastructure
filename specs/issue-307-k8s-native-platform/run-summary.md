# Run summary: org planning bundle of issue #307

- Bundle directory: `specs/issue-307-k8s-native-platform/`.
- Issue: VilnaCRM-Org/bootstrap-infrastructure#307; draft PR VilnaCRM-Org/bootstrap-infrastructure#311, branch `claude/vilnacrm-sdlc-orchestrator-xcu1qj`.
- Revision of 2026-12-07: capability parity with the legacy infrastructure (E36, `parity-matrix.md`, decisions P-D1 to P-D10). The work was done by a planning worker; the orchestrator commits it after an independent review. Nothing was committed, pushed or sent to GitHub by the worker.
- Scope: planning only. Only Markdown under `specs/` changed. No production code, test, protected configuration, `AGENTS.md`, `CLAUDE.md` or `.claude/**` was touched. Nothing was pushed and no GitHub write API was called in this run.
- Execution ledger, not a planning input: the planning inputs are `research.md`, `product-brief.md`, `prd.md`, `architecture.md`, `epics.md` and `implementation-readiness-report.md`; `migration-strategy.md` is the source strategy.
- Commit convention: `type(#307): subject`.

## Stages run

| Stage                        | Result                                                                                                                 |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Research                     | `research.md`                                                                                                          |
| Brief                        | `product-brief.md`                                                                                                     |
| PRD                          | `prd.md`, 92 FR and 35 NFR (area R, NFR-33 to NFR-35 added on 2026-12-07)                                              |
| Architecture                 | `architecture.md`                                                                                                      |
| Epics and stories            | `epics.md` (37 epics, E0 to E36; E17 is owned by notification-service; E36 and the parity stories added on 2026-12-07) |
| Independent readiness review | `implementation-readiness-report.md`, reviewed by an agent other than the author                                       |
| Repository bundle fan-out    | Eight repositories planned their slices (table below)                                                                  |
| Errata fold-in               | `ORG_ERRATA.md` applied to stories, PRD, architecture and strategy (this run)                                          |

The story count went from 280 to 290 and the planned effort from 660 to 691 engineer-days. The parity round of 2026-12-07 added 69 stories (44 in E36, 24 in E12 to E19, S0.13) and 176 engineer-days: 359 stories and 867 engineer-days in total.

## Skill triage

This repository has no `.claude/skills`, so the set is the 14 skills of the `devops-sdlc` plugin inventory. Every skill has a verdict; the run changes Markdown only.

| Skill                    | Verdict        | Evidence or reason                                                                                                                       |
| ------------------------ | -------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| bmad-autonomous-planning | EXECUTE        | Stages above; six planning inputs plus this separate ledger                                                                              |
| infrastructure-quality   | NOT APPLICABLE | No infrastructure code changed; no lint, type or policy gate applies to Markdown specs. The Markdown gate was run instead (see Commands) |
| evidence-and-coverage    | EXECUTE        | `build.py --check` proves every FR and NFR maps to a story (0 uncovered); hashes recorded below                                          |
| security-iam             | NOT APPLICABLE | No IAM, OIDC, KMS, secret or CI permission changed. IAM stories are planned in `epics.md`, not executed                                  |
| terraform-terraspace     | NOT APPLICABLE | No HCL or Terraspace file edited                                                                                                         |
| python-pulumi            | NOT APPLICABLE | No Pulumi program edited. The generator is a planning tool outside the repository                                                        |
| state-migration          | NOT APPLICABLE | No state or backend ownership moved; migration is planned only                                                                           |
| environment-lifecycle    | NOT APPLICABLE | No project onboarding, upgrade or retirement executed                                                                                    |
| delivery-and-rollback    | NOT APPLICABLE | No promotion or release; only rollback ACs written into stories                                                                          |
| drift-management         | NOT APPLICABLE | No deployed state compared                                                                                                               |
| backup-recovery          | NOT APPLICABLE | No backup or restore assessed; restore stories are planned                                                                               |
| incident-response        | NOT APPLICABLE | No active outage or credential incident                                                                                                  |
| observability            | NOT APPLICABLE | No telemetry designed or changed here; the worker metrics path is a recorded decision (D-5)                                              |
| cost-optimization        | NOT APPLICABLE | No spend, quota or rightsizing change; the worker memory-budget item is a recorded decision (D-6)                                        |

## Auto-answered and maintainer decisions (IR-14 to IR-25 and D-1 were auto-answered and stay overridable by the product owner; D-2 to D-10 were given by the maintainer on 2026-12-06)

| Id    | Decision                                                                                                                                                    |
| ----- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| IR-14 | Seed-data rehearsal uses the S33.11 and S32.5 tooling                                                                                                       |
| IR-15 | Serial capacity: one PR at a time                                                                                                                           |
| IR-16 | Shorten critical chains to stay within 17 to 20 weeks; fallback about 21 weeks                                                                              |
| IR-17 | Reconcile the E33 sizing at S21.6                                                                                                                           |
| IR-24 | Guardrail kill within 10 minutes; availability 99.5%                                                                                                        |
| IR-25 | Resolved: `api-gateway-infrastructure` exists                                                                                                               |
| D-1   | Gateway audit retention: option 1, superseded on 2026-12-07 by P-D3 (hot 3 and 2 days, archive per S16.15)                                                  |
| D-2   | OQ-7 (S33.5): option A; the ORM does not cascade-delete the tokens of a removed OAuth client, tokens are removed only when they expire, B19 stays the guard |
| D-3   | OQ-3 (S21.4): option A; a malformed ULID cursor returns 400 with a clear error, contract snapshots and changelog updated in the story                       |
| D-4   | C-1 (S28.3): rust-service-template owns the Rust provider slice through the S12.9 seam; S0.1 records it                                                     |
| D-5   | C1 (before S15.4): worker metrics through a sidecar exporter in the worker pods, `/metrics` on 9464 served by the sidecar                                   |
| D-6   | C2 (before S15.6): measure in S15.3, run one Deployment for both receivers if it fits the 0.50 GB budget; raise the budget only if it does not fit          |
| D-7   | C3 (at S21.6): if the measured effort of T34.2.0 for E32 exceeds 3 weeks, defer S32.5 until the inventory finds a store                                     |
| D-8   | C4 (at S21.5): PreSync migration Jobs use the direct CloudNativePG `-rw` service, not the PgBouncer Pooler                                                  |
| D-9   | The AWS k6 harness `tests/Load/aws-*` of php-service-template is owned by E30, which decides keep or drop with S30.3                                        |
| D-10  | The extra 11 days of gateway slices in E5, E25 and E26 are accepted and recorded as a capacity delta on the timeline                                        |

## Parity round (2026-12-07)

The product owner requires the platform to give the same or better capabilities than the legacy AWS infrastructure. Six parity audits (295 rows) were merged into `parity-matrix.md` (258 rows). Decisions P-D1 to P-D10 were binding and are recorded as ADR-27 to ADR-36.

| Id    | Decision                                                                                                                                                                                                                                                                                |
| ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| P-D1  | In-cluster edge protection (Coraza, OWASP Core Rule Set, rate limit, GeoIP block, redirect, TLS 1.2); CloudFront in front of crm and website is a Pulumi values switch, on for VilnaCRM prod; the prod cutover is a CloudFront origin switch with the old distribution kept as rollback |
| P-D2  | D3 is (b): frontend previews in the test cluster, at most 3, 72 hour TTL                                                                                                                                                                                                                |
| P-D3  | Locked log archive: 365 days for access and WAF logs, 400 days for audit logs                                                                                                                                                                                                           |
| P-D4  | Slack through Alertmanager and Argo CD Notifications; GitHub issues stay the record                                                                                                                                                                                                     |
| P-D5  | Perses is required; dashboards as code                                                                                                                                                                                                                                                  |
| P-D6  | Three CD test-gate layers; the org cross-service e2e suite is built                                                                                                                                                                                                                     |
| P-D7  | Single node and Kafka RF 1 stay the owner's budget decision; RTO and RPO signed before any flag above 5 percent (open for the owner)                                                                                                                                                    |
| P-D8  | Immutable second copy of backups (Object Lock, 30 days)                                                                                                                                                                                                                                 |
| P-D9  | Stateful prune safety                                                                                                                                                                                                                                                                   |
| P-D10 | D1 is (a); account baseline as code and verified; CloudTrail-based alerts carried over                                                                                                                                                                                                  |

What changed: `parity-matrix.md` is new; `epics.md` gained E36 (44 stories, 122 days), 24 service stories (53 days) and S0.13 (1 day); `prd.md` gained FR-81 to FR-92 (area R) and NFR-33 to NFR-35; `architecture.md` gained ADR-27 to ADR-36 and R41 to R44; `migration-strategy.md` is version 1.1 (section 10.4, D1 and D3 decided, cutover and cost ledger updated); the brief and research carry the requirement and the audit sources; the readiness report has step 7 and findings IR-29 to IR-34.

Cost ledger: about $246 to $276 on demand and $206 to $236 with a Savings Plan, under $300 (headroom $24 to $54). The new lines are the S3 archive and Object Lock buckets (+$5), GuardDuty runtime monitoring (+$12, estimate, verified in P0), CloudFront free tier ($0) and AWS WAF not used.

Schedule: the critical paths of P0, P1, P3, P4, P5 and the roadmap are unchanged; P2 grew from 18 to 22 engineer-days in fix round 1 (S16.14 moved into P2, IR-35). The extra 176 engineer-days add about 4 to 5 weeks at constant throughput (IR-29, open for the owner).

## Fix round 1 of the parity replan (2026-12-07)

The independent review blocked the parity replan. Fix round 1 changed these things, and nothing else.

- Decision contradictions: the brief, research, the S18.6 and S19.6 titles and text, S0.12, S3.12, S16.4, the human-step list, PRD FR-74, FR-71, FR-76 and NFR-30 and the strategy now say "origin switch in prod, DNS switch where CloudFront is off". The brief no longer lists D1 and D3 as open. D-1 (log retention) is superseded by P-D3.
- Gates: S36.2 fails `deploy/verify` for a service with no verify Job. S16.14 moved to P2 and precedes S16.11 and S17.9. S17.10 precedes S17.8. S14.14 and S15.9 carry the k6 smoke. S14.12, S14.13 and S15.8 depend on the new service gates.
- S18.8 matches `spa_healthcheck.py`. S18.7 and S19.10 have seeded-failure criteria. S16.15 archives the access lane for 365 days. S36.44 shows the legacy RTO and RPO. S36.8 names DB-IP Lite (CC BY 4.0). The licence table and the test-node memory budget were extended.
- Critical paths after the round: P0 12, P1 19, P2 22, P3 32, P4 17, P5 9, roadmap 13. Story and engineer-day totals did not change (359 stories, 867 days); P2 now holds 104 stories and 262 days, P3 76 and 217.

## Still open (recorded, not answered)

None of the nine items previously listed here; they are decided (D-2 to D-10). The product-owner items of the readiness report (IR-14 to IR-17, IR-24, IR-25, A1, H5) and the open items in the epic headers stay open. D1 and D3 are decided (2026-12-07). New open items: IR-29 (schedule), IR-32 (reviewer gate), the P-D7 signature (S36.44) and the parity sign-off (S0.13).

## Decision round (2026-12-06)

The maintainer (product owner) answered the nine items that were open. What changed:

- `epics.md` (generated: the changes were made in the generator data and the file was regenerated): the "Open item" lines of E0, E13, E14, E15, E21, E28 and E32 became "Decision" lines, and E30 gained one. The acceptance criteria that blocked a story only because the item was undecided were replaced by criteria that check the decided behaviour: S0.1 (C-1), S15.4 (C1), S15.6 and S4.9 (C2), S21.4 (OQ-3), S21.5 (C4) and S33.5 (OQ-7). Four criteria were added: S15.3 (worker memory measured and recorded, C2), S21.4 (contract snapshots and changelog), S21.6 (C3: defer S32.5 above 3 weeks) and S30.3 (harness keep or drop). The critical-path section carries the capacity delta of D-10, and the E16 finding says that the 11 days are accepted.
- Story, task and requirement counts are unchanged (290 stories, 80 FR, 32 NFR, 691 engineer-days); the 11 gateway days stay outside the story sizes and are carried as a capacity delta.
- `implementation-readiness-report.md`: a section of maintainer decisions was added; the verdict stays READY WITH CONDITIONS because the conditions are the acceptances of IR-15, IR-16 and IR-17 and the rulings on IR-14, IR-24 and IR-25, which this round does not answer.
- This file: the decisions above, the empty "Still open" section and the new hashes.

## Repository bundles

| Repository            | Epic(s)            | Path                                                  | Commit                    | Readiness verdict                           |
| --------------------- | ------------------ | ----------------------------------------------------- | ------------------------- | ------------------------------------------- |
| ui-toolkit            | E20                | `specs/211-signed-releases/` (PR ui-toolkit#212)      | e05f479 (bundle 3591e99+) | READY WITH CONDITIONS (independent round 3) |
| crm                   | E18                | `specs/417-k8s-static-web-server/planning-artifacts/` | 27a52e7                   | READY WITH CONDITIONS                       |
| php-service-template  | E13                | `specs/205-k8s-deploy-contract/`                      | e6bdb4b                   | READY WITH CONDITIONS                       |
| core-service          | E15, E32, E34, E35 | `specs/issue-401-k8s-migration/`                      | 36e6700                   | READY WITH CONDITIONS (C1 to C4, decided)   |
| user-service          | E14, E33           | `specs/573-k8s-migration-e14-e33/`                    | 2236817                   | Reviewed                                    |
| rust-service-template | E12                | `specs/13-k8s-deploy-contract/`                       | 6b42ccc                   | Independently reviewed (0 blocking)         |
| api-gateway-service   | E16                | `specs/29-k8s-migration/`                             | 1f6f5b2                   | Independently reviewed                      |
| website               | E19                | `specs/546-k8s-static-web-server/planning-artifacts/` | 41eea46                   | PASS after 4 review rounds                  |
| notification-service  | E17                | owned by the notification-service session             | not touched               | not in this fan-out                         |

## Errata fold-in

- Story data edited (titles, ACs, dependencies, sizes, notes) through the overlay `errata.py` of the generator; ten stories added, each marked "(added from repo bundle <repo>)": S12.0, S12.7 to S12.10, S16.13, S19.7, S19.8a, S19.8b, S19.9.
- Epic headers carry a "Repo bundle" line, the open items and, after the decision round of 2026-12-06, the decisions.
- `migration-strategy.md`, `prd.md` (FR-60, FR-65, FR-66) and `architecture.md` (R25) carry factual corrections only; the readiness report carries the new counts and the IR status changes.
- New epic-level cycles (E14 and E19, E33 and E14, E16 and E10) are kept acyclic through interleaved-pair entries.

## Commands run

| Command                                                                   | Result                                                                                                                                                                                                                                                                         |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `python3 -I build.py` (2026-12-06)                                        | wrote epics.md, 290 stories                                                                                                                                                                                                                                                    |
| `python3 -I build.py --check` (2026-12-06)                                | 0 uncovered, no epic gaps, critical paths P0 12, P1 19, P2 18, P3 32, P4 17, P5 9, roadmap 13 days                                                                                                                                                                             |
| `python3 -I lint.py` (2026-12-06)                                         | H1 1, issues 0                                                                                                                                                                                                                                                                 |
| parity generator checks (2026-12-07)                                      | 359 stories, 867 engineer-days; every dependency resolves; acyclic; no dependency on a later phase; 30 Pulumi-lane stories in a total order; critical paths P0 12, P1 19, P2 22 (18 before fix round 1), P3 32, P4 17, P5 9, roadmap 13; 92 of 92 FRs and 35 of 35 NFRs traced |
| `npx prettier@3 --check specs/issue-307-k8s-native-platform` (2026-12-07) | passes. The first run failed for 7 of the 8 earlier files on table alignment only; `--write` was run, so the diff of those files contains whitespace changes in tables                                                                                                         |
| markdownlint                                                              | not available in the repository and Docker was not used; the generator checks and prettier are the structural gate                                                                                                                                                             |

## Counts

Computed last, after every edit and after prettier.

| File                                 | `**Given**` lines | Lines |
| ------------------------------------ | ----------------- | ----- |
| `research.md`                        | 0                 | 284   |
| `product-brief.md`                   | 0                 | 202   |
| `prd.md`                             | 0                 | 718   |
| `architecture.md`                    | 0                 | 908   |
| `epics.md`                           | 834               | 7718  |
| `parity-matrix.md`                   | 0                 | 405   |
| `implementation-readiness-report.md` | 0                 | 298   |
| `migration-strategy.md`              | 0                 | 1217  |

Totals: 834 `**Given**` lines in the bundle; epics.md has 37 epics, 359 stories and 213 tasks (tasks are listed for the 69 stories of 2026-12-07); prd.md has 92 FRs and 35 NFRs; parity-matrix.md has 258 rows.

## Artifacts

Computed last, after every edit. The hash of this file is not listed (a file cannot hold its own hash); it is in the commit.

| File                                 | Lines | sha256                                                             |
| ------------------------------------ | ----- | ------------------------------------------------------------------ |
| `research.md`                        | 284   | `4880c11bd6ec1dc831d2b65a166986c07d980bcd6a203118a01571c26bf43005` |
| `product-brief.md`                   | 202   | `85056d8d9e5fdf7d7759e30625a81f324a95a2982246c3345e246d181f9b0e7e` |
| `prd.md`                             | 718   | `6ace288cc8698957b09eec36ae5d418e6f82840f38200b6f450c62da8ce3675a` |
| `architecture.md`                    | 908   | `20f72e64c7372e94d714019ead94b25089d8351af07f37b6f8f86ef261445edc` |
| `epics.md`                           | 7718  | `74674e3f67d124a1b6bcd9661d7b08e881fe212d0dc8d0c2448f212df7434749` |
| `parity-matrix.md`                   | 405   | `955f55312ca62675686094a4ec7568fce90a007f0e32556e6012568c3646c6c2` |
| `implementation-readiness-report.md` | 298   | `d3c390c03b66c9b8f341cfb345f5d55e68c9f931e1875e6399cd4fac83c8ece4` |
| `migration-strategy.md`              | 1217  | `9df9269c821d86277068024478a8b18ddcbfa8884c4ab0491004fbd8beefc68b` |
