---
stepsCompleted: [step-01-document-discovery, step-02-prd-analysis, step-03-epic-coverage-validation, step-04-ux-alignment, step-05-epic-quality-review, step-06-final-assessment]
inputDocuments:
  - specs/issue-307-k8s-native-platform/migration-strategy.md
  - specs/issue-307-k8s-native-platform/research.md
  - specs/issue-307-k8s-native-platform/product-brief.md
  - specs/issue-307-k8s-native-platform/prd.md
  - specs/issue-307-k8s-native-platform/architecture.md
  - specs/issue-307-k8s-native-platform/epics.md
  - specs/autonomous/2026-11-29-devops-sdlc-k8s-rewrite/implementation-readiness.md in claude-plugins (format reference)
workflowType: 'implementation-readiness'
project_name: 'issue-307-k8s-native-platform'
date: 2026-12-06
author: independent readiness agent (did not author the reviewed documents)
mode: autonomous; planning artifacts only; no git and no GitHub calls
---

# Implementation Readiness Report: Kubernetes-native VilnaCRM platform (issue 307)

| Field | Value |
| --- | --- |
| Date | 2026-12-06 |
| Reviewer | Independent readiness agent (not the author of any reviewed artifact) |
| BMAD phase | 3. Solutioning, implementation-readiness check |
| Source of truth | `migration-strategy.md` v1.0, approved by the product owner on 2026-12-06 (not changed by this review) |
| Verdict | **READY WITH CONDITIONS** (see Verdict) |

Inputs, with the sha256 of each artifact after the fixes of this review:

| Artifact | sha256 | Changed by this review |
| --- | --- | --- |
| `migration-strategy.md` | `1a2042cb05ac0b5dba1599d872586597ddf489d0dcc6320a98111b13f68fcf8c` | no |
| `research.md` | `d592ee2fbbec8174ca19836aefd7cc213ee0fb93626856639145c67b6b803f62` | no |
| `product-brief.md` | `450bc8a11988bbd8d326dfcbcf6cb87bb81d40d521337bd2c3d793a01cf358ff` | no |
| `prd.md` | `8cb00ac9bd4fe7e9e3e895a23215130d7208dfb009e9ee5c2824c0197f5ef86f` | no |
| `architecture.md` | `8ea9519c55e144c1292b0cbcf9c1960bb3da8244b4c220ab9331491f752794e4` | yes (IR-12) |
| `epics.md` | `e257581214a04a212ee6aed822cfbb491041fa73dd4fcf32706bff0b46a75882` | yes, regenerated (IR-1 to IR-11) |

`epics.md` is generated. The story data lives in the generator inputs `d0.py` to `d3.py`, `meta.py`, `lib.py` and `build.py` in the planning session's scratchpad folder `gen/`. Every epics fix of this review was made in those inputs, followed by `python3 -I build.py`, `python3 -I build.py --check` (0 errors, 0 uncovered requirements, 0 requirement-epic gaps) and the bundle's markdown lint script (1 H1, 0 issues). A copy of the inputs before the review is kept next to them in `gen_backup_before_review/`.

## Summary

The bundle is consistent with the approved strategy on every binding decision that this review was asked to check, and every requirement traces to at least one story with acceptance criteria. The review found 1 blocking, 6 major and 21 minor findings. The blocking finding (the order of the Route53 ownership move) and 3 of the major findings are fixed in `epics.md`; 8 minor findings are fixed in `epics.md` or `architecture.md`. The remaining findings are accepted with a rationale or left open for a product-owner ruling; none of the open ones blocks the start of P0.

| Area | Result |
| --- | --- |
| Strategy consistency | All checked binding decisions match (step 1 table) |
| FR coverage | 80 of 80 FRs trace to stories; 0 PRD requirement-epic pairs without a story of that epic |
| NFR coverage | 32 of 32 NFRs trace to stories |
| Stories | 290 (280 at the review, plus 10 stories added from the repository bundles on 2026-12-06: S12.0, S12.7 to S12.10, S16.13, S19.7, S19.8a, S19.8b, S19.9), 691 planned engineer-days, 36 of 36 epics with stories |
| Story form | Every story has a role, want and benefit, at least 2 Given/When/Then criteria with a negative or edge case, a verification method, dependencies and traces |
| Dependencies | Acyclic at story level and on the merged epic graph; no story depends on a story of a later phase; the 24 Pulumi-lane stories form a total order |
| Spot check | 92 stories read in depth across all 12 repositories (step 3) |

