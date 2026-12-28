{{/*
What the pods of the migration, the workers and the route registration share (S7.5, S7.7).
Each runs one container without a port. Their label app.kubernetes.io/name differs from the
name of the service, so that no Service, PodDisruptionBudget or HPA of it selects them.
*/}}

{{/* Labels of one object. Receives the context with "name" and "part". */}}
{{- define "vilna-service.extralabels" -}}
{{- $v := mergeOverwrite (deepCopy .v) (dict "name" .name) -}}
{{- $labels := include "vilna-service.labels" (dict "root" .root "v" $v) | fromYaml -}}
{{- toYaml (set $labels "app.kubernetes.io/component" .part) -}}
{{- end -}}

{{/* Labels of its pods. Also receives "egress", in the shape of the value `egress`. */}}
{{- define "vilna-service.extrapodlabels" -}}
{{- $v := omit .v "egress" | deepCopy -}}
{{- $_ := set $v "name" .name -}}
{{- $_ := set $v "egress" (.egress | default dict) -}}
{{- $labels := include "vilna-service.podLabels" (dict "root" .root "v" $v) | fromYaml -}}
{{- toYaml (set $labels "app.kubernetes.io/component" .part) -}}
{{- end -}}

{{/*
The variables of `config` as plain values, and whole Secrets by name. A hook runs before
the ConfigMap of the same release exists, so it cannot read them from there. Kubernetes
expands $(NAME) in a plain value and not in a ConfigMap, so each $ is doubled.
*/}}
{{- define "vilna-service.extraenv" -}}
{{- with .v.config -}}
env:
  {{- range $key, $value := . }}
  - name: {{ $key | quote }}
    value: {{ $value | toString | replace "$" "$$" | quote }}
  {{- end }}
{{- end }}
{{- with .secrets }}
envFrom:
  {{- range . }}
  - secretRef:
      name: {{ . | quote }}
  {{- end }}
{{- end }}
{{- end -}}

{{/* The pod settings that the admission baseline asks for. */}}
{{- define "vilna-service.extrapodspec" -}}
{{- with .v.priorityClassName -}}
priorityClassName: {{ . | quote }}
{{ end -}}
automountServiceAccountToken: false
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{/* VS50 to VS66. */}}
{{- define "vilna-service.validateextra" -}}
{{- $v := .v -}}
{{- $seen := dict -}}
{{- if and $v.platformObjects.enabled (or $v.workers $v.migration.enabled $v.routeRegister.enabled $v.gatewayCheck.enabled) -}}
{{- fail "vilna-service: workers, migration, routeRegister and gatewayCheck cannot be combined with platformObjects.enabled; the network policies of the chart do not cover their pods" -}}
{{- end -}}
{{- range $i, $worker := $v.workers -}}
{{- $full := printf "%s-%s" $v.name $worker.name -}}
{{- if gt (len $full) 63 -}}
{{- fail (printf "vilna-service: workers[%d].name gives the name %q, which is longer than 63 characters" $i $full) -}}
{{- end -}}
{{- if hasKey $seen $worker.name -}}
{{- fail (printf "vilna-service: workers[%d].name %q is used more than once" $i $worker.name) -}}
{{- end -}}
{{- $_ := set $seen $worker.name true -}}
{{- if lt (int (default $worker.replicas $worker.maxReplicas)) (int $worker.replicas) -}}
{{- fail (printf "vilna-service: workers[%d].maxReplicas (%d) must be at least replicas (%d)" $i (int $worker.maxReplicas) (int $worker.replicas)) -}}
{{- end -}}
{{- end -}}
{{- $migration := $v.migration -}}
{{- if $migration.enabled -}}
{{- if gt (len $v.name) 44 -}}
{{- fail (printf "vilna-service: name %q is too long for the migration Job <name>-migrate-<10 characters>; use at most 44 characters" $v.name) -}}
{{- end -}}
{{- if and (eq $migration.phase "expand") $migration.removes -}}
{{- fail (printf "vilna-service: migration.phase expand must not remove anything, and migration.removes names %s; remove it in a later release with the phase contract" (join ", " $migration.removes)) -}}
{{- end -}}
{{- if and (eq $migration.phase "contract") (not $migration.removes) -}}
{{- fail "vilna-service: migration.phase contract must name in migration.removes what it takes away" -}}
{{- end -}}
{{- range $item := $migration.removes -}}
{{- if has $item $migration.codeNeeds -}}
{{- fail (printf "vilna-service: migration.removes takes %q away, which migration.codeNeeds still names; expand first, and contract only when no running release needs it" $item) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if $v.routeRegister.enabled -}}
{{- if gt (len $v.name) 48 -}}
{{- fail (printf "vilna-service: name %q is too long for the route registration; use at most 48 characters" $v.name) -}}
{{- end -}}
{{- if not $v.routeRegister.routes -}}
{{- fail "vilna-service: routeRegister.enabled needs routeRegister.routes, the content of deploy/routes/<service>.json" -}}
{{- end -}}
{{- if not $v.routeRegister.image.digest -}}
{{- fail "vilna-service: routeRegister.enabled needs routeRegister.image with repository and digest" -}}
{{- end -}}
{{- if not (dig "create" true ($v.serviceAccount | default dict)) -}}
{{- fail "vilna-service: routeRegister.enabled needs serviceAccount.create true; the gateway trusts the ServiceAccount of the service, never the namespace default" -}}
{{- end -}}
{{- $test := hasSuffix "-test" .root.Release.Namespace -}}
{{- $other := ternary "api-gateway" "api-gateway-test" $test -}}
{{- $host := trimPrefix "http://" $v.routeRegister.gatewayUrl | splitList ":" | first | splitList "." -}}
{{- if and (gt (len $host) 1) (eq (index $host 1 | default "") $other) -}}
{{- fail (printf "vilna-service: routeRegister.gatewayUrl %q is the gateway of the other environment; namespace %q needs the one in %s" $v.routeRegister.gatewayUrl .root.Release.Namespace (ternary "api-gateway-test" "api-gateway" $test)) -}}
{{- end -}}
{{- end -}}
{{- if $v.gatewayCheck.enabled -}}
{{- if gt (len $v.name) 38 -}}
{{- fail (printf "vilna-service: name %q is too long for the Job <name>-gateway-check-<10 characters>; use at most 38 characters" $v.name) -}}
{{- end -}}
{{- if not (and $v.gatewayCheck.host $v.gatewayCheck.origin) -}}
{{- fail "vilna-service: gatewayCheck.enabled needs gatewayCheck.host and gatewayCheck.origin, the names of the API and of the app in test" -}}
{{- end -}}
{{- if not (hasSuffix "-test" .root.Release.Namespace) -}}
{{- fail (printf "vilna-service: gatewayCheck.enabled is for test only; it creates accounts and reads the mail catcher, and namespace %q is not a -test namespace" .root.Release.Namespace) -}}
{{- end -}}
{{- if not (index .root.Subcharts "vilna-service") -}}
{{- fail "vilna-service: gatewayCheck.enabled needs the library as the subchart \"vilna-service\", which holds the script" -}}
{{- end -}}
{{- end -}}
{{- end -}}
