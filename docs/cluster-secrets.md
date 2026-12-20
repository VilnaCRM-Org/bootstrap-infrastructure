# Cluster secrets

This guide covers the secrets the k3s node reinstall (`reinstall-run` job of
`contabo-pulumi.yml`) reads: the k3s token, WireGuard keys, the Sealed Secrets
key pair, the etcd snapshot key and the Argo CD GitHub App. The contract is
`pulumi/clusters/cluster-secrets.json` (names, scope, source, consumer and
rotation; no values). `scripts/cluster_secrets.py` creates, stores and checks
them. Owner: Kravalg. Issues: #385 (S1.4) and #390 (S1.9).

## Contract

Environment secrets live in the GitHub Environments `contabo-test` (stack
`Pulumi.rehearsal.yaml`) and `contabo-prod` (stack `Pulumi.main.yaml`). No
repository-level or organization-level secret may use an environment name, and
every value differs per environment.

| Name | Scope and environments | Source | Consumer | Rotation |
| --- | --- | --- | --- | --- |
| `K3S_CLUSTER_TOKEN` | environment: test, prod | generated | reinstall-run, every node | `make cluster-secrets-generate ENV=<env> ESCROW_DIR=<dir> ROTATE=K3S_CLUSTER_TOKEN`, then reinstall every node |
| `K3S_ETCD_S3_ACCESS_KEY_ID` | environment: test, prod | r2-etcd-key | reinstall-run, every node | rotate the per-cluster etcd R2 key (S1.5), then `gh secret set` |
| `K3S_ETCD_S3_SECRET_ACCESS_KEY` | environment: test, prod | r2-etcd-key | reinstall-run, every node | as above |
| `K3S_SEALING_CERT_PEM` | environment: test, prod | generated | reinstall-run, init node | `make cluster-secrets-generate ENV=<env> ESCROW_DIR=<dir> ROTATE=sealing` (the pair), then re-seal every SealedSecret |
| `K3S_SEALING_KEY_PEM` | environment: test, prod | generated | reinstall-run, init node | as above (`ROTATE=sealing`, the pair) |
| `ARGOCD_GITHUB_APP_ID` | environment: test, prod | owner | reinstall-run, init node | `make cluster-secrets-argocd ENV=<env> APP_ID=<digits> INSTALLATION_ID=<digits> KEY_FILE=<pem> ROTATE=argocd` |
| `ARGOCD_GITHUB_APP_INSTALLATION_ID` | environment: test, prod | owner | reinstall-run, init node | as above |
| `ARGOCD_GITHUB_APP_PRIVATE_KEY` | environment: test, prod | owner | reinstall-run, init node | new App private key, then as above |
| `CONTABO_WG_PRIVATE_KEY_MAIN_1` .. `_MAIN_3` | environment: prod only | generated | reinstall-run, node main-N | `make cluster-secrets-generate ENV=prod ESCROW_DIR=<dir> ROTATE=<name>`, then commit the new `wireguardPublicKey` |
| `CONTABO_WG_PRIVATE_KEY_REHEARSAL_1` | environment: test only | generated | reinstall-run, node rehearsal-1 | as above |
| `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`, `CONTABO_API_USER`, `CONTABO_API_PASSWORD` | organization | state-backend | credentialed steps of `contabo-pulumi.yml` | see human step H1 |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `PULUMI_CONFIG_PASSPHRASE` | organization | state-backend | credentialed steps of `contabo-pulumi.yml` | see `docs/state-backend.md` |

The organization rows are listed for completeness; `check` does not require
them in the environments. The etcd S3 key is its own per-cluster R2 key (S1.5
purpose `etcd`), never the state-backend key.

## Owner commands

All run on the owner's host with an authenticated `gh` (`gh auth login`). Each
prints names and public values only. Values reach GitHub through stdin, never
argv.