## Step 1. Document Discovery and Completeness

| Document | Present | Complete | Notes |
| --- | --- | --- | --- |
| `migration-strategy.md` | yes | yes (v1.0, approved) | Source of truth; the §3.2 PostgreSQL cell already reads 19 with the R40 gate |
| `research.md` | yes | yes | G-1 is now stale (fixed in the strategy); kept as a historical note |
| `product-brief.md` | yes | yes | Open item 5 (stale PostgreSQL 18 cell) is resolved by strategy v1.0 |
| `prd.md` | yes | yes | FR-1 to FR-80, NFR-1 to NFR-32; scenario tables and automation denominator per area; traceability and coverage-by-epic tables agree with the requirement tables (checked by script) |
| `architecture.md` | yes | yes | ADR-1 to ADR-26, R1 to R40 (40 rows), phase plan, open questions |
| `epics.md` | yes | yes | E0 to E35, generated and checked |
| UX specification | not applicable | n/a | Infrastructure migration; the only user-facing changes (crm and website serving) carry no UX change |

Consistency of the artifacts with the strategy on the points named in the review request:

| Decision (strategy) | `prd.md` | `architecture.md` | `epics.md` | Result |
| --- | --- | --- | --- | --- |
| PostgreSQL 19 in local, CI and test from P0; prod on 19 only when 19.1 and stable CNPG 1.31 exist, else 18 then in-place `pg_upgrade` (R40) | FR-17, scenario table area C | ADR-22, gate flowchart | PA1, S25.5, S2.9 (human gate decision at P3 start) | consistent |
| One CNPG cluster `pg` per environment, databases `core`, `users`, `gateway`, one login each, `CONNECT` revoked from `PUBLIC` | FR-12, FR-13 | Data Architecture, ADR-2 | S25.1, S25.2, S2.2, S2.3 | consistent |
| PgBouncer Pooler in transaction mode for the PHP services; gateway direct in session mode | FR-14 | ADR-4, consumer table | S25.3, S21.5, S2.4, S33.9, S16.8 | consistent |
| k3s on EC2: test one t4g.xlarge Spot (t4g.large if measured), prod two m7g.large on demand in one AZ | FR-2 | AWS Layer, Cluster Topology, ADR-1 | S1.6, S1.7, S30.5 | consistent |
| No EKS, NAT gateway, AWS load balancer, managed database or ECR | FR-1 (CrossGuard rule), FR-40 | ADR-1, ADR-19 | S1.2, S6.7, S11.6, S11.9 | consistent |
| Cost about $219 on demand ($179 with a Savings Plan) plus baseline, hard cap $300 | NFR-23, FR-79 | Drivers table | S30.4, S30.6, S0.7, S11.9 | consistent |
| Six phases, 17 to 20 weeks, P0 to P5 | FR-80 | Phase Plan | phase tables and critical paths | consistent; schedule risk recorded as IR-16 |
| Every teardown, destroy and ownership change is human-only with a second reviewer | FR-70, FR-76, NFR-17 | Data and State Migration, Cutover | S3.4 to S3.6, S3.9, S11.2 to S11.9 (all human-only) | consistent after IR-1 |
| Memory budget about 7.85 GB of 16 GB in prod, about 5.8 GB in test | NFR-19 | memory table (sums verified: 2.3 + 1.85 + 2.1 + 1.6) | S30.5, S4.9 | consistent |
| Teardown order: 14-day soak, freeze, destroy at day 14, A1-false stores 7 more days | FR-76 | Cutover | S11.2, S11.3, S11.5, S0.12 | consistent |

## Step 2. PRD Analysis

Every FR and NFR has a "shall" statement, a measure, an owning epic and the repositories that change. The automation denominator adds up (79 automated plus 45 human-only equals 124 operations, 64 percent). The requirement tables, the traceability table and the coverage-by-epic table were compared by script and agree for all 112 requirements and 36 epics.

