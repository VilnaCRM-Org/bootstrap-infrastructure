# Exit records of the phases (S0.7, S0.9 to S0.13)

Written by `scripts/phase_gate.py write` from `phase-gates.json` and the
story register, state of 2026-12-26. Change the data, not
this page.

**No phase is signed.** The work did not wait for the phases: the website serves since 2026-12-23 and the crm since 2026-12-25, while P1 is open. The owner accepted this for the website ([decision of 2026-12-23](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/375#issuecomment-7999239805)). It also accepted on 2026-12-24 that the website and the crm come before the backend, and that the app may be public on `app.vilnacrm.com` before the API exists ([CRM launch](../../docs/crm-launch.md)). That line does not name the open gates of P1 to P3, so the owner should add this. No such decision exists for the backend services.

To close an item, write the link to its evidence into `record`. To sign a
phase, write the name, the date and the link of the comment into `signature`.
The gate ignores a signature while something else is open.

## P0 Decide (S0.7)

State: open, 14 points.

Signature: to be recorded by the owner

| Item | Criterion | Stories | Fact | Record | Result |
| --- | --- | --- | --- | --- | --- |
| P0-N1 | The strategy is approved. |  | Merged with pull request 311 on 2026-12-12. | https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/311 | **met** |
| P0-X1 | The no-data decision is recorded: every service starts empty. | [S30.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/648) merged, with a rest | Owner decision of 2026-12-12. The record is in p0-records.md; keep or drop of the AWS load test scripts is open. | the stories | open |
| P0-X2 | The human steps H1 to H8 are done or have a date. | [S39.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/762) merged, with a rest | H1 to H5 and H8 are done. H6 (mail relay) and H7 (two custodians) are open, and some dates are missing. | missing | open |
| P0-X3 | The edge is chosen. | [S26.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/627) done | Traefik, ADR-52, accepted on 2026-12-22. | the stories | **met** |
| P0-X4 | The ledger is under 125 USD a month with VAT and has no AWS line. | [S30.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/649) done<br>[S30.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/651) done | 93.22 USD as ordered, 112.91 USD at the worst rate. No invoice is recorded yet. | the stories | **met** |
| P0-X5 | The Contabo provider is pinned and guarded, and its grants are listed. | [S38.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/749) done<br>[S38.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/750) merged, with a rest | The guard runs before every apply. The list of grants and the terms of three servers are missing. | the stories | open |
| P0-X6 | The home of the Pulumi state is proven: login, export and restore. | [S39.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/764) merged, with a rest | Cloudflare R2 replaced Pulumi Cloud on 2026-12-17. A restore check runs every day; it failed for test on 2026-12-25 (issue 937). | missing | open |
| P0-X7 | The move of the name servers is done and recorded. | [S39.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/763) merged, with a rest | Both zones answer from Cloudflare. The day of the move is not recorded. | the stories | open |
| P0-X8 | The permissions of the GitHub Apps match the plan. | [S0.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/370) merged, with a rest | The owner accepted the present split until the key of vilnacrm-app moves, at the latest on 2026-12-31. | the stories | open |

Other stories that must finish first (5): [S0.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/370), [S38.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/750), [S39.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/762), [S39.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/763), [S39.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/764)

## P1 Clusters and platform (S0.9)

State: open, 73 points.

Signature: to be recorded by the owner

| Item | Criterion | Stories | Fact | Record | Result |
| --- | --- | --- | --- | --- | --- |
| P1-X1 | One pipeline takes empty accounts to the holding page in 2 hours or less, and a second run changes nothing. | [S39.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/767) merged, with a rest<br>[S39.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/770) done<br>[S39.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/771) not started | The clusters were built in steps between 2026-12-20 and 2026-12-23. The way from empty accounts was never timed. | missing | open |
| P1-X2 | The destroy-and-recreate drill on the rehearsal node is recorded. | [S39.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/771) not started | The rehearsal node was reinstalled on 2026-12-21, not from empty accounts. | missing | open |
| P1-X3 | Test is healthy for 72 hours in a row: every Application Healthy, no critical alert. |  | No record. Monitoring runs in test since 2026-12-23, but no alert reaches a person yet. Window of 72 hours: open to open. | missing | open |
| P1-X4 | The five first-week acceptance tests have passed. | [S38.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/758) not started | No test has a record. The servers stay on the monthly term until then. | missing | open |
| P1-X5 | A PostgreSQL restore to a timestamp passes in test and prod. | [S2.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/403) in an open pull request<br>[S22.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/602) in an open pull request | There is no database in the clusters. A restore to a timestamp passed in k3d on 2026-12-24 (pull request 905). | missing | open |
| P1-X6 | A full restore from R2 onto the rehearsal node works. |  | Only the etcd snapshots and the Pulumi state are in R2 today. | missing | open |
| P1-X7 | The Kafka drill passes: loss of the node and producing the outbox again. | [S5.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/433) merged, with a rest | Kafka is on main since 2026-12-26 (pull request 902), off in test and prod. | missing | open |
| P1-X8 | The kafka-provision Job runs twice without a change, a SCRAM login works, an ACL refuses a write outside the prefix. | [S27.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/629) merged, with a rest<br>[S27.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/630) merged, with a rest<br>[S27.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/631) merged, with a rest<br>[S5.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/435) merged, with a rest | On main since 2026-12-26 (pull request 902), tested in k3d. | the stories | open |
| P1-X9 | A test flag evaluates through the relay. | [S9.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/473) in an open pull request<br>[S23.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/607) merged, with a rest | The relay is in pull request 924, off in test and prod. | the stories | open |
| P1-X10 | The node-loss drill passes on prod. | [S29.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/640) in an open pull request<br>[S29.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/641) not started | Not done. Prod serves visitors, so it needs a quiet hour. | missing | open |
| P1-X11 | A restore of an etcd snapshot works. | [S29.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/639) merged, with a rest | Proven in containers (pull request 924), not on a server. | missing | open |
| P1-X12 | A signed image is admitted and an unsigned one is refused. | [S6.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/439) merged, with a rest | The policy controller is on main, off in test and prod. | the stories | open |
| P1-X13 | A denied connection from pod to pod fails. | [S7.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/446) done<br>[S4.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/422) done | The k3d end-to-end test of the tenancy shows it on every change of the platform files. | the stories | **met** |
| P1-X14 | The umbrella chart installs on kind and k3d in CI. | [S23.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/606) merged, with a rest | It installs. PostgreSQL, Kafka and flags are not in it yet. | the stories | open |
| P1-X15 | A dry run of Rollouts gives good, bad and no data with the right result. | [S8.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/465) merged, with a rest | The three results are proven in k3d, not in prod. | the stories | open |

Other stories that must finish first (30): [S2.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/403), [S5.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/433), [S23.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/606), [S23.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/607), [S29.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/639), [S29.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/641), [S6.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/439), [S8.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/465), [S3.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/416), [S36.26](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/708), [S36.27](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/709), [S36.31](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/713), [S38.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/758), [S39.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/767), [S39.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/771), [S39.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/772), [S0.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/374), [S9.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/473), [S21.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/601), [S24.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/612), [S25.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/622), [S26.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/624), [S26.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/625), [S28.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/637), [S30.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/650), [S31.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/656), [S39.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/761), [S39.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/765), [S37.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/727), [S37.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/728)

- cost ledger: no record of the check with measured memory figures

## P2 Website first, then the pilots (S0.10)

State: open, 81 points.

Signature: to be recorded by the owner

| Item | Criterion | Stories | Fact | Record | Result |
| --- | --- | --- | --- | --- | --- |
| P2-X1 | The website serves from prod through the promotion path, with the probes of the first serve and the start of its 7-day window; every breach since then is listed with its fix. | [S19.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/585) merged, with a rest | It serves since 2026-12-23. The record of the first serve is empty, and issue 608 of the website names a release of 2026-12-24 that was put back. | missing | open |
| P2-X2 | The two pilots, api-gateway-service and notification-service, are promoted only through git. | [S17.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/565) not started | Neither runs in a cluster. | missing | open |
| P2-X3 | A failed prod commit stays blocked, and the drills for abort, reset, block and hold are recorded. | [S8.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/464) merged, with a rest<br>[S17.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/566) not started | The hold worked for real on 2026-12-24 (issue 608 of the website). The drills have no times. | missing | open |
| P2-X4 | The soak of a release restarts with its revision. | [S8.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/462) merged, with a rest | The soak works. Two criteria of the story have no code. | the stories | open |
| P2-X5 | Test reports its status for the commit that it serves. | [S8.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/460) done | Nothing to add. | the stories | **met** |
| P2-X6 | The end-to-end suite of all services runs on test. | [S36.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/685) in an open pull request | In pull request 926, switched off. | the stories | open |
| P2-X7 | Every policy refuses, also for the platform add-ons. | [S6.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/441) merged, with a rest | RBAC and external addresses refuse. Pods and Secrets only warn. | the stories | open |
| P2-X8 | The allowed connections work under the network policies: metrics, logs, the route Job, a backup to R2. |  | No record for a backend. The metrics of the website arrive. | missing | open |
| P2-X9 | The chart is pinned by digest. | [S8.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/458) done | Nothing to add. | the stories | **met** |
| P2-X10 | The capacity of the gateway is measured. | [S16.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/549) merged, with a rest | Not measured on the servers. | missing | open |
| P2-X11 | The shadow canary, the experiments and the QA hooks were rehearsed in test and prod. | [S37.21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/747) in an open pull request | Code in pull request 927, switched off. | missing | open |

Other stories that must finish first (56): [S19.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/585), [S37.21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/747), [S37.22](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/748), [S17.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/565), [S17.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/566), [S8.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/462), [S6.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/441), [S16.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/549), [S16.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/550), [S36.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/683), [S36.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/684), [S36.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/685), [S36.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/686), [S36.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/688), [S36.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/689), [S36.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/690), [S36.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/692), [S36.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/693), [S36.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/695), [S36.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/696), [S36.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/697), [S36.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/698), [S36.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/699), [S36.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/700), [S36.19](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/701), [S36.25](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/707), [S36.28](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/710), [S36.29](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/711), [S36.30](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/712), [S36.32](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/714), [S36.33](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/715), [S36.34](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/716), [S36.35](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/717), [S36.38](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/720), [S36.39](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/721), [S36.40](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/722), [S36.41](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/723), [S36.42](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/724), [S36.43](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/725), [S12.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/505), [S17.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/567), [S37.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/729), [S37.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/730), [S37.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/731), [S37.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/732), [S37.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/733), [S37.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/734), [S37.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/736), [S37.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/737), [S37.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/738), [S37.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/739), [S37.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/741), [S37.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/742), [S37.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/744), [S37.19](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/745), [S37.20](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/746)

## P3 Backend services (S0.11)

State: open, 47 points.

Signature: to be recorded by the owner

| Item | Criterion | Stories | Fact | Record | Result |
| --- | --- | --- | --- | --- | --- |
| P3-N1 | The five security issues of core-service (330, 332, 335, 343, 344) are closed. |  | The code is on main. The state of the issues was not readable for this check. | missing | open |
| P3-X1 | The end-to-end suites are green in test. | [S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525) merged, with a rest<br>[S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538) not started | No backend runs in test. | missing | open |
| P3-X2 | Both services serve prod behind a flag, for the QA cohort only. | [S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525) merged, with a rest<br>[S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538) not started | Not started. | missing | open |
| P3-X3 | Load, soak and memory are inside the budget. | [S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525) merged, with a rest<br>[S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538) not started<br>[S30.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/650) not started | No figures from the servers. | missing | open |
| P3-X4 | Each service runs on PostgreSQL, and its migrations run on an empty database. | [S32.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/660) done<br>[S33.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/672) merged, with a rest | core-service moved to Doctrine ORM, user-service was rewritten in Rust. Both test on PostgreSQL 19. | the stories | open |
| P3-X5 | The Citus check is green. | [S34.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/677) done | It runs in CI on PostgreSQL 18, because Citus has no version for 19. | the stories | **met** |
| P3-X6 | No SQS, EMF or AWS SDK is left in the services. | [S14.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/517) done<br>[S15.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/534) merged, with a rest | user-service has none. core-service still has symfony/amazon-sqs-messenger in composer.json. | the stories | open |
| P3-X7 | The weekly restore drill runs, and prod runs the PostgreSQL version that the owner decided. | [S22.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/604) in an open pull request<br>[S2.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/404) in an open pull request | In pull requests 905 and 924, off. | missing | open |
| P3-X8 | The allowed connections of each service work under the network policies. | [S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525) merged, with a rest | Not started. | missing | open |
| P3-X9 | No temporary restore role or Job is left. |  | To be checked in the clusters at the end of the phase. | missing | open |

Other stories that must finish first (25): [S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525), [S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538), [S33.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/672), [S15.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/534), [S22.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/604), [S2.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/404), [S36.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/694), [S36.21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/703), [S36.22](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/704), [S36.23](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/705), [S36.24](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/706), [S36.36](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/718), [S36.37](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/719), [S36.44](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/726), [S13.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/512), [S14.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/526), [S14.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/527), [S14.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/530), [S15.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/539), [S16.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/553), [S16.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/554), [S16.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/555), [S16.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/556), [S16.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/557), [S37.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/743)

- cost ledger: no record of the check with measured memory figures

## P4 crm and hardening (S0.12)

State: open, 22 points.

Signature: to be recorded by the owner

| Item | Criterion | Stories | Fact | Record | Result |
| --- | --- | --- | --- | --- | --- |
| P4-X1 | The first serve of the crm is recorded, with its date and probes. | [S18.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/573) merged, with a rest | The crm serves in prod since 2026-12-25, 23:38 Asia/Tbilisi; docs/crm-launch.md has the probes. | missing | open |
| P4-X2 | Seven days in a row without a breach of the objectives of either site, counted from the last first serve. |  | Not before 2027-01-01, if the crm served on 2026-12-25 and nothing breaks. Window of 168 hours: open to open. | missing | open |
| P4-X3 | Every breach of the website since 2026-12-23 is listed with its fix. |  | Release 89bf7495 of 2026-12-24 was put back (issue 608 of the website). Its cause is open. | missing | open |

Other stories that must finish first (15): [S18.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/573), [S19.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/585), [S36.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/687), [S36.20](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/702), [S18.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/574), [S18.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/575), [S18.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/577), [S18.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/578), [S18.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/579), [S19.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/588), [S19.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/589), [S19.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/590), [S19.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/591), [S37.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/735), [S37.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/740)

## P5 Close-out (S0.13)

State: open, 235 points.

Signature: to be recorded by the owner

| Item | Criterion | Stories | Fact | Record | Result |
| --- | --- | --- | --- | --- | --- |
| P5-X1 | The five old repositories are archived. | [S11.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/492) in an open pull request | None is archived. 9 open items are left in them. | missing | open |
| P5-X2 | No workflow names an AWS secret or ECR. | [S11.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/486) in an open pull request<br>[S11.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/488) in an open pull request | Pull request 922 lists what is left and the steps of the owner. | the stories | open |
| P5-X3 | No active reference to AWS or a Terraform state is left. | [S11.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/493) merged, with a rest | Pull request 922 removes the last ones of this repository. | the stories | open |
| P5-X4 | The owner has signed the parity matrix. | [S36.44](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/726) in an open pull request | See the parity section of this page. | missing | open |

Other stories that must finish first (1): [S36.44](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/726)

- cost ledger: no record of the check with measured memory figures

### Parity

280 rows. `closed`: every story of the row is finished.

| Rows that are | Number |
| --- | --- |
| closed | 31 |
| waiting | 184 |
| dropped | 0 |
| exception | 20 |
| without a story | 45 |

The rows without a story are `parity` or `better` in the matrix. One
record of a check at the end covers them (`parityCheck`).

The exceptions are losses, not parity. The owner signs them all at once,
after the stories of the last column:

| Row | Capability | Verdict | Still open |
| --- | --- | --- | --- |
| PM-63 | Cutover and fallback: CloudFront stack stays as rollback for 14 days then destroyed [CRM-P-57] | accepted exception (S0.13) | S18.6, S19.6 |
| PM-77 | Replica count, spread and autoscaling [GW-P-35] | weaker, fixed by S16.16, S16.17; residual accepted exception (P-D7, owner budget decision, verified by S36.44 and signed in S0.13) | S16.16, S16.17 |
| PM-114 | DNS failover and health [WEB-P-46] | weaker, fixed by S36.12; residual accepted exception (P-D7, owner budget decision, verified by S36.44 and signed in S0.13) | S36.12 |
| PM-116 | Public entry, health-based failover and drain [GW-P-26] | weaker; drain is delivered by S16.9 and S7.12, routing to a healthy tunnel connector by S3.7 and S1.11; health-based failover between sites is not delivered and is an accepted exception (P-D7, verified by S36.44 and signed in S0.13) | S16.9, S7.12, S3.7, S1.11 |
| PM-166 | Workload availability and fault isolation [PLT-P-39] | accepted exception (P-D7, owner budget decision); recorded and signed through S36.44 and S0.13 |  |
| PM-167 | Origin failover: primary S3 (eu-central-1) to replica S3 (eu-west-1) on 500/502 plus cross-region replication (and 1 more audit rows: WEB-P-48) [CRM-P-36] | weaker, fixed by S36.12, S19.13; residual accepted exception (P-D7, owner budget decision, verified by S36.44 and signed in S0.13) | S36.12, S19.13 |
| PM-170 | Multi-AZ high availability of compute and data [US-P-11] | accepted exception (P-D7, owner budget decision); recorded and signed through S36.44 and S0.13 |  |
| PM-178 | GitHub OIDC roles for preview, apply and drift, pinned to repo id, owner id, ref, environment and audience [PLT-P-3] | accepted exception (S0.13): scoped tokens in GitHub environment secrets with a required reviewer replace the pinned OIDC roles; OIDC stays for image signing only | S1.10 |
| PM-179 | Per-service CI roles, permission boundaries, governed per-service state buckets and keys [PLT-P-4] | accepted exception (S0.13) | S36.24 |
| PM-184 | Secrets and IAM: GitHub token in Secrets Manager rotated hourly; OIDC trust roles per workflow; IAM user groups (frontend, devops, backend, qa) [CRM-P-48] | accepted exception (S0.13) | S39.2 |
| PM-186 | Credential hygiene [WEB-P-57] | weaker, fixed by S36.36 and S39.2; accepted exception (S0.13) for the interval: a 90-day rotation and an alert 30 days before expiry replace the hourly rotation | S36.36, S39.2 |
| PM-192 | OIDC-only AWS access, no long-lived keys; fork PRs run unprivileged previews [TPL-P-26] | accepted exception (S0.13) | S39.2 |
| PM-197 | IAM Access Analyzer `validate-policy` on every preview [PLT-P-8] | accepted exception (S0.13): no AWS IAM resource exists, so there is nothing to validate; the forbidden-type rule of S1.2 and S36.26 keep IAM out | S36.26 |
| PM-199 | Threat detection: GuardDuty detector (15-minute publishing) [PLT-P-18] | proposed accepted exception (S0.13) | S36.21 |
| PM-200 | Security Hub with default standards and auto-enabled controls [PLT-P-19] | proposed accepted exception (S0.13) | S36.21 |
| PM-201 | AWS Config recorder (all supported types, daily) and delivery bucket [PLT-P-20] | proposed accepted exception (S0.13) | S36.21 |
| PM-215 | IAM policy validation with AWS Access Analyzer on previewed policies (LIVE) [TPL-P-5] | accepted exception (S0.13) |  |
| PM-252 | Kafka durability for policy state [GW-P-36] | weaker, fixed by S16.18; residual accepted exception (P-D7, owner budget decision, verified by S36.44 and signed in S0.13) | S16.18 |
| PM-275 | Sites and APIs stay up while the platform is replaced: the legacy estate served live; now they are down until first serve | accepted exception (S0.13) | S39.12, S39.7 |
| PM-277 | IaC state durability: the old S3 bucket with KMS versus Pulumi Cloud Free under a personal account with a daily export to R2 [GF-2] | accepted exception (S0.13) | S39.6, S1.14, S39.4 |

Signature: to be recorded by the owner
