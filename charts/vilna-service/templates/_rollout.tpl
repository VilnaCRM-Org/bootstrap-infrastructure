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

{{/*
Container security context shared by the main and the runtime-config init
container.
*/}}
{{- define "vilna-service.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
runAsNonRoot: true
capabilities:
  drop:
    - ALL
{{- end -}}

{{/*
The runtime-config init container (D1, D2, D3): the main image and digest, the
chart-owned RUNTIME_CONFIG_TARGET_DIR first, then runtimeConfig.env by key.
It writes into the runtime-config emptyDir; the root filesystem stays
read-only.
*/}}
{{- define "vilna-service.runtimeConfigContainer" -}}
{{- $v := .v -}}
{{- $rc := $v.runtimeConfig -}}
- name: runtime-config
  image: {{ printf "%s@%s" $v.image.repository $v.image.digest | quote }}
  imagePullPolicy: IfNotPresent
  command:
    {{- range $arg := $rc.command }}
    - {{ $arg | quote }}
    {{- end }}
  env:
    - name: RUNTIME_CONFIG_TARGET_DIR
      value: {{ $rc.mountPath | quote }}
    {{- range $key, $value := $rc.env }}
    - name: {{ $key | quote }}
      value: {{ $value | quote }}
    {{- end }}
  {{- if $v.config }}
  envFrom:
    - configMapRef:
        name: {{ include "vilna-service.name" . | quote }}
  {{- end }}
  resources:
    {{- toYaml $rc.resources | nindent 4 }}
  securityContext:
    {{- include "vilna-service.containerSecurityContext" . | nindent 4 }}
  volumeMounts:
    - name: runtime-config
      mountPath: {{ $rc.mountPath | quote }}
    - name: tmp
      mountPath: /tmp
{{- end -}}

{{- define "vilna-service.rollout" -}}
{{- $v := .v -}}
{{- $rc := $v.runtimeConfig -}}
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
  {{- $fast := int $v.canary.fastRollbackMinutes }}
  {{- if $fast }}
  # rollbackWindow only compares the ages of ReplicaSets, so a version that was never
  # stable would pass too while its ReplicaSet exists. History 0 deletes it as soon as
  # it has no pods.
  revisionHistoryLimit: 0
  rollbackWindow:
    revisions: 1
  {{- else }}
  revisionHistoryLimit: {{ int $v.revisionHistoryLimit }}
  {{- end }}
  selector:
    matchLabels:
      {{- include "vilna-service.selectorLabels" . | nindent 6 }}
  strategy:
    canary:
      maxUnavailable: 0
      maxSurge: {{ int $v.canary.maxSurge }}
      {{- if $fast }}
      scaleDownDelaySeconds: {{ mul $fast 60 }}
      # Only the newest of the old versions keeps its pods.
      scaleDownDelayRevisionLimit: 1
      {{- end }}
      {{- if $v.canary.trafficRouting.enabled }}
      stableService: {{ include "vilna-service.name" . | quote }}
      canaryService: {{ include "vilna-service.canaryname" . | quote }}
      trafficRouting:
        plugins:
          argoproj-labs/gatewayAPI:
            {{- if $v.syntheticLoad.enabled }}
            httpRoutes:
              - name: {{ include "vilna-service.name" . | quote }}
              - name: {{ printf "%s-synthetic" $v.name | quote }}
            {{- else }}
            httpRoute: {{ include "vilna-service.name" . | quote }}
            {{- end }}
            namespace: {{ .root.Release.Namespace | quote }}
      {{- end }}
      {{- $background := $v.canary.analysis }}
      {{- if $v.syntheticLoad.enabled }}
      {{- $background = deepCopy ($background | default dict) }}
      {{- $_ := set $background "templates" (append ($background.templates | default list) (dict "templateName" "synthetic-load")) }}
      {{- end }}
      {{- with $background }}
      analysis:
        {{- include "vilna-service.analysisref" (dict "v" $v "ref" .) | nindent 8 }}
      {{- end }}
      steps:
        {{- $steps := $v.canary.steps }}
        {{- if $v.canary.shadow.enabled }}
        {{- $steps = include "vilna-service.shadowsteps" . | fromJsonArray }}
        {{- end }}
        {{- range $step := $steps }}
        {{- if $step.analysis }}
        - analysis:
            {{- include "vilna-service.analysisref" (dict "v" $v "ref" $step.analysis) | nindent 12 }}
        {{- else }}
        {{- toYaml (list $step) | nindent 8 }}
        {{- end }}
        {{- end }}
        {{- if $v.routeRegister.enabled }}
        {{- include "vilna-service.routesteps" . | nindent 8 }}
        {{- end }}
  template:
    metadata:
      labels:
        {{- include "vilna-service.podLabels" . | nindent 8 }}
      annotations:
        vilna.io/drain-seconds: {{ int $v.drainSeconds | quote }}
        {{- if $v.config }}
        checksum/config: {{ toJson $v.config | sha256sum | quote }}
        {{- end }}
        {{- if $v.routeRegister.enabled }}
        # A change of the routes alone must also run the canary, which registers them.
        checksum/routes: {{ toJson $v.routeRegister.routes | sha256sum | quote }}
        {{- end }}
    spec:
      {{- if dig "create" true $sa }}
      serviceAccountName: {{ include "vilna-service.name" . | quote }}
      {{- end }}
      {{- with $v.priorityClassName }}
      priorityClassName: {{ . | quote }}
      {{- end }}
      automountServiceAccountToken: {{ $v.peerDiscovery.enabled | default false }}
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
      {{- if $rc.enabled }}
      initContainers:
        {{- include "vilna-service.runtimeConfigContainer" . | nindent 8 }}
      {{- end }}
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
          {{- if $v.canary.shadow.enabled }}
          env:
            # So that the service can show in an answer which version sent it.
            - name: VILNA_IMAGE_DIGEST
              value: {{ $v.image.digest | quote }}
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
            {{- include "vilna-service.containerSecurityContext" . | nindent 12 }}
          volumeMounts:
            - name: tmp
              mountPath: /tmp
            {{- if $rc.enabled }}
            - name: runtime-config
              mountPath: {{ $rc.mountPath | quote }}
              readOnly: true
            {{- end }}
            {{- range $file := $v.configFiles }}
            - name: config-files
              mountPath: {{ $file.mountPath | quote }}
              subPath: {{ $file.key | quote }}
              readOnly: true
            {{- end }}
      volumes:
        - name: tmp
          emptyDir:
            sizeLimit: 64Mi
        {{- if $rc.enabled }}
        - name: runtime-config
          emptyDir:
            sizeLimit: {{ $rc.sizeLimit | quote }}
        {{- end }}
        {{- if $v.configFiles }}
        {{- $keys := dict }}
        {{- range $file := $v.configFiles }}
        {{- $_ := set $keys $file.key true }}
        {{- end }}
        - name: config-files
          configMap:
            name: {{ include "vilna-service.name" . | quote }}
            defaultMode: 292 # 0444
            items:
              {{- range $key := keys $keys | sortAlpha }}
              - key: {{ $key | quote }}
                path: {{ $key | quote }}
              {{- end }}
        {{- end }}
{{- end -}}