Measurability findings:

| Requirement | Observation | Finding |
| --- | --- | --- |
| FR-53, NFR-20 | "a guardrail kill within a few minutes" has no number | IR-24 (open) |
| NFR-1 | 99.5 percent is a bundle assumption, not a strategy value (OQ-1) | IR-24 (open) |
| NFR-7 | No lost-volume RTO number; the P1 drill sets it (S22.1 records it) | accepted: measured-then-set is testable |
| NFR-22, FR-68 | Qualitative ("able to scale out", "epic exists") | accepted: tested through the Citus guard (S34.3) and S35.1 |
| FR-24 | 14-day certificate alert lead time is labelled as an assumption | accepted |
| All others | Measurable by a named test, record, preview or CI gate | no finding |

## Step 3. Epic Coverage Validation

`python3 -I build.py --check` was re-run after every fix. Result at the review: 280 stories; after the repository-bundle fold-in of 2026-12-06: 290 stories, 36 epics, 0 errors, 0 uncovered requirements, 0 requirement and owning-epic pairs of the PRD without a story of that epic. The check prints 13 "no obvious negative AC" warnings (S30.4, S30.5, S21.6, S31.4, S28.1, S5.5, S29.1, S13.3, S33.8, S35.3, S17.7, S14.3, S14.12); each was read by hand and each has a negative or edge criterion that the heuristic does not recognise (IR-23).

Spot check in depth (92 stories, all repositories). The table lists a representative 30; the others read were S0.2, S0.4, S0.5, S0.6, S0.7, S1.9, S2.8, S3.3, S3.12, S5.4, S5.5, S6.3, S6.5, S6.6, S7.2, S7.8, S8.3, S8.10, S8.11, S9.6, S9.10, S9.11, S10.4, S11.3, S11.6, S13.2, S13.4, S14.3, S15.7, S16.12, S17.1, S17.2, S17.7, S18.4, S18.6, S20.3, S21.6, S22.3, S23.2, S24.4, S27.3, S28.1, S28.4, S29.1, S30.4, S30.5, S31.4, S32.6, S33.8, S33.12, S35.3 and S3.4 to S3.11.

| Story | Repository | Traces | Result of the in-depth read |
| --- | --- | --- | --- |
| S0.7 P0 exit record | bootstrap | FR-80, FR-79 | sound; dependencies cover every P0 exit item |
| S2.9 PostgreSQL 19 prod gate | bootstrap | FR-17 | sound; human gate at P3 start, both branches in ACs |
| S3.5 Infra pipeline freeze | bootstrap | FR-71 | defect: ran after the first import (IR-1, fixed) |
| S3.10 Flags route | bootstrap | FR-22 | defect: P2, but a P1 exit item needs it (IR-3, fixed) |
| S3.11 Test-zone switch rehearsal | bootstrap | FR-74 | defect: asset check without a crm origin (IR-4, fixed) |
| S6.4 policy-controller | bootstrap | FR-36, NFR-11 | sound; all four rejection cases plus unsigned |
| S8.5 `promote.yml` selection | bootstrap | FR-46, NFR-27 | sound |
| S8.8 Abort, rollback, hold | bootstrap | FR-47 | sound; exclusion of earlier commits in AC |
| S8.9 Rollouts dry run | bootstrap | FR-48 | defect: no bad-revision criterion (IR-5, fixed) |
| S9.7 `flag-kill` PR | bootstrap | FR-53 | sound |
| S11.5 A1-false store teardown | bootstrap | FR-73, FR-76 | defect: missing gateway RDS dependency (IR-7, fixed) |
| S12.6 Template-sync propagation | rust-service-template | FR-63 | sound; see IR-20 |
| S13.3 Outbox | php-service-template | FR-32, FR-64 | wording defect (IR-8, fixed) |
| S14.11 A1-false rehearsal | user-service | FR-73 | sound; conditional, 15-minute freeze bound |
| S14.12 Exposure ladder | user-service | FR-75 | sound; flag at 0 disables the route |
| S14.13 Dark promotion | user-service | NFR-21, FR-75 | sound |
| S15.1 Security blockers gate | core-service | FR-59 | sound; five issue numbers match the strategy |
| S15.8 Exposure and budgets | core-service | FR-75, NFR-21 | sound |
| S16.5 PROXY v2 | api-gateway-service | FR-21 | sound; header-less connection rejected |
| S16.11 Passthrough on prod | api-gateway-service | FR-21, FR-57 | sound |
| S17.9 P2 rehearsal on prod | bootstrap (epic E17) | FR-47, NFR-17 | sound; placement accepted (IR-18) |
| S18.5 Parallel host, asset check | crm | FR-74 | extended with the real test-zone switch (IR-4) |
| S19.6 website DNS switch | website | FR-74 | extended with the test-zone switch (IR-4) |
| S20.3 Bump rule | ui-toolkit | FR-62 | sound |
| S21.5 Paginator behind PgBouncer | user-service | FR-65, FR-14 | sound |
| S25.5 PostgreSQL 19 gate spike | bootstrap | FR-17 | sound |
| S30.3 A1 decision | bootstrap | FR-69, FR-80 | sound; human, before clean-up |
| S32.4 core ODM removal | core-service | FR-67 | sound; thresholds never lowered |
| S33.10 user ODM removal | user-service | FR-66 | sound |
| S34.3 Citus CI guard | core-service | FR-18 | sound; Citus version note added (IR-10) |

