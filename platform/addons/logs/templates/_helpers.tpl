{{- define "logs.validate" -}}
{{- if ne .Release.Namespace "logs" -}}
{{- fail "the alerts name the namespace logs" -}}
{{- end -}}
{{- if not (regexMatch "^[1-7]d$" (toString .Values.store.retention)) -}}
{{- fail "store.retention must be 1d to 7d: a longer copy belongs in the archive" -}}
{{- end -}}
{{- if and .Values.archive.enabled (not (regexMatch "^https://[0-9a-f]{32}[.]r2[.]cloudflarestorage[.]com$" .Values.archive.endpoint)) -}}
{{- fail "archive.endpoint must be https://<account id>.r2.cloudflarestorage.com" -}}
{{- end -}}
{{- if and .Values.gateway.enabled .Values.proxy.enabled -}}
{{- fail "gateway.enabled opens the store without a login and must stay off next to the proxy" -}}
{{- end -}}
{{- if and .Values.proxy.enabled (not (has .Values.proxy.namespace (list "api-gateway" "api-gateway-test"))) -}}
{{- fail "proxy.namespace must be api-gateway or api-gateway-test" -}}
{{- end -}}
{{- end -}}

{{- define "logs.storeLabels" -}}
app.kubernetes.io/name: victoria-logs
app.kubernetes.io/instance: logs
{{- end -}}

{{- define "logs.collectorLabels" -}}
app.kubernetes.io/name: vector
app.kubernetes.io/instance: logs
{{- end -}}

{{/* The collector of the metrics (add-on observability), as a NetworkPolicy peer. */}}
{{- define "logs.scraper" -}}
- namespaceSelector:
    matchLabels:
      kubernetes.io/metadata.name: observability
  podSelector:
    matchLabels:
      app.kubernetes.io/name: vmagent
      app.kubernetes.io/instance: metrics
      managed-by: vm-operator
{{- end -}}

{{/* The configuration of the archive with its address and bucket. */}}
{{- define "logs.archiveConfig" -}}
{{- .Files.Get "files/archive.yaml" | replace "${ARCHIVE_ENDPOINT}" .Values.archive.endpoint | replace "${ARCHIVE_BUCKET}" .Values.archive.bucket -}}
{{- end -}}

{{- define "logs.image" -}}
{{ required "an image needs a repository" .repository }}:{{ required "an image needs a tag" .tag }}@{{ required "an image needs a digest" .digest }}
{{- end -}}

{{- define "logs.blocksLabels" -}}
app.kubernetes.io/name: edge-blocks
app.kubernetes.io/instance: logs
{{- end -}}

{{/* The configuration of the pod edge-blocks with the zone. */}}
{{- define "logs.blocksConfig" -}}
{{- .Files.Get "files/blocks.yaml" | replace "${ZONE_ID}" .Values.blocks.zoneId -}}
{{- end -}}

{{- define "logs.proxyLabels" -}}
app.kubernetes.io/name: victoria-logs-gateway
app.kubernetes.io/instance: logs
{{- end -}}

{{- define "logs.readerLabels" -}}
app.kubernetes.io/name: victoria-logs-reader
app.kubernetes.io/instance: logs
{{- end -}}

{{/* The configuration of the proxy with the namespace whose lines it shows. */}}
{{- define "logs.proxyConfig" -}}
{{- .Files.Get "files/proxy.yaml" | replace "${NAMESPACE}" .Values.proxy.namespace -}}
{{- end -}}

{{- define "logs.dns" -}}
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

{{- define "logs.internet" -}}
# Cloudflare has no fixed address. Private ranges and link-local stay closed.
- to:
    - ipBlock:
        cidr: 0.0.0.0/0
        except: [10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16]
  ports:
    - protocol: TCP
      port: 443
{{- end -}}
