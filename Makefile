# Parameters
PROJECT            = bootstrap-infrastructure
ENV_FILE           = .env
EMPTY_ENV_FILE     = .env.empty
COMPOSE_SERVICE   ?= pulumi
CHARTS_COMPOSE_SERVICE ?= charts
PULUMI_DIR        ?= pulumi
EFFECTIVE_ENV_FILE := $(firstword $(wildcard $(ENV_FILE)) $(wildcard $(EMPTY_ENV_FILE)))

COMPOSE_ENV_FILE := $(if $(EFFECTIVE_ENV_FILE),$(EFFECTIVE_ENV_FILE),$(EMPTY_ENV_FILE))
UID ?= $(shell id -u 2>/dev/null || echo 1000)
GID ?= $(shell id -g 2>/dev/null || echo 1000)
USER ?= $(shell id -un 2>/dev/null || echo dev)
GIT_COMMON_DIR ?= $(shell git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
GITLEAKS_GIT_MOUNTS = $(if $(GIT_COMMON_DIR),-v $(GIT_COMMON_DIR):$(GIT_COMMON_DIR):ro,)
GITLEAKS_LOG_OPTS ?= -1

export UID
export GID
export USER

# Executables
DOCKER_COMPOSE    = docker compose
COMPOSE_ENV_FLAG  = $(if $(COMPOSE_ENV_FILE),--env-file $(COMPOSE_ENV_FILE),)
COMPOSE           = $(DOCKER_COMPOSE) $(COMPOSE_ENV_FLAG)
COMPOSE_GITHUB_TOKEN = $(if $(GITHUB_TOKEN),-e GITHUB_TOKEN,)
COMPOSE_PULUMI_ENV = -e PULUMI_DIR="$(PULUMI_DIR)" \
	-e AWS_ACCOUNT_ID="$(AWS_ACCOUNT_ID)" \
	-e PULUMI_SECRETS_PROVIDER="$(PULUMI_SECRETS_PROVIDER)" \
	-e PULUMI_BACKEND_URL="$(PULUMI_BACKEND_URL)" \
	-e PULUMI_STACK="$(PULUMI_STACK)" \
	-e PULUMI_PREVIEW_STACKS="$(PULUMI_PREVIEW_STACKS)" \
	-e PULUMI_DRIFT_STACKS="$(PULUMI_DRIFT_STACKS)" \
	-e PULUMI_PLAN_FILE="$(PULUMI_PLAN_FILE)" \
	-e PULUMI_PLAN_DIR="$(PULUMI_PLAN_DIR)" \
	-e PULUMI_COMMIT_SHA="$(PULUMI_COMMIT_SHA)" \
	-e PULUMI_EXPECTED_SHA="$(PULUMI_EXPECTED_SHA)" \
	-e GITHUB_ACTIONS="$(GITHUB_ACTIONS)" \
	-e POLICY_PACK_DIR="$(POLICY_PACK_DIR)"
REPO_PYTHON      ?= python3
PULUMI_CWD_FLAG   = -C $(PULUMI_DIR)
POLICY_PACK_DIR   = /workspace/policy
POLICY_PACK_FLAG  = --policy-pack $(POLICY_PACK_DIR)
DEFAULT_PULUMI_STACK ?= $(shell \
	if [ -f "$(PULUMI_DIR)/Pulumi.dev.yaml" ]; then \
		echo dev; \
	elif [ -f "$(PULUMI_DIR)/Pulumi.test.yaml" ]; then \
		echo test; \
	else \
		find $(PULUMI_DIR) -maxdepth 1 -type f -name 'Pulumi.*.yaml' ! -name 'Pulumi.yaml' ! -name 'Pulumi.example.yaml' 2>/dev/null | sed -E 's#.*/Pulumi\.(.+)\.yaml$$#\1#' | sort | head -n 1; \
	fi)
PULUMI_STACK     ?= $(DEFAULT_PULUMI_STACK)
PULUMI_SECRETS_PROVIDER ?=
PULUMI_PLAN_DIR ?= .artifacts/pulumi-plan
export PULUMI_STACK
PULUMI_LOGIN_CMD  = pulumi $(PULUMI_CWD_FLAG) login "$${PULUMI_BACKEND_URL:-file:///workspace/.pulumi-backend}" >/dev/null
COVERAGE_OPTS            ?= --cov=./pulumi --cov-report=term-missing
UNIT_COVERAGE_INCLUDE    ?= pulumi/*,scripts/*
UNIT_COVERAGE_OPTS       ?= $(COVERAGE_OPTS) --cov=./scripts
POLICY_COVERAGE_OPTS     ?= --cov=./policy --cov-report=
INTEGRATION_COVERAGE_INCLUDE ?= pulumi/__main__.py,pulumi/app/*
TOTAL_COVERAGE_INCLUDE   ?= pulumi/*,policy/*,scripts/*
BRANCH_COVERAGE_MIN      ?= 100
QUALITY_ARTIFACT_DIR     ?= .artifacts/quality
SBOM_ARTIFACT_DIR        ?= .artifacts/sbom
GITHUB_REPOSITORY_CONTROLS_REPO ?= VilnaCRM-Org/$(PROJECT)
GITHUB_REPOSITORY_CONTROLS_PROD_REVIEWER ?= Kravalg
GITHUB_REPOSITORY_CONTROLS_PROMOTION_APP_ID ?=
GITHUB_REPOSITORY_CONTROLS_MODE ?= --dry-run
DOCSTRING_PATHS          ?= pulumi/app policy scripts/pulumi_ci_guardrails.py
WILY_TARGETS             ?= pulumi policy scripts
YAML_LINT_PATHS          ?= .github/workflows .github/actionlint.yaml docker-compose.yml policy pulumi .hadolint.yaml .yamllint.yml
MUTATION_TEST_TARGETS    ?= tests/unit/test_environment_component.py tests/unit/test_guardrails.py
MUTATION_TESTS_DIR       ?= tests/unit
INTEGRATION_COVERAGE_ENV  = -e COVERAGE_FILE=/workspace/.coverage.integration \
	-e COVERAGE_PROCESS_START=/workspace/.coveragerc \
	-e COVERAGE_RCFILE=/workspace/.coveragerc
UNIT_COVERAGE_ENV         = -e COVERAGE_FILE=/workspace/.coverage.unit \
	-e COVERAGE_RCFILE=/workspace/.coveragerc
POLICY_COVERAGE_ENV       = -e COVERAGE_FILE=/workspace/.coverage.policy \
	-e COVERAGE_RCFILE=/workspace/.coveragerc
TOTAL_COVERAGE_ENV        = -e COVERAGE_FILE=/workspace/.coverage.total \
	-e COVERAGE_RCFILE=/workspace/.coveragerc

# Misc
.DEFAULT_GOAL     = help
.RECIPEPREFIX    +=
.PHONY: help doctor build start publish-pulumi-preview-summary pulumi-preview pulumi-plan \
        pulumi-up pulumi-up-plan pulumi-refresh \
        pulumi-destroy sh down ci ci-pr ci-pr-unprivileged nightly-quality report-quality \
        configure-github-repository-controls \
        report-maintainability-trends report-dead-code report-docstrings \
        report-sbom report-well-architected-evidence verify-well-architected-questions \
        report-well-architected-closeout \
        report-dependabot-exception report-alert-route-observation \
        report-security-account-attestation report-production-dr-owner-evidence \
        state-backend-init state-backend-preview state-backend-up \
        state-backend-migrate state-backend-init-stacks contabo-network-check \
        cluster-secrets-generate cluster-secrets-argocd cluster-secrets-check \
        cluster-secrets-verify-escrow \
        test-quality test-ruff test-ty test-maintainability \
        test-architecture test-dependency-hygiene test-lockfile test-coverage \
        test-bandit test-actionlint test-yaml test-dockerfile \
        test-deps-security test-destructive-diff test-cost-proxy test-drift test-guardrails \
        test-guardrails-unprivileged test-iam-validation \
        test-iam-validation-unprivileged test-preview test-preview-unprivileged \
        test-security test-secrets test-repo-hygiene test-repository-catalogs \
        test-dispatch-guards \
        test-repository-fanout \
        test-unit test-integration test-integration-unprivileged test-pulumi test-policy \
        test-crossguard test-mutation test-battery test-cli test all clean

pulumi-preview pulumi-plan pulumi-up pulumi-up-plan pulumi-refresh pulumi-destroy test-preview \
test-destructive-diff test-iam-validation test-drift: export GITHUB_TOKEN := $(GITHUB_TOKEN)

all: help ## Display help (default goal).

help: ## Display the available Make targets.
	@printf "\033[33mUsage:\033[0m\n  make [target] [arg=\"val\"...]\n\n\033[33mTargets:\033[0m\n"
	@grep -E '^[-a-zA-Z0-9_\.\/]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[32m%-15s\033[0m %s\n", $$1, $$2}'

doctor: ## Check local prerequisites and effective paths without printing secrets.
	@COMPOSE_ENV_FILE="$(COMPOSE_ENV_FILE)" COMPOSE_SERVICE="$(COMPOSE_SERVICE)" PULUMI_DIR="$(PULUMI_DIR)" $(REPO_PYTHON) ./scripts/doctor.py

build: ## Build the Pulumi development image used by local and CI checks.
	$(COMPOSE) build $(COMPOSE_SERVICE)

start: ## Prepare the Docker-backed workspace and start the Pulumi development environment.
	$(REPO_PYTHON) ./scripts/prepare_docker_context.py
	$(COMPOSE) up -d

publish-pulumi-preview-summary: ## Generate Pulumi preview artifacts and publish the summary for CI.
	$(REPO_PYTHON) ./scripts/publish_pulumi_preview_summary.py

pulumi-preview: ## Preview infrastructure changes from inside the Pulumi container.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) \
		$(COMPOSE_SERVICE) uv run --frozen python ./scripts/run_pulumi_command.py preview

pulumi-plan: ## Save a reviewed Pulumi update plan for the selected stack.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) \
		$(COMPOSE_SERVICE) uv run --frozen python ./scripts/run_pulumi_command.py plan

pulumi-up: ## Apply directly for local/admin use only; GitHub Actions must use pulumi-up-plan.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) \
		$(COMPOSE_SERVICE) uv run --frozen python ./scripts/run_pulumi_command.py up

pulumi-up-plan: ## Apply a saved Pulumi update plan for the selected stack.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) \
		$(COMPOSE_SERVICE) uv run --frozen python ./scripts/run_pulumi_command.py up-plan

pulumi-refresh: ## Sync the Pulumi stack with live cloud resources.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) \
		$(COMPOSE_SERVICE) uv run --frozen python ./scripts/run_pulumi_command.py refresh

pulumi-destroy: ## Tear down the Pulumi stack (irreversible; use with caution).
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) \
		$(COMPOSE_SERVICE) uv run --frozen python ./scripts/run_pulumi_command.py destroy

sh: ## Open a shell inside the Pulumi container.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) sh

down: ## Stop the Docker Compose environment.
	$(DOCKER_COMPOSE) down

test-unit: ## Execute fast unit tests for the Pulumi application layer.
	rm -f .coverage.unit .coverage.unit.*
	$(COMPOSE) run --rm $(UNIT_COVERAGE_ENV) -e PYTEST_ADDOPTS="$(UNIT_COVERAGE_OPTS)" \
		$(COMPOSE_SERVICE) uv run pytest -q tests/unit
	$(COMPOSE) run --rm $(UNIT_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --include='$(UNIT_COVERAGE_INCLUDE)' --fail-under=100

test-integration: ## Execute Pulumi automation-based integration tests.
	rm -f .coverage.integration .coverage.integration.*
	$(COMPOSE) run --rm $(INTEGRATION_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage run --parallel-mode -m pytest -q tests/integration
	$(COMPOSE) run --rm -e COVERAGE_FILE=/workspace/.coverage.integration \
		-e COVERAGE_RCFILE=/workspace/.coveragerc \
		$(COMPOSE_SERVICE) uv run coverage combine
	$(COMPOSE) run --rm -e COVERAGE_FILE=/workspace/.coverage.integration \
		-e COVERAGE_RCFILE=/workspace/.coveragerc \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --fail-under=100 --include='$(INTEGRATION_COVERAGE_INCLUDE)'

test-integration-unprivileged: ## Execute credential-free integration contracts.
	rm -f .coverage.integration .coverage.integration.*
	$(COMPOSE) run --rm $(INTEGRATION_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage run --parallel-mode -m pytest -q \
		tests/integration/test_guardrail_contracts.py \
		tests/integration/test_backup_alert_acknowledgment.py \
		tests/integration/test_alert_backfill_fingerprint.py \
		tests/integration/test_alert_maintenance_workflows.py
	$(COMPOSE) run --rm -e COVERAGE_FILE=/workspace/.coverage.integration \
		-e COVERAGE_RCFILE=/workspace/.coveragerc \
		$(COMPOSE_SERVICE) uv run coverage combine

test-pulumi: ## Perform structural checks on Pulumi project configuration.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run pytest -q tests/pulumi

test-repository-catalogs: ## Validate repository catalog JSON files against schema and loader rules.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/validate_repository_catalogs.py

test-dispatch-guards: ## Verify workflow_dispatch workflows carry the dispatch guard and keep inputs out of run.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/workflow_dispatch_inventory.py --check --format markdown

test-repository-fanout: ## Estimate repository catalog resource fanout against static quota thresholds.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/validate_repository_catalogs.py --fanout-report

test-policy: ## Execute Pulumi policy-pack tests and guardrail coverage.
	rm -f .coverage.policy .coverage.policy.*
	$(COMPOSE) run --rm $(POLICY_COVERAGE_ENV) -e PYTEST_ADDOPTS="$(POLICY_COVERAGE_OPTS)" \
		$(COMPOSE_SERVICE) uv run pytest -q tests/policies
	$(COMPOSE) run --rm $(POLICY_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --include='policy/*' --fail-under=100

test-crossguard: ## Alias for the Pulumi CrossGuard policy-pack suite.
	$(MAKE) test-policy

.PHONY: test-platform-versions
test-platform-versions: ## Check platform pins, run pin-policy fixtures, render the fixture diff and run kubeconform; check the event envelope of contracts/ and that it changes only additively.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py ci \
		--repo-root . --output-dir .artifacts/platform-versions \
		$(if $(strip $(PLATFORM_VERSIONS_BASE_ROOT)),--base-root "$(PLATFORM_VERSIONS_BASE_ROOT)")
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_event_envelope.py \
		$(if $(strip $(PLATFORM_VERSIONS_BASE_ROOT)),--base-root "$(PLATFORM_VERSIONS_BASE_ROOT)")

# The same image as VMALERT_TOOL_IMAGE of the observability rules (S9.2).
ANALYSIS_VMALERT_TOOL_IMAGE = docker.io/victoriametrics/vmalert-tool:v1.157.0@sha256:37b1f648479ce1e5cec1f808cd37e2e9f94db420adca4e55a31252e62d7d3a1b

.PHONY: test-library-chart
test-library-chart: ## Lint, render, schema-check and unit-test the vilna-service library chart, and evaluate its canary queries with vmalert-tool.
	mkdir -p .artifacts/platform-library-chart
	$(COMPOSE) run --rm $(CHARTS_COMPOSE_SERVICE) uv run python ./scripts/platform_library_chart.py ci \
		--repo-root . --output-dir .artifacts/platform-library-chart
	$(COMPOSE) run --rm $(CHARTS_COMPOSE_SERVICE) uv run python ./scripts/platform_library_chart.py queries \
		--repo-root . --output-dir .artifacts/platform-library-chart
	docker run --rm --network none -v "$(CURDIR)/.artifacts/platform-library-chart/queries:/rules:ro" \
		$(ANALYSIS_VMALERT_TOOL_IMAGE) unittest --files=/rules/analysis_test.yaml

PLATFORM_TREE_TESTS ?= tests/unit/test_platform_tree.py tests/unit/test_platform_tree_cluster.py tests/unit/test_platform_tenancy.py tests/unit/test_platform_tenancy_e2e.py tests/unit/test_platform_services.py tests/unit/test_platform_digest_e2e.py tests/unit/test_platform_chart_smoke.py tests/unit/test_platform_rollouts_smoke.py tests/unit/test_platform_secrets_e2e.py tests/unit/test_platform_edge.py tests/unit/test_platform_edge_tls_client.py tests/unit/test_platform_canary_e2e.py tests/unit/test_platform_admission.py tests/unit/test_platform_observability.py tests/unit/test_platform_event_envelope.py tests/unit/test_platform_messaging.py tests/unit/test_platform_messaging_e2e.py
PLATFORM_TREE_COVERAGE_ENV = -e COVERAGE_FILE=/workspace/.coverage.platform-tree -e COVERAGE_RCFILE=/workspace/.coveragerc
PLATFORM_TENANCY_TOOLS ?= .artifacts/platform-tenancy/tools
OBSERVABILITY_RULES = .artifacts/observability
VMALERT_TOOL_IMAGE = docker.io/victoriametrics/vmalert-tool:v1.157.0@sha256:37b1f648479ce1e5cec1f808cd37e2e9f94db420adca4e55a31252e62d7d3a1b
CLUSTER ?= k3d

.PHONY: test-platform-tree test-platform-tenancy test-platform-cluster
test-platform-tree: ## Check the platform tree offline (PT001-PT014, PT017) and run its unit tests at 100% coverage.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tree.py check
	rm -f .coverage.platform-tree .coverage.platform-tree.*
	$(COMPOSE) run --rm $(PLATFORM_TREE_COVERAGE_ENV) -e PYTEST_ADDOPTS="--cov=./scripts --cov-report=" \
		$(COMPOSE_SERVICE) uv run pytest -q -rs $(PLATFORM_TREE_TESTS)
	$(COMPOSE) run --rm $(PLATFORM_TREE_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --include='scripts/platform_tree.py,scripts/platform_tenancy.py,scripts/platform_services.py,scripts/platform_digest_e2e.py,scripts/platform_chart_smoke.py,scripts/platform_rollouts_smoke.py,scripts/platform_secrets_e2e.py,scripts/platform_edge.py,scripts/platform_canary_e2e.py,scripts/platform_admission.py,scripts/platform_observability.py,scripts/platform_event_envelope.py,scripts/platform_messaging_e2e.py' --fail-under=100

test-platform-tenancy: ## Render and check the tenancy chart and catalog (TN001-TN016) with the pinned helm, on the repository and the fixture catalog, and the Argo CD render priority (PT013) and the Prometheus operator CRDs (PT016); unit-test every add-on chart that has a tests directory with helm-unittest, and the observability rules with vmalert-tool; check the enabled edge render (ED001-ED010).
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py install-tools \
		--pins platform/versions.yaml --dest $(PLATFORM_TENANCY_TOOLS) --only helm,helm-unittest
	$(COMPOSE) run --rm -e HELM_PLUGINS=/workspace/$(PLATFORM_TENANCY_TOOLS)/helm-plugins $(COMPOSE_SERVICE) \
		$(PLATFORM_TENANCY_TOOLS)/bin/helm unittest $(patsubst %/tests,%,$(wildcard platform/addons/*/tests))
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --out $(OBSERVABILITY_RULES)/rules.yaml \
		--tests tests/fixtures/platform/observability/services_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES):/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/services_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env local --out $(OBSERVABILITY_RULES)/local/rules.yaml \
		--tests tests/fixtures/platform/observability/certificates_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/local:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/certificates_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env prod --out $(OBSERVABILITY_RULES)/messaging/rules.yaml \
		--values tests/fixtures/platform/observability/messaging-values.yaml \
		--tests tests/fixtures/platform/observability/messaging_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/messaging:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/messaging_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tenancy.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tenancy.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --catalog-extra tests/fixtures/platform/tenancy/tenants
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tree.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_edge.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm

