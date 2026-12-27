{{- define "abAnalysis.validate" -}}
{{- if ne .Release.Namespace "ab-analysis" -}}
{{- fail "the namespace must be ab-analysis; the key of an App is in it" -}}
{{- end -}}
{{- if not (has .Values.environment (list "test" "prod")) -}}
{{- fail "environment must be test or prod" -}}
{{- end -}}
{{- if not (has .Values.kafka.namespace (list "kafka" "kafka-test")) -}}
{{- fail "kafka.namespace must be kafka or kafka-test" -}}
{{- end -}}
{{- if not (contains "BEGIN CERTIFICATE" .Values.kafka.authority) -}}
{{- fail "kafka.authority must be the certificate of the authority of Kafka" -}}
{{- end -}}
{{- if contains "PRIVATE KEY" .Values.kafka.authority -}}
{{- fail "kafka.authority must not hold a private key" -}}
{{- end -}}
{{- end -}}

{{- define "abAnalysis.broker" -}}
kafka.{{ .Values.kafka.namespace }}.svc:9093
{{- end -}}

{{- define "abAnalysis.labels" -}}
app.kubernetes.io/name: ab-analysis
app.kubernetes.io/instance: ab-analysis
{{- end -}}

{{- define "abAnalysis.image" -}}
{{ required "an image needs a repository" .repository }}:{{ required "an image needs a tag" .tag }}@{{ required "an image needs a digest" .digest }}
{{- end -}}

{{/* DNS and Kafka. */}}
{{- define "abAnalysis.egress" -}}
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

{{- define "abAnalysis.sealed" -}}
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
