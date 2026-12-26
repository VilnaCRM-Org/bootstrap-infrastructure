{{/*
Content smoke of a canary (S36.2 and S36.4). A short k6 Job sends GET requests for the
pages of syntheticLoad and looks for a marker text and for headers. One bad answer fails
the Job, and with it the analysis step, so the Rollout aborts and the stable version stays.
It uses the image, the Gateway and the ConfigMap of the synthetic load, because the
admission policy allows no other Job. Read-only: the script knows only GET, and no value
can name another method.
*/}}

{{/* VS48 and VS49. */}}
{{- define "vilna-service.validatesmoke" -}}
{{- $v := .v -}}
{{- if $v.contentSmoke.enabled -}}
{{- if not $v.syntheticLoad.enabled -}}
{{- fail "vilna-service: contentSmoke.enabled needs syntheticLoad.enabled; it uses its Gateway and its script" -}}
{{- end -}}
{{- $asked := false -}}
{{- range $step := $v.canary.steps -}}
{{- if hasKey $step "setWeight" -}}
{{- $asked = false -}}
{{- end -}}
{{- range (dig "analysis" "templates" list $step) -}}
{{- if eq .templateName "content-smoke" -}}
{{- $asked = true -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if not $asked -}}
{{- fail "vilna-service: contentSmoke.enabled needs a step in canary.steps after the last setWeight whose analysis has the template content-smoke; without it nobody reads the result" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* The script for both Jobs; LOAD_DURATION 0m selects the smoke. */}}
{{- define "vilna-service.contentsmokescript" -}}
{{- $smoke := .v.contentSmoke -}}
load.js: |
  import { check, sleep } from 'k6';
  import exec from 'k6/execution';
  import http from 'k6/http';

  const paths = JSON.parse(__ENV.LOAD_PATHS);
  const smoke = __ENV.LOAD_DURATION === '0m';
  const marker = {{ toJson $smoke.marker }};
  const wanted = {{ toJson $smoke.headers }};
  const steady = {
    executor: 'constant-arrival-rate',
    rate: Number(__ENV.LOAD_REQUESTS_PER_MINUTE),
    timeUnit: '1m',
    duration: __ENV.LOAD_DURATION,
    preAllocatedVUs: 5,
    maxVUs: 20,
    gracefulStop: '5s',
  };
  const content = {
    executor: 'shared-iterations',
    vus: 2,
    iterations: {{ int $smoke.requests }},
    maxDuration: '5m',
  };
  export const options = {
    scenarios: smoke ? { content } : { steady },
    thresholds: smoke ? { checks: ['rate==1'], iterations: ['count=={{ int $smoke.requests }}'] } : {},
    discardResponseBodies: !smoke,
    maxRedirects: 0,
    userAgent: 'VilnaCRM-Synthetic-Load/1.0',
  };

  export default function load() {
    // A fixed order could meet the order in which the Gateway divides the requests.
    const turn = smoke ? Math.floor(Math.random() * paths.length) : exec.scenario.iterationInTest;
    const path = paths[turn % paths.length];
    const answer = http.get(`${__ENV.LOAD_TARGET}${path}`, {
      headers: { Host: __ENV.LOAD_HOST },
      timeout: '10s',
    });
    if (smoke) {
      const names = Object.keys(answer.headers).map((name) => name.toLowerCase());
      check(answer, {
        'the status is 200': (got) => got.status === 200,
        'the page holds the marker': (got) => String(got.body).includes(marker),
        'the headers are there': () => wanted.every((name) => names.includes(name)),
      });
      // Two visitors, so at most 20 requests a second.
      sleep(0.1);
    }
  }
{{- end -}}

{{- define "vilna-service.smoketemplate" -}}
{{- if .v.contentSmoke.enabled -}}
{{- $job := include "vilna-service.loadjobspec" . | fromYaml -}}
{{- $_ := set $job "activeDeadlineSeconds" 600 -}}
{{- range $entry := (first $job.template.spec.containers).env -}}
{{- if eq $entry.name "LOAD_DURATION" -}}
{{- $_ := set $entry "value" "0m" -}}
{{- end -}}
{{- end -}}
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: content-smoke
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  metrics:
    - name: content
      count: 1
      failureLimit: 0
      inconclusiveLimit: 0
      provider:
        job:
          spec:
            {{- toYaml $job | nindent 12 }}
{{- end -}}
{{- end -}}
