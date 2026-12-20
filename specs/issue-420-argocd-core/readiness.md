# Implementation readiness: S4.2 (#420)

## Scope and authority

- Target `target-1`, no environment. Local static checks plus disposable local k3d or kind clusters (one cluster run at a time on the workstation). No live cluster, cloud account, secret or deployment is authorized or needed.
- Branch based on `origin/main` at 84a326c (S4.1 merged); the PR targets `main`.
- Path classification: `platform/`, `scripts/platform_*.py`, `.github/workflows/platform-*.yml` and `.github/renovate.json` already select no AWS stack (`scripts/deployment_scopes.py`), so no promotion or AWS job is triggered.

## Traceability check

| Requirement | Story | Test cases | Evidence |
| --- | --- | --- | --- |
| FR-1, FR-2 | B | T1, T6, T7 | PT004, PT009, live check |
| FR-3, FR-4 | A | T4, T5 | `make test-platform-versions` |
| FR-5, FR-6, FR-7 | B | T1, T6-T8 | PT006-PT008, e2e |
| FR-8 | C | T1-T3 | unit tests |
| FR-9 | C | T6, T7, T9 | e2e double bootstrap |
| FR-10 | C | T6-T10 | e2e + unit fakes |
| FR-11 | D | CI | `platform-ci.yml` |
| FR-12 | C | T12 | `vendor` unit tests |
| NFR-1..7 | C, D | coverage, gates | `make test-coverage`, gate list |

Every FR has positive and negative or boundary cases; AC1-AC3 map to T6-T9 and CI.

## Dependencies and prerequisites

| Item | State |
| --- | --- |
| S4.1 pin file and validator | present on the base branch |
| argo-helm 10.20.2 tgz, image digests, tool checksums | resolved and recorded in `research.md` |
| Feasibility (git:// source, vendored umbrella, project rejection) | proven by the local spike in `research.md` |
| S1.8 first-boot wiring | external; this story provides the `bootstrap` command and documents the contract |
| Argo CD GitHub App credential, sealing key | external (S1.8, S4.3); not needed for a public repo |

## Open risks accepted

- First boot itself is wired by S1.8; AC "installed by first boot" is satisfied here by the idempotent bootstrap command, proven on k3d and kind, which S1.8 invokes.
- `values-local.yaml` may be empty; it exists so the env pattern is uniform.
- Destination namespace = dir name is an S4.2-only simplification; S4.3 must add per-add-on namespaces and decide namespace creation.

## Review history

- Round 1 (claude-router:gate, Opus): REVISE. P1-1 e2e root/snapshot proof; P2-1 Renovate bump path; P2-2 negatives against real projects; P2-3 `argoproj.io` blacklist; P2-4 tool subset and fixtures; P3 nits. All applied in prd.md, architecture.md, epics-stories.md.

- Round 2 (same reviewer): READY. Three P3 nits (automated sync on fixtures, this verdict pointer, T12 tool split) applied.

## Verdict

**PASS** (independent claude-router:gate, Opus, round 2 READY, 2026-12-18).