test-platform-cluster: ## Run the disposable k3d or kind Argo CD e2e on the host (needs Docker); CLUSTER=k3d|kind, or canary for the measured canary on k3d (about an hour).
	uv run python ./scripts/platform_tree.py e2e --cluster $(if $(filter canary,$(CLUSTER)),k3d --canary,$(CLUSTER))

.PHONY: test-platform-messaging
test-platform-messaging: ## Run the drills of Kafka and Valkey on a disposable k3d cluster with three nodes (needs Docker and about 6 GB of memory; see docs/kafka.md).
	uv run python ./scripts/platform_messaging_e2e.py

test-ruff: ## Run Ruff lint and format checks against Python sources.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run ruff check pulumi policy scripts tests
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run ruff format --check pulumi policy scripts tests

# Ty still needs a few targeted ignores for Pulumi's dynamic resource APIs and
# the coverage bootstrap shim: missing-argument, invalid-argument-type, and
# conflicting-declarations are false positives there, not blanket suppressions.
# pulumi/clusters and pulumi/state-backend import SDKs that are generated or
# installed per project at run time (issue 749), so ty cannot resolve them.
test-ty: ## Run the Ty static type checker against Python sources.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run ty check \
		--extra-search-path policy \
		--extra-search-path scripts \
		--extra-search-path pulumi \
		--ignore missing-argument \
		--ignore invalid-argument-type \
		--ignore conflicting-declarations \
		--exclude pulumi/clusters \
		--exclude pulumi/state-backend \
		pulumi policy scripts

