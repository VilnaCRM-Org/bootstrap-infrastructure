# Status of the release and chart stories

State of 2026-12-26, after the branch that adds this file. The stories are in [epics.md](epics.md).
Everything that would change a running cluster is off or is only a file. The owner accepted the
[eight decisions](#decisions-of-the-owner) on 2026-12-27, number 2 a day earlier.

- **Done**: every criterion is met without a live system.
- **Part**: the rest is named, and it cannot be done in this repository today.
- **Waits**: for the pull request or the run that is named.

| Story | State | Evidence and what is open |
| --- | --- | --- |
| S4.5 (#423) k3s upgrades | Part | `scripts/k3s_upgrades.py` and `platform/k3s-upgrades.yaml`: two weeks between test and prod, the snapshot, one minor at a time, and the age of 90 days, checked when one of its files changes ([guide](../../docs/k3s-upgrades.md)). Open: the age only warns in CI, because the rule is broken today; and there are no Plans, by decision 2 |
| S4.6 (#424) `main` and `deploy/prod` | Part, off | `platform_promotion.py check-record` refuses a bump without a soak record, and `render` prints what prod would change ([guide](../../docs/platform-promotion.md)). Both clusters stay on `main`, see decision 3 |
| S4.7 (#425) Licences and languages | Done | Languages in `charts/vilna-platform/licences.yaml`; PB006 refuses a language without a reason, PB010 an old [page](../../docs/platform-components.md) |
| S4.8 (#426) Exemption register | Done | `platform/addon-exemptions.yaml` and `scripts/addon_exemptions.py`. The policy fixtures of `platform_admission.py` admit an add-on pod that breaks each rule that the register may name, and refuse the same in a service namespace; the three new ones were tried on k3s 1.34. Every rendered add-on runs as non-root with a read-only root; only Argo CD has no CPU and memory requests. An image by tag was refused before (`platform_versions.py`). Not seen: pods that an operator creates |
| S7.5 (#448) Migration, workers, flags | Done | Library chart 0.12.0, off by default. helm-unittest, invalid values files and kubeconform run in CI; a server-side dry run on k3s 1.34 was done once by hand. The AppProject of a service must get the kinds first ([guide](../../docs/vilna-service-chart.md#migrations-workers-and-flags-s75)) |
| S7.7 (#450) `route-register` | Part, off | The platform side is ready, with the tenant, the `tokenreviews` right and the API access of the gateway. The Job is the last step after `setWeight: 100`, see [the run](#the-order-of-the-route-job), and its admission is prepared, see [its test](#the-admission-of-the-route-job). The client and the gateway that accepts the token (S16.7) run in test and prod, and both list the client since #1005. Open: the first service that switches the Job on, user-service ([contract](../../docs/route-registration.md)) |
| S7.10 (#453) Switch matrix | Waits | Two switches are `pending`: backup S3 (S2.5, S2.6) and TLS at the edge (S3.2). The rest is on `main` |
| S7.12 (#455) Restart under load | Waits | The harness and its self-test are on `main` ([guide](../../docs/rolling-restart.md)). Open: one run against a real Rollout in test |
| S8.3 (#459) Release-PR rule | Part, off | `release_shape.py` lets the release App open a kill in a service that requires `flags-lint`, which judges the content ([rule](../../docs/experiments.md#the-exception-for-a-kill)), and refuses it when the flag file changed on `main`. LC013 finds a workload with two pods and no budget. **It differs from the story in one point:** it does not ask who made the commit of a kill, because such a commit can only switch flags off, see decision 5. Open: a service with a workload of its own must run the budget rule; the owner sets the rulesets that `docs/service-release.md` proposes |
| S8.6 (#462) Soak | Done | On `main` since `promote.py`; `tests/unit/test_soak_contract.py` now holds both criteria. The first release of a service waits 30 minutes, as the owner decided on 2026-12-23 ([guide](../../docs/service-release.md#the-first-promotion)) |
| S8.9 (#465) Analysis dry run | Part | Good, bad and unmeasured canaries: `platform_canary_e2e.py` on `main`. Open: the run in prod |
| S8.10 (#466) Platform promotion | Part, off | `platform_promotion.py decide`: 24 hours, healthy consumers, and the later promotion waits. Open: no workflow calls it, see decision 3 |
| S8.11 (#467) Route order and kill drill | Part | The route comes only after `setWeight: 100`, see [the run](#the-order-of-the-route-job). Open: the drill. It needs `flag-kill.yml` switched on, the alert bridge (S9.4, #471) and the App `vilna-dispatch` |
| S24.1 (#612) arm64 of base images | Part | `arm64_images.py` names an image without arm64; `arm64-images.yml` builds and starts FrankenPHP with rdkafka, Node, Rust and static-web-server on an arm64 runner. All four started on amd64, once by hand. Open: the first run on arm64 comes with the pull request |
| S24.2 (#613) Smoke test per platform | Part | Input `smoke-target` of `service-publish.yml`, off by default. A self-test job fails on arm64 only and proves that nothing is pushed. Open: the first run of that job comes with the pull request |
| S24.5 (#616) Local k3d on both hosts | Part | The local cluster is there ([guide](../../docs/local-cluster.md)). Open: the same job on `ubuntu-24.04-arm` |
| S36.33 (#715) Runner image to GHCR | Dropped by the [owner](owner-decisions.md#dropped-stories) | There is no controller and no runner image any more. The last AWS material is gone since #924. No CI check refuses a reference to ECR in general |
| S36.41 (#723) Reviewer on prod | Dropped by the [owner](owner-decisions.md#dropped-stories) | Against the automatic promotion, see decision 6 |

## Decisions of the owner

The owner accepted all eight as recommended on 2026-12-27, number 2 already on 2026-12-26. That changes plans, not a cluster: each upgrade and
each switch still needs its own reviewed step.

1. **Kubernetes 1.34 has no support since 2026-10-27.** Recommended: upgrade test to 1.35 now, and prod
   14 days later, then 1.36 and 1.37 the same way. After that the age check can fail in CI.
2. **No upgrade controller (S4.5).** Recommended: change the story to the runbook and the record. The
   controller needs a privileged pod with the root of each host, for four servers. **Accepted on 2026-12-26.**
3. **Prod on `deploy/prod` or on `main` (S4.6, S8.10).** Recommended: stay on `main`, and look again
   before the first service with data runs in prod.
4. **CPU and memory requests for Argo CD (S4.8).** Recommended: yes, in a pull request of its own,
   because its pods restart. Then the seven exemptions go away.
5. **Who may write a kill (S8.3).** The story wants every commit made by the App. The check looks at the
   content instead: whoever wrote it, it can only switch flags off. Recommended: accept this.
6. **S36.41 against automatic promotion.** The story wants a reviewer for user-service and
   api-gateway-service. The owner chose automatic promotion of website and CRM, and nothing here brings a gate back.
   Recommended: drop the story. If the owner wants a person for sign-in releases, limit it to these two
   services when they exist. **Dropped on 2026-12-27.**
7. **Drop S36.33.** Recommended: yes. **Dropped on 2026-12-27.**
8. **Route registration (S7.7).** One small pull request lets exactly this Job run: the image and command
   of the client in `values-test.yaml` of the admission policies, the chart digest and the tests that expect an empty list. **Done with #1005**, for test and prod at once: nothing
   uses it in prod before a release of user-service has worked in test.

## The order of the route Job

Done once by hand on 2026-12-25, because the admission policies refuse this Job in the namespace of the CI
smoke. The API server was k3s 1.34 and the controller the pinned Argo Rollouts. Pods could not run in that
container, so their status was set by hand; everything else was real. Input: the chart
rendered with `values/valid/route-register.yaml`, with pauses of 3 seconds.

| Release | What happened |
| --- | --- |
| First version | Healthy at once, no Job (Argo Rollouts skips the steps) |
| Second version | No Job at the steps 0 to 4; the Job at step 5, after `setWeight: 100`, while the old version was still the stable one; Healthy after the Job |
| Third version, the Job fails | AnalysisRun `Failed`, the Rollout aborted and the second version stayed |

## The admission of the route Job

Done by hand on 2026-12-26 on k3s 1.34 with the tenancy and admission charts, as server-side dry runs in
`website-test`, with three cases for prod in `website`: 15 cases admitted and 114 refused. The e2e of the local cluster now has the same cases.

| Values | What happened |
| --- | --- |
| Local, with an entry in `images.routes` | The Job of the library chart and its pod were admitted. All near misses were refused by the expected policy: other images, commands, tokens, Secrets, gateways, labels, nodes and bounds. The existing cases of the load gave the same results as before |
| Test, without an entry | `vilna-tenancy-load-jobs` refused the Job and `vilna-tenancy-images` its pod, as today. The rendered policies of test and prod are the same as before, byte for byte |

It also showed that the quota refuses the pod without the priority class of its environment. The policy now
asks for that class, so the Job is refused at once with a clear message.

## Reviews

Three independent reviews on 2026-12-25 and 2026-12-26. Round 1 was on `623bb2c`, round 2 on `e0ad737` and round 3
on `de8986c`, which has the fixes of round 2 (`7fe6f61`) and the admission of the route Job. The commit after it
closes what round 3 found; round 4 looked at that
change (`3d3cca4`). After it only this file changed.

| Review | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | --- | --- | --- | --- |
| Code | Fail: 3 blocking, 5 small | Pass, 2 small conditions | Pass, 4 small conditions | Pass |
| Security | Fail: 1 blocking, 3 small | Pass, 1 small condition | Pass, 3 small conditions | Pass, one note for the merge with the kill of S37.13, now done |
| Requirements | Fail: 3 gaps of 42 criteria | No gap: 16 pass, 26 partial | The same, 2 rows to correct | No gap. It waits for the decisions above and the first runs on the pull request |

The partial criteria wait for a decision above, another repository, or what their row names.

## Still to do with other pull requests

Nothing: #902, #905 and #924 are merged in. The images have their line in `languages:` of `licences.yaml`,
and no new add-on needs an entry in `platform/addon-exemptions.yaml`.
