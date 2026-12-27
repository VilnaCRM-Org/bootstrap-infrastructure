#!/usr/bin/env bats

# Unit-level checks for the Makefile interface. These tests inspect commands with dry runs so we
# do not require Docker or cloud credentials during CI.

assert_compose_env_file() {
  [[ "$output" == *"docker compose --env-file .env "* ]] \
    || [[ "$output" == *"docker compose --env-file .env.empty "* ]]
}

plain_output() {
  printf '%s' "$1" | sed -E $'s/\\x1B\\[[0-9;]*[mK]//g'
}

assert_help_target() {
  local target="$1"
  local plain
  plain="$(plain_output "$output")"
  printf '%s\n' "$plain" | grep -Eq "^[[:space:]]+${target}[[:space:]]+"
}

@test "make help lists every public target" {
  run make help
  [ "$status" -eq 0 ]
  local expected_targets=(
    all
    build
    ci
    ci-pr
    clean
    doctor
    down
    edge-spike-render
    edge-spike-report
    edge-tls-probe
    measure-site
    help
    nightly-quality
    report-dead-code
    report-docstrings
    report-maintainability-trends
    report-quality
    report-sbom
    sh
    stack-check
    stack-down
    stack-install
    stack-logs
    stack-password
    stack-stop
    stack-test
    stack-tilt
    stack-up
    start
    test
    test-cli
    test-actionlint
    test-architecture
    test-bandit
    test-coverage
    test-dependency-hygiene
    test-deps-security
    test-dockerfile
    test-dispatch-guards
    test-edge-spike
    test-guardrails
    test-lockfile
    test-maintainability
    test-mutation
    test-policy
    test-pulumi
    test-quality
    test-repo-hygiene
    test-ruff
    test-security
    test-secrets
    test-ty
    test-unit
    test-yaml
  )

  for target in "${expected_targets[@]}"; do
    assert_help_target "$target"
  done
}

@test "make all delegates to the help output" {
  run make all
  [ "$status" -eq 0 ]
  [[ "$output" == *"Usage:"* ]]
  [[ "$output" == *"Targets:"* ]]
}

@test "make start uses docker compose with .env" {
  run make -n start
  [ "$status" -eq 0 ]
  [[ "$output" == *"./scripts/prepare_docker_context.py"* ]]
  assert_compose_env_file
  [[ "$output" == *"up -d"* ]]
}

@test "make build builds the Pulumi development image" {
  run make -n build
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"build pulumi"* ]]
}

@test "make doctor checks prerequisites without printing env values" {
  run make -n doctor
  [ "$status" -eq 0 ]
  [[ "$output" == *"COMPOSE_ENV_FILE="* ]]
  [[ "$output" == *"./scripts/doctor.py"* ]]
  [[ "$output" != *"AWS_SECRET_ACCESS_KEY"* ]]
}

@test "make doctor runtime output avoids echoing synthetic secret values when docker is available" {
  if ! command -v docker >/dev/null 2>&1 \
    || ! docker info >/dev/null 2>&1 \
    || ! docker compose version >/dev/null 2>&1; then
    skip "docker runtime is unavailable inside the Bats execution environment"
  fi

  run env AWS_SECRET_ACCESS_KEY=SECRET123 AWS_ACCESS_KEY_ID=KEY123 make doctor
  [ "$status" -eq 0 ]
  [[ "$output" != *"SECRET123"* ]]
  [[ "$output" != *"KEY123"* ]]
}

@test "make sh opens a throwaway shell in the Pulumi container" {
  run make -n sh
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"run --rm pulumi sh"* ]]
}

@test "make down stops docker compose without depending on the env file" {
  run make -n down
  [ "$status" -eq 0 ]
  [[ "$output" == *"docker compose down"* ]]
  [[ "$output" != *"--env-file"* ]]
}

