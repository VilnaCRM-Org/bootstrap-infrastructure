# Architecture: issue-354-backend-platform

| # | Decision | Reason | Rejected |
| --- | --- | --- | --- |
| 1 | One Argo Rollouts add-on for each service, as for the CRM | v1.10.2 watches one namespace or all. A unit test compares the copies | One controller with rights in every namespace |
| 2 | The tenant is `api-gateway`, the repository `api-gateway-service` | The plan, the library chart and the network rules use the first name, and the image has the second. One function maps them, and the ApplicationSet and the admission policy use the same rule | Rename the namespace: it changes the library chart and every service that calls the gateway |
| 3 | `api-gateway` is not in `additionalNamespaces` and is in `routeSecrets.namespaces` | It has a route, so ADR-52 forbids Secrets there until the owner decides | |
| 4 | `kafka: false` for all | TN001 refuses `true` until the Kafka admission controls exist | A softer rule |
| 5 | Schemathesis in `images.services`, not in a list per service | The policy has one list for all service namespaces, and the image is pinned by digest | A new policy level for one image |
| 6 | Mailpit without volume, relay, page or egress | It is a test tool, and the smallest one that has SMTP and an API | A mail service on the internet: test mails would leave the cluster |
| 7 | The labels of the metrics change in the VMAgent | The operator v0.76.0 drops a rule in a ServiceMonitor that writes the enforced namespace label, silently | A change of the queries in each service |
| 8 | The edge lines of `api` are a test value file | A change of the live values restarts Traefik, and an unused listener is an open door | A listener without a route |
| 9 | Library chart 0.10.0 for the class `mail` | A published version never changes, and pull request 902 uses 0.9.0 | 0.9.0 too: Git would merge both without a conflict |
| 10 | The Rust check compares parsed files and the bytes outside the version lines | The bot changes `Cargo.toml` and `Cargo.lock`. A dependency change must still need a person | Accept every change of the two files |
| 11 | `small` for all four | The new chart of the gateway fits, its old manifests do not. Its size is provisional until S16.10 | A larger quota for numbers that nobody measured |
| 12 | A policy refuses `metricRelabelings` in service namespaces | With `labelmap` a service could write metrics in the name of another one, and no service needs the field | A rule for each dangerous action: a new action would pass |
| 13 | One rule `egress-services` for the gateway, by the labels of the namespace | Each service still decides with its own ingress rule. A list of names would need an edit per service | An egress class per service |
