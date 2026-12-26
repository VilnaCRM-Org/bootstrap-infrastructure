# Cloudflare audit check

`.github/workflows/cloudflare-audit.yml` reads the audit log of our Cloudflare account every hour and opens an issue for what
could harm us: story S36.22 (#704). **It is off**, needs a token of the owner, and was never run against the real account.

| Event | Issue |
| --- | --- |
| An API token or key is made, changed or deleted | yes |
| A member or a role changes | yes |
| A DNS record changes | yes |
| An R2 bucket, its lock or its policy changes | yes |
| Any other change, also of a product that the script does not know | yes, as `other` |
| Any call that Cloudflare refused, also a read: somebody tries a token | yes |
| A read that worked | no |

Changes by our own pipeline are reported too. To leave them out would hide a stolen token of that pipeline, and it applies
rarely.

**The issue is public.** It has the time, the kind, the action and the id of each event, and nothing else: no name, no e-mail or
IP address, no host. The words come from fixed lists in `scripts/cloudflare_audit.py`. The issue is assigned to `@Kravalg`, so
GitHub sends the e-mail that the story asks for.

Failed backups are the other half of the story. The alerts `DatabaseBackupFailed` and `DatabaseBackupTooOld` come with
[pull request 905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905), and `R2 Backup Inventory` looks at the
buckets from outside every day.

## An event that nobody knows

1. In the Cloudflare dashboard open Manage Account, Audit Log. Look for the time and the id. It shows who, from where and with
   which token.
2. A pipeline of ours did it: the time fits a run of `Contabo Pulumi`. Write that into the issue and close it.
3. **Nobody knows it: treat the credential as stolen.** Delete that token at once, or remove the member and end the sessions. Do
   not wait for the cause.
4. Put back what was changed. DNS, Tunnel and Access are in `pulumi/clusters`: run `Contabo Drift`, and apply the difference
   with a reviewed plan. For a bucket see [R2 buckets](r2-buckets.md).
5. Make new tokens for everything that the credential could read ([tokens](cloudflare-access.md#tokens)).

**The issue says that the log was not read to its end:** somebody made more than 30,000 calls in 26 hours, or Cloudflare was slow or
stopped answering. This can be an attempt to hide a change, so read the whole log in the dashboard. The issue comes back every hour until
the log is short enough.

A refused call that comes again and again is usually a token of ours that has run out.

## Switch on

All by the owner:

1. Create an API token with only the permission to **read** the audit logs of the account. The dashboard names it; the
   documentation of Cloudflare could not be read when this was written, so check the name. No other permission, and an end date.
2. In the repository create the environment `cloudflare-audit`, without a reviewer, with the only deployment branch `main`, and
   without a bypass for administrators. The workflow stops before it uses the token when this is not so.
   Store the token there as the environment secret `CLOUDFLARE_AUDIT_READ_TOKEN`.
3. Set the repository variable `CLOUDFLARE_AUDIT_ENABLED` to `true`. `R2_ACCOUNT_ID` exists already.
4. Start the workflow by hand. **Check the format:** the log line says how many events were read and kept. Then change a harmless
   DNS record of test in the dashboard, and start it again: the issue must call it `DNS record`. When it says `other`, the names
   of the products differ from the rules; correct `KINDS`.
5. Look whether the e-mail arrives. GitHub sends it only when your notification settings have e-mail for assigned issues.

A run looks 26 hours back, and an event is reported once; one whose id has an unknown form is reported every hour. A run that fails opens an issue through `Nightly Failure Alert`. GitHub
may start a scheduled run late, and it stops all schedules after 60 days without a commit.

## Tests

`uv run pytest tests/unit/test_cloudflare_audit.py` replays the events of `tests/fixtures/cloudflare/audit.json`. They are made
up in the format of the official Python SDK of Cloudflare (`cloudflare` 5.11.0, `AuditListResponse`), not recorded.
