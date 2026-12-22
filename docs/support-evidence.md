---
title: Dated support test evidence
description: Inspect recorded source revisions, Python checks, wheel smoke tests, and Docker kind evidence with
  explicit limits on measured and platform coverage.
---

# Dated support evidence

## 2.1.0 verification on 2026-12-22 UTC

The [merged revision](https://github.com/pooyanazad/kube-saver/commit/3b4865e952971df3d702e75bd4b91bc8a43ee660)
passed [CI](https://github.com/pooyanazad/kube-saver/actions/runs/51048843173)
on Python 3.10, 3.11 and 3.12. This included wheel installation, version and
checksum checks, and a Docker report against kind. The packaged README and
Python modules matched the checkout.

A separate run used the installed wheel on Ubuntu 26.04, x86_64 under WSL2,
Python 3.12.16, Docker Desktop, kind 0.30.0 and Kubernetes 1.34.0. The suite
passed 582 tests locally. Ruff, mypy and the [documentation checks](https://github.com/pooyanazad/kube-saver/actions/runs/51048843160)
also passed.

| Check | Observed result |
|---|---|
| Before installing metrics-server | `report` exited 0 with 0/3 readings. Requested cost was available, unused cost was null and there were no suggestions. |
| With metrics-server 0.8.0 | `scripts/verify-install.sh` passed 12 checks as the kind administrator and again under a namespace Role. |
| Namespace Role | A service account with the repository's example Role and `namespace_filter: [shop]` passed `doctor`. The two checkout replicas both had readings. `report` and `pr-plan` exited 0. |
| Access denied | The same account targeting an unauthorized namespace got exit 4 from `report`. No HTML was written. |
| History | `collect --once` and `report --period 1d` exited 0. One sample gave insufficient coverage and no suggestions. |
| Interface | Both the offline demo and live dashboard opened pod details and recommendations. Chromium rendered the offline HTML reports. |

The idle test Deployment requested 500m CPU and 512Mi per replica. The
snapshot suggested 250m and 256Mi per replica. No patch was applied.
We tested peak sizing with controlled timestamps and readings. This run
did not measure a week of production load or a change in cloud charges.
No managed test cluster was available.

## Earlier verification

The following records cover the stated revisions and dates. For current
installation options, see [Getting started](getting-started.md).

## 2.0.0 main: b2f0fdf — 2026-10-09 UTC

[CI run 37931841554](https://github.com/pooyanazad/kube-saver/actions/runs/37931841554)
passed for `b2f0fdfc54fb13621c602373b7a5b91a8d483c3f`. All eleven validation
jobs passed; GitHub release and Docker publication jobs were skipped.

- Python 3.10–3.12 unit tests passed. The
  [3.12 log](https://github.com/pooyanazad/kube-saver/actions/runs/37931841554/job/113824207428)
  records `387 passed` at 12:43:21 UTC.
- Ruff, mypy, wheel/sdist build, artifact/checksum validation, and wheel CLI smoke
  checks on Python 3.10–3.12 passed. The
  [3.12 wheel check](https://github.com/pooyanazad/kube-saver/actions/runs/37931841554/job/113824496694)
  records `kube-saver 2.0.0`.
- The [Docker/kind smoke log](https://github.com/pooyanazad/kube-saver/actions/runs/37931841554/job/113824496583)
  records CLI 2.0.0, Kubernetes server 1.30.0, and a 3,458-byte HTML report.
  Metrics-server returned HTTP 404; doctor passed required checks with an optional
  missing-metrics warning. This verifies API access and request-based estimates,
  not measured right-sizing or meaningful workload savings.
- Managed EKS/GKE/AKS, live namespace Role authorization, and representative-load
  sizing were not run in this release preparation: no such cluster access was
  available. Mocked tests do not establish live support for those environments.

The public PyPI JSON endpoint for `kube-saver` returned HTTP 404 on this date.
This is a dated availability observation, not proof that the package name can
be registered. No PyPI publication or fresh Docker Hub pull was verified.

## Previous main: adef5ff

[CI run 37856985522](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522)
completed successfully at 2026-10-08 23:03:15 UTC for
`adef5ff8f14037567584cbce16b8e75feed3df69`.

| Check | Dated result | Primary record |
|---|---|---|
| Unit suite, Python 3.10 / 3.11 / 3.12 | Passed; 3.12 log reports 321 tests | [3.10](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583416163), [3.11](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583416459), [3.12](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583416312) |
| Wheel CLI smoke, Python 3.10.22 / 3.11.17 / 3.12.15 | Passed; version/help and graceful missing-kubeconfig checks | [3.10](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583637808), [3.11](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583637806), [3.12](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583637732) |
| Docker build and live kind report/doctor | Passed, 23:03:14 UTC | [Docker job](https://github.com/pooyanazad/kube-saver/actions/runs/37856985522/job/113583637673) |

The Docker log records Ubuntu 24.04.5 LTS x86_64, Docker 28.0.4, kind 0.23.0,
`kindest/node:v1.30.0`, API server 1.30.0, and CLI `kube-saver 1.3.0`.
It used host networking and a host-user override to write a bind-mounted report.
The generated HTML was 3,458 bytes. Size is a smoke check, not a quality or
performance benchmark.

Metrics-server returned HTTP 404; doctor reported an optional warning and all
required checks passed. This demonstrates API access and estimate-mode report
creation, not measured sizing, meaningful workload savings, interactive TUI
behavior, the revised Job/fsGroup example, or namespace Role authorization.

## Audit fixes: local checks

On 2026-10-08 UTC, Python 3.12.14 checks for runtime draft
[#32](https://github.com/pooyanazad/kube-saver/pull/32) passed 336 tests, Ruff and
mypy (38 source files). The final built wheel was compared byte-for-byte with
all runtime Python source files. Release draft
[#33](https://github.com/pooyanazad/kube-saver/pull/33) passed 328 tests, Ruff and
mypy (39 files), plus matching/mismatching checks using real wheel/sdist artifacts
and an installed-wheel CLI.

These local tests use mocks for Kubernetes interactions. No Docker, kubectl,
kind, or managed-cluster access was available in the audit environment. PR CI
results must be assessed separately at the actual draft commit.

Hosted CI was then verified for both draft commits on 2026-10-08 UTC:

| Draft | Checked head SHA | Result and scope |
|---|---|---|
| Runtime #32 | `53e561a8beef8c7991ab76bd3800a4ed52546025` | [CI 37858854506](https://github.com/pooyanazad/kube-saver/actions/runs/37858854506): lint/tests on the configured Python matrix, wheel checks, and kind Docker smoke passed; last smoke job completed 23:22:34 UTC |
| Release #33 | `549090d74fe037a3fe90d3691be520f67dfc6873` | [CI 37859289333](https://github.com/pooyanazad/kube-saver/actions/runs/37859289333): lint/tests, wheel/kind smoke and release-check passed; last smoke job completed 23:27:00 UTC; publishing jobs skipped |

Applying the runtime, release, and documentation patches together locally also
passed 343 tests, Ruff, and mypy (39 files) with no patch conflicts. This is a
combined working-tree check, not a deployed release or live load test.

## Independent PR review: 2026-10-09 UTC

The updated heads were reviewed against unchanged main `adef5ff`:

| Draft | Reviewed head | Verified result |
|---|---|---|
| Runtime #32 | `4284cfc98de98be7adc277364f801a13df42e7ea` | [CI 37896829917](https://github.com/pooyanazad/kube-saver/actions/runs/37896829917): lint, Python 3.10/3.11/3.12 tests, build, wheel and kind Docker smoke passed; Docker finished 07:06:06 UTC; publishing skipped |
| Release #33 | `98ee792854056f48e7d78884b0d4a86d8dcd2085` | [CI 37896499168](https://github.com/pooyanazad/kube-saver/actions/runs/37896499168): configured lint/tests/wheel matrix, Docker smoke and version/checksum validation passed; Docker finished 07:02:08 UTC; publishing skipped |

Local Python 3.12.14 checks passed 366 tests for #32 and 342 for #33, plus
Ruff and mypy. Local repositories exercised lightweight/annotated tags,
missing tags, and a moved remote tag. Tampered checksums, renamed/mismatched
artifacts, unsafe versions, invalid metrics, replica request skew, explicit
apply-context selection, and shell argument quoting have regression coverage.
The release workflow passed actionlint 1.7.12 and Bash syntax checks for all
31 rendered shell steps. The exported smoke image was uploaded in hosted CI;
GitHub/Docker publishing commands were deliberately not executed.

Local detached merge simulations of #32 then #33 and #33 then #32 both
completed without conflicts, produced the same tree, and passed 387 tests,
Ruff, and mypy. This verifies source compatibility, not a live combined release.
No measured workload sizing, load history, or managed-cluster evidence was
added by this review. The live kind smoke remains estimate-mode evidence.

## Remaining gaps

Managed-cloud deployments, native Windows, macOS, ARM64, other container
runtimes and sizing under representative production load still need live
verification. See the [support matrix](support-matrix.md).
