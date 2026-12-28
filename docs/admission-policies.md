# Admission policies of the service namespaces

The add-on `platform/addons/admission-policies` holds the ValidatingAdmissionPolicies
of S6.5 (issue 440) and the image list of S6.4 (issue 439). The API server checks each create and update in the namespaces of a
policy, whoever sends it.

| Policy | Refuses |
| --- | --- |
| `vilna-tenancy-rbac` | A RoleBinding that names a ClusterRole other than `view`. A Role that uses `*` in `apiGroups` or `resources`. A Role that may change `networkpolicies`, `resourcequotas`, `limitranges`, `roles` or `rolebindings`. A RoleBinding with any subject other than a ServiceAccount of the same namespace: no group (such as `system:authenticated`), no user and no foreign ServiceAccount |
| `vilna-tenancy-externalips` | A Service with `spec.externalIPs` (CVE-2020-8554) |
| `vilna-holding-page-rbac`, `vilna-holding-page-externalips` | The same as the two above, in the namespace `holding-page` |
| `vilna-route-secrets` | Every Secret in `holding-page`, `release-report` and in both namespaces of `website`, `crm` and `api-gateway` |
| `vilna-tenancy-images`, `vilna-holding-page-images` | A pod with an image that is not on the list, see [Images](#images). In a service namespace also a pod with the label of the synthetic load that has another image than that of the load or a debug container, or that no Job created |
| `vilna-tenancy-metrics` | A ServiceMonitor with `metricRelabelings`: a service could rename its metrics into those of the platform or of another service. One that chooses the address or the request of the scrape: `relabelings`, `params`, `proxyUrl`, another namespace, a path other than `/metrics` and `/metrics/app`, or an interval under 15 s. One without `followRedirects: false` in each endpoint. Every object of `operator.victoriametrics.com` that the metrics operator did not write |
| `vilna-tenancy-analysis` | An AnalysisTemplate or AnalysisRun that could write into the metrics store or reach another address. The canary analysis may only query `http://vmsingle-metrics.observability.svc:8428`, without `headers` and `authentication`, run a Job, or use the plugin `vilnacrm/github-verify`. The name of an argument may have only letters, digits, dots, dashes and underscores, because the controller puts arguments into the JSON of the measurement. So `analysis.prometheusAddress` of the library chart must stay at its default |
| `vilna-tenancy-routes` | An HTTPRoute that matches a path below `/platform/`, where the platform answers on the host of the website ([release report](release-report.md)), or a regular expression |
| `vilna-tenancy-load-jobs` | A Job of Argo Rollouts, or with the label of the synthetic load, that is not the synthetic load, see [Jobs of Argo Rollouts](#jobs-of-argo-rollouts) |
| `vilna-tenancy-route-jobs`, only with an entry in `images.routes`; test and prod list one image, the client of the API gateway | A Job with the component label `route-register` that is not the [route registration](route-registration.md#what-the-policy-checks) of the library chart |
| `vilna-tenancy-pods`, `vilna-holding-page-pods` | A new pod with a container that has no CPU or memory request, may run as root or has a writable root filesystem, see [Warning mode](#warning-mode) |
| `vilna-tenancy-secrets` | A Secret with data that the application controller of Argo CD writes into a service namespace |
| `vilna-stateful-delete` | The deletion of a Namespace, a volume, a CRD, a StatefulSet or a database that Argo CD must keep, without an approval, see [Deleting what holds data](#deleting-what-holds-data) |
| `vilna-platform-images` | Outside the service namespaces, `holding-page`, `kube-system` and the namespaces of `platformImages.systemNamespaces`: an image without a digest, with the tag `latest`, or from ECR |
| `vilna-tenancy-smoke-jobs` | Exists only while `images.smokeNamespaces` is not empty. A Job with the name of the smoke test that is not that test, see [The smoke Job](#the-smoke-job-of-the-shadow-canary) |
| `vilna-tenancy-load-cronjobs` | Every CronJob, except the synthetic load all the time in a test namespace, see [The CronJob of the load](#the-cronjob-of-the-load), and [one of user-service](#the-cronjob-of-user-service) |
| `vilna-kafka-tenant` | In `kafka` and `kafka-test`: every object of a service that is not its declaration, its sealed passwords or the Job of the library chart, see [kafka-provision](#kafka-provision) |

A service project of Argo CD may write Roles and RoleBindings. Without the first policy, a
service could give its own pods the right to open its network policy or raise its quota.

**Which namespaces.** The `vilna-tenancy-*` policies apply where the label
`vilna.io/tier` is `service`. Only the tenancy chart sets it, and a service project may not
write Namespaces. The holding page is not a service and has no such label. Its own
policies select it by `kubernetes.io/metadata.name`, a label that the API server sets and
nobody can change.

**The bindings of the platform.** Platform controllers need rights in these namespaces, so
the policy admits exactly the RoleBindings listed in `platformBindings`, and those of one
environment in `environmentBindings` of its values file. The name, the role and the only
subject must all match, and the namespace too when the entry names some:

| RoleBinding | Role | Only subject |
| --- | --- | --- |
| `edge-traefik`, only in the namespaces of `routeSecrets` | ClusterRole `edge-traefik-test` or `edge-traefik-prod` | `edge/traefik` |
| `argo-rollouts-workloads`, only in `website` and `website-test` | Role of the same name | `argo-rollouts/argo-rollouts` |
| `argo-rollouts-workloads`, only in `crm` and `crm-test` | Role of the same name | `argo-rollouts-crm/argo-rollouts-crm` |
| `argo-rollouts-workloads`, only in the two namespaces of each backend service | Role of the same name | `argo-rollouts-<service>/argo-rollouts-<service>` |
| `gateway-endpointslices`, only in the namespaces of the three services of the same environment | Role of the same name | `api-gateway/iam-gateway` or `api-gateway-test/iam-gateway` ([rights of the gateway](backend-launch.md#rights-at-the-kubernetes-api)) |
| `sealed-secrets-unseal`, only for user-service, notification-service and core-service | Role of the same name | `sealed-secrets/sealed-secrets-controller` |
| `observability-operator`, `observability-scrape`, for the same three and the gateway | Role of the same name | `observability/victoria-metrics-operator`, `observability/vmagent` |
| `kube-state-metrics` | Role of the same name | `observability/kube-state-metrics` |
| `release-report-reader`, only in the namespaces of user-service and `api-gateway` | Role of the same name | `release-report/release-report` ([release report](release-report.md)) |
| `status-page-reader`, only in test | Role of the same name | `status-page/status-page` |

A service that copies one of them gives rights to that controller only, and nothing to
itself. A service never gets an entry.

**No Secrets in route namespaces.** Traefik can list the Secrets of each namespace whose
routes it serves. The owner accepted that on 2026-12-22 on condition that the namespaces of
the website and the holding page hold none. Nothing creates Secrets there by itself:

| Component | Why it creates none there |
| --- | --- |
| Kubernetes 1.34 | ServiceAccounts get no token Secret since 1.24; pods use projected tokens |
| Argo CD | It renders charts with `helm template` and applies them, so there are no Helm release Secrets. Its own Secrets are in `argocd` |
| k3s | Its Secrets (node passwords, serving certificates, Helm releases of bundled charts) are in `kube-system` |
| Argo Rollouts, Traefik | They write none, and their roles do not allow it |
| Image pulls | The packages are public, so no pull Secret is needed |

Three add-ons could, of which Sealed Secrets and cert-manager are on: Sealed Secrets
unpacks into the namespace of a SealedSecret, cert-manager writes a certificate next to its
Certificate, and the replicator copies. For these namespaces they would need a reviewed entry in
`routeSecrets.exemptions`. It names the namespace, the Secret and the one ServiceAccount that
may write it, so a service cannot use it. Running `helm install` by hand there is refused too.

A tenant with `ingress.from: edge` must be in the list; a unit test compares it with the
catalog. The policy does not cover the namespace `edge` itself.

### Images

| Namespace | Admitted images |
| --- | --- |
| `website`, `website-test` and every other service namespace | `ghcr.io/vilnacrm-org/<service>@sha256:<digest>`, with any digest, and the lists `images.load` and `images.services`. In test that list has Schemathesis by digest, in prod nothing. `<service>` is the repository, so it is `api-gateway-service` in the namespace `api-gateway` |
| `holding-page` | The list `images.holdingPage` |

**The policy checks names and digests. It checks no signature.** It stops a pod with an image
of somebody else, and an image that is named by a tag. It does not stop an unsigned or an old
image that lies in the package of the service. The release workflows verify the signatures
before a digest gets into `release.yaml`; the check in the cluster is prepared and off
([image signatures](image-signatures.md)).

What runs there, from the charts on 2026-12-22:

| Pod | Image | Admitted by |
| --- | --- | --- |
| Website | Its own image by digest | The name of the namespace |
| Job of the synthetic load | `docker.io/grafana/k6` by digest | `images.load` |
| Holding page | `ghcr.io/static-web-server/static-web-server` by tag and digest | `images.holdingPage` |
| Pod of the [client address check](edge.md#check-the-client-address) in `website-test` | `alpine` | **Not admitted.** Do that check before test changes to `Deny` |

- **All containers of a pod count,** also init containers, debug containers and image volumes.
  A pod that already runs keeps its images when somebody changes something else in it. The
  e2e adds a debug container with a foreign image to a pod, which must be refused, and one with
  the image of the service, which must pass. Image volumes are off in Kubernetes 1.34: the API server drops the field before any
  policy sees it. Try one again when a new version turns them on.
- **The lists follow the charts.** A unit test compares them with
  `charts/vilna-service/values.yaml` and `platform/addons/holding-page/values.yaml`. A
  service that still uses an older library chart runs an older k6. So when the digest
  changes, put the new one first in `images.load`, keep the old one after it, and add the
  old one to `OLDER_K6` in `tests/unit/test_platform_admission.py` with the version of its
  library. Remove both when every service has the new library.
- **Only the disposable clusters admit more:** the probe image and the Traefik image that
  stands in for the website in the canary phase. A unit test keeps them out of test and prod.
- **Own switch.** `images.mode` is separate from `mode`, so the two can go to `Deny` one after
  the other. The first service needs both. `images.mode` also switches the policies on the
  [Jobs of Argo Rollouts](#jobs-of-argo-rollouts) and on
  [the CronJob of the load](#the-cronjob-of-the-load).
- **The k6 image has no signature of ours.** The add-on `policy-controller`, which is off,
  exempts exactly the digests in `images.load`: no tag, no wildcard and not the repository
  `docker.io/grafana/k6` ([image signatures](image-signatures.md)).
- A second namespace of a tenant, such as `<service>-kafka`, has no own image. Its images need
  a reviewed entry first.

### Jobs of Argo Rollouts

Argo Rollouts may create and delete Jobs in the namespace of the website, for the
[synthetic load](vilna-service-chart.md#synthetic-load-s99) of a canary. RBAC cannot look
into a Job, so `vilna-tenancy-load-jobs` does. It judges every Job that the account
`argo-rollouts/argo-rollouts`, or `argo-rollouts-<service>/argo-rollouts-<service>`, creates in a
service namespace, and every Job of anybody whose
pods have the label of the load. It admits the Job only when:

| Field | Must be |
| --- | --- |
| `parallelism`, `completions` | At most 1 |
| `activeDeadlineSeconds` | Set, and at most 7260: the longest load of the library chart (120 minutes) and one minute |
| Images | Listed in `images.load`. No init container |
| `automountServiceAccountToken` | `false`, written out |
| `serviceAccountName` | Empty or `default` |
| Volumes | `emptyDir`, or the ConfigMap `<service>-load` with the k6 script (for the gateway `iam-gateway-load`, the name of its Rollout, here and in the label below). So no Secret, no projected token, no `hostPath` |
| `command`, `args` | No `command`, and exactly the arguments of the library chart. No hooks and no probes, because they could start another program |
| Mount paths | `/load` and `/tmp`, so nothing replaces a file of the image |
| Environment | Only the variables of the library chart, as plain values, with `K6_AUTO_EXTENSION_RESOLUTION: "false"`. So no other `K6_*`, no `valueFrom`, no `envFrom`. No pull Secret |
| Label | `vilna.io/egress-synthetic-load: "true"`, so the NetworkPolicy of the load applies, and no other label `vilna.io/egress*`: NetworkPolicies add up |
| Other labels | `app.kubernetes.io/name` is `<service>-load`. Else only `app.kubernetes.io/part-of` and the labels that Argo Rollouts and Kubernetes add. So no Service of the library chart selects the pod, and no visitor reaches it |
| Priority and node | The class `vilna-test`. No `tolerations`, `nodeSelector`, `nodeName`, `affinity` or `runtimeClassName` |

It narrows what the account can do and gives no right to anybody. Other Jobs of other accounts
are not judged here, but the image policy judges their pods. The chart tests pin the rendered Job
to `tests/fixtures/platform/admission/load-job.yaml`, which the e2e sends, so a change of the
load in the library fails there and not in a release. Change the policy and the library in
one pull request, because the unit tests compare the policy with the current chart. The policy
admits both forms while a service uses the older library. A service moves to the new version of
the library only after the new policy is synced on the cluster.
A Job that is refused does not abort a canary: it stays without data and waits.

### The smoke Job of the shadow canary

The [shadow canary](shadow-canary.md) needs a second kind of Job. It is off while `images.smokeNamespaces` is empty, as
it is in all environments, and then the add-on renders as without it. For a listed namespace, `vilna-tenancy-smoke-jobs`
judges every Job whose pods have the name `<service>-smoke` and no label of the load, whoever creates it.
`vilna-tenancy-load-jobs` leaves out exactly these Jobs, so one of the two judges every Job of Argo Rollouts.

The rules are those of the table above, with these differences:

| Field | Must be |
| --- | --- |
| Containers | Exactly one, with an image from `images.load` |
| `activeDeadlineSeconds` | At most 300 |
| ConfigMap and mount path | `<service>-smoke` at `/smoke` |
| `args` | The same with `/smoke/smoke.js` |
| Environment | Only `SMOKE_*` of the library chart and `K6_AUTO_EXTENSION_RESOLUTION: "false"` |
| `SMOKE_TARGET` | Exactly once, a canary Service of its own namespace. The script comes from the service, so the real border is the NetworkPolicy |
| Labels | `app.kubernetes.io/name` is `<service>-smoke`. No label `vilna.io/egress*` at all |

`tests/k3d/shadow-canary/release.py` sends the Job of the chart and eleven altered ones to a real API server.

### The CronJob of the load

In test a service may have the same load [all the
time](vilna-service-chart.md#the-load-all-the-time-in-test). That is a CronJob, and it is the only
one that a service namespace may have, apart from [one of user-service](#the-cronjob-of-user-service). `vilna-tenancy-load-cronjobs` judges every CronJob,
whoever sends it. It comes from the same template as the policy above, so all checks of the
pod in the table above hold for `spec.jobTemplate` too. It also asks for:

| Field | Must be |
| --- | --- |
| Namespace | Ends in `-test`. So prod refuses every CronJob of the load |
| Name | `<service>-load`, so there is only one |
| `schedule` | `0 * * * *` |
| `activeDeadlineSeconds` of the Job | At most 3720: the 61 minutes of the library chart and one minute. So at most two load pods of the CronJob run at once |
| `successfulJobsHistoryLimit`, `failedJobsHistoryLimit` | At most 3 each, the largest default of Kubernetes. Finished Jobs count in the quota that the Job of a canary needs too |

`suspend`, `concurrencyPolicy` and `startingDeadlineSeconds` are not judged: no value of them
starts more pods than that.

The CronJob controller of Kubernetes then creates a Job each hour. Its pods have the label of
the load, so `vilna-tenancy-load-jobs` judges that Job as well, and `vilna-tenancy-images`
admits its pod, because the Job controller creates it. The CronJob is the second gate. The first
one is the project of the service: it lists the kind only for test, and only when the tenant
asks for it ([Platform tenancy](platform-tenancy.md#the-load-all-the-time)).

### The CronJob of user-service

user-service has the CronJob `user-service-reap`. `vilna-tenancy-load-cronjobs` does not judge it
when all of this holds, and refuses it otherwise: the namespace is `user-service` or `user-service-test`, the name is exact,
`schedule` is `*/5 * * * *`, and `concurrencyPolicy` is `Forbid`, so that at most one Job runs. The image policy judges its
pods. The policy does not look into the pod, nor at `parallelism` and `activeDeadlineSeconds`: a Job that hangs holds back
every later run. So a review of user-service must. The owner approved this one exception on
2026-12-26; another CronJob needs a decision of its own.

**The label of the load.** Pods with the label `vilna.io/egress-synthetic-load: "true"` reach
the entry point of the load at Traefik (TCP 8001). `vilna-tenancy-images` lets only the images
in `images.load` run in such a pod, and admits a new one only from the Job controller of
Kubernetes. No running pod can get the label later, and none with it gets a debug container. A Job with the label must have the form
above, whoever sends it. **What stays open:** no policy compares the script in the ConfigMap
`<service>-load`, so whoever can write it decides what k6 sends. And no policy judges `kubectl exec`, so nobody
may get the right `pods/exec` there. Such requests count as synthetic and never as
visitors, so they can make up the traffic that `minRequestRate` asks for, but cannot hide
errors of visitors. Only Argo CD writes ConfigMaps there, from reviewed commits.

### kafka-provision

`vilna-kafka-tenant` protects the namespaces `kafka` and `kafka-test` (S5.3). The Job
`provision-<service>-<hash>` of a service chart holds the password of the
[Kafka](kafka.md#kafka-provision) administrator, and the project of Argo CD limits only the
kinds of its objects. So for every object that Argo CD writes there for another Application
than `kafka`, the policy admits only:

- the ConfigMap `provision-<service>`, the Job `provision-<service>-<hash>` and the
  SealedSecret `kafka-user-<service>`, where the Application is `<service>-kafka` or
  `<service>-test-kafka`. The hash is exactly 10 hexadecimal characters
  ([why](vilna-service-chart.md#names-of-the-hook-jobs)). The Job may also be
  `provision-<service>`, because library charts before 0.14.0 name it so. This second name goes
  away when no service pins one of them and no such Job is left. The policy does not limit how
  many Jobs with a hash one release makes;
- in that Job one container with an image from `images.kafka`, exactly the script of the
  add-on, only the variable `SERVICE`, the ServiceAccount `kafka-provision` without a token,
  and exactly the seven volumes of the library chart at their paths;
- only `ca.crt` of the Secret `kafka-tls`, never the key of the brokers.

Two exceptions. The add-on observability may write the Roles and the RoleBindings
`kube-state-metrics` and `observability-scrape`, which its [alerts](observability.md#kafka-and-valkey) need.
Both only read. And
sealed-secrets may write the Role and the RoleBinding `sealed-secrets-unseal`, in prod
only in `kafka` and in test only in `kafka-test` (`kafkaTenant.unsealNamespace`), the Role with at most
the rights of its chart, the RoleBinding only from that Role to its own account. PT015 pins the rules of both Roles. Objects
without a namespace are outside the policy (`scope: Namespaced`).

It **always denies**; `mode` does not change it, because TN016 depends on it.
`kafkaTenant.enabled` is `true` in test and prod and must stay so. It is `false` by default,
because a [client](client-install.md) may run its own Kafka in such a namespace. When the Job in
`charts/vilna-service/templates/_kafka.tpl` changes, change the policy with it. When the
image of Kafka changes, put the new digest into `images.kafka` and keep the old one until
every service has the new library.

### What the platform itself creates there

Checked on 2026-12-22 in the renders of every add-on (with `enabled=true`) and tenant:

| Object | Verdict |
| --- | --- |
| RoleBinding `edge-traefik` of the tenancy chart and of the holding page (#842) | Admitted by `platformBindings` |
| Role and RoleBinding `argo-rollouts-workloads` | Admitted by `platformBindings`; the Role writes no protected kind |
| Role and RoleBinding `kube-state-metrics` (#859) | Admitted by `platformBindings`; the Role only reads pods |
| Role and RoleBinding `status-page-reader` in `holding-page`, `website-test`, `crm-test` and `user-service-test` (#384) | Admitted by `environmentBindings` in test, refused elsewhere; the Role only lists |
| Service `holding-page` | Admitted: no `externalIPs` |
| vmagent, cert-manager, Sealed Secrets, the replicator | In none of these namespaces. In those of the backend services Sealed Secrets and the metrics store get reviewed bindings ([Backend launch](backend-launch.md)) |

The e2e tries these bindings and near misses of each, and the Job of the load with near
misses in the name of Argo Rollouts. It tries the CronJob of the load with the same near misses.

## Modes

| `mode` | Effect |
| --- | --- |
| `Audit` | Admits the object, warns the client and counts the violation in the API server metric `apiserver_validating_admission_policy_check_total` |
| `Deny` | Refuses the object |

Test and prod are in `Deny`, except for the policies of the next section. The disposable k3d and kind clusters run in `Deny` too, where
the e2e tries every rule. An error inside a policy counts as a violation, so `Deny` fails
closed.

**No service may be deployed in an environment before both modes are `Deny` there.** CI enforces that:
rule TN016 of `scripts/platform_tenancy.py check` renders this add-on with the values of the
environment and refuses `deploy.test: true` or `deploy.prod: true` in the tenant catalog
while a policy is missing, is not bound with `Deny` or does not fail closed.

## Warning mode

Five policies only warn in test and prod, and refuse on the disposable clusters. They have
switches of their own, and TN016 does not ask for them:

| Switch | Policies | What it could stop in `Deny` |
| --- | --- | --- |
| `hygiene.mode` | `vilna-tenancy-pods`, `vilna-holding-page-pods`, `vilna-tenancy-secrets` | A new pod of the website, the CRM or the holding page, or a sync |
| `platformImages.mode` | `vilna-platform-images` | A new pod of any add-on |
| `statefulDelete.mode` | `vilna-stateful-delete` | A deletion by hand. No sync, because Argo CD does not delete these objects |

- **Requests.** The LimitRange of a service namespace fills in missing requests before the
  policy looks. So there the rule fails only when the LimitRange is gone.
- **Digest and `latest` in a service namespace.** `vilna-tenancy-images` already refuses both,
  because it admits only digests of listed images. An image from ECR is on no list either.
- **The one exemption.** The Redis of Argo CD still comes from `ecr-public.aws.com`. It is
  listed by its whole reference in `platformImages.exemptions`. A unit test compares the list
  with `platform/versions.yaml`, so it must go when the add-on moves to
  `docker.io/library/redis`, which has the same digest.
- **`kube-system` is left out,** because k3s starts its own images there by tag. Another
  cluster can have such a namespace too: `platformImages.systemNamespaces` leaves it out. Only
  the disposable clusters use it, for `local-path-storage`: kind creates each volume with a
  helper pod there, and without the entry no volume is created.

The step to `Deny` is a decision of the owner. The check below covers these policies too: it
tries each live pod again with its own settings, and the images of every platform namespace.
For `vilna-stateful-delete` there is nothing to
check first: it judges no object that stays.
Change `hygiene.mode`, `platformImages.mode` or `statefulDelete.mode` in `values-<env>.yaml` the same way as `mode`.

## Deleting what holds data

`vilna-stateful-delete` looks at every deletion of an object that carries both options `Prune=false` and
`Delete=false` of Argo CD, in every namespace and by everybody. In a pull request GR002 and GR003
([guardrails](platform-guardrails.md#stateful-objects)) protect the same kinds; this is the last
step, in the cluster. Until the owner chooses `Deny`, it only prints a warning.

To delete such an object on purpose, make a backup, prove that it restores, and approve it:

```bash
kubectl -n <namespace> annotate <kind> <name> vilna.io/delete-approved=true
```

A deleted Namespace takes everything in it with it, also a volume claim with both options: the policy lets
the cleanup of Kubernetes itself through. It judges only the Namespace, and that only when it has both options.

It cannot protect an object without the two options, and an administrator can approve their
own deletion. It is a guard against an accident, not against a person with bad intentions.

## Changing an environment to Deny

These steps are for `mode` and for `images.mode`. In test, `images.mode: Deny` also refuses the
`alpine` pod of the [client address check](edge.md#check-the-client-address), which is still
open there.

A policy judges requests, not objects that already exist. Check the live objects first,
with the real policies.

**With an administrator's kubeconfig:**

1. The add-on must be synced in `Audit` mode in that cluster.
2. Run:

   ```bash
   uv run python scripts/platform_admission.py review --kubeconfig <path>
   ```

   It sends every Role, RoleBinding, Service and CronJob of the service namespaces and of
   `holding-page` back to the API server as a server-side dry run, so nothing changes. For
   each pod it tries a new pod with the same images, also as a dry run, and the image of a
   volume counts as one of them. When the quota of a namespace is full, it says so and the
   verdict of the policies still counts. It lists the Secrets
   of the route namespaces as a table without content and uses only the names. First it proves
   in each namespace that the policies react to an object that breaks them. For the policy
   on Jobs it does that in the name of Argo Rollouts (`kubectl --as`), so the kubeconfig
   needs the right to impersonate it. Where Argo Rollouts may create no Job, it says so.
   A platform namespace that is being deleted accepts no pod, so it is named and not checked.
   Each namespace that `vilna-platform-images` leaves out is named too: read that list, because
   nothing there was checked. In test and prod it holds only `holding-page` and `kube-system`.
3. Exit code 0 and `no object breaks a policy`: open a pull request that sets
   the mode to `Deny` in `values-<env>.yaml` and updates the chart digest in
   `platform/versions.yaml`. Put the output of the check into the pull request.
4. Exit code 1 lists each object with the rule it breaks. Fix the object at its source and
   run the check again. Do not add an exemption for a service.
5. After the merge, run the check again. In `Deny` mode it works the same way.

**Without one.** Nobody has kube credentials for the live clusters yet
([Cloudflare Access](cloudflare-access.md), "Follow-ups"). Until the first service is
deployed, the k3d and kind e2e replaces the live check: it applies every object that git
puts into the service namespaces, with all policies in `Deny`, and then runs the same
review. Only Argo CD writes to the live clusters, and it writes the same objects. The pull
request that sets `mode: Deny` therefore needs a green e2e on its own head, and afterwards
the Applications `admission-policies`, `tenancy-*` and `argo-rollouts` must stay Synced.
After the first service is deployed this argument no longer holds, so switch before that.

Change test first, and prod after that.

To go back, set the mode to `Audit`. TN016 refuses that while a service is deployed in the
environment; then correct the rule or the list instead. Policies refuse only new requests, so a wrong rule cannot
stop a running workload, but it can stop a sync.

## Limits

- A Role may still read everything except through wildcards, for example the Secrets of its
  own namespace, and may still write other kinds.
- The `vilna-tenancy-*` policies trust the namespace label. Only `platform-tenancy` may write Namespaces that
  carry it.
- `vilna-tenancy-secrets` looks only at Argo CD. An administrator can still write a Secret.
