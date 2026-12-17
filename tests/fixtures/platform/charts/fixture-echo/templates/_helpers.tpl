{{- define "fixture-echo.labels" -}}
app.kubernetes.io/name: fixture-echo
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "fixture-echo.selectorLabels" -}}
app.kubernetes.io/name: fixture-echo
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
