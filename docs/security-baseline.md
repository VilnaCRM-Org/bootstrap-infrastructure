# Security Baseline

This page lists the security controls that exist today, and the rules for new code.

## Threat model

- a secret gets out through a log, a file or a local tool
- a changed package, image or Action brings foreign code
- a workflow token may do more than its job needs
- a change of a server or a cluster goes past review
- a tenant in the cluster reaches the secrets or the traffic of another one

## Images and downloads

- The base image is pinned by digest. Pulumi, `uv`, Bats and the other tools are
  checked with SHA-256.
- The development image holds no credential and no cloud CLI. Compose mounts only the
  repository.
- Service images are signed. The cluster accepts an image only by digest, and the
  promotion checks the signature again. See [Service release](service-release.md).
- Charts and add-ons are pinned in `platform/versions.yaml`. See
  [Platform versions](platform-versions.md).

## GitHub Actions

- Actions are pinned to full commit SHAs. Each workflow has minimal `permissions`, a
  concurrency group and a time limit, and checks out with `persist-credentials: false`.
- `workflow_dispatch` works only for the accounts in
  [dispatch guards](dispatch-guards.md).
- Pull requests of forks get no secret.
- An apply waits for a reviewer of its environment. Its job checks that the rule is
  still there before it reads a secret.
- Gitleaks, `pip-audit`, Bandit, CodeQL and Dependency Review run on each pull request.

## Servers and clusters

- The [pre-apply guard](ci-guardrails.md#the-pre-apply-guard) refuses plans that
  delete, replace, reinstall or open a server.
- Pulumi state is encrypted and lies in a private R2 bucket with a daily backup. See
  [State backend](state-backend.md).
- Nobody reaches the Kubernetes API from the internet. Admins go through
  [Cloudflare Access](cloudflare-access.md).
- Each tenant has its own namespaces, Argo CD project, quota and network policies. See
  [Platform tenancy](platform-tenancy.md) and [Admission policies](admission-policies.md).
- Secrets come into the cluster as sealed secrets. See
  [Cluster secrets](cluster-secrets.md).

## Secrets

- Never print, copy or commit a secret. `AGENTS.md` has the full rules, also for AI
  agents.
- `.env` is for local values, is ignored by Git and gets owner-only rights.
  `.env.empty` is the committed fallback without values.
- [GitHub Actions secrets and variables](github-actions-secrets.md) lists each secret,
  its place and its only readers.

## Rules for new code

1. Pin and verify each new download.
2. Give a new workflow `permissions`, `concurrency` and `timeout-minutes`. Start with
   `contents: read`.
3. Keep each secret in the environment of its one job, not at repository level.
4. Add a new resource type to the pre-apply guard, with a refused preview.
5. Write a new secret into the list above, and extend the structural tests.
