{{/* This namespace and the watched ones, as a JSON list. */}}
{{- define "observability.watched" -}}
{{- toJson (concat (list .Release.Namespace) .Values.watch) -}}
{{- end -}}

{{/* This namespace and the ones with scrape targets, as a JSON list. */}}
{{- define "observability.scraped" -}}
{{- $names := list .Release.Namespace -}}
{{- range .Values.targets -}}
{{- $names = append $names .namespace -}}
{{- end -}}
{{- toJson $names -}}
{{- end -}}

{{/*
The render fails when the operator would watch other namespaces than the RBAC and
the NetworkPolicies of this chart cover, or when the store address would change.
*/}}
{{- define "observability.validate" -}}
{{- $operator := index .Values "victoria-metrics-operator" -}}
{{- $names := fromJsonArray (include "observability.watched" .) -}}
{{- $scraped := fromJsonArray (include "observability.scraped" .) -}}
{{- if or (ne (toJson $names) (toJson ($names | uniq))) (ne (toJson $scraped) (toJson ($scraped | uniq))) -}}
{{- fail "watch and targets must name each namespace once, and not the namespace of this add-on" -}}
{{- end -}}
{{- if and (has "valkey" $scraped) (has "valkey-test" $scraped) -}}
{{- fail "targets must name one Valkey: a cluster runs valkey or valkey-test" -}}
{{- end -}}
{{- if and (has "kafka" $scraped) (has "kafka-test" $scraped) -}}
{{- fail "targets must name one Kafka: a cluster runs kafka or kafka-test" -}}
{{- end -}}
{{- if ne (toJson $names) (toJson $operator.watchNamespaces) -}}
{{- fail (printf "victoria-metrics-operator.watchNamespaces must be exactly %s" (toJson $names)) -}}
{{- end -}}
{{- if not (has (toString .Values.alertmanager.receiver) (list "none" "slack")) -}}
{{- fail "alertmanager.receiver must be set to none or slack" -}}
{{- end -}}
{{- if and (eq .Values.alertmanager.receiver "slack") (not (regexMatch "^#[a-z0-9_-]+$" .Values.alertmanager.slack.channel)) -}}
{{- fail "alertmanager.receiver slack needs slack.channel such as #alerts" -}}
{{- end -}}
{{- $services := list -}}
{{- range .Values.services -}}
{{- $services = append $services .name -}}
{{- end -}}
{{- if ne (len $services) (len ($services | uniq)) -}}
{{- fail "services must name each service once" -}}
{{- end -}}
{{- range .Values.workloads -}}
{{- if not (regexMatch "^[a-z0-9]([a-z0-9-]*[a-z0-9])?$" .) -}}
{{- fail "workloads must be names of namespaces" -}}
{{- end -}}
{{- end -}}
{{- range .Values.services -}}
{{- if has .namespace $.Values.workloads -}}
{{- fail "a namespace belongs in services or in workloads, not in both" -}}
{{- end -}}
{{- end -}}
{{- if and .Values.messaging (not .Values.services) -}}
{{- fail "messaging needs an entry in services, which turns kube-state-metrics on" -}}
{{- end -}}
{{- range .Values.messaging -}}
{{- if or (lt (int .minReady) 1) (gt (int .minReady) (int .replicas)) -}}
{{- fail (printf "messaging: minReady of %s/%s must be between 1 and replicas" .namespace .name) -}}
{{- end -}}
{{- end -}}
{{- if not (regexMatch "^[1-9][0-9]*d$" (toString .Values.metrics.retention)) -}}
{{- fail "metrics.retention must be a number of days such as 7d" -}}
{{- end -}}
{{- if .Values.alertmanager.issues.enabled -}}
{{- $ports := list -}}
{{- range .Values.targets -}}
{{- if eq .namespace "alert-bridge" -}}
{{- $ports = .ports -}}
{{- end -}}
{{- end -}}
{{- if ne (toJson $ports) "[8081]" -}}
{{- fail "alertmanager.issues needs the namespace alert-bridge in targets with the port 8081" -}}
{{- end -}}
{{- end -}}
{{- range .Values.flagGuardrails -}}
{{- $service := first (splitList "." (toString .flag)) -}}
{{- if or (not (has $service $services)) (not (regexMatch "^[a-z0-9-]+[.][a-z0-9][a-z0-9-]*$" (toString .flag))) (gt (len (toString .flag)) 63) -}}
{{- fail (printf "flagGuardrails: %v must be <service>.<name> of an entry in services, with up to 63 characters" .flag) -}}
{{- end -}}
{{- if or (not .query) (not (regexMatch "^[a-z0-9][a-z0-9-]*$" (toString .name))) (lt (int .forMinutes) 1) -}}
{{- fail (printf "flagGuardrails: %s needs a name, a query and forMinutes of 1 or more" .flag) -}}
{{- end -}}
{{- end -}}
{{- if .Values.probes.enabled -}}
{{- $names := list -}}
{{- range .Values.probes.targets -}}
{{- $names = append $names .name -}}
{{- if not (and (regexMatch "^[a-z0-9][a-z0-9-]*$" (toString .name)) (regexMatch "^https://[a-z0-9.-]+/[^ ]*$" (toString .url)) .contains) -}}
{{- fail (printf "probes.targets: %v needs a name, a url https://<host>/ and contains" .name) -}}
{{- end -}}
{{- end -}}
{{- if or (not $names) (ne (len $names) (len ($names | uniq))) -}}
{{- fail "probes needs targets with different names" -}}
{{- end -}}
{{- end -}}
{{- if and .Values.capacity.enabled (not .Values.services) -}}
{{- fail "capacity needs at least one entry in services, which brings kube-state-metrics" -}}
{{- end -}}
{{- if and (or .Values.alertmanager.heartbeat.enabled .Values.alertmanager.testAlert) (not .Values.services) -}}
{{- fail "alertmanager.heartbeat and testAlert need at least one entry in services, which brings the rules" -}}
{{- end -}}
{{- end -}}

