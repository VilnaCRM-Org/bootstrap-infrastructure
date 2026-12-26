# Account baseline

Issues [#703](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/703) and
[#706](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/706) (S36.21, S36.24). Which second factors, rules and tokens the
accounts at GitHub, Cloudflare and Contabo must have. The list is `pulumi/clusters/account-baseline.json`; `scripts/account_baseline.py`
compares it with the live accounts. The check only reads and costs nothing. Owner: `@Kravalg`. It was **never run** against the live
accounts, and no manual item has a date, so the first run fails until somebody does the first review.

There is no Pulumi Cloud account: the state is in Cloudflare R2 ([State backend](state-backend.md)). AWS runs nothing. The missing
GuardDuty, Security Hub and AWS Config (PM-199 to PM-201) are accepted exceptions in the
[parity matrix](../specs/issue-307-k8s-native-platform/parity-matrix.md); they are closed when the owner signs S0.13.

## Print the list

No credential is needed:

```bash
uv run python scripts/account_baseline.py list
```

## Quarterly review

Do it in the first week of January, April, July and October, and after every change of a person or a token. It takes about 30 minutes.

1. Log in to `gh` as an **owner** of the organization. Without that right GitHub hides the answers, and the check fails. If the first line
   of the result is `not readable`, add the right to read the organization:

   ```bash
   gh auth refresh -h github.com -s read:org
   ```

2. In the Cloudflare dashboard create an **account-owned** token named exactly `vilnacrm-account-baseline`, with *Account API Tokens Read*
   and *Account Settings Read* and an end date of tomorrow. These two names were not tested. On `HTTP 403` do not choose a wider
   right by guess: look the name up in the Cloudflare documentation and change `temporaryTokens` in the list by pull request.
3. Store it. The command asks for the value, so it is not in the shell history:

   ```bash
   secret-tool store --label="VilnaCRM account baseline" service vilnacrm account cloudflare-baseline
   ```

4. Run the check:

   ```bash
   CLOUDFLARE_API_TOKEN="$(secret-tool lookup service vilnacrm account cloudflare-baseline)" uv run python scripts/account_baseline.py verify
   ```

5. Do the items under *Checked by a person* of the printed list. For each one that is right, write today's date into `checked`
   (`"2027-01-04"`). An item without a date, or older than 90 days, fails.
6. Revoke the token in the dashboard and remove it here:

   ```bash
   secret-tool clear service vilnacrm account cloudflare-baseline
   ```

7. Open a pull request with the new dates, and put the output of `verify` into it. It holds names, scopes and GitHub logins, never a
   value.

Exit code 0 means no finding, 1 means findings. Something that cannot be read is a finding too.

## What the script checks

| Account | Check |
| --- | --- |
| GitHub | The organization requires two-factor login; no member and no outside collaborator is without it |
| GitHub | The ruleset `main` is active, has all listed rules, 2 approvals and the code owner, and only the listed user may skip it |
| GitHub | Only `@Kravalg` or `@dmytrocraft` can approve `contabo-test` and `contabo-prod` |
| Cloudflare | Every member has two-factor login. A member is shown by the place in the list, not by address |
| Cloudflare | The account tokens are exactly those of the list, each with exactly its permission groups and its account, zone or bucket |

A unit test holds the token table equal to `pulumi/state-backend/__main__.py`, so change both in one pull request.
[R2 buckets](r2-buckets.md) says what each token is for.

## What a machine cannot check

- Contabo: its API has no answer for the two-factor login or for its users.
- Tokens that belong to a person: Cloudflare user tokens, the global API key and GitHub personal access tokens.
- That a sign-in without the second factor is really refused (S36.24): try it in a private window, and stop at the question for the code.
- If a change in the audit log was meant, and if the recovery codes are where they should be.

## Findings

| Finding | Do |
| --- | --- |
| `is not on the list` | Find out who made the token and what uses it (audit log). If nobody knows it, revoke it |
| `has more than the list` | Put the rights back with `make state-backend-up` ([State backend](state-backend.md)), or widen the list and the program in a reviewed pull request |
| `lacks` or `is missing` | The next plan or backup will fail. Do the way back below |
| `has no two-factor login` | Ask the person to turn it on. If they do not, remove them from the account |
| `not readable` | Wrong login or too few rights. It is not a pass |

## Way back for a removed token

Cloudflare never shows the value of a token again, so a removed token is always replaced by a new one.

- **A token of the list:** make it again with `make state-backend-up`, as in [State backend](state-backend.md), and store the new value in the
  GitHub secrets as in [GitHub Actions secrets](github-actions-secrets.md). Until then plans, applies or etcd backups fail; the sites keep running.
- **A token that was not on the list:** first add it to the program and the list by pull request, with the smallest rights, and then make it.
- **Two-factor login:** never turn the requirement off to let somebody in. An owner uses the recovery codes.
