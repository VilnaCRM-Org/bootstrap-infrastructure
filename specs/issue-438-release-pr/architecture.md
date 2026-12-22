# From a website merge to prod: release and promotion design

Issue 438 (S6.3), with the design for S8.1, S8.2, S8.4, S8.5, S8.7 and S8.8. Written 2026-12-22 against `main` at `106b1cd`.
The operator steps are in [docs/service-release.md](../../docs/service-release.md).

## Which keys (accepted by the owner on 2026-12-22)

The plan has six GitHub identities. On 2026-12-17 the owner chose one App, `vilnacrm-app`, instead (issues 370 and
728). On 2026-12-22 the owner accepted this design: **one new narrow App for the website, and no GitHub key in a cluster
or a service repository**.

| Identity of the plan | Needed for the first website release? | Instead |
| --- | --- | --- |
| Org App that writes releases and `deploy/prod` | **Yes** | New App `vilna-release`, on `website` only, key in the environment `release` of this repository |
| `vilna-release-trigger` | No | `release-pr.yml` looks for new builds on a schedule; nothing dispatches it from outside |
| `vilna-status` | No | `promote.yml` asks the site itself which commit it serves |
| Read-only Argo CD App | No | The service repositories are public; discovery reads the tenant catalog (S8.1) |
| `vilna-dispatch`, `vilna-hook-relay`, `vilna-qa` | No | Used only by the verify plugin, flags and QA hooks, which are not in M-WEB |

The cosign key of S6.2 is a separate, existing owner step (O1). It is not counted here.

### Why not `vilnacrm-app` as the release writer

It would add no App, but its key does not protect anything today. The key is the organisation secret
`VILNACRM_APP_PRIVATE_KEY`, and `website` is one of the repositories that can read it (checked by name on 2026-12-22).
Anyone with write access to such a repository can push a branch with a workflow that uses the key. The App can write
contents, pull requests, workflows, statuses and organisation secrets in every repository where it is installed. If it
were the only writer of `deploy/prod`, every such person could move prod, and a status "created by the App" would prove
nothing.

It becomes a valid choice after its key has left the organisation secret. A code search on 2026-12-22
found it in eight repositories other than this one (autorelease, template sync and a few checks). Even then a stolen key would
reach the whole organisation, while the key of `vilna-release` reaches one repository. The workflow reads the App from a
variable, so either choice works without a code change.

**The key is a risk now, whatever is decided here.** With it, a person with write access to any of those repositories can
merge a pull request in `website` as the App. The owner closes this after the first release, see below.

### Reading the deploy state without a key

S8.4 wanted Argo CD Notifications to post commit statuses with the App `vilna-status`. That would put one key into both
clusters, so a compromised test cluster could also write prod statuses. Instead `promote.yml` asks the website which
commit it serves: `/version.json` comes from the image. There is nothing to steal and nothing to build in the cluster.

| Question | Answer |
| --- | --- |
| How does it know that a rollout ended? | Both commits answer during a canary, and only the old one after an abort. One commit in 20 uncached answers means that the rollout of that commit ended |
| How does it know that the analysis ran? | Not from the site. The reviewed chart at that commit must switch the analysis on, and rule VS26 of the library chart then refuses a canary without it. An analysis without enough traffic pauses the canary, and then two commits answer |
| Who can lie? | Whoever controls the test cluster or the Cloudflare zone. A false answer can only promote early. It cannot promote other code: signatures and origin are checked again |
| Where is the time kept? | In an artifact of the run. Only runs of this workflow at a commit of `main` are trusted, because a workflow on any branch may upload an artifact with the same name |

**What this cannot see:** a pod that crashes after the rollout while the others answer, or a slow page. Those are the
work of the analysis during the canary, and of S8.8 in prod.

### The one App, exactly

| | |
| --- | --- |
| Name | `vilna-release` |
| Repository permissions | Contents write, Pull requests write, Issues write (`hold-prod`, S8.7 and S8.8), Metadata read. Each job takes a token with fewer |
| Not needed so far | Commit statuses write only if S8.5 cannot do without it: a status can satisfy a required check that is not pinned to its App |
| Not granted | Workflows, Actions, Secrets, Environments, Administration, every organisation permission |
| Installed on | `VilnaCRM-Org/website` only |
| Key | Environment secret `RELEASE_APP_PRIVATE_KEY` of the environment `release` in bootstrap-infrastructure; `main` only, no administrator bypass, no reviewer |
| A stolen key could | Push branches to `website`, and open and merge pull requests as far as the rules of `main` allow. Once the App may write `deploy/prod` (S8.7), it could also move prod, see below |
| It could not | Change a workflow file, a ruleset or a secret, reach another repository, or sign an image |

