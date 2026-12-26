# E37 progressive delivery: state of the stories

State on 2026-12-26. S37.3 is in [the test gates](e36-test-gates-status.md), S37.2 in
[the record of issue 728](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/728). Everything that is built is **off**.
A drop is a proposal to the owner only. The guides are [Shadow canary](../../docs/shadow-canary.md),
[Experiments](../../docs/experiments.md) and [QA hooks](../../docs/qa-hooks.md).

| Story | State | Still open |
| --- | --- | --- |
| S37.1 capabilities | Done ([record](shadow-canary-capabilities.md)) | Not tried: a sync of Argo CD during a canary, the search for a token in real logs, the pinned Traefik digest (the tag was used) |
| S37.4 plugin `github-verify` | Part, off | A published image, the App `vilna-dispatch` |
| S37.5 tokens | Part, off | The tokens and a rotation workflow; the runbook does it by hand |
| S37.6 steps of the canary | Part, off | Built with the static route of S37.7. A managed route would ask every visitor for a token |
| S37.7 static shadow route | Done, off | |
| S37.8 host `api` | Waits for the backend | The contract is written |
| S37.9 mirror | Not applicable | The Gateway API plugin ignores `setMirrorRoute` |
| S37.10 flag files | Done, off | The test with the relay waits for the flag relay (S9.6) |
| S37.11 events | Part | The event schema is there. Topic and exporter wait for Kafka and the relay |
| S37.12 analysis | Part, off | The program is there. The Kafka source, the CronJob and the image are open |
| S37.13 kill | Part, off | The timed drill, a notice in Slack, `alert-bridge` (S9.4) |
| S37.14 version-level A/B | Not built, **proposed drop** | The decision of the owner |
| S37.15 QA identities | Part | The Apps and the tokens. The exemption from the rate limit is [decision 15](edge-logs-status.md#proposals-for-the-owner) |
| S37.16 own series | Part, off | The dashboard panel. The analysis of a canary leaves test traffic out |
| S37.17 synthetic tenants | Waits for the backend | The contract is written. Nothing lists the untested services yet |
| S37.18 registry | Part, off | It is up to 30 minutes old, not 5. The header for a variant is open |
| S37.19 QA finding | Done, off | The App `vilna-hook-relay` and the hook files |
| S37.20 runner minutes | Done, off | The section in the cost report waits for S36.39 |
| S37.21 rehearsal | Waits for a cluster and the Apps | The runbook and a stub client are there |
| S37.22 adoption | Waits for the owner | The [issue texts](adoption-issues.md) are written, no issue is opened |
