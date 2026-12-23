# M-WEB closing record

What proves the 24 stories that this record covers, and what is still missing. State of 2026-12-23, 23:58
(Asia/Tbilisi), after the website opened in prod. A story is closed only when every criterion has evidence, belongs
to another story, or was changed by the owner. **A unit test proves code. It does not prove a drill.**

The full criteria are in [the epics](../specs/issue-307-k8s-native-platform/epics.md). The scope decision of the owner is
[here](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805).

## Evidence of 2026-12-23

Collected from outside, by a computer that is not a WireGuard peer. Times are in UTC.

| Check | Time | Result |
| --- | --- | --- |
| `make contabo-network-check` | 19:56:00 | 85.190.234.133, 185.177.116.94, 212.90.121.155 and 217.76.61.160: TCP 22, 80, 443, 2379, 2380, 6443, 9100, 10249 and 10250 all filtered. Nothing open, closed or in error |
| `make edge-tls-probe HOST=<host> WAF=1` for `vilnacrm.com` and `www` | 19:56:15 | Redirect 301 to HTTPS, TLS 1.1 refused, TLS 1.2 with `h2`, WAF probe 403 by Cloudflare |
| `make edge-tls-probe HOST=app.vilnacrm.com` | 19:56:16 | The same, without the WAF probe |
| One request without a login to each public hostname | 19:56:31 | `status.vilnacrmtest.com`, `kube-main-1` to `-3` and `kube-rehearsal-1`: 302 to the Cloudflare Access login. The apex, `www` and `app` of both zones: 200. `flags`, `api`, `argocd` and `grafana` of `vilnacrm.com`, and `argocd` and `grafana` of `vilnacrmtest.com`: no DNS record |
| The zone gate (`check_delegation`) | 19:56:17 | Accepts `vilnacrm.com` and `vilnacrmtest.com`. Refuses `iana.org`, which is not on Cloudflare, with the message of H4 |
| Logs of the applies [51353443808][r1], [51389766947][r2], [51415048888][r3] and [51417762817][r4] | 19:57 | About 21,000 lines. `gitleaks` and a search for eight kinds of secrets: 0 findings |

[r1]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51353443808
[r2]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51389766947
[r3]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51415048888
[r4]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51417762817

## Stories

