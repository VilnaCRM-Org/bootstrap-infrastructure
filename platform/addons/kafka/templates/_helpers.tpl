{{/* Pinned image reference; fails unless the digest is a lowercase sha256. */}}
{{- define "kafka.pinned" -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" (.digest | default "")) -}}
{{- fail "image.digest must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" .repository .tag .digest -}}
{{- end -}}

{{/* The image of the brokers. */}}
{{- define "kafka.image" -}}
{{- $image := .Values.image -}}
{{- if contains "kafka-native" $image.repository -}}
{{- fail "image.repository: apache/kafka-native is for local experiments only; use apache/kafka" -}}
{{- end -}}
{{- include "kafka.pinned" $image -}}
{{- end -}}

{{/* The rules between the values. Every template calls it first. */}}
{{- define "kafka.validate" -}}
{{- if not (has (int .Values.replicas) (list 1 3)) -}}
{{- fail "replicas must be 1 or 3" -}}
{{- end -}}
{{- if not (regexMatch "^[A-Za-z0-9_-]{22}$" .Values.clusterId) -}}
{{- fail "clusterId must be 22 characters of base64url (kafka-storage.sh random-uuid)" -}}
{{- end -}}
{{- if ne (eq .Values.clientEnv "test") (hasSuffix "-test" .Values.namespace) -}}
{{- fail (printf "namespace %q does not fit clientEnv %q" .Values.namespace .Values.clientEnv) -}}
{{- end -}}
{{- if .Values.connectS3Sink.enabled -}}
{{- fail "connectS3Sink.enabled: no image with an S3 connector is reviewed yet (docs/kafka.md)" -}}
{{- end -}}
{{- end -}}

{{- define "kafka.labels" -}}
app.kubernetes.io/name: kafka
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "kafka.selector" -}}
app.kubernetes.io/name: kafka
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "kafka.exporterSelector" -}}
app.kubernetes.io/name: kafka-exporter
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "kafka.exporterUserSelector" -}}
app.kubernetes.io/name: kafka-exporter-user
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/*
The ownership file as lines that the provision script reads:
  topic-prefix|topic|user|group-prefix|transactional-prefix <service> <name>
  grant <consumer> <topic> <operations> <group>
*/}}
{{- define "kafka.grants" -}}
{{- $file := .Files.Get "files/grants.yaml" | fromYaml -}}
{{- $kinds := dict "topicPrefixes" "topic-prefix" "topics" "topic" "users" "user" "groupPrefixes" "group-prefix" "transactionalPrefixes" "transactional-prefix" -}}
{{- $prefixes := dict "topicPrefixes" true "topics" false "users" false "groupPrefixes" true "transactionalPrefixes" true -}}
{{- $seen := dict -}}
{{- range $service, $owned := $file.owners -}}
{{- range $key, $names := $owned -}}
{{- if not (hasKey $kinds $key) -}}
{{- fail (printf "grants.yaml: owners.%s.%s is not a known key" $service $key) -}}
{{- end -}}
{{- $scope := ternary "topic" (get $kinds $key | trimSuffix "-prefix") (hasPrefix "topic" $key) -}}
{{- range $name := $names -}}
{{- if not (regexMatch "^[a-z][a-z0-9.-]{2,99}$" $name) -}}
{{- fail (printf "grants.yaml: owners.%s.%s: bad name %q" $service $key $name) -}}
{{- end -}}
{{- if and (eq $key "users") (has $name (list "admin" "kafka-exporter")) -}}
{{- fail (printf "grants.yaml: owners.%s.users: %s belongs to the platform" $service $name) -}}
{{- end -}}
{{- range $id, $other := $seen -}}
{{- if and (eq $other.scope $scope) (ne $other.service $service) -}}
{{- if or (eq $other.name $name) (and $other.prefix (hasPrefix $other.name $name)) (and (get $prefixes $key) (hasPrefix $name $other.name)) -}}
{{- fail (printf "grants.yaml: %s of %s overlaps %s of %s" $name $service $other.name $other.service) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $_ := set $seen (printf "%s/%s/%s" $scope $service $name) (dict "scope" $scope "service" $service "name" $name "prefix" (get $prefixes $key)) }}
{{ get $kinds $key }} {{ $service }} {{ $name }}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $grant := $file.grants -}}
{{- range $operation := $grant.operations -}}
{{- if not (has $operation (list "Read" "Describe")) -}}
{{- fail (printf "grants.yaml: %s on %s: only Read and Describe can be granted, not %s" $grant.consumer $grant.topic $operation) -}}
{{- end -}}
{{- end -}}
{{- range $field := list $grant.consumer $grant.topic $grant.group -}}
{{- if not (regexMatch "^[a-z][a-z0-9.-]{2,99}$" ($field | default "")) -}}
{{- fail (printf "grants.yaml: bad name %q in a grant" ($field | default "")) -}}
{{- end -}}
{{- end }}
grant {{ $grant.consumer }} {{ $grant.topic }} {{ join "," $grant.operations }} {{ $grant.group }}
{{- end -}}
{{- end -}}

{{/* Security context of every container (Pod Security profile restricted). */}}
{{- define "kafka.securityContext" -}}
runAsNonRoot: true
runAsUser: 1000
runAsGroup: 1000
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop:
    - ALL
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "kafka.dnsEgress" -}}
- to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system
      podSelector:
        matchLabels:
          k8s-app: kube-dns
  ports:
    - protocol: UDP
      port: 53
    - protocol: TCP
      port: 53
{{- end -}}
