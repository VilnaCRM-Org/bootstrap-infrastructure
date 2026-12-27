# Switching on the platform in prod

This is step 18 of the [release order](service-release.md) in detail: the add-ons that the
website needs in prod, before any visitor reaches the new cluster. Steps 1 to 4 are
switched on in `main`.
The steps are three pull requests that change only switches, the digests in
`platform/versions.yaml` and these pages. Merge one only when the checks of the one before have
passed, or when the owner has accepted that nobody can see them.

## Before the start

| Condition | Who |
| --- | --- |
| For pull request B, not for A, whose merge is the restart that is measured: the checks of [Edge](edge.md#enable) have passed in test, also step 6 (weights and a Traefik restart under load), which needs no kube credentials. The client address check stays open without them. No backend in prod reads the address | Owner |
| A canary has run to its end in test. The first release of a service has none, so this is the second release of the website | Release |
| No pod in prod breaks the hostPort policy ([Edge](edge.md#hostport-policy)). This needs kube credentials for prod. Without them the owner accepts the risk in writing: such a pod keeps running, but does not start again | Owner |
| Alerts reach somebody ([Observability](observability.md#who-sees-an-alert)), or the owner accepts prod without it | Owner |

There is no status page in prod, and no public host leads to the cluster until step 22 of the
release order. So without kube credentials for prod nothing below can be checked before
visitors could see it. Get the credentials first ([Cloudflare Access](cloudflare-access.md),
"Follow-ups"), or treat step 22, which opens only `www`, as the first check of everything.

## Steps

| Pull request | Steps | Why together |
| --- | --- | --- |
| A | 1 and 2 | Neither needs the other. The policies look at the service namespaces and at `holding-page`, not at the creation of a namespace |
| B | 3 and 4 | The namespaces exist since A. Each Application retries on its own, see [If a sync fails](#if-a-sync-fails) |
| C | `deploy.prod: true` and the hosts of the holding page (steps 16 and 17 of [Website launch](website-launch.md)) | No public host leads to the cluster yet, so nobody sees the time between the two |

| Step | Change | Check |
| --- | --- | --- |
| 1 | `platform/addons/admission-policies/values-prod.yaml`: `mode: Deny` and `images.mode: Deny`. Nothing runs in the service namespaces yet, so this is the safest moment ([Changing an environment to Deny](admission-policies.md#changing-an-environment-to-deny)) | The k3d e2e is green on the head of the pull request, and the latest nightly kind e2e is green |
| 2 | `platform/addons/namespaces/values-prod.yaml`: `enabled: true` for `argo-rollouts`, `edge`, `holding-page` and `observability` | The Application `namespaces` is Synced |
| 3 | `enabled: true` in `values-prod.yaml` of `edge`, `holding-page` and `argo-rollouts` | [Edge](edge.md#enable), steps 2 and 3: two Traefik pods on two nodes, the Gateway `Programmed`, no answer on ports 80 and 443 of the three nodes |
| 4 | `enabled: true` in `values-prod.yaml` of `monitoring-crds` and `observability`, and `syntheticLoad.prod: true` in `platform/tenancy/tenants/website.yaml` | [Observability](observability.md#enable) |

Then go on with step 19 of the [release order](service-release.md): the pause of the watch,
`deploy.prod: true` (TN016 refuses it before step 1), the hand-over of the hosts and the
public hosts of `vilnacrm.com`. The website chart also needs `missingChunksNotCached` in its
prod values (step 16 there).

`syntheticLoad.prod` and `deploy.prod` are no switches in a values file: every cluster renders
the same tenant catalog, so they change the live prod cluster at once. Both are
`true` since their step.

Step 4 comes before `deploy.prod`: the first release has no canary, but the second one needs
the metrics and the load. Without them it pauses and waits for a person.

### If a sync fails

Argo CD looks for a commit every 2 to 3 minutes, for each Application apart, and nothing orders
them. A failed sync is tried again five times within 155 seconds, and after that only for a new
commit. In pull request B two Applications need the CRDs of another one: `holding-page` those of
`edge`, `observability` those of `monitoring-crds`. If the other one comes too late, the
Application stays failed, and the next commit on `main`, of any content, repairs it. A failed
one hurts nobody meanwhile, because no public host leads to the cluster.

**Between B and C at least one other commit must reach `main`, 10 minutes after B or later. Wait
10 minutes after that commit too, then merge C.** Then the route of the holding page exists before that of the website. The older one wins when
both name a host, and the quick way back of step 18 of [Website launch](website-launch.md)
needs that.

The Application of the website is different: it follows a digest on `deploy/prod`, so a commit
here does not start a failed sync again. Only a new release does, and `promote.py` refuses one
until the head of `deploy/prod` has a verdict. So end the pause first, wait for the verdict
`failed` (up to an hour), close the `hold-prod` issue, then release a newer version.
This is the exception to step 15 of [Website launch](website-launch.md), which otherwise keeps the
pause until step 20. The watch judges prod only through its public hosts: the newer release gets
`healthy` only if the apex and `www` are open within an hour after its promotion. Otherwise it gets
a permanent `failed` too.

## Going back

Set the switch to `false`. Argo CD does not empty an Application by itself, so the objects
stay until somebody syncs with prune ([Edge](edge.md#withdraw)). Do not go back to `Audit` while a service is deployed: TN016
refuses it.

## What is not part of it

- **cert-manager and Sealed Secrets.** Cloudflare ends the TLS connection of visitors, and
  the connector reaches Traefik over HTTP inside the cluster. No certificate is needed at
  the origin and nothing in this list needs a Secret. cert-manager would bring rights on
  Secrets and a DNS token into the cluster for a certificate that nobody reads. Their own order
  is in [Platform tree](platform-tree.md#switch-on-order).
- **The host `flags`.** Its route is prepared and off; opening it is a decision of its own
  ([feature flags](feature-flags.md#open-it)).
- **A signature check in the cluster** (policy-controller). The release workflows verify the
  signatures before a digest gets into a release ([Images](admission-policies.md#images)).
