# vilna-service

Shared Helm library chart for VilnaCRM services. It renders the ServiceAccount,
ConfigMap, Service, Gateway API HTTPRoute (opt-in), Argo Rollouts Rollout (with
an opt-in runtime-config init container), HorizontalPodAutoscaler and
PodDisruptionBudget of a service from one values subtree. Version 0.6.0: it adds weighted canary traffic, canary analysis, a ServiceMonitor and a PrometheusRule, all off by default. 0.5.0 added `configFiles` (read-only `subPath` mounts of `config` keys). 0.4.0 added opt-in egress labels, chart-owned network policies (off by default) and EndpointSlice peer discovery. See
[docs/vilna-service-chart.md](../../docs/vilna-service-chart.md) for the values
contract, the zero-downtime defaults, the render-time rules, how to write a
service chart and how to run the checks.