state-backend-init: ## Create the bootstrap stack on the local ~/.pulumi-bootstrap backend (owner-run).
	uv run python scripts/contabo_state_backend.py init

state-backend-preview: ## Preview the Cloudflare R2 state-backend bootstrap stack (owner-run).
	uv run python scripts/contabo_state_backend.py preview

state-backend-up: ## Save the guarded preview's plan, refuse destroy/replace, apply that plan (owner-run).
	uv run python scripts/contabo_state_backend.py up

state-backend-migrate: ## Move the bootstrap stack state into the R2 bucket (owner-run, after up).
	uv run python scripts/contabo_state_backend.py migrate

state-backend-init-stacks: ## Create the Contabo test and prod stacks on the R2 backend (owner-run).
	uv run python scripts/contabo_state_backend.py init-stacks $(if $(STACK),--stack $(STACK))

# ADDRESS and OUTPUT reach the helper as quoted shell variables, never as
# shell source; a dollar sign in them is refused (see the note below).
ifneq ($(findstring $$,$(value ADDRESS)$(value OUTPUT)),)
$(error ADDRESS and OUTPUT must not contain a dollar sign)
endif
contabo-network-check: export CHECK_ADDRESS := $(ADDRESS)
contabo-network-check: export CHECK_OUTPUT := $(OUTPUT)
contabo-network-check: ## Probe the public node addresses from nodeCidrs with TCP connects; set ADDRESS (space-separated) or OUTPUT (JSON file) if needed (run from a non-peer host).
	set -f; set --; \
	for item in $$CHECK_ADDRESS; do set -- "$$@" --address "$$item"; done; \
	if [ -n "$$CHECK_OUTPUT" ]; then set -- "$$@" --output "$$CHECK_OUTPUT"; fi; \
	uv run python scripts/contabo_network_check.py "$$@"

