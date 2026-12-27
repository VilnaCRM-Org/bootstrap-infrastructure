{{/*
Workers (S7.5, FR-41): consumers of a queue that serve no request. Each one is a Deployment of
its own with the image of the service. A Service or a canary cannot weigh them, so they roll
with the sync and must understand the messages of the release before and after them.

The number of pods is fixed as long as maxReplicas equals replicas. The HPA is always there,
so that the bound is written down; only with a higher maxReplicas does it own the number.
*/}}
{{- define "vilna-service.workers" -}}
{{- $v := .v -}}
{{- $docs := list -}}
{{- range $worker := $v.workers -}}
{{- $part := merge (dict "name" (printf "%s-%s" $v.name $worker.name) "part" "worker" "egress" $worker.egress "secrets" $worker.envFromSecrets "worker" $worker) $ -}}
{{- $docs = append $docs (include "vilna-service.workerdeployment" $part) -}}
{{- $docs = append $docs (include "vilna-service.workerhpa" $part) -}}
{{- if gt (int (default $worker.replicas $worker.maxReplicas)) 1 -}}
{{- $docs = append $docs (include "vilna-service.workerpdb" $part) -}}
{{- end -}}
{{- end -}}
{{- join "\n---\n" $docs -}}
{{- end -}}

{{- define "vilna-service.workermeta" -}}
name: {{ .name | quote }}
namespace: {{ .root.Release.Namespace | quote }}
labels:
  {{- include "vilna-service.extralabels" . | nindent 2 }}
{{- end -}}

{{- define "vilna-service.workerselector" -}}
app.kubernetes.io/name: {{ .name | quote }}
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
{{- end -}}

{{- define "vilna-service.workerdeployment" -}}
{{- $v := .v -}}
{{- $replicas := int .worker.replicas -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  {{- include "vilna-service.workermeta" . | nindent 2 }}
spec:
  {{- if eq $replicas (int (default $replicas .worker.maxReplicas)) }}
  replicas: {{ $replicas }}
  {{- end }}
  revisionHistoryLimit: {{ int $v.revisionHistoryLimit }}
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxUnavailable: 0
      maxSurge: 1
  selector:
    matchLabels:
      {{- include "vilna-service.workerselector" . | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "vilna-service.extrapodlabels" . | nindent 8 }}
    spec:
      {{- if dig "create" true ($v.serviceAccount | default dict) }}
      serviceAccountName: {{ $v.name | quote }}
      {{- end }}
      terminationGracePeriodSeconds: {{ int (default 60 .worker.terminationGracePeriodSeconds) }}
      {{- include "vilna-service.extrapodspec" . | nindent 6 }}
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: kubernetes.io/hostname
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels:
              {{- include "vilna-service.workerselector" . | nindent 14 }}
          matchLabelKeys:
            - pod-template-hash
      containers:
        - name: worker
          image: {{ printf "%s@%s" $v.image.repository $v.image.digest | quote }}
          imagePullPolicy: IfNotPresent
          command:
            {{- toYaml .worker.command | nindent 12 }}
          {{- with include "vilna-service.extraenv" . | trim }}
          {{- . | nindent 10 }}
          {{- end }}
          resources:
            {{- toYaml .worker.resources | nindent 12 }}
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

{{- define "vilna-service.workerhpa" -}}
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  {{- include "vilna-service.workermeta" . | nindent 2 }}
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {{ .name | quote }}
  minReplicas: {{ int .worker.replicas }}
  maxReplicas: {{ int (default .worker.replicas .worker.maxReplicas) }}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: {{ int .v.autoscaling.targetCPUUtilizationPercentage }}
{{- end -}}

{{- define "vilna-service.workerpdb" -}}
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  {{- include "vilna-service.workermeta" . | nindent 2 }}
spec:
  maxUnavailable: 1
  unhealthyPodEvictionPolicy: AlwaysAllow
  selector:
    matchLabels:
      {{- include "vilna-service.workerselector" . | nindent 6 }}
{{- end -}}
