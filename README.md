# kube-saver: Kubernetes cost estimation and resource right-sizing

Estimate Kubernetes CPU and memory costs from resource requests, metrics-server
usage, and configured pricing rates. Inspect a terminal dashboard, generate a
self-contained HTML report, or write a local resource-change plan for review.
Live scans need Kubernetes API access; generated reports can be opened offline.
No hosted kube-saver account or service is required.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/pooyanazad/kube-saver/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Kubernetes](https://img.shields.io/badge/kubernetes-%23326ce5.svg)](https://kubernetes.io/)

---

## What you get

```
┌─ kube-saver ─────────────────────────────────────────────────────┐
│ Total Monthly Waste: $406.79 │ Efficiency: 0% │ Pods: 21         │
├──────────────────────────────────────────────────────────────────┤
│ Namespace    CPU Waste   Mem Waste   Monthly $                   │
│ prod         9750m       12032Mi     $327.59                     │
│ staging      2100m        2048Mi      $68.62                     │
│ data           90m         256Mi       $3.83                     │
│ dev           100m         128Mi       $3.38                     │
│ monitoring     50m         128Mi       $3.38                     │
└──────────────────────────────────────────────────────────────────┘
```

Illustrative display only: a 0% efficiency value with estimated telemetry does not prove that workloads are idle.

- **Modeled CPU and memory costs** for namespaces, workloads, and pods
- **Interactive TUI**, k9s-style keyboard navigation, cost and recommendation views
- **Self-contained HTML report**, inline assets and no CDN; review before sharing
- **Local resource-change plans**, review files and patch commands; no GitHub PR is opened
- **Markdown spike alerts**, daily summaries written to local files, no webhook needed
- **Measured usage or estimated fallback**: metrics-server samples → request-based estimates

Cost figures are projections from configured rates and a point-in-time scan. Without metrics-server, request-based figures are upper bounds; they do not trigger right-sizing recommendations or spike alerts. They are not cloud invoices or guaranteed bill savings. See the [cost model and FAQ](https://pooyanazad.github.io/kube-saver/faq/).

---

## Screenshots

<p align="center">
  <img src="https://raw.githubusercontent.com/pooyanazad/kube-saver/main/docs/screenshots/dashboard.png" alt="kube-saver TUI dashboard" width="780" />
</p>
<p align="center"><em>Namespace overview, wastes, pods, and monthly cost at a glance.</em></p>

<p align="center">
  <img src="https://raw.githubusercontent.com/pooyanazad/kube-saver/main/docs/screenshots/cost.png" alt="kube-saver cost breakdown" width="780" />
</p>
<p align="center"><em>Per-namespace cost breakdown with CPU and memory waste.</em></p>

<p align="center">
  <img src="https://raw.githubusercontent.com/pooyanazad/kube-saver/main/docs/screenshots/recommendations.png" alt="kube-saver recommendations" width="780" />
</p>
<p align="center"><em>Candidate right-sizing recommendations with modeled savings per workload; review against representative load.</em></p>

---

## Quick start

Install [kube-saver from PyPI](https://pypi.org/project/kube-saver/) with Python 3.10 or later.
Live scans require read access to a Kubernetes cluster. Install metrics-server
for measured usage and right-sizing recommendations.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install kube-saver
kube-saver version
```

Check cluster access, then try the dashboard or generate a local report.

```bash
kube-saver doctor

# Interactive TUI, opens immediately
kube-saver

# Self-contained HTML report
kube-saver report -o cost-report.html --json cost-report.json
# Open cost-report.html in your browser

# Local PR plan with review and apply files
kube-saver pr-plan -d ./pr-files
```

See the [full getting started guide](https://pooyanazad.github.io/kube-saver/getting-started/) for kind, EKS, Docker Desktop, and generic kubeconfig.

---

## Interpreting results

Recommendations use current metrics samples, not historical peaks. They skip
estimated samples and multi-container pods. Smaller resource requests may free
cluster capacity without changing your cloud bill. Review candidate changes
against workload bursts, scheduling, and service objectives before applying them.

`pr-plan` writes files locally. Running its generated `kubectl patch` script
changes the cluster; it does not update GitOps manifests or open a GitHub PR.
See [safety and trust](https://pooyanazad.github.io/kube-saver/safety/) for the current recommendation boundaries.

## Where kube-saver fits

kube-saver focuses on local cost estimates and portable review files. For ongoing
cost allocation, historical sizing, or automatic resource updates, compare the
workflows in the [comparison guide](https://pooyanazad.github.io/kube-saver/comparison/).

---

## Who this is for

- **Platform engineers** who need to know where compute budget is leaking
- **DevOps / SRE teams** who have to communicate cost without a cloud dashboard
- **Startup teams** running Kubernetes on a tight budget
- **Solo cluster operators** who want one fast, scriptable tool

**Who this is NOT for:**
Teams that need live automated right-sizing (use VPA), billing-data ingestion (use a full cloud cost platform), or a hosted SaaS.

---

## How it stays independent

kube-saver has **no required hosted service or account**:

- HTML reports are fully self-contained (inline CSS, no CDN, works offline)
- Notifications are written to local Markdown files
- PR plans are local review/apply files; executing patches requires Kubernetes API access
- The HTTP API is loopback-only by default
- Build, test, and release workflows run through GitHub Actions

Live scans require cluster connectivity, Python dependencies, and valid credentials. Kubeconfig credential plugins may contact identity providers. Review reports for internal cluster names before sharing them.

---

## Documentation

| Document | What's inside |
|---|---|
| [Documentation index](https://pooyanazad.github.io/kube-saver/) | Browse all guides by task |
| [Cost model and FAQ](https://pooyanazad.github.io/kube-saver/faq/) | Pricing formula, telemetry, limitations |
| [Getting started](https://pooyanazad.github.io/kube-saver/getting-started/) | First-run guide for kind, EKS, Docker Desktop, generic kubeconfig |
| [CLI reference](https://pooyanazad.github.io/kube-saver/cli-reference/) | Every command, flag, JSON helper, server mode |
| [Configuration](https://pooyanazad.github.io/kube-saver/configuration/) | Currency, modeled pricing, configuration and env vars |
| [Architecture](https://pooyanazad.github.io/kube-saver/architecture/) | Module map, data flow, runtime source chain |
| [Comparison](https://pooyanazad.github.io/kube-saver/comparison/) | Workflow comparison with k9s, Goldilocks, VPA, OpenCost |
| [Safety & trust](https://pooyanazad.github.io/kube-saver/safety/) | What kube-saver will never do, RBAC, recommendation boundaries |
| [Self-contained outputs](https://pooyanazad.github.io/kube-saver/self-contained/) | Why no hosted service, output guarantees |
| [Troubleshooting](https://pooyanazad.github.io/kube-saver/troubleshooting/) | Common issues and fixes |

---

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](https://github.com/pooyanazad/kube-saver/blob/main/CONTRIBUTING.md) for workflow.

```bash
git clone https://github.com/pooyanazad/kube-saver.git
cd kube-saver
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
git checkout -b my-change
pytest tests -q
ruff check src tests
mypy src
```

## License

MIT, see [LICENSE](https://github.com/pooyanazad/kube-saver/blob/main/LICENSE).
