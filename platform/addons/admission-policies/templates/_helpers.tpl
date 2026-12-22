{{/*
The binding of one policy. The policy itself selects the namespaces, so a binding
cannot narrow it. A CEL error counts as a violation (failurePolicy Fail), and in
Audit mode a violation never refuses a request.
*/}}
{{- define "admission-policies.binding" -}}
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: {{ .name }}
spec:
  policyName: {{ .name }}
  validationActions: {{ if eq .mode "Deny" }}[Deny]{{ else }}[Warn, Audit]{{ end }}
{{- end }}