@test "make test-unit executes the unit suite with coverage" {
  run make -n test-unit
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"rm -f .coverage.unit .coverage.unit.*"* ]]
  [[ "$output" == *"pytest -q tests/unit"* ]]
  [[ "$output" == *"PYTEST_ADDOPTS="* ]]
  [[ "$output" == *"coverage report --show-missing"* ]]
  [[ "$output" == *"--fail-under=100"* ]]
}

@test "make test-pulumi executes the structural suite" {
  run make -n test-pulumi
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"pytest -q tests/pulumi"* ]]
}

@test "make test-policy tests the pre-apply guard with full coverage" {
  run make -n test-policy
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"rm -f .coverage.policy .coverage.policy.*"* ]]
  [[ "$output" == *"pytest -q tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_guard_battery.py"* ]]
  [[ "$output" == *"--cov=./scripts"* ]]
  [[ "$output" == *".coverage.policy"* ]]
  [[ "$output" == *"coverage report --show-missing --include='scripts/contabo_preapply_guard.py,scripts/contabo_guard_battery.py' --fail-under=100"* ]]
}

@test "make test-ruff executes Ruff lint and formatting checks" {
  run make -n test-ruff
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"uv run ruff check pulumi scripts tests"* ]]
  [[ "$output" == *"uv run ruff format --check pulumi scripts tests"* ]]
}

@test "make test-edge-spike runs the k3d edge harness on the host" {
  run make -n test-edge-spike
  [ "$status" -eq 0 ]
  [[ "$output" == *"uv run python scripts/k8s_edge_spike.py run --report-dir .artifacts/edge-spike"* ]]
  [[ "$output" == *'--commit-sha "${EDGE_SPIKE_COMMIT_SHA:-$(git rev-parse HEAD)}"'* ]]
  [[ "$output" != *"docker compose"* ]]
}

@test "make edge-tls-probe runs the read-only probe for HOST" {
  run make -n edge-tls-probe HOST=example.test
  [ "$status" -eq 0 ]
  [[ "$output" == *'uv run python scripts/edge_tls_probe.py --host "example.test"'* ]]
  [[ "$output" != *'--waf'* ]]
}

@test "make edge-tls-probe WAF=1 adds the managed-WAF probe" {
  run make -n edge-tls-probe HOST=example.test WAF=1
  [ "$status" -eq 0 ]
  [[ "$output" == *'--host "example.test" --waf'* ]]
}

@test "make measure-site measures HOST and passes its options" {
  run make -n measure-site HOST=example.test
  [ "$status" -eq 0 ]
  [[ "$output" == *'uv run python scripts/measure_site.py --host "example.test"'* ]]
  [[ "$output" != *'--minutes'* ]]
  run make -n measure-site HOST=example.test MINUTES=30 UNTIL_SETTLED=1
  [ "$status" -eq 0 ]
  [[ "$output" == *'--host "example.test" --minutes "30" --until-settled'* ]]
}

@test "make edge-spike helpers render manifests and recompute the report" {
  run make -n edge-spike-render edge-spike-report
  [ "$status" -eq 0 ]
  [[ "$output" == *"uv run python scripts/k8s_edge_spike.py render"* ]]
  [[ "$output" == *"uv run python scripts/k8s_edge_spike.py report --report-dir .artifacts/edge-spike"* ]]
  [[ "$output" != *"docker compose"* ]]
}

@test "make test-maintainability executes Radon and Xenon gates" {
  run make -n test-maintainability
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"uv run radon cc -s -a pulumi scripts"* ]]
  [[ "$output" == *"uv run radon mi -s -n B pulumi scripts"* ]]
  [[ "$output" == *"uv run xenon --max-absolute B --max-modules B --max-average A pulumi scripts"* ]]
}

@test "make test-ty executes the Ty type checker" {
  run make -n test-ty
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"uv run ty check"* ]]
  [[ "$output" == *"--ignore missing-argument"* ]]
  [[ "$output" == *"--ignore invalid-argument-type"* ]]
  [[ "$output" == *"--ignore conflicting-declarations"* ]]
  [[ "$output" == *"pulumi"* ]]
  [[ "$output" == *"scripts"* ]]
}

