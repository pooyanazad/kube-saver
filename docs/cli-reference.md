---
title: CLI reference
description: Supported kube-saver commands, flags, output files, exit codes, local HTTP API routes, and selected
  Python exporter helpers.
---

# CLI reference

Commands, supported flags, and selected Python helpers from the source checkout.
Use your installed command's `--help` to check released-package behavior.

## Commands

### `kube-saver` (default: TUI)

Launch the interactive terminal dashboard.

```bash
kube-saver
kube-saver tui
```

Key bindings inside the TUI:

| Key | Action |
|---|---|
| `1` | Namespace overview (default view) |
| `2` | Cost breakdown |
| `3` | Recommendations |
| `Enter` | Drill into the selected namespace or pod |
| `/` | Search / filter |
| `r` | Refresh data |
| `q` | Quit |

### `kube-saver demo`

Explore the same dashboard with a fixed set of sample workloads.
Refresh reloads the sample. No credentials or network connection are needed.

### Usage history

Run `kube-saver collect --interval 5m` in the foreground. Stop with Ctrl+C.
Use `kube-saver collect --once` for one scheduled scan. The default delay is
five minutes after each scan. Intervals range from 15s to 1d. A failed or
partial pod scan stops collection with a nonzero exit code.

After collecting through a representative week, use the same cluster context.

```bash
kube-saver report --period 7d -o week.html --json week.json
kube-saver pr-plan --period 7d -d ./review
```

Both commands still read the cluster. Without `--period` they use a snapshot.
The period accepts whole seconds, minutes, hours or days from 1h to 30d.
A partial pod listing aborts a historical review. Missing readings block
suggestions for the affected workload.

**Storage.** All three commands accept `--database PATH` for a local SQLite
file. The default is `~/.kube-saver/history.db`. Collection removes samples
older than 30 days. Each record contains a context and API endpoint fingerprint,
namespace, controller kind and name, container name, timestamp, CPU and memory.
Protect the file as cluster data. Use a fresh file if you reuse an endpoint and
context for a new cluster, or recreate an unrelated workload under the same name.

**Samples.** Each scan keeps the highest CPU and highest memory reading among
the observed replicas of each single-container workload. All replicas need
readings. Duplicate timestamps count once. JSON `history.workloads` reports
sample count, span in seconds, coverage and distributions in millicores and
bytes. P95 and P99 use nearest rank. HTML displays memory in MiB.

**Coverage.** Split the requested period into 24 equal parts. At least 24
samples must cover 20 parts including the first and last. With less data
the report shows insufficient coverage and skips that workload. Covering
all 24 parts with at least 100 samples earns high coverage. Other eligible
workloads get medium coverage. These thresholds describe sampling, not
statistical certainty.

**Sizing.** The higher of the live reading and the stored peak for each
resource goes through the usual headroom, floors and exclusions. Requests
and unused capacity still reflect the live scan. The TUI uses snapshots.

### `kube-saver report`

Generate a self-contained HTML executive report.

```bash
kube-saver report -o cost-report.html
```

| Flag | Description |
|---|---|
| `-o, --output PATH` | Output HTML file path (default: `kube-saver-report.html`) |
| `--json PATH` | Also write a JSON summary alongside the HTML |

Use separate files for HTML and JSON. Both paths must also be separate from
`~/.kube-saver/history.db`, even without `--period`, and from any database
you select with `--database`. If the JSON write fails, the command exits
with an error and tells you where it saved the HTML report.

The JSON `summary` gives the measured and total pod counts, CPU efficiency,
and monthly estimates for requests, unused capacity and suggested reductions.
Without readings, unused capacity and suggested reductions are `null`.
Raw numeric totals sum measured pods only for waste. Check `has_usage_data`
before interpreting zeros on individual pods. Efficiency needs a measured CPU request.

A completely failed pod scan exits with code 4 and writes no report. A partial scan writes a report with a warning and marks the JSON as degraded.

