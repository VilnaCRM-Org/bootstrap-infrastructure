# Automatic releases of the website and the CRM

From a merge of code on `main` of a service to prod without a person in between. The owner decided it on 2026-12-23 for
`website`, to switch on **after the launch**, and on 2026-12-24 for `crm` too. This page has the settings, the way back and the price. Nothing here is switched on yet.

How a release works is in [Service release](service-release.md).

## One service cannot release for the other

`RELEASE_AUTO_MERGE` is one switch for both services. Everything else is separate:

| Part | Per service |
| --- | --- |
| Run of `release-pr.yml` | One run looks for one service: the first schedule is `website`, the second one `crm`, and a manual start names it (`website` without a choice). A release, a refusal or an open pull request of one never ends the look for the other |
| Release file and publish run | `deploy/chart/release.yaml` and the runs of `publish.yml` in the repository of the service |
| Lists of trust | `MERGERS` and `BASELINES` in `scripts/_release_origin.py` have an entry for each service. A service without one is refused |
| Key | The token of a run is limited to the repository of its service |
| Start of `promote.yml` | The end of a run for `crm` starts a promotion run for `crm`, on `CRM_PROMOTION_AUTOMATION_ENABLED`; the same for `user-service`, on `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` |

**The App merges only where the rules protect it.** Before each merge `release-pr.yml` reads the active rules of the service.
It refuses the merge when one of these is missing: the rules of `main`, the required check `release / Release shape` from
GitHub Actions, the review of code by a person ([step 1](#1-keep-code-behind-a-person)), the rules of `release/*` or those
of `deploy/prod`. It also refuses when the App may bypass any
ruleset of `main`, or when GitHub does not say so for the App. That GitHub says it for the token of an App is not tried yet;
if not, nothing is merged automatically. The exceptions of the classic protection are not checked. The run is then red, and
the release pull request stays open for a person. Without the installation of the App on a service there is no token for it,
so nothing is opened or merged there.

**`crm` is not ready.** The ruleset `main: code needs a person` and the exception of the App in the classic protection are
missing there. Do the settings below for it after step 9 of the [CRM launch](crm-launch.md), before or after those of `website`.

## What happens after a merge of code

| Step | By | Time |
| --- | --- | --- |
| Build, sign and publish | The service, here `website` | 5 to 12 minutes on 2026-12-23 |
| `release-pr.yml` finds the build | A run that looks every 10 minutes for 5 hours | Up to 10 minutes while such a run looks; otherwise until GitHub starts the next one |
| Verify, open the pull request, wait for `release / Release shape`, merge | `release-pr.yml`, one run | A few minutes. The check takes about 90 seconds |
| Canary in test | The cluster | About 10 minutes |
| Start of `promote.yml` | The end of that run of `release-pr.yml` | Seconds, or after the run of `promote.yml` that still works |
| Soak, then the write to `deploy/prod` | `promote.yml`, one run | 2 hours |
| Canary in prod and the verdict | The cluster, `promote.yml` | About 25 minutes |

**So a change needs about 3 hours when a run is looking.** GitHub drops most of the scheduled runs
([measured](service-release.md#when-the-workflows-run)), so it is not certain that one is:

- A run looks for 5 hours. A scheduled run that starts meanwhile waits and takes over. On 2026-12-22 and 23 the starts were
  about 4 to 7.5 hours apart, so gaps of up to 2.5 hours were left. GitHub promises no upper limit.
- **A run ends when it has found a release.** The next change waits for the next scheduled start, unless a run is waiting.
- **A release pull request that waits for a person, or that somebody has closed, ends every look at once.** After you close
  one and a newer build is there, start the workflow by hand.
- A run that looks uses the code of its start. Not checked: when GitHub reads the switches for a run that already waits.

A maintainer who is in a hurry starts one workflow by hand. It looks once, does not wait for the run that looks, and
starts `promote.yml` at its end:

```bash
gh workflow run release-pr.yml -R VilnaCRM-Org/bootstrap-infrastructure -f service=website
```

### Why the publish does not start the release

A service would need a credential that can write to bootstrap-infrastructure. The smallest one, `actions: write`, can
also cancel runs, switch workflows off and delete the artifact with the observations. An event of another repository
starts no workflow here. An endpoint that receives a webhook would be a new service that holds such a credential. So the
release side looks for new builds itself, and no repository gets a key for the other one.

**The start of `promote.yml` is safe without a key.** GitHub starts it in the same repository when `release-pr.yml` ends
(`workflow_run`). It takes only the start from there, uses the code of `main` and checks every gate again. A pull request
that brings a workflow with the same name starts nothing.

## When releases come close together

| A new release is merged | Result |
| --- | --- |
| During the canary in test | The rollout goes on with the new version. The older one never reaches prod |
| During the soak | The soak starts again with the new release. The older one never reaches prod |
| During a canary in prod | Prod finishes its canary. `promote.yml` does not wait for the verdict but ends, so the new release needs another start of it, and a new soak if more than 60 minutes have passed |
| After a bad canary in test | It is not held back. If it comes within 20 minutes, the errors of the bad version can abort it too ([why](service-release.md#measure-from-outside)). Release again |

- **A release every two hours or faster means that prod never moves.** Set `RELEASE_AUTO_MERGE` to `false` until the last
  one is in prod.
- **One run of `promote.yml` looks for 3 hours and 30 minutes.** A release that comes late in the soak needs the next run.
  That run starts the 2 hours again when more than 60 minutes lie between the two.
- **A release pull request can stay behind `main`.** Not checked: GitHub may refuse its merge when `main` has moved
  meanwhile, because the classic protection asks for an up-to-date branch. Then the run fails after 15 minutes. The next
  published commit replaces the pull request; or close it and start **Release PR** with `service` and `source-sha`.
- **A build that started before the last release was merged is not released** ([why](service-release.md#an-image-keeps-the-files-of-the-last-release)).
  With automatic merges this is more frequent. The change waits for the next push to `main`.

## The settings

**For `website` do not start before its launch is finished, for `crm` not before step 9 of its [launch](crm-launch.md).** Only an administrator of the service can do it. Do steps 1 and 2
once for each service; step 3 counts for both. Every command uses this variable, so set it first:

```bash
SERVICE=website
```

The numbers of rulesets and the state before are those of `website`, read on 2026-12-23. For `crm` use the rulesets that
steps 3 and 4 of its launch create.

`vilna-release` (App `6349156`) may skip the review on `main` of the service, and nothing else. **Never** add it to the
bypass list of `main: checks` (30324018), `main: history` (30324016) or `main: PR only, no direct push` (29735634). They
keep the required check, and they refuse a direct push. Do not change the rulesets for `release/*`, `deploy/prod` and
`prod/*`.

### 1. Keep code behind a person

**Do step 2 only when this step is done and checked.** A list of exceptions cannot name files. Without this step the key
of the App can bring any code to prod ([below](#what-the-key-of-the-app-can-do)). This ruleset asks
for a person for every file but `release.yaml`. For code, everybody but `@Kravalg` and `vilnacrm-app` then needs the
approval of `@Kravalg`, other administrators too.

1. Create the team `website-owners` (for the CRM `crm-owners`) in the organisation with `@Kravalg` as its only member, and
   give it write access to the service.
2. Create the ruleset. The two exceptions are the ones that `main: checks` has today: `vilnacrm-app` and `@Kravalg`.

```bash
TEAM_ID=$(gh api "orgs/VilnaCRM-Org/teams/$SERVICE-owners" --jq .id)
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
      file_patterns: ["*", ".*", "**", "**/*", "**/.*", ".*/**", ".*/**/*", ".*/.*",
        "**/.*/**", "**/.*/**/*", "**/.*/.*", "**/.*/**/.*", "!deploy/chart/release.yaml"],
      minimum_approvals: 1,
      reviewer: {id: $team, type: "Team"}}]}}]
}' | gh api "repos/VilnaCRM-Org/$SERVICE/rulesets" --input -
```

3. **Check it before step 2.** Nobody has tried this rule here, and GitHub describes the patterns in two ways: like
   `.gitignore`, and like `fnmatch`. In the second one `**` alone would miss most folders. So look at the pages of open
   pull requests, and note each result:

   | A pull request that changes only | Must ask for a review of the team |
   | --- | --- |
   | Files in `.github/workflows/`, for example website#574 | Yes |
   | One file deep in a folder, for example `src/features/...` (open one for this if there is none) | Yes |
   | A file at the top, for example `package.json` | Yes |
   | `deploy/chart/values.yaml` | Yes |
   | `deploy/chart/release.yaml`, a release pull request | No |

   If one of them is wrong, delete the ruleset and stop. Then a person goes on merging the releases.

The kill of an experiment needs two more exceptions, for the flag files. Add them only as
[Experiments](experiments.md#switch-it-on) says, after its check is required. In the other order the App refuses to merge.

Way back: **first undo step 3 and step 2,** and check that `vilna-release` is gone from the list. Only then delete the
ruleset `main: code needs a person`. In the other order the key of the App could bring any code to prod.

### 2. Let the App skip the review

Only after all five rows of step 1 were right.

In the settings of the service: Branches, `main`, "Allow specified actors to bypass required pull requests", add
`vilna-release`. Or as one command. It replaces the
whole list, so read the current values first with the check below, and change the command if they are not the same. `crm`
asks for 3 approvals, so write `3` there (read on 2026-12-24):

```bash
gh api -X PATCH "repos/VilnaCRM-Org/$SERVICE/branches/main/protection/required_pull_request_reviews" --input - <<'JSON'
{"required_approving_review_count": 1, "dismiss_stale_reviews": true,
 "require_code_owner_reviews": true, "require_last_push_approval": true,
 "bypass_pull_request_allowances": {"users": ["Kravalg"], "teams": [],
   "apps": ["vilnacrm-app", "vilna-release"]}}
JSON
```

Check, before and after. Only the last list may differ:

```bash
gh api "repos/VilnaCRM-Org/$SERVICE/branches/main/protection/required_pull_request_reviews" --jq '[.required_approving_review_count, .dismiss_stale_reviews, .require_code_owner_reviews, .require_last_push_approval, [.bypass_pull_request_allowances.users[].login], [.bypass_pull_request_allowances.apps[].slug]]'
```

Way back: remove `vilna-release` there, or the same command with the list that you noted, on 2026-12-23
`"apps": ["vilnacrm-app"]`.

### 3. Switch it on

If the add-on `policy-controller` is in mode `enforce`, the commit of `service-publish.yml` that each service pins must be in
`platform/signing/workflow-commits.txt`. The automation does not read that list, and the cluster refuses the pods of any other
release ([image-signatures.md](image-signatures.md)).

```bash
gh variable set RELEASE_AUTO_MERGE --body true -R VilnaCRM-Org/bootstrap-infrastructure
```

The next release proves it: `vilna-release` has merged it, and the run of `release-pr.yml` is green. That GitHub lets the
App merge without an approval is not tried yet. If it refuses, the run fails after 15 minutes, and a person merges. A
service without steps 1 and 2 makes its own runs red, and a person merges there.

Way back, and the first thing to do when something is wrong:

```bash
gh variable set RELEASE_AUTO_MERGE --body false -R VilnaCRM-Org/bootstrap-infrastructure
```

It stops both services. Then **cancel every running and waiting run of `release-pr.yml`** (Actions, Release PR), because it is not checked that they
see the new value. **Close the open release pull request too.** The next runs leave a closed one alone.
If the release is merged already, open a [`hold-prod`](service-release.md#stop-promotions) issue at once, because
`promote.yml` would take it to prod after the soak.

When an automatic run of `release-pr.yml` or `promote.yml` fails, an issue `Nightly failed: Release PR website` or
`Nightly failed: Promote crm`, for example, opens in bootstrap-infrastructure.

**If the key may be stolen,** neither the variable nor a `hold-prod` issue helps, because a thief does not use our
workflows. In this order:

1. Suspend the installation of `vilna-release` in the settings of the organisation. No release, promotion or rollback
   works from then on.
2. Do the way back of step 2.
3. Create a new key and delete the old one. GitHub does not delete the only key of an App.
4. Look at every commit on `deploy/prod` and on `main` of both services since the last known good run, and at the branches of
   the open pull requests.
5. Store the new key as `RELEASE_APP_PRIVATE_KEY`, and end the suspension, at least an hour
   after step 1: a token that the thief already has can live that long.

## What the key of the App can do

The key is in the environment `release` of bootstrap-infrastructure, which admits only `main`. A thief who has it can,
without any person:

| | Today | Step 2 without step 1 | Steps 1 and 2 |
| --- | --- | --- | --- |
| Put an image and a chart that `website` has published into prod, also an old one, by a write to `deploy/prod` | Yes | Yes | Yes |
| Merge a release | No | Yes | Yes, that is the purpose |
| Merge other code to `main` of `website` | No | **Yes: every open pull request with a green `release / Release shape`.** Anybody can open one, the check passes everything that leaves `release.yaml` alone, and no other check is required | No |
| **Bring any code to prod** | No | **Yes:** merge it, let `website` build and sign it, write its digest to `deploy/prod` | No |
| Merge flags for up to 5 percent of the users, a new key for all of them, only after step 3 of [Experiments](experiments.md#switch-it-on) | No | No | Yes ([why](experiments.md#what-the-key-of-the-app-can-do-with-flags)) |
| Push to `main` directly, delete or rewrite it | No | No | No |
| Push a commit to an open pull request, which a person then merges with it | Yes | Yes | Yes |

**The third column is why step 1 comes first.** The [check of the history](service-release.md#who-may-merge-released-code)
does not help there: it runs in our workflows, and a thief writes `deploy/prod` without them. The clusters check names
and digests of images and no signature ([Admission policies](admission-policies.md)). The merged code would also run in the
workflows of `main`, close to the signing key and the key of `vilnacrm-app`.

**The last row stays in every case.** Look at the last commit before you merge. The App can also write issues, and other
branches and tags that no rule protects.

Not checked: whether GitHub refuses the App a merge that changes `.github/workflows`, because it has no permission for
workflows.

## How the check could be faked, and what helps

GitHub knows the check only by its name and by the App "GitHub Actions". Every workflow of `website` reports as this App.

| Way | What helps |
| --- | --- |
| A pull request brings its own workflow with a job of the same name | Step 1: the workflow file needs a person |
| Somebody with write access runs a workflow on another branch, which reports the check for any commit | Only a check that another App reports, bound to the number of that App. Its key would lie in bootstrap-infrastructure. Not built, because it is one more key |

The automation does not trust the check. `release-pr.yml` verifies the history, the signatures and the content itself
before it merges exactly that commit, and `promote.yml` does it again before prod. So a faked check alone can bring a
false record to test, and not to prod.
