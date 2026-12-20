# Host doc-impact for finish-pr attempt 1/5 (fix-brief-6)

`docs/contabo-provider.md` is host-owned this round, so this is a note for
the host to apply rather than a direct edit.

## `docs/contabo-provider.md` lines 264-266

Current text:

> `apply-run` re-verifies the encrypted plan's SHA-256, decrypts it and runs
> `pulumi up --plan` on exactly that plan. Its GitHub token is mapped on the
> artifact download step only.

This is now incomplete after fix-brief-6 item 3 (an apply-run safety
finding). `apply-run` gained two more things before `up`:

1. A new first, credential-free step re-verifies (again, with a fresh API
   read, reusing `contabo_stack.py verify-dispatch`) that the PR is still
   open, same-repository and at the dispatched head SHA, before any secret
   step runs. A closed, merged or updated PR refuses the apply here, not
   only at `apply-plan`/`verify`.
2. In the credentialed step, right after `pulumi login` and immediately
   before `pulumi up --plan`, it re-runs `discover` and the full `check`
   (product, duplicate-server, inventory cap) against the hash-verified
   redacted preview, with `--operation up`. Any finding stops before `up`.

So its GitHub token is now mapped on **two** credential-free steps (the PR
re-check and the plan-artifact download), never the credentialed step.
Suggested replacement text:

> `apply-run` first re-verifies, credential-free and before any secret,
> that the PR is still open, same-repository and at the dispatched head SHA
> (`contabo_stack.py verify-dispatch` again). It then re-verifies the
> encrypted plan's SHA-256, decrypts it, logs in, and — right before
> `pulumi up --plan` — re-runs `discover` and the full `check` (product,
> duplicate-server, inventory cap) against the hash-verified redacted
> preview; any finding stops before `up`. Its GitHub token is mapped only on
> the two credential-free steps (the PR re-check and the plan-artifact
> download), never on the credentialed step.

No other doc impact found for this attempt: the `pulumi install`-only SDK
generation (item 1, no more `package add`) and the 4-server inventory cap
regardless of name (item 7) were already described in the committed doc
ahead of this round's code, so nothing else to update there.
