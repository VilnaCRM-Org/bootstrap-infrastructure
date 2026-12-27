{{/* Pinned image reference of one container; fails unless the digest is a lowercase sha256. */}}
{{- define "release-report.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.digest | default "")) -}}
{{- fail "digest of an image must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .repository .tag .digest -}}
{{- end -}}

{{- define "release-report.labels" -}}
app.kubernetes.io/name: release-report
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "release-report.selector" -}}
app.kubernetes.io/name: release-report
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* Security context of both containers (Pod Security profile restricted). */}}
{{- define "release-report.securityContext" -}}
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
