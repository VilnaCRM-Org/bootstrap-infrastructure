# Architecture: S4.2 platform tree, app-of-apps and Argo CD core mode (#420)

## Tree

```text
platform/
├── versions.yaml                      # + addons.argocd, + tools.kubectl/k3d/kind
├── addons/
│   └── argocd/
│       ├── Chart.yaml                 # umbrella: dependency argo-cd 10.20.2; annotation vilnacrm.io/upstream-sha256
│       ├── charts/argo-cd-10.20.2.tgz # vendored upstream chart, sha256 = argo-helm index digest
│       ├── values.yaml                # core mode (§3.3), digest-pinned images
│       ├── values-local.yaml          # {} or local-only tweaks (none needed now)
│       ├── values-test.yaml           # 1 replica per component (explicit)
│       └── values-prod.yaml           # 1 replica per component (explicit)
├── projects/
│   ├── kustomization.yaml
│   ├── platform-root.yaml             # AppProject for the root Application
│   └── addon-argocd.yaml              # AppProject addon-<dir>, one per add-on dir
├── applicationsets/
│   ├── kustomization.yaml
│   └── addons.yaml                    # git directories generator over platform/addons/*
└── root/
    ├── local.yaml, test.yaml, prod.yaml   # root Applications (bootstrap applies one)
    └── local/, test/, prod/kustomization.yaml  # overlays: ../../projects + ../../applicationsets + env patch
```

Canonical repo URL everywhere: `https://github.com/VilnaCRM-Org/bootstrap-infrastructure.git`, revision `main` (S4.6 moves prod to `deploy/prod`).

## Ownership after first boot

```mermaid
flowchart LR
  B[bootstrap: helm template + kubectl apply --server-side] --> A[Argo CD core in argocd]
  B --> P[AppProjects]
  B --> R[Application root]
  R -->|kustomize platform/root/env| P
  R --> S[ApplicationSet addons]
  S -->|platform/addons/*| X[Application argocd]
  X -->|ServerSideApply| A
```

Bootstrap applies the same render (same chart, same values) that Application `argocd` later syncs, so the hand-over is a no-op diff. From then on git is the only writer; `selfHeal` reverts drift.

## Argo CD values (§3.3 row 1)

Under the umbrella key `argo-cd:`:

- `global.image.repository: quay.io/argoproj/argocd`, `global.image.tag: v3.6.3@sha256:<pinned>`; `redis.image.repository: ecr-public.aws.com/docker/library/redis`, `redis.image.tag: 8.6.4-alpine@sha256:<pinned>`. The rendered refs then equal `name:tag@digest` from the pins (PV020).
- `server.enabled: false`, `dex.enabled: false`, `notifications.enabled: true`, `commitServer.enabled: false`, `redis.enabled: true`, `redis-ha.enabled: false`.
- `controller.replicas: 1`, `repoServer.replicas: 1`, `applicationSet.replicas: 1`, `notifications` single Deployment, Redis single Deployment.
- `configs.params."application.namespaces"` unset (Applications only in `argocd`).
- `crds.install: true`, `crds.keep: true` and `crds.annotations: {argocd.argoproj.io/sync-options: Delete=false}` (deleting the Application must never delete the CRDs and with them every Application; the annotation does not rely on Argo CD honouring `helm.sh/resource-policy: keep`).

## AppProjects

| Project | sourceRepos | destinations | clusterResourceWhitelist | namespaceResourceWhitelist |
| --- | --- | --- | --- | --- |
| `platform-root` | canonical repo | `in-cluster` / `argocd` | none | `argoproj.io/AppProject`, `argoproj.io/ApplicationSet` |
| `addon-argocd` (one `addon-<dir>` per add-on) | canonical repo | `in-cluster` / `argocd` (each add-on story appends its namespace) | `apiextensions.k8s.io/CustomResourceDefinition`, `rbac.authorization.k8s.io/ClusterRole`, `rbac.authorization.k8s.io/ClusterRoleBinding`; no `Namespace` | all kinds except `namespaceResourceBlacklist`: `argoproj.io/AppProject`, `argoproj.io/Application`, `argoproj.io/ApplicationSet` (an add-on cannot create projects or Applications, so it cannot widen its own privileges) |

