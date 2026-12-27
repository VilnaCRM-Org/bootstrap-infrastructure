# Alert bridge

`components/alert-bridge` turns an alert into a GitHub issue that has the numbers behind it, starts the kill of a flag when its
guardrail is broken, and writes the results of the restore drills. Stories S9.4 (#471), S9.7 (#474) and S9.11 (#478).

**Everything here is off in test and in prod, and nothing deploys it.** The image is not published and no key exists. The steps
of the owner are [below](#switch-on).

```mermaid
flowchart LR
  vmalert --> Alertmanager
  Alertmanager -- alerts, port 8080 --> bridge[alert-bridge]
  drill[restore drill] -- report, port 8082 --> bridge
  bridge -- asks the query again --> store[metrics store]
  bridge -- counts lines --> logs[log store]
  bridge -- one issue per alert --> GitHub
  bridge -- starts flag-kill.yml --> GitHub
```

## An alert becomes an issue

One issue for each alert, service and environment, for example `[prod] ErrorBudgetBurnFast: website`, with the label `alert`.
It has:

- since when the alert fires, its labels and its summary;
- the query of the rule and its result at the moment when the alert arrived;
- how many lines the service logged in the last 15 minutes, by container and level, when the log store is there;
- for a flag, whether the kill was started;
- how often the alert came back. The numbers of the last time stay in the text when the alert ends.

The bridge edits the text while the alert goes on, and writes a comment when an alert that was over comes back. **It never closes
an issue**: a person does that, with the cause. After that the next alert opens a new one.

**The repository is public, so everybody reads these issues.** The program therefore

- shows only the labels of a fixed list (`PUBLIC_LABELS` in `src/evidence.rs`), and hides the values of the others in the
  summary too. It does not do that for values of 1 or 2 letters, and for `namespace`, `alertgroup` and `action`. So an issue about
  a full disk says `[node]`; which one it is stands in Alertmanager and on the dashboard;
- hides tokens, keys, e-mail addresses, IP addresses and host names of the cluster, with the rules of the
  [status page](status-page.md). Both programs must pass the same cases, `tests/fixtures/redaction/cases.json`, and this one
  more in `bridge.json`. **This finds only patterns that it knows.** A new kind of name in a summary can still pass;
- shows no line of a log, only counts with a level from a fixed list. `logs.lines: true` adds the last 10 lines. Use it only with a private repository.

An issue counts only when the App itself opened it, so nobody can put a made-up state into it. A rule that a service
brought has its namespace in the title and an issue of its own, so it cannot end the alert of the platform or of another
service. More than 20 new issues in an
hour for one namespace are refused, at 1000 open issues with the label `alert` all are, and `AlertBridgeFails` fires.

## A broken guardrail stops a flag

A guardrail is a query that returns nothing while all is well. It is written into `flagGuardrails` of
`platform/addons/observability/values-<env>.yaml`:

```yaml
flagGuardrails:
  - flag: website.hero
    name: errors
    query: service:http_error_ratio:rate5m{service="website",revision="all",source="visitors"} > 0.01
    forMinutes: 1
```

When it returns something for `forMinutes`, the alert `FlagGuardrailBroken` fires, and the bridge starts the workflow
`flag-kill.yml` with the name of the flag, the environment and a reason. The workflow writes the kill
([Experiments](experiments.md)). Limits:

- **only in test.** The chart refuses `flagKill.enabled` in prod, where a person starts the kill. The workflow itself still
  accepts prod from the App, so the key must never leave the test cluster;
- **the example watches the whole website.** While 1 percent of the visitors see the flag, a broken variant hardly moves that
  number. A guardrail for the first steps must ask for the visitors with the flag, and the services do not measure that yet;
- only a flag of up to 63 characters whose name starts with a service that the add-on watches; the render refuses another one;
- an alert from the namespace of one service cannot stop the flag of another;
- not again for the same flag within 10 minutes. If the alert still fires after 30 minutes, it asks again;
- **a started run is no kill.** The issue says only that it was started. Look at the run: GitHub also accepts a start that the
  workflow then refuses;
- **it takes longer than two minutes.** The rule needs about two minutes until it fires, at one look every 30 seconds. After that
  come the run, the pull request with its checks, and the relay. The whole way was never measured.

For an experiment the block `experiment` of the flag file has the same queries. Copy them; nothing compares the two today.

## A restore drill reports

With `restoreDrill.report: true` the drill of `charts/restore-drill` sends its verdict: the name of the drill, how long the
restore took, and `PASS` or `FAIL` for each database. The bridge takes only the drills in its value `drills`. How many rows a table has, and what is wrong, stays in the log of the Job.

- The issue `[prod] Restore drill: latest`, with the label `restore-drill`, has the last results. A failed one adds a comment.
- `RestoreDrillFailed` fires until a drill passes.
- `RestoreDrillMissing` fires when a drill of `alertmanager.issues.drills` has not reported for its number of days. This also
  covers a report that was lost. The bridge keeps the time in memory and reads it back from the issue after a restart.

The kill of the drill's own CronJob or a full cluster is thus seen as well, only later.

## When the bridge itself fails

| Alert | Do |
| --- | --- |
| `AlertBridgeDown` | Alerts still reach the receiver of [Observability](observability.md#who-sees-an-alert). Look at the Application |
| `AlertBridgeFails` with `target="issue"` | The log of the pod has the status of GitHub: `401` the key is wrong, `403` a right or the rate limit, `404` the App is not installed on the repository. `more than 20 new issues in an hour` is a rule with a wrong label |
| `AlertBridgeFails` with `target="kill"` | **Kill the flag by hand**: start `flag-kill.yml`. Then the same table |

Alertmanager sends again what the bridge refuses. A bridge that is down cannot say so in an issue, therefore a receiver of its
own is still needed.

## Rights at GitHub

Two Apps, each with one key. The program asks for a token that is limited to one repository and one right, whatever the App has.

| App | Repository permission | Installed on | What somebody with the key can do |
| --- | --- | --- | --- |
| For issues, any name | `Issues: write` (and `Metadata: read`, which GitHub always adds) | `bootstrap-infrastructure` | Write, edit, label and close issues there, comment on pull requests, make labels. No code, no workflow |
| For the kill, **`vilna-dispatch`** | `Actions: write` (and `Metadata: read`) | `bootstrap-infrastructure` | Start, cancel and re-run **every** workflow there, switch a workflow off, also a check or the Cloudflare audit, and delete runs, logs, artifacts and caches |

This table follows from the permissions of GitHub as we know them and was not tried. GitHub has no right for one workflow only.

The second right is much stronger. Every workflow that can be started by hand checks who started it
([dispatch guards](dispatch-guards.md)), and `promote.yml` and `service-rollback.yml` admit no App. `flag-kill.yml` does, on purpose. The guard does not stop the rest of the table.
Without the second App the bridge only writes the issue, and a person starts the kill. This is an owner decision.

The name of the second App is fixed, because `flag-kill.yml` admits only it. The [QA hooks](qa-hooks.md) and the verify plugin plan `vilna-dispatch` with
`Issues: write` as well and on the services too. The bridge needs neither: whatever the App has, it asks
for a token with `Actions: write` on this one repository.

## Switch on

First in test. Every step is a reviewed pull request, except those of the owner.

1. **Decide** in which repository the issues open, and whether the kill may be automatic.
2. **Owner:** create the App for issues as in the table, without a webhook, and install it on that one repository. Create the
   labels `alert` and `restore-drill` there. The bridge finds its issues by them.
3. **Publish the image.** `components/alert-bridge/Dockerfile` builds it. It needs a package, a signature and a place in
   `platform/versions.yaml` like every image of ours, and `images` of the [admission policies](admission-policies.md#images).
4. **Make the chart an add-on:** move `charts/alert-bridge` to `platform/addons/alert-bridge`, with its project, its namespace in
   `platform/addons/namespaces`, its pins and its share of the [memory plan](observability.md#memory). It requests 16 MiB.
5. **Owner:** seal the Secret `alert-bridge-issues` with the keys `app-id`, `installation-id` and `private-key` for the namespace
   `alert-bridge`, like the [token of the zone](platform-tree.md#switch-on-order). Nobody else sees the key. The SealedSecret goes
   into the chart.
6. **Values of the bridge:** `enabled: true`, `environment`, and the image with its digest. For the counts of the log lines, once
   the add-on `platform-logs` runs: `logs.enabled: true`, and the NetworkPolicy of that add-on must admit this namespace.
7. **Values of `observability`:** `{namespace: alert-bridge, ports: [8081]}` in `targets` and `alertmanager.issues.enabled: true`.
   The render refuses the second without the first.
8. **Prove it:** an alert that fires in test must have an issue. `AlertsReachNobody` ends by itself.
9. For the drills: `restoreDrill.report: true`, their names in `drills` of the bridge, and `alertmanager.issues.drills`.
10. For the kill, in this order: the repository variable `FLAG_KILL_ENABLED` is `true`, else every
    run ends without a kill and without a message; the App `vilna-dispatch` is installed; its Secret `alert-bridge-kill` is
    sealed; `flagKill.enabled: true`. Then break one guardrail in test on purpose, and **look that the flag is really off**.

Turn off: `alertmanager.issues.enabled: false` stops the alerts at once. Deleting the installation of the App at GitHub makes the
key useless, without a change in the cluster.

## Access

The program asks its callers for no password. The NetworkPolicy is the only control: Alertmanager reaches port 8080, the pods of
the drill 8082, vmagent 8081. Whoever may create a pod with the labels of Alertmanager in `observability` can therefore write an
issue or stop a flag. Its way out is DNS, the two stores and port 443 of public addresses.

## Tests

| What | Command |
| --- | --- |
| Program, against a made-up GitHub | `make test-alert-bridge` (needs rustup) |
| Charts, routes, rules | `make test-platform-tenancy` |
| The whole way with the real vmalert, Alertmanager and stores | `make prove-alert-bridge`, by hand ([record](../tests/docker/alert-bridge/README.md)) |