@test "make test-architecture executes Import Linter with repo-local paths" {
  run make -n test-architecture
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"PYTHONPATH=/workspace/scripts"* ]]
  [[ "$output" == *"uv run lint-imports --config pyproject.toml"* ]]
}

@test "make test-lockfile executes uv lock check" {
  run make -n test-lockfile
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"uv lock --check"* ]]
}

@test "make test-dependency-hygiene executes lockfile and deptry checks" {
  run make -n test-dependency-hygiene
  [ "$status" -eq 0 ]
  [[ "$output" == *"make test-lockfile"* ]]
  [[ "$output" == *"uv run deptry ."* ]]
}

@test "make test-coverage combines suite coverage and enforces branch threshold" {
  run make -n test-coverage
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *".coverage.unit"* ]]
  [[ "$output" == *".coverage.policy"* ]]
  [[ "$output" == *"uv run coverage combine --keep .coverage.unit .coverage.policy"* ]]
  [[ "$output" == *"coverage report --show-missing --fail-under=100"* ]]
}

@test "make test-bandit executes Bandit against runtime sources" {
  run make -n test-bandit
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"uv run bandit -q -c pyproject.toml -r pulumi scripts"* ]]
}

@test "make test-actionlint executes actionlint inside the container" {
  run make -n test-actionlint
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"actionlint -color"* ]]
}

@test "make test-yaml executes yamllint against operational YAML" {
  run make -n test-yaml
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"uv run yamllint -c .yamllint.yml"* ]]
  [[ "$output" == *"docker-compose.yml"* ]]
  [[ "$output" == *"pulumi"* ]]
}

@test "make test-dockerfile executes hadolint" {
  run make -n test-dockerfile
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"hadolint --config .hadolint.yaml Dockerfile"* ]]
}

@test "make test-secrets executes gitleaks against tracked Git content" {
  run make -n test-secrets
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"gitleaks git . --log-opts=\"-1\" --config .gitleaks.toml --no-banner --redact"* ]]

  run make -n test-secrets GITLEAKS_LOG_OPTS="--diff-merges=separate 1111111111111111111111111111111111111111..2222222222222222222222222222222222222222"
  [ "$status" -eq 0 ]
  [[ "$output" == *"gitleaks git . --log-opts=\"--diff-merges=separate 1111111111111111111111111111111111111111..2222222222222222222222222222222222222222\" --config .gitleaks.toml --no-banner --redact"* ]]
}

@test "make test-deps-security executes pip-audit in strict mode" {
  run make -n test-deps-security
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"XDG_CACHE_HOME=/tmp/xdg-cache"* ]]
  [[ "$output" == *"uv run pip-audit --strict"* ]]
}

@test "make test-security delegates to the security scan battery" {
  run make -n test-security
  [ "$status" -eq 0 ]
  [[ "$output" == *"make test-secrets"* ]]
  [[ "$output" == *"make test-deps-security"* ]]
  [[ "$output" == *"make test-bandit"* ]]
}

@test "make test-battery runs the aggregate developer battery" {
  run make -n test-battery
  [ "$status" -eq 0 ]
  [[ "$output" == *"make test-pulumi"* ]]
  [[ "$output" == *"make test-policy"* ]]
  [[ "$output" == *"make test-quality"* ]]
  [[ "$output" == *"make test-repo-hygiene"* ]]
  [[ "$output" == *"make test-unit"* ]]
  [[ "$output" == *"make test-coverage"* ]]
  [[ "$output" == *"make test-cli"* ]]
}

@test "make test-quality delegates to the Rust-based quality suite" {
  run make -n test-quality
  [ "$status" -eq 0 ]
  [[ "$output" == *"make test-ruff"* ]]
  [[ "$output" == *"make test-ty"* ]]
  [[ "$output" == *"make test-maintainability"* ]]
  [[ "$output" == *"make test-architecture"* ]]
  [[ "$output" == *"make test-dependency-hygiene"* ]]
}

