{{- define "vilna-service.serviceaccount" -}}
{{- $sa := .v.serviceAccount | default dict -}}
{{- if dig "create" true $sa -}}
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ include "vilna-service.name" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
  {{- with $sa.annotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
automountServiceAccountToken: {{ .v.peerDiscovery.enabled | default false }}
{{- end -}}
{{- end -}}
