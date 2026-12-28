# Close-out of AWS and of the legacy repositories

How the time with AWS ends on GitHub: stories S11.1, S11.2, S11.4, S11.8 and S11.9 of
[epic E11](../specs/issue-307-k8s-native-platform/epics.md). The AWS accounts are empty since 2026-12-11, so nothing is destroyed here.

**Only an owner runs these commands.** None of them has been run yet, and the settings of GitHub were not read for this page. So every
part starts with a command that lists what is there. Never print or copy the value of a secret; the lists show names only.

| What | When | Way back |
| --- | --- | --- |
| [This repository](#this-repository) | Now | None for an environment, a variable or a secret. Create it again |
| [Five legacy repositories](#the-five-legacy-repositories), C1 to C3 | Both sites serve from the clusters | Switch Actions on again |
| The same, C4 to C9 | The P4 exit record is signed (S0.12) | An archive can be undone, a deleted secret cannot |
| [Exit check](#exit-check) | After the last archive | |

**Do not close the AWS account that holds the registration of the domains** (Route53 Domains) before they are at another registrar.
Without the registration both sites are gone.

## This repository

```bash
R=VilnaCRM-Org/bootstrap-infrastructure
```

Do the parts in this order, because without the name of a secret nobody remembers its key. **Rule for each secret, before its name is
deleted:** find out who issued it and reach one of these results.

- It is revoked at the issuer, or changed.
- It is still used by a live repository, which you name. Then delete only the copy here and do not revoke it.
- For an AWS key: it is deactivated and deleted in AWS, although the accounts are empty. One of them still controls the domains.

### Tokens and Apps first

1. `GH_ENVIRONMENT_ADMIN_TOKEN` was a personal token, if it was ever set. Its owner revokes it in their GitHub settings,
   Developer settings.
2. See that no rule still waits for a check of the old Apps. In the output, look for `Governance Promotion` and `Reviewed Source`:

   ```bash
   for repo in $(gh repo list VilnaCRM-Org --no-archived --limit 200 --json nameWithOwner --jq '.[].nameWithOwner'); do
     for id in $(gh api "repos/$repo/rulesets?per_page=100" --jq '.[].id'); do
       gh api "repos/$repo/rulesets/$id" --jq '.name as $n | .rules[] | select(.type == "required_status_checks")
         | .parameters.required_status_checks[] | "\($n): \(.context)"' | sed "s|^|$repo |"
     done
   done
   ```

   A classic branch protection is not in this list: look at Settings, Branches. If a rule names such a check, remove it from the
   rule first, or no pull request there can be merged.
3. Delete the App `vilnacrm-infrastructure-evidence`: settings of the organisation, Developer settings, GitHub Apps, the App,
   Advanced. All its keys stop working. If a second App for the statuses of `reviewed-source-publisher` exists, delete it too.

### Environments

No workflow on `main` names these 22. List what exists:

```bash
gh api "repos/$R/environments?per_page=100" --jq '.environments[].name'
```

These are the old ones:

```bash
cat > /tmp/old-environments <<'END'
governance governance-evidence governance-preview operations-alert-reconcile
prod prod-governance prod-governance-drift prod-governance-preview
prod-operator prod-operator-drift prod-operator-preview prod-preview
reviewed-pr-preview reviewed-source-publisher
test test-governance test-governance-drift test-governance-preview
test-operator test-operator-drift test-operator-preview test-preview
END
```

See which secrets are in them, names only, and follow the [rule](#this-repository) for each. The name of an
environment that does not exist gives an error 404:

```bash
for name in $(cat /tmp/old-environments); do gh secret list -R "$R" --env "$name" --json name --jq ".[] | \"$name \\(.name)\""; done
```

Then delete them. A name that is gone already gives an error 404, which is fine. An environment takes its secrets and variables with it,
for example `PULUMI_SECRETS_PROVIDER`, `PULUMI_PREVIEW_STACKS`, `OPERATIONS_TOPIC_ARN` and the `REVIEWED_SOURCE_` names.

```bash
for name in $(cat /tmp/old-environments); do
  gh api -X DELETE "repos/$R/environments/$name"
done
```

**Keep every other one,** above all `contabo-test`, `contabo-prod`, `contabo-test-drift`, `contabo-prod-drift`, `release`, `publish`,
`library-chart-publish`, `org-deploy-app` and `shadow-token-rotation` (S37.2).

### Variables and secrets

```bash
gh variable list -R "$R" --json name --jq '.[].name'
gh secret list -R "$R" --json name --jq '.[].name'
```

First let the checker look for readers. It must print `0 findings`:

```bash
uv run python scripts/close_out.py names --root . DEPLOYMENT_COORDINATOR_MODE GOVERNANCE_PROMOTION_APP_ID \
  GOVERNANCE_PROMOTION_APP_SLUG GOVERNANCE_PROMOTION_APP_PRIVATE_KEY PULUMI_ENABLE_AUTOMATION_STACK_TESTS \
  REVIEWED_SOURCE_PREVIEW_ACTIVE PULUMI_BACKEND_URL GH_ENVIRONMENT_ADMIN_TOKEN
```

Some workflows set a value of their own with the name `PULUMI_BACKEND_URL`. That is no reader of the variable on GitHub.

Do the same for the variables that begin with `AWS_`. The first line shows them. Go on only after `0 findings`; an empty list
without an error needs nothing more:

```bash
gh variable list -R "$R" --json name --jq '.[].name | select(startswith("AWS_"))' | tee /tmp/aws-names
xargs -r uv run python scripts/close_out.py names --root . < /tmp/aws-names
```

```bash
while read -r name; do gh variable delete "$name" -R "$R"; done < /tmp/aws-names
```

Then the others by name. The last two variables may not exist; an error 404 is fine:

```bash
for name in DEPLOYMENT_COORDINATOR_MODE GOVERNANCE_PROMOTION_APP_ID GOVERNANCE_PROMOTION_APP_SLUG \
  PULUMI_ENABLE_AUTOMATION_STACK_TESTS REVIEWED_SOURCE_PREVIEW_ACTIVE PULUMI_BACKEND_URL; do
  gh variable delete "$name" -R "$R"
done
```

```bash
for name in GOVERNANCE_PROMOTION_APP_PRIVATE_KEY GH_ENVIRONMENT_ADMIN_TOKEN; do
  gh secret delete "$name" -R "$R"
done
```

The secret of the App was probably in the environment `governance-evidence`; an error 404 is fine here too.

If the list of secrets shows a name that begins with `AWS_`, follow the [rule](#this-repository), run the checker for the name and
delete it in the same way.

**Keep** `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` and `R2_ACCOUNT_ID`. The workflows pass them on as `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`, because Pulumi speaks to Cloudflare R2 through its S3 interface. **Keep** also all variables that end in
`_AUTOMATION_ENABLED`, `RELEASE_AUTO_MERGE` and `RELEASE_APP_CLIENT_ID`.

The labels `aws`, `blocked-a1` and `well-architected` may stay: closed issues use them.

### Template sync

`template-sync-app.yml` and `template-sync-pat.yml` copy files from `infrastructure-template`, one of the legacy repositories. A sync
that works could bring its AWS files back. Until now it did not work: the last five scheduled runs of each failed. Switch both off:

```bash
gh workflow disable template-sync-app.yml -R "$R"
gh workflow disable template-sync-pat.yml -R "$R"
```

Then nothing here uses `PERSONAL_ACCESS_TOKEN`, `TEMPLATE_SYNC_PAT`, `TEMPLATE_SYNC_APP_ID` or `TEMPLATE_SYNC_PRIVATE_KEY`. If one is in
the lists above, follow the [rule](#this-repository) for it. The App of `VILNACRM_APP_ID` and `VILNACRM_APP_PRIVATE_KEY`, which
`template-sync-app.yml` reads from the environment `org-deploy-app`, is used by other repositories: **do not revoke its key.**

If the owner wants no other source for them, a pull request then removes the two files, their tests, their pages in `.github/` and,
for `template-sync-app.yml`, the environment `org-deploy-app` of this repository.

## The five legacy repositories

`api-gateway-infrastructure`, `crm-infrastructure`, `infrastructure-template`, `user-service-infrastructure` and
`website-infrastructure`. Make one issue here for each, from the template **Close a legacy repository**. Fill in the repository, who does it
and a second person who checks it. Tick a step only with its record.

After each tick the checker must print `0 findings`. It refuses a step that is ticked before an earlier one, a tick without a dated
record and a second reviewer who is the same person. It cannot know whether a record is true:

```bash
gh api repos/VilnaCRM-Org/bootstrap-infrastructure/issues/<number> --jq .body | uv run python scripts/close_out.py issue -
```

The commands below use:

```bash
L=VilnaCRM-Org/<legacy repository>
```

**C1. Both sites serve.** The records of S19.6 (website) and S18.6 (crm). On 2026-12-24 the crm is still missing.

**C2. Nothing live uses the repository.** Look at each place that names it. A link in a text may stay, a workflow, a build or a template
sync may not. If a live workflow needs it, stop here. The search shows at most 100 places and only what GitHub has indexed, so also
search clones of the live repositories (the first command for clones is in C5), and look at the
packages of the organisation that this repository published.

```bash
gh search code "$L" --owner VilnaCRM-Org --limit 100 --json repository,path --jq '.[] | "\(.repository.nameWithOwner) \(.path)"'
```

**C3. All workflows are disabled.** One switch stops every workflow and schedule. The second command must print `false`:

```bash
gh api -X PUT "repos/$L/actions/permissions" -F enabled=false
gh api "repos/$L/actions/permissions" --jq .enabled
```

**C4. The P4 exit record is signed** (S0.12): seven days without an SLO breach after the last first serve.

**C5. Secrets, variables and environments.** Before it, each maintainer signs in to Contabo, Cloudflare and GitHub, or their access is
retired by agreement. Write the names of the persons and the date into the record.

First list the names. `organization-` marks what the repository gets from the organisation, and `agents` are the
secrets of coding agents:

```bash
for app in actions dependabot codespaces; do gh secret list -R "$L" --app "$app" --json name --jq '.[].name'; done
gh variable list -R "$L" --json name --jq '.[].name'
gh api "repos/$L/environments?per_page=100" --jq '.environments[].name'
gh api "repos/$L/actions/organization-secrets?per_page=100" --jq '.secrets[].name'
gh api "repos/$L/actions/organization-variables?per_page=100" --jq '.variables[].name'
gh api "repos/$L/agents/secrets?per_page=100" --jq '.secrets[].name'
```

For each environment also `gh secret list -R "$L" --env <environment> --json name --jq '.[].name'`.

GitHub shows the other secrets of the organisation only on the side of the organisation. Skip a name with the visibility `selected`
whose list of repositories (see below) does not have this one:

```bash
for app in dependabot codespaces; do
  gh secret list --org VilnaCRM-Org --app "$app" --json name,visibility --jq ".[] | \"$app \\(.name) \\(.visibility)\""
done
```

**Then follow the [rule](#this-repository) for each secret,** for one of the organisation only after the search for
readers below. Write its name, the issuer and the result into the closing issue. Never write its value. If nobody knows the owner of an
AWS key, look in both AWS accounts for users of IAM and for a key of the root user.

A secret or variable of the organisation can have readers in other repositories. This shows which ones may read it; the second
command answers only for the visibility `selected`, otherwise it is every repository. For a variable write `variables` in place of
`secrets` in the paths. `STORE` is `actions`, or `dependabot` or `codespaces` for a name from that list:

```bash
STORE=actions
gh api "orgs/VilnaCRM-Org/$STORE/secrets/<name>" --jq .visibility
gh api "orgs/VilnaCRM-Org/$STORE/secrets/<name>/repositories?per_page=100" --jq '.repositories[].full_name'
```

Clone each of them that is not archived and let the checker look for the names. It knows only the default branch of the clone.
Also give it each repository whose workflows these call, because a called workflow reads the variables of its caller:

```bash
gh repo clone VilnaCRM-Org/<live repository> /tmp/live/<live repository> -- --depth 1
uv run python scripts/close_out.py names --root /tmp/live/<live repository> --root /tmp/live/<next one> <name> <name>
```

While it finds a reader, the secret stays, and the record names the reader. A job with an `environment:` may read a secret of the same
name from that environment; look at it before you write it down as a reader. With the visibility `selected`, take only this
repository off its list:

```bash
gh api -X DELETE "orgs/VilnaCRM-Org/$STORE/secrets/<name>/repositories/$(gh api "repos/$L" --jq .id)"
```

Then delete what has no reader (`--app` as in the list). The last two commands are for the organisation:

```bash
gh secret delete <name> -R "$L"
gh variable delete <name> -R "$L"
gh api -X DELETE "repos/$L/environments/<name>"
gh secret delete <name> --org VilnaCRM-Org --app "$STORE"
gh variable delete <name> --org VilnaCRM-Org
```

**C6. Apps, deploy keys and webhooks.** List them. The last command leaves out the address of the webhook, because it can hold a secret:

```bash
gh repo deploy-key list -R "$L"
gh api "repos/$L/hooks" --jq '.[] | "\(.id) \(.name) \(.events | join(","))"'
```

```bash
gh repo deploy-key delete <id> -R "$L"
gh api -X DELETE "repos/$L/hooks/<id>"
```

Take the repository off each App: settings of the organisation, GitHub Apps, Configure, Repository access. Delete an App that then has no
repository. If a live App had its key here, make a new key, store it where it is used, see one green run, and only then delete the old key.
`crm-infrastructure` had a workflow that made App tokens every hour: look there first.

**C7. Pull requests and issues.** Each needs a rule of section 9 of
[the strategy](../specs/issue-307-k8s-native-platform/migration-strategy.md) (S0.6): move, rewrite in the live repository, or close as
obsolete. One without a rule stays open until the rule is written into the closing issue.

```bash
gh pr list -R "$L" --state open --limit 200
gh issue list -R "$L" --state open --limit 200
```

```bash
gh pr close <number> -R "$L" --comment "<rule, and a link to the epic>"
gh issue close <number> -R "$L" --reason "not planned" --comment "<rule, and a link to the epic>"
```

**C8. The second reviewer** repeats the lists of C5 to C7. All are empty, except names of the organisation that the record of C5 gives a
live reader. They say so in a comment on the closing issue, from their own account; its link is the record.

**C9. Archive.** The repository stays readable. `gh repo unarchive` is the way back.

```bash
gh repo archive "$L" --yes
```

## Exit check

S11.9 is done when all five are true:

1. No active reference in any live repository. In this one the command must print `0 findings`; for another give its clone as `--root`:

   ```bash
   uv run python scripts/close_out.py references --root .
   ```

   It reads the list `docs/aws-references.json` of that repository, which says for each file why it may name AWS or Terraform. A line
   that the list does not describe is a finding. On 2026-12-27 one is left here: `AGENTS.md`, which only the owner changes.
   The job "Old names and ids" of `Platform Registers` runs the command on every pull request with `--limits`: there the open file
   passes while it has no more such lines than its `limit`. Lower the limit with every line that goes.
2. No name is left: the lists of [Variables and secrets](#variables-and-secrets) show no `AWS_` name for any live repository, its
   environments (`--env <environment>`) or the organisation (`--org VilnaCRM-Org` in place of `-R`).
   Look at the secrets of each `--app` of C5.
3. The cost ledger is at or under 125 USD with VAT and has no AWS line: `uv run python scripts/contabo_cost_ledger.py`.
   Over 125 USD the exit is refused: open an issue to change the servers or the budget.
4. The parity sign-off S0.13 is recorded. Without it the exit is refused.
5. No id of the plan is lost ([Old ids](#old-ids)): `python3 scripts/superseded_ids.py check` prints `0 findings`.

## Old ids

Issues, commits and records name risks, requirements, decisions and stories by their id. So an id that the plan gave up stays in its
document, marked as superseded, and its number is never used again. [`superseded-ids.json`](registers/superseded-ids.json) lists them with
a few words of each. The same job checks it on every pull request. It fails when a listed id is gone, is not marked any more or has
other words, when it is there a second time without the mark, when a marked id is not in the list, when an entry of the base
branch left the list or has other words, and when a number is missing in a row such as `R1`, `R2`, `R4`. It does not see that a **living** id was deleted
at the end of its row, or that one of no row such as `OQ-GF-2` was: a reviewer must see that.

To give up an id, mark it in its document and add it to the list. A table row begins with `**Superseded.**`; a heading ends with
`(superseded by …)`. "Superseded in part" means that the id is still valid. Never take a line out of the list.

## What still names AWS here, and why

The exact list is [`aws-references.json`](aws-references.json).

| Kind | What | Why it stays |
| --- | --- | --- |
| In use | `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` in the Contabo workflows, scripts and their tests | Names of the S3 interface of Cloudflare R2. The values are R2 keys |
| In use | `terraform-provider` | The Contabo provider reaches Pulumi through the Terraform bridge. There is no Terraform state |
| In use | Names of the backup plugin of PostgreSQL | It reaches R2 through its S3 interface and names its settings after AWS |
| In use | The archive of the logs and the signatures of `scripts/_sigv4.py` | They use the S3 interface of R2 |
| In use | `aws-lc` in the lock files of the Rust programs | A library for cryptography that runs in the program |
| In use | The [account baseline](account-baseline.md) | Two domains are still registered at AWS |
| In use | `ecr-public.aws.com/docker/library/redis` | A public mirror of the Redis image of Argo CD, without an account |
| Guard | Chart schema, pre-apply guard, edge spike, local cluster and their tests | They refuse AWS resources and role annotations, or keep AWS variables away |
| History | [ADRs](../specs/issue-307-k8s-native-platform/architecture.md), planning and evidence in `specs/`, closing records in `docs/` | Decision records. The removed AWS specs are listed in [Retired AWS platform](../specs/retired-aws-platform/README.md) |
| History | Five exceptions in `.gitleaks.toml` with paths of deleted files | The secret scan also reads the history, where these files still are. This text has no AWS word, so the list does not show it |
| Open | `AGENTS.md` | The owner replaces the text |
