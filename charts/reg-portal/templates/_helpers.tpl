{{- define "reg-portal.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "reg-portal.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "reg-portal.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{ include "reg-portal.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "reg-portal.selectorLabels" -}}
app.kubernetes.io/name: {{ include "reg-portal.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "reg-portal.image" -}}
{{ .Values.image.repository }}:{{ .Values.image.tag | default .Chart.AppVersion }}
{{- end }}

{{- define "reg-portal.pullPolicy" -}}
{{- $tag := .Values.image.tag | default .Chart.AppVersion }}
{{- .Values.image.pullPolicy | default (eq $tag "latest" | ternary "Always" "IfNotPresent") }}
{{- end }}

{{- define "reg-portal.secretName" -}}
{{- .Values.secrets.existingSecret | default (include "reg-portal.fullname" .) }}
{{- end }}

{{- define "reg-portal.claimName" -}}
{{- .Values.persistence.existingClaim | default (printf "%s-data" (include "reg-portal.fullname" .)) }}
{{- end }}

{{- define "reg-portal.liveProbe" -}}
{{- with .Values.liveProbePath }}
httpGet: {path: {{ . | quote }}, port: http}
{{- else }}
tcpSocket: {port: http}
{{- end }}
{{- end }}

{{/* Environment shared by the app and the migrations init container. */}}
{{- define "reg-portal.env" -}}
envFrom:
  - configMapRef:
      name: {{ include "reg-portal.fullname" . }}
  - secretRef:
      name: {{ include "reg-portal.secretName" . }}
{{- with .Values.extraEnv }}
env:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end }}
