{{- define "cassian.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "cassian.fullname" -}}
{{- printf "%s-%s" .Release.Name (include "cassian.name" .) | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "cassian.apiLabels" -}}
app.kubernetes.io/name: {{ include "cassian.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: api
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
{{- end }}

{{- define "cassian.controllerLabels" -}}
app.kubernetes.io/name: {{ include "cassian.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: controller
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
{{- end }}
