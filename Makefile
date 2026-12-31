# Parameters
PROJECT            = bootstrap-infrastructure
ENV_FILE           = .env
EMPTY_ENV_FILE     = .env.empty
COMPOSE_SERVICE   ?= pulumi
CHARTS_COMPOSE_SERVICE ?= charts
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
REPO_PYTHON      ?= python3
COVERAGE_OPTS            ?= --cov=./pulumi --cov-report=term-missing
UNIT_COVERAGE_INCLUDE    ?= pulumi/*,scripts/*
UNIT_COVERAGE_OPTS       ?= $(COVERAGE_OPTS) --cov=./scripts
# The guard in front of every apply of pulumi/clusters, and its offline run.
POLICY_TESTS             ?= tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_guard_battery.py tests/unit/test_contabo_clusters_zero_trust_program.py tests/unit/test_contabo_clusters_edge_switches_program.py
POLICY_COVERAGE_INCLUDE  ?= scripts/contabo_preapply_guard.py,scripts/contabo_guard_battery.py
TOTAL_COVERAGE_INCLUDE   ?= pulumi/*,scripts/*
BRANCH_COVERAGE_MIN      ?= 100
QUALITY_ARTIFACT_DIR     ?= .artifacts/quality
SBOM_ARTIFACT_DIR        ?= .artifacts/sbom
DOCSTRING_PATHS          ?= pulumi scripts
WILY_TARGETS             ?= pulumi scripts
YAML_LINT_PATHS          ?= .github/workflows .github/actionlint.yaml docker-compose.yml pulumi .hadolint.yaml .yamllint.yml
MUTATION_TEST_TARGETS    ?= tests/unit/test_canary_gate.py tests/unit/test_holds.py tests/unit/test_soak.py
MUTATION_TESTS_DIR       ?= tests/unit
UNIT_COVERAGE_ENV         = -e COVERAGE_FILE=/workspace/.coverage.unit \
	-e COVERAGE_RCFILE=/workspace/.coveragerc
POLICY_COVERAGE_ENV       = -e COVERAGE_FILE=/workspace/.coverage.policy \
	-e COVERAGE_RCFILE=/workspace/.coveragerc
TOTAL_COVERAGE_ENV        = -e COVERAGE_FILE=/workspace/.coverage.total \
	-e COVERAGE_RCFILE=/workspace/.coveragerc

# Misc
.DEFAULT_GOAL     = help
.RECIPEPREFIX    +=
.PHONY: help doctor build start sh down ci ci-pr ci-guardrails nightly-quality report-quality \
        report-maintainability-trends report-dead-code report-docstrings \
        report-sbom \
        state-backend-init state-backend-preview state-backend-up \
        state-backend-migrate state-backend-init-stacks contabo-network-check \
        cluster-secrets-generate cluster-secrets-argocd cluster-secrets-check \
        cluster-secrets-verify-escrow \
        test-quality test-ruff test-ty test-maintainability \
        test-architecture test-dependency-hygiene test-lockfile test-coverage \
        test-bandit test-actionlint test-yaml test-dockerfile \
        test-deps-security test-guardrails test-security test-secrets test-repo-hygiene \
        test-dispatch-guards test-unit test-pulumi test-policy test-mutation test-battery test-cli test all clean

all: help ## Display help (default goal).

help: ## Display the available Make targets.
	@printf "\033[33mUsage:\033[0m\n  make [target] [arg=\"val\"...]\n\n\033[33mTargets:\033[0m\n"
	@grep -E '^[-a-zA-Z0-9_\.\/]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[32m%-15s\033[0m %s\n", $$1, $$2}'

doctor: ## Check local prerequisites and effective paths without printing secrets.
	@COMPOSE_ENV_FILE="$(COMPOSE_ENV_FILE)" COMPOSE_SERVICE="$(COMPOSE_SERVICE)" $(REPO_PYTHON) ./scripts/doctor.py

build: ## Build the Pulumi development image used by local and CI checks.
	$(COMPOSE) build $(COMPOSE_SERVICE)

start: ## Prepare the Docker-backed workspace and start the Pulumi development environment.
	$(REPO_PYTHON) ./scripts/prepare_docker_context.py
	$(COMPOSE) up -d

sh: ## Open a shell inside the Pulumi container.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) sh

down: ## Stop the Docker Compose environment.
	$(DOCKER_COMPOSE) down

test-unit: ## Execute the unit tests of the scripts and the Pulumi programs.
	rm -f .coverage.unit .coverage.unit.*
	$(COMPOSE) run --rm $(UNIT_COVERAGE_ENV) -e PYTEST_ADDOPTS="$(UNIT_COVERAGE_OPTS)" \
		$(COMPOSE_SERVICE) uv run pytest -q tests/unit
	$(COMPOSE) run --rm $(UNIT_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --include='$(UNIT_COVERAGE_INCLUDE)' --fail-under=100

test-pulumi: ## Perform structural checks on workflows, Makefile and project files.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run pytest -q tests/pulumi

test-dispatch-guards: ## Verify workflow_dispatch workflows carry the dispatch guard and keep inputs out of run.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/workflow_dispatch_inventory.py --check --format markdown

test-policy: ## Test the Contabo pre-apply guard, which every apply must pass, at 100% coverage.
	rm -f .coverage.policy .coverage.policy.*
	$(COMPOSE) run --rm $(POLICY_COVERAGE_ENV) -e PYTEST_ADDOPTS="--cov=./scripts --cov-report=" \
		$(COMPOSE_SERVICE) uv run pytest -q $(POLICY_TESTS)
	$(COMPOSE) run --rm $(POLICY_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --include='$(POLICY_COVERAGE_INCLUDE)' --fail-under=100

.PHONY: test-platform-versions
test-platform-versions: ## Check platform pins, run pin-policy fixtures, render the fixture diff and run kubeconform; check the event envelope of contracts/ and that it changes only additively.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py ci \
		--repo-root . --output-dir .artifacts/platform-versions \
		$(if $(strip $(PLATFORM_VERSIONS_BASE_ROOT)),--base-root "$(PLATFORM_VERSIONS_BASE_ROOT)")
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_event_envelope.py \
		$(if $(strip $(PLATFORM_VERSIONS_BASE_ROOT)),--base-root "$(PLATFORM_VERSIONS_BASE_ROOT)")

PLATFORM_REMOVAL_APPROVED ?= false

.PHONY: test-platform-guardrails
test-platform-guardrails: ## Check RBAC reasons, stateful objects, critical findings and what each workload lacks in the add-on renders (GR001-GR007); run make test-platform-versions first.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py install-tools \
		--pins platform/versions.yaml --dest .artifacts/platform-versions/tools --only trivy
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_guardrails.py check \
		--approved "$(PLATFORM_REMOVAL_APPROVED)"

.PHONY: test-platform-upkeep
test-platform-upkeep: ## Check the age of Kubernetes (a warning until the owner has decided the upgrade), compare the add-ons with the register of exemptions, and check that every service of prod has its branch deploy/prod.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/k3s_upgrades.py check --warn
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py install-tools \
		--pins platform/versions.yaml --dest .artifacts/platform-versions/tools --only helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/addon_exemptions.py \
		--helm .artifacts/platform-versions/tools/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_deploy_branches.py

.PHONY: report-owners
report-owners: ## Write the requests by owner and the cost ledger total to .artifacts/evidence/owners.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py install-tools \
		--pins platform/versions.yaml --dest .artifacts/platform-versions/tools --only helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py render \
		--pins platform/versions.yaml --out .artifacts/evidence-render
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_evidence.py owners \
		--render-dir .artifacts/evidence-render --out .artifacts/evidence/owners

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

PLATFORM_TREE_TESTS ?= tests/unit/test_platform_tree.py tests/unit/test_platform_tree_cluster.py tests/unit/test_platform_tenancy.py tests/unit/test_platform_tenancy_e2e.py tests/unit/test_platform_services.py tests/unit/test_platform_digest_e2e.py tests/unit/test_platform_chart_smoke.py tests/unit/test_platform_rollouts_smoke.py tests/unit/test_platform_secrets_e2e.py tests/unit/test_platform_edge.py tests/unit/test_platform_edge_tls_client.py tests/unit/test_platform_canary_e2e.py tests/unit/test_platform_admission.py tests/unit/test_platform_observability.py tests/unit/test_platform_flags.py tests/unit/test_platform_budget.py tests/unit/test_platform_local.py tests/unit/test_platform_local_config.py tests/unit/test_platform_local_data.py tests/unit/test_platform_local_api.py tests/unit/test_platform_local_workflows.py tests/unit/test_platform_event_envelope.py tests/unit/test_platform_messaging.py tests/unit/test_platform_messaging_e2e.py tests/unit/test_platform_databases.py
PLATFORM_TREE_COVERAGE_ENV = -e COVERAGE_FILE=/workspace/.coverage.platform-tree -e COVERAGE_RCFILE=/workspace/.coveragerc
PLATFORM_TENANCY_TOOLS ?= .artifacts/platform-tenancy/tools
OBSERVABILITY_RULES = .artifacts/observability
OBSERVABILITY_TESTS = services_test.yaml alerts_test.yaml drop_test.yaml
# Turns on what every environment has off, to test its rules (docs/alert-bridge.md).
OBSERVABILITY_OPTIONS = tests/fixtures/platform/observability/options.yaml
OBSERVABILITY_OPTIONS_TESTS = options_test.yaml capacity_test.yaml
VMALERT_TOOL_IMAGE = docker.io/victoriametrics/vmalert-tool:v1.157.0@sha256:37b1f648479ce1e5cec1f808cd37e2e9f94db420adca4e55a31252e62d7d3a1b
CLUSTER ?= k3d
# proxyImage of platform/addons/uptime-page (issue 475); a unit test compares them.
UPTIME_PROXY_IMAGE = docker.io/nginxinc/nginx-unprivileged:1.30.6-alpine-slim@sha256:5d8bb9437d74a600ec5dbf90c035451c724dc33eac8d3a71078f6f8612c345f6

# The images of platform/addons/logs, of charts/flag-events and of the observability rules.
VECTOR_IMAGE = ghcr.io/vectordotdev/vector:0.63.0-distroless-static@sha256:44d58adfe4f30fee3e4a565c6c196a5b51f8407790e7cd2980adc666bdd997c8
PLATFORM_LOGS = platform/addons/logs
FLAG_EVENTS = charts/flag-events

.PHONY: test-platform-logs test-platform-logs-start test-platform-logs-split test-platform-logs-safe platform-log-names platform-log-names-own test-platform-logs-reader test-platform-metrics-view test-flag-events
.PHONY: test-platform-tree test-platform-tenancy test-platform-cluster
test-platform-tree: ## Check the platform tree offline (PT001-PT014, PT017), size the database connections and run its unit tests at 100% coverage.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tree.py check
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_databases.py size
	rm -f .coverage.platform-tree .coverage.platform-tree.*
	$(COMPOSE) run --rm $(PLATFORM_TREE_COVERAGE_ENV) -e PYTEST_ADDOPTS="--cov=./scripts --cov-report=" \
		$(COMPOSE_SERVICE) uv run pytest -q -rs $(PLATFORM_TREE_TESTS)
	$(COMPOSE) run --rm $(PLATFORM_TREE_COVERAGE_ENV) \
		$(COMPOSE_SERVICE) uv run coverage report --show-missing --include='scripts/platform_tree.py,scripts/platform_tenancy.py,scripts/platform_services.py,scripts/platform_digest_e2e.py,scripts/platform_chart_smoke.py,scripts/platform_rollouts_smoke.py,scripts/platform_secrets_e2e.py,scripts/platform_edge.py,scripts/platform_canary_e2e.py,scripts/platform_admission.py,scripts/platform_observability.py,scripts/platform_local.py,scripts/platform_local_config.py,scripts/platform_local_data.py,scripts/platform_budget.py,scripts/platform_databases.py,scripts/platform_event_envelope.py,scripts/platform_messaging_e2e.py' --fail-under=100

test-platform-logs: ## Run the pipeline and the alerts of the add-on logs in Vector and vmalert-tool, without a network.
	mkdir -p $(OBSERVABILITY_RULES)
	python3 ./tests/docker/logs/masking_cases.py > $(OBSERVABILITY_RULES)/masking.json
	python3 ./tests/docker/logs/masking_compare.py
	python3 ./tests/docker/logs/worst_lines.py
	docker run --rm --network none -e VECTOR_NODE_NAME=node-test -v "$(CURDIR)/$(PLATFORM_LOGS):/logs:ro" \
		-v "$(CURDIR)/$(OBSERVABILITY_RULES)/masking.json:/masking.json:ro" \
		-v "$(CURDIR)/$(PLATFORM_LOGS)/files/names.csv:/etc/vector/names.csv:ro" \
		$(VECTOR_IMAGE) test /logs/files/collect.yaml /logs/files/archive.yaml /logs/tests/vector.yaml /masking.json
	docker run --rm --network none -v "$(CURDIR)/$(PLATFORM_LOGS):/logs:ro" \
		-v "$(CURDIR)/tests/fixtures/platform/logs/token:/etc/cloudflare:ro" \
		$(VECTOR_IMAGE) test /logs/files/blocks.yaml /logs/tests/blocks.yaml
	docker run --rm --network none -v "$(CURDIR)/$(PLATFORM_LOGS):/logs:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files='/logs/tests/alerts*.yaml'

test-platform-logs-start: ## Start the add-on logs on three made-up nodes full of old logs, with the memory limits of the chart: no kill and no lost line.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py install-tools \
		--pins platform/versions.yaml --dest $(PLATFORM_TENANCY_TOOLS) --only helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./tests/docker/logs/first_start.py \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --rendered $(OBSERVABILITY_RULES)/logs-first-start.json
	python3 ./tests/docker/logs/first_start.py --rendered $(OBSERVABILITY_RULES)/logs-first-start.json

test-platform-logs-split: ## Give the collector of the add-on logs lines in pieces, also over a new file and a restart: a marker comes out, never a part of the text.
	python3 ./tests/docker/logs/split_lines.py

test-platform-logs-safe: ## Send lines with secrets that no masking rule finds through the collector: the record for readers holds nothing of their text.
	python3 ./tests/docker/logs/safe_lines.py

platform-log-names: ## Make the list of names that a safe log record may hold, from the source of the services on main. Needs the network.
	rm -rf .artifacts/log-names
	mkdir -p .artifacts/log-names
	for name in user-service api-gateway-service; do \
		git clone --quiet --depth 1 --no-checkout "https://github.com/VilnaCRM-Org/$$name" ".artifacts/log-names/$$name" || exit 1; done
	python3 ./scripts/platform_log_names.py --platform .artifacts/log-names/user-service .artifacts/log-names/api-gateway-service

platform-log-names-own: ## Write the rows of the platform in that list again, from the scripts of the add-ons and scripts/platform_log_programs.csv. Needs no network.
	python3 ./scripts/platform_log_names.py --platform

test-platform-logs-reader: ## Ask for log lines through the proxy of the readers, with the pinned store and proxy: only safe records come back.
	python3 ./tests/docker/logs/reader.py

test-platform-metrics-view: ## Ask the metrics through the proxy of the cluster view, with the pinned store and proxy: queries pass, writes and deletes do not.
	python3 ./tests/docker/metrics-view/paths.py

test-flag-events: ## Run the pipeline and the alerts of the prepared chart flag-events in Vector and vmalert-tool, without a network.
	docker run --rm --network none \
		-v "$(CURDIR)/$(FLAG_EVENTS):/chart:ro" -v "$(CURDIR)/$(FLAG_EVENTS)/tests/login:/etc/kafka-login:ro" \
		$(VECTOR_IMAGE) test /chart/files/ship.yaml /chart/tests/vector.yaml
	docker run --rm --network none -v "$(CURDIR)/$(FLAG_EVENTS):/chart:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/chart/tests/alerts.yaml

test-platform-tenancy: ## Render and check the tenancy chart and catalog (TN001-TN017) with the pinned helm, on the repository and the fixture catalog, and the Argo CD render priority (PT013) and the Prometheus operator CRDs (PT016); unit-test every add-on chart that has a tests directory with helm-unittest, and the observability and flags rules with vmalert-tool; test the proxy of the uptime page in its image; check that every metric of the alerts and dashboards is collected and that the requests fit the memory budget; check the enabled edge render (ED001-ED012).
	$(MAKE) test-platform-logs
	$(MAKE) test-platform-logs-start
	$(MAKE) test-platform-logs-split
	$(MAKE) test-platform-logs-safe
	$(MAKE) test-platform-logs-reader
	$(MAKE) test-platform-metrics-view
	$(MAKE) test-flag-events
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_versions.py install-tools \
		--pins platform/versions.yaml --dest $(PLATFORM_TENANCY_TOOLS) --only helm,helm-unittest
	$(COMPOSE) run --rm -e HELM_PLUGINS=/workspace/$(PLATFORM_TENANCY_TOOLS)/helm-plugins $(COMPOSE_SERVICE) \
		$(PLATFORM_TENANCY_TOOLS)/bin/helm unittest $(patsubst %/tests,%,$(wildcard platform/addons/*/tests)) $(FLAG_EVENTS) charts/alert-bridge
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --out $(OBSERVABILITY_RULES)/rules.yaml \
		--tests $(OBSERVABILITY_TESTS:%=tests/fixtures/platform/observability/%)
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES):/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest $(OBSERVABILITY_TESTS:%=--files=/rules/%)
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env local --out $(OBSERVABILITY_RULES)/local/rules.yaml \
		--tests tests/fixtures/platform/observability/certificates_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env prod --values $(OBSERVABILITY_OPTIONS) \
		--out $(OBSERVABILITY_RULES)/options/rules.yaml \
		--tests $(OBSERVABILITY_OPTIONS_TESTS:%=tests/fixtures/platform/observability/%)
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/options:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest $(OBSERVABILITY_OPTIONS_TESTS:%=--files=/rules/%)
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/local:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/certificates_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --out $(OBSERVABILITY_RULES)/shadow/rules.yaml \
		--values tests/fixtures/platform/observability/shadow-values.yaml \
		--tests tests/fixtures/platform/observability/shadow_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/shadow:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/shadow_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env local --out $(OBSERVABILITY_RULES)/local/rules.yaml \
		--tests tests/fixtures/platform/observability/databases_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/local:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/databases_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env prod --out $(OBSERVABILITY_RULES)/messaging/rules.yaml \
		--values tests/fixtures/platform/observability/messaging-values.yaml \
		--tests tests/fixtures/platform/observability/messaging_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/messaging:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/messaging_test.yaml
	docker run --rm --network none -v "$(CURDIR)/platform/addons/uptime-page/files:/etc/uptime-page:ro" \
		-v "$(CURDIR)/tests/fixtures/platform/uptime-page:/test:ro" --read-only --cap-drop ALL \
		--user 65532:65532 --tmpfs /tmp:size=4m,mode=1777 --entrypoint sh $(UPTIME_PROXY_IMAGE) /test/proxy_test.sh
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py rules --addon flags \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --env local --out $(OBSERVABILITY_RULES)/flags/rules.yaml \
		--tests tests/fixtures/platform/observability/flags_test.yaml
	docker run --rm --network none -v "$(CURDIR)/$(OBSERVABILITY_RULES)/flags:/rules:ro" $(VMALERT_TOOL_IMAGE) \
		unittest --files=/rules/flags_test.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py lint \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py lint \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --values tests/fixtures/platform/observability/messaging-values.yaml
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_observability.py lint \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --values $(OBSERVABILITY_OPTIONS)
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_budget.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tenancy.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tenancy.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm --catalog-extra tests/fixtures/platform/tenancy/tenants \
		--catalog-extra tests/fixtures/platform/tenancy/shadow
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_tree.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/platform_edge.py check \
		--helm $(PLATFORM_TENANCY_TOOLS)/bin/helm

