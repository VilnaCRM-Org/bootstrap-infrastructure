# Automatic releases of the website, the CRM, user-service and api-gateway-service

From a merge of code on `main` of a service to prod without a person in between. The owner decided it on 2026-12-23 for
`website`, to switch on **after the launch**, on 2026-12-24 for `crm`, and on
2026-12-28 for [`user-service`](#user-service) and, with its first start in prod, for
[`api-gateway-service`](#api-gateway-service). This page has the settings, the way back and the price.

How a release works is in [Service release](service-release.md).

## One service cannot release for the other

`RELEASE_AUTO_MERGE` is one switch for all services. Everything else is separate:

| Part | Per service |
| --- | --- |
| Run of `release-pr.yml` | One run looks for one service: the first schedule is `website`, the second one `crm`, the third one `user-service`, the fourth one `api-gateway-service`, and a manual start names it (`website` without a choice). A release, a refusal or an open pull request of one never ends the look for the other |
| Release file and publish run | `deploy/chart/release.yaml` and the runs of `publish.yml` in the repository of the service |
| Lists of trust | `MERGERS` and `BASELINES` in `scripts/_release_origin.py` have an entry for each service. A service without one is refused |
| Key | The token of a run is limited to the repository of its service |
| Start of `promote.yml` | The end of a run for `crm` starts a promotion run for `crm`, on `CRM_PROMOTION_AUTOMATION_ENABLED`; the same for `user-service`, on `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED`, and for `api-gateway-service`, on `API_GATEWAY_PROMOTION_AUTOMATION_ENABLED` |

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

`user-service` and `api-gateway-service` have sections of their own: [`user-service`](#user-service), [`api-gateway-service`](#api-gateway-service).

## What happens after a merge of code

| Step | By | Time |
| --- | --- | --- |
| Build, sign and publish | The service, here `website` | 5 to 12 minutes on 2026-12-23 |
| `release-pr.yml` finds the build | A run that looks every 10 minutes for 5 hours | Up to 10 minutes while such a run looks; otherwise until GitHub starts the next one |
| Verify, open the pull request, wait for `release / Release shape`, merge | `release-pr.yml`, one run | A few minutes. The check takes about 90 seconds |
| Canary in test | The cluster | About 10 minutes |
| Start of `promote.yml` | The end of that run of `release-pr.yml` | Seconds, or after the run of `promote.yml` that still works |
| Soak, then the write to `deploy/prod` | `promote.yml`, one run | 2 hours; 30 minutes [behind the closed API](service-release.md#before-the-api-is-public) |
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
- **A release pull request can stay behind `main`.** Where a ruleset of `main` asks for an up-to-date branch, as in
  `user-service` and `api-gateway-service`, a refused merge after a push to `main` ends the run at once, so it does not hold up the next one. Elsewhere
  the run goes on trying for its 30 minutes, because the App cannot read the classic protection. The next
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

The next release proves it: `vilna-release` has merged it, and the run of `release-pr.yml` is green. GitHub lets the
App merge without an approval: it did for `website`, and on 2026-12-28 for `user-service` (pull request 648). If it refuses, the run fails after 30 minutes, and a person merges. A
service without steps 1 and 2 makes its own runs red, and a person merges there.

Way back, and the first thing to do when something is wrong:

```bash
gh variable set RELEASE_AUTO_MERGE --body false -R VilnaCRM-Org/bootstrap-infrastructure
```

It stops all services. Then **cancel every running and waiting run of `release-pr.yml`** (Actions, Release PR), because it is not checked that they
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
4. Look at every commit on `deploy/prod` and on `main` of all services since the last known good run, and at the branches of
   the open pull requests.
5. Store the new key as `RELEASE_APP_PRIVATE_KEY`, and end the suspension, at least an hour
   after step 1: a token that the thief already has can live that long.

## user-service

The owner decided on 2026-12-28 that its releases are merged like those of the website. Steps 1 and 2 above count for it too,
with `SERVICE=user-service` and the team `user-service-owners`, and with these differences:

| | `website` | `user-service`, before the three steps below |
| --- | --- | --- |
| Approvals | 1, only in the classic protection | 2, in the classic protection **and** in the ruleset `main reviewed source` (24072719) |
| Required checks | `release / Release shape`, about 90 seconds | 17 in the ruleset `main required checks` (30583205), about 11.5 minutes for the release pull request 647 |
| Up-to-date branch | Classic protection | Classic protection and `main required checks` |
| Merge of `release-pr.yml` | Waits up to 30 minutes | The same wait, but the longer checks make it more likely that a push to `main` ends it |
| Who may merge code | `@Kravalg` | `@Kravalg`. A merge by anybody else stops every release until `BASELINES` is moved, and then each scheduled run is red |
| Switch of the promotion | `PROMOTION_AUTOMATION_ENABLED` | `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` |

**The approvals must leave the ruleset.** The App may be an exception of the classic protection only. As an exception of a
ruleset of `main` it could skip everything in that ruleset, so `release-pr.yml` refuses to merge then. This is the order. On
2026-12-28 the settings had the values of steps 2 and 3:

1. Step 1 above, with all five rows of its check. From then on code needs a person without `main reviewed source`.
2. Step 2 above, as this command. It also asks for the review of the code owners, which only the ruleset asks for today:

   ```bash
   gh api -X PATCH "repos/VilnaCRM-Org/user-service/branches/main/protection/required_pull_request_reviews" --input - <<'JSON'
   {"required_approving_review_count": 2, "dismiss_stale_reviews": true,
    "require_code_owner_reviews": true, "require_last_push_approval": true,
    "dismissal_restrictions": {"users": ["Kravalg"], "teams": [], "apps": []},
    "bypass_pull_request_allowances": {"users": ["Kravalg"], "teams": [],
      "apps": ["vilnacrm-app", "vilna-release"]}}
   JSON
   ```

   The check of step 2 shows two differences here: the last list, and the third value, now `true`.

3. Only now take the approvals out of the ruleset 24072719. It keeps its two exceptions, the rules against deletion and
   rewriting, the resolved conversations and the squash merge:

   ```bash
   gh api -X PUT "repos/VilnaCRM-Org/user-service/rulesets/24072719" --input - <<'JSON'
   {"name": "main reviewed source", "target": "branch", "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "bypass_actors": [
      {"actor_id": 941231, "actor_type": "Integration", "bypass_mode": "always"},
      {"actor_id": 9444106, "actor_type": "User", "bypass_mode": "always"}],
    "rules": [{"type": "deletion"}, {"type": "non_fast_forward"},
     {"type": "pull_request", "parameters": {
       "required_approving_review_count": 0, "dismiss_stale_reviews_on_push": true,
       "require_code_owner_review": false, "require_last_push_approval": false,
       "required_review_thread_resolution": true, "allowed_merge_methods": ["squash"]}}]}
   JSON
   ```

   Look at the result. It must name `active`, `~DEFAULT_BRANCH`, both exceptions and the three rules:

   ```bash
   gh api "repos/VilnaCRM-Org/user-service/rulesets/24072719" --jq '[.enforcement, .conditions, .bypass_actors, .rules]'
   ```

**Two things get weaker.** The classic protection does not bind administrators there (`enforce_admins` is off), so another
administrator could merge a pull request that changes only `release.yaml`, and code with the approval of the team alone, without the
second one. And the ruleset asks
for one more approval when a change cannot be attributed to a person, which the classic protection cannot do.

Way back: first `gh variable set RELEASE_AUTO_MERGE --body false`, then the ruleset with `2`, `true` and `true` again, then
`vilna-release` out of the classic list, and the ruleset `main: code needs a person` last.

**A schedule without a new release is green.** `release-pr.yml` says `none`. `promote.yml` looks once and says that the
release was deployed to prod. One bad look at test is no failure then: a failed run of a CronJob or a restart of the
reporter makes the report unhealthy for some minutes. After 24 hours without a good look the run fails again. While a release waits for prod, a test that does not serve it stays a
failure.

## api-gateway-service

It has run in prod since 2026-12-28, and `release-pr.yml` and `promote.yml` look for it on schedules of their own. Read on
2026-12-29:

- The ruleset `main: code needs a person` (30734439) is there, and `main reviewed source` (30713020) asks for no approval.
  The App is no exception of a ruleset of `main`. It merged its first release there on 2026-12-28 (pull request 99).
- `main required checks` (30713018) asks for 17 checks and an up-to-date branch, as in `user-service`. So a push to `main`
  can end the merge in the same way.
- The switch of the promotion is `API_GATEWAY_PROMOTION_AUTOMATION_ENABLED`. With any text but `true`, such
  as `false`, the schedule promotes nothing, but prod is still watched. Without the variable nothing runs. Its
  [other gates](service-release.md#a-service-without-a-public-page) stay as they are.

Way back for this service alone: set that switch to `false`. It stops the promotions. To stop the releases too, because
`RELEASE_AUTO_MERGE` counts for all services:

1. Take the fourth cron out of `release-pr.yml` and out of its contract test, in one pull request.
2. After the merge cancel every running and waiting run `Release PR api-gateway-service`. A run that looks goes on for hours
   and can still merge.
3. Close the open release pull request of the service.

**A release that changes the reviewed routes must not meet a release of user-service.** Old and new pods of `iam-control`
both answer the registration of the routes, and refusals can end the release of user-service. The two schedules do not
know each other. So before you merge such a change:

1. Check that no release of user-service runs in test or prod, and that none is open.
2. Set `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` to `false`, and merge no code of user-service.
3. When the gateway is healthy in both environments, set the variable to `true` again.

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
