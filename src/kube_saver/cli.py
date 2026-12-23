"""kube-saver CLI entry point.

Subcommands::

    kube-saver              Launch the TUI dashboard (default).
    kube-saver collect      Save measured workload usage locally.
    kube-saver demo         Explore the dashboard with sample data.
    kube-saver report       Generate self-contained HTML report.
    kube-saver pr-plan      Generate local PR plan files.
    kube-saver notify       Write daily summary + spike alert files.
    kube-saver serve        Start the HTTP API server.
    kube-saver doctor       Check kubeconfig + cluster connectivity + RBAC.
    kube-saver version      Print version information.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from dataclasses import asdict
from pathlib import Path

import click

from kube_saver import __version__, exitcodes
from kube_saver.analyzers.cost_waste import CostWasteReport, analyze_cost_waste
from kube_saver.analyzers.resource_waste import (
    ResourceWasteReport,
    analyze_resource_waste,
)
from kube_saver.collectors.k8s_client import K8sClient
from kube_saver.collectors.runtime import RuntimeCollector
from kube_saver.history import RETENTION, History
from kube_saver.models.core import Recommendation, ScanResult
from kube_saver.pricing.engine import PricingEngine
from kube_saver.recommenders.engine import generate_recommendations

# ── Helpers ────────────────────────────────────────────────────────────────


def _run_analysis(history: History | None = None) -> tuple[
    ResourceWasteReport, CostWasteReport, list[Recommendation], ScanResult
]:
    """Run the full analysis pipeline.

    Returns the resource report, cost report, recommendations, and the
    ``ScanResult`` from the pod scan so callers (the HTTP server) can
    surface ``degraded`` state in their JSON response.
    """
    from kube_saver.config import load_config
    config = load_config()
    client = K8sClient(
        context=config.kubeconfig_context,
        namespace_filter=config.namespace_filter or None,
        exclude_namespaces=config.exclude_namespaces,
        timeouts=config.timeouts,
        retries=config.retries,
    )
    client.connect()
    scan = client.get_all_pods()
    pods = scan.pods

    runtime = RuntimeCollector(
        prefer_ebpf=True,
        max_metric_age_seconds=config.runtime.max_metric_age_seconds,
        timeouts=config.timeouts,
    )
    runtime_result = runtime.collect_all_pods(pods)

    resource_report = analyze_resource_waste(
        scan.namespaces,
        pods,
        metrics_available=runtime_result.metrics_available,
    )
    pricing = PricingEngine(
        provider=config.cloud_provider,
        tier=config.provider_tier,
    )
    if config.pricing_has_custom_rates():
        rates = config.pricing.normalized()
        pricing.set_rate(
            cpu_per_core_hour=(rates.cpu_per_core_hour_usd if rates.cpu_per_core_hour_usd > 0 else None),
            memory_per_gb_hour=(rates.memory_per_gb_hour_usd if rates.memory_per_gb_hour_usd > 0 else None),
        )
    cost_report = analyze_cost_waste(resource_report, pricing)
    if history is None:
        recs = generate_recommendations(resource_report, pricing, config=config)
    elif scan.partial or scan.failed:
        recs = []
    else:
        key = client.history_key()
        try:
            recs = history.analyze(key, resource_report, pricing, config)
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise click.ClickException(f"History error: {exc}") from exc
    return resource_report, cost_report, recs, scan


def _safe_run_analysis(history: History | None = None) -> tuple[
    ResourceWasteReport, CostWasteReport, list[Recommendation], ScanResult
]:
    """Run the analysis pipeline and translate failures into stable exit codes.

    Maps underlying exceptions to documented exit codes so CI and automation
    can depend on them:

    * FileNotFoundError / kubernetes ConfigException -> CONFIG_ERROR (2)
    * ConnectionError / OSError / TimeoutError     -> CONNECTION_ERROR (3)
    * ApiException (HTTP 401/403)                  -> CONNECTION_ERROR (3)
    * ApiException (any other HTTP)                -> ANALYSIS_ERROR (4)
    * Any other exception                          -> GENERAL_ERROR (1)

    A partial scan still returns its usable data with a warning. A fully
    failed scan exits with ANALYSIS_ERROR instead of writing an empty report.
    """
    # Resolve exception classes from the kubernetes package lazily so this
    # module can be imported without it installed.
    config_exc_cls: type | None = None
    api_exc_cls: type | None = None
    try:
        from kubernetes.client.rest import (  # type: ignore[import-untyped]
            ApiException as _ApiExc,
        )
        from kubernetes.config.config_exception import (  # type: ignore[import-untyped]
            ConfigException as _ConfigExc,
        )
        config_exc_cls = _ConfigExc
        api_exc_cls = _ApiExc
    except Exception:
        pass

    try:
        result = _run_analysis(history) if history else _run_analysis()
        scan = result[3]
        if scan.failed:
            detail = "; ".join(scan.errors) or "no pod data could be collected"
            click.echo(f"Error: pod scan failed — {detail}", err=True)
            raise SystemExit(exitcodes.ANALYSIS_ERROR)
        if scan.partial and history:
            click.echo("Incomplete scan. History requires a complete pod listing.", err=True)
            raise SystemExit(exitcodes.ANALYSIS_ERROR)
        if scan.partial:
            click.echo(
                f"Warning: pod scan incomplete — {'; '.join(scan.errors)}",
                err=True,
            )
        return result
    except (SystemExit, click.ClickException):
        raise
    except FileNotFoundError as exc:
        click.echo(f"Error: kubeconfig not found — {exc}", err=True)
        click.echo(
            "Run `kube-saver doctor` to diagnose, or set KUBECONFIG to a valid file.",
            err=True,
        )
        raise SystemExit(exitcodes.CONFIG_ERROR) from exc
    except RuntimeError as exc:
        # Raised by K8sClient.connect() when the kubernetes package is missing.
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(exitcodes.CONFIG_ERROR) from exc
    except BaseException as exc:
        if config_exc_cls is not None and isinstance(exc, config_exc_cls):
            click.echo(
                f"Error: kubeconfig problem — {exc}",
                err=True,
            )
            click.echo(
                "Check that your kubeconfig exists and the requested context is spelled correctly.",
                err=True,
            )
            raise SystemExit(exitcodes.CONFIG_ERROR) from exc
        if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
            click.echo(
                f"Error: cannot reach the Kubernetes API — {exc}",
                err=True,
            )
            click.echo(
                "Run `kube-saver doctor` to check connectivity. "
                "If running in a container, verify the kubeconfig mount.",
                err=True,
            )
            raise SystemExit(exitcodes.CONNECTION_ERROR) from exc
        if api_exc_cls is not None and isinstance(exc, api_exc_cls):
            status = getattr(exc, "status", None) or "unknown"
            if status in (401, 403):
                click.echo(
                    f"Error: API auth failure (HTTP {status}) — {exc}",
                    err=True,
                )
                click.echo(
                    "Check RBAC permissions. See: kube-saver doctor",
                    err=True,
                )
                raise SystemExit(exitcodes.CONNECTION_ERROR) from exc
            click.echo(
                f"Error: Kubernetes API returned HTTP {status} — {exc}",
                err=True,
            )
            raise SystemExit(exitcodes.ANALYSIS_ERROR) from exc
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(exitcodes.GENERAL_ERROR) from exc


# ── Root group ────────────────────────────────────────────────────────────


@click.group(invoke_without_command=True)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """kube-saver: Kubernetes cost & waste analyzer."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(tui)


