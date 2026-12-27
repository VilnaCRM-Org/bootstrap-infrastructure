{{/*
The routes of the service in the API gateway (S7.7, FR-49). The chart adds two steps after
the steps of canary.steps: `setWeight: 100` and an analysis with this Job. So a route appears
only when every canary step has passed, and a failed Job aborts the release. No hook of
Argo CD can do that: PostSync runs while the canary is still in progress.

The Job runs the client of the gateway from its own image. The client compares the file with
what the gateway has and changes nothing when they are equal. It proves who it is with a
token of the ServiceAccount of the service, which is valid for the gateway only.

Argo Rollouts runs no steps for the first version of a service; docs/vilna-service-chart.md
says what to do then.
*/}}
{{- define "vilna-service.routesname" -}}
{{- printf "%s-routes" .v.name -}}
{{- end -}}

{{- define "vilna-service.routesconfigmap" -}}
{{- if .v.routeRegister.enabled -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "vilna-service.routesname" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
data:
  routes.json: {{ toJson .v.routeRegister.routes | quote }}
{{- end -}}
{{- end -}}

{{- define "vilna-service.routetemplate" -}}
{{- $v := .v -}}
{{- $register := $v.routeRegister -}}
{{- if $register.enabled -}}
{{- /* Without commonLabels, like the load: the admission policy knows only our labels. */ -}}
{{- $part := merge (dict "name" (printf "%s-route-register" $v.name) "part" "route-register" "egress" (dict "classes" (list "gateway-control"))) . -}}
{{- $_ := set $part "v" (omit $v "commonLabels") -}}
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: route-register
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  metrics:
    - name: route-register
      count: 1
      failureLimit: 0
      provider:
        job:
          spec:
            backoffLimit: 2
            activeDeadlineSeconds: {{ int $register.activeDeadlineSeconds }}
            ttlSecondsAfterFinished: 3600
            template:
              metadata:
                labels:
                  {{- include "vilna-service.extrapodlabels" $part | nindent 18 }}
              spec:
                restartPolicy: Never
                serviceAccountName: {{ $v.name | quote }}
                {{- include "vilna-service.extrapodspec" . | nindent 16 }}
                containers:
                  - name: route-register
                    image: {{ printf "%s@%s" $register.image.repository $register.image.digest | quote }}
                    imagePullPolicy: IfNotPresent
                    {{- with $register.command }}
                    command:
                      {{- toYaml . | nindent 22 }}
                    {{- end }}
                    env:
                      - name: ROUTE_SERVICE
                        value: {{ $v.name | quote }}
                      - name: ROUTE_FILE
                        value: /routes/routes.json
                      - name: ROUTE_GATEWAY_URL
                        value: {{ $register.gatewayUrl | quote }}
                      - name: ROUTE_TOKEN_FILE
                        value: /var/run/secrets/gateway/token
                    resources:
                      {{- toYaml $register.resources | nindent 22 }}
                    securityContext:
                      {{- include "vilna-service.containerSecurityContext" . | nindent 22 }}
                    volumeMounts:
                      - name: routes
                        mountPath: /routes
                        readOnly: true
                      - name: token
                        mountPath: /var/run/secrets/gateway
                        readOnly: true
                      - name: tmp
                        mountPath: /tmp
                volumes:
                  - name: routes
                    configMap:
                      name: {{ include "vilna-service.routesname" . | quote }}
                  - name: token
                    projected:
                      sources:
                        - serviceAccountToken:
                            audience: {{ $register.audience | quote }}
                            expirationSeconds: 600
                            path: token
                  - name: tmp
                    emptyDir:
                      sizeLimit: 16Mi
{{- end -}}
{{- end -}}

{{/* The two steps that end the canary. */}}
{{- define "vilna-service.routesteps" -}}
- setWeight: 100
- analysis:
    templates:
      - templateName: route-register
{{- end -}}