## Step 4. Epic Quality

| Check | Result |
| --- | --- |
| User value | The epics are platform and migration epics; value is stated for maintainers, SREs, release managers and the product owner. Accepted for an infrastructure programme (IR-27). |
| Independence | E0 is a tracker with no epic dependencies. E1 and E4 interleave at story level (S4.2 feeds S1.8) and are documented as the only interleaved pair; the merged epic graph is acyclic. |
| Forward dependencies | None: the generator verifies that no story depends on a story of a later phase. Several P1 roots (S4.1, S0.8 and their successors) do not depend on the P0 exit S0.7 (IR-26). |
| Story sizing | All stories are 1, 2, 3 or 5 days. E33 sizing departs from the strategy estimate (IR-17). |
| Acceptance criteria | Given/When/Then with negative or edge cases in every story. Gaps found: S8.9 (IR-5), FR-37 PDB check (IR-6). |
| Dependency cycles | None at story level; none on the merged epic graph. |
| Phase gates | Before the review only P0 and P5 had exit-record stories; P1 to P4 had none, and the P1 exit criterion "test healthy for 72 hours" was untraced (IR-2, fixed). |
| Human-only steps | 58 stories are human-only, covering every ownership change, teardown, key custody, DNS switch, gate decision and phase sign-off. |

Phase load after the fixes (planned engineer-days per phase against the calendar window, five working days per week):

| Phase | Stories | Engineer-days | Human-only stories (days) | Critical path | Window (working days) | Implied parallel lanes |
| --- | --- | --- | --- | --- | --- | --- |
| P0 | 42 | 89 | 16 (29) | 12 | 10 | about 9 |
| P1 | 86 | 179 | 13 (26) | 19 | 15 | about 12 |
| P2 | 66 | 158 | 6 (11) | 18 | 15 | about 11 |
| P3 | 56 | 168 | 10 (25) | 32 | 35 to 45 | about 4 to 5 |
| P4 | 18 | 36 | 4 (7) | 12 | 10 plus the soak | about 4 |
| P5 | 8 | 17 | 8 (17) | 9 | 10 to 15 | about 2 |

## Step 5. Author-Flagged Items

