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
    if: github.event_name != 'workflow_dispatch' || github.triggering_actor == github.actor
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
(the original dispatcher) keeps true only for the original dispatcher. GitHub
keeps `github.actor` on every re-run, so only the original dispatcher can
re-run, either failed jobs or the full workflow. If another allowlisted
maintainer takes over, they must start a new dispatch: a full re-run by them
passes the guard but skips every later job. The inventory lint enforces this
condition.

## What a green inventory promises

`make test-dispatch-guards` (`--check`) covers `.github/workflows/*.yml` and
`*.yaml` (extend with `--extra-workflow PATH...` for staged templates). For every workflow with
`workflow_dispatch` it promises:

- a job using `dispatch-guard.yml` exists, is the first job, and has no `needs`;
- every other job transitively needs it, and its `if:` has the re-run condition
  as a top-level `&&` conjunct (`&&` split outside parentheses and quotes, so
  `x || <condition>` does not count);
- a job whose `if:` uses `always()`, `failure()`, `cancelled()` or `success()`
  lists the guard as a direct `needs` entry and has
  `needs.<guard>.result == 'success'` as a top-level conjunct;
- no `run:` value reads inputs through `${{ inputs... }}`, `github.event.inputs`,
  or bracket access such as `github.event['inputs']` (baseline aside).

It does not promise: that the allowlist is correct, that the guard workflow
itself is unmodified, that expressions are semantically equivalent beyond the
conjunct rules (for example a condition made false elsewhere), that reusable
or called workflows are guarded, or that GitHub honours the condition at
runtime. Workflow-level `concurrency` admits a dispatch to a queue before the guard
decides, so a non-allowlisted dispatch can displace a pending run in a shared
group before failing. Either put `concurrency` with `cancel-in-progress: true` on
the guarded job, as the template-sync workflows do, or, for a workflow-level
group shared with scheduled, push or pull request runs, isolate manual dispatches
in their own group, for example
`${{ github.event_name == 'workflow_dispatch' && format('dispatch-{0}', github.run_id) || github.ref }}`
(as `nightly-quality.yml` does), so a rejected
dispatch never cancels running work.

## Allowlists

All existing dispatchable workflows, `release-pr.yml`, `promote.yml` and `service-rollback.yml` among them, use the maintainers `Kravalg,dmytrocraft`
(see `AGENTS.md`).

The end of every `release-pr.yml` run starts `promote.yml`, also when the guard has refused that run. So anybody who may
dispatch a workflow can cause a start of `promote.yml`. It is only a start: that run uses the code of `main` and checks
every gate.

`qa-finding.yml` also admits `vilna-hook-relay[bot]`. That App does not exist yet. An App of somebody else with this name
could not start the workflow, because only the owner installs an App here. The workflow is off by default ([QA hooks](qa-hooks.md)).

Of the separate Apps in the plan only `vilna-release` exists, and it dispatches
nothing. No guard admits `vilnacrm-app[bot]`,
because its key can still be read in several repositories (#370). Maintainers are always `Kravalg,dmytrocraft`.

`flag-kill.yml` admits `vilna-dispatch[bot]` and `vilna-hook-relay[bot]` with the maintainers. Neither App exists yet, and the workflow
is off by default ([Experiments](experiments.md#kill-an-experiment)).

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

The inventory script flags any reference to the inputs context (`inputs.x`,
`github.event.inputs`, `github['event']['inputs']`, or `.inputs` on any base other than
`env`, `vars`, `matrix` or step/job outputs, or any bracket access whose key is
not a single string literal, an integer or `*`, such as
`github.event[format('in{0}', 'puts')]`, because a computed key cannot be proven
safe) inside any `run:` value of a workflow that declares such inputs, and `--check`
fails on them. Known exceptions can be listed as `workflow.yml:job` lines (files in
`.github/workflows/`) or `repo/relative/path.yml:job` lines (staged
`--extra-workflow` files; a file at the repository root is `./name.yml:job`) in
`.github/dispatch-input-run-baseline.txt`; they are reported as warnings
instead of failures, and stale entries fail the check. The baseline is
currently empty: no existing workflow violates the rule.