@test "make test-repo-hygiene delegates to workflow, yaml, and Dockerfile checks" {
  run make -n test-repo-hygiene
  [ "$status" -eq 0 ]
  [[ "$output" == *"make test-actionlint"* ]]
  [[ "$output" == *"make test-yaml"* ]]
  [[ "$output" == *"make test-dockerfile"* ]]
}

@test "make test-mutation executes the mutation helper script" {
  run env \
    MUTATION_PATHS="scripts/_holds.py" \
    MUTATION_COVERAGE_TARGETS="tests/unit/test_holds.py" \
    MUTATION_RUNNER="uv run pytest -q tests/unit/test_holds.py" \
    make -n test-mutation
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"-e MUTATION_PATHS=\"scripts/_holds.py\""* ]]
  [[ "$output" == *"-e MUTATION_COVERAGE_TARGETS=\"tests/unit/test_holds.py\""* ]]
  [[ "$output" == *"-e MUTATION_RUNNER=\"uv run pytest -q tests/unit/test_holds.py\""* ]]
  [[ "$output" == *"./scripts/run_mutation_tests.py"* ]]
}

@test "make test-cli runs the Bats suite inside the container" {
  run make -n test-cli
  [ "$status" -eq 0 ]
  assert_compose_env_file
  [[ "$output" == *"COMPOSE_TARGET=test"* ]]
  [[ "$output" == *"bats tests/unit"* ]]
}

@test "make test runs the aggregate local battery" {
  run make -n test
  [ "$status" -eq 0 ]
  [[ "$output" == *"make doctor"* ]]
  [[ "$output" == *"make test-battery"* ]]
}

@test "make ci runs the full local equivalent of the pull-request CI battery" {
  run make -n ci
  [ "$status" -eq 0 ]
  [[ "$output" == *"make ci-pr"* ]]
  [[ "$output" == *"make test-mutation"* ]]
}

@test "make ci-pr runs the non-mutation PR battery" {
  run make -n ci-pr
  [ "$status" -eq 0 ]
  [[ "$output" == *"make doctor"* ]]
  [[ "$output" == *"make build"* ]]
  [[ "$output" == *"make test-battery"* ]]
  [[ "$output" != *"make test-mutation"* ]]
}

@test "make ci-guardrails runs only the offline guard run" {
  run make -n ci-guardrails
  [ "$status" -eq 0 ]
  [[ "$output" == *"make doctor"* ]]
  [[ "$output" == *"./scripts/contabo_guard_battery.py"* ]]
  [[ "$output" != *"make test-unit"* ]]
  [[ "$output" != *"make test-mutation"* ]]
}

@test "make clean removes compose state and Python build artifacts" {
  run make -n clean
  [ "$status" -eq 0 ]
  [[ "$output" == *"docker compose down -v"* ]]
  [[ "$output" == *"find . -type d -name __pycache__"* ]]
  [[ "$output" == *"find . -type f -name \"*.pyc\""* ]]
  [[ "$output" == *"rm -rf .venv dist build *.egg-info"* ]]
}

@test "make report-quality delegates to every scheduled quality report" {
  run make -n report-quality
  [ "$status" -eq 0 ]
  [[ "$output" == *"make report-maintainability-trends"* ]]
  [[ "$output" == *"make report-dead-code"* ]]
  [[ "$output" == *"make report-docstrings"* ]]
  [[ "$output" == *"make report-sbom"* ]]
}

@test "make nightly-quality delegates to the quality report battery" {
  run make -n nightly-quality
  [ "$status" -eq 0 ]
  [[ "$output" == *"make report-quality"* ]]
}

@test "make report-maintainability-trends generates the Wily report" {
  run make -n report-maintainability-trends
  [ "$status" -eq 0 ]
  [[ "$output" == *"./scripts/report_maintainability_trends.py"* ]]
  [[ "$output" == *"QUALITY_ARTIFACT_DIR="* ]]
}

