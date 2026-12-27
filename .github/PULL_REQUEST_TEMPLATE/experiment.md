# Experiment

<!-- Use it with ?template=experiment.md at the end of the address of a new pull request. -->
<!-- The rules are in docs/experiments.md of bootstrap-infrastructure. -->

Issue:

Flag, for example `website.new-hero`:

Environment:

## The experiment

The same values as in the block `experiment` of `deploy/flags/<env>.yaml`.

| Field | Value |
| --- | --- |
| `owner` | |
| `hypothesis` | |
| `metrics` | |
| `guardrails` | |
| `killCondition` | |
| `control` | |
| `startDate` | |
| `maximumDurationDays` | |

## Steps

Which step is live now, and which one comes next:

## Checklist

- [ ] `flags / Flags lint` is green.
- [ ] Every query in `guardrails` was run once and returns nothing today.
- [ ] A session with `qa` set to true shows every variant.
- [ ] The code works when the flag service does not answer. It then shows `control`.
- [ ] The issue says who decides at the end date, and how the flag leaves the code.
