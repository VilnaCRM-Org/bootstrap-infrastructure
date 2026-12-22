{{- define "vilna-service.service" -}}
{{- include "vilna-service.servicedoc" (merge (dict "name" (include "vilna-service.name" .)) .) -}}
{{- end -}}

{{/*
The Service of the canary pods. Argo Rollouts adds the pod template hash to the
selector of both Services, so the selector here is the same.
*/}}
{{- define "vilna-service.canaryservice" -}}
{{- if .v.canary.trafficRouting.enabled -}}
{{- include "vilna-service.servicedoc" (merge (dict "name" (include "vilna-service.canaryname" .)) .) -}}
{{- end -}}
{{- end -}}

{{/* One Service. Receives the context with "name" added. */}}
{{- define "vilna-service.servicedoc" -}}
apiVersion: v1
kind: Service
metadata:
  name: {{ .name | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  type: ClusterIP
  selector:
    {{- include "vilna-service.selectorLabels" . | nindent 4 }}
  ports:
    {{- range $p := .v.ports }}
    - name: {{ $p.name | quote }}
      port: {{ int $p.port }}
      targetPort: {{ $p.name | quote }}
      protocol: {{ default "TCP" $p.protocol | quote }}
    {{- end }}
    {{- if .v.metrics.enabled }}
    - name: {{ .v.metrics.name | quote }}
      port: {{ int .v.metrics.port }}
      targetPort: {{ .v.metrics.name | quote }}
      protocol: TCP
    {{- end }}
{{- end -}}
