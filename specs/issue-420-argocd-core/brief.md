# Brief: S4.2 platform tree, app-of-apps and Argo CD core mode

Issue: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/420 (epic #316, story S4.2, traces FR-7, FR-27).
Target: `target-1` (repository root). Environment: none; local static checks and disposable local k3d and kind clusters only.
Base: `main` at 84a326c, which contains S4.1 (PR #781, merged).

## Problem

The platform has a pin file but no tree that Argo CD can sync, and no way to install Argo CD on a new cluster. Every later add-on story (S4.3 onward) needs the root Application, the AppProjects and the add-on ApplicationSet to exist.

## Goal

After the bootstrap command runs once on a fresh k3s cluster, Argo CD core mode runs and manages itself, the root Application syncs `platform/projects` and `platform/applicationsets`, and every add-on under `platform/addons/*` becomes an Application that is Synced and Healthy with the §3.3 values. Argo CD rejects an Application that targets a destination outside its AppProject.

## In scope

- `platform/addons/argocd/` umbrella chart with the vendored, pinned upstream `argo-cd` chart and core-mode values.
- `platform/projects/` (AppProjects `platform-root` and `addon-argocd`), `platform/applicationsets/addons.yaml`, `platform/root/{local,test,prod}.yaml` with kustomize overlays.
- Pins in `platform/versions.yaml` for the Argo CD add-on, and new `kubectl`, `k3d`, `kind` tool pins with node images; matching S4.1 validator and Renovate changes.
- `scripts/platform_tree.py`: offline tree check, idempotent bootstrap (the command that the S1.8 first-boot script runs), and a k3d/kind end-to-end check.
- Make targets, `.github/workflows/platform-ci.yml` (static job plus k3d and kind install jobs), unit tests at 100% branch coverage, docs.

## Out of scope

- The cloud-init and first-boot script themselves (S1.8, #389), the Argo CD GitHub App repository credential and the sealing key (S1.8, S4.3).
- Any other add-on (S4.3+), `services.yaml` (S8.1), `deploy/prod` tracking (S4.6), Argo CD notification templates.
- Any live cluster, cloud account or secret. No Traefik or agentgateway change.

## Acceptance

1. Given the root Application, when it syncs, then every add-on Application is Synced and Healthy and the live Argo CD matches §3.3 (core mode: no server, no Dex; ApplicationSet and Notifications controllers present; one replica per component; namespace `argocd`).
2. Given an Application whose destination is outside its AppProject, when it syncs, then Argo CD rejects it and creates nothing.
3. Verified by a k3d install and a kind install in CI, each ending with a sync status check.