"Ready" means: it can be closed when this record is merged. The numbers name the [owner steps](#owner-steps).

| Story | Proven | Still missing |
| --- | --- | --- |
| S30.4 | Prices, fee and rate read by the owner ([#649](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/649)); a total over 125 USD is flagged by the script | **Ready** |
| S30.6 | Three scenarios under the cap; lines and decisions in the ledger; memory marked as planning values | **Ready** |
| S1.3 | No port answers on the four addresses | Packet capture (17). From outside nobody can see which of the two filters dropped a packet (9) |
| S1.4 | No plaintext secret in the state: [run 51386013026](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51386013026); H1 to H3 have an owner and a date | List of the token grants (12) |
| S1.7 | Number and product of the servers are checked before every `up`. The node drill belongs to S29.4 | Term of the orders (3), answer about the hosts (11) |
| S1.9 | The two clusters have different keys | Custodians and fingerprints (14), then a secret that opens after a rebuild and not in another namespace (18). So far only tests in k3d with a throwaway key |
| S1.11 | `Contabo Site Probe` probes each hostname that `main` lists | A run after the public hosts of prod are on `main` (Claude). Stop of one connector (16) |
| S3.1 | Public hosts answer through Cloudflare, 80 and 443 of the nodes do not. The rule for two replicas has negative tests | The edge does not overwrite the client address from `CF-Connecting-IP` ([Edge](edge.md#client-address)) (8) |
| S3.2 | Redirect to HTTPS, live. TLS floor and invalid headers only in k3d and kind | No certificate by DNS-01 was issued, and no solver token exists (18) |
| S3.7 | Cloudflare answers for the apex, `www` and `app` in both zones. The program knows `api` and `shadow-api` | Records of `api`, `flags` and `shadow-api`, and the holding page on the apex and `www` (5, 6). Client probe while a node is stopped (16) |
| S3.10 | No admin page or kube API without a login | `flags` has no record, so it gives no answer instead of an error (5). The other criteria name S9.6 |
| S36.9 | Redirect, TLS floor and WAF, live on prod. The origin part is in S3.2 | The probe never failed with the ruleset off, because Cloudflare runs these rules on every free zone (7) |
| S38.1 | Pin guard before every `up`. The signature is optional (owner, 2026-12-20) | The five issues and the change of the reinstall fields were not tried on a scratch server (9) |
| S38.2 | One order on the monthly term is recorded | Grants (12), term of the other orders (3) |
| S38.3 | Access refuses a user without a policy: test of the owner, 2026-12-22 ([#751](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/751)) | Stop of one connector (16), VNC drill (15). The issue is closed already |
| S39.2 | H1 to H8 are listed once. A missing input stops the run and names its step (test). `contabo-prod` has a required reviewer; it takes the place of `infra-main`. No secret in the logs | Day of H4, date of H8, persons for H6 and H7 (1) |
| S39.3 | The gate stops a run for a zone that is not on Cloudflare | Day of the move and the DS record (1, 2). The gate does not print the two name servers, and the zones were made by hand (9) |
| S39.6 | Daily export with a restore check. Runs of 21, 22 and 23 December are good | The copy goes to GitHub, not to R2, and no custodian key exists (14). Refused deletion (19). The alert has never fired (9) |
| S39.7 | An apply waits for the reviewer. Outputs hold no secret. The preview after both applies of the launch was empty | A rejected approval (13). Repeat after a failed paid create, and the refusal of an orphan, exist only as tests (9) |
| S39.8 | No secret in the logs. The program writes no root credential (test) | The old GitHub stacks were not imported (10) |
| S39.12 | `app` serves the holding page. The dates of the first serve are recorded | The website took the apex and `www` first (6). Pipeline time (S39.11) and planned dates (4) |
| S0.2 | `vilna-release` has exactly contents, pull requests and issues write, and metadata read | It has no statuses write, and `vilnacrm-app` still has checks and workflows write (10). No refused push by the App is recorded (13) |
| S37.2 | Environments and reviewers exist. The lint refuses a dispatch workflow without a guard | The list of App permissions (10). A refused dispatch (13). Hook workflows and `flag-kill.yml` do not exist yet (10) |
| S0.7 | The gate record exists. The owner accepted the launch with open stories | Its input stories S0.2, S38.1, S38.2, S39.2 and S39.3. Size of E19 and the twelve P0 items (4) |

## Owner steps

Claude writes the results into this page and the [M-WEB record](m-web-record.md). Send only names, dates and links,
**never a secret value**.

### Dates and names, one message

1. The day the name servers moved, for each zone (S39.3, S39.2). The day of the consent for the GitHub App (H8). A person
   for the mail relay (H6) and for the two keys (H7).
2. From Route53 Domains or the mails of the registrar: did a DS record exist before the move, when was it removed, and when
   was the new one added (S39.3)?
3. From the Contabo order pages: order date and term of each of the four servers (S1.7, S38.2).
4. An owner and a date for each of the twelve [P0 items](m-web-record.md#p0-items-outside-m-web), a link or one sentence
   that accepts 32 days for E19 (S0.7), and the planned dates of the first API and of crm (S39.12).

### Decisions, one comment on [#375](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375)

Accept or refuse each line. Claude then changes the text of the stories.

5. `api`, `flags` and `shadow-api` get their records with their services, and until then they do not resolve (S3.7, S3.10).
6. The website took the apex and `www` without a holding page before it (S3.7, S39.12).
7. The WAF probe on prod is enough without a test with the ruleset off (S36.9).
8. Who may use `CF-Connecting-IP`, open point 1 of ADR-52 (S3.1).
9. Tests in place of a live proof: scratch server (S38.1), second filter layer (S1.3), orphan and repeated create (S39.7), alert
   of the backup (S39.6), name servers read in the dashboard (S39.3).
10. `vilna-release` and `vilnacrm-app` share the work of the App of S0.2, no App writes statuses, and the hook workflows move
    with their Apps (S0.2, S37.2). The GitHub stacks of the time with AWS are retired, not imported (S39.8).

### Steps with an account

11. Ask Contabo support: "Are main-1, main-2 and main-3 on different physical hosts?" Record the answer (R53, S1.7).
12. Open the token pages of Cloudflare, Contabo and GitHub. Write down name, permissions, resources, owner and date of each
    token, and compare them with FR-5 (S1.4, S38.2).
13. Comment `/pulumi test up` on a pull request that changes nothing, and press **Reject** (S39.7). Let an account that is not on
    the allowlist start `promote.yml` (S37.2). Try a push to `main` of `website` with the App (S0.2). Record the runs.
14. Name two custodians, run the fingerprint check of [Cluster secrets](cluster-secrets.md) for both keys and fill its table (S1.9).
    Then give Claude the two **public** keys, make a token for the bucket `pulumi-state-backup`, and restore one export
    with a custodian key (S39.6).

### Drills

15. Follow the break-glass runbook until the VNC login of `rehearsal-1` (S38.3).
16. With kube access, while `make measure-site` runs: stop one `cloudflared` replica (S1.11, S38.3), then one main node (S3.7, S1.7).
17. Capture the public interface between two nodes during a request between two pods. Only UDP 51820 may appear (S1.3).
18. In test: a DNS token for that zone only, then steps 1 to 4 of the order in [Platform tree](platform-tree.md) until the staging
    certificate is ready (S3.2). Then a sealed secret, a rebuild, and the same secret in another namespace (S1.9).
19. Put an empty object into `backups-copy-locked` and delete it: the lock must refuse. Not in `key-escrow`
    ([R2 buckets](r2-buckets.md)), so accept this in its place (S39.6).
