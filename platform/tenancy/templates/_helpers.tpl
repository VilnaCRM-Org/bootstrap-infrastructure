{{/* Namespace of the tenant for an env. Args: dict "name" "env". */}}
{{- define "vilna-tenancy.ns" -}}
{{- if eq .env "test" }}{{ .name }}-test{{ else }}{{ .name }}{{ end -}}
{{- end -}}

{{/* Namespace of a class for an env. Args: dict "class" "env". */}}
{{- define "vilna-tenancy.classNs" -}}
{{- if or .class.shared (ne .env "test") }}{{ .class.namespace }}{{ else }}{{ .class.namespace }}-test{{ end -}}
{{- end -}}

{{/* Labels of a tenant namespace. Args: dict "tenant" "env". */}}
{{- define "vilna-tenancy.nsLabels" -}}
vilna.io/service: {{ .tenant.name | quote }}
vilna.io/env: {{ .env | quote }}
vilna.io/team: {{ .tenant.team | quote }}
vilna.io/tier: service
policy.sigstore.dev/include: "true"
pod-security.kubernetes.io/enforce: restricted
pod-security.kubernetes.io/audit: restricted
pod-security.kubernetes.io/warn: restricted
{{- end -}}

{{/* Ports list. Arg: list of ints. */}}
{{- define "vilna-tenancy.ports" -}}
{{- range . }}
- protocol: TCP
  port: {{ . }}
{{- end }}
{{- end -}}