# ── TUI (default) ────────────────────────────────────────────────────────


@cli.command()
def demo() -> None:
    """Explore a sample cluster offline, without credentials."""
    from kube_saver.tui.app import KubeSaverApp

    KubeSaverApp(demo=True).run()


@cli.command()
def tui() -> None:
    """Launch the interactive TUI dashboard (default)."""
    from kube_saver.config import load_config
    try:
        from kube_saver.tui.app import KubeSaverApp
    except ImportError as exc:
        click.echo(f"Error: TUI dependencies missing: {exc}", err=True)
        click.echo("Install with: pip install kube-saver", err=True)
        raise SystemExit(1) from exc

    config = load_config()
    app = KubeSaverApp(config)
    app.run()


def _duration(value: str) -> int:
    match = re.fullmatch(r"([1-9][0-9]{0,6})([smhd])", value)
    if not match:
        raise click.BadParameter("Use a positive duration such as 5m, 24h or 7d.")
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]]


def _database(path: Path | None) -> Path:
    return path or Path.home() / ".kube-saver" / "history.db"


def _history(period: str | None, database: Path | None) -> History | None:
    if period is None:
        if database:
            raise click.UsageError("--database requires --period for historical sizing.")
        return None
    seconds = _duration(period)
    if not 3600 <= seconds <= RETENTION:
        raise click.BadParameter("Choose a period between 1h and 30d.", param_hint="--period")
    return History(_database(database), seconds)


_database_option = click.option(
    "--database", type=click.Path(path_type=Path, dir_okay=False),
    help="SQLite sample file (default: ~/.kube-saver/history.db).",
)
_period_option = click.option(
    "--period", help="Size requests using local history, for example 24h or 7d.",
)