Destination server is `https://kubernetes.default.svc`. The root Application lives in `platform-root`, so a change under `platform/projects` cannot widen its own project beyond what review approves, and the root cannot deploy workloads.

## ApplicationSet `addons`

- Generator: git directories, `repoURL` canonical, `revision: main`, `directories: [{path: platform/addons/*}]`.
- Template (Go template, `missingkey=error`): name `{{ .path.basename }}`, project `addon-<dir>`, source path `{{ .path.path }}`, `helm.releaseName: {{ .path.basename }}`, `helm.valueFiles: [values.yaml, values-ENV.yaml]`, destination namespace `{{ .path.basename }}`, `syncPolicy.automated {prune: true, selfHeal: true}`, `syncOptions [ServerSideApply=true]`. No `CreateNamespace`: `argocd` is created by bootstrap. Constraint for S4.3: the destination namespace equals the dir name here and in the S4.1 render (`--namespace <key>`), which does not fit metrics-server (`kube-system`) or the shared `observability` namespace; S4.3 must add a per-add-on namespace (for example a git files generator over an `addon.yaml`) and decide namespace creation.
- `syncPolicy.preserveResourcesOnDeletion: true`.
- Each overlay `platform/root/<env>/kustomization.yaml` patches `values-ENV.yaml` to `values-<env>.yaml` (JSON 6902 replace on the valueFiles item), and `revision`/`targetRevision` stays `main`.

## `scripts/platform_tree.py`

Python 3, stdlib plus PyYAML imported lazily inside `check`, `vendor` and `e2e` only; `bootstrap` imports no third-party module, so the S1.8 first-boot script can run it with the system `python3 -I` from a checkout of a pinned revision, given `--helm` and `--kubectl` paths (S1.8 installs them from the pins).

| Subcommand | Behaviour |
| --- | --- |
| `check [--root .]` | Offline rules PT001-PT012 (below). Exit 0 / 1 findings / 2 usage. |
| `bootstrap --env {local,test,prod} --helm H --kubectl K --kubeconfig F [--root DIR] [--timeout S]` (`--kubeconfig` is required and must be a file; the target API server is printed first) | All paths are resolved under `--root` (default: the repository containing the script). `kubectl version -o json` (server `gitVersion`) and `kubectl api-versions` → `helm template argocd <root>/platform/addons/argocd -n argocd -f values.yaml -f values-<env>.yaml --kube-version <gitVersion> --api-versions <v>…` (the render Argo CD makes) → server-side `--dry-run=server` of `-k platform/projects` and `-f platform/root/<env>.yaml` once the Argo CD CRDs exist (a conflict aborts before any change; skipped on a fresh cluster) → `kubectl create ns argocd` (idempotent apply) → `kubectl apply --server-side --force-conflicts --field-manager argocd-bootstrap` → `kubectl -n argocd rollout status` for every Deployment and StatefulSet → `kubectl apply --server-side -k platform/projects` → `kubectl apply --server-side -f platform/root/<env>.yaml`. CRD and rollout waits are retried every 2 s under one bootstrap-wide deadline of `--timeout`; each attempt's kubectl `--timeout` is the remaining budget (at least 1 s). |
| `vendor --addon KEY` | Bump helper (FR-12): download the pinned chart `.tgz` from the pinned repository, verify its sha256 against that repository's `index.yaml` entry (HTTPS), replace `charts/*.tgz`, rewrite the `Chart.yaml` dependency version and `vilnacrm.io/upstream-sha256`, rewrite image tags in `values.yaml` from the pins, print the new tree digest. No cluster, no secrets. |
| `e2e --cluster {k3d,kind} [--keep]` | Installs pinned tools (`platform_versions.py install-tools --only helm,kubectl,<cluster>`) → snapshot `platform/` into a temp bare-servable repo, replacing the canonical URL with `git://<gateway>:<port>/platform.git` → `git daemon --listen=<gateway>` on a free port of that address (checked alive and via `git ls-remote` against the snapshot SHA) → create cluster (`k3d cluster create --image <pin> --k3s-arg --disable=traefik@server:0` or `kind create cluster --image <pin>`) → record the source checkout (`git rev-parse HEAD`, clean or dirty) → `bootstrap --env local --root <snapshot>` twice (before run 2 the `metadata.generation` and spec sha256 of the Argo CD workloads, AppProjects and `root` are recorded and must be unchanged after it; every Application must show `status.reconciledAt` newer than the latest one read after run 2 exits) → wait for Applications `root` and one per add-on dir to be Synced and Healthy (bounded, status printed on timeout) → assert `spec.source.repoURL` of `root` and `argocd` equals the snapshot `git://` URL and `status.sync.revision` equals the snapshot HEAD SHA (otherwise the run would silently test GitHub `main`) → live §3.3 check (Deployments/StatefulSet names and `spec.replicas`, no `argocd-server`, no `argocd-dex-server`, controller images equal pins) → assert no add-on Application's `status.resources` contains an `argoproj.io` object → four negative checks from `tests/fixtures/platform/argocd/`: (a) `escape.yaml`: AppProject `fixture-tenant` allowing only namespace `fixture-tenant`, Application targeting `kube-system`; (b) `escape-platform.yaml`: Application in the real project `addon-argocd` targeting `kube-system`; (c) `escape-root.yaml`: Application in the real project `platform-root` whose source is a ConfigMap in `argocd`; (d) `escape-appproject.yaml`: Application in the real project `addon-argocd` whose source is an AppProject in `argocd` (all four fixture Applications set `syncPolicy.automated`, because core mode has no API server to trigger a sync) → assert each is rejected with the real Argo CD message for its case ("do not match any of the allowed destinations in project '<p>'" for (a)/(b); "resource :ConfigMap is not permitted in project <p>" for (c); "resource argoproj.io:AppProject is not permitted in project <p>" for (d); the project name may be quoted) and that ConfigMap `fixture-escape` and AppProject `fixture-injected` exist nowhere → teardown in `finally`. The fixture sources live in the snapshot under `fixtures/` (copied from `tests/fixtures/platform/argocd/src/`). |

