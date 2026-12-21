# Follow-up: Zero Trust content guard and test-token reach (issue 751)

Source: independent audit of PR #808 at 0012c85 (safe to merge while every
switch is false; two medium issues block `zeroTrust.enabled: true`).

## Decisions

| # | Decision | Reason |
| --- | --- | --- |
| G1 | New guard check `zero-trust` (`check_zero_trust`) on every Zero Trust-typed step of the preview, wired into `preview` after `edge-tls` | The Cloudflare token is account-wide, so the plan itself must be proven to touch only this stack's resources |
| G2 | Every create/update/import/same carries exactly the expected inputs: tunnel `L-ingress` / `L-host-<node>` with `configSrc: cloudflare`, no `tunnelSecret`; ingress lists equal the program's and no other `config` key; policy `L-admins`, `allow`, one `githubOrganization` include (`VilnaCRM-Org`, committed team and IdP), no exclude/require; app `self_hosted`, domain = name = `kube-<node>.<zone>`, `allowedIdps` = committed IdP, `autoRedirectToIdentity` true, `appLauncherVisible` false, `sessionDuration` `8h`, one policy entry `{id, precedence: 1}`; DNS on the committed zone, expected FQDN, `ttl` 1, proxied CNAME; `accountId` = committed account. Missing, extra or differently typed values and keys fail (`True` is not `1`) | Matches `_zero_trust.py` exactly; anything else needs a reviewed guard change |
| G3 | Identity: a Zero Trust-typed step must be one of the expected (type, top-level name) pairs, a top-level resource of project `contabo-clusters` in this stack's URN segment (`main`/`prod` for the file `main`, `rehearsal`/`test` for `rehearsal`), appear once, and not be a read/external resource or any op other than create/update/import/same (destructive ops are refused by `check_preview`). References are the only non-literal inputs: config `tunnelId`, DNS `content` (`<id>.cfargotunnel.com`), application `policies[0].id`. Each is the real id of its paired expected resource (a `same`/`update`/`import` step, id from `newState`/`oldState` `id` or `outputs.id`), or the unknown placeholder only while the target is created in the same preview, the referring step is a create and its `propertyDependencies` entry for that input (else its `dependencies`) lists the target URN, i.e. it shows the input or resource depends on the target. A missing target, id or dependency fails closed | Mitigates the account-wide test token: a test plan cannot create, update or import a prod resource, nor point one at another stack's policy or tunnel, nor hide a step behind a duplicate name or parent chain. Residual risk: Pulumi's preview JSON may not carry `dependencies`; if it does not, a create with unknown references is refused at the first preview. `same` steps are compared exactly like create/update/import (inputs from `newState`, else `oldState`; none is refused) and their references must be literal ids. A placeholder on create proves only a dependency on the target, not that the applied value is the target's id: a crafted value such as `tunnel.id.apply(lambda _: "<other id>")` is caught by review of the program diff on first-enable and add-node applies and by the next preview (the `same` step carries the literal id). A unit test (`ast` over `pulumi/clusters`) is a best-effort lint against accidental or careless changes to the three reference fields (config `tunnel_id`, application `policies[0].id`, DNS `content`), rebinding of `tunnel`/`policy`/`hosts`, extra `return`s in pinned functions, `.apply`/lambdas and common dynamic access, and Zero Trust/DNS constructors in other modules. It is not a security boundary: deliberate Python indirection defeats it. The boundaries are the runtime exact-match guard, `same`-step detection on the next preview, and the `contabo-<env>` environment approval of the apply. `/pulumi test|prod up` runs the unmerged PR-head program and the PR-head `Pulumi.<stack>.yaml`, so the guard's "committed config" is the PR head's stack file (a PR can change `zoneName`, `accessGithubTeam`, the nodes or the account id and the guard follows); the approver must review the stack-file diff. CODEOWNERS and branch protection are a merge gate only. For the guard, `oldState` inputs are used only for `same` steps and the unknown placeholder is never accepted as a target id |
| G4 | DNS content may be the unknown placeholder only on `create` | The tunnel id is unknown only when the tunnel is created in the same plan |
| G5 | One canonical normalisation: camelCase keys (snake_case accepted), nulls dropped, top-level `__defaults`/`__meta` dropped; two raw keys that normalise to one name (snake/camel twins) at any depth are refused. `contabo_stack.py redact-preview` now keeps a secret/token-named key with the fixed value `[redacted]` (null values dropped) instead of removing it, so CI's `preview.redacted.json` still shows that `tunnelSecret` was set and the guard refuses it as unexpected; the value never survives | Real preview spelling of nested objects is not verified (nothing ran against Cloudflare); a mismatch fails closed at the first preview. Redaction is the D2 fix: dropping the key hid the control in CI |
| G6 | Tokens not narrowed further; documented in docs/cloudflare-access.md "Test token reach and its mitigations" | R2 bucket creation and lifecycle need account-level R2 Write; Tunnel and Access groups exist only at account scope |
| G7 | Recommendation only (not enforced by this PR; the owner decides). Live values on 2026-12-21: `contabo-test` required reviewer Kravalg; `contabo-prod` required reviewers Kravalg or dmytrocraft; both with "Prevent self-review" off and no deployment-branch policy. Recommended: Kravalg as sole required reviewer on both with "Prevent self-review" on, because both admin tokens reach the whole account. No `main`-only deployment-branch rule: applies run from the PR head branch and it would block every apply. Removing dmytrocraft from prod is the owner's call | The apply approval is the apply-time boundary; exact UI steps in the doc |
| G8 | No `CreateNamespace` on the shared add-on ApplicationSet | Templates are gated by `enabled`; first boot creates the namespace with the Secret before the add-on is enabled |
| G9 | WAF entry-point import already covered by docs/cloudflare-edge-tls.md | No change |
| G10 | Exact-match model, derived independently from committed config: the guard builds the complete expected set (type, name, canonical inputs) from `Pulumi.<stack>.yaml` alone (`zeroTrust.enabled` false gives an empty set; a placeholder `zoneId`, IdP or team gives tunnels and configs only; a placeholder `zoneName` or `cloudflareAccountId` gives an empty set; nodes with a placeholder import are skipped) and compares every step to it, instead of patching field by field | Two review rounds each found new holes in per-field checks; an exact comparison fails closed on anything unlisted. It does not import `pulumi/clusters/_zero_trust.py` (the guard must not trust the code it checks); a parity unit test keeps both in sync. The program now also requires `accessGithubTeam` to be set (not a placeholder) before declaring the policy, applications and DNS, matching the guard's tiers; `run_checks` runs `check_zero_trust` so `/pulumi preview` comments show its findings |