```bash
make cluster-secrets-generate ENV=test ESCROW_DIR=/path/outside/repo
make cluster-secrets-generate ENV=prod ESCROW_DIR=/path/outside/repo
make cluster-secrets-argocd ENV=test APP_ID=<digits> INSTALLATION_ID=<digits> KEY_FILE=/path/app.pem
make cluster-secrets-check ENV=all
make cluster-secrets-verify-escrow ENV=test ESCROW_DIR=/path/outside/repo
```

- `generate` creates the k3s token, one WireGuard key per node of the stack
  file and one RSA 4096 sealing key with a self-signed certificate. It refuses
  an existing name; `ROTATE="NAME ..."` (space or comma separated; each item
  must match `[A-Za-z0-9_]+`) replaces named items only, and the
  pseudo-item `sealing` replaces the pair (either sealing name alone is
  refused). Order: all values are built in memory, the encrypted escrow bundle
  is written and re-read, and only then are secrets stored (sealing key then
  certificate, consecutively). If a store fails the command lists names set,
  names not set and the escrow path. If neither sealing name was set it calls
  the escrow STALE. If only one was set, the stored sealing pair in
  `contabo-<env>` is INCONSISTENT: the escrow file matches the new key, so
  rerun with `ROTATE=sealing` before any reinstall.
- It prints the lines to commit through a PR: `sealingKeyFingerprint` and each
  node's `wireguardPublicKey` in the stack file.
- Escrow: the passphrase (at least 16 characters) is typed twice and not
  echoed. The directory must exist, be owned by you, not be group/world
  writable, and sit outside every git work tree (including this repository).
  One file `sealing-<env>-<fingerprint prefix>.p12` holds key and certificate
  as a standard PKCS#12 bundle (PBES2, AES-256-CBC, PBKDF2-SHA256 with 600000
  iterations, SHA-256 MAC). It gets mode 0600 and is never overwritten. Restore
  on the owner's offline machine only:
  `openssl pkcs12 -in <file> -nodes` (prompts for the passphrase). Never write
  the plaintext into the repository or any synced folder.
- `verify-escrow` reads every `*.p12` of the environment, decrypts in memory, checks key against certificate and
  compares the fingerprint with the committed `sealingKeyFingerprint`. A
  placeholder or absent value fails as "not yet committed".
- `check` reads names and environment metadata through the API (never
  values). It fails on a missing name, a WireGuard name of another stack, a
  bootstrap name at repository or organization level, an environment without
  a required reviewer, `prevent_self_review` off, administrator bypass on,
  `protected_branches: true`, and anything but `custom_branch_policies: true`
  with deployment branch policies exactly `[{name: main, type: branch}]` (tag
  policies or any other name fail).

## Environment protection (owner step)

The live environments have reviewers but no deployment branch policy (observed
2026-12-21). The contabo workflow runs from the default branch (`issue_comment`
events), so a main-only policy keeps it working. `PUT` replaces the environment
settings, so build the payload from the current ones; nothing (reviewers, wait
timer) is dropped. Repeat for `contabo-test` and `contabo-prod`:

```bash
(
set -euo pipefail
env_json="$(mktemp)"
gh api repos/VilnaCRM-Org/bootstrap-infrastructure/environments/contabo-<env> --jq '{wait_timer: ([.protection_rules[] | select(.type=="wait_timer") | .wait_timer][0] // 0), prevent_self_review: true, reviewers: [.protection_rules[] | select(.type=="required_reviewers") | .reviewers[] | {type, id: .reviewer.id}], can_admins_bypass: false, deployment_branch_policy: {protected_branches: false, custom_branch_policies: true}}' > "${env_json}"
test -s "${env_json}"
gh api --method PUT repos/VilnaCRM-Org/bootstrap-infrastructure/environments/contabo-<env> --input "${env_json}"
rm -f "${env_json}"
gh api --method POST repos/VilnaCRM-Org/bootstrap-infrastructure/environments/contabo-<env>/deployment-branch-policies -f name=main -f type=branch
)
```

