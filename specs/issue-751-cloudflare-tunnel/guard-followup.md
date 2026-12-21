# Follow-up: Zero Trust content guard and test-token reach (issue 751)

Source: independent audit of PR #808 at 0012c85 (safe to merge while every
switch is false; two medium issues block `zeroTrust.enabled: true`).

## Decisions

| # | Decision | Reason |
| --- | --- | --- |
| G1 | New guard check `zero-trust` (`check_zero_trust`) on every Zero Trust-typed step of the preview, wired into `preview` after `edge-tls` | The Cloudflare token is account-wide, so the plan itself must be proven to touch only this stack's resources |
| G2 | Every create/update/import carries exactly the expected inputs: tunnel `L-ingress` / `L-host-<node>` with `configSrc: cloudflare`, no `tunnelSecret`; ingress lists equal the program's and no other `config` key; policy `L-admins`, `allow`, one `githubOrganization` include (`VilnaCRM-Org`, committed team and IdP), no exclude/require; app `self_hosted`, domain = name = `kube-<node>.<zone>`, `allowedIdps` = committed IdP, `autoRedirectToIdentity` true, `appLauncherVisible` false, `sessionDuration` `8h`, one policy entry `{id, precedence: 1}`; DNS on the committed zone, expected FQDN, `ttl` 1, proxied CNAME; `accountId` = committed account. Missing, extra or differently typed values and keys fail (`True` is not `1`) | Matches `_zero_trust.py` exactly; anything else needs a reviewed guard change |
| G3 | Identity: a Zero Trust-typed step must be one of the expected (type, top-level name) pairs, a top-level resource of project `contabo-clusters` in this stack's URN segment (`main`/`prod` for the file `main`, `rehearsal`/`test` for `rehearsal`), appear once, and not be a read/external resource or any op other than create/update/import/same (destructive ops are refused by `check_preview`). References are the only non-literal inputs: config `tunnelId`, DNS `content` (`<id>.cfargotunnel.com`), application `policies[0].id`. Each is the real id of its paired expected resource (a `same`/`update`/`import` step, id from `newState`/`oldState` `id` or `outputs.id`), or the unknown placeholder only while the target is created in the same preview, the referring step is a create and its `propertyDependencies` for that input (else `dependencies`) contain the target URN. A missing target, id or dependency fails closed | Mitigates the account-wide test token: a test plan cannot create, update or import a prod resource, nor point one at another stack's policy or tunnel, nor hide a step behind a duplicate name or parent chain. Residual risk: `same` steps are not compared, and Pulumi's preview JSON may not carry `dependencies`; if it does not, a create with unknown references is refused at the first preview |
| G4 | DNS content may be the unknown placeholder only on `create` | The tunnel id is unknown only when the tunnel is created in the same plan |
| G5 | One canonical normalisation: camelCase keys (snake_case accepted), nulls dropped, top-level `__defaults`/`__meta` dropped; two raw keys that normalise to one name (snake/camel twins) at any depth are refused. `contabo_stack.py redact-preview` now keeps a secret/token-named key with the fixed value `[redacted]` (null values dropped) instead of removing it, so CI's `preview.redacted.json` still shows that `tunnelSecret` was set and the guard refuses it as unexpected; the value never survives | Real preview spelling of nested objects is not verified (nothing ran against Cloudflare); a mismatch fails closed at the first preview. Redaction is the D2 fix: dropping the key hid the control in CI |
| G6 | Tokens not narrowed further; documented in docs/cloudflare-access.md "Test token reach and its mitigations" | R2 bucket creation and lifecycle need account-level R2 Write; Tunnel and Access groups exist only at account scope |
| G7 | Owner recommendation: same required reviewer and a `main` deployment-branch rule on both `contabo-test` and `contabo-prod` (both have no branch rule today) | Equal strictness; exact UI steps in the doc |
| G8 | No `CreateNamespace` on the shared add-on ApplicationSet | Templates are gated by `enabled`; first boot creates the namespace with the Secret before the add-on is enabled |
| G9 | WAF entry-point import already covered by docs/cloudflare-edge-tls.md | No change |
| G10 | Exact-match model, derived independently from committed config: the guard builds the complete expected set (type, name, canonical inputs) from `Pulumi.<stack>.yaml` alone (`zeroTrust.enabled` false gives an empty set; a placeholder zone, IdP or team gives tunnels and configs only; nodes with a placeholder import are skipped) and compares every step to it, instead of patching field by field | Two review rounds each found new holes in per-field checks; an exact comparison fails closed on anything unlisted. It does not import `pulumi/clusters/_zero_trust.py` (the guard must not trust the code it checks); a parity unit test keeps both in sync |

## Residual risk

The guard fails closed: if a real preview prints a key the guard does not
expect, the first `zeroTrust.enabled: true` preview reports findings and the
guard is adjusted in a reviewed PR.

## Gate log

| Round | fr-nfr-reviewer | code review (high) | Head |
| --- | --- | --- | --- |
| 1 | FAIL: app policy entry not tied to this stack's policy (inline bypass passes); tunnel config `tunnelId` not checked; docs overstate | FAIL: same two plus unexpected keys ignored (e.g. app `destinations` wildcard); 573 tests, 100% | 6e81da3 |
| 2 | FAIL: duplicate resource names hide steps; `tunnelSecret` removed by CI redaction before the guard | FAIL: duplicate names; `read` steps feed foreign ids; snake/camel key collisions (automated security review also: placeholder not bound to the target) | a2bb77f |

Round 2 outcome: switched to the exact-match model (G10) instead of patching
each hole, because two rounds each found a new bypass of the field-by-field
checks. `dependencies` / `propertyDependencies` are fields of Pulumi's
resource state schema (`ResourceV3`, also read by
`scripts/operator_plan_validation.py`); their presence in a real
`preview --json` step is confirmed at the first enabled preview, and their
absence fails closed.
