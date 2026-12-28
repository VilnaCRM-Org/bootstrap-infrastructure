# E37: stories and tasks to drop, and deviations (proposal)

**Only line 1 is decided:** the owner dropped S37.14 on 2026-12-27 ([decision](owner-decisions.md#dropped-stories)). The owner decides on each
other line. Until then the story stays open in `epics.md`. Nothing in the code
depends on these parts, and dropping them removes no code.

| # | What | Proposal |
| --- | --- | --- |
| 1 | S37.14, two versions of a frontend by cookie | **Dropped** |
| 2 | S37.9, copies of real requests to the canary | Drop |
| 3 | T37.4.4, a fallback Job for the metric plugin | Drop |
| 4 | T37.5.3, the internal header `x-vilna-shadow-verified` | Drop |
| 5 | T37.15.2, no rate limit for a synthetic token | Drop |

## 1. S37.14: version-level A/B for the frontends

**What it would do.** Some visitors get a whole other version of the site, chosen by the cookie `vilna_ab_bucket`.

**Why drop it.**

- Experiments with flags do the same for one feature, with a kill, an end date and a count of users. That is built.
- Two versions at once need a cache rule for this cookie at Cloudflare. The Free plan cannot put a cookie into the cache
  key. So HTML must not be cached at all while a test runs.
- A canary of days blocks every other release of the site, also a security fix.
- Nobody has asked for such a test yet.

**What is lost.** A test of something that a flag cannot switch, for example another framework or build.

**If it is needed later.** The cookie match works with the pinned versions
([record](shadow-canary-capabilities.md#results)). Nothing built now stands in the way.

## 2. S37.9: mirrored GET requests for static frontends

**What it would do.** The canary gets a copy of real GET requests, and its errors count before the first visitor.

**Why drop it.**

- The plugin ignores the step `setMirrorRoute` without an error, so a chart that uses it looks right and does nothing. The
  story itself says that a failed check closes it.
- A mirror with a fixed HTTPRoute works, but it would copy also when no canary runs.
- The smoke test and `deployed-verify.yml` ask the canary before the first visitor. Only static files would gain.

**What is lost.** An early signal from paths that no test opens. The first weight of the canary gives it a few minutes later.

**If it is needed later.** Check again when the plugin supports the step: `tests/k3d/shadow-canary/prove.py` tests it.

## 3. T37.4.4: fallback Job

It was meant for a metric plugin that does not work. The plugin works with the real controller, also with `Inconclusive`. A
second way to verify is a second thing to keep safe.

## 4. T37.5.3: internal header

It needs a check of the token before the route is chosen. Traefik with the standard Gateway API filters only after the
match, so the switch could never be turned on. The routes of a service with the shadow canary remove the header.

## 5. T37.15.2: rate limit by token

The rate limit will run at Cloudflare.
It is prepared and off ([Edge and logs](../../docs/edge-and-logs.md#turn-on-the-cloudflare-rules)), with 333
requests in 10 seconds. The proposal also covers the block by the reputation of an address (S37.15): there is no
exemption from it either. On the Free plan a rule can match only the path, no header. An exemption for the
addresses of the GitHub runners would also be one for strangers. The suites must stay below 300 requests in 10
seconds, which nobody has measured yet, and a run that is too fast gets 429 and fails visibly.

**If it is needed later.** It needs a paid plan, or a rate limit in Traefik behind the guard.

## Deviations to accept

These parts are built, but not as the story says. A "no" of the owner makes the line an open task.

| Story | It says | Built | Why |
| --- | --- | --- | --- |
| S37.5 | The header is removed while no canary runs | The guard always checks it, a wrong token gets 403 | One rule for every state. Visitors send no such header |
| S37.2, S37.5 | The App of the organisation rotates the tokens | A new App, only for this | The right to write environment secrets should not be on the App that merges releases |
| S37.6 | A managed route for the header | A static route | [S37.1](shadow-canary-capabilities.md#consequences) |
| S37.6 | Weights 5, 25 and 50 after the verification | The weights in `canary.steps` of the service | The service owns its steps |
| S37.6 | The smoke test runs again at later weights | Once, before the first visitor | Later the analysis of real traffic judges |
| S37.6 | A chart without a choice about the shadow canary fails its render | It is off by default. Refused is only on in prod and off in test | Else every service would need the setting before the tokens exist |
| S37.6 | An abort in test sets a failed status and sends a message | An alert after 15 minutes, no status | S8.8 dropped the status |
| S37.12 | The job runs in the namespace `flags` | In `flag-events`, better in one of its own | The key of an App does not belong next to a public service |
| S37.12 | It posts the result, with a recommendation (FR-97), to the issue of the experiment | A new issue with the users of each variant | No experiment has an issue field, and the method is open (OQ-ABSTATS) |
| S37.16 | Test traffic counts in the analysis of the canary | It does not | A few tests must not hide or cause an error rate |
| S37.11 | A full buffer drops the oldest events | The newest | Vector can only do this, and it has no counter. An alert notices a full buffer, or a loss of more than 100 events in 15 minutes |
| S37.18 | The registry is fresh within 5 minutes | Usually within 30, because GitHub may skip a scheduled run. At once after a kill | A start on merge needs an App |
| S37.18 | Only running experiments | An ended one stays while its flag can serve a variant | It still changes what people see |
| S37.19 | The fingerprint of a finding has the release | It has not | The same fault would open a new issue at every release |
