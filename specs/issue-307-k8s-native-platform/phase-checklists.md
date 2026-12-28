# Phase plan and checklists (tracker, E0)

Written by `scripts/phase_gate.py write` from `phase-gates.json`.
Change the data, not this page. It is the text for issue [E0](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/312); a person puts it there.
The boxes stay empty here: `scripts/phase_gate.py phase P1` says what is
open.

- The plan: [strategy](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/specs/issue-307-k8s-native-platform/migration-strategy.md),
  [stories](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/specs/issue-307-k8s-native-platform/epics.md),
  [parity matrix](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/specs/issue-307-k8s-native-platform/parity-matrix.md) with epic [E36](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/365), and the state of each story in
  [story-register.json](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/specs/issue-307-k8s-native-platform/story-register.json).
- The Rust provider slice of [S28.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/635) belongs to
  `rust-service-template`, through the seam of S12.9, so that every Rust
  service inherits it (decision C-1).
- The logic of the QA agents belongs to the team-lead plugin and is out of
  scope here. This repository provides only the hooks.
- Expected of every frontend: static pages, one routing source, assets
  compressed before the release, caching, HTTP/3, a budget for the critical
  path, performance targets that only rise, and Web Vitals of real users.
- The website milestone (M-WEB) is never blocked by an item outside of it.

## P0 Decide

Epics: [E0](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/312), [E21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/324), [E25](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/328), [E26](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/329), [E28](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/331), [E30](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/333), [E31](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/334)

Start:

- [ ] The strategy is approved.

End:

- [ ] The no-data decision is recorded: every service starts empty. ([S30.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/648))
- [ ] The human steps H1 to H8 are done or have a date. ([S39.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/762))
- [ ] The edge is chosen. ([S26.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/627))
- [ ] The ledger is under 125 USD a month with VAT and has no AWS line. ([S30.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/649), [S30.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/651))
- [ ] The Contabo provider is pinned and guarded, and its grants are listed. ([S38.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/749), [S38.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/750))
- [ ] The home of the Pulumi state is proven: login, export and restore. ([S39.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/764))
- [ ] The move of the name servers is done and recorded. ([S39.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/763))
- [ ] The permissions of the GitHub Apps match the plan. ([S0.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/370))
- [ ] Parity (E36): none in this phase
- [ ] Principles (E37): none in this phase
- [ ] Other stories: [S0.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/370), [S26.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/627), [S30.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/651), [S38.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/749), [S38.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/750), [S39.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/762), [S39.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/763), [S39.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/764)
- [ ] Signed by the owner

## P1 Clusters and platform

Epics: [E1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/313), [E2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/314), [E3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/315), [E4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/316), [E5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/317), [E6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/318), [E7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/319), [E22](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/325), [E23](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/326), [E27](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/330), [E29](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/332), [E38](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/367), [E39](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/368)

Start:

- [ ] The exit of P0 has passed
- [ ] P0 items outside M-WEB: [S0.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/374), [S21.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/601), [S24.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/612), [S25.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/622), [S26.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/624), [S26.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/625), [S26.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/626), [S28.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/637), [S30.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/650), [S31.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/656), [S39.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/761), [S39.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/765)

End:

