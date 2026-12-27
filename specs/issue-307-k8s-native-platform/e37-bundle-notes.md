# E37: what is open after the joined pull request

The pull requests 910, 917, 925, 926 and 927 of this repository are joined. 902 (Kafka), 905 (databases) and 924 (flag relay, registers, dashboards) are merged in too.

| Where | What | Why |
| --- | --- | --- |
| Profile `prod` of `deployed-verify.yml` | List a service without tests for prod as untested, instead of failing | T37.17.4. Nobody has built it |
| `pulumi/clusters/_edge_cdn.py` | A third rule, the last one, that never caches a request with a test header. The expression is in step 6 of [Switch it on](../../docs/shadow-canary.md#switch-it-on). The pre-apply guard must allow it | S37.6, T37.6.8 |
| `scripts/platform_evidence.py` | Use `scripts/runner_minutes.py --section` | S37.20 |
| `dashboards/service.yaml` of `observability` | A panel for `source=~"shadow\|qa-agent"`, next to the one for `synthetic` | T37.16.3 |
