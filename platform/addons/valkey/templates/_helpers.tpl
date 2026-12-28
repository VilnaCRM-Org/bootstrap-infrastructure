{{/* Pinned image reference; fails unless the digest is a lowercase sha256. */}}
{{- define "valkey.image" -}}
{{- $image := .Values.image -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" ($image.digest | default "")) -}}
{{- fail "image.digest must match ^sha256:[0-9a-f]{64}$" -}}
{{- end -}}
{{- printf "%s:%s@%s" $image.repository $image.tag $image.digest -}}
{{- end -}}

{{/* The rules between the values, and that two users never share a key. */}}
{{- define "valkey.validate" -}}
{{- if not (has (int .Values.replicas) (list 1 2)) -}}
{{- fail "replicas must be 1 or 2" -}}
{{- end -}}
{{- if ne (eq .Values.clientEnv "test") (hasSuffix "-test" .Values.namespace) -}}
{{- fail (printf "namespace %q does not fit clientEnv %q" .Values.namespace .Values.clientEnv) -}}
{{- end -}}
{{- range $store, $users := .Values.users -}}
{{- $seen := list -}}
{{- $names := dict -}}
{{- range $user := $users -}}
{{- if or (not (regexMatch "^[a-z][a-z0-9-]{2,62}$" $user.name)) (has $user.name (list "platform" "default" "exporter")) -}}
{{- fail (printf "users.%s: bad user name %q" $store $user.name) -}}
{{- end -}}
{{- if hasKey $names $user.name -}}
{{- fail (printf "users.%s: %s is listed twice" $store $user.name) -}}
{{- end -}}
{{- $_ := set $names $user.name true -}}
{{- range $key := required (printf "users.%s: %s has no keys" $store $user.name) $user.keys -}}
{{- if not (regexMatch "^[a-z][a-z0-9_]*[:._]?\\*$|^[a-z][a-z0-9_]{2,}$" $key) -}}
{{- fail (printf "users.%s: %s: %q must be a literal beginning with at most one * at its end" $store $user.name $key) -}}
{{- end -}}
{{- if and (hasSuffix "*" $key) (not (regexMatch "[:._]\\*$" $key)) -}}
{{- fail (printf "users.%s: %s: %q must end in a separator (: . _) before the *" $store $user.name $key) -}}
{{- end -}}
{{- $prefix := trimSuffix "*" $key -}}
{{- range $other := $seen -}}
{{- if and (ne $other.name $user.name) (or (hasPrefix $other.prefix $prefix) (hasPrefix $prefix $other.prefix)) -}}
{{- fail (printf "users.%s: %s of %s overlaps %s of %s" $store $key $user.name $other.key $other.name) -}}
{{- end -}}
{{- end -}}
{{- $seen = append $seen (dict "name" $user.name "key" $key "prefix" $prefix) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
The rights of a service: data commands on its own keys. No command that names keys of
others (SCAN, KEYS, RANDOMKEY, DBSIZE), changes the server, or loads code for all. The
commands of a connection are listed one by one: `CLIENT TRACKING` with BCAST would report
every changed key of every service, whatever the key patterns of the user say.
*/}}
{{- define "valkey.commands" -}}
-@all +@read +@write +hello +auth +ping +echo +quit +reset +select +command +client|id +client|getname +client|setname +client|setinfo +client|reply +client|no-touch +@transaction +@scripting -@admin -@dangerous -scan -randomkey -dbsize -function -script|flush -script|kill +info
{{- end -}}

{{/*
Names the sealed values of `sealed.acl`, which are public. The opened Secret carries it as the
key `_sealed`, so a Job can tell the newest one from the one before without the API server.
*/}}
{{- define "valkey.sealedMark" -}}
{{- if and .Values.gatewayLogin.enabled .Values.sealed.acl -}}
{{- toJson .Values.sealed.acl | sha256sum -}}
{{- end -}}
{{- end -}}

{{- define "valkey.labels" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
{{- end -}}

{{- define "valkey.selector" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}

{{/* The workloads: name, component script, port, number of pods. */}}
{{- define "valkey.workloads" -}}
{{- $replicas := int .Values.replicas -}}
- {name: valkey, script: cache, port: 6379, replicas: {{ $replicas }}}
- {name: valkey-history, script: history, port: 6379, replicas: {{ $replicas }}}
{{- if gt $replicas 1 }}
- {name: valkey-sentinel, script: sentinel, port: 26379, replicas: 3}
{{- end }}
{{- end -}}

{{/* Security context of every container (Pod Security profile restricted). */}}
{{- define "valkey.securityContext" -}}
runAsNonRoot: true
runAsUser: 999
runAsGroup: 1000
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop:
    - ALL
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "valkey.dnsEgress" -}}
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

{{/* The way of the metrics to every server of both stores. */}}
{{- define "valkey.storesEgress" -}}
- to:
    - podSelector:
        matchExpressions:
          - {key: app.kubernetes.io/name, operator: In, values: [valkey, valkey-history]}
  ports:
    - protocol: TCP
      port: 6379
{{- end -}}

{{- define "valkey.clients" -}}
- namespaceSelector:
    matchLabels:
      vilna.io/tier: service
      vilna.io/env: {{ .env }}
  podSelector:
    matchLabels:
      {{ .label }}: "true"
{{- end -}}
