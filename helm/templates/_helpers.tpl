{{- define "security-agent.name" -}}
{{ .Release.Name }}
{{- end }}

{{- define "security-agent.fullname" -}}
{{ .Release.Name }}
{{- end }}

{{- define "common.labels" -}}
{{ include "common.appLabels" . }}
{{ include "common.selectorLabels" . }}
helm.sh/chart: {{ include "common.chart" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}



