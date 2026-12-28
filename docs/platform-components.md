<!-- Written by `python scripts/platform_bundle.py table`; do not edit. The source is charts/vilna-platform/licences.yaml. -->

# Components and licences

| Component | Version | Licence | In the client bundle |
| --- | --- | --- | --- |
| `docker.io/apache/kafka` | 4.3.2 | Apache-2.0 | yes |
| `docker.io/axllent/mailpit` | v1.34.1 | MIT | no: Mail catcher of our own test cluster |
| `docker.io/bitnami/sealed-secrets-controller` | 0.41.2 | Apache-2.0 | yes |
| `docker.io/cloudflare/cloudflared` | 2026.12.0 | Apache-2.0 | yes |
| `docker.io/danielqsj/kafka-exporter` | v1.12.0 | Apache-2.0 | yes |
| `docker.io/gofeatureflag/go-feature-flag` | v1.59.1 | MIT | yes |
| `docker.io/grafana/k6` | 1.8.3 | AGPL-3.0-only | no: Synthetic load of our own website, off in the chart vilna-service by default |
| `docker.io/library/python` | 3.14.10-alpine3.24 | Python-2.0 | yes |
| `docker.io/nginxinc/nginx-unprivileged` | 1.30.6-alpine-slim | BSD-2-Clause | no: Proxy of the uptime page of our own domains |
| `docker.io/oliver006/redis_exporter` | v1.100.0 | MIT | no: Metrics of the cache of our own backend services |
| `docker.io/persesdev/perses` | v0.55.1-distroless | Apache-2.0 | yes |
| `docker.io/prom/alertmanager` | v0.34.2 | Apache-2.0 | yes |
| `docker.io/prom/blackbox-exporter` | v0.28.0 | Apache-2.0 | yes |
| `docker.io/prom/node-exporter` | v1.13.1-distroless | Apache-2.0 | yes |
| `docker.io/traefik` | v3.8.3 | MIT | yes |
| `docker.io/valkey/valkey` | 9.2.2-alpine3.25 | BSD-3-Clause | no: Cache of our own backend services |
| `docker.io/victoriametrics/operator` | config-reloader-v0.76.0 | Apache-2.0 | yes |
| `docker.io/victoriametrics/operator` | v0.76.0 | Apache-2.0 | yes |
| `docker.io/victoriametrics/victoria-metrics` | v1.157.0 | Apache-2.0 | yes |
| `docker.io/victoriametrics/vmagent` | v1.157.0 | Apache-2.0 | yes |
| `docker.io/victoriametrics/vmalert` | v1.157.0 | Apache-2.0 | yes |
| `docker.io/victoriametrics/vmalert-tool` | v1.157.0 | Apache-2.0 | no: Runs the rule tests in CI |
| `docker.io/victoriametrics/vmauth` | v1.157.0 | Apache-2.0 | no: Way to the logs and metrics of our own clusters |
| `ecr-public.aws.com/docker/library/redis` | 8.6.4-alpine | RSALv2 OR SSPL-1.0 OR AGPL-3.0-only | no: Cache of our own Argo CD; Redis 8 has no permissive licence |
| `ghcr.io/argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi` | v0.18.0 | Apache-2.0 | yes |
| `ghcr.io/cloudnative-pg/cloudnative-pg` | 1.31.0 | Apache-2.0 | no: Databases of our own backend services |
| `ghcr.io/cloudnative-pg/pgbouncer` | 1.26.1-202611251233-trixie | ISC | no: Databases of our own backend services |
| `ghcr.io/cloudnative-pg/plugin-barman-cloud` | v0.16.0 | Apache-2.0 | no: Databases of our own backend services |
| `ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar` | v0.16.0 | Apache-2.0 AND GPL-3.0-only | no: Databases of our own backend services; it contains Barman |
| `ghcr.io/cloudnative-pg/postgresql` | 19.0-202612070809-minimal-trixie | PostgreSQL | no: Databases of our own backend services |
| `ghcr.io/sigstore/policy-controller/policy-controller` | v0.15.1 | Apache-2.0 | yes |
| `ghcr.io/skyhook-io/radar` | 1.23.1 | Apache-2.0 | no: Read-only view of our own clusters |
| `ghcr.io/static-web-server/static-web-server` | 2.44.3 | MIT OR Apache-2.0 | no: Holding and status page of our own domains |
| `ghcr.io/twin/gatus` | v5.38.0 | Apache-2.0 | no: Uptime page of our own domains |
| `ghcr.io/vectordotdev/vector` | 0.63.0-distroless-static | MPL-2.0 | no: Log store of our own clusters |
| `quay.io/argoproj/argo-rollouts` | v1.10.2 | Apache-2.0 | yes |
| `quay.io/argoproj/argocd` | v3.6.3 | Apache-2.0 | no: A client uses Helm or its own Argo CD |
| `quay.io/jetstack/cert-manager-acmesolver` | v1.21.4 | Apache-2.0 | yes |
| `quay.io/jetstack/cert-manager-cainjector` | v1.21.4 | Apache-2.0 | yes |
| `quay.io/jetstack/cert-manager-controller` | v1.21.4 | Apache-2.0 | yes |
| `quay.io/jetstack/cert-manager-webhook` | v1.21.4 | Apache-2.0 | yes |
| `quay.io/mittwald/kubernetes-replicator` | v2.12.6 | Apache-2.0 | yes |
| `quay.io/victoriametrics/victoria-logs` | v1.55.0 | Apache-2.0 | no: Log store of our own clusters |
| `registry.k8s.io/kube-state-metrics/kube-state-metrics` | v2.20.0 | Apache-2.0 | yes |
| gateway-api (definitions) | - | Apache-2.0 | yes |
| prometheus-operator-crds (definitions) | - | Apache-2.0 | yes |

