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
| Copy in the locked bucket | `archive.enabled` of that chart | collector | `false`; written lines stay |

After the way back of the log chart, delete `/var/lib/vector-logs` on each node: it holds the read
positions and the lines that were still waiting.

The Cloudflare rules have run in the Pulumi mocks and in the pre-apply guard only. The facts
about the Free plan come from the documentation of Cloudflare, not from a call with our zone.

## Turn on the Cloudflare rules

Do it in `Pulumi.rehearsal.yaml` first, then in `Pulumi.main.yaml`, each through a reviewed
pull request with its plan and apply. The admin tokens already have the permissions.

```yaml
contabo-clusters:edgeProtection:
  countryBlock: true
  probeBlock: false
  rateLimit: false
```

1. Turn on one rule at a time, and wait a day in between. All three keys must be there.
2. The Free plan has no log action for a rule, so there is no dry run. Check after each step:
   the website and a sign-in in a browser, a webhook of another company if there is one, and
   **Security > Events** in the Cloudflare dashboard for blocked requests that should pass.
3. Probe block: `curl -s -o /dev/null -w '%{http_code}\n' 'https://vilnacrmtest.com/?q=<script'`
   must print `403`, and the same address without the query `200`.
4. Rate limit: send more than 333 requests in 10 seconds from one address to the test zone.
   Cloudflare answers `429`, and 10 seconds later the address can go on. This command must
   print some `429`:

   ```bash
   seq 600 | xargs -P 50 -I{} curl -s -o /dev/null -w '%{http_code}\n' https://vilnacrmtest.com/ | sort | uniq -c
   ```

   An office or a mobile network with one address for many people counts as one client.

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
| Blocked requests at Cloudflare | sampled, at most 31 days, only in the dashboard |

A blocked request never reaches the cluster, so it has no line there. Cloudflare shows the
rule, the country and the full client address of it under **Security > Events**. Sending these
events to the bucket (Logpush) costs money and is not used.

## Memory and disk

Measured on one machine with the images and the configuration of this repository.

| Part | Idle or light load | Burst of 90000 lines | Request | Limit |
| --- | --- | --- | --- | --- |
| Vector, on every node | 60 MiB, about 100 with audit lines of megabytes | 171 MiB | 64 MiB | 256 MiB |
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

The policy is `scripts/k3s_audit_policy.yaml`. The story asks for request level on reads of a
Secret. The policy uses metadata level there, because request level would write the passwords
of every changed Secret into a locked bucket.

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
   node. The template of the add-on writes `restricted` for all namespaces today, so this step
   needs a reviewed exception for `logs` in the template and in PT014.
5. Observability: add `{namespace: logs, ports: [9428, 9598]}` to `targets` and `logs` to
   `watch` and to `watchNamespaces` of the operator. Then follow the rules PT008 and PT015 for
   the project of observability and `platform/rbac/observability.yaml`.
6. Turn the namespace on, then the chart, in test. Check the alerts, then prod.

Search from an admin machine, through Cloudflare Access:

```bash
kubectl -n logs port-forward service/victoria-logs 9428
```

```bash
curl http://127.0.0.1:9428/select/logsql/query --data-urlencode 'query=_time:1h trace_id:"<id>"'
```

The store also understands the push format of Loki at `/insert/loki/api/v1/push`. The network
policy admits only the collector, so a program that wants to push needs a reviewed rule.

Alerts: a collector or the store does not answer for 10 minutes, lines are dropped, the audit
log of a node grows by more than 40 MB in an hour, lines wait for the bucket and none leaves
for an hour. **Nobody gets a message**, because Alertmanager has no receiver yet; in test the
status page shows them ([Observability](observability.md#who-sees-an-alert)).

When the collector is down, programs go on, and it reads the rest later, also from a rotated
file. Lines are lost when the node has compressed or deleted their file in the meantime. The
node keeps one rotated container log uncompressed.

## Turn on the archive

Only prod has the bucket ([R2 buckets](r2-buckets.md)).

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
