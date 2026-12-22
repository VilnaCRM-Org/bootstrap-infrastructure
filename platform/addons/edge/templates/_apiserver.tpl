{{/*
Egress rules of an add-on that calls the Kubernetes API: kube-dns and the API
server endpoints of the environment (apiServer.cidrs), nothing else. The same file
is in every such add-on; a unit test keeps the copies and the addresses in step.
k3s kube-router filters after kube-proxy has translated the Service address, so
the rule names the endpoints (the advertise-address of each server, port 6443).
*/}}
{{- define "platform.apiServerEgress" -}}
{{- $cidrs := .Values.apiServer.cidrs -}}
{{- if not $cidrs -}}
{{- fail "apiServer.cidrs must list the API server endpoints" -}}
{{- end -}}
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
- to:
    {{- range $cidrs }}
    {{- if not (regexMatch "^[0-9]{1,3}([.][0-9]{1,3}){3}/(1[2-9]|2[0-9]|3[0-2])$" .) }}
    {{- fail (printf "apiServer.cidrs entry %q must be an IPv4 range of /12 or smaller" .) }}
    {{- end }}
    - ipBlock:
        cidr: {{ . }}
    {{- end }}
  ports:
    - protocol: TCP
      port: 6443
{{- end -}}
