{{/*
Shadow canary (S37.4, S37.5, S37.7, S37.16). Before the first visitor reaches a new
version, one canary pod runs at weight 0 and only requests with a valid shadow token
reach it. Two HTTPRoutes of the chart do this, and Argo Rollouts manages neither:

- `<name>-shadow` matches the header X-Vilna-Shadow and names only the canary Service.
- `<name>-qa` matches the header X-Vilna-Synthetic and names only the stable Service.

Each asks the guard of the edge first, by a Middleware that platform/tenancy owns. A
missing Middleware or guard therefore refuses these requests and no other
(docs/shadow-canary.md). Outside a canary the canary Service selects the stable pods, so
a test must check which version answered.
*/}}

{{/* VS43 to VS47. */}}
{{- define "vilna-service.validateshadow" -}}
{{- $v := .v -}}
{{- if $v.canary.shadow.enabled -}}
{{- if not $v.canary.trafficRouting.enabled -}}
{{- fail "vilna-service: canary.shadow.enabled needs canary.trafficRouting.enabled; without it a canary pod gets requests of visitors at once" -}}
{{- end -}}
{{- if $v.platformObjects.enabled -}}
{{- fail "vilna-service: canary.shadow.enabled cannot be combined with platformObjects.enabled; the guard of the routes is part of platform/tenancy" -}}
{{- end -}}
{{- $host := include "vilna-service.shadowhost" . -}}
{{- if or (hasPrefix "*" $host) (not (has $host $v.httpRoute.hostnames)) -}}
{{- fail (printf "vilna-service: canary.shadow.host %q must be one of httpRoute.hostnames and not a wildcard" $host) -}}
{{- end -}}
{{- if $v.canary.analysis -}}
{{- fail "vilna-service: canary.shadow.enabled cannot be combined with canary.analysis; it would measure the canary before it has visitors, so put the templates into canary.steps" -}}
{{- end -}}
{{- $internal := list "x-vilna-shadow" "x-vilna-shadow-verified" "x-vilna-synthetic" "x-vilna-variant" -}}
{{- range $rule := $v.httpRoute.rules -}}
{{- $request := include "vilna-service.withoutheaders" (dict "m" $rule.requestHeaders "names" $internal) | fromYaml -}}
{{- $response := include "vilna-service.nostore" (dict "m" $rule.responseHeaders) | fromYaml -}}
{{- if or (gt (len $request.remove) 16) (gt (len $response.set) 16) -}}
{{- fail "vilna-service: with canary.shadow.enabled a rule of httpRoute may have at most 12 requestHeaders.remove and 15 responseHeaders.set entries; the chart adds its own, and the Gateway API allows 16" -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "vilna-service.shadowhost" -}}
{{- .v.canary.shadow.host | default (first .v.httpRoute.hostnames) -}}
{{- end -}}

{{- define "vilna-service.smokename" -}}
{{- printf "%s-smoke" .v.name -}}
{{- end -}}

{{/*
A request modifier without the internal headers of the platform, as YAML. Receives a
dict with "m" (the modifier) and "names". Only a guarded route may pass one on.
*/}}
{{- define "vilna-service.withoutheaders" -}}
{{- $m := deepCopy (.m | default dict) -}}
{{- $names := .names -}}
{{- $remove := list -}}
{{- range $m.remove -}}
{{- if not (has (lower .) $names) -}}
{{- $remove = append $remove . -}}
{{- end -}}
{{- end -}}
{{- toYaml (set $m "remove" (concat $remove $names)) -}}
{{- end -}}

{{/* A response modifier that forbids every cache to keep the answer, as YAML. */}}
{{- define "vilna-service.nostore" -}}
{{- $m := .m | default dict -}}
{{- $out := dict -}}
{{- range $op := list "set" "add" -}}
{{- $items := list -}}
{{- range get $m $op | default list -}}
{{- if ne (lower .name) "cache-control" -}}
{{- $items = append $items . -}}
{{- end -}}
{{- end -}}
{{- $_ := set $out $op $items -}}
{{- end -}}
{{- $remove := list -}}
{{- range $m.remove -}}
{{- if ne (lower .) "cache-control" -}}
{{- $remove = append $remove . -}}
{{- end -}}
{{- end -}}
{{- $_ := set $out "remove" $remove -}}
{{- $_ := set $out "set" (append $out.set (dict "name" "Cache-Control" "value" "no-store")) -}}
{{- toYaml $out -}}
{{- end -}}

