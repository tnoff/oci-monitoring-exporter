"""Tests for the OCI Monitoring client wrapper."""

import datetime
import logging
from types import SimpleNamespace

import pytest
from opentelemetry.trace import StatusCode

from src.oci_monitoring_exporter import oci_client as oci_client_mod
from src.oci_monitoring_exporter.config import MetricQuery
from src.oci_monitoring_exporter.oci_client import (
    Datapoint,
    OCIMonitoringClient,
    build_mql,
)


def test_build_mql_basic():
    q = MetricQuery(compartment_id="c", namespace="oci_computeagent", metric_names=["X"])
    assert build_mql("CpuUtilization", q) == "CpuUtilization[1m].mean()"


def test_build_mql_with_resource_group_and_stat():
    q = MetricQuery(
        compartment_id="c", namespace="oci_lbaas", metric_names=["X"],
        resource_group="web", statistic="sum", interval="5m",
    )
    assert build_mql("HttpResponses5xx", q) == 'HttpResponses5xx[5m]{resourceGroup = "web"}.sum()'


def _dp(value, minute):
    return SimpleNamespace(
        value=value,
        timestamp=datetime.datetime(2026, 6, 18, 0, minute, tzinfo=datetime.timezone.utc),
    )


class _FakeMonitoringClient:
    """Returns one queued response per summarize_metrics_data call; records queries."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def summarize_metrics_data(self, compartment_id, summarize_metrics_data_details):
        d = summarize_metrics_data_details
        self.calls.append(SimpleNamespace(
            compartment_id=compartment_id, query=d.query, namespace=d.namespace,
            window=d.end_time - d.start_time,
        ))
        data = self._responses.pop(0) if self._responses else []
        return SimpleNamespace(data=data)


def test_summarize_flattens_newest_datapoint(make_config):
    series = [
        SimpleNamespace(
            name="CpuUtilization", namespace="oci_computeagent",
            dimensions={"resourceId": "vm-1", "region": "sjc"},
            aggregated_datapoints=[_dp(10.0, 1), _dp(42.0, 5), _dp(20.0, 3)],
        ),
        SimpleNamespace(
            name="CpuUtilization", namespace="oci_computeagent",
            dimensions={"resourceId": "vm-2", "region": "sjc"},
            aggregated_datapoints=[_dp(7.0, 2)],
        ),
    ]
    fake = _FakeMonitoringClient([series])
    client = OCIMonitoringClient(make_config(), client=fake)
    q = MetricQuery(compartment_id="ocid.c", namespace="oci_computeagent", metric_names=["CPUUtilization"])

    out = client.summarize(q)

    assert {dp.dimensions["resourceId"]: dp.value for dp in out} == {"vm-1": 42.0, "vm-2": 7.0}
    assert out[0].metric_name == "CpuUtilization"  # OCI's returned name, not the queried casing
    assert fake.calls[0].compartment_id == "ocid.c"
    assert fake.calls[0].query == "CPUUtilization[1m].mean()"


def test_summarize_window_follows_query_lookback(make_config):
    fake = _FakeMonitoringClient([[], []])
    client = OCIMonitoringClient(make_config(), client=fake)
    default = MetricQuery(compartment_id="c", namespace="oci_oke", metric_names=["X"])
    wide = MetricQuery(compartment_id="c", namespace="oci_objectstorage", metric_names=["X"], lookback_minutes=180)

    client.summarize(default)
    client.summarize(wide)

    assert [c.window for c in fake.calls] == [datetime.timedelta(minutes=15), datetime.timedelta(minutes=180)]


def test_summarize_iterates_metrics_and_skips_empty_series(make_config):
    s_cpu = [SimpleNamespace(
        name="CpuUtilization", namespace="oci_computeagent",
        dimensions={"resourceId": "vm-1"}, aggregated_datapoints=[_dp(5.0, 1)],
    )]
    s_mem = [
        SimpleNamespace(
            name="MemoryUtilization", namespace="oci_computeagent",
            dimensions={"resourceId": "vm-1"}, aggregated_datapoints=[],  # no data -> skipped
        ),
        SimpleNamespace(
            name="MemoryUtilization", namespace="oci_computeagent",
            dimensions={"resourceId": "vm-2"}, aggregated_datapoints=[_dp(50.0, 2)],
        ),
    ]
    fake = _FakeMonitoringClient([s_cpu, s_mem])
    client = OCIMonitoringClient(make_config(), client=fake)
    q = MetricQuery(
        compartment_id="ocid.c", namespace="oci_computeagent",
        metric_names=["CPUUtilization", "MemoryUtilization"],
    )

    out = client.summarize(q)

    assert [c.query for c in fake.calls] == ["CPUUtilization[1m].mean()", "MemoryUtilization[1m].mean()"]
    assert {dp.value for dp in out} == {5.0, 50.0}  # empty memory series dropped


def test_datapoint_defaults():
    dp = Datapoint(metric_name="CpuUtilization", namespace="oci_computeagent", value=1.5)
    assert dp.dimensions == {}


def test_init_builds_real_client_from_config(make_config, monkeypatch):
    """The non-injected path reads ~/.oci/config and constructs the SDK client."""
    captured = {}

    def fake_from_file(file_location, profile_name):
        captured["file_location"] = file_location
        captured["profile_name"] = profile_name
        return {"region": "placeholder"}

    def fake_monitoring_client(oci_config):
        captured["oci_config"] = oci_config
        return "SDK_CLIENT"

    monkeypatch.setattr(oci_client_mod.oci.config, "from_file", fake_from_file)
    monkeypatch.setattr(oci_client_mod.oci.monitoring, "MonitoringClient", fake_monitoring_client)

    cfg = make_config(oci_config_file="~/.oci/config", oci_profile="san-jose", oci_region="us-sanjose-1")
    client = OCIMonitoringClient(cfg)

    assert client._client == "SDK_CLIENT"
    assert captured["profile_name"] == "san-jose"
    # Region override from config is applied over the profile's region.
    assert captured["oci_config"]["region"] == "us-sanjose-1"
    # ~ is expanded before handing the path to the SDK.
    assert "~" not in captured["file_location"]


def test_api_key_mode_logs_and_does_not_use_signer(make_config, monkeypatch, caplog):
    def no_signer():
        raise AssertionError("signer must not be used in api_key mode")

    monkeypatch.setattr(oci_client_mod.oci.auth.signers, "get_resource_principals_signer", no_signer)
    monkeypatch.setattr(oci_client_mod.oci.config, "from_file", lambda **_: {"region": "x"})
    monkeypatch.setattr(oci_client_mod.oci.monitoring, "MonitoringClient", lambda cfg: "SDK_CLIENT")
    with caplog.at_level(logging.INFO):
        client = OCIMonitoringClient(make_config(oci_auth="api_key"))
    assert client._client == "SDK_CLIENT"
    assert "OCI auth mode: api_key" in caplog.text


class _RPSpy:
    """Stands in for the SDK: counts signer builds, records client construction."""

    def __init__(self, monkeypatch, fail_signer_times=0, responses=()):
        self.signer_calls = 0
        self.client_kwargs = []
        self.fail_signer_times = fail_signer_times
        self.fake = _FakeMonitoringClient(list(responses))
        self.signer = object()
        monkeypatch.setattr(oci_client_mod.oci.auth.signers, "get_resource_principals_signer", self._signer)
        monkeypatch.setattr(oci_client_mod.oci.monitoring, "MonitoringClient", self._client)
        monkeypatch.setattr(
            oci_client_mod.oci.config, "from_file",
            lambda **_: pytest.fail("OCI_CONFIG_FILE must not be read in resource_principal mode"),
        )

    def _signer(self):
        self.signer_calls += 1
        if self.signer_calls <= self.fail_signer_times:
            raise FileNotFoundError("/var/run/rpst/token")
        return self.signer

    def _client(self, **kwargs):
        self.client_kwargs.append(kwargs)
        return self.fake


def _series(value):
    return [SimpleNamespace(
        name="CpuUtilization", namespace="oci_computeagent",
        dimensions={"resourceId": "vm-1"}, aggregated_datapoints=[_dp(value, 1)],
    )]


def test_resource_principal_passes_signer_and_region(make_config, monkeypatch, caplog):
    spy = _RPSpy(monkeypatch)
    with caplog.at_level(logging.INFO):
        OCIMonitoringClient(make_config(oci_auth="resource_principal", oci_region="us-sanjose-1"))
    assert spy.client_kwargs == [{"config": {"region": "us-sanjose-1"}, "signer": spy.signer}]
    assert "OCI auth mode: resource_principal" in caplog.text


def test_resource_principal_without_region_uses_empty_config(make_config, monkeypatch):
    spy = _RPSpy(monkeypatch)
    OCIMonitoringClient(make_config(oci_auth="resource_principal", oci_region=""))
    assert spy.client_kwargs == [{"config": {}, "signer": spy.signer}]


def test_resource_principal_signer_built_once_across_polls(make_config, monkeypatch, sample_query):
    spy = _RPSpy(monkeypatch, responses=[_series(1.0), _series(2.0), _series(3.0)])
    client = OCIMonitoringClient(make_config(oci_auth="resource_principal"))
    q = MetricQuery(compartment_id="c", namespace="oci_computeagent", metric_names=["CPUUtilization"])
    for _ in range(3):
        client.summarize(q)
    assert spy.signer_calls == 1
    assert len(spy.client_kwargs) == 1
    assert len(spy.fake.calls) == 3


def test_resource_principal_missing_files_at_startup_retried(make_config, monkeypatch, caplog):
    spy = _RPSpy(monkeypatch, fail_signer_times=2, responses=[_series(5.0)])
    with caplog.at_level(logging.WARNING):
        client = OCIMonitoringClient(make_config(oci_auth="resource_principal"))  # must not raise
    assert "not ready" in caplog.text
    assert "FileNotFoundError" in caplog.text
    q = MetricQuery(compartment_id="c", namespace="oci_computeagent", metric_names=["CPUUtilization"])

    with pytest.raises(FileNotFoundError):  # poll 1: still missing; Exporter.poll logs + counts it
        client.summarize(q)
    out = client.summarize(q)  # poll 2: sidecar has written the files
    assert [dp.value for dp in out] == [5.0]
    client.summarize(q)  # poll 3: reuses the signer
    assert spy.signer_calls == 3
    assert len(spy.client_kwargs) == 1


def test_resource_principal_logs_no_secrets(make_config, monkeypatch, tmp_path, caplog):
    token = tmp_path / "token"
    pem = tmp_path / "key.pem"
    token.write_text("SECRET-TOKEN-CONTENT")
    pem.write_text("SECRET-PEM-CONTENT")
    _RPSpy(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        OCIMonitoringClient(make_config(oci_auth="resource_principal"))
    assert "SECRET" not in caplog.text


def test_the_oci_call_span_is_ok_on_success_and_error_when_the_call_raises(make_config, finished_spans):
    q = MetricQuery(compartment_id="ocid.c", namespace="oci_computeagent", metric_names=["CPUUtilization"])
    OCIMonitoringClient(make_config(), client=_FakeMonitoringClient([[]])).summarize(q)

    class _Failing:
        def summarize_metrics_data(self, compartment_id, summarize_metrics_data_details):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        OCIMonitoringClient(make_config(), client=_Failing()).summarize(q)

    statuses = [span.status.status_code for span in finished_spans()]
    assert statuses == [StatusCode.OK, StatusCode.ERROR]
