"""Kubernetes API client for kube-saver.

Wraps the official ``kubernetes`` Python client to fetch cluster state:
namespaces, deployments, pods, nodes, and their resource requests/limits.

Handles RBAC failures gracefully — if a resource cannot be read we skip it
rather than crashing the entire scan.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from dataclasses import dataclass, field
from decimal import Context, Decimal, DecimalException
from pathlib import Path

from kube_saver.collectors.retry import _reason, retry_call
from kube_saver.config import RetryConfig, TimeoutConfig
from kube_saver.models.core import (
    CloudProvider,
    ClusterInfo,
    ContainerResourceInfo,
    NamespaceInfo,
    PodResourceInfo,
    ResourceQuantities,
    ScanResult,
)

logger = logging.getLogger(__name__)

# ── C5.1a: audit of broad ``except Exception`` handlers ────────────────────
# Three sites keep an intentional broad catch. They are all last-resort
# fallbacks that sit *after* the typed ``ApiException`` catch, so they only
# fire for unexpected errors (timeouts, malformed payloads, library bugs).
# Each one degrades rather than crashing the scan; they are scheduled for
# typed replacement under C5.2a/b/c.
#
#   self.connect()          (context lookup)   -> pass to load_kube_config
#   _collect_namespaces()   (namespace list)   -> return [], reason
#   _collect_pods()         (pod listing)      -> return [], reason
#
# The two ``get_cluster_info`` handlers (version query -> "unknown", node
# listing -> []) were replaced with typed catches under C5.2a.

# ── Kubernetes API imports (lazy so the module can be imported even without
# the kubernetes package installed — useful for unit tests). ────────────────
try:
    from kubernetes import client as k8s_client  # type: ignore[import-untyped]
    from kubernetes import config as k8s_config
    from kubernetes.client.rest import ApiException  # type: ignore[import-untyped]
    from kubernetes.utils.quantity import parse_quantity  # type: ignore[import-untyped]

    _K8S_AVAILABLE = True
except ImportError:
    _K8S_AVAILABLE = False
    k8s_client = None
    k8s_config = None

    class ApiException(Exception):  # type: ignore[no-redef]  # noqa: N818
        """Fallback when kubernetes is not installed."""
        pass


# ── Parsing helpers ────────────────────────────────────────────────────────

def _parse_cpu_to_millicores(value: str | None) -> float:
    """Convert a Kubernetes CPU quantity string to millicores.

    Supports Kubernetes quantity units, including millicores, micro/nanocores,
    and plain or fractional cores.
    Returns 0.0 for empty/None values. Invalid, negative, non-finite, or
    overflowing values return 0.0 with a warning.
    """
    if not value:
        return 0.0
    value = str(value).strip()
    if not value:
        return 0.0
    try:
        quantity = parse_quantity(value)
        if not quantity.is_finite() or quantity < 0:
            raise ValueError("CPU quantity must be finite and non-negative")
        millicores = float(quantity) * 1000
        if not math.isfinite(millicores):
            raise ValueError("CPU quantity overflows millicores")
        return millicores
    except (ValueError, TypeError, DecimalException, OverflowError):
        logger.warning("Unparseable CPU value: %r", value)
        return 0.0


_MEMORY_QUANTITY = re.compile(
    r"(?P<number>[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))"
    r"(?:[eE][+-]?[0-9]+|(?P<unit>[A-Za-z]+))?"
)
_MEMORY_UNITS = {
    "Ki": Decimal(1024),
    "Mi": Decimal(1024**2),
    "Gi": Decimal(1024**3),
    "Ti": Decimal(1024**4),
    "Pi": Decimal(1024**5),
    "Ei": Decimal(1024**6),
    "n": Decimal("1e-9"),
    "u": Decimal("1e-6"),
    "m": Decimal("1e-3"),
    "k": Decimal(1000),
    "K": Decimal(1000),  # Keep accepting the legacy uppercase spelling.
    "M": Decimal(1000**2),
    "G": Decimal(1000**3),
    "T": Decimal(1000**4),
    "P": Decimal(1000**5),
    "E": Decimal(1000**6),
}
_MAX_MEMORY_BYTES = 2**63 - 1


def _parse_memory_to_bytes(value: str | None) -> int:
    """Parse plain bytes, decimal exponents, or the SI units above.

    Fractional bytes round down after scaling. Missing or blank values return
    zero silently. Invalid or out-of-range quantities return zero with a warning.
    """
    value = "" if value is None else str(value).strip()
    if not value:
        return 0
    try:
        match = _MEMORY_QUANTITY.fullmatch(value)
        if match is None:
            raise ValueError("Invalid memory quantity format")
        unit = match["unit"]
        if unit is None:
            quantity = Decimal(value)
        else:
            number = match["number"]
            # The largest multiplier adds at most 19 significant digits.
            context = Context(prec=len(number) + 19)
            quantity = context.multiply(Decimal(number), _MEMORY_UNITS[unit])
        if not 0 <= quantity <= _MAX_MEMORY_BYTES:
            raise ValueError("Memory quantity is out of range")
        return int(quantity)
    except (ValueError, KeyError, DecimalException):
        logger.warning("Unparseable memory value: %r", value)
        return 0


def _extract_resource_quantities(resource_spec: object) -> ResourceQuantities:
    """Extract request/limit ResourceQuantities from a container resource spec.

    Supports both plain dicts and kubernetes.client.V1ResourceRequirements
    objects returned by the official client.
    """
    if resource_spec is None:
        requests = {}
        limits = {}
    elif isinstance(resource_spec, dict):
        requests = resource_spec.get("requests", {})
        limits = resource_spec.get("limits", {})
    else:
        requests = getattr(resource_spec, "requests", None) or {}
        limits = getattr(resource_spec, "limits", None) or {}
    return ResourceQuantities(
        cpu_millicores_request=_parse_cpu_to_millicores(requests.get("cpu")),
        cpu_millicores_limit=_parse_cpu_to_millicores(limits.get("cpu")),
        memory_bytes_request=_parse_memory_to_bytes(requests.get("memory")),
        memory_bytes_limit=_parse_memory_to_bytes(limits.get("memory")),
    )


# ── Main API client ───────────────────────────────────────────────────────

@dataclass
class K8sClient:
    """Thin wrapper around the Kubernetes Python API.

    Attributes:
        context: kubeconfig context to use (None = current default).
        namespace_filter: If set, only return these namespaces.
        exclude_namespaces: Skip namespaces in this set.
        timeouts: Connect, read, and operation timeouts applied to every
            API call. Defaults guard against slow or unreachable API servers.
    """

    context: str | None = None
    namespace_filter: list[str] | None = None
    exclude_namespaces: set[str] = field(default_factory=lambda: {
        "kube-system", "kube-public", "kube-node-lease",
    })
    timeouts: TimeoutConfig = field(default_factory=TimeoutConfig)
    retries: RetryConfig = field(default_factory=RetryConfig)

    _core_api: object = field(default=None, init=False, repr=False)
    _apps_api: object = field(default=None, init=False, repr=False)
    _connected: bool = field(default=False, init=False, repr=False)
    _replicaset_owner_cache: dict[tuple[str, str], tuple[str, str]] = field(
        default_factory=dict,
        init=False,
        repr=False,
    )

    def connect(self) -> None:
        """Load kubeconfig and build API clients.

        Raises:
            RuntimeError: If the ``kubernetes`` package is not installed.
            FileNotFoundError: If an explicit kubeconfig or context was
                requested but no kubeconfig file exists.
            kubernetes.config.config_exception.ConfigException:
                If the kubeconfig cannot be parsed, or the requested context
                does not exist in the kubeconfig file.
        """
        if not _K8S_AVAILABLE:
            raise RuntimeError(
                "The 'kubernetes' package is required. "
                "Install it with: pip install kube-saver"
            )

        # ── Select kubeconfig or in-cluster authentication ────────────────
        kubeconfig_path = self._resolve_kubeconfig_path()
        kubeconfig_exists = bool(
            kubeconfig_path and Path(kubeconfig_path).exists()
        )
        explicit_kubeconfig = bool(os.environ.get("KUBECONFIG"))
        if explicit_kubeconfig and not kubeconfig_exists:
            raise FileNotFoundError(
                f"Kubeconfig not found at {kubeconfig_path}. "
                "Check the paths listed in KUBECONFIG"
            )
        if self.context and not kubeconfig_exists:
            raise FileNotFoundError(
                f"Cannot select context '{self.context}' without a kubeconfig. "
                "Set KUBECONFIG or place a config at ~/.kube/config"
            )

        # ── Validate requested context exists ─────────────────────────────
        if self.context and kubeconfig_exists:
            try:
                contexts, current = k8s_config.list_kube_config_contexts(
                    config_file=kubeconfig_path
                )
            except Exception:
                pass  # ConfigException will be raised by load_kube_config below.
            else:
                available = {c["name"] for c in contexts}
                if self.context not in available:
                    available_str = ", ".join(sorted(available)) or "(none)"
                    raise k8s_config.ConfigException(
                        f"Context '{self.context}' not found in kubeconfig. "
                        f"Available: {available_str}"
                    )

        # ── Load config and build clients ─────────────────────────────────
        if kubeconfig_exists:
            k8s_config.load_kube_config(context=self.context or None)
        else:
            k8s_config.load_incluster_config()
        self._core_api = k8s_client.CoreV1Api()
        self._apps_api = k8s_client.AppsV1Api()
        self._apply_timeouts_to_clients()
        self._connected = True
        logger.info(
            "Kubeconfig loaded successfully (timeouts: connect=%.1fs read=%.1fs op=%.1fs)",
            self.timeouts.connect_seconds,
            self.timeouts.read_seconds,
            self.timeouts.operation_seconds,
        )

    def _apply_timeouts_to_clients(self) -> None:
        """Push connect/read timeouts into the underlying urllib3 pools.

        The official client stores its HTTP transport on ``ApiClient.rest_client``.
        ``PoolManager.connection_pool_kw['timeout']`` accepts a
        ``urllib3.Timeout`` object (connect/read), not a bare tuple. Per-call
        operation timeouts are handled separately via ``_request_timeout``.
        """
        if not _K8S_AVAILABLE:
            return
        try:
            from urllib3.util.timeout import Timeout as Urllib3Timeout
        except ImportError:
            return
        pool_timeout = Urllib3Timeout(
            connect=self.timeouts.connect_seconds,
            read=self.timeouts.read_seconds,
        )
        for api in (self._core_api, self._apps_api):
            if api is None:
                continue
            rest_client = getattr(api, "rest_client", None) or getattr(
                getattr(api, "api_client", None), "rest_client", None
            )
            if rest_client is None:
                continue
            pool = getattr(rest_client, "pool_manager", None)
            if pool is not None and hasattr(pool, "connection_pool_kw"):
                pool.connection_pool_kw["timeout"] = pool_timeout

    @staticmethod
    def _resolve_kubeconfig_path() -> str | None:
        """Find the kubeconfig file that would be used."""
        explicit = os.environ.get("KUBECONFIG")
        if explicit:
            paths = [part for part in explicit.split(os.pathsep) if part]
            return next((path for path in paths if Path(path).exists()), paths[0] if paths else None)
        return str(Path.home() / ".kube" / "config")

    @property
    def core(self) -> k8s_client.CoreV1Api:
        if not self._connected:
            self.connect()
        return self._core_api

    @property
    def apps(self) -> k8s_client.AppsV1Api:
        if not self._connected:
            self.connect()
        return self._apps_api

    # ── High-level queries ────────────────────────────────────────────────

    def history_key(self) -> str:
        """Scope samples to the selected context and connected API endpoint."""
        context = self.context
        if not context:
            path = self._resolve_kubeconfig_path()
            if path and Path(path).exists():
                _, active = k8s_config.list_kube_config_contexts()
                context = active["name"]
            else:
                context = "in-cluster"
        endpoint = self.core.api_client.configuration.host
        return hashlib.sha256(f"{context}\0{endpoint}".encode()).hexdigest()

    def get_cluster_info(self) -> ClusterInfo:
        """Fetch basic cluster information and node totals.

        Returns a ``ClusterInfo`` with the sum of allocatable CPU and memory
        across all worker nodes. Both the version query and the node listing
        are retried via ``retry_call`` using the client's ``RetryConfig`` so a
        transient 5xx/429/timeout cannot blank out the cluster metadata;
        after exhaustion each call falls back to its existing degraded value
        (``version='unknown'`` and an empty node list).
        """
        op_timeout = self.timeouts.operation_seconds
        version = "unknown"
        try:
            version_api = k8s_client.VersionApi()
            version_info = retry_call(
                lambda: version_api.get_code(_request_timeout=op_timeout),
                operation="get_version",
                retry_config=self.retries,
            )
            version = getattr(version_info, "git_version", None) or "unknown"
        except ApiException as exc:
            logger.warning("Cannot fetch cluster version: %s", _reason(exc))
            version = "unknown"
        except (TimeoutError, ConnectionError) as exc:
            logger.warning("Cluster version request failed: %s", _reason(exc))
            version = "unknown"

        try:
            nodes = retry_call(
                lambda: self.core.list_node(_request_timeout=op_timeout).items,
                operation="list_node",
                retry_config=self.retries,
            )
        except ApiException as exc:
            logger.warning("Cannot list nodes (RBAC?): %s", _reason(exc))
            nodes = []
        except (TimeoutError, ConnectionError) as exc:
            logger.warning("Cannot list nodes after retries: %s", _reason(exc))
            nodes = []

        total_cpu = 0
        total_mem = 0
        for node in nodes:
            alloc = node.status.allocatable or {}
            total_cpu += int(_parse_cpu_to_millicores(alloc.get("cpu")))
            total_mem += _parse_memory_to_bytes(alloc.get("memory"))

        context_name = self.context or "default"
        return ClusterInfo(
            name=context_name,
            context=context_name,
            provider=CloudProvider.UNKNOWN,
            version=version,
            node_count=len(nodes),
            total_cpu_millicores=total_cpu,
            total_memory_bytes=total_mem,
        )

    def get_namespaces(self) -> list[NamespaceInfo]:
        """Return all user-visible namespaces with their metadata.

        Applies the configured filters and returns an empty list on failure.
        Use ``get_all_pods`` for a scan that includes enumeration errors.
        """
        namespaces, _error = self._collect_namespaces()
        return namespaces

    def _collect_namespaces(self) -> tuple[list[NamespaceInfo], str | None]:
        """Return the filtered namespaces and any final enumeration error.

        Transient failures are retried using the client's retry policy.
        An explicit namespace filter can supply the namespaces after a 403.
        """
        try:
            ns_list = retry_call(
                lambda: self.core.list_namespace(
                    _request_timeout=self.timeouts.operation_seconds
                ).items,
                operation="list_namespace",
                retry_config=self.retries,
            )
        except ApiException as exc:
            if self.namespace_filter and exc.status == 403:
                # A namespaced Role cannot list Namespace objects. An explicit
                # filter is enough to enumerate the namespaces to scan; pod
                # listing will still verify access to each of them.
                logger.info(
                    "Cannot list namespaces; scanning explicit namespace_filter"
                )
                namespaces = [
                    NamespaceInfo(name=name)
                    for name in self.namespace_filter
                    if name not in self.exclude_namespaces
                ]
                return namespaces, None
            reason = _reason(exc)
            logger.warning("Cannot list namespaces: %s", reason)
            return [], reason
        except Exception as exc:
            reason = _reason(exc)
            logger.warning("Cannot list namespaces after retries: %s", reason)
            return [], reason

        results: list[NamespaceInfo] = []
        for ns in ns_list:
            name = ns.metadata.name
            if name in self.exclude_namespaces:
                continue
            if self.namespace_filter and name not in self.namespace_filter:
                continue
            results.append(
                NamespaceInfo(
                    name=name,
                    labels=dict(ns.metadata.labels or {}),
                )
            )
        return results, None

    def get_namespace_pod_count(self, namespace: str) -> int:
        """Count running pods in a namespace."""
        try:
            pods = self.core.list_namespaced_pod(
                namespace,
                field_selector="status.phase=Running",
                _request_timeout=self.timeouts.operation_seconds,
            )
            return len(pods.items)
        except ApiException as exc:
            logger.warning("Cannot list pods in %s: %s", namespace, exc)
            return 0

    def _collect_pods(
        self, namespace: str
    ) -> tuple[list[PodResourceInfo], str | None]:
        """Fetch pods in a namespace, preserving the final API error.

        Runs the per-namespace pod listing through ``retry_call`` so
        transient 5xx/429/timeout failures are retried with backoff. When
        retries are exhausted (or a non-transient RBAC failure occurs),
        the final exception is translated into a short, stable reason
        string and returned alongside an empty pod list so the caller can
        record the failure rather than silently losing it.

        Args:
            namespace: Namespace to list pods in.

        Returns:
            A ``(pods, error)`` tuple where ``pods`` is the list of
            ``PodResourceInfo`` objects parsed from the API response (empty
            on failure) and ``error`` is a human-readable reason string for
            the final failure, or ``None`` when the listing succeeded.
        """
        try:
            pods = retry_call(
                lambda: self.core.list_namespaced_pod(
                    namespace,
                    _request_timeout=self.timeouts.operation_seconds,
                ).items,
                operation="list_namespaced_pod",
                retry_config=self.retries,
            )
        except ApiException as exc:
            reason = _reason(exc)
            logger.warning("Cannot list pods in %s: %s", namespace, reason)
            return [], reason
        except Exception as exc:
            reason = _reason(exc)
            logger.warning(
                "Cannot list pods in %s after retries: %s", namespace, reason
            )
            return [], reason

        results: list[PodResourceInfo] = []
        for pod in pods:
            pod_spec = pod.spec if pod.spec is not None else None
            workload_kind, workload_name = self._resolve_workload_owner(
                namespace,
                pod.metadata.owner_references,
                pod.metadata.name,
            )

            containers = pod_spec.containers if pod_spec is not None else None
            containers = containers or []
            agg = ResourceQuantities()
            container_infos: list[ContainerResourceInfo] = []

            for c in containers:
                resources = _extract_resource_quantities(c.resources or {})
                agg.cpu_millicores_request += resources.cpu_millicores_request
                agg.cpu_millicores_limit += resources.cpu_millicores_limit
                agg.memory_bytes_request += resources.memory_bytes_request
                agg.memory_bytes_limit += resources.memory_bytes_limit
                container_infos.append(
                    ContainerResourceInfo(name=c.name, resources=resources)
                )

            restarts = sum(
                (cs.restart_count or 0)
                for cs in (pod.status.container_statuses or [])
            )

            results.append(
                PodResourceInfo(
                    name=pod.metadata.name,
                    namespace=namespace,
                    node_name=pod_spec.node_name if pod_spec is not None else None,
                    workload_kind=workload_kind,
                    workload_name=workload_name,
                    labels=dict(pod.metadata.labels or {}),
                    annotations=dict(pod.metadata.annotations or {}),
                    containers=container_infos,
                    resources=agg,
                    restart_count=restarts,
                )
            )
        return results, None

    def _resolve_workload_owner(
        self,
        namespace: str,
        owner_references: list[object] | None,
        pod_name: str,
    ) -> tuple[str, str]:
        """Resolve a pod's durable workload controller.

        Deployment pods are directly owned by ReplicaSets. Patching that
        ReplicaSet would be lost on the next rollout, so follow its owner to
        the Deployment. If the lookup is unavailable, retain the immediate
        owner; the PR-plan exporter will decline to emit an unsafe patch for
        unsupported controller kinds.
        """
        owners = list(owner_references or [])
        owner = next(
            (ref for ref in owners if getattr(ref, "controller", False)),
            owners[0] if owners else None,
        )
        if owner is None:
            return "Pod", pod_name

        kind = str(getattr(owner, "kind", "Pod"))
        name = str(getattr(owner, "name", pod_name))
        if kind != "ReplicaSet":
            return kind, name

        cache_key = (namespace, name)
        if cache_key in self._replicaset_owner_cache:
            return self._replicaset_owner_cache[cache_key]

        resolved = (kind, name)
        try:
            replica_set = self.apps.read_namespaced_replica_set(
                name,
                namespace,
                _request_timeout=self.timeouts.operation_seconds,
            )
            parent_refs = list(replica_set.metadata.owner_references or [])
            parent = next(
                (
                    ref
                    for ref in parent_refs
                    if getattr(ref, "controller", False)
                    and getattr(ref, "kind", "") == "Deployment"
                ),
                None,
            )
            if parent is not None:
                resolved = ("Deployment", str(parent.name))
        except (ApiException, TimeoutError, ConnectionError) as exc:
            logger.warning(
                "Cannot resolve ReplicaSet %s/%s owner: %s",
                namespace,
                name,
                _reason(exc),
            )

        self._replicaset_owner_cache[cache_key] = resolved
        return resolved

    def get_pods(self, namespace: str) -> list[PodResourceInfo]:
        """Fetch all pods in a namespace with their resource data.

        Returns a list of ``PodResourceInfo`` objects populated with
        resource requests/limits from the pod spec. Transient API failures
        (5xx, 429, timeouts) are retried via ``retry_call`` using the
        client's ``RetryConfig``; after exhaustion the final error is
        treated as an RBAC failure and an empty list is returned.

        Use ``get_all_pods`` when you also need the per-namespace failure
        reasons surfaced as a ``ScanResult``.
        """
        pods, _error = self._collect_pods(namespace)
        return pods

    def get_all_pods(self) -> ScanResult:
        """Fetch pods across all non-excluded namespaces as a ScanResult.

        A successful scan can have an empty namespace selection. If
        namespace enumeration fails, the result records the final error.
        Pod listing errors make the scan partial when some pods were
        collected and failed when the errors leave no pods to report.
        """
        namespaces, namespace_error = self._collect_namespaces()
        if namespace_error is not None:
            return ScanResult.failure([f"get_namespaces: {namespace_error}"])

        all_pods: list[PodResourceInfo] = []
        errors: list[str] = []
        for ns in namespaces:
            pods, error = self._collect_pods(ns.name)
            all_pods.extend(pods)
            if error is not None:
                errors.append(f"{ns.name}: {error}")

        if errors and not all_pods:
            return ScanResult.failure(errors, namespaces=namespaces)
        if errors:
            return ScanResult.partial_success(all_pods, errors, namespaces=namespaces)
        return ScanResult.success(all_pods, namespaces=namespaces)

    def get_nodes_with_pods(self) -> dict[str, list[str]]:
        """Map node name to list of pod names running on it."""
        node_pods: dict[str, list[str]] = {}
        try:
            pods = self.core.list_pod_for_all_namespaces(
                _request_timeout=self.timeouts.operation_seconds
            ).items
        except ApiException as exc:
            logger.warning("Cannot list pods cluster-wide: %s", exc)
            return {}
        for pod in pods:
            node = (pod.spec.node_name or "unscheduled").strip()
            node_pods.setdefault(node, []).append(pod.metadata.name)
        return node_pods

    def close(self) -> None:
        """Release any held API client resources."""
        self._core_api = None
        self._apps_api = None
        self._replicaset_owner_cache.clear()
        self._connected = False


__all__ = [
    "K8sClient",
    "_parse_cpu_to_millicores",
    "_parse_memory_to_bytes",
    "_K8S_AVAILABLE",
]