The environment has no reviewer because a reviewer would have to approve every scheduled run. Metrics gate the
promotion, as the owner decided.

**What the key means once the App may write `deploy/prod`.** Whoever holds it can push an unreviewed commit and move
`deploy/prod` to it. The `release.yaml` of that commit can name any chart digest in the package
`ghcr.io/vilnacrm-org/charts/website`, signed or not, and every workflow of `website` with `packages: write` can push a
chart there. Argo CD would deploy it: it follows the branch and checks no signature. Our workflows verify signatures, but
a thief would not use them. **The clusters check no signature until S6.4.** The policies of S6.5 and the AppProject still
limit what such a chart can create.

So the key must not exist before the settings below are in place.

### Before the key exists

| # | Setting | Exactly |
| --- | --- | --- |
| 1 | Ruleset `deploy/prod: only the release App` | Branch `refs/heads/deploy/prod`; rules "restrict creations" and "restrict updates"; bypass only the App `vilna-release` |
| 2 | Ruleset `deploy/prod: history stays` | The same branch; rules "restrict deletions" and "block force pushes"; **no** bypass. It must be separate, because a bypass covers every rule of its ruleset |
| 3 | Two rulesets for tags `refs/tags/prod/*` | Like 1 for creations with the App as the only bypass; like 2 for updates and deletions without any bypass |
| 4 | Ruleset `release/*: only the release App` | Branches `refs/heads/release/*`; rules "restrict creations", "restrict updates" and "restrict deletions"; bypass only the App. Without it anybody with write access can push to the branch of an open release |
| 5 | Environment `release` in this repository | Deployment branches: `main` only. No administrator bypass. One secret |
| 6 | S8.3 | The shape check runs on every pull request to `main` of `website` and is a required check, pinned to GitHub Actions (`integration_id: 15368`) |
| 7 | S6.5 | The admission policies are in `Deny` in the cluster that would deploy |

A ruleset can name the App as bypass only after the App is registered. Create rows 1 to 4 between the registration of the
App and the storing of its key; the files are in `docs/rulesets/website`.

### After the first release (owner decision 2026-12-22)

Two settings that this design first asked for before the key are now manual steps after the first release. They are not a
technical condition of any workflow here.

| # | Setting | Exactly |
| --- | --- | --- |
| A | Rules of `main` in `website` | Pull request with at least one approval, code-owner review, approval of the last push, and stale approvals dismissed. Nobody on the bypass list: not `vilna-release`, not `vilnacrm-app`, no person. Required checks by name, each with `integration_id: 15368`, so that no other App can report them |
| B | `VILNACRM_APP_PRIVATE_KEY` | `website` removed from the repositories that can read it |

`vilnacrm-app` stays exempt until then, because the automatic version release pushes with it.

**The risk until A and B are done:** anyone with push access to a repository that can read that key can get unreviewed
code into `main` of `website`. The build is signed and attested like any other, because it does come from `main`. So
`release-pr.yml` also checks who merged each commit (`scripts/_release_origin.py`): only merges by a person on a reviewed
list count, and the version commits of the App count only when they hold no code. `promote.yml` repeats the check, because
a forged `release.yaml` would not pass through `release-pr.yml`.

**What still remains:** the App can add a commit to an open pull request after its review, and a listed person then merges
it. A forged record can bring such code to test, not to prod.

Proposed correction for A in `website`: its `config/main-ruleset.json` pins the checks to GitHub Actions, but gives an App
the bypass mode `always`. Set `bypass_actors` to an empty list before the file is applied. The live rulesets were not
changed for this design.

### How `deploy/prod` moves (amends FR-46 and FR-47, for the owner's information)

The plan moves `deploy/prod` by fast-forward to a commit of `main`, and a rollback resets it to an older tag. Together
these need a force push: after a reset, or after a rollback commit on top of `deploy/prod`, the next commit of `main`
is no fast-forward any more.

Instead `deploy/prod` is a **record branch**. Its first commit has no parent, and every commit holds only
`deploy/chart/release.yaml`. Every promotion and every rollback is the same operation: one new commit by `vilna-release`.

