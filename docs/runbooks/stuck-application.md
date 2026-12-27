# A stuck or out-of-sync application

Issue [#716](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/716) (S36.34). Argo CD brings every commit on `main`
into the clusters by itself, and tries again when it fails. This page is for the cases in which it does not get there. The way is
always **a commit**. A change by hand in the cluster is undone within minutes, because Argo CD corrects it.

## Look

1. The [cluster view](../kube-access.md#open-the-view), once it is on: Argo CD, applications. Without it the
   [status page](../status-page.md) of test shows the same states.
2. Find the state of the application here:

| Sync | Health | Alert | Go to |
| --- | --- | --- | --- |
| `Failed` or `Error` | any | `AppSyncFailed` | [The sync fails](#the-sync-fails) |
| `OutOfSync`, no sync runs | any | `AppOutOfSync` | [It stays out of sync](#it-stays-out-of-sync) |
| `Synced` | `Degraded`, `Missing` | `AppUnhealthy` | [It is unhealthy](#it-is-unhealthy) |
| `Running` for more than 2 hours. A canary takes up to an hour | `Progressing` | `AppStuck` | [It never ends](#it-never-ends) |
| Every application is `Unknown` | | | Argo CD cannot read Git. Look at <https://www.githubstatus.com>, then at the pods in `argocd` |

3. Which commit was it? The last ones that touched an add-on, here `edge`:

   ```bash
   git log --oneline -5 origin/main -- platform/addons/edge platform/versions.yaml platform/projects/addon-edge.yaml
   ```

## Revert

The quickest repair for most cases. It goes through a pull request like every change:

```bash
git switch -c revert-edge origin/main && git revert --no-edit <commit>
```

Push it, open the pull request, and let it merge. The clusters follow within a few minutes. **Do not revert:**

- the switch-on of an add-on: the chart then renders nothing, and Argo CD refuses to delete everything of an application. The
  document of the add-on has a section on how to turn it off;
- the update of an operator with new resource types (cert-manager, CloudNativePG, the metrics operator) without its release notes:
  an older one may not read what the newer one wrote;
- a commit that hands a host or a route over, such as those in [website launch](../website-launch.md). Each has its own way back.

## The sync fails

Read the message of the last sync.

| It says | Cause | Do |
| --- | --- | --- |
| `is not permitted in project` | The project of the add-on does not allow this kind or namespace | Was `platform/projects` changed in the same commit? Then see [observability](../observability.md#after-a-merge-that-also-changes-a-project). If not, add the kind there, with a review |
| `forbidden` with `exceeded quota` | The quota of the tenant is full | Lower the requests, or raise the quota in `platform/tenancy` |
| `denied the request` with `ValidatingAdmissionPolicy` | An [admission policy](../admission-policies.md) refuses the object | Correct the object. Do not switch the policy off |
| `field is immutable` | The object must be made anew, such as a selector or the template of a Job | Give the object a new name in the chart |
| `no matches for kind` | The resource type comes from another add-on, which is off or not ready | Repair that one first. This one tries again by itself |
| `auto-sync will wipe out all resources` | The chart renders nothing | The switch-off section in the document of the add-on |

Argo CD tries again only a few times for the same commit. Any newer commit on `main` starts a new round.

## It stays out of sync

Somebody else writes to the object. Two cases:

- **A controller fills a field in.** The difference is then small and always the same. Set the field in the chart to the same value,
  or name it in `ignoreDifferences` of the application, as `platform/applicationsets/services.yaml` does for the weights of a
  canary.
- **A person changed it.** Argo CD puts it back by itself. If it comes again, find out who has admin access; that is
  [emergency access](../kube-access.md#emergency-access) and is never part of daily work.

## It is unhealthy

The objects are there, and a pod or a volume is not well. Look at the application in the view and open the red object.

| You see | Do |
| --- | --- |
| `ImagePullBackOff` | The digest does not exist, or the registry does not answer. Compare with `platform/versions.yaml` or `release.yaml` |
| `CrashLoopBackOff`, `OOMKilled` | Revert the commit, or raise the memory limit in the chart |
| `Pending` with `Insufficient memory` or `cpu` | A node is missing or full: [node loss](node-loss.md), [grow rule](grow-rule.md) |
| A Rollout that is `Paused` or `Degraded` | [CanaryNeedsAttention](../observability.md#when-canaryneedsattention-fires) |
| A Certificate that is not ready | [Failed certificate](failed-certificate.md) |

## It never ends

A sync waits until its objects are healthy, and does not start for a newer commit before it ends. Find the object that is not
healthy, and use the table above. For a service it is mostly a canary that waits: that one ends by itself in prod, after about an
hour. When a sync still waits after its cause is gone, somebody with
[emergency access](../kube-access.md#emergency-access) ends it. This stops only the running operation and deletes nothing. It is
what `argocd app terminate-op` does, and was not tried here:

```bash
kubectl -n argocd patch application <name> --type merge -p '{"status":{"operationState":{"phase":"Terminating"}}}'
```

## Afterwards

After a drill or a real incident put the date into the [inventory](README.md#inventory), and correct this page where it was wrong.
