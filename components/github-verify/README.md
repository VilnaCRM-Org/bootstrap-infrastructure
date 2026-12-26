# github-verify

One Go program with two jobs for the canary of a service (S37.4):

- `plugin`: a metric plugin of Argo Rollouts. It starts `deployed-verify.yml` in the repository
  of the service and turns the result of the run into the result of the analysis.
- `reaper`: aborts a Rollout that an inconclusive analysis has paused for 60 minutes. It never promotes. Only the code
  ensures that: its right to patch `rollouts/status` covers the whole status, and RBAC cannot narrow it.

`install <file>` copies the program to a file. The init container uses it, because the image has
no shell.

Everything is **off**. The add-ons `argo-rollouts` and `argo-rollouts-<service>` render it only with
`verify.enabled: true`.

## Results

| What happens | Result | Effect on the Rollout |
| --- | --- | --- |
| The run ends with `success` before the deadline | `Successful` | The canary goes on |
| The run ends in any other way (`failure`, `cancelled`, `timed_out`, ...) | `Failed` | Abort |
| A run that was found is not finished at the deadline | `Failed` | Abort |
| GitHub is down, refuses the dispatch, limits the rate or answers something unknown | `Inconclusive` | Pause. A person decides, or the reaper aborts after 60 minutes |
| The repository is not on the list of the platform, or the configuration is wrong | `Inconclusive` | Pause |

The plugin never returns a provider error, because Argo Rollouts would count that as a failure.
Set `inconclusiveLimit: 0` on the metric. A cancelled run counts as `Failed` on purpose.

## Contract with the caller workflow (S37.3)

The names are in `internal/contract/contract.go`, and only there.

- Workflow: `.github/workflows/deployed-verify.yml` on the branch `main` of the service. An
  analysis cannot choose another one.
- Every input is a string:

| Input | Content |
| --- | --- |
| `target_host` | Host of the canary |
| `shadow_token_secret` | **Name** of the secret with the shadow token, never the token |
| `image_digest` | `sha256:...` of the canary |
| `rollout` | Name of the Rollout |
| `profile` | `test` or `prod` |
| `correlation_id` | UUID of the measurement |

- **`run-name` must contain `${{ inputs.correlation_id }}`.** GitHub returns no run id for a
  dispatch, so this is the only way to find the run again.
- The conclusion of the run is the result. A check that may fail must not fail the run.
- **The caller must not trust its inputs.** Whoever may start workflows in the repository
  chooses them, and a job sends the token to `target_host`. So the caller needs a guard for the
  starter (`vilna-dispatch[bot]` and the maintainers), a fixed list of hosts, and one fixed
  secret instead of a lookup by `shadow_token_secret`. It refuses every other value.
- Only a run of `main` that a dispatch started counts. A run of another branch with the same
  id is ignored.

The metric of an AnalysisTemplate:

```yaml
provider:
  plugin:
    vilnacrm/github-verify:
      repository: VilnaCRM-Org/website
      targetHost: vilnacrmtest.com
      shadowTokenSecret: VERIFY_SHADOW_TOKEN
      imageDigest: "{{args.image-digest}}"
      rollout: website
      profile: test
      deadline: 45m # optional, 1m to 3h, default 45m
```

An unknown field makes the result inconclusive. The measurement keeps `correlation-id`,
`deadline`, `dispatched-at`, `run-id` and `run-url` as metadata.

## At most one dispatch

The controller stores the correlation id before the plugin starts the run. A dispatch is never
sent again, also not after an unclear answer. After a restart the plugin only looks for the run
of the stored id. If there is none after two minutes, the result is `Inconclusive`. If two runs
carry the same id, the result is `Inconclusive` too.

## Credentials

The App is `vilna-dispatch`. `--credentials` names a directory with the files `app-id`,
`installation-id` and `private-key` (PEM). The plugin reads them for each new token, so a
rotation needs no restart. The token is for one repository, with `actions: write` only. No log,
error or metadata contains the key, a token or an answer of GitHub.

## Reaper

A CronJob runs it every five minutes. It looks only at Rollouts of its `--namespace` whose pause
reason is `InconclusiveAnalysisRun`, whichever metric caused it. After 60 minutes it sets
`status.abort`, as `kubectl argo rollouts abort` does. The stable version keeps serving. The
patch names the version of the object, so a person who acts at the same moment wins.

The alert `CanaryNeedsAttention` of the add-on `observability` reports the pause after 15 minutes.

## Tests

`make test-github-verify` runs `gofmt`, `go vet` and the tests with the race detector. GitHub is
a stub in the test process, and the App key is made at run time.

## Switch on

Open decisions of the owner:

- Which workflow builds, signs and pushes the image, and to which registry. Nothing does it yet.
- How the Secret `github-verify-app` gets into the cluster. The project of the add-on reaches
  the namespace of a service, so it may write no Secret, sealed or not (ED009, ADR-52). The
  SealedSecret needs a project that reaches only the namespace of the controller.

Every change under `platform/addons/<name>` also needs its new digest in `platform/versions.yaml`
(PV008 prints it), and the chart tests that compare the committed values change with it.

Steps, after both decisions:

1. Publish the image. Note its tag and digest.
2. Create the App `vilna-dispatch` ([dispatch Apps](../../docs/qa-hooks.md)) and install it on
   the service repositories.
3. Switch on Sealed Secrets ([order](../../docs/platform-tree.md#switch-on-order)) also for the
   namespace of the controller. That namespace needs the same four changes as `edge` in step 2 of the
   [shadow canary](../../docs/shadow-canary.md#switch-it-on).
4. A person seals the three files with strict scope: name `github-verify-app`, namespace of the
   controller. Deliver the SealedSecret through its own project. The add-on only mounts the
   Secret. Without it the controller runs and every result is `Inconclusive`.
5. Add `batch` / `CronJob` to the `namespaceResourceWhitelist` of
   `platform/projects/addon-<add-on>.yaml`. It is not there while the reaper is off.
6. Add the image to the `images` of the add-on in `platform/versions.yaml`.
7. Add the Role and the RoleBinding `inconclusive-reaper` to `platform/rbac/<add-on>.yaml`. CI
   (PT015) compares that file with the render of all environments, so give each environment its
   own list there.
8. Allow the RoleBinding of the reaper in `platform/addons/admission-policies/values-<env>.yaml`.
   Else `vilna-tenancy-rbac` refuses it:

   ```yaml
   environmentBindings:
     - name: inconclusive-reaper
       role: Role/inconclusive-reaper
       account: argo-rollouts/inconclusive-reaper # or argo-rollouts-<service>/inconclusive-reaper
       namespaces: [website-test] # serviceNamespace of the add-on
   ```

   In test keep the entry of the status page that is there.
9. Merge `platform/addons/<add-on>/tests/values/verify.yaml` with the real image and digest into
   `values-<env>.yaml`. The render fails with a clear message until all parts fit.
10. Only then may a service name the plugin in an analysis.

To go back, first take the plugin out of the analysis of the service. Then set
`verify.enabled: false` and remove the entries of steps 5 to 8.