`prevent_self_review` means the person who triggers a run cannot approve it, so
a second reviewer must approve. `contabo-test` has only Kravalg as reviewer
today, so either let another maintainer post the `/pulumi test ...` command
that Kravalg approves, or add a second reviewer to `contabo-test` first;
otherwise a run Kravalg starts themselves cannot be approved. Then run
`make cluster-secrets-check ENV=all`.

The block runs in a subshell, so a failed step stops it without closing
your shell.

## etcd S3 key (owner step)

Create the per-cluster etcd R2 key (S1.5, purpose `etcd`), then store it with
the interactive prompt, never on the command line:

```bash
gh secret set K3S_ETCD_S3_ACCESS_KEY_ID --env contabo-<env> --repo VilnaCRM-Org/bootstrap-infrastructure
gh secret set K3S_ETCD_S3_SECRET_ACCESS_KEY --env contabo-<env> --repo VilnaCRM-Org/bootstrap-infrastructure
```

## Argo CD GitHub App (owner step)

Create exactly one app per environment, `vilnacrm-argocd-prod` and
`vilnacrm-argocd-test`, because the values must differ per environment.

1. Create an organization-owned GitHub App. Webhook inactive. Repository
   permissions: Contents read-only and Metadata read-only, nothing else.
   Installable only on this account.
2. Install it on only the selected repository `bootstrap-infrastructure`, the
   only Argo CD `repoURL` today.
3. Generate a private key, and note the App ID and the installation ID.
4. Run `make cluster-secrets-argocd ENV=<env> APP_ID=... INSTALLATION_ID=... KEY_FILE=...`.
   The helper checks that the key is an unencrypted RSA private key and never
   prints it. Before this helper is merged, store the key directly:
   `gh secret set ARGOCD_GITHUB_APP_PRIVATE_KEY --env contabo-<env> --repo VilnaCRM-Org/bootstrap-infrastructure < key.pem`
   then `shred -u key.pem`.
5. Delete the downloaded PEM file (`shred -u`).

## Human steps

| Step | Owner | Date |
| --- | --- | --- |
| H1 Contabo account and API credentials (organization secrets above) | Kravalg | to be recorded by the owner |
| H2 Cloudflare account and API token (R2) | Kravalg | to be recorded by the owner |
| H3 State backend passphrase and token per `docs/state-backend.md` | Kravalg | to be recorded by the owner |
| Environment protection `PUT` (test, prod) | Kravalg | to be recorded by the owner |
| `generate` test and prod, escrow copies handed to custodians | Kravalg | to be recorded by the owner |
| Argo CD GitHub App created and installed | Kravalg | to be recorded by the owner |
| etcd R2 keys stored (S1.5) | Kravalg | to be recorded by the owner |

## Custody record

Two custodians each hold one offline copy of the escrow bundle and know the
passphrase through a separate channel. Fill one row per sealing key. The owner
compares the fingerprint printed by `verify-escrow` with the committed
`sealingKeyFingerprint` before signing.

| Environment | Fingerprint (SHA-256 of the certificate DER) | Custodian A | Custodian B | Medium | Date | Owner |
| --- | --- | --- | --- | --- | --- | --- |
| test | to be recorded by the owner | to be recorded | to be recorded | to be recorded | to be recorded by the owner | Kravalg |
| prod | to be recorded by the owner | to be recorded | to be recorded | to be recorded | to be recorded by the owner | Kravalg |

## Rotation

See the contract table. After rotating a WireGuard key, commit the new
`wireguardPublicKey` through a PR. After rotating the sealing pair, commit the
new `sealingKeyFingerprint`, store a new custody row and re-seal every
SealedSecret. Rotation of the k3s token takes effect on the next reinstall of
every node.

## Deferred

Not claimed here: the live grant review of the Cloudflare token, the Pulumi
state-export scan, the unseal after a rebuild and the strict-scope check (S1.13).