{{/* Both guarded routes, made from the route of the visitors. */}}
{{- define "vilna-service.shadowroutes" -}}
{{- if .v.canary.shadow.enabled -}}
{{- $v := .v -}}
{{- $shadow := dict "type" "RegularExpression" "name" "X-Vilna-Shadow" "value" ".+" -}}
{{- $synthetic := dict "type" "RegularExpression" "name" "X-Vilna-Synthetic" "value" ".+" -}}
{{- $kinds := list
  (dict "name" "shadow" "guard" "shadow-guard" "service" (include "vilna-service.canaryname" .)
    "headers" (list (list $shadow) (list $shadow $synthetic))
    "drop" (list "x-vilna-shadow" "x-vilna-shadow-verified" "x-vilna-synthetic"))
  (dict "name" "qa" "guard" "synthetic-guard" "service" (include "vilna-service.name" .)
    "headers" (list (list $synthetic))
    "drop" (list "x-vilna-shadow" "x-vilna-shadow-verified" "x-vilna-synthetic" "x-vilna-variant"))
-}}
{{- $docs := list -}}
{{- range $kind := $kinds -}}
{{- $route := include "vilna-service.httproute" $ | fromYaml -}}
{{- $_ := set $route.metadata "name" (printf "%s-%s" $v.name $kind.name) -}}
{{- $guard := dict "type" "ExtensionRef" "extensionRef" (dict "group" "traefik.io" "kind" "Middleware" "name" $kind.guard) -}}
{{- range $i, $rule := $route.spec.rules -}}
{{- $values := index $v.httpRoute.rules $i -}}
{{- /* Every path of the service again, each with the header. The route of a request is
chosen by the path first, so a route for "/" alone would lose to a longer path. */ -}}
{{- $matches := list -}}
{{- range $match := $rule.matches -}}
{{- range $headers := $kind.headers -}}
{{- $matches = append $matches (dict "path" $match.path "headers" $headers) -}}
{{- end -}}
{{- end -}}
{{- $request := include "vilna-service.withoutheaders" (dict "m" $values.requestHeaders "names" $kind.drop) | fromYaml -}}
{{- $response := include "vilna-service.nostore" (dict "m" $values.responseHeaders) | fromYaml -}}
{{- /* The headers of the answer come first, so a refusal of the guard has no-store too. */ -}}
{{- $filters := include "vilna-service.headerFilter" (dict "type" "ResponseHeaderModifier" "key" "responseHeaderModifier" "m" $response) | fromYamlArray -}}
{{- $filters = append $filters $guard -}}
{{- $filters = concat $filters (include "vilna-service.headerFilter" (dict "type" "RequestHeaderModifier" "key" "requestHeaderModifier" "m" $request) | fromYamlArray) -}}
{{- $backend := omit (first $rule.backendRefs) "weight" -}}
{{- $_ := set $backend "name" $kind.service -}}
{{- $_ := set $rule "matches" $matches -}}
{{- $_ := set $rule "filters" $filters -}}
{{- $_ := set $rule "backendRefs" (list $backend) -}}
{{- end -}}
{{- $docs = append $docs (toYaml $route) -}}
{{- end -}}
{{- join "\n---\n" $docs -}}
{{- end -}}
{{- end -}}

{{/*
canary.steps with the verification in front, as a JSON list. The canary then grows for the
first weight before it gets that weight, so the verified pod stays. `matchTrafficWeight` at
weight 0 would remove it. After the first weight the pods follow the weight as usual.
*/}}
{{- define "vilna-service.shadowsteps" -}}
{{- $match := dict "setCanaryScale" (dict "matchTrafficWeight" true) -}}
{{- $rest := list -}}
{{- $first := 0 -}}
{{- range $step := .v.canary.steps -}}
{{- $rest = append $rest $step -}}
{{- if and (not $first) (int $step.setWeight) -}}
{{- $first = int $step.setWeight -}}
{{- $rest = append $rest $match -}}
{{- end -}}
{{- end -}}
{{- $one := dict "setCanaryScale" (dict "replicas" 1) -}}
{{- $verify := dict "analysis" (dict "templates" (list (dict "templateName" "shadow-verify"))) -}}
{{- $grow := ternary (dict "setCanaryScale" (dict "weight" $first)) $match (gt $first 0) -}}
{{- concat (list $one $verify $grow) $rest | toJson -}}
{{- end -}}

