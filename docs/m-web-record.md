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
| H7 | Two custodians and their keys | Custodians | Key custody | Open. The table in [cluster secrets](cluster-secrets.md) waits for names and dates |
| H8 | Permissions of the organization GitHub App | Organization owner | Consent of an owner | The App secrets date from 2026-12-20 and 2026-12-22. The consent date is to be recorded by the owner |

Without the state credentials nothing changes: `/pulumi ... up` and `Contabo State Backup`
refuse to run without `R2_ACCOUNT_ID`, and `contabo_stack.py preflight` stops a preview or
an `up` with an empty input and names its step, H1, H2 or H3. A preview without
`R2_ACCOUNT_ID` uses an empty temporary backend and needs only H1.

## Cost

`uv run python scripts/contabo_cost_ledger.py` prints the ledger from
`pulumi/clusters/cost-ledger.json`. It fails when a scenario is over 125 USD a month, or
when the stack files declare another number of servers.

| Scenario | EUR with VAT | USD with VAT |
| --- | --- | --- |
| Displayed prices (12.70 EUR a server) | 68.32 | 81.30 |
| Crossed-out monthly prices (15.50 EUR a server) | 81.76 | 97.29 |
| Crossed-out prices at 1.30 USD per EUR | 81.76 | 106.28 |

- The sum has 4 servers, 1.13 EUR for about 100 GB on R2, a region fee of 5 EUR and
  20 percent VAT. The working rate is 1.19 USD per EUR.
- The prices are the planning values of the strategy, section 10.2. The owner compares
  them with the first invoice: price per server, the UK region fee and any setup fee. The
  fields `invoiceDate` and `setupFeeEur` under `prices` in the ledger are empty until then.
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
| S31.5 | #656 | E31 decision record | to be recorded by the owner | to be recorded by the owner |
| S39.1 | #761 | Register of old ids and AWS sweep | to be recorded by the owner | to be recorded by the owner |
| S39.5 | #765 | Mail relay and outbound port check | to be recorded by the owner | to be recorded by the owner |

## Open prod

The three prod servers are ordered, imported and installed. Nothing is left to buy. The
steps, their order and the way back are in [Website launch](website-launch.md).
