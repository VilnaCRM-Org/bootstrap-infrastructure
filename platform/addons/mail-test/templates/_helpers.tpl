{{/* Pinned image reference; fails unless the digest is a lowercase sha256. */}}
{{- define "mail-test.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.digest | default "")) -}}
{{- fail "digest of an image must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .repository .tag .digest -}}
{{- end -}}

{{- define "mail-test.selector" -}}
app.kubernetes.io/name: mailpit
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "mail-test.labels" -}}
{{ include "mail-test.selector" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}