| Item | Assessment | Finding |
| --- | --- | --- |
| P0, P1, P2 and P4 critical paths exceed five-day weeks (12, 18, 17 and 11 engineer-days against 10, 15, 15 and 10) | Confirmed. After the fixes the chains are 12, 19, 18 and 12, because each phase now ends on a one-day exit record. The P1 chain is a tie between the Pulumi single-writer lane and the Kafka chain S27.1 to S27.4. Windows are illustrative and phases are gated by entry criteria (strategy §8), and P3 has 3 to 13 days of slack, so the 17 to 20 week plan holds only if the chains are shortened as recommended or P3 lands near its lower bound. | IR-16 (accepted with conditions) |
| S17.9 versus E8 traceability | FR-47 is owned by E8 and is covered inside E8 by S8.8. S17.9 needs the pilots (S16.9, S17.6); moving it to E8 would make E8 depend on E16 and E17, which depend on E8, an epic cycle. The story already runs in bootstrap and files its evidence to E8. | IR-18 (accepted) |
| FR-28, FR-37, FR-53 and FR-16 split across epics and phases | Each part has a story with criteria: FR-28 in S4.6 (P1) and S8.10 (P2); FR-37 in S4.8 and S6.5 (warn, P1), S6.6 (enforce, P2) and now S8.3 (PDB render-time check); FR-53 in S28.4, S9.7, S9.10 and S8.11; FR-16 in S2.8 and S22.1 (manual, P1), S9.11 (reporting, P2) and S22.3 (monthly CronJob, P3). The split follows the phasing of the strategy. | IR-19 (accepted), IR-6 (fixed) |
| E12 in P2 and E13 in P3 versus R11 ("sync tested in P1") | S7.13 (P1) already runs a template-sync test on a sandbox repository with the ignore rules, which is the R11 mitigation. S12.6 repeats it from the Rust template in P2 before the first service chart lands (S16.3, S17.4); the PHP template's consumers are P3 stories. | IR-20 (accepted) |
| S0.x tracing NFR-10 and NFR-17 | S0.4 (backups verified) and S0.2 (App permissions) are supplementary traces. The primary coverage is S1.14 and S11.7 (NFR-10) and S8.3, S8.7 and S11.x (NFR-17). | IR-21 (accepted) |
| research.md G-1 to G-14 | See the table below. | IR-12, IR-13, IR-25, IR-28 |

| Gap | Status at readiness |
| --- | --- |
| G-1 PostgreSQL 18 cell | Fixed in strategy v1.0. The stale statements in `architecture.md` are corrected (IR-12); `research.md` and `product-brief.md` keep historical mentions (IR-13). |
| G-2 application memory 1.95 versus 2.1 GB | Immaterial; S30.5 measures. Accepted. |
| G-3 phase sum and soak placement | Handled: the epics state "P4 (2 weeks plus the 14-day soak)" and S0.12 records the soak. Accepted. |
| G-4 legacy repository name | Not tracked by any story; open for the product owner before S0.6 (IR-25). |
| G-5 ADR 0028 and passthrough | Covered by S16.10 (ADR amendment). Accepted. |
| G-6 numeric SLO, latency, RPO, RTO | Planning assumptions in the PRD; open for the product owner (IR-24). |
| G-7 connection sizing | Covered by S25.4. Resolved. |
| G-8 Kyverno comparison | No story; Kyverno is excluded by a binding decision. Accepted (IR-28). |
| G-9 PR 84 count | Covered by the count reconciliation of S0.6. Resolved. |
| G-10 E21 ownership | E21 is owned by bootstrap with PHP repositories contributing, as in §9.3. Resolved. |
| G-11 Barman adds Python | Covered by S31.4 (recorded exception if chosen). Resolved. |
| G-12 caller-side ladder only | FR-75 and S14.12, S15.8, S18.3. Accepted. |
| G-13 machine intake for AWS events | S9.5 (P2) builds the interim path; S11.6 removes the queue only after a test event passes. Resolved. |
| G-14 provisional issue counts | S0.3 and S0.6 re-triage and reconcile. Resolved. |

## Findings

Severity: BLOCKING stops implementation; MAJOR must be fixed or accepted by the product owner before the affected phase; MINOR does not gate.

