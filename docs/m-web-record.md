# M-WEB record: human steps, cost and opening prod

Record for S0.7 (#375), S30.4 (#649), S30.6 (#651), S38.2 (#750) and S39.2 (#762).
State of 2026-12-23. A field without evidence says "to be recorded by the owner".
Secrets are named, never shown.

## Human steps H1 to H8

These are the only steps that a person must do.

| # | Step | Person | Why a person | Date and evidence |
| --- | --- | --- | --- | --- |
| H1 | Contabo account, payment, identity checks, API credentials | Owner (Kravalg) | Payment and identity | Done. The organization secrets `CONTABO_*` date from 2026-12-17 |
| H2 | Cloudflare account, payment for R2, Zero Trust Free | Owner (Kravalg) | Payment and terms | Done. R2 since 2026-12-17, Zero Trust on 2026-12-21 |
| H3 | Root credentials of the pipeline and the state | Owner (Kravalg) | A root credential cannot create itself | Done 2026-12-20. The state is in Cloudflare R2, so no Pulumi Cloud account or token exists. The passphrase and the R2 keys come from `pulumi/state-backend` |
| H4 | Name servers of `vilnacrm.com` and `vilnacrmtest.com` | Owner (Kravalg) | The registrar is outside the pipeline | Done. On 2026-12-23 both zones answer from Cloudflare with a DS record. The day of the move is to be recorded by the owner |
| H5 | Approval of each apply | Owner (Kravalg) | An apply can order paid servers | Each run lists it, for example [run 50949019224](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50949019224) for prod |
| H6 | Account of the mail relay | Maintainer | Account creation | Open. Nothing in M-WEB sends mail |
| H7 | The custodian and the key | Kravalg | Key custody | The owner alone ([decision of 2026-12-27](../specs/issue-307-k8s-native-platform/owner-decisions.md#one-custodian)). Open: the table in [cluster secrets](cluster-secrets.md) waits for the places of the copies and the dates |
| H8 | Permissions of the organization GitHub App | Organization owner | Consent of an owner | The secrets `VILNACRM_APP_ID` and `VILNACRM_APP_PRIVATE_KEY` date from 2026-12-20 and 2026-12-22. The consent date is to be recorded by the owner |

Without the state credentials nothing changes: `/pulumi ... up` and `Contabo State Backup`
refuse to run without `R2_ACCOUNT_ID`, and `contabo_stack.py preflight` stops a preview or
an `up` with an empty input and names its step, H1, H2 or H3. A preview without
`R2_ACCOUNT_ID` uses an empty temporary backend and needs only H1.

H4 has its own gate (S39.3): `contabo_stack.py delegation` stops a preview or an `up`
before Pulumi starts, unless public DNS gives only Cloudflare name servers for the zone of
the stack. It needs no token. It proves the delegation, not the status that Cloudflare keeps
for the zone: that needs a zone permission which the preview token must not have.

## Cost

`uv run python scripts/contabo_cost_ledger.py` prints the ledger from
`pulumi/clusters/cost-ledger.json`. It fails when a scenario is over 125 USD a month, or
when the stack files declare another number of servers.

| Scenario | EUR with VAT | USD with VAT |
| --- | --- | --- |
| Monthly term, as ordered (17.00 EUR a server) | 86.86 | 93.22 |
| 12-month term (14.90 EUR a server) | 76.78 | 82.40 |
| Monthly term at 1.30 USD per EUR | 86.86 | 112.91 |

- The owner read the prices on the Contabo order page on 2026-12-16
  ([#649](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/649)), before
  VAT: 15.50 EUR a month plus 1.50 EUR for 150 GB NVMe is 17.00 EUR a server. The 12-month
  term is 13.40 EUR plus 1.50 EUR. The setup fee is 0 EUR.
- Prices before VAT as displayed, and the crossed-out price beside them:

  | Item | Displayed | Crossed out |
  | --- | --- | --- |
  | Cloud VPS 8, 1 month (ordered) | 15.50 EUR a month | none |
  | Cloud VPS 8, 12 months | 13.40 EUR a month | 15.50 EUR |
  | Cloud VPS 8, 24 months | 12.70 EUR a month | 15.50 EUR |
  | 150 GB NVMe | 1.50 EUR a month | none |
  | Region United Kingdom | 3.25 EUR a month | not recorded |
  | Setup fee, every term | 0 EUR | none |

- The sum has 4 servers, 3.25 EUR for the UK region of the rehearsal server, 1.13 EUR for
  about 100 GB on R2 (a planning value) and 20 percent VAT.
- The rate is the ECB reference rate of 2026-12-15, 1.0733 USD per EUR, chosen by the owner.
- No invoice is recorded yet. The owner compares these prices with the first one. The
  field `invoiceDate` under `prices` in the ledger stays empty until then.
- D3 is (b), previews in the shared cluster (ADR-28). D1 was (a), a list of AWS services (ADR-36). It has no
  effect any more, because no AWS service is used.
- The memory figures behind the choice of server are planning values as well (S30.5).
- All servers run on the monthly term. The owner confirms it on the order page.

## M-WEB gate

| Item | Decision or state |
| --- | --- |
| Edge | Traefik ([edge](edge.md)), decided by the owner |
| Nodes | 3 Cloud VPS 8 NVMe for `main`, 1 VPS in the UK for `rehearsal` |
| Provider guards | `scripts/contabo_preapply_guard.py` ([Contabo provider](contabo-provider.md)) |
| State home | Cloudflare R2 with a passphrase ([state backend](state-backend.md)). It replaces the Pulumi Cloud plan of ADR-49 (owner, 2026-12-17) |
| Cost | Under the cap in all three scenarios |
| Data | Every service starts empty |
| Host placement (R53) | Open: ask Contabo support whether the three servers are on different hosts |
| Size of E19 (website) | 32 engineer-days in 14 stories, from the plan. The owner keeps the scope and launches without the sign-up form |

### Stories that are open at the launch

The owner accepted on 2026-12-23 that the first serve in prod starts while these 28 stories
are open ([decision](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805)).
They are finished after the launch: the [closing record](m-web-closing.md) says for 24 of them what is proven and
what is missing. The other four, S8.7, S8.8, S9.9 and S19.5, are followed in their issues. The list is that of the decision: the issues of S36.9, S38.1
and S38.3 were already closed on GitHub before it. The decision covers no merge, no approval of an
environment and no apply.

| What is open | Stories |
| --- | --- |
| The launch itself closes it | [S1.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/385), [S3.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/416), [S8.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/463), [S8.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/464), [S9.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/476), [S19.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/584), [S36.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/691) |
| A record, a decision or a drill is missing | [S0.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/370), [S0.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375), [S1.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/384), [S1.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/388), [S1.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/390), [S1.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/392), [S3.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/407), [S3.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/408), [S37.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/728), [S38.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/750), [S38.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/751), [S39.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/762), [S39.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/767), [S39.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/772) |
| Code or evidence is missing | [S3.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/413), [S30.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/649), [S30.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/651), [S38.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/749), [S39.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/763), [S39.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/766), [S39.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/768) |

The same decision changes four stories; the text is in
[the epics](../specs/issue-307-k8s-native-platform/epics.md):

- **Dropped:** in S39.8 the workflow of another repository that reads a secret, and in S30.6
  the budget alert email.
- **Moved:** from S37.2 the extra GitHub Apps and the audit-log alert to the later work of E37,
  and from S39.7 the proof from empty accounts to S39.11.

### P0 items outside M-WEB

The website does not need them. Each needs an owner and a date before the P1 exit. All
twelve issues are open on 2026-12-23.

| Story | Issue | Subject | Owner | Date |
| --- | --- | --- | --- | --- |
| S0.6 | #374 | Issue and pull request clean-up | to be recorded by the owner | to be recorded by the owner |
| S21.6 | #601 | E21 spike report and estimates | to be recorded by the owner | to be recorded by the owner |
| S24.1 | #612 | arm64 check of every base image | to be recorded by the owner | to be recorded by the owner |
| S25.6 | #622 | E25 spike record | to be recorded by the owner | to be recorded by the owner |
| S26.2 | #624 | agentgateway matrix | to be recorded by the owner | to be recorded by the owner |
| S26.3 | #625 | Traefik matrix | to be recorded by the owner | to be recorded by the owner |
| S26.4 | #626 | Envoy Gateway matrix | to be recorded by the owner | to be recorded by the owner |
| S28.5 | #637 | E28 spike record | to be recorded by the owner | to be recorded by the owner |
| S30.5 | #650 | Platform memory measurement | to be recorded by the owner | to be recorded by the owner |
| S31.5 | #656 | E31 decision record | Barman ([decision](../specs/issue-307-k8s-native-platform/owner-decisions.md#backups-of-the-databases)) | Kravalg, 2026-12-27 |
| S39.1 | #761 | Register of old ids and AWS sweep | to be recorded by the owner | to be recorded by the owner |
| S39.5 | #765 | Mail relay and outbound port check, with the commands in [Mail relay](mail-relay.md#record) | to be recorded by the owner | to be recorded by the owner |

## Open prod

The three prod servers are ordered, imported and installed. Nothing is left to buy. The
website is open since 2026-12-23. The steps, their order and the way back are in [Website launch](website-launch.md).
