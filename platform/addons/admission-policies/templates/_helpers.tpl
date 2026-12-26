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

{{/*
The namespaces that the tenancy policies cover, as policy name prefix and selector.
Only the tenancy chart sets the label. The holding page is no service, so its namespace
is selected by the name label, which the API server sets itself.
*/}}
{{- define "admission-policies.scopes" -}}
- prefix: vilna-tenancy
  selector:
    matchLabels:
      vilna.io/tier: service
- prefix: vilna-holding-page
  selector:
    matchLabels:
      kubernetes.io/metadata.name: holding-page
{{- end }}

{{/*
The service of the namespace, as CEL: the namespace is its name, with -test in test.
*/}}
{{- define "admission-policies.serviceName" -}}
(request.namespace.endsWith('-test') ?
request.namespace.substring(0, size(request.namespace) - 5) :
request.namespace)
{{- end }}

{{/*
The repository of that service, as CEL. Only the gateway has another name there: its
namespace is api-gateway (GATEWAY_REPOSITORY in scripts/platform_services.py).
*/}}
{{- define "admission-policies.repository" -}}
(request.namespace in ['api-gateway', 'api-gateway-test'] ? 'api-gateway-service' :
{{ include "admission-policies.serviceName" . }})
{{- end }}

{{/*
The Rollout of that service that visitors reach, as CEL. The gateway has two workloads,
and neither has the name of its namespace.
*/}}
{{- define "admission-policies.workload" -}}
(request.namespace in ['api-gateway', 'api-gateway-test'] ? 'iam-gateway' :
{{ include "admission-policies.serviceName" . }})
{{- end }}

{{/*
Whether a pod or pod template has the label of the synthetic load, as CEL. With it the
pod reaches the entry point `load` of the edge (platform/tenancy, platform/addons/edge).
*/}}
{{- define "admission-policies.hasLoadLabel" -}}
(has({{ . }}.metadata) && has({{ . }}.metadata.labels) &&
'vilna.io/egress-synthetic-load' in {{ . }}.metadata.labels &&
{{ . }}.metadata.labels['vilna.io/egress-synthetic-load'] == 'true')
{{- end }}

{{/*
Whether a pod or pod template is one of the route registration (S7.7), as CEL. One with the
label of the load too is judged as the load.
*/}}
{{- define "admission-policies.hasRouteLabel" -}}
(has({{ . }}.metadata) && has({{ . }}.metadata.labels) &&
'app.kubernetes.io/component' in {{ . }}.metadata.labels &&
{{ . }}.metadata.labels['app.kubernetes.io/component'] == 'route-register' &&
!('vilna.io/egress-synthetic-load' in {{ . }}.metadata.labels))
{{- end }}

{{/*
Every image that a pod names, as a CEL list. The argument is the variable with the pod.
*/}}
{{- define "admission-policies.podImages" -}}
({{ . }}.spec.containers.map(c, c.image) +
(has({{ . }}.spec.initContainers) ? {{ . }}.spec.initContainers.map(c, c.image) : []) +
(has({{ . }}.spec.ephemeralContainers) ?
{{ . }}.spec.ephemeralContainers.map(c, c.image) : []) +
(has({{ . }}.spec.volumes) ?
{{ . }}.spec.volumes.filter(v, has(v.image)).map(v, v.image.reference) : []))
{{- end }}

{{/*
Every container of the variable `object` that keeps its settings for the whole life of
the pod, as a CEL list. A debug container is left out: it can set no requests.
*/}}
{{- define "admission-policies.containers" -}}
(object.spec.containers +
(has(object.spec.initContainers) ? object.spec.initContainers : []))
{{- end }}

{{/*
Whether a Job is the smoke test of the shadow canary, as CEL: in a listed namespace, with
the name label of the smoke and without the label of the load. Two policies use it, one
negated, so every Job of Argo Rollouts is judged by exactly one of them.
*/}}
{{- define "admission-policies.isSmoke" -}}
(request.namespace in {{ .Values.images.smokeNamespaces | toJson | replace "\"" "'" }} &&
has(object.spec.template.metadata) && has(object.spec.template.metadata.labels) &&
'app.kubernetes.io/name' in object.spec.template.metadata.labels &&
object.spec.template.metadata.labels['app.kubernetes.io/name'] ==
{{ include "admission-policies.serviceName" . }} + '-smoke' &&
!('vilna.io/egress-synthetic-load' in object.spec.template.metadata.labels))
{{- end }}
