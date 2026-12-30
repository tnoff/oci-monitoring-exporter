"""Tests for config loading + validation."""

import textwrap

import pytest

from src.oci_monitoring_exporter.config import Config, MetricQuery, load_queries


def test_from_env_defaults(monkeypatch):
    for var in (
        "OTLP_ENDPOINT", "OTLP_METRICS_ENABLED", "OTLP_LOGS_ENABLED", "OTLP_TRACES_ENABLED", "METRICS_PORT",
        "METRICS_ADDR", "POLL_INTERVAL_SECONDS", "OCI_CONFIG_FILE", "OCI_PROFILE",
        "OCI_REGION", "OCI_AUTH", "QUERIES_FILE", "THIRD_PARTY_DEBUG_LOGS",
        "OCI_COMPARTMENT_ID",
    ):
        monkeypatch.delenv(var, raising=False)

    cfg = Config.from_env()

    assert cfg.metrics_port == 9090
    assert cfg.metrics_addr == "0.0.0.0"
    assert cfg.poll_interval_seconds == 60
    assert cfg.otlp_endpoint == "http://localhost:4318"
    assert cfg.otlp_metrics_enabled is False
    assert cfg.otlp_traces_enabled is False
    assert cfg.oci_profile == "DEFAULT"
    assert cfg.oci_auth == "api_key"
    # Third-party HTTP debug noise is off by default.
    assert cfg.third_party_debug_logs is False
    # Default queries file doesn't exist in the test env → empty list, no crash.
    assert cfg.queries == []


def test_from_env_overrides(monkeypatch):
    monkeypatch.setenv("METRICS_PORT", "8000")
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "30")
    monkeypatch.setenv("OTLP_METRICS_ENABLED", "TRUE")
    monkeypatch.setenv("OCI_REGION", "us-phoenix-1")
    monkeypatch.setenv("QUERIES_FILE", "/nope.yaml")
    monkeypatch.setenv("THIRD_PARTY_DEBUG_LOGS", "TRUE")

    cfg = Config.from_env()

    assert cfg.metrics_port == 8000
    assert cfg.poll_interval_seconds == 30
    assert cfg.otlp_metrics_enabled is True
    assert cfg.otlp_traces_enabled is False
    assert cfg.oci_region == "us-phoenix-1"
    assert cfg.third_party_debug_logs is True


@pytest.mark.parametrize("port", [0, 70000])
def test_invalid_port_rejected(make_config, port):
    with pytest.raises(ValueError, match="METRICS_PORT"):
        make_config(metrics_port=port)


def test_nonpositive_lookback_rejected():
    with pytest.raises(ValueError, match="lookback_minutes"):
        MetricQuery(compartment_id="ocid", namespace="oci_oke", metric_names=["X"], lookback_minutes=0)


def test_nonpositive_interval_rejected(make_config):
    with pytest.raises(ValueError, match="POLL_INTERVAL_SECONDS"):
        make_config(poll_interval_seconds=0)


def test_metric_query_validation():
    with pytest.raises(ValueError, match="compartment_id"):
        MetricQuery(compartment_id="", namespace="oci_oke", metric_names=["X"])
    with pytest.raises(ValueError, match="namespace"):
        MetricQuery(compartment_id="ocid", namespace="", metric_names=["X"])
    with pytest.raises(ValueError, match="metric_names"):
        MetricQuery(compartment_id="ocid", namespace="oci_oke", metric_names=[])


def test_load_queries_missing_file_returns_empty(tmp_path):
    assert load_queries(str(tmp_path / "absent.yaml")) == []


def test_load_queries_parses_yaml(tmp_path):
    f = tmp_path / "queries.yaml"
    f.write_text(textwrap.dedent("""
        queries:
          - compartment_id: ocid1.compartment.oc1..aaaa
            namespace: oci_computeagent
            metric_names: [CpuUtilization]
          - compartment_id: ocid1.compartment.oc1..bbbb
            namespace: oci_lbaas
            metric_names: [HttpResponses5xx]
            resource_group: web
            statistic: sum
            interval: 5m
            lookback_minutes: 180
    """))

    queries = load_queries(str(f))

    assert len(queries) == 2
    assert queries[0].namespace == "oci_computeagent"
    assert queries[0].resource_group is None
    assert queries[1].resource_group == "web"
    assert queries[1].statistic == "sum"
    assert queries[1].interval == "5m"
    assert queries[0].lookback_minutes == 15
    assert queries[1].lookback_minutes == 180