test-platform-cluster: ## Run the disposable k3d or kind Argo CD e2e on the host (needs Docker); CLUSTER=k3d|kind, or canary for the measured canary on k3d (about an hour).
	uv run python ./scripts/platform_tree.py e2e --cluster $(if $(filter canary,$(CLUSTER)),k3d --canary,$(CLUSTER))

# Local development cluster (docs/local-cluster.md). No cloud account is needed.
STACK_NAME    ?= vilna-local
HTTP_PORT     ?=
REGISTRY_PORT ?=
TIMEOUT       ?=
SERVICES      ?=
SERVICE       ?= website
WITH          ?=
CHECKOUT      ?=
STACK_ARGS = --name "$(STACK_NAME)" $(if $(HTTP_PORT),--http-port "$(HTTP_PORT)") $(if $(REGISTRY_PORT),--registry-port "$(REGISTRY_PORT)") $(if $(TIMEOUT),--timeout "$(TIMEOUT)") $(if $(WITH),--with "$(WITH)") $(foreach item,$(CHECKOUT),--checkout "$(item)")
STACK_RUN  = @uv run python ./scripts/platform_local.py

.PHONY: stack-up stack-test stack-logs stack-down stack-stop stack-tilt stack-password stack-check stack-install
stack-up: ## Start the local k3d cluster with the services of local/services.yaml (needs Docker); SERVICES=website,crm WITH=databases,kafka,valkey,flags HTTP_PORT=8080.
	$(STACK_RUN) up $(STACK_ARGS) --services "$(SERVICES)"