comma := ,

# Paths reach the helper as quoted shell variables, never as shell source.
# Make expands a `$` in a command-line or environment value before export, so
# such a path would change silently; refuse it instead.
ifneq ($(findstring $$,$(value ESCROW_DIR)$(value KEY_FILE)),)
$(error ESCROW_DIR and KEY_FILE must not contain a dollar sign)
endif
cluster-secrets-generate cluster-secrets-argocd cluster-secrets-verify-escrow: export ESCROW_DIR := $(ESCROW_DIR)
cluster-secrets-generate cluster-secrets-argocd cluster-secrets-verify-escrow: export KEY_FILE := $(KEY_FILE)

cluster-secrets-generate: ## Generate and store the k3s token, WireGuard and sealing keys of ENV=test|prod; ESCROW_DIR=, optional ROTATE=a,b (owner-run).
	uv run python scripts/cluster_secrets.py generate --environment "$(ENV)" --escrow-dir "$${ESCROW_DIR}" $(foreach r,$(subst $(comma), ,$(ROTATE)),--rotate '$(r)')

cluster-secrets-argocd: ## Store the Argo CD GitHub App secrets of ENV=test|prod from APP_ID=, INSTALLATION_ID=, KEY_FILE= (owner-run).
	uv run python scripts/cluster_secrets.py argocd --environment "$(ENV)" --app-id "$(APP_ID)" --installation-id "$(INSTALLATION_ID)" --private-key-file "$${KEY_FILE}" $(foreach r,$(subst $(comma), ,$(ROTATE)),--rotate '$(r)')

cluster-secrets-check: ## Check secret names, scope and the reviewer rule (reviewers drawn from Kravalg and dmytrocraft) for ENV=test|prod|all (owner-run, names only).
	uv run python scripts/cluster_secrets.py check --environment "$(or $(ENV),all)"

cluster-secrets-verify-escrow: ## Decrypt the offline sealing-key copy of ENV in ESCROW_DIR and compare its fingerprint (owner-run).
	uv run python scripts/cluster_secrets.py verify-escrow --environment "$(ENV)" --escrow-dir "$${ESCROW_DIR}"

test-maintainability: ## Enforce pragmatic complexity and maintainability thresholds.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run radon cc -s -a pulumi policy scripts
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run radon mi -s -n B pulumi policy scripts
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run xenon --max-absolute B --max-modules B --max-average A pulumi policy scripts

test-architecture: ## Enforce import-direction contracts for runtime and policy code.
	$(COMPOSE) run --rm -e PYTHONPATH=/workspace/pulumi:/workspace \
		$(COMPOSE_SERVICE) uv run lint-imports --config pyproject.toml

test-lockfile: ## Require dependency metadata and uv.lock to stay in sync.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv lock --check

test-dependency-hygiene: ## Catch stale, missing, and misplaced Python dependencies.
	$(MAKE) test-lockfile
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run deptry .

test-coverage: ## Enforce combined branch coverage after runtime and policy suites run.
	$(COMPOSE) run --rm $(TOTAL_COVERAGE_ENV) $(COMPOSE_SERVICE) bash -lc '\
		if [ ! -f .coverage.unit ] || [ ! -f .coverage.integration ] || [ ! -f .coverage.policy ]; then \
			echo "error: run test-unit, test-integration, and test-policy before test-coverage" >&2; \
			exit 1; \
		fi; \
		uv run coverage combine --keep .coverage.unit .coverage.integration .coverage.policy >/dev/null \
		&& uv run coverage report --show-missing --fail-under=$(BRANCH_COVERAGE_MIN) --include="$(TOTAL_COVERAGE_INCLUDE)"'

