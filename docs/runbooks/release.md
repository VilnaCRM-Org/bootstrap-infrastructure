# A release: promote, hold, roll back

Issue [#716](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/716) (S36.34). What to do when a release of the
website or the CRM must go faster, must not go, or must come back. How it works is in [service release](../service-release.md).
Nothing here needs `kubectl`. Never use `make measure-site` against prod while a canary runs: its requests count as visitors.

The commands need `gh`, signed in as a maintainer. They use:

```bash
BI=VilnaCRM-Org/bootstrap-infrastructure; SERVICE=VilnaCRM-Org/website
```

| You want | Go to |
| --- | --- |
| Visitors see a bad version now | [Roll back](#roll-back) |
| No release may reach prod for now | [Hold prod](#hold-prod) |
| A good release does not reach prod | [Promote](#promote) |

## Roll back

1. **Open a hold,** or the next newer release goes to prod by itself:

   ```bash
   gh issue create -R "$SERVICE" --label hold-prod --title "Hold prod" --body "Rolled back, see the runbook"
   ```

2. **Start the rollback.** Without a tag it takes the release before the one that is in prod now:

   ```bash
   gh workflow run service-rollback.yml -R "$BI" -f service=website
   ```

   To take an exact one, add `-f tag=<tag>`. This shows the tags, the newest first:

   ```bash
   gh api --paginate "repos/$SERVICE/git/matching-refs/tags/prod/" \
     --jq '.[].ref | select(test("^refs/tags/prod/[0-9]{8}[.]")) | ltrimstr("refs/tags/")' | sort -rV
   ```

3. **Look at the run.** It must be green and say which release replaced which:

   ```bash
   gh run list -R "$BI" --workflow service-rollback.yml --limit 3
   ```

4. **See it from outside.** The commit must be the one of the older release:

   ```bash
   curl -s https://vilnacrm.com/version.json
   ```

   Repeat it a few times. During a canary the bad version is gone about 3 minutes after the commit. After a finished canary the
   old version runs all steps of a canary again, about 20 minutes, and both versions answer meanwhile.

| The run says | Do |
| --- | --- |
| `has no such tag` | Take a tag from the list of step 2 |
| `failed in prod or was rolled back` | That release never comes back. Take an older tag |
| `there is no other tagged release to go back to` | Nothing older can serve. Correct the service and release again |
| An HTTP error from GitHub | Another run changed prod at the same time. Look at it, then start step 2 again |

**What a rollback cannot do:** test has none. There, revert the commit in the service and release again. A rollback changes no
database and no add-on of the platform; for an add-on revert its commit, see [a stuck application](stuck-application.md).

The release that was replaced never returns. Correct the cause in the service, and release a newer version. Then `@Kravalg`
closes the issue of step 1. Only the owner can lift a hold.

## Hold prod

An issue with the label `hold-prod` in the repository of the service stops the next promotion at once, also one that is about to
write. It does not stop a canary that already runs in prod: for that, [roll back](#roll-back).

```bash
gh issue create -R "$SERVICE" --label hold-prod --title "Hold prod" --body "Why, and until when"
```

See all holds:

```bash
gh issue list -R "$SERVICE" --label hold-prod
```

`@Kravalg` closes the issue to lift it. An issue that the workflow opened after a failed deployment tells why; read it first.
While a hold is open the two hours in test do not count, so the next release needs a little over two hours after it.

## Promote

A release goes to prod by itself when test has served it for two hours. To see what is missing:

```bash
gh workflow run promote.yml -R "$BI" -f service=website
```

Open the run. Its summary names the first gate that the release does not pass. After you pass it, the next run can name another one.

| It says | Do |
| --- | --- |
| Only time is missing | Nothing. The run waits. Merge no newer release until it is in prod, because a new one starts the time again |
| A hold | [Hold prod](#hold-prod) |
| `several commits answer` | A canary runs or is paused in test. After 40 minutes see [CanaryNeedsAttention](../observability.md#when-canaryneedsattention-fires) |
| `test does not serve ... after its merge` | The canary in test was aborted. If a bad one ran less than 20 minutes before, release again. If not, look for the cause in the service |
| `on deploy/prod has no verdict` | [The state of a deployment](../service-release.md#the-state-of-a-deployment) |
| Anything else | [Checks when something is wrong](../service-release.md#checks-when-something-is-wrong) |

There is no way around the gates, on purpose: nobody writes `deploy/prod` by hand. In an emergency an older version is the quick
way, not a newer one.

## Afterwards

Write what happened into the issue: when it was seen, when visitors had a good version again, and the cause. After a drill or a
real incident put the date into the [inventory](README.md#inventory).