- [ ] One pipeline takes empty accounts to the holding page in 2 hours or less, and a second run changes nothing. ([S39.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/767), [S39.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/770), [S39.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/771))
- [ ] The destroy-and-recreate drill on the rehearsal node is recorded. ([S39.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/771))
- [ ] Test is healthy for 72 hours in a row: every Application Healthy, no critical alert.
- [ ] The five first-week acceptance tests have passed. ([S38.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/758))
- [ ] A PostgreSQL restore to a timestamp passes in test and prod. ([S2.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/403), [S22.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/602))
- [ ] A full restore from R2 onto the rehearsal node works.
- [ ] The Kafka drill passes: loss of the node and producing the outbox again. ([S5.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/433))
- [ ] The kafka-provision Job runs twice without a change, a SCRAM login works, an ACL refuses a write outside the prefix. ([S27.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/629), [S27.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/630), [S27.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/631), [S5.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/435))
- [ ] A test flag evaluates through the relay. ([S9.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/473), [S23.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/607))
- [ ] The node-loss drill passes on prod. ([S29.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/640), [S29.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/641))
- [ ] A restore of an etcd snapshot works. ([S29.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/639))
- [ ] A signed image is admitted and an unsigned one is refused. ([S6.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/439))
- [ ] A denied connection from pod to pod fails. ([S7.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/446), [S4.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/422))
- [ ] The umbrella chart installs on kind and k3d in CI. ([S23.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/606))
- [ ] A dry run of Rollouts gives good, bad and no data with the right result. ([S8.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/465))
- [ ] Parity (E36): [S36.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/691), [S36.26](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/708), [S36.27](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/709), [S36.31](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/713)
- [ ] Principles (E37): [S37.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/727), [S37.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/728)
- [ ] Other stories: [S0.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/376), [S2.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/403), [S5.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/433), [S23.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/606), [S23.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/607), [S29.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/639), [S29.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/641), [S6.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/439), [S8.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/465), [S3.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/416), [S38.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/758), [S39.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/767), [S39.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/770), [S39.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/771), [S39.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/772), [S0.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/374), [S9.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/473), [S21.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/601), [S24.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/612), [S25.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/622), [S26.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/624), [S26.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/625), [S26.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/626) (dropped), [S28.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/637), [S30.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/650), [S31.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/656), [S39.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/761), [S39.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/765)
- [ ] Cost ledger at or under the cap, with measured memory figures
- [ ] Signed by the owner

## P2 Website first, then the pilots

Epics: [E8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/320), [E9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/321), [E10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/322), [E12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/352), [E16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/356), [E17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/357), [E19](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/359), [E36](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/365), [E37](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/366)

Start:

- [ ] The exit of P1 has passed

End:

- [ ] The website serves from prod through the promotion path, with the probes of the first serve and the start of its 7-day window; every breach since then is listed with its fix. ([S19.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/585))
- [ ] The two pilots, api-gateway-service and notification-service, are promoted only through git. ([S17.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/565))
- [ ] A failed prod commit stays blocked, and the drills for abort, reset, block and hold are recorded. ([S8.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/464), [S17.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/566))
- [ ] The soak of a release restarts with its revision. ([S8.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/462))
- [ ] Test reports its status for the commit that it serves. ([S8.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/460))
- [ ] The end-to-end suite of all services runs on test. ([S36.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/685))
- [ ] Every policy refuses, also for the platform add-ons. ([S6.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/441))
- [ ] The allowed connections work under the network policies: metrics, logs, the route Job, a backup to R2.
- [ ] The chart is pinned by digest. ([S8.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/458))
- [ ] The capacity of the gateway is measured. ([S16.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/549))
- [ ] The shadow canary, the experiments and the QA hooks were rehearsed in test and prod. ([S37.21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/747))
- [ ] Parity (E36): [S36.1](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/683), [S36.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/684), [S36.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/685), [S36.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/686), [S36.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/688), [S36.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/689), [S36.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/690), [S36.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/692), [S36.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/693), [S36.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/695), [S36.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/696), [S36.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/697), [S36.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/698), [S36.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/699), [S36.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/700), [S36.19](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/701), [S36.25](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/707), [S36.28](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/710), [S36.29](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/711), [S36.30](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/712), [S36.32](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/714), [S36.34](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/716), [S36.35](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/717), [S36.38](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/720), [S36.39](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/721), [S36.40](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/722), [S36.42](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/724), [S36.43](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/725), [S36.33](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/715) (dropped), [S36.41](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/723) (dropped)
- [ ] Principles (E37): [S37.21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/747), [S37.22](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/748), [S37.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/729), [S37.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/730), [S37.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/731), [S37.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/732), [S37.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/733), [S37.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/734), [S37.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/736), [S37.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/737), [S37.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/738), [S37.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/739), [S37.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/741), [S37.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/742), [S37.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/744), [S37.19](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/745), [S37.20](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/746)
- [ ] Other stories: [S19.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/585), [S17.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/565), [S17.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/566), [S8.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/462), [S8.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/460), [S6.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/441), [S8.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/458), [S16.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/549), [S16.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/550), [S12.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/505), [S17.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/567)
- [ ] Owner principles recorded by: website, crm, rust-service-template, php-service-template, user-service, api-gateway-service, core-service, notification-service (S37.22)
- [ ] Signed by the owner

