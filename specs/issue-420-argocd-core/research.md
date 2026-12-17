# Research: S4.2 platform tree, app-of-apps and Argo CD core mode (#420)

Date: 2026-12-18. Base: `origin/main` at 84a326c (S4.1, PR #781, merged 2026-12-17).

## Sources read

- `specs/issue-307-k8s-native-platform/epics.md` S4.2 (story and ACs), S4.3, S4.6, S10.1.
- `specs/issue-307-k8s-native-platform/migration-strategy.md` §3.3 (add-on table, version-pin policy), §4.1 (layout), §4.3 (discovery).
- `specs/issue-307-k8s-native-platform/prd.md` FR-7 (first boot) and FR-27 (add-ons from `platform/addons/*`).
- `scripts/platform_versions.py` and `docs/platform-versions.md` (S4.1 pin validator).
- `scripts/deployment_scopes.py` (path classification).

## Facts that shape the design

1. §3.3 row for Argo CD: core mode with ApplicationSet and Notifications, namespace `argocd`, no UI, no Dex, no API server, 1 replica per component in test and prod.
2. §4.1 layout: `platform/root/{test,prod}.yaml`, `platform/projects/`, `platform/applicationsets/addons.yaml` (one Application per `platform/addons/*` dir), `platform/addons/<addon>/` with `Chart.yaml` (umbrella pin) and `values.yaml` plus `values-{local,test,prod}.yaml`.
3. FR-7: the first-boot script on the first server applies Argo CD core, the AppProjects and the root Application after k3s is Ready, with no kube API access from outside. The cloud-init and first-boot script belong to S1.8 (#389) in `pulumi/clusters` (PR #782 is in flight and has no k3s code yet).
4. S4.1 validator (`platform_versions.py`): the only renderable chart source is `local`; `chart.digest` of a local chart is a tree digest (PV008); rendered images must be `name:tag@digest` and listed in the pins (PV020); every chart and image needs a Renovate annotation (PV012) and one `platform addon <key>` packageRule (PV013); chart releases must be at least 14 days old at adoption (PV007); renders run with `--namespace <addon key>` and `values.yaml` + `values-{test,prod}.yaml`. The `tools` block accepts only `helm` and `kubeconform`.
5. `scripts/deployment_scopes.py` already treats `platform/`, `charts/`, `scripts/platform_*.py`, `.github/workflows/platform-*.yml` and `.github/renovate.json` as Kubernetes platform inputs that select no AWS stack.

## Upstream versions (checked 2026-12-18)

- argo-helm `argo-cd` chart index: the release pinned is **10.20.2** (created 2026-11-30, appVersion v3.6.3, tgz sha256 `67c1729c61908040c1b17807e21c239e587b5b274b610eb46c89ec0475f512ce`). 10.20.3 (released 2026-12-02) was already more than 14 days old on the adoption date 2026-12-17 and on 2026-12-18; 10.20.2 was selected during planning and 10.20.3 is a candidate for a later Renovate bump.
- Images rendered by the chart in core mode: `quay.io/argoproj/argocd:v3.6.3` (index digest `sha256:f2e45010dbd6aeff01b845d212b436b2d8e7f44d90d437274906c2ab21e59e0d`) and `ecr-public.aws.com/docker/library/redis:8.6.4-alpine` (index digest `sha256:2cc044fc5a07c9b701f8f1255a309ae9ad7856e694ac03513bf3648c01e40763`).
- The chart has `server.enabled` (false gives Argo CD Core), `dex.enabled`, `notifications.enabled`, `applicationSet.replicas`. The core render is about 2 MB because of the CRDs, so client-side apply fails on annotation size: server-side apply is required, both at bootstrap and in the self-managing Application (`ServerSideApply=true`).
- A Helm install does not create the `default` AppProject (the API server normally does). Every Application must name a project from `platform/projects`.

## Feasibility spike (local k3d, 2026-12-18, deleted afterwards)

k3d v5.9.0, k3s v1.35.5 default image, traefik disabled.

| Check | Result |
| --- | --- |
| `helm template` core values + `kubectl apply --server-side` | all 5 workloads Ready in about 90 s |
| Application with `repoURL: git://host.k3d.internal:9418/platform.git` served by `git daemon` on the host | Synced, Healthy |
| Umbrella chart with the upstream chart vendored under `charts/` (no network dependency build) managing Argo CD itself with `ServerSideApply=true` | Synced, Healthy |
| Application in a project whose destinations allow only `default` and `argocd`, targeting `kube-system` | Rejected: `InvalidSpecError` "do not match any of the allowed destinations in project"; nothing created in `kube-system` |
| Application naming the absent `default` project | `InvalidSpecError` (confirms fact above) |

## Options considered

| Topic | Option | Decision |
| --- | --- | --- |
| How the upstream chart enters the tree | A. `source: helm` pin rendered remotely; B. local umbrella with vendored upstream `.tgz` | **B**: S4.1 renders only `local`; vendoring makes first boot and Argo CD renders independent of the chart registry; the `.tgz` sha256 equals the argo-helm index digest and is checked offline |
| First-boot install | A. k3s `HelmChart` in the auto-deploy manifests dir; B. render with pinned helm + server-side apply, then Argo CD manages itself | **B**: with A the k3s helm-controller and Argo CD would both own the release; B keeps git as the only owner after first boot |
| Git source for CI clusters | A. GitHub at the PR SHA; B. snapshot of the working tree served by `git daemon` | **B**: works for fork PRs, needs no token, tests uncommitted local changes; the canonical repo URL is rewritten only inside the throwaway snapshot |
| Cluster tool pins (kubectl, k3d, kind, node images) | A. workflow-only pins; B. extend `tools` in `platform/versions.yaml` | **B**: the task requires every version through `platform/versions.yaml`; S4.1 validator gets three tool names and a `node_image` field |

## Cluster tool pins (checked 2026-12-18, all older than 14 days)

| Tool | Version | Released | sha256 linux-amd64 | sha256 linux-arm64 |
| --- | --- | --- | --- | --- |
| kubectl | 1.34.13 | 2026-10-28 | `b4bb494e9466a7a94bb851414548bc0d3e2f8da90757e6eccc3371e648648591` | `66e8283d52d9bc1f9c0e9daade7c971cd20db5a379306862897dfb25395f3e03` |
| k3d | 5.9.0 | 2026-06-02 | `06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0` | `03cde5cf23e6e8e67de5a039ecf26e5b85aca82fba3e5d13dadf904cd218a250` |
| kind | 0.33.0 | 2026-08-26 | `aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d` | `20022bee6cfcd5086cb7234d218e3454e6090022f2a8f55d1fa7fcf42c3867a2` |

Node images (Kubernetes minor 1.34, equal to `tools.kubeconform.kubernetes_version`):

- k3d: `rancher/k3s:v1.34.13-k3s1@sha256:fb940fd33b04fe6894e5c09ca1d976e25a5eb378e2ee49144401d660dd1d306f` (k3s release 2026-11-03).
- kind: `kindest/node:v1.34.11@sha256:44e222ee2132dab25ff87301682f89eb82c7880ea3a1bf543bfe9708fd08d67d` (listed in the kind v0.33.0 release notes, 2026-08-26).

URLs: kubectl `https://dl.k8s.io/release/v{version}/bin/{os}/{arch}/kubectl`, k3d `https://github.com/k3d-io/k3d/releases/download/v{version}/k3d-{os}-{arch}`, kind `https://github.com/kubernetes-sigs/kind/releases/download/v{version}/kind-{os}-{arch}`. All three are plain binaries, not archives.
