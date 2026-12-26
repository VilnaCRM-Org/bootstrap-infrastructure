# Stories: issue-354-backend-platform

| Story | Requirements | Files |
| --- | --- | --- |
| S1 Tenants | R2, R3 | `platform/tenancy/`, `platform/projects/`, `scripts/platform_tenancy.py`, `scripts/platform_services.py` |
| S2 Rollouts controllers | R4 | `platform/addons/argo-rollouts-*/`, `platform/rbac/` |
| S3 Secrets and admission | R5, R6, R7 | `platform/addons/sealed-secrets/`, `platform/addons/admission-policies/`, `scripts/platform_chart_admission.py` |
| S4 Mail catcher | R8 | `platform/addons/mail-test/`, `charts/vilna-service/` |
| S5 Release check | R9 | `scripts/_release_origin.py`, `scripts/release_pr.py`, `.github/workflows/release-pr.yml` |
| S6 Metrics and host | R10, R11 | `platform/addons/observability/`, `platform/addons/edge/tests/`, `scripts/platform_edge.py` |
| S7 Documentation | R1, R12 | `docs/backend-launch.md` and the linked pages |
| S8 Gateway | R13, R14, R15, R16 | `platform/addons/api-gateway-*/`, `platform/rbac/`, `platform/addons/observability/tests/`, `scripts/platform_{edge,tenancy,tree}.py`, `scripts/_deploy_switch.py` |
