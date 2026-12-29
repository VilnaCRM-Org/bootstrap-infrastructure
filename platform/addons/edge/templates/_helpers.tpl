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

{{/* `true` when the entry point of the synthetic load is on, else empty. */}}
{{- define "edge.load" -}}
{{- if eq (toString .Values.traefik.ports.load.enabled) "true" }}true{{ end -}}
{{- end -}}

{{/* The entry point `load` must stay inside the cluster (S9.9). */}}
{{- define "edge.validateLoad" -}}
{{- $t := .Values.traefik -}}
{{- $port := $t.ports.load -}}
{{- $service := $t.service.additionalServices.load -}}
{{- if ne (toString $port.enabled) (toString $service.enabled) -}}
{{- fail "traefik.ports.load.enabled and traefik.service.additionalServices.load.enabled must be equal" -}}
{{- end -}}
{{- if include "edge.load" . -}}
{{- if ne .Values.edge.mode "tunnel" -}}
{{- fail "traefik.ports.load needs edge.mode tunnel" -}}
{{- end -}}
{{- if or (ne (int $port.port) 8001) $port.hostPort $port.exposedPort $port.nodePort $port.targetPort (ne (toJson $port.expose) (toJson (dict "default" false "load" true))) -}}
{{- fail "traefik.ports.load must be port 8001, exposed only on the Service load, without hostPort" -}}
{{- end -}}
{{- if ne (toJson $service.spec) (toJson (dict "type" "ClusterIP")) -}}
{{- fail "traefik.service.additionalServices.load.spec must be only type ClusterIP" -}}
{{- end -}}
{{- $middlewares := $t.ports.web.http.middlewares -}}
{{- if (.Values.gateway.listeners | default dict).api -}}
{{- $middlewares = append $middlewares "drop-client-address@file" -}}
{{- end -}}
{{- if or $port.forwardedHeaders (ne (toJson $port.http) (toJson (dict "aliasHeadersStrategy" $t.ports.web.http.aliasHeadersStrategy "middlewares" $middlewares))) -}}
{{- fail (printf "traefik.ports.load must treat request headers as traefik.ports.web does, with the middlewares %s" (join ", " $middlewares)) -}}
{{- end -}}
{{- if not .Values.gateway.loadNamespaces -}}
{{- fail "traefik.ports.load needs gateway.loadNamespaces" -}}
{{- end -}}
{{- $routes := include "edge.routeNamespaces" . | fromJsonArray -}}
{{- range .Values.gateway.loadNamespaces -}}
{{- if not (has . $routes) -}}
{{- fail (printf "gateway.loadNamespaces: %s has no listener in gateway.listeners" .) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
The gateway behind the listener `api` believes CF-Connecting-IP (S16.5). Only a request of
the tunnel may bring it, and only `web` and `websecure` in the mode `tunnel` get those.
Every other entry point drops the header; edge.validateLoad has the check for the load.
*/}}
{{- define "edge.validateClientAddress" -}}
{{- if (.Values.gateway.listeners | default dict).api -}}
{{- $t := .Values.traefik -}}
{{- $drop := dict "headers" (dict "customRequestHeaders" (dict "CF-Connecting-IP" "")) -}}
{{- if ne (toJson (index $t.providers.file.content.http.middlewares "drop-client-address")) (toJson $drop) -}}
{{- fail "gateway.listeners.api needs the middleware drop-client-address, which drops CF-Connecting-IP" -}}
{{- end -}}
{{- $tunnel := eq .Values.edge.mode "tunnel" -}}
{{- range $name := list "web" "websecure" -}}
{{- $port := index $t.ports $name -}}
{{- $drops := has "drop-client-address@file" (($port.http).middlewares | default list) -}}
{{- if and (ne $port.enabled false) (eq $drops $tunnel) -}}
{{- fail (printf "traefik.ports.%s must %s CF-Connecting-IP in edge.mode %s" $name (ternary "keep" "drop" $tunnel) $.Values.edge.mode) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
The HTTPS listeners need their entry point, the TLS floor of S3.2 and the header rules of
the entry point `web`. The floor is the TLS option `default`, which every router without
an option of its own uses; the file provider is the only one that can set it here.
*/}}
{{- define "edge.validateTls" -}}
{{- if .Values.gateway.tls.enabled -}}
{{- $t := .Values.traefik -}}
{{- $port := $t.ports.websecure -}}
{{- if or (eq $port.enabled false) (ne (int $port.port) 8443) -}}
{{- fail "gateway.tls needs traefik.ports.websecure.enabled=true on port 8443" -}}
{{- end -}}
{{- $floor := dict "options" (dict "default" (dict "minVersion" "VersionTLS12" "alpnProtocols" (list "h2" "http/1.1"))) -}}
{{- if ne (toJson $t.providers.file.content.tls) (toJson $floor) -}}
{{- fail "gateway.tls needs traefik.providers.file.content.tls with minVersion VersionTLS12 and the ALPN protocols h2 and http/1.1" -}}
{{- end -}}
{{- $trusted := or ($port.forwardedHeaders).insecure ($port.forwardedHeaders).trustedIPs -}}
{{- if or $trusted (ne (toJson (pick $port.http "aliasHeadersStrategy" "middlewares")) (toJson (pick $t.ports.web.http "aliasHeadersStrategy" "middlewares"))) -}}
{{- fail "traefik.ports.websecure must treat request headers as traefik.ports.web does" -}}
{{- end -}}
{{- if not .Values.gateway.tls.secretName -}}
{{- fail "gateway.tls.secretName must be set" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
An access log may hold no path, query string, client address, cookie or credential, so
every field that it writes must be in this list.
*/}}
{{- define "edge.validateAccessLog" -}}
{{- $log := .Values.traefik.accessLog | default dict -}}
{{- if $log.enabled -}}
{{- $fields := $log.fields -}}
{{- if or (ne (toString $log.format) "json") (ne $fields.defaultMode "drop") (ne $fields.headers.defaultMode "drop") $log.filePath $log.dualOutput $log.otlp.enabled -}}
{{- fail "traefik.accessLog must write json to stdout only and drop every field and header by default" -}}
{{- end -}}
{{- $known := list "StartUTC" "RequestHost" "RequestMethod" "DownstreamStatus" "DownstreamContentSize" "OriginStatus" "Duration" "RouterName" -}}
{{- range keys $fields.names -}}
{{- if not (has . $known) -}}
{{- fail (printf "traefik.accessLog must not name the field %s" .) -}}
{{- end -}}
{{- end -}}
{{- range keys $fields.headers.names -}}
{{- if not (has . (list "Cf-Ray" "Cf-Ipcountry")) -}}
{{- fail (printf "traefik.accessLog must not name the header %s" .) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Whether the CRD provider of Traefik is on exactly while the guard is, and only for the
namespaces of the guard. Its one argument makes it work without the right to list nodes;
the Traefik chart has no value for it.
*/}}
{{- define "edge.shadowArguments" -}}
{{- ternary (list "--providers.kubernetescrd.disableClusterScopeResources=true") list .Values.shadow.enabled | toJson -}}
{{- end -}}

