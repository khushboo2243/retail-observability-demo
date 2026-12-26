# Retail Observability Demo

A small online store for learning observability. Place a test order, follow it through two services and a database, then break it on purpose and find out why it failed.

It runs on your own computer with Docker. No cloud account is needed, and no real payments are taken.

## Run it

You need Docker with Docker Compose, such as Docker Desktop or Rancher Desktop. In the project folder, run:

```
docker compose up --build
```

The first start takes longer because it downloads and builds everything. Then:

1. Open http://localhost:8080, choose **Start checkout**, then **Confirm checkout**.
2. Copy the trace ID shown on the page.
3. Open Jaeger at http://localhost:16686 and paste the ID into the search box at the top.

To stop, press `Ctrl+C`, then run `docker compose down`. This also clears the test orders and traces.

## What you are looking at

```mermaid
flowchart LR
    You([You]) --> web[retail-web<br/>storefront]
    web --> api[retail-api<br/>stock, orders, payments]
    api --> db[(SQLite)]
    web -. traces .-> col[OpenTelemetry<br/>Collector]
    api -. traces .-> col
    col -.-> jaeger[Jaeger]
```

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
| `memory.yml` | Checkout stops at the stock check | Which service failed, and with what error? |

`memory.yml` is a simulation: the app fills up memory, then raises the error itself.

Try to answer from the trace before you read the notes in each file. This is the payment timeout. The web app stops waiting after 5 seconds and cancels the order, but the payment carries on and is saved at 7 seconds:

![A payment timeout in Jaeger](docs/trace-payment-timeout.png)

### Go from a trace to its logs

Error and warning logs carry the same trace ID. After a failed order, open a second terminal in the project folder and run:

```
docker compose logs web api | grep PASTE-THE-TRACE-ID
```

### Create more traffic

http://localhost:8080/demo/load?n=20 places 20 orders and reports how long they took. The store starts with 100 items, so after 100 orders it runs out of stock. `docker compose down` resets it.

## Three layers of observability

This app was built to show one idea: signals are more useful when they are connected than when there are simply more of them. During an incident, each layer answers a different question.

| Layer | Question | In this repository |
|---|---|---|
| Application traces | Where is the failure? | Works locally |
| Kubernetes signals | Is the platform healthy? | Not in the local setup yet |
| CI/CD context | What changed? | Not in the local setup yet |

The talks and article below show all three layers on Kubernetes.

## Find your way around

| Path | What it is |
|---|---|
| `web/web_app.py` | The pages and the checkout steps. Start with `checkout_execute`. |
| `api/api_app.py` | Stock, orders, payments and the staged failures |
| `web/web_telemetry.py`, `api/api_telemetry.py` | OpenTelemetry setup for each service |
| `docker-compose.yml` | Runs everything locally |
| `observability/` | Collector settings: receive traces, pass them to Jaeger |
| `failures/` | One settings file for each staged failure |
| `*_deploy_manifest.yaml`, `build_spec.yaml` | The original Kubernetes and OCI DevOps files. You don't need them to run locally. |

The Kubernetes and OCI files are kept as a reference and are not ready to use as they are. They need your own values where you see `<your-...>`, plus a Collector, which is not included. The API manifest also has staged failures switched on.

## Known limits

This is a teaching demo, not a base for a real store.

- There is no sign-in, input checking is minimal, and `/demo/load` has no limit. Keep it on your own computer.
- Data lives in a SQLite file inside the API container. If you run several copies of the API, each has its own stock and orders.
- After a payment timeout, the order is cancelled even though the payment may have gone through. A real store would check with the payment provider or issue a refund.
- Jaeger keeps traces in memory, so they are lost when it stops.

## Talks and article

- [Correlation by Design: Platform Observability Across Layers](https://2026.platformcon.com/sessions/correlation-by-design-platform-observability-across-layers), PlatformCon 2026
- [Correlation Over Collection: A Layered Observability Framework for SREs](https://conf42.github.io/static/slides/Khushboo%20Nigam%20-%20Conf42%20Site%20Reliability%20Engineering%20%28SRE%29%202026.pdf) (slides), Conf42 SRE 2026
- Observability for DevOps Success in Cloud-Native Systems, Grace Hopper Celebration 2025
- [An End-to-End Cloud Native Observability Framework](https://thenewstack.io/an-end-to-end-cloud-native-observability-framework/), The New Stack, 2025
