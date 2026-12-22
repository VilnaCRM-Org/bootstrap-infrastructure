{{/*
Namespaced read-only Role and RoleBinding for the service's own ServiceAccount
(S7.3). Only get, list and watch on discovery.k8s.io endpointslices; nothing
cluster-wide. Renders with peerDiscovery.enabled.
*/}}
{{- define "vilna-service.peerdiscovery" -}}
{{- if .v.peerDiscovery.enabled -}}
{{- $name := printf "%s-endpointslices" (include "vilna-service.name" .) -}}
{{- $meta := dict "name" $name "namespace" .root.Release.Namespace "labels" (include "vilna-service.labels" . | fromYaml) -}}
{{- $role := dict "apiVersion" "rbac.authorization.k8s.io/v1" "kind" "Role" "metadata" $meta "rules" (list (dict "apiGroups" (list "discovery.k8s.io") "resources" (list "endpointslices") "verbs" (list "get" "list" "watch"))) -}}
{{- $binding := dict "apiVersion" "rbac.authorization.k8s.io/v1" "kind" "RoleBinding" "metadata" $meta "roleRef" (dict "apiGroup" "rbac.authorization.k8s.io" "kind" "Role" "name" $name) "subjects" (list (dict "kind" "ServiceAccount" "name" (include "vilna-service.name" .) "namespace" .root.Release.Namespace)) -}}
{{- join "\n---\n" (list (toYaml $role) (toYaml $binding)) -}}
{{- end -}}
{{- end -}}
