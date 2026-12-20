{{/*
Helpers receive a dict with "root" (the consumer's top-level context) and "v"
(the validated values under the "vilna-service" key).
*/}}

{{- define "vilna-service.name" -}}
{{- .v.name -}}
{{- end -}}

{{- define "vilna-service.selectorLabels" -}}
app.kubernetes.io/name: {{ include "vilna-service.name" . | quote }}
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
{{- end -}}

{{- define "vilna-service.labels" -}}
{{- $standard := dict
  "app.kubernetes.io/name" (include "vilna-service.name" .)
  "app.kubernetes.io/instance" .root.Release.Name
  "app.kubernetes.io/managed-by" .root.Release.Service
  "app.kubernetes.io/part-of" "vilnacrm"
  "helm.sh/chart" (printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" | trimSuffix "." | trimSuffix "_")
-}}
{{- toYaml (merge $standard (default (dict) .v.commonLabels)) -}}
{{- end -}}
