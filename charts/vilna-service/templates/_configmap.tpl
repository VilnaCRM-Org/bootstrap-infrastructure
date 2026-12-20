{{- define "vilna-service.configmap" -}}
{{- if .v.config -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "vilna-service.name" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
data:
  {{- range $key, $value := .v.config }}
  {{ $key | quote }}: {{ $value | quote }}
  {{- end }}
{{- end -}}
{{- end -}}
