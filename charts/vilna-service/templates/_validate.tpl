{{/*
Cross-field rules that JSON Schema cannot express (VS01 to VS62). The first
failure stops the render. Every message names the key path and the values.
*/}}
{{- define "vilna-service.validate" -}}
{{- $v := .v -}}
{{- $names := dict -}}
{{- range $i, $p := $v.ports -}}
{{- if hasKey $names $p.name -}}
{{- fail (printf "vilna-service: ports[%d].name %q is used more than once" $i $p.name) -}}
{{- end -}}
{{- $_ := set $names $p.name true -}}
{{- end -}}
{{- $servicePorts := dict -}}
{{- range $i, $p := $v.ports -}}
{{- $key := printf "%d/%s" (int $p.port) (default "TCP" $p.protocol) -}}
{{- if hasKey $servicePorts $key -}}
{{- fail (printf "vilna-service: ports[%d].port %s is used more than once" $i $key) -}}
{{- end -}}
{{- $_ := set $servicePorts $key true -}}
{{- end -}}
{{- $containerPorts := dict -}}
{{- range $i, $p := $v.ports -}}
{{- $cp := int (default $p.port $p.containerPort) -}}
{{- $key := printf "%d/%s" $cp (default "TCP" $p.protocol) -}}
{{- if hasKey $containerPorts $key -}}
{{- fail (printf "vilna-service: ports[%d] container port %s is used more than once" $i $key) -}}
{{- end -}}
{{- $_ := set $containerPorts $key true -}}
{{- end -}}
{{- range $i, $p := $v.ports -}}
{{- $cp := int (default $p.port $p.containerPort) -}}
{{- if lt $cp 1024 -}}
{{- fail (printf "vilna-service: ports[%d] container port %d must be at least 1024; set containerPort" $i $cp) -}}
{{- end -}}
{{- end -}}
{{- if $v.metrics.enabled -}}
{{- if hasKey $names $v.metrics.name -}}
{{- fail (printf "vilna-service: metrics.name %q must differ from every ports[].name" $v.metrics.name) -}}
{{- end -}}
{{- $mp := int $v.metrics.port -}}
{{- if or (hasKey $servicePorts (printf "%d/TCP" $mp)) (hasKey $containerPorts (printf "%d/TCP" $mp)) -}}
{{- fail (printf "vilna-service: metrics.port %d must differ from every ports[].port and container port" $mp) -}}
{{- end -}}
{{- end -}}
{{- $tcp := dict -}}
{{- range $p := $v.ports -}}
{{- if eq (default "TCP" $p.protocol) "TCP" -}}
{{- $_ := set $tcp $p.name true -}}
{{- end -}}
{{- end -}}
{{- range $kind := list "startup" "readiness" "liveness" -}}
{{- $probe := get $v.probes $kind -}}
{{- if not (hasKey $tcp $probe.port) -}}
{{- fail (printf "vilna-service: probes.%s.port %q must name a TCP entry of ports" $kind $probe.port) -}}
{{- end -}}
{{- end -}}
{{- if and (int $v.canary.fastRollbackMinutes) (not $v.canary.trafficRouting.enabled) -}}
{{- fail "vilna-service: canary.fastRollbackMinutes needs canary.trafficRouting.enabled; with one Service the old pods would still get requests" -}}
{{- end -}}
{{- $budget := add (int $v.lifecycle.preStop.seconds) (int $v.drainSeconds) -}}
{{- if le (int $v.terminationGracePeriodSeconds) $budget -}}
{{- fail (printf "vilna-service: terminationGracePeriodSeconds (%d) must be greater than lifecycle.preStop.seconds + drainSeconds (%d)" (int $v.terminationGracePeriodSeconds) $budget) -}}
{{- end -}}
{{- if and $v.autoscaling.enabled (lt (int $v.autoscaling.maxReplicas) (int $v.replicas)) -}}
{{- fail (printf "vilna-service: autoscaling.maxReplicas (%d) must be at least replicas (%d)" (int $v.autoscaling.maxReplicas) (int $v.replicas)) -}}
{{- end -}}
{{- if $v.httpRoute.enabled -}}
{{- $parents := dict -}}
{{- range $i, $ref := $v.httpRoute.parentRefs -}}
{{- $key := printf "%s/%s/%s" (default $.root.Release.Namespace $ref.namespace) $ref.name (default "" $ref.sectionName) -}}
{{- if hasKey $parents $key -}}
{{- fail (printf "vilna-service: httpRoute.parentRefs[%d] repeats the Gateway %q; each parentRef must be unique" $i $key) -}}
{{- end -}}
{{- $_ := set $parents $key true -}}
{{- end -}}
{{- range $i, $ref := $v.httpRoute.parentRefs -}}
{{- range $j, $other := $v.httpRoute.parentRefs -}}
{{- if and (ne $i $j) (eq (default $.root.Release.Namespace $ref.namespace) (default $.root.Release.Namespace $other.namespace)) (eq $ref.name $other.name) (not $ref.sectionName) -}}
{{- fail (printf "vilna-service: httpRoute.parentRefs[%d] needs a sectionName because the Gateway %q is referenced more than once" $i $ref.name) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $i, $rule := $v.httpRoute.rules -}}
{{- if not (hasKey $tcp $rule.port) -}}
{{- fail (printf "vilna-service: httpRoute.rules[%d].port %q must name a TCP entry of ports" $i $rule.port) -}}
{{- end -}}
{{- range $field := list "requestHeaders" "responseHeaders" -}}
{{- $m := get $rule $field | default dict -}}
{{- range $op := list "set" "add" "remove" -}}
{{- $seen := dict -}}
{{- range $j, $entry := get $m $op | default list -}}
{{- $header := $entry -}}
{{- if kindIs "map" $entry -}}
{{- $header = $entry.name -}}
{{- end -}}
{{- if hasKey $seen (lower $header) -}}
{{- fail (printf "vilna-service: httpRoute.rules[%d].%s.%s[%d] header %q is used more than once; header names are case-insensitive" $i $field $op $j $header) -}}
{{- end -}}
{{- $_ := set $seen (lower $header) true -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if and $v.egress.external $v.platformObjects.enabled (not $v.platformObjects.nodeCidrs) -}}
{{- fail "vilna-service: platformObjects.nodeCidrs must list the node CIDRs when egress.external and platformObjects.enabled are both true; the external rule must exclude the node addresses" -}}
{{- end -}}
{{- if and $v.peerDiscovery.enabled (not (dig "create" true ($v.serviceAccount | default dict))) -}}
{{- fail "vilna-service: peerDiscovery.enabled needs serviceAccount.create true; the read-only Role binds the service's own ServiceAccount, never the namespace default" -}}
{{- end -}}
{{- if and $v.peerDiscovery.enabled $v.platformObjects.enabled -}}
{{- fail "vilna-service: peerDiscovery.enabled cannot be combined with platformObjects.enabled; the chart policies allow no egress to the API server or to peers, so the pod could not use its Role" -}}
{{- end -}}
{{- if and $v.platformObjects.enabled (hasSuffix "-test" .root.Release.Namespace) (ne $v.platformObjects.env "test") -}}
{{- fail (printf "vilna-service: platformObjects.env %q must be \"test\" in the namespace %q; a \"-test\" namespace must not open the production data namespaces" $v.platformObjects.env .root.Release.Namespace) -}}
{{- end -}}
{{- $filePaths := dict -}}
{{- range $i, $file := $v.configFiles -}}
{{- if not (hasKey $v.config $file.key) -}}
{{- fail (printf "vilna-service: configFiles[%d].key %q is not a key of config" $i $file.key) -}}
{{- end -}}
{{- if hasKey $filePaths $file.mountPath -}}
{{- fail (printf "vilna-service: configFiles[%d].mountPath %q is used more than once" $i $file.mountPath) -}}
{{- end -}}
{{- $_ := set $filePaths $file.mountPath true -}}
{{- end -}}
{{- range $i, $file := $v.configFiles -}}
{{- range $j, $other := $v.configFiles -}}
{{- if hasPrefix (printf "%s/" $other.mountPath) $file.mountPath -}}
{{- fail (printf "vilna-service: configFiles[%d].mountPath %q lies inside configFiles[%d].mountPath %q" $i $file.mountPath $j $other.mountPath) -}}
{{- end -}}
{{- end -}}
{{- if $v.runtimeConfig.enabled -}}
{{- $rcPath := $v.runtimeConfig.mountPath -}}
{{- if or (eq $file.mountPath $rcPath) (hasPrefix (printf "%s/" $rcPath) $file.mountPath) (hasPrefix (printf "%s/" $file.mountPath) $rcPath) -}}
{{- fail (printf "vilna-service: configFiles[%d].mountPath %q overlaps runtimeConfig.mountPath %q" $i $file.mountPath $rcPath) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- include "vilna-service.validateanalysis" . -}}
{{- include "vilna-service.validateload" . -}}
{{- include "vilna-service.validatesmoke" . -}}
{{- include "vilna-service.validateshadow" . -}}
{{- include "vilna-service.validateextra" . -}}
{{- include "vilna-service.validatekafka" . -}}
{{- if and $v.metrics.serviceMonitor.enabled (not $v.metrics.enabled) -}}
{{- fail "vilna-service: metrics.serviceMonitor.enabled needs metrics.enabled; there is no metrics port to scrape" -}}
{{- end -}}
{{- if and $v.runtimeConfig.enabled (eq $v.name "runtime-config") -}}
{{- fail "vilna-service: name \"runtime-config\" is the init container name; choose another name or disable runtimeConfig" -}}
{{- end -}}
{{- end -}}
