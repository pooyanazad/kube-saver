import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from kube_saver.analyzers.resource_waste import analyze_resource_waste
from kube_saver.cli import cli
from kube_saver.collectors import k8s_client
from kube_saver.config import KubeSaverConfig
from kube_saver.history import RETENTION, History, distribution, record
from kube_saver.models.core import ActualUsage, MetricSource, NamespaceInfo, ScanResult
from kube_saver.pricing import PricingEngine
from tests.test_cli_analysis import (
    _FakeClient,
    _install_fakes,
    _MeasuredRuntime,
    _pod,
    _UnavailableRuntime,
)

NOW = 1_800_000_000
DAY = 86400
MIB = 1024**2


def snapshot(*readings, at=NOW):
    pods = []
    for i, cpu in enumerate(readings):
        pod = _pod()
        pod.name = f"api-{i}"
        if cpu is not None:
            pod.actual = ActualUsage(
                cpu_millicores=cpu,
                memory_bytes=200 * MIB,
                source=MetricSource.METRICS_SERVER,
                observed_at=datetime.fromtimestamp(at, timezone.utc).replace(
                    tzinfo=None
                ),
            )
        pods.append(pod)
    return analyze_resource_waste([NamespaceInfo("prod")], pods, True)


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setattr("kube_saver.history.time.time", lambda: NOW)
    monkeypatch.setattr(
        _FakeClient, "history_key", lambda self: "primary", raising=False
    )
    return tmp_path / "usage.db"


def populate(path, peak=400, count=24, window=DAY):
    for i in range(count):
        at = NOW - (i + 0.5) * window / count
        record(path, "primary", snapshot(100, peak if i == 10 else 150, at=at), NOW)


def analyze(history, live, cluster="primary"):
    return history.analyze(
        cluster, live, PricingEngine(), KubeSaverConfig(protected_namespaces=[])
    )


def test_nearest_rank_percentiles():
    stats = distribution(list(range(100, 0, -1)))
    assert (stats.average, stats.p95, stats.p99, stats.peak) == (50.5, 95, 99, 100)


def test_one_sample_per_timestamp_and_retention(database):
    record(database, "other", snapshot(90, at=NOW - RETENTION - 1), NOW - RETENTION - 1)
    record(database, "primary", snapshot(400, 100), NOW)
    record(database, "primary", snapshot(300, 200), NOW)
    assert record(database, "primary", snapshot(300, None, at=NOW - 1), NOW) == 0
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT cluster, cpu FROM samples").fetchall() == [
            ("primary", 400)
        ]


def test_peak_in_one_replica_raises_suggestion_without_changing_live_totals(database):
    populate(database)
    history = History(database, DAY)
    live = snapshot(100, 120)
    recs = analyze(history, live)
    cpu = next(r for r in recs if r.resource_type == "cpu-request")
    assert cpu.suggested_value == "600m"
    assert cpu.confidence == "medium"
    assert cpu.estimated_savings == PricingEngine().cost_from_resources(800, 0)
    assert live.total_cpu_waste_millicores == 1780
    assert live.namespaces[0].pod_waste[0].pod.actual.cpu_millicores == 100
    stats = history.workloads[0]
    assert stats.samples == 24
    assert stats.span_seconds == 23 * 3600
    assert stats.cpu_millicores.p95 == 150
    assert stats.cpu_millicores.p99 == 400
    assert stats.memory_bytes.peak == 200 * MIB


def test_current_and_historical_spikes_block_cpu_reductions(database):
    populate(database, peak=970, count=120)
    history = History(database, DAY)
    recs = analyze(history, snapshot(80))
    assert [(r.resource_type, r.confidence) for r in recs] == [
        ("memory-request", "high")
    ]
    assert analyze(history, snapshot(100, None)) == []
    live = snapshot(100)
    live.namespaces[0].pod_waste[0].pod.actual.memory_bytes = 900 * MIB
    assert analyze(history, live) == []


@pytest.mark.parametrize(
    "count,window,cluster",
    [(23, DAY, "primary"), (100, 3600, "primary"), (24, DAY, "other")],
)
def test_sparse_or_unrelated_samples_never_enable_sizing(
    database, count, window, cluster
):
    populate(database, count=count, window=window)
    history = History(database, DAY)
    assert analyze(history, snapshot(100), cluster) == []
    assert history.workloads[0].confidence == "insufficient"


def test_history_scope_uses_active_context_and_endpoint(monkeypatch, tmp_path):
    client = k8s_client.K8sClient()
    client._connected = True
    config = SimpleNamespace(host="https://one")
    client._core_api = SimpleNamespace(api_client=SimpleNamespace(configuration=config))
    monkeypatch.setattr(client, "_resolve_kubeconfig_path", lambda: str(tmp_path))
    monkeypatch.setattr(
        k8s_client.k8s_config,
        "list_kube_config_contexts",
        lambda: ([], {"name": "alpha"}),
    )
    first = client.history_key()
    client.context = "alpha"
    assert client.history_key() == first
    client.context = "beta"
    assert client.history_key() != first
    client.context = "alpha"
    config.host = "https://two"
    assert client.history_key() != first


def test_cli_history_report_and_plan(database, monkeypatch):
    _install_fakes(monkeypatch, _MeasuredRuntime)
    runner = CliRunner()
    args = ["--database", str(database)]
    html = database.with_suffix(".html")
    data = database.with_suffix(".json")
    report = ["report", "--period", "24h", *args, "-o", str(html), "--json", str(data)]
    result = runner.invoke(cli, report)
    assert result.exit_code == 1 and "collect" in result.output
    assert not html.exists() and not database.exists()
    assert runner.invoke(cli, ["collect", "--once", *args]).exit_code == 0
    assert runner.invoke(cli, report).exit_code == 0
    assert "insufficient" in html.read_text()
    assert json.loads(data.read_text())["recommendations"] == []

    populate(database)
    assert runner.invoke(cli, report).exit_code == 0
    payload = json.loads(data.read_text())
    assert payload["history"]["period_seconds"] == DAY
    assert payload["history"]["workloads"][0]["cpu_millicores"]["peak"] == 400
    assert payload["summary"]["suggested_reduction_monthly_usd"] > 0
    assert "P95" in html.read_text() and "600m" in html.read_text()
    plan = database.parent / "plan"
    result = runner.invoke(cli, ["pr-plan", "--period", "1d", *args, "-d", str(plan)])
    assert result.exit_code == 0
    assert "600m" in (plan / "apply-patches.sh").read_text()
    assert "Sizing window: 1d" in (plan / "summary.md").read_text()


def test_no_samples_or_partial_scan(database, monkeypatch):
    _install_fakes(monkeypatch, _UnavailableRuntime)
    args = ["collect", "--once", "--database", str(database)]
    result = CliRunner().invoke(cli, args)
    assert "Recorded 0" in result.output
    monkeypatch.setattr(
        _FakeClient,
        "get_all_pods",
        lambda self: ScanResult.partial_success([_pod()], ["denied"]),
    )
    assert CliRunner().invoke(cli, args).exit_code == 4


@pytest.mark.parametrize(
    "args",
    [
        ["collect", "--interval", "1s"],
        ["collect", "--interval", "-1h"],
        ["report", "--period", "31d"],
        ["pr-plan", "--period", "0d"],
        ["report", "--database", "db"],
        ["report", "--period", "7d", "--database", "data", "-o", "data"],
    ],
)
def test_bad_flags_are_rejected_before_connection(args):
    assert CliRunner().invoke(cli, args).exit_code == 2
