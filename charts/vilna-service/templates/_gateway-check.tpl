{{/*
The check of the way through the API gateway to user-service, in test only
(docs/gateway-check.md). Argo CD runs it after the sync, when every object is healthy. A
failed Job fails the sync, so the release report never calls that release healthy, and it
cannot go to prod.

A chart that does not use `vilna-service.all` includes `vilna-service.gatewaycheck` itself,
after `vilna-service.validate`. Without that its `enabled` does nothing.
*/}}
{{/* VS65. The component asks too, because a chart can include it without the validation. */}}
{{- define "vilna-service.gatewaychecktestonly" -}}
{{- if not (hasSuffix "-test" .root.Release.Namespace) -}}
{{- fail (printf "vilna-service: gatewayCheck.enabled is for test only; it creates accounts and reads the mail catcher, and namespace %q is not a -test namespace" .root.Release.Namespace) -}}
{{- end -}}
{{- end -}}

{{- define "vilna-service.gatewaycheck" -}}
{{- $v := .v -}}
{{- $check := $v.gatewayCheck -}}
{{- /* The second release of a chart, in the namespace of Kafka, has only the topics. */ -}}
{{- if and $check.enabled (not (include "vilna-service.inkafka" .)) -}}
{{- include "vilna-service.gatewaychecktestonly" . -}}
{{- $part := merge (dict "name" (printf "%s-gateway-check" $v.name) "part" "gateway-check" "egress" (dict "classes" (list "gateway-check" "mail"))) . -}}
{{- $script := (index .root.Subcharts "vilna-service").Files.Get "files/gateway-check.js" -}}
{{- $spec := include "vilna-service.gatewaycheckspec" (merge (dict "script" $script) $part) -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ $part.name | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.extralabels" $part | nindent 4 }}
data:
  gateway-check.js: |
    {{- $script | trim | nindent 4 }}
---
apiVersion: batch/v1
kind: Job
metadata:
  name: {{ include "vilna-service.hookname" (dict "root" .root "name" $part.name "spec" $spec) | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.extralabels" $part | nindent 4 }}
  annotations:
    argocd.argoproj.io/hook: PostSync
    argocd.argoproj.io/hook-delete-policy: HookSucceeded,BeforeHookCreation
    # After the lanes of the gate of user-service, which use most of the memory quota.
    argocd.argoproj.io/sync-wave: "5"
{{ $spec }}
{{- end -}}
{{- end -}}

{{/* Apart from the rest, because the name of the Job has a hash of it. */}}
{{- define "vilna-service.gatewaycheckspec" -}}
{{- $v := .v -}}
{{- $check := $v.gatewayCheck -}}
{{- $image := $v.syntheticLoad.image -}}
spec:
  # One attempt in each sync. Argo CD tries a failed sync again, up to 5 times.
  backoffLimit: 0
  activeDeadlineSeconds: 600
  ttlSecondsAfterFinished: 86400
  template:
    metadata:
      labels:
        {{- include "vilna-service.extrapodlabels" . | nindent 8 }}
      annotations:
        checksum/script: {{ sha256sum .script | quote }}
    spec:
      restartPolicy: Never
      {{- include "vilna-service.extrapodspec" . | nindent 6 }}
      containers:
        - name: gateway-check
          image: {{ printf "%s@%s" $image.repository $image.digest | quote }}
          imagePullPolicy: IfNotPresent
          args: ["run", "--quiet", "--no-usage-report", "--address", "", "/check/gateway-check.js"]
          env:
            - name: CHECK_GATEWAY_URL
              value: {{ $check.gatewayUrl | quote }}
            - name: CHECK_HOST
              value: {{ $check.host | quote }}
            - name: CHECK_ORIGIN
              value: {{ $check.origin | quote }}
            - name: CHECK_MAIL_CATCHER_URL
              value: {{ $check.mailCatcherUrl | quote }}
            # The log of k6 would hold whole addresses, so only the script prints.
            - name: K6_LOG_OUTPUT
              value: none
            - name: K6_AUTO_EXTENSION_RESOLUTION
              value: "false"
          resources:
            {{- toYaml $check.resources | nindent 12 }}
          securityContext:
            {{- include "vilna-service.containerSecurityContext" . | nindent 12 }}
            runAsUser: 12345
          volumeMounts:
            - name: script
              mountPath: /check
              readOnly: true
            - name: tmp
              mountPath: /tmp
      volumes:
        - name: script
          configMap:
            name: {{ .name | quote }}
        - name: tmp
          emptyDir:
            sizeLimit: 64Mi
{{- end -}}