{{/* `true` when the namespace is in `targets`, else empty. */}}
{{- define "observability.hasTarget" -}}
{{- range .root.Values.targets }}{{ if eq .namespace $.namespace }}true{{ end }}{{ end -}}
{{- end -}}

{{/* The Secrets with the addresses of the receivers, as a JSON list. */}}
{{- define "observability.receiverSecrets" -}}
{{- $names := list -}}
{{- if .Values.alertmanager.heartbeat.enabled -}}
{{- $names = append $names .Values.alertmanager.heartbeat.secretName -}}
{{- end -}}
{{- if eq .Values.alertmanager.receiver "slack" -}}
{{- $names = append $names .Values.alertmanager.slack.secretName -}}
{{- end -}}
{{- toJson $names -}}
{{- end -}}

{{/* metrics.storage in bytes. */}}
{{- define "observability.storageBytes" -}}
{{- $size := toString .Values.metrics.storage -}}
{{- if not (regexMatch "^[1-9][0-9]*Gi$" $size) -}}
{{- fail "metrics.storage must be a whole number of Gi such as 10Gi" -}}
{{- end -}}
{{- mul (trimSuffix "Gi" $size | int64) 1073741824 -}}
{{- end -}}

{{/* Labels that the operator puts on the pods of one custom resource. */}}
{{- define "observability.podLabels" -}}
app.kubernetes.io/name: {{ . }}
app.kubernetes.io/instance: metrics
managed-by: vm-operator
{{- end -}}

