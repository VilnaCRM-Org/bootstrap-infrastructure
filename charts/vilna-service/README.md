# vilna-service

Shared Helm library chart for VilnaCRM services. It renders the ServiceAccount,
ConfigMap, Service, Argo Rollouts Rollout, HorizontalPodAutoscaler and
PodDisruptionBudget of a service from one values subtree. See
[docs/vilna-service-chart.md](../../docs/vilna-service-chart.md) for the values
contract, the zero-downtime defaults, the render-time rules, how to write a
service chart and how to run the checks.
