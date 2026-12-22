---
title: Support matrix and verification limits
description: Review kube-saver environment support, dated test evidence, and platforms or deployment paths that
  remain unverified.
---

# Support matrix and verification status

The latest checks cover kube-saver 2.1.0 on 2026-12-22 UTC. The
[dated results](support-evidence.md) include test conditions, earlier runs
and limitations. Unverified platforms may still work.

## Python and packaging

| Environment | Verification status | Evidence |
|---|---|---|
| Python 3.10, 3.11, 3.12 on Linux x86_64 | Unit tests and wheel CLI smoke checks passed | [CI for 2.1.0](https://github.com/pooyanazad/kube-saver/actions/runs/51048843173) |
| Python 3.13 | Declared in package metadata; unverified here | No dated 3.13 run collected |
| Python < 3.10 | Not supported by package metadata | `requires-python = ">=3.10"` |
| Wheel and sdist build | Verified in CI and local audit | Version 2.1.0 matched the installed CLI |
| PyPI package | Available on [PyPI](https://pypi.org/project/kube-saver/) | Check the installed release with `kube-saver version` |
| Docker image | CI checks the Linux amd64 image on kind | Verify the published version against [Docker Hub tags](https://hub.docker.com/r/pooyanazad/kube-saver/tags) |

## Operating systems and architectures

| Environment | Verification status |
|---|---|
| Ubuntu 24.04, x86_64 / linux/amd64 | Live Docker + kind smoke test passed |
| Ubuntu 26.04 on WSL2, x86_64 | Installed wheel, live kind with metrics-server and namespace Role passed |
| Other Linux distributions | Unverified live compatibility |
| Linux ARM64 | Unverified; current Docker workflow does not specify a multi-platform build |
| macOS Intel / Apple Silicon | Unverified; no dated run collected |
| Windows native | Unverified; no dated run collected |

## Containers and Kubernetes environments

| Environment | Verification status | Scope |
|---|---|---|
| Docker 28.0.4 + kind 0.23.0, Kubernetes 1.30.0 | Live smoke test passed | API access, HTML generation, doctor; no metrics-server |
| kind 0.30.0, Kubernetes 1.34.0 | Live smoke test passed | Two measured replicas with metrics-server 0.8.0 |
| Other Kubernetes versions | Unverified | No dated run collected |
| Podman, containerd, CRI-O | Unverified | No dated application run collected |
| minikube, k3d/k3s, Docker Desktop Kubernetes | Unverified | No dated run collected |
| EKS, GKE, AKS, Rancher/RKE, OpenShift | Unverified | No dated managed-cluster run collected |
| Custom controllers / CRDs | Unverified | Read-only pod discovery does not establish arbitrary controller support |

The plan exporter emits patches for Deployments, StatefulSets, and DaemonSets.
Other workload kinds do not receive an executable patch. This is a source-code
boundary, not a claim that all three have been live-tested.

## Permissions and telemetry

| Scenario | Verification status |
|---|---|
| Broad read permissions in kind CI | Live API/report/doctor smoke evidence |
| Namespace Role + `namespace_filter` | Live Role passed doctor, report, plan and notification checks |
| Restricted/denied resources | Live denial returned exit 4 without writing a report |
| Missing metrics-server | Live estimate-mode report and optional doctor warning verified |
| Fresh, missing, stale, and partial metrics samples | Live tests covered fresh and missing readings. Regression tests covered stale and partial samples |
| eBPF | Capability detection only; live probes are not implemented |

Read permissions are documented in [RBAC](rbac.md). `doctor` checks connection,
permissions and Metrics API availability; it does not establish every pod's
sample coverage or validate recommendations under representative load.

## Adding evidence

Record the UTC date, source SHA, package version, OS/architecture, Python,
Kubernetes version, identity/RBAC, metrics coverage, commands, exit codes, and
sanitized output or CI links. Separate a passing smoke check from workload/load
validation. Use the [release testing procedure](release-testing.md), and mark
skipped environments with a reason instead of filling them with PASS.