| Property | Result |
| --- | --- |
| Direction | The branch only moves forward. Nobody needs a force push, and row 2 has no bypass |
| History | Each commit is one deployment to prod, a rollback included. The tag `prod/<date>.<n>` names that commit |
| Content | A promotion writes exactly the record that was verified on `main`. A rollback writes exactly the record of an earlier `prod/*` tag |
| Races | The new commit names the commit that was read as its parent, and GitHub refuses it when the branch has moved. A promotion also refuses when the branch moved after the plan |
| Stops | A `hold-prod` issue is read again right before the branch moves. Only the owner lifts it. It never blocks a rollback |
| Rights | The commit never touches `.github/workflows`, so the App does not need the `workflows` permission. No workflow file lies on the branch, so a push to it starts nothing |

Argo CD reads only `release.yaml` from this branch; the code of a release is the commit in `source-sha`. The git file
generator checks out the head of the branch and needs no common history with `main`. The rulesets work by name and do not
depend on the history either.

### What protects `main` of `website` today

Read on 2026-12-22. Two mechanisms apply together:

| | Classic branch protection | Ruleset 29735634 |
| --- | --- | --- |
| Pull request | 3 approvals, code owner, approval of the last push, stale approvals dismissed | Required, with 0 approvals |
| Also | Signed commits, resolved conversations, no force push, no deletion | No force push, no deletion |
| Required checks | None: the list is empty | None |
| Who is exempt | Administrators (it is not enforced for them); `@Kravalg` and the App `vilnacrm-app` skip the review | `@Kravalg`, always: he can also push directly |

| Who | What the two really ask of a change to `main` |
| --- | --- |
| `@Kravalg` | Nothing. The release check refuses a direct push, because it has no pull request |
| A person with write access | A pull request with 3 approvals, one of them from the code owner. No check has to pass |
| An administrator | A pull request. No approval, no check |
| `vilnacrm-app` | A pull request. No approval, no check. It can open and merge it alone |

The last row is the gap. The App's key is an organisation secret that a workflow on any branch of `website` can read, so
**everyone with write access can merge unreviewed code by using the App.** Steps A and B above close it, after the first
release.

## The release record

`deploy/chart/release.yaml` has exactly two valid forms. Any other byte sequence is refused by `release-pr.yml`.
The website adds the placeholder:

```yaml
# Written only by release-pr.yml of bootstrap-infrastructure. Do not edit.
schemaVersion: 1
service: website
```

`release-pr.yml` replaces it with the full record:

```yaml
# Written only by release-pr.yml of bootstrap-infrastructure. Do not edit.
schemaVersion: 1
service: website
source-sha: "<40 lowercase hex characters>"
image:
  digest: sha256:<64 lowercase hex characters>
chart:
  version: "<major.minor.patch, optional pre-release>"
  digest: sha256:<64 lowercase hex characters>
```

- `source-sha` is the commit that was built, not the commit that merged the release.
- There are no image or chart names: they are always `ghcr.io/vilnacrm-org/<service>` and
  `ghcr.io/vilnacrm-org/charts/<service>`, so the file cannot point elsewhere.
- The image digest is the first `digest:` line, because the website's Makefile reads its predecessor there.
- The chart does not contain the image digest. The Application passes it as `vilna-service.image.digest` (S8.1).
- `release.yaml` itself must stay out of the packaged chart (`.helmignore`), or each release would change the chart.

### Where the chart comes from

Both environments take the chart from the registry (OCI), never from git: the Application's source is
`oci://ghcr.io/vilnacrm-org/charts/<service>` with the chart digest as revision. Git holds only `release.yaml`. The chart
digest covers the templates, the values of both environments and the packaged library, so the library must be inside the
chart when `service-publish.yml` packages it. Argo CD resolves no dependency.

### Who approves and merges a release PR

The author is the App, so a maintainer can approve it.

- **Until S8.3**, a person merges it. If the rulesets of `website` require the code owner of `/deploy/`, that is
  `@Kravalg` for every release.
- **With S8.3**, `vilna-release` merges its own pull requests. `main` gets three rulesets. Ruleset A requires a pull
  request and the checks; only `vilnacrm-app` can bypass it, for the push of the version number. One without any bypass
  refuses to delete or rewrite `main`. Ruleset B requires the review and the code owner, and only
  `vilna-release` can bypass it, only through a pull request.

The bypass does not open the rest of `/deploy/`, because the checks of ruleset A include the shape check: a pull request
of the App passes only when it changes `release.yaml` alone, and a pull request of a person fails when it touches that
file. CODEOWNERS needs no exception, and an exception would help nobody but a person.

