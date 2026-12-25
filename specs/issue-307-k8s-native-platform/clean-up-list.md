# Clean-up list: open issues and pull requests (S0.3, S0.5, S0.6)

Written by `scripts/backlog_triage.py write` from `backlog-triage.json`, state of
2026-12-26. Change the data, not this page. The rules are those of
[strategy 9.1](migration-strategy.md#91-rules). `check --live` names what
changed on GitHub since then. Nothing on this page was done: a person
approves it, one repository at a time, and the comment of each closing links
the strategy and the epic.

## Counts

The old number is the one of strategy 9.2. The difference in the old
repositories was closed since 2026-12-06. This repository grew,
because every story and epic of the plan has an issue here. Five repositories
of services were not readable for this triage: user-service, core-service,
api-gateway-service, notification-service and rust-service-template.

| Repository | In the plan | Open now | Stories and epics | KEEP | REWRITE | MOVE | CLOSE-OBSOLETE | CLOSE-DUPLICATE | CLOSE-PR | MERGE-FIRST | Question |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| website | not counted | 36 | 0 | 27 | 0 | 0 | 0 | 0 | 0 | 7 | 2 |
| crm | not counted | 44 | 0 | 34 | 1 | 0 | 1 | 0 | 0 | 8 | 0 |
| php-service-template | not counted | 45 | 0 | 37 | 0 | 0 | 0 | 0 | 0 | 6 | 2 |
| ui-toolkit | not counted | 19 | 0 | 7 | 0 | 0 | 0 | 0 | 0 | 3 | 9 |
| bootstrap-infrastructure | 67 | 477 | 412 | 42 | 6 | 0 | 4 | 0 | 4 | 9 | 0 |
| website-infrastructure | 18 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 |
| crm-infrastructure | 10 | 2 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 0 | 0 |
| user-service-infrastructure | 39 | 6 | 0 | 0 | 0 | 0 | 5 | 0 | 1 | 0 | 0 |
| infrastructure-template | 95 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| api-gateway-infrastructure | 12 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Merge first, one at a time

| Item | Title | What | Reason |
| --- | --- | --- | --- |
| [php-service-template#211](https://github.com/VilnaCRM-Org/php-service-template/pull/211) | ci(#370): read the release App key from the main-only org-deploy-app environment | MERGE-FIRST | First: moves the key of the release App; the old one must go by 2026-12-31 (S0.2). |
| [ui-toolkit#220](https://github.com/VilnaCRM-Org/ui-toolkit/pull/220) | ci(#370): read the release App key from the main-only org-deploy-app environment | MERGE-FIRST | First: moves the key of the release App; the old one must go by 2026-12-31 (S0.2). |
| [website#604](https://github.com/VilnaCRM-Org/website/pull/604) | deps(deps): bump the js-minor-patch group across 1 directory with 11 updates | MERGE-FIRST | Dependency update. |
| [website#574](https://github.com/VilnaCRM-Org/website/pull/574) | deps(deps): bump the github-actions-all group across 1 directory with 17 updates | MERGE-FIRST | Dependency update. |
| [website#548](https://github.com/VilnaCRM-Org/website/pull/548) | deps(deps): bump playwright from v1.63.0-jammy to v1.66.1-jammy in the docker-all group across 1 directory | MERGE-FIRST | Dependency update. |
| [website#543](https://github.com/VilnaCRM-Org/website/pull/543) | deps(deps-dev): bump the js-lint-tooling group across 1 directory with 9 updates | MERGE-FIRST | Dependency update. |
| [website#522](https://github.com/VilnaCRM-Org/website/pull/522) | deps(deps): bump dotenv from 17.4.2 to 18.0.4 | MERGE-FIRST | New major version: merge only with green checks. |
| [website#521](https://github.com/VilnaCRM-Org/website/pull/521) | deps(deps): bump graphql from 16.14.0 to 17.0.2 | MERGE-FIRST | New major version: merge only with green checks. |
| [website#474](https://github.com/VilnaCRM-Org/website/pull/474) | deps(deps): bump the js-mui-emotion group across 1 directory with 2 updates | MERGE-FIRST | Dependency update. |
| [crm#453](https://github.com/VilnaCRM-Org/crm/pull/453) | chore(deps): bump the github-actions-minor-patch group across 1 directory with 7 updates | MERGE-FIRST | Dependency update. |
| [crm#449](https://github.com/VilnaCRM-Org/crm/pull/449) | chore(deps): bump the bun-minor-patch group across 1 directory with 32 updates | MERGE-FIRST | Dependency update. |
| [crm#429](https://github.com/VilnaCRM-Org/crm/pull/429) | chore(deps-dev): bump eslint from 9.39.5 to 10.16.0 | MERGE-FIRST | New major version: merge only with green checks. |
| [crm#428](https://github.com/VilnaCRM-Org/crm/pull/428) | chore(deps-dev): bump @testing-library/jest-dom from 7.0.1 to 8.0.0 | MERGE-FIRST | New major version: merge only with green checks. |
| [crm#427](https://github.com/VilnaCRM-Org/crm/pull/427) | chore(deps): bump react-router from 7.18.5 to 8.5.3 | MERGE-FIRST | New major version: merge only with green checks. |
| [crm#426](https://github.com/VilnaCRM-Org/crm/pull/426) | chore(deps-dev): bump typescript from 5.9.3 to 6.0.3 | MERGE-FIRST | New major version: merge only with green checks. |
| [crm#424](https://github.com/VilnaCRM-Org/crm/pull/424) | chore(deps-dev): bump @graphql-codegen/typescript from 6.1.2 to 7.0.1 | MERGE-FIRST | New major version: merge only with green checks. |
| [crm#422](https://github.com/VilnaCRM-Org/crm/pull/422) | chore(deps): bump the docker-minor-patch group across 2 directories with 4 updates | MERGE-FIRST | Dependency update. |
| [php-service-template#168](https://github.com/VilnaCRM-Org/php-service-template/pull/168) | chore(deps-dev): bump phpunit/phpunit from 9.6.23 to 9.6.33 | MERGE-FIRST | Labelled merge-first. |
| [php-service-template#167](https://github.com/VilnaCRM-Org/php-service-template/pull/167) | chore(deps-dev): bump symfony/process from 7.3.0 to 7.4.5 | MERGE-FIRST | Labelled merge-first. |
| [php-service-template#166](https://github.com/VilnaCRM-Org/php-service-template/pull/166) | feat(deps): bump symfony/http-foundation from 7.3.1 to 7.4.5 | MERGE-FIRST | Labelled merge-first. |
| [php-service-template#164](https://github.com/VilnaCRM-Org/php-service-template/pull/164) | feat(deps): bump the all-deps group across 1 directory with 18 updates | MERGE-FIRST | Dependency update; needs a rebase. |
| [php-service-template#163](https://github.com/VilnaCRM-Org/php-service-template/pull/163) | [Snyk] Security upgrade caddy from 2.10-alpine to 2.11-alpine | MERGE-FIRST | Labelled merge-first. |
| [ui-toolkit#219](https://github.com/VilnaCRM-Org/ui-toolkit/pull/219) | ci(deps): bump the github-actions group across 1 directory with 12 updates | MERGE-FIRST | Dependency update. |
| [ui-toolkit#218](https://github.com/VilnaCRM-Org/ui-toolkit/pull/218) | build(deps): bump the docker-base-images group across 1 directory with 2 updates | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#935](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/935) | deps(actions): bump the actions group across 1 directory with 16 updates | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#934](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/934) | deps(pulumi)(deps): bump pulumi from 3.223.0 to 3.280.0 in /pulumi/state-backend | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#933](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/933) | deps(pulumi)(deps): bump pulumi from 3.223.0 to 3.280.0 in /pulumi/clusters | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#932](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/932) | deps(uv): bump pytest from 9.0.3 to 9.2.0 | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#931](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/931) | deps(uv): bump mutmut from 2.5.1 to 3.10.0 | MERGE-FIRST | New major version: merge only with green checks. |
| [bootstrap-infrastructure#930](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/930) | deps(uv): bump import-linter from 2.11 to 2.17 | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#916](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/916) | deps(pulumi)(deps): bump pulumi-cloudflare from 6.15.0 to 6.25.0 in /pulumi/state-backend | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#914](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/914) | deps(pulumi)(deps): bump pulumi-random from 4.19.2 to 4.21.6 in /pulumi/state-backend | MERGE-FIRST | Dependency update. |
| [bootstrap-infrastructure#913](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/913) | deps(pulumi)(deps): bump pulumi-cloudflare from 6.15.0 to 6.25.0 in /pulumi/clusters | MERGE-FIRST | Dependency update. |

## Close

| Item | Title | What | Reason |
| --- | --- | --- | --- |
| [crm#435](https://github.com/VilnaCRM-Org/crm/issues/435) | S18.5: Parallel host and asset check | CLOSE-OBSOLETE | S18.5 is superseded: there is no old host to compare with (ADR-47). |
| [bootstrap-infrastructure#813](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/813) | deps(pulumi)(deps): bump pulumi-random from 4.19.2 to 4.21.6 in /pulumi | CLOSE-PR | It targets the folder pulumi, which holds no project since pull request 898. |
| [bootstrap-infrastructure#812](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/812) | deps(pulumi)(deps): bump pulumi-cloudflare from 6.15.0 to 6.25.0 in /pulumi | CLOSE-PR | It targets the folder pulumi, which holds no project since pull request 898. |
| [bootstrap-infrastructure#811](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/811) | deps(pulumi)(deps): bump pulumi from 3.223.0 to 3.281.0 in /pulumi | CLOSE-PR | It targets the folder pulumi, which holds no project since pull request 898. |
| [bootstrap-infrastructure#810](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/810) | deps(pulumi)(deps): bump pulumi-github from 6.13.1 to 6.15.1 in /pulumi | CLOSE-PR | It targets the folder pulumi, which holds no project since pull request 898. |
| [bootstrap-infrastructure#292](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/292) | Docs still say Governance Promotion gates merges of governance PRs | CLOSE-OBSOLETE | Close it after the owner has put the AGENTS.md text of pull request 922 in place. |
| [bootstrap-infrastructure#282](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/282) | Refactor seed-policy registry test helper complexity | CLOSE-OBSOLETE | Its code went away with pull request 898. |
| [bootstrap-infrastructure#272](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/272) | Deduplicate reviewed-source ASCII validation patterns | CLOSE-OBSOLETE | Its code went away with pull request 898. |
| [bootstrap-infrastructure#230](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/230) | docs: address advisory docstring coverage in bootstrap policy tests | CLOSE-OBSOLETE | Its code went away with pull request 898. |
| [website-infrastructure#126](https://github.com/VilnaCRM-Org/website-infrastructure/pull/126) | fix(iam): accept the production environment subject on the website deploy role | CLOSE-PR | Void: there is no S3 feed (strategy 9.1). |
| [crm-infrastructure#61](https://github.com/VilnaCRM-Org/crm-infrastructure/issues/61) | feat: pass the notification events URL to the CRM and allow it in the CloudFront CSP | CLOSE-DUPLICATE | Survivor: bootstrap-infrastructure#350. The chart of the crm has notificationEventsUrl. |
| [user-service-infrastructure#83](https://github.com/VilnaCRM-Org/user-service-infrastructure/issues/83) | feat: replace SQS queues with company Kafka bus connectivity, and plan the move to EKS | CLOSE-OBSOLETE | It describes the ECS runtime, which is gone (ADR-47). |
| [user-service-infrastructure#82](https://github.com/VilnaCRM-Org/user-service-infrastructure/issues/82) | feat: pass FRONTEND_BASE_URL to user-service, and allow the CRM origin in CORS | CLOSE-OBSOLETE | The chart of user-service has frontendBaseUrl and the CORS setting. |
| [user-service-infrastructure#59](https://github.com/VilnaCRM-Org/user-service-infrastructure/pull/59) | fix(deps): bump urllib3 to 2.8.0 for CVE-2026-97687/97689/97688 | CLOSE-PR | The repository will be archived. |
| [user-service-infrastructure#42](https://github.com/VilnaCRM-Org/user-service-infrastructure/issues/42) | P1: Generate and validate workload configuration, secrets and endpoint dependencies before first deploy | CLOSE-OBSOLETE | It describes the ECS runtime, which is gone (ADR-47). |
| [user-service-infrastructure#41](https://github.com/VilnaCRM-Org/user-service-infrastructure/issues/41) | P1: Reconcile workload PR #19 with the installed governed deployment contract | CLOSE-OBSOLETE | It describes the ECS runtime, which is gone (ADR-47). |
| [user-service-infrastructure#18](https://github.com/VilnaCRM-Org/user-service-infrastructure/issues/18) | P1: Deliver and verify the real user-service workload through bootstrap-managed TEST/PROD deployments | CLOSE-OBSOLETE | It describes the ECS runtime, which is gone (ADR-47). |

## Move

| Item | Title | What | Reason |
| --- | --- | --- | --- |
| [crm-infrastructure#62](https://github.com/VilnaCRM-Org/crm-infrastructure/issues/62) | feat: serve the CRM user remote under /remotes/user/<version>/ from the crm static-web-server pods (E18) | MOVE | To crm, next to crm#419. |

## Rewrite

| Item | Title | What | Reason |
| --- | --- | --- | --- |
| [crm#436](https://github.com/VilnaCRM-Org/crm/issues/436) | S18.6: crm origin switch and 14-day soak | REWRITE | The crm has a first serve and a 7-day window, not a switch and 14 days (S18.6). |
| [bootstrap-infrastructure#347](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/347) | Cost control: cost-estimate gate on Pulumi previews, cost tags, node sizing guardrails, cluster cost visibility | REWRITE | The cost gate is the Contabo ledger; there are no cost tags. |
| [bootstrap-infrastructure#341](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/341) | State and data durability and DR: Pulumi state backend, pulumi protect, CloudNativePG backups and PITR, RTO/RPO and restore drill | REWRITE | The Pulumi state is in R2 now; name the drills of S1.14, S22.3 and S38.8. |
| [bootstrap-infrastructure#339](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/339) | Policy coverage: Pulumi CrossGuard for the post-migration AWS surface plus admission policies in cluster | REWRITE | CrossGuard and the AWS surface are gone; the admission policies stay. |
| [bootstrap-infrastructure#247](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/247) | Restore reliable merge gates and promotion results for bootstrap-infrastructure, consistent with the `deploy/prod` promotion model | REWRITE | The governance stack is gone; link the App of S37.18 and the ApplicationSet. |
| [bootstrap-infrastructure#218](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/218) | Reconcile GitHub onboarding from the governed repository catalog and feed Argo CD discovery (replaces per-service stack initialization) | REWRITE | The governance stack is gone; link the App of S37.18 and the ApplicationSet. |
| [bootstrap-infrastructure#190](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/190) | Security: alert intake must deduplicate and resist amplification (CICD-SEC-1, Low), for the interim alert path and alert-bridge | REWRITE | The interim path through AWS is gone; alert-bridge (S9.4) stays. |

## Questions to the owner

| Item | Title | What | Reason |
| --- | --- | --- | --- |
| [website#600](https://github.com/VilnaCRM-Org/website/issues/600) | Release audit: release v1.9.0 was edited | Who edited the release, and was it intended? | An audit found that release v1.9.0 was edited. |
| [website#518](https://github.com/VilnaCRM-Org/website/pull/518) | ci(#515): sign the release commit, clear the CVE census, fold in Dependabot bumps | Close it as overtaken? | Has conflicts since 2026-10-01; releases work again without it. |
| [php-service-template#138](https://github.com/VilnaCRM-Org/php-service-template/pull/138) | chore(#138): init commit | Close it unmerged? | A first commit of 2025 with conflicts and no description. |
| [php-service-template#12](https://github.com/VilnaCRM-Org/php-service-template/pull/12) | 11 add fuzzing and penetration testing | Close it unmerged and keep issue 11? | Fuzzing work for issue 11 with conflicts and 84,000 added lines. |
| [ui-toolkit#199](https://github.com/VilnaCRM-Org/ui-toolkit/issues/199) | UiBackToMain: the link's aria-label repeats its visible text | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#198](https://github.com/VilnaCRM-Org/ui-toolkit/issues/198) | Theme resolution: kit components fall back to the website theme when the ambient MUI theme is not a UiTheme — let a consumer pick the fallback variant without replacing its app theme | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#197](https://github.com/VilnaCRM-Org/ui-toolkit/issues/197) | AuthSkeleton: opt-in named section and CRM card layout, border and shadow | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#196](https://github.com/VilnaCRM-Org/ui-toolkit/issues/196) | UiInput / UiTextFieldForm: opt-in CRM field geometry and value typography | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#195](https://github.com/VilnaCRM-Org/ui-toolkit/issues/195) | UiInput: the error outline #DF7878 is 2.96:1 on white, under the WCAG 1.4.11 3:1 non-text contrast floor | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#194](https://github.com/VilnaCRM-Org/ui-toolkit/issues/194) | UiLink: every tone forces a rest colour and colour is not a prop; the fixed 1130px font-size rule overrides a consumer fontSize | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#193](https://github.com/VilnaCRM-Org/ui-toolkit/issues/193) | UiFooter variant="crm": value differences from CRM's footer (letter-spacing, lg/xl height clamp, :visited, logo element, link colours) | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#192](https://github.com/VilnaCRM-Org/ui-toolkit/issues/192) | UiForm: CRM submit parity — label ink under a primary with no contrastText, the sm-bound mobile weight rule, no loadingIndicator pass-through, no announcement in native mode | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
| [ui-toolkit#191](https://github.com/VilnaCRM-Org/ui-toolkit/issues/191) | UiButton: kit variant sx outranks the ambient MuiButton styleOverrides, native loading drops MuiButton-loading, and the text variant loses its letter-spacing | Is it done, so that it can be closed? | Commit d7596b9 (pull request 186) names this issue. |
