# CRM launch: from the prepared platform to `app.vilnacrm.com`

The order of all steps until the CRM app answers on `https://app.vilnacrmtest.com` and then on
`https://app.vilnacrm.com`. The platform side was prepared in issue
[crm#417](https://github.com/VilnaCRM-Org/crm/issues/417) and is switched off. Tick a step only when you
saw what the column "Must be seen" says. Otherwise stop.

- **Owner** is `@Kravalg`. **Claude** prepares pull requests and checks from outside; the owner merges.
- Begin only after the website serves in prod and its first release is `healthy`
  ([Website launch](website-launch.md)).
- **Permanent** marks what nobody can take back.

## What is prepared, and what the merge does

| Part | State after the merge |
| --- | --- |
| Tenant `crm` (`platform/tenancy/tenants/crm.yaml`) | Argo CD creates the namespaces `crm` and `crm-test` on **both** clusters, as for every tenant: quota, limits, network policies and the read right of Traefik. No pod runs there. `deploy.test` and `deploy.prod` are `false` |
| Admission policies | Three lists get entries for the CRM: no Secret in its two namespaces, one binding and one account for its rollouts controller. Nothing changes for the website |
| Add-on `argo-rollouts-crm` | An Application without objects. A second controller, because v1.10.2 watches one namespace or all of them |
| Edge, holding page, observability, status page | They render the same objects as before. `app` stays on the holding page |
| `promote.yml`, `service-rollback.yml` | Runs for the website work as before. The CRM has its own schedule, and its jobs are skipped until its own switch is on |
| `release-pr.yml` | Its list comes from the tenant catalog, so it now also names `crm` and says `none` until `release.yaml` exists there |
| Cloudflare cache rule | Not created. The switch `edgeCache.app` is not in any stack file, so no preview shows a change |

## One service cannot stop the other

| Topic | How they are separate |
| --- | --- |
| State | The artifact is `promotion-state-<service>`. The branch `deploy/prod`, the tags `prod/*` and the label `hold-prod` are in the repository of the service |
| Runs | One run of `promote.yml` or `service-rollback.yml` works for one service. The concurrency groups of the CRM end in `-crm` |
| Switch | `CRM_PROMOTION_AUTOMATION_ENABLED` for the CRM, `PROMOTION_AUTOMATION_ENABLED` for the website. An empty one never falls back to the other |
| Token | The App token of a run is limited to the repository of its service |
| Checks | Signature, merge origin (`BASELINES`), soak, probes and watch are the same code with the values of the service. The CRM has no exception |
| Cluster | Own namespaces, quota, project and rollouts controller. The controller has no right in the namespace of the website |

Four things are still shared:

1. **The branch `deploy/prod` of `crm` must exist before `deploy.prod: true`.** Argo CD reads all services in one
   ApplicationSet. A missing branch stops the updates of the website too.
2. `RELEASE_AUTOMATION_ENABLED` and `RELEASE_AUTO_MERGE` count for both services. A refused CRM release makes the run of
   `release-pr.yml` red, but the website release still opens.
3. Traefik, the metrics store and the nodes. Step 6 restarts Traefik once.
4. The schedule of GitHub, which drops most runs ([why](service-release.md#when-the-workflows-run)). Start a run by hand:
   `gh workflow run promote.yml -f service=crm`. Without the input it is a run for the website.

## Decisions of the owner

| Before | Question | Recommended |
| --- | --- | --- |
| Step 6 | A second rollouts controller for the CRM, or one with rights in all namespaces? | The second one. It costs 50m CPU and 128 MiB in test, twice that in prod |
| Step 4 | May the robot merge CRM releases too? `RELEASE_AUTO_MERGE` is one switch for both, and the approval of 2026-12-23 is about the website | Answer before the App is installed on `crm`. If not, the switch must become separate first |
| Step 10 | The app is public on `app.vilnacrm.com` as soon as it serves. Is it ready for that, with its API? | Only after a check in test |

## Part 1: before the first release

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | Merge the platform pull request | Status page of test: `tenancy-crm`, `argo-rollouts-crm` and every other Application are Synced and Healthy | Revert. The two empty namespaces stay |
| 2 | Owner | Merge the image pull request, then the chart pull request in `crm`. Without auto-merge, or the check of the merge origin refuses the release | The checks on `main` are green | Revert |
| 3 | Owner | In `crm`: the environment `publish` for `main` only, with `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` ([Service publish](service-publish.md)), and the publish switch that its runbook names. After the first publish make the packages `crm` and `charts/crm` public | A signed image and a chart of the same commit | Delete the switch |
| 4 | Owner | In `crm`: the five [rulesets for the App](service-release.md#rulesets-for-the-app) (the same files, with `crm` in place of `website` in the command), `main: checks` with `release / Release shape`, `main: history`, and the label `hold-prod`. **Only then** install the App `vilna-release` on `crm` too | As a person, `git push origin main:refs/heads/release/test` is refused | Remove `crm` from the installation |
| 5 | Claude, owner approves | `app: true` under `edgeCache` in the stack of test, test apply, merge on the same day ([Static 404 cache rule](cloudflare-edge-tls.md#static-404-cache-rule-issue-694)) | 1 update of `edge-cache-static-no-store`, nothing else. The path of the rule is `/static/`; compare it with the built image first | `app` off and an apply |

## Part 2: test

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 6 | Claude, owner merges | Pull request A, [platform on](#pull-request-a-platform-on), for test | Status page: `argo-rollouts-crm`, `edge` and `observability` are Healthy, and the website still answers during the restart of Traefik | A new commit with the old values. `argo-rollouts-crm` then also needs a [prune by hand](platform-tree.md#turn-it-off) |
| 7 | Claude, owner merges | Pull request B, [serve](#pull-request-b-serve), for test | `app.vilnacrmtest.com` answers 404 until the first release runs. That is expected | [Holding page back](#holding-page-back) |
| 8 | Owner | Start **Release PR** with `service` `crm` and merge its pull request in `crm` | 20 answers of `https://app.vilnacrmtest.com/version.json` in a row name the commit of `release.yaml`. A missing file under `/static/` gives 404 with `no-store` twice, never `cf-cache-status: HIT` | Release a newer commit, or the holding page |
| 9 | Owner | `gh variable set CRM_PROMOTION_AUTOMATION_ENABLED --body true`, then `gh workflow run promote.yml -f service=crm` | The run says `test serves` the commit. Then merge a second release and no other for a little over two hours. The first promotion creates `deploy/prod` in `crm`. **Permanent:** the branch and its tags | Delete the variable |

The first release has no canary. The second one is the first proof of the canary, its load and its analysis. The first
promoted release must render in prod: check `helm template` with the prod values of the chart before the merge.

## Part 3: prod

Do not stop between 11 and 14: nobody watches the CRM in prod in that time.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 10 | Claude, owner approves | Step 5 and step 6 for prod | As there. The website answers during the restart of Traefik | As there |
| 11 | Owner | **Delete** the variable `CRM_PROMOTION_AUTOMATION_ENABLED` while no CRM run is in progress. The text `false` is not enough. The website keeps its own switch | `gh variable list` | Set it again, but not before 14 |
| 12 | Claude | `git ls-remote https://github.com/VilnaCRM-Org/crm deploy/prod` | One line. **Without it do not go on** | |
| 13 | Claude, owner merges | Pull request B for prod. DNS and the tunnel already lead `app` to the cluster since the launch of the website | The checks of step 8 on `app.vilnacrm.com`. Between the two syncs `app` answers 404 for some minutes; to avoid it, use [two pull requests](#pull-request-b-serve) | [Holding page back](#holding-page-back) |
| 14 | Owner | Set the variable again and start **Promote** with `service=crm` | The tag `prod/healthy-<commit>` in `crm` after about five minutes | On `failed`: the holding page, then a newer release |
| 15 | Claude | Start **Contabo Site Probe**. Add `app` to an uptime check, as `uptime-check.yml` in `website` does for the website | Green | |

### Pull request A: platform on

One pull request per environment, test first. All of it was rehearsed on a copy of this repository, and the checks of the
platform tree, tenancy and edge passed. In `values-<env>.yaml` of each add-on:

| File | Change |
| --- | --- |
| `namespaces` | `argo-rollouts-crm: {enabled: true}` |
| `argo-rollouts-crm` | `enabled: true` |
| `observability` | `targets` and `metrics.clients`: add `argo-rollouts-crm`, and repeat the entry `argo-rollouts` in `clients`, because a list replaces the default. `services`: add `crm` with its namespace |
| `edge` | The namespace of the CRM in the listener `app`, in `gateway.loadNamespaces` and in `kubernetesGateway.namespaces` |
| `status-page` (test only) | `crm-test` in both lists |
| `platform/tenancy/tenants/crm.yaml` (prod only) | `syntheticLoad.prod: true` |

With it go `ADDON_EXTRA_NAMESPACES`, the two projects `addon-observability` and `addon-status-page`, the pins in
`platform/rbac/`, the digests in `platform/versions.yaml`, and the chart tests that compare the committed values. These
rights are not given earlier, because nothing needs them earlier.

### Pull request B: serve

`deploy.<env>: true` in `platform/tenancy/tenants/crm.yaml`, and in the holding page `hostnames: []` with `parked: true`
([why](holding-page.md#when-no-host-is-left-for-the-page)).

In prod a gap is visible to visitors. Two pull requests avoid most of it: first only `deploy.prod: true`, and when the pods
run, the change of the holding page. While both routes exist, the older one should win, which is the holding page. That
rule of the Gateway API is not proven with this Traefik version. If it does not hold, the CRM only appears earlier.

### Holding page back

One new commit, never a revert of pull request B:

1. `parked: false` and `app.<zone>` in `hostnames` of the holding page.
2. In the edge values take the namespace of the CRM out of the listener `app`, out of `loadNamespaces` and out of
   `kubernetesGateway.namespaces`. Traefik restarts once.

The CRM keeps running, and visitors see the holding page. For a bad version use **Service rollback** with `service=crm`
instead; it needs an older healthy version. The quickest stop in prod is an apply without `app` in `publicHosts`: the host
then answers 404.

## Does it fit?

Yes. The numbers are requests, counted from the rendered add-ons and the chart of `website`, which the CRM copies. Argo CD
and k3s are not in the sums.

| | Test, 1 server | Prod, 3 servers |
| --- | --- | --- |
| Servers | 8 vCPU, 24 GB | 24 vCPU, 72 GB; 16 vCPU, 48 GB with one server down |
| Add-ons today | 340m, 788 MiB | 530m, 1112 MiB |
| Second controller | 50m, 128 MiB | 100m, 256 MiB |
| CRM pods | 1 × 25m, 64 MiB | 2 × 25m, 64 MiB |
| More during a canary | up to 75m, 128 MiB (one pod and the load) | up to 100m, 192 MiB (two pods and the load) |
| Most that the quota of `crm` allows | 500m, 512 MiB, 10 pods | 1 CPU, 1 GiB, 20 pods |

The full quota and the controller together are below 7 percent of the CPU and 3 percent of the memory of the test server.
The plan for the whole platform is 21.4 GB of 72 GB. These are requests from files, not a measurement. The limits of the CRM
chart must stay within the quota, also with the pods of a canary.

## Not proven yet

- No cluster has run the second controller, and no canary of the CRM has run.
- The expressions of `promote.yml` were checked by unit tests, not on GitHub. Look at the first run of each schedule: the
  name of the run names the service.
- Whether the oldest route wins in Traefik.
