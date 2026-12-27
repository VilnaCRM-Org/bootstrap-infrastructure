# Proof of the flag relay on k3s (S28.1, S28.4)

`prove.py` installs the add-on `platform/addons/flags` with its prod values in a throwaway
cluster and checks its behaviour. It is run by hand, not in CI. It needs `kubectl`, `helm`
and a `KUBECONFIG` of a cluster that may be deleted afterwards; it refuses a cluster with
Argo CD. The cluster must enforce NetworkPolicies, as k3s does.

```bash
uv run python tests/k3d/flags/prove.py setup
```

```bash
uv run python tests/k3d/flags/prove.py change
```

The other checks are `rollout`, `policy`, `broken`, `outage`, `steps`, `ramp`, `shipped` and
`direct`. Each prints one line and fails with exit code 1.

What stands for the real thing:

- `fake_github.py` answers like the contents API of GitHub, without TLS. The script changes
  the address in the rendered configuration, and `scene.yaml` adds the NetworkPolicy
  `proof-egress`, because the chart does not let the relay reach a private address.
  Everything else is the chart.
- The client pods run in the namespaces that the real chart `platform/tenancy` renders for
  a tenant with the egress class `flags`.
- Kafka is one broker without login or TLS; its data is on a volume of the default storage
  class. Vector gets the log of the relay as a stream from `prove.py`. The planned
  DaemonSet will read it from the node, so no pod here needs a path of the node.

## Result on 2026-12-25

The cluster was the pinned image `rancher/k3s:v1.34.13-k3s1`, started with Docker by hand:
k3d needs a helper image from a host that the machine could not reach.

| Check | Result |
| --- | --- |
| `rollout` | Pass. During a rollout 23591 requests with a new connection each got an answer. The 10 open connections lost 10 of 27873 requests (9 or 10 in every run), when the old pod closed them |
| `policy` | Pass. Only a labelled pod of the environment reaches port 1031. Ports 1032 and 9102 are closed to services; the admin API refuses a call without a key and with a made-up key; no profiler |
| `change` | Pass. A merged change is live after 29.0 s (17 to 30 s in all runs) |
| `broken` | Pass. One broken file stops the updates of all services; the old flags stay. Live 17.5 s after the repair |
| `outage` | Pass. The last flags stay, a new pod does not replace the old one, and without any relay the client gets no value, so a service uses its default. Back after 12.2 s |
| `steps` | Pass. 0, 1.2, 5.0 and 24.8 % of 3000 users; nobody drops out |
| `ramp` | Pass. 0, 26.1, 52.1, 78.0 and 100 % |
| `shipped` | Pass. With Kafka down: 9379 answers, no error, 99 % within 3.2 ms, 19 goroutines before and after. All 9379 events in Kafka 12.3 s after it is back |
| `direct` | Pass, which means the fault is still there: the Kafka exporter goes from 32 to 9240 goroutines and from 77 to 135 MiB in 9212 answers |

Without the `preStop` pause of the chart, each rollout refused new connections for about a
second (7 to 12 of 470 requests in three runs).

Checked by hand in the same cluster:

- The add-on `observability` with `flags` in `watch` scraped both ports and loaded the
  rules. `FlagsStale` fired after 7 minutes without GitHub and ended after the first read.
- The container `relay`, stopped while GitHub was down, came back with the last flags.
- A client in the test namespace of the tenant could not reach the relay, even with
  `environment: test`, because its policy allowed only `flags-test`. With the namespace
  `flags` in that policy it could. The policy has it since the library chart 0.14.0.

Not covered: the real GitHub API with a real token, the rule of the chart for egress to
port 443, SCRAM and TLS of the real Kafka, Argo
CD, a real browser, and more than one node.
