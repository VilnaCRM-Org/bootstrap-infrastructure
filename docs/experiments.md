# Experiments

An experiment is a flag that serves several variants. It lives in the repository of its service, in
`deploy/flags/test.yaml` or `deploy/flags/prod.yaml`. This page has the rules for these files, the kill and the list of
all experiments (S9.6, S37.10, S37.13, S37.18).

**Nothing here is on yet.** No cluster runs the flag service, and no service has a flag file. [What waits for
what](#what-waits-for-what) has the list, [Switch it on](#switch-it-on) the steps of the owner.

## The flag file

The flag service is the GO Feature Flag relay. The files have its format, plus the block `experiment`, which the relay
ignores.

```yaml
website.hero:
  codeDefault: plain
  variations: {control: plain, blue: blue}
  experiment:
    owner: "@VilnaCRM-Org/website-owners"
    hypothesis: A blue hero brings more sign-ups.
    metrics: {primary: signup_rate, secondary: [bounce_rate]}
    guardrails:
      - name: errors
        query: sum(rate(http_errors_total[5m])) > 1
    killCondition: A guardrail is broken for 5 minutes.
    control: control
    startDate: "2027-01-10"
    maximumDurationDays: 14
    qaRules: [qa-blue]
  targeting:
    - name: qa-blue
      query: qa-agents eq "website.hero=blue"
      variation: blue
    - name: qa
      query: qa eq true
      percentage: {control: 50, blue: 50}
  defaultRule: {variation: control}
  scheduledRollout:
    - date: 2027-01-10T09:00:00Z
      defaultRule: {percentage: {control: 99, blue: 1}}
    - date: 2027-01-12T09:00:00Z
      defaultRule: {percentage: {control: 95, blue: 5}}

website.search:
  codeDefault: false
  variations: {"on": true, "off": false}
  targeting:
    - {name: qa, query: qa eq true, variation: "on"}
  defaultRule: {variation: "off"}
```

`website.search` has no block `experiment`. It is a ladder flag: it brings one new feature step by step to everybody.

| Field of `experiment` | Meaning |
| --- | --- |
| `owner` | GitHub name of the person or team that answers for it |
| `hypothesis` | What should get better, and why |
| `metrics` | `primary` decides. `secondary` is a list, and may be missing |
| `guardrails` | At least one, each with a name and a query. The query returns something only while the guardrail is broken |
| `killCondition` | When it must be killed |
| `control` | The variation without a change |
| `startDate` | The first day, in quotes |
| `maximumDurationDays` | 1 to 365. **The end date is not written down.** It is `startDate` plus these days, at 00:00 UTC |
| `minimumSampleSize` | May be missing. How many users a decision needs, at most 50000 |
| `qaRules` | Only in test, may be missing. The rules that [force a variant](#force-a-variant) |

The key of the flag is also the key of the experiment. The schemas are in `scripts/schemas/`.

## The rules

`scripts/flags_lint.py` checks them. In a pull request of a service it is the check `flags / Flags lint`.

| Rule | Why |
| --- | --- |
| The key is `<service>.<name>`, in small letters, at most 100 characters | Two services never use the same key |
| All fields above are there, and no unknown field | A mistake in a name is found |
| `codeDefault` is the value of `control`, for a ladder flag `false` | Without the flag service everybody sees the old behaviour |
| `codeDefault` and the value of a variation never change, also after a kill. A new default is a new key | Every step is measured against `control`. Else one merge could give everybody the new value |
| A ladder flag has two variations, one `true` and one `false` | A kill then has one meaning |
| `defaultRule` serves only `control` or `off`. More users come only in `scheduledRollout` | The history of the steps stays in one place |
| The steps are 0, 1, 5, 25, 50 and 100 percent. No step up is skipped | A fault meets few users first |
| Before the first step there is the rule `qa` with the query `qa eq true` | The testers see it first |
| A rule for any other group counts like a step: at most 5 percent | A group must not be a way around the steps |
| More than 5 percent needs the signed availability record | Decision of the owner (S36.44) |
| A new or changed step is not in the past | One merge must not jump over a step. This holds for a new flag too |
| After the end date an experiment may only be [killed](#the-exception-for-a-kill) | It must not run on unseen |
| No step lies before `startDate`, and before that day no other rule serves a variant | The guardrails are judged only from `startDate` on |
| While an experiment runs, `startDate` stays and `maximumDurationDays` does not grow. For more time, kill it and start it again | Else its end could move for ever |
| The block `experiment` stays while the experiment serves its variants | Else the flag would lose its end date |
| A flag that leaves the file is not used in the code any more. Documents do not count | The code must not ask for a flag that is gone |
| No aliases, no key twice, `on` and `off` in quotes | YAML has several ways to read them |

The end date fails **every** pull request that touches the file, also one for another flag. Kill the experiment first.
The check runs only for a pull request, so an experiment that nobody touches goes on after its end date. The registry
then lists it as `ended`.

### The exception for a kill

The check compares the new file with the one on `main`. When a flag changes only into the kill shape, it passes, also
after the end date. The kill shape of an experiment is:

- `defaultRule` serves only `control`;
- every rule in `targeting` serves only `control`, but the rules in `qaRules` stay in test;
- `scheduledRollout` is gone.

A ladder flag gets `disable: true`, and the code then uses `codeDefault`. Any other change in the same flag makes it an
ordinary change, with all rules. A kill does not wait for a mistake in another flag of the file.

The release App may write nothing but this: the file must be, byte for byte, what `scripts/flag_kill.py` makes from the
file on `main`, for exactly one flag.

### Run it on your computer

```bash
uv run python scripts/flags_lint.py files --service website --environment test \
  --base old.yaml deploy/flags/test.yaml
```

- `--base` is the file before the change. Without it only the new file is checked.
- `--code <repository> --code-revision <commit>` is needed when a flag was removed.
- `--availability-record <file>` is the only way to more than 5 percent. The file must name the service and its RTO and
  RPO. Its form is in `scripts/schemas/availability-record.schema.json` and is temporary: S36.44 will define the real
  one. **The script cannot prove a signature.** The review of the owner on that file is the signature. The check on
  GitHub passes no record, so there more than 5 percent always fails today.

### The check in a service

The service adds this workflow. `pull_request_target` takes it from `main`, so a pull request cannot change the check
that judges it. Its code is only searched, never run, and the job has no secret.

```yaml
name: flags

on:
  pull_request_target:
    branches: [main]
    types: [opened, synchronize, reopened, edited]

permissions: {}

jobs:
  flags:
    permissions:
      contents: read
      pull-requests: read
    uses: VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/flags-lint.yml@<40-hex commit SHA>
```

Do not add a filter for paths. A required check that does not start blocks the pull request for ever.

The publish workflow of the service also needs `deploy/flags/**` in `paths-ignore`, next to the release file. Without it
every kill builds a new image.

For a pull request with an experiment there is a [template](../.github/PULL_REQUEST_TEMPLATE/experiment.md). Copy it into
the service, to the same path. It does not change the usual template: it is used only with `?template=experiment.md`.

## Kill an experiment

Start **Flag Kill** (`flag-kill.yml`) on `main`, by hand or:

```bash
gh workflow run flag-kill.yml -R VilnaCRM-Org/bootstrap-infrastructure -f repository=website \
  -f experiment=website.hero -f environment=test -f reason="Errors doubled since 10:00"
```

Everybody can read the reason. Write no secret and no personal data into it.

1. The guard admits `Kravalg`, `dmytrocraft`, `vilna-dispatch[bot]` and `vilna-hook-relay[bot]`, and nobody who starts the run of
   somebody else again.
2. The job `plan` writes the kill and checks it with the rules above. It has no token that can write. It refuses an
   unknown service, flag or environment, a missing reason, and a flag that serves only `control` already.
3. The job `open` has the token of `vilna-release` for this one repository. It opens a pull request from
   `release/flag-kill-<flag>-<environment>` that changes only the flag file.
4. It merges exactly the commit that it has checked. It tries for 7 minutes, until the required checks have passed.
   **It never skips a check.** GitHub decides about every try.
5. If it cannot merge, the pull request stays open for a person, and an issue `Flag kill pending: ...` says so. The run
   is red. An outage before the pull request exists opens the same issue. A refused request opens none.

It merges only where all of this is true, and else it leaves the pull request to a person:

- `main` of the service requires `release / Release shape` and `flags / Flags lint` from GitHub Actions;
- a ruleset asks for a person for every file but the release file and the two flag files;
- the App has no bypass in any ruleset of `main`;
- the rules for `release/*` exist.

Start it again as often as you like. An open kill is tried once more. One that is behind a changed flag file is closed
and made new. A flag that a kill has already stopped ends green.

Two limits:

- Two kills of the same file at the same moment: the second one can fail, because the file has changed. Start it again.
- The way back is an ordinary pull request. The App writes nothing but a kill in this workflow.

### What the key of the App can do with flags

With step 3 of [Switch it on](#switch-it-on), a thief of the key of `vilna-release` can merge any open pull request that
changes only flag files, when its checks are green. Anybody can open one. `flags / Flags lint` allows a pull request of
the App itself only the exact kill, but one of somebody else gets the usual rules: new experiments, and up to 5 percent
of the users. There is one gap: the check does not know the default in the code. A **new** key that the code already asks
for, with another `codeDefault`, reaches everybody. So the damage is a flag for up to 5 percent of the users, or for
everybody if it is a new key, and no code. Without step 3 a person must review, and the kill waits
for that person. The owner decides between the two.

### The drill

The target is at most 2 minutes from the start to `control` for everybody (NFR-36). `scripts/flag_kill_drill.py`
measures it. **Nobody has measured it yet**, because the flag service runs nowhere. Only the logic of the script is
tested.

Each run kills a real experiment in test, so prepare one drill experiment for each run, ten for the ten kills of S37.13. Make the relay
reachable, for example with a port forward, and use a token that may start workflows here:

```bash
GH_TOKEN=$(gh auth token) uv run python scripts/flag_kill_drill.py --repository website \
  --relay http://127.0.0.1:1031 website.drill-{1..10}
```

It finds a user who does not get `control`, starts the kill, and asks the relay every second until that user gets it. It
prints a table with the maximum and the median, and fails above 120 seconds. Put the table into issue 739.

The checks of GitHub alone can take more than a minute. If the drill fails, the owner decides what to change.

### An alert that kills

`alert-bridge` (S9.4) is not built. This is its contract:

- It starts a kill only for an alert that is firing and has the label `flag_kill: "true"`.
- It takes `repository`, `experiment` and `environment` from the labels with these names, and `reason` from the annotation
  `summary`: one line, at most 500 characters.
- It uses the App `vilna-dispatch`, like the A/B analysis. If GitHub refuses the start, it tries again and opens an issue.
- It starts a kill once for each alert. A second start does no harm.

A [rule](examples/alert-bridge/guardrail-rule.yaml) and the [call](examples/alert-bridge/dispatch.json) that it must cause are
checked by the unit tests. The A/B analysis asks the guardrails too, but only when every variant has enough users. An alert
is the way for a fault that cannot wait.

### How often the relay asks GitHub

The kill needs a relay that reads the files at least every 30 seconds. That is 120 calls in an hour for each file and
each pod of the relay. A token of GitHub has 5000 calls in an hour, and the relay gets one of its own for each environment.

| Services with a flag file | Pods of the relay | Calls in an hour | Share |
| --- | --- | --- | --- |
| 2 | 2 | 480 | 10 % |
| 5 | 2 | 1200 | 24 % |
| 8 | 2 | 1920 | 38 % |

Up to 20 files times pods it stays below half. Above that, take a longer time or a second token.

## The registry

`experiments-registry.yml` reads the flag files on `main` of all services in the
[tenant catalog](platform-tenancy.md) and writes `experiments.json`. It is an asset of the release `experiments-registry`
of this repository, and always has the same address:

```text
https://github.com/VilnaCRM-Org/bootstrap-infrastructure/releases/download/experiments-registry/experiments.json
```

Its schema is `scripts/schemas/experiments.schema.json`. Each entry has the key, the environment, the repository, the
owner, the state, `control`, the dates and all variants. An experiment is in the list as long as its flag can
serve a variant to somebody, so until its kill. S37.18 wants ended experiments left out; the list keeps them, because their variant is still served. `planned` means that its start date is not reached, `ended` that its time
is over and the kill is still missing. Not in the list are ladder flags, and an experiment that only forced QA sessions
can see: a killed one looks the same.

- A malformed flag file fails the run, and no part of the new list is published. **The last good list stays.** Look at
  `generatedAt` to see how old it is.
- A failed scheduled run opens an issue through `nightly-failure-alert.yml`.
- It runs every 30 minutes, and GitHub drops many scheduled runs. After a kill
  it runs at once. An ordinary merge is **not** in the list within 5 minutes, as S37.18 asks: for that a service would have
  to start the workflow, with a token of an App. A maintainer can start it by hand.
- For a moment during a replacement the address gives 404. Try again.

### Force a variant

The registry names two ways for each variant:

| Field | Way | State |
| --- | --- | --- |
| `header` | The request has `x-vilna-variant: <flag>=<variant>` and a token of the class `shadow` | **Waits.** The gateway and the relay cannot turn it into the context of the flag yet (OQ-VARIANT) |
| `qaContext` | The session sets the field `qa-agents` to `<flag>=<variant>` in the context of the flag. A rule in `qaRules` answers it | Works with the relay as it is, only in test |

`qaContext` is empty when no rule forces this variant. In prod it is always empty, because the lint refuses `qaRules` there.

The context that a service sends to the relay:

| Field | Value |
| --- | --- |
| `targetingKey` | A hash of the session or the user, never the plain name |
| `qa` | `true` only for a tester whom the server knows |
| `qa-agents` | Only for a QA session: `<flag>=<variant>` |
| `gofeatureflag` | Only for a QA session: `{"exporterMetadata": {"forced": true}}`. The counting then leaves the session out. A plain field `forced` does not reach the log of the relay |

**The server sets `qa`, `qa-agents` and `gofeatureflag`, never the browser.** Else any visitor could choose a variant. The
[public host](feature-flags.md#public-host) refuses a question with one of them, so a page that needs them lets its server ask.

If the extension of the relay never comes, `qaContext` in test stays the only way.

## What waits for what

| Not there yet | What it means today |
| --- | --- |
| The relay in the clusters (S9.6), and the flag files of `website` and `crm` | Nothing to kill and an empty list |
| The Apps `vilna-dispatch` and `vilna-hook-relay` ([QA hooks](qa-hooks.md)) | Only the two maintainers can start a kill |
| `alert-bridge` (S9.4) | No alert starts a kill by itself |
| The secret `FLAG_KILL_SLACK_WEBHOOK_URL` | Only the issue tells about a kill that is not merged. With it Slack hears of it too |
| The availability record (S36.44) | No flag goes above 5 percent |
| The header for a variant (OQ-VARIANT) | [`qaContext`](#force-a-variant) in test |
| The counting ([Flag events](flag-events.md)) | Nobody counts the users of an experiment, and no guardrail ends one |
| The poll of the relay, at most every 30 seconds (T37.13.2) | It comes with the relay. The 2 minutes depend on it |
| The drill on a cluster | The 2 minutes are a target, not a result |

## Switch it on

All steps are for the owner. No workflow creates an App, a token, a ruleset or a variable. A kill uses the App
`vilna-release` and its key in the environment `release`, which exist already ([Service release](service-release.md)).

Do step 1 to 4 for each service, **in this order**.

1. Merge the workflow `flags` from [above](#the-check-in-a-service), with the newest commit of `main` here. Open any pull request
   and wait for the check `flags / Flags lint`.
2. Add `flags / Flags lint` from GitHub Actions (`integration_id: 15368`) to the required checks in the ruleset
   `main: checks`. Check it. **Before step 3 it must be required:** without it the App could merge any content of a flag file.
   Also require branches to be up to date (`strict`). Else a pull request that was green before a kill can be merged after
   it without a new check, and can bring the experiment back.

   ```bash
   gh api "repos/VilnaCRM-Org/website/rules/branches/main?per_page=100" \
     --jq '.[] | select(.type == "required_status_checks") | .parameters | .strict_required_status_checks_policy, .required_status_checks[].context'
   ```

   Expected: `true` and the names of the checks, with `flags / Flags lint` among them.
3. In the ruleset `main: code needs a person` ([Automatic releases](automatic-releases.md#1-keep-code-behind-a-person)) add the
   two patterns `!deploy/flags/prod.yaml` and `!deploy/flags/test.yaml` after `!deploy/chart/release.yaml`. Then nobody
   has to review a flag file by this ruleset. The classic protection still asks for a review, except from the accounts
   on its bypass list.
4. Add `deploy/flags/**` to `paths-ignore` of the publish workflow.
5. Switch on the kill, and try it with a drill experiment in test:

   ```bash
   gh variable set FLAG_KILL_ENABLED --body true -R VilnaCRM-Org/bootstrap-infrastructure
   ```

6. Switch on the registry, and start it once by hand:

   ```bash
   gh variable set EXPERIMENTS_REGISTRY_ENABLED --body true -R VilnaCRM-Org/bootstrap-infrastructure
   gh workflow run experiments-registry.yml -R VilnaCRM-Org/bootstrap-infrastructure
   ```

7. If you want the notice in Slack too: create an incoming webhook for one channel in Slack, and store it. The command asks
   for the value:

   ```bash
   gh secret set FLAG_KILL_SLACK_WEBHOOK_URL -R VilnaCRM-Org/bootstrap-infrastructure
   ```

Without step 3 the kill still opens its pull request, and a person merges it.

The Apps for the hooks are created as [QA hooks](qa-hooks.md) says. They get no right to merge: they only start this
workflow.

**Way back.** Delete the variable, and nothing starts any more. To take the right away from the App, first remove the two
patterns of step 3, and only then the required check of step 2.
**Before you remove that check, promote the last kill to prod**, or move `BASELINES` in `scripts/_release_origin.py`. The
[check of the history](service-release.md#who-may-merge-released-code) reads the rules of today: without the check it
no longer trusts the kills that the App merged, and refuses every later release.
