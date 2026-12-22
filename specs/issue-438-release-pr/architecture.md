# From a website merge to prod: release and promotion design

Issue 438 (S6.3), with the design for S8.1, S8.2, S8.4, S8.5, S8.7 and S8.8. Written 2026-12-22 against `main` at `106b1cd`.
The operator steps are in [docs/service-release.md](../../docs/service-release.md).

## Decision for the owner: which keys

On 2026-12-17 the owner chose one App, `vilnacrm-app`, over the plan's six identities (issues 370 and 728). The stories
below still assume the split. This design needs **one new narrow App and no key in a cluster or a service repository**.

| Identity of the plan | Needed for the first website release? | Instead |
| --- | --- | --- |
| Org App that writes releases and `deploy/prod` | **Yes** | New App `vilna-release`, on `website` only, key in the environment `release` of this repository |
| `vilna-release-trigger` | No | `release-pr.yml` looks for new builds on a schedule; nothing dispatches it from outside |
| `vilna-status` | No, if the deploy state is pulled | A read-only page per cluster that `promote.yml` reads (below) |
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
merge a pull request in `website` as the App. Owner step 6 of the runbook removes `website` from its readers.

### Reading the deploy state without a key

S8.4 wants Argo CD Notifications to post commit statuses with the App `vilna-status`. That puts one key into both
clusters, so a compromised test cluster could also write prod statuses.

| | A. Pulled state (recommended) | B. App `vilna-status` as planned |
| --- | --- | --- |
| New keys | None | One App key, sealed into two clusters |
| In the cluster | A small pod that may `get` the service's Application and Rollout and serves their state as JSON on the environment's own host name | Notifications configuration and a SealedSecret |
| On GitHub | `promote.yml` reads the page over TLS and records `deploy/test` and `deploy/prod` with the `vilna-release` token | `promote.yml` reads statuses and checks their creator |
| A thief gains | Nothing to steal | May set any status on `website` commits, also one that a ruleset requires |
| Who can fake "test is healthy" | Whoever controls the test cluster or the Cloudflare zone | The same, and whoever holds the key |
| Published | Service name, commit, digests, health, times. All of it is in the public repository already, except the health | Commit statuses |
| Effort beyond the plan | About 2 days: one add-on from two pinned upstream images, a route, a NetworkPolicy | None |

In both variants a faked "healthy" can only promote early. It cannot promote other code: `promote.yml` moves `deploy/prod`
only to a commit of `main` whose release it verifies again.

Variant A changes the text of S8.4 and the creator rule of S8.5 (`deploy/*` statuses come from `vilna-release`, and any
other creator still blocks). Work on S8.4 starts after the owner's choice. The fast abort does not depend on it: Argo
Rollouts aborts inside the cluster.

### The one App, exactly

| | |
| --- | --- |
| Name | `vilna-release` |
| Repository permissions | Contents write, Pull requests write, Issues write, Commit statuses write, Metadata read. S6.3 alone needs Contents and Pull requests |
| Not granted | Workflows, Actions, Secrets, Environments, Administration, every organisation permission |
| Installed on | `VilnaCRM-Org/website` only |
| Key | Environment secret `RELEASE_APP_PRIVATE_KEY` of the environment `release` in bootstrap-infrastructure; `main` only, no administrator bypass, no reviewer |
| A stolen key could | Push branches to `website`, open and merge pull requests as far as the rulesets of `main` allow, move `deploy/prod` to any commit and set statuses |
| It could not | Change a workflow file, a ruleset or a secret, reach another repository, sign an image, or make Argo CD deploy an artifact whose digest is not named in a `release.yaml` |

The environment has no reviewer because a reviewer would have to approve every scheduled run. Metrics gate the
promotion, as the owner decided.

The digest rule alone does not prove a signature: with a stolen key a thief could write a `release.yaml` that names an
unsigned chart. The clusters refuse that only when the policy-controller (S6.4) enforces signatures. S6.4 is not in
M-WEB.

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
- **With S8.3**, `vilna-release` merges its own pull requests. `main` gets two rulesets. Ruleset A requires a pull
  request and the checks, and nobody can bypass it. Ruleset B requires the review and the code owner, and only
  `vilna-release` can bypass it, only through a pull request.

The bypass does not open the rest of `/deploy/`, because the checks of ruleset A include the shape check: a pull request
of the App passes only when it changes `release.yaml` alone, and a pull request of a person fails when it touches that
file. CODEOWNERS needs no exception, and an exception would help nobody but a person. The shape check must run code that
the pull request cannot change. How to do that on the GitHub Free plan, where organisation rulesets may not be available,
is a question for S8.3.

## The chain

