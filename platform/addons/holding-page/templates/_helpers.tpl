{{/* Pinned image reference; fails unless the digest is a lowercase sha256. */}}
{{- define "holding-page.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.Values.image.digest | default "")) -}}
{{- fail "image.digest must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .Values.image.repository .Values.image.tag .Values.image.digest -}}
{{- end -}}

{{- define "holding-page.labels" -}}
app.kubernetes.io/name: holding-page
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "holding-page.selector" -}}
app.kubernetes.io/name: holding-page
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* Explicit hosts of the zone: no wildcard, nothing outside the zone, at most one label before it, never empty. */}}
{{- define "holding-page.hostnames" -}}
{{- $zone := .Values.zone | default "" -}}
{{- if not $zone -}}
{{- fail "zone is required when enabled" -}}
{{- end -}}
{{- if not .Values.hostnames -}}
{{- fail "hostnames must list at least one host when enabled" -}}
{{- end -}}
{{- range .Values.hostnames -}}
{{- if not (or (eq . $zone) (hasSuffix (printf ".%s" $zone) .)) -}}
{{- fail (printf "hostname %q is not the zone %q or a name below it" . $zone) -}}
{{- end -}}
{{- if contains "." (trimSuffix (printf ".%s" $zone) .) -}}
{{- if ne . $zone -}}
{{- fail (printf "hostname %q must have at most one label before the zone %q (Universal SSL covers first-level names only)" . $zone) -}}
{{- end -}}
{{- end -}}
{{- if contains "*" . -}}
{{- fail (printf "hostname %q must not be a wildcard" .) -}}
{{- end -}}
{{- end -}}
{{- toYaml .Values.hostnames -}}
{{- end -}}
