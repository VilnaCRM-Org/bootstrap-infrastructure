# Epics and stories: S4.2 (#420)

One epic, delivered as one PR. Stories are ordered; A and B can be built in parallel, C needs A and B, D needs C.

## Story A: pins and validator (FR-3, FR-4, NFR-4)

- Add `tools.kubectl`, `tools.k3d`, `tools.kind` (with `node_image`) and `addons.argocd` to `platform/versions.yaml` with the values in `research.md`; add the `platform addon argocd` packageRule and keep Renovate extraction parity.
- Extend `scripts/platform_versions.py` (tool names, plain-binary download, `{os}`/`{arch}` URLs, `node_image` rules with dates, `install-tools --only` subset) and its tests; update the two existing fixtures with a `tools` block.
- First smoke: `make test-platform-versions` with the argocd pin (kubeconform `-strict` over the CRD render).
- Done when `make test-platform-versions` and the validator unit tests pass at 100% coverage.

## Story B: platform tree (FR-1, FR-2, FR-5, FR-6, FR-7)

- `platform/addons/argocd/` with the vendored `.tgz`, umbrella `Chart.yaml`, core values.
- `platform/projects/`, `platform/applicationsets/addons.yaml`, `platform/root/{local,test,prod}.yaml` and overlays.
- Done when `kubectl kustomize platform/root/<env>` renders for all envs and `helm template` renders the add-on for test and prod with only pinned images.

## Story C: `scripts/platform_tree.py` (FR-8, FR-9, FR-10, NFR-1, NFR-2, NFR-5)

- `check`, `bootstrap --root`, `vendor`, `e2e` with injected runners for tests; fixtures `tests/fixtures/platform/argocd/escape{,-platform,-root}.yaml` and their sources.
- First smoke: pinned 1.34 node image on k3d and on kind, including pod-to-host `git daemon` reachability on kind.
- `tests/unit/test_platform_tree.py` at 100% line and branch coverage, including cleanup on failure.
- Done when `check` exits 0 on the repo and `e2e --cluster k3d` passes locally once.

## Story D: CI, Make, docs (FR-11, NFR-6, NFR-7)

- Make targets `test-platform-tree` and `test-platform-cluster`; `platform-ci.yml`; workflow contract tests next to `tests/unit/test_platform_workflow_contracts.py`.
- `docs/platform-tree.md`, `docs/platform-versions.md`, docs index.
- Done when the repo gates in NFR-6 pass and both CI cluster jobs are green on the PR.

## Acceptance trace

| AC | Story | Evidence |
| --- | --- | --- |
| AC1 root syncs, add-ons Healthy, §3.3 values | B, C | e2e k3d and kind logs; PT009 |
| AC2 out-of-project Application rejected | C | e2e three negative cases incl. the real projects; T8, T13 |
| AC3 kind and k3d install in CI with sync status check | D | `platform-ci.yml` cluster jobs green |
