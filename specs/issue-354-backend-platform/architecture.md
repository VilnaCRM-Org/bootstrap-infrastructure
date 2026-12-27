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
| 9 | Library chart 0.10.0 for the class `mail` (0.12.0 since it was joined with the other drafts) | A published version never changes, and pull request 902 uses 0.9.0 | 0.9.0 too: Git would merge both without a conflict |
| 10 | The Rust check compares parsed files and the bytes outside the version lines | The bot changes `Cargo.toml` and `Cargo.lock`. A dependency change must still need a person | Accept every change of the two files |
| 11 | `small` for all four | The new chart of the gateway fits, its old manifests do not. Its size is provisional until S16.10 | A larger quota for numbers that nobody measured |
| 12 | A policy refuses `metricRelabelings` in service namespaces | With `labelmap` a service could write metrics in the name of another one, and no service needs the field | A rule for each dangerous action: a new action would pass |
| 13 | One rule `egress-services` for the gateway, by the labels of the namespace | Each service still decides with its own ingress rule. A list of names would need an edit per service | An egress class per service |
| 14 | The rights of the gateway at the Kubernetes API are an add-on of their own | A service may not write a Role for another namespace, and its project may write none at all. PT015 pins each right | Wider rights for the project of the gateway |
| 15 | Two add-ons for the gateway: rights, and secrets | ED009 refuses the kind SealedSecret in a project that reaches a namespace with a route. Two projects keep both rules whole | One add-on and an exception to ED009 |
| 16 | A Role names each Secret and has only `get` | An account of the gateway reads its own Secrets. Nobody can list them | One Role for the whole namespace |
| 17 | 8081 only in `scrapePorts`, and only for the gateway | `iam-control` has its metrics on its control port. In `ingress.ports` it would open the control API to the edge | Lift the rule for the port |
| 18 | The metrics switch-on is a test value file, like the lines of `api` | It is rendered and compared with what runs on each pull request, so it cannot get old unseen | Lines in the documentation |
| 19 | One CronJob, `user-service-reap`, is excepted by name, schedule and `concurrencyPolicy` (owner, 2026-12-26) | Its first sync would fail. Every other CronJob stays refused | A list of allowed CronJobs in the values |
| 20 | `logs` is a shared namespace, and only the gateway has the class (owner, 2026-12-26) | A cluster has one log store. The gateway loses the way to the metrics store, which it does not need | A class in `observability`: the store of pull request 925 is not there |
