# Retail Observability Demo

A small online store for learning observability with OpenTelemetry. Place a test order, follow it through two services and a database, watch it on graphs, read its logs, then break it on purpose and find out why it failed.

It runs on your own computer. No cloud account is needed, and no real payments are taken. There are two ways to run it:

| Way | Good for | What you need |
|---|---|---|
| [Docker Compose](#run-it) | A quick first look: traces, app metrics and app logs | Docker |
| [Local Kubernetes](#run-it-on-kubernetes) | Adds the platform: node, pod and cluster metrics, and Kubernetes events | Rancher Desktop with Kubernetes, ideally 16 GB of memory |

## Get the code

You don't need to fork the repository. Either clone it:

```
git clone https://github.com/khushboo2243/retail-observability-demo.git
cd retail-observability-demo
```

or choose **Code**, then **Download ZIP** on this page and unzip it. The green **Code** button also shows the repository address. Then open a terminal in the project folder. The first start needs an internet connection.

## Run it

You need Docker with Docker Compose, such as Docker Desktop or Rancher Desktop. In the project folder, run:

```
docker compose up --build
```

The first start takes longer because it downloads and builds everything. Then:

1. Open http://localhost:8080, choose **Start checkout**, then **Confirm checkout**.
2. Copy the trace ID shown on the page.
3. Open Jaeger at http://localhost:16686 and paste the ID into the search box at the top.
4. Open Grafana at http://localhost:3000, choose **Dashboards**, then **Retail demo**.

To stop, press `Ctrl+C`, then run `docker compose down`. This also clears the test orders, traces, metrics and logs.

## What you are looking at

![Animated diagram: your browser calls retail-web, which calls retail-api to check stock, create the order, take payment and confirm it. The API stores data in SQLite. Both services send traces to the OpenTelemetry Collector. It passes them to Jaeger, and turns them into metrics that Prometheus stores. Logs go through the Collector to Loki. Grafana draws the metrics and logs.](docs/architecture.svg)

A **trace** is the full story of one request. Each row in it is a **span**: one piece of work, with a start and an end.

![A successful checkout in Jaeger](docs/trace-checkout.png)

A successful checkout has four stages:

| Stage | Span | What happens |
|---|---|---|
| 1 | `web.stage.inventory` | Check that the item is in stock |
| 2 | `web.stage.order` | Reserve the stock and create a pending order |
| 3 | `web.stage.payment` | Charge the customer |
| 4 | `web.stage.confirm` | Mark the order as paid |

If the payment fails, `web.stage.cancel` runs instead of stage 4. It cancels the order and returns the stock.

There are two kinds of span here:

- **Automatic:** OpenTelemetry libraries record web requests and database statements, such as `GET /order/create` and `INSERT`.
- **Manual:** the code adds spans with business meaning, such as `web.stage.payment` and `order.create`.

## Watch the metrics

A trace tells the story of one order. A **metric** is a number over time, such as requests per second, so it shows how all the orders are doing together.

The Collector makes the app's metrics from its traces, using a part called the span metrics connector. The app code has no metrics code of its own.

![Dashboard 1 in Grafana during the payment timeout: checkouts are failing, the payment stage takes about 7 seconds, and it is the only stage that fails](docs/grafana-app.jpg)

This picture was taken with the [payment timeout](#break-it-on-purpose) switched on. Only the payment stage fails.

| Grafana dashboard | Question | Where it has data |
|---|---|---|
| 1. Is the app working? | How many requests, how many failed, how slow, and which version? | Both ways of running |
| 2. Is the platform healthy? | Node and pod CPU and memory, pod status, restarts, API server | Local Kubernetes only |

Graphs need a few orders and about 30 seconds before they show anything. The very first failure of a kind may not show on the failure graphs, so try a few times.

A local cluster has one node and no build pipeline. A managed cloud Kubernetes service can show more, such as several nodes, load balancer and storage metrics, and pipeline trends. On local Kubernetes, you also get no network traffic per pod, only for the whole node.

## Read the logs

A **log** is one message the app wrote at one moment, such as "payment taken". Open the dashboard **3. What do the logs say?** in Grafana.

- **Warnings and errors** and **Everything the app logged** show messages from both services.
- **What Kubernetes did** shows events, such as a pod being replaced or restarted. It has data on local Kubernetes only.

![Dashboard 3 in Grafana: messages from retail-web and retail-api, each with its order ID](docs/grafana-logs.jpg)

Every log from a request carries its trace ID. Choose a log line, then **Open the trace in Jaeger**, to see the whole request it came from.

The app sends its logs to the Collector with OpenTelemetry, as it does its traces. They also still appear in `docker compose logs` or `kubectl logs`.

## Break it on purpose

Every failure is off by default. To turn one on, add its file to the start command:

```
docker compose -f docker-compose.yml -f failures/payment-timeout.yml up --build
```

| File in `failures/` | What you will see | Question to answer |
|---|---|---|
| `slow-database.yml` | Checkout works but takes over a second | Which span took the time? |
| `duplicate-payment.yml` | The second order within a minute fails | Why was the payment refused, and what happened to the order? |
| `payment-timeout.yml` | Checkout gives up after 5 seconds | Was the customer charged? |
| `memory.yml` | Checkout stops at the stock check (on Kubernetes, a memory leak) | Why did the service fail? |
| `bad-release.yml` | Payments become slow after a new release | What changed? |

With Docker Compose, `memory.yml` is a simulation: the app fills up memory, then raises the error itself. The Kubernetes version is a real leak: each order leaves the API holding more memory until it hits its limit, after about 30 orders. Place one about every 5 seconds and watch **API memory and its limit** on dashboard 2. Kubernetes then restarts the API and records `OOMKilled`.

Try to answer from the trace before you read the notes in each file. This is the payment timeout. The web app stops waiting after 5 seconds and cancels the order, but the payment carries on and is saved at 7 seconds:

![A payment timeout in Jaeger](docs/trace-payment-timeout.png)

These commands are for Docker Compose. For Kubernetes, see [the section below](#break-it-on-kubernetes).

### What changed?

Every trace records which version of each service handled it. With the app running, place an order. Then open a second terminal and release version 2.0.0 of the API:

```
docker compose -f docker-compose.yml -f failures/bad-release.yml up -d
```

Place another order and compare the two traces in Jaeger. The slow one has `service.version` 2.0.0 in the details of its `retail-api` spans. Roll back with:

```
docker compose up -d
```

The release is staged: version 2.0.0 is the same code with the database lock switched on. Releasing or rolling back restarts the API, so the stock and orders start again.

### Create more traffic

http://localhost:8080/demo/load?n=20 places 20 orders and reports how long they took. It accepts up to 50 at a time. The store starts with 100 items, so after 100 orders it runs out of stock. `docker compose down` resets it.

## Run it on Kubernetes

These steps are for Rancher Desktop with the **dockerd (moby)** container engine.

1. If Docker Compose is running, stop it with `docker compose down`.
2. In Rancher Desktop, open Preferences, then Kubernetes, and tick **Enable Kubernetes**.
3. Point `kubectl` at your own computer, so nothing is sent to another cluster:
   ```
   kubectl config use-context rancher-desktop
   ```
4. Build the app and start it:
   ```
   docker compose build
   kubectl apply -k .
   ```
5. Wait until all seven pods show `Running` and `1/1`:
   ```
   kubectl -n retail-demo get pods
   ```
6. Make the store, Jaeger and Grafana reachable. Run each command in its own terminal and leave it open:
   ```
   kubectl -n retail-demo port-forward service/web 8080:8080
   ```
   ```
   kubectl -n retail-demo port-forward service/jaeger 16686:16686
   ```
   ```
   kubectl -n retail-demo port-forward service/grafana 3000:3000
   ```

Then use http://localhost:8080, http://localhost:16686 and http://localhost:3000 as before. In a span's details you can now also see which pod and node handled it.

To stop and remove everything, run `kubectl delete -k .`. After changing the code, run `docker compose build` and then `kubectl -n retail-demo rollout restart deployment web api`. A restart stops the port-forward to that service, so run it again.

### Break it on Kubernetes

The same failures are in `kubernetes/failures/`. Turn on one at a time:

```
kubectl -n retail-demo patch deployment api --patch-file kubernetes/failures/bad-release.yaml
```

Kubernetes replaces the API pod. Watch it with `kubectl -n retail-demo get pods`. To put everything back the way the files describe it:

```
kubectl apply -k .
```

## Three layers of observability

This app was built to show one idea: signals are more useful when they are connected than when there are simply more of them. During an incident, each layer answers a different question.

| Layer | Question | In this repository |
|---|---|---|
| Application traces | Where is the failure? | Works in both setups |
| Kubernetes signals | Is the platform healthy? | On local Kubernetes: node, pod and cluster metrics, and Kubernetes events |
| CI/CD context | What changed? | Traces and metrics carry the service version. There is no build pipeline yet |

The talks and article below show all three layers on Kubernetes.

## Find your way around

| Path | What it is |
|---|---|
| `web/web_app.py` | The pages and the checkout steps. Start with `checkout_execute`. |
| `api/api_app.py` | Stock, orders, payments and the staged failures |
| `web/web_telemetry.py`, `api/api_telemetry.py` | OpenTelemetry setup for each service |
| `docker-compose.yml` | Runs everything with Docker Compose |
| `kustomization.yaml`, `kubernetes/` | Runs everything on local Kubernetes |
| `observability/` | Settings for the Collector, Prometheus and Grafana, and the three dashboards |
| `failures/`, `kubernetes/failures/` | One settings file for each staged failure |
| `*_deploy_manifest.yaml`, `build_spec.yaml` | The original OCI files. You don't need them to run locally. |

The original OCI files inside `web/` and `api/` are kept as a reference and are not ready to use as they are. They need your own values where you see `<your-...>`, plus a Collector, which is not included. Staged failures are off in them.

## Known limits

This is a teaching demo, not a base for a real store.

- There is no sign-in, input checking is minimal, and anyone who can reach the app can place orders with `/demo/load`. Keep it on your own computer.
- Data lives in a SQLite file inside the API container, so it is lost when the API restarts. Keep one copy of the API, because each copy would have its own stock and orders.
- After a payment timeout, the order is cancelled even though the payment may have gone through. A real store would check with the payment provider or issue a refund.
- Traces, metrics and logs are lost when Jaeger, Prometheus or Loki stops.
- Grafana has no sign-in. On Kubernetes, the Collector can read information about the whole cluster. Use a local cluster only.

## Talks and article

- [Correlation by Design: Platform Observability Across Layers](https://2026.platformcon.com/sessions/correlation-by-design-platform-observability-across-layers), PlatformCon 2026
- [Correlation Over Collection: A Layered Observability Framework for SREs](https://conf42.github.io/static/slides/Khushboo%20Nigam%20-%20Conf42%20Site%20Reliability%20Engineering%20%28SRE%29%202026.pdf) (slides), Conf42 SRE 2026
- Observability for DevOps Success in Cloud-Native Systems, Grace Hopper Celebration 2025
- [An End-to-End Cloud Native Observability Framework](https://thenewstack.io/an-end-to-end-cloud-native-observability-framework/), The New Stack, 2025

## Licence

Copyright 2026 Khushboo Nigam. Licensed under the [Apache License 2.0](LICENSE). You may use, change and share this project, including commercially, as long as you keep the licence and copyright notices and say which files you changed. It comes with no warranty.