The shape check must run code that the pull request cannot change. Required workflows of an organisation need a paid plan,
so the service calls `service-ci.yml` from `pull_request_target`: GitHub then takes the caller from `main`, and the job
checks out only `main` of this repository. It reads the pull request through the API and runs nothing of it. What
remains: a pull request can add a workflow that reports a check of the same name. See
[docs/service-release.md](../../docs/service-release.md#only-the-release-app-changes-releaseyaml).

## The chain

| # | Step | Runs in | Identity | Trusts | Proves before it acts |
| --- | --- | --- | --- | --- | --- |
| 1 | Merge a code change | `website` | A person | The rules of `main` | Three approvals, except for administrators and `vilnacrm-app` |
| 2 | Build, sign, publish, tag `source-<sha>` | `website`, reusable `service-publish.yml` pinned by commit | `GITHUB_TOKEN`, cosign key in the environment `publish`, OIDC | The pinned workflow | Both signatures and all attestations verify |
| 3 | Find the build, open the release PR | bootstrap `release-pr.yml`, every 15 minutes | Plan job: read-only token. Open job: `vilna-release` | This repository's `main`, the tenant catalog, `cosign.pub`. No tag and no text of the service repository | See "What is verified" |
| 4 | Merge the release PR | `website` | A person, or the App with `RELEASE_AUTO_MERGE` | Step 3 | The shape check, once it is required |
| 5 | Deploy to test | Test cluster | Argo CD, no credential | The catalog (`deploy.test`), `release.yaml` on `main` | The chart is pulled from the registry by digest |
| 6 | Canary and soak in test | Test cluster | None | The metrics of S9.1, S9.2 and S7.4 | AnalysisRuns |
| 7 | Check the release that `main` names now | bootstrap `promote.yml`, every 15 minutes | None | `/version.json` of test, the chart in Git | No hold, never deployed before, soak of the last 2 hours after another release, analysis on in test and prod, origin and signatures again |
| 8 | Commit the record to `deploy/prod`, tag `prod/<date>.<n>` | The same run, second job | `vilna-release`, only bypass actor of the ruleset | Step 7 | The plan is of this attempt and at most 20 minutes old; the record is still the one on `main`; `deploy/prod` has not moved; no hold is open |
| 9 | Deploy to prod | Main cluster | Argo CD, no credential | The catalog (`deploy.prod`), `release.yaml` on `deploy/prod` | The chart is pulled by digest |
| 10 | Watch the head of `deploy/prod` until it has a verdict; on failure hold, then restore the older record | Cluster: Argo Rollouts. GitHub: every run of `promote.yml` | Watching: none. Acting: `vilna-release` | `/version.json` of prod | The abort does not need GitHub. The older record comes from a tag, and only the watched commit is replaced |

No merge deploys to prod. Prod changes only when step 8 moves `deploy/prod`.

Step 10 depends on the branch and not on the run of step 8. Each commit there is healthy, rolled back, failed or unknown,
and only protected tags and the history of the branch say which. So a lost answer, a cancelled job or a crashed watch
leaves the state unknown: nothing is promoted, and the next run watches again. A workflow started from the cluster would
need the `vilna-dispatch` key. Failures after the verdict are the work of the alerts.

### What is verified before a release PR opens

Image and chart digests come from the registry tags `source-<sha>`. A tag is only a hint, because any workflow of the
service repository can move it. The release is refused unless, for the digests behind the tags:

1. image and chart carry a signature of the owner's key (`platform/signing/cosign.pub`; no key file, no release);
2. both carry a keyless signature whose certificate names this repository's `service-publish.yml` at a commit of our
   `main` not older than `SIGNER_FLOOR`, the repository `VilnaCRM-Org/<service>`, a push to `refs/heads/main`, and
   exactly this source commit. This also binds the image and the chart to each other;
3. the SBOM and provenance attestations exist with both methods, two statements each, and name this image and digest;
4. the source commit is on `main` of the service and descends from the released one;
5. every commit of `main` up to it was merged by a person on the reviewed list, or is a commit of an App without code.

The plan job does this without any write token. The job with the App key installs nothing and takes a token for one
repository and two permissions.

## Attackers

**Write access to `website`, no admin rights**

| Could | Could not |
| --- | --- |
| Today, read the `vilnacrm-app` key with a workflow on a branch and merge any change to `main` as that App, without a review. The change is then built and signed like any other, but the origin check refuses to release it and everything after it. Steps A and B of "After the first release" close the gap itself | Get a release for a branch, a fork or a local build: the certificate must show a push to `main` |
| Merge without a passing check once three people approved: no check is required | Read the cosign key or the `vilna-release` key: both environments admit only `main`, and the second one is in another repository |
| Move or delete `source-*` tags, which delays releases or makes the check refuse them | Release another service's artifact, or an older one |
| Edit `release.yaml` in a pull request, until S8.3 checks the author. The file parser refuses other forms, but a well-formed record with a foreign digest would reach **test** | Reach prod that way: `promote.yml` verifies the signatures of the record again |
| Close release PRs | Move `deploy/prod` or its tags |

**A stolen dispatch key.** There is none: no key can start these workflows from outside. A stolen session of a maintainer
could dispatch `release-pr.yml` and get a pull request for a build that passes every check above.

**Write access to bootstrap-infrastructure.** A branch workflow cannot enter the environment `release`. A change on
`main` needs two approvals and the code owner.

**Control of the test cluster.** It could report "healthy" too early and shorten the soak. It holds no key for GitHub.

## Dependencies that are not met yet

| Dependency | State | Effect |
| --- | --- | --- |
| S6.5 (#440), the admission policies in `Deny` | Pull request #856, in Audit mode; no M-WEB label, although S8.1 depends on it | **Required before the first deployment.** S8.1 refuses `deploy.test: true` and `deploy.prod: true` in CI until the policies are in `Deny` there |
| S8.3 (#459), shape check and merge by the App | Built, not required yet | Until then a person merges each release PR, and step 5 has no author check. The owner wants an automatic chain, so it belongs in the milestone |
| S6.4 (#439), signature check in the cluster | Not in M-WEB | Signatures are checked by our workflows, not by the cluster |
| S7.11 (#840) | Draft | The website chart needs the published library chart |
| S4.3 (#841), S7.4, S9.1, S9.2, S9.9 | Drafts or other agents | No canary, metrics or soak; `promote.yml` then finds nothing to promote |
| `deploy/verify` and `deploy/test-e2e` gates of S8.5 | S37.x, not in M-WEB | The website has no org-wide e2e status. Both gates stay out until S37 (decided on 2026-12-22) |

## Where the plan assumes one shared cluster

The implementation has two clusters: test is the rehearsal cluster, prod the main cluster, each with its own Argo CD.

- ADR-42 and strategy 3.4 put test and prod into one cluster as namespaces. Strategy 4.3, ADR-8 and FR-44 already say
  "each cluster runs its own Argo CD".
- S8.1 says "Applications `<service>-<env>`" without saying where. Each cluster creates only its own.
- S8.4 spoke of "the cluster" and one key. With two clusters the key would exist twice; reading the site needs none.
- S38.5 and FR-29 protect prod from test load inside one cluster. That protection is not needed between two clusters.
- Both clusters still create both namespaces of every tenant (`website` and `website-test`). It is harmless and is not
  changed here.
- `platform/` itself reaches both clusters from `main` at once. The platform promotion of S8.10 does not exist yet.

## Changes to the acceptance criteria of S6.3 (accepted by the owner on 2026-12-22)

| Criterion | Now |
| --- | --- |
| Dedicated trigger job in the publish flow | Dropped with the App. The publish flow only sets two registry tags in its last step |
| A dispatch passes service, digest and attestation reference | A maintainer's dispatch may pass a service and a source commit, never a digest. Signatures are found by digest |
| Forged, cross-service and downgrade fixtures; superseding; only `release.yaml` changes | Unchanged, with tests |
| Guard allows the trigger bot and the maintainers | Maintainers only |

## Alternatives not chosen

- **The release pointer in this repository** instead of `deploy/prod` in the service repository. It would need no App at
  all, but it gives up ADR-9 and ADR-10: the release would no longer be part of the service's history.
- **`GITHUB_TOKEN` of the service repository** opens the release PR. Every workflow on every branch has that identity, so
  no ruleset could tell it apart.
- **A reviewer on the environment `release`.** It would make every scheduled run wait for a person.

## Not verified

- Nothing ran against GHCR, a real signature or the App. No service has published yet, and no key exists.
- Creating `deploy/prod` as a branch without history through the API, and Argo CD reading such a branch. The rehearsal of
  the first promotion must show both.
