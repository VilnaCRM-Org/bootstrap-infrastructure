# Adoption of the owner principles: prepared issues (S37.22, issue 748)

| Field  | Value                                                                                                        |
| ------ | ------------------------------------------------------------------------------------------------------------ |
| Status | Prepared 2026-12-24. **Nothing is opened**                                                                   |
| Source | Section 10.5 of `migration-strategy.md`, story S37.22 of `epics.md`, FR-103 of `prd.md`                      |
| Hooks  | [`docs/qa-hooks.md`](../../docs/qa-hooks.md)                                                                 |

## How to use it

The owner opens the issues, one at a time and in this order: the next one when the bundle of the one before has recorded the principles or has
a date for it. The label is `enhancement`. Write the number into the table.

| #   | Repository              | Issue                                                                 |
| --- | ----------------------- | --------------------------------------------------------------------- |
| 1   | `website`               | not opened                                                            |
| 2   | `crm`                   | not opened                                                            |
| 3   | `rust-service-template` | not opened                                                            |
| 4   | `php-service-template`  | not opened                                                            |
| 5   | `user-service`          | not opened                                                            |
| 6   | `api-gateway-service`   | not opened                                                            |
| 7   | `core-service`          | not opened                                                            |
| 8   | `notification-service`  | not opened. Only its owning session writes it, after S17.1 (#558)     |

**Gate (T37.22.4) waits.** The gate script of S0.8 (#376) does not exist, so nothing lists a missing bundle yet. When it is built, the P2 gate reads the
table above and names each repository without a recorded adoption.

## Comment for the tracker (#312)

> **Owner principles (FR-103).** Each service and frontend adopts them in its own bundle. There is one issue per repository, opened one at a
> time; the list is in `specs/issue-307-k8s-native-platform/adoption-issues.md`.
>
> **QA agents:** their logic belongs to the team-lead plugin and is out of scope here. The infrastructure provides only the hooks (`docs/qa-hooks.md`).
>
> **Expected of every frontend:** static site generation; one routing source (routing JSON); assets compressed before the release; caching, with
> immutable assets; HTTP/3 where the edge supports it; a budget for the critical path; performance targets that are only ever raised; Web
> Vitals of real users.

## Text for every issue

Each issue starts with its own text below and ends with this block:

> Scope: only this repository. The logic of the QA agents belongs to the team-lead plugin. The platform provides only the hooks:
> `docs/qa-hooks.md`, `docs/shadow-canary.md` and `docs/experiments.md` of `VilnaCRM-Org/bootstrap-infrastructure`.
>
> `deployed-verify.yml` (S37.3) exists, switched off. Copy the caller from `docs/examples/deployed-verify.yml`.
>
> Done when the bundle of this repository records which story delivers each point, or why a point does not apply.
>
> Source: S37.22 (VilnaCRM-Org/bootstrap-infrastructure#748), FR-103.

## 1. website

Title: `Adopt the owner principles: verification on GitHub, shadow canary, experiments, QA hooks, speed`

> Verification:
>
> - [ ] Declare the suites for `deployed-verify.yml`: e2e, visual, axe, Lighthouse, memlab, k6 smoke, content check
> - [ ] For the shadow canary: a target with the end `-shadow` for each suite, `-shadow-prod-safe` in prod, that sends the token to the shadow (`docs/test-gates.md`)
> - [ ] Add the thin `workflow_dispatch` caller: pinned by SHA, correlation id in `run-name`, the environments `deployed-verify` (test) and `deployed-verify-prod`
> - [ ] Tag the read-only specs `@prod-safe`
> - [ ] Accept the header route of the shadow canary
>
> Synthetic traffic and experiments:
>
> - [ ] Under the cookie `vilna_synthetic=qa-agent`: no analytics request, and Sentry events tagged `synthetic: qa-agent`. Contract and check:
>   "The cookie for pages" in `docs/qa-hooks.md`
> - [ ] The bucketing cookie `vilna_ab_bucket`
> - [ ] Only if the owner keeps S37.14: A/B of whole versions, keyed on that cookie
>
> Speed, the expectation for every frontend:
>
> - [ ] Static site generation from one routing source (routing JSON)
> - [ ] Assets compressed before the release, and caching with immutable assets
> - [ ] HTTP/3 where the edge supports it
> - [ ] A budget for the critical path, and performance targets that are only ever raised
> - [ ] Web Vitals of real users

## 2. crm

Title: `Adopt the owner principles: verification on GitHub, shadow canary, experiments, QA hooks, speed`

> Every point of the issue of `website`, which is copied here, and:
>
> - [ ] The visual suite is part of the declared suites
> - [ ] Only if the owner keeps S37.14: A/B of whole versions, keyed on `vilna_ab_bucket`
> - [ ] A/B by flag inside the app, through OpenFeature

Copy the list of `website` into the issue, so that it can be ticked there.

## 3. rust-service-template

Title: `Carry the owner principles, so every Rust service inherits them`

> Belongs to S12.11.
>
> - [ ] The declaration of the suites and the template of the thin caller
> - [ ] Middleware for the shadow, synthetic and variant headers
> - [ ] The hook for a synthetic tenant (contract in `docs/qa-hooks.md`)
> - [ ] The mapping of the forced variant into the evaluation context, with `gofeatureflag: {exporterMetadata: {forced: true}}` ("Force a variant" in `docs/experiments.md`)

## 4. php-service-template

Title: `Carry the owner principles, so every PHP service inherits them`

> Belongs to S13.7.
>
> - [ ] The declaration of the suites and the template of the thin caller
> - [ ] Handling of the shadow, synthetic and variant headers
> - [ ] The hook for a synthetic tenant (contract in `docs/qa-hooks.md`)
> - [ ] The mapping of the forced variant into the evaluation context, with `gofeatureflag: {exporterMetadata: {forced: true}}` ("Force a variant" in `docs/experiments.md`)

## 5. user-service

Title: `Adopt the owner principles: verification on GitHub, synthetic tenants, experiments`

> - [ ] Declare the suites for `deployed-verify.yml`: API e2e, Schemathesis, k6 smoke
> - [ ] For the shadow canary: a target with the end `-shadow` for each suite, `-shadow-prod-safe` in prod, that sends the token to the shadow (`docs/test-gates.md`)
> - [ ] Add the thin `workflow_dispatch` caller: pinned by SHA, correlation id in `run-name`, the environments `deployed-verify` (test) and `deployed-verify-prod`
> - [ ] Tag the read-only specs `@prod-safe`
> - [ ] Mark a synthetic tenant and add the refusal test (contract in `docs/qa-hooks.md`)
> - [ ] A read-only role for the synthetic accounts in prod
> - [ ] Map the forced variant into the evaluation context, with `gofeatureflag: {exporterMetadata: {forced: true}}` ("Force a variant" in `docs/experiments.md`)
> - [ ] Experiment flags with their metadata

## 6. api-gateway-service

Title: `Adopt the owner principles: token guard, shadow host, refusal of writes`

> - [ ] Validate the shadow and the synthetic token for the `api` host, with two accepted values each. Remove the token before the request goes on
> - [ ] Remove the internal and the variant headers that a client sends without a valid token
> - [ ] Serve `shadow-api.<domain>`
> - [ ] Only if the owner keeps T37.15.2: no rate limit of the gateway itself for a valid synthetic token, never for an address. The limit of the edge stays (decision 15 of `edge-logs-status.md`)
> - [ ] Refuse a write with a QA token to a tenant that is not synthetic: 403 and a log line (contract in `docs/qa-hooks.md`), with the refusal test
> - [ ] Keep synthetic requests apart in the log of the access decisions
> - [ ] Declare the suites for `deployed-verify.yml`, add the thin caller and tag the read-only specs `@prod-safe`

## 7. core-service

Title: `Adopt the owner principles: verification on GitHub, synthetic tenants, experiments`

> Every point of the issue of `user-service`, which is copied here, and:
>
> - [ ] The mark of the synthetic tenant follows the rules for shards (section 3.13 of the strategy)

Copy the list of `user-service` into the issue, so that it can be ticked there.

## 8. notification-service

This story does not write the issue. S17.1 (#558) hands these notes from section 10.5 to the session that owns the repository:

- Declare the suites and the smoke, and add the thin caller.
- Mark synthetic recipients.
