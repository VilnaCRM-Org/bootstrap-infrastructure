# PRD: issue-354-backend-platform

The platform side of the four backend services, prepared and switched off. Traces: epics E14 to E17 of
`specs/issue-307-k8s-native-platform/epics.md`, FR-29 (tenancy), FR-106 (quota), NFR-19 (capacity) and
https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/354. Design: `architecture.md`. Needs, order and
capacity: `docs/backend-launch.md`.

| ID | Requirement | Proof |
| --- | --- | --- |
| R1 | One table of needs: need, who delivers it, state | `docs/backend-launch.md` |
| R2 | user-service, notification-service, api-gateway and core-service are tenants with namespaces, quota and network policies. All deploy switches are off | TN and PT checks, render fixtures |
| R3 | No workload, route, DNS record or schedule starts by the merge | Renders of all add-ons compared with `main` |
| R4 | Each service has a rollouts controller with rights only in its own namespaces | PT015, `test_platform_tree.py`, helm-unittest |
| R5 | Sealed Secrets may work in the namespaces of three services, never in a namespace with routes | `test_platform_admission.py`, helm-unittest |
| R6 | The offline chart checker admits a SealedSecret and still refuses a Secret | `test_platform_chart_admission.py` |
| R7 | Schemathesis is admitted by digest, only in test | `test_platform_admission.py` |
| R8 | A mail catcher for test only, with an egress class of its own | PT017, helm-unittest, the egress table test |
| R9 | The release check accepts the version commits of a Rust repository and nothing else in them | `test_release_origin.py`, the real version commits of user-service |
| R10 | The metrics that the alerts of the services read are ready behind `workloads` | helm-unittest |
| R11 | `api.vilnacrmtest.com` is prepared, tested and not published | `test_platform_edge.py` |
| R12 | A report whether the quotas fit both clusters | `docs/backend-launch.md`, "Does it fit" |
| R13 | The gateway gets its rights at the Kubernetes API and the way there from the platform, and no right to a Secret | PT015, `test_platform_admission.py`, helm-unittest of `api-gateway-access` |
| R14 | The recommended place for the secrets of the gateway is ready as an owner decision; the edge cannot read it | PT015, ED009, helm-unittest of `api-gateway-secrets` |
| R15 | The load, the Jobs, the monitoring and the recording rules of the gateway are admitted under the name of its Rollout | `test_platform_edge.py`, `test_platform_tenancy.py`, helm-unittest, CEL library with the Job of its chart |
| R16 | The lines that switch on the metrics of all four services are rendered and compared with what runs | `test_platform_observability.py`, helm-unittest |

| ID | Quality |
| --- | --- |
| N1 | Least privilege: no ClusterRole for a service, no right of a controller outside its namespaces |
| N2 | No threshold, check or protected setting is weakened |
| N3 | 100 percent branch coverage of the covered Python modules |
| N4 | Images and charts stay pinned by digest |
| N5 | No AWS resource, no secret, no live change |

Out of scope: databases, Kafka, Valkey, flags, the CRM launch, promotion to prod, and the secrets of the gateway, which the
owner decides first.
