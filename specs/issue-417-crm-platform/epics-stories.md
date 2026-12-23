# Stories: issue-417-crm-platform

| Story | Requirements | Files |
| --- | --- | --- |
| S1 Tenant and admission | R1, R4 | `platform/tenancy/tenants/crm.yaml`, `platform/projects/`, `platform/addons/admission-policies/` |
| S2 Rollouts controller | R3, R10 | `platform/addons/argo-rollouts-crm/`, `platform/rbac/`, `platform/addons/observability/templates/` |
| S3 Release pipeline | R5, R6 | `promote.yml`, `service-rollback.yml`, `_site_probe.py`, `_release_origin.py` |
| S4 Hand-over of `app` | R7, R8, R9 | `platform_edge.py`, `platform/addons/holding-page/`, `_edge_cache.py`, `contabo_preapply_guard.py` |
| S5 Documentation | R2, R11 | `docs/crm-launch.md` and the linked pages |
