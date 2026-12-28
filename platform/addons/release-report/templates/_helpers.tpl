{{/* Pinned image reference of one container; fails unless the digest is a lowercase sha256. */}}
{{- define "release-report.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.digest | default "")) -}}
{{- fail "digest of an image must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .repository .tag .digest -}}
{{- end -}}

{{/* Name of the tenant of one service: `list <root> <service>`. */}}
{{- define "release-report.tenant" -}}
{{- $service := index . 1 -}}
{{- $tenant := get (index . 0).Values.tenants $service | default $service -}}
{{- range list $service $tenant -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" .) -}}
{{- fail (printf "services: %q is no name of a service" .) -}}
{{- end -}}
{{- end -}}
{{- $tenant -}}
{{- end -}}

{{/* `<service>`, or `<service>=<tenant>` when they differ, for files/report.py. */}}
{{- define "release-report.services" -}}
{{- $items := list -}}
{{- range $service := .Values.services -}}
{{- $tenant := include "release-report.tenant" (list $ $service) -}}
{{- $items = append $items (ternary $service (printf "%s=%s" $service $tenant) (eq $service $tenant)) -}}
{{- end -}}
{{- join " " $items -}}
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
