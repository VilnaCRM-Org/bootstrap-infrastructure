{{- define "flagEvents.validate" -}}
{{- if ne .Release.Namespace "flag-events" -}}
{{- fail "the alerts name the namespace flag-events" -}}
{{- end -}}
{{- if not (has .Values.environment (list "test" "prod")) -}}
{{- fail "environment must be test or prod" -}}
{{- end -}}
{{- if not (has .Values.kafka.namespace (list "kafka" "kafka-test")) -}}
{{- fail "kafka.namespace must be kafka or kafka-test" -}}
{{- end -}}
{{- if and .Values.kafka.authority (not (contains "BEGIN CERTIFICATE" .Values.kafka.authority)) -}}
{{- fail "kafka.authority must be the certificate of the authority of Kafka" -}}
{{- end -}}
{{- if contains "PRIVATE KEY" .Values.kafka.authority -}}
{{- fail "kafka.authority must not hold a private key" -}}
{{- end -}}
{{- end -}}

{{- define "flagEvents.broker" -}}
kafka.{{ .Values.kafka.namespace }}.svc:9093
{{- end -}}

{{- define "flagEvents.labels" -}}
app.kubernetes.io/name: {{ . }}
app.kubernetes.io/instance: flag-events
{{- end -}}

{{- define "flagEvents.config" -}}
{{- .Files.Get "files/ship.yaml" | replace "${ENVIRONMENT}" .Values.environment | replace "${BROKER}" (include "flagEvents.broker" .) | replace "${TOPIC}" .Values.kafka.topic | replace "${USERNAME}" .Values.shipper.user -}}
{{- end -}}

{{- define "flagEvents.image" -}}
{{ required "an image needs a repository" .repository }}:{{ required "an image needs a tag" .tag }}@{{ required "an image needs a digest" .digest }}
{{- end -}}

{{/* DNS and Kafka. */}}
{{- define "flagEvents.egress" -}}
- to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system
      podSelector:
        matchLabels:
          k8s-app: kube-dns
  ports:
    - protocol: UDP
      port: 53
    - protocol: TCP
      port: 53
- to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: {{ .Values.kafka.namespace }}
      podSelector:
        matchLabels:
          app.kubernetes.io/name: kafka
  ports:
    - protocol: TCP
      port: 9093
{{- end -}}

{{- define "flagEvents.sealed" -}}
apiVersion: bitnami.com/v1alpha1
kind: SealedSecret
metadata:
  name: {{ .name }}
  namespace: {{ .namespace }}
spec:
  encryptedData:
    {{- range $key, $value := .data }}
    {{ $key }}: {{ required (printf "the Secret %s needs %s" $.name $key) $value | quote }}
    {{- end }}
  template:
    metadata:
      name: {{ .name }}
      namespace: {{ .namespace }}
{{- end -}}
