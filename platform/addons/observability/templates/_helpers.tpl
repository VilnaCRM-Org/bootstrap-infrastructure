{{/* This namespace and the watched ones, as a JSON list. */}}
{{- define "observability.namespaces" -}}
{{- $names := list .Release.Namespace -}}
{{- range .Values.watch -}}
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
{{- $names := fromJsonArray (include "observability.namespaces" .) -}}
{{- if ne (toJson $names) (toJson ($names | uniq)) -}}
{{- fail "watch must name each namespace once, and not the namespace of this add-on" -}}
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
{{- if not (regexMatch "^[1-9][0-9]*d$" (toString .Values.metrics.retention)) -}}
{{- fail "metrics.retention must be a number of days such as 7d" -}}
{{- end -}}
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
name>-<index>. `namespace` is set by vmagent, and `exported_service` is the label
`service` of Traefik, because the scrape already has a label of that name.
*/}}
{{- define "observability.router" -}}
httproute-{{ .namespace }}-{{ .name }}-gw-edge-edge-ep-web-[0-9]+-[0-9a-f]{20}
{{- end -}}

{{- define "observability.selector" -}}
{{- $router := include "observability.router" .service -}}
{{- if eq .revision "all" -}}
namespace="edge",router=~"{{ $router }}@kubernetesgateway"
{{- else -}}
{{- $backend := ternary (printf "%s-canary" .service.name) .service.name (eq .revision "canary") -}}
namespace="edge",exported_service=~"{{ $router }}-svc-{{ .service.namespace }}-{{ $backend }}-[0-9]+@kubernetesgateway"
{{- end -}}
{{- end -}}

{{/*
Share of requests answered with 5xx. Without traffic the division has no right side,
so the result is absent and never 0.
*/}}
{{- define "observability.errorRatio" -}}
(sum(rate({{ .metric }}{ {{- .selector }},code=~"5.."}[{{ .window }}])) or vector(0)) / (sum(rate({{ .metric }}{ {{- .selector }}}[{{ .window }}])) > 0)
{{- end -}}