stack-test: ## Check the running local cluster: hosts, seed data and the rule for Secrets.
	$(STACK_RUN) test $(STACK_ARGS)

stack-logs: ## Print the logs of one service of the local cluster; SERVICE=website, or api.
	$(STACK_RUN) logs "$(SERVICE)" $(STACK_ARGS)

stack-stop: ## Stop the local cluster and keep its images and data for the next stack-up.
	$(STACK_RUN) stop $(STACK_ARGS)

stack-down: ## Delete the local cluster, its registry and its data.
	$(STACK_RUN) down $(STACK_ARGS)

stack-tilt: ## Start the local cluster with Tilt, which rebuilds a service when its checkout changes; SERVICES=website,crm.
	$(STACK_RUN) tilt $(STACK_ARGS) --services "$(SERVICES)"

stack-password: ## Show the generated sign-in of the demo user of the local cluster.
	$(STACK_RUN) password $(STACK_ARGS)

stack-check: ## Check the files of the local cluster offline: pins, services, no AWS (S10.5).
	$(STACK_RUN) check

stack-install: ## Install CHECKOUT=<service>=<directory> as SERVICE into a throwaway cluster and delete it (S36.32).
	$(STACK_RUN) install "$(SERVICE)" $(STACK_ARGS)

# The Go and Rust programs under components/ run on the host: go.mod and
# rust-toolchain.toml pin the compilers. They are not part of test, ci-pr or ci.
.PHONY: test-github-verify test-ab-analysis
test-github-verify: ## Check and test the metric plugin github-verify with the race detector (needs Go and a C compiler).
	cd components/github-verify && test -z "$$(gofmt -l . | tee /dev/stderr)"
	cd components/github-verify && go vet ./...
	cd components/github-verify && CGO_ENABLED=1 go test -race ./...

