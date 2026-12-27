{{- define "flags-public.validate" -}}
{{- if ne .Release.Namespace "flags-public" -}}
{{- fail "the network policy of the add-on flags names the namespace flags-public" -}}
{{- end -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.Values.image.digest | default "")) -}}
{{- fail "image.digest must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- if not (regexMatch "^[a-z0-9-]+\\.[a-z]+$" .Values.zone) -}}
{{- fail "zone is required when enabled" -}}
{{- end -}}
{{- if not .Values.edgeRole -}}
{{- fail "edgeRole is required when enabled" -}}
{{- end -}}
{{- if not .Values.origins -}}
{{- fail "origins must list at least one page when enabled" -}}
{{- end -}}
{{- range .Values.origins -}}
{{- if not (regexMatch (printf "^https://([a-z0-9-]+\\.)?%s$" ($.Values.zone | replace "." "\\.")) .) -}}
{{- fail (printf "origin %q is not https:// and a host of the zone %q" . $.Values.zone) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "flags-public.labels" -}}
app.kubernetes.io/name: flags-public
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "flags-public.selector" -}}
app.kubernetes.io/name: flags-public
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
