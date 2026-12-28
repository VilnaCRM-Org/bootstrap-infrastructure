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
every value must differ per environment (the generator makes fresh values per run; see Deferred).

| Name | Scope and environments | Source | Consumer | Rotation |
| --- | --- | --- | --- | --- |
| `K3S_CLUSTER_TOKEN` | environment: test, prod | generated | reinstall-run, every node | `make cluster-secrets-generate ENV=<env> ESCROW_DIR=<dir> ROTATE=K3S_CLUSTER_TOKEN`, then reinstall every node |
| `K3S_ETCD_S3_ACCESS_KEY_ID` | environment: test (rehearsal token), prod (main token) | state-backend | reinstall-run, every node | bootstrap project, see `docs/r2-buckets.md`; no manual `gh secret set` |
| `K3S_ETCD_S3_SECRET_ACCESS_KEY` | environment: test, prod | state-backend | reinstall-run, every node | as above |
| `CLOUDFLARE_R2_ADMIN_TOKEN` | environment: test, prod | state-backend | `contabo-pulumi.yml` apply-run `up --plan` step | as above |
| `CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` | environment: test, prod | state-backend | `contabo-pulumi.yml` apply-run `up --plan` step (falls back to `CLOUDFLARE_R2_ADMIN_TOKEN` until the owner runs `make state-backend-up`) and the reinstall-run step (no fallback) | as above |
| `K3S_SEALING_CERT_PEM` | environment: test, prod | generated | reinstall-run, init node | `make cluster-secrets-generate ENV=<env> ESCROW_DIR=<dir> ROTATE=sealing` (the pair), then re-seal every SealedSecret |
| `K3S_SEALING_KEY_PEM` | environment: test, prod | generated | reinstall-run, init node | as above (`ROTATE=sealing`, the pair) |
| `ARGOCD_GITHUB_APP_ID` | environment: test, prod | owner | reinstall-run, init node | `make cluster-secrets-argocd ENV=<env> APP_ID=<digits> INSTALLATION_ID=<digits> KEY_FILE=<pem> ROTATE=argocd` |
| `ARGOCD_GITHUB_APP_INSTALLATION_ID` | environment: test, prod | owner | reinstall-run, init node | as above |
| `ARGOCD_GITHUB_APP_PRIVATE_KEY` | environment: test, prod | owner | reinstall-run, init node | new App private key, then as above |
| `CONTABO_WG_PRIVATE_KEY_MAIN_1` .. `_MAIN_3` | environment: prod only | generated | reinstall-run, node main-N | `make cluster-secrets-generate ENV=prod ESCROW_DIR=<dir> ROTATE=<name>`, then commit the new `wireguardPublicKey` AND reinstall (or re-render `wg0`) every peer node of the same stack, because each peer's `wg0.conf` embeds it |
| `CONTABO_WG_PRIVATE_KEY_REHEARSAL_1` | environment: test only | generated | reinstall-run, node rehearsal-1 | as above |
| `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`, `CONTABO_API_USER`, `CONTABO_API_PASSWORD` | organization | state-backend | credentialed steps of `contabo-pulumi.yml` | see human step H1 |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `PULUMI_CONFIG_PASSPHRASE` | organization | state-backend | credentialed steps of `contabo-pulumi.yml` | see `docs/state-backend.md` |
| `CLOUDFLARE_R2_READ_TOKEN` | organization | state-backend | preview and plan steps of `contabo-pulumi.yml` | bootstrap project, see `docs/r2-buckets.md` |

The organization rows are listed for completeness; `check` does not require
them in the environments. The etcd S3 key is its own per-cluster R2 token
(`k3s-etcd-main` for prod, `k3s-etcd-rehearsal` for test), never the
state-backend key.

## Owner commands

All run on the owner's host with an authenticated `gh` (`gh auth login`). Each
prints names and public values only. Values reach GitHub through stdin, never
argv. Only the owner runs `generate` and `argocd`, one run per environment at
a time: GitHub offers no lock for environment secrets, so two overlapping runs
would each store their own values. If that ever happens, rerun with
`ROTATE=` for every item and keep only the newest escrow bundle.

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
  names not set and the escrow path, and advises
  `--rotate <item labels of the names that were set>` (a pair is named by its
  label, `sealing` or `argocd`). An item that is not rotated and only partly
  present (for example one sealing name) is refused with
  `--rotate <label>`, with or without other `--rotate` items. If neither sealing name was set it calls
  the escrow STALE. If only one was set, the stored sealing pair in
  `contabo-<env>` is INCONSISTENT: the escrow file matches the new key, so
  rerun with `ROTATE=sealing` before any reinstall.
- It prints the lines to commit through a PR: `sealingCertSha256` and each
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
- `verify-escrow` reads every `*.p12` of the environment, decrypts in memory,
  checks key against certificate and compares each fingerprint with the
  committed `sealingCertSha256`. A bundle that cannot be opened or
  mismatches prints `<bundle name>: cannot open (wrong passphrase or file)`
  and the run continues. It passes (exit 0) if any bundle matches and exits 1
  otherwise. A placeholder or absent value fails as "not yet committed".
- `check` reads names and environment metadata through the API (never
  values). It fails on a missing name, a WireGuard name of another stack, a
  bootstrap name at repository or organization level, an environment without
  a required reviewer, and a reviewer that is not a User
  named Kravalg or dmytrocraft.

## Environment protection

`check` requires a `required_reviewers` rule with at least one reviewer, every
reviewer drawn only from Kravalg and dmytrocraft (the rule `contabo-pulumi.yml`
enforces). The owner decided (2026-12-20) to keep the current environment
settings, because `/pulumi ... up` deploys from the PR branch and a main-only
deployment branch policy would block it. A deployment branch policy,
`prevent_self_review` and no administrator bypass are an optional future
hardening follow-up, not a requirement of `check`. Run
`make cluster-secrets-check ENV=all` after the secrets are stored.

