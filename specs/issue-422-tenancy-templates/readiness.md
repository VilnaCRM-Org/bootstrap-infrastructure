# Implementation readiness: S4.4 (#422)

## Scope and authority

- Target `target-1`, no environment. Local static checks plus disposable local k3d and kind clusters, one cluster run at a time on the workstation. No live cluster, cloud account, secret or deployment is needed or authorized.
- Branch `claude/422-tenancy-templates-b72a3b`, based on `main` at 7827555 (S4.2 merged). The PR targets `main`.
- Path classification: `platform/`, `scripts/platform_*.py` and `.github/workflows/platform-*.yml` select no AWS stack (`scripts/deployment_scopes.py`). `/platform/` is a governance path with `@Kravalg` as CODEOWNER.

## Traceability check

| Requirement | Story | Test cases | Evidence |
| --- | --- | --- | --- |
| R1 catalog | A, B | T1, T14 | TN001 |
| R2 namespaces, labels, PSA | A, B | T1, T13, T17 | TN002, TN003, live PSA rejection |
| R3 default-deny, DNS, same-namespace, env split | A, B, D | T2, T6, T17 | TN004, TN009, probes |
| R4 ingress, gateway, 8081 | A, B, D | T10-T12, T16 | TN006, probes |
| R5 egress classes | A, B, D | T2, T7-T9 | TN005, TN007, probes |
| R6 no link-local, no IPv6, no open egress | A, B, D | T3, T15 | TN008, probes |
| R7 quota, limits, priority deny | A, B, D | T13, T17 | TN010, live admission |
| R8 identity labels (FR-13 part) | A, B, D | T27 | TN003, live selector |
| R9-R11 projects and ApplicationSet | A, B, D | T18-T26, T28, T30 | TN011-TN013, PT008, PT011, Argo CD messages |
| R12 platform_tree changes | B | T25, T26, T31 | unit tests (PT008 order, snapshot order) |
| R13 check and projects helper | B | T1, T14-T17, T30 | unit tests, `make test-platform-tenancy` |
| R14 e2e phase | D | T2-T13, T18-T24, T27-T29 | k3d and kind e2e logs |
| R15 probe image pin | C | `make test-platform-versions` | PV rules |
| R16 Make and CI | B | CI | `platform-ci.yml` static job |
| N1-N7 | B, C, D | gates | N6 gate list |

Every requirement has a positive and a negative or boundary case. Every live negative case has a positive control. AC1 maps to T2-T9, AC2 to T3, T15 and T18-T24, AC3 to T10-T12 and T16.

## Checklist

| Item | State |
| --- | --- |
| Story, ACs and programme requirements read (FR-29 with amendment, FR-13, FR-106, NFR-13, NFR-29) | done |
| Reuse of S4.2 tree, validator, e2e harness and CI confirmed in code | done |
| Destination classes and ports taken from the architecture and strategy §3.5 | done; observability push ports 8428/9428 are the VictoriaMetrics and VictoriaLogs defaults, to be confirmed by S9.1/S9.3 through one constant |
| Feasibility of the live proofs without internet | proved by the 2026-12-20 k3d spike (research.md) |
| Argo CD limits checked (project-wide kind lists, impersonation alpha) | done; split kafka project chosen |
| Boundaries with S7.1, S7.3, S8.1, S38.5, S5.3, S6.5, S4.3, S1.8 written down | done (architecture.md "Contracts with other stories") |
| No dependency on S4.3 or any unmerged story | confirmed |
| File-by-file change list and rule codes (TN001-TN014, PT007/PT008/PT011/PT012 changes) | done |
| CI wiring and time budget | done; +1 static step, e2e budget under 15 minutes |
| Secrets, live infra, AWS | none used |

## Dependencies and prerequisites

| Item | State |
| --- | --- |
| S4.2 platform tree, projects, e2e harness | merged on the base |
| Pinned helm, kubectl, k3d, kind and node images | present in `platform/versions.yaml` |
| Probe image digest | resolved by Story C at implementation time (must be at least 14 days old) |
| S8.1 services ApplicationSet | later; this story defines the project names it must use |
| S38.5 PriorityClasses | later; the e2e creates fixture PriorityClasses only when absent |

## Cross-story amendments written during planning

