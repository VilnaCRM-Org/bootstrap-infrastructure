# M-WEB closing record

What proves the 24 stories that this record covers, and what is still missing. State of 2026-12-24
(Asia/Tbilisi), after the website opened in prod. A story is closed only when every criterion has evidence, belongs
to another story, or was changed by the owner. **A unit test proves code. It does not prove a drill.**

The full criteria are in [the epics](../specs/issue-307-k8s-native-platform/epics.md). The scope decision of the owner is
[here](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805).

## Evidence of 2026-12-23

Collected from outside, by a computer that is not a WireGuard peer. Times are in UTC.

| Check | Time | Result |
| --- | --- | --- |
| `make contabo-network-check` | 19:56:00 | All four nodes: TCP 22, 80, 443, 2379, 2380, 6443, 9100, 10249 and 10250 all filtered. Nothing open, closed or in error |
| `make edge-tls-probe HOST=<host> WAF=1` for `vilnacrm.com` and `www` | 19:56:15 | Redirect 301 to HTTPS, TLS 1.1 refused, TLS 1.2 with `h2`, WAF probe 403 by Cloudflare |
| `make edge-tls-probe HOST=app.vilnacrm.com` | 19:56:16 | The same, without the WAF probe |
| One request without a login to each public hostname | 19:56:31 | `status.vilnacrmtest.com`, `kube-main-1` to `-3` and `kube-rehearsal-1`: 302 to the Cloudflare Access login. The apex, `www` and `app` of both zones: 200. `flags` and `api` of `vilnacrm.com`: no DNS record |
| The zone gate (`check_delegation`) | 19:56:17 | Accepts `vilnacrm.com` and `vilnacrmtest.com`. Refuses `iana.org`, which is not on Cloudflare, with the message of H4 |
| `Contabo Site Probe`, [run 51425268929](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51425268929), on `main` with the public hosts of prod | 20:00:54 | `ok` for all eleven hostnames: apex, `www` and `app` of both zones, `status` of test, and the four `kube` hosts |
| Logs of the applies [51353443808][r1], [51389766947][r2], [51415048888][r3] and [51417762817][r4] | 19:57 | About 21,000 lines. `gitleaks` and a search for eight kinds of secrets: 0 findings |

[r1]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51353443808
[r2]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51389766947
[r3]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51415048888
[r4]: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51417762817

## Stories