| # | Step | Runs in | Identity | Trusts | Proves before it acts |
| --- | --- | --- | --- | --- | --- |
| 1 | Merge a code change | `website` | A person | The rulesets of `main` | Review, once the owner requires one |
| 2 | Build, sign, publish, tag `source-<sha>` | `website`, reusable `service-publish.yml` pinned by commit | `GITHUB_TOKEN`, cosign key in the environment `publish`, OIDC | The pinned workflow | Both signatures and all attestations verify |
| 3 | Find the build, open the release PR | bootstrap `release-pr.yml`, every 15 minutes | Plan job: read-only token. Open job: `vilna-release` | This repository's `main`, the tenant catalog, `cosign.pub`. No tag and no text of the service repository | See "What is verified" |
| 4 | Merge the release PR | `website` | A person, or the App after S8.3 | Step 3 | S8.3 adds the shape check |
| 5 | Deploy to test | Test cluster | Argo CD, no credential | The catalog (`deploy.test`), `release.yaml` on `main` | The chart is pulled from the registry by digest |
| 6 | Canary and soak in test | Test cluster | None | The metrics of S9.1, S9.2 and S7.4 | AnalysisRuns |
| 7 | Choose the newest soaked release | bootstrap `promote.yml`, on a schedule | `vilna-release` | The deploy state of test | No hold, no failure, soak at least 1 hour, signatures again |
| 8 | Fast-forward `deploy/prod`, tag `prod/<date>.<n>` | The same run | `vilna-release`, only bypass actor of the ruleset | Step 7 | The target is a commit of `main` and descends from `deploy/prod` |
| 9 | Deploy to prod | Main cluster | Argo CD, no credential | The catalog (`deploy.prod`), `release.yaml` on `deploy/prod` | The chart is pulled by digest |
| 10 | Watch the canary; on failure reset, record, hold | Cluster: Argo Rollouts. GitHub: the run of step 8 | `vilna-release` | The deploy state of prod | The abort does not need GitHub |

No merge deploys to prod. Prod changes only when step 8 moves `deploy/prod`.

Step 10 stays in the promotion run on purpose: it watches the canary that it started and resets the branch at once. A
workflow started from the cluster would need the `vilna-dispatch` key. A scheduled check covers a failure after the
promotion has ended.

### What is verified before a release PR opens

Image and chart digests come from the registry tags `source-<sha>`. A tag is only a hint, because any workflow of the
service repository can move it. The release is refused unless, for the digests behind the tags:

1. image and chart carry a signature of the owner's key (`platform/signing/cosign.pub`; no key file, no release);
2. both carry a keyless signature whose certificate names this repository's `service-publish.yml` at a commit of our
   `main` not older than `SIGNER_FLOOR`, the repository `VilnaCRM-Org/<service>`, a push to `refs/heads/main`, and
   exactly this source commit. This also binds the image and the chart to each other;
3. the SBOM and provenance attestations exist with both methods, two statements each, and name this image and digest;
4. the source commit is on `main` of the service and descends from the released one.

The plan job does this without any write token. The job with the App key installs nothing and takes a token for one
repository and two permissions.

## Attackers

**Write access to `website`, no admin rights**

| Could | Could not |
| --- | --- |
| Today, merge any change to `main` alone: the ruleset requires a pull request but **no approval**. That change is then built, signed, released and promoted like any other. This is the largest gap; owner step 5 closes it | Get a release for a branch, a fork or a local build: the certificate must show a push to `main` |
| Read the `vilnacrm-app` key until owner step 6 is done | Read the cosign key or the `vilna-release` key: both environments admit only `main`, and the second one is in another repository |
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
| S6.5 (#440), Deny-mode `vilna-tenancy-rbac` and `vilna-tenancy-externalips` | Not started; has no M-WEB label, although S8.1 depends on it | **Still required before the first deployment.** S8.1 refuses `deploy.test: true` and `deploy.prod: true` in CI until both policies exist |
| S8.3 (#459), shape check and merge by the App | Not in M-WEB | Until then a person merges each release PR, and step 5 has no author check. The owner wants an automatic chain, so it belongs in the milestone |
| S6.4 (#439), signature check in the cluster | Not in M-WEB | Signatures are checked by our workflows, not by the cluster |
| S7.11 (#840) | Draft | The website chart needs the published library chart |
| S4.3 (#841), S7.4, S9.1, S9.2, S9.9 | Drafts or other agents | No canary, metrics or soak; `promote.yml` then finds nothing to promote |
| `deploy/verify` and `deploy/test-e2e` gates of S8.5 | S37.x, not in M-WEB | The website has no org-wide e2e status. S8.5 must treat a missing required gate as "not eligible", so the gate list for the website needs an owner decision |

S6.5 for this purpose is two ValidatingAdmissionPolicies with their bindings, an add-on project that may write those two
kinds, and fixtures for both the k3d run and helm-unittest: about 1 day. Its other policies start in warn mode and can
follow.

## Where the plan assumes one shared cluster

The implementation has two clusters: test is the rehearsal cluster, prod the main cluster, each with its own Argo CD.

- ADR-42 and strategy 3.4 put test and prod into one cluster as namespaces. Strategy 4.3, ADR-8 and FR-44 already say
  "each cluster runs its own Argo CD".
- S8.1 says "Applications `<service>-<env>`" without saying where. Each cluster creates only its own.
- S8.4 speaks of "the cluster" and one key. With two clusters the key would exist twice.
- S38.5 and FR-29 protect prod from test load inside one cluster. That protection is not needed between two clusters.
- Both clusters still create both namespaces of every tenant (`website` and `website-test`). It is harmless and is not
  changed here.
- `platform/` itself reaches both clusters from `main` at once. The platform promotion of S8.10 does not exist yet.

## Changes to the acceptance criteria of S6.3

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
- An App without the `workflows` permission may be refused when it moves `deploy/prod` over a commit that changes a file
  in `.github/workflows`. S8.7 must try this with a real token before the first promotion. If GitHub refuses, the owner
  has to choose between that wide permission and another form of `deploy/prod`.
