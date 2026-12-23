# Admission policies of the service namespaces

The add-on `platform/addons/admission-policies` holds the ValidatingAdmissionPolicies
of S6.5 (issue 440). The API server checks each create and update in the namespaces of a
policy, whoever sends it.

| Policy | Refuses |
| --- | --- |
| `vilna-tenancy-rbac` | A RoleBinding that names a ClusterRole other than `view`. A Role that uses `*` in `apiGroups` or `resources`. A Role that may change `networkpolicies`, `resourcequotas`, `limitranges`, `roles` or `rolebindings`. A RoleBinding with any subject other than a ServiceAccount of the same namespace: no group (such as `system:authenticated`), no user and no foreign ServiceAccount |
| `vilna-tenancy-externalips` | A Service with `spec.externalIPs` (CVE-2020-8554) |
| `vilna-holding-page-rbac`, `vilna-holding-page-externalips` | The same as the two above, in the namespace `holding-page` |
| `vilna-route-secrets` | Every Secret in `holding-page`, `website` and `website-test` |

A service project of Argo CD may write Roles and RoleBindings. Without the first policy, a
service could give its own pods the right to open its network policy or raise its quota.

**Which namespaces.** The two `vilna-tenancy-*` policies apply where the label
`vilna.io/tier` is `service`. Only the tenancy chart sets it, and a service project may not
write Namespaces. The holding page is not a service and has no such label. Its own two
policies select it by `kubernetes.io/metadata.name`, a label that the API server sets and
nobody can change.

**The bindings of the platform.** Platform controllers need rights in these namespaces, so
the policy admits exactly the RoleBindings listed in `platformBindings`, and those of one
environment in `environmentBindings` of its values file. The name, the role and the only
subject must all match:

| RoleBinding | Role | Only subject |
| --- | --- | --- |
| `edge-traefik` | ClusterRole `edge-traefik-test` or `edge-traefik-prod` | `edge/traefik` |
| `argo-rollouts-workloads` | Role of the same name | `argo-rollouts/argo-rollouts` |
| `kube-state-metrics` | Role of the same name | `observability/kube-state-metrics` |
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

Later add-ons can: Sealed Secrets unpacks into the namespace of a SealedSecret,
cert-manager writes a certificate next to its Certificate, and the replicator copies. For
these namespaces they would need a reviewed entry in `routeSecrets.exemptions`. It names the
namespace, the Secret and the one ServiceAccount that may write it, so a service cannot use
it. Running `helm install` by hand there is refused too.

A tenant with `ingress.from: edge` must be in the list; a unit test compares it with the
catalog. The policy does not cover the namespace `edge` itself.

**What the platform itself creates there.** Checked on 2026-12-22 in the renders of every
add-on (with `enabled=true`) and tenant, also of the open pull requests #842, #843 and #848:

| Object | Verdict |
| --- | --- |
| RoleBinding `edge-traefik` of the tenancy chart and of the holding page (#842) | Admitted by `platformBindings` |
| Role and RoleBinding `argo-rollouts-workloads` | Admitted by `platformBindings`; the Role writes no protected kind |
| Role and RoleBinding `kube-state-metrics` (#859) | Admitted by `platformBindings`; the Role only reads pods |
| Role and RoleBinding `status-page-reader` in `holding-page` (#384, off) | Admitted by `environmentBindings` in test, refused elsewhere; the Role only lists |
| Service `holding-page` | Admitted: no `externalIPs` |
| vmagent, cert-manager | In none of these namespaces |

The e2e tries these bindings and near misses of each.

## Modes

| `mode` | Effect |
| --- | --- |
| `Audit` | Admits the object, warns the client and counts the violation in the API server metric `apiserver_validating_admission_policy_check_total` |
| `Deny` | Refuses the object |

Test and prod start in `Audit`. The disposable k3d and kind clusters run in `Deny`, where
the e2e tries every rule. An error inside a policy counts as a violation, so `Deny` fails
closed.

**No service may be deployed in an environment before it is in `Deny`.** CI enforces that:
rule TN016 of `scripts/platform_tenancy.py check` renders this add-on with the values of the
environment and refuses `deploy.test: true` or `deploy.prod: true` in the tenant catalog
while a policy is missing, is not bound with `Deny` or does not fail closed.

## Changing an environment to Deny

A policy judges requests, not objects that already exist. Check the live objects first,
with the real policies.

**With an administrator's kubeconfig:**

1. The add-on must be synced in `Audit` mode in that cluster.
2. Run:

   ```bash
   uv run python scripts/platform_admission.py review --kubeconfig <path>
   ```

   It sends every Role, RoleBinding and Service of the service namespaces and of
   `holding-page` back to the API server as a server-side dry run, so nothing changes. It lists the Secrets of the route
   namespaces as a table without content and uses only the names. First it proves in each
   namespace that the policies react to an object that breaks them.
3. Exit code 0 and `no object breaks a policy`: open a pull request that sets
   `mode: Deny` in `values-<env>.yaml` and updates the chart digest in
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

To go back, set `mode: Audit`. Policies refuse only new requests, so a wrong rule cannot
stop a running workload, but it can stop a sync.

## Limits

- A Role may still read everything except through wildcards, for example the Secrets of its
  own namespace, and may still write other kinds.
- The `vilna-tenancy-*` policies trust the namespace label. Only `platform-tenancy` may write Namespaces that
  carry it.
- Image digests, resource requests, non-root users and Secrets with data from any service
  repository are the other policies of S6.5. They are not built yet.
