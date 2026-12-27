{{/* Pinned image reference; fails unless the digest is a lowercase sha256. Arg: image. */}}
{{- define "flags.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.digest | default "")) -}}
{{- fail "image digests must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .repository .tag .digest -}}
{{- end -}}

{{- define "flags.selector" -}}
app.kubernetes.io/name: flags
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "flags.labels" -}}
{{ include "flags.selector" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "flags.securityContext" -}}
runAsNonRoot: true
runAsUser: 65532
runAsGroup: 65532
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop:
    - ALL
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{/* Fails on values that would start a relay without flags or beyond the limits of GitHub. */}}
{{- define "flags.validate" -}}
{{- $r := .Values.retriever -}}
{{- if not (has .Values.environment (list "test" "prod")) -}}
{{- fail "environment must be test or prod" -}}
{{- end -}}
{{- if or (lt (int $r.pollingSeconds) 10) (gt (int $r.pollingSeconds) 30) -}}
{{- fail "retriever.pollingSeconds must be from 10 to 30" -}}
{{- end -}}
{{- if eq $r.kind "github" -}}
{{- if not $r.sources -}}
{{- fail "retriever.sources must list at least one flag file" -}}
{{- end -}}
{{- if $r.definitions -}}
{{- fail "retriever.definitions is only for the kind configmap" -}}
{{- end -}}
{{- $seen := list -}}
{{- range $r.sources -}}
{{- if not (regexMatch "^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$" (.repository | default "")) -}}
{{- fail "retriever.sources: repository must be <owner>/<name>" -}}
{{- end -}}
{{- if or (not .branch) (not (regexMatch "^deploy/flags/[a-z0-9-]+[.]yaml$" (.path | default ""))) -}}
{{- fail (printf "retriever.sources: %s needs a branch and a path deploy/flags/<name>.yaml" .repository) -}}
{{- end -}}
{{- $seen = append $seen (printf "%s/%s" .repository .path) -}}
{{- end -}}
{{- if ne (len $seen) (len ($seen | uniq)) -}}
{{- fail "retriever.sources must name each file once" -}}
{{- end -}}
{{- if not $r.tokenSecret -}}
{{- fail "retriever.tokenSecret is required: without a token GitHub allows only 60 requests per hour" -}}
{{- end -}}
{{- /* A GitHub token has an underscore, base64 has none. The message never shows the value. */ -}}
{{- if and $r.encryptedToken (not (regexMatch "^[A-Za-z0-9+/]+=*$" $r.encryptedToken)) -}}
{{- fail "retriever.encryptedToken is not a sealed value. If it is the token itself, delete the token at GitHub now" -}}
{{- end -}}
{{- /* 5000 per hour for all tokens of one GitHub user: half for each cluster. */ -}}
{{- $needed := div (mul 3600 (len $r.sources)) (int $r.pollingSeconds) -}}
{{- if gt (int $needed) 2400 -}}
{{- fail (printf "retriever: %d requests per hour are more than the 2400 of one cluster" (int $needed)) -}}
{{- end -}}
{{- else if eq $r.kind "configmap" -}}
{{- if or (not $r.definitions) $r.sources $r.tokenSecret $r.encryptedToken -}}
{{- fail "retriever: the kind configmap needs definitions, and no sources, tokenSecret or encryptedToken" -}}
{{- end -}}
{{- else -}}
{{- fail "retriever.kind must be github or configmap" -}}
{{- end -}}
{{- end -}}

{{/* Configuration of the relay. It holds no secret: the token comes from the environment. */}}
{{- define "flags.config" -}}
{{- $r := .Values.retriever -}}
server:
  mode: http
  port: 1031
  monitoringPort: 1032
# Without a prefix the relay reads every environment variable as configuration.
envVariablePrefix: FLAGS_
hideBanner: true
disableVersionHeader: true
# The default is debug, which logs request bodies and turns profiling on.
logLevel: info
logFormat: json
enablePprof: false
swagger:
  enabled: false
pollingInterval: {{ mul 1000 (int $r.pollingSeconds) }}
# A new pod that cannot read the flags does not become ready, so the old one stays.
startWithRetrieverError: false
# A restarted container starts with the last flags when GitHub is down.
persistentFlagConfigurationFile: /state/flags.yaml
retrievers:
  {{- if eq $r.kind "github" }}
  {{- range $r.sources }}
  - kind: github
    repositorySlug: {{ .repository | quote }}
    branch: {{ .branch | quote }}
    path: {{ .path | quote }}
    timeout: {{ mul 1000 (int $r.timeoutSeconds) }}
  {{- end }}
  {{- else }}
  {{- range $name, $_ := $r.definitions }}
  - kind: file
    path: {{ printf "/definitions/%s.yaml" $name | quote }}
  {{- end }}
  {{- end }}
{{- if .Values.evaluationLog.enabled }}
exporters:
  # Not the exporters `kafka` or `webhook`: while their target is down the relay keeps
  # every event in memory until the kernel kills it (docs/feature-flags.md).
  - kind: log
    logFormat: '{{ `{"event":"flag_evaluation","flag":{{ printf "%q" .Key }},"variation":{{ printf "%q" .Variation }},"userKey":{{ printf "%q" .UserKey }},"failed":{{ .Default }},"creationDate":{{ .CreationDate }},"forced":{{ eq (printf "%v" (index .Metadata "forced")) "true" }}}` }}'
{{- end }}
{{- end -}}
