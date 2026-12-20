# PRD: cluster secrets (S1.4 #385, S1.9 #390)

## Functional requirements

- FR-1 Contract. `pulumi/clusters/cluster-secrets.json` lists every cluster
  secret: name, scope (`environment` or `organization`), environments,
  source (`generated`, `owner`, `state-backend`), consumer and rotation.
  It covers all names #794 reads and the #749 organization secrets.
- FR-2 Generator. `make cluster-secrets-generate ENV=test|prod` runs
  `scripts/cluster_secrets.py generate`. For the stack of `ENV` it creates
  the k3s token, one WireGuard keypair per node and one RSA 4096 sealing key
  with a self-signed certificate, and stores each secret value with
  `gh secret set NAME --env contabo-ENV` through stdin.
- FR-3 Output. The generator prints only names, WireGuard public keys and
  the sealing fingerprint (SHA-256 of the certificate DER), plus the stack
  config lines to commit through a PR. It never prints, logs or writes a
  private value except to the escrow copy of FR-5.
- FR-4 No silent overwrite. The generator refuses when a target name
  already exists in the environment, unless `--rotate NAME` names it.
- FR-5 Escrow. The sealing key and its certificate are also written once,
  as one PKCS#12 bundle `sealing-<env>-<fp16>.p12` (passphrase typed twice,
  not echoed; PBES2 AES-256-CBC, PBKDF2-SHA256 with 600000 rounds, SHA-256
  MAC), to an owner-given directory outside any git work tree that is owned
  by the user and not group/world-writable. The file has mode 0600, is
  opened with `O_EXCL` (never overwritten), and is written and re-read
  before any `gh secret set`. Two custodians hold copies offline.
- FR-6 Escrow verify. `make cluster-secrets-verify-escrow` decrypts each
  escrow bundle in memory, checks key against certificate and prints the
  fingerprint. A bundle that cannot be opened or mismatches is reported as
  `<bundle name>: cannot open (wrong passphrase or file)` and does not stop
  the run; the command passes if any bundle's fingerprint equals the
  committed `sealingKeyFingerprint`, otherwise it exits 1.
- FR-7 Owner-provided values. `make cluster-secrets-argocd` validates the
  Argo CD GitHub App ID, installation ID (digits) and private key file (RSA
  private key PEM) and stores the three secrets. The etcd S3 keys come from
  the S1.5 R2 key and are set with `gh secret set` (interactive prompt).
- FR-8 Check. `make cluster-secrets-check ENV=test|prod|all` reads secret
  names only through the GitHub API and fails with a clear list when a
  required name is missing, when a WireGuard name of another stack is in the
  environment, or when a bootstrap name exists as a repository or
  organization secret.
- FR-9 Docs. `docs/cluster-secrets.md`: contract table, the owner commands,
  the custody record (custodians, media, dates, fingerprints), rotation,
  human steps H1 to H3 with owner and date, and the Argo CD GitHub App setup.

## Non-functional requirements

- NFR-1 Secret hygiene: no secret value in argv, stdout, stderr, logs,
  files in the repository or temp files. Subprocesses use fixed argv,
  `shell=False`.
- NFR-2 Least privilege: environment secrets only (no repository or
  organization scope for bootstrap names); WireGuard keys only in the
  environment of their stack; values differ per environment.
- NFR-3 Quality: 100 % line and branch coverage of the new module, the
  existing `make test` battery green, no bash helper scripts.
- NFR-4 Determinism: tests use fakes for `gh` and the passphrase prompt; no
  network in CI.

## Acceptance (this PR)

- AC-1 Contract JSON equals the names #794 reads (test).
- AC-2 A fake `gh` run of `generate` receives every value on stdin only and
  the captured stdout/stderr contain no private value (test).
- AC-3 Generated WireGuard public keys match the #793 format; the printed
  fingerprint equals SHA-256 of the certificate DER (test).
- AC-4 `generate` refuses an existing name without `--rotate` (test).
- AC-5 `check` fails on a missing name, a foreign WireGuard name and a
  repository/organization bootstrap name, and passes on a full set (test).
- AC-6 The escrow file is one PKCS#12 bundle (PBES2 AES-256-CBC,
  PBKDF2-SHA256 600000 rounds, SHA-256 MAC), mode 0600, opened with
  `O_EXCL` (never overwritten), in a directory outside any git work tree
  that is owned by the user and not group/world-writable, written and
  re-read before any set; verify-escrow detects a key/cert mismatch and
  continues past an unreadable bundle (test).

Deferred to the owner and later stories (recorded, not claimed): live grant
review of the Cloudflare token, the Pulumi state-export scan, the unseal
after rebuild and the strict-scope check (S1.13); the owner-recorded H1 to H3
steps and the custody dates and fingerprints; proof that test and prod values
actually differ (`check` sees names only and the generator creates fresh
values per run); proof that the GitHub secret equals the offline copy
(`verify-escrow` compares the offline copy with the committed
`sealingKeyFingerprint`, and #794 RI010 compares the GitHub certificate with
that fingerprint, so equality holds by transitivity once both pass); first
boot refusing a wrong fingerprint (#794).
