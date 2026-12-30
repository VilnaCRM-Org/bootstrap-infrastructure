# vilna-service

Shared Helm library chart for VilnaCRM services. It renders the ServiceAccount,
ConfigMap, Service, Gateway API HTTPRoute (opt-in), Argo Rollouts Rollout (with
an opt-in runtime-config init container), HorizontalPodAutoscaler and
PodDisruptionBudget of a service from one values subtree. Version 0.15.0 adds the [gateway check](../../docs/gateway-check.md), off by default. 0.14.0 gave each hook Job a new name per release, so that Argo CD cannot take the Job of an earlier release for it ([Names of the hook Jobs](../../docs/vilna-service-chart.md#names-of-the-hook-jobs)). 0.13.0 set `followRedirects: false` in the ServiceMonitor. 0.12.0 added the egress classes `mail` and `logs`, `contentSmoke` (a read-only content check of a canary), the shadow canary, an opt-in migration Job, workers, a flags ConfigMap and the route registration, all off by default. In 0.9.1 the class `databases` has the same namespace in test. 0.9.0 added `kafka`, the declaration of topics, users and ACLs. 0.8.0 added `canary.fastRollbackMinutes` and absolute limits of the canary analysis. 0.7.0 added a synthetic load for the canary analysis, off by default. 0.6.0 added weighted canary traffic, canary analysis, a ServiceMonitor and a PrometheusRule. 0.5.0 added `configFiles` (read-only `subPath` mounts of `config` keys). 0.4.0 added opt-in egress labels, chart-owned network policies (off by default) and EndpointSlice peer discovery. See
[docs/vilna-service-chart.md](../../docs/vilna-service-chart.md) for the values
contract, the zero-downtime defaults, the render-time rules, how to write a
service chart and how to run the checks.
