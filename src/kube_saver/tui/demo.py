"""Small, repeatable dashboard example with one missing reading."""

from kube_saver.config import KubeSaverConfig
from kube_saver.models.core import (
    ActualUsage,
    ClusterInfo,
    ContainerResourceInfo,
    MetricSource,
    NamespaceInfo,
    PodResourceInfo,
    ResourceQuantities,
)
from kube_saver.tui.data import TUIData, analyze_snapshot

_MIB = 1024**2

# Namespace, workload, CPU and memory requests, then readings per replica (m, Mi).
_WORKLOADS = (
    ("shop", "checkout", 1000, 1024, ((100, 328), (180, 424), (240, 396))),
    ("shop", "catalog", 500, 512, ((380, 368), (410, 404))),
    ("search", "indexer", 1500, 2048, ((550, 1700), (600, 1580))),
    ("payments", "gateway", 750, 768, ((530, 420), (540, 496))),
    ("staging", "preview", 500, 512, ((65, 165),)),
    ("staging", "importer", 500, 512, (None,)),
    ("monitoring", "collector", 250, 512, ((216, 410),)),
)


def demo_snapshot(config: KubeSaverConfig) -> TUIData:
    pods = []
    for namespace, workload, cpu, memory, readings in _WORKLOADS:
        requests = ResourceQuantities(
            cpu_millicores_request=cpu,
            memory_bytes_request=memory * _MIB,
        )
        for index, reading in enumerate(readings):
            usage = ActualUsage()
            if reading is not None:
                usage = ActualUsage(
                    reading[0], reading[1] * _MIB, MetricSource.METRICS_SERVER
                )
            pods.append(
                PodResourceInfo(
                    name=f"{workload}-{index}",
                    namespace=namespace,
                    workload_kind="Deployment",
                    workload_name=workload,
                    containers=[ContainerResourceInfo(workload, requests)],
                    resources=requests,
                    actual=usage,
                )
            )
    data = TUIData(
        demo=True,
        cluster=ClusterInfo(
            name="demo", context="offline", node_count=3, version="1.30"
        ),
        metrics_available=True,
        metric_source=MetricSource.METRICS_SERVER,
    )
    namespaces = [NamespaceInfo(name) for name in sorted({p.namespace for p in pods})]
    return analyze_snapshot(config, data, namespaces, pods)