{{- define "edge.validateShadow" -}}
{{- $shadow := .Values.shadow -}}
{{- $crd := .Values.traefik.providers.kubernetesCRD -}}
{{- if ne (toString $crd.enabled) (toString $shadow.enabled) -}}
{{- fail "traefik.providers.kubernetesCRD.enabled and shadow.enabled must be equal" -}}
{{- end -}}
{{- if $shadow.enabled -}}
{{- if or (not $shadow.namespaces) (ne (toJson (sortAlpha $shadow.namespaces)) (toJson (sortAlpha ($crd.namespaces | default list)))) -}}
{{- fail "traefik.providers.kubernetesCRD.namespaces must be shadow.namespaces, and not empty" -}}
{{- end -}}
{{- if or $crd.allowCrossNamespace $crd.allowExternalNameServices (ne (toJson $crd.crossProviderNamespaces) (toJson (list ""))) -}}
{{- fail "traefik.providers.kubernetesCRD must allow no references to other namespaces or providers" -}}
{{- end -}}
{{- $routes := include "edge.routeNamespaces" . | fromJsonArray -}}
{{- range $shadow.namespaces -}}
{{- if not (has . $routes) -}}
{{- fail (printf "shadow.namespaces: %s has no listener in gateway.listeners" .) -}}
{{- end -}}
{{- end -}}
{{- $known := list "verify-shadow" "qa-agents-shadow" "qa-agents-synthetic" -}}
{{- range $name, $token := $shadow.tokens -}}
{{- if not (has $name $known) -}}
{{- fail (printf "shadow.tokens.%s is not a known holder and class" $name) -}}
{{- end -}}
{{- if and $token.previous (not $token.current) -}}
{{- fail (printf "shadow.tokens.%s has a previous value without a current one" $name) -}}
{{- end -}}
{{- end -}}
{{- if not (index $shadow.tokens "verify-shadow").current -}}
{{- fail "shadow.tokens.verify-shadow.current is required" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
What Traefik needs for the firewall (S36.7, docs/edge-waf.md). ForwardAuth refuses a request
when its server fails, so it asks Traefik itself on a loopback entry point. The router
there asks the firewall and turns every answer but 403 into 200. So a firewall that is
down or slow lets requests pass.
*/}}
{{- define "edge.wafArguments" -}}
{{- $arguments := list "--entryPoints.waf.address=127.0.0.1:8002/tcp" "--entryPoints.waf.forwardedHeaders.trustedIPs=127.0.0.1/32" "--entryPoints.waf.observability.accessLogs=false" "--entryPoints.waf.transport.lifeCycle.requestAcceptGraceTimeout=10s" -}}
{{- ternary $arguments list .Values.waf.enabled | toJson -}}
{{- end -}}