Host address seen by pods: the IPv4 gateway of the cluster's Docker network (`k3d-<cluster>` on k3d, `kind` on kind); the git daemon listens on that address only.

Offline rules (PT008 also requires the `addon-<dir>` blacklist; PT009 also requires `crds.keep` and the `Delete=false` CRD annotation): PT001 add-on dir without pin or pin path mismatch; PT002 pin without add-on dir; PT003 umbrella dependency name/version differs from the pin; PT004 vendored `.tgz` missing, extra, or sha256 differs from the annotation; PT005 missing `values.yaml` or `values-{local,test,prod}.yaml`; PT006 missing root Application or overlay for an env, a root Application whose keys or values differ from the pinned shape (no inline `kustomize`, `directory`, `sources`), or overlay env patch differs; PT007 a manifest names a repo URL other than the canonical one or a revision other than `main`; PT008 project names, glob characters (`* ? [ ] { } !`) or `Namespace` in a project, exact per-project destinations, per-add-on cluster-kind allowlist, `argoproj.io` blacklist, root project limits; PT009 Argo CD values break §3.3 (also `networkPolicy.create`, `admin.enabled: "false"`); PT010 YAML parse or schema error; PT011 the ApplicationSet `addons` differs from its fixed shape (exact key sets and values of the template metadata, spec, source, `helm` with `releaseName` and the two `valueFiles`, destination and `syncPolicy`, plus generator, `preserveResourcesOnDeletion`); PT012 kustomize or file structure: only `apiVersion`, `kind`, `resources` (overlays also the one expected patch), `resources` equal to the local files, and no `argoproj.io` object outside `projects/`, `applicationsets/` and `root/`.

## S4.1 validator changes

- `TOOL_NAMES = ("helm", "kubeconform", "kubectl", "k3d", "kind")`; `_TOOL_URLS` gains plain-binary entries (member `None` = the download is the binary); URL templates take `{os}` and `{arch}` split from the `linux-amd64` key (kubectl needs `linux/amd64`).
- `install-tools --only <list>` installs a subset (default `helm,kubeconform`), so `make test-platform-versions` downloads nothing new.
- `node_image` (`name`, `tag`, `digest`, `released`, `adopted`) required for `k3d` and `kind`; PV006/PV007 date and 14-day rules apply to it; tag exact and non-floating (PV004 style message under PV030), digest PV005 style under PV030, and the Kubernetes minor of the tag equals the minor of `tools.kubeconform.kubernetes_version`.
- Fixtures: new `PV030-*` cases; the existing `fail/PV030-schema-location-suffix.yaml` and `pass/real-cert-manager-style-v-prefix.yaml` gain the three new tool pins so they keep exactly one finding or pass; tests updated; coverage stays 100%.

