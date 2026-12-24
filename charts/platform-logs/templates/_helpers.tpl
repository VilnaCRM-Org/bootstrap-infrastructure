{{- define "logs.validate" -}}
{{- if ne .Release.Namespace "logs" -}}
{{- fail "the alerts name the namespace logs" -}}
{{- end -}}
{{- if not (regexMatch "^[1-7]d$" (toString .Values.store.retention)) -}}
{{- fail "store.retention must be 1d to 7d: a longer copy belongs in the archive" -}}
{{- end -}}
{{- if and .Values.archive.enabled (not (regexMatch "^https://[0-9a-f]{32}[.]r2[.]cloudflarestorage[.]com$" .Values.archive.endpoint)) -}}
{{- fail "archive.endpoint must be https://<account id>.r2.cloudflarestorage.com" -}}
{{- end -}}
{{- end -}}

{{- define "logs.storeLabels" -}}
app.kubernetes.io/name: victoria-logs
app.kubernetes.io/instance: logs
{{- end -}}

{{- define "logs.collectorLabels" -}}
app.kubernetes.io/name: vector
app.kubernetes.io/instance: logs
{{- end -}}

{{/* The collector of the metrics (add-on observability), as a NetworkPolicy peer. */}}
{{- define "logs.scraper" -}}
- namespaceSelector:
    matchLabels:
      kubernetes.io/metadata.name: observability
  podSelector:
    matchLabels:
      app.kubernetes.io/name: vmagent
      app.kubernetes.io/instance: metrics
      managed-by: vm-operator
{{- end -}}

{{/* The configuration of the archive with its address and bucket. */}}
{{- define "logs.archiveConfig" -}}
{{- .Files.Get "files/archive.yaml" | replace "${ARCHIVE_ENDPOINT}" .Values.archive.endpoint | replace "${ARCHIVE_BUCKET}" .Values.archive.bucket -}}
{{- end -}}

{{- define "logs.image" -}}
{{ required "an image needs a repository" .repository }}:{{ required "an image needs a tag" .tag }}@{{ required "an image needs a digest" .digest }}
{{- end -}}