test-ab-analysis: ## Check and test the A/B analysis job (needs rustup).
	cd components/ab-analysis && cargo fmt --check
	cd components/ab-analysis && cargo clippy --locked --all-targets -- -D warnings
	cd components/ab-analysis && cargo test --locked

.PHONY: test-platform-databases
test-platform-databases: ## Check the versions of PostgreSQL and run the drills of the databases on a disposable k3d cluster (needs Docker and about 3 GB of memory; see docs/databases.md)
	uv run python ./scripts/platform_databases.py versions
	uv run python ./scripts/platform_databases_e2e.py

.PHONY: test-platform-messaging
test-platform-messaging: ## Run the drills of Kafka and Valkey on a disposable k3d cluster with three nodes (needs Docker and about 6 GB of memory; see docs/kafka.md).
	uv run python ./scripts/platform_messaging_e2e.py

test-ruff: ## Run Ruff lint and format checks against Python sources.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run ruff check pulumi scripts tests
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run ruff format --check pulumi scripts tests

# Ty still needs a few targeted ignores for Pulumi's dynamic resource APIs and
# the coverage bootstrap shim: missing-argument, invalid-argument-type, and
# conflicting-declarations are false positives there, not blanket suppressions.
# pulumi/clusters and pulumi/state-backend import SDKs that are generated or
# installed per project at run time (issue 749), so ty cannot resolve them.
test-ty: ## Run the Ty static type checker against Python sources.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run ty check \
		--extra-search-path scripts \
		--extra-search-path pulumi \
		--ignore missing-argument \
		--ignore invalid-argument-type \
		--ignore conflicting-declarations \
		--exclude pulumi/clusters \
		--exclude pulumi/state-backend \
		pulumi scripts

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

