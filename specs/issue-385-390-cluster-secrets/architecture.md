# Architecture

## Files

- `pulumi/clusters/cluster-secrets.json`: the contract (data only, no values).
- `scripts/cluster_secrets.py`: helper, subcommands `generate`, `argocd`,
  `check`, `verify-escrow`, `fingerprint`.
- `Makefile`: `cluster-secrets-generate`, `cluster-secrets-argocd`,
  `cluster-secrets-check`, `cluster-secrets-verify-escrow` (host `uv run`,
  owner-run, like `state-backend-*`).
- `tests/unit/test_cluster_secrets.py`.
- `docs/cluster-secrets.md`, links from `docs/README.md` and
  `docs/github-actions-secrets.md`.

## Environment and stack map

`test` -> GitHub Environment `contabo-test`, stack file
`Pulumi.rehearsal.yaml`; `prod` -> `contabo-prod`, `Pulumi.main.yaml`.
Node names come from `contabo-clusters:nodes[].name` of that stack file;
`main-1` -> `CONTABO_WG_PRIVATE_KEY_MAIN_1`.

## Generation

- k3s token: `secrets.token_hex(32)`.
- WireGuard: `X25519PrivateKey.generate()`, raw 32-byte private and public
  keys, standard base64.
- Sealing: RSA 4096, self-signed X.509 (CN `sealed-secret`, O
  `sealed-secret`, 10-year validity, CA false), PEM; fingerprint is
  `sha256(cert DER)` hex. Escrow: one PKCS#12 bundle
  `sealing-<env>-<fp16>.p12` with key and certificate, PBES2 AES-256-CBC,
  PBKDF2-SHA256 600000 rounds, SHA-256 MAC, mode 0600, opened with `O_EXCL`.
- All values are built in memory first, then each is passed to
  `gh secret set NAME --env contabo-ENV --repo REPO` through `input=`
  (stdin). On a failed set the helper stops and lists the names already set,
  so the owner reruns with `--rotate` for those.

## Check

Names only through `gh api --paginate`:
`repos/R/environments/contabo-E/secrets`, `repos/R/actions/secrets`,
`repos/R/actions/organization-secrets` (`--jq '.secrets[].name'`). It never
requests a value (the API does not return values).

## Safety

Injected runner and prompt (tests use fakes). `subprocess.run` with list
argv, `shell=False`, `check=False`, captured output; error messages carry
only the command name and exit code, never stdin. The escrow directory must
exist, be outside any git work tree, be owned by the user and not be
group/world-writable; the bundle opens with `O_CREAT|O_EXCL|O_WRONLY`, mode
0600.

## Gate round 1 revisions (REVISE, folded in)

1. Ordering and partial failure. `generate` builds every value in memory,
   then writes the escrow bundle (one PKCS#12 file holding the sealing key and
   certificate) and re-reads it (decrypt with the same passphrase, compare
   fingerprint)
   BEFORE any `gh secret set`. The sealing pair is one item: the key is set
   first, then the certificate, with no other set in between. On any set
   failure the helper prints the names already set, the names not set and
   the escrow paths, and states that the escrow files are stale unless both
   sealing names were set. The rerun advice lists the item labels to rotate
   (a pair is named by its label, `sealing` or `argocd`). An item that is
   not rotated and only partly present in the environment is refused, with
   or without other `--rotate` items. `--rotate` accepts the pseudo-item `sealing`
   (meaning both `K3S_SEALING_KEY_PEM` and `K3S_SEALING_CERT_PEM`) and
   refuses either sealing name alone.
2. Environment protection. `check` also reads
   `repos/R/environments/contabo-E` (metadata only) and fails unless it has
   a `required_reviewers` rule with at least one reviewer and a deployment
   branch policy (`protected_branches: true`, or custom branch policies that
   list only `main`). The live environments have reviewers but no branch
   policy today (observed 2026-12-21), so the docs give the owner the exact
   `gh api --method PUT` command. The contabo workflow runs from the default
   branch (issue_comment / dispatch on `main`), so a `main`-only policy
   keeps it working.
3. `--repo` defaults to the constant `VilnaCRM-Org/bootstrap-infrastructure`
   (not the git remote).
4. Escrow directory is resolved with `Path.resolve(strict=True)` before the
   outside-the-repository check.
5. `verify-escrow --environment E` decrypts each bundle, compares its key
   with its certificate and the certificate fingerprint with the stack
   file's `sealingKeyFingerprint`. A bundle that cannot be opened or
   mismatches is reported as `<name>: cannot open (wrong passphrase or
   file)` and the run continues; it passes if any bundle matches and exits 1
   otherwise (a `REPLACE_WITH_` placeholder or absent key is reported as
   "not yet committed", exit 1).
6. The etcd S3 keys are their own per-cluster R2 key (S1.5 purpose
   `etcd`), never the state-backend key; the contract source is
   `r2-etcd-key`.

## Owner decision 2026-12-20 (recorded 2026-12-21; supersedes gate revision 2)

`check` accepts the current environment settings. It requires only a
`required_reviewers` rule with at least one reviewer, every reviewer a User
named Kravalg or dmytrocraft (the same rule `contabo-pulumi.yml` enforces),
plus the secret-name, foreign WireGuard name and repository/organization
collision checks. The deployment branch policy, `prevent_self_review` and the
administrator-bypass requirements are dropped, as is the
`deployment-branch-policies` API call. Rationale: `/pulumi ... up` deploys
from the PR branch, so a main-only branch policy would block it. The
hardening is an optional future follow-up.
