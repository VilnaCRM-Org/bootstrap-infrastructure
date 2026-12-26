{{- define "restore-drill.image" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (toString .digest)) -}}
{{- fail "every image of the restore drill needs a repository, a tag and a sha256 digest" -}}
{{- end -}}
{{ required "image repository" .repository }}:{{ required "image tag" .tag }}@{{ .digest }}
{{- end -}}

{{- define "restore-drill.labels" -}}
app.kubernetes.io/name: restore-drill
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* Names of the clusters: (list "pg" or "" and the drills), as JSON. */}}
{{- define "restore-drill.clusters" -}}
{{- $names := list -}}
{{- if index . 0 }}{{ $names = append $names (index . 0) }}{{ end -}}
{{- range $kind, $entry := index . 1 }}{{ $names = append $names (printf "pg-drill-%s" $kind) }}{{ end -}}
{{ toJson $names }}
{{- end -}}

{{/*
The scratch cluster. It archives nothing: it has no `plugins` entry, so it can never write
into the archive that it reads.
*/}}
{{- define "restore-drill.cluster" -}}
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: pg-drill-{{ .kind }}
  namespace: {{ .root.Release.Namespace }}
  labels:
    app.kubernetes.io/name: restore-drill
spec:
  instances: 1
  enablePDB: false
  imageName: {{ .image }}
  enableSuperuserAccess: false
  priorityClassName: vilna-batch
  storage:
    {{- toYaml .root.Values.restoreDrill.storage | nindent 4 }}
  resources:
    {{- toYaml .root.Values.restoreDrill.resources | nindent 4 }}
  postgresql:
    pg_hba:
      - hostnossl all all all reject
    parameters:
      io_method: worker
      {{- toYaml .root.Values.cluster.parameters | nindent 6 }}
  bootstrap:
    recovery:
      source: pg
  externalClusters:
    - name: pg
      plugin:
        name: barman-cloud.cloudnative-pg.io
        parameters:
          barmanObjectName: pg
          serverName: pg-{{ .major }}
{{- end -}}

{{- define "restore-drill.container" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: {drop: [ALL]}
resources:
  requests: {cpu: 10m, memory: 32Mi}
  limits: {memory: 128Mi}
{{- end -}}

{{/* A step that calls the API. */}}
{{- define "restore-drill.python" -}}
image: {{ include "restore-drill.image" .root.Values.restoreDrill.pythonImage }}
{{ include "restore-drill.container" . }}
env:
  - name: POD_NAME
    valueFrom: {fieldRef: {fieldPath: metadata.name}}
  - name: POD_UID
    valueFrom: {fieldRef: {fieldPath: metadata.uid}}
volumeMounts:
  - {name: app, mountPath: /app, readOnly: true}
  - {name: work, mountPath: /work}
  - {name: token, mountPath: /var/run/secrets/restore-drill, readOnly: true}
{{- end -}}

{{/* A step that reads every database of one cluster. */}}
{{- define "restore-drill.collect" -}}
- name: {{ .label }}
  image: {{ .postgres }}
  {{- include "restore-drill.container" . | nindent 2 }}
  command:
    - /bin/sh
    - /app/collect.sh
    - {{ .label }}
    - {{ .host }}
    {{- range .names }}
    - {{ . }}
    {{- end }}
  env:
    - {name: WORK, value: /work}
    - {name: LOGINS, value: /logins}
    - {name: SMOKE, value: /smoke}
  volumeMounts:
    - {name: app, mountPath: /app, readOnly: true}
    - {name: smoke, mountPath: /smoke, readOnly: true}
    - {name: work, mountPath: /work}
    - {name: logins, mountPath: /logins, readOnly: true}
{{- end -}}
