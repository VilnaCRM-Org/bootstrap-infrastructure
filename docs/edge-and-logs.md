# Edge protection and logs

Issues 470, 689, 690, 692, 694, 697 and 698 (S9.3, S36.7, S36.8, S36.10, S36.12, S36.15 and
S36.16). **Only the country block is on in the stack files**; it was
[applied](#apply-the-country-block) to test and prod on 2026-12-27. The add-on `logs` is on in the values of test and,
with the proxy, of prod. No values file of the edge turns on an access log, and the rest of this page is off too. The state of each story and the open decisions are in
[the status table](../specs/issue-307-k8s-native-platform/edge-logs-status.md).

| Part | Switch | Runs at | Way back |
| --- | --- | --- | --- |
| Country block, probe block, rate limit | `contabo-clusters:edgeProtection` | Cloudflare | the same key with `false`; leave `rateLimit` [out until it is wanted](#turn-on-the-cloudflare-rules) |
| Cache rules of the frontends | `contabo-clusters:edgeCdn` | Cloudflare | `enabled: false` |
| Audit log of the API server | `contabo-clusters:apiAudit` | node, at its next reinstall | remove the key, reinstall |
| Access log of the edge | `traefik.accessLog` of the edge add-on | Traefik | remove the values |
| Log store and collector | `platform/addons/logs` | cluster | [Remove the log store](#remove-the-log-store), after [the gateway](#let-the-api-gateway-read) |
| Reading the blocked requests from Cloudflare | `blocks.enabled` of that chart | cluster, one pod | `false` |
| Way for `iam-control` of the API gateway to the log store, test only | `gateway.enabled` of that chart | network policy | `false`, see [below](#let-the-api-gateway-read) |
| The same way in prod, through a proxy with a login | `proxy.enabled` of that chart | cluster, one pod | `false` |
| Copy in the locked bucket | `archive.enabled` of that chart | collector | `false`; written lines stay |

A unit test says for each part whether it is on or off, in `tests/unit/test_platform_logs.py` or
`tests/unit/test_contabo_clusters_edge_switches_program.py`. The pull request that turns a part on
changes that test too.

### Remove the log store

Turn off the gateway and its reading first. Then:

1. Merge `enabled: false`. **This alone stops nothing:** the chart then renders no object, and Argo CD does not empty an
   Application by itself ([why](platform-tree.md#turn-it-off)).
2. Start a sync with prune by hand. It removes the collector and the way of the gateway:

   ```bash
   kubectl --context <cluster-context> -n argocd patch application logs --type merge -p '{"operation":{"initiatedBy":{"username":"owner"},"sync":{"prune":true,"syncOptions":["ServerSideApply=true"]}}}'
   ```

3. Check that only the StatefulSet `victoria-logs` and the policies `default-deny` and `victoria-logs` are left. They stay,
   because the store has no login:

   ```bash
   kubectl --context <cluster-context> -n logs get daemonset,deployment,statefulset,networkpolicy
   ```

4. To delete the store with its lines too, [approve it](admission-policies.md#deleting-what-holds-data), and delete the
   policies last:

   ```bash
   kubectl --context <cluster-context> -n logs annotate statefulset victoria-logs vilna.io/delete-approved=true
   ```

   ```bash
   kubectl --context <cluster-context> -n logs delete statefulset victoria-logs --cascade=foreground --wait
   ```

   Only when that has worked:

   ```bash
   kubectl --context <cluster-context> -n logs delete pvc data-victoria-logs-0
   ```

   ```bash
   kubectl --context <cluster-context> -n logs delete networkpolicy default-deny victoria-logs
   ```

After the way back of the log chart, delete `/var/lib/vector-logs` on each node: it holds the read
positions and the lines that were still waiting.

Until the first apply the Cloudflare rules have run in the Pulumi mocks and in the pre-apply guard only. The facts
about the Free plan come from the documentation of Cloudflare, not from a call with our zone.

## Apply the country block

The owner decided on 2026-12-27 to block visitors from Russia at Cloudflare. They get a 403 of
Cloudflare on every host of both zones, before any login. This also stops search robots from
there, for example Yandex, and an admin who works from there has no `kubectl` and no cluster view.
A webhook from a Russian address is refused too. The tunnels connect outwards and are not affected.
A VPN goes around the block. Cloudflare tells the country from the address.

**Do all steps between two runs of the nightly drift check (`Contabo Drift`).** It is planned for
01:43 UTC, but GitHub starts it late, in December 2026 at about 08:00 UTC. So wait until the run of
the day is finished, then do test, prod and the merge on that day. The rules are protected, so until
the merge the check fails, and an open drift issue of test refuses the apply of prod.
Run no `up` of another pull request in between: its code does not know the rules, so the apply is refused.

1. The owner looks at **Security > Security rules** of both zones in the dashboard. There must be no
   custom rule made by hand, else the create fails. It can also fail on an
   empty ruleset that an old, deleted rule left behind. Then stop and ask; do not work around it.
   The rate limiting rule "Leaked credential check" of `vilnacrm.com` is not ours and stays as it is.
2. `/pulumi test preview` shows exactly one create, `edge-protection-custom`. The many other lines are
   unchanged resources and must all say `same`. It has the rule "Blocked countries", enabled, and
   "Scanners and probes", disabled. The comment does not show the states. With the create, its line
   `edge-tls: ok` says that they are exactly these.
3. `/pulumi test up`; the owner approves it in `contabo-test`. Then the checks below.
4. `/pulumi prod preview` shows the same create. `/pulumi prod up`; the owner approves it in
   `contabo-prod`. Then the checks below.
5. The owner merges.

Checks, for each zone:

- The website and the CRM open in a browser, and the cluster view and `kubectl` work through
  Cloudflare Access.
- `Contabo Site Probe` is as good as before.
- **Security > Events** shows no blocked request from another country for this rule. No line at all is
  fine too: do not wait for one before prod or the merge.

After the merge, look at **Security > Events** again in the next days. We have no address in Russia, so
the first blocked request from there is the proof that the rule works. Until then it is not proven.

The way back is `countryBlock: false` with a preview and an apply, in the same order.

If it stops halfway:

- An apply fails: look at the rules of the zone, fix the cause, and start again with a new preview. If
  the preview shows no create, the rule is already there and in the state. If the rule is in the zone but
  the preview still shows the create, Pulumi does not know it: stop and ask, do not apply again. If it
  does harm meanwhile, the owner turns it off in the dashboard.
- Test is good, but prod cannot go on: merge on the same day anyway. `main` then knows the rule of test,
  so the drift check of test can be clean. Prod is `pending` until its apply, and that refuses no apply.
  To turn on the block in prod later, use a pull request that has this `main` in it. Its
  `Pulumi.main.yaml` has `countryBlock: true`, and its preview shows the create of
  `edge-protection-custom`. An older pull request does not turn it on.
- The block does harm: `countryBlock: false` in both stack files of the same pull request (after the
  merge: of a new one), apply it where the rule is, and merge. Do not delete the rule.
  Then every open pull request needs the new `main` before its own apply: an older one still has `true`
  and would turn the block on again.

## Bot Fight Mode of prod

The owner decided on 2026-12-27 to turn it off for `vilnacrm.com`. It is **not in this code**, and
the owner does it by hand. Pulumi has a resource for it (`cloudflare.BotManagement`), but its API needs the
right **Bot Management Write**, which no token here has, and the same resource holds the other bot
settings of the zone. That is too much for one switch that is set once.

1. In the dashboard open the zone `vilnacrm.com`, then **Security > Settings**, filter by **Bot
   traffic**, and turn **Bot Fight Mode** off. In an older dashboard it is under **Security > Bots**.
   Change nothing else there, and do not touch `vilnacrmtest.com`.
2. Check: run `Contabo Site Probe`. The hosts of prod should no longer answer 403. If one
   does, **Security > Events** names the reason: nobody has proven that this mode was it. In the source of
   `https://vilnacrm.com` there is no `/cdn-cgi/challenge-platform/`; other bot settings can also add
   it, so it alone proves nothing.

The free managed rules (S36.9) stay on. What is lost is the challenge for simple bots. No drift
check sees this setting, so a change by hand goes unnoticed.

## Turn on the Cloudflare rules

Do it in `Pulumi.rehearsal.yaml` first, then in `Pulumi.main.yaml`, each through a reviewed
pull request with its plan and apply. The admin tokens already have the rights for both keys
(Zone WAF Write and Cache Settings Write, [Tokens](cloudflare-access.md#tokens)).

```yaml
contabo-clusters:edgeProtection:
  countryBlock: true
  probeBlock: true
```

Recommended next: first `probeBlock`, a few days after the country block. It blocks only scanner
paths that no own host has, and plain injection texts in the address. Then `rateLimit`, when the
load suites are known to stay below it. The owner has not decided either yet.

**Leave the key `rateLimit` out until the rate limit is wanted.** Without it the program does not declare
that ruleset; with `false` it creates one with a disabled rule. A zone takes one ruleset per phase, and on
2026-12-27 `vilnacrm.com` already had one there, not from this code: "Leaked credential check", which blocks. The Free
plan has one rate limiting rule. So in prod the owner first has to choose between that rule and ours.
Once the key is in a stack and applied, keep it: the ruleset is protected.

1. Turn on one rule at a time, and wait a day in between. `countryBlock` and `probeBlock` must be there. The
   rules count for every host of the zone: also for the cluster view, the uptime page and the
   access of the admins to the cluster.
2. The Free plan has no log action for a rule, so there is no dry run. Check after each step:
   the website and the CRM in a browser, a sign-in once the API is served, the cluster view and
   `kubectl` through Cloudflare Access, a webhook of another company if there is one, and
   **Security > Events** in the Cloudflare dashboard for blocked requests that should pass.
3. Probe block: `curl -s -o /dev/null -w '%{http_code}\n' 'https://vilnacrmtest.com/?q=<script'`
   must print `403`, and the same address without the query `200`.
4. Rate limit: send more than 333 requests in 10 seconds from one address to the test zone.
   Cloudflare answers `429`, and 10 seconds later the address can go on. This command must
   print some `429`:

   ```bash
   seq 600 | xargs -P 50 -I{} curl -s -o /dev/null -w '%{http_code}\n' https://vilnacrmtest.com/ | sort | uniq -c
   ```

   An office or a mobile network with one address for many people counts as one client. **So does a test:** the
   rule can exempt no token, so the load suite of `deployed-verify.yml` and the QA agents must stay below 333
   requests in 10 seconds from one address.

```yaml
contabo-clusters:edgeCdn:
  mode: cloudflare
  enabled: true
```

The rule keeps the hashed files `/_next/static/` of the website and `/static/` of the CRM for as
long as their own `Cache-Control` says. The hosts `api`, `shadow-api` and `flags` are never
cached. Check: the second request for a hashed file shows `cf-cache-status: HIT`, and one to
`api` shows `BYPASS` or `DYNAMIC`.

When the origin is down, a page is not cached, so a visitor sees the error page of Cloudflare
(502 or 530) with the ray id. Whether a hashed file still comes from the cache depends on its
headers and is not measured. The drill, in the test zone only and with the owner:

1. Load `https://vilnacrmtest.com` and note the address of one hashed file that shows `HIT`.
2. Stop the tunnel connector of test through Git for a few minutes.
3. Write down the answer and `cf-cache-status` of the page and of the file every 10 seconds.
4. Revert the change and check that the page is back.

The rulesets are protected. To go back, set the booleans to `false` and apply; do not remove
the key.

## What the logs hold

| Kind | Holds | Never holds |
| --- | --- | --- |
| `edge` | time, host, method, status, size, duration, route, ray id, country | path, query string, client address, body, any other header |
| `audit` | time, user, verb, object, status, program name; the change itself for RBAC, network policies, admission rules, Argo CD projects and namespaces | content of a Secret, ConfigMap or token, command line of `kubectl exec`, addresses |
| `block` | time, host, method, status, country, ray id, action, rule id, ruleset id, source of the rule | path, query string, client address, body, user agent |
| `gateway`, `auth` | the fields of the [contract below](#audit-lines-of-the-gateway-and-of-user-service) | everything else |
| `app` | the masked line of the program, its trace id and level. **Not approved for reading**, see below | see below |
| `safe` | for the applications only, a second record of each line: time, namespace, pod, container, stream, level, HTTP status, duration, module, file and line in the source; for user-service and api-gateway a constant text from a reviewed list, for user-service also its trace id | any other text of the program, not even masked |

- The trace id of an edge line is the ray id of Cloudflare (`CF-Ray`), which a visitor sees on
  an error page of Cloudflare. A backend has to log it, or its own `trace_id`, to be found by it.
- The collector masks `app` lines of every namespace before they are stored: passwords, tokens, keys, `Authorization` and
  `Cookie` headers, logins in addresses, mail addresses, phone numbers with a plus, fields with the name of a person,
  a passport or a bank card, session ids, digests of credentials and every SHA-256. Client addresses become `203.0.x.x` or `2001:db8:x`. No pattern knows every
  secret, so a program must not log one. `app` lines never go to the archive.
- **Nobody may read the masked text.** These pass the rules, and a review showed each: a name with a space (`API key: x`), a value that is a plain word
  behind a name without a sign (`password is x`), the arguments of a stack trace, a value without any name (a row of a database, a card number, a value on the next line),
  a name in another alphabet, and every encoding (base64, hex, a list of bytes). Readers get the [`safe` record](kube-access.md#logs) only.
- One line cannot hold the collector. These limits apply only to a line that holds one of the names, a backslash or the start of a private key; every other line skips that part of the rules.
  A line with 1000 commas or more becomes `[withheld: too many values]`. An object goes as a whole when more than 16 of its keys must be hidden, or when it has more than
  64 keys and one of them must be hidden. A list has no limit of its own: everything behind a name in it is hidden, in one pass. `tests/docker/logs/worst_lines.py` measures the worst shapes of 16 KB.
- What an incident needs stays: the text of an error, trace ids, UUIDs, pod names, `10.x` and `127.x` addresses, which are only pods, Services,
  nodes and the program itself, and the first 12 digits of an image digest.
- `make test-platform-logs` sends a made-up record of each kind through the configuration that is deployed, and fails when one comes out.
  `tests/unit/test_log_masking.py` fails when a kind loses its record or when something goes around the rules.
- The container runtime cuts a line above 16 KiB into pieces. Such a line is not judged by halves and not joined: `[withheld: too long]` with the pod
  and the time stands in its place (`make test-platform-logs-split`). A program that needs a long error text in the store shortens it to less than 16 KiB.
- `[withheld: no start]` stands for the first line that is read of `stdout` and of `stderr` in every file: in a new container, after a restart of the collector, and
  after the runtime started a new file (every 10 MiB). It could be the end of a line that nobody saw. So a program or a Job must not put its only message
  into its first line. The same holds for the lines of the archive: the first event after a restart of the collector is lost there.
- A secret is found by its name first, and the rules hide too much rather than too little. In JSON the whole value of such a key becomes `[secret]`, at every level
  and also in JSON inside a text. In a text everything behind the name goes, up to the end of the line, as soon as a sign such as `=`, `:`, `(` or a quote, or a
  flag with a value, follows it. So put the useful text **before** a name such as `token` or `session`, or into a field of its own.
- Four forms with such a name stay, because an incident needs them and they hold no value: a place in the source (`token.rs:42`), a frame of a stack trace
  without arguments, the namespaces before a PHP class, and the name of a Secret in a message of Kubernetes. A sentence without a sign (`the token is expired`)
  stays too. The message behind `InvalidTokenException:` goes, and the class stays.
- The fields of a line that went through these rules are in the order of the alphabet.
- 6000 random lines with secrets in changing signs, quotes and up to three levels of escapes go through the rules, and none may bring its secret out. The seed is
  fixed, so a failure can be repeated. `tests/docker/logs/masking_compare.py` also runs the rules that were live before on the same lines: what they hid must stay hidden.
- `mask` is the version of the rules for both records. After a new rule raise it in `files/collect.yaml` and `files/reader.yaml`, and add its digest to `RULES` in
  `tests/unit/test_log_masking.py`, which fails otherwise. Lines from before stay in the store until they expire, but no [reader](kube-access.md#logs) sees them.
- Two copies on the node itself are not filtered: the files of the containers under
  `/var/log/pods`, as today, and the audit file. The audit file holds the address of the API
  client and the command line of `kubectl exec`. Only root of the node can read it.

| Where | How long |
| --- | --- |
| Log store, test | 2 days, or 1500 MiB |
| Log store, prod | 3 days, or 8 GiB |
| Audit files on the node | 3 days, or 250 MB |
| Locked bucket `log-archive`, prod only | at least 400 days. A token that reads and writes objects cannot delete a line earlier; a holder of the account-wide R2 admin token can remove the lock ([R1](r2-buckets.md#accepted-risks)). No rule deletes a line later |
| Container files on the node, unfiltered as today | until the node has rotated the file away or the pod is deleted |
| Waiting lines in `/var/lib/vector-logs` | until they are sent; at most 256 MiB for the store and 512 MiB for the archive |
| Blocked requests at Cloudflare | sampled; its documentation names up to 31 days, check it in the dashboard |

A blocked request never reaches the cluster. Cloudflare shows the rule, the country and the full
client address of it under **Security > Events**. With `blocks.enabled` one pod reads the same
events every 5 minutes, without the address, so that they have a line in the store and in the
archive. Logpush, the push of Cloudflare to a bucket, costs money and is not used.

### Audit lines of the gateway and of user-service

The gateway prints two lines for a decision. The one with `audit_event` becomes a `gateway` line, which also goes to the
archive. The full record, which `iam-control` shows, stays an `app` line and never goes there.

S16.15 and S14.18 write these lines. The collector takes a JSON line with the field `audit_event`
on the top level, from the namespaces `api-gateway` (kind `gateway`) and `user-service` (kind
`auth`), each also with `-test`. It keeps only these fields and drops a value in another form:

| Field | Form |
| --- | --- |
| `audit_event` | lower case, digits, `_` and `.`, for example `sign_in`; another form becomes `invalid` |
| `outcome`, `reason` | lower case and `_`, for example `failed`, `wrong_password` |
| `operation` | letters and `_`, the name of the operation, never a path |
| `decision_id`, `route_id` | UUID |
| `status`, `count` | three digits from 100 to 599; at most six digits |
| `user_id` | UUID. No mail address and no login name |
| `trace_id` | 32 hexadecimal digits, or the ray id |
| `source_address` | one full address without a port; the line keeps only `203.0.0.0/16` or `2001:db8::/32` as `source_net` |

The writers must keep three rules. The container runtime cuts a line at 16 KiB, and of such a line
only a marker with the pod and the time is stored:

- In these namespaces a program prints only JSON with escaped texts. A program that prints a text
  of a client raw lets that client write an audit line of its own.
- A value that a client chooses is shortened to 200 characters before it is logged.
- An audit line stays below 8 KiB. A line above 16 KiB does **not** reach the archive, nor does the first line of a file.

## Memory and disk

Measured on one machine with the images and the configuration of this repository.

| Part | Idle or light load | Burst of 90000 lines | Request | Limit |
| --- | --- | --- | --- | --- |
| Vector, on every node | 60 MiB, about 100 with audit lines of megabytes | 171 MiB | 64 MiB | 256 MiB |
| Reader of the blocks, one pod | 56 MiB | 64 MiB with 2000 events in each answer | 64 MiB | 128 MiB |
| VictoriaLogs, one pod | 10 to 28 MiB | 156 MiB | 96 MiB | 256 MiB |
| Proxy of prod (`vmauth`), one pod | 5 MiB | not measured | 16 MiB | 64 MiB |
| Reader (`vmauth`), one pod, off | not measured | not measured | 16 MiB | 64 MiB |
| Audit log in the API server | no difference seen (420 to 465 MiB with and without) | not measured | none | none |
| Access log in Traefik | no difference seen (18 to 20 MiB) | not measured | none | none |
| Rules at Cloudflare | none | none | none | none |

**The first start is the hardest moment**, because each collector sends the whole backlog of its node at once. In test the store
was killed four times on 2026-12-28 when it came up. The same start with made-up logs shows the cause: a thread, with buffers of
its own, for each CPU of the node. Both programs now have two threads, and the store has a memory target.
Peak memory with a limit of 256 MiB and 600 MiB of old logs on each node:

| Start | Before | Now |
| --- | --- | --- |
| Store, three nodes at once | killed again and again | 181 MiB; 184 with lines of 12 KiB |
| Vector | 254 MiB, killed twice in 30 seconds on 8 threads | 136 MiB; 159 with lines of 12 KiB |
| Lines that arrived, one node | 1.2 of 3.4 million after 90 seconds; a killed store loses what it has only in memory | all 3422906 |

These are single measurements, not upper bounds. `make test-platform-logs-start` repeats a smaller start in about 30 seconds;
there the store held 162 to 169 MiB in nine runs, and the test fails above 218. Run it after a change of the images, the limits or
the threads. On a node with a backlog the last lines arrive after a minute or two. A collector that fills its queue
faster than the store takes it still drops new lines, and the alert for dropped lines tells it.

On the disk of a node: at most 256 MiB of waiting lines for the store, 512 MiB for the archive
and 250 MB of audit files. The node that runs the store has its volume in addition.

## Turn on the access log of the edge

Copy the block `traefik.accessLog` of `platform/addons/edge/tests/values/access-log.yaml` to
`values-test.yaml` of the edge, and update the digest of the edge in `platform/versions.yaml`
(`make test-platform-versions` prints it). The render fails when a field that is not in the
reviewed list is added. Traefik restarts once ([Edge](edge.md#restart-traefik)). The lines are
in the container log, with or without the log store.

## Turn on the audit log

1. Set `contabo-clusters:apiAudit: true` in the stack file. It changes the user data of the
   next reinstall only; a running node has no change.
2. Reinstall one server at a time ([k3s node bootstrap](k3s-node-bootstrap.md)).
3. On the node, `/var/log/kubernetes/audit/audit.log` must exist and grow after
   `kubectl get secrets -A`.

The policy is `scripts/k3s_audit_policy.yaml`. It has less than the story asks for, on purpose:

- Secrets and tokens have metadata level, because request level would write passwords into a
  locked bucket.
- The content of a change is logged for RBAC, network policies, admission rules, Argo CD projects
  and namespaces. Any other change, for example of a Deployment, has who, what and when.
- Ordinary reads by nodes and service accounts, leases, events and token reviews have no line.

## Turn on the log store

The add-on is `platform/addons/logs`, and Argo CD deploys it with its pin in `platform/versions.yaml`. Do these steps in this
order, each in a pull request of its own, first for test. Test took steps 1 and 2 in one merge; if the add-on is then
faster than its namespace, a [manual sync](platform-tree.md#if-the-first-sync-fails) helps. Prod takes two merges (step 4). Argo CD tries a failed sync five times in 155 seconds and then
waits for the next commit, so a later step must find the earlier one in the cluster. The exact lines are in
[the hand-over](../specs/issue-356-api-gateway-launch/logs-handover.md).

1. The namespace `logs`, in the add-on `namespaces` and in `platform/projects/addon-namespaces.yaml`. Its Pod Security level
   must be `privileged`, because the collector reads directories of the node; `baseline` refuses that too. PT014 has
   a reviewed exception for this one name. Wait until the namespace exists.
2. The add-on: its pin, its share of the memory and its entry in `platform/addon-exemptions.yaml`, because the collector runs as
   root to read the log files. A newer image must be 14 days old. Check that both pods are ready and that a search finds lines.
3. Observability ([a namespace must exist before it is named](observability.md)): `{namespace: logs, ports: [9428, 9598]}` in
   `targets`, and `logs` in `watch` and in `watchNamespaces` of the operator, with the project and
   `platform/rbac/observability.yaml` (PT008, PT015). This restarts the operator and probably vmagent, so follow
   [the rule for the canaries](backend-launch.md#switch-on-the-metrics). Check the alerts.
4. The same in prod. Its namespace came first, with the platform parts of the gateway. The rest is one merge, the switch of
   [the gateway in prod](backend-launch.md#the-gateway-in-prod): each part waits until the others are there. The project of Sealed Secrets
   already allows `logs`, so no sync of it can be refused.

Search from an admin machine, through Cloudflare Access:

```bash
kubectl -n logs port-forward service/victoria-logs 9428
```

```bash
curl http://127.0.0.1:9428/select/logsql/query --data-urlencode 'query=_time:1h trace_id:"<id>"'
```

The network policy admits the collector, and vmagent for the metrics, which could read lines on
the same port. `iam-control` of the API gateway has a rule of its own, in test only.

Alerts: a collector or the store does not answer for 10 minutes, lines are dropped, the audit
log of a node grows by more than 40 MB in an hour, lines wait for the bucket and none leaves
for an hour. In test and prod they go to Slack, and in test the status page shows them too
([Observability](observability.md#who-sees-an-alert)).

When the collector is down, programs go on, and it reads the rest later, also from a rotated
file. Lines are lost when the node has compressed or deleted their file in the meantime, or
when nothing was written to it for 24 hours. The node keeps one rotated container log uncompressed.

## Let the API gateway read

The [owner decided](backend-launch.md#owner-decisions) on 2026-12-26: the gateway writes its decisions to its own output and
does not push to the store. Only `iam-control` reads the store: in test directly, in prod through a proxy with a login.
**`gateway.enabled` can never be on in prod**: PT017 refuses it, because the store has no login.

| | Test | Prod |
| --- | --- | --- |
| Switch | `gateway.enabled` | `proxy.enabled` |
| `accessLog.queryUrl` of the gateway | `http://victoria-logs.logs.svc:9428` | `http://victoria-logs-gateway.logs.svc:9428` |
| Login | none | `iam-control` and a password |
| Reads | every line of the store | the lines of the container `iam-gateway` in `api-gateway` |
| Writes | possible | no |

api-gateway-service has the query, the login and the label `app.kubernetes.io/name: iam-control` that both rules ask for
(read there at `d7209eb`). `queryMaxRange` is 48 hours in test and 72 in prod, which is what the store keeps; the store deletes
earlier when its disk limit is reached.

What to know in test:

- **`iam-control` can read and write every line of the store**, also those of other programs and the audit lines of the
  cluster. The store has no login, and a network policy cannot tell a push from a query. The archive is not written from
  the store, so it cannot change it. The admin addresses of the store are closed with a key that nobody knows.
- **It can also remove old lines and stop the store, only by writing a lot** (both seen in a container). Above the disk
  limit the store deletes its oldest day, and lines dated tomorrow count too. A fast stream of large pushes took it over its
  256 MiB of memory within seconds. No alert names either case, and `LogStoreDown` can miss a store that keeps restarting.

- **It could forge records**, also `safe` ones, which a reader or an agent would then believe. No reader exists in test today.

Proposal, not built: turn on the proxy of prod in test too (`proxy.enabled: true`, `gateway.enabled: false`) and point `accessLog.queryUrl` of the gateway to it.
Its two addresses cannot write, so all three points above go. It needs the right of Sealed Secrets to write into `logs` in test, as in prod, and a password from
the owner, so it needs the owner's yes. Do it before a reader opens in test.

In both:

- **`iam-control` depends on the store**, and in prod on the proxy. Each is one pod. While one is away, `iam-control` is not
  ready. Turn the gateway off before the log store or its way there.
- The collector keeps only the fields of the contract in a `gateway` line. A new field needs a review of what it may hold.

### The proxy of prod

`vmauth` takes one login and two addresses: `/select/logsql/query`, to which it adds the filter for the namespace and the
container, and `/health`. Everything else is refused. The store applies the filter to each part of a query, also to a subquery,
and a filter in the request can only narrow it. The network policy admits only `iam-control`, and the store admits the proxy
and not `iam-control`. The login goes through the cluster without TLS, so use the password nowhere else. A heavy
query still costs the store memory, as in test.

The add-on, its proxy and Sealed Secrets in the namespace `logs` came in one merge, and both sealed copies of the password are
in the values. Steps 2 and 3 are for a new password.

1. Sealed Secrets works in the namespace `logs`, which must exist before.
2. The owner makes the password and seals it twice, with the certificate of prod: for the proxy and for the
   gateway. The first line that it prints is `proxy.encryptedPassword`, the second is
   `secrets.iam-control-log-store.encrypted` of `api-gateway-secrets`. Nothing prints the password:

   ```bash
   (set -o pipefail; p=$(openssl rand -hex 32) || exit 1; for t in logs/victoria-logs-gateway-login api-gateway-secrets/iam-control-log-store; do printf %s "$p" | kubeseal --raw --scope strict --namespace "${t%/*}" --name "${t#*/}" --cert sealing-prod.crt --from-file=/dev/stdin; echo; done)
   ```

3. Set `proxy.encryptedPassword` and `proxy.enabled: true` in `values-prod.yaml`. The pod is ready when the Secret exists.
   A request without a login and one with an empty password must both get a 401.
4. The gateway gets `accessLog.queryUrl` of the table and `accessLog.queryLogin` with the user `iam-control` and its Secret.

For a new password do steps 2 and 3. Once both Secrets have the new value, restart the Deployment `victoria-logs-gateway` and
`iam-control`; until that restart the proxy takes the old password. Between the two `iam-control` is not ready.

## Turn on the reading of the blocks

After the log store, and once per environment. The pod has run against a stand-in for the API of
Cloudflare only. Not every field name of the query could be checked in its documentation, so do
step 2 before the rest.

1. The owner creates the token `edge-blocks-reader-test` or `-prod` with the one right
   **Zone > Analytics > Read** on the zone of that environment only.
2. The owner checks the query once, in a shell where `token` holds the value. The answer must have
   `"errors":null`:

   ```bash
   curl -s https://api.cloudflare.com/client/v4/graphql -H "Authorization: Bearer $token" -H 'Content-Type: application/json' --data "{\"query\":\"{viewer{zones(filter:{zoneTag:\\\"<zone id>\\\"}){firewallEventsAdaptive(limit:2000,orderBy:[datetime_DESC],filter:{datetime_geq:\\\"<an hour ago, like 2026-12-26T10:00:00Z>\\\"}){action clientCountryName clientRequestHTTPHost clientRequestHTTPMethodName datetime edgeResponseStatus rayName ruleId rulesetId sampleInterval source}}}}\"}"
   ```

3. Sealed Secrets must work in the namespace `logs` (step 2 of [the archive](#turn-on-the-archive)).
   The owner seals the token with strict scope for the name `edge-blocks-token` and the namespace
   `logs`, with the key `token`.
4. Set `blocks.zoneId` to `zeroTrust.zoneId` of the stack file, `blocks.encryptedToken` to what
   `kubeseal` prints, and `blocks.enabled: true`. After a change of the token restart the
   Deployment once the Secret has the new value, and only then revoke the old token.
5. With `probeBlock: true`, send the probe of [the Cloudflare rules](#turn-on-the-cloudflare-rules).
   Within 10 minutes `kind:block` finds its line, and
   `edge_blocked_requests_total` counts it by host, action and source. The source `ratelimit` is
   the rate limit.

The alert `EdgeBlocksUnread` fires when no good answer came for about an hour, also for an expired
token. Each query covers the last hour, so a shorter outage loses nothing. After a restart of the
pod the lines of the last hour can come twice, and the counter counts them again. Cloudflare
samples the events; the counter uses its factor. In a flood only the newest 2000 events of each
5 minutes arrive. A request that Cloudflare only logged or let go on is left out; a challenge
that it showed counts as blocked, and the label `action` tells them apart.

## Turn on the archive

Only prod has the bucket ([R2 buckets](r2-buckets.md)). Every kind but `app` goes there.

1. The owner creates an R2 token `log-archive-writer` with **Object Read & Write** on the bucket
   `log-archive` only. Cloudflare has no token that can only write. The lock of the bucket keeps
   this token from changing or deleting a line for 400 days; it can read the archive.
2. Sealed Secrets must be on ([Platform tree](platform-tree.md#sealed-secrets)). Let it work in
   the namespace: add `logs` to its `additionalNamespaces`, to `platform/rbac/sealed-secrets.yaml`
   and to the destinations of `platform/projects/addon-sealed-secrets.yaml`, with the entry in
   `ADDON_EXTRA_NAMESPACES` of `scripts/platform_tree.py`. The controller does not start
   while a namespace of that list is missing, so `logs` must exist first in every environment
   where Sealed Secrets is on.
3. The owner seals the token with strict scope for the name `log-archive-r2` and the namespace
   `logs`, with the keys `access-key-id` and `secret-access-key`.
4. In `values-prod.yaml` set `archive.encryptedAccessKeyId` and
   `archive.encryptedSecretAccessKey` to what `kubeseal` prints, `archive.endpoint` to
   `https://<account id>.r2.cloudflarestorage.com` and `archive.enabled: true`. After a change of
   the token restart the DaemonSet once the Secret has the new value, and only then revoke the
   old token.
5. The next day compare the count of one day in the store with the count in the bucket, with the
   files of that day in `logs/`:

```bash
find logs/edge -name '*.gz' -exec zcat {} + | wc -l
```

```bash
curl http://127.0.0.1:9428/select/logsql/query --data-urlencode 'query=_time:<yyyy-mm-dd>Z kind:edge | stats count()'
```

Objects are named `logs/<kind>/<year>/<month>/<day>/<time>-<id>.ndjson.gz`. The day is the day
of the lines in UTC, and the time is when the object was written. A line leaves the node after at most 15 minutes. While the bucket cannot be
reached lines wait on the disk of the node. If the collector is
killed while it sends, that one object can be in the bucket twice, so the count there can be
higher.

Size, an estimate: made-up edge lines took 28 bytes each after compression, so 1 million
requests a day are about 11 GB after 400 days. The free part of R2 is 10 GB for all buckets
together, and more is charged. The alert for audit lines would fire long before their share
matters.

## Search a line from a year ago

Copy the days that you need from the bucket to a directory `logs`, for example with `rclone copy`
and a read-only token for this bucket. For one line `zcat` and `jq` are enough:

```bash
find logs -name '*.gz' -exec zcat {} + | jq -c 'select(.trace_id == "<ray id>")'
```

For a longer search start an empty store on your own machine and load the files:

```bash
docker run --rm --detach --name old-logs --publish 127.0.0.1:9428:9428 \
  quay.io/victoriametrics/victoria-logs:v1.55.0 -retentionPeriod=10y
```

```bash
find logs -name '*.gz' | while read -r file; do
  curl --fail --silent --show-error --data-binary "@$file" \
    -H 'Content-Encoding: gzip' -H 'Content-Type: application/x-ndjson' \
    'http://127.0.0.1:9428/insert/jsonline?_msg_field=message&_time_field=timestamp&_stream_fields=kind'
done
```

```bash
curl http://127.0.0.1:9428/select/logsql/query --data-urlencode 'query=_time:2025-12-20Z trace_id:"<ray id>"'
```

Afterwards run `docker stop old-logs`, which deletes the copy in the store, and delete `logs`.

## Checks

`make test-platform-logs` runs the pipeline in Vector and the alerts in `vmalert-tool`, without a
network. `make test-platform-tenancy` runs it too, with the helm-unittest suites of the edge
and of the add-on `logs`. `make test-platform-logs-start` starts both programs with their
limits on made-up nodes full of old logs, also as part of `make test-platform-tenancy`. `make test-policy` covers the Cloudflare rules in the guard.

## Limits

- Not proven: any rule at Cloudflare, the collector on a real node, a write to R2 (a local S3
  server was used), the audit log on a server that came up through a reinstall.
- The lines of PostgreSQL (S36.43) have only
  [a contract](../specs/issue-307-k8s-native-platform/postgres-logging-contract.md) yet.
- System logs of k3s and of the node (journald) are not collected, although the architecture
  names them. They stay on the node as today.
- A program that the synthetic load admits can send its own `Host` and `CF-Ray` to the edge.
  Such a line looks like one of a visitor; only texts of the right form are kept.
- A change of more than 30000 characters is cut in the audit line. The line itself stays.
- An audit line above 8 MiB is left out without an alert. The API server takes no request above
  3 MiB, so this needs a change full of characters that JSON writes as escapes.
- With `kubectl logs --previous` and the container files a person with access to the cluster can
  still read lines before the collector filters them.
- The rate limit counts per data centre of Cloudflare. A client that reaches two of them has
  the limit twice.
- The program name in an audit line is a free text of the API client.
