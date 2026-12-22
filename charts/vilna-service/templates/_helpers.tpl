{{/*
Helpers receive a dict with "root" (the consumer's top-level context) and "v"
(the validated values under the "vilna-service" key).
*/}}

{{- define "vilna-service.name" -}}
{{- .v.name -}}
{{- end -}}

{{- define "vilna-service.canaryname" -}}
{{- printf "%s-canary" .v.name -}}
{{- end -}}

{{- define "vilna-service.selectorLabels" -}}
app.kubernetes.io/name: {{ include "vilna-service.name" . | quote }}
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
{{- end -}}

{{- define "vilna-service.labels" -}}
{{- $standard := dict
  "app.kubernetes.io/name" (include "vilna-service.name" .)
  "app.kubernetes.io/instance" .root.Release.Name
  "app.kubernetes.io/managed-by" .root.Release.Service
  "app.kubernetes.io/part-of" "vilnacrm"
  "helm.sh/chart" (regexReplaceAll "[-._]+$" (printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" | trunc 63) "")
-}}
{{- toYaml (merge $standard (default (dict) .v.commonLabels)) -}}
{{- end -}}

{{/*
Pod template labels: the standard labels without "helm.sh/chart". The chart
version changes on every library release, and a pod template label change
restarts every pod through a canary.
*/}}
{{- define "vilna-service.podLabels" -}}
{{- $standard := dict
  "app.kubernetes.io/name" (include "vilna-service.name" .)
  "app.kubernetes.io/instance" .root.Release.Name
  "app.kubernetes.io/managed-by" .root.Release.Service
  "app.kubernetes.io/part-of" "vilnacrm"
-}}
{{- $egress := .v.egress | default dict -}}
{{- range $class := $egress.classes | default list -}}
{{- $_ := set $standard (printf "vilna.io/egress-%s" $class) "true" -}}
{{- end -}}
{{- if $egress.external -}}
{{- $_ := set $standard "vilna.io/egress" "external" -}}
{{- end -}}
{{- toYaml (merge $standard (omit (default (dict) .v.commonLabels) "helm.sh/chart")) -}}
{{- end -}}
