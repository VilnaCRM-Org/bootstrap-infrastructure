# E37: notes for the common pull request

For whoever joins pull requests 910, 917, 925, 926 and 927 of this repository. The pull requests 902 (Kafka) and 924 (flag
relay) follow later.

## Where the branches touch the same lines

| Place | What to do |
| --- | --- |
| `charts/vilna-service/Chart.yaml` | 902, 910, 926 and 927 each raise the version. 902 owns 0.9.0, 910 has 0.10.0, and 927 has 0.11.0 so that it never publishes the number of 902. The joined chart takes the next free number, and the changelog lines of all |
| `charts/vilna-service/templates/_all.tpl` | 926 and 927 both add includes. Keep both. The numbers of the checks do not collide: 926 has VS36 and VS37, 927 has VS43 to VS47, 902 has VS36 to VS42 |
| 902 and 926 | Both use VS36 and VS37. One of them needs new numbers |
| `platform/versions.yaml` | Never take a digest from one side. Join the charts first, then compute each digest again: `make test-platform-versions` prints the wanted ones |
| `Makefile` | 925 has `VECTOR_IMAGE`, 927 `FLAG_EVENTS_VECTOR_IMAGE`, with the same image. One name can go |
| `scripts/release_pr.py`, `release_shape.py`, `_release_origin.py` | 927 lets the App change the two flag files with an exact kill. Keep its tests |
| `.github/workflows/nightly-failure-alert.yml` | Every side adds names of workflows. Keep all |

## What 927 needs from the others

| Where | What | Why |
| --- | --- | --- |
| 926, jobs `plan` and `check` | Ask the site with the shadow header when the run has a `rollout` | During a shadow canary the normal host still shows the old image, so the run started by the plugin would fail |
| 926, example caller | Add `vilna-dispatch[bot]` to the allowlist of the guard, and set the input `shadow` when the run has a `rollout` | Else the plugin `github-verify` cannot start it, or it tests the old version |
| 926 | One token for test and one for prod, chosen by `profile` | The guard of prod must not know the token of test |
| 926, profile `prod` | List a service without tests for prod as untested, instead of failing | T37.17.4. Nobody has built it |
| 924, `logFormat` | The field `forced` ([Flag events](../../docs/flag-events.md#what-the-relay-needs)) | Without it the shipper sends nothing |
| 925, `pulumi/clusters/_edge_cdn.py` | A third rule, the last one, that never caches a request with a test header. The expression is in step 6 of [Switch it on](../../docs/shadow-canary.md#switch-it-on). The pre-apply guard must allow it | S37.6, T37.6.8. A zone has one ruleset for this phase, so 927 cannot bring its own |
| 924, `docs/registers/secret-rotation.json` | Entries for the shadow, synthetic and QA tokens | S37.5, NFR-37 |
| 924, its cost report | Use `scripts/runner_minutes.py --section` | S37.20 |
| 924, Perses dashboard | A panel for `source=~"shadow\|qa-agent"`, next to the one for `synthetic` | T37.16.3 |
| 902, `files/grants.yaml` | The owner, the topic and the two users of [Flag events](../../docs/flag-events.md#what-kafka-needs) | S37.11, S37.12 |

The contract between the plugin and `deployed-verify.yml` is already the one of 926: the inputs `correlation-id`,
`profile`, `digest` and `rollout`.

## Before the switch-on of `flag-events`

The analysis job holds the key of `vilna-dispatch` and shares a `privileged` namespace with the shipper. It should get its
own namespace first ([Flag events](../../docs/flag-events.md#switch-it-on)).
