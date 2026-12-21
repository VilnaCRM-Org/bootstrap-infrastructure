# Stories: issue 389 (S1.8)

Order: A and B in parallel (disjoint files; B imports A's renderer through the
contract in architecture section 6), then C.

## Story A: renderer, k3s pin and first-boot script

Files: `pulumi/clusters/k3s-pin.json`, `scripts/contabo_cloud_init.py`,
`scripts/k3s_first_boot.py`, `tests/unit/test_contabo_cloud_init.py`,
`tests/unit/test_k3s_first_boot.py`.

- A1 Given a NodeSpec with role init, When rendered, Then config has `cluster-init: true` and no `server`. Edge: role join renders `server: https://<peer>:6443` and no `cluster-init`.
- A2 Given rendered user data, When scanned, Then only the two presigned URLs appear and their expiry is <= 3600; Negative: an injected token value or expiry 3601 fails the scan.
- A3 Given a fresh node (fakes), When first boot runs twice, Then the second run issues no write command and reports `no change`.
- A4 Given an installed sealing key with another fingerprint, When first boot verifies, Then it exits 3 and runs no later step.
- A5 Given a downloaded binary or object whose SHA-256 differs, Then first boot exits non-zero before installing.
- A6 Given `wg0` never gets the address, Then first boot fails after the bounded wait.
- A7 Join role never applies Argo CD or keys, but verifies health and fingerprint.
- A8 The k3s pin equals the k3d node image tag (`-k3s1` -> `+k3s1`).

## Story B: reinstall helper, ledger, guards, summary

Files: `scripts/contabo_reinstall.py`, `scripts/contabo_preapply_guard.py`,
`scripts/contabo_stack.py`, `pulumi/clusters/Pulumi.*.yaml`, their tests.

- B1 Given no `reinstall` key or generation equal to the ledger, Then the plan is empty (no reinstall on unrelated `up`).
- B2 Each finding RI001..RI013 has a positive and a negative test.
- B3 Given an approved plan, When apply runs, Then it PUTs the bootstrap object, presigns, scans, calls the reinstall endpoint once and writes the ledger; Negative: API non-200 leaves the ledger unchanged and exits 1.
- B4 The write client can only GET, PUT `/v1/compute/instances/<digits>` and POST the token URL (static test).
- B5 No secret value appears in stdout, stderr or files written by the helper (test with sentinel values).
- B6 `summarize` shows `DESTRUCTIVE: reinstall wipes the disk` with each pending node, or `Reinstall: none`.
- B7 Guard accepts the new config keys and refuses malformed ones.

## Story C: workflow, docs, runbook

Files: `.github/workflows/contabo-pulumi.yml`, `platform/tenancy/values.yaml`,
`tests/unit/test_contabo_workflow_contract.py`, `docs/k3s-node-bootstrap.md`,
`docs/contabo-provider.md`, `docs/platform-tree.md`, `docs/README.md`.

- C1 preview-run produces `reinstall-plan.json`; apply-plan recomputes; apply-guard compares hashes; apply-run applies after `up`.
- C2 Secrets only on the named steps; the contract test lists them exactly.
- C3 Label check at apply-plan, apply-run and reinstall-run.
- C4 Runbook lists prerequisites and the four rollout PRs with the exact comments.

## Revision 1 additions (architecture section 9)

- B8 Two-phase ledger: intent before the PUT, accepted after 200, failed after 4xx, intent kept on 5xx/network error; ETag conditional write; tests for ledger write failure after the PUT, failed init then re-init at generation + 1, join refused toward an unverified peer.
- B9 Instance identity rules of 9.3 with the two negative tests.
- A9 Join version: fake peer `/version` with another version exits before installing; 401 continues; post-join mismatch stops k3s and exits 5.
- A10 Rerun after the object is gone and the delete step marked succeeds; object gone and an earlier step unmarked exits 4.
- A11 Done report PUT as the last step; it contains no secret.
- C5 `reinstall-run` job with `environment:`; secrets only there; contract test.
- C6 nodeCidrs filled from discover output.

## Revision 2 additions (architecture section 10)

- B10 Second init on main refused while another init is intent/accepted; same node re-init only at generation + 1.
- B11 Verified requires a done report with result ok, matching fingerprint and versions, and root/argocd healthy on init; failed report does not verify.
- B12 RI016 join refused when a verified peer's report version differs from the pin.
- A12 Scanner: done URL PUT allowed up to 604800 s for the `.done.json` key only; GET/DELETE above 3600 refused.
- A13 Post-join version mismatch stops k3s, uploads failed report, exits 5.
