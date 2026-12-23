# Infrastructure Template Documentation

We follow a docs-as-code workflow: every guide lives alongside the source and evolves through pull requests. Update or add files in this folder whenever you change the infrastructure template so future readers stay aligned with the repository.

## Contents

- [Quick Start](#quick-start)
- [Local Tooling](#local-tooling)
- [Development](#development)
- [Python Tooling](#python-tooling)
- [CI/CD and Secrets](#cicd-and-secrets)
- [CI Quality Gates](#ci-quality-gates)
- [CI Guardrails](#ci-guardrails)
- [CI Architecture](#ci-architecture)
- [Cost, Performance, and Sustainability](#cost-performance-and-sustainability)
- [Pulumi Guardrails](#pulumi-guardrails)
- [Security Baseline](#security-baseline)
- [Project Structure](#project-structure)
- [Testing and Validation](#testing-and-validation)
- [Kubernetes Platform](#kubernetes-platform)
- [SRE Operations](#sre-operations)
- [Detailed Test Matrix](#detailed-test-matrix)
- [Repository Synchronization](#repository-synchronization)
- [Security](#security)
- [Contributing](#contributing)
- [Sponsorship](#sponsorship)
- [Documentation Workflow](#documentation-workflow)
- [Privileged Operator Project](#privileged-operator-project)

## Quick Start

1. **Use this template** or clone the repository locally.
2. Install [Docker](https://docs.docker.com/engine/install/) and [Docker Compose](https://docs.docker.com/compose/install/)
   (Docker Compose CLI 2.24.0+ is required because `docker-compose.yml` uses
   `env_file.required`).
3. (Optional) Install the [Pulumi CLI](https://www.pulumi.com/docs/install/) if you plan to run commands outside the container.
4. Launch the local environment:

   ```bash
   make start
   ```

5. Authenticate through an approved short-lived AWS profile, verify the account with `aws sts get-caller-identity`, and follow the [CI cutover manual](aws-secrets-manager-ci-cutover.md).
6. Run a preview from inside the container to validate infrastructure changes:

   ```bash
   make pulumi-preview
   ```

That is all you need to begin iterating on the sample AWS instance or adapting the stack to your own infrastructure.

## Local Tooling

`make help` prints the available tasks. Most common targets:

```text
all               Display help (default goal).
build             Build the Pulumi development image used by local and CI checks.
ci                Run the full local battery, including mutation, which never runs on GitHub.
ci-pr             Run the full PR battery locally (GitHub splits it into jobs); mutation excluded.
doctor            Check local prerequisites and effective paths without printing secrets.
help              Print the available make targets.
nightly-quality   Run the scheduled quality-report battery locally.
report-quality    Generate the scheduled maintainability, dead-code, docstring, and SBOM reports.
report-sbom       Generate a CycloneDX SBOM for the synced Python environment.
verify-well-architected-questions  Compare question evidence with AWS public docs.
report-well-architected-closeout  Render a non-secret owner/admin closeout handoff and audit.
report-dependabot-exception  Render a non-secret Dependabot exception review from collector evidence.
report-alert-route-observation  Render a monthly alert-route observation from collector evidence.
report-security-account-attestation  Render a non-secret security account attestation from collector evidence.
report-production-dr-owner-evidence  Render non-secret production DR owner evidence from collector evidence.
start             Initialize and start the Pulumi development environment.
pulumi-preview    Preview infrastructure changes with the policy pack enforced.
pulumi-plan       Save infrastructure changes for review with the policy pack enforced.
pulumi-up-plan    Apply the exact reviewed saved plan.
pulumi-refresh    Sync the Pulumi stack with live cloud resources.
pulumi-destroy    Tear down the stack (irreversible; use with caution).
sh                Open a shell inside the Pulumi container.
down              Stop the Docker Compose environment.
test              Run the aggregate structural, policy, quality, repo-hygiene, unit, integration, coverage, and CLI battery.
test-coverage     Combined 100% branch-coverage gate after unit, integration, and policy suites.
test-crossguard   Alias for the Pulumi CrossGuard policy-pack suite.
test-pulumi       Structural validation for manifests, workflows, and supply-chain guards.
test-repository-catalogs  Validate repository catalog JSON against schema and loader rules.
test-repository-fanout  Estimate repository catalog resource fanout against thresholds.
test-policy       Pulumi policy-pack tests and guardrail coverage.
test-quality      Blocking Python quality, maintainability, architecture, and dependency checks.
test-repo-hygiene Workflow, YAML, and Dockerfile linting.
test-ruff         Ruff lint and format drift checks.
test-ty           Ty static typing diagnostics for the Pulumi and policy layers.
test-unit         Pulumi component tests with mocks.
test-integration  Pulumi Automation smoke tests with a local backend.
test-mutation     Mutation analysis of the component layer.
test-cli          Bats-based checks for the Makefile interface.
clean             Remove Docker Compose artifacts and Python build caches.
```

## Development

We recommend editing the project through the Docker workspace so IDEs can reuse
the interpreter that already ships with the repository (Pulumi CLI, Python SDKs,
uv, Ruff, Ty).

- [PyCharm autocomplete guide](pycharm-autocomplete.md) — shows how to attach
  PyCharm to the Docker Compose interpreter or create a local virtualenv
  fallback.
- `docker compose up --build -d` launches the workspace; `docker compose down`
  stops it.

## Python Tooling

The repository now uses `uv` for locking, syncing, and command execution, with
Ruff and Ty as fast Rust-based quality gates.

- The Docker workspace keeps its `uv` environment outside the bind-mounted
  workspace so host mounts cannot replace the interpreter seen by Pulumi
  (see `docker-compose.yml` for the canonical workspace layout).
- If you want a local virtual environment outside Docker, seed it once before
  syncing:

  ```bash
  export UV_PROJECT_ENVIRONMENT="${HOME}/.venvs/bootstrap-infrastructure"
  uv venv --seed "${UV_PROJECT_ENVIRONMENT}"
  uv sync --all-groups
  ```

- The detailed workflow and rationale live in
  [uv and Rust-native Python tooling](uv-rust-python-tooling-plan.md).

## CI/CD and Secrets

CI checks run inside the Docker workspace and are grouped by trigger profile. Required check names are job names, so they do not change when a job moves between files:

- `pr-checks.yml` ("PR Checks") runs on every push of a pull request and on `main`. It holds one shared `Detect changes` job and the fast jobs: Pulumi structural, unit and policy tests, the Python quality gates (Ruff, Ty, maintainability, architecture, dependency hygiene, coverage), security scans (secrets, Bandit, dependency audit/review, Actionlint, Yamllint, Hadolint), the Integration suite, the Bats CLI suite, the platform tree, library chart and platform versions checks, and `dev_image`, which primes the cached dev image.
- `pr-heavy.yml` ("PR Heavy Suites") holds Local Battery (`make ci-guardrails`, the preview guardrails) and the Argo CD e2e matrix, which runs only when a path it tests changes. Mutation testing is not part of GitHub CI: run `make ci` locally. It also runs on `ready_for_review` and defers draft PRs (see [CI architecture](ci-architecture.md)).
- `nightly-quality.yml` publishes maintainability, dead-code, docstring, and SBOM reports.
- `canary-e2e.yml` runs the measured canary of the website on k3d nightly and by `workflow_dispatch`, about an hour, never on pull requests (see [Canary run](platform-tree.md#canary-run)).
- `k8s-edge-spike.yml` runs the informational k3d edge harness on the host nightly and by `workflow_dispatch`, never on pull requests; a failed nightly run opens an issue through `nightly-failure-alert.yml`; it is not a required check (see [k3d edge harness](edge-spike.md)).

These checks do not require AWS or Pulumi credentials by default. They use
concurrency groups, bounded job timeouts, pinned actions, and a shared
`make start` bootstrap path so local and GitHub-hosted
validation stay aligned.

AWS Secrets Manager stores account-local CI configuration in the fixed suffixes
`test-pr`, `test`, `prod-preview`, and `prod`. Independently pinned repository
variables `AWS_TEST_ACCOUNT_ID` and `AWS_PROD_ACCOUNT_ID` are validated before
configuration-role assumption; all returned role/backend/KMS values must agree.
The protected `test`, `test-preview`, `prod-preview`, `prod`, `governance`,
`governance-preview`, and `operations-alert-reconcile` environments remain in use.
Configuration suffixes do not replace approval or main-only branch restrictions.
Historically, the trusted main controller validated original comments, current
permissions, scope, fresh PR head and verified same-head deployment evidence;
that controller was removed with the AWS workflows. No apply/drift role
fallback is permitted.

See the [AWS Secrets Manager CI cutover manual](aws-secrets-manager-ci-cutover.md)
and [alert routing evidence](alert-routing-evidence.md) for secret-safe setup,
protected cleanup and operations-alert reconciliation.
The AWS PR-comment deployment path (`/pulumi test plan`, `/pulumi test up`,
`/pulumi prod plan`, and `/pulumi prod up`) is retired: its workflows were
deleted with AWS and no comment starts an AWS deployment. `plan` no longer
exists as a command. A separate, narrower path remains for the Contabo hosting
stack (issue 749, `.github/workflows/contabo-pr-commands.yml`): an eligible
maintainer can still request `/pulumi test|prod preview` or `up` on a pull
request, and it touches only `pulumi/clusters` and the R2 state backend, never
an AWS account. See `docs/contabo-provider.md`. The R2 buckets, their locks
and the scoped Cloudflare tokens are described in the
[R2 buckets runbook](r2-buckets.md).

Cluster bootstrap secrets (k3s token, WireGuard and sealing keys, Argo CD GitHub App), their owner commands and the custody record are in [Cluster secrets](cluster-secrets.md).

The Cloudflare Tunnel, the Access policies for admin `kubectl`, the in-cluster
ingress connector and the Contabo VNC break-glass runbook are in
[Cloudflare Tunnel and Access](cloudflare-access.md).
The order of all steps up to the first serve in prod is in [Website launch](website-launch.md), the human steps and the cost in the [M-WEB record](m-web-record.md), the evidence and the open steps of its stories in the [closing record](m-web-closing.md), the [release drills](release-drills.md) and the [prod record](website-prod-record.md) after it. [Automatic releases](automatic-releases.md) has the settings for releases without a person.

The signature check of images in the cluster (prepared, off) is in [Image signatures](image-signatures.md), the check without internet access in [Offline signatures](offline-signatures.md).
The installation for a client is in [Client install](client-install.md), with runbooks for [etcd](runbooks/etcd-restore.md) and the [sealing key](runbooks/sealing-key.md). See also [Rolling restart under load](rolling-restart.md) and [Template sync](template-sync.md).

The zone settings (Always Use HTTPS, TLS 1.2 floor), the Free managed WAF
ruleset and the read-only probe are in
[Cloudflare edge TLS](cloudflare-edge-tls.md).

## CI Quality Gates

Use the [CI quality gates guide](ci-quality-gates.md) for blocking thresholds,
architecture contracts, dependency hygiene, repo-hygiene checks, and scheduled
maintainability monitoring.

## CI Guardrails

Use the [CI guardrails guide](ci-guardrails.md) for the PR-blocking preview,
destructive diff, IAM validation, secret scanning, dependency audit, CodeQL,
nightly drift/Scorecard contracts, production approval boundaries, sanitized
evidence, and OIDC role expectations.

## CI Architecture

Use the dedicated [CI architecture guide](ci-architecture.md) when you need the
workflow matrix, local-to-GitHub mapping, or the checklist for adding a new CI
job safely.

## Cost, Performance, and Sustainability

Use the [cost, performance, and sustainability guide](cost-performance-sustainability.md)
for repository catalog fanout, preview cost proxy evidence, and review
expectations before durable AWS resources are applied.
Use the [2026-05-09 FinOps review](finops-review-2026-05-09.md) for the current
budget, anomaly, active cost allocation tag, monthly cost, and data transfer
evidence.
Use the [performance operating evidence](performance-operating-evidence.md) for
resource-selection, storage, region, network, and fanout ADRs.
Use the [workload applicability evidence](workload-applicability-evidence.md)
for the no-VPC, no-public-endpoint, dependency, and no-idle-compute record.
Use the [data protection and recovery evidence](data-protection-recovery-evidence.md)
for at-rest protection, Vault Lock/Object Lock posture, restore runbooks, and
backup review cadence.
Use the [2026-05-09 incident and DR drill evidence](incident-drill-evidence-2026-05-09.md)
for the current metadata-only scenario drill, replication samples, and
degraded-mode decisions.
Use the [2026-05-09 operating review](operating-review-2026-05-09.md) for the
current KPI observations, demand review, service review, cost-of-effort notes,
and sustainability governance record.
Use the [region sustainability evidence](region-sustainability-evidence.md) for
the primary/replica region decision matrix and exception gates.
Use the [fault isolation evidence](fault-isolation-evidence.md) for
per-repository state, KMS, IAM, OIDC, and environment boundary tests.
Use the [alert routing evidence](alert-routing-evidence.md) for the current
EventBridge/SNS/SQS inventory, route-test evidence, monthly observation
command, and alert fallback rules.
Use the [compute runner evidence](compute-runner-evidence.md) for the optional
ECR runner repository posture and future-image SEC6 gate.

## Well-Architected Evidence

Use the [Well-Architected operating evidence register](well-architected-operating-evidence.md)
for the current owner registry, KPI cadence, runbooks, decision matrices, and
fallback actions that support repository-owned Well-Architected score evidence.

## Security Baseline

Use the [security baseline](security-baseline.md) for the template's enforced
controls, extension checklist, and guidance on secrets, token scope, and
supply-chain hygiene.

## Pulumi Guardrails

Use the [Pulumi guardrails guide](pulumi-guardrails.md) for the runtime
identifier rules, policy-pack guardrails, and the local/CI commands that keep
them enforced.

## Project Structure

- `pulumi/__main__.py` – Minimal Pulumi program that exports environment metadata and tags.
- `docker-compose.yml` – Local development environment with Pulumi tooling baked in.
- `Makefile` – Convenience commands for preview, testing, and container management.
- `.github/workflows` – Automation for CI checks, releases, and template synchronization.

## Testing and Validation

Continuous integration runs automatically on every pull request. You can also validate locally:

- Start with `make doctor` if you need a quick sanity check of Docker, Compose, and the effective env file.
- Use the focused suites when you only need one slice: `make build`, `make test-pulumi`, `make test-repository-fanout`, `make test-policy`, `make test-crossguard`, `make test-quality`, `make test-repo-hygiene`, `make test-unit`, `make test-integration`, `make test-coverage`, `make test-mutation`, `make test-cli`, `make test-security`, `make test-guardrails`.
- Use `make test-policy` when you are changing guardrails or adding new AWS resource types that should be covered by the policy pack.
- `make test-mutation` intentionally uses the focused `pulumi/app` unit-test surface by default so the local mutation run stays fast; override `MUTATION_TEST_TARGETS` or `MUTATION_TESTS_DIR` only when you explicitly need a broader, slower mutation run.
- `make pulumi-preview` and `make pulumi-up-plan` sync the shared `uv` environment if needed, refresh `policy/.venv`, and then run Pulumi with the repository policy pack enabled.
- Run `make test` to execute the faster structural, policy, quality, repo-hygiene, unit, integration, coverage, and CLI checks together after a prerequisite sanity check.
- Use `make ci-pr` to run the whole non-mutation pull-request battery locally (GitHub splits it into jobs), including the prerequisite check, image build, security scans, preview generation, and policy suite.
- Execute `make ci` to run the full local battery, which adds mutation (never run on GitHub), including the prerequisite check, image build, and mutation suite.
- Run `make report-quality` or `make nightly-quality` when you want the scheduled maintainability, dead-code, docstring, and SBOM reports locally.
- If Pulumi plugin downloads hit GitHub rate limits locally, pass
  `GITHUB_TOKEN="$(gh auth token)"` explicitly to the preview-oriented target
  you are running instead of exporting it globally.
- `make pulumi-preview` to review planned resources before applying.
- `make pulumi-up-plan` followed by `pulumi stack output` to inspect applied results.
- GitHub Actions runs the targets of `make ci-pr` as separate jobs; the `Local Battery` job of `pr-heavy.yml` runs only the preview guardrails (`make ci-guardrails`). Mutation runs only locally through `make ci`.
- The security jobs of `PR Checks` expose their focused Make entrypoints as dedicated CI checks.

## Kubernetes Platform

- [Platform versions](platform-versions.md) describes `platform/versions.yaml`,
  the pin rules and `make test-platform-versions`.
- [Platform tenancy](platform-tenancy.md) describes the tenant catalog, the
  namespace chart, egress classes and labels, the tenant AppProjects and
  `make test-platform-tenancy`.
- [Observability](observability.md) describes the metrics store, where request
  metrics come from and how to enable it.
- [Platform tree](platform-tree.md) describes `platform/`, the Argo CD core
  app-of-apps, the first-boot bootstrap contract, `make test-platform-tree`,
  `make test-platform-cluster CLUSTER=k3d|kind|canary` and the Argo CD bump steps.
- [Edge](edge.md) describes the Traefik edge behind the tunnel: the Gateway for
  routes, exposure modes, the hostPort policy and the enable order.
- [Switching on prod](prod-switch-on.md) is the ordered list of the platform switches for prod.
- [CRM launch](crm-launch.md) is the order of all steps for the second service, `crm`, with the way back.
- [Holding page](holding-page.md) describes the `holding-page` add-on (S39.12),
  its enabling condition and the hand-over to the website route;
  [time to first serve](time-to-first-serve.md) is the measurement record.
- [Status page](status-page.md) describes the read-only text report about the test
  cluster behind Cloudflare Access: its rights, what it warns about and the
  enable order. It is on in test, and prod refuses it.
- [k3s node bootstrap](k3s-node-bootstrap.md) is the runbook for the pinned k3s
  install through cloud-init and the reviewed per-node reinstall of the Contabo
  nodes (prerequisites, rollout order, verification and recovery).

## SRE Operations

Use the [SRE operations guide](sre-operations.md) for preview/apply/refresh
flows, stack strategy, replica-region migration, safe AWS metadata validation,
production approval checks, failure triage, release hygiene, and cleanup
guidance.

## Detailed Test Matrix

Use the dedicated [testing guide](testing.md) when you need to know exactly what each suite covers or which local command maps to which CI workflow.

## Repository Synchronization

This template feeds other VilnaCRM infrastructure projects through [`actions-template-sync`](https://github.com/AndreasAugustin/actions-template-sync). For authentication guidance, see the [Template Sync secrets](github-actions-secrets.md#template-sync-secrets).

Remember to grant least privilege, rotate secrets regularly, and monitor workflow logs.

## Security

Report security issues responsibly to the maintainers. Consult [`SECURITY.md`](../SECURITY.md) and the repository’s [security advisories](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/security).

## Contributing

Bug reports, feature requests, and pull requests are welcome via the [issue tracker](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues). Documentation updates are highly appreciated—edit the files under `docs/` so improvements travel with the code.

## Sponsorship

Development time and resources for this repository are provided by [VilnaCRM](https://vilnacrm.com/), the free and open-source CRM system.

Donations are very welcome, whether in beer 🍺, T-shirts 👕, or cold, hard cash 💰. Sponsorship through GitHub is a simple and convenient way to say "thank you" to maintainers and contributors – just click the "Sponsor" button [on the project page](https://github.com/VilnaCRM-Org/bootstrap-infrastructure). If your company uses this template, consider taking part in the VilnaCRM's enterprise support program.

## Documentation Workflow

1. Add or edit Markdown inside `docs/`.
2. Cross-link the new material from `README.md` or other docs so it is discoverable.
3. Include documentation updates in the same PR as related code changes whenever possible.
4. Keep `AGENTS.md` aligned with any workflow or secret-handling changes that affect coding agents.

You can organize content as it grows by creating subdirectories (e.g., `docs/pulumi/`).


## Privileged operator project

See the [GitHub CI bootstrap operator guide](github-ci-bootstrap-stack.md) for
account and repository pins, protected ownership, provider continuity, saved-plan
replay and the distinction between operator receipts and (retired) comment deployments.

The delegated governance program and service scaffold inputs are included.
Generate the complete dependency closure with
[`scripts/scaffold_infrastructure_repository.py`](../scripts/scaffold_infrastructure_repository.py).
See [the governance runbook](governance-stack.md); real workload capability and
current-head deployment/manual acceptance remain separate prerequisites.