@test "make report-dead-code executes Vulture with repo config" {
  run make -n report-dead-code
  [ "$status" -eq 0 ]
  [[ "$output" == *"uv run vulture --config pyproject.toml"* ]]
  [[ "$output" == *'status=$?'* ]]
  [[ "$output" == *'"$status" -ne 3'* ]]
  [[ "$output" == *"vulture.txt"* ]]
}

@test "make report-docstrings executes docstr-coverage with repo config" {
  run make -n report-docstrings
  [ "$status" -eq 0 ]
  [[ "$output" == *"uv run docstr-coverage "* ]]
  [[ "$output" == *"docstr-coverage.txt"* ]]
}

@test "make report-sbom generates a CycloneDX SBOM" {
  run make -n report-sbom
  [ "$status" -eq 0 ]
  [[ "$output" == *"uv run cyclonedx-py environment"* ]]
  [[ "$output" == *"python-environment.cdx.json"* ]]
}

@test "make test-guardrails runs the pre-apply guard offline" {
  run make -n test-guardrails

  [ "$status" -eq 0 ]
  [[ "$output" == *"uv run python ./scripts/contabo_guard_battery.py"* ]]
  [[ "$output" != *" -e "* ]]
}

@test "make stack-up passes only the options that were given" {
  local script='uv run python ./scripts/platform_local.py'
  run make -n stack-up
  [ "$status" -eq 0 ]
  [[ "$output" == *"$script up --name \"vilna-local\""* ]]
  [[ "$output" != *'--http-port'* ]]
  [[ "$output" != *'--registry-port'* ]]
  run make -n stack-up HTTP_PORT=8080 REGISTRY_PORT=5113 TIMEOUT=1800 SERVICES=crm \
    WITH=kafka CHECKOUT='crm=/a website=/b'
  [ "$status" -eq 0 ]
  [[ "$output" == *'--http-port "8080" --registry-port "5113" --timeout "1800" --with "kafka"'* ]]
  [[ "$output" == *'--checkout "crm=/a" --checkout "website=/b" --services "crm"'* ]]
}

@test "make stack targets call their command" {
  local script='uv run python ./scripts/platform_local.py' name
  for name in test stop down tilt password check; do
    run make -n "stack-$name"
    [ "$status" -eq 0 ]
    [[ "$output" == *"$script $name"* ]]
  done
  run make -n stack-install SERVICE=crm STACK_NAME=pr
  [[ "$output" == *"$script install \"crm\" --name \"pr\""* ]]
  run make -n stack-logs SERVICE=api
  [[ "$output" == *"$script logs \"api\""* ]]
}

@test "make test-platform-guardrails installs trivy and passes the approval" {
  run make -n test-platform-guardrails
  [ "$status" -eq 0 ]
  [[ "$output" == *"--only trivy"* ]]
  [[ "$output" == *"platform_guardrails.py check"* ]]
  [[ "$output" == *'--approved "false"'* ]]
  run make -n test-platform-guardrails PLATFORM_REMOVAL_APPROVED=true
  [[ "$output" == *'--approved "true"'* ]]
}

@test "make test-platform-upkeep checks the Kubernetes version, the exemptions and the branches" {
  run make -n test-platform-upkeep
  [ "$status" -eq 0 ]
  [[ "$output" == *"k3s_upgrades.py check --warn"* ]]
  [[ "$output" == *"--only helm"* ]]
  [[ "$output" == *"addon_exemptions.py"* ]]
  [[ "$output" == *"platform_deploy_branches.py"* ]]
}

@test "make report-owners renders the add-ons and writes the report" {
  run make -n report-owners
  [ "$status" -eq 0 ]
  [[ "$output" == *"platform_versions.py render"* ]]
  [[ "$output" == *"platform_evidence.py owners"* ]]
}
