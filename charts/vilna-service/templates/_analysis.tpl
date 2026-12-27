{{/*
Canary analysis (S7.4, FR-48). The three AnalysisTemplates read the recording rules
of platform/addons/observability. A query returns nothing when stable or canary has
less than analysis.minRequestRate requests per second, or when a series is missing.
Neither condition is then true, which Argo Rollouts calls Inconclusive: the Rollout
pauses and is never promoted. An unreachable store is an Error, which aborts.

The canary has a limit relative to stable and an absolute one, and both must hold. When
stable is above the absolute limit, `stable-errors` or `stable-latency` is inconclusive:
the release that repairs it pauses for a person, and one that does not repair it fails.
*/}}

{{/* Names of the chart's own AnalysisTemplates, as a JSON list. */}}
{{- define "vilna-service.analysisnames" -}}
["error-rate","latency-p95","restarts"]
{{- end -}}

{{/*
One analysis reference of the Rollout. Receives a dict with "v" and "ref". The hash
of the canary's ReplicaSet is added for the template `restarts`.
*/}}
{{- define "vilna-service.analysisref" -}}
{{- $ref := deepCopy .ref -}}
{{- if .v.analysis.enabled -}}
{{- $hash := dict "name" "canary-hash" "valueFrom" (dict "podTemplateHashValue" "Latest") -}}
{{- $_ := set $ref "args" (append ($ref.args | default list) $hash) -}}
{{- end -}}
{{- toYaml $ref -}}
{{- end -}}

{{/*
Label selector of the recording rules. Receives the context with "revision" and
"source".
*/}}
{{- define "vilna-service.ruleselector" -}}
{namespace="observability",service="{{ .v.name }}",revision="{{ .revision }}",source="{{ .source }}"}
{{- end -}}

{{/*
VS22 to VS26 and VS35. VS26 matters most: Argo Rollouts calls a background analysis
that was stopped before its first measurement Successful, so only an analysis step
proves that somebody measured the canary.
*/}}
{{- define "vilna-service.validateanalysis" -}}
{{- $v := .v -}}
{{- $own := include "vilna-service.analysisnames" . | fromJsonArray -}}
{{- $traffic := $v.canary.trafficRouting.enabled -}}
{{- if and $traffic (not $v.httpRoute.enabled) -}}
{{- fail "vilna-service: canary.trafficRouting.enabled needs httpRoute.enabled; the weights are set on the HTTPRoute" -}}
{{- end -}}
{{- if and $traffic (gt (len $v.name) 56) -}}
{{- fail (printf "vilna-service: name %q is too long for the canary Service %q; use at most 56 characters" $v.name (include "vilna-service.canaryname" .)) -}}
{{- end -}}
{{- if and $v.analysis.enabled (not $traffic) -}}
{{- fail "vilna-service: analysis.enabled needs canary.trafficRouting.enabled; with one Service the metrics of stable and canary cannot be told apart" -}}
{{- end -}}
{{- $refs := list -}}
{{- with $v.canary.analysis -}}
{{- $refs = append $refs (dict "path" "canary.analysis" "ref" .) -}}
{{- end -}}
{{- $judged := false -}}
{{- range $i, $step := $v.canary.steps -}}
{{- if hasKey $step "setWeight" -}}
{{- $judged = false -}}
{{- end -}}
{{- with $step.analysis -}}
{{- $refs = append $refs (dict "path" (printf "canary.steps[%d].analysis" $i) "ref" .) -}}
{{- $names := list -}}
{{- range .templates -}}
{{- $names = append $names .templateName -}}
{{- end -}}
{{- $missing := without $own "" -}}
{{- range $names -}}
{{- $missing = without $missing . -}}
{{- end -}}
{{- if not $missing -}}
{{- $judged = true -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $entry := $refs -}}
{{- range $arg := $entry.ref.args -}}
{{- if and $v.analysis.enabled (eq $arg.name "canary-hash") -}}
{{- fail (printf "vilna-service: %s must not set the argument \"canary-hash\"; the chart sets it" $entry.path) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $analysis := $v.analysis -}}
{{- if $analysis.enabled -}}
{{- if lt (float64 $analysis.errorRatioCap) (float64 $analysis.maxErrorRatio) -}}
{{- fail (printf "vilna-service: analysis.errorRatioCap (%v) must be at least analysis.maxErrorRatio (%v)" $analysis.errorRatioCap $analysis.maxErrorRatio) -}}
{{- end -}}
{{- if lt (float64 $analysis.latencyCapSeconds) (mulf $analysis.maxLatencyFactor $analysis.latencyFloorSeconds) -}}
{{- fail (printf "vilna-service: analysis.latencyCapSeconds (%v) must be at least analysis.maxLatencyFactor * analysis.latencyFloorSeconds" $analysis.latencyCapSeconds) -}}
{{- end -}}
{{- end -}}
{{- if and $v.analysis.enabled (not $judged) -}}
{{- fail (printf "vilna-service: analysis.enabled needs a step in canary.steps after the last setWeight whose analysis has the templates %s; without it a canary could be promoted unmeasured" (join ", " $own)) -}}
{{- end -}}
{{- end -}}

