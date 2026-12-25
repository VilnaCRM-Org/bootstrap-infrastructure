# Status of the hosting and recovery stories

State of 2026-12-25, for the branch `claude/epics-hosting-recovery`, which is built on
[#924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924). The stories are in [epics.md](epics.md). Everything new is **off**.
Nothing here ran against a real server, bucket or account.

- **Done**: every criterion is met, or met by something that already runs.
- **Part**: code, tests and runbook are here; a switch, an account or a decision of the owner is open.
- **Waiting for a drill**: everything is ready, and only the named drill of [Live drills](../../docs/runbooks/live-drills.md) is open.

| Story | State | What is there, and what is open |
| --- | --- | --- |
| S1.6 (#387) Test server in a second region | Done, by the server that exists | `rehearsal-1` runs in the United Kingdom, prod in the EU, and the cost ledger has it with its region fee. **No new server is needed.** The snapshot of prod is not restored there on purpose: see decision 4 |
| S1.12 (#393) Grow rule and no AWS | Waiting for `rebuild` | Join and leave of a fourth server were tried in containers ([Grow rule](../../docs/runbooks/grow-rule.md)). A new AWS resource is refused by the preview guard. The check of all files for the word is `scripts/close_out.py references` of [#922](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/922); **no pull-request check runs it yet** |
| S1.13 (#394) Rebuild from git and R2 | Waiting for `etcd-restore`, `rebuild`, `disaster-rebuild` | Both ways were tried in containers. A missing or wrong sealing key stops the first boot with exit code 3 (unit tests) |
| S1.14 (#395) State restore drill | Part | `scripts/custody.py`: nightly copy, check of age and checksum with an alert, restore with one custodian key. Open: custodians, tokens, then the drill `state-restore` |
| S29.1 (#638) etcd snapshots | Part | The daily inventory was green on 22 to 25 December. Open: nobody saw the alert for a token without write access; it is a unit test. Proposed: accept |
| S29.4 (#641) Node loss in prod | Waiting for `node-loss` | Runbook, probe, time and limit of 5 minutes are in the drill. The standby needs #905. Two servers at once: shown on test by `etcd-restore` |
| S36.13 (#695) Locked buckets | Waiting for `backup-lock` | The locks are in the program and the guard refuses a shorter one. Cloudflare has no token that can only write; the lock protects the copies |
| S36.14 (#696) Second copy | Part | `scripts/backup_copy.py`, a workflow for etcd and a chart for the databases. Open: tokens, #905, the cleanup of old copies, the drill `locked-restore`, decision 3 |
| S36.21 (#703), S36.24 (#706) Accounts and human access | Part | [Account baseline](../../docs/account-baseline.md): the list and a script that compares it. Open: the first run by the owner, and eight points that only a person can see |
| S38.4 (#752) Layout of the backups | Part | One token for each bucket, inventory green. Open: the refused request to another bucket was never made. The alert for a missing base backup comes with #905 |
| S38.7 (#755) Test first, prod later | Part, needs decision 2 | Both clusters follow `main`. A platform change goes to test first through `values-test.yaml` |
| S38.10 (#758) First-week acceptance | Waiting for `acceptance-test`, `node-loss` | [Runbook](../../docs/runbooks/first-week-acceptance.md) and `scripts/node_acceptance.py`, which gives the verdict |
| S38.12 (#760) No AWS, price scenarios | Part | The ledger prints the three scenarios, all below 125 USD. The check for AWS names is in #922 |
| S39.5 (#765) Mail relay | Part | [Mail relay](../../docs/mail-relay.md): comparison, choice, port check. Open: account, port check from a server, expected number of mails |
| S39.9 (#769) Escrow of the sealing key | Waiting for `sealing-escrow`, then `rebuild` | `scripts/custody.py escrow-put` refuses a wrong key and writes nothing |
| S39.10 (#770) Idempotence and drift | Done | The gate and the nightly check run. The check opened [#918](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/918) for a changed TLS setting of prod and [#936](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/936) for a check that failed; both closed after good runs. The issue for a skipped night is a unit test |
| S39.11 (#771) Destroy and recreate | Waiting for `rebuild` | Every resource of the stack is protected, so only the server is wiped. An empty Cloudflare or Contabo account was not tried |
| S39.13 (#773) Disaster rebuild in 4 hours | Waiting for `disaster-rebuild` | Needs the databases of #905 and Kafka of #902 in test |
| S39.14 (#774) DNS and usage of the relay | Part | Records, guard and usage alert at 80 %, all off. Open: account, keys, a test mail that passes SPF, DKIM and DMARC |

## Found on the way

- **The nightly state backup of test fails since 25 December, and it is a false alarm** ([#937](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/937)):
  the scan took the lifetime of a login (`accessTokenLifetime`) for a secret. Fixed here, with tests. The backup itself was written and
  restored. The alarm shows that the alert of S39.6 works.
- Until the fix is on `main`, the job of test stays red, and the copy for the custodians would not run.

## Decisions of the owner

| # | Question | Recommendation |
| --- | --- | --- |
| 1 | Who are the two custodians? They can read every secret | The owner, and one more person with access to an offline disk |
| 2 | S38.7: must every platform change wait two weeks in test? | **No.** Only k3s and the data services; everything else through the switch of test |
| 3 | S36.14: a weekly copy of the prod backups on the test server? | **No.** An encrypted disk of the owner, with `backup_copy.py fetch`. The drills wipe the test server, and its token would open prod |
| 4 | S1.6, S38.8: may test restore data of prod? | **No**, except in a site loss. Use the backups of test for the drills |
| 5 | S39.5: Brevo as the mail relay, about 75 mails a day? | **Yes**, Mailjet if Brevo refuses the account. Both are free. The number is assumed |
| 6 | S38.10: is the 12-month term wanted soon? | Do the free tests first, and stay on the monthly term until all passed |
| 7 | When is the sitting for the drills 1 to 7 on test? | One quiet half day, after the bundle is on `main` |


