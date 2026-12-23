"""Async Textual integration tests for Phase 6."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from kube_saver.analyzers.cost_waste import CostWasteReport, NamespaceCostAnalysis
from kube_saver.analyzers.resource_waste import (
    NamespaceAnalysis,
    PodWaste,
    ResourceWasteReport,
)
from kube_saver.config import KubeSaverConfig
from kube_saver.models.core import (
    ActualUsage,
    CloudProvider,
    ClusterInfo,
    CostInfo,
    Currency,
    NamespaceInfo,
    PodResourceInfo,
    Recommendation,
    ResourceQuantities,
)
from kube_saver.tui.app import (
    CostDashboard,
    Dashboard,
    KubeSaverApp,
    NamespaceDetail,
    RecommendationsView,
    SummaryBar,
)
from kube_saver.tui.data import TUIData, analyze_snapshot
from kube_saver.tui.demo import demo_snapshot


class _NavApp(App):
    """Minimal wrapper that pushes the Dashboard as a screen for navigation tests."""

    def __init__(self, data: TUIData) -> None:
        super().__init__()
        self._sample = data

    def on_mount(self) -> None:
        self.push_screen(Dashboard(self._sample))


def _sample_tui_data() -> TUIData:
    pod = PodResourceInfo(
        name="api-0",
        namespace="team-a",
        workload_kind="Deployment",
        workload_name="api",
        resources=ResourceQuantities(
            cpu_millicores_request=1000,
            cpu_millicores_limit=1500,
            memory_bytes_request=1024 * 1024**2,
            memory_bytes_limit=1536 * 1024**2,
        ),
        actual=ActualUsage(
            cpu_millicores=250,
            memory_bytes=256 * 1024**2,
        ),
        restart_count=1,
    )
    pod_waste = PodWaste(
        pod=pod,
        cpu_waste_millicores=750,
        memory_waste_bytes=768 * 1024**2,
        cpu_waste_ratio=0.75,
        memory_waste_ratio=0.75,
        has_usage_data=True,
    )
    namespace = NamespaceInfo(name="team-a", labels={"env": "production"}, pod_count=1)
    ns_analysis = NamespaceAnalysis(
        namespace=namespace,
        pod_count=1,
        pod_waste=[pod_waste],
        cpu_waste_millicores=750,
        memory_waste_bytes=768 * 1024**2,
        cpu_request_millicores=1000,
        memory_request_bytes=1024 * 1024**2,
        efficiency_score=25,
    )
    resource_report = ResourceWasteReport(
        namespaces=[ns_analysis],
        total_cpu_waste_millicores=750,
        total_memory_waste_bytes=768 * 1024**2,
        total_cpu_request_millicores=1000,
        total_memory_request_bytes=1024 * 1024**2,
        total_pods=1,
        metrics_available=True,
        has_real_usage=True,
    )
    cost_report = CostWasteReport(
        total_cost_waste=CostInfo(monthly_usd=42.5, yearly_usd=510.0),
        total_requested_cost=CostInfo(monthly_usd=100.0, yearly_usd=1200.0),
        namespaces=[
            NamespaceCostAnalysis(
                namespace="team-a",
                cost_waste=CostInfo(monthly_usd=42.5, yearly_usd=510.0),
                cpu_waste_millicores=750,
                memory_waste_bytes=768 * 1024**2,
                efficiency_score=25,
            )
        ],
    )
    recommendation = Recommendation(
        target_kind="Deployment",
        target_name="api",
        target_namespace="team-a",
        container_name="api-0",
        resource_type="cpu-request",
        current_value="1000m",
        suggested_value="300m",
        confidence="high",
        reason="Observed usage stays far below requested CPU.",
        estimated_savings=CostInfo(monthly_usd=20.0, yearly_usd=240.0),
    )
    return TUIData(
        connected=True,
        cluster=ClusterInfo(
            name="demo-cluster",
            context="demo",
            provider=CloudProvider.UNKNOWN,
            version="1.30.0",
            node_count=2,
            total_cpu_millicores=4000,
            total_memory_bytes=8 * 1024**3,
        ),
        resource_report=resource_report,
        cost_report=cost_report,
        recommendations=[recommendation],
        alerts=[],
        currency=Currency.USD,
        exchange_rate=1.0,
        metrics_available=True,
        loaded_at=datetime(2024, 1, 1, 12, 0, 0),
    )


@pytest.mark.asyncio
async def test_textual_dashboard_renders() -> None:
    data = _sample_tui_data()
    app = _NavApp(data)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, Dashboard)

        summary = app.screen.query_one(SummaryBar)
        rendered = str(summary.render())
        assert "demo-cluster" in rendered
        assert "Efficiency" in rendered

        table = app.screen.query_one("#ns_table", DataTable)
        app.screen._populate_table(table)
        assert len(table.rows) == 1
        row_key = next(iter(table.rows.keys()))
        assert str(row_key.value) == "team-a"

        status = app.screen.query_one("#status", Static)
        status_text = str(status.renderable)
        assert "connected" in status_text or "USD" in status_text


@pytest.mark.asyncio
async def test_degraded_banner_shown_when_scan_partial() -> None:
    """C3.2b: a DEGRADED banner appears in the summary and status."""
    data = _sample_tui_data()
    data.degraded = True
    data.degraded_errors = ["team-b: http 503: Service Unavailable"]
    app = _NavApp(data)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, Dashboard)

        summary = app.screen.query_one(SummaryBar)
        rendered = str(summary.render())
        assert "DEGRADED" in rendered

        status = app.screen.query_one("#status", Static)
        status_text = str(status.renderable)
        assert "DEGRADED" in status_text
        assert "1 ns failed" in status_text


@pytest.mark.asyncio
async def test_no_degraded_banner_when_scan_clean() -> None:
    """C3.2b: a clean scan renders no DEGRADED banner."""
    data = _sample_tui_data()
    data.degraded = False
    app = _NavApp(data)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        summary = app.screen.query_one(SummaryBar)
        assert "DEGRADED" not in str(summary.render())


@pytest.mark.asyncio
async def test_textual_navigation_between_screens() -> None:
    data = _sample_tui_data()
    app = _NavApp(data)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, Dashboard)

        app.screen.action_show_cost()
        await pilot.pause()
        assert isinstance(app.screen, CostDashboard)

        app.screen.action_go_back()
        await pilot.pause()
        assert isinstance(app.screen, Dashboard)

        app.screen.action_show_recs()
        await pilot.pause()
        assert isinstance(app.screen, RecommendationsView)

        app.screen.action_go_back()
        await pilot.pause()
        assert isinstance(app.screen, Dashboard)

        app.screen.action_drill_down()
        await pilot.pause()
        assert isinstance(app.screen, NamespaceDetail)
        ns = app.screen.namespace
        assert getattr(ns, "value", ns) == "team-a"


def _refresh_app(monkeypatch, before: TUIData, after: TUIData) -> KubeSaverApp:
    monkeypatch.setattr("kube_saver.tui.app.load_data", Mock(side_effect=[before, after]))
    return KubeSaverApp(KubeSaverConfig())


@pytest.mark.parametrize("remaining", [5, 0])
async def test_refresh_recommendations(monkeypatch, remaining):
    before = _sample_tui_data()
    template = before.recommendations[0]
    before.recommendations = [
        replace(template, target_name=f"api-{i}", reason=f"Old reason {i}")
        for i in range(6)
    ]
    after = replace(
        before,
        recommendations=[
            replace(rec, reason=f"New reason {i}")
            for i, rec in enumerate(before.recommendations[:remaining])
        ],
    )
    app = _refresh_app(monkeypatch, before, after)
    async with app.run_test(size=(125, 35)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("3", "ctrl+end")
        table = app.screen.query_one("#rec_table", DataTable)
        header = app.screen.query_one("#rec_header", Static)
        footer = app.screen.query_one("#rec_footer", Static)
        assert table.row_count == 6
        assert table.get_row_at(5)[0] == "team-a/api-5"
        assert "Total: 6" in str(header.renderable)
        assert "$120.00/mo" in str(header.renderable)
        assert footer.renderable == "Old reason 5"

        await pilot.press("r")
        await app.workers.wait_for_complete()
        assert table.row_count == remaining
        assert [table.get_row_at(i)[0] for i in range(remaining)] == [
            f"team-a/api-{i}" for i in range(remaining)
        ]
        assert f"Total: {remaining}" in str(header.renderable)
        assert f"${remaining * 20:.2f}/mo" in str(header.renderable)
        if remaining:
            assert table.cursor_row == 4
            assert footer.renderable == "New reason 4"
            await pilot.press("ctrl+home", "down")
            assert footer.renderable == "New reason 1"
        else:
            assert footer.renderable == ""


def _shop_snapshot(before: TUIData, *, deleted: bool = False) -> TUIData:
    """Only one checkout replica remains, or the whole namespace is gone."""
    shop = next(ns for ns in before.resource_report.namespaces if ns.namespace.name == "shop")
    return analyze_snapshot(
        KubeSaverConfig(),
        TUIData(cluster=before.cluster, metrics_available=True),
        [] if deleted else [shop.namespace],
        [] if deleted else [shop.pod_waste[0].pod],
    )


async def test_refresh_cost_updates_chart_and_dashboard(monkeypatch):
    before = demo_snapshot(KubeSaverConfig())
    after = _shop_snapshot(before)
    app = _refresh_app(monkeypatch, before, after)
    async with app.run_test(size=(125, 35)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("2")
        table = app.screen.query_one("#cost_table", DataTable)
        header = app.screen.query_one("#cost_header", Static)
        chart = app.screen.query_one("#cost_chart", Static)
        assert table.row_count == 5
        assert "search" in str(chart.renderable)

        await pilot.press("r")
        await app.workers.wait_for_complete()
        requested = after.cost_report.total_requested_cost.monthly_usd
        unused = after.cost_report.total_cost_waste.monthly_usd
        assert f"Requested ${requested:.2f}" in str(header.renderable)
        assert table.row_count == 1
        assert table.get_row_at(0)[:2] == ["shop", "1/1"]
        assert table.get_row_at(0)[4] == f"${unused:.2f}"
        assert "search" not in str(chart.renderable)
        assert "shop" in str(chart.renderable)
        assert f"${unused:.2f}" in str(chart.renderable)

        await pilot.press("escape")
        summary = app.screen.query_one(SummaryBar).render()
        assert "NS 1 | Pods 1 | Measured 1/1" in summary
        assert f"Unused/mo ${unused:.2f}" in summary
        assert app.screen.query_one("#ns_table", DataTable).row_count == 1


@pytest.mark.parametrize("deleted", [False, True])
async def test_refresh_namespace_removes_deleted_pods(monkeypatch, deleted):
    before = demo_snapshot(KubeSaverConfig())
    after = _shop_snapshot(before, deleted=deleted)
    app = _refresh_app(monkeypatch, before, after)
    async with app.run_test(size=(125, 35)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("enter")
        table = app.screen.query_one("#pod_table", DataTable)
        header = app.screen.query_one("#ns_header", Static)
        assert table.row_count == 5
        assert "Measured: 5/5" in str(header.renderable)

        await pilot.press("r")
        await app.workers.wait_for_complete()
        if deleted:
            assert table.row_count == 0
            assert "shop - no data" in str(header.renderable)
            await pilot.press("enter")
            assert isinstance(app.screen, NamespaceDetail)
        else:
            assert table.row_count == 1
            assert table.get_row_at(0)[0] == "checkout-0"
            assert "Measured: 1/1" in str(header.renderable)

        await pilot.press("escape")
        count = after.resource_report.total_pods
        assert f"NS {count} | Pods {count} |" in app.screen.query_one(SummaryBar).render()