{{/*
PromQL selectors of the Traefik series of one service, without braces. Traefik names
a router httproute-<namespace>-<route>-gw-<gateway namespace>-<gateway>-ep-<entry
point>-<rule>-<hash>, and the service of a backendRef <router>-svc-<namespace>-<Service
name>-<index>. `namespace` is the one of the ServiceMonitor, and `exported_service` is the label
`service` of Traefik, because the scrape already has a label of that name.
*/}}
{{- define "observability.router" -}}
httproute-{{ .service.namespace }}-{{ .service.name }}{{ get (dict "synthetic" "-synthetic" "shadow" "-shadow" "qa-agent" "-qa") .source }}-gw-edge-{{ ternary "edge-load-ep-load" "edge-ep-web" (eq .source "synthetic") }}-[0-9]+-[0-9a-f]{20}
{{- end -}}

{{- define "observability.selector" -}}
{{- $router := include "observability.router" . -}}
{{- if eq .revision "all" -}}
namespace="observability",router=~"{{ $router }}@kubernetesgateway"
{{- else -}}
{{- $backend := ternary (printf "%s-canary" .service.name) .service.name (eq .revision "canary") -}}
namespace="observability",exported_service=~"{{ $router }}-svc-{{ .service.namespace }}-{{ $backend }}-[0-9]+@kubernetesgateway"
{{- end -}}
{{- end -}}

{{/*
A count that is 0 without traffic, but only while Traefik is measured: it is absent when
a target is down or unknown. A canary may take "no visitor errors" only from such a 0.
*/}}
{{- define "observability.whileMeasured" -}}
(sum({{ . }}) or vector(0)) and on () (min(up{namespace="observability",job="traefik-metrics"}) == 1)
{{- end -}}

{{/*
Share of requests answered with 5xx. Without traffic the division has no right side,
so the result is absent and never 0.
*/}}
{{- define "observability.errorRatio" -}}
(sum(rate({{ .metric }}{ {{- .selector }},code=~"5.."}[{{ .window }}])) or vector(0)) / (sum(rate({{ .metric }}{ {{- .selector }}}[{{ .window }}])) > 0)
{{- end -}}

{{/*
A dashboard of Perses from the short form in `dashboards/`: rows of panels, each with a
unit and its queries. Four panels share the 24 columns of a row, two per line.
*/}}
{{- define "observability.dashboard" -}}
{{- $panels := dict -}}
{{- $layouts := list -}}
{{- range $r, $row := .source.rows -}}
{{- $items := list -}}
{{- range $p, $panel := $row.panels -}}
{{- $queries := list -}}
{{- range $panel.queries -}}
{{- $plugin := dict "kind" "PrometheusTimeSeriesQuery" "spec" (dict "query" .expr "seriesNameFormat" .legend) -}}
{{- $queries = append $queries (dict "kind" "TimeSeriesQuery" "spec" (dict "plugin" $plugin)) -}}
{{- end -}}
{{- $chart := dict "kind" "TimeSeriesChart" "spec" (dict "legend" (dict "position" "bottom") "yAxis" (dict "min" 0 "format" (dict "unit" $panel.unit))) -}}
{{- $key := printf "r%dp%d" $r $p -}}
{{- $_ := set $panels $key (dict "kind" "Panel" "spec" (dict "display" (dict "name" $panel.title) "plugin" $chart "queries" $queries)) -}}
{{- $items = append $items (dict "x" (mul 12 (mod $p 2)) "y" (mul 8 (div $p 2)) "width" 12 "height" 8 "content" (dict "$ref" (printf "#/spec/panels/%s" $key))) -}}
{{- end -}}
{{- $layouts = append $layouts (dict "kind" "Grid" "spec" (dict "display" (dict "title" $row.title "collapse" (dict "open" true)) "items" $items)) -}}
{{- end -}}
{{- toYaml (dict "kind" "Dashboard" "metadata" (dict "name" .name "project" "platform") "spec" (dict "display" (dict "name" .source.title) "duration" "6h" "refreshInterval" "1m" "panels" $panels "layouts" $layouts)) -}}
{{- end -}}
