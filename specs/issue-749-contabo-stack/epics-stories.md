# Epics and stories: Contabo hosting stack

| Id | Story | Acceptance |
| --- | --- | --- |
| S1 | (config files `pulumi/clusters/Pulumi.main.yaml` and `Pulumi.rehearsal.yaml`; guard unit test fails when total nodes > 4) Pulumi project `pulumi/clusters` with exact pin, protected instances, firewall, import config | `uv run python scripts/contabo_preapply_guard.py pin` ok after signing; preview fixtures pass `check`; unit tests for config validation |
| S2 | Guard reductions and new checks (delete/replace refusal, node cap, product drift, exact `ignoreChanges`, firewall shapes, atomic signing) | 100 percent branch coverage; negative tests per check |
| S3 | `scripts/contabo_stack.py` read-only client and subcommands | Test asserts GET-only; redaction test; 100 percent branch coverage |
| S4 | PR-command workflow with intake, preview, approved apply, digest equality, fail-closed backend | actionlint and yamllint clean; contract test in `tests/unit/test_contabo_workflow_contract.py` (amended in implement attempt 3/5; it never lived in `tests/pulumi/`) asserts SHA pins, env-only inputs, no `workflow_dispatch`, `environment:` on the apply job, no secret outside the named steps; fork-rejection step; every guard and `contabo_stack.py` call uses the trusted checkout path; protection-check step precedes any secret-bearing step in the apply job; guard step precedes `up` | 
| S4a | Digest includes changed-property names and import id | unit test: same ops, different changed properties give different digests |
| S2a | Reinstall-property refusal for `userData`, `imageId`, `rootPassword`, `sshKeys` on any step incl. `update`; `ack_manual_cancel` removed | negative tests; `grep -n ack_manual_cancel scripts/` empty |
| S5 | Record `docs/contabo-provider.md` (P1 to P5, wrapper fallback, backend options, import procedure, cost) signed by the guard `sign` | pin guard passes only after the record is signed by @Kravalg or a named reviewer running `contabo_preapply_guard.py sign`; the committed record stays unsigned until then, by design (amended in implement attempt 3/5), so `pin` fails and blocks every `up` until that signature |
| S6 | Remove the spike (dir, runner, tests, workflow), rename the record, update CODEOWNERS, governance globs, deptry list, secrets doc and PR body | `tests/pulumi` and `tests/unit` green except the known date-based test |
| S7 | Independent review, QA fixtures, PR finish loop | required checks green, threads resolved, CodeRabbit approved; no order placed |
