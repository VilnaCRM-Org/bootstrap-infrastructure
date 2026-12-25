# Run summary: crm#417, the platform side of the CRM

Date: 2026-12-23, Asia/Tbilisi. Flow: `devops-sdlc` (plan, implement, review, QA, draft pull request).
Requirements: [prd.md](prd.md). Runbook: `docs/crm-launch.md`.

## Decisions

| Decision | Reason |
| --- | --- |
| `deploy.test` is `false`, the website has `true` | The first release would arrive in a namespace without a rollouts controller |
| A second rollouts controller | v1.10.2 watches one namespace or all of them; all would need cluster-wide rights |
| One `promote.yml` for both services | `promote.py` trusts only the artifacts of this workflow |
| Live edge and observability values stay as they are | A change restarts Traefik during the website launch |
| `parked` in the chart of the holding page | `app` is its last host. Without the value the route needs a prune by hand |

## Reviews

Fresh agents, read-only.

| Head | Security | Code | Requirements |
| --- | --- | --- | --- |
| `1b861065` | FAIL: a broken file of `crm` stopped the website release run | REFUTED: wrong emergency stop and missing steps in the runbook | FAIL: no test pinned the CRM hosts |
| `86f35107` | PASS, two low findings | CONFIRMED, four small findings | |
| `7ee24ebe` | PASS | | |
| `f8501913`, `main` merged | PASS | | PASS, with the unit run and the e2e of the pull request as conditions |
| `6aa9234d`, after the first CI run | PASS | | |
| `66ee8b90`, after the review of the pull request, with #897 | PASS, two low findings about the runbook, fixed | | |

All findings of the change are fixed, except one low: the entry point of the synthetic load has no host per service.
The runbook has a check for it in step 2.

After `f8501913` came two edits of unit tests, `main` with #892, and the fixes for the first CI run: a type and a complexity
error in `contabo_preapply_guard.py`, parentheses in the conditions of `promote.yml` that the checker of the dispatch guard
needs, and the indentation of one fixture. None changes what the code does. The affected suites passed again (1282 tests).

## Checks on `f8501913`

| Check | Result |
| --- | --- |
| Affected unit suites | 3909 of 3910 passed. The one failure was a count that the merge of `main` made stale (4 tenants and 2 policy renders are 6, not 5). It is corrected, and that file and the one with a new test were run again: all passed |
| Coverage | 100 percent line and branch for every changed module except `contabo_preapply_guard.py`: 99 percent in this set, five older lines |
| helm-unittest, 14 charts | 293 passed |
| `platform_tree`, `platform_tenancy`, `platform_edge`, `platform_versions` | exit 0 |
| Renders of the 13 add-ons of `main`, for local, test and prod | Equal, except `admission-policies` as intended |
| Rehearsal of the launch pull requests on a copy, test and prod | The tree, tenancy and edge checks pass |

## CI

All checks were green on `66ee8b90`, with `Argo CD e2e` on k3d and kind and `Local Battery`. After it came only the runbook and
this file.

## Not run

No `pulumi preview`, no run of the changed `promote.yml` on GitHub, no second controller and no canary of the CRM on a cluster.

## Second pull request: the platform side of test

2026-12-24. It switches on in test what works without an image of the CRM: the second rollouts controller, the edge entries,
metrics, the status page and the cache rule. `deploy.test` stays `false`, so `app` stays on the holding page. It also puts the
decisions of the owner of that day into the runbook: automatic merges for `crm` too, one set of rules of `main`, one pull request
in `crm`, and the launch before the API exists.

| Head | Security | Code | Requirements |
| --- | --- | --- | --- |
| `3f1a5112` | PASS, low findings | REFUTED: five unit tests still expected the old state of test | FAIL: the same tests, and two pages disagreed about the start of the automatic merge |
| `697325f6` | PASS | CONFIRMED | PASS, if the runs are green |

All findings are fixed, except two: the load listener has no host per service (see above), and the caller of `service-ci.yml` in
`crm` belongs to the pull request there. The final head only merges `main` and adds this page; its reviews are in the pull request.

Runs on `697325f6`: 293 chart tests, the platform checks and the unit suite. In the suite 61 tests of one file found no space in
`/tmp`; that file passed when it was repeated (526 tests).

## Third pull request: serve `app` in test

2026-12-24. `deploy.test` is `true` for `crm`, and the holding page of test is parked, so Argo CD takes the first release of the
CRM and no other route claims `app`. The uptime page (#907) looks for the CRM on `app` of test instead of the holding page. The
vmalert test gets a case with real CRM traffic. The runbook says which steps are done. It was held back until steps 3 (d) and 4
of the runbook were done. On 2026-12-25 the first signed image and chart are published and public. The chart was pulled by
digest without a login and rendered with the test values, and both signature methods and all attestations were verified. The
checks and the reviews of the final head are in the pull request.

## Fourth pull request: the platform side of prod

2026-12-25. Step 10 of the runbook. It switches on in prod what the second pull request switched on in test: the second rollouts
controller, the edge entries, metrics, the synthetic load of the tenant and the cache rule for `app`. `deploy.prod` stays
`false`, and the holding page keeps `app`. Prod has no status page, but since #941 the cluster view shows its Applications, so
the runbook names it as the check. The checks and the reviews of the final head are in the pull request.