## Residual risk

The guard fails closed: if a real preview prints a key the guard does not
expect, the first `zeroTrust.enabled: true` preview reports findings and the
guard is adjusted in a reviewed PR.

## Gate log

| Round | fr-nfr-reviewer | code review (high) | Head |
| --- | --- | --- | --- |
| 1 | FAIL: app policy entry not tied to this stack's policy (inline bypass passes); tunnel config `tunnelId` not checked; docs overstate | FAIL: same two plus unexpected keys ignored (e.g. app `destinations` wildcard); 573 tests, 100% | 6e81da3 |
| 2 | FAIL: duplicate resource names hide steps; `tunnelSecret` removed by CI redaction before the guard | FAIL: duplicate names; `read` steps feed foreign ids; snake/camel key collisions (automated security review also: placeholder not bound to the target) | a2bb77f |
| 3 | FAIL: a placeholder reference on create proves a dependency, not the value (G3 overclaimed); F2 `/pulumi preview` lacked Zero Trust findings; F3 team placeholder mismatch | FAIL: same placeholder finding; all earlier probe payloads refused | c733c60 |
| 4 | FAIL (low): the `ast` pin stays green after rebinding `tunnel`/`policy`; docs overclaim; "placeholder zone" ambiguous | FAIL (82): same `ast` rebinding defeat and sibling-module gap; runtime guard: no bypass found; nits on `_zt_inputs` fallback and placeholder ids | 9fc34f2 |
| 5 | FAIL (low/doc): pin misses `hosts[node]` stores, aliased `Output` and early returns; G10 "placeholder zone"; gate-log table broken | FAIL (pin): descriptor/alias/sibling-module tampering keeps the pin green; docs overclaimed the pin; low: placeholder account or zoneName makes program and guard disagree (fails closed). Runtime guard: no bypass found | a7921d5 |

Round 2 outcome: switched to the exact-match model (G10) instead of patching
each hole, because two rounds each found a new bypass of the field-by-field
checks. `dependencies` / `propertyDependencies` are fields of Pulumi's
resource state schema (`ResourceV3`, also read by
`scripts/operator_plan_validation.py`); their presence in a real
`preview --json` step is confirmed at the first enabled preview, and their
absence fails closed.

Round 3 outcome (agreed with the coordinator): document the placeholder limit,
compare `same` steps exactly so the next preview detects a foreign reference,
and pin the program's reference fields with an `ast` test (review-time
protection). Two-phase enable rejected: more operator steps, no gain against a
malicious program that calls the API directly.

Round 5 outcome (final round; coordinator decision): the `ast` pin is
reframed as a best-effort lint against accidental changes, not a security
boundary, because Python indirection cannot be enumerated. Only the cheap
fixes were added (`hosts[node]` and attribute stores, return counts). The
boundaries are the runtime exact-match guard, `same`-step detection on the
next preview and the `contabo-<env>` environment approval of the apply (CODEOWNERS is a merge gate only). The R5 doc findings
(pin wording, `zoneId` wording, gate-log table) are fixed without a sixth
round. Accepted low: with `enabled: true` and a placeholder
`cloudflareAccountId` or `zoneName` the program declares tunnels while the
guard expects none; this fails closed and is documented; both stacks carry
real values.
