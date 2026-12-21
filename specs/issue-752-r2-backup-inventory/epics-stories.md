# Stories: issue 752

All stories land in one PR. A and B are independent; C and D depend on A.

- Story A: inventory module (FR-1, FR-2, FR-3, NFR-2, NFR-3, NFR-4).
  Done when the unit tests cover AC2, AC2b, AC2c, AC3, AC3b, N1, N2, B1 to
  B4, P1 and K1, with fixtures in the documented API shape
  (`result_info.delimited`, `is_truncated`, `cursor`), at 100% line and
  branch coverage.
- Story B: token scope tests (FR-6, AC1). Done when the state-backend program
  test fails if any bucket token covers more than one bucket or an etcd token
  covers a `backups-pg*` bucket.
- Story C: preview wiring (FR-4, AC4) in `contabo-pulumi.yml` and its contract
  test. Done when the contract test pins the fetch line inside the existing
  credentialed step before the first `exit "${status}"`, ending in
  `|| inventory_status=$?`; the `CLOUDFLARE_R2_READ_TOKEN` count in
  `contabo-pulumi.yml` stays 2; the artifact paths, the digest check, the
  summary append and the M1 fallback are pinned.
- Story D: scheduled workflow (FR-5) and its contract test.
- Story E: docs (FR-7): token section, risk R2, step 8, secrets doc.

Live evidence: AC4 by one `/pulumi test preview` on the PR head (read-only,
no `up`). The scheduled workflow runs only after merge.

Lifecycle preview: the AC4 preview must show the `abort-multipart`
`R2BucketLifecycle` of `backups-etcd-rehearsal` as `same`.