| ID | Severity | Finding | Artifact | Disposition |
| --- | --- | --- | --- | --- |
| IR-1 | BLOCKING | The Route53 ownership move contradicted strategy §6 and FR-71. S3.5 froze the infra pipeline after the test zone import (S3.4) instead of before the first import, and its `terraform state rm` ran before the prod zone import (S3.6), so a prod zone would leave Terraform before Pulumi owned it (risk R2, High). | `epics.md` | **Fixed.** S3.5 is now only the freeze in both accounts (deps S3.3), and S3.4 depends on it. S3.4 and S3.6 each import, preview at zero diff, then remove from Terraform state and code in one change, test first, then prod. S3.6 carries the P1 exit check that a real frontend release still reaches S3. Sizes stay at 5 days in total. |
| IR-2 | MAJOR | No exit-record stories for P1 to P4; the P1 exit criterion "test is healthy for 72 hours" was traced nowhere; the day-14 teardown (S11.3) did not depend on soak evidence. | `epics.md` | **Fixed.** Added S0.9 (P1 exit, includes 72 hours of healthy test), S0.10 (P2), S0.11 (P3), S0.12 (P4 after the 14-day soak), all human-only sign-offs with evidence dependencies; S11.3 depends on S0.12. |
| IR-3 | MAJOR | The P1 exit criterion "a test flag evaluates from the browser route" depended on the `flags.<domain>` route of S3.10, which was planned in P2. | `epics.md` | **Fixed.** S3.10 moved to P1 (its dependencies S3.2 and S9.6 are P1) with a browser evaluation and CORS criterion. |
| IR-4 | MAJOR | S3.11 (P3) rehearsed the DNS switch on the test zone with an asset-check criterion, but no crm or website in-cluster origin exists before P4 (E18, E19), so the criterion could not be met and FR-74's test-zone rehearsal of the real switch was untraced. | `epics.md` | **Fixed.** S3.11 is now the switch tooling plus a rehearsal on a scratch test-zone record. The real test-zone switches and rollbacks run in S18.5 (crm, now human-only and on the Pulumi lane) and S19.6 (website) before the prod switches. |
| IR-16 | MAJOR | Critical paths exceed the windows: P0 12 of 10, P1 19 of 15, P2 18 of 15, P4 12 of 10 engineer-days (after IR-2). The overrun totals about 11 working days, so the phase windows of 17 to 19 weeks become about 19 to 21 weeks unless chains are shortened. | `epics.md` | **Accepted with conditions.** The product owner confirms that the strategy's 17 to 20 weeks is held by: starting the 12 bootstrap MERGE-FIRST PRs on day 1 (S0.5 needs S0.3 only for PRs found in the re-triaged repositories), preparing S8.1 and S8.2 in late P1 and S18.1 to S18.4 in P3 as parallel preparation (PA4), and pulling S7.1 and S27.1 forward in P1; otherwise the plan is restated as up to about 21 weeks. **Auto-answered 2026-12-06 with the recommended option (overridable):** the conditions are adopted, the protected-configuration request S12.0 is filed in P1, and the fallback is about 21 weeks. After the repository-bundle fold-in the P2 chain is 18 days and the P4 chain 17 days (website S19.7 and S19.1 to S19.5 join the chain), so S18.1 to S18.4 and S19.1 to S19.5 are prepared in P3. |
| IR-17 | MAJOR | E33 sizing departs from the strategy. S33.1 to S33.10 (the ORM move) total 35 engineer-days against the strategy's 3 to 4 engineer-weeks (15 to 20 days), plus 8 days of export tooling and rehearsal. E32, E33 and E34 total 70 engineer-days against R39's 5 to 7 engineer-weeks. The P3 critical path (32 days) still fits the 7 to 9 week window. | `epics.md` | **Accepted with condition; auto-answered 2026-12-06 (overridable).** S21.6 (E21 spike report) reconciles the story sizes with the confirmed estimate, and the product owner is told of the gap at the P0 exit (S0.7). The repository bundles confirm the gap (E33 43 days, E32 16 days plus the unsized T34.2.0). No scope change. |
| IR-15 | MAJOR | Capacity implied by the plan: P0 needs about 9, P1 about 12 and P2 about 11 parallel engineer lanes, and P0 has 29 human-only story-days in 10 working days. Under the one-PR-in-CI-at-a-time rule (PA4), P1 needs about 6 merged PRs per working day. | `epics.md` | **Accepted with condition; auto-answered 2026-12-06 with the recommended option (overridable).** Capacity is serial: one pull request at a time (PA4); the product owner may replace this with a different number of sessions and reviewers. |
| IR-5 | MINOR | S8.9 (Rollouts dry run) had criteria for good and no-data but not for bad (Failed), which the P1 exit and FR-48 require. | `epics.md` | **Fixed.** Added the bad-revision criterion. |
| IR-6 | MINOR | FR-37's render-time PDB rule in `service-ci.yml` had no acceptance criterion. | `epics.md` | **Fixed.** Added to S8.3, which now traces FR-37. |
| IR-7 | MINOR | S11.5 (A1-false store teardown, which includes RDS) did not depend on the gateway RDS branch S16.12. | `epics.md` | **Fixed.** Dependency added. |
| IR-8 | MINOR | S13.3 said an event is "published exactly once to the outbox". | `epics.md` | **Fixed.** Now "the event recorded in the outbox is published exactly once". |
| IR-9 | MINOR | The epics' planning assumptions were named A1 to A5, which collides with the strategy's assumption A1 used by the conditional stories ("A1-false"). | `epics.md` | **Fixed.** Renamed PA1 to PA5, and the conditional-stories convention now says which A1 it means. |
| IR-10 | MINOR | PA1 says the Citus guard runs on PostgreSQL 18 until Citus supports 19 and cites S34.3, which did not say so. | `epics.md` | **Fixed.** S34.3 verification names the Citus image rule. |
| IR-11 | MINOR | The epics' Validation section and counts (276 stories) changed with the fixes. | `epics.md` | **Fixed.** Regenerated: 280 stories, 660 planned engineer-days. |
| IR-12 | MINOR | `architecture.md` still described the PostgreSQL 18 cell of §3.2 as stale and proposed correcting it, although strategy v1.0 has already fixed it. | `architecture.md` | **Fixed.** Coverage row and amendment line updated. |
| IR-13 | MINOR | `research.md` G-1 and `product-brief.md` open item 5 still describe the PostgreSQL 18 cell as stale. | `research.md`, `product-brief.md` | **Accepted.** Historical notes in artifacts outside this review's edit scope; resolved by strategy v1.0. The author may refresh them. |
| IR-14 | MINOR | P3 exit says "its data-migration rehearsal (dual-read, counts, checksums) passes" for each PHP service, while S33.12 and S32.6 are conditional on a live store. Under A1-true the gate wording is ambiguous. | strategy §8, `epics.md` | **Auto-answered 2026-12-06 with the recommended option (overridable by the product owner).** Under A1-true the rehearsal runs the S33.11 and S32.5 tooling on seed data, which satisfies the exit; both stories carry the criterion. |
| IR-18 | MINOR | S17.9 sits in E17 but traces FR-47, owned by E8. | `epics.md` | **Accepted.** Placing it in E8 would create an epic cycle; FR-47 is covered in E8 by S8.8 and the rehearsal evidence is filed to E8. |
| IR-19 | MINOR | FR-28, FR-37, FR-53 and FR-16 are split across epics and phases. | `epics.md` | **Accepted.** Every part has a story with criteria (step 5). |
| IR-20 | MINOR | E12 (P2) and E13 (P3) versus R11's "sync tested in P1". | `epics.md` | **Accepted.** S7.13 runs the sync test in P1. |
| IR-21 | MINOR | S0.2 and S0.4 trace NFR-17 and NFR-10, which the PRD owns in other epics. | `epics.md` | **Accepted.** Supplementary traces; primary coverage exists in the owning epics. |
| IR-22 | MINOR | S2.8 (PITR to a timestamp) and S22.1 (restore of the latest backup with measured RTO) overlap. | `epics.md` | **Accepted.** They are two distinct strategy items (PITR drill and restore drill). |
| IR-23 | MINOR | The generator warns about 13 stories with "no obvious negative AC"; the Validation section claims every story has one. | `epics.md` | **Accepted.** Each was read by hand and has an edge or negative criterion; the heuristic misses the wording. |
| IR-24 | MINOR | FR-53 and NFR-20 ("within a few minutes") have no number; NFR-1 is a bundle assumption (OQ-1). | `prd.md` | **Auto-answered 2026-12-06 with the recommended option (overridable by the product owner and maintainers).** A guardrail kill is merged within 10 minutes of the breach alert (S8.11 carries it); availability stays at 99.5 percent. |
| IR-25 | MINOR | research G-4: the legacy repository name (`api-gateway-infrastructure` or `api-gateway-service-infrastructure`) is not tracked by a story. | all | **Resolved 2026-12-06.** `api-gateway-infrastructure` exists and is the target of the S0.6 clean-up (the S0.6 criterion names it). |
| IR-26 | MINOR | P1 roots S4.1 and S0.8 (and their successors) do not depend on the P0 exit S0.7. | `epics.md` | **Accepted.** They only write bootstrap code with no AWS or cluster effect (parallel preparation, PA4); the gate script of S0.8 enforces phase entry for everything else. |
| IR-27 | MINOR | The epics are technical epics. | `epics.md` | **Accepted.** Appropriate for a platform migration; value is stated per persona. |
| IR-28 | MINOR | research G-8: no story records a Kyverno comparison. The licences of alert-bridge and the Dalibo plugin (brief open item 6) are not yet stated. | `architecture.md`, `epics.md` | **Accepted** for Kyverno (excluded by a binding decision). The licences are checked by S4.7 and S23.3, so no extra story is needed. |

