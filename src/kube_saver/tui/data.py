"""Data loading layer for the TUI.

Reads real cluster data and caches it so screens can access it without
blocking the UI thread.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from kube_saver.analyzers.alerts import Alert, evaluate_alerts
from kube_saver.analyzers.cost_waste import CostWasteReport, analyze_cost_waste
from kube_saver.analyzers.resource_waste import (
    ResourceWasteReport,
    analyze_resource_waste,
)
from kube_saver.collectors.k8s_client import K8sClient
from kube_saver.collectors.runtime import RuntimeCollector
from kube_saver.config import KubeSaverConfig
from kube_saver.models.core import (
    ClusterInfo,
    Currency,
    MetricSource,
    NamespaceInfo,
    PodResourceInfo,
    Recommendation,
)
from kube_saver.pricing.engine import PricingEngine
from kube_saver.recommenders.engine import generate_recommendations

logger = logging.getLogger(__name__)


@dataclass
class TUIData:
    """All pre-computed data for the TUI screens."""

    demo: bool = False
    connected: bool = False
    error: str | None = None
    cluster: ClusterInfo | None = None
    resource_report: ResourceWasteReport | None = None
    cost_report: CostWasteReport | None = None
    recommendations: list[Recommendation] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)
    currency: Currency = Currency.USD
    exchange_rate: float = 1.0
    metrics_available: bool = False
    metric_source: MetricSource = MetricSource.ESTIMATED
    loaded_at: datetime | None = None
    warnings: list[str] = field(default_factory=list)
    # True when the pod scan completed only partially (some namespaces
    # failed after retries) — the data shown is real but incomplete.
    degraded: bool = False
    # One human-readable error string per failed namespace (or the
    # get_namespaces failure) when degraded. Surfaced in the TUI banner
    # and the HTTP /api/v1/report JSON response.
    degraded_errors: list[str] = field(default_factory=list)


def load_data(config: KubeSaverConfig) -> TUIData:
    """Load and analyze all cluster data. Returns a TUIData snapshot."""
    data = TUIData(
        currency=config.currency,
        exchange_rate=config.exchange_rate_from_usd,
    )

    try:
        client = K8sClient(
            context=config.kubeconfig_context,
            namespace_filter=config.namespace_filter or None,
            exclude_namespaces=config.exclude_namespaces,
            timeouts=config.timeouts,
            retries=config.retries,
        )
        client.connect()
    except Exception as exc:
        data.error = f"Connection failed: {exc}"
        logger.warning("K8s connection failed: %s", exc)
        return data

    try:
        data.cluster = client.get_cluster_info()
        namespaces = client.get_namespaces()
        scan = client.get_all_pods()
        pods = scan.pods
        # C3.2a: a partial (or fully-failed) scan marks the snapshot as
        # degraded so the TUI and HTTP API can warn the user that the
        # numbers shown are real but incomplete. A fully-failed scan
        # still sets degraded (with no pods) so callers can distinguish
        # "empty cluster" from "we couldn't see everything".
        if scan.partial or scan.failed:
            data.degraded = True
            data.degraded_errors = list(scan.errors)
            if scan.errors:
                logger.warning(
                    "Pod scan degraded — %d error(s): %s",
                    len(scan.errors),
                    "; ".join(scan.errors),
                )
    except Exception as exc:
        data.error = f"Failed to read cluster: {exc}"
        logger.warning("Cluster read failed: %s", exc)
        return data

    runtime = RuntimeCollector(
        prefer_ebpf=True,
        max_metric_age_seconds=config.runtime.max_metric_age_seconds,
        timeouts=config.timeouts,
    )
    runtime_result = runtime.collect_all_pods(pods)
    data.metrics_available = runtime_result.metrics_available
    data.metric_source = runtime_result.source
    data.warnings.extend(runtime_result.warnings)

    return analyze_snapshot(config, data, namespaces, pods)


def analyze_snapshot(
    config: KubeSaverConfig,
    data: TUIData,
    namespaces: list[NamespaceInfo],
    pods: list[PodResourceInfo],
) -> TUIData:
    """Use the same analysis for the live dashboard and offline demo."""
    try:
        data.resource_report = analyze_resource_waste(
            namespaces, pods, data.metrics_available
        )
    except Exception as exc:
        logger.warning("Resource analysis failed: %s", exc)

    pricing = PricingEngine(provider=config.cloud_provider, tier=config.provider_tier)
    if config.pricing_has_custom_rates():
        rates = config.pricing.normalized()
        pricing.set_rate(
            cpu_per_core_hour=(rates.cpu_per_core_hour_usd if rates.cpu_per_core_hour_usd > 0 else None),
            memory_per_gb_hour=(rates.memory_per_gb_hour_usd if rates.memory_per_gb_hour_usd > 0 else None),
        )

    if data.resource_report:
        try:
            data.cost_report = analyze_cost_waste(data.resource_report, pricing)
        except Exception as exc:
            logger.warning("Cost analysis failed: %s", exc)

        try:
            data.recommendations = generate_recommendations(
                data.resource_report, pricing, config=config
            )
        except Exception as exc:
            logger.warning("Recommendations failed: %s", exc)

        if data.cost_report is not None and not data.degraded:
            try:
                data.alerts = evaluate_alerts(
                    data.resource_report,
                    data.cost_report,
                    config.alerts,
                )
            except Exception as exc:
                logger.warning("Alerts failed: %s", exc)

    data.connected = True
    data.loaded_at = datetime.now()
    return data
