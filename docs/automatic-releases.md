# Automatic releases of the website

From a merge of code on `main` of `website` to prod without a person in between. The owner decided on 2026-12-23 to switch
it on **after the launch**. This page has the settings, the way back and the price. Nothing here is switched on yet.

How a release works is in [Service release](service-release.md).

## What happens after a merge of code

| Step | By | Time |
| --- | --- | --- |
| Build, sign and publish | `website` | 5 to 12 minutes on 2026-12-23 |
| Start of `release-pr.yml` | The schedule of GitHub | **Up to about 9 hours** |
| Verify, open the pull request, wait for `release / Release shape`, merge | `release-pr.yml`, one run | A few minutes. The check takes about 90 seconds |
| Canary in test | The cluster | About 10 minutes |
| Start of `promote.yml` | The schedule of GitHub | **Up to about 9 hours** |
| Soak, then the write to `deploy/prod` | `promote.yml`, one run | 2 hours |
| Canary in prod and the verdict | The cluster, `promote.yml` | About 25 minutes |

**So a change can need most of a day.** GitHub drops most of the scheduled runs ([measured](service-release.md#when-the-workflows-run)).
A maintainer who is in a hurry starts the two workflows by hand, and nothing else:

```bash
gh workflow run release-pr.yml -R VilnaCRM-Org/bootstrap-infrastructure
```

```bash
gh workflow run promote.yml -R VilnaCRM-Org/bootstrap-infrastructure
```

### Why the publish does not start the release

`website` would need a credential that can write to bootstrap-infrastructure. The smallest one, `actions: write`, can
also cancel runs, switch workflows off and delete the artifact with the observations. An event of another repository
starts no workflow here. An endpoint that receives a webhook would be a new service that holds such a credential. So
there is no safe way today, and the delay stays.

What would shorten it without a new credential, and is not built: a run of `release-pr.yml` that keeps looking for some
hours, like `promote.yml` does, and a start of `promote.yml` at the end of `release-pr.yml` (`workflow_run`, in the same
repository).

## When releases come close together

| A new release is merged | Result |
| --- | --- |
| During the canary in test | The rollout goes on with the new version. The older one never reaches prod |
| During the soak | The soak starts again with the new release. The older one never reaches prod |
| During a canary in prod | Prod finishes its canary. The new release waits until prod has a verdict |
| After a bad canary in test | It is not held back. If it comes within 20 minutes, the errors of the bad version can abort it too ([why](service-release.md#measure-from-outside)). Release again |

- **A release every two hours or faster means that prod never moves.** Set `RELEASE_AUTO_MERGE` to `false` until the last
  one is in prod.
- **One run of `promote.yml` looks for 3 hours and 30 minutes.** A release that comes late in the soak needs the next run.
  That run starts the 2 hours again when more than 60 minutes lie between the two.
- **A build that started before the last release was merged is not released** ([why](service-release.md#an-image-keeps-the-files-of-the-last-release)).
  With automatic merges this is more frequent. The change waits for the next push to `main`.

## The settings

**Do not start before the launch is finished.** Only an administrator of `website` can do it. The state before was read on
2026-12-23.

`vilna-release` (App `6349156`) may skip the review on `main` of `website`, and nothing else. **Never** add it to the
bypass list of `main: checks` (30324018), `main: history` (30324016) or `main: PR only, no direct push` (29735634). They
keep the required check, and they refuse a direct push. Do not change the rulesets for `release/*`, `deploy/prod` and
`prod/*`.

### 1. Keep code behind a person (recommended, first)

A list of exceptions cannot name files. Without this step the App may merge **every** pull request, not only releases
([below](#what-the-key-of-the-app-can-do)). This ruleset asks for a person for every file but `release.yaml`.

1. Create the team `website-owners` in the organisation with `@Kravalg` as its only member, and give it write access to
   `website`.
2. Create the ruleset. The two exceptions are the ones that `main: checks` has today: `vilnacrm-app` and `@Kravalg`.

```bash
TEAM_ID=$(gh api orgs/VilnaCRM-Org/teams/website-owners --jq .id)
jq -n --argjson team "$TEAM_ID" '{
  name: "main: code needs a person", target: "branch", enforcement: "active",
  conditions: {ref_name: {include: ["refs/heads/main"], exclude: []}},
  bypass_actors: [
    {actor_id: 941231, actor_type: "Integration", bypass_mode: "always"},
    {actor_id: 9444106, actor_type: "User", bypass_mode: "always"}],
  rules: [{type: "pull_request", parameters: {
    required_approving_review_count: 0, dismiss_stale_reviews_on_push: true,
    require_code_owner_review: false, require_last_push_approval: false,
    required_review_thread_resolution: false,
    allowed_merge_methods: ["squash"],
    required_reviewers: [{
      file_patterns: ["**", "!deploy/chart/release.yaml"], minimum_approvals: 1,
      reviewer: {id: $team, type: "Team"}}]}}]
}' | gh api repos/VilnaCRM-Org/website/rulesets --input -
```

3. **Check it before step 2,** because nobody has tried this rule here, and GitHub describes the patterns in two ways. The
   page of an open code pull request must ask for a review of `website-owners`. The page of an open release pull request
   must not. If one of them is wrong, delete the ruleset and stop here.

Way back: delete the ruleset `main: code needs a person`.

### 2. Let the App skip the review

In the settings of `website`: Branches, `main`, "Allow specified actors to bypass required pull requests", add
`vilna-release`. Or as one command, which sends all values, also those that stay:

```bash
gh api -X PATCH repos/VilnaCRM-Org/website/branches/main/protection/required_pull_request_reviews --input - <<'JSON'
{"required_approving_review_count": 1, "dismiss_stale_reviews": true,
 "require_code_owner_reviews": true, "require_last_push_approval": true,
 "bypass_pull_request_allowances": {"users": ["Kravalg"], "teams": [],
   "apps": ["vilnacrm-app", "vilna-release"]}}
JSON
```

Check, before and after. Only the last list may differ:

```bash
gh api repos/VilnaCRM-Org/website/branches/main/protection/required_pull_request_reviews --jq '[.required_approving_review_count, .dismiss_stale_reviews, .require_code_owner_reviews, .require_last_push_approval, [.bypass_pull_request_allowances.users[].login], [.bypass_pull_request_allowances.apps[].slug]]'
```

Way back: the same command with `"apps": ["vilnacrm-app"]`.

### 3. Switch it on

```bash
gh variable set RELEASE_AUTO_MERGE --body true -R VilnaCRM-Org/bootstrap-infrastructure
```

The next release proves it: `vilna-release` has merged it, and the run of `release-pr.yml` is green. That GitHub lets the
App merge without an approval is not tried yet. If it refuses, the run fails after 15 minutes, and a person merges.

Way back, and the first thing to do when something is wrong:

```bash
gh variable set RELEASE_AUTO_MERGE --body false -R VilnaCRM-Org/bootstrap-infrastructure
```

A run that already waits goes on for up to 15 minutes. **Close its pull request to stop it at once.** The next runs leave
a closed one alone.

**If the key may be stolen,** the variable does not help. Do the way back of step 2, delete the key in the settings of the
App, and open a [`hold-prod`](service-release.md#stop-promotions) issue.

## What the key of the App can do

The key is in the environment `release` of bootstrap-infrastructure, which admits only `main`. A thief who has it can,
without any person:

| | Step 2 without step 1 | With step 1 |
| --- | --- | --- |
| Merge a release that our workflow signed and a listed person's merges made | Yes, that is the purpose | Yes |
| Merge other code to `main` of `website` | **Yes: every open pull request with a green `release / Release shape`.** Anybody can open one, and the check passes everything that leaves `release.yaml` alone. No other check is required | No |
| Push to `main` directly, delete or rewrite it | No | No |
| Write `deploy/prod` | Yes, as today, because the App writes it | The same |

Code that gets in that way is built and signed, but it is never released: the [check of the
history](service-release.md#who-may-merge-released-code) accepts from this App only a changed `release.yaml`. It does
harm all the same. It blocks every later release until a person has moved `BASELINES`, and it runs in the workflows of
`main`, close to the signing key and the key of `vilnacrm-app`. **So do step 1.**

Not checked: whether GitHub refuses the App a merge that changes `.github/workflows`, because it has no permission for
workflows.

## How the check could be faked, and what helps

GitHub knows the check only by its name and by the App "GitHub Actions". Every workflow of `website` reports as this App.

| Way | What helps |
| --- | --- |
| A pull request brings its own workflow with a job of the same name | Step 1: the workflow file needs a person |
| Somebody with write access runs a workflow on another branch, which reports the check for any commit | Only a check that another App reports, bound to the number of that App. Its key would lie in bootstrap-infrastructure. Not built, because it is one more key |

The automation does not trust the check. `release-pr.yml` verifies the history, the signatures and the content itself
before it merges exactly that commit, and `promote.yml` does it again before prod. So a faked check can bring a false
record to test, and not to prod.
