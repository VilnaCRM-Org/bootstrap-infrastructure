# alert-bridge

Turns the webhooks of Alertmanager and the reports of the restore drills into GitHub issues, and a broken guardrail of a flag into
a run of `flag-kill.yml`. What it does, its rights and the switch-on: [docs/alert-bridge.md](../../docs/alert-bridge.md).

| File | Content |
| --- | --- |
| `src/server.rs` | The three ports and the metrics |
| `src/alert.rs`, `src/drill.rs` | Reads what arrives |
| `src/evidence.rs` | Asks the metrics and the log store, and picks the public labels |
| `src/redact.rs` | Hides secrets and addresses. Every text of an issue passes it |
| `src/issue.rs` | One issue per alert, found by the mark in its first line |
| `src/kill.rs` | Which flag may be stopped, and how often |
| `src/github.rs` | The App, its short token and the calls |

It keeps no file. What it must know after a restart stands in the first line of the issue, as a comment.

```bash
make test-alert-bridge
```
