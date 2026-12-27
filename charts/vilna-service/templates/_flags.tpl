{{/*
The flags of the service as a file in a ConfigMap (S7.5, FR-41), for a cluster without the
relay of platform/addons/flags. On our clusters the relay reads deploy/flags/<env>.yaml from
git, so this stays off there. No pod mounts it; the flag relay of the client reads it.
*/}}
{{- define "vilna-service.flagsconfigmap" -}}
{{- if .v.flagsConfigMap.enabled -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ printf "%s-flags" .v.name | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
data:
  flags.yaml: |
    {{- toYaml .v.flagsConfigMap.flags | nindent 4 }}
{{- end -}}
{{- end -}}
