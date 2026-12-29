# Service releases

`.github/workflows/release-pr.yml` turns a published build of a service into a pull request that changes only
`deploy/chart/release.yaml` in the service repository. Merging that pull request deploys the build to test, never to
prod. The design, the trust analysis and the exact form of `release.yaml` are in
[specs/issue-438-release-pr/architecture.md](../specs/issue-438-release-pr/architecture.md).

## How it works

1. `service-publish.yml` ends a publish by tagging the image and the chart with `source-<commit>`.
2. In every run ([when](#when-the-workflows-run)) the job `plan` works for one service of the tenant catalog (`platform/tenancy/tenants/`). It takes the
   newest commit of `main` that has both tags and is newer than the released one, checks who merged the history up to it
   ([Who may merge](#who-may-merge-released-code)), and verifies the signatures and attestations. It has no write token.
   The publish run of that commit (`publish.yml` of the service) must have ended as a success: the tags exist before its
   last jobs, such as the smoke test. Until then nothing is proposed, also not for a commit that a maintainer names.
3. For each verified build the job `open` takes a token of the release App for that one repository, opens the pull
   request from the branch `release/<commit>` and closes the App's older release pull requests.

A build that fails a check opens nothing and fails the run; other services are not affected. A service without
`release.yaml` on `main`, without a newer build or without public packages is skipped with a message.

### An image keeps the files of the last release

An open page loads more scripts later. So the images of `website` and `crm` also hold the files of the image before,
which the publish takes from the released image. The signed provenance names that image (`PREDECESSOR_DIGEST`). For the services in
`PREDECESSOR_SERVICES` of `scripts/release_pr.py`, `release-pr.yml` compares it, on every platform, with `image.digest`
of `release.yaml` on `main`:

| The image was built on | Result |
| --- | --- |
| The released image, or on none while nothing is released | Goes on |
| Anything else | No release pull request, a notice, and the run stays green |

**The usual cause is two pushes in a row:** the first is released after the second was built. **The way out is the next push
to `main`.** To publish the same commit again does not help, because it reads the same `release.yaml`.

**For an urgent fix** a maintainer starts **Release PR** with `service` and `allow-stale-predecessor`. All other checks
stay. The pull request then says that the files of the last release are missing: an open page can fail to load a script
until it is reloaded. This run never merges it, also not with `RELEASE_AUTO_MERGE`: a person does. If a release pull
request of the same commit was closed before, give `source-sha` too, or nothing is opened.

**Not covered: prod can skip releases that only test had.** An image is sure to keep the files of the two builds before
it, and older ones for 14 days (`docs/serving.md` of `website`). If prod is more than two releases **and** more than 14 days behind,
open pages of prod can miss a script. `promote.yml` does not check it. A gate would lock prod out: every newer release
is still further away. So do not leave prod behind for two weeks.

The check `release / Release shape` does not repeat this rule. It judges whether a release is genuine, and it would stop
the urgent fix too. An open release pull request cannot become stale unnoticed: another release changes the same lines, so
GitHub reports a conflict.

### When the workflows run

`release-pr.yml` and `promote.yml` ask GitHub for a run every 15 minutes for each service, but GitHub drops most of these runs. On
2026-12-22 and 23 they got one scheduled run in about 4 to 7.5 hours, and GitHub promises no upper limit. Nothing is lost by it, only time:

- **A release pull request can come hours late.** When a publish is finished and no pull request opens, a maintainer
  starts **Release PR** by hand with the service (Actions, or `gh workflow run release-pr.yml -f service=website`). The publish workflow does not
  start it, because a service holds no credential for this repository. A scheduled run looks every 10 minutes for 5 hours,
  until it finds a release, and the next one takes over. A release pull request that is open or was closed ends the look at
  once, so after closing one start the workflow by hand for a newer build.
- **An open release pull request is merged in the same run** when the [automatic merge](automatic-releases.md) is on.
- **One run of `promote.yml` waits through the whole soak.** While only time is missing, it looks again every 15 minutes
  for up to 3 hours and 30 minutes, and then promotes. Every end of `release-pr.yml` starts it. That is early enough only
  when the same run has merged the release. After a merge by a person, start **Promote** by hand to save the time.
- **The watch of prod starts in the same run as the promotion.** After **Service rollback** start **Promote** by hand, or
  the watch begins with the next scheduled run.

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
| Merge of a pull request to `main` | A person whom `MERGERS` of `scripts/_release_origin.py` names for this service merged it, and not through auto-merge. An approval is not required |
| Push by `vilnacrm-app` | The push has exactly this commit, and it changes only the text of `CHANGELOG.md` and the version; every other byte stays the same. The version is the `version` line of `package.json`, or for a Rust service the one of the workspace in `Cargo.toml` and of its own packages in `Cargo.lock` |
| Merge by `vilna-release` | It changes only `deploy/chart/release.yaml`, or a flag file `deploy/flags/<env>.yaml` ([kill](experiments.md#kill-an-experiment)) |

The check starts at the release that `deploy/prod` names, because that history was already checked and only
`vilna-release` can write the branch. It does so only when GitHub reports the rules against creating, updating, deleting
and rewriting `deploy/prod`, and the log of GitHub names `vilna-release` for every commit on it. Otherwise, and before the
first promotion, it starts at the reviewed commit in `BASELINES`. It never starts at the release that `main` names:
whoever can write to `main` could name a bad commit there and hide it. The run names the refused commit and the reason.
Nothing after that commit can be released.

To go on after a refusal, a maintainer reviews the named commit. If it is harmless, move `BASELINES` to it by a reviewed
pull request. If not, revert it on `main` first, and then move `BASELINES` to the revert. In normal operation nobody has to
move it. The range may have 400 commits, so before the first promotion, or after a long pause, move it when a run says
`is not a short way ahead`.

What the check cannot see:

- a listed person merges a pull request to which somebody added a commit after the review. The key of `vilnacrm-app` can do
  that in any open pull request, so look at the last commit before you merge;
- somebody changes the check itself, see [the risk that remains](#the-risk-that-remains);
- the account of a listed person is stolen, or an app acts in its name;
- somebody with write access writes `release.yaml` without `release-pr.yml`. Such a record reaches **test** until the
  [shape check](#only-the-release-app-changes-releaseyaml) is required, but not prod: the promotion repeats this check and the signature check.

## Promotion to prod

`.github/workflows/promote.yml` runs on a [schedule](#when-the-workflows-run) and at the end of every `release-pr.yml` run, on its own switch `PROMOTION_AUTOMATION_ENABLED`. One run
works for one service. The CRM and user-service have their own schedules. The CRM has its own switch `CRM_PROMOTION_AUTOMATION_ENABLED` and one host per
environment ([CRM launch](crm-launch.md)). user-service and api-gateway-service have [other gates](#a-service-without-a-public-page). This page
describes the website. It decides
whether the release that `main` names now may go to prod, and says which gate it does not pass. The job that decides holds
no key. The job `promote` starts only for a release that passes; see [How prod moves](#how-prod-moves).

**What it observes.** The site answers `/version.json` with the commit it was built from. Each look asks both test hosts
ten times. The site is healthy only if every answer is a `200` with `Cache-Control: no-store`, did not come from the
Cloudflare cache (`CF-Cache-Status` is `DYNAMIC` or `BYPASS`, no `Age`) and names the same commit, and that commit is a
release on `main`. During a canary two commits answer, so a running rollout is not healthy. The run stores the
observations in its artifact `promotion-state-<service>`, and accepts only an artifact of `promote.yml` on `main`.

Only a run that finds no earlier artifact starts without observations. When the artifact exists but cannot be downloaded
or read, the run fails and stores nothing, and the next run tries again. If it fails for hours with `the observations of
run ... cannot be used`, delete that artifact. Test must then serve one more release before one can go to prod.

If the tenant catalog has `deploy.test: true` and test does not serve the current release 75 minutes after its merge, the
run fails and says so. The cause is a canary that the cluster has aborted, or one that waits for metrics or load.

The release passes when all of these are true:

| Gate | Read from |
| --- | --- |
| No issue with the label `hold-prod` that the owner has not lifted | Issues of the service |
| Its commit is on `main`, and newer than everything that was ever on `deploy/prod`, also than what was rolled back | GitHub |
| Test serves it now, and has for 2 hours without an unhealthy answer, another commit or a pause of more than 60 minutes. Any of these starts the time again. [The first promotion](#the-first-promotion) needs only 30 minutes, and so do [the services behind the API](#before-the-api-is-public) until it is public | The observations |
| Test served another commit before it. Argo Rollouts compares a canary with the stable version, and skips the analysis when there is none | The observations |
| The chart pins `vilna-service` 0.6.0 or newer and has `analysis.enabled`, `canary.trafficRouting.enabled`, a positive `analysis.minRequestRate` and `canary.steps` with no weight above 80 (a paused canary must stay visible) and of at most 40 minutes (with a [shadow canary](shadow-canary.md) its time counts too), in test **and** in prod | The chart at the released commit in Git |
| `main` names one artifact for the commit, not two | `release.yaml` history |
| [Who may merge released code](#who-may-merge-released-code), and all signatures and attestations | GitHub, registry |

The owner can add two gates that are off today, the suites against test and the cross-service suite: see
[Test gates](test-gates.md).

A release that fails a check of the last row stops the run with an error. The other gates only wait. When nothing but the
soak is missing, the same run looks again every 15 minutes. It ends at once when time alone cannot help: a hold, a
deployment of prod without a verdict, a withdrawn release, a chart without the canary analysis. Two failed reads in a row
are tolerated, the third fails the run.

**After you revoke a person in `MERGERS` or the signing key,** open a [`hold-prod`](#stop-promotions) issue and merge the
change. Then cancel every running and waiting run of `release-pr.yml` and `promote.yml` (Actions), because a run that looks
or soaks uses the lists of its start for hours. Lift the hold only after that, and start both workflows by hand. Nobody may re-run a run from before the merge of
bootstrap-infrastructure#900: its workflow file still takes the old lists. GitHub allows a re-run for 30 days.

**Only the release that `main` names now is a candidate.** A release that was replaced or withdrawn never reaches prod,
however long it was healthy. The price: **if a new release is merged at least every two hours, none of them reaches prod.**
Prod moves only when no release was merged for a little over two hours. To get one out on a busy day, hold the merges of
release pull requests until it is in prod:

- without `RELEASE_AUTO_MERGE`, do not merge the next release pull request. It is safe to merge code;
- with `RELEASE_AUTO_MERGE`, set that variable to `false`. The pull requests still open, and a person merges the last one;
- to stop new release pull requests too, set `RELEASE_AUTOMATION_ENABLED` to `false`. The promotion has its own switch and
  goes on.

**The first release needs two.** The first release that test ever serves has no canary, so it cannot pass. The second one
can. **The first deployment to prod has no canary for the same reason:** its analysis ran only in test.

### The first promotion

**The very first promotion needs 30 minutes instead of 2 hours,** because nobody visits prod yet (decision of the owner,
2026-12-23). Every other gate is the same. In one run that is three looks, 15 minutes apart.

It is the first one only while `deploy/prod` does not exist **and** no tag `prod/*` does. Both are read in every look, and no
input, variable or label changes the time. A read that fails is no answer: the look does not count, and the third one in a
row fails the run. Right before the write the job `promote` asks again and refuses when the branch exists. From then on
every promotion needs the 2 hours, except [behind the closed API](#before-the-api-is-public).

**A version that somebody put on `deploy/prod` by hand is the first deployment.** The next promotion is then not the first one.
While that version has no verdict, a run for a newer release does not wait: it ends with "nothing to promote" and "has no
verdict". The job `watch` finds the verdict once `deploy.prod` is `true`, and the promotion needs another run after that: the
next scheduled one, the end of a `Release PR` run, or a start by hand.
The time counts only while runs look at test, with at most 60 minutes between two looks.

### Before the API is public

**`user-service` and `api-gateway-service` need 30 minutes instead of 2 hours until `api.vilnacrm.com` is public** (decision
of the owner, 2026-12-29), because nobody can visit them in prod before that. Every other gate is the same.

Nobody has to switch this back. Every start of `promote.yml` reads `publicHosts.hosts` in `pulumi/clusters/Pulumi.main.yaml`
on `main`. As soon as it names another host than `apex`, `www` and `app`, or cannot be read, the 2 hours apply.

**The apply opens the name before the merge,** and until the merge `main` still says that the API is closed. So when `api` opens:

1. Before the apply, set `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` and `API_GATEWAY_PROMOTION_AUTOMATION_ENABLED` to
   `false`, and cancel the runs of `promote.yml` that wait for one of the two services. A waiting run keeps the rule of its
   start, for at most 3 hours and 30 minutes.
2. Apply, check and merge at once.
3. After the merge set the variable of the gateway to `true` again and start `promote.yml` for it. **The variable of user-service stays `false`
   while the gateway has no routes**: a release of user-service registers them, and with them the sign-up without a login. When it may
   come back: [The name before the routes](backend-launch.md#the-name-before-the-routes).

### A service without a public page

user-service has no public page of its own. Everything on this page is the same for it, except:

| Subject | Website and CRM | user-service |
| --- | --- | --- |
| What runs | `/version.json` on its hosts | The [release report](release-report.md) on the host of the website. It names the image digest, and the run finds the commit in the release records. One image counts only when its whole deployment ended well, in test with the smoke test after the sync |
| Gates of the chart | Weights by traffic, `minRequestRate` | No visitor reaches it, so the canary is judged by queries about its pods. The chart needs in test **and** prod: the Rollout and its analysis on, `analysis.smoke.provider: prometheus` with an address, steps that begin with a weight, end with an analysis right before `setWeight: 100` and take at most 40 minutes. In prod both `canary-smoke` and `canary-health`, in test the smoke test after the sync |
| Availability record | Not needed | `deploy/flags/availability-record.yaml` in the service must say `signed: true` with `signed_by` and a `signed_at` that is not in the future, in the released commit **and** on `main` now. Without it nothing is promoted (S14.13 of the plan) |
| Switch | `PROMOTION_AUTOMATION_ENABLED`, `CRM_PROMOTION_AUTOMATION_ENABLED` | `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED` |
| Start | A schedule, and the end of a `Release PR` run | The same, on a schedule of its own |

The workflow checks that the record is signed, not who signed it. That is the review of the pull request in the service,
so the ruleset there must require the owner for this file. To take a signature back, set `signed: false` on `main`: this
stops the next promotion, and it does not remove what runs.

**api-gateway-service** follows the same rules with three differences:

- Its chart is built on the library chart, so its gate is the one of the website: weights by traffic and `minRequestRate`. The
  synthetic load must be on in test **and** prod too, because no visitor reaches the gateway before its public name exists. The
  chart has no smoke test after the sync, so `healthy` in its report does not include one.
- Its switch is `API_GATEWAY_PROMOTION_AUTOMATION_ENABLED`. Start it by the end of a `Release PR` run, or by hand with `service`
  `api-gateway-service`. It has no schedule yet.
- In the cluster it is called `api-gateway`: the Application, the namespace and the tenant file. The Rollout is `iam-gateway`.

**Before its first promotion** test must have served an earlier release too, as for every service: the very first release has
no canary and cannot be promoted. And the tenant needs `syntheticLoad.prod: true`. The gate reads only the chart, not the
tenant. Without the load the canary in prod gets no requests, and its analysis cannot pass.

**Nothing measures `iam-control`.** Only `iam-gateway` has an analysis. A release whose `iam-control` gets ready but answers
wrongly passes every gate here. After an aborted canary of `iam-gateway` it also keeps the new image until the watch ends.

Its first reviewed commit and its merger are in `scripts/_release_origin.py`. Merge its pull requests as a squash, or the check
refuses the release. The first promotion soaks 30 minutes, as for every service without `deploy/prod`.

`service-rollback.yml` works the same for both. The records of prod decide, and no public page is asked.

**An aborted canary takes the whole hour of the watch.** The workers of user-service have no canary and keep the new
image, so two images run until the watch ends with `unfinished` and puts the old release back. No visitor is on the new
version of the web pods meanwhile.

## How prod moves

`deploy/prod` in the service repository holds one file, `deploy/chart/release.yaml`. It has no history of `main` and no
workflow, so nothing on it can run. Argo CD of the prod cluster reads only that file. Every promotion and every rollback
is one new commit by `vilna-release` with a new tag `prod/<YYYYMMDD>.<number>` (date in UTC). The branch never moves back.

The job `promote` takes the App token and refuses unless all of this is true right before the write:

- the plan is from the same attempt of the same run, and not older than 20 minutes. "Re-run failed jobs" is refused; start
  a new run instead;
- `deploy/prod` is at the commit that the plan was made for, and `main` still names the planned release;
- the owner has lifted every `hold-prod` issue. An error or an unclear answer counts as a refusal.

GitHub then accepts the commit only if it follows the current one.

### Stop promotions

| Stop | Works |
| --- | --- |
| Open an issue with the label `hold-prod` in the service repository | **At once.** It is read again as the last step before the write |
| Set `PROMOTION_AUTOMATION_ENABLED` (for the CRM `CRM_PROMOTION_AUTOMATION_ENABLED`, for user-service `USER_SERVICE_PROMOTION_AUTOMATION_ENABLED`, for api-gateway-service `API_GATEWAY_PROMOTION_AUTOMATION_ENABLED`) to anything but `true` | For jobs that start later. A running job continues, and it is not checked whether a run that already waits sees the new value. The watch and its rollback go on; do not delete the variable, because only without any value they stop too |

Use the issue in an emergency. Anybody who may label issues in the service can set it. **Only the owner (`@Kravalg`)
lifts it,** by closing the issue or removing the label. When anybody else does that, the hold goes on. The workflow reads
from the events of the issue who did it. Two gaps remain: an administrator can delete an issue, and a hold that somebody
sets and takes away again between two looks (15 minutes or more) is not remembered.

### The state of a deployment

Every commit on `deploy/prod` has one state. It is read from the branch and its protected tags, never from an earlier run:

| State | Recorded as | Next promotion |
| --- | --- | --- |
| Healthy | Tag `prod/healthy-<commit>` | Possible |
| Failed, and nothing was put back: there was nothing older, or it was a rollback itself | Tag `prod/failed-<commit>` and a `hold-prod` issue | Possible when the owner has lifted the hold |
| Unknown: it is being watched, or nobody has watched it to the end | Nothing | **Refused**, however much time passes |

A rollback is possible in every state. It is a deployment too, so it is watched and gets a state like any other.

In every run the job `watch` looks at the head of `deploy/prod`, also when the promotion failed or was cancelled. If its
state is unknown and the tenant catalog has `deploy.prod: true`, it asks both prod hosts which commit they
serve, every 30 seconds (every 180 while both versions answer), for at most an hour. It holds no key. The job `settle` then acts:

| Verdict | When | Action |
| --- | --- | --- |
| `healthy` | Only the new commit answered for 5 minutes | Records it |
| `failed` | The new commit answered and then not once for 5 minutes (the cluster aborted the canary, or the site is down), or it never came within the hour. The first deployment has the hour too, because there is no site before it | Writes the `hold-prod` issue, puts the release before back, and fails the run |
| `unfinished` | The old commit still answers in some of the requests after the hour | The same |

One look is 20 requests (10 for each host, so 10 for the CRM), each on a new connection, and `healthy` needs 10 looks in a row in which **every** answer is the
new commit. So a canary that is only partly out never counts as healthy. `unfinished` covers a canary that waits for ever
because its analysis got no metrics or no load. The hour is the planned time of a rollout (about 20 minutes) and a margin;
so a release whose canary steps can take more than 40 minutes is not promoted. An analysis step counts as 10 minutes, and
a pause without a duration as endless.

**The pace is slower while both versions answer.** The cluster counts every request as a visitor, and the analysis
metric `visitor-latency` judges only when stable and canary each get 0.5 visitor requests a second. So after a look in
which the new commit and another one answered, the watch waits 180 seconds instead of 30. A look is 10 answers of
every host. For the website that is about 0.11 requests a second for both versions together, for the CRM half of it.
After every other look (only the old commit, only the new one, or an unclear one) the pause stays 30 seconds. A verdict
still needs the same 10 full looks, so `healthy` and `failed` rest on as many answers as before. Only the end of a
canary is noticed up to 150 seconds later. In the last 13 minutes of the hour the pause is always 30 seconds, so a canary
that ends late still gets its verdict. The watch prints one line
whenever the set of answering commits changes, and records when the new commit answered first and last, and when the
first look without it ended. `settle` writes these times into the issue of a `failed` deployment, with a hint which
AnalysisRun to open when you can read the prod cluster.

A watch that was cancelled or crashed gives no verdict, and the next run starts it again. When the cluster has aborted a
canary, the old version already serves everything, and the rollback only makes Git agree. When the canary is paused, the
rollback is what ends it.

**An unhealthy rollback is never rolled back.** The issue is written or gets a comment, the run fails, and prod needs a
person. Otherwise two bad versions could replace each other for ever.

**The issue** mentions the owner and names the commit, the version, the run and what to check. While a hold is active, it
gets a comment instead of a second issue. **The owner closes it when prod is healthy.** The release that was put back never returns; the next newer one can. **If
metrics or load are missing, repair them first,** or the next release will be put back too.

**If a deployment never gets a verdict,** look at the summary of the job `watch`: it says what it waits for. Then fix the
site or start a rollback.

An outage during the watch that the release did not cause also puts the old release back. Later failures are not watched
here; they are the work of the alerts.

### How fast a bad version is gone

| Case | Who acts | Visitors get only the old version again after |
| --- | --- | --- |
| The analysis finds the canary bad | The cluster, alone | About a minute after the bad measurement |
| The same, seen from outside | The watch puts `deploy/prod` back to the version that already serves everything | No effect on visitors. About 10 to 12 minutes: 5 minutes of answers, up to 150 seconds more if the abort came during the slow pace, two jobs, and the sync |
| The canary is paused, because metrics or load are missing | The watch | About 65 minutes: the hour, two jobs, and the sync. Until then the canary has at most 80 % of the requests |
| A person starts **Service rollback** | The workflow | Under 3 minutes after its commit during a canary: 90 seconds until Argo CD sees it, and the sync. After a finished canary the old version runs all canary steps, unless the chart has a `rollbackWindow` |

These are targets from the settings. **None of them was measured yet,** only a normal canary in test
([record](website-prod-record.md#drills)). Owner step 17 measures in test how fast the cluster
aborts, and how fast a commit arrives. Step 25 measures a rollback in prod. The 5 minutes and the hour are fixed settings
of the watch.

### Measure from outside

One command shows what visitors get while a canary, an abort, a rollback or a restart runs. It needs no credentials and
reads only `/version.json`:

```bash
make measure-site HOST=vilnacrmtest.com UNTIL_SETTLED=1
```

Start it **before** the merge or the workflow, on a machine that stays awake. Ten clients send about 35 requests a second.
These requests are visitors for the cluster, so they also make `visitor-latency` judge. Do not run it against prod
during a canary that is meant to decide on real visitors.
Every 10 seconds a line shows the share of each version. It ends:

- with `UNTIL_SETTLED=1`, when two versions answered and then one alone for 5 minutes, whichever it is;
- with Ctrl-C at any time (`make` then adds `Interrupt`, which is no failure), and always after 120 minutes (`MINUTES=<number>` changes that).

The report has the requests per second, the codes, each bad answer, the first and last answer of every version, the longest
time without a good answer, and start and end of each share of the requests. The shares are found in the answers and not
read from the cluster, so 49 % or 51 % is a weight of 50. All answers are in `.artifacts/measure-<host>-<time>.jsonl`. To
print the report again: `python3 scripts/measure_site.py --report <file>`.

- **The clients count as visitors in the analysis of the canary.** More than one 5xx among them can abort it.
- **An error name instead of a code** (`TimeoutError`, `gaierror`) means that no answer came. It can be your own network, so
  open another site before you blame the cluster.
- **`from the cache of Cloudflare`** means that the answer says nothing about the cluster.

**Test has no rollback.** Nobody can put an older `release.yaml` back on `main`, because the [shape
check](#only-the-release-app-changes-releaseyaml) admits only newer releases from `vilna-release`. The cluster aborts a bad
canary, and the way out is a newer release: revert the code on `main` and merge its release pull request.

**Wait 20 minutes after a bad canary before the next release, in test and in prod.** Traefik counts by Service and not by
version, so a good version that follows sooner can be aborted for the errors of the bad one. When that happened, release
again ([why](vilna-service-chart.md#the-next-version-after-a-bad-one)).

### Roll back

Start the workflow **Service rollback** (`service-rollback.yml`) on `main`. Only maintainers may. No stop above blocks it.

- Without a tag it takes the newest tagged release that is older than the current one. Run it again to go back further.
- With `tag`, for example `prod/20261222.1`, it takes exactly that deployment. The tag must be on `deploy/prod`.

It writes the record of the tag and nothing else, so only something that was in prod before can come back. A release that
failed in prod, or that a rollback has replaced, is refused as a target, by name too. The commit that
was replaced, and every older one, is never promoted again. **A newer release still is.** Open a `hold-prod` issue first if
that is not wanted. If a promotion writes at the same moment, one of the two fails; start the rollback again.

## Only the release App changes `release.yaml`

`.github/workflows/service-ci.yml` checks every pull request to `main` of a service:

| Pull request | Result |
| --- | --- |
| Does not touch `deploy/chart/release.yaml` | Passes |
| Adds the file as the placeholder of a new service | Passes |
| Opened by `vilna-release`: one commit, one changed file `release.yaml` with mode 100644, a newer release, and signed artifacts of exactly the commit that it names | Passes |
| Opened by `vilna-release`: one commit to one existing file `deploy/flags/<env>.yaml`, and `main` requires `flags / Flags lint` | Passes. That check lets only the [kill of a flag](experiments.md#the-exception-for-a-kill) through. The flag file on `main` must still be the one that the commit started from, else an old kill could switch a flag on |
| Anything else that touches the file, or from `vilna-release` anything else at all | Fails |

Author, committer and the "verified" mark of a commit are not used: GitHub signs a squash merge with the name of the author
of the pull request, whoever merges it. The proof is in the artifacts. The certificate of each signature names the source
commit, so digests of another commit do not pass. The check needs no credential for that, only public packages.

Everything is read at the commit of the run: its files, its parent, `release.yaml`. The pull request is read again at the
end, and a new commit fails the run; that commit gets its own run. `release-pr.yml` works the same way, verifies the
artifacts in every run before it opens or merges, and names the verified commit in the merge call.

The service calls it with this workflow. `pull_request_target` takes the workflow from `main`, so a pull request cannot
change the check that judges it. The job checks out only `main` of bootstrap-infrastructure and has no secret.
First [allow this event](crm-launch.md#allow-pull_request_target) in the service, or the check never starts.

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
release pull request, and only the commit that it has verified. GitHub refuses the merge until the required check has
passed and the rules let the App skip the approvals. So the same run tries every 30 seconds for 30 minutes, and then
fails; the pull request stays open. Without the variable a person merges. The settings, their way back and their price are
in [Automatic releases](automatic-releases.md).

### Kafka grants

A second job of the same workflow, `release / Kafka grants`, compares what the service declares below
`vilna-service.kafka` with [`grants.yaml`](kafka.md) of `main` here. It reads `deploy/chart/values.yaml` with `values-test.yaml`
and `values-prod.yaml` at the commit of the pull request and runs the check of the Job `kafka-provision` itself, so for the same
declaration both give the same answer. A topic or right that nobody granted fails the job before the release and not during it. It
runs no code of the service. A service that declares nothing passes.

The job helps to find a mistake early; it is no protection. A service can change its own chart, and an `alias` of the
library chart or templates of its own are not seen here. The Job in the cluster decides.

A grant and the service that uses it are two pull requests: merge the grant first, then run the job again.
The job reads `main`, the Job in the cluster reads the rights that Argo CD has synced there. So release the service only
when the add-on `kafka` of that environment is synced with the grant.

The service gets the job when it raises the commit SHA of `service-ci.yml`. It is not a required check: the owner adds
`release / Kafka grants` to the ruleset once every service has it.

### Proposed rules for `main`

The same for `website` and `crm`. Since 2026-12-24 both have the first two. A bypass covers all rules of a
ruleset, so there are three:

| Ruleset | Rules | Bypass |
| --- | --- | --- |
| `main: checks` | Pull request with 0 approvals; required check `release / Release shape` and the checks of the service, each from GitHub Actions (`integration_id: 15368`) | `vilnacrm-app` and `@Kravalg`, always |
| `main: history` | No deletion; no force push | Nobody |
| `main: code needs a person` | Pull request with the approval of the owners team for every file except `release.yaml` ([command](automatic-releases.md#1-keep-code-behind-a-person)) | `vilnacrm-app` and `@Kravalg`, always |

`vilna-release` is in no bypass of these three. So it can never skip the checks, and it needs a person for every file but
`release.yaml`.

`vilnacrm-app` is in the first list because `autorelease.yml` pushes the changelog and the version number straight to
`main`, without a pull request. It must never be in the bypass of the rulesets for `release/*`, `deploy/prod` and `prod/*`. The
bypass also means that its key can push other code there without a check; the [check of the
history](#who-may-merge-released-code) keeps that out of a release. It can neither delete nor rewrite `main`, because
`main: history` is a ruleset of its own without a bypass.

**Never give `vilna-release` a bypass in a ruleset of `main`,** for example in one that asks for all approvals. The App refuses
to merge where it may bypass a ruleset of `main`, so every automatic merge would stop.

**The third ruleset is not tried yet.** If its [check](automatic-releases.md#1-keep-code-behind-a-person) fails, the owner deletes it,
automatic merging stays off, and a ruleset that asks for a review of every pull request is the next candidate, also without
a bypass for `vilna-release`.

The classic branch protection stays, because it asks for the approvals of the whole pull request. `vilna-release` gets its only
exception there, and only after the third ruleset is checked ([step 2](automatic-releases.md#2-let-the-app-skip-the-review)).

`website` has a fourth ruleset, `main: PR only, no direct push` (29735634). It stays. It lets `@Kravalg` push directly. Such a push
has no pull request, so nothing after it can be released until `BASELINES` is moved.

## Manual run

A maintainer can start the workflow with optional inputs. One run serves one service: `service` names it, and without a
choice it is `website`. For the CRM choose `crm`, and `user-service` for that service. The other backend services are in the list too, and are refused until their
[baseline](backend-launch.md#order-in-test) is set. `source-sha`
releases that published commit of `main` instead of the newest one; it must still be newer than the released commit.
A third one, `allow-stale-predecessor`, is only for [an urgent fix](#an-image-keeps-the-files-of-the-last-release).
There is no input for a digest.

## Owner steps

**What is left until the website serves in prod is in [Website launch](website-launch.md)**, with the Cloudflare and
bucket steps that this table does not have. This table gives the reasons and the details of the release steps.

Everything is off until these steps are done. **Do them in this order.** "Claude" means a pull request or a command that
Claude prepares; the owner merges it or approves the environment. The exact settings and the reasons are in the design
note, "Before the key exists".

**Prepare**

| # | Who | Step |
| --- | --- | --- |
| 1 | Done | Environments that admit only `main`: `publish` in `website`, `release` and `library-chart-publish` in bootstrap-infrastructure |
| 2 | Owner | **Signing key (O1).** Follow [service-publish.md](service-publish.md#owner-key-set-up-human-only). Store `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` in the environments `publish` and `library-chart-publish` |
| 3 | Claude | Commit the public key `platform/signing/cosign.pub`. This publishes the library chart `vilna-service` |
| 4 | Owner | Make the package `charts/vilna-service` public |
| 5 | Claude | **Website work.** The chart `deploy/chart` with the published library chart, in test and in prod with the values that the [gates](#promotion-to-prod) ask for; the caller of `service-publish.yml` with `paths-ignore: [deploy/chart/release.yaml]` and the build argument `COMMIT_SHA=${{ github.sha }}`; `/version.json` with `Cache-Control: no-store`; the caller of `service-ci.yml`. The owner merges each of these pull requests himself and without auto-merge, or the [check of the history](#who-may-merge-released-code) refuses the release |
| 6 | Owner | Set the variable `WEBSITE_PUBLISH_ENABLED` to `true` in `website`. After the first publish make the packages `website` and `charts/website` public. The clusters and the workflows read them without a credential |

**Test**

| # | Who | Step |
| --- | --- | --- |
| 7 | Claude, owner approves | Edge, holding page and public hosts of the test cluster, in the order of [edge.md](edge.md#enable) |
| 8 | Claude | Monitoring with `website` in its `services` ([observability.md](observability.md)), and what the synthetic load needs ([vilna-service-chart.md](vilna-service-chart.md)). Without metrics and load every canary pauses |
| 9 | Claude, owner merges | `mode: Deny` and `images.mode: Deny` in `platform/addons/admission-policies/values-test.yaml` ([Changing an environment to Deny](admission-policies.md#changing-an-environment-to-deny)). The client address check of step 7 needs kube credentials, so it comes later. **Do it before step 11 or with it:** until the first service is deployed, a green e2e is proof enough. Later somebody has to look at the live pods, and nobody has credentials for that. CI refuses step 11 until both are `Deny` (TN016) |
| 10 | Owner | **Release App.** (a) Register the organisation App `vilna-release`: no webhook, repository permissions **Contents write, Pull requests write and Issues write** (Metadata read is automatic), no organisation permission. Install it on `website` only. (b) Create the five rulesets of [Rulesets for the App](#rulesets-for-the-app), and the rulesets `main: checks`, with `release / Release shape` as a required check, and `main: history` ([Proposed rules](#proposed-rules-for-main)). Create `main: checks` only when the caller of `service-ci.yml` is on `main` of `website`, or no pull request there can be merged. (c) Only then create its private key, store it as the secret `RELEASE_APP_PRIVATE_KEY` of the environment `release` in bootstrap-infrastructure, and delete the downloaded file. Set the variable `RELEASE_APP_CLIENT_ID` there to its client ID |
| 11 | Claude, owner merges | `deploy.test: true` for `website` in the tenant catalog, in one pull request with steps 9 and 13. It starts nothing: `release.yaml` of `website` has no digests before step 12 |
| 12 | Owner | Set `RELEASE_AUTOMATION_ENABLED` of bootstrap-infrastructure to `true`, and merge the first release pull request. A person merges the release pull requests until the settings of [Automatic releases](automatic-releases.md) are done, after the launch |
| 13 | Claude | The hosts of the holding page in test already belong to the website (done with step 11). Check from outside: 20 answers of `https://vilnacrmtest.com/version.json` in a row name the commit in `release.yaml` of `main` ([Hand over](holding-page.md#hand-over-to-the-website)) |
| 14 | Owner | **Switch the promotion on, before a second release.** Create the label `hold-prod` in `website`, and set `PROMOTION_AUTOMATION_ENABLED` of bootstrap-infrastructure to `true`. **Confirm two points first.** (a) For this release the site reports its own health, see [The risk that remains](#the-risk-that-remains). (b) After a promotion has finished, a rollback takes about 11 to 22 minutes, because the old version runs all canary steps again and the fast rollback (`rollbackWindow`) stays off. This is an estimate from the steps. During a canary the cluster stops a bad version by itself, much faster ([How fast a bad version is gone](#how-fast-a-bad-version-is-gone)). Nothing reaches prod yet, because no cluster follows `deploy/prod` |
| 15 | Claude | Wait until a run of `promote.yml` says `test serves` the first release ([start it by hand](#when-the-workflows-run) if the schedule is late). The history starts empty, and only a release that follows an observed one can pass. If the second release came too early, release one more |
| 16 | Owner | This release also becomes the first one in prod, and no gate checks that the chart accepts the prod values. The website chart refuses them until `missingChunksNotCached` is set in `values-prod.yaml`, after the [cache rule](cloudflare-edge-tls.md) was checked in test. Then merge the second release pull request, and no other for about an hour after its canary has ended ([why not two](#the-first-promotion)). Then the first promotion creates the branch `deploy/prod` |
| 17 | Claude, owner merges | Measure in test, when `deploy/prod` exists: a bad version that the cluster aborts, and a newer release during a canary ([How fast a release arrives](platform-tenancy.md#how-fast-a-release-arrives)). **The steps and the bad version are in [Release drills](release-drills.md)**, drills 1 and 2 |

**Prod**

Visitors reach the new cluster only from step 22 on, after the website was deployed there and got its hosts.

| # | Who | Step | Way back |
| --- | --- | --- | --- |
| 18 | Claude, owner approves | Steps 7 to 9 for the prod cluster, except the public hosts and the client address check. Step 9 means `values-prod.yaml` here, with both modes in `Deny` before step 20. Prepare the pull requests of steps 20 to 23. The owner writes down the DNS records that the apex, `www` and `app` have now | Nothing reaches visitors |
| 19 | Owner | **Pause the watch.** Only when `deploy/prod` exists and no run of `promote.yml` is in progress: **delete** the variable `PROMOTION_AUTOMATION_ENABLED`. Any text in it, also `false`, keeps the watch on, and the watch would call the website `failed` after an hour without public hosts | Set it to `true` again, but not between steps 20 and 23 |
| 20 | Claude, owner merges | `deploy.prod: true` in the tenant catalog. Never before `deploy/prod` exists, because Argo CD stops the whole set when the branch is missing | None needed: nobody can reach the pods. Do not revert, because without `deploy.prod` no release and no rollback reaches prod |
| 21 | Claude, owner merges | In one pull request with step 20: take the apex and `www` out of the hosts of the holding page in prod ([Hand over](holding-page.md#hand-over-to-the-website)) | A new commit that lists the two hosts again, not a revert |
| 22 | Claude, owner approves | **Prove the website on `www`.** `publicHosts` of the prod stack with `enabled: true`, `serve: true` and `hosts: [www]`, in one apply. If `www` still has an old record, delete it after the plan and right before you approve the apply; otherwise the apply fails, without harm. Claude then checks from outside: 20 answers of `https://www.vilnacrm.com/version.json` in a row name the commit in `release.yaml` of `deploy/prod`, and the pages and their scripts load. **Do not go on before that** | The way back of step 21 for the holding page, or `serve: false`. For an old record, see below |
| 23 | Owner | **DNS cutover.** `hosts: [apex, www, app]` in one apply; `serve` stays `true`. If a name still has an old record, delete it after the plan and right before you approve the apply ([Public hosts](cloudflare-access.md#public-hosts-s310)). Claude repeats the check of step 22 on the apex. `app` shows the holding page | The same as in step 22 |
| 24 | Owner | **End the pause:** set `PROMOTION_AUTOMATION_ENABLED` to `true`. The next run of `promote.yml` watches both hosts and records `healthy` after about five minutes | If it says `failed`, nothing older can be put back: do the way back of step 22, close the `hold-prod` issue when prod is healthy, and release the next version |
| 25 | Owner | During the canary of the next release start **Service rollback** once, and note the time from its commit until only the old version answers ([drill 3](release-drills.md#drill-3-rollback-during-a-canary)) | The release that was replaced does not come back; the next one does |

- **Today no visitor can see a gap.** On 2026-12-22 the public DNS had no address for the apex, `www` and `app` of
  `vilnacrm.com`. So there is no old site under these names to go back to either. Look again in step 18. If `www` has a
  record then, its visitors get the new website from step 22 on, before the apex.
- **Back to an old record:** the owner writes the noted value into the record in the Cloudflare dashboard. That takes
  effect without an apply, but the nightly drift check reports it until the stack is changed too. `serve: false` is no way
  back, because every host then answers 404.
- **The proof runs through `www`,** because nobody has credentials for the live clusters
  ([Cloudflare Access](cloudflare-access.md), "Follow-ups"). It covers more than a look into the cluster: DNS, the tunnel,
  the edge and the pods. Until step 22 the state of the website in prod is not known.
- **One apply for records and routes.** With two, every host answers 404 in between. Within one apply the order is not
  fixed, so some 404 answers for a few seconds are possible.
- **Deleting an old record leaves a gap** until the apply has made the new one. Resolvers may keep the answer "no such
  name" for up to 30 minutes, the value in the zone today.
- **The pause loses nothing.** The observations stay in the artifact for 90 days, and `deploy/prod` stays without a
  verdict, so nothing newer can be promoted. Nobody watches test or prod until step 24, and the next release soaks for two
  full hours after it.
- **The holding page and the website never share a host for visitors.** Between steps 20 and 21 both routes name the apex
  and `www`, and the older one, the holding page, must win. Nobody can reach either in prod then. Whether
  Traefik does it is not proven, because test never had both routes for one host.
- **The first version in prod has no canary.** There is nothing to compare it with, so only step 22 and the watch judge it.

The next promotion waits until this first deployment is healthy. After it, do
[After the first release](#after-the-first-release).

### Rulesets for the App

Only `vilna-release` may write `release/*`, `deploy/prod` and the tags `prod/*`; nobody may rewrite the last two. The files
are in [docs/rulesets/website](rulesets/website). Run this once, as an administrator of `website`, after the App is
installed. For `crm` run it before the App is installed there ([CRM launch](crm-launch.md), step 4). In the files the App has the number 0, which GitHub refuses, so a forgotten number creates nothing.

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

### The risk that remains

**The key of `vilnacrm-app` is still easy to read.** A workflow on any branch of five repositories can read it
([list](github-actions-secrets.md#organisation-github-app-key-issue-370)). Checked on 2026-12-23: the key alone **cannot**
merge to `main` of bootstrap-infrastructure, where the lists, these workflows and the platform live. The ruleset `main`
asks for two approvals, one from the code owner, and only `@Kravalg` may bypass it. The App may bypass only the older
classic protection. So this protection rests on one ruleset: never add the App to its bypass, and do not switch the ruleset
off. What the key can do: push code to any open pull request (look at the last commit before you merge), and bring code
to `main` of `website` without a review. The [check of the history](#who-may-merge-released-code) keeps such code out of
a release.

**The site reports its own health. The owner confirms or refuses this at step 14.** The soak and the verdict about prod
read `/version.json`, which the released website serves. A malicious release could always answer with the expected commit.
Two things stand against it: only code that a listed person merged and that our workflow signed is deployed, and the
canary analysis of the cluster judges with the metrics of Traefik, which the website cannot write. A signal that the
workload cannot write is proposed in #870. If the owner refuses, leave the promotion off until #870 is done.

### After the first release

The owner decided on 2026-12-22 to do these two steps after the first release. Write the dates, the measurements and the
7-day window into the [website prod record](website-prod-record.md).

1. **Old App key.** Done for `website`: `autorelease.yml` reads the key from the environment `org-deploy-app`, which admits
   only `main`, and the organisation secret is no longer visible there. Five repositories are left
   ([steps](github-actions-secrets.md#organisation-github-app-key-issue-370)).
2. **Review on `main` of `website`.** The classic branch protection asks for 1 approval and the code owner, but it
   exempts `@Kravalg`, the App `vilnacrm-app` and all administrators, and it requires no check. Remove both names from the
   exemption list, and keep `vilna-release` there if [Automatic releases](automatic-releases.md) are on, and enforce the rules for administrators. Require the checks by name, each from GitHub Actions
   (`integration_id: 15368`). If you move to the file `config/main-ruleset.json` of `website`, first set its
   `bypass_actors` to an empty list.

**Until both are done, anyone with push access to one of these five repositories can get unreviewed code into `main` of
`website`.** Such a build is signed like any other. Only the check in
[Who may merge released code](#who-may-merge-released-code) keeps it out of a release.

## Checks when something is wrong

| Message | Meaning |
| --- | --- |
| `platform/signing/cosign.pub is missing` | Owner step 3 is not finished |
| `a package is not published yet or is not public` | No publish yet, or owner step 4 or 6 is open |
| `cosign verify failed` | The build is not proven to come from `main` through `service-publish.yml`. Do not release it by hand |
| `does not descend from the released` | A downgrade, or `main` of the service was rewritten |
| `is not on the list of mergers`, `has no merged pull request`, `is by an App and changes` | See [Who may merge released code](#who-may-merge-released-code) |
| `the publish run of … is no success` | A notice. The run still works, failed or was cancelled. Correct the cause in the service and re-run its failed jobs, or push to `main` again |
| `was not built on the released image` | A notice, no error. Push to `main` again, see [An image keeps the files of the last release](#an-image-keeps-the-files-of-the-last-release) |
| `is not in a canonical form` | Someone edited `release.yaml`. Restore the last file that the App wrote |
| `lacks Cache-Control: no-store`, `may come from a cache`, `names no commit` | The test site does not prove what it runs. Fix the header, the cache rule or the build argument `COMMIT_SHA` of the service |
| `several commits answer` | A canary is running or paused in test |
| `main names several artifacts for it` | One commit was published twice. Release a newer commit |
| `test does not serve ... after its merge` | The canary in test was aborted or is paused. Look at the Rollout and its AnalysisRun. If a bad canary ran less than 20 minutes before it, the abort can be wrong: release again |
| `the observations of run ... cannot be used` | A download failed. The next run tries again; see [Promotion to prod](#promotion-to-prod) |
| `failed in prod or was rolled back` | Such a release never comes back. Name an older tag |
| `on deploy/prod has no verdict` | See [The state of a deployment](#the-state-of-a-deployment) |
| `the plan is of run`, `the plan is too old` | A job was started again alone, or waited too long. Start a new run |
| `deploy/prod moved after the plan was made` | A rollback or another promotion came first. The next run plans again |
| `has no such tag` | The name is wrong, or the tag is not on `deploy/prod` |
| `changed after the plan was made` | Another release was merged meanwhile. The next run plans again |

To stop trusting an old version of `service-publish.yml`, raise `SIGNER_FLOOR` in `scripts/_release_signatures.py`.
Services must then pin a commit of our `main` that is not older. Remove the old commits from
`platform/signing/workflow-commits.txt` and from `workflowCommits` of the add-on `policy-controller` in the same pull
request: clients and the cluster read those lists. Platform CI fails on a commit that is older than the floor.

- **Routine:** wait until test and prod of every service run an image of a newer version and no older release is needed for a
  rollback. An older release is refused for prod from then on.
- **The old version is no longer safe:** do it at once. With `policy-controller` in mode `enforce`, the pods of an old image
  then cannot start again, so publish and release new images right away.