test-bandit: ## Lint Python sources for common security hazards.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run bandit -q -c pyproject.toml -r pulumi policy scripts

test-actionlint: ## Lint GitHub Actions workflows with actionlint.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) actionlint -color

test-yaml: ## Lint GitHub workflows, Pulumi stacks, and operational YAML.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run yamllint -c .yamllint.yml $(YAML_LINT_PATHS)

test-dockerfile: ## Lint the development Dockerfile with hadolint.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) hadolint --config .hadolint.yaml Dockerfile

test-secrets: ## Scan tracked Git content for accidentally committed secrets.
	$(COMPOSE) run --rm $(GITLEAKS_GIT_MOUNTS) $(COMPOSE_SERVICE) gitleaks git . --log-opts="$(GITLEAKS_LOG_OPTS)" --config .gitleaks.toml --no-banner --redact

test-deps-security: ## Audit Python dependencies for known vulnerabilities.
	$(COMPOSE) run --rm -e XDG_CACHE_HOME=/tmp/xdg-cache $(COMPOSE_SERVICE) bash -lc 'uv export --all-groups --format requirements.txt --no-hashes --no-emit-project --frozen -o /tmp/pip-audit-requirements.txt >/dev/null && uv run pip-audit --strict -r /tmp/pip-audit-requirements.txt'

test-preview: ## Generate non-destructive Pulumi previews for configured stacks.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) $(COMPOSE_SERVICE) \
		$(REPO_PYTHON) ./scripts/run_pulumi_preview.py

