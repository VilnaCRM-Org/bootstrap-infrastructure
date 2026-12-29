# Status of the epics E9 and E36

State of 2026-12-25, after the pull request that adds this file ("this pull request"). Rows with "Code done, off" are of
2026-12-26. The later state of S36.13, S36.14, S36.21 and S36.24 is in the [hosting and recovery stories](hosting-recovery-status.md). The website and the CRM are
live in test and in prod. The stories are in [epics.md](epics.md). Nothing is dropped here: each "Proposed drop"
is a proposal, and the owner decides ([list](#proposed-drops)).

- **Done**: the code is in this repository. "Not live" says what a person still has to do.
- **Needed now**: protects the live website and is not finished.
- **Waits**: for the service, story or person named in the last column. For S9.3, S36.1 to S36.3, S36.5, S36.8, S36.15, S36.16, S36.32 and
  S36.44 the code came later, off, with #948: see [owner lists](owner-lists.md), the [edge and logs](edge-logs-status.md) and the [test gates](e36-test-gates-status.md).
- **Later**: nothing blocks it, and it protects no visitor today.

## E9 Observability

| Story | State | Reason or next step |
| --- | --- | --- |
| S9.1 (#468) Metrics store | Done | On in test and prod. The issue can be closed |
| S9.2 (#469) Rules and Alertmanager | Done | The issue can be closed. The receiver is S36.17 |
| S9.3 (#470) VictoriaLogs and Vector | Prepared | The add-on `logs`, on in test and in prod ([Edge and logs](edge-logs-status.md)). Not seen on the cluster of test yet |
| S9.4 (#471) alert-bridge | Code done, off | [Alert bridge](../../docs/alert-bridge.md): the program, its chart and the route, proven with the real vmalert and Alertmanager against a made-up GitHub. Open: the App of the owner, the published image, the add-on, and one real alert in test. The count of log lines needs the log store ([Edge and logs](../../docs/edge-and-logs.md)) |
| S9.5 (#472) Interim AWS alert path | Closed | Superseded by ADR-47 |
| S9.6 (#473) Flag relay and `flags-lint` | Partly done | This pull request: the relay as the add-on `flags`, off ([guide](../../docs/feature-flags.md)). Open: the switch-on, and `flags-lint` in the service repositories |
| S9.7 (#474) Guardrails and `flag-kill` | Code done, off | The alert `FlagGuardrailBroken` starts `flag-kill.yml` through the bridge. The proof asked for the kill 102 seconds after the first error, with a look every 5 seconds; the clusters look every 30, so **the 2 minutes until the flag is off are missed**. The workflow is here too, off. Open: a guardrail for only the visitors with the flag, the second App, an owner decision, and one real, timed kill |
| S9.8 (#475) External probes | Partly done | Outside probe: `Contabo Site Probe`, every 30 minutes, opens an issue. CPU steal: `NodeCpuSteal`, this pull request. The [uptime page](../../docs/uptime-page.md) (pull request 907) asks prod each minute, but from the test cluster at the same provider; it sends no message. Open: a check each minute from outside Contabo (account of the owner), and the switch of the [probes in the cluster](../../docs/observability.md#probes), which are built with the blackbox exporter instead of k6, because the admission policies refuse a CronJob. The removal of EMF belongs to the PHP services |
| S9.9 (#476) Synthetic load | Partly done | Not touched here, by the task. The load of a canary is merged. Since pull request 898 the platform allows the load all the time in test. Open: the `website` repository must switch it on, then the proof that the rules show it and the proof in the off-peak window |
| S9.10 (#477) Exposure ladder | Mostly done | The [template](../../.github/PULL_REQUEST_TEMPLATE/flag-ladder.md), the [steps](../../docs/feature-flags.md#expose-a-feature) and an example that the linter accepts, and refuses with a skipped step or without the record. Open: the test in k3d with the relay for a whole ladder, and the signed record of S36.44 |
| S9.11 (#478) Restore-drill reports | Code done, off | The drill sends its verdict to the bridge, which writes the issue and feeds `RestoreDrillFailed` and `RestoreDrillMissing`. Open: with S9.4, and a real drill |
| S9.12 (#479) Saturation of the monitoring | Done for the metrics | This pull request: memory, lost data, failing rules and notifications; disk and volume existed. The logs follow with S9.3 |

## E36 Parity

| Story | State | Reason or next step |
| --- | --- | --- |
| S36.1 (#683) Quality target before publish | Waits | Release workflows. Not a monitoring change |
| S36.2 (#684) Verification before promotion | Waits | S37.3 and S37.4 |
| S36.3 (#685) Cross-service e2e | Waits | The backends |
| S36.4 (#686) Prod smoke and content probe | Partly done | `scripts/prod_watch.py` checks the commit that prod serves after a release. The [uptime page](../../docs/uptime-page.md) asks prod each minute for a marker text, but it aborts no canary and sends no message. Open: the smoke Job, and a probe that rolls a canary back |
| S36.5 (#687) Nightly frontend suites | Waits | S37.3 |
| S36.6 (#688) Canary signal at low traffic | Partly done | The canary reads the edge and the synthetic load. Without data it pauses, never passes, and fires `CanaryNeedsAttention`. In prod the release workflow ends a canary that is still paused after about an hour: it puts the release before back and holds the next ones, unless the release is itself a rollback or nothing older exists. In test it only pauses. Open: the abort inside the cluster, by the reaper of S37.4; see the decisions. Visitor latency with little traffic: a [proposal](canary-low-traffic.md) with its simulated false-alarm rate, nothing changed |
| S36.7 (#689) Coraza WAF | Prepared, off | Coraza with the Core Rule Set behind Traefik, in detection mode ([page](../../docs/edge-waf.md)). It waits for the public host `api` and a published image. The owner decided on 2026-12-27 to wait for the first backend |
| S36.8 (#690) Rate limit and country block | Country block decided, rate limit needs a decision | The block of Russia is a rule at Cloudflare, [applied](../../docs/edge-and-logs.md#apply-the-country-block) to test and prod on 2026-12-27; no blocked request has proven it yet. The rate limit: Tried in Traefik, measured and withdrawn: its limit forgets a visitor after about 3 seconds of rest and lets the full burst through again, so it cannot hold the 10000 requests in 5 minutes of the story. Both belong to Cloudflare, see below. Until then `TrafficFlood` reports a flood and stops nothing |
| S36.9 (#691) HTTPS and TLS floor | Closed | |
| S36.10 (#692) Edge logs and metrics | Metrics done | Requests, 4xx and 5xx per route, on the dashboard Edge. Limited requests wait for S36.8. The logs wait for S9.3, the blocked counters for S36.7 |
| S36.11 (#693) Alert parity | Partly done | This pull request: 5xx, latency, flood, drop, availability. Three differ from the story: the drop compares with the days before and not with a week ago, the latency is judged at 0.25 and not 0.2 seconds, and 5xx count over 5 minutes and from 5 errors on, not over 1 minute (accepted by the owner on 2026-12-24). Each old alarm is mapped in the [parity matrix](parity-matrix.md). The two alerts on WAF and country blocks wait for S36.7 and S36.8 |
| S36.12 (#694) Cloudflare cache | Partly done | The rule for static 404s is merged. The rest is a change of `pulumi/clusters` of its own, which needs a gated run on the live zone |
| S36.13 (#695) Locked R2 buckets | Mostly done | Two locked buckets are in code: 400 days for all logs, 30 days for the backup copy. Open: tokens that can only write, a plan that shows their scope, and a recorded attempt to delete. See the proposed drops |
| S36.14 (#696) Second copy of the backups | Waits | The databases. The etcd copy is checked by `R2 Backup Inventory` |
| S36.15 (#697) Log archive | Built, off | Waits for a look at the healthy store of prod, and for a token right ([Edge and logs](edge-logs-status.md)) |
| S36.16 (#698) API server audit log | Waits | S9.3. It needs new node configuration, so a reinstall |
| S36.17 (#699) Slack messages | Prepared, not live | The sealed addresses are in `alert-receiver`, on in test and off in prod, and the checks allow them. The receiver is still off in both. Next: the receiver in test and a test alert, then the same in prod ([steps](../../docs/observability.md#turn-on-a-receiver)). Deploy messages follow later |
| S36.18 (#700) Platform dashboards | Done for what exists | This pull request: platform and edge, on in test and prod. Databases, Kafka and cost follow with their exporters |
| S36.19 (#701) Dashboard per service | Partly done | This pull request: the dashboard of the website, and one for the CRM, rendered by the add-on for each entry of `services` and not by the library chart (amendment of ADR-31, accepted on 2026-12-24). A check fails for a deployed service without a dashboard. The duration of a deploy is the time of the sync of Argo CD, without the canary after it. Open: a look at the panel with real data |
| S36.20 (#702) Previews | Waits | The frontends |
| S36.21 (#703) Account baseline | Waits | S36.16; the AWS part is a proposed drop |
| S36.22 (#704) Control-plane alerts | Code done, off | The [Cloudflare audit check](../../docs/cloudflare-audit.md) with replayed, made-up events. The backup alerts are on `main`. Open: the read-only token of the owner, and a proof with a real event |
| S36.23 (#705) Watchdog outside | Prepared, not live | This pull request: the alert `Heartbeat` and its receiver. The sealed address needs a reviewed exception of its own in the checks, like that of S36.17. Owner: an account at a monitor, and an uptime check on the website. The [uptime page](../../docs/uptime-page.md) asks prod from the test cluster, but it sends no message now, and an outage of Contabo takes it too |
| S36.24 (#706) MFA and no static keys | Waits | The owner checks the accounts |
| S36.25 (#707) Drift of `pulumi/clusters` | Done | Merged. The issue can be closed after a look at its criteria |
| S36.26 (#708) Policy pack for the new stack | Mostly done | `scripts/contabo_preapply_guard.py` refuses every type outside its list. This pull request: a test for all eight old AWS rules and IAM ([map](../../docs/platform-guardrails.md#policy-parity)). A new Pulumi policy pack and the tag rule are proposed drops |
| S36.27 (#709) Stateful prune safety | Partly done | This pull request: GR002 and GR003 refuse a stateful object without the options and its removal without a label. The policy `vilna-stateful-delete` refuses a deletion without an approval; tried on the API server of k3s 1.34, and it only warns in test and prod. The prune drill in k3d ([guide](../../docs/platform-guardrails.md#prune-drill)) proves that Argo CD keeps every object with the options. Open: `Deny`, a decision of the owner. `Prune=false` protects the namespaces and the CRDs of Argo CD, the Gateway API, Argo Rollouts and the monitoring. Not protected: the CRDs of cert-manager, Sealed Secrets and Traefik. The metrics volume has no such option; the operator keeps it when the store object goes |
| S36.28 (#710) Rendered diff on pull requests | Partly done | This pull request: the reusable workflow `service-diff.yml`. Open: each service must call it |
| S36.29 (#711) RBAC gate | Done | PT015 pins the rules of the pinned add-ons. This pull request: GR001 asks for a reason for each wildcard, cluster-wide right and secret read. Known limit: a new rule in an add-on that PT015 does not pin (`argocd`) passes when its kind already has a reason |
| S36.30 (#712) Scorecard and manifest scan | Mostly done | The nightly Scorecard runs. This pull request: GR004, Trivy on the rendered manifests. Open: record the first score |
| S36.31 (#713) Pins of workflows | Done | This pull request: one rule for workflows, reusable workflows and local actions, and the weekly updates of Dependabot |
| S36.32 (#714) k3d on service pull requests | Waits | Service pull requests |
| S36.33 (#715) Runner image on GHCR | Dropped by the [owner](owner-decisions.md#dropped-stories) | |
| S36.34 (#716) Runbooks | Partly done | Release, rollback, stuck canary, node rebuild and drills exist, and with this pull request the steps for the Argo CD alerts, node loss, the restore of etcd and PostgreSQL, site loss, k3s upgrade, the grow rule and the [inventory](../../docs/runbooks/README.md) with its check. [A failed certificate](../../docs/runbooks/failed-certificate.md) too. [Promote, hold and roll back](../../docs/runbooks/release.md) and [a stuck application](../../docs/runbooks/stuck-application.md) as well, and the check demands them. Open: three live drills |
| S36.35 (#717) Security baseline document | Done | This pull request: [the document](../../docs/platform-security-baseline.md), a checklist and a register of the controls with evidence |
| S36.36 (#718) Rotation and expiry | Done, dates open | This pull request: a register of names and dates, and a weekly check that fails 30 days or more before a date. Owner: the real dates. The alerts on certificates exist and are active only in `local`, until cert-manager is on |
| S36.37 (#719) Evidence collector | Done | This pull request: one file for each layer every month. Its AWS part is a proposed drop |
| S36.38 (#720) Argo CD alerts | Done | This pull request |
| S36.39 (#721) Cost labels | Partly done | This pull request: a register of owners and a monthly report. Open: an owner label on the workloads of the add-ons. In most upstream charts it can only be set together with the label of the pods, so it would restart pods of prod: for a pull request of its own. The cost-center label is a proposed drop |
| S36.40 (#722) Cost delta | Done | This pull request: the monthly difference on pull requests that change `pulumi/clusters`, with the cap enforced. Owner: confirm that Contabo charges no egress |
| S36.41 (#723) Reviewer for prod | Dropped by the [owner](owner-decisions.md#dropped-stories) | |
| S36.42 (#724) Valkey TLS and AUTH | Code done, off | [Valkey](../../docs/valkey.md) requires TLS and a password for each user. Open: the owner turns it on |
| S36.43 (#725) PostgreSQL audit log | Waits | The session on databases, and S9.3 |
| S36.44 (#726) Availability record | Waits | The databases and the signature of the owner |

One story of another epic was part of the task:

| Story | State | Reason or next step |
| --- | --- | --- |
| S4.9 Memory budget | Check done | `scripts/platform_budget.py`, this pull request. Both clusters fit ([numbers](../../docs/observability.md#memory)). Open: the measurement on the live clusters. The criterion on the gateway and `core-service` waits for them |

## Proposed drops

Only the owner decides; S36.33 is decided. Each one made sense only with AWS, or repeats something that exists.

| Story or part | Why it can go |
| --- | --- |
| S36.33 Runner image on GHCR (**dropped on 2026-12-27**) | It exists so that ECR can be removed. AWS is gone, and no workflow uses a private image of ECR. The Redis image of Argo CD still comes from the public registry `ecr-public.aws.com`; it needs no account. The criterion that CI fails on a reference to ECR goes too, or that image must move first |
| S36.21, the AWS part (PM-199 to PM-201, "the empty AWS accounts") | There is no AWS account left to list |
| S36.26, the IAM pins, the access analyzer, the tag rule and a new Pulumi policy pack | The first two are recorded as void in the story. Contabo and Cloudflare resources have no such tags, and the pre-apply guard already refuses what is not on its list |
| S36.39, the cost-center label | One owner pays for everything. The register of owners names who is responsible |
| S36.37, the AWS evidence | Its accounts are gone. Pull request 898 removed the last workflow about it |
| S9.8, the removal of CloudWatch EMF, Synthetics, dashboards and alarms | The AWS side is gone. Only a search in the PHP code is left, which belongs to those repositories |
| S36.13, a bucket of its own with 365 days for access and WAF logs | One bucket with 400 days keeps them longer |

## Decisions for the owner

1. **Alert receiver:** which Slack channel (ADR-30), and which monitor outside for the heartbeat and
   a check of the website each minute. Until then nobody gets a message.
2. **Rate limit:** the recommendation is a rate limiting rule at Cloudflare in `pulumi/clusters`,
   in a pull request of its own. It stops a flood before the server. The Free plan has one such rule with
   a short window, so the numbers of S36.8 would change; check the terms of the plan first. Prod already uses that one rule
   for "Leaked credential check", which is not in this code: choose one of the two.
3. **Country block (RU): yes, decided on 2026-12-27.** One custom rule at Cloudflare in
   `pulumi/clusters` instead of a country database in the cluster. It costs nothing, needs no
   monthly update and stops the request before the server.
4. **Coraza WAF: it waits until the first backend is live, decided on 2026-12-27.**
5. **Dashboards:** is `kubectl port-forward` enough, or should they get a host behind Cloudflare
   Access? The second needs a filter in front of Perses first.
6. **ADR-31:** the add-on renders the dashboard of each service. **Accepted on 2026-12-24.**
7. **Alert values:** the drop against the days before, 0.25 seconds for the latency, and 5xx over
   5 minutes from 5 errors on. **Accepted on 2026-12-24.**
8. **Path for the sealed address:** agree to the narrow change of the checks that the receiver needs
   ([list](../../docs/observability.md#turn-on-a-receiver))?
9. **Canary without data (S36.6):** in prod the release workflow rolls it back after about an hour. Is
   that enough, and may a paused canary in test wait for a person? The story asks for an abort inside
   the cluster.
10. The proposed drops.

Decisions of the alert bridge and the parts that came with it, all of them off until then:

11. **Issues in the public repository?** Recommended: yes, without lines of the logs, as it is built. A private repository would
    allow the lines, and needs its own installation of the App. In the public one the name of a node is hidden, so the issue of a
    full disk does not name it, as S38.11 asks; Alertmanager and the dashboard do.
12. **May an alert stop a flag by itself?** It needs the App `vilna-dispatch` with `Actions: write`, which can
    start, cancel, re-run and switch off every workflow of this repository. The bridge has a second App for the issues, so that
    the key for issues starts nothing. Recommended: yes for test, and for prod after one real kill in test. Without it a person starts
    `flag-kill.yml`, and the issue says so.
13. **The namespace `alert-bridge` instead of `observability`,** as the architecture says. Recommended: accept. The operator of
    the metrics reads Secrets in `observability`, and would see the key of the App.
14. **The blackbox exporter instead of k6** for the probes in the cluster (S9.8). Recommended: accept.
15. **A monitor at another provider** for the check from outside each minute (S9.8, S36.23). Needs an account.
16. **A ClusterRole that lists all pods** for the capacity alert (S38.11). Recommended: not now. The check of every pull request
    holds the same limits.
17. **The Cloudflare audit check** (S36.22): create the read-only token and turn it on. Recommended: yes.
18. **The kill within 2 minutes** (S9.7). Recommended: measure the first real kill, then either accept the time or let the rules
    of the guardrails look every 10 seconds.
19. **Visitor latency of a canary** (S36.6): look at the failed AnalysisRun of 2026-12-25 first, then decide the
    [proposal](canary-low-traffic.md).

## Reviews of the alert bridge

Independent reviews on 2026-12-26 of the change that starts at `9461a42`. Numbers only, because this page is public; every
finding was corrected, except the one accepted below, and nothing of it was ever switched on.

| Round | Head | Security | Code | Requirements |
| --- | --- | --- | --- | --- |
| 1 | `860b327` | 11 findings, 3 blocking | 14 findings, 4 blocking | No gap in 25 criteria, 6 findings in the text, 3 blocking |
| 2 | `6bb45bc` | 3 findings, 1 blocking | 7 findings, 1 blocking | Read together with the code: 1 finding open |
| 3 | `00e2383` | 3 findings, all low | With the security review | - |
| 4 | `f241d39` | With the code review | 3 findings, 1 blocking | - |
| 5 | `2e7fc86` | With the code review | **Pass**, nothing open | - |

Rounds 2 to 5 read only the corrections of the round before. After `2e7fc86` only these records changed. Known and accepted for now: many different alerts of one service can use up the rate limit of the App for the others.
