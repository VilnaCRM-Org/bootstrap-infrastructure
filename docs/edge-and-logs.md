# Edge protection and logs, prepared and off

Issues 470, 689, 690, 692, 694, 697 and 698 (S9.3, S36.7, S36.8, S36.10, S36.12, S36.15 and
S36.16). Everything on this page is off. No committed stack file sets the keys below, no
cluster has the log chart, and no values file of the edge turns on an access log. The state of
each story and the open decisions are in
[the status table](../specs/issue-307-k8s-native-platform/edge-logs-status.md).

| Part | Switch | Runs at | Way back |
| --- | --- | --- | --- |
| Country block, probe block, rate limit | `contabo-clusters:edgeProtection` | Cloudflare | the same key with `false` |
| Cache rules of the frontends | `contabo-clusters:edgeCdn` | Cloudflare | `enabled: false` |
| Audit log of the API server | `contabo-clusters:apiAudit` | node, at its next reinstall | remove the key, reinstall |
| Access log of the edge | `traefik.accessLog` of the edge add-on | Traefik | remove the values |
| Log store and collector | `charts/platform-logs` | cluster | `enabled: false` |
| Reading the blocked requests from Cloudflare | `blocks.enabled` of that chart | cluster, one pod | `false` |
| Way for the API gateway to the log store | `gateway.enabled` of that chart | network policy | `false`, but see [below](#let-the-api-gateway-in) |
| Copy in the locked bucket | `archive.enabled` of that chart | collector | `false`; written lines stay |

A unit test says for each part that it is off, in `tests/unit/test_platform_logs.py` or
`tests/unit/test_contabo_clusters_edge_switches_program.py`. The pull request that turns a part on
changes that test too.

After the way back of the log chart, delete `/var/lib/vector-logs` on each node: it holds the read
positions and the lines that were still waiting.

The Cloudflare rules have run in the Pulumi mocks and in the pre-apply guard only. The facts
about the Free plan come from the documentation of Cloudflare, not from a call with our zone.

## Turn on the Cloudflare rules

Do it in `Pulumi.rehearsal.yaml` first, then in `Pulumi.main.yaml`, each through a reviewed
pull request with its plan and apply. The admin tokens already have the rights for both keys
(Zone WAF Write and Cache Settings Write, [Tokens](cloudflare-access.md#tokens)).

```yaml
contabo-clusters:edgeProtection:
  countryBlock: true
  probeBlock: false
  rateLimit: false
```

1. Turn on one rule at a time, and wait a day in between. All three keys must be there. The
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
| `app` | the line of the program, its trace id and level | see below |

- The trace id of an edge line is the ray id of Cloudflare (`CF-Ray`), which a visitor sees on
  an error page of Cloudflare. A backend has to log it, or its own `trace_id`, to be found by it.
- The collector cuts known forms of passwords, tokens, keys, mail addresses and logins out of
  `app` lines, and shortens addresses to `203.0.x.x` or `2001:db8:x`. No pattern knows every
  secret, so a program must not log one. `app` lines never go to the archive.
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

Today the gateway writes no such line: it sends its decisions [to the store
itself](#let-the-api-gateway-in).

S16.15 and S14.18 write these lines. The collector takes a JSON line with the field `audit_event`
on the top level, from the namespaces `api-gateway` (kind `gateway`) and `user-service` (kind
`auth`), each also with `-test`. It keeps only these fields and drops a value in another form:

| Field | Form |
| --- | --- |
| `audit_event` | lower case, digits, `_` and `.`, for example `sign_in`; another form becomes `invalid` |
| `outcome`, `reason` | lower case and `_`, for example `failed`, `wrong_password` |
| `operation` | letters and `_`, the name of the operation, never a path |
| `user_id` | UUID. No mail address and no login name |
| `trace_id` | 32 hexadecimal digits, or the ray id |
| `source_address` | one full address without a port; the line keeps only `203.0.0.0/16` or `2001:db8::/32` as `source_net` |

The writers must keep three rules, because the container runtime cuts a line at 16 KiB and the
collector judges each piece alone:

- In these namespaces a program prints only JSON with escaped texts. A program that prints a text
  of a client raw lets that client write an audit line of its own.
- A value that a client chooses is shortened to 200 characters before it is logged.
- An audit line stays below 8 KiB. A line above 16 KiB does **not** reach the archive.

## Memory and disk

Measured on one machine with the images and the configuration of this repository.

| Part | Idle or light load | Burst of 90000 lines | Request | Limit |
| --- | --- | --- | --- | --- |
| Vector, on every node | 60 MiB, about 100 with audit lines of megabytes | 171 MiB | 64 MiB | 256 MiB |
| Reader of the blocks, one pod | 56 MiB | 64 MiB with 2000 events in each answer | 64 MiB | 128 MiB |
| VictoriaLogs, one pod | 10 to 28 MiB | 156 MiB | 96 MiB | 256 MiB |
| Audit log in the API server | no difference seen (420 to 465 MiB with and without) | not measured | none | none |
| Access log in Traefik | no difference seen (18 to 20 MiB) | not measured | none | none |
| Rules at Cloudflare | none | none | none | none |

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

The chart is in `charts/platform-logs`, because Argo CD deploys every directory below
`platform/addons`. A test runs steps 1 to 3 and the project of step 4 on a copy of the tree.
Step 4 needs a code change first, and steps 5 and 6 have not been tried in this repository's
add-ons.

1. Move the chart to `platform/addons/logs`. The Makefile and
   `tests/unit/test_platform_logs.py` name the old path.
2. Add the pin of `tests/fixtures/platform/logs/pin.yaml` to `platform/versions.yaml`, with the
   digest that `make test-platform-versions` prints. Newer images must be 14 days old.
3. Move `tests/fixtures/platform/logs/addon-logs.yaml` to `platform/projects` and add it to
   `kustomization.yaml` there.
4. Add the namespace `logs` to the add-on `namespaces` and to `platform/projects/addon-namespaces.yaml`.
   Its Pod Security level must be `privileged`, because the collector reads directories of the
   node. The template of the add-on knows `podSecurity: privileged`, but PT014 refuses it in our
   own values, so this step needs a reviewed exception for `logs` in PT014.
   Turn the namespace on in every environment where observability is on, in a pull request of its
   own, and wait until it exists there.
5. Observability, only after that ([a namespace must exist before it is named](observability.md)):
   add `{namespace: logs, ports: [9428, 9598]}` to `targets` and `logs` to `watch` and to
   `watchNamespaces` of the operator. Then follow the rules PT008 and PT015 for the project of
   observability and `platform/rbac/observability.yaml`.
6. Turn the chart on in test. Check the alerts, then prod.

Search from an admin machine, through Cloudflare Access:

```bash
kubectl -n logs port-forward service/victoria-logs 9428
```

```bash
curl http://127.0.0.1:9428/select/logsql/query --data-urlencode 'query=_time:1h trace_id:"<id>"'
```

The network policy admits the collector, and vmagent for the metrics, which could read lines on
the same port. The API gateway has a rule of its own, which is off.

Alerts: a collector or the store does not answer for 10 minutes, lines are dropped, the audit
log of a node grows by more than 40 MB in an hour, lines wait for the bucket and none leaves
for an hour. **Nobody gets a message**, because Alertmanager has no receiver yet; in test the
status page shows them ([Observability](observability.md#who-sees-an-alert)).

When the collector is down, programs go on, and it reads the rest later, also from a rotated
file. Lines are lost when the node has compressed or deleted their file in the meantime, or
when nothing was written to it for 24 hours. The node keeps one rotated container log uncompressed.

## Let the API gateway in

`iam-gateway` sends its audit decisions (refused, sensitive, or allowed by a wildcard) to the
store in the push format of Loki, and `iam-control` reads them for its API. Read in
api-gateway-service at `300322e`; a push and a query of that form worked with the store of this chart.

| Order | Who | What |
| --- | --- | --- |
| 1 | Platform | The log store runs ([above](#turn-on-the-log-store)) |
| 2 | Platform, after [pull request 910](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/910), which brings the tenant `api-gateway` | An egress class `logs`: namespace `logs`, `shared: true`, port 9428, because `observability` leads to another namespace. It goes into `classes` and `sharedNamespaces` of `platform/tenancy/values.yaml`, `CLASSES` and `SHARED_NAMESPACES` of `scripts/platform_tenancy.py`, and the table and the schema of the library chart `vilna-service`, with a release of the library. `logs` also becomes a reserved tenant name (`RESERVED_NAMES`), and the recorded render `tests/fixtures/platform/tenancy/render/pass/api-gateway.yaml` and the class list in `tests/unit/test_platform_tenancy_e2e.py` change with it. The tenant gets the class |
| 3 | Platform | In the values of each environment `gateway.enabled: true` and `gateway.namespace`: `api-gateway-test` in test, `api-gateway` in prod |
| 4 | api-gateway-service | The changes below, and only then its deployment |

What api-gateway-service must change:

1. `accessLog` in `deploy/chart/values-test.yaml` and `values-prod.yaml`, and the texts
   about the store in `docs/service-release.md`, `docs/helm-chart.md`, `docs/alerts.md` and
   `docs/operations.md` ("Loki down"):

   ```yaml
   accessLog:
     store: victorialogs
     pushUrl: http://victoria-logs.logs.svc:9428/insert/loki/api/v1/push
     queryUrl: http://victoria-logs.logs.svc:9428
   ```

   `queryMaxRange` stays: 48 hours in test and 72 in prod are what the store keeps. The store
   deletes earlier when its disk limit is reached.
2. `logs` instead of `observability` in both lists of egress classes, with the library version
   that knows the class: `egress.classes` in `deploy/chart/values.yaml` for `iam-gateway`, and the
   fixed list in `api-gateway.controlValues` of `deploy/chart/templates/_helpers.tpl` for
   `iam-control`. Without the second one `iam-control` never becomes ready.
3. **Before `clientAddress.header` is set**: the decision holds `client_address`, the full address
   of the visitor, and this way does not pass the collector, so nothing shortens it. The gateway
   must keep only the network, for example `203.0.0.0` or `2001:db8::`, which its reader still
   accepts as an address. Or it sends the header `VL-Ignore-Fields: client_address`, with which
   the store drops the field (tried). The setting of the push address allows no query string, so
   both need a change of its code. The same field in its lines on stdout is shortened by the
   collector.
4. The pods keep the label `app.kubernetes.io/name` with `iam-gateway` and `iam-control`. The rule
   admits only these two.

What to know before it is on:

- **Both programs can then read and write every line of the store**, also those of other programs
  and the audit lines of the cluster. The store has no login, and a network policy cannot tell a
  push from a query. The archive is not written from the store, so they cannot change it. The
  admin addresses of the store are closed with a key that nobody knows.
- **Both can also remove old lines and stop the store, only by writing a lot** (both seen in a
  container). Above the disk limit the store deletes its oldest day, and lines dated tomorrow count
  too. A fast stream of large pushes took it over its 256 MiB of memory within seconds, again and
  again. No alert names either case, and `LogStoreDown` can miss a store that keeps restarting.
- **A decision skips every rule of the collector**, not only the one for addresses. It holds the
  ids of the user and of the request, the host, and the first characters of a digest of the
  credential, but no token and no path.
- **The gateway depends on the store.** It is one pod. While it is away for more than 5 seconds,
  the gateway refuses the operations that need an audit record, and `iam-control` is not ready.
  Turn the gateway off before the log store or this rule.
- **These decisions do not reach the archive.** The gateway plans 400 days for them, and 365 for
  the decisions on its stdout, which arrive as `app` lines and are not archived either. S16.15
  must decide the way: an export from the store, as api-gateway-service plans it, or a second
  line on stdout by the [contract above](#audit-lines-of-the-gateway-and-of-user-service). With
  the export, what these two programs write or change in the store would reach the archive.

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
and of the log chart. `make test-policy` covers the Cloudflare rules in the guard.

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
