{{/*
The metric plugin github-verify and the reaper of inconclusive pauses (S37.4,
components/github-verify). Off by default. The upstream chart cannot take its lists from
a template, so an environment that sets verify.enabled repeats them in its values, and
the render fails until they are exactly the ones below. tests/values/verify.yaml is a
complete example. The file is the same in all Rollouts add-ons; a unit test compares them.
*/}}
{{- define "verify.image" -}}
{{- $v := .Values.verify -}}
{{- if not (regexMatch "^[a-z0-9.-]+/[a-z0-9._/-]+:[A-Za-z0-9._-]+$" $v.image) -}}
{{- fail "verify.enabled needs verify.image: registry, name and tag of the image github-verify" -}}
{{- end -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" $v.digest) -}}
{{- fail "verify.enabled needs verify.digest: the sha256 digest of verify.image" -}}
{{- end -}}
{{- printf "%s@%s" $v.image $v.digest -}}
{{- end -}}

{{- define "verify.securityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
runAsNonRoot: true
capabilities:
  drop: [ALL]
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{/* The entries of argo-rollouts.controller, one for each list. */}}
{{- define "verify.controller" -}}
{{- if not .Values.verify.allowedRepositories -}}
{{- fail "verify.enabled needs verify.allowedRepositories: the repositories that an analysis may name" -}}
{{- end -}}
initContainers:
  - name: github-verify-plugin
    image: {{ include "verify.image" . }}
    args: [install, /verify/github-verify]
    resources:
      requests:
        cpu: 10m
        memory: 32Mi
      limits:
        cpu: "1"
        memory: 128Mi
    securityContext:
      {{- include "verify.securityContext" . | nindent 6 }}
    volumeMounts:
      - name: github-verify-plugin
        mountPath: /verify
metricProviderPlugins:
  - name: vilnacrm/github-verify
    location: file:///verify/github-verify
    args:
      - plugin
      - --credentials=/etc/github-verify
      {{- range .Values.verify.allowedRepositories }}
      - --allow-repository={{ . }}
      {{- end }}
volumes:
  - name: github-verify-plugin
    emptyDir:
      sizeLimit: 128Mi
  # Optional: without the Secret an analysis is inconclusive, but the controller runs.
  - name: github-verify-app
    secret:
      secretName: github-verify-app
      optional: true
volumeMounts:
  - name: github-verify-plugin
    mountPath: /verify
    readOnly: true
  - name: github-verify-app
    mountPath: /etc/github-verify
    readOnly: true
{{- end -}}

{{- define "verify.validate" -}}
{{- $controller := index .Values "argo-rollouts" "controller" -}}
{{- if .Values.verify.enabled -}}
{{- range $list, $entries := include "verify.controller" . | fromYaml -}}
{{- $found := list -}}
{{- range get $controller $list | default list -}}
{{- $found = append $found (toJson .) -}}
{{- end -}}
{{- range $entries -}}
{{- if not (has (toJson .) $found) -}}
{{- fail (printf "verify.enabled needs this entry in argo-rollouts.controller.%s: %s" $list (toJson .)) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- else if $controller.metricProviderPlugins -}}
{{- fail "argo-rollouts.controller.metricProviderPlugins needs verify.enabled" -}}
{{- end -}}
{{- end -}}
