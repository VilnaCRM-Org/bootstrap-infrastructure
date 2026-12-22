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

Do the steps in this order. Steps 1 to 5 change nothing that runs today. The exact settings and the reasons are in the
design note, "Before the key exists".

1. **Old App key.** Remove `website` from the repositories that can read the organisation secret
   `VILNACRM_APP_PRIVATE_KEY`. Its workflow `autorelease.yml` uses the key, so first move that workflow to an environment
   secret that only `main` can read. The other repositories that read the key have the same problem.
2. **Review on `main` of `website`.** The classic branch protection asks for 3 approvals and the code owner, but it
   exempts `@Kravalg`, the App `vilnacrm-app` and all administrators, and it requires no check. Remove both names from the
   exemption list and enforce the rules for administrators. Require the checks by name, each from GitHub Actions
   (`integration_id: 15368`). If you move to the file `config/main-ruleset.json` of `website`, first delete its
   `bypass_actors` entry.
3. **Signing environment.** In `VilnaCRM-Org/website`, create the environment `publish`: deployment branches `main`
   only, no required reviewer, administrators may not bypass. Do this before any signing key exists. GitHub creates a
   missing environment on first use without protection.
4. **Release environment.** In bootstrap-infrastructure, create the environment `release` with the same three settings.
5. **Signing key (O1).** Follow [service-publish.md](service-publish.md#owner-key-set-up-human-only). Store
   `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` as environment secrets of `publish` in `website`. The library chart uses the
   same key in its own environment, see `docs/vilna-service-chart.md`.
6. **Release App, not yet.** Wait until steps 1 to 5 are done, S8.3 is a required check and the admission policies of S6.5
   are in `Deny`. Then register the organisation App `vilna-release`: no webhook, repository permissions **Contents write
   and Pull requests write** (Metadata read is automatic), no organisation permission. Install it on `website` only. Store
   its private key as the environment secret `RELEASE_APP_PRIVATE_KEY` of `release`, and delete the downloaded file. Set
   the repository variable `RELEASE_APP_CLIENT_ID` to its client ID. Later stories ask for more permissions one at a time.
7. **Switch on.** Set the repository variable `RELEASE_AUTOMATION_ENABLED` of bootstrap-infrastructure to `true`. Any
   other value stops new runs at once.
8. **Public packages.** After the first publish, make the packages `website`, `charts/website` and
   `charts/vilna-service` public. The clusters and this workflow read them without a credential.

The rulesets for `deploy/prod` and the tags `prod/*` come with S8.7. They must exist before the App may write that branch.

## Checks when something is wrong

| Message | Meaning |
| --- | --- |
| `platform/signing/cosign.pub is missing` | Owner step 5 is not finished |
| `a package is not published yet or is not public` | No publish yet, or owner step 8 is open |
| `cosign verify failed` | The build is not proven to come from `main` through `service-publish.yml`. Do not release it by hand |
| `does not descend from the released` | A downgrade, or `main` of the service was rewritten |
| `is not in a canonical form` | Someone edited `release.yaml`. Restore the last file that the App wrote |
| `changed after the plan was made` | Another release was merged meanwhile. The next run plans again |

To stop trusting an old version of `service-publish.yml`, raise `SIGNER_FLOOR` in `scripts/_release_signatures.py`.
Services must then pin a commit of our `main` that is not older.