The HTML is fully portable, no CDN, no external assets, works in any browser offline.

### `kube-saver pr-plan`

Generate local PR plan files: human-readable summary, review file, and an apply script.

```bash
kube-saver pr-plan -d ./pr-files
```

| Flag | Description |
|---|---|
| `-d, --dir PATH` | Output directory (created if missing) |

Files produced:

| File | Purpose |
|---|---|
| `summary.md` | One-page summary of recommendations and savings |
| `review.txt` | Detailed change list with current vs. suggested values and reasoning |
| `apply-patches.sh` | Bash script with the recommended resource changes (does **not** auto-apply, review first) |
| `README.md` | Context and instructions for the reviewer |

Before applying a reviewed plan, verify that a named kubectl context identifies
the scanned cluster, then set `KUBE_SAVER_APPLY_CONTEXT` to that name.
The script requires it and stops on the first failed patch.

### `kube-saver notify`

Write daily summary and spike alert Markdown files to disk.

```bash
kube-saver notify -d ./alerts --threshold 250
```

| Flag | Description |
|---|---|
| `-d, --dir PATH` | Output directory (created if missing) |
| `--threshold USD` | Monthly USD threshold above which a spike alert is written (default: 100) |

Spike alerts require current usage metrics for every scanned pod and a complete scan. The daily summary still records request-based estimates when metrics are unavailable.

### `kube-saver serve`

Start the read-only HTTP API on loopback.

```bash
kube-saver serve -p 8080 -b 127.0.0.1
```

| Flag | Description |
|---|---|
| `-p, --port PORT` | TCP port (default: 8080) |
| `-b, --bind HOST` | Bind address (default: 127.0.0.1, loopback only) |
| `--expose` | Confirm binding to a non-loopback address |

The API provides `GET /healthz`, `/readyz`, `/api/v1/report`, and `/openapi.json`. Each report request scans the cluster. It is not an OAuth-aware public API. Binding to a non-loopback address requires `--expose`; put it behind a reverse proxy with auth, see [Safety & trust](safety.md#http-api).

### `kube-saver version`

Print the installed version and exit.

```bash
kube-saver version
```

### `kube-saver doctor`

Check kubeconfig, connectivity, RBAC, and Metrics API availability. Use `--context NAME` to override the configured scan context. If `namespace_filter` is configured, RBAC and metrics checks target those namespaces. Missing metrics permissions or an unavailable metrics-server are reported as optional because request-based estimates still work. This checks API availability, not fresh sample coverage for every pod.

---

## Python helpers

For automation that needs to embed kube-saver's outputs in another tool:

### Render a default config YAML

```bash
python3 -c "from kube_saver.config import default_config_yaml; print(default_config_yaml())"
```

### Build a JSON report from custom inputs

```python
from kube_saver.exporters.json_output import build_json_report

report = build_json_report(
    cluster=None,
    resource_report=None,
    cost_report=None,
    recommendations=[],
)
print(report)
```

### Run the API server programmatically

```python
from kube_saver.server import build_server

server = build_server(lambda: {"status": "ok"}, port=8080)
server.serve_forever()
```

---

## Exit codes

All commands use stable exit codes for automation:

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Generic failure (see stderr) |
| `2` | Invalid configuration |
| `3` | Cluster unreachable or API authentication failed |
| `4` | Analysis or pod collection failed |

---

## Context and configuration

The CLI has no global options. Set these environment variables before a command, or use the config files described in [Configuration](configuration.md):

| Setting | Description |
|---|---|
| `KUBE_SAVER_CONTEXT` | kubeconfig context for scans, doctor, and the TUI |
| `KUBECONFIG` | kubeconfig file path |
| `~/.kube-saver/config.yaml` | User config file |
| `.kube-saver.yaml` | Project config file |

`doctor` alone accepts `-c, --context` to check a named context. Every command accepts `--help`.

---

## See also

- [Configuration](configuration.md)
- [Architecture](architecture.md)
- [Troubleshooting](troubleshooting.md)
