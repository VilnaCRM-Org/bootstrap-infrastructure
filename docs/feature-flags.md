# Feature flags

`platform/addons/flags` (issue 331, epic E28) runs the
[GO Feature Flag](https://github.com/thomaspoignant/go-feature-flag) relay proxy 1.59.1.
Services ask it over HTTP with OFREP, the open protocol of OpenFeature. The flags are
files in git; there is no database and no user interface.

**The add-on is off in test, prod and the local clusters.** Turning it on is a reviewed
change ([Switch on](#switch-on)); in test everything before it is prepared. The choice of the relay and of the providers is in the
[spike record](../specs/issue-331-feature-flags/P0-flag-relay.md).

## How it works

1. Each service repository has `deploy/flags/test.yaml` and `deploy/flags/prod.yaml`.
2. The relay of a cluster reads the files of its environment from the GitHub API every
   30 seconds. A merged change is live after at most about 30 seconds.
3. A pod with the label `vilna.io/egress-flags: "true"` asks
   `http://flags.flags.svc.cluster.local:1031/ofrep/v1/evaluate/flags/<flag>`.
4. When nothing answers, the service uses the default in its code, which must be off.

| Part | Setting |
| --- | --- |
| Pod | One replica with two containers. UID 65532, read-only root, no capabilities, no service account token |
| `relay` | Port 1031 for services, 1032 for health and metrics |
| `refresh` | Port 9102. The relay has no metric for the age of its flags, so this script reads the date from `/info` and serves it |
| Ingress | Service namespaces of the same environment, with the label above; vmagent on 1032 and 9102. Nothing else, the edge included |
| Egress | DNS, and port 443 outside the private ranges and our nodes. NetworkPolicy knows no host names, so this is more than GitHub |

The relay asks its callers for no key: the NetworkPolicy is the access control. Every
service that may ask can read all flags of its environment, so **a flag file must not
hold a secret**.

## Flag files

```yaml
website.new-banner:
  codeDefault: false
  variations: {"on": true, "off": false}
  defaultRule: {variation: "off"}
  # The share changes at each date, without another merge.
  scheduledRollout:
    - date: 2027-01-11T09:00:00Z
      defaultRule: {percentage: {"on": 1, "off": 99}}
    - date: 2027-01-12T09:00:00Z
      defaultRule: {percentage: {"on": 5, "off": 95}}
    - date: 2027-01-13T09:00:00Z
      defaultRule: {percentage: {"on": 25, "off": 75}}

website.new-search:
  codeDefault: false
  variations: {"on": true, "off": false}
  # The share grows evenly between the two dates.
  defaultRule: {variation: "off"}
  scheduledRollout:
    - date: 2027-01-11T09:00:00Z
      defaultRule:
        progressiveRollout:
          initial: {variation: "off", percentage: 0, date: 2027-01-11T09:00:00Z}
          end: {variation: "on", percentage: 100, date: 2027-01-15T09:00:00Z}
```

- `codeDefault` is the default in the code. The relay ignores it; the linter needs it.
- Name a flag `<service>.<flag>`. When two files have the same name, the last one wins, and
  the relay does not tell. A service could so change the flag of another one. Only the
  linter can refuse a name with a foreign prefix.
- Write dates with `T` and a zone. A date with a space is refused and stops all updates.
- To kill a flag, remove its rollout **and every `targeting` rule**, and set the default to
  `off`. A rule that matches wins over the default, so a flag with a rule for `on` stays on
  for these users. `disable: true` wins over the rules; services then get no value and use
  the default in the code. Both were tried with the pinned relay.
- In an experiment, the default in the code must be the control. Services use it when the
  relay is off, down or has no value, so another default would leave them on a wrong variant.
- A user who has a flag at 1 percent keeps it at 5 and 25 percent.

## Expose a feature

New behaviour goes to QA first, then to 1, 5, 25, 50 and 100 percent (S9.10). All steps are in the flag file of the
service, with their dates, so one review covers them. The relay moves on by itself at each date. The service that calls the
feature asks the flag, for a backend too: for the visitor it is the caller who knows the user key.

1. Put the flag into the code. Its default must be the old behaviour.
2. Open a pull request in the service with the flag file for test, up to 5 percent. Use the template: add
   `?template=flag-ladder.md` to the address of the new pull request. The same steps follow for prod.
3. Look at the errors and the latency of the service before each date. Something is wrong: kill the flag. Two
   minutes until it is off are the target; nobody measured it yet.
4. More than 5 percent needs the signed availability record (S36.44), which does not exist yet. The second pull request
   adds the other steps and leaves the first ones as they are.
5. At 100 percent take the flag out of the code, and then out of the file.

A whole ladder looks like this ([file](../tests/fixtures/flags/ladder.yaml)):

```yaml
website.new-search:
  codeDefault: false
  variations: {"on": true, "off": false}
  targeting:
    - {name: qa, query: qa eq true, variation: "on"}
  defaultRule: {variation: "off"}
  scheduledRollout:
    # The first pull request.
    - date: 2027-01-11T09:00:00Z
      defaultRule: {percentage: {"on": 1, "off": 99}}
    - date: 2027-01-12T09:00:00Z
      defaultRule: {percentage: {"on": 5, "off": 95}}
    # The second pull request. It needs the signed availability record.
    - date: 2027-01-14T09:00:00Z
      defaultRule: {percentage: {"on": 25, "off": 75}}
    - date: 2027-01-18T09:00:00Z
      defaultRule: {percentage: {"on": 50, "off": 50}}
    - date: 2027-01-20T09:00:00Z
      defaultRule: {percentage: {"on": 100, "off": 0}}
```

The check `flags / Flags lint` of the service refuses a step that is left out, a step in the past, a
missing QA rule and more than 5 percent without the record. A flag with a block `experiment` follows the rules of
experiments as well. The check is a job that
each service must call ([Experiments](experiments.md)); until it does, only the review
protects the ladder. The linter accepts the example above and refuses it without the step of 5 percent.

**Let an alert switch the flag off.** Add it to `flagGuardrails` in `platform/addons/observability/values-<env>.yaml`.
[The alert bridge](alert-bridge.md#a-broken-guardrail-stops-a-flag) has the form and what must be on for it.

## When something breaks

| Event | What services get | What tells you |
| --- | --- | --- |
| GitHub is down | The last flags, also after a restart of the container | `FlagsStale` after about 6 minutes |
| GitHub is down and the pod is replaced | The new pod does not become ready, so a rollout keeps the old one. If the old one is gone: the default in the code | `FlagsRelayDown` after 5 minutes |
| One flag file is missing or broken | The last flags. **No service gets updates** until it is repaired | `FlagsStale` |
| The relay is down | The default in the code | `FlagsRelayDown` |
| No flag is loaded | The default in the code | `FlagsNotLoaded` |

While `FlagsStale` fires, a kill of a flag has no effect, also in the 6 minutes before it
fires. So the kill within 2 minutes, the target of ADR-39, is possible only while the relay can read every file.
Repair the file, or [turn the relay off](#turn-off) for all services. Read the log of the
container `relay`: it names the file and the error. A restart of the container resets the age once,
so the alert may come up to 5 minutes later.

Like all alerts, these reach nobody until Alertmanager has a receiver
([observability](observability.md), "Who sees an alert").

## Evaluation events

`evaluationLog.enabled: true` writes one JSON line per evaluation to the log of the
relay: flag, variation, user key, time, whether the default was served and whether a test
forced the variation. A log shipper sends the lines to the Kafka topic
`flags.evaluations.v1`: the chart `charts/flag-events`, which no cluster runs yet
([Flag events](flag-events.md)).

**The Kafka exporter of the relay is not used.** While Kafka is down, it keeps one
goroutine for every evaluation: 9212 evaluations left 9208 of them and 58 MiB, and
nothing limits it. At the memory limit the relay dies, and all flags fall back to the
defaults. The webhook exporter behaves the same way; with it the relay stopped answering
after about 9000 evaluations. With the log, the number of goroutines stayed the same and
all 9379 events were in Kafka 12 seconds after it came back.

For the shipper:

- Its buffer must be on disk and limited, and its message timeout must be off. With a
  timeout Vector drops the events of a longer outage.
- The topic must exist before the first event.
- The user key is personal data. Services must send a hash of it, in hex or base64. This is
  also needed for the format: with control characters in a key the line is not valid JSON,
  and the event is lost. The shipper must count lines that it cannot read.
- An outage may last as long as the disk buffer and the rotated logs of the pod hold the
  events. The proof covers about 9500 events. Size the buffer for more in S37.11.
- The relay drops repeated lines above 100 per second. Lines differ by user and second,
  so this only affects one user who asks for one flag that often.

## Public host

`flags.vilnacrm.com` and `flags.vilnacrmtest.com` stay closed. There is no DNS record, no
route in this add-on, no listener in the edge, and the Argo CD project may not create a
route. Unit tests check this.

Before the host opens (S28.3, S9.6), the edge must refuse origins that are not on a list.
**The relay cannot do it**: it answers every origin with
`Access-Control-Allow-Origin: *`, and this is fixed in its code. The edge must also let
only the evaluation paths through, because the same port serves all flag files at
`/v1/flag/configuration` and takes events at `/v1/data/collector`.

## Memory

Measured in the k3s proof: the relay used 20 MiB idle and 28 MiB after 480 requests per
second for 20 seconds, the script 16 MiB. A plain Docker run at about 930 requests per
second stayed below 100 MiB of resident memory, the program file included.

| | Request | Limit |
| --- | --- | --- |
| `relay` | 64 MiB | 128 MiB |
| `refresh` | 24 MiB | 48 MiB |
| Pod | 88 MiB, 25m CPU | 176 MiB |

| Cluster | Add-ons today, request / limit | With flags | Nodes |
| --- | --- | --- | --- |
| Test | 1212 / 3872 MiB | 1300 / 4048 MiB | 1 × 24 GB |
| Prod | 1640 / 5312 MiB | 1728 / 5488 MiB | 3 × 24 GB |

The add-ons are summed from the renders on 2026-12-24, with the 48 / 192 MiB of the
sidecars that the metrics operator adds (observability.md) and without Argo CD, which sets no
request, and without init containers. The plan has 0.10 GB for two relays; two pods request 0.18 GB. The extra 0.08 GB
is small against the free memory of both clusters. During a rollout there are two pods.

## Switch on

**Three things are open. The first two are for the owner:**

- **The second way to kill a flag.** It must also work while GitHub is down or a flag file is
  broken. The owner accepted the gap only while the relay is off, in test and in prod
  ([record](../specs/issue-331-feature-flags/P0-flag-relay.md#risks)). Either it is built first,
  or the owner accepts the gap for test and the record says so.
- **The token**, see [Owner steps](#owner-steps).
- **Sealed Secrets** in test. It is off, and its [own switch-on](platform-tree.md#switch-on-order) comes first.

Test first, then prod. A service has nothing to change: it uses `http://flags.flags.svc:1031` in
both environments, because each cluster has one relay in one namespace `flags`.

| Step | Test | Prod |
| --- | --- | --- |
| 1. The class `flags` has `shared: true` in the tenancy and in the library chart 0.14.0 | done | not needed |
| 2. The flag file is on `main` of its repository and in `retriever.sources` | done, `deploy/flags/test.yaml` of user-service | open, the values still name the website |
| 3. `namespaces.flags.enabled: true` in `platform/addons/namespaces/values-<env>.yaml` | done | open |
| 4. Sealed Secrets is on, and its Application is healthy | open | open |
| 5. The switch: one pull request with the parts below | open | open |

**Merge step 5 only after steps 3 and 4 are live**, never together with them. It gives rights in the namespace
`flags` and writes a SealedSecret. Argo CD [retries a failed sync](platform-tree.md#if-the-first-sync-fails) five times
within 155 seconds and then waits for a new commit. Without its namespace the controller of Sealed Secrets does not start either.

The pull request of step 5 has all of these; a unit test names most of the parts that are missing:

- **Token.** The sealed value in `retriever.encryptedToken`. A unit test refuses a value that is not sealed.
- **Right to unseal.** `flags` in the `additionalNamespaces` of `sealed-secrets`, in
  `ADDON_EXTRA_NAMESPACES` of `scripts/platform_tree.py`, in `platform/rbac/sealed-secrets.yaml`, in
  `platform/projects/addon-sealed-secrets.yaml` and, for the right to write the Secrets there, in
  `platform/guardrails/reasons.yaml`.
- **Alerts.** In `observability`: `flags` in `watch` and in
  `victoria-metrics-operator.watchNamespaces`, and `{namespace: flags, ports: [1032, 9102]}` in
  `targets`; the same in `ADDON_EXTRA_NAMESPACES`, `platform/rbac/observability.yaml` and
  `platform/projects/addon-observability.yaml`. The lists in
  `platform/addons/observability/tests/values/backend.yaml` get the same entries. The metrics operator restarts, so merge it while no canary runs.
- **Switch.** `enabled: true` in `platform/addons/flags/values-<env>.yaml`, the new digests in
  `platform/versions.yaml`, and the tests that say that the relay is off.

One broken flag file stops the updates of all. user-service checks its file with its own
`make flags-lint`. Add a second source only when the check [`flags / Flags lint`](experiments.md) runs in
every repository of the list; it also refuses a flag name with the prefix of another service. The file of
user-service does not pass it yet: `codeDefault` is missing. The relay ignores that field.

Check it: in test, the [status page](status-page.md) must show the Application `flags` as
healthy, which it is only after the relay has read every flag file. The page shows no pods or
events of `flags`, because this namespace is not in its list. In prod the first
proof is a service that gets a flag, until somebody has kube credentials
([edge](edge.md), "Without kubectl").

### Owner steps

No pull request and no agent does these.

1. Create a fine-grained GitHub token with only `Contents: read` on the repositories in
   `retriever.sources`, for test only `user-service`. Take `sealing-test.crt` out of the escrow file as in
   [Platform tree](platform-tree.md#switch-on-order). Then seal it, also if your shell is not bash. The input stays invisible,
   an empty one is refused, and the output is safe to commit:

   ```bash
   bash -c 'read -rsp "Token, then Enter: " v && echo >&2 && [ -n "$v" ] && printf %s "$v" | kubeseal --raw --scope strict --namespace flags --name flags-github --cert sealing-test.crt --from-file=/dev/stdin'
   ```

   Put it into `retriever.encryptedToken` at the mark `OPEN`. For prod take `sealing-prod.crt`.
2. Write the date of its end down. An expired token shows as `FlagsStale`, and no kill works until
   a new one is sealed. A token lives at most a year. In the pull request of
   step 5 give `flags/flags-github` in the [register](registers/secret-rotation.json) the class
   `personal-token` and its dates: a new one every 90 days.

## Turn off

To take back one flag, kill it in its file. To stop the relay for all services:

1. Merge `enabled: false`. **This alone stops nothing**: the chart renders no object, and
   the automated prune of Argo CD refuses to remove all objects of an Application. The
   relay goes on with its flags, and the Application shows a sync error.
2. Start a manual sync with prune, as for
   [argo-rollouts](platform-tree.md#turn-it-off), with the Application `flags`. This needs
   kube credentials. It was not tried for this add-on.
3. Check that no pod is left in `flags`. Every service now uses the default in its code.

Do not set `allowEmpty` to avoid step 2: one bad render could then delete the relay.

## Limits

- A rollout of the relay refuses no new connection. A client that keeps a connection open
  can lose one request on it, when the old pod closes it; it then uses its default once.
- One relay per cluster. When its pod or node is lost, services use their defaults until
  the next pod runs.
- 120 GitHub requests per hour for each file and cluster. GitHub allows 5000 per user, and
  the render refuses more than 2400 per cluster, which is 20 files.
- A cluster that cannot reach GitHub uses `retriever.kind: configmap` with the flag files
  in `retriever.definitions`. Set `retriever.sources: []` and `retriever.tokenSecret: ""` in
  the same change; with one of them left, the render fails. There a kill can take longer than 2 minutes, because the
  kubelet copies the files first.
- 1.60.0 is from 2026-12-22 and may be adopted from 2027-01-05 (PV007). Run the proof in
  `tests/k3d/flags` again with it.

## Tests

| What | Command |
| --- | --- |
| Chart, rules, pins | `make test-platform-tenancy`, `make test-platform-tree`, `make test-platform-versions` |
| Script and contracts | `uv run pytest tests/unit/test_platform_flags.py` |
| Behaviour in a cluster | By hand, not in CI: [tests/k3d/flags](../tests/k3d/flags/README.md) |
