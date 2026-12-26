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
{{- if ne (toJson $names) (toJson $operator.watchNamespaces) -}}
{{- fail (printf "victoria-metrics-operator.watchNamespaces must be exactly %s" (toJson $names)) -}}
{{- end -}}
{{- if ne (toString .Values.alertmanager.receiver) "none" -}}
{{- fail "alertmanager.receiver must be set to none, the only receiver so far" -}}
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