{{- define "edge.wafHosts" -}}
{{- $hosts := list -}}
{{- range $listener := .Values.gateway.listeners -}}
{{- $hosts = append $hosts $listener.hostname -}}
{{- end -}}
{{- $hosts | compact | uniq | sortAlpha | join "," -}}
{{- end -}}

{{- define "edge.wafContent" -}}
middlewares:
  # Traefik holds the body of each request in memory for the firewall, so the requests in
  # flight need a limit: for one address, and for all. For all works because drop-forwarded
  # deletes this header first, so every request has the same key. Traefik counts for each
  # router alone (docs/edge-waf.md).
  waf-share:
    inFlightReq:
      amount: 50
      sourceCriterion: {requestHeaderName: CF-Connecting-IP}
  waf-room:
    inFlightReq:
      amount: 100
      sourceCriterion: {requestHeaderName: Forwarded}
  waf:
    forwardAuth:
      address: http://127.0.0.1:8002/inspect
      trustForwardHeader: false
      forwardBody: true
      maxBodySize: 65536
      maxResponseBodySize: 1024
  # Everything but a clear 403 becomes the 200 of Traefik's own ping.
  waf-open:
    errors:
      status: ["201-402", "404-599"]
      statusRewrites: {"201-599": 200}
      service: ping@internal
routers:
  waf: {entryPoints: [waf], rule: Path(`/inspect`), middlewares: [waf-open], service: edge-waf}
services:
  edge-waf:
    loadBalancer:
      passHostHeader: false
      serversTransport: waf
      servers: [{url: "http://edge-waf.edge.svc.cluster.local:8080"}]
serversTransports:
  waf:
    forwardingTimeouts: {dialTimeout: 250ms, responseHeaderTimeout: 1s}
{{- end -}}

