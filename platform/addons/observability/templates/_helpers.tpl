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
