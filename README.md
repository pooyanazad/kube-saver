# kube-saver

Find Kubernetes workloads that ask for more CPU and memory than they use.

Say your checkout service requests a full CPU per replica. You open `kubectl top`
and see three pods using 100m, 180m and 240m. Is checkout worth a closer look?
And how many other services are in the same boat?

kube-saver puts requests and usage side by side, groups replicas by workload
and estimates what a smaller request would be worth. You can do the whole
review from your terminal with read access to the cluster.

![Offline demo showing CPU and memory by namespace, with readings for 11 of 12 pods](https://raw.githubusercontent.com/pooyanazad/kube-saver/main/docs/screenshots/dashboard.png)

## Try it without a cluster

Use Python 3.10 or later in a virtual environment.

```bash
python -m pip install kube-saver
kube-saver version
kube-saver demo
```

The demo uses sample data. It works offline and leaves your kubeconfig alone.
Press **Enter** on `shop` to see the pods. Go back with **Esc** and press **3**
to see what kube-saver suggests.

![The demo suggests reviewing a change from 1000m to 500m for checkout](https://raw.githubusercontent.com/pooyanazad/kube-saver/main/docs/screenshots/recommendations.png)

Why 500m when the busiest replica used 240m? The default settings leave room
for bursts and keep at least half the current request. Across three replicas,
that would free up 1.5 CPUs of scheduling capacity. Check a busy period before
changing the deployment. Your bill may stay the same if you still run the same nodes.

## Run it on your cluster

```bash
kube-saver doctor
kube-saver
```

The dashboard uses your current Kubernetes context. Press **2** for costs,
**3** for recommendations and **q** to quit. The Metrics API supplies usage.
Without it, you can still see the cost of requests. Missing readings show
up as `N/A` and never trigger a recommendation.

## What happens during the lunch rush?

One quiet reading can miss a spike. Leave the collector running in a terminal
to save usage locally. After a week, run the report in another terminal.

```bash
kube-saver collect --interval 5m
```

```bash
kube-saver report --period 7d -o week.html
```

The report shows the average, P95, P99 and peak. A busy replica can rule out
a cut that looked reasonable in a single scan. Sparse history also blocks
suggestions. [How sampling works](https://pooyanazad.github.io/kube-saver/cli-reference/#usage-history)

## Share a report or review a change

```bash
kube-saver report -o costs.html --json costs.json
kube-saver pr-plan -d ./review
```

Open the HTML file offline or use the JSON in CI. The numbers use
[configurable rates](https://pooyanazad.github.io/kube-saver/configuration/).
Check for internal names before sharing a report.

Add `--period 7d` to both commands to use the same history window.
Start with `review/summary.md`. The plan stays on your machine. It won't open
a pull request or change your cluster. Running the generated patch script
yourself changes live workloads. For GitOps, edit your manifests instead.

[Getting started](https://pooyanazad.github.io/kube-saver/getting-started/) ·
[How costs work](https://pooyanazad.github.io/kube-saver/faq/) ·
[CLI reference](https://pooyanazad.github.io/kube-saver/cli-reference/) ·
[Contributing](https://github.com/pooyanazad/kube-saver/blob/main/CONTRIBUTING.md) ·
[MIT license](https://github.com/pooyanazad/kube-saver/blob/main/LICENSE)
