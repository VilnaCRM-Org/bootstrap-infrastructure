# Stories: S1.5 R2 buckets and protection (issue 386)

One epic, four stories, one PR. A and C touch disjoint files and can run in
parallel; B depends on A's layout module; D is last.

## A. Bucket layout and program (FR-1..FR-4, FR-9 for clusters)

Files: `pulumi/clusters/_r2_layout.py`, `pulumi/clusters/__main__.py`,
`pulumi/clusters/requirements.txt`, `pulumi/clusters/Pulumi.{main,rehearsal}.yaml`,
`tests/unit/test_contabo_r2_layout.py`, `tests/unit/test_contabo_clusters_r2_program.py`.

- A1 Given stack `main`, when `buckets_for_stack` runs, then it returns the six
  main buckets in order with the locks of the bucket table.
- A2 Given stack `rehearsal`, then it returns the two `-rehearsal` buckets, no lock.
- A3 Given an unknown stack, then `ValueError`.
- A4 Given the program run with fake `pulumi`, `pulumi_contabo` and
  `pulumi_cloudflare` modules, then every R2 resource has `protect` and
  `retain_on_delete`, jurisdiction `default`, location `weur`, one abort
  multipart rule of 604800 s and no delete transition.
- A4a Then no lock rule sets `prefix`, and the provider gets no `api_token`.
- A5 Then `backups-copy-locked` has an Age lock of 2592000 s, `log-archive`
  34560000 s, `key-escrow` Indefinite, and no other bucket has a lock.
- A6 Then the instances and the firewall are declared as before.

## B. Policy gate (FR-5)

Files: `scripts/contabo_preapply_guard.py`, `tests/unit/test_contabo_preapply_guard.py`.

- B1 Given a preview that creates the R2 types with protect/retain, then no finding.
- B2 Given each destructive op on bucket, lifecycle, lock or zone, then a finding (forced replace fixture).
- B3 Given an update of a lock, then a finding.
- B4 Given a create without `protect` or without `retainOnDelete`, then a finding.
- B5 Given a create of another Cloudflare type (e.g. `cloudflare:index/r2CustomDomain:R2CustomDomain`) or a zone create, then a finding (allowlist).
- B5a Given a clusters lifecycle create or update with a delete-objects
  transition, then a finding.
- B6 Existing Contabo tests unchanged and green.

## C. Tokens and secrets (FR-6, FR-7, FR-9)

Files: `pulumi/state-backend/__main__.py`, `pulumi/state-backend/_token_digest.py`,
`tests/unit/test_contabo_state_backend_program.py`.

- C1 Then the token set is exactly the five tokens of the token table.
- C2 Then each etcd token has the two bucket-item groups and one resource key
  `com.cloudflare.edge.r2.bucket.<account>_default_<bucket>`.
- C3 Then the read token has only `Workers R2 Storage Read` and the admin token
  only `Workers R2 Storage Write`, each on `com.cloudflare.api.account.<account>`.
- C4 Then the environment secrets are exactly the table rows (admin in both
  envs, etcd main only in prod, rehearsal only in test) and the org secret
  `CLOUDFLARE_R2_READ_TOKEN` is `selected` with only this repository.
- C5 Given a missing permission group, then `RunError`.
- C6 Then no new secret value is exported.
- C7 Then the state bucket has one lifecycle resource (eu jurisdiction,
  protected) with exactly the abort rule (prefix "", 604800 s) and the expiry
  rule (prefix `contabo-bootstrap-objects/`, Age 86400 s).

## D. Workflow and docs (FR-8, FR-10)

Files: `.github/workflows/contabo-pulumi.yml`, `tests/unit/test_contabo_workflow_contract.py`,
`scripts/contabo_stack.py`, `tests/unit/test_contabo_stack.py`,
`docs/r2-buckets.md`, `docs/state-backend.md`, `docs/README.md`.

- D1 Then `preview-run` and `apply-plan` map `CLOUDFLARE_API_TOKEN` from
  `CLOUDFLARE_R2_READ_TOKEN` on their Pulumi steps only; `apply-run` maps it
  from `CLOUDFLARE_R2_ADMIN_TOKEN` on its `up --plan` step only; no other job
  or step has either secret.
- D1a Then `apply-run` declares `environment: contabo-${{ needs.verify.outputs.environment }}`
  and `apply-plan` declares no environment; the environment-protection check
  step runs in `apply-run` with a step-level `GH_TOKEN`, before any secret
  step. Rewrite the existing contract tests that assert the old placement
  (`test_contabo_workflow_contract.py` around lines 903-930) and the
  `apply-run` `GH_TOKEN` step set (around lines 709-723); `GH_TOKEN` stays off
  the credentialed step. Update the workflow comment at the old gate and the
  "Workflow and availability" section of `docs/contabo-provider.md`.
- D3 The runbook notes: a pending `apply-run` holds the `contabo-apply`
  concurrency group (a pending test up blocks a prod up), and `apply-plan`
  now runs before approval (same code and credentials as preview).
- D1b Given a preview string containing the `CLOUDFLARE_API_TOKEN` value, then
  `redact_preview`/`summarize` output `[redacted]`.
- D2 The runbook states the pre-merge order (state-backend from the PR head,
  secret-name check, test up, idempotence preview, prod up, merge) and the
  post-S1.8 etcd snapshot check.
- D2x The runbook states the owner order of operations and the verification
  (metadata only).

## E. Owner helper on the R2 backend (found during implementation)

`make state-backend-preview` and `-up` refuse once `~/.pulumi-bootstrap/migrated-to-r2`
exists (it does since 2026-12-20), so the owner could not apply story C.
Files: `scripts/contabo_state_backend.py`, `tests/unit/test_contabo_state_backend.py`.

- E1 Given the marker, when `preview` or `up` runs, then the child pulumi uses
  the R2 backend URL (`r2_backend_url(account)`), the bootstrap passphrase, the
  R2 S3 keys read in memory from the local stack outputs (as `init-stacks`
  does), and the Cloudflare/GitHub bootstrap tokens. `migrate` still refuses.
- E2 Without the marker, behaviour is unchanged (local backend).
- E3 `up` keeps the destructive-step refusal on both backends.
- E4 No secret value is printed or logged.
