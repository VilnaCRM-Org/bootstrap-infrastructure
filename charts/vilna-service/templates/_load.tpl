{{/*
Synthetic load for the canary analysis (S9.9). A k6 Job sends GET requests for public
pages straight to Traefik inside the cluster, while a canary is in progress. They go
through their own HTTPRoute `<name>-synthetic`, which has the same Services and the
same weights as the route of the visitors. It attaches only to the Gateway
syntheticLoad.gateway, whose port the Cloudflare Tunnel cannot reach, so no visitor
can be counted as load. Traefik puts the route name into its labels, so the recording
rules count both sources apart and the analysis judges each of them.
*/}}

{{/* The one rate that is needed, in requests per minute (VS30 caps it). */}}
{{- define "vilna-service.loadrate" -}}
{{- $v := .v -}}
{{- $share := 50 -}}
{{- range $step := $v.canary.steps -}}
{{- if hasKey $step "setWeight" -}}
{{- $weight := int $step.setWeight -}}
{{- if and (gt $weight 0) (lt $weight 100) -}}
{{- $share = min $share $weight (sub 100 $weight) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* Twice the minimum, for the version with the smallest share. */ -}}
{{- ceil (divf (mulf $v.analysis.minRequestRate 2 60 100) (int $share)) | int -}}
{{- end -}}

{{- define "vilna-service.loadname" -}}
{{- printf "%s-load" .v.name -}}
{{- end -}}

{{- define "vilna-service.loadhost" -}}
{{- .v.syntheticLoad.host | default (first .v.httpRoute.hostnames) -}}
{{- end -}}

{{/* VS28 to VS33. */}}
{{- define "vilna-service.validateload" -}}
{{- $v := .v -}}
{{- $load := $v.syntheticLoad -}}
{{- if and $load.continuous (not $load.enabled) -}}
{{- fail "vilna-service: syntheticLoad.continuous needs syntheticLoad.enabled" -}}
{{- end -}}
{{- if $load.enabled -}}
{{- if not $v.analysis.enabled -}}
{{- fail "vilna-service: syntheticLoad.enabled needs analysis.enabled; without an analysis nobody reads the result" -}}
{{- end -}}
{{- if $v.platformObjects.enabled -}}
{{- fail "vilna-service: syntheticLoad.enabled cannot be combined with platformObjects.enabled; the chart policies do not cover the load pods" -}}
{{- end -}}
{{- if and $load.continuous (not (hasSuffix "-test" .root.Release.Namespace)) -}}
{{- fail (printf "vilna-service: syntheticLoad.continuous is for test only, and the namespace %q does not end in -test; in prod the load runs only during a canary" .root.Release.Namespace) -}}
{{- end -}}
{{- $host := include "vilna-service.loadhost" . -}}
{{- if or (hasPrefix "*" $host) (not (has $host $v.httpRoute.hostnames)) -}}
{{- fail (printf "vilna-service: syntheticLoad.host %q must be one of httpRoute.hostnames and not a wildcard" $host) -}}
{{- end -}}
{{- range $ref := $v.httpRoute.parentRefs -}}
{{- if and (eq $ref.name $load.gateway.name) (eq (default $.root.Release.Namespace $ref.namespace) $load.gateway.namespace) -}}
{{- fail (printf "vilna-service: httpRoute.parentRefs must not name the Gateway %s/%s of syntheticLoad; the route of the visitors would count as load" $load.gateway.namespace $load.gateway.name) -}}
{{- end -}}
{{- end -}}
{{- $rate := include "vilna-service.loadrate" . | int -}}
{{- $cap := mul (int $load.maxRequestsPerSecond) 60 | int -}}
{{- if gt $rate $cap -}}
{{- fail (printf "vilna-service: the analysis needs %d synthetic requests per minute, above the cap of %d (syntheticLoad.maxRequestsPerSecond); lower analysis.minRequestRate or raise the smallest setWeight" $rate $cap) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* The HTTPRoute of the load: the rules of the service, on the Gateway of the load. */}}
{{- define "vilna-service.loadroute" -}}
{{- if .v.syntheticLoad.enabled -}}
{{- $route := include "vilna-service.httproute" . | fromYaml -}}
{{- $gateway := .v.syntheticLoad.gateway -}}
{{- $parent := dict "group" "gateway.networking.k8s.io" "kind" "Gateway" "name" $gateway.name "namespace" $gateway.namespace -}}
{{- $_ := set $route.spec "parentRefs" (list $parent) -}}
{{- $_ := set $route.metadata "name" (printf "%s-synthetic" .v.name) -}}
{{- toYaml $route -}}
{{- end -}}
{{- end -}}