Counts: 1 BLOCKING (fixed); 6 MAJOR (3 fixed, 3 accepted with conditions); 21 MINOR (8 fixed, 10 accepted, 3 open).

## Maintainer Decisions after the Review (2026-12-06)

The maintainer (product owner) decided the items that the repository bundles had left open. None of them was a numbered finding of this review, so the finding counts above do not change. The decisions are recorded in `epics.md` (epic headers and acceptance criteria) and in `run-summary.md` (D-2 to D-10).

| Item | Decision |
| --- | --- |
| OQ-7 (S33.5) | Option A: the ORM does not cascade-delete the tokens of a removed OAuth client; tokens are removed only when they expire; the pinning test B19 is the guard |
| OQ-3 (S21.4) | Option A: a malformed ULID cursor returns 400 with a clear error; contract snapshots and changelog are updated in the story |
| C-1 (S28.3, S0.1) | rust-service-template owns the Rust provider slice through the S12.9 seam |
| C1 (S15.4) | Worker metrics through a sidecar exporter in the worker pods, `/metrics` on 9464; S15.4 is not blocked |
| C2 (S15.6) | Measure in S15.3; one Deployment for both receivers if it fits the 0.50 GB budget; raise the budget only if it does not fit |
| C3 (S21.6) | If T34.2.0 shows E32 above 3 weeks, S32.5 is deferred until the inventory finds a store |
| C4 (S21.5) | PreSync migration Jobs use the direct CloudNativePG `-rw` service, not the Pooler |
| AWS k6 harness `tests/Load/aws-*` | Owned by E30, which decides keep or drop with S30.3 |
| 11 days of gateway slices in E5, E25, E26 | Accepted as a capacity delta on the timeline, in addition to the overrun of IR-16 |

