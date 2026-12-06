# Run summary: org planning bundle of issue #307

- Bundle directory: `specs/issue-307-k8s-native-platform/`.
- Issue: VilnaCRM-Org/bootstrap-infrastructure#307; draft PR VilnaCRM-Org/bootstrap-infrastructure#311, branch `claude/vilnacrm-sdlc-orchestrator-xcu1qj`.
- Scope: planning only. Only Markdown under `specs/` changed. No production code, test, protected configuration, `AGENTS.md`, `CLAUDE.md` or `.claude/**` was touched. Nothing was pushed and no GitHub write API was called in this run.
- Execution ledger, not a planning input: the planning inputs are `research.md`, `product-brief.md`, `prd.md`, `architecture.md`, `epics.md` and `implementation-readiness-report.md`; `migration-strategy.md` is the source strategy.
- Commit convention: `type(#307): subject`.

## Stages run

| Stage                        | Result                                                                                                       |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------ |
| Research                     | `research.md`                                                                                                |
| Brief                        | `product-brief.md`                                                                                           |
| PRD                          | `prd.md`, 80 FR and 32 NFR                                                                                   |
| Architecture                 | `architecture.md`                                                                                            |
| Epics and stories            | `epics.md`, generated from the Python generator (35 epics, E0 to E35 with E17 owned by notification-service) |
| Independent readiness review | `implementation-readiness-report.md`, reviewed by an agent other than the author                             |
| Repository bundle fan-out    | Eight repositories planned their slices (table below)                                                        |
| Errata fold-in               | `ORG_ERRATA.md` applied to stories, PRD, architecture and strategy (this run)                                |

The story count went from 280 to 290 and the planned effort from 660 to 691 engineer-days.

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
| D-1   | Gateway audit retention: option 1                                                                                                                           |
| D-2   | OQ-7 (S33.5): option A; the ORM does not cascade-delete the tokens of a removed OAuth client, tokens are removed only when they expire, B19 stays the guard |
| D-3   | OQ-3 (S21.4): option A; a malformed ULID cursor returns 400 with a clear error, contract snapshots and changelog updated in the story                       |
| D-4   | C-1 (S28.3): rust-service-template owns the Rust provider slice through the S12.9 seam; S0.1 records it                                                     |
| D-5   | C1 (before S15.4): worker metrics through a sidecar exporter in the worker pods, `/metrics` on 9464 served by the sidecar                                   |
| D-6   | C2 (before S15.6): measure in S15.3, run one Deployment for both receivers if it fits the 0.50 GB budget; raise the budget only if it does not fit          |
| D-7   | C3 (at S21.6): if the measured effort of T34.2.0 for E32 exceeds 3 weeks, defer S32.5 until the inventory finds a store                                     |
| D-8   | C4 (at S21.5): PreSync migration Jobs use the direct CloudNativePG `-rw` service, not the PgBouncer Pooler                                                  |
| D-9   | The AWS k6 harness `tests/Load/aws-*` of php-service-template is owned by E30, which decides keep or drop with S30.3                                        |
| D-10  | The extra 11 days of gateway slices in E5, E25 and E26 are accepted and recorded as a capacity delta on the timeline                                        |

## Still open (recorded, not answered)

None of the nine items previously listed here; they are decided (D-2 to D-10). The product-owner items of the readiness report (IR-14 to IR-17, IR-24, IR-25, A1, D1, D3, H5) and the open items in the epic headers stay open.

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

| Command                       | Result                                                                                             |
| ----------------------------- | -------------------------------------------------------------------------------------------------- |
| `python3 -I build.py`         | wrote epics.md, 290 stories                                                                        |
| `python3 -I build.py --check` | 0 uncovered, no epic gaps, critical paths P0 12, P1 19, P2 18, P3 32, P4 17, P5 9, roadmap 13 days |
| `python3 -I lint.py`          | H1 1, issues 0                                                                                     |
| markdownlint                  | not available in the repository and Docker was not used; lint.py is the structural gate            |

## Artifacts

Computed last, after every edit. The hash of this file is not listed (a file cannot hold its own hash); it is in the commit.

| File                                 | sha256                                                             |
| ------------------------------------ | ------------------------------------------------------------------ |
| `research.md`                        | `d592ee2fbbec8174ca19836aefd7cc213ee0fb93626856639145c67b6b803f62` |
| `product-brief.md`                   | `450bc8a11988bbd8d326dfcbcf6cb87bb81d40d521337bd2c3d793a01cf358ff` |
| `prd.md`                             | `5d83dacf859919272b4fe5f95c0a64def6d05cd4842233fa0005ff591e974a7b` |
| `architecture.md`                    | `174442accba19f5fd320ad0b74dd3b519cd9a262a573fe8ebc67efc9a5b9899c` |
| `epics.md`                           | `fe8dbc116ea5986d1fd49b4906c79ae3dc4a4e5f5017f7068c51332627931370` |
| `implementation-readiness-report.md` | `4a72ab8e207d46cd9685dee9ca01ce3830c66e80b30adc4a5830c73f3723cbae` |
| `migration-strategy.md`              | `bcbffc45bd5faa55eb90b356f82b22c2dc9da34d67adacf000c9fcf1e841445e` |
