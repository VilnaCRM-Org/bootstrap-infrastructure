# Platform tree

`platform/` holds the Kubernetes platform that Argo CD reconciles: the Argo CD
add-on itself, the AppProjects, the add-on ApplicationSet and one root
Application per environment. `scripts/platform_tree.py` checks the tree
offline, installs it on a fresh cluster (`bootstrap`), refreshes a vendored
chart after a pin bump (`vendor`) and proves the whole flow on a disposable
k3d or kind cluster (`e2e`). Versions come only from
[`platform/versions.yaml`](platform-versions.md).

## Layout

```text
platform/
├── versions.yaml                    # pins (see platform-versions.md)
├── addons/
│   └── argocd/                      # umbrella chart over the vendored upstream chart
│       ├── Chart.yaml               # one dependency argo-cd; vilnacrm.io/upstream-sha256
│       ├── charts/argo-cd-<v>.tgz   # vendored upstream chart (sha256 = upstream index digest)
│       ├── values.yaml              # Argo CD core mode, digest-pinned images
│       └── values-{local,test,prod}.yaml
│   ├── namespaces/                  # creates the namespaces of the other add-ons
│   ├── monitoring-crds/             # the CRDs ServiceMonitor and PrometheusRule
│   ├── observability/               # metrics, alerts, node-exporter and Perses (see observability.md)
│   ├── kafka/                       # event bus, off (see kafka.md)
│   ├── valkey/                      # cache and history, off (see valkey.md)
│   ├── admission-policies/          # policies of the service namespaces (admission-policies.md)
│   ├── cluster-view/                # read-only cluster view for people and agents (kube-access.md)
│   └── argo-rollouts/               # Argo Rollouts with the Gateway API plugin
├── projects/
│   ├── kustomization.yaml
│   ├── platform-root.yaml           # project of the root Application
│   └── addon-argocd.yaml            # one project per add-on: addon-<dir>
├── applicationsets/
│   ├── kustomization.yaml
│   ├── addons.yaml                  # one Application per platform/addons/<dir>
│   ├── services.yaml                # one Application <service>-<env> per deployed tenant
│   └── tenancy.yaml                 # one Application per platform/tenancy/tenants/<name>.yaml
└── root/
    ├── local.yaml, test.yaml, prod.yaml       # root Applications
    └── local/, test/, prod/kustomization.yaml # overlays: projects + applicationsets + env
```

Every manifest names the canonical repository
`https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git` and the revision
`main`.

Argo CD runs in core mode (strategy §3.3): no API server, UI or Dex. The
application controller, repo server, ApplicationSet controller, notifications
controller and Redis each run one replica in every environment. The CRDs are
kept when the release is removed (`crds.keep` and the sync options
`Prune=false,Delete=false`), so deleting the `argocd` Application never deletes every Application.

## Projects

| Project | May deploy | Notes |
| --- | --- | --- |
| `platform-root` | `argoproj.io` `AppProject` and `ApplicationSet` in `argocd` | Destinations are exactly the in-cluster `argocd` namespace. No cluster-scoped kinds. The root can't deploy workloads. |
| `addon-<dir>` | Only that add-on's namespaces and the cluster-scoped kinds in its reviewed allowlist | Each blacklists `argoproj.io` `AppProject`, `Application` and `ApplicationSet`, so an add-on can't create projects or Applications to widen its own privileges. |