@cli.command()
@_database_option
@click.option("--interval", default="5m", show_default=True, help="Time between scans.")
@click.option("--once", is_flag=True, help="Collect one snapshot and exit.")
def collect(interval: str, database: Path | None, once: bool) -> None:
    """Record measured workload usage locally until interrupted."""
    delay = _duration(interval)
    if not 15 <= delay <= 86400:
        raise click.BadParameter("Choose an interval between 15s and 1d.", param_hint="--interval")
    history = History(_database(database))
    while True:
        _safe_run_analysis(history)
        click.echo(f"Recorded {history.recorded} workloads in {history.path}")
        if not history.recorded:
            click.echo("No eligible readings. Check metrics-server and single-container coverage.", err=True)
        if once:
            return
        time.sleep(delay)


# ── Report ────────────────────────────────────────────────────────────────


def _same_file(first: Path, second: Path) -> bool:
    """Compare new paths by name and existing files by identity, including hard links."""
    try:
        return first.resolve() == second.resolve() or first.samefile(second)
    except FileNotFoundError:
        return False
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(f"Cannot compare {first} and {second}: {exc}") from exc


def _write_report(path: Path, content: str, *, saved_html: Path | None = None) -> None:
    try:
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        message = f"Cannot write {path}: {exc.strerror or exc}"
        if saved_html:
            message += f"\nHTML report saved to {saved_html}"
        raise click.ClickException(message) from exc


_report_path = click.Path(path_type=Path, readable=False)


@cli.command()
@click.option(
    "-o", "--output", default="kube-saver-report.html", type=_report_path,
    help="Output HTML file path.",
)
@click.option("--json", "json_output", type=_report_path, help="Also write a JSON report.")
@_period_option
@_database_option
def report(
    output: Path, json_output: Path | None, period: str | None, database: Path | None
) -> None:
    """Generate a self-contained HTML executive report."""
    history = _history(period, database)
    if json_output and _same_file(output, json_output):
        raise click.UsageError(
            f"HTML and JSON reports need different paths: {output} and {json_output}"
        )
    default_db = _database(None)
    for path in (output, json_output):
        if path is None:
            continue
        if _same_file(path, default_db) or (database and _same_file(path, database)):
            raise click.UsageError(
                f"Choose a path separate from the history database: {path}"
            )

    resource_report, cost_report, recs, scan = _safe_run_analysis(history)
    from kube_saver.exporters.report_generator import generate_html_report
    result = generate_html_report(
        resource_report, cost_report, recs, degraded_errors=scan.errors, history=history
    )
    _write_report(output, result.html)
    if json_output:
        from kube_saver.exporters.json_output import build_json_report

        payload = build_json_report(
            cluster=None,
            resource_report=resource_report,
            cost_report=cost_report,
            recommendations=recs,
            degraded=scan.partial,
            degraded_errors=scan.errors,
        )
        if history:
            payload["history"] = {
                "period_seconds": history.period,
                "workloads": [asdict(workload) for workload in history.workloads or []],
            }
        _write_report(json_output, json.dumps(payload, indent=2) + "\n", saved_html=output)

    click.echo(f"Report written to {output}")
    if json_output:
        click.echo(f"JSON report written to {json_output}")


# ── PR Plan ───────────────────────────────────────────────────────────────


@cli.command("pr-plan")
@click.option("-d", "--dir", "out_dir", default=".kube-saver", help="Output directory for plan files.")
@_period_option
@_database_option
def pr_plan(out_dir: str, period: str | None, database: Path | None) -> None:
    """Generate local PR plan files (summary, patches, review)."""
    history = _history(period, database)
    _, _, recs, _ = _safe_run_analysis(history)
    from kube_saver.exporters.pr_generator import apply_plan_locally, generate_pr_plan
    plan = generate_pr_plan(recs, period=period)
    if history and any(
        (Path(out_dir) / name).resolve() == history.path.resolve() for name in plan.files
    ):
        raise click.UsageError("Choose a plan directory separate from the history database.")
    path = apply_plan_locally(plan, output_dir=out_dir)
    click.echo(f"PR plan written to {path}/")
    click.echo("  - summary.md")
    click.echo("  - apply-patches.sh")
    click.echo("  - README.md")
    click.echo("  - review.txt")


# ── Notify ────────────────────────────────────────────────────────────────


