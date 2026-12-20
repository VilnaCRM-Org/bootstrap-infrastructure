# Host doc-impact for finish-pr attempt 2/5 (fix-brief-7)

`docs/contabo-provider.md` is host-owned this round, so this is a note for
the host to apply rather than a direct edit.

## `docs/contabo-provider.md` line 114 (P5 row, `Guard` column)

Current text:

> No code path cancels. The API client is `GET`-only (unit test). `protect`
> plus `retain_on_delete` keep the server even if state is removed. For
> `up`, `check` refuses an instance `create` whose name or displayName
> equals a live server's displayName from `discover`, and refuses any
> `create` when the live account inventory plus the creates would exceed
> the 4-server cap, so lost or tampered state cannot order a duplicate, even
> for a server that was renamed.

This is now incomplete: a renamed live server defeats the name check, and a
renamed server alone does not always push the total over the 4-server cap
(CodeRabbit finding — example: a live `main-1` import plus a renamed former
`main-2`, with creates proposed for `main-2` and `main-3`, totals exactly 4).
`check_duplicate_servers` gained a third guard, by durable instance id, that
catches exactly this gap. Suggested replacement text:

> No code path cancels. The API client is `GET`-only (unit test). `protect`
> plus `retain_on_delete` keep the server even if state is removed. For
> `up`, `check` refuses an instance `create` whose name or displayName
> equals a live server's displayName from `discover`; refuses any `create`
> while any live instance id is not declared as an `importId` in either
> committed stack file, naming the unaccounted id(s); and refuses any
> `create` when the live account inventory plus the creates would exceed
> the 4-server cap. Together these stop a lost, tampered **or renamed**
> live server from ever being treated as a fresh create.

## `docs/contabo-provider.md` lines 168-177 (step 3 of "Import procedure")

Current text ends with:

> The guard refuses a `create` in place of an import, a `create` whose name
> matches a live server, more creates than allowed, any delete or replace,
> any step for a resource type outside the Instance/Firewall/Pulumi-stack/
> provider allowlist, and a non-empty `existingInstanceId` on an Instance
> step: servers are adopted only through the committed `importId`.

Add one more refusal reason to that list, since it is now also enforced at
preview-adjacent `check --operation up` time (the same guard the `main`
preview in this step relies on): a `create` is also refused outright
whenever any live instance's id has not been recorded as an `importId` in
`Pulumi.main.yaml` or `Pulumi.rehearsal.yaml` — so a server must be
imported (its id committed) before any further creates for that stack are
allowed, not just named correctly. Suggested insertion, after
"...a non-empty `existingInstanceId` on an Instance step":

> ...and any `create` while a live instance's id is not yet recorded as an
> `importId` in the committed stack config (import it first): servers are
> adopted only through the committed `importId`.

No other doc impact found for this attempt: the three-script test/coverage
command, `ruff`, `ty`, `bandit`, `yamllint` and
`workflow_dispatch_inventory.py --check` all pass unchanged, since no
workflow or YAML file changed in this round.
