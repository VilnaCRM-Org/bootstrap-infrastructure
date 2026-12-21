# Brief: cluster secrets (S1.4 #385, S1.9 #390)

Goal: unblock the first k3s reinstall of PR #794 (S1.8). That PR refuses the
reinstall (finding RI008/RI010) until the GitHub Environments `contabo-test`
and `contabo-prod` hold the bootstrap secrets and the stack files hold the
public WireGuard keys and the sealing key fingerprint.

Scope:

- A secrets contract: every name, its scope (environment or organization),
  its source, its rotation and the custody record.
- An owner-run Make target plus a Python helper that generates the k3s token,
  the WireGuard keypairs and the sealing keypair, stores them straight into
  GitHub with `gh secret set --env`, and prints only public keys and
  fingerprints.
- A names-only check that fails when a required secret is missing or a
  bootstrap name exists at the wrong scope.
- Docs, including the Argo CD GitHub App setup steps.

Out of scope (follow-ups): the live Cloudflare token grant review and the
Pulumi state-export scan of S1.4, and the unseal and strict-scope checks of
S1.9 (they need the rebuilt cluster of S1.13).

Hard rules: agents never generate, read, print or store a real secret value.
The owner runs the generator. No key in the repository.
