{{/*
The migration of the database (S7.5, FR-43). Argo CD runs it before it applies the release,
so the old version still serves while the schema changes, and serves again after a
rollback. So a release may only add. What it adds may take the place of something old, and a
later release removes that with the phase `contract`, when no running version needs it.

A failed Job stops the sync, and the old version keeps serving. Argo CD
tries the sync again, up to 5 times, and each time a new Job replaces the failed one. So a
migration must be safe to run again.
*/}}
{{- define "vilna-service.migration" -}}
{{- $v := .v -}}
{{- $migration := $v.migration -}}
{{- if $migration.enabled -}}
{{- $part := merge (dict "name" (printf "%s-migrate" $v.name) "part" "migration" "egress" $migration.egress "secrets" $migration.envFromSecrets) . -}}
{{- $spec := include "vilna-service.migrationspec" $part -}}
apiVersion: batch/v1
kind: Job
metadata:
  name: {{ include "vilna-service.hookname" (dict "root" .root "name" $part.name "spec" $spec) | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.extralabels" $part | nindent 4 }}
  annotations:
    argocd.argoproj.io/hook: PreSync
    argocd.argoproj.io/hook-delete-policy: HookSucceeded,BeforeHookCreation
    vilna.io/migration-phase: {{ $migration.phase | quote }}
{{ $spec }}
{{- end -}}
{{- end -}}

{{/* Apart from the rest, because the name of the Job has a hash of it. */}}
{{- define "vilna-service.migrationspec" -}}
{{- $v := .v -}}
{{- $migration := $v.migration -}}
spec:
  backoffLimit: {{ int $migration.backoffLimit }}
  activeDeadlineSeconds: {{ int $migration.activeDeadlineSeconds }}
  ttlSecondsAfterFinished: 86400
  template:
    metadata:
      labels:
        {{- include "vilna-service.extrapodlabels" . | nindent 8 }}
    spec:
      restartPolicy: Never
      {{- include "vilna-service.extrapodspec" . | nindent 6 }}
      containers:
        - name: migrate
          image: {{ printf "%s@%s" $v.image.repository $v.image.digest | quote }}
          imagePullPolicy: IfNotPresent
          command:
            {{- toYaml $migration.command | nindent 12 }}
          {{- with include "vilna-service.extraenv" . | trim }}
          {{- . | nindent 10 }}
          {{- end }}
          resources:
            {{- toYaml $migration.resources | nindent 12 }}
          securityContext:
            {{- include "vilna-service.containerSecurityContext" . | nindent 12 }}
          volumeMounts:
            - name: tmp
              mountPath: /tmp
      volumes:
        - name: tmp
          emptyDir:
            sizeLimit: 64Mi
{{- end -}}
