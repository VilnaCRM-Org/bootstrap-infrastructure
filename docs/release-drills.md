# Release drills

Three drills prove what the settings only promise: the cluster aborts a bad version, a newer release replaces a running
canary, and a rollback ends a canary in prod. A short check proves that no person can move `deploy/prod`.
The drills are steps 17 and 25 of the [release order](service-release.md#owner-steps). Write the results into the
[website prod record](website-prod-record.md#drills).

**None has run yet.** Times marked "expected" come from the settings and from the runs of 2026-12-23.

| Drill | Where | When | Time |
| --- | --- | --- | --- |
| [1. A bad version](#drill-1-a-bad-version) | Test | Any time | About 1 hour with all builds, 10 minutes of it with the bad version |
| [2. A newer release during a canary](#drill-2-a-newer-release-during-a-canary) | Test | At least 20 minutes after the abort of drill 1 | About 25 minutes |
| [3. Rollback during a canary](#drill-3-rollback-during-a-canary) | Prod | At the next release | About 15 minutes, after the two hours in test |

All `gh` commands need a maintainer. `BI` and `WEB` stand for the two repositories:

```bash
BI=VilnaCRM-Org/bootstrap-infrastructure WEB=VilnaCRM-Org/website
```

**State.** The website is live in prod since 2026-12-23, so `deploy/prod` exists and its first release is healthy. All
drills can run now. The next release that test serves for two hours goes to prod by itself, with nobody measuring. So the
owner opens a hold **before the next release pull request is merged**, and closes it at the start of drill 3:

```bash
gh issue create -R "$WEB" --label hold-prod --title "Hold prod until drill 3" --body "See docs/release-drills.md of bootstrap-infrastructure."
```

The best order is the check of the branch, drill 1, drill 2, and drill 3 with the good release that drill 2 leaves in test.
Drills 1 and 2 do not touch prod.

## Check: a person cannot move `deploy/prod`

An owner runs this once, because an owner has the most rights. It tries to add an empty commit with the files that
`deploy/prod` already has:

```bash
HEAD=$(gh api "repos/$WEB/git/ref/heads/deploy/prod" --jq .object.sha)
TREE=$(gh api "repos/$WEB/git/commits/$HEAD" --jq .tree.sha)
NEW=$(gh api "repos/$WEB/git/commits" -f message="Drill: must be refused" -f tree="$TREE" -f "parents[]=$HEAD" --jq .sha)
gh api -X PATCH "repos/$WEB/git/refs/heads/deploy/prod" -f sha="$NEW"
```

The last command must fail with `Repository rule violations found`. If it succeeds, prod still serves the same release,
because the files are the same. Then open a `hold-prod` issue as above, and repair the ruleset "deploy/prod: only the
release App". The new commit has no tag and no verdict yet, and it does not change the release file, so the automation reads
the record of its parent. Keep the hold until Claude has checked how the next promotion treats it.

## Drill 1: a bad version

### The bad version

It differs from a good one only in `deploy/chart/values-test.yaml` of `website`. Its liveness probe asks for a path that
does not exist, so Kubernetes restarts the container 2 to 4 minutes after its start, and then about every 4 minutes. The site itself is good, so
`/version.json` still names the commit and the drill can be measured. The pull request adds this below
`priorityClassName: vilna-test`:

```yaml
  # DRILL (docs/release-drills.md of bootstrap-infrastructure). Revert it right after the drill.
  probes:
    liveness:
      path: /drill-no-such-path
      periodSeconds: 120
      failureThreshold: 2
```

- **Why the analysis catches it.** The check `restarts` allows no restart. It looks first 5 minutes after the canary has
  its weight, and the container has restarted once by then. While it restarts, the canary answers nothing for some
  seconds, so the check of the errors can fail too.
- **Why it cannot hurt prod.** Three things stand between:
  1. The change is in the values of test only. In prod the same release runs with the normal probe. Rendered on 2026-12-23:
     test gets the drill probe, prod keeps `/health` every 10 seconds.
  2. A promotion needs test to serve the release alone for two hours. An aborted canary never does.
  3. If the cluster does **not** abort it and test serves it alone, the analysis is broken. Then stop every promotion at
     once with an issue that has the label `hold-prod`:

     ```bash
     gh issue create -R "$WEB" --label hold-prod --title "Drill: the analysis let a bad version pass" --body "See docs/release-drills.md of bootstrap-infrastructure."
     ```

     Go on with drill 1, step 5. Only the owner lifts the hold, after the analysis is repaired.

Do not use a version that breaks the site for the drill, for example a wrong `/layout/runtime-config.js`. Such a pod never
gets ready, so it gets no request and the analysis never starts.

### Steps

Start only when test serves the release that `main` names, alone, and no promotion is wanted in the next hours.

| # | Who | Do | Must be seen |
| --- | --- | --- | --- |
| 1 | Owner | Merge the drill pull request in `website`, by hand and without auto-merge. Merge nothing else until step 4 | `publish.yml` is green after 6 to 12 minutes |
| 2 | Owner | `gh workflow run release-pr.yml -R "$BI" -f service=website` | After about 2 minutes a release pull request names the drill commit |
| 3 | Claude, then owner | Claude starts `make measure-site HOST=vilnacrmtest.com UNTIL_SETTLED=1`. Then the owner merges the release pull request | A second version answers after 1 to 4 minutes. It gets half of the requests, and disappears 5 to 7 minutes later (expected). The measurement ends 5 minutes after that |
| 4 | Owner | Right after step 3 begins, merge the revert of the drill pull request, and after it one more small finished pull request. **Not before the merge of step 3,** or both images are built on the wrong release | Two green runs of `publish.yml`. Note both commits: the revert is the good version **A**, the other one **B** |
| 5 | All | Wait until 20 minutes have passed since the last answer of the bad version | |

**What to read in the report**

- First and last answer of the bad version: the time that the cluster needed.
- The last line must be the old version with 100 %. If it is the bad one, see above.
- Bad answers: some 503 at the restarts are expected. They are the reason for the 20 minutes.

**If the canary does not end** (the live line still shows half and half 15 minutes after it began), the analysis got no
metrics and is paused. That is a finding too. Nobody can end it without kube credentials, except with step 6, the next
release.

**Side effects.** The status page shows the Rollout as Degraded until drill 2. `CanaryNeedsAttention` can fire, and
`promote.yml` fails when test does not serve the release 75 minutes after its merge. The two hours of a good release start
again. A probe from outside that meets a restart can open an issue; it closes it again itself.

## Drill 2: a newer release during a canary

It also ends drill 1 on a good version, so never leave it out. Before it, `main` names the bad release and test still
serves the one before.

| # | Who | Do | Must be seen |
| --- | --- | --- | --- |
| 6 | Owner | Close a release pull request of B, if the schedule has opened one. It would block step 8. Then `gh workflow run release-pr.yml -R "$BI" -f service=website -f source-sha=<commit A>` | A release pull request names A |
| 7 | Claude, then owner | Claude starts `make measure-site HOST=vilnacrmtest.com UNTIL_SETTLED=1`. Then the owner merges the release pull request of A | |
| 8 | Owner | **At once** `gh workflow run release-pr.yml -R "$BI" -f service=website -f source-sha=<commit B> -f allow-stale-predecessor=true` | After about 2 minutes a release pull request names B, with a warning about the last release |
| 9 | Owner | Merge it as soon as the live line shows A with about half of the requests, and before A has been there for 6 minutes. After about 10 minutes the canary is finished, and the commit needs up to 3 to arrive. Later it is a normal release and not this drill | A disappears less than 3 minutes after the merge. B gets half of the requests, and after about 10 minutes all |
| 10 | Owner | Merge no release for a little over two hours. Start `gh workflow run promote.yml -R "$BI"` | Test serves B alone. The run promotes nothing while the hold is open |

`allow-stale-predecessor` is right here. B was built before the release of A, so it lacks the files of A, which only test
served, for some minutes. It has the files of the releases before.

**What to read.** The time of the merge, and the last answer of A in the report:

```bash
gh pr view <number> -R "$WEB" --json mergedAt
```

The difference must be under 180 seconds ([How fast a release arrives](platform-tenancy.md#how-fast-a-release-arrives)).
This is the same way through Argo CD that a rollback takes in prod. One drill gives one number. The time from the merge to
the first answer of the new version, in the report of every normal release, gives more.

If B is aborted although it is good, the 20 minutes were too short. Release again.

## Drill 3: rollback during a canary

The first release in prod had no canary, so this needs the next one, which is B if the drills in test came first.
Both versions are good, so visitors see no difference.

**Know the price:** the release that is rolled back never returns to prod. The next newer one can, after its two hours.
Choose a release that can wait.

**Do not miss it.** Any scheduled run of `promote.yml` can promote the release, with nobody measuring. The hold from the top
of this page stops that:

- The owner closes it for step 1, **but only if it has no comment about a failed deployment.** The watch writes there
  instead of opening a second issue.
- While it is open nothing counts the two hours. So they begin again at step 1: start it a little over two hours before the
  drill.

| # | Who | Do | Must be seen |
| --- | --- | --- | --- |
| 1 | Owner | Close the `hold-prod` issue, then `gh workflow run promote.yml -R "$BI"`, when test serves the release alone. It waits through the two hours by itself | The log of the run says that only time is missing |
| 2 | Claude, then owner | When the job `Deploy the release to prod` starts, Claude starts `make measure-site HOST=vilnacrm.com UNTIL_SETTLED=1` | A second version answers within 1 to 4 minutes, with 25 % of the requests, and with 50 % about 10 minutes later |
| 3 | Owner | While it has 25 %: `gh workflow run service-rollback.yml -R "$BI"`, without a tag | The run says which release replaced which. The new version disappears less than 3 minutes after the commit |
| 4 | Owner | `gh workflow run promote.yml -R "$BI"` | The job `watch` calls the rollback healthy after about 10 to 12 minutes, because the watch of the replaced release ends first |

**What to read.** The time of the rollback commit, and the last answer of the new version in the report:

```bash
gh api "repos/$WEB/commits/deploy%2Fprod" --jq .commit.committer.date
```

The run of step 1 still watches the release that was replaced. It ends green with `moved on`, and opens no `hold-prod`
issue.

**If the new version still answers 5 minutes after the commit,** go on measuring and look at the summary of the job
`watch`. Both versions are good, so there is no need to hurry.

This does not measure a rollback after a finished canary. That one runs all canary steps again, about 11 to 22 minutes
(estimate).