# The Rust programs under components/ run on the host: rust-toolchain.toml pins the
# compiler. They are not part of test, ci-pr or ci.
.PHONY: test-alert-bridge prove-alert-bridge simulate-canary
test-alert-bridge: ## Check and test the alert bridge (needs rustup).
	cd components/alert-bridge && cargo fmt --check
	cd components/alert-bridge && cargo clippy --locked --all-targets -- -D warnings
	cd components/alert-bridge && cargo test --locked

prove-alert-bridge: ## Prove the way from a metric to an issue and a flag kill with real programs (needs Docker and helm).
	docker build -t alert-bridge:e2e components/alert-bridge
	uv run python tests/docker/alert-bridge/prove.py --image alert-bridge:e2e

simulate-canary: ## Show how often the visitor latency rule stops a good canary with little traffic.
	uv run python scripts/canary_simulation.py --runs 1000

.PHONY: test-runbooks
test-runbooks: ## Check the runbook inventory, owners, drill dates, links and named commands (S22.4); prints what was never tried live.
	uv run python scripts/runbook_inventory.py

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
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run radon cc -s -a pulumi scripts
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run radon mi -s -n B pulumi scripts
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run xenon --max-absolute B --max-modules B --max-average A pulumi scripts

test-architecture: ## Enforce import-direction contracts for the scripts.
	$(COMPOSE) run --rm -e PYTHONPATH=/workspace/scripts \
		$(COMPOSE_SERVICE) uv run lint-imports --config pyproject.toml

