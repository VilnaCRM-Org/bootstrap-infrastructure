{{/*
Renders every enabled component in a fixed order. Each component template
returns an empty string or one YAML document; only non-empty results are
joined with "---".
*/}}
{{- define "vilna-service.all" -}}
{{- $ctx := dict "root" . "v" (index .Values "vilna-service") -}}
{{- include "vilna-service.validate" $ctx -}}
{{- $docs := list -}}
{{- range $component := list "vilna-service.serviceaccount" "vilna-service.configmap" "vilna-service.service" "vilna-service.rollout" "vilna-service.hpa" "vilna-service.pdb" -}}
{{- $doc := trim (include $component $ctx) -}}
{{- if $doc -}}
{{- $docs = append $docs $doc -}}
{{- end -}}
{{- end -}}
{{- join "\n---\n" $docs -}}
{{- end -}}