No other project name is allowed in `platform/projects` (`default` included).
The cluster-scoped kinds of each add-on are the explicit per-add-on allowlist
`ADDON_CLUSTER_KINDS` in `scripts/platform_tree.py`. Each add-on story appends
its own entry in a reviewed pull request. Wildcards are never allowed.
`Namespace` is allowed only in `platform-tenancy` and, with exact names, in
`addon-namespaces` (see [Namespaces of the add-ons](#namespaces-of-the-add-ons)).
`argocd` may write `CustomResourceDefinition`, `ClusterRole`, `ClusterRoleBinding`
and `scheduling.k8s.io/PriorityClass`; `argo-rollouts`, `monitoring-crds` and
`observability` only `CustomResourceDefinition`; `edge` the first three,
`GatewayClass`, `ValidatingAdmissionPolicy` and its binding (see [edge](edge.md)).

`addon-argocd` is effectively cluster-admin: Argo CD manages itself, so a
change to `platform/addons/argocd` can grant itself any permission. The control
is CODEOWNERS review: `/platform/` is owned by `@Kravalg` like the other
governance paths. PT008 rejects any widening of `platform-root` or of an
add-on project beyond its allowlist, but changes still need CODEOWNERS review.
Admission control (policy-controller and ValidatingAdmissionPolicy against
`cluster-admin` bindings and wildcard ClusterRoles, §3.10) is a required
follow-up and is not part of this story. Other add-on projects must not list
`argocd` as a destination, so `argocd-cm`, `argocd-rbac-cm` and repository
Secrets are out of their reach. An add-on dir without its project is rejected
at sync.

## Ownership after first boot

1. `bootstrap` renders `platform/addons/argocd` with the pinned helm, using the
   same release name (`argocd`), namespace and value files as the `argocd`
   Application, and with the cluster's own Kubernetes version
   (`--kube-version` from `kubectl version`) and API list (one `--api-versions`
   per entry of `kubectl api-versions`), as Argo CD's repo-server does. The
   hand-over therefore matches Argo CD's render. Before it changes anything,
   `bootstrap` server-side dry-runs `platform/projects` and
   `platform/root/<env>.yaml` with field manager `argocd-bootstrap`; a conflict
   aborts with exit 3 before the Argo CD release is touched, so a re-run after
   fixing it starts clean. Each dry-run runs when its CRD exists
   (`appprojects.argoproj.io` for the projects, `applications.argoproj.io` for
   the root Application), so a partial CRD install is still checked. On a
   cluster with neither CRD, such as first boot, or without namespace `argocd`
   (CRDs kept after the namespace was deleted), there is nothing to conflict
   with and the dry-run is skipped.
   It then server-side applies the render with that field manager.
2. `bootstrap` applies `platform/projects` and `platform/root/<env>.yaml`.
3. The root Application syncs `platform/root/<env>/`: the projects and the
   `addons` ApplicationSet. The ApplicationSet creates Application `argocd`,
   which takes over the Argo CD release with `ServerSideApply=true`. The
   hand-over is a no-op diff only when the checkout `bootstrap` ran from is the
   revision Argo CD tracks (`targetRevision: refs/heads/main`; the full name,
   because a tag may be called `main` too). From an older checkout,
   Argo CD applies `main` right after the hand-over: the checkout pins the
   first install, not later reconciliation.

From then on git is the only writer, and `selfHeal` reverts drift. A second
`bootstrap` run on the same revision changes nothing and succeeds.

## Bootstrap contract for first boot (S1.8)

The first-boot script on the first server runs, after k3s is Ready:

```bash
python3 -I scripts/platform_tree.py bootstrap \
  --env <test|prod> \
  --helm /path/to/pinned/helm --kubectl /path/to/pinned/kubectl \
  --kubeconfig /etc/rancher/k3s/k3s.yaml [--timeout 300]
```

- Run it from a checkout of the current `main` HEAD of this repository.
  `--root` defaults to that checkout. The root and add-on Applications track
  `main`, so an older checkout is not kept: Argo CD syncs `main` as soon as it
  takes over.
- `bootstrap` imports only the Python standard library, so the system
  `python3 -I` is enough. Install `helm` and `kubectl` from the pins in
  `platform/versions.yaml` (sha256-verified) before running it.
- `--kubeconfig` is required and must name an existing file (exit 2 otherwise), so `bootstrap` never falls back to whatever
  cluster `KUBECONFIG` or the default context points at. Before it applies
  anything it prints the target API server from that kubeconfig. First boot
  passes `/etc/rancher/k3s/k3s.yaml`. It reads and prints no secret.
- Every apply is server-side (the Argo CD CRDs exceed the client-side
  annotation limit). It waits for the CRDs and for every Argo CD Deployment and
  StatefulSet to roll out. A wait that fails is retried every 2 seconds, because
  a CRD has no status right after the apply. `--timeout` is one bootstrap-wide
  deadline for the CRD wait and all rollouts together; each kubectl attempt's
  own `--timeout` is the remaining budget (at least 1 second), and the failure
  message starts with `bootstrap did not finish within <n>s`. It exits 0 on
  success, 2 on a usage error and 3 on a tool or cluster error.
- Exit 0 means the cluster accepted Argo CD, the projects and the root
  Application. It does not prove that Argo CD reached git and took over. The
  first-boot caller must then wait until Applications `root` and `argocd` in
  namespace `argocd` report `status.sync.status` `Synced` and
  `status.health.status` `Healthy` (the e2e does this), and fail first boot
  otherwise. A repeat `bootstrap` does not prove a later recovery either.
- The caller is `scripts/k3s_first_boot.py` (issue 389), embedded in the node's
  cloud-init user data and run once per reinstall generation on the init node.
  It installs the pinned helm and kubectl, runs `bootstrap`, then waits for
  `root` and `argocd` as described above. Runbook:
  [k3s node bootstrap](k3s-node-bootstrap.md).
- Upgrade seam: `pulumi/clusters/k3s-pin.json` is the only k3s version source. The reinstall plan
  (RI016) refuses a join when the pin differs from the version of a peer: that of its
  newest verified done report, or a newer one that is done in
  [`platform/k3s-upgrades.yaml`](k3s-upgrades.md).

## Offline check

```bash
uv run python scripts/platform_tree.py check
make test-platform-tree        # check + unit tests at 100% coverage, in Docker
make test-platform-tenancy     # TN001-TN017 on the real helm render, in Docker
```

`scripts/platform_tenancy.py check --helm PATH [--root DIR] [--catalog-extra DIR]`
renders every tenant of `platform/tenancy/tenants/` (and of each extra fixture
catalog) with the pinned helm and applies rules TN001-TN017 to the catalog, the
render, the tenant AppProjects and the ApplicationSets `tenancy`, `services` and `services-kafka`.
`scripts/platform_tenancy.py projects [--write]` prints or writes the AppProjects
and kustomization entries derived from the catalog, so a new tenant is one
catalog file plus one command. The `platform` job (`Platform checks`) of `PR Checks` runs both
targets.

| Rule | Fails when |
| --- | --- |
| PT001 | An add-on dir has no pin, its pin path differs, or it has no AppProject `addon-<dir>`. Also fails for an `addon-*` project without a dir. |
| PT002 | A pin has no add-on dir. |
| PT003 | The umbrella dependency name or version differs from the pin, or its repository is not https. |
| PT004 | The vendored `.tgz` is missing, extra, empty, or its sha256 differs from `vilnacrm.io/upstream-sha256`. |
| PT005 | `values.yaml` or `values-{local,test,prod}.yaml` is missing. |
| PT006 | A root Application or overlay is missing or wrong, or the overlay doesn't patch exactly the ApplicationSets `addons` (to `values-<env>.yaml`) and `services` and `services-kafka` (to the switch, name and revision of its environment). A root Application must have exactly the keys `apiVersion`, `kind`, `metadata` (`name`, `namespace` only), `spec` (`project`, `source`, `destination`, `syncPolicy` only), source `repoURL`, `targetRevision`, `path`, destination `server`, `namespace`, and the fixed `syncPolicy`. Inline `kustomize`, `directory`, `helm`, `sources` or any other key fails. |
| PT007 | A manifest names another repository URL or a revision other than `main`. The `sourceRepos` of a tenant project (a name derived from a `platform/tenancy/tenants/<name>.yaml` file stem) are the OCI chart repository and are skipped here; `platform_tenancy.py check` (TN011) pins them exactly. The ApplicationSets `services` and `services-kafka` read the service repositories and are skipped too; TN015 pins both whole objects. |
| PT008 | A project is not named `platform-root`, `addon-<dir>`, `platform-tenancy` or a tenant project derived from the catalog (`<name>`, `<name>-test` and, for `kafka: true`, `<name>-kafka`, `<name>-test-kafka`), uses a glob character (`* ? [ ] { } !`) in any string except its description or a `Namespace` kind outside `platform-tenancy` and `addon-namespaces` (the only projects that may hold it, the latter only by exact name, see PT014), has destinations other than exactly its own namespace on the in-cluster server (extra namespaces only via `ADDON_EXTRA_NAMESPACES`), or an `addon-*` project lacks the `argoproj.io` blacklist or lists a cluster-scoped kind outside its allowlist. The root and add-on rules apply first, so a tenant file whose stem collides with an `addon-*` project name still gets the add-on rules. Also fails when a non-Argo CD add-on project targets `argocd`, or `platform-root` allows more than `AppProject`/`ApplicationSet` or has other destinations than the in-cluster `argocd`. |
| PT009 | The merged Argo CD values of any environment break §3.3: core mode, one replica, `crds.keep`, `Prune=false,Delete=false`, `networkPolicy.create`, `admin.enabled: "false"`, no `application.namespaces`, images equal to the pinned `tag@digest`. For a local chart without upstream the base and each environment's merged `image.repository`, `image.tag` and `image.digest` must equal a pinned image, so pin drift fails even while the add-on is disabled. Only the add-on `namespaces` may have no image. |
| PT010 | A YAML file is missing, can't be parsed, or has the wrong shape. |
| PT011 | `platform/applicationsets` does not hold exactly the ApplicationSets `addons`, `services`, `services-kafka` and `tenancy` (`platform_tenancy.py` checks the shape of `tenancy` with TN013 and of the two `services` sets with TN015), or `addons` does not have one git directories generator over `platform/addons/*`, template project `addon-{{ .path.basename }}` and `preserveResourcesOnDeletion: true`. The template destination must be the in-cluster server and namespace `{{ .path.basename }}`, the source path `{{ .path.path }}` and the repository URL canonical. A `templatePatch` or a generator-level template also fails. The whole template is pinned: `metadata` is exactly `name` and `namespace`, `spec` has exactly `project`, `source`, `destination` and `syncPolicy`, `source` has exactly `repoURL`, `targetRevision`, `path` and `helm`, and `helm` has exactly `releaseName` and `valueFiles` (`values.yaml`, `values-ENV.yaml`), so `values`, `valuesObject`, `parameters`, `fileParameters`, `sources` and `kustomize` fail. Top-level keys and the template `syncPolicy` are fixed too. |
| PT013 | `platform/addons/argocd/templates/priorityclasses.yaml` does not hold exactly `vilna-platform` > `vilna-prod` > `vilna-batch` > `vilna-test` (strictly descending integer values, pinned to the reviewed 1000000, 0, -1000 and -10000), `preemptionPolicy: Never` for batch and test and `PreemptLowerPriority` otherwise, `globalDefault: false`, the `Prune=false,Delete=false` annotation and a description. `scripts/platform_tenancy.py check` (TN010) also fails when a class is above `vilna-prod` and is missing from the prod `deny-platform-priority` quota. With `check --helm <helm>` also: the set of PriorityClass objects in the rendered Argo CD chart (any env) differs from the reviewed four (same names, `value`, `preemptionPolicy`, `globalDefault`), so a class added in another template fails. |
| PT014 | The add-on `namespaces` names a namespace that is not the directory of another add-on or in `ADDON_EXTRA_NAMESPACES`, or that is protected (`argocd`, `default`, `kube-*`) or a tenant namespace; an entry holds anything but `enabled: true\|false`, and for `logs`, the only name in `PRIVILEGED_NAMESPACES`, also exactly `podSecurity: privileged` ([why](edge-and-logs.md#turn-on-the-log-store)); an environment adds, removes or reorders a name; the `Prune=false,Delete=false` annotation is missing; or `clusterResourceWhitelist` of `addon-namespaces` is not exactly these names. |
| PT015 | With `check --helm <helm>`: the RBAC objects that an add-on in `RBAC_PINNED` or `ADDON_EXTRA_NAMESPACES` renders with `enabled=true` differ from `platform/rbac/<dir>.yaml` in any environment (kind, namespace, name, rules, roleRef, subjects), or it renders a Namespace or, outside its own namespace, anything but these RBAC objects and the ones that `ADDON_FOREIGN_OBJECTS` names one by one (the NetworkPolicy of `api-gateway-access`, whose spec the same file pins, and the sealed passwords of `databases` for core-service and user-service). Objects inside a `List` count, here and in PT012, PT013 and PT016, because Argo CD applies them. |
| PT012 | A kustomization under `platform/projects`, `platform/applicationsets` or `platform/root/<env>` has a key other than `apiVersion`, `kind`, `resources` (overlays also `patches`, whose entries have only `target` and `patch`), or its `resources` differ from the local files (a URL, `..` or an extra entry fails). A file in `projects/` that is not an AppProject, one in `applicationsets/` that is not an ApplicationSet, an unexpected file under `platform/root`, or an `argoproj.io` object elsewhere under `platform/` (only vendored subcharts under `platform/addons/<dir>/charts/` and the Helm templates under `platform/tenancy/templates/` are excepted, the latter because `platform_tenancy.py check` validates their render; the argocd `templates/` is not, because bootstrap applies its render directly; the `templates/` of every other add-on is exempt from YAML parsing but is scanned as text, and any `argoproj.io`, `AppProject`, `Application` or `ApplicationSet` in it also fails; only `templates/rbac.yaml` of the controllers `argo-rollouts*`, `status-page` and `cluster-view` may have the line `- apiGroups: [argoproj.io]`, whose rules PT015 pins, and `tenancy-analysis.yaml` of `admission-policies` its one resource rule with that group, and `load-jobs.yaml`, `smoke-jobs.yaml` and `route-jobs.yaml` there the label `analysisrun.argoproj.io/uid`, and `stateful-delete.yaml` there the annotation `argocd.argoproj.io/sync-options`, and `kafka-tenant.yaml` there the annotation `argocd.argoproj.io/tracking-id`) also fails. |
| PT017 | A part of the status page, the uptime page or the mail catcher is on in the merged prod values: `enabled` of `status-page` or `uptime-page`, one of their namespaces, `statusPage.enabled` or `uptimePage.enabled` of `cloudflared`, `argo-cd.statusPageReader.enabled` of `argocd`, `gateway.enabled` of `logs`, or `enabled` of `mail-test` and its namespace (`TEST_ONLY_SWITCHES`). A switch that is set must be a literal `false`; `null`, `0` and `"false"` fail. |
| PT018 | With `check --helm <helm>`: an add-on, rendered with `enabled=true` for test or prod, brings a node autoscaler (an image or an API group of one). The cluster grows only by a reviewed stack change: [Grow rule](runbooks/grow-rule.md). A HorizontalPodAutoscaler is allowed. |
| PT019 | With `check --helm <helm>`: a SealedSecret of `ADDON_FOREIGN_OBJECTS` is for a namespace in `routeSecrets.namespaces` of `admission-policies`: Traefik reads every Secret there (ADR-52). Or a rendered one is for the other environment, its Secret is not of the type `kubernetes.io/basic-auth` (`Opaque` for `alertmanager-slack`, which may hold only the sealed key `url`), it holds more than the username in plain text, or its scope is not strict |

## Local end-to-end run

Needs Docker and network access to download the pinned tools and images. Run
one cluster at a time on a workstation.

```bash
make test-platform-cluster CLUSTER=k3d
make test-platform-cluster CLUSTER=kind
make test-platform-cluster CLUSTER=canary   # only the canary run, on k3d, about an hour
uv run python scripts/platform_tree.py e2e --cluster k3d --keep   # keep it for debugging
```

The run:

1. Installs the pinned helm, kubectl and k3d or kind into a temporary dir
   (`platform_versions.py install-tools --only ...`).
2. Creates a cluster named `ptree-<pid>-<random>` from the pinned node image
   (k3d without traefik). Parallel runs don't collide.
   The Docker network of the cluster must lie inside `apiServer.cidrs` of the
   `values-local.yaml` files, or argo-rollouts and observability never get ready.
   The public registry of AWS, where Argo CD gets Redis, often refuses a GitHub runner
   (429). So the node first asks `mirror.gcr.io` and Docker Hub for the same digest, and
   then AWS. The containerd of kind cannot rewrite the path of an image, so on kind the
   run copies Redis from the first of the two that answers. The digest is pinned, so a
   mirror cannot change the image.
3. Copies the working tree's `platform/`, the S4.2 fixture sources and the
   tenancy fixture sources into a throwaway git repository, in a fixed order:
   copy, then `platform_tenancy.py stage` (steps 1-3: fixture tenants,
   `projects --write`, both checks on canonical URLs), then the URL rewrite,
   then `stage --append-source` (step 4) and the commit. In that copy only, it
   replaces the canonical URL
   with `git://<gateway>:<port>/platform.git`, then serves the copy with
   `git daemon`. `<gateway>` is the IPv4 gateway of the cluster's Docker network
   (`k3d-<cluster>` on k3d, `kind` on kind), read after the cluster exists. The
   daemon listens on that address only, never on all interfaces, and the free
   port is probed on that address. k3d publishes its API on `127.0.0.1` only.
   Before bootstrap the run requires the daemon to be alive and `git ls-remote`
   on that URL to return the snapshot SHA. Before the snapshot it records the
   source checkout and prints `e2e: source HEAD <sha> (clean|dirty)`; the final
   `passed at snapshot` line repeats it.
4. Runs `bootstrap --env local` twice, under `python3 -I -S` to prove that it
   needs no third-party module. After each run it waits until `root`, every
   add-on Application and every `tenancy-<name>` Application are Synced and
   Healthy. Before run 2 it records
   `metadata.generation` and a sha256 of `spec` for the Argo CD Deployments and
   StatefulSet, the AppProjects and Application `root` (for the Application only the spec digest,
   because that CRD has no status subresource and status writes bump its
   generation). After run 2 every Application must show a `status.reconciledAt`
   newer than the latest one read after run 2 exits, and the recorded values must be
   unchanged, otherwise the run fails naming the object. It prints
   `e2e: bootstrap run 2 changed nothing (<n> objects compared)`.
5. Checks that every Application synced the snapshot URL at the snapshot HEAD
   SHA rather than GitHub `main`. It checks the live Argo CD workloads
   (names, one replica, pinned images, no server or Dex). It checks that no
   add-on Application owns an `argoproj.io` object. It prints one line per
   Application (`e2e: app <name> sync=<s> health=<h> revision=<rev>`) and per
   core workload (`e2e: workload <kind>/<name> replicas=<n> images=<...>`).
6. Applies the four escape fixtures from `tests/fixtures/platform/argocd/`:
   a tenant project targeting `kube-system`, the real `addon-argocd` project
   targeting `kube-system`, the real `platform-root` project syncing a
   ConfigMap, and the real `addon-argocd` project syncing an AppProject. Each
   must be rejected with the real Argo CD message of its case, naming the
   expected project ("do not match any of the allowed destinations in project"
   for the first two, "resource :ConfigMap is not permitted" and "resource
   argoproj.io:AppProject is not permitted" for the others). ConfigMap `fixture-escape` and AppProject
   `fixture-injected` must exist nowhere.
7. Runs the [tenancy phase](#tenancy-phase-of-the-e2e) (`platform_tenancy.py e2e`)
   as a child process started with the same Python.
8. Removes the Docker containers and networks labelled `vilna.io/e2e-run=<run>`,
   deletes the cluster, stops the daemon and removes the temporary dir on every
   exit path, including SIGTERM and SIGHUP. The git daemon's whole process group
   is terminated (SIGKILL after 10 seconds), because it forks a child per
   connection. The teardown itself ignores SIGTERM, SIGHUP and SIGINT. With `--keep`, the cluster, kubeconfig and daemon stay, and their
   names are printed.

On failure, Application, ApplicationSet and AppProject YAML, events, pod
listings and Argo CD pod logs are written to
`.artifacts/platform-tree/<run-name>/`. Secrets are never dumped. CI uploads
that dir as the `platform-tree-<cluster>` artifact.

The `Platform checks` job (`.github/workflows/pr-checks.yml`) runs
`make test-platform-tree` for every pull request that changes the platform. The `Argo CD e2e` job (`.github/workflows/pr-heavy.yml`)
runs the e2e on k3d for a pull request and skips drafts.
`.github/workflows/nightly-clusters.yml` runs it on kind on `main` (see
[Nightly runs](ci-architecture.md#nightly-runs)).

## Canary run

`platform_tree.py e2e --cluster k3d --canary` does steps 1 to 5 and then only
`scripts/platform_canary_e2e.py`: the canary of the website with real Traefik metrics. It
turns on the edge with the entry point of the load, the scrape targets and `syntheticLoad`
of the tenant through Argo CD. The website is the library chart with the project of
`website-test`, the `ignoreDifferences` and the `syncPolicy` of the ApplicationSet
`services`, and the pinned Traefik image as web server. A good release answers 200, a bad
one 502. The run prints the seconds from the commit to the end of each case.

It takes about an hour, so it does not run on pull requests. `.github/workflows/canary-e2e.yml`
runs it every night on `main`, and a failed night opens an issue. **Run it by hand on the
branch before a merge that changes the analysis, the Rollout templates or the load:**

```bash
gh workflow run canary-e2e.yml --ref <branch>
```

| Case | Must happen |
| --- | --- |
| First sync | The routes have the weights 100 and 0 |
| Network | Only the load pods reach port 8001, and they reach nothing else |
| Good release | The metrics promote it. The sync of another object leaves the weights and selectors alone. The recorded series have the label `namespace="observability"` |
| The old release again, with the values of the website (`fastRollbackMinutes: 0`) | It is a full canary, promoted by the metrics. This case comes before every bad release, because a canary [soon after a bad one](vilna-service-chart.md#the-next-version-after-a-bad-one) counts its errors |
| Bad release | The analysis fails, the canary is aborted, visitors stay on stable |
| No metrics of Traefik | The canary pauses and is not promoted; `CanaryNeedsAttention` starts. A person promotes the bad release |
| The aborted release again | It is measured again |
| The old release again | With `fastRollbackMinutes: 30` its pods come back at once |
| A canary that was left without an abort, another promotion, the same release again | It is measured again |
| Another path, header and host of the route | They arrive during and after a canary, and the weights come back |

It does not prove: DNS, TLS and the tunnel, the poll of the ApplicationSet (it asks Argo CD
to refresh), a real website image, or the time that a release takes on the servers.

## Tenancy phase of the e2e

[Platform tenancy](platform-tenancy.md) describes the catalog and the chart. The
phase starts after the S4.2 negative cases and runs on both k3d and kind unless
noted.

1. `stage` step 1 copies the fixture tenant `probe-svc` from
   `tests/fixtures/platform/tenancy/tenants/` into the snapshot catalog when the
   real catalog has no file of that name (it prints which one it used). Step 2
   runs `projects --write`. Step 3 runs `platform_tree.py check` and
   `platform_tenancy.py check` on the staged tree with canonical URLs. After
   the URL rewrite, step 4 appends the git URL to the `sourceRepos` of the
   fixture tenant projects only and fails when anything else under `platform/`
   differs from the state recorded at step 3. Every helper uses `sys.executable`.
2. Every `tenancy-<name>` Application must be Synced and Healthy at the
   snapshot SHA, and `vilna.io/service` + `vilna.io/env` must select exactly one
   namespace per tenant and env.
3. Project cases from `tests/fixtures/platform/tenancy/apps/` (sources in
   `src/<case>/`, served as `fixtures/tenancy/<case>`): T18 a test project
   targeting the prod namespace, T19 NetworkPolicy and ResourceQuota writes,
   T20 a ClusterRole, T21 a Deployment in the kafka namespace and a kafka
   project targeting the service namespace, T22 the tenancy project writing a
   Deployment or targeting `kube-system`, T23 an AppProject. Each must be
   rejected with the real Argo CD message naming the project; T24 syncs the
   positive controls (a ConfigMap in the service namespace; Job, ConfigMap and
   SealedSecret in `kafka-test`, which the policy `vilna-kafka-tenant` refuses under
   another name). T34 then takes the name of the ConfigMap of T24 for a hook, with the sync
   options of `services-kafka`: its sync must fail and the ConfigMap must stay the same object.
   A fixture SealedSecret CRD is installed only
   when the real one is absent. Objects named `fixture-escape-*` must exist
   nowhere afterwards.
   Then the service discovery case (`scripts/platform_services.py`, S8.1): two
   ApplicationSets with the committed generators and template read a fixture
   catalog and fixture releases from the snapshot. Exactly `svc-a-test`, `svc-b-test`
   and `svc-e-test` must appear, the first two with the digests of their release files
   and `svc-e-test`, whose release file is hostile, with empty ones. `svc-b-prod`
   must be rejected because its AppProject is missing, and the placeholder release
   and the tenant without the switch must create nothing. No fixture chart exists,
   so nothing is deployed and the pull of a chart by digest is not tested.
4. Live admission in `website-test` (T13): a privileged pod is rejected by PSA,
   NodePort and LoadBalancer Services by the quota, a pod with PriorityClass
   `vilna-prod` and an unclassed pod by `deny-other-priority`, a `vilna-platform`
   pod in the prod namespace by `deny-platform-priority`, and an over-quota test
   pod by `tenancy`; an admission-only control checks that a prod pod created
   before keeps its UID and stays Running (a rejected pod never reaches the
   scheduler, so this does not prove the absence of preemption; that rests on
   `vilna-test` having `preemptionPolicy: Never` and on the class order). Controls: a restricted `vilna-test` pod without resources is
   admitted and gets the LimitRange defaults (including ephemeral-storage), an
   unclassed prod pod and a ClusterIP Service are admitted. Before that the run
   asserts that the four live PriorityClasses equal the add-on template (the e2e
   creates no stand-in classes). Probe pods and Jobs in `*-test` tenant namespaces name `vilna-test`.
5. On kind it prints `e2e: netpol probes skipped on kind (enforcement proof runs
   on k3d with kube-router)`. On k3d it runs the NetworkPolicy matrix (T2-T11):
   - Stand-in namespaces (`tenancy-open`, `edge`, `observability`, `flags-test`,
     `kafka-test`, `kafka`, `valkey-test`, `databases`) are created when
     absent, each with a listener pod from the pinned probe image
     (`build_images.netpol-probe`, UID 65534, PSA `restricted`).
   - External stand-in: a Docker network on the first free `/28` of TEST-NET-2
     (`198.51.100.0/24`, never routed on the internet) with a listener container
     at `.10` on 80, 443 and 587, and the k3d node attached to it.
   - Link-local stand-in: a sidecar that shares the node's network namespace
     (`--cap-add NET_ADMIN`) adds `169.254.169.254/32` to `lo` and listens on 80
     and 443. The host routing table is never touched.
   - Probes use pod and stand-in IPs, never DNS names (DNS is its own first
     positive case). Open probes retry every 2 s for up to 60 s; blocked probes
     run only after every open probe passed and must fail three rounds in a
     row. Every blocked probe needs an open probe from the same pod and an open
     probe to the same target and port (checked before the run).
   - Output: one line per probe, `e2e: netpol <ns>/<pod> -> <target>:<port>
     expected=<open|blocked> got=<open|blocked> case=<T..>`, also written to
     `.artifacts/platform-tree/<run>/netpol.txt`. Two Jobs prove the route
     (`gateway-control`) and R2 backup (`external`) cases.
6. Cleanup runs on every exit path, including SIGTERM: stand-in pods, namespaces
   and CRD the run created, the sidecar, the listener container and the Docker
   network. The parent also removes everything labelled `vilna.io/e2e-run=<run>`.

After the tenancy phase, `scripts/platform_admission.py e2e` tries every rule of the
[admission policies](admission-policies.md) with server-side dry runs, and then checks the
Roles, RoleBindings, Services and CronJobs that the platform itself created.

After that, `scripts/platform_digest_e2e.py` starts the pinned registry image
in the Docker network of the cluster and proves that Argo CD deploys a chart by its digest
(S8.2). The phase removes the container at its end; the teardown also removes everything with
the run label.

`scripts/platform_secrets_e2e.py` follows after the smoke tests, see
[What the e2e proves](#what-the-e2e-proves).

## Adding an add-on

1. Create `platform/addons/<dir>/` with `Chart.yaml`, the vendored chart,
   `values.yaml` and `values-{local,test,prod}.yaml`.
2. Pin it under `addons.<dir>` in `platform/versions.yaml` (see
   [platform versions](platform-versions.md)) and add its Renovate package
   rule.
3. Add the AppProject `addon-<dir>` to `platform/projects/` and list it in
   `kustomization.yaml`. Allow only the add-on's own namespaces (never
   `argocd`) and only the cluster-scoped kinds it needs. Add those kinds to
   `ADDON_CLUSTER_KINDS` in `scripts/platform_tree.py` in the same reviewed
   pull request (never `Namespace`, never a wildcard). Keep the `argoproj.io`
   blacklist.
4. Add its namespace as described below.
5. Run `make test-platform-tree`, `make test-platform-tenancy` (helm-unittest of
   every add-on with a `tests` directory), `make test-platform-versions` and the
   e2e.

## Namespaces of the add-ons

The ApplicationSet deploys each add-on to the namespace equal to its dir name.
The add-on `namespaces` creates these namespaces with the Pod Security profile
`restricted`. First boot still creates `argocd` and `cloudflared`, because it
writes Secrets there before Argo CD runs; they are not listed.

To add a namespace, in one pull request:

1. Add `<name>: {enabled: false}` to `platform/addons/namespaces/values.yaml`
   and `enabled: true` to each `values-<env>.yaml` that runs the add-on.
2. Add the `Namespace` entry with `name: <name>` to
   `platform/projects/addon-namespaces.yaml`, in the same order.
3. Update `addons.namespaces.chart.digest` in `platform/versions.yaml`.

Both Applications sync at the same time. If the add-on comes first, its sync
fails and Argo CD retries it (five times, 5 seconds doubling), by which time the
namespace exists. Turning an entry off or removing it leaves the live namespace
in place; delete it by hand when it is empty, with an
[approval](admission-policies.md#deleting-what-holds-data).

An add-on that needs another namespace, such as `kube-system`, sets it in its
chart values and lists it in `ADDON_EXTRA_NAMESPACES` and in its project.

`CreateNamespace=true` is not used. Argo CD 3.6.3 checks the created Namespace
against the project like any other object (`autoCreateNamespace` runs before the
permission check in `gitops-engine/pkg/sync/sync_context.go`), so every add-on
project would need the kind `Namespace`, and an add-on could then change the Pod
Security labels of its own namespace.

## Secrets and certificates

Four parts bring secrets into a cluster (S4.3, S4.11, S3.2). The
[switch-on order](#switch-on-order) says which are on. The website needs none of them. The local e2e runs all four.

| Part | What it does | On |
| --- | --- | --- |
| metrics-server | Part of k3s (only `traefik` is disabled), so there is no add-on for it. The k3d e2e waits until it measures the node | everywhere, by k3s |
| `platform/addons/sealed-secrets` | Unseals a SealedSecret from Git into a Secret of its namespace | test and prod, and in the e2e |
| `platform/addons/cert-manager` | Issues certificates and renews them | test, prod and `local`, with a private CA |
| `platform/addons/replicator` | Copies a certificate from `cert-manager` to `edge` | only in the e2e |

### Sealed Secrets

- **One key per cluster, and it never renews.** First boot creates the Secret
  `sealing-key-bootstrap` in `kube-system` ([Cluster secrets](cluster-secrets.md)).
  `keyrenewperiod` is `"0"`, and the render fails on another value.
- **The controller cannot make a key.** It runs in the namespace `sealed-secrets` and may
  only read Secrets in `kube-system`. If the key is missing, it stops with an error. With
  the upstream rights it would make a key that nobody has a copy of. Its rights include the
  other Secrets of `kube-system`, because RBAC cannot limit a list to a label.
- **It works only in the namespaces of `additionalNamespaces`** (`cert-manager` and
  `observability`, in test also `kafka-test` and `valkey-test`, in prod `kafka`, `valkey` and `logs`, in both also those of
  `user-service`, `notification-service` and `core-service`, everywhere also `databases`, and in test and prod `api-gateway-secrets`). For another one, change that list and `platform/rbac/sealed-secrets.yaml`
  in one reviewed pull request. No namespace with routes may be in it (ADR-52). All of them
  must exist: without one of them the controller does not start, and nothing unseals.
- **Scope is strict:** a SealedSecret unseals only under its own name in its own namespace.

### cert-manager

- **It works in one namespace.** The upstream ClusterRoles read and write every Secret of the
  cluster. `templates/rbac.yaml` replaces them with Roles in `cert-manager`, pinned in
  `platform/rbac/cert-manager.yaml` (PT015).
- **Therefore the issuers are `Issuer` objects and not ClusterIssuers.** A ClusterIssuer needs
  the right to read Secrets in every namespace. All Certificates are in `cert-manager`.

| Value | Issuers | Credential |
| --- | --- | --- |
| `issuers.cloudflareDns01` | `letsencrypt-staging`, `letsencrypt-prod` | the Cloudflare token, one SealedSecret for both |
| `issuers.http01` (client switch; needs more rules in the pinned RBAC) | `letsencrypt-http01-staging`, `letsencrypt-http01-prod` | none |
| `issuers.privateCa` (client switch) | `private-ca` | none; cert-manager creates the CA |

`privateKeySecretRef` in the ACME issuers is no credential to provide: cert-manager writes the
key of its own ACME account there.

- **Do not turn `enabled` back off** in `cert-manager` or `sealed-secrets` while their objects
  exist. The upstream charts cannot protect their CRDs from Argo CD, so a sync with prune
  deletes the CRDs, and with them every Certificate or every SealedSecret and the Secrets
  that came from them. To stop Sealed Secrets, set `sealed-secrets.createController: false`.
  To stop cert-manager, set `cert-manager.replicaCount: 0`.
- **Never go back below v1.21.4.** v1.21.3 has the known bug CVE-2026-97054. A unit test refuses
  an older version as soon as cert-manager is on.
- To bump it, replace `charts/*.tgz`, then set the versions and the annotation in
  `Chart.yaml`, the four images in `values.yaml` and the pins. Compare `templates/rbac.yaml`
  with the upstream `rbac.yaml` files of the new version. `platform_tree.py vendor` does not
  support this chart, because it writes tag and digest as one value.

### Replicator

Kafka and Valkey do not need it: a Job in each of their namespaces fetches its
[one certificate](kafka.md#how-the-certificate-gets-there).

It copies only from `cert-manager` and only to `edge`, and only an object with the annotation
`replicator.v1.mittwald.de/replicate-to`. **`replicationEnabled.secrets` is `false`:** the
replicator reads a kind in all namespaces and has no option for less. With Secrets on it could
read every Secret of the cluster, the sealing key included. Step 6 below decides that.

### Switch-on order

Each step is one pull request with its digests in `platform/versions.yaml`. Merge a step only
when the check of the step before has passed. Do test completely before prod. The files are
those of the environment, for example `values-test.yaml`.

| Step | Change | Check |
| --- | --- | --- |
| 1. Sealed Secrets | `namespaces`: `sealed-secrets`, `cert-manager`, in test also `kafka-test` and `valkey-test`, and, if it is off, `observability` with `enabled: true`. The tenancy creates those of the services. In a second pull request `enabled: true` in `sealed-secrets` | The Application is Healthy. If the pod restarts, the key is missing ([Cluster secrets](cluster-secrets.md)) |
| 2. Slack webhook | [Observability](observability.md#slack), in two pull requests: `alert-receiver`, then `observability`. It needs step 1 | A test alert arrives |
| 3. cert-manager | Done in test and prod: `enabled: true` in `cert-manager`. Its private CA starts with it ([Kafka](kafka.md#how-the-certificate-gets-there)) | Healthy |
| 4. Staging certificate | `issuers.cloudflareDns01` with `enabled: true`, `zones` and `tokenSecret.encryptedValue`; `originCertificate` with `issuer: letsencrypt-staging` and the three hosts as `dnsNames` | The Certificate `origin-tls` is Ready. This is the first proof of DNS-01 |
| 5. Expiry alert | `observability`: `targets` gets `{namespace: cert-manager, ports: [9402]}`; `platform/rbac/observability.yaml` gets the Role and RoleBinding that `local` has. Then `issuer: letsencrypt-prod` | No alert `CertificateNotReady` or `MetricsSourceMissing` |
| 6. Replicator | `namespaces`: `replicator`. Then `enabled: true` in `replicator`, and under `kubernetes-replicator.replicationEnabled` both `secrets: true` and `configMaps: false`, with a block of its own for this environment in `platform/rbac/replicator.yaml` that has `secrets` in place of `configmaps`. The blocks of the other environments stay as they are. **This one needs an explicit decision of the owner** | The Secret `origin-tls` exists in `edge` |
| 7. HTTPS listener | [Edge](edge.md#https-to-the-origin) | There |

A cluster that never leaves the tunnel needs steps 1 and 2 only.

Owner steps, which no pull request and no agent does:

1. Record the custody of the sealing key ([Cluster secrets](cluster-secrets.md)). A
   SealedSecret is worth nothing after a rebuild without that key.
2. Before step 4: in the Cloudflare dashboard, create an API token with the permissions Zone /
   DNS / Edit and Zone / Zone / Read, for the one zone of the environment. Give it no account
   permission. Use one token per cluster.
3. Take the certificate, which is public, out of the escrow file and compare its fingerprint
   with `sealingCertSha256` in `pulumi/clusters/Pulumi.rehearsal.yaml` (test) or
   `Pulumi.main.yaml` (prod):

   ```bash
   openssl pkcs12 -in sealing-test-<prefix>.p12 -nokeys -clcerts -out sealing-test.crt
   openssl x509 -in sealing-test.crt -outform DER | sha256sum
   ```

4. Seal the token. The command reads it from the terminal, so it is in no file and in no
   shell history. End the input with Ctrl-D twice, without Enter:

   ```bash
   kubeseal --raw --scope strict --namespace cert-manager \
     --name cloudflare-dns01-token --cert sealing-test.crt --from-file=/dev/stdin
   ```

   The output is not a secret. It is the value of `tokenSecret.encryptedValue`.
5. Merge step 6 only after a decision that the replicator may read every Secret.

After `ROTATE=sealing`, seal every value again with the new certificate.

### What the e2e proves

`scripts/platform_secrets_e2e.py` runs before the edge phase, on k3d and kind, with a key that
it makes for that cluster:

- without a key the controller stops and makes none; it may not create Secrets in `kube-system`;
- a SealedSecret unseals, and its copy in another namespace does not;
- a new controller unseals the SealedSecret that exists already, with the same single key;
- cert-manager issues the private CA with its narrow Roles, and the API server refused it nothing.

The edge phase then takes steps 6 and 7 with a certificate of the private CA. **Not proven:**
DNS-01, Let's Encrypt and the real sealing key. They need the token and the owner.

## API server access of the add-ons

An add-on that calls the Kubernetes API includes `platform.apiServerEgress` from
`templates/_apiserver.tpl` in its NetworkPolicy. It allows kube-dns and TCP 6443 on
`apiServer.cidrs`, which each `values-<env>.yaml` sets to the WireGuard address of
every k3s server of that environment (`wireguardIp` in
`pulumi/clusters/Pulumi.<stack>.yaml`, which first boot writes as
`advertise-address`). The public node addresses in `platform/tenancy/values.yaml`
are not API server endpoints. The render fails when the list is empty or holds a
range wider than `/12`. `cluster-view` leaves out the DNS rule: its tool finds the API
server by address, and a name lookup would be a way out.

The rule names the endpoints and not the Service address. k3s runs kube-proxy in
iptables mode, which translates the Service address in the `nat` table before the
`FORWARD` and `INPUT` chains of the `filter` table, where the embedded kube-router
(v2.11.1-k3s2) checks the policy.

Unit tests fail when the lists differ from the stack files, when the number of
servers differs from `cluster.nodeCidrs`, when a copy of `_apiserver.tpl` differs
or when another template opens port 6443.

## Argo Rollouts

`platform/addons/argo-rollouts` runs the Argo Rollouts controller with the
Gateway API traffic-router plugin. It is on in every environment. The controller starts the plugin when a Rollout first names it, so the
add-on is Healthy before the Gateway API CRDs exist.

- Plugin: an init container copies the binary from the pinned upstream plugin
  image and checks its sha256; on a mismatch the pod does not start. Nothing is
  downloaded when the controller starts. The controller itself does not check the
  sha256 of a `file://` plugin.
- The pinned sha256 is of the linux/amd64 binary in the image. It differs from
  the release asset of the same version, which is built with other linker flags.
- Rights: the chart's ClusterRole is off, because it reads every Secret and writes
  workloads in every namespace. The controller runs with `--namespaced` and has one
  Role in the namespace of the website (`website-test` in `local` and `test`,
  `website` in `prod`) and one in its own namespace. See the table below.
- The project may write no ClusterRole and no ClusterRoleBinding. PT015 pins the
  Roles and RoleBindings in `platform/rbac/argo-rollouts.yaml`, so any other RBAC
  object or rule fails CI in every environment, also while the add-on is off.
- The NetworkPolicy accepts only vmagent of the add-on `observability`, on the metrics
  port 8090, for the alert about a canary that waits. It allows only DNS, the API server
  (see below) and the metrics store of the add-on `observability` (TCP 8428), which the
  AnalysisTemplates of the chart `vilna-service` query.
- The CRDs carry `Prune=false,Delete=false`, so turning the add-on off never
  deletes a Rollout.

The Role in the website namespace follows the API calls of v1.10.2 and plugin v0.18.0
for a canary with HTTPRoute weights and AnalysisRuns:

| Rights | Reason |
| --- | --- |
| Rollouts and their status, AnalysisRuns, ReplicaSets: read and write | the canary itself |
| Services: read and `patch` | the stable and canary selectors |
| HTTPRoutes: `get`, `update` | weights; a route found by label also needs `list` |
| AnalysisTemplates: read; events: `create`, `patch` | analysis and progress events |
| Jobs: `get`, `list`, `watch`, `create`, `delete` | the synthetic load of the chart `vilna-service` (S9.9) |
| Pods, Ingresses, Experiments: `list`, `watch` | the controller starts only after these caches are filled |

The rights on Jobs exist only for the synthetic load. Kubernetes then creates the pod of
the Job, under the quota, the Pod Security level and the NetworkPolicies of the
namespace. The controller still cannot change a Job, create a CronJob or a Pod, or do
anything with Jobs in another namespace. RBAC cannot look into a Job, so the admission
policy `vilna-tenancy-load-jobs` admits only the load Job, and `vilna-tenancy-smoke-jobs`
only the smoke Job of the [shadow canary](shadow-canary.md)
([Jobs of Argo Rollouts](admission-policies.md#jobs-of-argo-rollouts)); until
`images.mode` is `Deny` in an environment, it only warns there. Whoever can write an
AnalysisTemplate in the website namespace can start a pod there; the same people can
already do that with a Rollout. The alternative, a load Deployment of the platform that
runs while it is switched on, needs no right, but somebody has to switch it on and off for
each release, or it runs all the time.

In its own namespace it uses the lock Lease and reads its two ConfigMaps by name. It
may list one Secret by name, `argo-rollouts-notification-secret`, which does not
exist: the controller waits for that cache too.

Features that need wider rights, each in its own review:

| Feature | Would need |
| --- | --- |
| A second service | v1.10.2 watches one namespace or all of them. The CRM and each backend service have their own controller, an add-on `argo-rollouts-<service>`: the same chart and Roles in other namespaces, without the CRDs, on for the CRM, user-service and the gateway, and off for the others until the [backend launch](backend-launch.md). Bump all together; a unit test compares them |
| Experiments | `create`, `patch`, `delete` on Experiments; `create`, `delete` on Services |
| Analysis arguments from a Secret, or a metrics provider with a token | `get` on that one Secret |
| `spec.restartAt` | `create` on `pods/eviction`. Only the controller of the gateway has it ([why](backend-launch.md#api-gateway)) |
| `canaryMetadata` or `stableMetadata` | `get`, `update` on Pods |
| `workloadRef` | `get`, `list`, `watch`, `update` on Deployments |
| ClusterAnalysisTemplates | a cluster-wide controller |
| Notifications | the Secret above and egress to the service |

`scripts/platform_rollouts_smoke.py` runs in the k3d and kind e2e with exactly these
Roles. SubjectAccessReviews confirm that the controller cannot read Secrets, create
Pods or CronJobs, or write in another namespace. The plugin then shifts an HTTPRoute to
75/25 and back to 100/0 for a promoted canary, and back to 100/0 for one that an
AnalysisRun aborts. The [canary run](#canary-run) covers real traffic through the Gateway
and queries that succeed. Not covered: header routes and the features in the table above.

### Verification through GitHub

Both Rollouts add-ons can load a second plugin, `vilnacrm/github-verify`. It starts the browser
tests of a service in GitHub and waits for the result. A CronJob then aborts a pause without a
decision after 60 minutes (S37.4). Both are off with `verify.enabled: false`. The
[README](../components/github-verify/README.md#switch-on) has the steps to turn them on. They
give the controller a way to every public address on port 443 and one Secret, so they need their
own review.

### Turn it off

1. Set `enabled: false` in `platform/addons/argo-rollouts/values-<env>.yaml`
   (reviewed PR). This alone does not stop the controller: the chart then renders no
   objects, and Argo CD's automated prune refuses to empty an Application's whole
   live set (`allowEmpty` is not set).
2. Start a manual sync with prune. Argo CD runs in core mode, with no UI or API
   server, so patch the Application, and name the context of the cluster:

   ```bash
   kubectl --context <cluster-context> -n argocd patch application argo-rollouts \
     --type merge \
     -p '{"operation":{"initiatedBy":{"username":"owner"},"sync":{"prune":true,"syncOptions":["ServerSideApply=true"]}}}'
   ```

   Confirm that `kubectl --context <cluster-context> -n argo-rollouts get pods`
   shows none. The CRDs stay, and so do the
   Rollouts and their ReplicaSets, but nothing reconciles them any more. The
   Application stays OutOfSync because of the kept CRDs.
3. Leave the entry in `platform/addons/namespaces` on, or accept that the
   `namespaces` Application stays OutOfSync: the Namespace has `Prune=false`, so no
   sync removes it. Delete it by hand when it is empty, with an
   [approval](admission-policies.md#deleting-what-holds-data).

### If the first sync fails

The sync needs two namespaces that other Applications create: `argo-rollouts`
(`namespaces`) and the website namespace (`tenancy-website`). Argo CD retries a failed
automated sync five times, after 5, 10, 20, 40 and 80 seconds. If a namespace is still
missing then, it does not try the same commit again, and the add-on stays out until
the next commit on `main` or a manual sync: the command of "Turn it off", step 2,
without `"prune":true,`. A higher limit
would have to be set in the shared ApplicationSet template and would change every
add-on, so it is not set. Both website namespaces exist in both live clusters.

### Bump it

To bump it, replace `charts/*.tgz` (compare its sha256 with the asset of the
argo-helm GitHub release), then set the `Chart.yaml` versions and annotation, the
two image references in `values.yaml`, `PLUGIN_SHA256` when the plugin changes,
and the pins. `platform_tree.py vendor` does not support this chart, because it
splits the image into registry and repository. Read the new controller source for
API calls that the Roles do not allow; the smoke of the e2e covers only a canary.

What is verified, and when:

| Check | When |
| --- | --- |
| Chart archive against `vilnacrm.io/upstream-sha256` (PT004) | every pull request |
| Rendered images equal the pinned digests (PV020) | every pull request, for `test` and `prod` |
| Image digests against the registry content | every image pull, by the node |
| Plugin binary against `PLUGIN_SHA256` | every pod start, by the init container |
| Upstream signatures of the image digests | by hand at each bump, with the commands below; last done on 2026-12-22 |

Follow-up: a CI job that runs the `cosign verify` commands when a pin changes. Until
then the reviewer of a bump runs them:

```bash
cosign verify ghcr.io/argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi@<digest> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi/.github/workflows/docker-publish.yaml@refs/tags/<tag>
cosign verify quay.io/argoproj/argo-rollouts@<digest> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/argoproj/argo-rollouts/.github/workflows/.*@refs/tags/<tag>$'
```

## Bumping Argo CD

Renovate edits only `platform/versions.yaml`: the chart version and the image
tags and digests. That pin-only change fails `check` with PT003, PT004 and
PT009, and fails `platform_versions.py check` with PV020 (the render still uses
the old images). Once the chart tree changes, `platform_versions.py check`
also fails with PV008 until the pin digest is updated. To finish the bump:

```bash
uv run python scripts/platform_tree.py vendor --addon argocd
```

`vendor` downloads `argo-cd-<version>.tgz` from the dependency repository in
`Chart.yaml` over HTTPS only. A redirect that leaves https is refused. It
verifies the archive against that repository's `index.yaml` digest. That digest
comes from the same host, so the bumper must also compare it with an
independent source, the `argo-cd-<version>.tgz` asset of the matching argo-helm
GitHub release, before merging. It then replaces `charts/*.tgz`, rewrites the `Chart.yaml`
version, dependency version and `vilnacrm.io/upstream-sha256`, and rewrites the
image tags in `values.yaml` to the pinned `tag@digest`. It exits 3 and
changes nothing when a pinned image has no `tag:` line in `values.yaml`.
Finally it prints the new tree digest. Then:

1. Set `addons.argocd.chart.digest` in `platform/versions.yaml` to the printed
   digest.
2. Review new upstream values; keep core mode and the replica counts.
3. Run `make test-platform-tree`, `make test-platform-versions` and the e2e,
   and review the rendered diff comment on the pull request.

`vendor` needs no cluster and no credentials.

## Local chart without an upstream (cloudflared)

An add-on whose pin sets `chart.upstream: false` (allowed only with `source: local`)
is a plain local chart, not an umbrella over a vendored one. PT003 then requires
the `Chart.yaml` name and version to equal the pin and forbids `dependencies` and
the argocd add-on from using it; PT004 forbids the `vilnacrm.io/upstream-sha256`
annotation and a `charts/` directory; PT009 and PT012 apply as described above.
`platform/addons/cloudflared` is the first such add-on (issue 751). It is enabled
in test and prod, where first boot created the tunnel token Secret; `local` sets
`enabled: false` and renders nothing. Its project
`addon-cloudflared` allows only Deployment, Service, PodDisruptionBudget and NetworkPolicy
in the `cloudflared` namespace, which first boot creates. Its helm-unittest suite
(`platform/addons/cloudflared/tests`) runs in `make test-platform-tenancy` with
the pinned helm and helm-unittest. The NetworkPolicy allows kube-dns, tunnel
egress and TCP 8000 to the Traefik pods of namespace `edge`. With
`statusPage.enabled` it also allows TCP 8080 to the pods of `status-page`, and with
`uptimePage.enabled` or `clusterView.enabled` to those of `uptime-page` or `cluster-view`. It admits only vmagent, to the
metrics Service on TCP 2000. Kubelet
probes rely on k3s kube-router accepting node-local sources.

`platform/addons/holding-page` is the second plain local chart (issue 772,
S39.12): a static holding page for the apex, `www` and `app` hosts, on and parked,
without a host, in test and in prod. Its project `addon-holding-page` allows ConfigMap, Service,
Deployment, PodDisruptionBudget, NetworkPolicy, RoleBinding and Gateway API
`HTTPRoute` in the `holding-page` namespace; see [holding page](holding-page.md).

`platform/addons/status-page` is the third (issue 384): a read-only text report about the
test cluster behind Cloudflare Access, on only in test and refused in prod (PT017). Its project may write only a Role and RoleBinding outside its own namespace, and
PT015 pins them; see [status page](status-page.md).

`platform/addons/release-report` names the running image of a service without a public page
for `promote.yml`, off everywhere. Its project may write only the pinned Role and RoleBinding
outside its own namespace; see [release report](release-report.md).

`platform/addons/flags` is the fourth (issue 331): the relay for feature flags, off
everywhere. Its project `addon-flags` allows ConfigMap, Service, Deployment,
NetworkPolicy, ServiceMonitor and PrometheusRule in the `flags` namespace, and no route
or RBAC; see [feature flags](feature-flags.md).

`platform/addons/uptime-page` is the fifth (issue 475): the public uptime page, on only in
test and refused in prod (PT017). Its project allows ConfigMap, Service, Deployment,
NetworkPolicy and PersistentVolumeClaim in its own namespace, and no RBAC; see
[uptime page](uptime-page.md).

`platform/addons/cluster-view` is the sixth (issue 375): the read-only cluster view for the admins and their agents behind Cloudflare
Access, on in test and in prod. Its project allows Deployment, Service, ServiceAccount and NetworkPolicy in its own
namespace, and one ClusterRole with its binding, which PT015 pins; see [looking into the clusters](kube-access.md).

Three more belong to recovery (issue 356). `platform/addons/backup-copy` copies the database backups into a locked bucket, on in prod;
it writes only in its own namespace ([backup copy](backup-copy.md)). `platform/addons/restore-drill`, on in test and off in prod, works in the namespace `databases`, and
`platform/addons/cluster-dns`, on in prod, in `kube-system`. Both may write only the objects that `ADDON_FOREIGN_OBJECTS` names
([restore drill](runbooks/postgres-restore-drill.md), [second CoreDNS pod](cluster-dns.md)).

## Edge add-on

`platform/addons/edge` (S3.1, S4.10) is an umbrella chart over the vendored
Traefik chart, switched by `enabled`: on in test and in prod. Its contract,
enable order and hostPort policy are in [edge](edge.md).

- `scripts/platform_edge.py check --helm PATH` renders test and prod with
  `enabled: true`, whatever the committed values say. It runs in
  `make test-platform-tenancy` after the chart's helm-unittest suites.
- `scripts/platform_edge.py e2e` is the last phase of the e2e above. It turns on the
  namespaces, then the edge and the holding page, with two commits to the served
  repository, and waits until Argo CD has them Synced and Healthy. Then it requests
  all three hosts and expects the text of the holding page, sends forged address
  headers, checks that only the connector pod gets in (k3d only) and tries the pods
  of the hostPort policy as server dry-runs. Before that it turns on the
  [HTTPS listeners](edge.md#https-to-the-origin) and tries them. For the dry-runs it stops the Argo CD
  controller and lifts the profile `restricted` in `edge`.

| Rule | Fails when |
| --- | --- |
| ED001 | The Traefik image is not the pinned one. |
| ED002, ED004, ED008 with HTTPS | The HTTPS listeners break the rules below for their own port, or lack the TLS 1.2 floor, the two ALPN protocols or the certificate `origin-tls` of the namespace `edge`. Without the switch there is no port, listener or rule for HTTPS. |
| ED002 | The Service is not a ClusterIP with only port 80, does not select the pods, or a pod uses a hostPort, the node network or another web port. Or the web entry point keeps request headers whose name has other characters than letters, digits and `-`, which a backend can take for a trusted header (`aliasHeadersStrategy: delete`; the edge chart demands the same of the load entry point). Or the metrics lack the route or Service labels or their own ClusterIP Service. |
| ED003 | Prod has fewer than two replicas, no required hostname anti-affinity that selects its own pods, or no PodDisruptionBudget that selects them and allows one eviction. |
| ED004 | The NetworkPolicy does not select the pods or admits anything but the connector pods on the web port and vmagent on 9100, or egress is more than kube-dns, single API servers on 6443 and port 8080 of the route namespaces. |
| ED005 | A cluster-wide role can read Secrets, or a role can do more than read and update status. |
| ED006 | A Gateway API CRD is missing its sync wave or its prune and delete protection. |
| ED007 | The AppProject allows a kind that the prod render does not contain, or lacks one. |
| ED008 | The listeners are not exactly `apex`, `www`, `app` and, for the API gateway, `api` of the Gateway `edge` and, with the load, `load` of the Gateway `edge-load`, or one has another host, port or protocol, or admits a namespace that may not own its host. |
| ED009 | A project that reaches `holding-page`, `website` or `website-test` has no list of allowed kinds, or the list has a wildcard, Secret, SealedSecret or Certificate. Or the holding-page chart renders one of these three. Traefik can read Secrets there (ADR-52). |
| ED010 | With the load on, Traefik has no entry point 8001, or its Service `traefik-load` is not a ClusterIP with only that port. With the load off, one of them exists. Or Traefik does not serve exactly the Gateways `edge` and `edge-load`. |
| ED011 | The guard of the shadow canary is on and Traefik does not read Middlewares, or the reverse. Or the guard runs another image than Traefik, can be reached by something else than Traefik, may reach anything, or has a token without a date in the add-on `observability`. Or Sealed Secrets is off or does not watch `edge` while the guard is on. Or the project `addon-edge` allows SealedSecret while the guard is off, or does not while it is on. |
| ED012 | The listener `api` is on and the entry point of the load keeps `CF-Connecting-IP`, `web` or `websecure` drops it, the Middleware `drop-client-address` differs, or an entry point keeps aliases of the header ([Client address](edge.md#client-address)). |
| ED013 | The [firewall](edge-waf.md) is on and one of its parts is missing, an entry point does not ask it, its entry point is not on 127.0.0.1, something else than Traefik may reach it, or it may reach anything. |
