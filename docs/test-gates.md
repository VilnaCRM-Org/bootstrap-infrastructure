# Test gates of a release

Epic E36 and story S37.3. A release already passes signatures, a canary with an analysis, a
soak in test and a watch in prod ([Service release](service-release.md)). This page describes
the additional gates. **All of them are off.** The state of each story is in
[E36 test gates: state of the stories](../specs/issue-307-k8s-native-platform/e36-test-gates-status.md).

## Switches

Repository variables. Without a value nothing changes for a running release.

| Variable | Repository | Effect when set |
| --- | --- | --- |
| `QUALITY_TARGET_REQUIRED` | service | `true`: a publish without the input `quality-target` fails and names the key. Works only after the service moved its pin of `service-publish.yml` |
| `RELEASE_LINK_CHECKS` | this one | `true`: a release pull request links the checks of the released commit |
| `DEPLOYED_VERIFY_ENABLED` | service | `true`: the caller of `deployed-verify.yml` runs |
| `DEPLOYED_VERIFY_REQUIRED` | this one | Services, separated by commas, whose suites must pass before prod |
| `CROSS_SERVICE_E2E_ENABLED` | this one | `true`: the cross-service suite runs every two hours |
| `CROSS_SERVICE_E2E_REQUIRED` | this one | Services, separated by commas, that need a green cross-service run |
| `DEPLOY_STATUS_ENABLED` | this one | `true`: the four commit statuses are written |

An unknown service name in a `_REQUIRED` variable stops the promotion with an error, so a
typing mistake never switches a gate off. Correct it within an hour, or the soak starts again.

## Quality target before the publish (S36.1)

`service-publish.yml` has the input `quality-target`, one make target of the caller. It runs on
the exact commit in a job without secrets, before anything is built, signed or pushed. A red
target ends the run, and `release-pr.yml` offers only commits whose publish run is green.

The website and the CRM run a quality job of their own in `publish.yml` before they call the
workflow. To switch over, a service first needs one target that prepares its own tools (the job
runs only `make <target>` on a plain runner) and covers the same checks. Then it moves the pin,
sets the input and removes its own job. Without a target the new job
only says so, and the publish goes on.

## Suites against the deployed site (S37.3, S36.2, S36.5)

`deployed-verify.yml` is a reusable workflow. It

1. waits until the site serves the commit of `release.yaml` (or fails at once, when
   `wait-minutes` is 0). The site reports a commit and no digest, and `release.yaml` ties the
   two together, so a `digest` from the caller is compared with that file. With `shadow: true`
   every question to the site carries the shadow token, so the canary answers and not the
   version of the visitors;
2. runs each make target of `suites` in a job of its own, with the address in `SITE_URL`;
3. refuses to publish a report that holds the shadow token, or that shows the header
   `x-vilna-shadow`, `x-vilna-synthetic` or `x-vilna-variant` on a foreign host. It reads HAR
   files, traces, JSON files and the zip files in them. It finds headers only beside a `url`, and the token as
   plain text, in UTF-16 and in base64. It refuses gzip, bzip2, xz and zstd files and does not
   recognise other packed formats;
4. asks the site again, so that a result never mixes two releases.

With `profile: prod` every target gets the end `-prod-safe`, for example
`test-deployed-e2e-prod-safe`. A repository without such a target fails; it never runs a spec
without the tag `@prod-safe`. `flags.` of the same environment is the only relay host.

