"""Local time series of the busiest replica in each workload."""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import timezone
from pathlib import Path
from statistics import fmean

from kube_saver.analyzers.resource_waste import (
    DeploymentWaste,
    ResourceWasteReport,
    analyze_resource_waste,
)
from kube_saver.config import KubeSaverConfig
from kube_saver.models.core import PodResourceInfo, Recommendation
from kube_saver.pricing.engine import PricingEngine
from kube_saver.recommenders.engine import generate_recommendations

RETENTION = 30 * 86400
BUCKETS = 24

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    cluster TEXT NOT NULL, namespace TEXT NOT NULL, kind TEXT NOT NULL,
    workload TEXT NOT NULL, container TEXT NOT NULL, observed REAL NOT NULL,
    cpu REAL NOT NULL, memory INTEGER NOT NULL,
    PRIMARY KEY (cluster, namespace, kind, workload, container, observed)
) WITHOUT ROWID
"""


@dataclass(frozen=True)
class Distribution:
    average: float
    p95: float
    p99: float
    peak: float


def distribution(values: list[float]) -> Distribution:
    ordered = sorted(values)
    n = len(ordered)
    return Distribution(
        fmean(ordered),
        ordered[math.ceil(0.95 * n) - 1],
        ordered[math.ceil(0.99 * n) - 1],
        ordered[-1],
    )


@dataclass(frozen=True)
class WorkloadHistory:
    namespace: str
    kind: str
    workload: str
    container: str
    samples: int
    span_seconds: int
    covered_buckets: int
    confidence: str
    cpu_millicores: Distribution | None
    memory_bytes: Distribution | None


def _workloads(report: ResourceWasteReport) -> Iterator[DeploymentWaste]:
    for ns in report.namespaces:
        yield from ns.deployments


def _container(workload: DeploymentWaste) -> str | None:
    if not workload.name or any(len(pw.pod.containers) != 1 for pw in workload.pods):
        return None
    names = {pw.pod.containers[0].name for pw in workload.pods}
    return names.pop() if len(names) == 1 else None


def record(path: Path, cluster: str, report: ResourceWasteReport, now: float) -> int:
    """Store at most one observation per workload and Metrics API timestamp."""
    rows = []
    for workload in _workloads(report):
        container = _container(workload)
        if not container or not all(pw.has_usage_data for pw in workload.pods):
            continue
        readings = [pw.pod.actual for pw in workload.pods]
        rows.append(
            (
                cluster,
                workload.namespace,
                workload.kind,
                workload.name,
                container,
                max(
                    r.observed_at.replace(tzinfo=timezone.utc).timestamp()
                    for r in readings
                ),
                max(r.cpu_millicores for r in readings),
                max(r.memory_bytes for r in readings),
            )
        )
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(_SCHEMA)
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON samples(observed)")
        db.execute("DELETE FROM samples WHERE observed < ?", (now - RETENTION,))
        db.executemany(
            """INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT DO UPDATE SET cpu = max(cpu, excluded.cpu),
                                         memory = max(memory, excluded.memory)""",
            rows,
        )
    return len(rows)


def _summarize(
    db: sqlite3.Connection,
    cluster: str,
    workload: DeploymentWaste,
    container: str,
    now: float,
    period: int,
) -> WorkloadHistory:
    rows = db.execute(
        """SELECT observed, cpu, memory FROM samples
           WHERE cluster=? AND namespace=? AND kind=? AND workload=? AND container=?
             AND observed BETWEEN ? AND ? ORDER BY observed""",
        (
            cluster,
            workload.namespace,
            workload.kind,
            workload.name,
            container,
            now - period,
            now,
        ),
    ).fetchall()
    # Many readings from the same quiet hour cannot represent an entire week.
    buckets = {min(BUCKETS - 1, int((now - row[0]) * BUCKETS / period)) for row in rows}
    confidence = "insufficient"
    if len(rows) >= BUCKETS and len(buckets) >= 20 and {0, BUCKETS - 1} <= buckets:
        confidence = (
            "high" if len(buckets) == BUCKETS and len(rows) >= 100 else "medium"
        )
    return WorkloadHistory(
        workload.namespace,
        workload.kind,
        workload.name,
        container,
        len(rows),
        int(rows[-1][0] - rows[0][0]) if rows else 0,
        len(buckets),
        confidence,
        distribution([r[1] for r in rows]) if rows else None,
        distribution([r[2] for r in rows]) if rows else None,
    )


@dataclass
class History:
    path: Path
    period: int | None = None
    recorded: int = 0
    workloads: list[WorkloadHistory] | None = None

    def analyze(
        self,
        cluster: str,
        report: ResourceWasteReport,
        pricing: PricingEngine,
        config: KubeSaverConfig,
    ) -> list[Recommendation]:
        now = time.time()
        if self.period is None:
            self.recorded = record(self.path, cluster, report, now)
            return []
        if not self.path.is_file():
            raise ValueError(
                f"No history at {self.path}. Run 'kube-saver collect' first."
            )

        self.workloads = []
        pods: list[PodResourceInfo] = []
        evidence = {}
        with closing(
            sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            for workload in _workloads(report):
                container = _container(workload)
                if not container:
                    continue
                stats = _summarize(db, cluster, workload, container, now, self.period)
                self.workloads.append(stats)
                cpu, memory = stats.cpu_millicores, stats.memory_bytes
                if stats.confidence == "insufficient" or not cpu or not memory:
                    continue
                evidence[workload.namespace, workload.kind, workload.name] = stats
                for pw in workload.pods:
                    # Keep source, exclusions, replica count and live requests intact.
                    usage = pw.pod.actual
                    peak = replace(
                        usage,
                        cpu_millicores=max(usage.cpu_millicores, cpu.peak),
                        memory_bytes=max(usage.memory_bytes, int(memory.peak)),
                    )
                    pods.append(replace(pw.pod, actual=peak))

        # Cost and waste still describe the live scan. Only sizing uses peaks.
        sizing = analyze_resource_waste(
            [ns.namespace for ns in report.namespaces], pods, True
        )
        recs = generate_recommendations(sizing, pricing, config)
        for rec in recs:
            stats = evidence[rec.target_namespace, rec.target_kind, rec.target_name]
            rec.confidence = stats.confidence
            rec.reason = (
                f"Based on the larger of current usage and the peak from {stats.samples} "
                f"samples across {stats.covered_buckets}/{BUCKETS} time buckets."
            )
        return recs