| File | Section | Amendment (dated 2026-12-20, "Amended by S4.4 (#422)") |
| --- | --- | --- |
| `specs/issue-307-k8s-native-platform/epics.md` | S6.5 | AC for ValidatingAdmissionPolicy `vilna-tenancy-rbac` (allow-list, Deny mode from day one); Traces + FR-29, NFR-13 |
| same | S8.1 Depends on | + S6.5 for `vilna-tenancy-rbac` |
| same | traceability matrix | S6.5 added to the FR-29 and NFR-13 rows |
| same | S7.3 | Pod labels only on our clusters; chart-owned policies and namespace objects behind an off-by-default switch |
| same | S8.1 | Projects `<service>` and `<service>-test`; second Application in `<ns>-kafka` for Kafka provisioning |
| `specs/issue-307-k8s-native-platform/prd.md` | FR-29 row | Project split rationale (kind lists are project-wide) and the S6.5 runtime control |

## Open risks accepted

- Runtime RBAC escalation: service projects may write Roles and RoleBindings. The control is the S6.5 ValidatingAdmissionPolicy `vilna-tenancy-rbac` (allow-list: RoleBindings only to namespaced Roles or ClusterRole `view`; Roles with no write verb on `networkpolicies`, `resourcequotas`, `limitranges`, `roles`, `rolebindings` and no wildcard resources or apiGroups), enforced in Deny mode from the day S6.5 ships. S8.1 now depends on S6.5. Residual window: until S6.5 ships, which is before S8.1 deploys the first service, so no service workload exists during the window. This story blocks the Argo CD path only.
- kind runs no live NetworkPolicy probes. The AC names k3d with kube-router; kindnet enforcement in kind 0.33 is not verified here.
- The external class cannot block provider APIs by name; it is label-gated and allow-listed per tenant.
- The design narrows S7.3 and adds a second Kafka Application to S8.1. Both are now dated amendments in the programme epics, so their planners inherit them.
- Quota numbers are placeholders until S38.5.
- `cluster.nodeCidrs` is empty until S1.8 knows the node IPs. Until then the external class does not exclude node public IPs (k3d node IPs are RFC1918 and already excluded).
- The OCI `sourceRepos` form for tenant projects is one constant that S8.1 may correct.
- The probe matrix in CI depends on Docker Hub for `alpine@<digest>` (one pull per run).

## Revision changelog

- 2026-12-20, gate round 1 (REVISE), all fixed:
  1. High, runtime RBAC escalation: architecture says service projects cannot write the tenancy kinds "through Argo CD"; Risks and Open risks gain the runtime RBAC row; S6.5 gets the dated `vilna-tenancy-rbac` AC.
  2. High, cross-story contracts: dated amendments written into `epics.md` (S6.5, S7.3, S8.1) and the `prd.md` FR-29 row; Story E lists them.
  3. Medium, snapshot ordering: architecture and Story D fix the order copy → stage 1-3 with both checks on canonical URLs → URL rewrite → `sourceRepos` append → commit; tenancy fixture sources copied to `<srv>/fixtures/tenancy`; unit test T31 in `test_platform_tree_cluster.py`.
  4. Medium, name collisions: TN001 reserves `addon-*`, `platform-*` and every platform, system and add-on namespace name; PT008 applies root and add-on rules before the tenant exemption; T14 and T25 gain the cases.
  - Non-blocking: `ingress-gateway-control` selecting on `vilna.io` namespace labels is explained (only `platform-tenancy` writes Namespace); helper subprocesses use `sys.executable`, not `uv run`.
  - Gate round 2 (finding 1 wording): the S6.5 AC is now an allow-list (RoleBinding → namespaced Role or ClusterRole `view` only; Role rejected for write verbs on `networkpolicies`, `resourcequotas`, `limitranges`, `roles`, `rolebindings` or wildcard resources/apiGroups); `vilna-tenancy-rbac` enforces Deny from day one; S8.1 depends on S6.5; residual window stated in FR-29 and here; S6.5 Traces gain FR-29, NFR-13; matrix rows FR-29 and NFR-13 gain S6.5.

## Verdict

**READY** (planner, 2026-12-20, after gate round 1 REVISE; all four findings and both non-blocking notes applied, see changelog).
