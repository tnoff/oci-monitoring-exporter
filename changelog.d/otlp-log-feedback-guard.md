Excluded the exporter's own `urllib3` and `opentelemetry` log records from the OTLP log handler, so export logging can no longer feed back into the export queue and stall flush or shutdown.
