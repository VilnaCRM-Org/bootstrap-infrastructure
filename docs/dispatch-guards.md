# Dispatch guards

Every workflow with a `workflow_dispatch` trigger must reject manual runs from
actors outside an explicit allowlist. The shared guard is
`.github/workflows/dispatch-guard.yml` (`workflow_call`).

## Guard contract

- Input `allowlist`: comma-separated GitHub logins; bots are written `name[bot]`.
  Comparison is case-insensitive.
- `github.triggering_actor` and the allowlist reach the shell only through
  `env:`, never through `${{ }}` inside `run:`.
- The job fails when the event is `workflow_dispatch` and the actor is not on
  the list. For every other event (schedule, push, pull_request, ...) it
  succeeds, so non-dispatch triggers are unaffected.
- `permissions: {}`; the guard uses no actions and needs no token.

## How a workflow calls it

The guard is the first job and every other job `needs:` it (directly or
transitively):

```yaml
jobs:
  dispatch-guard:
    name: Dispatch Guard
    permissions: {}
    uses: ./.github/workflows/dispatch-guard.yml
    with:
      allowlist: Kravalg,dmytrocraft
  build:
    needs: dispatch-guard
    # ...
```

`make test-dispatch-guards` (`scripts/workflow_dispatch_inventory.py --check`)
fails when a dispatchable workflow has no such job, the guard is not first, or
any job does not transitively need it, or a job's `if:` uses `always()`, `failure()` or `cancelled()` without also requiring `needs.dispatch-guard.result == 'success'` (such a job would run even when the guard fails). `--format markdown` prints the inventory.

## Re-runs

"Re-run failed jobs" does not re-run a guard job that already succeeded, so a
later job would run with `github.triggering_actor` set to whoever clicked
re-run, unchecked. Every non-guard job in a dispatchable workflow therefore also
carries `github.event_name != 'workflow_dispatch' || github.triggering_actor == github.actor`
in its `if:` (combined as `(<existing>) && (<this>)`), which `github.actor`
(the original dispatcher) keeps true only for the original dispatcher. A
re-run must be done by the original dispatcher, or as a full workflow re-run,
which re-runs the guard. The inventory lint enforces this condition.

## Allowlists

The 12 existing dispatchable workflows use the maintainers `Kravalg,dmytrocraft`
(see `AGENTS.md`).

The org currently uses the single existing App `vilnacrm-app` (bot login
`vilnacrm-app[bot]`) instead of the five separate Apps in the plan. Until those
Apps exist, the bots below are future entries; add `vilnacrm-app[bot]` only where
the App must dispatch. Maintainers are always `Kravalg,dmytrocraft`.

| Future workflow | Allowlist |
| --- | --- |
| `release-pr.yml` | `vilna-release-trigger[bot]` + maintainers |
| `flag-kill.yml` | `vilna-dispatch[bot]`, `vilna-hook-relay[bot]` + maintainers |
| `promote.yml` | maintainers |
| `service-rollback.yml` | maintainers |

Each of these four workflows must call the guard first, and every later job must
`needs:` it.

## Hook-input rule

Hook workflow inputs (`workflow_dispatch` and `workflow_call` inputs) are
passed only through `env:`, are validated against a JSON schema, and are never
interpolated into `run:`:

```yaml
- name: Use input
  env:
    REQUESTED_SHA: ${{ inputs.commit_sha }}
  run: ./scripts/do_something.py "${REQUESTED_SHA}"
```

The inventory script flags `${{ inputs.` and `${{ github.event.inputs.`
inside any `run:` value of a workflow that declares such inputs, and `--check`
fails on them. Known exceptions can be listed as `workflow.yml:job` lines in
`.github/dispatch-input-run-baseline.txt`; they are reported as warnings
instead of failures, and stale entries fail the check. The baseline is
currently empty: no existing workflow violates the rule.