{{/*
One metric. Receives a dict with "ctx", "name", "limit", "delay", "count" and "query".
With "pause" a value above the limit does not fail, it is inconclusive.
*/}}
{{- define "vilna-service.analysismetric" -}}
- name: {{ .name }}
  initialDelay: {{ .delay }}
  interval: 1m
  count: {{ .count }}
  failureLimit: 0
  inconclusiveLimit: 0
  {{- if .ctx.v.canary.shadow.enabled }}
  consecutiveErrorLimit: 4
  {{- end }}
  successCondition: {{ printf "len(result) == 1 && result[0] <= %v" .limit | quote }}
  failureCondition: {{ ternary "false" (printf "len(result) == 1 && result[0] > %v" .limit) (.pause | default false) | quote }}
  provider:
    prometheus:
      address: {{ .ctx.v.analysis.prometheusAddress | quote }}
      timeout: 30
      query: |
        {{- .query | nindent 8 }}
{{- end -}}

{{/* One AnalysisTemplate. Receives a dict with "ctx", "name", "args" and "metrics". */}}
{{- define "vilna-service.analysistemplate" -}}
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: {{ .name }}
  namespace: {{ .ctx.root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" .ctx | nindent 4 }}
spec:
  {{- with .args }}
  args:
    {{- range . }}
    - name: {{ . }}
    {{- end }}
  {{- end }}
  metrics:
    {{- .metrics | nindent 4 }}
{{- end -}}

{{- define "vilna-service.analysistemplates" -}}
{{- $v := .v -}}
{{- if $v.analysis.enabled -}}
{{- $load := $v.syntheticLoad.enabled -}}
{{- $source := ternary "synthetic" "visitors" $load -}}
{{- $canary := include "vilna-service.ruleselector" (merge (dict "revision" "canary" "source" $source) .) -}}
{{- $stable := include "vilna-service.ruleselector" (merge (dict "revision" "stable" "source" $source) .) -}}
{{- $busy := "and on () (service:http_requests:rate5m%s >= %v)" -}}
{{- $canaryBusy := printf $busy $canary $v.analysis.minRequestRate -}}
{{- $stableBusy := printf $busy $stable $v.analysis.minRequestRate -}}
{{- $ratio := "service:http_error_ratio:rate5m" -}}
{{- $p95 := "service:http_server_request_duration_seconds:p95_5m" -}}
{{- $errorCap := $v.analysis.errorRatioCap -}}
{{- /* The result is compared with maxLatencyFactor, so the cap is divided by it. */ -}}
{{- $latencyCap := divf $v.analysis.latencyCapSeconds $v.analysis.maxLatencyFactor -}}
{{- $errors := printf "(%s%s %s)\n/ on ()\nclamp_max(clamp_min(2 * (%s%s %s), %v), %v)" $ratio $canary $canaryBusy $ratio $stable $stableBusy $v.analysis.maxErrorRatio $errorCap -}}
{{- $latency := printf "(avg_over_time(%s%s[10m]) %s)\n/ on ()\nclamp_max(clamp_min((avg_over_time(%s%s[10m]) %s), %v), %v)" $p95 $canary $canaryBusy $p95 $stable $stableBusy $v.analysis.latencyFloorSeconds $latencyCap -}}
{{- $stableErrors := printf "%s%s %s" $ratio $stable $stableBusy -}}
{{- $stableLatency := printf "avg_over_time(%s%s[10m]) %s" $p95 $stable $stableBusy -}}
{{- $count := printf "max(service:container_restarts:increase15m{namespace=\"observability\",service=\"%s\",pod_template_hash=\"{{args.canary-hash}}\"})" $v.name -}}
{{- $restarts := printf "(%s > 0)\nor\n(%s %s)" $count $count $canaryBusy -}}
{{- $errorMetrics := include "vilna-service.analysismetric" (dict "ctx" . "name" "error-rate" "limit" 1 "delay" "5m" "count" 6 "query" $errors) -}}
{{- $errorMetrics = printf "%s\n%s" $errorMetrics (include "vilna-service.analysismetric" (dict "ctx" . "name" "stable-errors" "limit" $errorCap "pause" true "delay" "5m" "count" 6 "query" $stableErrors)) -}}
{{- $latencyMetrics := include "vilna-service.analysismetric" (dict "ctx" . "name" "latency-p95" "limit" $v.analysis.maxLatencyFactor "delay" "10m" "count" 1 "query" $latency) -}}
{{- $latencyMetrics = printf "%s\n%s" $latencyMetrics (include "vilna-service.analysismetric" (dict "ctx" . "name" "stable-latency" "limit" $v.analysis.latencyCapSeconds "pause" true "delay" "10m" "count" 1 "query" $stableLatency)) -}}
{{- /*
With synthetic load the metrics above judge the load, which must be there. These two
judge the visitors on their own, however few they are. "No visitor saw a problem" is 0
only while the two recording rules below have a value: they are 0 without visitors and
absent when a scrape target is down or a rule is missing, which is inconclusive.
"or on () vector(0)" only makes the limit stricter when stable had no visitors.
*/ -}}
{{- if $load -}}
{{- $vc := include "vilna-service.ruleselector" (merge (dict "revision" "canary" "source" "visitors") .) -}}
{{- $vs := include "vilna-service.ruleselector" (merge (dict "revision" "stable" "source" "visitors") .) -}}
{{- $min := $v.analysis.minRequestRate -}}
{{- $rate := "service:http_requests:rate5m" -}}
{{- $count := printf "service:http_errors:increase15m%s" $vc -}}
{{- $seen := int $v.analysis.maxVisitorErrors -}}
{{- $visitorErrors := printf "(\n  avg_over_time(%s%s[15m])\n  / on ()\n  clamp_max(clamp_min(2 * avg_over_time(%s%s[15m]) or on () vector(0), %v), %v)\n  and on () (max_over_time(%s[5m]) > %d)\n  or on ()\n  0 * (max_over_time(%s[5m]) <= %d)\n)\nand on () %s\nand on () %s%s" $ratio $vc $ratio $vs $v.analysis.maxErrorRatio $errorCap $count $seen $count $seen $count $rate $vc -}}
{{- $visitorLatency := printf "(\n  (avg_over_time(%s%s[10m]) %s)\n  / on ()\n  clamp_max(clamp_min((avg_over_time(%s%s[10m]) %s), %v), %v)\n  or on ()\n  0 * (%s%s < %v)\n  or on ()\n  0 * (%s%s < %v)\n)\nand on () %s%s\nand on () %s%s" $p95 $vc (printf $busy $vc $min) $p95 $vs (printf $busy $vs $min) $v.analysis.latencyFloorSeconds $latencyCap $rate $vc $min $rate $vs $min $rate $vc $rate $vs -}}
{{- $errorMetrics = printf "%s\n%s" $errorMetrics (include "vilna-service.analysismetric" (dict "ctx" . "name" "visitor-errors" "limit" 1 "delay" "5m" "count" 6 "query" $visitorErrors)) -}}
{{- $latencyMetrics = printf "%s\n%s" $latencyMetrics (include "vilna-service.analysismetric" (dict "ctx" . "name" "visitor-latency" "limit" $v.analysis.maxLatencyFactor "delay" "10m" "count" 1 "query" $visitorLatency)) -}}
{{- end -}}
{{- $docs := list
  (include "vilna-service.analysistemplate" (dict "ctx" . "name" "error-rate" "metrics" $errorMetrics))
  (include "vilna-service.analysistemplate" (dict "ctx" . "name" "latency-p95" "metrics" $latencyMetrics))
  (include "vilna-service.analysistemplate" (dict "ctx" . "name" "restarts" "args" (list "canary-hash") "metrics" (include "vilna-service.analysismetric" (dict "ctx" . "name" "restarts" "limit" 0 "delay" "5m" "count" 6 "query" $restarts))))
-}}
{{- join "\n---\n" $docs -}}
{{- end -}}
{{- end -}}
