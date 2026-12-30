# Prod can be examined after an incident

Issue [#356](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/356). On 2026-12-28 prod had short stalls, and a canary of
user-service was aborted because its metric `canary-valkey-failures` was not zero. Nobody could say why: prod kept no logs then, and
nothing shows its metrics.

This plan is about parts A to D. Masking for every service, pod logs in the cluster view and the access of agents to the logs are
the next pull request, which builds on this one.

## A. The log store of prod

It comes with [#994](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/994), which the owner lets start together with the gateway. Nothing of it is here,
but one test: the collector reads every container of every namespace on each node, so `user-service`, `valkey`, `kafka`, `databases`, `kube-system` and
`edge` are in (`test_the_collector_reads_every_pod_that_an_incident_needs`).

**Not collected:** the journal of the nodes, so the messages of k3s itself (kubelet, etcd, kube-router). An access log of the edge does not
exist either. Both are gaps, see the decisions below.

## B. The cluster view reads the metrics

Radar in both clusters gets `--prometheus-url`. See [docs/kube-access.md](../../docs/kube-access.md#metrics-in-the-view).

| Choice | Reason |
| --- | --- |
| A vmauth between the view and the store | The store has no login, and one port reads, writes and deletes. A NetworkPolicy knows no paths |
| It stands in `observability`, not in `cluster-view` | The project of the view allows no ConfigMap and no Secret, and must stay that small |
| No login at the proxy | The view has one account for all readers, so a password would add a Secret and no limit. The NetworkPolicy admits one pod |
| A fixed Service address | The view may not ask the DNS, because a name lookup is a way out |
| 4 queries at once | The analysis of a canary asks the same store |

No new right in Kubernetes, no new exception of a guardrail. New in the network: the view to the proxy (8427), the proxy to the DNS, the store (8428)
and vmalert (8080).

### What the labels hold

Everybody who may open the view, and every agent of theirs, can read all labels. Checked on 2026-12-28 in the code and the charts, not on a live store:

| Source | Labels | Personal or secret |
| --- | --- | --- |
| Traefik | router, service, method, status code | No. No path and no address |
| user-service | operation, route template, status class, topic, subscriber, reason | No. Its `docs/metrics.md` forbids user ids, e-mail addresses, tokens and raw paths |
| CloudNativePG | database, role, application and pod names | No |
| Argo CD, Argo Rollouts | names, repository address, revision, status | No. The repositories are public |
| kube-state-metrics, node-exporter | namespaces, pods, containers, nodes, devices | No |
| api-gateway | outcome, reason, status class, zone, route template, hash of a configuration | No |
| logs (Vector, VictoriaLogs), cloudflared | Not checked label by label | Open: read the label names in the view after the merge |
| VictoriaMetrics, vmagent, vmalert | `flag` with the command line | Flags that hold a secret show as `secret` |

## C. What an incident left no trace of

| Evidence | Now |
| --- | --- |
| Other machines take the CPU for a short time | Alert `NodeCpuStealBurst`; the panel existed |
| The disk is slow, so etcd is | Panel for the seconds of a flush, measured in both clusters, without the right that `capacity.enabled` needs |
| Pods of user-service lose their readiness for a moment | Alert `PodsLoseReadiness` |
| Valkey does not answer the rate limiter | Alert `RateLimitStoreFails` |
| A failed probe of the kubelet | Only through the readiness above. The kubelet is not scraped: that needs the right `nodes/metrics` |

## D. Design: logs and dashboards in a browser

Only a design. Nothing of it is in this pull request.

**Recommended:** two more names behind the Cloudflare Access application type that the cluster view uses, `logs.<zone>` and `dashboards.<zone>`,
for the GitHub team `infra-admins`, with a session of 8 hours.

1. The connector sends `logs.<zone>` to a vmauth of its own in `logs`, which passes on only the addresses for reading: the page
   `/select/vmui/` and `/select/logsql/`. The page is a part of VictoriaLogs, so there is no new program.
2. It sends `dashboards.<zone>` to Perses. Perses itself has a route that ignores its list of allowed addresses
   ([docs/observability.md](../../docs/observability.md#dashboards)). So first Perses asks `metrics-view` instead of the store. Then the
   worst that a visitor can do is to read metrics.
3. The connector checks the token of Cloudflare Access for both names, as for the view, so a wrong route alone opens nothing.

| Risk | Answer |
| --- | --- |
| Cloudflare sees the log lines in clear text | It already sees the traffic of all sites. Masking before storing limits what there is to see |
| A line holds something that no pattern knows | Only the team reads, lines go after the retention time, and masking comes first |
| A stolen session reads the logs for up to 8 hours | Read only. Access can end all sessions at once |
| The page runs heavy queries | A limit of queries at once in the vmauth, and the limits of the store |
| Everybody of the team shares one level of access | The lines of the kinds `audit` and `auth`, who did what, stay out of this address. The next pull request does the same for agents |

Rejected: Grafana, one more program with users and a database, and its licence is AGPL; opening the store itself, which has no login; a `kubectl` tunnel, which needs `cluster-admin`.

## E. Masked logs for people and agents

A second pull request on top of this one. The owner decided on 2026-12-28: agents may read the logs of the applications in prod, read only, with tokens, IP addresses and
mail addresses hidden, and the code and CI must prevent leaks.

| Part | What | State after the merge |
| --- | --- | --- |
| E1 | The collector masks every namespace before storing, and withholds a line that the runtime cut at 16 KiB. Without that, a password on the cut passed as two halves | On in both clusters |
| E2 | Pod logs in the cluster view stay closed for every namespace: Radar cannot mask them and reads no log store ([table](../../docs/kube-access.md#logs)) | Closed, with a check |
| E3 | A second, safe record of each application line from known parts only, and a reader proxy with a login, behind the login of the view, for that record alone | Built, off until the owner seals a password |
| E4 | CI sends a record of each kind through the real collector, and refuses a way to logs that goes around the masking | On |

Client addresses keep 16 bits (IPv6: 32), as before. The review of the services asked for 24 and 48. The shorter form hides more, and no question so far needed the longer one.

The rules fail closed. Five rounds of review each found a new way to write a value that a rule for the end of a value did not know. So no rule looks for the end:
a key in JSON loses its whole value, and a text loses everything behind the name of a secret. The price is text behind such a name in an error line.

The security review then showed that rules for names never end. So the masking stays for what is stored, and readers get an allow-list: the safe record has only
known parts, and of user-service also constant error texts from a list that a person reads. The reader opens one service at a time, user-service first.

Order: masking is live first. The reader enforces it: it shows only records with the version of the rules that it names.

## Decisions of the owner that stay open

None of them is in this pull request.

1. `capacity.enabled`: kube-state-metrics may list the pods of all namespaces. Recommended: not now.
2. `probes.enabled`: a pod may open connections to the internet on port 443 and asks our sites once a minute. Recommended: yes, after the gateway runs.
3. The journal of k3s in the log store: the collector reads one more path of the host. Recommended: yes, it is the only record of etcd and the kubelet.
4. The kubelet metrics, with the right `nodes/metrics`. Recommended: not now, `PodsLoseReadiness` shows the result.
5. Part D: whether to build it.

## The merge

After #994, whose log store and gateway must be Synced and healthy first.

1. No canary may run at the merge and for 20 minutes after, as a precaution: an analysis without data pauses or aborts. These pods restart, in both
   clusters: `node-exporter` on every node (a short gap in the metrics of the nodes), Perses, and the cluster view. The view and the tools of the agents
   are away for a moment, and the view loses the history of events that it holds in memory, so do not merge while somebody examines an incident.
2. Then `observability` and `cluster-view` must be Synced at the merged commit, in both clusters. The proxy has to run before the view can use it; the view
   itself does not need it to start.
3. Proof in both clusters: `query_prometheus` with `up` answers in the view.

**Back:** revert the merge.
