# E37: stories and tasks to drop (proposal)

**Nothing is decided.** The owner decides on each line. Until then the story stays open in `epics.md`. Nothing in the code
depends on these parts, and dropping them removes no code.

| # | What | Proposal |
| --- | --- | --- |
| 1 | S37.14, two versions of a frontend by cookie | Drop |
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
match, so the switch could never be turned on. The edge removes the header from every request.

## 5. T37.15.2: rate limit by token

The rate limit runs at Cloudflare. On the Free plan a rule can match only the path, no header. An exemption for the
addresses of the GitHub runners would also be one for strangers. The suites stay below the limit of 300 requests in 10
seconds, and a run that is too fast gets 429 and fails visibly.

**If it is needed later.** It needs a paid plan, or a rate limit in Traefik behind the guard.
