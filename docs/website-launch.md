# Website launch: from today to the first serve in prod

The one order of all steps from 2026-12-23 until `https://vilnacrm.com` serves the website.
The details stay in the linked pages. When a page gives another order for the launch, this page
wins. Tick a step only when you saw what the column "Must be seen" says. Otherwise stop.

- **Owner** is `@Kravalg`. **Claude** prepares a pull request or checks from outside; the owner
  merges it and approves the environment.
- "Test apply" and "prod apply" mean, on the open pull request: comment `/pulumi test preview` (or
  `prod`), read the steps, comment `/pulumi test up` (or `prod`), approve the environment
  `contabo-test` (or `contabo-prod`), and merge only after the apply. An apply that shows another
  step than this page is not approved.
- **Permanent** marks what nobody can take back.

## Where we are on 2026-12-23

| Fact | How it was seen |
| --- | --- |
| Test serves version 1.8.0, commit `2a43b00e` ([website#602](https://github.com/VilnaCRM-Org/website/pull/602)). It cannot go to prod, see [below](#the-release-that-must-not-go-to-prod) | `https://vilnacrmtest.com/version.json` |
| Cloudflare keeps a missing script of test for a year | Second request of a missing chunk: 404, `immutable`, `cf-cache-status: HIT` |
| The live Cloudflare tokens cannot set the rule against that | [Why](cloudflare-edge-tls.md#static-404-cache-rule-issue-694) |
| The label `hold-prod` and the required check `release / Release shape` exist in `website` (step 6), and `PROMOTION_AUTOMATION_ENABLED` is `true` (step 7). The branch `deploy/prod` does not exist yet, and [website#603](https://github.com/VilnaCRM-Org/website/issues/603) holds every promotion | GitHub |
| The backup buckets of prod are applied (step 11) | [Run 51353443808](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51353443808) |
| Pull request A of step 13 (#893) is merged: the policies and the namespaces of prod | GitHub |
| The apex, `www` and `app` of `vilnacrm.com` have no address in the DNS | `dig` |
| In prod all add-ons of the website are off. The three servers run and are paid | `platform/addons/*/values-prod.yaml` |

### The release that must not go to prod

**Never promote a release that cannot render in prod.** The promotion does not check this. Until step 20 nobody watches
prod, so `deploy/prod` gets no verdict and refuses everything newer
([why](service-release.md#the-state-of-a-deployment)). Later the watch calls such a release failed after an hour.

`2a43b00e` is such a release. It was built before step 5, so its chart does not have `missingChunksNotCached` for prod.
The release that contains step 5 ([website#601](https://github.com/VilnaCRM-Org/website/pull/601)) must be promoted
instead, before the prod deploy of step 16.

Until then the issue [website#603](https://github.com/VilnaCRM-Org/website/issues/603) with the label `hold-prod` stops
every promotion. Only the owner lifts it: as the first action of step 10, when test serves the release of step 8 and step 9 is good.
Expect the full two hours in test after that: a run that finds a hold ends at once, and the schedule alone is often too
late to count them.

## Decisions of the owner

Answer these before the step that is named. "Accept" needs one written sentence in the pull request of
that step.

| Before | Question |
| --- | --- |
| Step 7 | The site reports its own health, and a rollback after a finished promotion takes about 11 to 22 minutes. Accept both? ([The risk that remains](service-release.md#the-risk-that-remains)) |
| Step 13, pull request B | Has step 6 of [Edge](edge.md#enable) passed in test: weights, and a Traefik restart under load? ADR-52 requires it. It needs no kube credentials ([Restart Traefik](edge.md#restart-traefik)), only the numbers and your acceptance. It is no condition of pull request A, because the merge of A is the restart that is measured |
| Step 13 | Without kube credentials nobody can check that no prod pod breaks the hostPort policy ([Edge](edge.md#hostport-policy)). Accept the risk? Such a pod keeps running, but does not start again |
| Step 13 | Make kube credentials for prod first ([Personal kube credentials](cloudflare-access.md#personal-kube-credentials), not tried yet, start with test), or accept that nobody can look into the cluster? Without them step 18 is the first proof of everything in prod |
| Step 13 | No alert reaches a person yet. Choose a receiver first ([Observability](observability.md)), or accept it? |
| Step 16 | Accept the open items of the website, listed in `docs/runbooks/first-serve.md` of `website`? |

## Part 1: test, and the release that goes to prod

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 1 | Owner | The platform pull request #886 is merged since 2026-12-23. Look at test | `https://status.vilnacrmtest.com`: every Application is Synced and Healthy, and `== website-test` lists the Rollout | Revert the merge |
| 2 | Owner | Before the test apply of step 3, give the Cloudflare tokens the cache permission: make a bootstrap token ([State backend](state-backend.md), section 1), run `make state-backend-preview`, then `make state-backend-up`, store the offline export (section 4), revoke the bootstrap token | The preview updates exactly four tokens in place (admin and edge read, test and prod). It creates, replaces and deletes nothing | Remove the two permission names in `pulumi/state-backend`, and run both commands again |
| 3 | Claude, owner approves | One pull request turns the edge settings on for test and prod. **Do step 11 first**, then steps 3, 4 and 12 and the merge without a night between them. Begin when **Contabo Drift** of the day has finished (about 12:00) and merge before 05:43 (Asia/Tbilisi). That check compares with `main`, fails on a rule that is not merged, and its issue then blocks every prod apply. If that happens, merge, start Contabo Drift by hand, and do the prod apply from another open pull request that is up to date with `main`. Here: the test apply | 1 create: `edge-cache-static-no-store` | Delete the rule in the Cloudflare dashboard. It is protected in the state, so the switch alone cannot remove it: then the owner's [state step](cloudflare-access.md#public-hosts-s310) ("Removing a record"), and a pull request with the switch off. That pull request must also change two tests on purpose: `test_a_stack_that_serves_public_hosts_has_the_edge_settings_on`, because `serve` stays `true` in test, and `test_stack_files_turn_it_on_for_the_committed_zone` |
| 4 | Owner | Cloudflare dashboard, zone `vilnacrmtest.com`: Caching, Configuration, **Purge Everything**. Then run twice `curl -sI https://vilnacrmtest.com/_next/static/chunks/nope.js` | Both times 404 with `no-store`, without `immutable`, and never `cf-cache-status: HIT` | Not needed, the cache fills again |
| 5 | Claude, owner merges himself, no auto-merge | In `website`: `missingChunksNotCached: true` in `deploy/chart/values-prod.yaml` | The run of `publish.yml` on `main` is green | Revert |
| 6 | Owner | In `website`: `gh label create hold-prod -R VilnaCRM-Org/website`. Then make `release / Release shape` a required check of `main` ([Proposed rules](service-release.md#proposed-rules-for-main)). Done on 2026-12-23 | The check is listed as required on an open pull request | Delete the ruleset |
| 7 | Owner | `gh variable set PROMOTION_AUTOMATION_ENABLED --body true -R VilnaCRM-Org/bootstrap-infrastructure`, then `gh workflow run promote.yml -R VilnaCRM-Org/bootstrap-infrastructure` | The run says `test serves <commit>`. **Wait for this line before step 8:** a release can go to prod only after another one was observed. Done on 2026-12-23 | Delete the variable |
| 8 | Owner | `gh workflow run release-pr.yml -R VilnaCRM-Org/bootstrap-infrastructure`, then merge the pull request `chore(#438): release ...` in `website` | The pull request names the commit of step 5 or a newer one, never `2a43b00e`. The status page shows the canary steps to their end, and `/version.json` of test names the new commit | A bad canary stops by itself. Then fix on `main`, wait 20 minutes, release again |
| 9 | Claude | In `website`: `make check-served-assets SITE_URL=https://vilnacrmtest.com COMMIT=<full commit>` | No missing file | Release a newer commit |
| 10 | Owner | When step 9 is good, close the [`hold-prod` issue](#the-release-that-must-not-go-to-prod). Then `gh workflow run promote.yml -R VilnaCRM-Org/bootstrap-infrastructure`. Merge no other release for a little over two hours after that | The run ends with a promotion of the commit of step 8. `deploy/prod` exists, with a tag `prod/<date>.1`. **Permanent:** the branch and its tags can never be rewritten or deleted | Nothing in prod reads the branch before step 16. But no newer release can replace the record before step 20, so check the commit first |

After step 10 the measurements of [step 17 of the release order](service-release.md#owner-steps) are possible in
test. They are not a condition of the launch. If you do them, finish with a good release that test serves alone. It is
not promoted yet: until step 20 `deploy/prod` has no verdict.

## Part 2: prod, before any visitor

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 11 | Owner | Done on 2026-12-23, before step 3: prod apply of the backup buckets, on any open pull request that is up to date with `main` and changes nothing in `pulumi/clusters`. They were in the program already, so every prod preview showed them until then | 13 creates: 5 buckets, 5 lifecycles, 3 locks. After the apply a second `/pulumi prod preview` shows no change | **Permanent**, see [the locks](#the-locks-of-step-11) |
| 12 | Claude, owner approves | Right after step 4, on the pull request of step 3: the prod apply. Purge the zone `vilnacrm.com` as in step 4. Then the owner merges the pull request and starts **Contabo Drift** by hand: it reads the new rule back for the first time and must be clean | 6 creates: 4 zone settings, `edge-waf-managed` and `edge-cache-static-no-store` | Change the settings in the dashboard. They are protected like the rule of step 3 |
| 13 | Claude, owner merges | Pull requests A (merged on 2026-12-23) and B of [Switching on the platform in prod](prod-switch-on.md), one after the other | The check of each step there | [Going back](prod-switch-on.md#going-back) there |
| 14 | Claude | `dig +short vilnacrm.com`, and the same for `www` and `app` | No answer. If there is one, the owner writes the record down and deletes it right before the approval of step 18 or 19 | Write the old value back in the dashboard |

## Part 3: open prod

Prepare the pull requests of steps 16 to 19 before you begin. Do not stop between 16 and 20: nobody watches
prod in that time.

| # | Who | Do | Must be seen | Way back |
| --- | --- | --- | --- | --- |
| 15 | Owner | Pause the watch, when `deploy/prod` exists and no run of `promote.yml` is in progress: `gh variable delete PROMOTION_AUTOMATION_ENABLED -R VilnaCRM-Org/bootstrap-infrastructure` | `gh variable list` does not show it. The text `false` is not enough | Set it to `true`, but not between 16 and 20 |
| 16 | Claude, owner merges | `deploy.prod: true` in `platform/tenancy/tenants/website.yaml`, in one pull request with step 17 (C of [Switching on the platform in prod](prod-switch-on.md)). Never before step 10. Since B another commit must have reached `main`, 10 minutes after B or later, and that commit needs 10 minutes too ([why](prod-switch-on.md#if-a-sync-fails)) | The checks of the pull request are green. With credentials: the Application of the website is Healthy | None needed: nobody can reach the pods. Step 17 does not stop them, it changes only the routing |
| 17 | Claude, owner merges | In the same pull request: take the apex and `www` out of the hosts of the holding page in prod | The checks are green | A new commit that lists the two hosts again. It changes only the routing, and the pods of the website keep running. Do not revert the whole pull request, because `deploy.prod: false` stops no pod and no new release would arrive |
| 18 | Claude, owner approves | **First serve, on `www` only.** The pull request with `publicHosts` in `Pulumi.main.yaml`, its first commit: `enabled: true`, `serve: true`, `hosts: [www]`. Update the branch with `main` first, then the prod apply. Do not merge yet | 1 create `zt-dns-public-www`, 1 update `zt-config-main-ingress`. Then the [checks from outside](#checks-of-steps-18-and-19) on `www` | `serve: false` and a prod apply: `www` answers 404. Merge that commit before 05:43, because the DNS record stays and the nightly drift check compares prod with `main`. Quicker, but not proven: list the two hosts of step 17 again, and the holding page should answer, because its route is older. If the website still answers, use `serve: false` |
| 19 | Owner | **The apex.** Claude pushes the second commit to the same pull request: `hosts: [apex, www, app]`. Prod apply, checks, then merge. If the apex must wait for another day, merge the first commit and take a new pull request: the nightly drift check fails while prod has records that `main` does not know | 2 creates `zt-dns-public-apex` and `zt-dns-public-app`, 1 update `zt-config-main-ingress`. The same checks on the apex. `app` shows the holding page | As in step 18, on an open pull request: only `serve: false`, and keep all three hosts. The DNS records stay |
| 20 | Owner | End the pause: step 7 again, both commands | The run writes the tag `prod/healthy-<commit>` after about five minutes. The tag is **permanent** | On `failed` nothing older exists: do the way back of step 18, close the `hold-prod` issue when prod is healthy, release a newer version |
| 21 | Claude | Start **Uptime check** in `website` and **Contabo Site Probe** here. Write the date into [Time to first serve](time-to-first-serve.md) | Both runs are green | |

Then go on with step 25 of the [release order](service-release.md#owner-steps) (measure a rollback) and
[After the first release](service-release.md#after-the-first-release).

### Checks of steps 18 and 19

`<host>` is `www.vilnacrm.com`, then `vilnacrm.com`. One failed check means: go back, do not go on.

1. 20 answers of `https://<host>/version.json` in a row name the commit in `release.yaml` of `deploy/prod`.
2. In `website`: `make check-served-assets SITE_URL=https://<host> COMMIT=<full commit>` and
   `make smoke-prod SITE_URL=https://<host>`.
3. `curl -sI https://<host>/` has no `x-robots-tag`, and `/layout/runtime-config.js` holds no `signUpEnabled`.
4. The two requests of step 4 on `<host>`, with the same result.
5. `make edge-tls-probe HOST=<host> WAF=1`, in step 19 also for `app.vilnacrm.com`.

## The locks of step 11

This step was applied on 2026-12-23. What it means from now on:

- `key-escrow` gets a lock **without an end**. No object in it can be deleted or overwritten, also not by us.
  The pre-apply guard accepts a lock only as a create, so the pipeline can never change or remove it.
- `log-archive` keeps every object for 400 days, `backups-copy-locked` for 30 days. The same guard rule applies.
- All three buckets are empty at the start and cost nothing until something writes to them.
- The apply would have been wrong with another period, another bucket name or another account. The guard checks
  all three ([R2 buckets](r2-buckets.md)).

## Where older pages differ

| Page | What it says | What counts |
| --- | --- | --- |
| [Edge](edge.md#enable), step 4, and [Public hosts](cloudflare-access.md#public-hosts-s310) | Open all hosts with the holding page first, in two applies | Right for test. In prod the hosts open in steps 18 and 19, after the website runs, with `enabled` and `serve` in one apply |
| [Edge](edge.md#enable) | Prod only after every check has passed in test, and the hostPort check is required for prod | That is the rule. Without kube credentials the owner can accept only the hostPort risk, in writing, before step 13. Step 6 of the edge stays a condition of pull request B; it needs no credentials |
| `docs/runbooks/first-serve.md` of `website`, step 1 | Check the Service with `kubectl port-forward` before the hand-over | Only possible with kube credentials. Otherwise step 18 is the check |
| The same page, "Open items" | The release flow accepts an image with a stale predecessor | It refuses it since 2026-12-23 ([why](service-release.md#an-image-keeps-the-files-of-the-last-release)) |