test-preview-unprivileged: ## Generate an unprivileged placeholder preview artifact.
	mkdir -p .artifacts/pulumi-preview
	rm -f .artifacts/pulumi-preview/*.json .artifacts/pulumi-preview/summary.md .artifacts/pulumi-preview/cost-proxy.md
	rm -rf .artifacts/pulumi-preview/reports
	printf '%s\n' '{"changeSummary": {}, "steps": []}' > .artifacts/pulumi-preview/unprivileged.json
	$(REPO_PYTHON) ./scripts/pulumi_ci_guardrails.py summarize \
		.artifacts/pulumi-preview/unprivileged.json | tee .artifacts/pulumi-preview/summary.md

test-destructive-diff: ## Fail when Pulumi previews delete or replace critical resources.
	$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) $(COMPOSE_SERVICE) bash -lc '\
		event_arg=""; \
		if [ -f .artifacts/github-event.json ]; then \
			event_arg="--event-path .artifacts/github-event.json"; \
		fi; \
		if ! compgen -G ".artifacts/pulumi-preview/*.json" >/dev/null; then \
			$(REPO_PYTHON) ./scripts/run_pulumi_preview.py >/dev/null; \
		fi; \
		uv run python ./scripts/pulumi_ci_guardrails.py destructive-gate $$event_arg .artifacts/pulumi-preview/*.json'

# Intended for the guardrails sequence documented in docs/testing.md. When
# invoked without preview artifacts, this target generates a preview first and
# therefore requires the same AWS credentials as test-preview.
test-cost-proxy: ## Fail when Pulumi previews exceed static cost and quota fanout thresholds.
	$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) $(COMPOSE_SERVICE) bash -lc '\
		mkdir -p .artifacts/pulumi-preview/reports; \
		rm -f .artifacts/pulumi-preview/reports/cost-proxy.json .artifacts/pulumi-preview/reports/cost-proxy.md .artifacts/pulumi-preview/cost-proxy.md; \
		if ! compgen -G ".artifacts/pulumi-preview/*.json" >/dev/null; then \
			$(REPO_PYTHON) ./scripts/run_pulumi_preview.py >/dev/null; \
		fi; \
		uv run python ./scripts/pulumi_ci_guardrails.py cost-proxy \
			--output-json .artifacts/pulumi-preview/reports/cost-proxy.json \
			--output-md .artifacts/pulumi-preview/reports/cost-proxy.md \
			.artifacts/pulumi-preview/*.json'

test-iam-validation: ## Validate previewed IAM policies with AWS IAM Access Analyzer.
	$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) $(COMPOSE_SERVICE) bash -lc '\
		if ! compgen -G ".artifacts/pulumi-preview/*.json" >/dev/null; then \
			$(REPO_PYTHON) ./scripts/run_pulumi_preview.py >/dev/null; \
		fi; \
		uv run python ./scripts/pulumi_ci_guardrails.py validate-iam .artifacts/pulumi-preview/*.json'

test-iam-validation-unprivileged: ## Extract preview IAM inputs without AWS credentials.
	@bash -lc 'if ! compgen -G ".artifacts/pulumi-preview/*.json" >/dev/null; then \
		$(MAKE) test-preview-unprivileged >/dev/null; \
	fi'
	$(REPO_PYTHON) ./scripts/pulumi_ci_guardrails.py iam-inputs \
		.artifacts/pulumi-preview/*.json --output .artifacts/pulumi-preview/iam-inputs.json

test-security: ## Run secret, dependency, and workflow security checks.
	$(MAKE) test-secrets
	$(MAKE) test-deps-security
	$(MAKE) test-bandit

test-guardrails: ## Run real preview generation and destructive-diff guardrails.
	$(MAKE) test-preview
	$(MAKE) test-destructive-diff
	$(MAKE) test-cost-proxy

test-guardrails-unprivileged: ## Run guardrails without AWS-backed Pulumi credentials.
	$(MAKE) test-preview-unprivileged
	$(MAKE) test-destructive-diff
	$(MAKE) test-cost-proxy
	$(MAKE) test-iam-validation-unprivileged

test-drift: ## Perform a non-destructive drift check against configured shared stacks.
	@$(COMPOSE) run --rm $(COMPOSE_GITHUB_TOKEN) $(COMPOSE_PULUMI_ENV) $(COMPOSE_SERVICE) \
		$(REPO_PYTHON) ./scripts/run_pulumi_drift_check.py

test-quality: ## Run blocking Python quality, architecture, and dependency gates.
	$(MAKE) test-ruff
	$(MAKE) test-ty
	$(MAKE) test-maintainability
	$(MAKE) test-architecture
	$(MAKE) test-dependency-hygiene

test-repo-hygiene: ## Lint GitHub Actions, YAML, and the Dockerfile.
	$(MAKE) test-actionlint
	$(MAKE) test-yaml
	$(MAKE) test-dockerfile

test-mutation: ## Run component mutation and semantic security-boundary gates.
	$(COMPOSE) run --rm \
		$(if $(strip $(MUTATION_PATHS)),-e MUTATION_PATHS="$(MUTATION_PATHS)") \
		-e MUTATION_TEST_TARGETS="$(MUTATION_TEST_TARGETS)" \
		-e MUTATION_TESTS_DIR="$(MUTATION_TESTS_DIR)" \
		$(if $(strip $(MUTATION_COVERAGE_TARGETS)),-e MUTATION_COVERAGE_TARGETS="$(MUTATION_COVERAGE_TARGETS)") \
		$(if $(strip $(MUTATION_RUNNER)),-e MUTATION_RUNNER="$(MUTATION_RUNNER)") \
		$(COMPOSE_SERVICE) $(REPO_PYTHON) ./scripts/run_mutation_tests.py

test-cli: ## Validate Makefile front-ends via Bats.
	COMPOSE_TARGET=test $(COMPOSE) run --build --rm $(COMPOSE_SERVICE) bats tests/unit

report-maintainability-trends: ## Build and publish Wily maintainability trend reports.
	mkdir -p $(QUALITY_ARTIFACT_DIR)
	$(COMPOSE) run --rm \
		-e QUALITY_ARTIFACT_DIR="$(QUALITY_ARTIFACT_DIR)" \
		-e WILY_TARGETS="$(WILY_TARGETS)" \
		$(COMPOSE_SERVICE) $(REPO_PYTHON) ./scripts/report_maintainability_trends.py

report-dead-code: ## Run the advisory dead-code report for reusable Python modules.
	mkdir -p $(QUALITY_ARTIFACT_DIR)
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) bash -lc '\
		uv run vulture --config pyproject.toml > $(QUALITY_ARTIFACT_DIR)/vulture.txt; \
		status=$$?; \
		if [ "$$status" -ne 0 ] && [ "$$status" -ne 3 ]; then \
			exit "$$status"; \
		fi'

report-docstrings: ## Run the advisory docstring coverage report for reusable modules.
	mkdir -p $(QUALITY_ARTIFACT_DIR)
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) bash -lc '\
		set -o pipefail; \
		uv run docstr-coverage $(DOCSTRING_PATHS) 2>&1 | tee $(QUALITY_ARTIFACT_DIR)/docstr-coverage.txt'

report-sbom: ## Generate a CycloneDX SBOM for the synced Python environment.
	mkdir -p $(SBOM_ARTIFACT_DIR)
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) bash -lc '\
		python_env="$${UV_PROJECT_ENVIRONMENT:-.venv}" \
		&& uv run cyclonedx-py environment "$${python_env}" --pyproject pyproject.toml --output-reproducible --of JSON -o $(SBOM_ARTIFACT_DIR)/python-environment.cdx.json'

report-well-architected-evidence: ## Collect metadata-only Well-Architected evidence.
	mkdir -p .artifacts/well-architected
	$(REPO_PYTHON) ./scripts/collect_well_architected_evidence.py \
		--output .artifacts/well-architected/evidence.json \
		--markdown-output .artifacts/well-architected/evidence.md

verify-well-architected-questions: ## Compare question evidence with AWS public docs.
	@bash -lc '\
		set -euo pipefail; \
		mkdir -p .artifacts/well-architected; \
		toc_arg=""; \
		toc_url_arg=""; \
		output_arg="--output $${AWS_WA_QUESTION_VERIFY_OUTPUT:-.artifacts/well-architected/question-verification.json}"; \
		if [ -n "$${AWS_WA_TOC_JSON:-}" ]; then toc_arg="--toc-json $${AWS_WA_TOC_JSON}"; fi; \
		if [ -n "$${AWS_WA_TOC_URL:-}" ]; then toc_url_arg="--toc-url $${AWS_WA_TOC_URL}"; fi; \
		$(REPO_PYTHON) ./scripts/verify_well_architected_questions.py \
			--question-matrix-evidence "$${QUESTION_MATRIX_EVIDENCE:-specs/issue-17-well-architected-5-of-5/question-matrix-evidence-2026-05-17.json}" \
			--question-matrix "$${QUESTION_MATRIX:-specs/issue-17-well-architected-5-of-5/question-matrix.md}" \
			$$toc_arg $$toc_url_arg $$output_arg'

report-well-architected-closeout: ## Render owner/admin Well-Architected closeout handoff and audit.
	mkdir -p .artifacts/well-architected
	$(REPO_PYTHON) ./scripts/render_well_architected_closeout.py \
		--evidence "$${WELL_ARCHITECTED_EVIDENCE:-.artifacts/well-architected/evidence.json}" \
		--question-verification "$${WELL_ARCHITECTED_QUESTION_VERIFICATION:-.artifacts/well-architected/question-verification.json}" \
		--output "$${WELL_ARCHITECTED_CLOSEOUT_OUTPUT:-.artifacts/well-architected/owner-closeout-bundle.md}"

configure-github-repository-controls: ## Print, apply, or verify GitHub ruleset and protected environment controls.
	@test -n "$(GITHUB_REPOSITORY_CONTROLS_PROMOTION_APP_ID)" || { echo "Set GITHUB_REPOSITORY_CONTROLS_PROMOTION_APP_ID to the dedicated promotion App ID." >&2; exit 1; }
	$(REPO_PYTHON) ./scripts/configure_github_repository_controls.py \
		--repo "$(GITHUB_REPOSITORY_CONTROLS_REPO)" \
		--prod-reviewer "$(GITHUB_REPOSITORY_CONTROLS_PROD_REVIEWER)" \
		--promotion-app-id "$(GITHUB_REPOSITORY_CONTROLS_PROMOTION_APP_ID)" \
		$(GITHUB_REPOSITORY_CONTROLS_MODE)

report-dependabot-exception: ## Render Dependabot exception evidence.
	@bash -lc '\
		set -euo pipefail; \
		output="$${DEPENDABOT_EXCEPTION_OUTPUT:-}"; \
		if [ -z "$${output}" ]; then \
			echo "error: DEPENDABOT_EXCEPTION_OUTPUT is required." >&2; \
			exit 2; \
		fi; \
		for name in \
			DEPENDABOT_EXCEPTION_REVIEWER \
			DEPENDABOT_EXCEPTION_OWNER \
			DEPENDABOT_EXCEPTION_APPROVAL \
			DEPENDABOT_EXCEPTION_REASON \
			DEPENDABOT_EXCEPTION_REMEDIATION; do \
			if [ -z "$${!name:-}" ]; then \
				printf "error: %s is required.\\n" "$${name}" >&2; \
				exit 2; \
			fi; \
		done; \
		$(REPO_PYTHON) ./scripts/record_dependabot_exception.py \
			--evidence "$${DEPENDABOT_EVIDENCE:-.artifacts/well-architected/evidence.json}" \
			--output "$${output}" \
			$${DEPENDABOT_EXCEPTION_JSON_OUTPUT:+--json-output "$${DEPENDABOT_EXCEPTION_JSON_OUTPUT}"} \
			$${DEPENDABOT_EXCEPTION_REVIEW_DATE:+--review-date "$${DEPENDABOT_EXCEPTION_REVIEW_DATE}"} \
			$${DEPENDABOT_EXCEPTION_EXPIRY_DATE:+--expiry-date "$${DEPENDABOT_EXCEPTION_EXPIRY_DATE}"} \
			--reviewer "$${DEPENDABOT_EXCEPTION_REVIEWER}" \
			--owner "$${DEPENDABOT_EXCEPTION_OWNER}" \
			--approval "$${DEPENDABOT_EXCEPTION_APPROVAL}" \
			--reason "$${DEPENDABOT_EXCEPTION_REASON}" \
			--remediation-plan "$${DEPENDABOT_EXCEPTION_REMEDIATION}" \
			$${DEPENDABOT_EXCEPTION_EVIDENCE_NOTE:+--evidence-note "$${DEPENDABOT_EXCEPTION_EVIDENCE_NOTE}"} \
			$${DEPENDABOT_EXCEPTION_FORCE:+--force}'

report-alert-route-observation: ## Render monthly alert-route observation evidence.
	@bash -lc '\
		set -euo pipefail; \
		output="$${ALERT_ROUTE_OBSERVATION_OUTPUT:-}"; \
		if [ -z "$${output}" ]; then \
			echo "error: ALERT_ROUTE_OBSERVATION_OUTPUT is required." >&2; \
			exit 2; \
		fi; \
		for name in \
			ALERT_ROUTE_REVIEWER \
			ALERT_ROUTE_OWNER \
			ALERT_ROUTE_DOWNSTREAM \
			ALERT_ROUTE_SEVERITY \
			ALERT_ROUTE_FALLBACK \
			ALERT_ROUTE_DECISION; do \
			if [ -z "$${!name:-}" ]; then \
				printf "error: %s is required.\\n" "$${name}" >&2; \
				exit 2; \
			fi; \
		done; \
		$(REPO_PYTHON) ./scripts/record_alert_route_observation.py \
			--evidence "$${ALERT_ROUTE_EVIDENCE:-.artifacts/well-architected/evidence.json}" \
			--output "$${output}" \
			$${ALERT_ROUTE_OBSERVATION_JSON_OUTPUT:+--json-output "$${ALERT_ROUTE_OBSERVATION_JSON_OUTPUT}"} \
			$${ALERT_ROUTE_REVIEW_DATE:+--review-date "$${ALERT_ROUTE_REVIEW_DATE}"} \
			$${ALERT_ROUTE_EXPIRY_DATE:+--expiry-date "$${ALERT_ROUTE_EXPIRY_DATE}"} \
			--reviewer "$${ALERT_ROUTE_REVIEWER}" \
			--route-owner "$${ALERT_ROUTE_OWNER}" \
			--downstream-route "$${ALERT_ROUTE_DOWNSTREAM}" \
			--severity-expectations "$${ALERT_ROUTE_SEVERITY}" \
			--fallback "$${ALERT_ROUTE_FALLBACK}" \
			--decision "$${ALERT_ROUTE_DECISION}" \
			$${ALERT_ROUTE_ACTION:+--action "$${ALERT_ROUTE_ACTION}"} \
			$${ALERT_ROUTE_OBSERVATION_FORCE:+--force}'

report-security-account-attestation: ## Render security account attestation evidence.
	@bash -lc '\
		set -euo pipefail; \
		output="$${SECURITY_ACCOUNT_ATTESTATION_OUTPUT:-}"; \
		if [ -z "$${output}" ]; then \
			echo "error: SECURITY_ACCOUNT_ATTESTATION_OUTPUT is required." >&2; \
			exit 2; \
		fi; \
		for name in \
			SECURITY_ACCOUNT_REVIEWER \
			SECURITY_ACCOUNT_OWNER \
			SECURITY_ACCOUNT_HUMAN_ACCESS \
			SECURITY_ACCOUNT_ACTIVE_KEY_DECISION \
			SECURITY_ACCOUNT_PERMISSIONS_BOUNDARY \
			SECURITY_ACCOUNT_APPROVAL; do \
			if [ -z "$${!name:-}" ]; then \
				printf "error: %s is required.\\n" "$${name}" >&2; \
				exit 2; \
			fi; \
		done; \
		$(REPO_PYTHON) ./scripts/record_security_account_attestation.py \
			--evidence "$${SECURITY_ACCOUNT_EVIDENCE:-.artifacts/well-architected/evidence.json}" \
			--output "$${output}" \
			$${SECURITY_ACCOUNT_ATTESTATION_JSON_OUTPUT:+--json-output "$${SECURITY_ACCOUNT_ATTESTATION_JSON_OUTPUT}"} \
			$${SECURITY_ACCOUNT_REVIEW_DATE:+--review-date "$${SECURITY_ACCOUNT_REVIEW_DATE}"} \
			$${SECURITY_ACCOUNT_EXPIRY_DATE:+--expiry-date "$${SECURITY_ACCOUNT_EXPIRY_DATE}"} \
			--reviewer "$${SECURITY_ACCOUNT_REVIEWER}" \
			--security-owner "$${SECURITY_ACCOUNT_OWNER}" \
			--human-access-posture "$${SECURITY_ACCOUNT_HUMAN_ACCESS}" \
			--active-key-decision "$${SECURITY_ACCOUNT_ACTIVE_KEY_DECISION}" \
			--permissions-boundary-decision "$${SECURITY_ACCOUNT_PERMISSIONS_BOUNDARY}" \
			--approval-decision "$${SECURITY_ACCOUNT_APPROVAL}" \
			$${SECURITY_ACCOUNT_ACTION:+--action "$${SECURITY_ACCOUNT_ACTION}"} \
			$${SECURITY_ACCOUNT_ATTESTATION_FORCE:+--force}'

report-production-dr-owner-evidence: ## Render production DR owner evidence.
	@bash -lc '\
		set -euo pipefail; \
		output="$${PRODUCTION_DR_OWNER_OUTPUT:-}"; \
		if [ -z "$${output}" ]; then \
			echo "error: PRODUCTION_DR_OWNER_OUTPUT is required." >&2; \
			exit 2; \
		fi; \
		for name in \
			PRODUCTION_DR_REVIEWER \
			PRODUCTION_DR_OWNER \
			PRODUCTION_DR_ESCALATION_PATH \
			PRODUCTION_DR_RTO_TARGET \
			PRODUCTION_DR_RPO_TARGET \
			PRODUCTION_DR_RECOVERY_ORDER \
			PRODUCTION_DR_COMMUNICATIONS_PLAN \
			PRODUCTION_DR_LATEST_ACCEPTED_DRILL \
			PRODUCTION_DR_NEXT_REVIEW_DATE \
			PRODUCTION_DR_EVIDENCE_RETENTION_LOCATION \
			PRODUCTION_DR_APPROVAL; do \
			if [ -z "$${!name:-}" ]; then \
				printf "error: %s is required.\\n" "$${name}" >&2; \
				exit 2; \
			fi; \
		done; \
		$(REPO_PYTHON) ./scripts/record_production_dr_owner_evidence.py \
			--evidence "$${PRODUCTION_DR_EVIDENCE:-.artifacts/well-architected/evidence.json}" \
			--output "$${output}" \
			$${PRODUCTION_DR_OWNER_JSON_OUTPUT:+--json-output "$${PRODUCTION_DR_OWNER_JSON_OUTPUT}"} \
			$${PRODUCTION_DR_REVIEW_DATE:+--review-date "$${PRODUCTION_DR_REVIEW_DATE}"} \
			$${PRODUCTION_DR_EXPIRY_DATE:+--expiry-date "$${PRODUCTION_DR_EXPIRY_DATE}"} \
			--reviewer "$${PRODUCTION_DR_REVIEWER}" \
			--production-owner "$${PRODUCTION_DR_OWNER}" \
			--escalation-path "$${PRODUCTION_DR_ESCALATION_PATH}" \
			--rto-target "$${PRODUCTION_DR_RTO_TARGET}" \
			--rpo-target "$${PRODUCTION_DR_RPO_TARGET}" \
			--recovery-order "$${PRODUCTION_DR_RECOVERY_ORDER}" \
			--communications-plan "$${PRODUCTION_DR_COMMUNICATIONS_PLAN}" \
			--latest-accepted-drill "$${PRODUCTION_DR_LATEST_ACCEPTED_DRILL}" \
			--next-review-date "$${PRODUCTION_DR_NEXT_REVIEW_DATE}" \
			--evidence-retention-location "$${PRODUCTION_DR_EVIDENCE_RETENTION_LOCATION}" \
			--approval "$${PRODUCTION_DR_APPROVAL}" \
			$${PRODUCTION_DR_ACTION:+--action "$${PRODUCTION_DR_ACTION}"} \
			$${PRODUCTION_DR_OWNER_FORCE:+--force}'

report-quality: ## Run scheduled quality reports and generate fresh artifacts.
	$(MAKE) report-maintainability-trends
	$(MAKE) report-dead-code
	$(MAKE) report-docstrings
	$(MAKE) report-sbom

nightly-quality: ## Alias for the scheduled quality-report battery.
	$(MAKE) report-quality

# k3d edge harness (issue #623). Runs on the host with `uv run` (honours
# UV_PROJECT_ENVIRONMENT) because it needs the host Docker socket; it is
# intentionally not part of test, ci, ci-pr, ci-pr-unprivileged or test-battery.
EDGE_SPIKE_REPORT_DIR ?= .artifacts/edge-spike
.PHONY: test-edge-spike edge-spike-render edge-spike-report

test-edge-spike: ## Run the k3d edge harness on the host (Docker, k3d, kubectl, helm).
	uv run python scripts/k8s_edge_spike.py run --report-dir $(EDGE_SPIKE_REPORT_DIR) --commit-sha "$${EDGE_SPIKE_COMMIT_SHA:-$$(git rev-parse HEAD)}"

edge-spike-render: ## Validate edge harness pins and render its manifests.
	uv run python scripts/k8s_edge_spike.py render

edge-spike-report: ## Recompute the verdict of a saved edge harness report.
	uv run python scripts/k8s_edge_spike.py report --report-dir $(EDGE_SPIKE_REPORT_DIR)

# Read-only external probe of Cloudflare edge TLS (issue 691): HOST=<hostname>.
.PHONY: edge-tls-probe

edge-tls-probe: ## Probe a hostname for HTTPS redirect, TLS 1.2 floor and h2 (HOST=example.com, WAF=1 adds the managed-WAF probe).
	uv run python scripts/edge_tls_probe.py --host "$(HOST)"$(if $(WAF), --waf)

# Read-only measurement of a rollout or a restart from outside: HOST=<hostname>.
.PHONY: measure-site

measure-site: ## Measure codes, versions, gaps and canary weights of a public site until Ctrl-C (HOST=example.com, MINUTES=120, UNTIL_SETTLED=1 stops after the rollout).
	uv run python scripts/measure_site.py --host "$(HOST)"$(if $(MINUTES), --minutes "$(MINUTES)")$(if $(UNTIL_SETTLED), --until-settled)

test-battery:
	$(MAKE) test-pulumi
	$(MAKE) test-repository-catalogs
	$(MAKE) test-repository-fanout
	$(MAKE) test-dispatch-guards
	$(MAKE) test-policy
	$(MAKE) test-quality
	$(MAKE) test-repo-hygiene
	$(MAKE) test-unit
	$(MAKE) test-integration
	$(MAKE) test-coverage
	$(MAKE) test-cli

test: ## Run the faster developer battery without the image build or mutation suite.
	$(MAKE) doctor
	$(MAKE) test-battery

ci-pr: ## Run the full PR battery locally (GitHub splits it into jobs); mutation excluded.
	$(MAKE) doctor
	$(MAKE) build
	$(MAKE) test-battery
	$(MAKE) test-security
	$(MAKE) test-guardrails

ci-pr-unprivileged: ## Run the PR battery without AWS-backed Pulumi credentials.
	$(MAKE) doctor
	$(MAKE) build
	$(MAKE) test-pulumi
	$(MAKE) test-repository-catalogs
	$(MAKE) test-repository-fanout
	$(MAKE) test-dispatch-guards
	$(MAKE) test-policy
	$(MAKE) test-quality
	$(MAKE) test-repo-hygiene
	$(MAKE) test-unit
	$(MAKE) test-integration-unprivileged
	$(MAKE) test-coverage
	$(MAKE) test-cli
	$(MAKE) test-security
	$(MAKE) test-guardrails-unprivileged

# The Local Battery check on GitHub runs only what no other required check
# runs: the preview guardrails. Everything else in ci-pr is its own job.
ci-guardrails:
	$(MAKE) doctor
	$(MAKE) test-guardrails

ci-guardrails-unprivileged:
	$(MAKE) doctor
	$(MAKE) test-guardrails-unprivileged

ci: ## Run the full local battery, including mutation, which never runs on GitHub.
	$(MAKE) ci-pr
	$(MAKE) test-mutation

clean: ## Remove Docker Compose artifacts, Python caches, and build artifacts.
	$(DOCKER_COMPOSE) down -v 2>/dev/null || true
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
	rm -rf .venv policy/.venv dist build *.egg-info 2>/dev/null || true
