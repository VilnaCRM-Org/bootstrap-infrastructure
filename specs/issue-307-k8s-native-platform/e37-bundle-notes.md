# E37: what is open after the joined pull request

The pull requests 910, 917, 925, 926 and 927 of this repository are joined. 902 (Kafka) is on `main` since 2026-12-26 and merged in; 924 (flag relay) follows later.

| Where | What | Why |
| --- | --- | --- |
| Profile `prod` of `deployed-verify.yml` | List a service without tests for prod as untested, instead of failing | T37.17.4. Nobody has built it |
| `pulumi/clusters/_edge_cdn.py` | A third rule, the last one, that never caches a request with a test header. The expression is in step 6 of [Switch it on](../../docs/shadow-canary.md#switch-it-on). The pre-apply guard must allow it | S37.6, T37.6.8 |
| 924, `logFormat` | The field `forced` ([Flag events](../../docs/flag-events.md#what-the-relay-needs)) | Without it the shipper sends nothing |
| 924, `docs/registers/secret-rotation.json` | Entries for the shadow, synthetic and QA tokens | S37.5, NFR-37 |
| 924, its cost report | Use `scripts/runner_minutes.py --section` | S37.20 |
| 924, Perses dashboard | A panel for `source=~"shadow\|qa-agent"`, next to the one for `synthetic` | T37.16.3 |
| 902, `files/grants.yaml` | The owner, the topic and the two users of [Flag events](../../docs/flag-events.md#what-kafka-needs) | S37.11, S37.12 |

## Before the switch-on of `flag-events`

The analysis job holds the key of `vilna-dispatch` and shares a `privileged` namespace with the shipper. It should get its
own namespace first ([Flag events](../../docs/flag-events.md#switch-it-on)).