The licence is that of the program, not of every package in its image.

## Languages

| Component | Language | Reason |
| --- | --- | --- |
| `docker.io/apache/kafka` | Java | - |
| `docker.io/axllent/mailpit` | Go | - |
| `docker.io/bitnami/sealed-secrets-controller` | Go | - |
| `docker.io/cloudflare/cloudflared` | Go | - |
| `docker.io/danielqsj/kafka-exporter` | Go | - |
| `docker.io/gofeatureflag/go-feature-flag` | Go | - |
| `docker.io/grafana/k6` | Go | - |
| `docker.io/library/python` | Python | Runs the small status page of our own test cluster and the refresher of the feature flags |
| `docker.io/nginxinc/nginx-unprivileged` | C | Proxy in front of the uptime page of our own services; not in the bundle |
| `docker.io/oliver006/redis_exporter` | Go | - |
| `docker.io/persesdev/perses` | Go | - |
| `docker.io/prom/alertmanager` | Go | - |
| `docker.io/prom/blackbox-exporter` | Go | - |
| `docker.io/prom/node-exporter` | Go | - |
| `docker.io/traefik` | Go | - |
| `docker.io/valkey/valkey` | C | - |
| `docker.io/victoriametrics/operator` | Go | - |
| `docker.io/victoriametrics/victoria-metrics` | Go | - |
| `docker.io/victoriametrics/vmagent` | Go | - |
| `docker.io/victoriametrics/vmalert` | Go | - |
| `docker.io/victoriametrics/vmalert-tool` | Go | - |
| `docker.io/victoriametrics/vmauth` | Go | - |
| `ecr-public.aws.com/docker/library/redis` | C | Argo CD needs a Redis and is tested with this one; only a cache on our own clusters |
| `ghcr.io/argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi` | Go | - |
| `ghcr.io/cloudnative-pg/cloudnative-pg` | Go | - |
| `ghcr.io/cloudnative-pg/pgbouncer` | C | - |
| `ghcr.io/cloudnative-pg/plugin-barman-cloud` | Go | - |
| `ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar` | Go | - |
| `ghcr.io/cloudnative-pg/postgresql` | C | - |
| `ghcr.io/sigstore/policy-controller/policy-controller` | Go | - |
| `ghcr.io/skyhook-io/radar` | Go | - |
| `ghcr.io/static-web-server/static-web-server` | Rust | - |
| `ghcr.io/twin/gatus` | Go | - |
| `ghcr.io/vectordotdev/vector` | Rust | - |
| `quay.io/argoproj/argo-rollouts` | Go | - |
| `quay.io/argoproj/argocd` | Go | - |
| `quay.io/jetstack/cert-manager-acmesolver` | Go | - |
| `quay.io/jetstack/cert-manager-cainjector` | Go | - |
| `quay.io/jetstack/cert-manager-controller` | Go | - |
| `quay.io/jetstack/cert-manager-webhook` | Go | - |
| `quay.io/mittwald/kubernetes-replicator` | Go | - |
| `quay.io/victoriametrics/victoria-logs` | Go | - |
| `registry.k8s.io/kube-state-metrics/kube-state-metrics` | Go | - |
