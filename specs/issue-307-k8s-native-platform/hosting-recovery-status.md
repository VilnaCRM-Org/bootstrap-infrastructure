# Status of the hosting and recovery stories

State of 2026-12-26, for the branch `claude/epics-hosting-recovery`, which is built on
[#924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924). The stories are in [epics.md](epics.md). Everything new is **off**.
Nothing here ran against a real server, bucket or account.

- **Done**: every criterion is met, or closed by a [decision of the owner](#decisions-of-the-owner).
- **Part**: code, tests and runbook are here; a switch, an account or a decision of the owner is open.
- **Waiting for a drill**: everything is ready, and only the named drill of [Live drills](../../docs/runbooks/live-drills.md) is open.

| Story | State | What is there, and what is open |
| --- | --- | --- |
| S1.6 (#387) Test server in a second region | Done, by the server that exists | `rehearsal-1` runs in the United Kingdom, prod in the EU, and the cost ledger has it with its region fee. **No new server is needed.** The criterion for a sold-out region is closed by decision 8: the server was ordered by hand and imported. The snapshot of prod is not restored there on purpose (decision 4) |
| S1.12 (#393) Grow rule and no AWS | Part | Join and leave of a fourth server were tried in containers ([Grow rule](../../docs/runbooks/grow-rule.md)); a unit test shows the one new firewall peer. A new AWS resource is refused by the preview guard. The check of all files for the word is `scripts/close_out.py references` of [#922](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/922); **no pull-request check runs it yet** |
| S1.13 (#394) Rebuild from git and R2 | Part | Both ways were tried in containers. Open: `etcd-restore`, `rebuild`; the restore of the databases (`disaster-rebuild`) needs #905. No weekly copy of prod is on the test server (decision 3). A missing or wrong sealing key stops the first boot with exit code 3 (unit tests) |
| S1.14 (#395) State restore drill | Part | `scripts/custody.py`: nightly signed copy, check of age and signature with an alert, restore with one custodian key. Open: the second custodian, tokens, then the drill `state-restore` |
| S29.1 (#638) etcd snapshots | Done | The daily inventory was green on 22 to 25 December. The alert for a token without write access is a unit test and was never seen live, which decision 8 accepts |
| S29.4 (#641) Node loss in prod | Part | Runbook, probe, time and limit of 5 minutes are in the drill `node-loss`. Open: that drill, and the standby, which needs #905. Two servers at once are closed by decision 8 |
| S36.13 (#695) Locked buckets | Waiting for `backup-lock` | The locks are in the program and the guard refuses a shorter one. Cloudflare has no token that can only write; the lock protects the copies |
| S36.14 (#696) Second copy | Part | `scripts/backup_copy.py`, a workflow for etcd and a chart for the databases. Open: tokens, #905, an own locked bucket for the databases, the cleanup of old copies, the drill `locked-restore`. The weekly copy goes to an encrypted disk of the owner (decision 3) |
| S36.21 (#703), S36.24 (#706) Accounts and human access | Part | [Account baseline](../../docs/account-baseline.md): the list and a script that compares it. Open: the first run by the owner, and eight points that only a person can see |
| S38.4 (#752) Layout of the backups | Part | Each cluster has its own etcd token; the tokens of the other buckets come with their add-ons. Inventory green. Open: the drill `token-scope`. The alert for a missing base backup comes with #905 |
| S38.7 (#755) Test first, prod later | Part | Both clusters follow `main`. By decision 2 only k3s and the data services wait two weeks in test; any other platform change goes to test first through `values-test.yaml`. k3s has this order in its [runbook](../../docs/runbooks/k3s-upgrade.md). Open: the same order for the data services, with #905 and #902 |
| S38.10 (#758) First-week acceptance | Part | [Runbook](../../docs/runbooks/first-week-acceptance.md) and `scripts/node_acceptance.py`, which gives the verdict. Open: `acceptance-test`, three days of steal data, the disks of prod, load tests, `node-loss`, the restore of the databases |
| S38.12 (#760) No AWS, price scenarios | Part | The ledger prints the three scenarios, all below 125 USD. The check for AWS names is in #922 |
| S39.5 (#765) Mail relay | Part | [Mail relay](../../docs/mail-relay.md): comparison and port check. Brevo is chosen (decision 5). Open: account, port check from a server, expected number of mails |
| S39.9 (#769) Escrow of the sealing key | Part | `scripts/custody.py escrow-put` refuses a wrong key and writes nothing. Open: the name of the second custodian (decision 1), then `sealing-escrow` and `rebuild` |
| S39.10 (#770) Idempotence and drift | Done | The gate and the nightly check run. The check opened [#918](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/918) for a changed TLS setting of prod and [#936](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/936) for a check that failed; both closed after good runs. The issue for a skipped night is a unit test |
| S39.11 (#771) Destroy and recreate | Part | Every resource of the stack is protected, so only the server is wiped. Open: `rebuild`. The run on empty accounts is closed by decision 8 |
| S39.13 (#773) Disaster rebuild in 4 hours | Part | The drill `disaster-rebuild` needs the databases of #905 and Kafka of #902 in test |
| S39.14 (#774) DNS and usage of the relay | Part | Records, guard and usage alert at 80 %, all off. Open: account, keys, a test mail that passes SPF, DKIM and DMARC |

## Found on the way

- **The nightly state backup of test fails since 25 December, and it is a false alarm** ([#937](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/937)):
  the scan took the lifetime of a login (`accessTokenLifetime`) for a secret. Fixed here, with tests. The backup itself was written and
  restored. The alarm shows that the alert of S39.6 works.
- Until the fix is on `main`, the job of test stays red, and the copy for the custodians would not run.

## Decisions of the owner

The owner accepted every recommendation on 2026-12-26 ("use recommended options and best practice ways"). **Two answers are still missing:**
the name of the second custodian (1) and the date of the sitting (7).

| # | Question | Decision |
| --- | --- | --- |
| 1 | Who are the two custodians? They can read every secret | The owner, and one more person with access to an offline disk |
| 2 | S38.7: must every platform change wait two weeks in test? | **No.** Only k3s and the data services; everything else through the switch of test |
| 3 | S36.14: a weekly copy of the prod backups on the test server? | **No.** An encrypted disk of the owner, with `backup_copy.py fetch`. The drills wipe the test server, and its token would open prod |
| 4 | S1.6, S38.8: may test restore data of prod? | **No**, except in a site loss. Use the backups of test for the drills |
| 5 | S39.5: Brevo as the mail relay, about 75 mails a day? | **Yes**, Mailjet if Brevo refuses the account. Both are free. The number is assumed |
| 6 | S38.10: is the 12-month term wanted soon? | Do the free tests first, and stay on the monthly term until all passed. Until then the disk tests block nothing |
| 7 | When is the sitting for the drills 1 to 8 on test? | One quiet half day, after the bundle is on `main` |
| 8 | May four criteria be closed without a live proof? S1.6: a sold-out region stops the apply. S29.1: a seen alert for a token without write access. S29.4: two lost servers at once. S39.11: a run on empty accounts | **Yes.** No order is planned; the alert has a unit test; `etcd-restore` proves the restore, and the rejoin of the other servers was tried in containers; empty accounts would need new paid ones |

## Reviews

Three independent reviews (code, requirements, security) read the first commit `bc8a04f`. **All three failed it**; nothing was live. Fixed since:

- The proofs of the lock and of the token accept only HTTP 403 of R2, and print its reason. Before, a timeout passed as a proof.
- The copies of the state are **signed**, with the stack and the time. Before, anybody who can write the bucket could give a custodian a
  forged or an old state. The drill gives gpg and Pulumi no key of the copies. In an emergency, age does not count and bad objects are skipped.
- A bad object in the escrow, which can never be deleted, no longer hides the good one. `escrow-put` has a dry run.
- The guide asks if the output is right, and a failed command can be run again.
- `node-loss`, `break-glass`, `state-restore` and `locked-restore` are corrected; `locked-restore` uses only data of test. `token-scope` is new.
- A check in GitHub notices when the copy of the databases stops. An object over 5 GiB no longer fills the disk of the pod.
- A key of the mail relay with a line break can no longer reach a public issue.
- One bad stack no longer stops the copy of both. A manual run on a branch no longer closes the alert.
- Six stories were "waiting for a drill" although more was open.

A second round read `78f52e5` and found less: a key that works nowhere passed the new token test, an unreadable object still stopped the
emergency commands, one missing export stopped the copy of both stacks, and `node-loss` measured the first good answer and not the
recovery. All are fixed, each with a test.

A third look at `9146188`: **code and security pass with conditions**. Requirements: the content passes with conditions, but **the formal gate
stayed failed because no decision of the owner was recorded**. The decisions are recorded since 2026-12-26; the gate was not run again. The last small findings (the name of the copy that an emergency command took, and
a test for the time of `node-loss`) are fixed in `f878da2`, which the reviewers did not read again. The commit after it changes only documents.

### Checks

Run in the container on the last code, without Docker Compose:

| Check | Result |
| --- | --- |
| Unit tests | 7,644 passed, 1 failed: `test_cleanup_does_not_fail_when_helm_was_never_installed` finds no `rm` in this container, and fails on `main` here too |
| `tests/pulumi` | 60 passed |
| Coverage of `custody`, `backup_copy`, `r2_objects`, `live_drill`, `mail_relay` | 100 %, with branches |
| ruff, ty, actionlint, bandit, import contracts, deptry, gitleaks | no finding |
| `helm unittest charts/backup-copy` | 7 passed |
| Trial with a local S3 server, real Pulumi, gpg and `age` | copy, restore, custody and escrow worked |

**Not run:** the `make` targets through Docker Compose, mutation tests, a real preview, and everything live. The local S3 server has no object
lock, so **the answer of R2 for a locked object is still unknown**. If it is not HTTP 403, `backup-lock` fails and the script needs a change.

### For the merge

- `docs/kube-access.md` is on `main` and not here. Merge `main` before the drills `break-glass` and `rebuild`, then link the page in
  `live-drills.json` and correct the last sentence of the [runbook inventory](../../docs/runbooks/README.md).
- [#924](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/924) itself has conflicts with `main`.

### Conditions

Left open on purpose:

- **One locked bucket for etcd and databases.** The token of the pod could read the etcd copies. An own bucket is a condition of the switch in
  [Backup copy](../../docs/backup-copy.md), because it changes the bucket layout of prod.
- **SPF and DMARC** ([Mail relay](../../docs/mail-relay.md)): SPF also allows the shared senders of Brevo, and DMARC starts with `none`. S39.14 asks for SPF.
  Accepted by the owner on 2026-12-26 with decision 5; the change to `quarantine` after two good weeks belongs to it.