## Open Items for the Product Owner

1. IR-16: confirm how the 17 to 20 week plan is held (the recommended chain shortening), or restate it as up to about 21 weeks.
2. IR-15: confirm agent-session and human-reviewer capacity for P0 to P2 under the one-PR-at-a-time rule.
3. IR-17: note the E33 sizing gap; S21.6 reconciles it at the P0 exit.
4. IR-14: rule how the P3 data-migration rehearsal exit applies under A1-true (before P3).
5. IR-24: set the guardrail-kill latency and confirm or replace the 99.5 percent availability assumption (before P2 and P3).
6. IR-25: confirm the legacy gateway infrastructure repository name (before S0.6).
7. Carried over from the strategy and not changed by this review: A1 per service, D1, D3 and H5 (P0).

## Verdict

**READY WITH CONDITIONS.** There are zero open BLOCKING findings. P0 can start now. The conditions are product-owner acceptance of IR-15, IR-16 and IR-17 at the P0 exit (S0.7), and the rulings on IR-14, IR-24 and IR-25 before the phases that need them. The maintainer decisions of 2026-12-06 above settle the items that the repository bundles had left open (OQ-7, OQ-3, C-1, C1 to C4, the k6 harness owner and the 11-day gateway delta); they are not conditions of this verdict, and the conditions listed here remain.
