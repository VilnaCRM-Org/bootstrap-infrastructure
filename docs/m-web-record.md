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
refuse to run without `R2_ACCOUNT_ID`, and `pulumi login` fails without the R2 keys. A
preview without `R2_ACCOUNT_ID` uses an empty temporary backend.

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
  them with the first invoice: price per server, the UK region fee and any setup fee.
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
| P0 items outside M-WEB (S0.6, S21.6, S24.1, S25.6, S26.2 to S26.4, S28.5, S30.5, S31.5, S39.1, S39.5) | Open: owner and date for each before the P1 exit |

## Open prod

The three prod servers are ordered, imported and installed. Nothing is left to buy. Do
these steps in this order. "Preview" is the comment `/pulumi prod preview` on the open pull
request; "apply" is `/pulumi prod up` and the approval of `contabo-prod`. Stop when a
preview shows anything else.

| # | Step | The preview must show |
| --- | --- | --- |
| 0 | Create the backup buckets and locks of prod ([R2 buckets](r2-buckets.md)), apply. The program always declares them, so every later prod preview shows them until this is done. The lock of `key-escrow` has no end | 13 creates: 5 buckets, 5 lifecycles, 3 locks |
| 1 | Merge the prod values of the edge and the holding page (`platform/`), and check that both are Healthy | no Pulumi step |
| 2 | Set `edgeTls.enabled: true` in `Pulumi.main.yaml`, apply. The probe comes in step 5, because the names do not exist yet | 5 creates: 4 zone settings and 1 ruleset |
| 3 | Run `make state-backend-preview`; if it adds `Cache Settings`, run `make state-backend-up`. Set `edgeCache.enabled: true`, in test first, then in prod, and apply. Purge the cache of both zones and check test ([static 404s](cloudflare-edge-tls.md#static-404-cache-rule-issue-694)). Check prod right after the website serves there, because the holding page never sends `immutable`. The website chart refuses prod until the check of test is recorded | 1 create: `edge-cache-static-no-store` |
| 4 | Look for old `A`, `AAAA` or `CNAME` records of the apex, `www` and `app`. On 2026-12-23 none existed | no Pulumi step |
| 5 | Set `publicHosts.enabled: true`, apply. The three names then answer 404. Run the probe of [edge TLS](cloudflare-edge-tls.md) with `WAF=1` for the apex and `app` | 3 creates: `zt-dns-public-apex`, `-www`, `-app` |
| 6 | Set `publicHosts.serve: true`, apply. The holding page answers with 200 | 1 update: `zt-config-main-ingress` |
| 7 | Read the next run of `Contabo Site Probe`. It takes the new names from the stack file | no Pulumi step |

After step 0 ask for a second preview. It must show no change: a lock that Cloudflare reads
back in another form would show as an update, which the guard refuses.

To go back, set `serve: false` and apply. The names then answer 404 and DNS stays.