## etcd S3 key and R2 tokens (bootstrap project)

The bootstrap project (`pulumi/state-backend`) writes `K3S_ETCD_S3_ACCESS_KEY_ID`,
`K3S_ETCD_S3_SECRET_ACCESS_KEY`, `CLOUDFLARE_R2_ADMIN_TOKEN` and
`CLOUDFLARE_CLUSTERS_ADMIN_TOKEN` into the environments and the organization secret `CLOUDFLARE_R2_READ_TOKEN`; see
`docs/r2-buckets.md`. The owner sets nothing by hand. After that apply,
`make cluster-secrets-check ENV=all` confirms the names are present.

## Values fetched at reinstall time

The Cloudflare Tunnel connector tokens are not GitHub secrets and are not in
this contract. When the stack's `zeroTrust.enabled` is true, the reinstall
helper fetches them from the Cloudflare API with
`CLOUDFLARE_CLUSTERS_ADMIN_TOKEN`: the node's host tunnel token, and for an
`init` node also the ingress tunnel token. They go only into the per-node
bootstrap object. Rotation: refresh the tunnel token in Cloudflare, then
reinstall the node (host token) or the init node (ingress token); see
`docs/cloudflare-access.md`.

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
| H1 Contabo account and API credentials (organization secrets above) | Kravalg | 2026-12-17 |
| H2 Cloudflare account and API token (R2) | Kravalg | 2026-12-17 |
| H3 State backend passphrase and token per `docs/state-backend.md` | Kravalg | 2026-12-20 |
| `generate` test and prod, escrow copies stored offline | Kravalg | to be recorded by the owner |
| Argo CD GitHub App created and installed | Kravalg | to be recorded by the owner |
| bootstrap project applied (etcd and R2 tokens written, `docs/r2-buckets.md`) | Kravalg | to be recorded by the owner |

## Custody record

The owner is the only custodian
([decision and its risk](../specs/issue-307-k8s-native-platform/owner-decisions.md#one-custodian)):
two offline copies of the escrow bundle in two different places, and the
passphrase apart from both. Fill one row per sealing key. The owner
compares the fingerprint printed by `verify-escrow` with the committed
`sealingCertSha256` before signing.

| Environment | Fingerprint (SHA-256 of the certificate DER) | Custodian | Place of copy 1 | Place of copy 2 | Date | Owner |
| --- | --- | --- | --- | --- | --- | --- |
| test | to be recorded by the owner | to be recorded | to be recorded | to be recorded | to be recorded by the owner | Kravalg |
| prod | `4fcad2cbace24bd18f27ef9e1c6a0c69ae8615815833288c567d11719abecaeb` | Kravalg | none: the owner decided to stay the only custodian for now | encrypted file in the password manager of the owner; an offline copy is still to be made | 2026-12-27 | Kravalg |

A third copy in R2 opens with the key of the custodian: [Custody](custody.md) (S39.9).

## Rotation

See the contract table. After rotating a WireGuard key, commit the new
`wireguardPublicKey` through a PR, and reinstall (or re-render `wg0` on)
every peer node of the same stack: rotating one node's WireGuard key needs the
new public key committed AND a reinstall of every peer, because each peer's
`wg0.conf` embeds it. After rotating the sealing pair, commit the
new `sealingCertSha256`, store a new custody row and re-seal every
SealedSecret ([how](platform-tree.md#switch-on-order)). Rotation of the k3s token takes effect on the next reinstall of
every node.

## The passphrase is lost

The offline bundle of a sealing key is useless without its passphrase, but GitHub still holds the key while the environments
`contabo-test` and `contabo-prod` exist. Make new bundles from it. Neither the key nor a server changes.

The workflow **Sealing Key Recovery** did this once, on 27 December 2026, and is removed again. Take it back from commit
`51d0484c4` by pull request, together with a new public key.

1. The owner makes a key of [age](https://github.com/FiloSottile/age) on an own computer, stores it, and commits only its public
   half as `pulumi/clusters/recovery-recipient.txt` by pull request. Before the merge the owner compares that line with the own
   key: **whoever holds the other half can read every sealed Secret.**
2. The owner starts **Sealing Key Recovery** on `main` and approves both environments. Approve only the own run, on the branch
   `main` and the merged commit: a run of another branch can hold changed steps, and only this approval stops it. Each job checks the key against
   `sealingCertSha256`, encrypts it to that public key and keeps the file for one day. This repository is public, so others can
   download the file too, but only the key of the owner opens it.
3. Download both files, and write each one as a new bundle with a new passphrase of at least 16 characters:

   ```bash
   uv run python scripts/custody.py escrow-import --environment test --file sealing-test.age --identity <key file> --escrow-dir <private folder>
   ```

4. Check them with `make cluster-secrets-verify-escrow`, and store the passphrase apart from the bundles **before** anything else.
5. Delete both artifacts and the key of step 1, then remove the workflow and the public key by pull request.

## Deferred

Not claimed here:

- the live grant review of the Cloudflare token, the unseal after a rebuild and the strict-scope check (S1.13). The e2e proves
  the scope and that a new controller unseals again
  [with a throwaway key](platform-tree.md#what-the-e2e-proves), but no rebuild;
- the custody dates and fingerprints;
- that test and prod values actually differ: `check` sees names only and the
  generator creates fresh values per run;
- that the GitHub secret equals the offline copy: `verify-escrow` compares the
  offline copy with the committed `sealingCertSha256`, and #794 RI010
  compares the GitHub certificate with that fingerprint, so equality holds by
  transitivity once both pass;
- first boot refusing a wrong fingerprint (#794).
