# E36 test gates: state of the stories

State on 2026-12-26, for S36.1 to S36.6, S36.20 and S37.3. "Before" is what the code did already;
"now" is what this change adds, switched off. The guide is
[Test gates of a release](../../docs/test-gates.md). A drop is a proposal to the owner only.

| Story | Before | Now | Still open |
| --- | --- | --- | --- |
| S36.1 (issue 683) | Partly: both frontends run their own quality job before the publish, and a red publish run is never released | Input `quality-target`, a missing key can be an error, link in the release pull request, `deploy/ci` | Services move their pin and set the input |
| S36.2 (issue 684) | Partly: canary analysis, soak and prod watch | Promotion gate on the suites, `deploy/verify`, deadline, content smoke in the chart | The Rollout waits for GitHub only with the plugin of S37.4, which is built and off. The k3d run. A service without suites gets no `deploy/verify` instead of a red one, so an unused gate shows nothing; the gate itself refuses it once it is required |
| S36.3 (issue 685) | Open | Suite, gate and `deploy/test-e2e` | The backends do not run in test; the address of the notification is unknown. Two choices differ from the story: the suite is a workflow of its own, because it tests no single service (T36.3.1), and it runs every two hours instead of after each promotion (T36.3.2); the gate asks for a run after test served the release |
| S36.4 (issue 686) | Partly: prod watch with a rollback, and the uptime page that looks for a marker every minute | Content smoke that aborts a canary, `deploy/prod` | The k3d run. The uptime page reports a failure and starts no rollback |
| S36.5 (issue 687) | Partly: the website has all suites but the visual one, by hand only | Nightly run in the caller, one issue for repeated failures | Cloudflare answers GitHub's runners with 403; a visual suite for a deployed site; the CRM has no browser or load suite for a deployed site |
| S36.6 (issue 688) | Met, except for the abort after 60 minutes: synthetic load, no data pauses, failing requests abort | The reaper of S37.4, off | Switch it on |
| S36.20 (issue 702) | Open | Nothing | See below; a drop is proposed |
| S37.3 (issue 729) | Partly: the suites of the website, and `deployed-site.yml` of the CRM, which waits for the released commit and checks it | Reusable workflow, checks of commit, digest and reports, caller with the inputs of the plugin `github-verify` (S37.4), check of the canary behind the shadow token | The callers in the service repositories, `@prod-safe` specs, header injection in the suites; the API suites and Schemathesis of the backends, which do not run in test yet; T37.3.8 below. The zizmor lint of the website and the CRM refuses a caller without a commit, and so does the gate |

## Proposed drops

**S36.20, previews of pull requests in test.** Not built, because each way needs a guard to be
loosened, and that is not for this change to decide:

* the platform tree check allows exactly three ApplicationSets and only known projects (PT008,
  PT011);
* the clusters run only signed images by digest, and an image of a pull request is not signed;
* a preview needs a wildcard host name, a tunnel rule and an Access rule;
* test is one small server, which also carries the canaries of the releases.

If previews are wanted, a static export of the two frontends on a separate host is cheaper and
runs no foreign code in the cluster.

**T37.3.8, stress and spike load as a Job in the cluster.** The admission policy allows only the
load of the library chart, and the chart allows at most 20 requests a second. On a test cluster of one node such a run
measures the node, and it would disturb the canaries.