{{- define "vilna-service.loadscript" -}}
{{- if .v.syntheticLoad.enabled -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "vilna-service.loadname" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
data:
  {{- if .v.contentSmoke.enabled }}
  {{- include "vilna-service.contentsmokescript" . | nindent 2 }}
  {{- else }}
  load.js: |
    import exec from 'k6/execution';
    import http from 'k6/http';

    const paths = JSON.parse(__ENV.LOAD_PATHS);
    export const options = {
      scenarios: {
        steady: {
          executor: 'constant-arrival-rate',
          rate: Number(__ENV.LOAD_REQUESTS_PER_MINUTE),
          timeUnit: '1m',
          duration: __ENV.LOAD_DURATION,
          preAllocatedVUs: 5,
          maxVUs: 20,
          gracefulStop: '5s',
        },
      },
      discardResponseBodies: true,
      maxRedirects: 0,
      userAgent: 'VilnaCRM-Synthetic-Load/1.0',
    };

    export default function load() {
      const path = paths[exec.scenario.iterationInTest % paths.length];
      http.get(`${__ENV.LOAD_TARGET}${path}`, {
        headers: { Host: __ENV.LOAD_HOST },
        timeout: '10s',
      });
    }
  {{- end }}
{{- end -}}
{{- end -}}

{{/*
The Job spec, shared by the canary and the hourly run. The pod labels must not match
the selector of the Services, or the load pods would become backends.
*/}}
{{- define "vilna-service.loadjobspec" -}}
{{- $load := .v.syntheticLoad -}}
backoffLimit: 0
activeDeadlineSeconds: {{ add (mul (int $load.maxDurationMinutes) 60) 60 }}
ttlSecondsAfterFinished: 3600
template:
  metadata:
    labels:
      app.kubernetes.io/name: {{ include "vilna-service.loadname" . | quote }}
      app.kubernetes.io/part-of: vilnacrm
      vilna.io/egress-synthetic-load: "true"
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
        image: {{ printf "%s@%s" $load.image.repository $load.image.digest | quote }}
        imagePullPolicy: IfNotPresent
        args: [run, --quiet, --no-usage-report, --address, "", /load/load.js]
        env:
          - name: K6_AUTO_EXTENSION_RESOLUTION
            value: "false"
          - name: LOAD_TARGET
            value: {{ $load.target | quote }}
          - name: LOAD_HOST
            value: {{ include "vilna-service.loadhost" . | quote }}
          - name: LOAD_PATHS
            value: {{ toJson $load.paths | quote }}
          - name: LOAD_REQUESTS_PER_MINUTE
            value: {{ include "vilna-service.loadrate" . | quote }}
          - name: LOAD_DURATION
            value: {{ printf "%dm" (int $load.maxDurationMinutes) | quote }}
        resources:
          {{- toYaml $load.resources | nindent 10 }}
        securityContext:
          {{- include "vilna-service.containerSecurityContext" . | nindent 10 }}
        volumeMounts:
          - name: load
            mountPath: /load
            readOnly: true
          - name: tmp
            mountPath: /tmp
    volumes:
      - name: load
        configMap:
          name: {{ include "vilna-service.loadname" . | quote }}
      - name: tmp
        emptyDir:
          sizeLimit: 16Mi
{{- end -}}

{{/*
Starts the Job in the background analysis of the Rollout, which exists only while a
canary is in progress; Argo Rollouts deletes the Job when it ends. A Job that fails or
is stopped does not judge the canary: the requests are then missing, and the analysis
steps are inconclusive.
*/}}
{{- define "vilna-service.loadtemplate" -}}
{{- if .v.syntheticLoad.enabled -}}
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: synthetic-load
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  metrics:
    - name: load
      count: 1
      failureLimit: 1
      inconclusiveLimit: 1
      {{- /* The controller retries every 10 seconds. With the default of 4 a Job that it
      cannot create would abort the canary; without load the canary must pause. */}}
      consecutiveErrorLimit: 1000000
      provider:
        job:
          spec:
            {{- include "vilna-service.loadjobspec" . | nindent 12 }}
{{- end -}}
{{- end -}}

{{/* Test only: the same load all the time, one Job an hour with a short overlap. */}}
{{- define "vilna-service.loadcronjob" -}}
{{- $load := .v.syntheticLoad -}}
{{- if $load.continuous -}}
{{- $hourly := mergeOverwrite (deepCopy .v) (dict "syntheticLoad" (dict "maxDurationMinutes" 61)) -}}
apiVersion: batch/v1
kind: CronJob
metadata:
  name: {{ include "vilna-service.loadname" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  schedule: "0 * * * *"
  concurrencyPolicy: Allow
  startingDeadlineSeconds: 600
  successfulJobsHistoryLimit: 1
  failedJobsHistoryLimit: 1
  jobTemplate:
    spec:
      {{- include "vilna-service.loadjobspec" (dict "root" .root "v" $hourly) | nindent 6 }}
{{- end -}}
{{- end -}}
