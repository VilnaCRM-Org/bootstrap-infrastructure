# Website prod record

What must be written down after the first release of the website in prod: the first serve, the drills, the open owner
steps and the 7-day window of S0.12 (#380). **A field says "not measured yet" until it was measured.** Fill a field only with a number
from a report or a link to a run. Times are in UTC and Asia/Tbilisi.

**Who.** Claude fills the fields by a pull request, on the day itself and then on days 1, 3 and 7. The owner (`@Kravalg`)
decides, accepts and signs. Nobody writes for the owner.

## First serve

| Field | Value | From |
| --- | --- | --- |
| Commit and tag in prod | not measured yet | `release.yaml` and tags of `deploy/prod` in `website` |
| `www` answers with the website | not measured yet | Step 18 of the [launch](website-launch.md) |
| The apex answers with the website | not measured yet | Step 19. **The 7 days begin here** |
| The verdict `healthy` | not measured yet | Tag `prod/healthy-<commit>`, run of `promote.yml` |
| `make check-served-assets` and `make smoke-prod`, both hosts | not measured yet | Output |
| Alerts of the error budget and the probes are active, on day 1 (S19.6) | not measured yet | [Observability](observability.md#who-sees-an-alert), first runs of both probes |
| Bad answers between the apply and the end of the checks | not measured yet | Report of `make measure-site HOST=vilnacrm.com` |

Copy the date into [Time to first serve](time-to-first-serve.md#dates-of-the-first-serves) too.

**Accepted by the owner** (S19.6). One line for each item of "Open items" in `docs/runbooks/first-serve.md` of `website`:

| Item | Owner of the item | Accepted, date and link |
| --- | --- | --- |
| to be recorded by the owner | to be recorded by the owner | to be recorded by the owner |

## Drills

From the reports of [Release drills](release-drills.md). Attach the report to the pull request that fills this table.

| Measurement | Target | Date | Result | Evidence |
| --- | --- | --- | --- | --- |
| Test: first until last answer of a bad version | 5 to 7 minutes, no target set | not measured yet | not measured yet | not measured yet |
| Test: merge of a newer release until the last answer of the canary | Under 180 s | not measured yet | not measured yet | not measured yet |
| Test: normal canary, bad answers and longest gap | Accepted: to be recorded by the owner | 2026-12-23, 16:11:06 to 16:21:04 UTC (20:11:06 to 20:21:04 Tbilisi) | 0 bad of 21,564 answers in 10 minutes at 50 %, longest gap 0.7 s. The first answer of the new version came 68 s after the merge | Release `2a43b00e`, [website#602](https://github.com/VilnaCRM-Org/website/pull/602) |
| Prod: a person cannot move `deploy/prod` ([check](release-drills.md#check-a-person-cannot-move-deployprod)) | Refused with `Repository rule violations found` | not run yet | not run yet | not run yet |
| Prod: rollback commit until the last answer of the new version | Under 180 s | not measured yet | not measured yet | not measured yet |

## Owner steps after the first release

Details in [After the first release](service-release.md#after-the-first-release).

| Step | Done, date and link |
| --- | --- |
| Old App key: the five repositories that are left | to be recorded by the owner |
| Review on `main` of `website`: exemptions removed, rules for administrators, required checks | to be recorded by the owner |

## The 7-day window

S0.12 needs 7 days without a breach **after the last first serve**, and that is the one of crm, on 2026-12-25 at 23:38 Asia/Tbilisi
([time to first serve](time-to-first-serve.md)). So this window signs
nothing yet. It counts for the P2 exit (S0.10), which names the start date and lists every breach of the website, with its
fix. A breach before the first serve of crm does not restart a window.

| Field | Value |
| --- | --- |
| Start: the apex serves the website | not measured yet |
| End: 7 days later | not measured yet |

**What is a breach?** The plan names 99.5 % a month for the API (NFR-1) and no objective for the website before S19.13.
Proposal until then, for the owner to accept: an alert `ErrorBudgetBurnFast` or `ErrorBudgetBurnSlow`, or outages of more
than 50 minutes together, which is 0.5 % of 7 days. An outage counts from the last good probe to the next good one, unless
something else shows that it was shorter. So after a failed probe start **Uptime check** by hand, again and again until it
is green.

Accepted: to be recorded by the owner.

**What can be seen.** No alert of the cluster reaches a person yet, and nobody has kube credentials for prod
([Who sees an alert](observability.md#who-sees-an-alert)). Until that changes, write "not visible" for the alerts, never
"none". The probes from outside are planned every 30 minutes, but in December 2026 GitHub started **Uptime check** only 4 to
5 times a day. So an outage of some hours can be missed. Set `START` to the day of the first serve:

```bash
START=YYYY-MM-DD
gh issue list -R VilnaCRM-Org/website --label uptime-alert --state all --json number,createdAt,closedAt,url
gh run list -R VilnaCRM-Org/website --workflow uptime-check.yml --created ">=$START" --limit 400 --json conclusion,createdAt --jq 'group_by(.conclusion) | map({(.[0].conclusion): length}) | add'
gh issue list -R VilnaCRM-Org/bootstrap-infrastructure --label contabo-site-probe --state all --json number,createdAt,closedAt,url
gh issue list -R VilnaCRM-Org/website --label hold-prod --state all --json number,createdAt,closedAt,url
```

| Day | Date | Probe runs, failed | Alerts of the cluster | Releases and rollbacks |
| --- | --- | --- | --- | --- |
| 1 | not measured yet | not measured yet | not measured yet | not measured yet |
| 3 | not measured yet | not measured yet | not measured yet | not measured yet |
| 7 | not measured yet | not measured yet | not measured yet | not measured yet |

Breaches:

| From, until | What visitors saw | Cause | Fix, link |
| --- | --- | --- | --- |
| not measured yet | not measured yet | not measured yet | not measured yet |

Result after day 7, signed by the owner: to be recorded by the owner.
