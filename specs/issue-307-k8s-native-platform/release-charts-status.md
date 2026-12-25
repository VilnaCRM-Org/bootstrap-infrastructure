# Status of the release and chart stories

State of 2026-12-25, after the branch that adds this file. The stories are in [epics.md](epics.md).
Everything that would change a running cluster is off or is only a file. Nothing is dropped here:
the [proposals](#decisions-for-the-owner) are for the owner.

- **Done**: every criterion is met without a live system.
- **Part**: the rest is named, and it cannot be done in this repository today.
- **Waits**: for the draft or the run that is named.

| Story | State | Evidence and what is open |
| --- | --- | --- |
| S4.5 (#423) k3s upgrades | Part | `scripts/k3s_upgrades.py` and `platform/k3s-upgrades.yaml`: two weeks between test and prod, the snapshot, one minor at a time, and the age of 90 days ([guide](../../docs/k3s-upgrades.md)). Open: the age only warns in CI, because the rule is broken today; and there are no Plans, see decision 2 |
| S4.6 (#424) `main` and `deploy/prod` | Part, off | `platform_promotion.py check-record` refuses a bump without a soak record, and `render` prints what prod would change ([guide](../../docs/platform-promotion.md)). Both clusters stay on `main`, see decision 3 |
| S4.7 (#425) Licences and languages | Done | Languages in `charts/vilna-platform/licences.yaml`; PB006 refuses a language without a reason, PB010 an old [page](../../docs/platform-components.md) |
| S4.8 (#426) Exemption register | Done | `platform/addon-exemptions.yaml` and `scripts/addon_exemptions.py`. Every rendered add-on runs as non-root with a read-only root; only Argo CD has no CPU and memory requests. An image by tag was refused before (`platform_versions.py`). Not seen: pods that an operator creates |
| S7.5 (#448) Migration, workers, flags | Done | Library chart 0.11.0, off by default. helm-unittest, 17 invalid values files, kubeconform, and a server-side dry run against Kubernetes 1.34. The AppProject of a service must get the kinds first ([guide](../../docs/vilna-service-chart.md#migrations-workers-and-flags-s75)) |
| S7.7 (#450) `route-register` | Part, off | The Job metric is the last step after `setWeight: 100`. Open: "unchanged file is a no-op" is the work of the client in the gateway, which does not exist; and the admission policies refuse the Job today ([list](../../docs/vilna-service-chart.md#route-registration-s77)). It did not run on kind |
| S7.10 (#453) Switch matrix | Waits | Three switches are `pending`: messaging for #902, backup S3 for #905, the flags retriever for #904 and #924. The rest is on `main` |
| S7.12 (#455) Restart under load | Waits | The harness and its self-test are on `main` ([guide](../../docs/rolling-restart.md)). Open: one run against a real Rollout in test |
| S8.3 (#459) Release-PR rule | Part, off | `release_shape.py --flag-kill` accepts only a kill, and LC013 finds a workload with two pods and no budget. Open: `service-ci.yml` passes the option when flags exist (S19); a service with a workload of its own must run the budget rule; the owner sets the rulesets that `docs/service-release.md` proposes |
| S8.6 (#462) Soak | Done | On `main` since `promote.py`; `tests/unit/test_soak_contract.py` now holds both criteria. One case is below the lower limit of an hour: the first release of a service waits 30 minutes, see decision 5 |
| S8.9 (#465) Analysis dry run | Part | Good, bad and unmeasured canaries: `platform_canary_e2e.py` on `main`. Open: the run in prod |
| S8.10 (#466) Platform promotion | Part, off | `platform_promotion.py decide`: 24 hours, healthy consumers, and the later promotion waits. Open: no workflow calls it, see decision 3 |
| S8.11 (#467) Route order and kill drill | Part | The order of the steps is proven on the rendered chart. Open: a run on a cluster (with S7.7), and the drill, which needs the alert bridge and `flag-kill.yml` |
| S24.1 (#612) arm64 of base images | Part | `arm64_images.py` names an image without arm64; `arm64-images.yml` builds and starts FrankenPHP with rdkafka, Node, Rust and static-web-server on an arm64 runner. All four started on amd64. Open: the first run on arm64 comes with the pull request |
| S24.2 (#613) Smoke test per platform | Part | Input `smoke-target` of `service-publish.yml`, off by default. A self-test job fails on arm64 only and proves that nothing is pushed. Open: the first run of that job comes with the pull request |
| S24.5 (#616) Local k3d on both hosts | Waits | The local cluster is in #917. After it: the same job on `ubuntu-24.04-arm` |
| S36.33 (#715) Runner image to GHCR | Proposed to drop | There is no controller and no runner image any more. #922 removes the last AWS material |
| S36.41 (#723) Reviewer on prod | Proposed to drop | Against the decision of the owner, see decision 6 |

## Decisions for the owner

1. **Kubernetes 1.34 has no support since 2026-10-27.** Recommended: upgrade test to 1.35 now, and prod
   14 days later, then 1.36 and 1.37 the same way. After that the age check can fail in CI.
2. **No upgrade controller (S4.5).** Recommended: change the story to the runbook and the record. The
   controller needs a privileged pod with the root of each host, for four servers.
3. **Prod on `deploy/prod` or on `main` (S4.6, S8.10).** Recommended: stay on `main`, and look again
   before the first service with data runs in prod.
4. **CPU and memory requests for Argo CD (S4.8).** Recommended: yes, in a pull request of its own,
   because its pods restart. Then the seven exemptions go away.
5. **First release after 30 minutes (S8.6).** Recommended: keep it. It has no version before it that could be
   healthy for longer, and no users yet.
6. **S36.41 against automatic promotion.** The story wants a reviewer for user-service and
   api-gateway-service. The owner chose automatic promotion of website and CRM, and nothing here brings a gate back.
   Recommended: drop the story. If the owner wants a person for sign-in releases, limit it to these two
   services when they exist.
7. **Drop S36.33.** Recommended: yes.
8. **Route registration (S7.7).** An exception in the admission policies is needed before the first use.
   Recommended: decide it together with the client of the gateway, not before.

## For the bundle

- The library chart is 0.11.0 here. #902 and #926 say 0.9.0 and #910 says 0.10.0. Merge them first, or take the
  highest number for all. The version is in three `Chart.yaml` files, one unit test and
  `docs/vilna-service-chart.md`.
- New images of #902, #905 and #924 need a line in `languages:` of `licences.yaml`. Then write the page
  again: `python scripts/platform_bundle.py table`.
- New add-ons without requests, or as root, need a change or an entry in `platform/addon-exemptions.yaml`.
- #924 and #926 also change `service-publish.yml`. The smoke step here stands directly before the build.