## CI

`.github/workflows/platform-ci.yml`: `static` job runs `make start` + `make test-platform-tree`; `cluster` job, matrix `[k3d, kind]`, `fail-fast: false`, `timeout-minutes: 25`, installs the uv release pinned in the Dockerfile (`UV_VERSION`, `UV_SHA256_AMD64`) with `curl` and a sha256 check, then runs `make test-platform-cluster CLUSTER=${{ matrix.cluster }}` directly on the runner (Docker is present on `ubuntu-latest`) using `uv run`. A concurrency group cancels superseded runs, as in `platform-versions.yml`. On failure it uploads `.artifacts/platform-tree/` (Application YAML, events, pod logs of `argocd`; no Secrets: Secret kinds are never dumped).

## Risks

| Risk | Mitigation |
| --- | --- |
| Self-managed Argo CD deletes itself on a bad change | `crds.keep`, `preserveResourcesOnDeletion`, project limits; prune only of owned resources |
| Bootstrap and Application disagree (different render) | Same chart, same value files, same release name `argocd`; e2e proves Synced right after bootstrap |
| 2 MB CRDs exceed client-side apply limits | Server-side apply everywhere |
| Vendored `.tgz` drift or tampering | PT004 sha256 vs annotation; PV008 tree digest |
| Renovate bumps only `versions.yaml` | `vendor` helper + documented bump steps; T12 |
| An add-on writes Argo CD objects | `argoproj.io` blacklist in every `addon-*` project; PT008, PT012; e2e ownership check |
| Spike used k3s 1.35 and k3d only | first implementation smoke: pinned 1.34 node images on k3d and kind, kind gateway reachability, `make test-platform-versions` with the 2 MB render under kubeconform `-strict` |
| Runner time | bounded waits; no image pre-pull beyond pinned digests |

## Amendment 2026-12-18 (security review)

An automated security review flagged a shared `platform` project that grants `ClusterRole`/`ClusterRoleBinding` to every add-on. The design now uses **one AppProject per add-on**, `addon-<dir>` (the ApplicationSet template sets `project: addon-{{ .path.basename }}`): each allows only its own namespace and the cluster-scoped kinds that add-on needs, and an add-on dir without a project is rejected at sync. Cluster-scoped kinds follow an explicit per-add-on allowlist constant (`ADDON_CLUSTER_KINDS` in `platform_tree.py`) that PT008 enforces; each add-on story appends its own entry in a reviewed PR (S4.3 add-ons will need `ClusterRole`/`ClusterRoleBinding`). `Namespace` and wildcards are never allowed, only `platform-root` and `addon-<dir>` project names exist, and `platform-root` destinations are exactly in-cluster/`argocd`. Today only `argocd` has an entry. `addon-argocd` is effectively cluster-admin because Argo CD manages itself; the control is CODEOWNERS review (`/platform/` is owned by @Kravalg and is in `GOVERNANCE_PATH_GLOBS`), and PT008 rejects any widening of the projects, but changes still need that review. Other add-ons cannot write into `argocd` (their destinations exclude it), so `argocd-cm`, `argocd-rbac-cm` and repository Secrets are out of their reach. Admission control (policy-controller and ValidatingAdmissionPolicy rejecting `cluster-admin` bindings and wildcard ClusterRoles from non-Argo CD sources) is a **required follow-up** in the policies story (§3.10), not S4.2. PT001 also requires a project `addon-<dir>` for every add-on dir; PT008 requires the `argoproj.io` blacklist in every `addon-*` project. PT011 pins the ApplicationSet `addons` (one git directories generator over `platform/addons/*`, template project `addon-{{ .path.basename }}`, `preserveResourcesOnDeletion: true`). The e2e adds a fourth negative case: an Application in `addon-argocd` whose source holds an AppProject must be rejected as not permitted.
