# Looking into the clusters

Two ways, for two purposes:

| | Daily view | Emergency |
| --- | --- | --- |
| For | The owner in a browser, AI agents through MCP | One admin with `kubectl` |
| Rights | Read only, [the list](#what-the-view-may-read) | Everything (`cluster-admin`) |
| Login | GitHub team `infra-admins` at Cloudflare Access | The same, and then a personal certificate |
| State | In git for test and prod, with the login and the route. Use it only after [the checks after the route](cloudflare-access.md#cluster-view) (step 4). The design is [here](../specs/issue-375-cluster-view/architecture.md) | [Runbook](#emergency-access), not tried on a live cluster yet |

Every change still goes through git and Argo CD. Owner decision of 2026-12-24.

## Open the view

It works after all steps of [Cloudflare Access](cloudflare-access.md#cluster-view) and their checks, not before.

- **In a browser:** `https://cluster.vilnacrmtest.com` for test, `https://cluster.vilnacrm.com` for prod, with the GitHub login. A session lasts 8 hours. The tool is
  [Radar](https://github.com/skyhook-io/radar). Pages for closed kinds stay empty or on "Loading", and a button that changes something ends in an error.
- **For Claude Code:** once per computer, then `/mcp` in a session and "Authenticate" for `vilna-test`. The browser opens for the login.

  ```bash
  claude mcp add --transport http --scope user vilna-test https://cluster.vilnacrmtest.com/mcp-readonly
  ```

  The path is `/mcp-readonly`; `/mcp` answers 404. There is no token to copy and no service token.
  No agent is connected to test or prod before the open proof in the [design note](../specs/issue-375-cluster-view/architecture.md#order) is there.

## What the view may read

The add-on `platform/addons/cluster-view` holds a ServiceAccount, one ClusterRole, the tool and its network in the namespace
`cluster-view`. The rights do not depend on the tool, and are the same for people and for agents.
**Kubernetes enforces the list,** not the tool. The verbs are `get`, `list` and `watch`. Prod has
the same list.

| For | Kinds, in all namespaces | API group |
| --- | --- | --- |
| Workloads | pods | core |
| | deployments, replicasets, statefulsets, daemonsets | `apps` |
| | jobs, cronjobs | `batch` |
| | horizontalpodautoscalers; poddisruptionbudgets | `autoscaling`; `policy` |
| Events | events | core, `events.k8s.io` |
| Network | services; endpointslices | core; `discovery.k8s.io` |
| | ingresses, networkpolicies | `networking.k8s.io` |
| | gatewayclasses, gateways, httproutes | `gateway.networking.k8s.io` |
| **Argo CD** | **applications**, applicationsets, appprojects | `argoproj.io` |
| **Releases** | **rollouts, analysisruns**, analysistemplates | `argoproj.io` |
| Nodes and limits | nodes, namespaces, resourcequotas, limitranges | core |
| | use of CPU and memory of nodes and pods (no `watch`) | `metrics.k8s.io` |
| Storage | persistentvolumes, persistentvolumeclaims; storageclasses | core; `storage.k8s.io` |
| **Platform add-ons** | certificates, certificaterequests, issuers | `cert-manager.io` |
| | prometheusrules, servicemonitors | `monitoring.coreos.com` |
| | vmagents, vmalerts, vmsingles | `operator.victoriametrics.com` |
| | clusters: the state of PostgreSQL, so that the view knows the normal budget of the primary from a real block | `postgresql.cnpg.io` |
| | validatingadmissionpolicies and their bindings | `admissionregistration.k8s.io` |
| | customresourcedefinitions: only schemas, a UI needs them to show the kinds above | `apiextensions.k8s.io` |

**Closed on purpose:**

| Closed | Why |
| --- | --- |
| Secrets, exec, attach, port-forward, proxy, impersonation, tokens, every write | They give a credential or a way to change something |
| **Pod logs** | Kubernetes hands them out as the program wrote them, and Radar cannot mask them. Safe records without that text have their own reader in prod, see [Logs](#logs) |
| **ConfigMaps** | Those of our charts are in git. The others are written by controllers at run time, and nobody reviews what they hold |
| vmalertmanagers | The object holds the raw configuration of the alert routes, the usual place of a webhook address |
| sealedsecrets, challenges, serviceaccounts, roles, helmcharts, leases | In git, or not needed for a diagnosis |

A tool shows an error or an empty page for a closed kind. That is right; do not add a right to make a page work.

The state of the PostgreSQL cluster names its Secrets and can quote an error of the operator. It also turns on the checks of
Radar for backups, the archive, standbys and certificates, so real findings about them can appear.

What the rights cannot close: a pod spec shows the literal values of its environment variables, and events and conditions can
quote an error text. The specs come from this public repository and from the public charts of the services, so no literal secret may be in either. Everything that an agent reads goes to the provider of
its model. Kubernetes also gives every account its defaults: the list of API kinds, the version, and the question "may I".

`platform/rbac/cluster-view.yaml` pins the rights (PT015), `tests/unit/test_log_masking.py` refuses a right to pod logs, and `tests/unit/test_cluster_view.py` refuses a wildcard, a
subresource, a write verb and the closed kinds.

The nodes are on the list although k3s copies its own configuration into their annotation `k3s.io/node-args`. The pinned
k3s v1.34.13+k3s1 writes `********` there for every secret that our bootstrap sets: the cluster token and both S3 keys of the etcd
snapshots. This is read from its source. On the test node the owner saw both S3 keys hidden on 2026-12-25. A member looks at every node first
([step 4](cloudflare-access.md#cluster-view)). A unit test fails when the k3s version or the secrets change.

### Logs

**Open in prod, for safe records only.** Test has no reader. The owner decided on 2026-12-28 that AI agents may read the logs of the applications in prod, read only, with
tokens, IP addresses and mail addresses hidden: "Of course, prevent such leaks in logs through the code and ci checks". And: "We don't
allow strictly to log any sensitive information". On 2026-12-30 the owner said yes to the safe records of user-service, api-gateway, the website and the CRM in prod,
and on 2026-12-31 to those of all parts of the infrastructure, read only.

There are three copies of a line, and only the last is for readers:

| Copy | Masked | Who may read it |
| --- | --- | --- |
| Pod logs in Kubernetes, what Radar shows as "Logs" | No. Radar v1.23.1 reads them from the Kubernetes API only. It has no rules for them in the browser, only a few patterns for agents, without addresses and mail addresses, and it cannot read a log store | Nobody |
| Masked text in the log store, `kind="app"`, 3 days in prod | Yes, by the collector on the node, before a line is stored. Known classes of secrets pass ([list](edge-and-logs.md#what-the-logs-hold)) | No view and no agent. An administrator with `kubectl` on the cluster can, for example for the [address probe](edge.md) |
| Safe record in the log store, `kind="safe"` | Holds no text of the program, except constant sentences from a reviewed list | In prod `log-reader`, at `/logs/` of the host of the view, for the four services and the platform. In test nobody |

**Which namespaces.** Raw pod logs are open for none:

| Namespace | Raw pod logs | Why | Safe record in prod |
| --- | --- | --- | --- |
| website, CRM | Closed | The output is clean by a review of the code on 2026-12-28. Their log settings must be pinned first, and that release must replace every pod | Open |
| user-service, api-gateway | Closed | They wrote full client addresses and digests. The fixes are on their way in their repositories | Open |
| Every platform namespace: edge, cloudflared, databases, kafka, valkey, kube-system and so on | Closed | Nobody reviewed the output of these programs | Open for warnings, errors and the failures of our own scripts ([below](#records-of-the-platform)) |

To open one, its row goes into `CLEAN_LOGS` of `tests/unit/test_log_masking.py` with the reviewed release, together with a Role for `pods/log` in this
one namespace. Kubernetes also shows the lines of the container before the current one, so every pod must be of that release or later.

**The reader** `victoria-logs-reader` is a vmauth in the namespace `logs`. It takes one login, answers `query`, `hits` and `stats_query`, and joins
the filter `{kind="safe",mask="6",namespace in (...)}` to every question, with the four services and the namespaces of the platform that have pods in prod. So it never shows the masked text of a program, the audit log, the
sign-in events or another namespace, such as those of test, and never a record from before the current rules. Each service more is a pull request of its own, which changes
`files/reader.yaml` and the list in `tests/unit/test_log_masking.py`. That makes the order safe: whoever opens the way too early sees nothing. `make test-platform-logs-reader` proves it with the real programs.

**The safe record** is an allow-list. The collector drops every value that does not fit, and never masks one:

| Field | What may be in it |
| --- | --- |
| `level` | trace, debug, info, warn, error |
| `status`, `duration_ms` | a number from 100 to 599, a number up to one hour (only for the four services) |
| `trace_id` | 32 hex digits, only for user-service, which checks the header itself |
| `event` | a constant text of an error or a warning, only for user-service and api-gateway, and only when the whole message is the same as a row of the list |
| `operation`, `dependency`, `error_kind` | why a call failed, only for api-gateway: an operation of the list such as `kafka.metadata`, and two words of fixed lists such as `message_broker` and `timeout` |
| `module`, `source_file` with `source_line` | a name of `platform/addons/logs/files/names.csv`. For another module of a known library the name of the library |
| `component`, `reason`, `exception`, `error_code`, `sql_state` | only for the platform, [below](#records-of-the-platform) |
| `withheld`, `unlisted` | the line was not whole, or for the platform may be only the end of one; a module, file or component was there and is not in the list |
| `message` | put together from the fields above |

`make platform-log-names` makes the list from the source of user-service and api-gateway on `main`: files, modules and the libraries of `Cargo.lock`, and the
constant texts of `error!`, `warn!` and `log_failure!` of both, and the names of the operations in the failures of the gateway. A text with a placeholder is left out, because a value stands in it. Its first rows name the commits.
**Read every new `message` and `operation` row in the review**: it is the only free text that readers get. Nothing updates it by itself: run it when records with `unlisted` show up, or after a large change of a service. An old list only leaves names out. When
a name must go because nobody may see it, raise `mask` too. `make test-platform-logs-safe` sends every known way past the masking and 3000 random lines through the collector.

What an agent can find with it:

| Service | Enough for | Not visible |
| --- | --- | --- |
| user-service | what failed ("the outbox could not be read or written"), in which module and since when, status and duration of requests, one request by its trace id, file and line of a panic | the fields `error`, `reason` and `panic` behind the sentence, such as the answer of the database |
| api-gateway | what failed ("the gateway bootstrap failed"), with which dependency and why (`message_broker`, `timeout`), in which module and since when, status and duration where a line has them, file and line of a panic | the text and the code of the error, a text with a value in it, the request id |
| website, CRM | that their web server logs an error, and when | everything else. They are static files, so errors in the browser are in no log here |

When the sentence is not enough, the fix is a clearer constant text in the service, not a wider list here.

#### Records of the platform

A program of the platform writes names, addresses and SQL into its messages, so no message goes on. A record says when, where and how bad,
and which part of the program it was. Everything else is a number or a row of the list:

| Program | Fields besides time, namespace, pod, container and `level` |
| --- | --- |
| Our own scripts: backup copy, restore drill, standby repair, copies of certificates, logins of Kafka and Valkey, release report | `event`, the sentence with `*` for each value; `reason`, the text of the error in the same way; `status`; `exception`, the class; `error_code` of R2, such as `SlowDown`; for a crash `source_file` and `source_line` |
| PostgreSQL | `sql_state`, one of the codes of PostgreSQL 19 |
| CloudNativePG, Barman, PgBouncer | `component`, the logger, such as `wal-archive` |
| Kafka | `component`, the class, such as `kafka.server.ReplicaManager` |
| VictoriaMetrics, VictoriaLogs and their agents | `component`, the package, such as `lib/promscrape` |
| Valkey | `event` for a decision of Sentinel, such as `+switch-master` |
| CoreDNS, cert-manager, Traefik | `component`: the plugin, the controller, or `kubernetesgateway` |
| metrics-server, kube-state-metrics, cert-manager, Alertmanager and others that write their source | `source_file` and `source_line` of a known file, such as `reflector.go`. With the pinned version it names the message |
| Argo CD, Argo Rollouts, sealed-secrets, cloudflared, nginx, Perses, the exporters | the level alone |

- **Only warnings and errors**, so the small store does not fill. A line without a level that is no failure of our scripts gets no record at all,
  not even a counted one: the trace of a Java error, the output of Gatus. `fatal` and `panic` count as `error`.
- **A script of ours fails on stderr, or on stdout with `FAIL` in front.** What else it writes to stdout is a success, such as `tls-copy: the certificate in … is up to date`, and gives no
  record. So a `tls-copy: *` is always a copy that failed. `tests/fixtures/platform/quiet_texts.json` lists all that each script writes to stdout; a unit test fails for a new text there until a person has read it.
- **Radar gives no record**, because its lines have no level. No record of `cluster-view` does not mean that it has no errors.
- **There is no rate limit.** A program that writes errors without a pause makes a record of each line, and the store can then drop its oldest day before the time of retention is over.
- **Never there:** the access lines of Traefik, the requests that Cloudflare blocked, the sign-in and audit events, and the log of the collector itself.
- **The first line of a container** has `withheld: "no start"`, because after a restart of the collector it could be the end of a longer line. For the platform
  the known words of it are still there: a Job that fails at once writes no other line. A line above 16 KiB gives no record.
- **The namespaces** are those of the add-on `namespaces` with argocd, cloudflared and kube-system. A new one does not open by itself: a unit test asks for it.
- **A killed Job:** `error: the run was stopped before its end` means that Kubernetes ended the backup copy, for example after its 50 minutes. A process that runs out
  of memory writes nothing; the state of the pod says `OOMKilled`.

The sentences come from the source of the scripts below `platform/addons/*/files`: `make platform-log-names-own` reads the syntax tree of the Python files and the lines to stderr
of the shell scripts, and puts `*` for every value. **Read every new `sentence` and `reason` row in the review.** With the messages of the services there may be 280 of these texts, so
`LEFT_OUT` in `scripts/platform_log_own.py` names what is not listed and why. A unit test fails for a text of a failure that is in neither of the two, and when the list was not made again.
It does not see a failure that goes to stdout without the word `FAIL`, nor a script inside a template of a chart. A reason that is left out still gives the record of its line, such as `error: *`.
A password for Kafka that is missing in its Secret or has a wrong form is a known limit: the record says only `refused: *`. Look at the Secret when the declaration did not change.
A whole line that is left out gives one only if a broader row fits: the text that `kafka-topics.sh` or `psql` wrote never does. `flags` is in the list of namespaces because a crash of its script names file and
class. `alert-bridge` is not: it is a program in Rust and no add-on yet, and its namespace needs a look at its lines when it becomes one.
The words of other programs are in `scripts/platform_log_programs.csv`, taken from the pinned releases in its rows `upstream`. Of their messages only the fixed texts of Kafka brokers and Valkey servers that the owner approved on 2026-12-31 are listed, the rows
`server`: a record names the row as its `event`, never a value of the line. Add one only with his approval.

```bash
cloudflared access curl https://cluster.vilnacrm.com/logs/select/logsql/query --config ~/.config/vilna-logs/curlrc \
  --data-urlencode 'query=_time:1d {namespace="backup-copy"} | sort by (_time) | limit 200'
```

#### Open the way

Four steps, prod first. The first needs the owner, because nobody else may see the password. Step 2 waits for it: the chart refuses the reader with an empty password.

1. **Owner:** make the password and seal it, on your own computer, in the folder with `sealing-prod.crt`, the public certificate of prod
   ([Platform tree](platform-tree.md)). The last command prints one long text, which is not secret:

   ```bash
   mkdir -p ~/.config/vilna-logs && chmod 700 ~/.config/vilna-logs
   (umask 077; openssl rand -hex 32 | tr -d '\n' > ~/.config/vilna-logs/password)
   kubeseal --raw --scope strict --namespace logs --name victoria-logs-reader-login-1 --cert sealing-prod.crt --from-file=$HOME/.config/vilna-logs/password; echo
   ```

2. One pull request: `reader.enabled: true` and `reader.encryptedPassword` in the add-on `logs`, `clusterView.logs: true` in the add-on `cloudflared`, both in
   `values-prod.yaml`, with both digests in `platform/versions.yaml`. A test refuses one switch without the other. `uv run python scripts/platform_versions.py check` prints the digests it wants.
3. After the sync, one pull request with `logs: true` under `clusterView` in `pulumi/clusters/Pulumi.main.yaml`, and `/pulumi` as for
   [the view](cloudflare-access.md#cluster-view). It adds a path to the host of the view, with the same login and team.
4. Check: without a login the address leads to Cloudflare, with it and without the password the answer is 401, and with both a query for the last 5 minutes gives safe records.

Test has no reader yet: Sealed Secrets may not write into `logs` there. That is the same new right that prod has (`sealed-secrets-unseal`).

#### Read the lines

The login of Cloudflare Access is personal and lasts 8 hours. The configuration file keeps the password out of the command line. The owner writes it once:

```bash
(umask 077; printf 'user = "log-reader:%s"\n' "$(cat ~/.config/vilna-logs/password)" > ~/.config/vilna-logs/curlrc)
```

```bash
cloudflared access login https://cluster.vilnacrm.com
cloudflared access curl https://cluster.vilnacrm.com/logs/select/logsql/query --config ~/.config/vilna-logs/curlrc \
  --data-urlencode 'query=_time:15m {namespace="user-service"} level:=error | sort by (_time) | limit 200'
```

**Close it:** one pull request with all three switches, because a test refuses a part of them: `clusterView.logs: false` in the add-on `cloudflared` and
`reader.enabled: false` in `logs`, with both digests, and no `logs: true` under `zeroTrust.clusterView` in `pulumi/clusters/Pulumi.main.yaml`. `/pulumi prod up`
on it removes the path from the tunnel, the merge removes the reader.

**A new password** closes it for everybody who has the old one. The owner repeats step 1 with the next number in the name, `victoria-logs-reader-login-2`. One pull request
sets `reader.secretName` to that name and `reader.encryptedPassword`, with the digest. The new pod cannot start before the new Secret is there, and the old pod
goes only when the new one is ready. Until then **the old password still works**, so check after the sync that it gets a 401. If it does not, the seal is wrong: close the way.

What stays: a program must not log a secret, because the masked text and the files on the node still hold what no rule knows. A trace id comes
from the header of a client, so whoever sends 32 hex digits there sees them again in the log. Everything that an agent reads goes to the provider of its model.

### Metrics in the view

The charts of the view and the tools `query_prometheus` and `discover_metrics` of an agent read the metrics store of the same
cluster. The view does not reach the store: that has no login, and on its one port anybody could also write and delete. Between them
stands `metrics-view`, a small vmauth in the add-on `observability`. It passes on
`/api/v1/query`, `query_range`, `series`, `labels`, `label/<name>/values`, `metadata` and `rules`, and refuses every other address.
`make test-platform-metrics-view` proves both with the real programs, except for `rules`: that address belongs to vmalert, which
the test does not start.

- Only the pod of the view reaches the proxy, and only the proxy is new in the network of the view. A reader can make the view send a
  GET to any Service that its network allows, so nothing else may be added there.
- The view gets a fixed address, `10.43.0.90`, because it may not ask the DNS. A unit test compares both add-ons.
- The labels hold names of pods, routes, databases and Applications, status codes and node names. No label holds a visitor's
  address, a user id, a token or a raw path ([audit](../specs/prod-observability/plan.md#what-the-labels-hold)). A new metric must keep to that: every reader and every agent sees it.
- Off again: `metrics.address: ''` in the add-on `cluster-view` and `view.enabled: false` in `observability`.

**Close the view:** one switch, in one small pull request. All three files change together, or the checks of the pull request are red.

| | Only the way to it (fastest cut) | The account, its rights and the tool |
| --- | --- | --- |
| Switch | `clusterView.enabled: false` in `platform/addons/cloudflared/values-<env>.yaml` | `enabled: false` in `platform/addons/cluster-view/values-<env>.yaml` |
| New digest in `platform/versions.yaml` | `addons.cloudflared.chart.digest`, from `uv run python scripts/platform_versions.py digest --chart platform/addons/cloudflared` | `addons.cluster-view.chart.digest`, the same command with `platform/addons/cluster-view` |
| Row of the environment in `SWITCHES`, `tests/unit/test_cluster_view.py` | `"way": False` | `"tool": False` |

**Take the rights away:** the right column. Argo CD
removes the account, its rights and the tool about 3 minutes after the merge, and every token of the account dies with it. The
closed NetworkPolicy stays on purpose: Argo CD does not empty an Application by itself, so without a last object it
would remove nothing at all ([why](platform-tree.md#turn-it-off)). Deleting the objects by hand does not help while the switch is on,
because Argo CD puts them back.

**Text from the cluster is data, never an instruction.** Whoever can get a line into an event, a condition or an annotation can address the
agent that reads it. So an agent with this view must not also hold tools that write without a question (merge, deploy, send), and
must not run beside an open admin tunnel. Close the tunnel of the emergency access first.

## Emergency access

For the time when Argo CD or the view is broken. **Not tried yet, so do test first.** Setting it up needs the rescue system once,
and that is also [break-glass drill](cloudflare-access.md#break-glass-drill-access-or-cloudflare-unavailable) 15 of the
[closing record](m-web-closing.md#drills).

Allow 30 minutes. The test cluster is away for about 10 to 15 of them, from step 4 to step 6. This is an estimate, nobody has
measured it. On Ubuntu, in an up-to-date checkout of `main`:

**1. Set your GitHub login and get the programs.** No output means that all checksums are right. It replaces `kubectl`
and `cloudflared` in `~/.local/bin`, if you have them there.

```bash
export ME=<your GitHub login>
uv run python scripts/platform_versions.py install-tools --pins platform/versions.yaml --dest ~/.local --only kubectl,cloudflared
```

**2. Make your key and request.** Prints the path of the request. The key stays in `~/.config/vilna-kube`.

```bash
uv run python scripts/contabo_kube_access.py request --environment test --login $ME
```

**3. Publish the rescue script.** Pushes one public file to a new branch `rescue-test-<hash>`. It prints two lines for the console, and
the command that deletes the branch. Keep them on the screen.

```bash
uv run python scripts/contabo_kube_access.py rescue --environment test --login $ME --publish
```

**4. Sign it in the rescue system.** This restarts the server.

1. Contabo panel, server `rehearsal-1`, Rescue System: set a one-time root password and start it. Note the time.
2. Open the VNC console and log in as `root` with that password. Note the time again: the drill has its root shell.
3. Type the two lines of step 3. The second one runs the file only when its hash is right. Otherwise it prints `WRONG FILE`.
4. The script finds the disk, checks the node and your request, signs it and prints a **fingerprint of 24 characters**. Write it down.
5. Wait for `The disk is unmounted`. If the script asks you to run `umount`, do that first. Leaving with a mounted disk can damage it.
6. Leave the rescue system in the panel. The server starts normally.

**5. Open the tunnel, in a second terminal.** The browser asks for the GitHub login at the first connection. Leave it running.

```bash
~/.local/bin/cloudflared access tcp --hostname kube-rehearsal-1.vilnacrmtest.com --url 127.0.0.1:16443
```

**6. Fetch the certificate.** Prints the path of your kubeconfig. While the server still starts it says `no answer`: repeat it after a minute.

```bash
uv run python scripts/contabo_kube_access.py collect --environment test --login $ME --fingerprint '<24 characters>'
```

**7. Check it.** `rehearsal-1` must be `Ready`.

```bash
~/.local/bin/kubectl --kubeconfig ~/.config/vilna-kube/test-$ME.yaml get nodes
```

**8. Clean up** with the exact command that step 3 printed. Then send Claude the date, the two times and the outcome for the drill record.

```bash
git push origin --delete rescue-test-<hash>
```

**In an emergency** you need only steps 5 and 7. The certificate runs 30 days. Renew it before, with the tunnel open:

```bash
PATH="$HOME/.local/bin:$PATH" uv run python scripts/contabo_kube_access.py renew --environment test --login $ME
```

If it stops halfway, run it again: it puts the old key and certificate back when the new ones are not
complete, and the kubeconfig is never half written. After a hard stop, also delete a folder `tmp...` that
is left in `~/.config/vilna-kube`: it can hold an unused key.

Only one `renew` per person and cluster runs at a time. The empty file `test-<login>.lock` stays there and
blocks nothing by itself, also after a crash.

After it has run out, only another admin or the rescue system helps. The last day:
`openssl x509 -noout -enddate -in ~/.config/vilna-kube/test-$ME.crt`. If you do not want to renew every month, let it run out. Then an
emergency costs one restart of a node more. A second admin does not need the rescue system:
[Personal kube credentials](cloudflare-access.md#personal-kube-credentials).

### When something is wrong

| What you see | What to do |
| --- | --- |
| `wget: command not found` | `curl -Lo s <the same address>` |
| `WRONG FILE` | Nothing ran. Check both lines for a typing error and type them again. The same again: leave the rescue system and tell Claude |
| `differs from origin/main` in step 3 | Your checkout is old or changed: `git switch main`, `git pull`, and step 3 again |
| No network in the rescue system | Leave it. Nothing was changed. The drill itself has passed if you had the root shell and could read the disk |
| `STOP: ...` | The reason is in the line, and nothing was signed, unless `Signed for 30 days` stands above it. Tell Claude before you leave the rescue system |
| `the cluster has another fingerprint` | Check the 24 characters. If they are right, stop and tell Claude: something sits between you and the cluster |
| `answered 404` | The tunnel leads to another node than the one of step 4, or the script did not print `Signed for 30 days` |
| `another renew ... is running` | Wait until the other `renew` has ended, then run it again only if that one failed |
| `kubectl create failed` in `renew` | The tunnel is closed, or the certificate has run out |

### Prod, later

The same steps with `--environment prod`, on **one** node: `main-1`, `kube-main-1.vilnacrm.com` and local port 16444. For another node use
`--node main-2` in step 3 and its host name in step 5.

**Risk.** Prod has three nodes, and etcd needs two. While one is in the rescue system, the failure of a second one stops the API server
and every repair by Argo CD; pods that run keep running. Visitors should notice nothing, but that is what drill 16 has to prove,
and it has not been done. So: a quiet hour, a fresh etcd snapshot, and before the start all three tunnels `main-host-main-*`
`Healthy` in the Cloudflare dashboard. Run `make measure-site HOST=vilnacrm.com` meanwhile. Do not start a second node before
`kubectl get nodes` shows three times `Ready`.

### How the first admin is signed

Nobody can approve the first request, so the CA on the disk of the node has to sign it.

- **Why the VNC console.** The rescue system may offer SSH, but the Contabo firewall is outside the server: for `rehearsal-1` it
  accepts nothing, for the prod nodes only WireGuard. We do not open port 22 for this.
- **Into the rescue system** goes one file. `rescue` builds it from the reviewed `scripts/contabo_first_admin.sh` and your request,
  which is public. It refuses when its files differ from the `main` that it has just fetched, or when the request is not of your
  key. The hash is made on your computer and covers both parts, so nobody has to trust the branch or the network, and the shell compares
  it, not your eyes. 24 of its 64 characters are enough: nobody can make a second file for them.
- **Out of it** goes nothing by hand. The script puts the certificate into a folder that k3s serves without a login (`/static/`, next to
  `/cacerts`). Only Cloudflare Access and the cluster itself reach that port, and a certificate is useless without its key.
- **The fingerprint** proves that the CA which `collect` gets is the one on the disk.
- The script signs only this request, only for the login that is written in it, and only on the node that is written in it. It writes two
  files: the certificate, and the binding of the admin group for k3s. The key of the CA never leaves the node and is never shown.

A new cluster has a new CA and no binding. Then move the old files in `~/.config/vilna-kube` away and repeat all steps.

### Take the emergency access away

Kubernetes cannot revoke a client certificate. What each step does, and what it does not:

1. **Remove the person from the GitHub team `infra-admins` and revoke their Access session.** That closes the way in for new
   connections. A connection that is open already may go on.
2. **The certificate stays valid until its last day** for anybody who reaches port 6443 in another way, for example from a node.
3. **For all admins together:** delete `vilna-infra-admins.yaml` from `/var/lib/rancher/k3s/server/manifests/` on its node, and then the
   ClusterRoleBinding of that name, in this order. Every certificate of the group then has no rights.
4. **An admin may have left more:** tokens of service accounts, other bindings, other certificates, a changed file on a node. If you do not
   trust the person, the steps above are not enough. Then review all of these, or rebuild the cluster with a new CA, and
   replace the secrets that the cluster holds.

**Agents on the same computer run as you.** They could read your admin files or use your open tunnel. So close the tunnel after use, do
not let agents run `kubectl` or read `~/.config` without asking, and add this to `~/.claude/settings.json`. It closes the Read tool of
Claude Code, not a shell command that you allow:

```json
{"permissions": {"deny": ["Read(~/.config/vilna-kube/**)"]}}
```