test-lockfile: ## Require dependency metadata and uv.lock to stay in sync.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv lock --check

test-dependency-hygiene: ## Catch stale, missing, and misplaced Python dependencies.
	$(MAKE) test-lockfile
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run deptry .

test-coverage: ## Enforce combined branch coverage after the unit and policy suites run.
	$(COMPOSE) run --rm $(TOTAL_COVERAGE_ENV) $(COMPOSE_SERVICE) bash -lc '\
		if [ ! -f .coverage.unit ] || [ ! -f .coverage.policy ]; then \
			echo "error: run test-unit and test-policy before test-coverage" >&2; \
			exit 1; \
		fi; \
		uv run coverage combine --keep .coverage.unit .coverage.policy >/dev/null \
		&& uv run coverage report --show-missing --fail-under=$(BRANCH_COVERAGE_MIN) --include="$(TOTAL_COVERAGE_INCLUDE)"'

test-bandit: ## Lint Python sources for common security hazards.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run bandit -q -c pyproject.toml -r pulumi scripts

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

test-security: ## Run secret, dependency, and workflow security checks.
	$(MAKE) test-secrets
	$(MAKE) test-deps-security
	$(MAKE) test-bandit

test-guardrails: ## Run the Contabo pre-apply guard offline: committed files pass, bad previews are refused.
	$(COMPOSE) run --rm $(COMPOSE_SERVICE) uv run python ./scripts/contabo_guard_battery.py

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

