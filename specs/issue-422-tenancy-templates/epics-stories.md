# Epics and stories: S4.4 (#422)

One epic, delivered as one PR on branch `claude/422-tenancy-templates-b72a3b`. Commits use `type(#422): subject`, for example `feat(#422): add tenancy chart and website tenant`. Stories are ordered: A first; B and C can start once A's catalog and chart exist; D needs B and C. Each story is sized for one Sonnet implementer session.

## Story A: chart, catalog, projects and ApplicationSet (R1-R11) - 0.75 day

Files:

- New `platform/tenancy/Chart.yaml`, `values.yaml`, `templates/_helpers.tpl`, `templates/namespaces.yaml`, `templates/networkpolicies.yaml`, `templates/resourcequotas.yaml`, `templates/limitranges.yaml`, `tenants/website.yaml`.
- New `platform/projects/platform-tenancy.yaml`, `website.yaml`, `website-test.yaml`; add them to `platform/projects/kustomization.yaml`.
- New `platform/applicationsets/tenancy.yaml`; add it to `platform/applicationsets/kustomization.yaml`.
- New fixture tenants `tests/fixtures/platform/tenancy/tenants/api-gateway.yaml` and `probe-svc.yaml` (architecture.md values).

Acceptance:

- `helm template tenancy-website platform/tenancy -f platform/tenancy/values.yaml -f platform/tenancy/tenants/website.yaml` renders only Namespace, NetworkPolicy, ResourceQuota and LimitRange objects, for `website` and `website-test`, matching the architecture table.
- The same command for both fixture tenants renders the gateway rules (`ingress-edge` by namespace selector on 8080, `ingress-gateway-control` on 8081) and all eight `egress-*` policies for `probe-svc`.
- `kubectl kustomize platform/root/<env>` renders for `local`, `test` and `prod` and includes the three new projects and the `tenancy` ApplicationSet.

## Story B: validator and platform_tree rule changes (R12, R13, R16, N1) - 1 day

Files:

- New `scripts/platform_tenancy.py` with `check` (TN001-TN014) and `projects [--write]`; injected helm runner.
- Edit `scripts/platform_tree.py`: `_tenant_names`, PT007, PT008, PT011, PT012 (architecture.md). `bootstrap` stays stdlib-only.
- New `tests/unit/test_platform_tenancy.py`; fixtures `tests/fixtures/platform/tenancy/catalog/fail/*.yaml` and `render/{pass,fail}/*.yaml` (one fail file per case of T14-T17, T25, T26); extend `tests/unit/test_platform_tree.py` for the PT changes (tenant projects accepted; `Namespace` outside `platform-tenancy` rejected; third ApplicationSet rejected; templates not parsed).
- `Makefile`: `test-platform-tenancy`; `PLATFORM_TREE_TESTS` and the coverage include. `.github/workflows/platform-ci.yml`: `static` job step. `tests/unit/test_platform_workflow_contracts.py`: assert the step and the target.

Acceptance:

- `make test-platform-tree` passes with 100% coverage of `scripts/platform_tree.py` and `scripts/platform_tenancy.py`.
- `make test-platform-tenancy` passes on the repository and with the fixture catalog (T1, T12).
- Every fail fixture yields exactly its TN or PT rule and exit 1 (T14-T17, T25, T26, T34, T36-T38, static part of T22c); `projects --write` is idempotent (T30); the helm argv uses the fixed R13 flags (T34); the `netpol.txt` header and kind form are unit-tested (T39).
- `make test-maintainability`, `make test-dependency-hygiene` and `make test-repo-hygiene` pass.

## Story C: probe image pin (R15, N4) - 0.25 day

Files: `platform/versions.yaml` (`build_images.netpol-probe`: `alpine`, a `3.22.x` tag released at least 14 days before adoption, digest, dates); `.github/renovate.json` if the `build_images` rule needs the new key; `docs/platform-versions.md` (the block now also serves the platform e2e).

Acceptance: `make test-platform-versions` passes; the validator unit tests still pass at 100%.

## Story D: e2e tenancy phase and docs (R14, N2, N3, N5, N7) - 1 day

Files:

