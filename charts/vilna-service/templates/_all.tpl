{{/*
Renders every enabled component in a fixed order. Each component template
returns an empty string or one YAML document; only non-empty results are
joined with "---".

The consumer must load this library as a subchart named "vilna-service".
Helm lists an aliased or renamed dependency under its new name, and the schema
and library defaults then apply to that key only, so a stray top-level
"vilna-service:" key would render unvalidated. Other dependencies may still use
an alias.
*/}}
{{- define "vilna-service.all" -}}
{{- if not (hasKey .Subcharts "vilna-service") -}}
{{- fail (printf "vilna-service: the dependency must not use an alias or a rename (found subcharts %v); values are read only from the \"vilna-service\" key, so an aliased dependency would bypass validation" (keys .Subcharts | sortAlpha)) -}}
{{- end -}}
{{- if not (hasKey .Values "vilna-service") -}}
{{- fail "vilna-service: values must be set under the \"vilna-service\" key; renaming or aliasing the dependency is not supported" -}}
{{- end -}}
{{- $ctx := dict "root" . "v" (index .Values "vilna-service") -}}
{{- include "vilna-service.validate" $ctx -}}
{{- if include "vilna-service.inkafka" $ctx -}}
{{- include "vilna-service.kafkaall" $ctx -}}
{{- else -}}
{{- $docs := list -}}
{{- range $component := list "vilna-service.namespaceobjects" "vilna-service.serviceaccount" "vilna-service.configmap" "vilna-service.kafkausersecret" "vilna-service.service" "vilna-service.canaryservice" "vilna-service.httproute" "vilna-service.loadroute" "vilna-service.networkpolicy" "vilna-service.peerdiscovery" "vilna-service.analysistemplates" "vilna-service.loadscript" "vilna-service.loadtemplate" "vilna-service.loadcronjob" "vilna-service.rollout" "vilna-service.hpa" "vilna-service.pdb" "vilna-service.servicemonitor" "vilna-service.prometheusrule" -}}
{{- $doc := trim (include $component $ctx) -}}
{{- if $doc -}}
{{- $docs = append $docs $doc -}}
{{- end -}}
{{- end -}}
{{- join "\n---\n" $docs -}}
{{- end -}}
{{- end -}}
