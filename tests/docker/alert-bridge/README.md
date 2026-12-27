# Proof of the alert bridge

`prove.py` starts the real VictoriaMetrics, vmalert, Alertmanager and VictoriaLogs, and the image of `components/alert-bridge`,
with the rules and the configuration that `platform/addons/observability` renders for prod plus
`tests/fixtures/platform/observability/options.yaml`. It writes request counts of a website that begins to fail, and looks at
what a made-up GitHub gets. It runs by hand, not in CI, takes about five minutes, and uses ports of the host.

```bash
make prove-alert-bridge
```

What stands for the real thing: GitHub, the counters of Traefik, and the addresses, which are local. NetworkPolicies are not part
of it. vmalert looks every 5 seconds instead of every 30.

## Result on 2026-12-26

| Check | Result |
| --- | --- |
| A healthy website | Pass. No issue and no kill |
| Kill of `website.hero` | Pass. Asked 102 seconds after the first error: until the query sees it, and the minute of `forMinutes` |
| Issue `[prod] FlagGuardrailBroken: website.hero` | Pass. With the query, its result (0.148) and `15 minutes: 1 lines, container web, level error`, and without the password in that line |
| Issue `[prod] ErrorBudgetBurnFast: website` | Pass. 61 seconds later, through the general route |
| A failed restore drill | Pass. An issue and the metric `alert_bridge_restore_drill_failed` |

The first run found that the proof itself sent its log line in a form that VictoriaLogs ignores; that is corrected.
The proof was repeated after each round of the reviews; the last one ran with the code of `2e7fc86` and gave 101 seconds.