{{- define "vilna-service.smokescript" -}}
{{- if .v.canary.shadow.enabled -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "vilna-service.smokename" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
data:
  smoke.js: |
    import { check, sleep } from 'k6';
    import http from 'k6/http';

    const paths = JSON.parse(__ENV.SMOKE_PATHS);
    const headers = JSON.parse(__ENV.SMOKE_HEADERS);
    export const options = {
      iterations: 5,
      vus: 1,
      maxRedirects: 0,
      setupTimeout: '90s',
      thresholds: { checks: ['rate==1'] },
      userAgent: 'VilnaCRM-Shadow-Smoke/1.0',
    };

    // The rules of the cluster network need some seconds to learn a new pod. Only a refused
    // connection is tried again; every answer, also a wrong one, ends the wait.
    export function setup() {
      for (let i = 0; i < 60; i += 1) {
        const answer = http.get(`${__ENV.SMOKE_TARGET}${paths[0]}`, {
          headers: { Host: __ENV.SMOKE_HOST },
          timeout: '1s',
        });
        if (answer.status !== 0) return;
        sleep(1);
      }
    }

    export default function smoke() {
      for (const path of paths) {
        const answer = http.get(`${__ENV.SMOKE_TARGET}${path}`, {
          headers: { Host: __ENV.SMOKE_HOST },
          timeout: '10s',
        });
        const checks = {
          [`${path}: status 200`]: (r) => r.status === 200,
          [`${path}: content`]: (r) => String(r.body).includes(__ENV.SMOKE_CONTENT),
        };
        for (const [name, value] of Object.entries(headers)) {
          checks[`${path}: header ${name}`] = (r) =>
            Object.entries(r.headers).some(
              ([key, found]) => key.toLowerCase() === name.toLowerCase() && found === value,
            );
        }
        check(answer, checks);
      }
    }
{{- end -}}
{{- end -}}

{{/*
Both metrics must pass. The plugin answers Inconclusive for every problem of GitHub, and
the Rollout then pauses. consecutiveErrorLimit is for a plugin or a Job that cannot start.
*/}}
{{- define "vilna-service.shadowtemplate" -}}
{{- if .v.canary.shadow.enabled -}}
{{- $v := .v -}}
{{- $shadow := $v.canary.shadow -}}
{{- $headers := $shadow.smoke.headers | default dict -}}
{{- with $shadow.smoke.digestHeader -}}
{{- $headers = merge (dict . $v.image.digest) $headers -}}
{{- end -}}
{{- $rule := first $v.httpRoute.rules -}}
{{- $number := 0 -}}
{{- range $p := $v.ports -}}
{{- if eq $p.name $rule.port -}}
{{- $number = int $p.port -}}
{{- end -}}
{{- end -}}
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: shadow-verify
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  metrics:
    - name: github-verify
      count: 1
      failureLimit: 0
      inconclusiveLimit: 0
      consecutiveErrorLimit: 4
      provider:
        plugin:
          vilnacrm/github-verify:
            repository: {{ $shadow.verify.repository | quote }}
            targetHost: {{ include "vilna-service.shadowhost" . | quote }}
            shadowTokenSecret: {{ $shadow.verify.tokenSecret | quote }}
            imageDigest: {{ $v.image.digest | quote }}
            rollout: {{ $v.name | quote }}
            profile: {{ ternary "test" "prod" (hasSuffix "-test" .root.Release.Namespace) }}
            deadline: {{ printf "%dm" (int $shadow.verify.deadlineMinutes) }}
    - name: smoke
      count: 1
      failureLimit: 0
      inconclusiveLimit: 0
      consecutiveErrorLimit: 4
      provider:
        job:
          spec:
            backoffLimit: 0
            activeDeadlineSeconds: 300
            ttlSecondsAfterFinished: 3600
            template:
              metadata:
                labels:
                  app.kubernetes.io/name: {{ include "vilna-service.smokename" . | quote }}
                  app.kubernetes.io/part-of: vilnacrm
              spec:
                restartPolicy: Never
                priorityClassName: vilna-test
                automountServiceAccountToken: false
                enableServiceLinks: false
                securityContext:
                  runAsNonRoot: true
                  runAsUser: 12345
                  seccompProfile:
                    type: RuntimeDefault
                containers:
                  - name: k6
                    image: {{ printf "%s@%s" $v.syntheticLoad.image.repository $v.syntheticLoad.image.digest | quote }}
                    imagePullPolicy: IfNotPresent
                    args: [run, --quiet, --no-usage-report, --address, "", /smoke/smoke.js]
                    env:
                      - name: K6_AUTO_EXTENSION_RESOLUTION
                        value: "false"
                      - name: SMOKE_TARGET
                        value: {{ printf "http://%s.%s.svc.cluster.local:%d" (include "vilna-service.canaryname" .) .root.Release.Namespace $number | quote }}
                      - name: SMOKE_HOST
                        value: {{ include "vilna-service.shadowhost" . | quote }}
                      - name: SMOKE_PATHS
                        value: {{ toJson $shadow.smoke.paths | quote }}
                      - name: SMOKE_CONTENT
                        value: {{ $shadow.smoke.content | replace "$" "$$" | quote }}
                      - name: SMOKE_HEADERS
                        value: {{ toJson $headers | replace "$" "$$" | quote }}
                    resources:
                      {{- toYaml $v.syntheticLoad.resources | nindent 22 }}
                    securityContext:
                      {{- include "vilna-service.containerSecurityContext" . | nindent 22 }}
                    volumeMounts:
                      - name: smoke
                        mountPath: /smoke
                        readOnly: true
                      - name: tmp
                        mountPath: /tmp
                volumes:
                  - name: smoke
                    configMap:
                      name: {{ include "vilna-service.smokename" . | quote }}
                  - name: tmp
                    emptyDir:
                      sizeLimit: 16Mi
{{- end -}}
{{- end -}}
