{{/*
Egress classes (S7.3). The table equals `classes` in
platform/tenancy/values.yaml; tests/unit/test_vilna_service_egress_table.py
keeps the two in step. A class with "shared: true" has no "-test" twin.
*/}}
{{- define "vilna-service.egressClasses" -}}
observability:
  namespace: observability
  shared: true
  ports: [8428, 9428]
flags:
  namespace: flags
  ports: [1031]
kafka:
  namespace: kafka
  ports: [9093]
valkey:
  namespace: valkey
  ports: [6379, 26379]
valkey-history:
  namespace: valkey
  ports: [6379, 16379]
databases:
  namespace: databases
  shared: true
  ports: [5432]
mail:
  namespace: mail
  ports: [1025, 8025]
logs:
  namespace: logs
  shared: true
  ports: [9428]
gateway-control:
  namespace: api-gateway
  ports: [8081]
gateway-check:
  namespace: api-gateway
  ports: [8080]
external:
  ports: [443, 587]
  except:
    - 10.0.0.0/8
    - 172.16.0.0/12
    - 192.168.0.0/16
    - 169.254.0.0/16
    - 100.64.0.0/10
{{- end -}}

{{/* Namespace of a class for an env. Args: dict "class" "env". */}}
{{- define "vilna-service.classNamespace" -}}
{{- if or .class.shared (ne .env "test") }}{{ .class.namespace }}{{ else }}{{ .class.namespace }}-test{{ end -}}
{{- end -}}

{{/*
Ports as NetworkPolicy ports. Arg: list of ints (TCP) or dicts with "port" and
"protocol".
*/}}
{{- define "vilna-service.netPorts" -}}
{{- $ports := list -}}
{{- range . -}}
{{- if kindIs "map" . -}}
{{- $ports = append $ports (dict "protocol" .protocol "port" (int .port)) -}}
{{- else -}}
{{- $ports = append $ports (dict "protocol" "TCP" "port" (int .)) -}}
{{- end -}}
{{- end -}}
{{- toYaml $ports -}}
{{- end -}}

{{/*
One NetworkPolicy document. Args: dict "ctx" "suffix" "extra" (labels added to
the pod selector) "spec" (the policy body without podSelector).
*/}}
{{- define "vilna-service.policy" -}}
{{- $selector := merge (dict) (include "vilna-service.selectorLabels" .ctx | fromYaml) (default (dict) .extra) -}}
{{- $doc := dict
  "apiVersion" "networking.k8s.io/v1"
  "kind" "NetworkPolicy"
  "metadata" (dict
    "name" (printf "%s-%s" (include "vilna-service.name" .ctx) .suffix)
    "namespace" .ctx.root.Release.Namespace
    "labels" (include "vilna-service.labels" .ctx | fromYaml))
  "spec" (merge (dict "podSelector" (dict "matchLabels" $selector)) .spec)
-}}
{{- toYaml $doc -}}
{{- end -}}

{{/* A namespaceSelector peer on the kubernetes.io/metadata.name label. Arg: namespace. */}}
{{- define "vilna-service.nsPeer" -}}
{{- toYaml (dict "namespaceSelector" (dict "matchLabels" (dict "kubernetes.io/metadata.name" .))) -}}
{{- end -}}

{{/*
Chart-owned NetworkPolicies of this service's pods, only with
platformObjects.enabled. Egress to a class needs the class in egress.classes;
the external rule needs egress.external. Several documents, "---" separated.
*/}}
{{- define "vilna-service.networkpolicy" -}}
{{- $v := .v -}}
{{- $po := $v.platformObjects -}}
{{- if $po.enabled -}}
{{- $classes := include "vilna-service.egressClasses" . | fromYaml -}}
{{- $docs := list -}}
{{- $docs = append $docs (include "vilna-service.policy" (dict "ctx" . "suffix" "default-deny" "spec" (dict "policyTypes" (list "Ingress" "Egress")))) -}}
{{- $dns := dict "to" (list (merge (include "vilna-service.nsPeer" "kube-system" | fromYaml) (dict "podSelector" (dict "matchLabels" (dict "k8s-app" "kube-dns"))))) "ports" (list (dict "protocol" "UDP" "port" 53) (dict "protocol" "TCP" "port" 53)) -}}
{{- $docs = append $docs (include "vilna-service.policy" (dict "ctx" . "suffix" "allow-dns" "spec" (dict "policyTypes" (list "Egress") "egress" (list $dns)))) -}}
{{- $from := $po.ingress.from -}}
{{- $fromNs := "edge" -}}
{{- if eq $from "api-gateway" -}}
{{- $fromNs = include "vilna-service.classNamespace" (dict "class" (get $classes "gateway-control") "env" $po.env) -}}
{{- end -}}
{{- $servePorts := list -}}
{{- range $p := $v.ports -}}
{{- $servePorts = append $servePorts (dict "port" (default $p.port $p.containerPort) "protocol" (default "TCP" $p.protocol)) -}}
{{- end -}}
{{- $in := dict "from" (list (include "vilna-service.nsPeer" $fromNs | fromYaml)) "ports" (include "vilna-service.netPorts" $servePorts | fromYamlArray) -}}
{{- $docs = append $docs (include "vilna-service.policy" (dict "ctx" . "suffix" (printf "ingress-%s" $from) "spec" (dict "policyTypes" (list "Ingress") "ingress" (list $in)))) -}}
{{- if and $po.ingress.scrape $v.metrics.enabled -}}
{{- $scrape := dict "from" (list (include "vilna-service.nsPeer" "observability" | fromYaml)) "ports" (include "vilna-service.netPorts" (list $v.metrics.port) | fromYamlArray) -}}
{{- $docs = append $docs (include "vilna-service.policy" (dict "ctx" . "suffix" "ingress-observability" "spec" (dict "policyTypes" (list "Ingress") "ingress" (list $scrape)))) -}}
{{- end -}}
{{- range $class := $v.egress.classes -}}
{{- $c := get $classes $class -}}
{{- $rule := dict "to" (list (include "vilna-service.nsPeer" (include "vilna-service.classNamespace" (dict "class" $c "env" $po.env)) | fromYaml)) "ports" (include "vilna-service.netPorts" $c.ports | fromYamlArray) -}}
{{- $docs = append $docs (include "vilna-service.policy" (dict "ctx" $ "suffix" (printf "egress-%s" $class) "extra" (dict (printf "vilna.io/egress-%s" $class) "true") "spec" (dict "policyTypes" (list "Egress") "egress" (list $rule)))) -}}
{{- end -}}
{{- if $v.egress.external -}}
{{- $c := get $classes "external" -}}
{{- $block := dict "cidr" "0.0.0.0/0" "except" (concat $c.except $po.nodeCidrs) -}}
{{- $rule := dict "to" (list (dict "ipBlock" $block)) "ports" (include "vilna-service.netPorts" $c.ports | fromYamlArray) -}}
{{- $docs = append $docs (include "vilna-service.policy" (dict "ctx" . "suffix" "egress-external" "extra" (dict "vilna.io/egress" "external") "spec" (dict "policyTypes" (list "Egress") "egress" (list $rule)))) -}}
{{- end -}}
{{- join "\n---\n" $docs -}}
{{- end -}}
{{- end -}}
