{{/*
Chart-owned Namespace (Pod Security restricted labels), ResourceQuota and
LimitRange of the release namespace, only with platformObjects.enabled (S7.3).
Values mirror the "small" size of platform/tenancy.
*/}}
{{- define "vilna-service.namespaceobjects" -}}
{{- $po := .v.platformObjects -}}
{{- if $po.enabled -}}
{{- $ns := .root.Release.Namespace -}}
{{- $q := $po.quota -}}
{{- $l := $po.limitRange -}}
{{- $labels := dict
  "pod-security.kubernetes.io/enforce" "restricted"
  "pod-security.kubernetes.io/audit" "restricted"
  "pod-security.kubernetes.io/warn" "restricted"
  "vilna.io/tier" "service"
  "vilna.io/env" $po.env
  "vilna.io/service" (include "vilna-service.name" .)
-}}
{{- /* Turning the switch off, a downgrade or an uninstall must not delete the namespace and what else lives in it. */ -}}
{{- $keep := dict
  "helm.sh/resource-policy" "keep"
  "argocd.argoproj.io/sync-options" "Prune=false,Delete=false"
-}}
{{- $namespace := dict "apiVersion" "v1" "kind" "Namespace" "metadata" (dict "name" $ns "labels" $labels "annotations" $keep) -}}
{{- $quota := dict "apiVersion" "v1" "kind" "ResourceQuota" "metadata" (dict "name" "tenancy" "namespace" $ns) "spec" (dict "hard" (dict
  "requests.cpu" ($q.cpu | toString)
  "requests.memory" ($q.memory | toString)
  "limits.memory" ($q.memoryLimit | toString)
  "pods" ($q.pods | toString)
  "services.loadbalancers" "0"
  "services.nodeports" "0")) -}}
{{- $limit := dict "apiVersion" "v1" "kind" "LimitRange" "metadata" (dict "name" "tenancy" "namespace" $ns) "spec" (dict "limits" (list (dict
  "type" "Container"
  "defaultRequest" (dict "cpu" ($l.defaultCpu | toString) "memory" ($l.defaultMemory | toString))
  "default" (dict "memory" ($l.defaultMemoryLimit | toString))
  "max" (dict "memory" ($l.maxMemory | toString))))) -}}
{{- join "\n---\n" (list (toYaml $namespace) (toYaml $quota) (toYaml $limit)) -}}
{{- end -}}
{{- end -}}