@cli.command()
@click.option("-d", "--dir", "out_dir", default="kube-saver-notifications", help="Output directory.")
@click.option("--threshold", default=100.0, help="Monthly USD threshold for spike alerts.")
def notify(out_dir: str, threshold: float) -> None:
    """Write daily summary + spike alert Markdown files to disk."""
    resource_report, cost_report, _recs, scan = _safe_run_analysis()
    from kube_saver.exporters.notifier import (
        build_daily_summary,
        build_spike_alert,
        write_notification,
    )

    summary = build_daily_summary(
        resource_report, cost_report, degraded_errors=scan.errors
    )
    path = write_notification(summary, output_dir=out_dir)
    click.echo(f"Daily summary: {path}")

    spike = (
        build_spike_alert(cost_report, threshold_monthly_usd=threshold)
        if resource_report.complete_coverage
        and resource_report.metrics_available
        and not scan.partial
        else None
    )
    if spike is not None:
        path = write_notification(spike, output_dir=out_dir)
        click.echo(f"Spike alert:   {path}")
    else:
        if scan.partial or not resource_report.complete_coverage:
            click.echo("No spike alert (incomplete scan or runtime metrics unavailable)")
        else:
            click.echo(f"No spike alert (waste under ${threshold:.2f} threshold)")


# ── Serve ─────────────────────────────────────────────────────────────────


@cli.command()
@click.option("-p", "--port", default=8080, help="Port to listen on.")
@click.option("-b", "--bind", default="127.0.0.1", help="Address to bind to (default: loopback only).")
@click.option("--expose", is_flag=True, default=False, help="Confirm that you want to expose the API on the network.")
def serve(port: int, bind: str, expose: bool) -> None:
    """Start the HTTP API server.

    By default the API binds to 127.0.0.1 (loopback only) and is only
    reachable from the local machine. The API has no authentication, so
    exposing it on a network interface without a reverse proxy is unsafe.
    """
    from kube_saver.server import build_server

    is_loopback = bind in ("127.0.0.1", "localhost", "::1")

    if bind == "0.0.0.0":
        if not expose:
            click.echo(
                "Error: binding to 0.0.0.0 exposes the API on ALL network interfaces.\n"
                "The kube-saver API has no authentication — do this only behind a reverse proxy.\n\n"
                "If you understand the risk, use --expose to confirm.",
                err=True,
            )
            raise SystemExit(exitcodes.CONFIG_ERROR)
        click.echo(
            "WARNING: Binding to 0.0.0.0 — the API is reachable from every network interface.\n"
            "         No authentication is enforced. Use a reverse proxy with TLS and auth.",
            err=True,
        )
    elif not is_loopback:
        if not expose:
            click.echo(
                f"Error: binding to {bind} exposes the API on the network.\n"
                "The kube-saver API has no authentication.\n\n"
                "Use --expose to confirm, or leave the default loopback bind.",
                err=True,
            )
            raise SystemExit(exitcodes.CONFIG_ERROR)
        click.echo(
            f"WARNING: Binding to {bind} — the API is reachable on this network interface.\n"
            "         No authentication is enforced. Use a reverse proxy with TLS and auth.",
            err=True,
        )
    else:
        click.echo(f"API bound to loopback ({bind}) — only local access permitted.")

    def _build_report() -> dict[str, object]:
        rr, cr, recs, scan = _safe_run_analysis()
        from kube_saver.exporters.json_output import build_json_report
        from kube_saver.models.core import ClusterInfo
        return build_json_report(
            cluster=ClusterInfo(name="", context=""),
            resource_report=rr,
            cost_report=cr,
            recommendations=recs,
            degraded=scan.partial or scan.failed,
            degraded_errors=scan.errors,
        )

    server = build_server(report_builder=_build_report, host=bind, port=port)
    click.echo(f"kube-saver API listening on http://{bind}:{port}")
    click.echo("Endpoints: /healthz  /readyz  /api/v1/report  /openapi.json")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        click.echo("\nShutting down.")
        server.shutdown()


# ── Doctor ────────────────────────────────────────────────────────────────


@cli.command()
@click.option("-c", "--context", default=None, help="Kubeconfig context to check (default: current).")
def doctor(context: str | None) -> None:
    """Check kubeconfig, context, cluster connectivity, and required permissions."""
    from kube_saver.config import load_config
    from kube_saver.doctor import run_doctor

    config = load_config()
    context = context or config.kubeconfig_context
    use_color = sys.stdout.isatty()
    if config.namespace_filter:
        report = run_doctor(
            context=context,
            timeouts=config.timeouts,
            namespace_filter=config.namespace_filter,
        )
    else:
        report = run_doctor(context=context, timeouts=config.timeouts)
    click.echo(report.render(use_color=use_color))
    if not report.ok:
        raise SystemExit(exitcodes.GENERAL_ERROR)


# ── Version ───────────────────────────────────────────────────────────────


@cli.command()
def version() -> None:
    """Print kube-saver version."""
    click.echo(f"kube-saver {__version__}")


def main() -> int:
    """Entry point for ``kube-saver`` console script."""
    cli()
    return 0


if __name__ == "__main__":
    sys.exit(main())
