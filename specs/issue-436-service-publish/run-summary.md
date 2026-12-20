# run-summary: issue-436-service-publish (S6.1)

Updated: 2026-12-20. Source: branch claude/s6-1-service-publish-5ab456 at 84a326c (head 6d79905 at gate iteration 5) (origin/main after #781 merged).

## Identity and scope
- Task: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/436 (OPEN), adopted; re-fetched title/body/AC match epics.md S6.1.
- Destination: VilnaCRM-Org/bootstrap-infrastructure (origin and profile agree).
- Target: target-1 (pulumi, root "."), environment: <no-environment> (local static checks and PR CI only; no cloud).
- Profile: .claude/devops-sdlc.json (local, git-excluded), validate-profile VALID.
- Plugin: devops-sdlc 0.1.0, DEVOPS_PLUGIN_ROOT=~/.claude/plugins/cache/vilnacrm-plugins/devops-sdlc/0.1.0. TRUSTED_PYTHON=/usr/bin/python3.
- bmalph initialized locally (git-ignored _bmad/, .ralph/, bmalph/); _bmad/config.yaml output_folder/planning_artifacts=specs.

## Counters (authority: side-session-notes ledger-436-state/attempts.json, outside the repo)
- do-sdlc-issue: 1/5 PASSED.
- do-sdlc-plan: 1/5 PASSED (independent Opus gate: round 1 REVISE, round 2 READY).
- Keys: [issue-436-service-publish,<stage>,caller,target-1,<no-environment>], owner claude-session-s6-1-service-publish.

## Plan artifacts (sha256)
- research.md c4897c49925efe784af39a3698c28f681014db3c52c94fb4524bef443820a719
- brief.md 72fdb267068d2ec789570d1c35bb4e6ac834ebf849eb75f2a1183c01fd9df12a
- prd.md 66bd059c0314f007d4ba4bf571d902eda97d64845c19bb214345c4dad8df446d
- architecture.md 84a237802b6a9a12534511b72107d60bd505ef4357f2726ce44b23f3eb7f6711
- epics-stories.md 55f5c63ede6a1a59c6a98a0ed87d2d2fefa5c248c624fd02f082c95f3d745ae3
- readiness.md 70e6c6d1949e83661afee61059efa13bc3e71fa90ffdddbb30a3457e115eccff

## Evidence
- Local smoke 2026-12-18 (research.md): both acceptance paths reproduced against a disposable local registry; resources removed.

## Open items
- AC1 against real GHCR deferred to the first real main push (S24.2, then S16.2).

Generated ledger state is never committed.

## do-sdlc-implement checkpoint (2026-12-18, before start)
- reservation_reference: ledger-436-state/attempts.json, key [issue-436-service-publish,do-sdlc-implement,caller,target-1,<no-environment>], owner claude-session-s6-1-service-publish, token 1ad671049ead460faed25b15c39371c9.
- budget: do-sdlc-implement 1/5 used, 4 remaining, START_ONCE.
- Lock proof: fcntl LOCK_EX|LOCK_NB on attempts.lock; history/count validated under lock by ledger_reference before count+1; caller stop false; breaker clear; no Ralph run; no other active owner.
- driver_mapping: `bmalph run --driver claude-code` UNEXECUTED. Ralph blocked: no owner-attested sandbox exists for this session (prior stories ran Ralph only in owner-approved Coder CE sandboxes). Parent-owned handoff: implementation delegated to devops-sdlc infrastructure-implementer on Sonnet (coordinating session process: Sonnet implements, Opus reviews); independent Opus review follows.

## Implementation and review (2026-12-18)
- Commits: 4324200 (feature), 3620eb3 (review round 1 fixes: SEC-1..4, FR-1..2, trivy DS026), 56967fc (ASCII digits in image regex).
- do-sdlc-implement 1/5 PASSED (parent handoff; Ralph unexecuted, no attested sandbox).
- do-sdlc-review 1/5 PASSED: Opus fr-nfr-reviewer and security-reviewer at 4324200; fresh Opus audit CONFIRMED at 3620eb3; its P4 regex note fixed in 56967fc.

## QA at 56967fc (do-sdlc-qa 1/5, independent Opus qa-infrastructure-tester)
| Case | Requirement | Evidence | Verdict |
| --- | --- | --- | --- |
| Pinned buildx/syft sha256 check | SP-NFR4 | CI run 50161789500 job ok | PASSED |
| ok fixture: index with linux/amd64+arm64, SPDX SBOM and SLSA provenance each | AC1 path, SP-FR3/4/6 | CI job ok, digest sha256:e957b0e5… | PASSED |
| SPDX artifact with two files | SP-FR7 | artifact sbom-e957b0e51c96, two SPDX-2.3 files | PASSED |
| Digest/image outputs | SP-FR8 | CI job assert | PASSED |
| pull_request never logs in to GHCR | SP-FR5 | login/logout steps skipped | PASSED |
| arm64-only failure pushes nothing | AC2, SP-FR9, SP-NFR3 | CI job arm64-fails, arm64 #12 ERROR, amd64 #10 DONE, catalog clean; green 3/3 heads | PASSED |
| Fork/non-main and bad-path negatives | SP-FR1/5 | contract tests (static/unit) | PASSED (static) |
| Pin schema, PV014, scopes | SP-FR10-12 | platform_versions ci exit 0; 722 tests passed | PASSED |
| All CI checks | SP-NFR1/2/6 | 32/32 pass on 56967fc | PASSED |
| Real ghcr.io/vilnacrm-org/<svc>@sha256 from a service main push | AC1 real | none (no service adoption yet) | BLOCKED, deferred to S24.2, then S16.2 |

QA stage status: BLOCKED only on the AC1 live-GHCR case (external prerequisite: first real main push, S24.2 then S16.2); all other cases PASSED.

## Final review gate (owner protocol, max 5 iterations)

| Iteration | Head SHA | fr-nfr-reviewer (Opus) | code-review (high) | Findings fixed |
| --- | --- | --- | --- | --- |
| 1 | 6f5de5e24bbe3989c8b533d275708e7043d04d85 | PASS (first pass BLOCKED on evidence access only; re-run with captured `gh` evidence: self-test run 50163744913 green, 32/32 checks pass, `56967fc..6f5de5e` docs-only) | PASS: 0 correctness findings, 3 nits | Inputs doc now lists the leading-`-` segment rule; PV014 row moved after PV013. Nit 3 (PV014 says "missing" for a non-string pin such as `0.40`) skipped: fails closed, and every current pin is a string. |
| 2 | afe9b49e1ee3ca10ac71d049a91bfc4b3dfc9c00 | BLOCKED only on S6.1 AC1 / SP-FR5 positive (real GHCR main push cannot run before merge); all other rows PASS with live CI (self-test run 50167555417, 32/32 checks). F2: deferral named S16.2, whose ACs do not check architectures or SBOM. F3: PRD SP-FR1 omitted the `-` segment rule. | PASS: 0 correctness findings, 1 nit (PV014 non-string message, skipped) | F2: AC1 follow-up re-pointed to S24.2 (this repository, workflow test repository run, both manifests under one digest), then S16.2, in prd, readiness, brief, epics-stories and docs/service-publish.md. F3: SP-FR1 negative case lists the `-` segment rule. Planning artifacts changed in wording only (deferral target, one negative case); scope and acceptance unchanged. AC1 escalated to the coordinating session for a decision. |
| 3 | 40ef20a3b03780001cc9f2413afb9d3c8348981e | PASS: AC1 accepted on registry-substitution evidence (self-test run 50171126320 calls service-publish.yml with target local; (a) push by digest, (b) amd64+arm64 index, (c) SPDX SBOM + SLSA provenance per platform, (d) arm64-only failure pushes nothing, all proven; 32/32 checks). Literal GHCR main push: BLOCKED (external), follow-up S24.2 then S16.2, per coordinator decision. | PASS: 0 correctness findings, 1 nit (PV014 non-string message, skipped) | F4: run-summary lines 30, 57, 59 re-pointed to S24.2 then S16.2. Both reviews pass; loop stops. |
| 4 | 2712ecfcf70e097b877e80ef33ca72cfca57ca31 | PASS: CodeRabbit fixes (fork gate, Docker name grammar, port-requires-path, empty tool mapping) verified; self-test run 50561003482 green with AC1 (a)-(d); all checks pass; all review threads resolved. Literal GHCR main push stays BLOCKED (external, S24.2 then S16.2). Info N1/N2. | PASS: 0 correctness findings, 1 nit (PV014 non-string message, skipped) | N1: docs/service-publish.md states the repository-name grammar. N2: header updated. CodeRabbit unverified note (arm64-fails timing) kept as is: amd64 RUN takes 0.1 s versus a 20 s arm64 delay, and every self-test run observed amd64 DONE before arm64 ERROR. Both reviews pass; loop stops. |
| 5 | 6d7990508352fcae7cbf610ddc0e8c3701c5f306 | PASS: first pass FAIL on evidence gap E1 only (thread capture lacked pagination proof); re-checked with paginated threads (totalCount 5, hasNextPage false, 0 unresolved), all reviews and the issue-comment re-check chain; all SP-FR/SP-NFR PASS; AC1 (a)-(d) and AC2 PASS in self-test run 50574394082; 20 required checks pass; the frontend-pinning check is at least as strict as BuildKit v0.35.1. Literal GHCR main push stays BLOCKED (external, S24.2 then S16.2). Info N1-N4. | PASS: 0 correctness findings, 2 nits (PRD did not trace the frontend-pinning rule; PV014 non-string message, skipped as before) | N1: header and this row. N2 and the PRD nit: SP-NFR1 names the frontend-pinning rule. N3: BuildKit function name. N4: docs say the shebang is stripped only before the JSON check. Both reviews pass; loop stops at 5/5. |

AC1 on real GHCR stays open until the first real main push (S24.2, then S16.2). The PR body says "Refs #436", so the merge does not close #436.

## CodeRabbit review (2026-12-20, head 6808057, CHANGES_REQUESTED)

| Finding | Disposition |
| --- | --- |
| Organisation-owned fork could select GHCR on its own main push | Fixed: GHCR gate also requires `github.event.repository.fork == false` (empty fails closed); tests for `true` and empty. Docs and SP-FR5 updated. |
| Repository names with `--` or `__` rejected (service-publish.yml:103) | Fixed: Docker component grammar `(\.\|_\|__\|-+)`; positive tests for `service--api`, `service__api`; `a___b`, `a_`, `_a` still rejected. SP-FR2 updated. |
| `_IMAGE_REPOSITORY` accepted `registry:123` (platform_versions.py:62) | Fixed: a port is allowed only when a repository path follows; tests for `registry:123` and `localhost:5000`. |
| Empty `syft: {}` / `buildx: {}` skipped field checks (platform_versions.py:469) | Fixed: every present mapping is key-checked, including an empty one; tests for both tools. |

Choice recorded (owner directive: take the recommended option): all four findings accepted as valid and fixed in code; no scope change.

## CodeRabbit review 2 (2026-12-20, head 24d860d, CHANGES_REQUESTED)

| Finding | Disposition |
| --- | --- |
| Architecture: a Dockerfile `# syntax=` directive can select a mutable BuildKit frontend | Fixed (recommended option, owner directive): the confine step rejects any `# syntax=` directive that is not `name@sha256:<64 hex>`; tests for pinned, unpinned, case and whitespace variants. Docs and architecture updated. |
| `_IMAGE_REPOSITORY` accepted `moby/buildkit.` and `moby/a___b` (platform_versions.py:61) | Fixed: each path component follows the Docker grammar (`[._]`, `__` or `-+` between alphanumerics); an optional `host:port/` prefix; tests for both malformed examples and valid names. |
| architecture.md said `packages: write` applies only on main pushes | Fixed: the permission is unconditional; the gate controls only the GHCR login. |
| Drift-test mutation tied to the Syft version literal (test_platform_versions_cli.py:1406) | Fixed: the mutation replaces the value by the `SYFT_VERSION` key and asserts it changed. |
| architecture.md fixture description out of date | Fixed: matches the checked-in Dockerfile (only arm64 sleeps 20 s, then fails). |
| architecture.md PV014 exemption described by temporary root | Fixed: described by pin path and fixture mode. |
| run-summary.md regex pipes split the table row | Fixed: pipes escaped. |
| Follow-up on 6e299a1: the frontend check missed a UTF-8 byte-order mark and `//` / JSON directives | Fixed: the check strips the mark and inspects `#`, `//`, `/*` and JSON `"syntax"` forms; tests cover each form, pinned and unpinned, empty values and CRLF. |
| Follow-up on 3ee3c1a: an escaped JSON key such as `{"\u0073yntax": ...}` bypassed the text match | Fixed: a Dockerfile that starts with `{` (after the byte-order mark and whitespace) is rejected outright; tests cover escaped, upper-case, pinned and whitespace-prefixed JSON. |
| Follow-up on 0fec198: BuildKit drops a leading `#!` shebang line before decoding JSON | Fixed: the check drops the byte-order mark and one shebang line, mirroring BuildKit v0.35.1 `parseDirective` (called by `DetectSyntax`), before rejecting a JSON body; tests cover JSON after a shebang (pinned, unpinned, escaped), a byte-order mark before the shebang and comment directives after a shebang. |
| Follow-up on 7d3b9b7: a non-breaking space after `#` (Unicode whitespace) bypassed the grep pattern | Fixed: the check is now a small Python step and a deliberate superset of BuildKit's parser. Any line that starts with non-word characters (comment markers, any Unicode whitespace) followed by `syntax` and `=` must name a sha256-pinned frontend, so new whitespace forms cannot slip through. Tests cover NBSP, em space, tab, leading NBSP and trailing text, plus non-directive lines that must pass. |
| Automated security review on 4d43dd6: `splitlines()` splits on more characters than BuildKit (`\n` only) | Fixed: lines are split on `\n` with a trailing `\r` removed, and a Dockerfile with a vertical tab, form feed, `\x1c`-`\x1e`, `\x85`, U+2028 or U+2029 is rejected; tests cover each. |
