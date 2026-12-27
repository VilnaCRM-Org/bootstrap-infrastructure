{{/*
ServiceMonitor for the metrics port (S7.4). With canary.trafficRouting it matches the
stable and the canary Service, and the label `service` tells them apart. Outside a
canary both select the same pods, so a sum must pick one of them.
*/}}
{{- define "vilna-service.servicemonitor" -}}
{{- $v := .v -}}
{{- if $v.metrics.serviceMonitor.enabled -}}
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: {{ include "vilna-service.name" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  selector:
    matchLabels:
      {{- include "vilna-service.selectorLabels" . | nindent 6 }}
  endpoints:
    - port: {{ $v.metrics.name | quote }}
      path: {{ $v.metrics.path | quote }}
      # The platform refuses a ServiceMonitor whose scrape follows a redirect.
      followRedirects: false
{{- end -}}
{{- end -}}

{{/* The service's own alerts (S7.4). */}}
{{- define "vilna-service.prometheusrule" -}}
{{- $v := .v -}}
{{- if $v.prometheusRule.enabled -}}
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: {{ include "vilna-service.name" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  groups:
    - name: {{ include "vilna-service.name" . | quote }}
      rules:
        {{- toYaml $v.prometheusRule.rules | nindent 8 }}
{{- end -}}
{{- end -}}
