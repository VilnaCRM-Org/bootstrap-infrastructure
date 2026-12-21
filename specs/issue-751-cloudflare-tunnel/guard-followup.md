# Follow-up: Zero Trust content guard and test-token reach (issue 751)

Source: independent audit of PR #808 at 0012c85 (safe to merge while every
switch is false; two medium issues block `zeroTrust.enabled: true`).

## Decisions

| # | Decision | Reason |
| --- | --- | --- |
| G1 | New guard check `zero-trust` (`check_zero_trust`) on every create, update and import step of the five Zero Trust types, run by `preview` next to `edge-tls` | An allowlisted type with only protect/retain checks let a bypass policy, an empty app policy list, an extra ingress or a foreign zone through |
| G2 | Exact shapes: tunnel `L-ingress` / `L-host-<node>` with `configSrc: cloudflare` and no `tunnelSecret`; ingress lists equal to the program's; policy `L-admins`, `allow`, one `githubOrganization` include (`VilnaCRM-Org`, committed team and IdP), no exclude/require; app `self_hosted`, domain = name = `kube-<node>.<zone>`, `allowedIdps` = committed IdP, exactly one policy; DNS on the committed zone with the expected FQDN; `accountId` = committed account | Matches `_zero_trust.py` exactly; anything else needs a reviewed guard change |
| G3 | Names must belong to the previewed stack and its declared nodes | Mitigates the account-wide test token: a test plan cannot create, update or import a prod tunnel, policy, app or record |
| G4 | DNS content may be the unknown placeholder only on `create` | The tunnel id is unknown only when the tunnel is created in the same plan |
| G5 | Nested keys accepted in camelCase or snake_case, nulls dropped | Real preview spelling of nested objects is not verified (nothing ran against Cloudflare); a mismatch fails closed at the first preview |
| G6 | Tokens not narrowed further; documented in docs/cloudflare-access.md "Test token reach and its mitigations" | R2 bucket creation and lifecycle need account-level R2 Write; Tunnel and Access groups exist only at account scope |
| G7 | Owner recommendation: same required reviewer and a `main` deployment-branch rule on both `contabo-test` and `contabo-prod` (both have no branch rule today) | Equal strictness; exact UI steps in the doc |
| G8 | No `CreateNamespace` on the shared add-on ApplicationSet | Templates are gated by `enabled`; first boot creates the namespace with the Secret before the add-on is enabled |
| G9 | WAF entry-point import already covered by docs/cloudflare-edge-tls.md | No change |

## Residual risk

The guard fails closed: if a real preview prints a key the guard does not
expect, the first `zeroTrust.enabled: true` preview reports findings and the
guard is adjusted in a reviewed PR.

## Gate log

| Round | fr-nfr-reviewer | code review (high) | Head |
| --- | --- | --- | --- |