def test_load_queries_default_compartment_fills_missing_only(tmp_path):
    f = tmp_path / "queries.yaml"
    f.write_text(textwrap.dedent("""
        queries:
          - namespace: oci_computeagent
            metric_names: [CpuUtilization]
          - compartment_id: ocid1.compartment.oc1..own
            namespace: oci_lbaas
            metric_names: [HttpResponses5xx]
    """))

    queries = load_queries(str(f), "ocid1.compartment.oc1..default")

    assert queries[0].compartment_id == "ocid1.compartment.oc1..default"
    assert queries[1].compartment_id == "ocid1.compartment.oc1..own"


def test_load_queries_missing_compartment_without_default_is_rejected(tmp_path):
    f = tmp_path / "queries.yaml"
    f.write_text("queries:\n  - namespace: oci_computeagent\n    metric_names: [CpuUtilization]\n")

    with pytest.raises(ValueError, match="OCI_COMPARTMENT_ID"):
        load_queries(str(f))


def test_from_env_reads_default_compartment(monkeypatch, tmp_path):
    f = tmp_path / "queries.yaml"
    f.write_text("queries:\n  - namespace: oci_oke\n    metric_names: [KubernetesNodeCondition]\n")
    monkeypatch.setenv("QUERIES_FILE", str(f))
    monkeypatch.setenv("OCI_COMPARTMENT_ID", "  ocid1.compartment.oc1..fromenv  ")

    cfg = Config.from_env()

    assert cfg.queries[0].compartment_id == "ocid1.compartment.oc1..fromenv"


def test_load_queries_rejects_non_list(tmp_path):
    f = tmp_path / "queries.yaml"
    f.write_text("queries: not-a-list\n")
    with pytest.raises(ValueError, match="must be a list"):
        load_queries(str(f))


def test_load_queries_empty_file(tmp_path):
    f = tmp_path / "queries.yaml"
    f.write_text("")
    assert load_queries(str(f)) == []


def test_oci_auth_resource_principal_from_env(monkeypatch):
    monkeypatch.setenv("OCI_AUTH", " Resource_Principal ")
    assert Config.from_env().oci_auth == "resource_principal"


def test_oci_auth_empty_falls_back_to_api_key(monkeypatch):
    monkeypatch.setenv("OCI_AUTH", "")
    assert Config.from_env().oci_auth == "api_key"


def test_oci_auth_invalid_rejected(monkeypatch):
    monkeypatch.setenv("OCI_AUTH", "instance_principal")
    with pytest.raises(ValueError, match="OCI_AUTH must be one of api_key, resource_principal"):
        Config.from_env()


@pytest.mark.parametrize(
    ("yaml_text", "match"),
    [
        # A bare string would be iterated character by character at poll time.
        ("queries:\n  - namespace: oci_oke\n    metric_names: CpuUtilization\n", "metric_names"),
        ("queries:\n  - namespace: oci_oke\n    metric_names: [42]\n", "metric_names"),
        # Null statistic / int interval would build invalid MQL (`.None()`, `[5]`).
        ("queries:\n  - namespace: oci_oke\n    metric_names: [X]\n    statistic:\n", "statistic"),
        ("queries:\n  - namespace: oci_oke\n    metric_names: [X]\n    interval: 5\n", "interval"),
        ("queries:\n  - namespace: oci_oke\n    metric_names: [X]\n    resource_group: 5\n", "resource_group"),
        # Null/bool lookback previously raised TypeError / silently became 1.
        ("queries:\n  - namespace: oci_oke\n    metric_names: [X]\n    lookback_minutes:\n", "lookback_minutes"),
        ("queries:\n  - namespace: oci_oke\n    metric_names: [X]\n    lookback_minutes: true\n", "lookback_minutes"),
        # Non-mapping shapes previously raised AttributeError, which main()
        # does not catch as a configuration error.
        ("- namespace: oci_oke\n", "must be a mapping"),
        ("queries:\n  - oci_oke\n", "must be a mapping"),
        # A falsy non-mapping root must not be mistaken for an empty file.
        ("[]\n", "must be a mapping"),
        ("0\n", "must be a mapping"),
        # Syntax errors are configuration errors too, not a yaml traceback.
        ("queries: [unclosed\n", "not valid YAML"),
    ],
)
def test_load_queries_rejects_malformed_entries(tmp_path, yaml_text, match):
    f = tmp_path / "queries.yaml"
    f.write_text(yaml_text)
    with pytest.raises(ValueError, match=match):
        load_queries(str(f), "ocid1.compartment.oc1..default")


@pytest.mark.parametrize("text", ["", "# only a comment\n"])
def test_load_queries_empty_file_is_no_queries(tmp_path, text):
    f = tmp_path / "queries.yaml"
    f.write_text(text)
    assert not load_queries(str(f), "ocid1.compartment.oc1..default")
