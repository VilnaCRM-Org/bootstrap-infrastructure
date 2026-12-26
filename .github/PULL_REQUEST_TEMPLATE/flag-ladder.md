# Flag ladder

<!-- Use it with ?template=flag-ladder.md at the end of the address of a new pull request. -->
<!-- The steps are in docs/feature-flags.md of bootstrap-infrastructure, "Expose a feature". -->
<!-- An experiment has its own template: experiment.md. -->

Issue:

Flag, for example `website.new-search`:

Environment:

## Steps

Delete the lines that this pull request does not have. Leave out no step in between.

| Share of the visitors | Starts at (UTC) |
| --- | --- |
| QA only | with the merge |
| 1 % | |
| 5 % | |
| 25 % | |
| 50 % | |
| 100 % | |

Who looks at the numbers before each step, and at which ones:

## Checklist

- [ ] `flags / Flags lint` is green.
- [ ] The service that calls the flag asks it with a stable user key, so a person keeps the answer from step to step.
- [ ] The code works when the flag service does not answer. It then does what it did before.
- [ ] A session with `qa` set to true shows the new behaviour, and QA has tested it.
- [ ] Above 5 percent: the service has a signed availability record.
- [ ] The issue says when the flag leaves the code.
