# Mail relay

Issues [#765](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/765) (S39.5) and
[#774](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/774) (S39.14). `user-service` sends its mails
(confirmation, password reset) through an SMTP relay on a free plan (ADR-50).

**State on 2026-12-29:** the owner has a Brevo account with the domain `vilnacrm.com`. The DNS records of prod are switched
on in `Pulumi.main.yaml` and were applied on 2026-12-27 ([985](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/985)). The SMTP key is sealed, but `user-service` does not use it yet. Test
sends no real mail: its mails end in the mail catcher.

| Part | Where |
| --- | --- |
| DNS records (SPF, domain code, two DKIM, DMARC) | `contabo-clusters:mail` in `pulumi/clusters/Pulumi.*.yaml`; on for prod, off for test |
| Checks of the ports, of a received mail and of the daily use | `scripts/mail_relay.py` |
| Alert at 80 % of the daily limit | `.github/workflows/mail-relay-usage.yml`, off without a repository variable |

## Choice

**Brevo, with Mailjet as the fallback.** Brevo has the highest daily limit of the free plans, and port 587 is already
open for pods with external egress (`platform/tenancy/values.yaml`, ports 443 and 587).

The figures come from **search extracts of the vendors' own pages, read on 2026-12-25**. The pages themselves could not
be opened from the working session. Check them on the pricing page at sign-up.

| Relay | Free plan | Over the limit | SMTP host and ports | Sources |
| --- | --- | --- | --- | --- |
| **Brevo** | **300 a day** | up to 1,000 mails wait, later ones are lost | `smtp-relay.brevo.com`: 587, 2525, 465 (TLS) | [limits](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan), [SMTP](https://www.brevo.com/free-smtp-server), [ports](https://www.brevo.com/es/ai/agents-smtp-relay/) |
| **Mailjet** (fallback) | 200 a day, 6,000 a month | mails wait at most 3 days | `in-v3.mailjet.com`: 587, 465, 25, 2525 | [limits](https://documentation.mailjet.com/hc/en-us/articles/19154256993051-Understanding-Mailjet-Free-Plan-Limits), [SMTP](https://www.mailjet.com/fr/produits/email-api/relais-smtp/) |
| SMTP2GO | 200 a day, 1,000 a month | waits (day), refused (month) | `mail.smtp2go.com`: 2525, 8025, 587, 80, 25, 465, 8465, 443 | [plan](https://support.smtp2go.com/hc/en-gb/articles/223087947-Free-Plan), [ports](https://support.smtp2go.com/hc/en-gb/articles/12922807451289-Migrating-to-SMTP2GO-FAQ) |
| Resend | 100 a day, 3,000 a month | refused (429) | `smtp.resend.com`: 25, 465, 587, 2465, 2587 | [limits](https://resend.com/docs/knowledge-base/account-quotas-and-limits), [ports](https://resend.com/migrate/sendgrid) |
| MailerSend | 100 a day, 500 a month | not read | not read | [plan](https://www.mailersend.com/help/plans-features-and-limits) |

Not settled by the extracts:

- Brevo puts a ["Sent with Brevo" sticker](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan)
  on every mail of the free plan.
- Brevo must approve the account before it sends. How long that takes is not known.
- Contabo says that it
  [restricts no port by default](https://help.contabo.com/en/support/solutions/articles/103000406861/). Nothing official
  was found about outgoing mail ports, so the check in step 1 decides.

### Volume and margin

No document or measurement gives the number of mails, and prod has no users of `user-service` yet. **The number below is
an assumption that the owner confirms:** 50 new accounts and 25 password resets a day, one mail each.

| | Mails a day | Part of 300 |
| --- | --- | --- |
| Assumed use | 75 | 25 % |
| Margin | 225 | 75 % |
| Alert | 240 | 80 % |

The same 75 mails are 38 % of the daily limit of Mailjet, and about 2,300 a month of its 6,000.

## Owner steps

Do all of it on the test cluster first (`vilnacrmtest.com`, `Pulumi.rehearsal.yaml`), then on prod (`vilnacrm.com`,
`Pulumi.main.yaml`). If both use one Brevo account, they share the 300 mails.

### 1. Check the ports from a server

It sends no mail and needs no account. Run it in a clean checkout, with `IMAGE` from
[Upgrade k3s](runbooks/k3s-upgrade.md#2-upgrade-one-server):

```bash
kubectl debug node/<node> --quiet -i --image="$IMAGE" -- python3 - ports < scripts/mail_relay.py
```

Each port prints `open, TLS good` or `FAIL`. Write the output and the date in the
[record](#record), then remove the pod:

```bash
kubectl get pods -o name | grep '^pod/node-debugger-' | xargs -r kubectl delete
```

This is the network of the server, not of a pod. If 587 fails and 2525 or 465 is open, use that port and add it to
`external` in `platform/tenancy/values.yaml`. If all fail, check the fallback with `--host in-v3.mailjet.com`.

### 2. Sign up and create the DNS records

1. Create the free Brevo account and add the domain. Choose the DKIM setup with **two CNAME records**.
2. Look in Cloudflare for an SPF record (`v=spf1`) on the domain and a record `_dmarc`. A domain may have only **one** of
   each. If there is one, stop: merge the values first, the program would add a second one.
3. Put the public values of the Brevo page into `contabo-clusters:mail`: the `brevo-code:…` text, the targets of
   `brevo1._domainkey` and `brevo2._domainkey`, and `enabled: true`. Keep `dmarc: none` at first. Change the
   unit test `test_mail_is_on_in_the_committed_stack_of_prod_only` in the same pull request.
4. Compare the SPF text of the program with the Brevo page. `v=spf1 include:spf.brevo.com ~all` follows an
   [example of Brevo](https://help.brevo.com/hc/en-us/articles/4414335084434-Merge-multiple-SPF-records). Brevo says that
   mails from its shared addresses need no SPF record of the domain, because its own return path passes SPF.
5. Merge and apply as in [Contabo provider](contabo-provider.md). The guard accepts exactly these five records and still
   refuses every other record that is not a tunnel. The next preview must show no change.
6. CNAME flattening for all records must be off in Cloudflare, else DKIM fails. Then verify the domain in Brevo.

### 3. Seal the key

The **SMTP key** of Brevo is not the API key. It goes into the value `MAILER_DSN` of `user-service`:
`smtp://<login>:<SMTP key>@smtp-relay.brevo.com:587`, with special characters percent-encoded. Seal it as in
[Platform tree](platform-tree.md) and never put it in a file. The namespace and the Secret name are those of the
service release:

```bash
kubeseal --raw --scope strict --namespace <namespace> --name <secret> --cert sealing-test.crt --from-file=/dev/stdin
```

The output is not a secret. Commit it in the deploy files of `user-service`. Its pods need `egress.external` in
[the service chart](vilna-service-chart.md).

### 4. Prove a mail

Let `user-service` in test send a mail to a mailbox that you can read. Save the received mail with all headers ("Show
original") and check it. `--server` is the first word after the topmost `Authentication-Results:`:

```bash
python3 scripts/mail_relay.py headers --server mx.google.com --domain vilnacrmtest.com mail.eml
```

It must print `PASS`: SPF, DKIM and DMARC passed. Delete the file, it holds an address. After two good weeks change
`dmarc` to `quarantine`.

### 5. Turn on the alert

1. Create the GitHub environment `mail-relay` and allow only the branch `main`.
2. Add the environment secret `MAIL_RELAY_API_KEY`, an **API key** of Brevo. If Brevo limits API keys to known IP
   addresses, that must be off, because GitHub runners have no fixed address.
3. Set the repository variable `MAIL_RELAY_USAGE_ENABLED` to `true` and start **Mail Relay Usage** once. Compare its number
   with the Brevo page: that the field `requests` counts every mail of the limit was not checked with a real account.

It runs five times a day. A fast rise between two runs is seen late.

## When the alert opens

The issue names the use of the day and the fallback. An error in it means that the check could not run.

1. Look in Brevo for what sent the mails. A loop or an attack is stopped at `user-service`, not with more mails.
2. For real growth, change to the fallback: sign up at Mailjet, add its DNS records, seal a new `MAILER_DSN` and repeat
   steps 1 to 4. The program and the guard know only the Brevo records, so this needs a pull request first.
   Sign up early: a new account may need an approval.

**Way back.** Commit the old sealed `MAILER_DSN`. Leave the Brevo records and keep `enabled: true`: they do no harm. After
an apply, `enabled: false` makes the program delete them, and the guard refuses every preview with a delete. To stop the
alert, delete the repository variable.

## Record

| Check | Date | Result | Link |
| --- | --- | --- | --- |
| Port 587 with a login, from the computer of the owner, not from a server | 2026-12-28 | good | |
| Ports from a test server | open | | |
| Ports from a prod server | open | | |
| Plan figures at sign-up | open | | |
| Assumed volume confirmed | open | | |
| Test mail passed SPF, DKIM and DMARC | open | | |
| Alert started once | open | | |