- `scripts/platform_tenancy.py`: `stage` and `e2e` (architecture.md), with injected runner, docker and clock for tests.
- `scripts/platform_tree.py`: call `stage` before the snapshot commit and `e2e` after the S4.2 negatives; add `tenancy-<name>` Applications to the waits and source checks; teardown by the `vilna.io/e2e-run` label.
- Fixtures `tests/fixtures/platform/tenancy/apps/*.yaml` and `src/<case>/*.yaml` (T18-T24), including the fixture SealedSecret CRD used only when the real one is absent.
- New `tests/unit/test_platform_tenancy_e2e.py`: probe convergence, three-fold negatives, controls, kind skip line, cleanup after failure and SIGTERM (T29); extend `tests/unit/test_platform_tree_cluster.py`.
- Docs: new `docs/platform-tenancy.md`; update `docs/platform-tree.md` and `docs/README.md`.

First smoke (before writing the full matrix): on the pinned k3s 1.34.13 node image, repeat the research spike rows for `ipBlock.except`, the node-netns link-local stand-in and the TEST-NET-2 network. If any row differs, stop and escalate with the output.

Snapshot order (fixed, T31): `copytree` of `platform/`, the S4.2 fixture sources and `tests/fixtures/platform/tenancy/src` (to `<srv>/fixtures/tenancy`) → `stage` steps 1-3 (fixture catalog, `projects --write`, `platform_tree.py check` and `platform_tenancy.py check` on canonical URLs) → the existing `CANONICAL_REPO` rewrite → `stage --append-source` (git URL into fixture tenant `sourceRepos` only) → commit. Every helper subprocess uses `sys.executable`, as `_install_tools` does.

Acceptance:

- `tests/unit/test_platform_tree_cluster.py` asserts the snapshot order and that the tenancy fixture sources exist in the snapshot (T31).
- `make test-platform-cluster CLUSTER=k3d` passes locally and in CI: every T2-T11 probe line shows `expected == got`, T13, T18-T24, T22c (live part), T33 and T35 pass, T27 and T28 pass, `netpol.txt` carries the T39 header, and the run takes under 15 minutes.
- `make test-platform-cluster CLUSTER=kind` passes: T13, T18-T24, T22c, T33, T35, T27, T28, and the printed netpol skip line, also written to `netpol.txt` under the T39 header.
- After each run, `docker network ls`, `docker ps -a` and `k3d cluster list` / `kind get clusters` show nothing from the run.

## Story E: cross-story amendments (planning; done 2026-12-20)

Written during planning, so the implementer only verifies they are present and links them in the PR description:

- `specs/issue-307-k8s-native-platform/epics.md` S6.5: dated AC "Amended by S4.4 (#422), 2026-12-20" for the ValidatingAdmissionPolicy `vilna-tenancy-rbac` (Deny from day one; in `vilna.io/tier=service` namespaces a RoleBinding may reference only a namespaced Role or the ClusterRole `view`, and a Role is rejected if it grants any write verb, including `*`, `bind` and `escalate`, on `networkpolicies`, `resourcequotas`, `limitranges`, `roles` or `rolebindings`, or uses `*` in `resources` or `apiGroups`).
- Same file, S7.3: dated note: on our clusters the chart sets pod labels only; chart-owned NetworkPolicies and namespace objects sit behind an off-by-default switch for client clusters.
- Same file, S8.1: dated AC: project names `<service>` and `<service>-test`; a second Application per env in `<ns>-kafka` for Kafka provisioning.
- `specs/issue-307-k8s-native-platform/prd.md` FR-29 row: dated amendment with the project-split rationale and the S6.5 runtime control.

Acceptance: the four amendments exist and match architecture.md "Contracts with other stories". No new GitHub issue is opened.

## Acceptance trace

| AC | Stories | Evidence |
| --- | --- | --- |
| AC1 denied connection fails; positive egress cases pass | A, D | k3d e2e T2-T9 probe lines (`netpol.txt`) |
| AC2 out-of-scope project write rejected; no rule allows `169.254.169.254` | A, B, D | k3d and kind e2e T18-T24 messages; TN008 and T15; live T3 |
| AC3 gateway ingress only from `edge` by namespace selector; 8081 control rule is a template rule | A, B, D | TN006, T12 and T16 on the render; live T10, T11 |
