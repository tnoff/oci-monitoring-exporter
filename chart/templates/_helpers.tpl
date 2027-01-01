{{/* The app's name is its identity: the Component name in the Backstage catalog, the kubernetes-id label, the
     OTEL service.name and every alert's component label. It is deliberately not a value. */}}
{{- define "exporter.name" -}}oci-monitoring-exporter{{- end -}}
