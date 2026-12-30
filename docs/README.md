# Infrastructure Documentation

We follow a docs-as-code workflow: every guide lives alongside the source and evolves through pull requests. Update or add files in this folder whenever you change the infrastructure so future readers stay aligned with the repository.

## Contents

- [Quick Start](#quick-start)
- [Local Tooling](#local-tooling)
- [Development](#development)
- [Python Tooling](#python-tooling)
- [CI/CD and Secrets](#cicd-and-secrets)
- [CI Quality Gates](#ci-quality-gates)
- [CI Guardrails](#ci-guardrails)
- [CI Architecture](#ci-architecture)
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

## Quick Start

1. Clone the repository.
2. Install [Docker](https://docs.docker.com/engine/install/) and [Docker Compose](https://docs.docker.com/compose/install/)
   (Docker Compose CLI 2.24.0+ is required because `docker-compose.yml` uses
   `env_file.required`).
3. Launch the local environment:

   ```bash
   make start
   ```

4. Run the tests:

   ```bash
   make test
   ```

No cloud credential is needed. A change of a server goes through a pull request comment, see
[Contabo provider](contabo-provider.md).

## Local Tooling

`make help` prints the available tasks. Most common targets:

```text
all               Display help (default goal).
build             Build the development image used by local and CI checks.
ci                Run the full local battery, including mutation, which never runs on GitHub.
ci-pr             Run the full PR battery locally (GitHub splits it into jobs); mutation excluded.
clean             Remove Docker Compose artifacts and Python caches.
doctor            Check local prerequisites and effective paths without printing secrets.
down              Stop the Docker Compose environment.
report-quality    Generate the scheduled maintainability, dead-code, docstring, and SBOM reports.
sh                Open a shell inside the container.
start             Prepare the workspace and start the development environment.
test              Run the structural, policy, quality, repo-hygiene, unit, coverage, and CLI tests.
test-cli          Bats checks of the Make targets.
test-coverage     Combined 100% branch coverage after the unit and policy suites.
test-guardrails   Run the pre-apply guard offline on good and bad previews.
test-mutation     Mutation tests of the promotion gates.
test-policy       Tests of the pre-apply guard at 100% line coverage.
test-pulumi       Structural checks of workflows, Makefile, project files and links.
test-quality      Python quality, maintainability, architecture, and dependency checks.
test-repo-hygiene Workflow, YAML, and Dockerfile linting.
test-unit         Unit tests of the scripts and the Pulumi programs.
```

## Development

We recommend editing the project through the Docker workspace so IDEs can reuse
the interpreter that already ships with the repository (Pulumi CLI, uv, Ruff,
Ty).

- [PyCharm autocomplete guide](pycharm-autocomplete.md) — shows how to attach
  PyCharm to the Docker Compose interpreter or create a local virtualenv
  fallback.
- `docker compose up --build -d` launches the workspace; `docker compose down`
  stops it.

## Python Tooling

The repository now uses `uv` for locking, syncing, and command execution, with
Ruff and Ty as fast Rust-based quality gates.

- The Docker workspace keeps its `uv` environment outside the bind-mounted
  workspace so host mounts cannot replace the interpreter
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

- `pr-checks.yml` ("PR Checks") runs on every push of a pull request. It holds one shared `Detect changes` job and the fast jobs: unit, policy and coverage; Python static checks (structural, Ruff, Ty, maintainability, architecture, dependency hygiene); security scans (secrets, dependency audit, Bandit) and Dependency Review; workflow and file lint (Actionlint, Yamllint, Hadolint); the Bats CLI suite; platform checks and the library chart.
- `dev-image-cache.yml` ("Main Push") primes the cached dev image on a push to `main` and scans every commit of the push with Gitleaks.
- `pr-heavy.yml` ("PR Heavy Suites") holds Local Battery (`make ci-guardrails`, the offline run of the pre-apply guard) and the Argo CD e2e: on k3d for a pull request, when a path it tests changes (`nightly-clusters.yml` runs it on kind). Mutation testing is not part of GitHub CI: run `make ci` locally. It also runs on `ready_for_review` and defers draft PRs (see [CI architecture](ci-architecture.md)).
- `nightly-quality.yml` publishes maintainability, dead-code, docstring, and SBOM reports.
- `canary-e2e.yml` runs the measured canary of the website on k3d nightly and by `workflow_dispatch`, about an hour, never on pull requests (see [Canary run](platform-tree.md#canary-run)).
- `k8s-edge-spike.yml` runs the informational k3d edge harness on the host nightly and by `workflow_dispatch`, never on pull requests; a failed nightly run opens an issue through `nightly-failure-alert.yml`; it is not a required check (see [k3d edge harness](edge-spike.md)).

These checks need no cloud credential. They use
concurrency groups, bounded job timeouts, pinned actions, and a shared
`make start` bootstrap path so local and GitHub-hosted
validation stay aligned.

The secrets of the workflows are in
[GitHub Actions secrets and variables](github-actions-secrets.md). A maintainer changes the
Contabo servers with `/pulumi test|prod preview` or `up` in a pull request. The commands touch
only `pulumi/clusters`. See [Contabo provider](contabo-provider.md). The R2 buckets, their locks
and the scoped Cloudflare tokens are described in the
[R2 buckets runbook](r2-buckets.md).

Recovery: [Locked copy of the backups](backup-copy.md), [Custody of state and sealing keys](custody.md) and the ordered list of
[Live drills](runbooks/live-drills.md). Accounts: [Account baseline](account-baseline.md) and [First-week acceptance](runbooks/first-week-acceptance.md)
of the servers. Mail: [Mail relay](mail-relay.md).

Cluster bootstrap secrets (k3s token, WireGuard and sealing keys, Argo CD GitHub App), their owner commands and the custody record are in [Cluster secrets](cluster-secrets.md).

The Cloudflare Tunnel, the Access policies for admin `kubectl`, the in-cluster
ingress connector and the Contabo VNC break-glass runbook are in
[Cloudflare Tunnel and Access](cloudflare-access.md).
What the owner and AI agents may read in a cluster, and the emergency access with `kubectl`, is in [Looking into the clusters](kube-access.md).
The order of all steps up to the first serve in prod is in [Website launch](website-launch.md), the human steps and the cost in the [M-WEB record](m-web-record.md), the evidence and the open steps of its stories in the [closing record](m-web-closing.md), the [release drills](release-drills.md) and the [prod record](website-prod-record.md) after it. [Automatic releases](automatic-releases.md) has the settings for releases without a person, and [Test gates](test-gates.md) the gates that are still off.

The signature check of images in the cluster (prepared, off) is in [Image signatures](image-signatures.md), the check without internet access in [Offline signatures](offline-signatures.md).
The installation for a client is in [Client install](client-install.md), with runbooks for [etcd](runbooks/etcd-restore.md) and the [sealing key](runbooks/sealing-key.md). The runbooks for PostgreSQL are [restore](runbooks/postgres-restore.md), [weekly drill](runbooks/postgres-restore-drill.md) and [upgrade](runbooks/postgres-upgrade.md). See also [Rolling restart under load](rolling-restart.md) and [Template sync](template-sync.md).

The zone settings (Always Use HTTPS, TLS 1.2 floor), the Free managed WAF
ruleset and the read-only probe are in
[Cloudflare edge TLS](cloudflare-edge-tls.md).

## CI Quality Gates

Use the [CI quality gates guide](ci-quality-gates.md) for blocking thresholds,
architecture contracts, dependency hygiene, repo-hygiene checks, and scheduled
maintainability monitoring.

## CI Guardrails

Use the [CI guardrails guide](ci-guardrails.md) for the pre-apply guard, the approvals
before an apply and the gates before a release reaches prod.

## CI Architecture

Use the dedicated [CI architecture guide](ci-architecture.md) when you need the
workflow matrix, local-to-GitHub mapping, or the checklist for adding a new CI
job safely.

## Security Baseline

Use the [security baseline](security-baseline.md) for the controls that exist and the
rules for new code.

## Project Structure

- `pulumi/clusters` – The Contabo servers and the Cloudflare edge of the test and the prod cluster.
- `pulumi/state-backend` – The R2 buckets for the Pulumi state.
- `platform/` – What Argo CD installs in the clusters.
- `charts/vilna-service` – The library chart of the services.
- `scripts/` – Guards, platform checks and release automation.
- `docker-compose.yml` – Local development environment.
- `Makefile` – Commands for tests and container management.
- `.github/workflows` – CI checks, deploy workflows, releases, and template synchronization.

## Testing and Validation

Continuous integration runs automatically on every pull request. You can also validate locally:

- Start with `make doctor` if you need a quick sanity check of Docker, Compose, and the effective env file.
- Use one suite when you need one slice; the [testing guide](testing.md) lists them.
- Run `make test` to execute the faster structural, policy, quality, repo-hygiene, unit, coverage, and CLI checks together after a prerequisite sanity check.
- Use `make ci-pr` to run the whole non-mutation pull-request battery locally (GitHub splits it into jobs), including the prerequisite check, image build, security scans, and policy suite.
- Execute `make ci` to run the full local battery, which adds mutation (never run on GitHub), including the prerequisite check, image build, and mutation suite.
- Run `make report-quality` or `make nightly-quality` when you want the scheduled maintainability, dead-code, docstring, and SBOM reports locally.
- GitHub Actions runs the targets of `make ci-pr` as steps of the joined jobs; the `Local Battery` job of `pr-heavy.yml` runs only the guard (`make ci-guardrails`). Mutation runs only locally through `make ci`.
- The `Security scans` job of `PR Checks` runs each focused security Make entrypoint as its own step.

## Kubernetes Platform

- [Local development cluster](local-cluster.md) starts the platform with the website and
  the CRM on your computer (`make stack-up`), and installs a service pull request into a
  throwaway cluster.
- [Platform versions](platform-versions.md) describes `platform/versions.yaml`,
  the pin rules and `make test-platform-versions`.
- [Platform tenancy](platform-tenancy.md) describes the tenant catalog, the
  namespace chart, egress classes and labels, the tenant AppProjects and
  `make test-platform-tenancy`.
- [Kafka](kafka.md) describes the event bus, who owns which topic, the event
  envelope and the drills.
- [Valkey](valkey.md) describes the cache and the notification history.
- [Observability](observability.md) describes the metrics store, where request
  metrics come from, every alert, the dashboards, the memory budget and how to enable it.
- [Alert bridge](alert-bridge.md) turns alerts and restore drills into GitHub issues and a broken
  guardrail into a flag kill, and [Cloudflare audit check](cloudflare-audit.md) reports changes in
  the Cloudflare account. Both are off.
- [Platform guardrails](platform-guardrails.md) describes the gates for RBAC, stateful objects,
  manifests, secret dates, owners and cost, and the reasons they accept.
- [Platform security baseline](platform-security-baseline.md) has the threats, the controls and the
  checklist for a new add-on.
- [Platform tree](platform-tree.md) describes `platform/`, the Argo CD core
  app-of-apps, the first-boot bootstrap contract, `make test-platform-tree`,
  `make test-platform-cluster CLUSTER=k3d|kind|canary` and the Argo CD bump steps.
- [Second CoreDNS pod](cluster-dns.md) describes how prod keeps finding names when a server is lost.
- [Edge](edge.md) describes the Traefik edge behind the tunnel: the Gateway for
  routes, exposure modes, the hostPort policy and the enable order.
- [Edge protection and logs](edge-and-logs.md) describes the country block at Cloudflare,
  the log store and, prepared but off, more Cloudflare rules, access log, archive and API audit log.
- [Phase gates](phase-gates.md) describes the state of each story, the gates of the phases and
  the lists of issues to close.
- [Switching on prod](prod-switch-on.md) is the ordered list of the platform switches for prod.
- [Backend launch](backend-launch.md) lists what the four backend services need, who delivers it,
  whether it fits, and the order in which they are switched on in test. The stores are on in test and prod.
- [CRM launch](crm-launch.md) is the order of all steps for the second service, `crm`, with the way back.
- [Web application firewall of the edge](edge-waf.md) describes Coraza behind Traefik: what it writes, the switch-on in
  detection mode, what must be seen before it blocks, and the way back. It is off.
- [Shadow canary](shadow-canary.md) lets only tests reach a new version before its first
  visitor: the guard, the tokens and the order to switch it on. All of it is off.
- [QA hooks](qa-hooks.md) describes how a QA run reports a fault and stops an experiment, the
  Apps and tokens behind it, synthetic tenants and the rehearsal. All of it is off.
- [Experiments](experiments.md) has the rules for flag files, the kill of an experiment and the
  list of all experiments. All of it is off.
- [Flag events](flag-events.md) describes the way of an evaluation into Kafka and the A/B analysis that ends a harmful
  experiment. All of it is off.
- [In-cluster databases](databases.md) describes PostgreSQL with CloudNativePG: logins, Pooler,
  sizing, backups, the owner steps and the switch-on order. It is on in test and prod.
- [Holding page](holding-page.md) describes the `holding-page` add-on (S39.12),
  its enabling condition and the hand-over to the website route;
  [time to first serve](time-to-first-serve.md) is the measurement record.
- [Feature flags](feature-flags.md) describes the `flags` add-on (issue 331), the GO
  Feature Flag relay: flag files, rollouts, alerts, limits and the switch-on order. It
  is off.
- [Release report](release-report.md) describes the small public file that names the image
  of a service without a public page, for its promotion to prod. In prod its route is still missing.
- [Status page](status-page.md) describes the read-only text report about the test
  cluster behind Cloudflare Access: its rights, what it warns about and the
  enable order. It is on in test, and prod refuses it.
- [Uptime page](uptime-page.md) describes the public Gatus page in the test cluster that asks
  the hosts of prod and test from outside: how to read it, its limits and the enable order.
- [k3s node bootstrap](k3s-node-bootstrap.md) is the runbook for the pinned k3s
  install through cloud-init and the reviewed per-node reinstall of the Contabo
  nodes (prerequisites, rollout order, verification and recovery).
- [Runbooks](runbooks/README.md) is the inventory of what to do after a loss, before an upgrade
  or to grow the cluster, with owners and drill dates; `make test-runbooks` checks it.

- [Age and upgrades of Kubernetes](k3s-upgrades.md) describes the 90-day rule, the record of
  upgrades and the wait between test and prod.
- [Gateway check](gateway-check.md) describes the Job that sends real requests through the API
  gateway to user-service after a release in test.
- [Route registration](route-registration.md) describes how the routes of a service get into
  the API gateway, the contract of the client and how to switch it on. It is off.
- [Promotion of the platform](platform-promotion.md) describes how platform changes could wait
  in test first. It is off, and the owner decides.
- [Platform components](platform-components.md) lists version, licence and language of each component.

## SRE Operations

Use the [SRE operations guide](sre-operations.md) for daily work, the entry to each
runbook when something is wrong, and the local command of each CI check.
The [close-out runbook](close-out.md) says what an owner still removes on GitHub and in the legacy repositories.

## Detailed Test Matrix

Use the dedicated [testing guide](testing.md) when you need to know exactly what each suite covers or which local command maps to which CI workflow.

## Repository Synchronization

Two workflows can copy files from the old `infrastructure-template` with [`actions-template-sync`](https://github.com/AndreasAugustin/actions-template-sync). An owner switches them off in the [close-out](close-out.md#template-sync). For authentication guidance, see [GitHub Actions secrets](github-actions-secrets.md#organisation-github-app-key-issue-370).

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
