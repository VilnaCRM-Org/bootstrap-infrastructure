# Research: issue 389 (S1.8) pinned k3s through cloud-init

Date: 2026-12-21 (Asia/Tbilisi). Base: `origin/main` at 6e349fc (PR #791 and
S4.2 #785 merged).

## R1. How the Contabo provider reinstalls

Source: `contabo/terraform-provider-contabo` at tag `v0.1.44`,
`contabo/resource_instance.go` (fetched with `gh api`, 698 lines).

- `image_id`, `user_data`, `ssh_keys`, `root_password` and `default_user` are
  `Optional` (some `Computed`) and none is `ForceNew`. A change is an in-place
  **update**, not a replace: `resourceInstanceUpdate` calls `shouldReinstall`
  and then `reinstall`, which sends `PUT /v1/compute/instances/{id}`
  (`ReinstallInstance`). No path of an update orders a server.
- `resourceInstanceUpdate` discards the diagnostics that `reinstall` and
  `updateInstanceValues` return (lines 380-385). A failed reinstall API call
  is reported as a successful update. This is a sixth provider problem (P6).
- `user_data` is not read back by `resourceInstanceRead`; it lives only in the
  state from the last input. An imported server has no `user_data` in state.
- `reinstall` always sends `image_id` from the current input (or the computed
  state value) even when only `user_data` changed.

Consequence: a Pulumi-driven reinstall (dropping `userData` from
`ignoreChanges`) would put a one-hour presigned URL into a resource input. The
URL changes on every run, so every `up` would reinstall again, the saved plan
of the preview would never match the apply, and a failed reinstall would look
green. The reinstall is therefore done by a dedicated helper with a strict
response check, and Pulumi keeps ignoring the reinstall properties (the AC of
S1.8 asks for exactly that).

## R2. Existing apply flow (PR #782, #791)

`contabo-pr-commands.yml` intake, `contabo-pulumi.yml` jobs: dispatch-guard,
verify, preview-run (credentialed), preview-check, report, apply-plan
(environment `contabo-<stack>`, saved plan, encrypted), apply-guard (no
credentials), apply-run (`pulumi up --plan`), apply-report. No job reads PR
labels today. Guards refuse any change of `userData`, `imageId`,
`rootPassword`, `sshKeys` and any replace or delete of an Instance.
`tests/unit/test_contabo_stack.py::test_api_module_has_no_mutating_verb_or_resource_action`
forbids any non-GET Contabo call and any `reinstall` name in
`scripts/contabo_stack.py`.

## R3. Pins

- k3s: `platform/versions.yaml` pins only the k3d node image
  `rancher/k3s:v1.34.13-k3s1`. Release `v1.34.13+k3s1` exists (published
  2026-11-03). Its `sha256sum-amd64.txt` gives the `k3s` binary
  `b9a7c47aab81db66d0253378ddea0d06f8a6dca4dace7a26db3f00fa2f0e3717`
  (fetched 2026-12-21).
- helm 3.22.1 and kubectl 1.34.13 with linux-amd64 sha256 in
  `platform/versions.yaml`.
- Argo CD: local umbrella chart `platform/addons/argocd`; bootstrap through
  `scripts/platform_tree.py bootstrap --env <test|prod>` (stdlib only), from a
  checkout of `main` (docs/platform-tree.md "Bootstrap contract for first boot
  (S1.8)"). The caller must then wait for Applications `root` and `argocd`
  Synced and Healthy.
- system-upgrade-controller: no pin yet (later story). The k3s pin file of this
  story is the single version source a later SUC Plan reads.

## R4. Dependencies

| Story | State on 2026-12-21 | Seam used here |
| --- | --- | --- |
| S1.3 network (#384) | branch `claude/384-contabo-network-bd91d4` has no commits yet | optional module `scripts/contabo_node_network.py` (owned by S1.3), checked by name; reinstall refused while absent |
| S1.4 credentials | not done | GitHub environment secrets named below; reinstall refused while any is absent (names only, never values) |
| S1.5 R2 buckets | not done | bucket names in stack config (`etcdS3Bucket`) |
| S1.9 sealing key | human-only, not done | secret `K3S_SEALING_KEY_PEM` + reviewed fingerprint `sealingKeyFingerprint` |
| S4.2 Argo CD tree | merged (#785) | `scripts/platform_tree.py bootstrap` |
| S4.4 tenancy | merged (#787) | `cluster.nodeCidrs` must list each node public IPv4 `/32` |

## R5. Repository visibility

`VilnaCRM-Org/bootstrap-infrastructure` is public, so the first-boot script
clones it over HTTPS without a credential. The GitHub App credential is still
applied for Argo CD (private service repositories).