"Ready" means: it can be closed when this record is merged. The numbers name the [owner steps](#owner-steps).

| Story | Proven | Still missing |
| --- | --- | --- |
| S30.4 | Displayed and crossed-out prices, region fee, setup fee and rate, read by the owner ([ledger notes](m-web-record.md#cost)); a total over 125 USD is flagged by the script | **Ready** |
| S30.6 | Three scenarios under the cap; lines and decisions in the ledger; memory marked as planning values | Nothing. [#898](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/898) added the re-check with the measured memory figures to S0.9, and [#651](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/651) is closed |
| S1.3 | No port answers on the four addresses | Packet capture (17). From outside nobody can see which of the two filters dropped a packet (9b) |
| S1.4 | No plaintext secret in the state: [run 51386013026](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51386013026); H1 to H3 have an owner and a date | List of the token grants (12) |
| S1.7 | Number and product of the servers are checked before every `up`. The node drill belongs to S29.4 | Term of the orders (3), answer about the hosts (11) |
| S1.9 | The two clusters have different keys | Custodians and fingerprints (14). A secret that opens after a rebuild and not in another namespace (18): so far only tests in k3d with a throwaway key. The first boot refuses a wrong fingerprint only in tests (9f) |
| S1.11 | Every public hostname of both zones is probed from GitHub and answers: [run 51425268929](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51425268929) | Stop of one connector (16) |
| S3.1 | Public hosts answer through Cloudflare, 80 and 443 of the nodes do not. The rule for two replicas has negative tests | The edge does not overwrite the client address from `CF-Connecting-IP` ([Edge](edge.md#client-address)) (8) |
| S3.2 | Redirect to HTTPS, live. TLS floor and invalid headers only in k3d and kind | No certificate by DNS-01 was issued, and no solver token exists (18) |
| S3.7 | Cloudflare answers for the apex, `www` and `app` in both zones. The program knows `api` and `shadow-api`. CI refuses a listener that admits a namespace that may not own its host (`ED008`), so no other service can take `app` | Records of `api`, `flags` and `shadow-api`, and the holding page on the apex and `www` (5, 6). Client probe while a node is stopped (16) |
| S3.10 | No admin page or kube API without a login | `flags` has no record, so it gives no answer instead of an error (5). The other criteria name S9.6 |
| S36.9 | Redirect, TLS floor and WAF, live on prod. The origin part is in S3.2 | The probe never failed with the ruleset off, because Cloudflare runs these rules on every free zone (7) |
| S38.1 | Pin guard before every `up`. The signature is optional (owner, 2026-12-20) | The five issues and the change of the reinstall fields were not tried on a scratch server (9a) |
| S38.2 | One order on the monthly term is recorded | Grants (12), term of the other orders (3) |
| S38.3 | Access refuses a user without a policy: test of the owner, 2026-12-22 ([#751](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/751)) | Stop of one connector (16), VNC drill (15). The issue is closed already |
| S39.2 | H1 to H8 are listed once. A missing input stops the run and names its step (test). `contabo-prod` and `contabo-test` have a required reviewer. No secret in the logs | Day of H4, date of H8, a person for H6 (1). The story names `infra-main` and `infra-rehearsal`; the environments have other names (10d) |
| S39.3 | The gate stops a run for a zone that is not on Cloudflare | Day of the move and the DS record (1, 2). The gate does not print the two name servers, and the zones were made by hand (9e) |
| S39.6 | Daily export with a restore check. Runs of 21, 22 and 23 December are good | The copy goes to GitHub, not to R2, no custodian key exists, and the monthly drill with a `pulumi preview` of the restored state was never done (14). Refused deletion (19). The alert opened once, on 2026-12-25; that it closes again is open (9d, 20) |
| S39.7 | An apply waits for the reviewer. The outputs hold the server addresses, the tunnel ids and the cluster endpoints (`pulumi/clusters/__main__.py`), and no secret. The preview after both applies of the launch was empty | A rejected approval (13). Repeat after a failed paid create, and the refusal of an orphan, exist only as tests (9c) |
| S39.8 | No secret in the logs. The program writes no root credential (test). [#898](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/898) removed the old project in `pulumi/`. The old GitHub stacks are retired and not imported (10c, accepted) | **Ready** |
| S39.12 | `app` served the holding page until 2026-12-25. The dates of the first serve are recorded | The website took the apex and `www` first (6). Pipeline time (S39.11) and planned dates (4) |
| S0.2 | `vilna-release` has exactly contents, pull requests and issues write, and metadata read | It has no statuses write, and `vilnacrm-app` still has contents, checks and workflows write (10a). No refused push by the App is recorded (9g) |
| S37.2 | The four environments exist: `shadow-token-rotation` here with a reviewer, `qa-agents` and `hook-relay` in `qa-hooks`, `deployed-verify` in `website`, the last three with a branch rule. The lint refuses a dispatch workflow without a guard | The App permissions, with environment-secrets write that no App has (10a). A refused dispatch (13). Rulesets against a push of the App (9g). `flag-kill.yml` and the receiver `qa-finding.yml` exist and are off; the hook workflows of `qa-hooks` do not exist yet (10b) |
| S0.7 | The gate record exists. The owner accepted the launch with open stories. The script that blocks a P1 story outside M-WEB is S0.8, which is not part of M-WEB; it is built since ([Phase gates](phase-gates.md)) | Its input stories S0.2, S38.1, S38.2, S39.2 and S39.3. Size of E19 and the twelve P0 items (4) |

## Owner steps

Claude writes the results into this page and the [M-WEB record](m-web-record.md). Send only names, dates and links,
**never a secret value**.

### Dates and names, one message

1. The day the name servers moved, for each zone (S39.3, S39.2). The day of the consent for the GitHub App (H8). A person
   for the mail relay (H6). The keys (H7) are with the owner.
2. From Route53 Domains or the mails of the registrar: did a DS record exist before the move, when was it removed, and when
   was the new one added (S39.3)?
3. From the Contabo order pages: order date and term of each of the four servers (S1.7, S38.2).
4. An owner and a date for each of the twelve [P0 items](m-web-record.md#p0-items-outside-m-web), a link or one sentence
   that accepts 32 days for E19 (S0.7), and the planned dates of the first API and of crm (S39.12).

### Decisions, one comment on [#375](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375)

The recommendations come from Claude. Nothing is decided until the owner writes it. To follow all of them, one comment is enough:

> I follow the recommendations for the decisions 5 to 10 in `docs/m-web-closing.md`. I know that 6, 7, 9a, 9b, 9f, 9g and 10c give up a
> proof, that 8 gives up a control and that 10a gives up a limit. The key of `vilnacrm-app` is moved by <date>.

To differ, name the number and your answer. Claude then changes the text of the stories.

| # | Question | Recommended | What accepting costs |
| --- | --- | --- | --- |
| 5 | `api`, `flags` and `shadow-api` get their records with their services, and until then they do not resolve (S3.7, S3.10) | **Accept** | Nothing is given up, the check comes later. A name without a record shows less than an error page |
| 6 | The website took the apex and `www` without a holding page before it (S3.7, S39.12) | **Accept** | **PROOF GIVEN UP:** nobody ever saw the holding page on these two hosts. It is proven on `app`. The moment is over, so it cannot be made up in prod |
| 7 | The WAF probe on prod is enough without a test with the ruleset off (S36.9) | **Accept** | **PROOF GIVEN UP:** the 403 does not show that our own rule blocks, because Cloudflare runs the same rules on every free zone. Switching them off would weaken a live zone |
| 8 | Who may use `CF-Connecting-IP`, open point 1 of ADR-52 (S3.1) | **Option (a)**, accepted by the owner on 2026-12-23, only with all four conditions of [Edge](edge.md#client-address): the backend reads only this header; the edge runs in tunnel mode and admits only the connector; the NetworkPolicy of the backend admits only the Traefik pods; a header check has passed in its environment | **CONTROL GIVEN UP:** the edge does not overwrite the header, so without the third condition another pod could forge the address. That Cloudflare replaces a value sent by a client is not proven yet, the header check has to show it. The website does not read the address |
| 9a | No scratch server for the provider (S38.1) | **Accept** | **PROOF GIVEN UP:** five known faults and a change of the reinstall fields are known from the documentation and the source, and stopped by guards, but were never tried. Read the preview with care at each provider update |
| 9b | No separate proof of the provider firewall (S1.3) | **Accept** | **PROOF GIVEN UP:** nobody saw this filter drop a packet alone. The host filter was proven alone on 2026-12-21 ([#815](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/815)), and both together on 2026-12-23 |
| 9c | The refusal of an orphan and the repeat after a failed create (S39.7) | **Move to S39.11**, which builds from empty accounts | Nothing is given up, the proof comes later. Until then only tests show it |
| 9d | The alert of the state backup has never fired (S39.6) | **Do not accept.** Do step 20, it takes some minutes | An alert that never fired may be broken when the state is lost |
| 9e | The two name servers are read in the dashboard, and the zones were made by hand (S39.3) | **Accept** | The pipeline does not create or print anything here. The gate proves only that public DNS names Cloudflare servers, not that the zone is active or in our account. Both zones are, because they serve our hosts |
| 9f | The refusal of a wrong sealing key at the first boot is shown by tests only (S1.9) | **Accept** | **PROOF GIVEN UP:** no server ever refused a key. A live test means a reinstall with a wrong key on purpose |
| 9g | The rulesets are read, no App tries a push to `main` or, outside its allowed path, to `deploy/prod` (S0.2, S37.2) | **Accept** for `vilna-release`, after step 13 | **PROOF GIVEN UP:** no refused push is recorded. The key of `vilna-release` works only in a job on `main`, so an attempt needs a workflow made for it |
| 10a | `vilna-release` and `vilnacrm-app` share the work of the App of S0.2, no App writes statuses, and no App gets environment-secrets write, because nothing uses it yet (S0.2, S37.2) | **Accept only with a date** for the [steps that move the key](github-actions-secrets.md#organisation-github-app-key-issue-370), and keep "narrow `vilnacrm-app`" as an open task of E37 | **LIMIT GIVEN UP** until then: `vilnacrm-app` can write contents, checks and workflows. A workflow on any branch of five repositories can read its key, and with it bring code to `main` of `website` without a review. Only the check of the history keeps such code out of a release ([the risk](service-release.md#the-risk-that-remains)) |
| 10b | The hook workflows and `flag-kill.yml` move with their Apps to E37 (S37.2) | **Accept** | Nothing is given up. `flag-kill.yml` exists since E37 and is off, the hook workflows and the Apps do not exist yet |
| 10c | The GitHub stacks of the time with AWS are retired, not imported, and the old project (`pulumi/Pulumi.yaml`, its stack files and `pulumi/__main__.py`, not the folders `clusters` and `state-backend`) is removed in a pull request of its own (S39.8) | **Accept.** [Accepted by the owner](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-8010038738) with the text on the left. On 2026-12-23 the owner also decided that AWS is fully removed. [#898](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/898) removes the old project and, on top of that text, `pulumi/governance`, `pulumi/github-ci-bootstrap` and the Pulumi policy pack (`policy/`). The full list, with the other AWS folders of `pulumi/`, is at the top of that pull request | **PROOF GIVEN UP:** the empty preview after an import, together with the stacks |
| 10d | `contabo-prod` and `contabo-test` take the place of `infra-main` and `infra-rehearsal` (S39.2) | **Accept** | Nothing is given up, only the names differ |

### Steps with an account

11. Ask Contabo support: "Are main-1, main-2 and main-3 on different physical hosts?" Record the answer (R53, S1.7).
12. Open the token pages of Cloudflare, Contabo and GitHub. Write down name, permissions, resources, owner and date of each
    token, and compare them with FR-5 (S1.4, S38.2).
13. Three records:
    - Comment `/pulumi test up` on a pull request that changes nothing, and press **Reject** at the approval (S39.7).
    - Let an account that is not `Kravalg` or `dmytrocraft` run `gh workflow run promote.yml -R VilnaCRM-Org/bootstrap-infrastructure`.
      It needs write access here. The guard job must fail (S37.2).
    - Export the rulesets and the classic protection of `main` and `deploy/prod` of `website`: `vilna-release` must not be exempt
      from the pull request on `main`, and nobody may delete or rewrite `deploy/prod` (S0.2, S37.2). Do not test with a push: `vilnacrm-app` is exempt, and its push would succeed.
14. Custody and restore:
    - The owner is the only custodian. Run `make cluster-secrets-verify-escrow ENV=test ESCROW_DIR=<folder>` and the same with `ENV=prod`, and fill the table of
      [Cluster secrets](cluster-secrets.md) (S1.9).
    - Switch the copy for the custodian on: [Custody](custody.md#switch-it-on) (S39.6).
    - Then once a month the drill [`state-restore`](runbooks/live-drills.md#state-restore) (S39.6).

### Drills

[Live drills](runbooks/live-drills.md) has these and all others in one order, with the downtime, the way back and the stop conditions.

Steps 16 to 18 need kube access, and nobody has it yet. Step 15 makes it for test:
[Emergency access](kube-access.md#emergency-access). The prod parts of 16 and all of 17 need it for prod too: do
[Prod, later](kube-access.md#prod-later) first, and read the risk there.

15. Follow the [break-glass drill](cloudflare-access.md#break-glass-drill-access-or-cloudflare-unavailable) on `rehearsal-1` until the
    root shell in the VNC console (S38.3), and sign the first admin in the same visit ([Emergency access](kube-access.md#emergency-access)). It restarts the server, so test is away for some minutes. Then leave the
    rescue system in the panel, and wait until the node is Ready again.
16. Run `make measure-site HOST=<apex>` during both parts, and record its report:
    - Delete one `cloudflared` pod in the namespace `cloudflared`, first in test, then in prod. No answer may fail (S1.11, S38.3).
    - Stop one main node in the Contabo panel, and start it there again (S3.7, S1.7). Prod has visitors: choose a quiet hour,
      begin only when all three nodes are Ready and a fresh etcd snapshot exists, and stop one node only. Start it at once when
      the site gives bad answers for more than a minute. The drill ends when all three nodes are Ready again.
17. Open a shell on `main-2`: `kubectl debug node/main-2 --profile=sysadmin -it --image=<image with tcpdump, pinned by digest>`.
    Run both captures during requests to a pod on `main-3` (S1.3), and remove the debug pod afterwards:
    - `tcpdump -ni eth0 'host <main-3 public IPv4> and not udp port 51820'` must capture nothing.
    - `tcpdump -ni eth0 'host <main-3 public IPv4> and udp port 51820'` must capture packets. Without them the first result
      proves nothing.
18. In test: a DNS token for that zone only, then steps 1 to 4 of the [order in Platform tree](platform-tree.md#switch-on-order) until
    the staging certificate is ready (S3.2). Revoke the token if you do not keep the certificates. Then apply a sealed secret, reinstall the node
    ([how](k3s-node-bootstrap.md), **this wipes the test server**), and apply the secret again: it must open. The
    same secret in another namespace must not. Use `cert-manager` and `observability` for the two, because the controller works
    only there (S1.9).
19. Make an R2 token with "Object Read & Write" for the bucket `backups-copy-locked` only. Put an empty object there and delete it:
    the lock must refuse. Revoke the token. The drill [`backup-lock`](runbooks/live-drills.md#backup-lock) does it. Do not test in `key-escrow` ([R2 buckets](r2-buckets.md)), so this takes its place (S39.6).
20. Start `contabo-state-backup.yml` by hand and cancel the run while the export works. The issue "Contabo state backup failed
    or is stale" must open. Start it again: the issue must close. Record both runs (S39.6). The first half was seen on 2026-12-25: run
    [51759920593](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51759920593) failed and opened
    [#937](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/937).
