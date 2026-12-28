{{/*
An image with an exact tag and a digest. The tag must name the patch release (or, for
PostgreSQL, the minor release) and the build, so that a tag that moves cannot render.
*/}}
{{- define "databases.image" -}}
{{- if not (regexMatch "^(v?[0-9]+[.][0-9]+[.][0-9]+|[0-9]+[.][0-9]+-[0-9]{12})(-[0-9a-z.-]+)?$" (toString .tag)) -}}
{{- fail (printf "image tag %q of %s is not an exact release" (toString .tag) .repository) -}}
{{- end -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (toString .digest)) -}}
{{- fail (printf "image %s needs a sha256 digest" .repository) -}}
{{- end -}}
{{ .repository }}:{{ .tag }}@{{ .digest }}
{{- end -}}

{{/* Restricted container settings of a pod that this add-on writes itself. */}}
{{- define "databases.containerSecurityContext" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: [ALL]
readOnlyRootFilesystem: true
runAsUser: 10001
runAsGroup: 10001
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{/* The audit log (S36.43), the same in `pg` and in a restored copy of its data. */}}
{{- define "databases.auditParameters" -}}
log_min_duration_statement: 500ms
# Who connects, and every change of a role or a table.
log_connections: authorization
log_statement: ddl
# No bind values: those can be customer data. A value in the text of a statement, or in the
# detail of an error, is still logged (docs/databases.md).
log_parameter_max_length: "0"
log_parameter_max_length_on_error: "0"
{{- end -}}

{{/* Labels by which the policies find the pods of the plugin. */}}
{{- define "databases.pluginLabels" -}}
app.kubernetes.io/name: plugin-barman-cloud
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* A SealedSecret with strict scope: (dict "name" "type" "kept" "data" "encrypted"), and "namespace" when it is not the one of the add-on. */}}
{{- define "databases.sealedSecret" -}}
apiVersion: bitnami.com/v1alpha1
kind: SealedSecret
metadata:
  name: {{ .name }}
  {{- with .namespace }}
  namespace: {{ . }}
  {{- end }}
  annotations:
    {{- toYaml .kept | nindent 4 }}
spec:
  encryptedData:
    {{- range $key, $value := .encrypted }}
    {{ $key }}: {{ required (printf "the sealed value %s of Secret %s is required (docs/databases.md)" $key $.name) $value }}
    {{- end }}
  template:
    metadata:
      name: {{ .name }}
      {{- with .namespace }}
      namespace: {{ . }}
      {{- end }}
      labels:
        # The operator reads a changed Secret at once.
        cnpg.io/reload: "true"
    type: {{ .type }}
    {{- with .data }}
    data:
      {{- toYaml . | nindent 6 }}
    {{- end }}
{{- end -}}

{{/* The pods of the services: their namespace, and the label of the egress class. */}}
{{- define "databases.clients" -}}
{{- range .Values.databases }}
- namespaceSelector:
    matchLabels:
      kubernetes.io/metadata.name: {{ required "databases.<name>.namespace is required" .namespace }}
  podSelector:
    matchLabels:
      vilna.io/egress-databases: "true"
{{- end }}
{{- end -}}

{{/* An ingress rule for vmagent of the add-on observability, on one port. */}}
{{- define "databases.metricsFrom" -}}
- from:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: observability
      podSelector:
        matchLabels:
          app.kubernetes.io/name: vmagent
  ports:
    - protocol: TCP
      port: {{ . }}
{{- end -}}

{{/*
The logins of one database as a list: (dict "name" "database" "pooler"). The owner comes first.
`secret` holds the password of the login; `sealed` says whether there is one. The owner must
have one, and secrets.yaml stops the render without it.
*/}}
{{- define "databases.logins" -}}
{{- $owner := .database.owner | default .name }}
- login: {{ $owner }}
  secret: {{ .name }}-login
  connections: {{ include "databases.connections" . }}
  sealed: true
{{- with .database.runtime }}
{{- if $.database.pooled }}
{{- fail (printf "databases.%s: a login `runtime` cannot use the Pooler yet" $.name) }}
{{- end }}
- login: {{ .login }}
  secret: {{ $.name }}-runtime-login
  connections: {{ int .direct }}
  sealed: {{ not (empty .encryptedPassword) }}
{{- end }}
{{- end -}}

{{/* The most connections of one login: its own and those that every Pooler pod may open. */}}
{{- define "databases.connections" -}}
{{- $total := int .database.direct -}}
{{- if .database.pooled -}}
{{- $size := add (int .pooler.parameters.default_pool_size) (int .pooler.parameters.reserve_pool_size) -}}
{{- $total = add $total (mul $size (int .pooler.instances)) -}}
{{- end -}}
{{ $total }}
{{- end -}}

{{/* An egress rule for the object store. It has no fixed addresses; private ones are left out. */}}
{{- define "databases.toObjectStore" -}}
- to:
    - ipBlock:
        cidr: 0.0.0.0/0
        except:
          - 10.0.0.0/8
          - 172.16.0.0/12
          - 192.168.0.0/16
          - 169.254.0.0/16
          - 100.64.0.0/10
  ports:
    - protocol: TCP
      port: 443
{{- end -}}

{{/*
Where the archive is and how it is read: (dict "backup" "keySecret"). `keySecret` is the Secret
with the key that encrypts it, so that a drill can use the key from the escrow.
*/}}
{{- define "databases.objectStore" -}}
configuration:
  destinationPath: s3://{{ required "backup.bucket is required" .backup.bucket }}/
  endpointURL: {{ required "backup.endpoint is required (docs/databases.md)" .backup.endpoint }}
  s3Credentials:
    accessKeyId:
      name: backup-s3
      key: id
    secretAccessKey:
      name: backup-s3
      key: secret
    sseCustomerKey:
      name: {{ .keySecret }}
      key: sse-key
  wal:
    compression: gzip
    maxParallel: 2
  data:
    compression: gzip
    # Else PostgreSQL spreads the checkpoint before a backup over 0.9 x checkpoint_timeout,
    # and every backup waits up to 4.5 minutes. shared_buffers is all that it can write.
    immediateCheckpoint: true
instanceSidecarConfiguration:
  env:
    - name: AWS_DEFAULT_REGION
      value: auto
    # The plugin documents both for stores other than AWS S3.
    - name: AWS_REQUEST_CHECKSUM_CALCULATION
      value: when_required
    - name: AWS_RESPONSE_CHECKSUM_VALIDATION
      value: when_required
  resources:
    {{- toYaml .backup.resources | nindent 4 }}
{{- end -}}
