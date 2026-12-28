{{/*
Topics, users and ACLs of the service in Kafka (S7.6). A second Argo CD Application
installs the same chart in the namespace `kafka` or `kafka-test`; there the library
renders only the declaration, the sealed passwords and the Job `provision-<name>-<hash>`. The
script of the Job, the ownership of the names and the admin password belong to the add-on
platform/addons/kafka, and the Job refuses what its ConfigMap kafka-grants does not
allow. The rules here only find a mistake before a release.
*/}}

{{/* Whether this release is the one in the namespace of Kafka. */}}
{{- define "vilna-service.inkafka" -}}
{{- if has .root.Release.Namespace (list "kafka" "kafka-test") -}}true{{- end -}}
{{- end -}}

{{- define "vilna-service.kafkaprefixes" -}}
{{- $own := printf "%s." (trimSuffix "-service" .v.name) -}}
{{- toJson (.v.kafka.topicPrefixes | default (list $own)) -}}
{{- end -}}

{{/* Whether `topic` of the argument belongs to the service. */}}
{{- define "vilna-service.ownstopic" -}}
{{- $topic := .topic -}}
{{- if has $topic .v.kafka.legacyTopics -}}true
{{- else -}}
{{- range $prefix := include "vilna-service.kafkaprefixes" . | fromJsonArray -}}
{{- if hasPrefix $prefix $topic -}}true{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* VS36 to VS42. */}}
{{- define "vilna-service.validatekafka" -}}
{{- $v := .v -}}
{{- $kafka := $v.kafka -}}
{{- if and (include "vilna-service.inkafka" .) (not $kafka.enabled) -}}
{{- fail (printf "vilna-service: the namespace %q belongs to Kafka; only a chart with kafka.enabled may be installed there" .root.Release.Namespace) -}}
{{- end -}}
{{- if $kafka.enabled -}}
{{- if gt (len $v.name) 42 -}}
{{- fail (printf "vilna-service: name %q is too long for the Job provision-<name>-<10 characters>; use at most 42 characters" $v.name) -}}
{{- end -}}
{{- if not $kafka.users -}}
{{- fail "vilna-service: kafka.users is empty; the Job needs at least one user" -}}
{{- end -}}
{{- $topics := dict -}}
{{- range $topic := $kafka.topics -}}
{{- if hasKey $topics $topic.name -}}
{{- fail (printf "vilna-service: kafka.topics: %s is declared twice" $topic.name) -}}
{{- end -}}
{{- $_ := set $topics $topic.name true -}}
{{- if not (include "vilna-service.ownstopic" (dict "v" $v "topic" $topic.name)) -}}
{{- fail (printf "vilna-service: kafka.topics: %s does not begin with a prefix of %s (%s)" $topic.name $v.name (include "vilna-service.kafkaprefixes" $)) -}}
{{- end -}}
{{- if and (not (has $topic.name $kafka.legacyTopics)) (not (regexMatch "^([a-z][a-z0-9-]*\\.){1,6}v[1-9][0-9]*(\\.(retry|dlq))?$" $topic.name)) -}}
{{- fail (printf "vilna-service: kafka.topics: %s must be named <context>.<stream>.v<major>, with .retry or .dlq after it if needed" $topic.name) -}}
{{- end -}}
{{- end -}}
{{- $users := dict -}}
{{- $stems := list $v.name -}}
{{- range $prefix := include "vilna-service.kafkaprefixes" . | fromJsonArray -}}
{{- $stems = append $stems (printf "%s-" (trimSuffix "." $prefix)) -}}
{{- end -}}
{{- range $user := $kafka.users -}}
{{- if hasKey $users $user.name -}}
{{- fail (printf "vilna-service: kafka.users: %s is declared twice" $user.name) -}}
{{- end -}}
{{- $_ := set $users $user.name true -}}
{{- $own := eq $user.name $v.name -}}
{{- range $stem := rest $stems -}}
{{- $own = or $own (hasPrefix $stem $user.name) -}}
{{- end -}}
{{- if not $own -}}
{{- fail (printf "vilna-service: kafka.users: %s does not begin with a prefix of %s" $user.name $v.name) -}}
{{- end -}}
{{- if not (hasKey $kafka.sealedUsers.platform $user.name) -}}
{{- fail (printf "vilna-service: kafka.sealedUsers.platform has no password of %s" $user.name) -}}
{{- end -}}
{{- end -}}
{{- range $acl := $kafka.acls -}}
{{- $what := printf "kafka.acls: %s on %s %s" $acl.user $acl.type $acl.name -}}
{{- if not (hasKey $users $acl.user) -}}
{{- fail (printf "vilna-service: %s: the user is not in kafka.users" $what) -}}
{{- end -}}
{{- $allowed := get (dict "topic" (list "Read" "Write" "Describe" "DescribeConfigs") "group" (list "Read" "Describe") "transactional-id" (list "Write" "Describe") "cluster" (list "Describe" "DescribeConfigs" "IdempotentWrite")) $acl.type -}}
{{- if and (eq $acl.type "topic") (not (include "vilna-service.ownstopic" (dict "v" $v "topic" $acl.name))) -}}
{{- $allowed = list "Read" "Describe" -}}
{{- if eq $acl.pattern "prefixed" -}}
{{- fail (printf "vilna-service: %s: a topic of another service needs the pattern literal" $what) -}}
{{- end -}}
{{- if $kafka.grants -}}
{{- $granted := list -}}
{{- range $grant := $kafka.grants -}}
{{- if and (eq $grant.consumer $acl.user) (eq $grant.topic $acl.name) -}}
{{- $granted = $grant.operations -}}
{{- end -}}
{{- end -}}
{{- range $operation := $acl.operations -}}
{{- if not (has $operation $granted) -}}
{{- fail (printf "vilna-service: %s: platform/addons/kafka/files/grants.yaml does not grant %s" $what $operation) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $operation := $acl.operations -}}
{{- if not (has $operation $allowed) -}}
{{- fail (printf "vilna-service: %s: the operation %s is not allowed, only %s" $what $operation (join ", " $allowed)) -}}
{{- end -}}
{{- end -}}
{{- if and (eq $acl.type "cluster") (ne (printf "%s %s" $acl.name $acl.pattern) "kafka-cluster literal") -}}
{{- fail (printf "vilna-service: %s: the name must be kafka-cluster and the pattern literal" $what) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* The sealed passwords, one key per user. Sealing is strict: name and namespace count. */}}
{{- define "vilna-service.kafkasealedsecret" -}}
apiVersion: bitnami.com/v1alpha1
kind: SealedSecret
metadata:
  name: {{ printf "kafka-user-%s" .v.name | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  encryptedData:
    {{- toYaml .data | nindent 4 }}
  template:
    metadata:
      name: {{ printf "kafka-user-%s" .v.name | quote }}
      namespace: {{ .root.Release.Namespace | quote }}
    type: Opaque
{{- end -}}

{{/* The other half of the pair, in the namespace of the service. */}}
{{- define "vilna-service.kafkausersecret" -}}
{{- if and .v.kafka.enabled .v.kafka.sealedUsers.service -}}
{{- include "vilna-service.kafkasealedsecret" (dict "root" .root "v" .v "data" .v.kafka.sealedUsers.service) -}}
{{- end -}}
{{- end -}}

{{/* One line per topic, user and ACL; provision.sh reads and checks them. */}}
{{- define "vilna-service.kafkadeclaration" -}}
{{- range .v.kafka.topics -}}
{{- $settings := list -}}
{{- range $key, $value := .config -}}
{{- $settings = append $settings (printf "%s=%s" $key $value) -}}
{{- end }}
topic {{ .name }} {{ int .partitions }} {{ join "," $settings | default "-" }}
{{- end -}}
{{- range .v.kafka.users }}
user {{ .name }} {{ int64 .producerByteRate }} {{ int64 .consumerByteRate }}
{{- end -}}
{{- range .v.kafka.acls }}
acl {{ .user }} {{ .type }} {{ .pattern }} {{ .name }} {{ join "," .operations }}
{{- end -}}
{{- end -}}

{{- define "vilna-service.kafkaconfigmap" -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ printf "provision-%s" .v.name | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
data:
  declaration: |
    {{- include "vilna-service.kafkadeclaration" . | trim | nindent 4 }}
{{- end -}}

{{/*
The policy vilna-kafka-tenant admits exactly this Job: change both together. The hook
runs in every sync, after the ConfigMap and the SealedSecret.
*/}}
{{- define "vilna-service.kafkajob" -}}
{{- $spec := include "vilna-service.kafkajobspec" . -}}
apiVersion: batch/v1
kind: Job
metadata:
  name: {{ include "vilna-service.hookname" (dict "root" .root "name" (printf "provision-%s" .v.name) "spec" $spec) | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
  annotations:
    argocd.argoproj.io/hook: Sync
    argocd.argoproj.io/hook-delete-policy: HookSucceeded,BeforeHookCreation
    argocd.argoproj.io/sync-wave: "1"
{{ $spec }}
{{- end -}}

{{- define "vilna-service.kafkajobspec" -}}
spec:
  backoffLimit: 4
  activeDeadlineSeconds: 900
  ttlSecondsAfterFinished: 86400
  template:
    metadata:
      labels:
        app.kubernetes.io/name: kafka-provision
        app.kubernetes.io/part-of: vilnacrm
    spec:
      restartPolicy: Never
      serviceAccountName: kafka-provision
      automountServiceAccountToken: false
      enableServiceLinks: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 1000
        runAsGroup: 1000
        fsGroup: 1000
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: provision
          image: {{ printf "%s@%s" .v.kafka.image.repository .v.kafka.image.digest | quote }}
          imagePullPolicy: IfNotPresent
          command: [/bin/bash, /provision/bin/provision.sh]
          env:
            - name: SERVICE
              value: {{ .v.name | quote }}
          resources:
            requests:
              cpu: 100m
              memory: 256Mi
            limits:
              memory: 512Mi
          securityContext:
            {{- include "vilna-service.containerSecurityContext" . | nindent 12 }}
          volumeMounts:
            - {name: bin, mountPath: /provision/bin, readOnly: true}
            - {name: grants, mountPath: /provision/grants, readOnly: true}
            - {name: declaration, mountPath: /provision/declaration, readOnly: true}
            - {name: users, mountPath: /provision/users, readOnly: true}
            - {name: admin, mountPath: /provision/admin, readOnly: true}
            - {name: tls, mountPath: /provision/tls, readOnly: true}
            - {name: tmp, mountPath: /tmp}
      volumes:
        - name: bin
          configMap: {name: kafka-provision}
        - name: grants
          configMap: {name: kafka-grants}
        - name: declaration
          configMap: {name: {{ printf "provision-%s" .v.name }}}
        - name: users
          secret: {secretName: {{ printf "kafka-user-%s" .v.name }}, defaultMode: 288}
        - name: admin
          secret: {secretName: kafka-admin, defaultMode: 288}
        # Only the public certificate of the CA, never the key of the brokers.
        - name: tls
          secret: {secretName: kafka-tls, defaultMode: 288, items: [{key: ca.crt, path: ca.crt}]}
        - name: tmp
          emptyDir: {medium: Memory, sizeLimit: 16Mi}
{{- end -}}

{{/* Everything of the release in the namespace of Kafka. */}}
{{- define "vilna-service.kafkaall" -}}
{{- $docs := list (include "vilna-service.kafkaconfigmap" .) -}}
{{- $docs = append $docs (include "vilna-service.kafkasealedsecret" (dict "root" .root "v" .v "data" .v.kafka.sealedUsers.platform)) -}}
{{- join "\n---\n" (append $docs (include "vilna-service.kafkajob" .)) -}}
{{- end -}}
