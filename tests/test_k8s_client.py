"""Tests for kube-saver K8s client parsing helpers and connection validation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kube_saver.collectors.k8s_client import (
    ApiException,
    K8sClient,
    _extract_resource_quantities,
    _parse_cpu_to_millicores,
    _parse_memory_to_bytes,
)


class TestParseCpu:
    def test_millicores(self) -> None:
        assert _parse_cpu_to_millicores("500m") == 500.0

    def test_full_cores(self) -> None:
        assert _parse_cpu_to_millicores("2") == 2000.0
        assert _parse_cpu_to_millicores("1") == 1000.0

    def test_decimal_cores(self) -> None:
        assert _parse_cpu_to_millicores("0.5") == 500.0
        assert _parse_cpu_to_millicores("2.5") == 2500.0

    @pytest.mark.parametrize(("value", "expected"), [
        ("2000m", 2000.0), ("0", 0.0), ("0m", 0.0),
        ("500u", 0.5), ("1u", 0.001),
        ("500n", 0.0005), ("1n", 0.000001),
        ("1k", 1_000_000.0), ("1Ki", 1_024_000.0),
        ("1e-3", 1.0), (" 500m ", 500.0),
    ])
    def test_quantity_units(self, value: str, expected: float) -> None:
        assert _parse_cpu_to_millicores(value) == pytest.approx(expected)

    @pytest.mark.parametrize("value", [None, "", " ", "\t\n"])
    def test_empty_returns_zero(self, value: str | None, caplog) -> None:
        assert _parse_cpu_to_millicores(value) == 0.0
        assert not caplog.records

    @pytest.mark.parametrize("value", [
        "abc m", "abcm", "abcn", "abcu", "m", "n", "u", "500mm", "500mu",
        "500nm", "500x", "1ki", "1.2.3", "--1", "-1", "-500m", "-500u",
        "-500n", "-1e-9999", "NaN", "NaNm", "sNaN", "Infinity", "-Infinity",
        "inf", "infm", "1e309", "1e306", "1e999999m", "1e1000000k",
        "1e999999999999999999999",
    ])
    def test_invalid_returns_zero_with_warning(self, value: str, caplog) -> None:
        assert _parse_cpu_to_millicores(value) == 0.0
        assert len(caplog.records) == 1
        assert caplog.records[0].levelname == "WARNING"
        assert "CPU value" in caplog.records[0].message
        assert repr(value) in caplog.records[0].message


@pytest.mark.parametrize("as_object", [False, True])
@pytest.mark.parametrize(("cpu_request", "cpu_limit", "expected_request", "expected_limit"), [
    ("500u", "500n", 0.5, 0.0005),
    ("abc m", "-1", 0.0, 0.0),
    ("NaN", "1e306", 0.0, 0.0),
    (None, "", 0.0, 0.0),
])
def test_extract_cpu_requests_and_limits(
    as_object: bool, cpu_request: str | None, cpu_limit: str | None,
    expected_request: float, expected_limit: float,
) -> None:
    spec = {
        "requests": {"cpu": cpu_request, "memory": "256Mi"},
        "limits": {"cpu": cpu_limit, "memory": "1Gi"},
    }
    resource_spec = SimpleNamespace(**spec) if as_object else spec

    quantities = _extract_resource_quantities(resource_spec)

    assert quantities.cpu_millicores_request == pytest.approx(expected_request)
    assert quantities.cpu_millicores_limit == pytest.approx(expected_limit)
    assert quantities.memory_bytes_request == 256 * 1024**2
    assert quantities.memory_bytes_limit == 1024**3


class TestParseMemory:
    @pytest.mark.parametrize(("value", "expected"), [
        ("512Ki", 512 * 1024), ("256Mi", 256 * 1024**2), ("4Gi", 4 * 1024**3),
        ("1Ti", 1024**4), ("1Pi", 1024**5), ("1Ei", 1024**6),
        ("1k", 1000), ("1000K", 1_000_000), ("1M", 1000**2), ("1G", 1000**3),
        ("1T", 1000**4), ("1P", 1000**5), ("1E", 1000**6),
        ("3000m", 3), ("3500000u", 3), ("4000000000n", 4),
        ("1024", 1024), ("0", 0), (" +.5E3 ", 500), ("1e-3", 0),
        ("1.5Gi", 1536 * 1024**2), ("0.1Ki", 102), ("1.2345k", 1234),
        ("1.999", 1), ("0.999", 0), ("0.99999999999999999999999999999Ki", 1023),
        ("9007199254740993", 2**53 + 1), ("9223372036854775807", 2**63 - 1),
    ])
    def test_supported_quantities(self, value: str, expected: int, caplog) -> None:
        assert _parse_memory_to_bytes(value) == expected
        assert not caplog.records

    @pytest.mark.parametrize("value", [None, "", " ", "\t\n"])
    def test_empty_returns_zero(self, value: str | None, caplog) -> None:
        assert _parse_memory_to_bytes(value) == 0
        assert not caplog.records

    @pytest.mark.parametrize("value", [
        "abcMi", "Mi", "1MiB", "1ki", "1ni", "1 Mi", "1_000", "1.2.3", "1e3Mi",
        "-1", "-0.1Mi", "-1e-999999", "-500m", "NaN", "NaNMi", "Infinity", "infMi",
        "-Infinity", "1e1000000", "1e999999999999999999999", "9223372036854775808", "8Ei",
    ])
    def test_invalid_returns_zero_with_warning(self, value: str, caplog) -> None:
        assert _parse_memory_to_bytes(value) == 0
        assert len(caplog.records) == 1
        assert caplog.records[0].levelname == "WARNING"
        assert caplog.records[0].message == f"Unparseable memory value: {value!r}"


@pytest.mark.parametrize("as_object", [False, True])
@pytest.mark.parametrize(("request_value", "limit_value", "request_bytes", "limit_bytes"), [
    ("1.5Gi", "2G", 1536 * 1024**2, 2_000_000_000),
    ("abcMi", "1Gi", 0, 1024**3),
    ("256Mi", "Infinity", 256 * 1024**2, 0),
    ("-1", "1MiB", 0, 0),
    (None, "", 0, 0),
])
def test_extract_memory_requests_and_limits(
    as_object: bool, request_value: str | None, limit_value: str | None,
    request_bytes: int, limit_bytes: int,
) -> None:
    spec = {
        "requests": {"memory": request_value},
        "limits": {"memory": limit_value},
    }
    resource_spec = SimpleNamespace(**spec) if as_object else spec

    quantities = _extract_resource_quantities(resource_spec)

    assert quantities.memory_bytes_request == request_bytes
    assert quantities.memory_bytes_limit == limit_bytes


# ── Fast-fail connection tests (B5) ────────────────────────────────────────


class TestK8sClientConnect:
    """Verify that K8sClient.connect() fails fast with clear messages."""

    def test_connect_without_kubeconfig_uses_incluster(self, monkeypatch, tmp_path) -> None:
        monkeypatch.delenv("KUBECONFIG", raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from kube_saver.collectors import k8s_client as kmod

        fake_client = MagicMock()
        fake_config = MagicMock()
        monkeypatch.setattr(kmod, "_K8S_AVAILABLE", True)
        monkeypatch.setattr(kmod, "k8s_client", fake_client)
        monkeypatch.setattr(kmod, "k8s_config", fake_config)

        client = K8sClient()
        client.connect()

        fake_config.load_incluster_config.assert_called_once_with()
        fake_config.load_kube_config.assert_not_called()

    def test_connect_with_missing_explicit_kubeconfig_fails(self, monkeypatch, tmp_path) -> None:
        missing = tmp_path / "missing"
        monkeypatch.setenv("KUBECONFIG", str(missing))

        client = K8sClient()
        with pytest.raises(FileNotFoundError, match="Kubeconfig not found"):
            client.connect()

    def test_connect_bad_context_fails_fast(self, monkeypatch, tmp_path) -> None:
        """ConfigException raised immediately when context does not exist."""
        import sys
        import types
        from unittest.mock import MagicMock

        cfg = tmp_path / "config"
        cfg.write_text("apiVersion: v1\n")
        monkeypatch.setenv("KUBECONFIG", str(cfg))

        fake_client = MagicMock(name="k8s_client")
        fake_config = MagicMock(name="k8s_config")
        fake_config.ConfigException = type("ConfigException", (Exception,), {})
        fake_config.list_kube_config_contexts.return_value = (
            [{"name": "dev"}, {"name": "staging"}],
            {"name": "dev"},
        )

        fake_pkg = types.ModuleType("kubernetes")
        fake_pkg.client = fake_client
        fake_pkg.config = fake_config
        monkeypatch.setitem(sys.modules, "kubernetes", fake_pkg)
        monkeypatch.setitem(sys.modules, "kubernetes.client", fake_client)
        monkeypatch.setitem(sys.modules, "kubernetes.config", fake_config)

        from kube_saver.collectors import k8s_client as kmod

        # Force the module to think kubernetes is available.
        monkeypatch.setattr(kmod, "_K8S_AVAILABLE", True)
        monkeypatch.setattr(kmod, "k8s_client", fake_client)
        monkeypatch.setattr(kmod, "k8s_config", fake_config)

        client = K8sClient(context="production")
        with pytest.raises(fake_config.ConfigException, match="production"):
            client.connect()

    def test_resolve_kubeconfig_path_explicit(self, monkeypatch, tmp_path) -> None:
        cfg = tmp_path / "myconfig"
        cfg.write_text("apiVersion: v1\n")
        monkeypatch.setenv("KUBECONFIG", str(cfg))
        assert K8sClient._resolve_kubeconfig_path() == str(cfg)

    def test_resolve_kubeconfig_path_default(self, monkeypatch, tmp_path) -> None:
        monkeypatch.delenv("KUBECONFIG", raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        expected = str(tmp_path / ".kube" / "config")
        assert K8sClient._resolve_kubeconfig_path() == expected


def test_resolves_replicaset_to_deployment_and_caches_result() -> None:
    apps = MagicMock()
    apps.read_namespaced_replica_set.return_value = SimpleNamespace(
        metadata=SimpleNamespace(
            owner_references=[
                SimpleNamespace(
                    kind="Deployment",
                    name="api",
                    controller=True,
                )
            ]
        )
    )
    client = K8sClient()
    client._apps_api = apps
    client._connected = True
    owner = SimpleNamespace(
        kind="ReplicaSet",
        name="api-7dcf8d",
        controller=True,
    )

    first = client._resolve_workload_owner("prod", [owner], "api-7dcf8d-abc")
    second = client._resolve_workload_owner("prod", [owner], "api-7dcf8d-def")

    assert first == ("Deployment", "api")
    assert second == first
    apps.read_namespaced_replica_set.assert_called_once()


def test_explicit_namespace_filter_works_without_cluster_namespace_permission() -> None:
    core = MagicMock()
    core.list_namespace.side_effect = ApiException(status=403, reason="Forbidden")
    client = K8sClient(
        namespace_filter=["prod", "staging"],
        exclude_namespaces={"staging"},
    )
    client._core_api = core
    client._connected = True

    namespaces = client.get_namespaces()

    assert [ns.name for ns in namespaces] == ["prod"]
