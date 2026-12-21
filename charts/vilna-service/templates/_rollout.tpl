{{/*
One probe. Receives a dict with "p" (the probe values). Only an HTTP GET on a
named port of this container can be expressed; the schema rejects the rest.
*/}}
{{- define "vilna-service.probe" -}}
httpGet:
  path: {{ .p.path | quote }}
  port: {{ .p.port | quote }}
periodSeconds: {{ int .p.periodSeconds }}
timeoutSeconds: {{ int .p.timeoutSeconds }}
failureThreshold: {{ int .p.failureThreshold }}
{{- if hasKey .p "initialDelaySeconds" }}
initialDelaySeconds: {{ int .p.initialDelaySeconds }}
{{- end }}
{{- if hasKey .p "successThreshold" }}
successThreshold: {{ int .p.successThreshold }}
{{- end }}
{{- end -}}

{{- define "vilna-service.rollout" -}}
{{- $v := .v -}}
{{- $sa := $v.serviceAccount | default dict -}}
apiVersion: argoproj.io/v1alpha1
kind: Rollout
metadata:
  name: {{ include "vilna-service.name" . | quote }}
  namespace: {{ .root.Release.Namespace | quote }}
  labels:
    {{- include "vilna-service.labels" . | nindent 4 }}
spec:
  {{- if not $v.autoscaling.enabled }}
  replicas: {{ int $v.replicas }}
  {{- end }}
  revisionHistoryLimit: {{ int $v.revisionHistoryLimit }}
  selector:
    matchLabels:
      {{- include "vilna-service.selectorLabels" . | nindent 6 }}
  strategy:
    canary:
      maxUnavailable: 0
      maxSurge: {{ int $v.canary.maxSurge }}
      {{- with $v.canary.analysis }}
      analysis:
        {{- toYaml . | nindent 8 }}
      {{- end }}
      steps:
        {{- toYaml $v.canary.steps | nindent 8 }}
  template:
    metadata:
      labels:
        {{- include "vilna-service.podLabels" . | nindent 8 }}
      annotations:
        vilna.io/drain-seconds: {{ int $v.drainSeconds | quote }}
        {{- if $v.config }}
        checksum/config: {{ toJson $v.config | sha256sum | quote }}
        {{- end }}
    spec:
      {{- if dig "create" true $sa }}
      serviceAccountName: {{ include "vilna-service.name" . | quote }}
      {{- end }}
      {{- with $v.priorityClassName }}
      priorityClassName: {{ . | quote }}
      {{- end }}
      automountServiceAccountToken: false
      enableServiceLinks: false
      terminationGracePeriodSeconds: {{ int $v.terminationGracePeriodSeconds }}
      securityContext:
        runAsNonRoot: true
        seccompProfile:
          type: RuntimeDefault
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: kubernetes.io/hostname
          whenUnsatisfiable: {{ $v.topologySpread.whenUnsatisfiable | quote }}
          nodeTaintsPolicy: Honor
          labelSelector:
            matchLabels:
              {{- include "vilna-service.selectorLabels" . | nindent 14 }}
          matchLabelKeys:
            - rollouts-pod-template-hash
      containers:
        - name: {{ include "vilna-service.name" . | quote }}
          image: {{ printf "%s@%s" $v.image.repository $v.image.digest | quote }}
          imagePullPolicy: IfNotPresent
          ports:
            {{- range $p := $v.ports }}
            - name: {{ $p.name | quote }}
              containerPort: {{ int (default $p.port $p.containerPort) }}
              protocol: {{ default "TCP" $p.protocol | quote }}
            {{- end }}
            {{- if $v.metrics.enabled }}
            - name: {{ $v.metrics.name | quote }}
              containerPort: {{ int $v.metrics.port }}
              protocol: TCP
            {{- end }}
          {{- if $v.config }}
          envFrom:
            - configMapRef:
                name: {{ include "vilna-service.name" . | quote }}
          {{- end }}
          startupProbe:
            {{- include "vilna-service.probe" (dict "p" $v.probes.startup) | nindent 12 }}
          readinessProbe:
            {{- include "vilna-service.probe" (dict "p" $v.probes.readiness) | nindent 12 }}
          livenessProbe:
            {{- include "vilna-service.probe" (dict "p" $v.probes.liveness) | nindent 12 }}
          lifecycle:
            preStop:
              {{- if $v.lifecycle.preStop.exec }}
              exec:
                command:
                  {{- toYaml $v.lifecycle.preStop.exec.command | nindent 18 }}
              {{- else }}
              sleep:
                seconds: {{ int $v.lifecycle.preStop.seconds }}
              {{- end }}
          resources:
            {{- toYaml $v.resources | nindent 12 }}
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            runAsNonRoot: true
            capabilities:
              drop:
                - ALL
          volumeMounts:
            - name: tmp
              mountPath: /tmp
      volumes:
        - name: tmp
          emptyDir:
            sizeLimit: 64Mi
{{- end -}}
