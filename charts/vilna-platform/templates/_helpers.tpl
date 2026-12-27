{{/*
All images in the values of one component that do not come from the mirror. An image is a
`repository` beside a tag or digest, or a text such as host/name:tag@sha256:... Argument: a
list of the node and the registry with a slash at the end. A name without a host is skipped:
upstream charts have such defaults for parts that are off, and CI checks the render itself.
*/}}
{{- define "vilna-platform.unmirrored" -}}
{{- $node := index . 0 }}
{{- $registry := index . 1 }}
{{- if kindIs "map" $node }}
{{- $repository := get $node "repository" }}
{{- if and (kindIs "string" $repository) $repository (or (get $node "tag") (get $node "digest")) }}
{{- $image := $repository }}
{{- with get $node "registry" }}{{ $image = printf "%s/%s" . $repository }}{{ end }}
{{- if and (contains "/" $image) (not (hasPrefix $registry $image)) }}{{ $image }} {{ end }}
{{- end }}
{{- range $key, $value := $node }}{{ include "vilna-platform.unmirrored" (list $value $registry) }}{{ end }}
{{- else if kindIs "slice" $node }}
{{- range $node }}{{ include "vilna-platform.unmirrored" (list . $registry) }}{{ end }}
{{- else if kindIs "string" $node }}
{{- if and (regexMatch "^[a-z0-9][^\\s]*/[^\\s]*@sha256:[0-9a-f]{64}$" $node) (not (hasPrefix $registry $node)) }}{{ $node }} {{ end }}
{{- end }}
{{- end }}
