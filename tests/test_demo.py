from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from kube_saver.cli import cli
from kube_saver.tui import app


def test_demo_command(monkeypatch):
    dashboard = Mock()
    monkeypatch.setattr(app, "KubeSaverApp", dashboard)
    assert CliRunner().invoke(cli, ["demo"]).exit_code == 0
    dashboard.assert_called_once_with(demo=True)
    dashboard.return_value.run.assert_called_once_with()


@pytest.mark.asyncio
async def test_demo_stays_offline_on_refresh_and_drilldown(monkeypatch):
    live = Mock(side_effect=AssertionError("demo must stay offline"))
    monkeypatch.setattr(app, "load_config", live)
    monkeypatch.setattr(app, "load_data", live)
    dashboard = app.KubeSaverApp(demo=True)
    async with dashboard.run_test(size=(125, 30)) as pilot:
        await dashboard.workers.wait_for_complete()
        await pilot.press("r")
        await dashboard.workers.wait_for_complete()
        assert dashboard._refresh_timer is None
        report = dashboard.screen.data.resource_report
        assert (report.measured_pods, report.total_pods) == (11, 12)
        await pilot.press("enter", "enter")
        assert isinstance(dashboard.screen, app.PodDetail)
        assert "checkout" in dashboard.screen._info_text()
        assert "1000m → 500m" in dashboard.screen._chart_text()
        await pilot.press("escape", "escape", "2")
        assert isinstance(dashboard.screen, app.CostDashboard)
        await pilot.press("escape", "3")
        assert isinstance(dashboard.screen, app.RecommendationsView)
        assert all(
            r.target_name != "importer" for r in dashboard.screen.data.recommendations
        )
        live.assert_not_called()
