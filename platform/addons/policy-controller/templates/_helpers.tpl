{{- define "policy-controller.labels" -}}
app.kubernetes.io/name: policy-controller
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}

{{- define "policy-controller.selector" -}}
app.kubernetes.io/name: policy-controller
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Which requests the API server sends to the controller. Only the tenancy chart sets the
label of the service namespaces. The controller itself adds the second expression to the
live object; without it here, Argo CD would see a difference.
*/}}
{{- define "policy-controller.webhook" -}}
- name: policy.sigstore.dev
  admissionReviewVersions: [v1]
  clientConfig:
    service:
      name: webhook
      namespace: {{ .Release.Namespace }}
  namespaceSelector:
    matchExpressions:
      - key: vilna.io/tier
        operator: In
        values: [service]
      - key: webhooks.knative.dev/exclude
        operator: DoesNotExist
  failurePolicy: {{ if eq .Values.mode "enforce" }}Fail{{ else }}Ignore{{ end }}
  matchPolicy: Equivalent
  sideEffects: None
  timeoutSeconds: 10
{{- end }}

{{/*
The webhook of the controller for its own policies. Argument: a dict with root and name.
*/}}
{{- define "policy-controller.policyWebhook" -}}
- name: {{ .name }}
  admissionReviewVersions: [v1]
  clientConfig:
    service:
      name: webhook
      namespace: {{ .root.Release.Namespace }}
  failurePolicy: Fail
  matchPolicy: Equivalent
  sideEffects: None
  timeoutSeconds: 10
{{- end }}

{{/*
An image as the controller compares it: it writes docker.io out as index.docker.io, and
adds library/ to an official image. A pattern with the short name would never match.
*/}}
{{- define "policy-controller.fullName" -}}
{{- if not (hasPrefix "docker.io/" .) }}{{ . }}
{{- else if contains "/" (trimPrefix "docker.io/" .) }}{{ printf "index.%s" . }}
{{- else }}{{ printf "index.docker.io/library/%s" (trimPrefix "docker.io/" .) }}
{{- end }}
{{- end }}
