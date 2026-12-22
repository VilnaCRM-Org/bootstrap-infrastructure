# Service releases

`.github/workflows/release-pr.yml` turns a published build of a service into a pull request that changes only
`deploy/chart/release.yaml` in the service repository. Merging that pull request deploys the build to test, never to
prod. The design, the trust analysis and the exact form of `release.yaml` are in
[specs/issue-438-release-pr/architecture.md](../specs/issue-438-release-pr/architecture.md).

## How it works

1. `service-publish.yml` ends a publish by tagging the image and the chart with `source-<commit>`.
2. Every 15 minutes the job `plan` reads the tenant catalog (`platform/tenancy/tenants/`). For each service it takes the
   newest commit of `main` that has both tags and is newer than the released one, and verifies the signatures and
   attestations. It has no write token.
3. For each verified build the job `open` takes a token of the release App for that one repository, opens the pull
   request from the branch `release/<commit>` and closes the App's older release pull requests.

A build that fails a check opens nothing and fails the run; other services are not affected. A service without
`release.yaml` on `main`, without a newer build or without public packages is skipped with a message.

Closing a release pull request by hand rejects that build: it is not proposed again until a maintainer names it.

## Manual run

A maintainer can start the workflow with two optional inputs. `service` limits the run to one service. `source-sha`
releases that published commit of `main` instead of the newest one; it must still be newer than the released commit.
There is no input for a digest.

## Owner steps

Nothing runs until step 4. Do the steps in this order.

1. **Signing environment.** In `VilnaCRM-Org/website`, create the environment `publish`: deployment branches `main`
   only, no required reviewer, administrators may not bypass. Do this before any key exists. GitHub creates a missing
   environment on first use without protection.
2. **Signing key (O1).** Follow
   [service-publish.md](service-publish.md#owner-key-set-up-human-only). Store `COSIGN_PRIVATE_KEY` and
   `COSIGN_PASSWORD` as environment secrets of `publish` in `website`. The library chart uses the same key in its own
   environment, see `docs/vilna-service-chart.md`.
3. **Release App.** Register the organisation App `vilna-release`: no webhook, repository permissions Contents write, Pull
   requests write, Issues write, Commit statuses write (Metadata read is automatic), no organisation permission. Install
   it on `website` only. In bootstrap-infrastructure create the environment `release`: deployment branches `main` only,
   no required reviewer, administrators may not bypass. Store the App's private key there as the environment secret
   `RELEASE_APP_PRIVATE_KEY`, and delete the downloaded file. Set the repository variable `RELEASE_APP_CLIENT_ID` to the
   client ID of the App.
4. **Switch on.** Set the repository variable `RELEASE_AUTOMATION_ENABLED` of bootstrap-infrastructure to `true`. Any
   other value stops new runs at once.
5. **Review on the service.** In ruleset 29735634 of `website`, require one approval from someone other than the last
   pusher, and dismiss stale approvals. Today it requires none, so one person can ship to prod alone.
6. **Old App key.** Remove `website` from the repositories that can read the organisation secret
   `VILNACRM_APP_PRIVATE_KEY`. `website` uses it in `autorelease.yml`, so first move that workflow to an environment
   secret that only `main` can read. The other repositories that read it have the same problem.
7. **Public packages.** After the first publish, make the packages `website` and `charts/website` public. The clusters
   and this workflow read them without a credential.

The rulesets for `deploy/prod` and the tags `prod/*` belong to S8.7 and are not needed yet.

## Checks when something is wrong

| Message | Meaning |
| --- | --- |
| `platform/signing/cosign.pub is missing` | Owner step 2 is not finished |
| `a package is not published yet or is not public` | No publish yet, or owner step 7 is open |
| `cosign verify failed` | The build is not proven to come from `main` through `service-publish.yml`. Do not release it by hand |
| `does not descend from the released` | A downgrade, or `main` of the service was rewritten |
| `is not in a canonical form` | Someone edited `release.yaml`. Restore the last file that the App wrote |
| `changed after the plan was made` | Another release was merged meanwhile. The next run plans again |

To stop trusting an old version of `service-publish.yml`, raise `SIGNER_FLOOR` in `scripts/_release_signatures.py`.
Services must then pin a commit of our `main` that is not older.
