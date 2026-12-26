# Route registration

How the routes of a service get into the API gateway (S7.7 of issue #307), and what the
`api-gateway-service` repository must build for it. **Nothing here is switched on.**

| Part | Where | State |
| --- | --- | --- |
| The Job, after `setWeight: 100` | Library chart, [`routeRegister`](vilna-service-chart.md#route-registration-s77) | Ready, off |
| Network: port 8081 of the gateway from the pods of the Job | `platform/tenancy`, class `gateway-control` | Active with the tenant of the gateway |
| Admission of the Job and its pod | `images.routes` in `platform/addons/admission-policies` | Ready, off: the list is empty |
| The client, and the gateway that accepts the token (S16.7) | Repository `api-gateway-service` | Open |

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

**The gateway decides by the token, not by `ROUTE_SERVICE`.** It checks the token with
`TokenReview` for the audience `api-gateway` and takes the service from the account:
`system:serviceaccount:<service>[-test]:<service>`. It refuses an account that is not on its
list, and a file that names a path of another service. The policies here limit the Job, but a
service can send its own token from any of its pods.

FR-49 also names credentials from a SealedSecret as a fallback. They are not built: the
policy admits no Secret in this Job.

## Switch it on

1. `api-gateway-service` publishes an image with the client, and the gateway runs in test.
2. The owner agrees to the entry. In `platform/addons/admission-policies/values-test.yaml`:

   ```yaml
   images:
     mode: Deny
     routes:
       images: [ghcr.io/vilnacrm-org/api-gateway-service@sha256:<digest>]
       command: [<the command of the client>]
   ```

   Then write the new chart digest into `platform/versions.yaml`. Unit tests ask for
   an empty list, so change them in the same pull request.
3. When the policy is synced, set `routeRegister` in the values of the service: the same image and
   command, the routes, and `gatewayUrl` of the environment. Set `priorityClassName` too
   (`vilna-test` or `vilna-prod`), as for every service: the quota refuses other pods.
4. Release the service twice, or register its first routes by hand: Argo Rollouts runs no steps
   for the first version.
5. When it works in test, do steps 2 and 3 for prod.

For a new image of the client add the new digest first, then move the services, and then remove
the old digest.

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
- the labels of the library chart, with egress to the gateway only;
- the priority class of the environment, and no choice of node or runtime;
- one pod at a time, at most two retries and at most 1800 seconds.

`vilna-tenancy-images` admits a listed image only in a pod with that label. A service can write
such a pod itself. That gives it nothing new: its own image already runs with the same account.
