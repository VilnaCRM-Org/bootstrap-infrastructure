# CRM launch: from the prepared platform to `app.vilnacrm.com`

The order of all steps until the CRM app answers on `https://app.vilnacrmtest.com` and then on
`https://app.vilnacrm.com`. The platform side was prepared in issue
[crm#417](https://github.com/VilnaCRM-Org/crm/issues/417) and was merged switched off on 2026-12-24. Tick a step only when you
saw what the column "Must be seen" says. Otherwise stop.

**Where we are, 2026-12-26, 00:00 Asia/Tbilisi.** The CRM serves in test and in prod. Open is the uptime check of step 15.
Times without a date in this table are from 2026-12-24.

| Step | State | Seen |
| --- | --- | --- |
| 1 | Done | Merged at 02:16 ([bootstrap-infrastructure#901](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/901)) |
| 2 | Done | Merged at 15:14 ([crm#452](https://github.com/VilnaCRM-Org/crm/pull/452)), with the publish switch off |
| 3 | Done | The two rulesets are active in `crm`. The environment `publish` accepts only `main`. The publish switch is on since 17:12, and [crm#454](https://github.com/VilnaCRM-Org/crm/pull/454) was merged at 20:49. The first two attempts of [its run](https://github.com/VilnaCRM-Org/crm/actions/runs/51628309119) did not publish, because the signing key could not be read. The third one published the image and chart `0.1.0` of `0dbe0bb2b677` on 2026-12-25 at 14:17 |
| 4 | Done | The three rulesets `only the release App` have `vilna-release` as their only exception. Both packages are public: without a login, the chart can be pulled by digest and renders for test, and the signatures and attestations of both are valid. The App works in `crm`: it opened [crm#455](https://github.com/VilnaCRM-Org/crm/pull/455) on 2026-12-25 at 14:22 |
| 5, 6 | Done for test | Test apply with one update, then merged at 15:12 ([bootstrap-infrastructure#911](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/911)). The status page showed every Application Synced and Healthy at 15:30 |
| 7 | Done for test | Merged on 2026-12-25 at 19:20 ([bootstrap-infrastructure#919](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/919)), after the first release |
| 8 | Done | The first release, [crm#457](https://github.com/VilnaCRM-Org/crm/pull/457), was merged on 2026-12-25 at 19:14. `https://app.vilnacrmtest.com/version.json` names its commit `eeb5353e`, and a missing file under `/static/` gives 404 with `no-store` twice |
| 9 | Done | [crm#458](https://github.com/VilnaCRM-Org/crm/pull/458) set `missingChunksNotCached: true`. The second release, [crm#459](https://github.com/VilnaCRM-Org/crm/pull/459), was merged on 2026-12-25 at 21:24 and promoted: `deploy/prod` names `1d6113dd` |
| 10 | Done | One update in the prod apply, then merged on 2026-12-25 at 22:23 ([bootstrap-infrastructure#942](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/942)). A missing file under `/static/` on `app.vilnacrm.com` gives 404 with `no-store`, never from the cache |
| 11, 12 | Done | The variable is deleted, and `deploy/prod` of `crm` exists since 2026-12-25 |
| 13 | Done | [bootstrap-infrastructure#944](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/944) was merged on 2026-12-25 at 23:08, and the owner saw `crm-prod` Synced and Healthy. [bootstrap-infrastructure#945](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/945) was merged at 23:37. **The CRM serves since 23:38**: 20 of 20 answers of `/version.json` name `1d6113dd`, and a missing file under `/static/` gives 404 with `no-store` twice |
| 14 | Done | The variable is set again, and the [run](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51838101089) of 23:41 gave the verdict healthy. The tag names the commit of `deploy/prod`, not the release: `prod/healthy-b91b3b7c…` |
| 15 | In progress | The [site probe](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51838106143) finds every host ok. That run is red for another reason, the late state backup ([bootstrap-infrastructure#943](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/943)). Open: `uptime-check.yml` in `crm` |

- **Owner** is `@Kravalg`. **Claude** prepares pull requests and checks from outside; the owner merges.
- The website serves in prod since 2026-12-23, 23:33 Asia/Tbilisi ([Website launch](website-launch.md)). Before part 3 its
  release must have the tag `prod/healthy-<commit>` in `website`.
- **Sign-in does not work until the API runs in the clusters.** The app is served whole, but it can call no API. The owner
  accepted this for test and prod on 2026-12-24: the website and the CRM come before the backend.
- **Permanent** marks what nobody can take back.
- Every `gh` command names its repository. Keep the `-R`: the same command in a folder of `crm` works on the wrong one.

## What step 1 brought

The state right after step 1. Later steps changed it: since step 6 the platform side of test is on, since step 8 the CRM
serves `app` of test, and step 10 switches the platform side of prod on.

| Part | State after step 1 |
| --- | --- |
| Tenant `crm` (`platform/tenancy/tenants/crm.yaml`) | Argo CD creates the namespaces `crm` and `crm-test` on **both** clusters, as for every tenant: quota, limits, network policies and the read right of Traefik. No pod runs there. `deploy.test` and `deploy.prod` are `false` |
| Admission policies | Three lists get entries for the CRM: no Secret in its two namespaces, one binding and one account for its rollouts controller. The binding of each rollouts controller now counts only in the namespaces of its own service |
| Add-on `argo-rollouts-crm` | An Application without objects. A second controller, because v1.10.2 watches one namespace or all of them |
| Edge, holding page, observability, status page | They render the same objects as before. `app` stays on the holding page |
| `promote.yml`, `service-rollback.yml` | Runs for the website work as before. The CRM has its own schedule, and its jobs are skipped until its own switch is on |
| `release-pr.yml` | The CRM has its own schedule there too. Its runs say `none` until `release.yaml` exists in `crm` |
| Cloudflare cache rule | Not created until the apply of step 5, for test only. In prod the switch `edgeCache.app` comes with step 10 |

## One service cannot stop the other

| Topic | How they are separate |
| --- | --- |
| State | The artifact is `promotion-state-<service>`. The branch `deploy/prod`, the tags `prod/*` and the label `hold-prod` are in the repository of the service |
| Runs | One run of `promote.yml` or `service-rollback.yml` works for one service. The concurrency groups of the CRM end in `-crm` |
| Switch | `CRM_PROMOTION_AUTOMATION_ENABLED` for the CRM, `PROMOTION_AUTOMATION_ENABLED` for the website. An empty one never falls back to the other |
| Token | The App token of a run is limited to the repository of its service |
| Checks | Signature, merge origin (`BASELINES`), soak, probes and watch are the same code with the values of the service. So is the rule that an image [keeps the files of the last release](service-release.md#an-image-keeps-the-files-of-the-last-release) |
| Cluster | Own namespaces, quota, project and rollouts controller. The controller has no right in the namespace of the website |

A broken `release.yaml` in one repository, also one that is no text, refuses only the release of that service.

Six things are still shared:

1. **The branch `deploy/prod` of `crm` must exist before `deploy.prod: true`.** Argo CD reads all services in one
   ApplicationSet. A missing branch stops the updates of the website too. A `release.yaml` that is not valid YAML probably
   does the same, in test from step 7 on. It was not tried. The required check `release / Release shape` refuses such a file.
2. `RELEASE_AUTOMATION_ENABLED` and `RELEASE_AUTO_MERGE` count for both services. Each service has its own runs of
   `release-pr.yml`, and the App merges only where the [rules of the service](automatic-releases.md) are complete.
3. Traefik, the metrics store and the nodes. Step 6 restarts Traefik once.
4. The entry point for the synthetic load. Its listener has no host, so after step 6 a route of the CRM could name a host
   of the website there. Visitors never use it. The website canary would lose its requests and pause. Step 2
   checks the hosts of the chart.
5. The soak of the [first promotion](service-release.md#the-first-promotion) is 30 minutes for every service. The owner
   decided it for the website. It fits the CRM only because nobody visits it in prod before step 13.
6. The schedule of GitHub, which drops most runs ([why](service-release.md#when-the-workflows-run)). Start a run by hand:
   `gh workflow run promote.yml -R VilnaCRM-Org/bootstrap-infrastructure -f service=crm`. Without the input it is a run for the website.

## Decisions of the owner

Decided on 2026-12-24: the CRM gets its own rollouts controller, not one with rights in all namespaces. It costs 50m CPU and
128 MiB in test, twice that in prod.

Also decided on 2026-12-24. The conditions stay:

| Decision | Condition |
| --- | --- |
| The robot may merge CRM releases too, with the shared switch `RELEASE_AUTO_MERGE` | The [settings of the automatic releases](automatic-releases.md#the-settings) are done for `crm` too, after step 9. They are the same as for `website`: the ruleset `main: code needs a person` demands the review by a person for every file except `release.yaml`, and only then the App may skip the approvals of the classic protection. Until then a person merges |
| The app may be public on `app.vilnacrm.com` before the API exists | None. Visitors see the sign-in page and cannot sign in. On 2026-12-24 neither `api.vilnacrm.com` nor `api.vilnacrmtest.com` resolved. The API may be public too when it comes |

## Part 1: before the first release

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | Merge the platform pull request | Status page of test: `tenancy-crm`, `argo-rollouts-crm` and every other Application are Synced and Healthy | Revert. The two empty namespaces stay |
| 2 | Owner | In `crm`, with the publish switch **off**, merge **one** pull request, from the branch `feat/417-k8s`. It has the image, the chart and the workflows, also the caller of `service-ci.yml` and `chart-testing.yml`. It must bring [these things](#what-crm-must-bring). **From now on the owner merges every pull request to `main` of `crm`, without auto-merge.** Another merge stops every CRM release until a reviewed pull request here moves `BASELINES` in `scripts/_release_origin.py` | `gh variable list -R VilnaCRM-Org/crm` does not show `CRM_PUBLISH_ENABLED`. The checks on `main` are green, and the jobs of `publish.yml` are skipped. The chart renders HTTPRoutes only for `app.vilnacrmtest.com` and `app.vilnacrm.com` | Revert |
| 3 | Owner | In `crm`, in this order: (a) First [allow `pull_request_target`](#allow-pull_request_target) for `.github/workflows/service-ci.yml`, or the check `release / Release shape` never starts. Then the rulesets [`main: checks` and `main: history`](service-release.md#proposed-rules-for-main). `main: checks` requires **two** checks: `crm chart` and `release / Release shape`. The second one runs from `main`, so it can be required only after the merge of step 2. (b) The environment `publish` for `main` only, with `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` ([Service publish](service-publish.md)). (c) **Only then** `gh variable set CRM_PUBLISH_ENABLED -R VilnaCRM-Org/crm --body true`. (d) Merge one more pull request, any that changes more than `release.yaml`. Only a push to `main` publishes, so the pull request of step 2 publishes nothing. Leave the packages private until step 4 is done | After (a), a new pull request runs both checks and reports them as required. After (d), the publish run is green, with a signed image and a chart of the same commit | `gh variable delete CRM_PUBLISH_ENABLED -R VilnaCRM-Org/crm`. Then `autorelease.yml` pushes the old image again |
| 4 | Owner | In this order: (a) Install the App `vilna-release` on `crm` too. GitHub accepts it as an exception of a ruleset only in a repository where it is installed. (b) In `crm`, the five [rulesets for the App](service-release.md#rulesets-for-the-app) (the same files, with `crm` in place of `website` in the command), and `gh label create hold-prod -R VilnaCRM-Org/crm`. (c) **Only then** make the packages `crm` and `charts/crm` public. Do (a) to (c) without a break: between (a) and (b) nothing guards the release branches. While the App is not installed and they are public, each scheduled `release-pr.yml` run is red. The App gets no exception on `main` here: not in a ruleset, and not yet in the classic protection, which goes on asking it for the approvals. **Never give it one in a ruleset of `main`,** because then the App refuses every automatic merge | After (b), `git ls-remote https://github.com/VilnaCRM-Org/crm 'refs/heads/release/*' refs/heads/deploy/prod 'refs/tags/prod/*'` prints nothing. As a person, `git push origin main:refs/heads/release/test` is refused. The three rulesets `only the release App` have `vilna-release` as their only exception, or no release can be made. `vilna-release` is in no list of exceptions for `main` | Remove `crm` from the installation |
| 5 | Claude, owner approves | Test apply of the pull request [platform on](#pull-request-a-platform-on) for test, for its `app: true` under `edgeCache` ([Static 404 cache rule](cloudflare-edge-tls.md#static-404-cache-rule-issue-694)). It needs nothing from `crm`, so steps 5 and 6 can come before steps 2 to 4 | 1 update of `edge-cache-static-no-store`, nothing else in the preview. The path of the rule is `/static/`; before the prod apply compare it with the built image | `app` off and an apply |

## Part 2: test

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 6 | Owner | Look at the status page: `tenancy-crm` must be Synced and Healthy **now**, or Traefik loads no route after its restart, also none of the website. Then merge the same pull request on the day of the apply. `app` stays on the holding page | Status page: `root`, `namespaces`, `argo-rollouts-crm`, `edge`, `observability` and `status-page` are Synced and Healthy, and the website still answers during the restart of Traefik. The new namespace, the projects and their users sync at about the same time, so a first failure is expected. Argo CD tries again for about 3 minutes, which may be too short. If one stays failed for 10 minutes, the next commit on `main` starts it again | A new commit with the old values. `argo-rollouts-crm` then also needs a [prune by hand](platform-tree.md#turn-it-off). In the commands there write `argo-rollouts-crm` for `argo-rollouts`, which is the controller of the website |
| 7 | Claude, owner merges | Only after steps 2 to 6, so a signed image is published and the rulesets of the App exist: pull request B, [serve](#pull-request-b-serve), for test. It takes the holding page off `app`, so not before a release can follow at once | `app.vilnacrmtest.com` answers 404 until the first release runs. That is expected, and **Contabo Site Probe** opens an issue about it. `App` on the uptime page is red for the same reason. While that issue is open, a failure of another host opens no new one. From this merge on, a release on `main` of `crm` runs in test; the cluster itself checks no signature, only GitHub does. If the first release is merged already, which is the better order, it is deployed now and the 404 should last only some minutes. Otherwise go on with step 8 at once | [Holding page back](#holding-page-back) |
| 8 | Owner | Start **Release PR** with `service` `crm` and merge its pull request in `crm`. A person merges it, also when `RELEASE_AUTO_MERGE` is on for the website: the App refuses while the settings for `crm` are missing, and that run is then red. If the newest published commit is released already, there is no pull request; check that release | After the merge of step 7, not before: 20 answers of `https://app.vilnacrmtest.com/version.json` in a row name the commit of `release.yaml`. A missing file under `/static/` gives 404 with `no-store` twice, never `cf-cache-status: HIT` | Release a newer commit, or the holding page |
| 9 | Owner | `gh variable set CRM_PROMOTION_AUTOMATION_ENABLED -R VilnaCRM-Org/bootstrap-infrastructure --body true`, then `gh workflow run promote.yml -R VilnaCRM-Org/bootstrap-infrastructure -f service=crm` | The run says `test serves` the commit. Then merge the pull request in `crm` that sets `missingChunksNotCached: true` in the prod values of the chart, and its release, and no other for about an hour after its canary. Without that value the chart refuses to render for prod. When the canary has ended, start **Promote** again with the same command. The first promotion creates `deploy/prod` in `crm`. **Permanent:** the branch and its tags | Delete the variable |

**After step 9 the robot can take over the merges.** Do steps 1 and 2 of [Automatic releases](automatic-releases.md#the-settings)
with `SERVICE=crm`, with the check of step 1 between them. Never do step 2 without step 1: the key of the App could then
bring any code to prod.

The first release has no canary. The second one is the first proof of the canary, its load and its analysis. The first
promoted release must render in prod: check `helm template` with the prod values of the chart before the merge.

## Part 3: prod

Do not stop between 11 and 14: nobody watches the CRM in prod in that time.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 10 | Claude, owner approves | Steps 5 and 6 for prod, one pull request: `/pulumi prod up`, then the merge on the same day. The apply is refused while an open issue has the label `contabo-drift-test`. The merge restarts Traefik in prod, so read [Before the merge of step 10](#before-the-merge-of-step-10) | The preview has 1 update, `edge-cache-static-no-store`, and nothing else. After the merge the website answers during the restart of Traefik, and `app` still shows the holding page. In the cluster view `namespaces`, `tenancy-crm`, `argo-rollouts-crm`, `edge` and `observability` are Synced and Healthy after about 10 minutes, and `argo-rollouts-crm` has two running pods on two nodes. Do not go on to step 11 before that. The next commit on `main`, of any content, starts a failed sync again | As there |
| 11 | Owner | `gh variable delete CRM_PROMOTION_AUTOMATION_ENABLED -R VilnaCRM-Org/bootstrap-infrastructure` while no CRM run is in progress. The text `false` is not enough. The website keeps its own switch | `gh variable list -R VilnaCRM-Org/bootstrap-infrastructure` does not show it | Set it again, but not before 14 |
| 12 | Claude | `git ls-remote https://github.com/VilnaCRM-Org/crm deploy/prod` | One line. **Without it do not go on** | Nothing changes |
| 13 | Claude, owner merges | Only when the cache rule of step 10 is applied: pull request B for prod. DNS and the tunnel already lead `app` to the cluster since the launch of the website | The checks of step 8 on `app.vilnacrm.com`. **Use [two pull requests](#pull-request-b-serve)**: the second one at least 10 minutes after the first, when the pods of the CRM are Healthy. The pods show only in the cluster view, so prepare the commit of the way back before the second one, and merge it at once when a check fails | [Holding page back](#holding-page-back) |
| 14 | Owner | Set the variable again and start **Promote** with `service=crm` | The tag `prod/healthy-<commit of deploy/prod>` in `crm` after about five minutes | [After a failed first release](#after-a-failed-first-release) |
| 15 | Claude | Start **Contabo Site Probe**. Add an `uptime-check.yml` to `crm` for `https://app.vilnacrm.com`, like the one of `website` | Green | Remove the workflow |

### Before the merge of step 10

- **No canary of the website may run in prod, and none may start until 20 minutes after the start of the new Traefik pods**
  ([why](edge.md#restart-traefik)). So merge only when the newest run of **Promote** for `website` promoted nothing or has its
  verdict, and merge no release of the website from two hours before until 20 minutes after. If a release of the website waits
  for its promotion, an issue with the label `hold-prod` must be open in `website` before the merge, and the owner closes it only
  20 minutes after the start of the new pods. On 2026-12-25 this is [website#608](https://github.com/VilnaCRM-Org/website/issues/608).
  A canary of the CRM in test does not matter: that is another cluster.
- Look at `tenancy-crm`, as in step 6: it must be Synced and Healthy **before** the merge.
- **Prod has no status page.** A person of the team `infra-admins` sees the Applications and pods in the cluster view,
  `https://cluster.vilnacrm.com`, after its [checks for prod](cloudflare-access.md#cluster-view-in-prod). Without the view nobody
  can see from outside whether the controller runs.

### What `crm` must bring

The same as `website` ([Service release](service-release.md), owner step 5): the chart in `deploy/chart` with a placeholder
`release.yaml`, the callers of `service-publish.yml` (with `paths-ignore: [deploy/chart/release.yaml]`) and of
`service-ci.yml`, the workflow `chart-testing.yml`, the build argument `COMMIT_SHA`, and `/version.json` with that commit
and `Cache-Control: no-store`. Its HTTPRoute names only `app.<zone>`, also on the load entry point.

`chart-testing.yml` runs the chart tests with the pinned helm and helm-unittest. It must run on every pull request, without a
filter on paths: a required check that does not run blocks the merge, also of a release.

### Allow `pull_request_target`

Since 2026-12-02 GitHub blocks `pull_request_target` in public repositories, unless an
[Actions policy](https://docs.github.com/en/actions/concepts/about-actions-policies) allows it. Every service that calls `service-ci.yml` needs one.
As an administrator of `crm`: Settings, Actions, Policies, a new policy that allows the event `pull_request_target`, **limited to the
workflow file `.github/workflows/service-ci.yml`**. No other workflow may get this event, because it runs with the rights of
`main` on pull requests of strangers. The job checks out nothing of the pull request and has no secret.

Check on a new pull request that `release / Release shape` ran, and that the other checks still run. If one is missing, the page
Policies shows what it blocked. The names of the menus are from the GitHub documentation and were not tried here.

### Pull request A: platform on

One pull request per environment, test first, because prod has no status page to see a mistake. In `values-<env>.yaml` of each add-on:

| File | Change |
| --- | --- |
| `namespaces` | `argo-rollouts-crm: {enabled: true}` |
| `argo-rollouts-crm` | `enabled: true` |
| `observability` | `targets` and `metrics.clients`: add `argo-rollouts-crm`, and repeat the entry `argo-rollouts` in `clients`, because a list replaces the default. `services`: add `crm` with its namespace |
| `edge` | The namespace of the CRM in the listener `app`, in `gateway.loadNamespaces` and in `kubernetesGateway.namespaces` |
| `status-page` (test only) | `crm-test` in both lists |
| `platform/tenancy/tenants/crm.yaml` (prod only) | `syntheticLoad.prod: true` |

With it go `ADDON_EXTRA_NAMESPACES`, the project `addon-observability` (in test also `addon-status-page`), the pins in
`platform/rbac/`, the digests in `platform/versions.yaml`, the chart and unit tests that compare the committed values, the recorded render
`tests/fixtures/platform/tenancy/render/pass/crm.yaml` (prod only), and `app: true`
under `edgeCache` in the stack of the environment.

### Pull request B: serve

`deploy.<env>: true` in `platform/tenancy/tenants/crm.yaml`, and in the holding page `hostnames: []` with `parked: true`
([why](holding-page.md#when-no-host-is-left-for-the-page)).

While the holding page serves `app`, the uptime page looks for it there. Change its check "App (opening soon)" in the pull request that
changes the holding page, and back again with the holding page, or it turns red
([Uptime page](uptime-page.md#what-it-shows)). Both environments have this now: the check is called `App` and looks for the CRM.

In prod a gap is visible to visitors. Two pull requests avoid most of it: first only `deploy.prod: true`, and
at least 10 minutes later, when the pods of the CRM are Healthy, the change of the holding page. While both routes exist, the older one should win, which is the holding page. That
rule of the Gateway API is not proven with this Traefik version. If it does not hold, the CRM only appears earlier.

### Holding page back

One new commit, never a revert of pull request B:

1. `parked: false` and `app.<zone>` in `hostnames` of the holding page, and its check on the uptime page.
2. In the edge values take the namespace of the CRM out of the listener `app`, out of `loadNamespaces` and out of
   `kubernetesGateway.namespaces`. Traefik restarts once, which can abort a canary of the website:
   [Restart Traefik](edge.md#restart-traefik).
3. In the same commit the chart tests that compare the committed values. For test these are "the committed test page is parked, so
   its pods run and it has no route" of the holding page, and "the test Gateway serves the test hosts and admits website-test" and
   "the entry point of the load is on in test" of the edge.
   For prod these are, after step 13, "the committed prod page is parked, so its pods run and it has no route" of the holding page, and of the edge
   the five tests that name the CRM in the listener `app` (without and with TLS), in the egress and at the load. Run
   `make test-platform-tenancy`: it names each one.
4. The digests of `edge`, `holding-page` and `uptime-page` in `platform/versions.yaml`, from
   `uv run python scripts/platform_versions.py digest --chart platform/addons/<name>`.

Handing `app` to the CRM again changes the same files back.

The merge alone proves nothing: two Applications apply it, in any order. Ask `https://app.<zone>/` 20 times about 10 minutes
later. Every answer must be the holding page, and `/version.json` must no longer name a commit of the CRM. If not, one
Application failed, and the next commit on `main` starts it again. Until then the CRM is still public, or `app` answers 404.

The CRM keeps running, and visitors see the holding page. For a bad version use **Service rollback** with `service=crm`
instead; it needs an older healthy version. An apply without `app` in `publicHosts` is no quick stop: the guard refuses to
delete the DNS record ([Removing a record](cloudflare-access.md)), and `serve: false` stops the website too.

### After a failed first release

Nothing older exists, so the workflow cannot go back by itself.

1. [Holding page back](#holding-page-back).
2. Publish a repaired version and release it in test. The open `hold-prod` issue stops its promotion. If the holding page is back
   in test too, `app` of test goes to the CRM again first. The failed version can then answer in test until the canary ends, so if
   it is not safe to show even there, the owner decides before that. Hand `app` over as in step 3, with the values of test, and
   merge the release right after it. Without that the canary gets no load and stops, and **Promote** does not find the commit on
   `app`.
3. Prepare one pull request that hands `app` to the CRM again: the namespace of the CRM back in the listener `app`, in
   `loadNamespaces` and in `kubernetesGateway.namespaces`, in the holding page `hostnames: []` with `parked: true`, the
   check of the uptime page, and the tests and digests of these charts. It must be green and ready to merge.
4. The owner decides about the time of the canary: after step 6 the failed version can answer visitors again until the
   repaired one has replaced it. If it is not safe to show, do not go on; find another way first.
5. Only now the owner closes the `hold-prod` issue. From here a scheduled run can promote at any time. Start **Promote**
   with `service=crm` and do not wait for the schedule.
6. When `deploy/prod` has the new commit, merge the prepared pull request at once. The watch waits an hour for the first
   answer of the new version, and the holding page does not count as one. Without this merge the new version fails too, and
   a failed version is never promoted again.

## Fixed waiting times

| Where | Time | Can it be shorter? |
| --- | --- | --- |
| Steps 6 and 10, after the merge | Up to 10 minutes until every Application is Healthy | In test yes: go on when the status page is green. In prod too, when somebody of the team sees them Healthy in the cluster view |
| Every canary, from the second release on | About 10 minutes for each analysis step, and the pauses of the chart | No. It measures the new version |
| Step 9, soak of the first promotion | 30 minutes in test, in three looks 15 minutes apart | No. Later promotions need 2 hours |
| Step 9, no other release after the second one | About an hour after its canary | No. A new release starts the soak again |
| Step 13, between the two pull requests | At least 10 minutes, until the pods of the CRM are Healthy | Yes, with one pull request, but then visitors can see a 404 |
| Step 14, watch of prod | At least 5 minutes, at most an hour | No |
| After "Holding page back" | About 10 minutes until the check | Yes, repeat the check until it passes |
| After a bad canary | 20 minutes before the next release ([why](vilna-service-chart.md#the-next-version-after-a-bad-one)) | No |

Start **Release PR** and **Promote** by hand. Their schedules can be hours late.

## Does it fit?

Yes. The numbers are requests, counted from the rendered add-ons and the chart of `website`, which the CRM copies. Argo CD
and k3s are not in the sums.

| | Test, 1 server | Prod, 3 servers |
| --- | --- | --- |
| Servers | 8 vCPU, 24 GB | 24 vCPU, 72 GB; 16 vCPU, 48 GB with one server down |
| Add-ons today | 405m, 1084 MiB | 590m, 1384 MiB |
| Second controller, not in the line above | 50m, 128 MiB | 100m, 256 MiB |
| CRM pods | 1 × 25m, 64 MiB | 2 × 25m, 64 MiB |
| More during a canary | up to 75m, 128 MiB (one pod and the load) | up to 100m, 192 MiB (two pods and the load) |
| Most that the quota of `crm` allows | 500m, 512 MiB, 10 pods | 1 CPU, 1 GiB, 20 pods |

The full quota and the controller together are below 7 percent of the CPU and 3 percent of the memory of the test server.
The plan for the whole platform is 21.4 GB of 72 GB. These are requests from files, not a measurement. The limits of the CRM
chart must stay within the quota, also with the pods of a canary.

## What Cloudflare adds to the pages of prod

Seen on 2026-12-25, only in the zone `vilnacrm.com`, not in `vilnacrmtest.com`:

- **An inline script in every HTML page**, directly before `</body>`: `window.__CF$cv$params` with a new request id each time, which
  loads `/cdn-cgi/challenge-platform/scripts/jsd/main.js`. So two answers of the same page are never equal, and
  `check-deployed-site.mjs` of `crm` reported six wrong pages. It was a false alarm: without the script all seven pages have the
  same hash as in test. The check must leave out exactly this script.
- **The script of Web Analytics**, `static.cloudflareinsights.com/beacon.min.js`, only for a request that looks like a browser.

The Content-Security-Policy of the CRM allows only its own scripts, so a browser blocks both and writes two errors to the console.
The app works. Neither script does its work on `app`. The code does not manage these two settings of the zone: to keep or to
switch them off is a decision of the owner in the Cloudflare dashboard, and it also counts for the website.

## Not proven yet

- The first canary of the CRM ran in test on 2026-12-25 with the second release: from 21:28 to 21:34 both versions answered, and
  at 21:36 only the new one. In prod no canary of the CRM has run: the first release there had nothing older to compare with.
- The expressions of `promote.yml` were checked by unit tests, not on GitHub. Look at the first run of each schedule: the
  name of the run names the service.
- Whether the oldest route wins in Traefik. The source of v3.8.3 says so. It is not recorded here what `app` answered between
  the two merges of step 13.
