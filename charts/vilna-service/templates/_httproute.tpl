{{/*
One header filter. Receives a dict with "type" (RequestHeaderModifier or
ResponseHeaderModifier), "key" (the filter field) and "m" (the modifier
values). Returns an empty string when the modifier has no set, add or remove
entry; empty lists are omitted.
*/}}
{{- define "vilna-service.headerFilter" -}}
{{- $m := .m | default dict -}}
{{- if or $m.set $m.add $m.remove -}}
{{- $body := dict -}}
{{- range $op := list "set" "add" "remove" -}}
{{- with get $m $op -}}
{{- $_ := set $body $op . -}}
{{- end -}}
{{- end -}}
{{- toYaml (list (dict "type" .type .key $body)) -}}
{{- end -}}
{{- end -}}

{{/*
Gateway API HTTPRoute to this chart's Service (D4, D5, D6). Each rule names a
ports[] entry; the backendRef carries that entry's Service port number. With
canary.trafficRouting every rule also names the canary Service, because the plugin
of Argo Rollouts changes the weights only of a rule with both.
*/}}
{{- define "vilna-service.httproute" -}}
{{- $v := .v -}}
{{- if $v.httpRoute.enabled -}}
{{- $service := include "vilna-service.name" . -}}
{{- $numbers := dict -}}
{{- range $p := $v.ports -}}
{{- $_ := set $numbers $p.name (int $p.port) -}}
{{- end -}}
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: {{ $service | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  parentRefs:
    {{- range $ref := $v.httpRoute.parentRefs }}
    - group: gateway.networking.k8s.io
      kind: Gateway
      name: {{ $ref.name | quote }}
      {{- with $ref.namespace }}
      namespace: {{ . | quote }}
      {{- end }}
      {{- with $ref.sectionName }}
      sectionName: {{ . | quote }}
      {{- end }}
    {{- end }}
  hostnames:
    {{- range $host := $v.httpRoute.hostnames }}
    - {{ $host | quote }}
    {{- end }}
  rules:
    {{- range $rule := $v.httpRoute.rules }}
    {{- $matches := $rule.matches | default (list (dict "path" (dict "type" "PathPrefix" "value" "/"))) }}
    - matches:
        {{- range $match := $matches }}
        - path:
            type: {{ $match.path.type | quote }}
            value: {{ $match.path.value | quote }}
        {{- end }}
      {{- $requestHeaders := $rule.requestHeaders }}
      {{- if $v.canary.shadow.enabled }}
      {{- /* No visitor may send the internal headers of the platform to the service. */}}
      {{- $requestHeaders = include "vilna-service.withoutheaders" (dict "m" $requestHeaders "names" (list "x-vilna-shadow" "x-vilna-shadow-verified" "x-vilna-synthetic" "x-vilna-variant")) | fromYaml }}
      {{- end }}
      {{- $request := include "vilna-service.headerFilter" (dict "type" "RequestHeaderModifier" "key" "requestHeaderModifier" "m" $requestHeaders) }}
      {{- $response := include "vilna-service.headerFilter" (dict "type" "ResponseHeaderModifier" "key" "responseHeaderModifier" "m" $rule.responseHeaders) }}
      {{- if or $request $response }}
      filters:
        {{- with $request }}
        {{- . | nindent 8 }}
        {{- end }}
        {{- with $response }}
        {{- . | nindent 8 }}
        {{- end }}
      {{- end }}
      backendRefs:
        - group: ""
          kind: Service
          name: {{ $service | quote }}
          port: {{ get $numbers $rule.port }}
          {{- if $v.canary.trafficRouting.enabled }}
          weight: 100
        - group: ""
          kind: Service
          name: {{ include "vilna-service.canaryname" $ | quote }}
          port: {{ get $numbers $rule.port }}
          weight: 0
          {{- end }}
    {{- end }}
{{- end -}}
{{- end -}}