Name the suites that write into a tenant in `api-suites`, not in `suites`. In prod they run only for a service with a
[synthetic tenant](qa-hooks.md#synthetic-tenants). Any other service is **untested** there: the output `conclusion` is `untested` and
the run is red, so neither the plugin of a canary nor a person can take it for a pass.

With `shadow: true` every target gets the end `-shadow`, in prod `-shadow-prod-safe`. **Such a target
must send `SHADOW_TOKEN` as the header `x-vilna-shadow` with every request to the origin of `SITE_URL`,
and to no other.** The plain target would test the version of the visitors and pass without
having seen the canary, so a repository without the twin fails.

### Switch it on for a service

1. Copy [the caller](examples/deployed-verify.yml) to `.github/workflows/deployed-verify.yml`
   and write a commit of `main` of this repository instead of `<COMMIT>`.
2. Put the tools of the suites into the local action `.github/actions/deployed-verify-setup`.
   The steps of `deployed-site-suites.yml` of the website are the model. The caller replaces
   that workflow. In the CRM it replaces `deployed-site.yml`, which waits for the same release;
   its only check for a deployed site today is `check-deployed-site`. The output of Memlab is in
   the log of its job, unless the target writes it to a file.
3. Only for a [shadow canary](shadow-canary.md), whose plugin starts the caller with the name of its
   `rollout`, and then `shadow` is on: write the targets with the end `-shadow` first. Then create the
   environments `deployed-verify` for test, which the website has already, and `deployed-verify-prod`, each
   with the branch rule `main` and the secret `VERIFY_SHADOW_TOKEN` with the token of that environment. Without the rule GitHub would give the token
   to the code of any branch, and so would a secret of the repository. Keep the block
   `secrets:` of the example, or the token arrives empty.
4. If the [rate limit of the edge](edge-and-logs.md#turn-on-the-cloudflare-rules) is on, keep the load suite below 333 requests in
   10 seconds. The rule knows no exception for tests.
5. Set `DEPLOYED_VERIFY_ENABLED` and start it once by hand.
6. When a few releases were green, name the service in `DEPLOYED_VERIFY_REQUIRED`.

The pin fixes the steps of the workflow. Its Python helpers always come from `main` of this
repository, like those of `release-pr.yml`, so a fix reaches every service.

**Cloudflare must let the suites in first.** On 2026-12-23 it answered GitHub's runners with 403
(website issue 549). While that lasts every run is red, and with step 6 nothing reaches prod.

A failure after a release or at night opens one issue, and the next one comments on it. The website has
`ci-health-alerts.yml` for this already: add `deployed verify` to its list there and leave out
the job `alert`.

### What the gate accepts

`promote.py` asks after the soak for the run that the push of the release started: the file
`deployed-verify.yml` on `main`, at the commit that names the release, which used the reusable
workflow at a commit of our `main`. A run that still runs is waited for, for four hours from its
start. A missing, skipped, cancelled, red or late run stops the promotion. GitHub out of reach
stops it too. To repeat a failed suite, re-run the failed jobs of that run.

## Cross-service suite (S36.3)

`cross-service-e2e.yml` registers a synthetic user at `api.vilnacrmtest.com`, gets a token with
the grant `client_credentials`, reads the user through the gateway and waits for the
notification. A failed step is tried once more; the summary shows both attempts and the step.

It cannot pass yet: the services behind that host do not run. When they do, the owner creates
the environment `cross-service-e2e` (only `main`) with the secrets `E2E_CLIENT_ID` and
`E2E_CLIENT_SECRET` of a client that exists only in test, and sets the variable
`E2E_NOTIFICATION_PATH`. That is a path with `{id}` for the user; no contract names it yet. Each
run leaves one user `e2e-<random>@example.com` in test.

The gate wants the newest run whose suite really ran to be green, and started after test served
the release. A run that the dispatch guard refused does not count, and a cancelled suite counts as
red. The status `deploy/test-e2e` counts from the merge of the release,
because it does not know the observations of `promote.py`. So it can be green a little earlier
than the gate.

## Commit statuses

`deploy-status.yml` writes `deploy/ci`, `deploy/verify`, `deploy/test-e2e` and `deploy/prod` on
the released commit, once an hour. `deploy/ci` also appears on the head of `main`. A
suite without a run has no status, and a run that is switched off in the service shows as red. A release that was rolled back shows a red `deploy/prod`. The
statuses only show; `promote.py` reads the runs themselves, so a forged status opens no gate.

The release App has no permission for this today. The owner adds "Commit statuses: write" and
accepts it for the installation before `DEPLOY_STATUS_ENABLED` is set; until then the run fails
when it asks for the token. The workflow requests a token with only this permission. With it the
key of the App could also write the status of a required check, so first bind each required check
of the rulesets to its app (GitHub Actions).

## Content of a canary and of prod (S36.4, S36.6)

* The library chart 0.12.0 has `contentSmoke`: a read-only k6 Job that looks for a marker text and
  for headers on the pages of the synthetic load. One bad answer aborts the Rollout. See
  [the chart](vilna-service-chart.md#content-smoke-s362-s364).
* After a promotion the job `watch` asks prod every 30 seconds which commit it serves and goes
  back when it does not settle. Its verdict is the status `deploy/prod`.
* The [uptime page](uptime-page.md) asks each public page once a minute and looks for a marker.
  It tells people and does not go back by itself.
* With little traffic the synthetic load supplies the requests of the analysis (S9.9). No data is
  inconclusive: the Rollout pauses and is never promoted.
