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
{{- if and (ne $port.enabled false) (not (has $name (list "traefik" "web" "websecure"))) -}}
{{- fail (printf "traefik.ports.%s is not a known entry point of the edge" $name) -}}
{{- end -}}
{{- end -}}
{{- if or $t.ports.traefik.hostPort ($t.ports.traefik.expose).default -}}
{{- fail "traefik.ports.traefik must not be exposed" -}}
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
{{- if or (not .Values.gateway.hostnames) (not .Values.gateway.routeNamespaces) -}}
{{- fail "gateway.hostnames and gateway.routeNamespaces must be set" -}}
{{- end -}}
{{- $want := prepend .Values.gateway.routeNamespaces .Release.Namespace | sortAlpha -}}
{{- if ne (toJson $want) (toJson (sortAlpha $t.providers.kubernetesGateway.namespaces)) -}}
{{- fail (printf "traefik.providers.kubernetesGateway.namespaces must be %s" (join ", " $want)) -}}
{{- end -}}
{{- end -}}
