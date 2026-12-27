{{/* Pinned image reference of one container; fails unless the digest is a lowercase sha256. */}}
{{- define "uptime-page.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.digest | default "")) -}}
{{- fail "digest of an image must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .repository .tag .digest -}}
{{- end -}}

{{- define "uptime-page.selector" -}}
app.kubernetes.io/name: uptime-page
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "uptime-page.labels" -}}
{{ include "uptime-page.selector" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* Security context of both containers (Pod Security profile restricted). */}}
{{- define "uptime-page.securityContext" -}}
runAsNonRoot: true
runAsUser: 65532
runAsGroup: 65532
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop:
    - ALL
seccompProfile:
  type: RuntimeDefault
{{- end -}}