## P3 Backend services

Epics: [E13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/353), [E14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/354), [E15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/355), [E24](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/327), [E32](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/361), [E33](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/362), [E34](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/363)

Start:

- [ ] The exit of P2 has passed
- [ ] The five security issues of core-service (330, 332, 335, 343, 344) are closed.

End:

- [ ] The end-to-end suites are green in test. ([S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525), [S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538))
- [ ] Both services serve prod behind a flag, for the QA cohort only. ([S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525), [S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538))
- [ ] Load, soak and memory are inside the budget. ([S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525), [S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538), [S30.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/650))
- [ ] Each service runs on PostgreSQL, and its migrations run on an empty database. ([S32.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/660), [S33.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/672))
- [ ] The Citus check is green. ([S34.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/677))
- [ ] No SQS, EMF or AWS SDK is left in the services. ([S14.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/517), [S15.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/534))
- [ ] The weekly restore drill runs, and prod runs the PostgreSQL version that the owner decided. ([S22.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/604), [S2.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/404))
- [ ] The allowed connections of each service work under the network policies. ([S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525))
- [ ] No temporary restore role or Job is left.
- [ ] Parity (E36): [S36.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/694), [S36.21](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/703), [S36.22](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/704), [S36.23](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/705), [S36.24](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/706), [S36.36](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/718), [S36.37](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/719), [S36.44](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/726)
- [ ] Principles (E37): [S37.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/743)
- [ ] Other stories: [S14.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/525), [S15.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/538), [S33.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/672), [S32.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/660), [S34.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/677), [S14.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/517), [S15.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/534), [S22.3](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/604), [S2.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/404), [S13.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/512), [S14.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/526), [S14.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/527), [S14.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/528), [S14.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/529), [S14.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/530), [S15.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/539), [S16.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/553), [S16.15](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/554), [S16.16](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/555), [S16.17](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/556), [S16.18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/557)
- [ ] Cost ledger at or under the cap, with measured memory figures
- [ ] Signed by the owner

## P4 crm and hardening

Epics: [E18](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/358), [E20](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/360)

Start:

- [ ] The exit of P3 has passed

End:

- [ ] The first serve of the crm is recorded, with its date and probes. ([S18.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/573))
- [ ] Seven days in a row without a breach of the objectives of either site, counted from the last first serve.
- [ ] Every breach of the website since 2026-12-23 is listed with its fix.
- [ ] Parity (E36): [S36.5](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/687), [S36.20](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/702)
- [ ] Principles (E37): [S37.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/735), [S37.14](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/740) (dropped)
- [ ] Other stories: [S18.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/573), [S19.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/583), [S19.6](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/585), [S18.7](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/574), [S18.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/575), [S18.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/576), [S18.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/577), [S18.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/578), [S18.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/579), [S19.10](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/588), [S19.11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/589), [S19.12](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/590), [S19.13](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/591)
- [ ] Signed by the owner

## P5 Close-out

Epics: [E11](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/323)

Start:

- [ ] The exit of P4 has passed

End:

- [ ] The five old repositories are archived. ([S11.8](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/492))
- [ ] No workflow names an AWS secret or ECR. ([S11.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/486), [S11.4](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/488))
- [ ] No active reference to AWS or a Terraform state is left. ([S11.9](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/493))
- [ ] The owner has signed the parity matrix. ([S36.44](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/726))
- [ ] Parity (E36): [S36.44](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/726)
- [ ] Principles (E37): none in this phase
- [ ] Other stories: none
- [ ] Cost ledger at or under the cap, with measured memory figures
- [ ] Every row of `parity-matrix.md` closed, exceptions signed
- [ ] Signed by the owner

## Outside the phases

- [E35](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/364)
