# Progress and phase gates of the Kubernetes migration

The migration plan of issue 307 has 408 stories: 404 in the phases P0 to P5 and 4 for the roadmap, which
[left this migration](../specs/issue-307-k8s-native-platform/owner-decisions.md#custom-fields-leave-this-migration). Three scripts say how far it
is and what is missing. They read files of this repository and change nothing on GitHub, except
`story_register.py close --run`.

| Question | Command | Data in `specs/issue-307-k8s-native-platform/` |
| --- | --- | --- |
| How far is each epic? | `uv run python scripts/story_register.py percentages` | `story-register.json` |
| May a phase end? | `uv run python scripts/phase_gate.py phase P1` | `phase-gates.json` |
| Does a phase hold a story back? | `uv run python scripts/phase_gate.py story S5.1` | the same |
| What does the parity sign-off need? | `uv run python scripts/phase_gate.py parity` | `parity-matrix.md` |
| Which old issues close, move or merge? | `uv run python scripts/backlog_triage.py check --live` | `backlog-triage.json` |

A gate that is blocked ends with exit code 1 and names every missing item. These stories are
always free:

- the website milestone (M-WEB), because no item outside of it may block it;
- the stories of the roadmap, which have no phase;
- a story that does an item of a gate (`doneBy`), or the two would wait for each other.

The gate of a story does not look at its own "Depends on" line.

## When a story moves on

1. Change its line in `story-register.json`: `state`, `evidence`, `paths`, `pullRequests` and
   `missing`. The states are `done`, `merged_with_rest`, `in_open_pull_request`, `not_started` and
   `dropped`. `done` means that every criterion is met on `main`, or that a recorded decision
   moved or changed it.
2. Run `uv run python scripts/story_register.py check --paths`. With `--clones DIR` it also looks
   for the paths in clones of the other repositories.
3. Write the pages again. A unit test fails when a page does not match its data:

   ```bash
   uv run python scripts/story_register.py write
   ```

   ```bash
   uv run python scripts/phase_gate.py write
   ```

   ```bash
   uv run python scripts/backlog_triage.py write
   ```

`issueOpen` follows the issue on GitHub. An issue that was closed after a check against `main` makes its story `done`; the closing
comment is the evidence. The issue of a dropped story closes as "not planned": the story stays `dropped`, only `issueOpen` becomes `false`. After a merge, look for texts that still name the pull request as open, also in `phase-gates.json`,
`p0-records.md` and `backlog-triage.json`.

## When a phase ends

1. Write the link to the evidence of each item into its `record` in `phase-gates.json`. An item
   with `null` needs no record of its own, only its stories; when one of them was dropped, it does.
   P1 needs 72 hours and P4 seven days without a breach: write `from`, `to` and every breach into
   the `window` of the item, like `2027-01-02T10:00 Argo CD was down`. After a breach, set a new
   `from`; the old breach stays in the list.
   Write all times in UTC and without an offset.
2. Run the gate of the phase until only the signature is missing.
3. The owner signs in a comment of the exit story. Write them into `signature`, like
   `Name, 2027-01-31, https://…`.

## Closing issues

Only a person closes issues. This prints the commands and closes nothing:

```bash
uv run python scripts/story_register.py close
```

This closes the issue of one story. Afterwards set its `issueOpen` to `false` and write the page
again:

```bash
uv run python scripts/story_register.py close S7.3 --run
```

## Pages

- [Progress, issues to close, stories to drop](../specs/issue-307-k8s-native-platform/owner-lists.md)
- [Phases with their checklists](../specs/issue-307-k8s-native-platform/phase-checklists.md)
- [Exit records](../specs/issue-307-k8s-native-platform/exit-records.md)
- [Clean-up list of old issues and pull requests](../specs/issue-307-k8s-native-platform/clean-up-list.md)
- [Records of the last P0 stories](../specs/issue-307-k8s-native-platform/p0-records.md)
