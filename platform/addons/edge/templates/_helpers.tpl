{{- define "edge.labels" -}}
app.kubernetes.io/name: edge
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* The labels that the Traefik chart puts on its pods and selectors. */}}
{{- define "edge.traefikSelector" -}}
app.kubernetes.io/name: traefik
app.kubernetes.io/instance: {{ .Release.Name }}-{{ .Release.Namespace }}
{{- end -}}

{{/* JSON list of every namespace that a listener admits, sorted and unique. */}}
{{- define "edge.routeNamespaces" -}}
{{- $found := list -}}
{{- range .Values.gateway.listeners -}}
{{- $found = concat $found (.namespaces | default list) -}}
{{- end -}}
{{- $found | uniq | sortAlpha | toJson -}}
{{- end -}}

{{/* CEL test for the reviewed hostPort exemptions; `false` when there is none. */}}
{{- define "edge.hostPortExemptions" -}}
false
{{- range .Values.hostPortPolicy.exemptions }}
{{- range $name := list .namespace .daemonSet }}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]*[a-z0-9])?$" (toString $name)) }}
{{- fail "each hostPortPolicy.exemptions entry needs a namespace and a daemonSet name" }}
{{- end }}
{{- end }}
{{- if not .ports }}
{{- fail "each hostPortPolicy.exemptions entry needs its ports" }}
{{- end }}
{{- $ports := list }}
{{- range .ports }}
{{- $ports = append $ports (int .) }}
{{- end }}
|| (request.namespace == '{{ .namespace }}' && '{{ .daemonSet }}' in variables.daemonSets &&
variables.hostPorts.all(ports, ports.all(p, p.hostPort in {{ toJson $ports }} &&
(!has(p.protocol) || p.protocol == 'TCP'))))
{{- end }}
{{- end -}}

{{/* Fails the render when the Traefik values do not match `edge.mode`. */}}
{{- define "edge.validate" -}}
{{- $mode := .Values.edge.mode -}}
{{- $t := .Values.traefik -}}
{{- $web := $t.ports.web -}}
{{- $websecure := $t.ports.websecure -}}
{{- $spec := $t.service.spec -}}
{{- if not (has $mode (list "tunnel" "hostPort" "serviceLB")) -}}
{{- fail (printf "edge.mode must be tunnel, hostPort or serviceLB, got %q" (toString $mode)) -}}
{{- end -}}
{{- if or (ne $t.fullnameOverride "traefik") $t.nameOverride $t.instanceLabelOverride $t.namespaceOverride $t.service.nameOverride -}}
{{- fail "the Traefik names are fixed: fullnameOverride must be traefik and no other name override may be set" -}}
{{- end -}}
{{/* The Traefik chart itself adds the key `default` to this map while it renders. */}}
{{- $services := omit ($t.service.additionalServices | default dict) "default" -}}
{{- if or $t.hostNetwork $services $t.additionalArguments $t.extraObjects -}}
{{- fail "traefik.hostNetwork, service.additionalServices, additionalArguments and extraObjects are not allowed" -}}
{{- end -}}
{{- if $t.api -}}
{{- fail "traefik.api must be null: the dashboard and the API stay off" -}}
{{- end -}}
{{- range $name, $port := $t.ports -}}
{{- if and (ne $port.enabled false) (not (has $name (list "traefik" "web" "websecure" "metrics"))) -}}
{{- fail (printf "traefik.ports.%s is not a known entry point of the edge" $name) -}}
{{- end -}}
{{- end -}}
{{- range $name := list "traefik" "metrics" -}}
{{- $port := index $t.ports $name -}}
{{- if or $port.hostPort ($port.expose).default -}}
{{- fail (printf "traefik.ports.%s must not be exposed" $name) -}}
{{- end -}}
{{- end -}}
{{- if or ($web.forwardedHeaders).insecure ($web.forwardedHeaders).trustedIPs -}}
{{- fail "traefik.ports.web.forwardedHeaders must trust nobody" -}}
{{- end -}}
{{- if ne (int $web.exposedPort) 80 -}}
{{- fail "traefik.ports.web.exposedPort must be 80" -}}
{{- end -}}
{{- if and (ne $websecure.enabled false) (ne (int $websecure.exposedPort) 443) -}}
{{- fail "traefik.ports.websecure.exposedPort must be 443" -}}
{{- end -}}
{{- if eq $mode "tunnel" -}}
{{- if ne $spec.type "ClusterIP" -}}
{{- fail (printf "edge.mode=tunnel needs traefik.service.spec.type ClusterIP, got %s" (toString $spec.type)) -}}
{{- end -}}
{{- if or $web.hostPort $websecure.hostPort -}}
{{- fail "edge.mode=tunnel allows no hostPort" -}}
{{- end -}}
{{- if ne $websecure.enabled false -}}
{{- fail "edge.mode=tunnel needs traefik.ports.websecure.enabled=false" -}}
{{- end -}}
{{- end -}}
{{- if eq $mode "hostPort" -}}
{{- if ne $spec.type "ClusterIP" -}}
{{- fail (printf "edge.mode=hostPort needs traefik.service.spec.type ClusterIP, got %s" (toString $spec.type)) -}}
{{- end -}}
{{- if ne (int $web.hostPort) 80 -}}
{{- fail "edge.mode=hostPort needs traefik.ports.web.hostPort 80" -}}
{{- end -}}
{{- if and (ne $websecure.enabled false) (ne (int $websecure.hostPort) 443) -}}
{{- fail "edge.mode=hostPort needs traefik.ports.websecure.hostPort 443" -}}
{{- end -}}
{{- if ne (toString $t.updateStrategy.rollingUpdate.maxSurge) "0" -}}
{{- fail "edge.mode=hostPort needs traefik.updateStrategy.rollingUpdate.maxSurge 0: a second pod cannot bind the port" -}}
{{- end -}}
{{- end -}}
{{- if eq $mode "serviceLB" -}}
{{- if or (ne $spec.type "LoadBalancer") (ne (toString $spec.externalTrafficPolicy) "Local") -}}
{{- fail "edge.mode=serviceLB needs traefik.service.spec type LoadBalancer and externalTrafficPolicy Local" -}}
{{- end -}}
{{- if or $web.hostPort $websecure.hostPort -}}
{{- fail "edge.mode=serviceLB allows no hostPort on the Traefik pods" -}}
{{- end -}}
{{- end -}}
{{- $_ := include "edge.hostPortExemptions" . -}}
{{- if not (has .Values.environment (list "test" "prod")) -}}
{{- fail "environment must be test or prod" -}}
{{- end -}}
{{- if not .Values.gateway.listeners -}}
{{- fail "gateway.listeners must be set" -}}
{{- end -}}
{{- range $name, $listener := .Values.gateway.listeners -}}
{{- if or (not $listener.hostname) (not $listener.namespaces) -}}
{{- fail (printf "gateway.listeners.%s needs a hostname and its namespaces" $name) -}}
{{- end -}}
{{- end -}}
{{- $want := prepend (include "edge.routeNamespaces" . | fromJsonArray) .Release.Namespace | sortAlpha -}}
{{- if ne (toJson $want) (toJson (sortAlpha $t.providers.kubernetesGateway.namespaces)) -}}
{{- fail (printf "traefik.providers.kubernetesGateway.namespaces must be %s" (join ", " $want)) -}}
{{- end -}}
{{- end -}}
