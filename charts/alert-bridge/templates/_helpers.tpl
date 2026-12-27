{{- define "alert-bridge.selector" -}}
app.kubernetes.io/name: alert-bridge
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "alert-bridge.labels" -}}
{{ include "alert-bridge.selector" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "alert-bridge.validate" -}}
{{- if not (has .Values.environment (list "test" "prod")) -}}
{{- fail "environment must be test or prod" -}}
{{- end -}}
{{- if ne .Release.Namespace "alert-bridge" -}}
{{- fail "the namespace must be alert-bridge: the add-on observability sends the alerts there" -}}
{{- end -}}
{{- if or (not .Values.image.repository) (not (regexMatch "^sha256:[0-9a-f]{64}$" (.Values.image.digest | default ""))) -}}
{{- fail "image needs a repository and a sha256 digest" -}}
{{- end -}}
{{- if and .Values.flagKill.enabled (eq .Values.flagKill.credentialsSecret .Values.credentialsSecret) -}}
{{- fail "flagKill needs a Secret of its own, so that the key for issues cannot start workflows" -}}
{{- end -}}
{{- if and .Values.flagKill.enabled (ne .Values.environment "test") -}}
{{- fail "flagKill is for test only: in prod a person stops a flag" -}}
{{- end -}}
{{- if and .Values.logs.lines (not .Values.logs.enabled) -}}
{{- fail "logs.lines needs logs.enabled" -}}
{{- end -}}
{{- end -}}

{{/* A volume with the three files of one App. Receives a dict with "name" and "secret". */}}
{{- define "alert-bridge.credentials" -}}
- name: {{ .name }}
  secret:
    secretName: {{ .secret }}
    defaultMode: 0440
    items:
      - {key: app-id, path: app-id}
      - {key: installation-id, path: installation-id}
      - {key: private-key, path: private-key}
{{- end -}}
