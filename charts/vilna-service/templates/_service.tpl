{{- define "vilna-service.service" -}}
apiVersion: v1
kind: Service
metadata:
  name: {{ include "vilna-service.name" . | quote }}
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