test-mutation: ## Mutate the promotion gates and require their tests to notice.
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

report-quality: ## Run scheduled quality reports and generate fresh artifacts.
	$(MAKE) report-maintainability-trends
	$(MAKE) report-dead-code
	$(MAKE) report-docstrings
	$(MAKE) report-sbom

nightly-quality: ## Alias for the scheduled quality-report battery.
	$(MAKE) report-quality

# k3d edge harness (issue #623). Runs on the host with `uv run` (honours
# UV_PROJECT_ENVIRONMENT) because it needs the host Docker socket; it is
# intentionally not part of test, ci, ci-pr or test-battery.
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
	$(MAKE) test-dispatch-guards
	$(MAKE) test-policy
	$(MAKE) test-quality
	$(MAKE) test-repo-hygiene
	$(MAKE) test-unit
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

# The Local Battery check on GitHub runs only what no other required check
# runs: the offline guard run. Everything else in ci-pr is its own job.
ci-guardrails:
	$(MAKE) doctor
	$(MAKE) test-guardrails

ci: ## Run the full local battery, including mutation, which never runs on GitHub.
	$(MAKE) ci-pr
	$(MAKE) test-mutation

clean: ## Remove Docker Compose artifacts, Python caches, and build artifacts.
	$(DOCKER_COMPOSE) down -v 2>/dev/null || true
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
	rm -rf .venv dist build *.egg-info 2>/dev/null || true