{{- define "edge.validateWaf" -}}
{{- $waf := .Values.waf -}}
{{- $t := .Values.traefik -}}
{{- $http := $t.providers.file.content.http -}}
{{- $got := dict "middlewares" (pick $http.middlewares "waf" "waf-room" "waf-share" "waf-open") -}}
{{- range $part := list "routers" "services" "serversTransports" -}}
{{- $_ := set $got $part (index $http $part | default dict) -}}
{{- end -}}
{{- $want := dict "middlewares" dict "routers" dict "services" dict "serversTransports" dict -}}
{{- if $waf.enabled -}}
{{- $want = include "edge.wafContent" . | fromYaml -}}
{{- end -}}
{{/* Through YAML, so that a number has the same type on both sides. */}}
{{- if ne (toYaml $got | fromYaml | toJson) (toJson $want) -}}
{{- fail (ternary "waf.enabled needs the file provider values of tests/values/waf.yaml, unchanged" "traefik.providers.file.content.http has parts of the firewall, and waf.enabled is false" $waf.enabled) -}}
{{- end -}}
{{- range $name := list "web" "websecure" -}}
{{- $port := index $t.ports $name -}}
{{- $chain := ($port.http).middlewares | default list -}}
{{- $asked := hasPrefix "drop-forwarded@file,waf-share@file,waf-room@file,waf@file" (join "," $chain) -}}
{{- if and (ne $port.enabled false) (or (ne $asked $waf.enabled) (ne (contains "waf" (join "," $chain)) $waf.enabled)) -}}
{{- fail (printf "traefik.ports.%s must start with the middlewares drop-forwarded@file, waf-share@file, waf-room@file and waf@file while waf.enabled is true, and have none of the firewall while it is false" $name) -}}
{{- end -}}
{{- end -}}
{{- if $waf.enabled -}}
{{- if not (has $waf.mode (list "detect" "block")) -}}
{{- fail "waf.mode must be detect or block" -}}
{{- end -}}
{{- if not (regexMatch "^[a-z0-9.-]+/[a-z0-9./_-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$" (toString $waf.image)) -}}
{{- fail "waf.image must be registry/name:tag@sha256:<digest> of components/edge-waf" -}}
{{- end -}}
{{- $limit := (($t.resources).limits).memory | default "" | toString -}}
{{- if or (not (regexMatch "^[0-9]+Mi$" $limit)) (lt (trimSuffix "Mi" $limit | int) 512) -}}
{{- fail "traefik.resources.limits.memory must be at least 512Mi, written in Mi, while waf.enabled is true: Traefik holds the bodies" -}}
{{- end -}}
{{- if lt (int $waf.replicas) 1 -}}
{{- fail "waf.replicas must be at least 1: without a pod every request passes uninspected" -}}
{{- end -}}
{{- $memory := ((($waf.resources).limits).memory) | default "" | toString -}}
{{- if or (not (regexMatch "^[0-9]+Mi$" $memory)) (lt (trimSuffix "Mi" $memory | int) 96) -}}
{{- fail "waf.resources.limits.memory must be at least 96Mi, written in Mi" -}}
{{- end -}}
{{- end -}}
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
{{- $services := omit ($t.service.additionalServices | default dict) "default" "load" -}}
{{- $arguments := concat (include "edge.shadowArguments" . | fromJsonArray) (include "edge.wafArguments" . | fromJsonArray) | default list | toJson -}}
{{- if ne (toJson ($t.additionalArguments | default list)) $arguments -}}
{{- fail (printf "traefik.additionalArguments must be %s" $arguments) -}}
{{- end -}}
{{- if or $t.hostNetwork $services $t.extraObjects -}}
{{- fail "traefik.hostNetwork, extraObjects and service.additionalServices other than load are not allowed" -}}
{{- end -}}
{{- if $t.api -}}
{{- fail "traefik.api must be null: the dashboard and the API stay off" -}}
{{- end -}}
{{- range $name, $port := $t.ports -}}
{{- if and (ne $port.enabled false) (not (has $name (list "traefik" "web" "websecure" "load" "metrics"))) -}}
{{- fail (printf "traefik.ports.%s is not a known entry point of the edge" $name) -}}
{{- end -}}
{{- end -}}
{{- range $name := list "traefik" "metrics" -}}
{{- $port := index $t.ports $name -}}
{{- if or $port.hostPort ($port.expose).default -}}
{{- fail (printf "traefik.ports.%s must not be exposed" $name) -}}
{{- end -}}
{{- end -}}
{{- include "edge.validateLoad" . -}}
{{- include "edge.validateClientAddress" . -}}
{{- include "edge.validateTls" . -}}
{{- include "edge.validateAccessLog" . -}}
{{- include "edge.validateShadow" . -}}
{{- include "edge.validateWaf" . -}}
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
{{- if and (ne $websecure.enabled false) (not .Values.gateway.tls.enabled) -}}
{{- fail "edge.mode=tunnel needs traefik.ports.websecure.enabled=false without gateway.tls" -}}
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
