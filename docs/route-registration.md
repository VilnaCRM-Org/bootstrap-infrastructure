# Route registration

How the routes of a service get into the API gateway (S7.7 of issue #307), and what the
`api-gateway-service` repository must build for it. The platform admits the client in test and
prod. user-service switches its Job on with a release of its own.

| Part | Where | State |
| --- | --- | --- |
| The Job, after `setWeight: 100` | Library chart, [`routeRegister`](vilna-service-chart.md#route-registration-s77) | Ready, off |
| Network: port 8081 of the gateway from the pods of the Job | `platform/tenancy`, class `gateway-control` | Active with the tenant of the gateway. The tenant of the service needs the class in `egress`; user-service has it |
| Admission of the Job and its pod | `images.routes` in `platform/addons/admission-policies` | On in test and prod, for one image and one command |
| Tenant of the gateway, its right to create `tokenreviews` and its way to the API server | [Backend launch](backend-launch.md) | On, with the [platform parts of the gateway](backend-launch.md#the-gateway-in-test), in test and prod |
| The client `service route-register`, and the gateway that accepts the token (S16.7) | Repository `api-gateway-service` | Released |

## What the client must do

The chart starts one container from an image of the gateway repository. It gets:

| Input | Content |
| --- | --- |
| `ROUTE_SERVICE` | Name of the service, such as `user-service` |
| `ROUTE_FILE` | `/routes/routes.json`: the content of `deploy/routes/<service>.json` |
| `ROUTE_GATEWAY_URL` | Address of the management API of the same environment, port 8081 |
| `ROUTE_TOKEN_FILE` | `/var/run/secrets/gateway/token`: a token of the ServiceAccount of the service, for the audience `api-gateway`, valid for 10 minutes |

| Rule | Why |
| --- | --- |
| Read the routes of this service from the gateway, compare them with the file by content, and **write nothing when they are equal** | Every release runs the Job. The second acceptance criterion of S7.7 asks for a no-op |
| Replace all routes of the service in one request. A route that is no longer in the file goes away. Routes of other services never change | No visitor may see half of a new set |
| Exit with 0 only when the gateway serves the new set, or already did. Any other result is not 0 | A failed Job aborts the release |
| Try again only when the gateway cannot be reached or answers 5xx, and stop well before `activeDeadlineSeconds` (300 by default). Never repeat a 4xx | Kubernetes starts the pod at most two more times |
| Never print the token or the header with it | The log goes to the log store |
| Run as any user that is not root, with a read-only root filesystem. Only `/tmp` can be written, 16 MiB | Baseline of all pods |

## What the gateway must check

**It decides by the token, not by `ROUTE_SERVICE` or the file.** The policies here limit the Job,
but a service can send its own token, with any file, from any of its pods.

| Rule | Why |
| --- | --- |
| Send a `TokenReview` with `spec.audiences: [api-gateway]`. Go on only with `status.authenticated: true` and `api-gateway` in `status.audiences`. If the API server gives no answer, refuse | A token for another audience, or no check at all, must not pass |
| Compare the whole account name with a reviewed list of its **own** environment: `system:serviceaccount:user-service:user-service` in prod, `system:serviceaccount:user-service-test:user-service` in test. Never strip `-test` | A token of test must not change prod, even if a network policy is missing |
| Take the address of the backend from the account, never from the file | Else a service could make the gateway call addresses that its own network policy blocks |
| Take the allowed path prefixes from a reviewed list for each service. Refuse `/`, paths that overlap with another service, and paths that are not normalised | Else the first one to ask gets a path |
| Refuse unknown fields. A route without sign-in needs a reviewed entry too | A route file must not switch protection off unseen |

FR-49 also names credentials from a SealedSecret as a fallback. They are not built: the
policy admits no Secret in this Job.

## Switch it on

Steps 1 and 2 are done for test and prod in one change. Nothing uses the
entry in prod until a release of user-service has the Job in its prod values, and such a release
reaches prod only after it worked in test. So step 5 still holds for what runs.

1. `api-gateway-service` publishes an image with the client, and the gateway runs in
   test.
2. The owner agrees to the entry. In `platform/addons/admission-policies/values-test.yaml`:

   ```yaml
   images:
     mode: Deny
     routes:
       images: [ghcr.io/vilnacrm-org/api-gateway-service@sha256:<digest>]
       command: [/app/service, route-register]
   ```

   Then write the new chart digest into `platform/versions.yaml`. A unit test pins the entry,
   so change it in the same pull request.
   Merge the first entry while no service has `routeRegister` on and no canary runs: for a moment
   the policy of the load may already leave these Jobs out when the new policy is not active yet.
3. When the policy is synced, set `routeRegister` in the values of the service: the same image and
   command, the routes, and `gatewayUrl` of the environment. Set `priorityClassName` too
   (`vilna-test` or `vilna-prod`), as for every service: the quota refuses other pods.
4. Release the service twice, or register its first routes by hand: Argo Rollouts runs no steps
   for the first version.
5. When it works in test, do steps 2 and 3 for prod.

**A new release of the gateway does not need a new entry.** The digest is the version of the client,
not of the running gateway: the services keep the listed client while the gateway moves on. A new
entry is needed only when the client itself must change: the management API changes in a way that the
old client does not understand, or the image has a vulnerability that matters for the Job.

For a new image of the client add the new digest first, then move the services. Remove the old
digest at least an hour after the last Job with it: a finished Job stays for an hour, and the policy also
judges the update that removes it. There is one `command` for all images, so a client must keep its
command. If it changes, no service can release between the two changes.

**To switch it off,** set `routeRegister.enabled: false` in the service. The routes stay in the
gateway. Empty the list only when no service uses the Job: the policy would refuse it, and the
release would wait or abort.

## What the policy checks

`vilna-tenancy-route-jobs` exists only while the list has an entry. Then it judges every Job in a
service namespace whose pods have the label `app.kubernetes.io/component: route-register`,
whoever creates it. Every other Job of Argo Rollouts stays with
[the policy of the load](admission-policies.md#jobs-of-argo-rollouts). It admits only:

- one container with a listed image and exactly the listed command, no arguments, hooks or probes;
- the ServiceAccount of the service, without the token for the API server;
- the ConfigMap `<service>-routes`, `emptyDir`, and a token for the audience `api-gateway` of at
  most 10 minutes. No Secret;
- the four variables above, with the name of the service and the gateway of the same environment;
- the labels of the library chart, with egress to the gateway only. The chart leaves `commonLabels` out here;
- the priority class of the environment, and no choice of node, runtime or name resolution;
- one pod at a time, at most two retries and at most 1800 seconds.

`vilna-tenancy-images` admits a listed image only in a pod with that label that a Job created, without
a debug container.

**Before a backend is in `SITES` of `scripts/_site_probe.py`:** the time limit in
`scripts/_canary_gate.py` counts the steps of the canary, not this Job at its end.
