{{- define "security-agent.name" -}}
{{ .Release.Name }}
{{- end }}

{{- define "security-agent.fullname" -}}
{{ .Release.Name }}
{{- end }}

