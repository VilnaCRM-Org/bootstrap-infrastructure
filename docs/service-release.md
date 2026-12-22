# Service releases

`.github/workflows/release-pr.yml` turns a published build of a service into a pull request that changes only
`deploy/chart/release.yaml` in the service repository. Merging that pull request deploys the build to test, never to
prod. The design, the trust analysis and the exact form of `release.yaml` are in
[specs/issue-438-release-pr/architecture.md](../specs/issue-438-release-pr/architecture.md).

## How it works

1. `service-publish.yml` ends a publish by tagging the image and the chart with `source-<commit>`.
2. Every 15 minutes the job `plan` reads the tenant catalog (`platform/tenancy/tenants/`). For each service it takes the
   newest commit of `main` that has both tags and is newer than the released one, checks who merged the history up to it
   ([Who may merge](#who-may-merge-released-code)), and verifies the signatures and attestations. It has no write token.
3. For each verified build the job `open` takes a token of the release App for that one repository, opens the pull
   request from the branch `release/<commit>` and closes the App's older release pull requests.

A build that fails a check opens nothing and fails the run; other services are not affected. A service without
`release.yaml` on `main`, without a newer build or without public packages is skipped with a message.

**The publish workflow of a service must ignore the release file**, or every release merge builds and publishes the same
code once more:

```yaml
on:
  push:
    branches: [main]
    paths-ignore: [deploy/chart/release.yaml]
```

If a service forgets it, the build is wasted, but no further release starts: `release-pr.yml` compares the new build with
the released commit and stops with `only the release file changed`.

Closing a release pull request by hand rejects that build: it is not proposed again until a maintainer names it.

## Who may merge released code

A release is refused unless every commit of `main` up to it is one of these:

| Commit | Accepted when |
| --- | --- |
| Merge of a pull request to `main` | A person in `MERGERS` of `scripts/_release_origin.py` merged it, and not through auto-merge. An approval is not required |
| Push by `vilnacrm-app` | The push has exactly this commit, and it changes only the text of `CHANGELOG.md` and the `version` line of `package.json`; every other byte stays the same |
| Merge by `vilna-release` | It changes only `deploy/chart/release.yaml` |

The check starts at the reviewed commit in `BASELINES`, not at the last released one: `release.yaml` lies on `main`
itself, so whoever can write there could name a bad commit as released and hide it. The run names the refused commit and
the reason. Nothing after that commit can be released.

To go on after a refusal, a maintainer reviews the named commit. If it is harmless, move `BASELINES` to it by a reviewed
pull request. If not, revert it on `main` first, and then move `BASELINES` to the revert. Move it forward too before the
range reaches 400 commits.

What the check cannot see:

- a listed person merges a pull request to which somebody added a commit after the review. The key of `vilnacrm-app` can do
  that in any open pull request, so look at the last commit before you merge;
- somebody changes the check itself. `vilnacrm-app` may also merge to `main` of bootstrap-infrastructure without a
  review, so its key can change this list and everything else in this repository. Limiting that key (#370) is the only
  full answer;
- the account of a listed person is stolen, or an app acts in its name;
- somebody with write access writes `release.yaml` without `release-pr.yml`. Such a record reaches **test** until the
  [shape check](#only-the-release-app-changes-releaseyaml) is required, but not prod: the promotion repeats this check and the signature check.

## Promotion to prod

`.github/workflows/promote.yml` runs every 15 minutes, on its own switch `PROMOTION_AUTOMATION_ENABLED`. It decides
whether the release that `main` names now may go to prod, and says which gate it does not pass. The job that decides holds
no key. The job `promote` starts only for a release that passes; see [How prod moves](#how-prod-moves).

**What it observes.** The site answers `/version.json` with the commit it was built from. Each run asks both test hosts
ten times. The site is healthy only if every answer is a `200` with `Cache-Control: no-store`, did not come from the
Cloudflare cache (`CF-Cache-Status` is `DYNAMIC` or `BYPASS`, no `Age`) and names the same commit, and that commit is a
release on `main`. During a canary two commits answer, so a running rollout is not healthy. The run stores the
observations in its artifact `promotion-state-<service>`, and accepts only an artifact of `promote.yml` on `main`.

Only a run that finds no earlier artifact starts without observations. When the artifact exists but cannot be downloaded
or read, the run fails and stores nothing, and the next run tries again. If it fails for hours with `the observations of
run ... cannot be used`, delete that artifact. Test must then serve one more release before one can go to prod.

The release passes when all of these are true:

| Gate | Read from |
| --- | --- |
| No open issue with the label `hold-prod` | Issues of the service |
| Its commit is on `main`, and newer than everything that was ever on `deploy/prod`, also than what was rolled back | GitHub |
| Test serves it now, and has for 2 hours without an unhealthy answer, another commit or a pause of more than 60 minutes. Any of these starts the 2 hours again | The observations |
| Test served another commit before it. Argo Rollouts compares a canary with the stable version, and skips the analysis when there is none | The observations |
| The chart pins `vilna-service` 0.6.0 or newer and has `analysis.enabled`, `canary.trafficRouting.enabled`, a positive `analysis.minRequestRate` and `canary.steps` with no weight above 80 (a paused canary must stay visible), in test **and** in prod | The chart at the released commit in Git |
| `main` names one artifact for the commit, not two | `release.yaml` history |
| [Who may merge released code](#who-may-merge-released-code), and all signatures and attestations | GitHub, registry |

A release that fails a check of the last row stops the run with an error. The other gates only wait.

**Only the release that `main` names now is a candidate.** A release that was replaced or withdrawn never reaches prod,
however long it was healthy. The price: if a new release is merged at least every two hours, none of them reaches prod
until there is a pause of a little over two hours.

**The first release needs two.** The first release that test ever serves has no canary, so it cannot pass. The second one
can. **The first deployment to prod has no canary for the same reason:** its analysis ran only in test.

## How prod moves

`deploy/prod` in the service repository holds one file, `deploy/chart/release.yaml`. It has no history of `main` and no
workflow, so nothing on it can run. Argo CD of the prod cluster reads only that file. Every promotion and every rollback
is one new commit by `vilna-release` with a new tag `prod/<YYYYMMDD>.<number>` (date in UTC). The branch never moves back.

The job `promote` takes the App token and refuses unless all of this is true right before the write:

- the plan is from the same attempt of the same run, and not older than 20 minutes. "Re-run failed jobs" is refused; start
  a new run instead;
- `deploy/prod` is at the commit that the plan was made for, and `main` still names the planned release;
- no `hold-prod` issue is open. An error or an unclear answer counts as a refusal.

GitHub then accepts the commit only if it follows the current one.

### Stop promotions

| Stop | Works |
| --- | --- |
| Open an issue with the label `hold-prod` in the service repository | **At once.** It is read again as the last step before the write |
| Set `PROMOTION_AUTOMATION_ENABLED` to anything but `true` | For every job that has not started yet. GitHub fixes the value when a job starts, so a running job continues. The watch and its rollback go on; do not delete the variable, because only without any value they stop too |

Use the issue in an emergency. Anybody who may label or close issues in the service can also lift it.

### The state of a deployment

Every commit on `deploy/prod` has one state. It is read from the branch and its protected tags, never from an earlier run:

| State | Recorded as | Next promotion |
| --- | --- | --- |
| Healthy | Tag `prod/healthy-<commit>` | Possible |
| Rolled back | The commit repeats an earlier record | Possible |
| Failed, and there was nothing older to go back to | Tag `prod/failed-<commit>` and an open `hold-prod` issue | Possible when a person has closed the issue |
| Unknown: it is being watched, or nobody has watched it to the end | Nothing | **Refused**, however much time passes |

A rollback is possible in every state.

In every run the job `watch` looks at the head of `deploy/prod`, also when the promotion failed or was cancelled. If its
state is unknown and the tenant catalog has `deploy.prod: true`, it asks both prod hosts every 30 seconds which commit
they serve, for at most an hour. It holds no key. The job `settle` then acts:

| Verdict | When | Action |
| --- | --- | --- |
| `healthy` | Only the new commit answered for 5 minutes | Records it |
| `failed` | The new commit answered and has been gone for 5 minutes (the cluster aborted the canary), it never came within the hour, or the site gave no clear answer for 5 minutes | Writes the `hold-prod` issue, puts the release before back, and fails the run |
| `unfinished` | The old commit still answers in some of the requests after the hour | The same |

One look is 20 requests, each on a new connection, and `healthy` needs 10 looks in a row in which **every** answer is the
new commit. So a canary that is only partly out never counts as healthy. `unfinished` covers a canary that waits for ever
because its analysis got no metrics or no load. The hour is the planned time of a rollout (about 20 minutes) and a margin;
keep the sum of the canary steps of a service below 40 minutes.

A watch that was cancelled or crashed gives no verdict, and the next run starts it again. When the cluster has aborted a
canary, the old version already serves everything, and the rollback only makes Git agree. When the canary is paused, the
rollback is what ends it.

**The issue** names the commit, the version, the run and what to check. While one is open, it gets a comment instead of a
second issue. **Close it when prod is healthy.** The release that was put back never returns; the next newer one can. **If
metrics or load are missing, repair them first,** or the next release will be put back too.

**If a deployment never gets a verdict,** look at the summary of the job `watch`: it says what it waits for. Then fix the
site or start a rollback.

An outage during the watch that the release did not cause also puts the old release back. Later failures are not watched
here; they are the work of the alerts.

### Roll back

Start the workflow **Service rollback** (`service-rollback.yml`) on `main`. Only maintainers may. No stop above blocks it.

- Without a tag it takes the newest tagged release that is older than the current one. Run it again to go back further.
- With `tag`, for example `prod/20261222.1`, it takes exactly that deployment. The tag must be on `deploy/prod`.

It writes the record of the tag and nothing else, so only something that was in prod before can come back. The commit that
was replaced, and every older one, is never promoted again. **A newer release still is.** Open a `hold-prod` issue first if
that is not wanted. If a promotion writes at the same moment, one of the two fails; start the rollback again.

## Only the release App changes `release.yaml`

`.github/workflows/service-ci.yml` checks every pull request to `main` of a service:

| Pull request | Result |
| --- | --- |
| Does not touch `deploy/chart/release.yaml` | Passes |
| Adds the file as the placeholder of a new service | Passes |
| Opened by `vilna-release`: one commit, one changed file `release.yaml` with mode 100644, a newer release, and signed artifacts of exactly the commit that it names | Passes |
| Anything else that touches the file, or from `vilna-release` anything else at all | Fails |

Author, committer and the "verified" mark of a commit are not used: GitHub signs a squash merge with the name of the author
of the pull request, whoever merges it. The proof is in the artifacts. The certificate of each signature names the source
commit, so digests of another commit do not pass. The check needs no credential for that, only public packages.

Everything is read at the commit of the run: its files, its parent, `release.yaml`. The pull request is read again at the
end, and a new commit fails the run; that commit gets its own run. `release-pr.yml` works the same way, verifies the
artifacts in every run before it opens or merges, and names the verified commit in the merge call.

The service calls it with this workflow. `pull_request_target` takes the workflow from `main`, so a pull request cannot
change the check that judges it. The job checks out only `main` of bootstrap-infrastructure and has no secret.

```yaml
name: service-ci

on:
  pull_request_target:
    branches: [main]
    types: [opened, synchronize, reopened, edited]

permissions: {}

jobs:
  release:
    permissions:
      contents: read
      pull-requests: read
    uses: VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/service-ci.yml@<40-hex commit SHA>
```

The name of the check is `release / Release shape`. A pull request that adds another workflow could report a check with
the same name, because all workflows report as the same App. So whoever merges must look at changes in
`.github/workflows`. Such a pull request could bring a false record to test, not to prod.

**Automatic merge.** With the repository variable `RELEASE_AUTO_MERGE` set to `true`, `release-pr.yml` also merges the
release pull request, and only the commit that it has verified. GitHub refuses the merge until the required checks have
passed and the rules let the App skip the approvals; the next run tries again. Without the variable a person merges.

### Proposed rules for `main`

A proposal for `website`; nothing was changed. A bypass covers all rules of a ruleset, so there are two:

| Ruleset | Rules | Bypass |
| --- | --- | --- |
| `main: checks` | Pull request with 0 approvals; required check `release / Release shape` and the checks of the service, each from GitHub Actions (`integration_id: 15368`); no deletion; no force push | App `vilnacrm-app`, always |
| `main: review` | Pull request with 1 approval, code owner, approval of the last push, stale approvals dismissed | App `vilna-release`, only for pull requests (`bypass_mode: pull_request`) |

`vilna-release` then skips the review and never the checks.

`vilnacrm-app` is in the first list because `autorelease.yml` pushes the changelog and the version number straight to
`main`, without a pull request. It must never be in the bypass of the rulesets for `release/*`, `deploy/prod` and `prod/*`. The
bypass also means that its key can push other code there without a check; the [check of the
history](#who-may-merge-released-code) keeps that out of a release. **Open decision:** `main: review` asks for a pull request
too, so it refuses the same push. Before it is switched on, either `vilnacrm-app` needs the bypass there as well, or
`autorelease.yml` must open a pull request.

The classic branch protection also asks for approvals, and it knows
no such split: remove it when both rulesets are active, or add `vilna-release` to its list of actors that may bypass
pull requests. The ruleset that exists today, `main: PR only, no direct push`, lets `@Kravalg` push directly. Such a push
has no pull request, so nothing after it can be released until `BASELINES` is moved.

## Manual run

A maintainer can start the workflow with two optional inputs. `service` limits the run to one service. `source-sha`
releases that published commit of `main` instead of the newest one; it must still be newer than the released commit.
There is no input for a digest.

## Owner steps

Do the steps in this order. Steps 1 to 3 change nothing that runs today. The exact settings and the reasons are in the
design note, "Before the key exists".

1. **Signing environment: done.** `publish` in `VilnaCRM-Org/website`: deployment branches `main` only, administrators
   may not bypass, no secret yet.
2. **Release environment: done.** `release` in bootstrap-infrastructure, and `library-chart-publish` for the library
   chart, with the same settings.
3. **Signing key (O1).** Follow [service-publish.md](service-publish.md#owner-key-set-up-human-only). Store
   `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` as environment secrets of `publish` in `website`. The library chart uses the
   same key in its own environment, see `docs/vilna-service-chart.md`.
4. **Public packages.** After the first publish, make the packages `website`, `charts/website` and
   `charts/vilna-service` public. The clusters and this workflow read them without a credential.
5. **Release App, not yet.** Wait until steps 1 to 3 are done, `release / Release shape` is a required check of `main` in
   `website` ([Proposed rules](#proposed-rules-for-main)), and the admission policies of S6.5
   are in `Deny`. Then, in this order:
   1. Register the organisation App `vilna-release`: no webhook, repository permissions **Contents write, Pull requests
      write and Issues write** (Metadata read is automatic), no organisation permission. Install it on `website` only.
   2. Create the five rulesets of [Rulesets for the App](#rulesets-for-the-app) in `website`.
   3. Create its private key, store it as the environment secret `RELEASE_APP_PRIVATE_KEY` of `release`, and delete the
      downloaded file. Set the repository variable `RELEASE_APP_CLIENT_ID` to its client ID.
6. **Switch on.** Set the repository variable `RELEASE_AUTOMATION_ENABLED` of bootstrap-infrastructure to `true`. Any
   other value stops every job that has not started yet. For merges without a person, set `RELEASE_AUTO_MERGE` to `true`
   too; that needs the ruleset `main: review`. For prod, create the label `hold-prod` in `website` and set `PROMOTION_AUTOMATION_ENABLED` to `true`. The first promotion creates `deploy/prod`; set `deploy.prod: true` in the
   tenant catalog only after that, because Argo CD stops the whole set when the branch is missing. The next promotion waits
   until this first deployment is healthy.

### Rulesets for the App

Only `vilna-release` may write `release/*`, `deploy/prod` and the tags `prod/*`; nobody may rewrite the last two. The files
are in [docs/rulesets/website](rulesets/website). Run this once, as an administrator of `website`, after the App is
installed. In the files the App has the number 0, which GitHub refuses, so a forgotten number creates nothing.

```bash
cd docs/rulesets/website
APP_ID=$(gh api orgs/VilnaCRM-Org/installations --jq '.installations[] | select(.app_slug == "vilna-release") | .app_id')
create() { jq --argjson app "$APP_ID" '(.bypass_actors[] | .actor_id) = $app' "$1" | gh api repos/VilnaCRM-Org/website/rulesets --input -; }
create 1-release-branches.json
create 2-deploy-prod-app.json
create 3-deploy-prod-history.json
create 4-prod-tags-app.json
create 5-prod-tags-history.json
```

Check: `gh api repos/VilnaCRM-Org/website/rulesets --jq '.[].name'` lists the five names, and as a person
`git push origin main:refs/heads/release/test` is refused.

### After the first release

The owner decided on 2026-12-22 to do these two steps after the first release.

1. **Old App key.** Remove `website` from the repositories that can read the organisation secret
   `VILNACRM_APP_PRIVATE_KEY`. Its workflow `autorelease.yml` uses the key, so first move that workflow to an environment
   secret that only `main` can read. The other repositories that read the key have the same problem.
2. **Review on `main` of `website`.** The classic branch protection asks for 3 approvals and the code owner, but it
   exempts `@Kravalg`, the App `vilnacrm-app` and all administrators, and it requires no check. Remove both names from the
   exemption list and enforce the rules for administrators. Require the checks by name, each from GitHub Actions
   (`integration_id: 15368`). If you move to the file `config/main-ruleset.json` of `website`, first set its
   `bypass_actors` to an empty list.

**Until both are done, anyone with push access to a repository that can read that key can get unreviewed code into `main`
of `website`.** Such a build is signed like any other. Only the check in
[Who may merge released code](#who-may-merge-released-code) keeps it out of a release.

## Checks when something is wrong

| Message | Meaning |
| --- | --- |
| `platform/signing/cosign.pub is missing` | Owner step 3 is not finished |
| `a package is not published yet or is not public` | No publish yet, or owner step 4 is open |
| `cosign verify failed` | The build is not proven to come from `main` through `service-publish.yml`. Do not release it by hand |
| `does not descend from the released` | A downgrade, or `main` of the service was rewritten |
| `is not on the list of mergers`, `has no merged pull request`, `is by an App and changes` | See [Who may merge released code](#who-may-merge-released-code) |
| `is not in a canonical form` | Someone edited `release.yaml`. Restore the last file that the App wrote |
| `lacks Cache-Control: no-store`, `may come from a cache`, `names no commit` | The test site does not prove what it runs. Fix the header, the cache rule or the build argument `COMMIT_SHA` of the service |
| `several commits answer` | A canary is running or paused in test |
| `main names several artifacts for it` | One commit was published twice. Release a newer commit |
| `on deploy/prod has no verdict` | See [The state of a deployment](#the-state-of-a-deployment) |
| `the plan is of run`, `the plan is too old` | A job was started again alone, or waited too long. Start a new run |
| `deploy/prod moved after the plan was made` | A rollback or another promotion came first. The next run plans again |
| `has no such tag` | The name is wrong, or the tag is not on `deploy/prod` |
| `changed after the plan was made` | Another release was merged meanwhile. The next run plans again |

To stop trusting an old version of `service-publish.yml`, raise `SIGNER_FLOOR` in `scripts/_release_signatures.py`.
Services must then pin a commit of our `main` that is not older.
